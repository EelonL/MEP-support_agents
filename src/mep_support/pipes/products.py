"""Deterministic product selection from the structured catalogue. No LLM and no appearance-based inference: only documented attributes are compared.

Clamp SIZE selection is kept separate from support spacing, support function, building attachment, thermal movement and capacity (see the notes returned
with every assessment): a clamp can be dimensionally compatible while the support design remains unresolved.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from ..catalog.pipe_catalog import CatalogueRow, ClampLining, Documented, ProductKind
from .model import PipeOrientation


class Compatibility(StrEnum):
    COMPATIBLE = "COMPATIBLE"
    POSSIBLY_COMPATIBLE = "POSSIBLY_COMPATIBLE"
    INCOMPATIBLE = "INCOMPATIBLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class InsulationState(StrEnum):
    UNINSULATED = "UNINSULATED"
    INSULATED = "INSULATED"
    UNKNOWN = "UNKNOWN"


class ClampQuery(BaseModel):
    outside_diameter_mm: float | None = None
    pipe_material: str | None = None
    insulation_state: InsulationState = InsulationState.UNKNOWN
    orientation: PipeOrientation = PipeOrientation.UNKNOWN
    system: str | None = None
    environment: str | None = None  # e.g. DRY_INTERIOR
    required_connection: str | None = None  # e.g. M10


class ClampAssessment(BaseModel):
    row: CatalogueRow
    result: Compatibility
    reasons: list[str] = Field(default_factory=list)
    not_documented: list[str] = Field(default_factory=list)  # attributes that matter for the design but the catalogue does not document
    dimensionally_compatible: bool = False  # the OD (and required thread) fit the documented ranges: this means ONLY dimensional compatibility
    engineering_suitability: str = "NOT_ESTABLISHED"  # ENGINEERING_SUITABLE would need the support function, the attachment and a documented capacity: none is documented

    @property
    def scope(self) -> str:
        return "DIMENSIONALLY_COMPATIBLE" if self.dimensionally_compatible else "NOT_DIMENSIONALLY_COMPATIBLE"


def _thread_ok(row_threads: list[str], required: str) -> bool | None:
    if not row_threads:
        return None
    return required in row_threads


def _assess_clamp(row: CatalogueRow, q: ClampQuery) -> ClampAssessment:
    reasons: list[str] = []
    nd = ["horizontal applicability", "vertical applicability", "load capacity"] + (["pipe-material restriction"] if row.pipe_material_restriction == "NOT_DOCUMENTED" else [])
    if q.outside_diameter_mm is None:
        return ClampAssessment(row=row, result=Compatibility.INSUFFICIENT_EVIDENCE, reasons=["pipe outside diameter unknown"], not_documented=nd)
    if row.od_min_mm is None or row.od_max_mm is None:
        return ClampAssessment(row=row, result=Compatibility.INSUFFICIENT_EVIDENCE, reasons=["the catalogue prints no outside-diameter range for this product"], not_documented=nd)
    od = q.outside_diameter_mm
    if not (row.od_min_mm <= od <= row.od_max_mm):  # exact range comparison, no tolerance
        return ClampAssessment(row=row, result=Compatibility.INCOMPATIBLE, reasons=[f"outside diameter {od:g} mm is outside the documented {row.od_min_mm:g}-{row.od_max_mm:g} mm range"], not_documented=nd)
    reasons.append(f"outside diameter {od:g} mm lies within the documented {row.od_min_mm:g}-{row.od_max_mm:g} mm range")
    possible: list[str] = []
    if q.required_connection:
        ok = _thread_ok(row.thread_interface, q.required_connection)
        if ok is False:
            return ClampAssessment(row=row, result=Compatibility.INCOMPATIBLE, reasons=reasons + [f"documented thread interface {'/'.join(row.thread_interface)} does not include the required {q.required_connection}"], not_documented=nd)
        if ok is None:
            return ClampAssessment(row=row, result=Compatibility.INSUFFICIENT_EVIDENCE, reasons=reasons + ["the catalogue prints no thread interface for this product"], not_documented=nd)
        reasons.append(f"documented thread interface {'/'.join(row.thread_interface)} includes {q.required_connection}")
    if row.pipe_material_restriction.startswith("DOCUMENTED_FOR_"):
        want = row.pipe_material_restriction.removeprefix("DOCUMENTED_FOR_")
        if q.pipe_material is None:
            possible.append(f"documented only for {want.lower()} pipe; the pipe material is unknown")
        elif want.lower() not in q.pipe_material.lower():
            return ClampAssessment(row=row, result=Compatibility.INCOMPATIBLE, reasons=reasons + [f"documented only for {want.lower()} pipe; the pipe is {q.pipe_material}"], not_documented=nd)
        else:
            reasons.append(f"documented for {want.lower()} pipe, matches")
    if row.lining == ClampLining.COLD_INSULATION_CLAMP:
        if q.insulation_state == InsulationState.UNINSULATED:
            return ClampAssessment(row=row, result=Compatibility.INCOMPATIBLE, reasons=reasons + ["cold-insulation clamp (kylmäeriste) is documented for insulated pipe; the pipe is uninsulated"], not_documented=nd)
        if q.insulation_state == InsulationState.UNKNOWN:
            possible.append("cold-insulation clamp: the pipe insulation state is unknown")
    elif q.insulation_state == InsulationState.INSULATED:
        possible.append("the pipe is insulated; the catalogue documents no standard-clamp use on insulated pipe (the 'eristetty' wording describes the clamp lining, not the pipe)")
    elif q.insulation_state == InsulationState.UNKNOWN:
        possible.append("the pipe insulation state is unknown and the catalogue documents no standard-clamp use on insulated pipe")
    if q.orientation in (PipeOrientation.VERTICAL, PipeOrientation.SLOPED, PipeOrientation.UNKNOWN):
        possible.append(f"{q.orientation.value.lower()} use is not documented for this clamp (size compatibility only)")
    if q.pipe_material is None:
        possible.append("pipe material unknown")
    if possible:
        return ClampAssessment(row=row, result=Compatibility.POSSIBLY_COMPATIBLE, reasons=reasons + possible, not_documented=nd)
    return ClampAssessment(row=row, result=Compatibility.COMPATIBLE, reasons=reasons + ["no documented restriction found for the stated pipe, orientation (horizontal rod suspension via the documented thread) and insulation"], not_documented=nd)


def assess_clamp(row: CatalogueRow, q: ClampQuery) -> ClampAssessment:
    a = _assess_clamp(row, q)
    a.dimensionally_compatible = a.result in (Compatibility.COMPATIBLE, Compatibility.POSSIBLY_COMPATIBLE)
    return a


def find_compatible_pipe_clamps(rows: list[CatalogueRow], q: ClampQuery) -> list[ClampAssessment]:
    out = []
    for r in rows:
        if r.kind != ProductKind.PIPE_CLAMP:
            continue
        out.append(assess_clamp(r, q))
    return out


RANK = {Compatibility.COMPATIBLE: 0, Compatibility.POSSIBLY_COMPATIBLE: 1, Compatibility.INSUFFICIENT_EVIDENCE: 2, Compatibility.INCOMPATIBLE: 3}


def selection_key(a: ClampAssessment, od: float) -> tuple:
    """Deterministic order: result class, narrowest documented range (closest fit), distance of the OD from the range centre, family, article. The catalogue gives
    no basis to prefer one clamp family over another, so this is a stated tie-break rule, not an engineering preference."""
    r = a.row
    width = (r.od_max_mm - r.od_min_mm) if r.od_min_mm is not None else 1e9
    centre = abs(od - (r.od_min_mm + r.od_max_mm) / 2) if r.od_min_mm is not None else 1e9
    return (RANK[a.result], width, centre, r.family or "~", r.manufacturer_article)


SELECTION_RULE = "result class (COMPATIBLE before POSSIBLY_COMPATIBLE), then narrowest documented OD range, then smallest distance of the OD from the range centre, then family name, then article number (no documented basis to prefer a family)"


def select_clamp(assessments: list[ClampAssessment], od: float) -> tuple[ClampAssessment | None, list[ClampAssessment]]:
    usable = [a for a in assessments if a.result in (Compatibility.COMPATIBLE, Compatibility.POSSIBLY_COMPATIBLE)]
    if not usable:
        return None, []
    ordered = sorted(usable, key=lambda a: selection_key(a, od))
    return ordered[0], ordered[1:]


class BeamClampAssessment(BaseModel):
    row: CatalogueRow
    result: Compatibility
    reasons: list[str]


def find_compatible_beam_clamps(rows: list[CatalogueRow], flange_thickness_mm: float | None, rod_thread: str) -> list[BeamClampAssessment]:
    out = []
    for r in rows:
        if r.kind != ProductKind.BEAM_CLAMP:
            continue
        if rod_thread not in r.thread_interface:
            out.append(BeamClampAssessment(row=r, result=Compatibility.INCOMPATIBLE, reasons=[f"thread {'/'.join(r.thread_interface)} does not include {rod_thread}"]))
        elif flange_thickness_mm is None:
            out.append(BeamClampAssessment(row=r, result=Compatibility.INSUFFICIENT_EVIDENCE, reasons=["host beam flange thickness unknown"]))
        elif r.flange_thickness_min_mm is None or r.flange_thickness_max_mm is None:
            out.append(BeamClampAssessment(row=r, result=Compatibility.INSUFFICIENT_EVIDENCE, reasons=["the catalogue prints no flange-thickness range for this beam clamp"]))
        elif r.flange_thickness_min_mm <= flange_thickness_mm <= r.flange_thickness_max_mm:
            out.append(BeamClampAssessment(row=r, result=Compatibility.COMPATIBLE, reasons=[f"flange thickness {flange_thickness_mm:g} mm lies within the documented {r.flange_thickness_min_mm:g}-{r.flange_thickness_max_mm:g} mm"]))
        else:
            out.append(BeamClampAssessment(row=r, result=Compatibility.INCOMPATIBLE, reasons=[f"flange thickness {flange_thickness_mm:g} mm is outside the documented {r.flange_thickness_min_mm:g}-{r.flange_thickness_max_mm:g} mm"]))
    return out
