"""Sprint 3.6 logic: system applicability, spacing availability, typed load cases, evidence gate, evidence graph, verification queue."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, Field

from .applicability import DuctDescriptor, DuctShape
from .authority import SourceAuthority
from .calculation import (
    CalcStatus,
    CalculationInput,
    CalculationResult,
    CalculationStep,
    EngineeringCalculation,
    InputSourceKind,
    Quantity,
    SupportMemberSpan,
)
from .geometry import CallerParameter, GeometryResolver
from .models import RuleStatus, RuleType, VerificationStatus
from .repository import CatalogRepository
from .s36_models import (
    Accessibility,
    DuctSystem,
    FinnishProductIdentity,
    Gate36,
    GateRequirement,
    GateResult,
    InstallationStatement,
    LoadCaseDefinition,
    LoadCaseId,
    LoadCaseMapping,
    LoadMeaning,
    MappingStatus,
    ProductCrossRef,
    SourceValidity,
    SpacingAvailability,
    SpacingSourceRecord,
    StatementApplicability,
    StatementKind,
    SystemMatch,
)
from .verification import VerificationItem, _item_id

CHANNEL_CODE = "FUS 41/2,5"
STANDARD_GRAVITY = 9.80665  # m/s^2 (physical constant; Fischer states no kg-to-N convention)


# ------------------------------------------------------------------------------------------------ bundle
@dataclass
class S36Bundle:
    root: Path
    fischer: CatalogRepository
    walraven: CatalogRepository
    statements: list[InstallationStatement]
    spacing_sources: list[SpacingSourceRecord]
    crossrefs: list[ProductCrossRef]
    load_cases: list[LoadCaseDefinition]
    load_tables: dict
    manifests: dict


def load_bundle(root: Path | str) -> S36Bundle:
    root = Path(root)
    j = lambda p: json.loads((root / p).read_text(encoding="utf-8"))  # noqa: E731
    return S36Bundle(
        root=root, fischer=CatalogRepository(root, "fischer"), walraven=CatalogRepository(root, "walraven"),
        statements=[InstallationStatement.model_validate(x) for x in j("data/manufacturers/etsnord/normalized/statements.json")],
        spacing_sources=[SpacingSourceRecord.model_validate(x) for x in j("data/standards/finland/normalized/spacing_sources.json")],
        crossrefs=[ProductCrossRef.model_validate(x) for x in j("data/manufacturers/dahl/normalized/crossrefs.json")],
        load_cases=[LoadCaseDefinition.model_validate(x) for x in j("data/manufacturers/fischer/normalized/load_cases.json")],
        load_tables=j("data/manufacturers/fischer/extracted/load_tables.json"),
        manifests={m: j(f) for m, f in (("fischer", "data/manufacturers/fischer/manifest.json"), ("etsnord", "data/manufacturers/etsnord/manifest.json"),
                                        ("dahl", "data/manufacturers/dahl/manifest.json"), ("finnish_guidance", "data/standards/finland/manifest.json"),
                                        ("walraven", "data/manufacturers/walraven/manifest.json"))})


# ------------------------------------------------------------------------------------------------ duct system applicability
def classify_duct_system(shape: DuctShape, system_names: list[str]) -> DuctSystem:
    """What kind of duct a model element is. The IFC never says which manufacturer's duct system it is, so a normal ventilation
    duct is NORMAL_VENTILATION_RECTANGULAR; smoke-control is recognised only from explicit system wording."""
    smoke = any(w in " ".join(system_names).lower() for w in ("smoke", "savu", "savun"))
    if shape == DuctShape.RECTANGULAR:
        return DuctSystem.NORDSMOKE_RECTANGULAR if smoke else DuctSystem.NORMAL_VENTILATION_RECTANGULAR
    return DuctSystem.UNKNOWN


def statement_applicability(st: InstallationStatement, duct: DuctSystem) -> StatementApplicability:
    a = st.applicable_system
    if a == duct:
        m, why = SystemMatch.MATCH, "same duct system"
    elif duct == DuctSystem.NORMAL_VENTILATION_RECTANGULAR and a == DuctSystem.NORDRECT_RECTANGULAR:
        m, why = SystemMatch.CONDITIONAL_PRODUCT_SYSTEM_UNKNOWN, "NORDrect is a normal-ventilation rectangular duct system; applies only if the duct really is a NORDrect duct, which the IFC does not state"
    elif a in (DuctSystem.NORDSMOKE_RECTANGULAR, DuctSystem.NORDSMOKE_ROUND):
        m, why = SystemMatch.NO_MATCH, "smoke-control duct rule; it must not be applied to normal ventilation ductwork"
    elif a == DuctSystem.NORDDUCT_ROUND:
        m, why = SystemMatch.NO_MATCH, "round duct rule; the duct is rectangular"
    else:
        m, why = SystemMatch.NO_MATCH, f"statement is for {a.value}, the duct is {duct.value}"
    return StatementApplicability(statement_id=st.statement_id, applicable_system=a, duct_system=duct, match=m, reason=why)


# ------------------------------------------------------------------------------------------------ spacing availability
class SpacingAssessment(BaseModel):
    availability: SpacingAvailability
    usable_for_placement: bool
    usable_value_mm: tuple[float, float] | None = None
    current_authoritative_source: str | None = None
    current_source_value_accessible: bool = False
    secondary_superseded_values: list[dict] = Field(default_factory=list)
    manufacturer_statements: list[StatementApplicability] = Field(default_factory=list)
    explanation: str = ""
    must_not: str = "the secondary 2-2.5 m value is a report of a superseded card; it may only enter a later experiment as an explicit EXPERIMENTAL_INPUT"


def assess_spacing(b: S36Bundle, duct: DuctSystem) -> SpacingAssessment:
    app = [statement_applicability(s, duct) for s in b.statements if s.kind == StatementKind.MAX_SUPPORT_SPACING]
    applicable = [a for a in app if a.match == SystemMatch.MATCH]
    cur = [r for r in b.spacing_sources if r.validity == SourceValidity.CURRENT and r.applies_to_rectangular_ventilation_ducts]
    accessible_current = [r for r in cur if r.accessibility == Accessibility.FULL_TEXT_PUBLIC and r.spacing_range_m]
    sec = [r for r in b.spacing_sources if r.validity == SourceValidity.SECONDARY_REPORT_OF_SUPERSEDED and r.spacing_range_m and r.applies_to_rectangular_ventilation_ducts]
    if accessible_current or applicable:
        r = (accessible_current or [None])[0]
        return SpacingAssessment(availability=SpacingAvailability.CURRENT_VALUE_ACCESSIBLE, usable_for_placement=True,
                                 usable_value_mm=tuple(x * 1000 for x in r.spacing_range_m) if r else None, current_authoritative_source=r.source_id if r else None,
                                 current_source_value_accessible=True, manufacturer_statements=app, explanation="a current, accessible, applicable spacing source exists")
    sec_vals = [{"source": r.source_id, "range_m": list(r.spacing_range_m), "validity": r.validity.value, "note": r.note[:160]} for r in sec]
    if sec:
        lo = max(r.spacing_range_m[0] for r in sec)
        hi = min(r.spacing_range_m[1] for r in sec)
        return SpacingAssessment(
            availability=SpacingAvailability.ONLY_SUPERSEDED_SECONDARY_VALUE, usable_for_placement=False, usable_value_mm=None,
            current_authoritative_source=cur[0].source_id if cur else None, current_source_value_accessible=False, secondary_superseded_values=sec_vals, manufacturer_statements=app,
            explanation=(f"The current authoritative source ({cur[0].source_id if cur else 'none'}) has a chapter on duct support spacing, but its content is paywalled and was not "
                         f"accessible; the only accessible number ({lo:g}-{hi:g} m for rectangular ducts) is a secondary report of the superseded 2004 card. "
                         "No ETS NORD statement applies to a normal-ventilation rectangular duct (NORDsmoke rules are smoke-duct only; NORDduct 3 m is for round ducts)."))
    return SpacingAssessment(availability=SpacingAvailability.KNOWN_TO_EXIST_NOT_ACCESSIBLE if cur else SpacingAvailability.NONE, usable_for_placement=False,
                             current_authoritative_source=cur[0].source_id if cur else None, manufacturer_statements=app, explanation="no accessible value")


# ------------------------------------------------------------------------------------------------ load cases and capacity
class LoadCaseError(ValueError):
    pass


def parse_load_case(value) -> LoadCaseId:
    try:
        lc = LoadCaseId(value) if not isinstance(value, LoadCaseId) else value
    except ValueError as exc:
        raise LoadCaseError(f"unknown load case {value!r}") from exc
    if lc == LoadCaseId.UNKNOWN:
        raise LoadCaseError("UNKNOWN is not a load case")
    return lc


def default_mapping(b: S36Bundle) -> LoadCaseMapping:
    gap = next(r for r in b.fischer.rules if r.rule_id == "fischer.load_case_mapping.duct_on_suspended_channel")
    return LoadCaseMapping(assembly="duct resting on a suspended fischer FUS channel", load_case=LoadCaseId.UNKNOWN,
                           status=MappingStatus.UNMAPPED, basis=gap.description)


def experimental_conservative_mapping() -> LoadCaseMapping:
    return LoadCaseMapping(
        assembly="duct resting on a suspended fischer FUS channel", load_case=LoadCaseId.LC1_CENTRAL_POINT, status=MappingStatus.EXPERIMENTAL_CONSERVATIVE,
        basis=("RESEARCHER'S MECHANICS ARGUMENT, NOT MANUFACTURER DATA: for the same total load a central point load gives the largest bending moment, so LC1 allows the smallest total load "
               "(total capacities at 1 m: LC1 2141 N, LC2 2 x 1608 N, LC3 4276 N). Treating the duct as LC1 therefore cannot over-estimate the channel capacity for a duct resting "
               "symmetrically on the channel."))


def check_fischer_channel(b: S36Bundle, channel_code: str, load_case, span: SupportMemberSpan, total_load_n: float,
                          mapping: LoadCaseMapping | None = None, include_self_weight: bool = True) -> EngineeringCalculation:
    """Check a total load against the digitised Fischer capacity of a channel. Unknown or unmapped load cases are REJECTED."""
    cid = f"fischer_channel_check:{channel_code}:{span.value_mm:g}"
    purpose = "Compare the load on a fischer FUS channel with its digitised allowed load at the channel span"

    def reject(msg):
        return EngineeringCalculation(calc_id=cid, purpose=purpose, result=CalculationResult(status=CalcStatus.REJECTED, unresolved_reasons=[msg]))

    if not isinstance(span, SupportMemberSpan):
        raise TypeError("span must be a SupportMemberSpan (a duct support spacing is a different quantity)")
    try:
        lc = parse_load_case(load_case)
    except LoadCaseError as exc:
        return reject(str(exc))
    mapping = mapping or default_mapping(b)
    if mapping.status == MappingStatus.UNMAPPED or mapping.load_case != lc:
        return reject(f"load case {lc.value} is not mapped to the physical assembly (mapping status {mapping.status.value}, mapped to {mapping.load_case.value}); "
                      "the manufacturer does not define which load case a duct on a suspended channel corresponds to")
    ch = b.load_tables["channels"].get(channel_code)
    if ch is None:
        return reject(f"no load table for channel {channel_code}")
    lc_key = {LoadCaseId.LC1_CENTRAL_POINT: "1", LoadCaseId.LC2_TWO_POINT_LOADS: "2", LoadCaseId.LC3_UNIFORM: "3"}[lc]
    table = ch["load_cases"][lc_key]
    if int(span.value_mm) != span.value_mm or int(span.value_mm) % 100 != 0:
        return EngineeringCalculation(calc_id=cid, purpose=purpose, result=CalculationResult(status=CalcStatus.UNRESOLVED, unresolved_reasons=[
            f"span {span.value_mm:g} mm is not a sampled span (100 mm grid); the digitised table is not interpolated"]))
    key = str(int(span.value_mm))
    if key not in table["sampled_every_100mm_N"]:
        return EngineeringCalculation(calc_id=cid, purpose=purpose, result=CalculationResult(status=CalcStatus.UNRESOLVED, unresolved_reasons=[f"span {key} mm is outside the chart (max {ch['x_max_mm']:g} mm)"]))
    cap = table["sampled_every_100mm_N"][key]
    slug = channel_code.lower().replace(" ", "_").replace("/", "_").replace(",", "_")
    rule_src = next(r for r in b.fischer.rules if r.rule_id == f"fischer.support_member_capacity.{slug}.lc{lc_key}").engineering_source
    defn = next(d for d in b.load_cases if d.load_case == lc)
    notes = [f"mapping status: {mapping.status.value} - {mapping.basis[:200]}", "capacity digitised from a vector chart (not a manufacturer-published number)",
             "values MACHINE_EXTRACTED, not human-verified", "rod, FAW/nut connection and anchor capacity are NOT covered by a channel check"]
    inputs = [CalculationInput(name="channel_span", value=span.value_mm, unit="mm", source_kind=InputSourceKind.EXPERIMENTAL_INPUT, source_text=span.reason),
              CalculationInput(name="total_load", value=total_load_n, unit="N", source_kind=InputSourceKind.DERIVED, source_text="from a preceding calculation / explicit input")]
    steps = []
    demand_total = total_load_n
    if include_self_weight:
        comp = b.fischer.components["77347"]
        mpl = comp.properties["mass_per_length"]
        sw = (Quantity(value=mpl.value, unit="kg/m") * Quantity(value=span.value_mm, unit="mm").to("m")).to("kg") * Quantity(value=STANDARD_GRAVITY, unit="N/kg")
        inputs.append(CalculationInput(name="channel_mass_per_length", value=mpl.value, unit="kg/m", source_kind=InputSourceKind.MANUFACTURER, source=mpl.source,
                                       verification=mpl.source.verification_status, source_text="catalogue 2025 (conflicts with the web page value 2.53 kg/m)"))
        inputs.append(CalculationInput(name="force_per_mass", value=STANDARD_GRAVITY, unit="N/kg", source_kind=InputSourceKind.DERIVED,
                                       source_text="standard gravity (physical constant); fischer states no kg-to-N convention"))
        steps.append(CalculationStep(step_id="1", description="channel self-weight over its span", formula="F_sw = mass_per_length x span x g",
                                     operands={"mass_per_length": Quantity(value=mpl.value, unit="kg/m"), "span": Quantity(value=span.value_mm, unit="mm"),
                                               "g": Quantity(value=STANDARD_GRAVITY, unit="N/kg")}, output_name="self_weight", output=sw.to("N")))
        demand_total = total_load_n + sw.to("N").value
    per = demand_total / 2 if defn.load_meaning == LoadMeaning.PER_POINT_LOAD else demand_total
    steps.append(CalculationStep(
        step_id=str(len(steps) + 1), description=("table value F is PER point load for load case 2: two equal loads share the total" if defn.load_meaning == LoadMeaning.PER_POINT_LOAD else
                                                  "table value F is the TOTAL load for this load case"),
        formula="F_table = W_total / 2" if defn.load_meaning == LoadMeaning.PER_POINT_LOAD else "F_table = W_total",
        operands={"W_total": Quantity(value=demand_total, unit="N")}, output_name="F_table_equivalent", output=Quantity(value=per, unit="N")))
    if cap is None:
        lower = ch["y_max_n"]
        inputs.append(CalculationInput(name="allowed_load_lower_bound", value=lower, unit="N", source_kind=InputSourceKind.MANUFACTURER, source=rule_src,
                                       source_text=f"curve is above the plotted maximum {lower:g} N at {key} mm: capacity >= {lower:g} N"))
        if per <= lower:
            return EngineeringCalculation(calc_id=cid, purpose=purpose, inputs=inputs, steps=steps, warnings=notes,
                                          result=CalculationResult(status=CalcStatus.COMPUTED, value=per, unit="N", passes=True, utilisation=per / lower,
                                                                   unresolved_reasons=["capacity above chart; utilisation is an upper bound"]))
        return EngineeringCalculation(calc_id=cid, purpose=purpose, inputs=inputs, steps=steps, warnings=notes,
                                      result=CalculationResult(status=CalcStatus.UNRESOLVED, unresolved_reasons=["curve is off-chart and the demand exceeds the plotted maximum"]))
    inputs.append(CalculationInput(name="allowed_load", value=cap, unit="N", source_kind=InputSourceKind.MANUFACTURER, source=rule_src,
                                   verification=VerificationStatus.MACHINE_EXTRACTED, source_text=f"{channel_code}, {lc.value}, span {key} mm"))
    util = per / cap
    steps.append(CalculationStep(step_id=str(len(steps) + 1), description="utilisation", formula="u = F_table_equivalent / allowed_load",
                                 operands={"F": Quantity(value=per, unit="N"), "allowed": Quantity(value=cap, unit="N")}, output_name="utilisation", output=Quantity(value=util, unit="1")))
    return EngineeringCalculation(calc_id=cid, purpose=purpose, inputs=inputs, steps=steps, warnings=notes,
                                  result=CalculationResult(status=CalcStatus.COMPUTED, value=per, unit="N", utilisation=util, passes=util <= 1.0))


# ------------------------------------------------------------------------------------------------ geometry evidence
def geometry_evidence(b: S36Bundle) -> dict:
    res = GeometryResolver(b.fischer.dir / "geometry")
    out = {}
    for cid in ("77347", "79744", "576593", "559763", "547492"):
        comp = b.fischer.components[cid]
        caller = [CallerParameter(name="length", value=1000.0, reason="geometry probe only; not a design length")] if comp.kind in ("RAIL", "THREADED_ROD") else []
        r = res.resolve(comp, caller)
        out[cid] = {"name": comp.name, "chosen_source": r.chosen_source.value if r.chosen_source else None,
                    "manufacturer_cad": any(a.available for a in r.assessments[:2]), "log": r.decision_log}
    cad = next(d for d in b.manifests["fischer"] if d["document_id"] == "fischer-cad-portal")
    out["_cad_portal"] = {"acquisition_status": cad["acquisition_status"], "note": cad["notes"]}
    return out


# ------------------------------------------------------------------------------------------------ gate
CATEGORY = {"spacing": "SPACING", "support_system_definition": "ASSEMBLY", "component_identity": "ASSEMBLY", "member_capacity_checkable": "CAPACITY",
            "load_case_mapping_known": "CAPACITY", "geometry_sufficient": "GEOMETRY"}


_VERIFIED = (VerificationStatus.MANUAL_VERIFIED, VerificationStatus.MACHINE_EXTRACTED_VERIFIED)


def _unverified(label: str, sources) -> list[str]:
    return [f"{label}: {s.document_id} p.{s.page}" for s in sources if s.verification_status not in _VERIFIED]


def assess_gate(b: S36Bundle, spacing: SpacingAssessment, mapping: LoadCaseMapping, geo: dict) -> GateResult:
    rules = {r.rule_id: r for r in b.fischer.rules}
    asm = b.fischer.assemblies[0]
    prod = b.fischer.products["77347"]
    reqs: list[GateRequirement] = []
    reqs.append(GateRequirement(name="spacing", met=spacing.usable_for_placement, detail=spacing.explanation,
                                missing=[] if spacing.usable_for_placement else ["current accessible MEP_SUPPORT_SPACING rule applicable to this duct"]))
    rods_gap = rules["fischer.rods_per_support.duct_on_suspended_channel"].status == RuleStatus.NOT_DOCUMENTED
    app = bool(prod.applicability.documented_statements)
    miss = (["documented application"] if not app else []) + (["rods per support / duct attachment"] if rods_gap else [])
    reqs.append(GateRequirement(name="support_system_definition", met=app and not rods_gap, detail="documented application caption + undocumented items: " + "; ".join(asm.undocumented[:3]), missing=miss))
    roles = {"channel": "77347", "rod": "79744", "suspension element": "576593", "rod-to-channel joint": "559763"}
    have = [r for r, a in roles.items() if a in b.fischer.components]
    reqs.append(GateRequirement(name="component_identity", met=len(have) == len(roles), detail=f"article numbers present for: {', '.join(have)}; Finnish identity for the channel: "
                                f"{'yes' if any(c.manufacturer_product_id == '77347' for c in b.crossrefs) else 'no'}",
                                unverified=[u for a in roles.values() if a in b.fischer.components for u in _unverified(f"article {a}", [next(iter(b.fischer.components[a].properties.values())).source])],
                                missing=[r for r in roles if r not in have]))
    cap_rules = [r for r in b.fischer.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table and r.table.get("profile") == CHANNEL_CODE and r.table.get("load_case", "").startswith("LC")]
    typed = {d.load_case for d in b.load_cases}
    ok_cap = len(cap_rules) == 3 and {LoadCaseId.LC1_CENTRAL_POINT, LoadCaseId.LC2_TWO_POINT_LOADS, LoadCaseId.LC3_UNIFORM} <= typed
    reqs.append(GateRequirement(name="member_capacity_checkable", met=ok_cap, detail="digitised FUS 41/2,5 curves for 3 typed load cases; deterministic check implemented (check_fischer_channel)",
                                unverified=_unverified("channel load table", [r.engineering_source for r in cap_rules]) + _unverified("load-case definition", [d.source for d in b.load_cases]),
                                missing=[] if ok_cap else ["load tables"]))
    mapped = mapping.status == MappingStatus.DOCUMENTED
    reqs.append(GateRequirement(name="load_case_mapping_known", met=mapped, detail=f"mapping status {mapping.status.value}: {mapping.basis[:220]}",
                                missing=[] if mapped else ["manufacturer statement mapping a duct on a suspended FUS channel to load case 1/2/3"]))
    geo_ok = all(geo[c]["chosen_source"] for c in ("77347", "79744"))
    reqs.append(GateRequirement(name="geometry_sufficient", met=geo_ok, detail="spatial proxies/parametric available (no manufacturer CAD): " + ", ".join(f"{c}: {geo[c]['chosen_source']}" for c in ("77347", "79744")),
                                missing=[] if geo_ok else ["channel/rod geometry"]))
    unmet = [r for r in reqs if not r.met]
    cats = list(dict.fromkeys(CATEGORY[r.name] for r in unmet))
    unver = sorted({u for r in reqs if r.met for u in r.unverified})
    if spacing.usable_for_placement and spacing.current_authoritative_source:
        src = next((r.source for r in b.spacing_sources if r.source_id == spacing.current_authoritative_source), None)
        unver += _unverified("spacing source", [src]) if src else []
    if len(cats) >= 2:
        cls = Gate36.NOT_READY
    elif len(cats) == 1:
        cls = {"SPACING": Gate36.BLOCKED_BY_SPACING, "ASSEMBLY": Gate36.BLOCKED_BY_ASSEMBLY, "CAPACITY": Gate36.BLOCKED_BY_CAPACITY, "GEOMETRY": Gate36.BLOCKED_BY_GEOMETRY}[cats[0]]
    else:
        cls = Gate36.READY_FOR_PLACEMENT_WITH_UNVERIFIED_VALUES if unver else Gate36.READY_FOR_PLACEMENT
    why = ("blocking categories: " + ", ".join(cats)) if cats else "all six requirements met"
    return GateResult(classification=cls, requirements=reqs, blockers=[f"{CATEGORY[r.name]}:{r.name}" for r in unmet], unverified_dependencies=unver,
                      explanation=why + ". Rule: one unmet category -> BLOCKED_BY_<category>; two or more -> NOT_READY; none -> READY_* (with unverified values unless every dependency is human-verified).")


# ------------------------------------------------------------------------------------------------ evidence graph
def build_evidence_graph(b: S36Bundle, design: dict, spacing: SpacingAssessment, gate: GateResult, mapping: LoadCaseMapping, geo: dict) -> nx.DiGraph:
    g = nx.DiGraph(name="evidence graph (Sprint 3.6)")

    def node(nid, typ, label, status="OK", **attrs):
        g.add_node(nid, type=typ, label=label, status=status, **{k: v for k, v in attrs.items() if v is not None})

    def edge(a, rel, b_):
        g.add_edge(a, b_, relation=rel)

    duct = design["duct"]
    ifc = f"IFC:{duct['element_uid']}"
    node(ifc, "IFC_ELEMENT", f"{duct['ifc_class']} {duct.get('name') or ''}", authority="IFC", dims=json.dumps(design["dimensions"]))
    dec = "DECISION:placement_readiness"
    node(dec, "DESIGN_DECISION", f"support placement readiness: {gate.classification.value}", status="BLOCKED" if gate.blockers else "OK", classification=gate.classification.value)
    edge(dec, "APPLIES_TO", ifc)
    # spacing evidence
    for r in b.spacing_sources:
        nid = f"SPACING:{r.source_id}"
        status = "MISSING" if (r.validity == SourceValidity.CURRENT and r.accessibility != Accessibility.FULL_TEXT_PUBLIC) else ("SUPERSEDED" if "SUPERSEDED" in r.validity.value else "OK")
        node(nid, "ENGINEERING_RULE", f"{r.source_id} ({r.validity.value}, {r.accessibility.value})", status=status, authority=r.authority.value, range_m=str(r.spacing_range_m) if r.spacing_range_m else None)
        node(f"DOC:{r.source.document_id}", "MANUFACTURER_DOCUMENT" if r.authority == SourceAuthority.MANUFACTURER_DOCUMENT else "GUIDANCE_DOCUMENT", r.source.document_id,
             authority=r.authority.value)
        edge(nid, "DERIVED_FROM", f"DOC:{r.source.document_id}")
        edge(dec, "SUPPORTED_BY" if status == "OK" else "REQUIRES", nid)
    node("RULE:mep_support_spacing", "ENGINEERING_RULE", "MEP_SUPPORT_SPACING usable for placement", status="OK" if spacing.usable_for_placement else "MISSING", authority="ENGINEERING_GUIDANCE")
    edge(dec, "REQUIRES", "RULE:mep_support_spacing")
    for r in b.spacing_sources:
        if r.validity == SourceValidity.CURRENT:
            edge("RULE:mep_support_spacing", "DERIVED_FROM", f"SPACING:{r.source_id}")
    # ETS NORD
    for st in b.statements:
        ap = statement_applicability(st, DuctSystem(design["duct_system"]))
        nid = f"ETS:{st.statement_id}"
        node(nid, "ENGINEERING_RULE", f"{st.statement_id} [{ap.match.value}]", status="OK" if ap.match != SystemMatch.NO_MATCH else "NOT_APPLICABLE", authority=st.authority.value, applicable_system=st.applicable_system.value)
        node(f"DOC:{st.source.document_id}", "MANUFACTURER_DOCUMENT", st.source.document_id, authority="MANUFACTURER_DOCUMENT")
        edge(nid, "DERIVED_FROM", f"DOC:{st.source.document_id}")
        if ap.match != SystemMatch.NO_MATCH:
            edge(nid, "APPLIES_TO", ifc)
    # Fischer system
    ch = b.fischer.products["77347"]
    node("PRODUCT:fischer:77347", "MANUFACTURER_PRODUCT", "fischer FUS 41/2,5 - 3 m (77347)", authority="MANUFACTURER_PRODUCT_DATA")
    edge(dec, "USES_PRODUCT", "PRODUCT:fischer:77347")
    for cid in ("576593", "79744", "559763", "547492"):
        c = b.fischer.components[cid]
        node(f"PRODUCT:fischer:{cid}", "MANUFACTURER_PRODUCT", f"{c.name} ({cid})", authority="MANUFACTURER_PRODUCT_DATA")
        edge(dec, "USES_PRODUCT", f"PRODUCT:fischer:{cid}")
    for docid in ("fischer-vku-channel-fus-2025", "fischer-vku-fus-system-2025", "fischer-eta-21-0140", "fischer-eta-22-0095", "fischer-lt-fus-t3", "fischer-lt-fus-t6"):
        node(f"DOC:{docid}", "MANUFACTURER_DOCUMENT", docid, authority="MANUFACTURER_DOCUMENT")
    for cid in ("77347", "576593", "559763", "547492"):
        edge(f"PRODUCT:fischer:{cid}", "DERIVED_FROM", "DOC:fischer-vku-fus-system-2025" if cid != "77347" else "DOC:fischer-vku-channel-fus-2025")
    edge("PRODUCT:fischer:79744", "DERIVED_FROM", "DOC:fischer-eta-22-0095")
    for lc in b.load_cases:
        nid = f"LOADCASE:{lc.load_case.value}"
        node(nid, "ENGINEERING_RULE", f"{lc.manufacturer_label}: {lc.description}", authority="MANUFACTURER_DOCUMENT", meaning=lc.load_meaning.value)
        edge(nid, "DERIVED_FROM", "DOC:fischer-lt-fus-t6")
    node("RULE:channel_capacity", "ENGINEERING_RULE", "FUS 41/2,5 allowed load vs span (digitised, 3 load cases)", status="MACHINE_EXTRACTED", authority="MANUFACTURER_DOCUMENT")
    edge("RULE:channel_capacity", "DERIVED_FROM", "DOC:fischer-lt-fus-t3")
    edge("PRODUCT:fischer:77347", "SUPPORTED_BY", "RULE:channel_capacity")
    node("RULE:load_case_mapping", "ENGINEERING_RULE", f"duct on suspended channel -> load case ({mapping.status.value})", status="MISSING" if mapping.status != MappingStatus.DOCUMENTED else "OK")
    edge(dec, "REQUIRES", "RULE:load_case_mapping")
    edge("RULE:load_case_mapping", "SUPPORTED_BY", "RULE:channel_capacity")
    node("RULE:rods_per_support", "ENGINEERING_RULE", "rods per support / duct attachment", status="MISSING")
    edge(dec, "REQUIRES", "RULE:rods_per_support")
    edge("RULE:rods_per_support", "DERIVED_FROM", "DOC:fischer-vku-fus-system-2025")
    node("RULE:rod_capacity", "ENGINEERING_RULE", "M10 rod tension capacity", status="MISSING", note="not required by the gate; recorded")
    edge("PRODUCT:fischer:79744", "REQUIRES", "RULE:rod_capacity")
    # Dahl
    for cr in b.crossrefs:
        nid = f"DAHL:{cr.identity.lvi_number}"
        node(nid, "DISTRIBUTOR_PRODUCT", f"Dahl LVI {cr.identity.lvi_number}", authority="DISTRIBUTOR_CATALOG", status=cr.status)
        pid = f"PRODUCT:fischer:{cr.manufacturer_product_id}"
        if pid not in g:
            node(pid, "MANUFACTURER_PRODUCT", f"fischer {cr.manufacturer_product_id}", authority="MANUFACTURER_PRODUCT_DATA")
        edge(nid, "IDENTIFIES", pid)
    # geometry
    for cid, gdat in geo.items():
        if cid.startswith("_"):
            continue
        gid = f"GEOMETRY:{cid}"
        node(gid, "CAD_OBJECT" if gdat["manufacturer_cad"] else "GEOMETRY_PROXY", f"{gdat['name']}: {gdat['chosen_source'] or 'none'}", status="OK" if gdat["chosen_source"] else "MISSING",
             authority="MANUFACTURER_CAD" if gdat["manufacturer_cad"] else "DERIVED")
        edge(f"PRODUCT:fischer:{cid}", "HAS_GEOMETRY", gid)
    node("CAD:fischer-77347", "CAD_OBJECT", "fischer manufacturer CAD for 77347", status="MISSING", authority="MANUFACTURER_CAD", note=geo["_cad_portal"]["acquisition_status"])
    edge("GEOMETRY:77347", "REQUIRES", "CAD:fischer-77347")
    # host candidates
    for h in design["host_candidates"][:8]:
        hid = f"HOST:{h['host_guid']}"
        node(hid, "GEOMETRIC_HOST_CANDIDATE", f"{h['host_class']} {h['kind']} ({h['distance_m']} m)", authority="DERIVED", status="CANDIDATE_ONLY")
        edge(hid, "APPLIES_TO", ifc)
    # calculation
    node("CALC:duct_mass", "CALCULATION", f"duct mass per metre (Walraven table): {design['duct_mass']['status']}", authority="MANUFACTURER_DOCUMENT",
         status="OK" if design["duct_mass"]["status"] == "EXACT" else "MISSING")
    edge("CALC:duct_mass", "APPLIES_TO", ifc)
    edge(dec, "VALIDATED_BY", "CALC:duct_mass")
    for lc in b.load_cases:
        pass
    propagate_missing(g)
    return g


def propagate_missing(g: nx.DiGraph) -> None:
    """Every node that depends (directly or transitively) on a MISSING node records it in ``blocked_by``."""
    missing = [n for n, d in g.nodes(data=True) if d.get("status") == "MISSING"]
    for n in g.nodes:
        desc = nx.descendants(g, n)
        by = sorted(m for m in missing if m in desc or m == n)
        g.nodes[n]["blocked_by"] = json.dumps(by)
        g.nodes[n]["blocked"] = bool(by)


def trace_back(g: nx.DiGraph, node: str) -> list[str]:
    """All evidence nodes a node depends on (transitive closure over outgoing edges), sorted."""
    return sorted(nx.descendants(g, node))


def graph_json(g: nx.DiGraph) -> dict:
    return {"nodes": [{"id": n, **d} for n, d in g.nodes(data=True)], "edges": [{"source": u, "target": v, **d} for u, v, d in g.edges(data=True)]}


def write_graphml(g: nx.DiGraph, path: Path) -> None:
    flat = nx.DiGraph()
    for n, d in g.nodes(data=True):
        flat.add_node(n, **{k: (v if isinstance(v, (str, int, float, bool)) else json.dumps(v)) for k, v in d.items()})
    for u, v, d in g.edges(data=True):
        flat.add_edge(u, v, **d)
    nx.write_graphml(flat, str(path))


def write_graph_html(g: nx.DiGraph, path: Path) -> None:
    import plotly.graph_objects as go

    pos = nx.spring_layout(g.to_undirected(), seed=3, k=0.9)
    colour = {"IFC_ELEMENT": "#0072B2", "DESIGN_DECISION": "#000000", "ENGINEERING_RULE": "#E69F00", "MANUFACTURER_DOCUMENT": "#56B4E9", "GUIDANCE_DOCUMENT": "#9ecae1",
              "MANUFACTURER_PRODUCT": "#009E73", "DISTRIBUTOR_PRODUCT": "#CC79A7", "CAD_OBJECT": "#D55E00", "GEOMETRY_PROXY": "#999999", "CALCULATION": "#F0E442",
              "GEOMETRIC_HOST_CANDIDATE": "#8c564b"}
    fig = go.Figure()
    for rel in sorted({d["relation"] for _, _, d in g.edges(data=True)}):
        xs, ys = [], []
        for u, v, d in g.edges(data=True):
            if d["relation"] == rel:
                xs += [pos[u][0], pos[v][0], None]
                ys += [pos[u][1], pos[v][1], None]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", name=rel, line=dict(width=1), hoverinfo="none", opacity=0.5))
    for typ in sorted({d["type"] for _, d in g.nodes(data=True)}):
        ns = [n for n, d in g.nodes(data=True) if d["type"] == typ]
        fig.add_trace(go.Scatter(x=[pos[n][0] for n in ns], y=[pos[n][1] for n in ns], mode="markers+text", name=typ, text=[g.nodes[n]["label"][:34] for n in ns],
                                 textposition="top center", textfont=dict(size=8),
                                 marker=dict(size=[16 if g.nodes[n].get("status") in ("MISSING", "BLOCKED") else 11 for n in ns], color=colour.get(typ, "#555"),
                                             line=dict(width=[3 if g.nodes[n].get("status") in ("MISSING", "BLOCKED") else 0.5 for n in ns], color="#d62728")),
                                 hovertext=[f"{n}<br>status: {g.nodes[n].get('status')}<br>authority: {g.nodes[n].get('authority')}<br>blocked by: {g.nodes[n].get('blocked_by')}" for n in ns], hoverinfo="text"))
    fig.update_layout(title="Design evidence graph (red outline = MISSING / BLOCKED evidence; click legend entries to filter)", showlegend=True, height=900,
                      xaxis=dict(visible=False), yaxis=dict(visible=False), margin=dict(l=10, r=10, t=50, b=10))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(path), include_plotlyjs="cdn")


# ------------------------------------------------------------------------------------------------ verification queue
TIERS = [("1_support_spacing", "support spacing"), ("2_channel_capacity", "Fischer channel capacity"), ("3_load_case_interpretation", "load-case interpretation"),
         ("4_product_identity", "product / article identity"), ("5_channel_dimensions", "channel dimensions"), ("6_rod_compatibility", "rod compatibility")]


def s36_items(b: S36Bundle) -> list[tuple[VerificationItem, str, str, object]]:
    """(item, tier, why, target) for the Sprint 3.6 objects that are not part of the Fischer repository."""
    out = []

    def mk(src, subject, value, tier, why, target, unit=None):
        out.append((VerificationItem(item_id=_item_id(src, subject), manufacturer=src.manufacturer_id, document_id=src.document_id, page=src.page, table=src.table, locator=src.locator,
                                     subject=subject, extracted_value=str(value), unit=unit, current_status=src.verification_status), tier, why, target))

    for r in b.spacing_sources:
        mk(r.source, f"spacing_source:{r.source_id}", r.spacing_range_m if r.spacing_range_m else f"{r.validity.value}/{r.accessibility.value}", "1_support_spacing",
           "decides whether a usable MEP_SUPPORT_SPACING exists", r, "m")
    for s in b.statements:
        if s.kind in (StatementKind.MAX_SUPPORT_SPACING, StatementKind.FIGURE_LABEL, StatementKind.NO_SPACING_STATEMENT, StatementKind.HANGER_DISTANCE_FROM_JOINT):
            mk(s.source, f"ets:{s.statement_id}", s.value if s.value is not None else s.kind.value, "1_support_spacing", "ETS NORD statement relevant to support placement / its applicability", s, s.original_unit)
    for d in b.load_cases:
        mk(d.source, f"load_case:{d.load_case.value}", d.load_meaning.value, "3_load_case_interpretation", "per-point vs total reading of the load-case figure", d)
    for cr in b.crossrefs:
        mk(cr.identity.source, f"crossref:{cr.identity.lvi_number}<->{cr.identity.manufacturer_article}", f"{cr.identity.lvi_number} <-> {cr.identity.manufacturer_article}", "4_product_identity",
           "Finnish LVI number <-> Fischer article", cr)
    return out


def apply_s36_verification(b: S36Bundle, decisions: dict) -> S36Bundle:
    """Overlay of human decisions (``VerificationLog.latest()``) on the non-repository Sprint 3.6 objects; returns a modified deep copy."""
    nb = copy.copy(b)
    nb.spacing_sources = copy.deepcopy(b.spacing_sources)
    nb.statements = copy.deepcopy(b.statements)
    nb.load_cases = copy.deepcopy(b.load_cases)
    nb.crossrefs = copy.deepcopy(b.crossrefs)
    for item, _t, _w, target in s36_items(nb):
        e = decisions.get(item.item_id)
        if e is None:
            continue
        src = target.source if hasattr(target, "source") else target.identity.source
        src.verification_note, src.verification_ref = e.note, f"{e.seq}:{e.entry_hash[:12]}"
        src.verification_status = {"VERIFIED": VerificationStatus.MANUAL_VERIFIED, "REJECTED": VerificationStatus.REJECTED, "CORRECTED": VerificationStatus.MANUAL_VERIFIED}[e.decision.value]
        if e.decision.value == "CORRECTED":
            src.original_value = item.extracted_value
            if isinstance(target, SpacingSourceRecord) and e.corrected_value:
                lo, hi = (float(x) for x in e.corrected_value.split(","))
                target.spacing_range_m = (lo, hi)
            elif isinstance(target, InstallationStatement) and e.corrected_value:
                target.value = float(e.corrected_value)
            elif isinstance(target, LoadCaseDefinition) and e.corrected_value:
                target.load_meaning = LoadMeaning(e.corrected_value)
    return nb
