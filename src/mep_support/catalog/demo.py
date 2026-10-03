"""Demonstration queries: ask the manufacturer layer about real Eng-HVAC ducts (Sprint 3).

This answers "which documented manufacturer support solution is applicable to this duct?" and nothing more. It does NOT
choose support positions, count supports, check capacity, or relate anything to the building.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, Field

from ..domain import ElementCategory, GeometryStatus, MepElement
from .applicability import (
    ApplicabilityStatus,
    DuctDescriptor,
    DuctShape,
    MassLookupStatus,
    duct_from_element,
)
from .geometry import CallerParameter
from .repository import CatalogRepository
from .tools import (
    DuctManufacturerReport,
    build_duct_report,
    explain_product_provenance,
    get_product_geometry,
)


class GeometryAnswer(BaseModel):
    component_id: str
    name: str
    chosen_source: str | None
    non_manufacturing: bool | None = None
    label: str | None = None
    decision_log: list[str] = Field(default_factory=list)
    parametric_possible: bool
    parametric_blockers: list[str] = Field(default_factory=list)
    manufacturer_geometry_available: bool
    unverified_parameters: list[str] = Field(default_factory=list)


class DuctAnswer(BaseModel):
    case: str  # why this duct was picked
    element: dict
    duct: DuctDescriptor
    size_statement: str
    support_family_candidates: list[str]
    applicability: dict[str, str]  # product_id -> status
    documented_rules: list[str]
    undocumented_rules: list[str]
    products_and_components: list[str]
    geometry: list[GeometryAnswer]
    missing_information: list[str]
    evidence: list[str]
    report: DuctManufacturerReport


STOCK_ROD_EXAMPLE = CallerParameter(
    name="length", value=1000.0,
    reason="DEMONSTRATION ONLY: the documented 1 m stock length of article 630 3 010; not a design result")
RAIL_EXAMPLE = CallerParameter(name="length", value=1000.0, reason="DEMONSTRATION ONLY: arbitrary 1 m cut length for the QA view")


def _geometry_answers(repo: CatalogRepository, ids: list[str]) -> list[GeometryAnswer]:
    out = []
    for cid in ids:
        comp = repo.components[cid]
        caller = [STOCK_ROD_EXAMPLE] if comp.kind == "THREADED_ROD" else [RAIL_EXAMPLE]
        res = get_product_geometry(repo, cid, caller)
        by = {a.source_type.value: a for a in res.assessments}
        par = by["PARAMETRIC_GENERATED"]
        mf = any(by[k].available for k in ("MANUFACTURER_IFC", "MANUFACTURER_BIM_CAD"))
        ch = res.chosen
        unver = sorted(k for k, p in (ch.parameters.items() if ch else [])
                       if p.source.verification_status.value == "UNKNOWN")
        out.append(GeometryAnswer(
            component_id=cid, name=comp.name, chosen_source=res.chosen_source.value if res.chosen_source else None,
            non_manufacturing=ch.geometry_source.non_manufacturing if ch else None, label=ch.label if ch else None,
            decision_log=res.decision_log, parametric_possible=par.available,
            parametric_blockers=par.missing_parameters or ([] if par.available else [par.reason]),
            manufacturer_geometry_available=mf, unverified_parameters=unver))
    return out


def answer_for_duct(repo: CatalogRepository, e: MepElement, case: str) -> DuctAnswer:
    d = duct_from_element(e)
    rep = build_duct_report(repo, d)
    if d.width_mm and d.height_mm:
        size = (f"{d.width_mm.value:g} x {d.height_mm.value:g} mm rectangular "
                f"(width: {d.width_mm.provenance.value} - {d.width_mm.origin})")
    elif d.diameter_mm:
        size = f"diameter {d.diameter_mm.value:g} mm round ({d.diameter_mm.provenance.value} - {d.diameter_mm.origin})"
    else:
        mc = f"; measured cross-section {d.measured_cross_section_mm} mm (DERIVED, not used for lookup)" if d.measured_cross_section_mm else ""
        size = "no size stated in the IFC" + mc
    cand_ids = [r.product_id for r in rep.search.results
                if r.status in (ApplicabilityStatus.CANDIDATE_CONDITIONS_UNDOCUMENTED, ApplicabilityStatus.APPLICABLE_DOCUMENTED)]
    comp_ids = sorted({c.component_id for cr in rep.components for c in cr.components})
    missing = sorted({m for r in rep.search.results for m in r.missing_manufacturer_data}
                     | {f"MEP: {m}" for r in rep.search.results for m in r.missing_mep_data})
    if rep.mass.status != MassLookupStatus.EXACT:
        missing.append(f"duct mass per metre: {rep.mass.status.value} ({rep.mass.note or 'size unknown'})")
    missing.append("insulation state of the duct (not stated in the IFC; the mass table has insulated and non-insulated columns)")
    for u in sorted({u for cr in rep.components for u in cr.undocumented}):
        missing.append(f"assembly: {u}")
    ev = []
    for r in rep.search.results:
        for c in r.checks:
            if c.manufacturer_source:
                s = c.manufacturer_source
                ev.append(f"{r.product_id} {c.name} {c.outcome.value}: {repo.source_summary(s)} [{s.verification_status.value}]")
    for v in rep.mass.values:
        ev.append(f"mass {v.variant} {v.kg_per_m} kg/m: {repo.source_summary(v.source)} [{v.source.verification_status.value}]")
    return DuctAnswer(
        case=case,
        element={"uid": e.uid, "ifc_class": e.source.ifc_class, "name": e.source.name, "storey": e.source.storey_name,
                 "length_m": e.derived.length.value if e.derived.length else None},
        duct=d, size_statement=size, support_family_candidates=rep.search.candidate_families,
        applicability={r.product_id: r.status.value for r in rep.search.results},
        documented_rules=rep.rules.documented, undocumented_rules=rep.rules.gaps,
        products_and_components=comp_ids, geometry=_geometry_answers(repo, comp_ids), missing_information=missing,
        evidence=ev, report=rep)


def tabulated_sizes(repo: CatalogRepository) -> set[int]:
    from .models import RuleType

    return {c[k] for r in repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH) if r.table for c in r.table["cells"] for k in ("B_mm", "H_mm")}


def select_demo_ducts(elements: list[MepElement], tab: set[int], per_case: int = 2) -> list[tuple[str, MepElement]]:
    """Deterministic selection of representative *horizontal* ducts from an extraction.

    Cases: rectangular with a tabulated size / rectangular with a size missing from the manufacturer table / round /
    rectangular without any size in the IFC / pipe (rejected on domain).
    """
    groups: dict[str, list[MepElement]] = defaultdict(list)
    for e in sorted(elements, key=lambda x: x.uid):
        d = e.derived
        if (e.category != ElementCategory.SEGMENT or d.status != GeometryStatus.OK or d.axis_quality != "HIGH"
                or d.length is None or d.length.value < 0.5 or abs(d.orientation.value[2]) > 0.0871557):
            continue
        desc = duct_from_element(e)
        if desc.domain == "PIPE":
            groups["pipe_domain_rejected"].append(e)
        elif desc.domain != "DUCT":
            continue
        elif desc.shape == DuctShape.RECTANGULAR:
            sizes = {round(desc.width_mm.value), round(desc.height_mm.value)}
            groups["rect_tabulated_size" if sizes <= tab else "rect_size_not_in_manufacturer_table"].append(e)
        elif desc.shape == DuctShape.ROUND:
            groups["round_rejected"].append(e)
        else:
            groups["size_missing_in_ifc"].append(e)
    out = []
    for case in ("rect_tabulated_size", "rect_size_not_in_manufacturer_table", "round_rejected", "size_missing_in_ifc",
                 "pipe_domain_rejected"):
        # spread over the list rather than taking neighbours
        lst = groups.get(case, [])
        if lst:
            step = max(len(lst) // per_case, 1)
            out += [(case, lst[i * step]) for i in range(min(per_case, len(lst)))]
    return out


def run_demo(repo: CatalogRepository, elements: list[MepElement], out: Path, per_case: int = 2) -> list[DuctAnswer]:
    answers = [answer_for_duct(repo, e, case) for case, e in select_demo_ducts(elements, tabulated_sizes(repo), per_case)]
    out.mkdir(parents=True, exist_ok=True)
    (out / "demo_queries.json").write_text(
        json.dumps([a.model_dump(mode="json") for a in answers], indent=1, ensure_ascii=False), encoding="utf-8")
    return answers


def provenance_dump(repo: CatalogRepository, ids: list[str]) -> list[dict]:
    caller = [STOCK_ROD_EXAMPLE]
    return [explain_product_provenance(repo, i, caller).model_dump(mode="json") for i in ids]
