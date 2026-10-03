"""Deterministic applicability of manufacturer products to an extracted MEP duct.

Outcomes (never a bare boolean):

APPLICABLE_DOCUMENTED            every documented condition passes and none is unknown
CANDIDATE_CONDITIONS_UNDOCUMENTED  documented conditions pass, but the manufacturer documents no limit for others
                                 (size range, orientation, spacing...) - listed in ``missing_manufacturer_data``
NOT_APPLICABLE                   a documented condition fails
UNRESOLVED_INPUT                 the MEP side lacks data needed for a documented condition (listed in ``missing_mep_data``)
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from ..domain import Domain, MepElement
from ..provenance import Provenance
from .models import Cited, EngineeringSource, ManufacturerProduct, Range


class DuctShape(StrEnum):
    RECTANGULAR = "RECTANGULAR"
    ROUND = "ROUND"
    UNKNOWN = "UNKNOWN"


class MepValue(BaseModel):
    """A value taken from the MEP model, with the pipeline's provenance string (not manufacturer provenance)."""

    value: float
    unit: str
    provenance: Provenance
    origin: str


class DuctDescriptor(BaseModel):
    element_uid: str
    ifc_class: str
    name: str | None = None
    domain: str | None = None  # "DUCT" / "PIPE" / None
    shape: DuctShape = DuctShape.UNKNOWN
    width_mm: MepValue | None = None
    height_mm: MepValue | None = None
    diameter_mm: MepValue | None = None
    horizontal: bool | None = None  # None = orientation unknown
    orientation_origin: str | None = None
    axis_quality: str | None = None
    measured_cross_section_mm: tuple[float, float] | None = None  # DERIVED from mesh; informational only
    insulated: bool | None = None  # the IFC does not state it in the Medical Clinic data -> None
    storey: str | None = None
    systems: list[str] = Field(default_factory=list)


HORIZONTAL_MAX_SLOPE = 0.0871557  # sin(5 deg)


def _mv(s) -> MepValue | None:
    if s is None:
        return None
    return MepValue(value=round(s.value * 1000.0, 3), unit="mm", provenance=s.provenance, origin=s.origin)


def duct_from_element(e: MepElement) -> DuctDescriptor:
    dims = e.source.dimensions
    w, h, dia = _mv(dims.width), _mv(dims.height), _mv(dims.diameter)
    if w and h:
        shape = DuctShape.RECTANGULAR
    elif dia and not (w or h):
        shape = DuctShape.ROUND
    else:
        shape = DuctShape.UNKNOWN
    d = e.derived
    horizontal = orient_origin = None
    if d.orientation is not None:
        horizontal = abs(d.orientation.value[2]) <= HORIZONTAL_MAX_SLOPE
        orient_origin = d.orientation.origin
    return DuctDescriptor(
        element_uid=e.uid, ifc_class=e.source.ifc_class, name=e.source.name,
        domain=e.domain.value.value if e.domain else None, shape=shape, width_mm=w, height_mm=h, diameter_mm=dia,
        horizontal=horizontal, orientation_origin=orient_origin, axis_quality=d.axis_quality,
        measured_cross_section_mm=tuple(round(v * 1000, 1) for v in d.cross_section.value) if d.cross_section else None,
        storey=e.source.storey_name, systems=[s.name or s.guid for s in e.source.systems],
    )


class CheckOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN_MEP = "UNKNOWN_MEP"  # MEP data missing
    UNDOCUMENTED = "UNDOCUMENTED"  # manufacturer documentation silent


class ApplicabilityCheck(BaseModel):
    name: str
    outcome: CheckOutcome
    detail: str
    manufacturer_source: EngineeringSource | None = None
    mep_basis: str | None = None


class ApplicabilityStatus(StrEnum):
    APPLICABLE_DOCUMENTED = "APPLICABLE_DOCUMENTED"
    CANDIDATE_CONDITIONS_UNDOCUMENTED = "CANDIDATE_CONDITIONS_UNDOCUMENTED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNRESOLVED_INPUT = "UNRESOLVED_INPUT"
    PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"


class ApplicabilityResult(BaseModel):
    product_id: str
    product_family: str | None = None
    status: ApplicabilityStatus
    checks: list[ApplicabilityCheck] = Field(default_factory=list)
    missing_manufacturer_data: list[str] = Field(default_factory=list)
    missing_mep_data: list[str] = Field(default_factory=list)


def _in_range(v: float, r: Range) -> bool:
    return (r.min is None or v >= r.min) and (r.max is None or v <= r.max)


def evaluate_applicability(product: ManufacturerProduct, duct: DuctDescriptor) -> ApplicabilityResult:
    app = product.applicability
    checks: list[ApplicabilityCheck] = []
    miss_mep: list[str] = []
    miss_mfr: list[str] = []

    def cited_check(name: str, doc: Cited | None, mep_val: str | None, ok, why_fail: str, mep_basis: str):
        if doc is None:
            miss_mfr.append(name)
            checks.append(ApplicabilityCheck(name=name, outcome=CheckOutcome.UNDOCUMENTED,
                                             detail=f"manufacturer documentation states no {name}"))
            return
        if mep_val is None:
            miss_mep.append(name)
            checks.append(ApplicabilityCheck(name=name, outcome=CheckOutcome.UNKNOWN_MEP, manufacturer_source=doc.source,
                                             detail=f"documented: {doc.value}; MEP value unknown", mep_basis=mep_basis))
            return
        passed = ok(doc.value)
        checks.append(ApplicabilityCheck(
            name=name, outcome=CheckOutcome.PASS if passed else CheckOutcome.FAIL, manufacturer_source=doc.source,
            detail=f"documented: {doc.value}; duct: {mep_val}" + ("" if passed else f" - {why_fail}"), mep_basis=mep_basis))

    cited_check("mep_domain", app.mep_domain, duct.domain, lambda v: v == duct.domain,
                "product is documented for ducts only", f"domain from IFC class/type: {duct.domain}")
    shape = None if duct.shape == DuctShape.UNKNOWN else duct.shape.value
    cited_check("duct_shape", app.duct_shape, shape, lambda v: v == duct.shape.value,
                "documented use is the other duct shape", "shape from IFC width+height / diameter")
    if duct.shape == DuctShape.RECTANGULAR:
        for nm, rng, val in (("width_range_mm", app.width_range_mm, duct.width_mm), ("height_range_mm", app.height_range_mm, duct.height_mm)):
            cited_check(nm, rng, None if val is None else f"{val.value} mm", lambda r, v=val: _in_range(v.value, r),
                        "outside documented range", val.origin if val else "no size in IFC")
    elif duct.shape == DuctShape.ROUND:
        val = duct.diameter_mm
        cited_check("diameter_range_mm", app.diameter_range_mm, None if val is None else f"{val.value} mm",
                    lambda r, v=val: _in_range(v.value, r), "outside documented range", val.origin if val else "no size in IFC")
    else:
        miss_mep.append("duct size (width+height or diameter)")
    if app.orientation is None:
        miss_mfr.append("orientation limits")
        checks.append(ApplicabilityCheck(name="orientation", outcome=CheckOutcome.UNDOCUMENTED,
                                         detail="manufacturer documentation states no orientation limit"))
    # Size ranges for the bracket are not documented -> reported through the generic path above for round/rect.
    if app.width_range_mm is None and app.diameter_range_mm is None and "width_range_mm" not in miss_mfr:
        miss_mfr.append("permitted duct size range")
    miss_mfr = list(dict.fromkeys(miss_mfr))

    if any(c.outcome == CheckOutcome.FAIL for c in checks):
        status = ApplicabilityStatus.NOT_APPLICABLE
    elif miss_mep:
        status = ApplicabilityStatus.UNRESOLVED_INPUT
    elif miss_mfr:
        status = ApplicabilityStatus.CANDIDATE_CONDITIONS_UNDOCUMENTED
    else:
        status = ApplicabilityStatus.APPLICABLE_DOCUMENTED
    return ApplicabilityResult(product_id=product.product_id, product_family=product.product_family, status=status,
                               checks=checks, missing_manufacturer_data=miss_mfr, missing_mep_data=miss_mep)


# --------------------------------------------------------------------------------------------- duct mass lookup
class MassLookupStatus(StrEnum):
    EXACT = "EXACT"
    SIZE_NOT_TABULATED = "SIZE_NOT_TABULATED"  # no interpolation is ever performed
    OUT_OF_TABLE_RANGE = "OUT_OF_TABLE_RANGE"
    UNKNOWN_SIZE = "UNKNOWN_SIZE"


class MassValue(BaseModel):
    variant: str  # non-insulated | insulated
    kg_per_m: float
    b_mm: int
    h_mm: int
    source: EngineeringSource


class MassLookup(BaseModel):
    status: MassLookupStatus
    requested_b_mm: float | None = None
    requested_h_mm: float | None = None
    values: list[MassValue] = Field(default_factory=list)  # both variants; which applies depends on insulation (unknown)
    documented_neighbours_mm: list[tuple[int, int]] = Field(default_factory=list)  # nearest tabulated sizes, NOT interpolated
    note: str = ""


def lookup_duct_mass(rules, width_mm: float | None, height_mm: float | None, tol_mm: float = 0.5) -> MassLookup:
    from .models import RuleType

    if width_mm is None or height_mm is None:
        return MassLookup(status=MassLookupStatus.UNKNOWN_SIZE, note="duct size unknown")
    b, h = sorted((width_mm, height_mm))
    out = MassLookup(status=MassLookupStatus.SIZE_NOT_TABULATED, requested_b_mm=b, requested_h_mm=h)
    for r in rules:
        if r.rule_type != RuleType.DUCT_MASS_PER_LENGTH or not r.table:
            continue
        cells = r.table["cells"]
        sizes = sorted({c["B_mm"] for c in cells} | {c["H_mm"] for c in cells})
        if b < sizes[0] - tol_mm or h > sizes[-1] + tol_mm:
            out.status = MassLookupStatus.OUT_OF_TABLE_RANGE
            continue
        hit = next((c for c in cells if abs(c["B_mm"] - b) <= tol_mm and abs(c["H_mm"] - h) <= tol_mm), None)
        if hit:
            out.status = MassLookupStatus.EXACT
            out.values.append(MassValue(variant=r.table["variant"], kg_per_m=hit["kg_per_m"], b_mm=hit["B_mm"], h_mm=hit["H_mm"],
                                        source=r.engineering_source))
        else:
            lo = max((s for s in sizes if s <= b), default=None), max((s for s in sizes if s <= h), default=None)
            hi = min((s for s in sizes if s >= b), default=None), min((s for s in sizes if s >= h), default=None)
            out.documented_neighbours_mm = [(lo[0], lo[1]), (hi[0], hi[1])]
    if out.status == MassLookupStatus.SIZE_NOT_TABULATED:
        out.note = "requested size is not a tabulated size; the manufacturer table is not interpolated"
    return out
