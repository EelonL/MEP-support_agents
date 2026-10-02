"""Inspection report (Sprint 1): a plain, JSON-serialisable summary of an extraction."""

from __future__ import annotations

from collections import Counter, defaultdict

from pydantic import BaseModel, Field

from ..domain import (
    Assumption,
    ElementCategory,
    ExtractionResult,
    GeometryFailure,
    GeometryStatus,
    GeoreferenceInfo,
    MepElement,
    StoreyInfo,
    StructuralSummary,
    SystemInfo,
    UnitInfo,
)
from .classes import REQUIRED_MEP_CLASSES


class MissingDataRow(BaseModel):
    ifc_class: str
    count: int
    missing: dict[str, int]


class InspectionReport(BaseModel):
    model_id: str
    path: str
    schema_name: str
    units: UnitInfo
    coordinate_system: str
    georeference: GeoreferenceInfo
    product_class_counts: dict[str, int]
    mep_class_counts: dict[str, int]  # exact classes of extracted flow elements + required classes (0 if absent)
    mep_category_counts: dict[str, int]
    spatial_class_counts: dict[str, int]
    structural: StructuralSummary
    systems: list[SystemInfo]
    storeys: list[StoreyInfo]
    missing_data: list[MissingDataRow]
    geometry_status_counts: dict[str, int]
    low_axis_quality_count: int
    geometry_failures: list[GeometryFailure]
    unsupported_classes: list[str]
    assumptions: list[Assumption]
    findings: list[str] = Field(default_factory=list)  # observations relevant to later support design


def build_report(result: ExtractionResult) -> InspectionReport:
    elements = result.elements
    exact = Counter(e.source.ifc_class for e in elements)
    # Exact IFC class of every extracted flow element; the classes named in the brief are
    # always listed (0 when absent). IfcDistributionSystem is a group, counted from systems.
    mep_counts = {c: exact.get(c, 0) for c in REQUIRED_MEP_CLASSES}
    mep_counts.update(exact)
    mep_counts["IfcDistributionSystem"] = sum(1 for s in result.systems if s.ref.ifc_class == "IfcDistributionSystem")

    report = InspectionReport(
        model_id=result.model_id,
        path=result.path,
        schema_name=result.schema_name,
        units=result.units,
        coordinate_system=result.coordinate_system,
        georeference=result.georeference,
        product_class_counts=result.product_class_counts,
        mep_class_counts=dict(sorted(mep_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        mep_category_counts=dict(Counter(e.category.value for e in elements)),
        spatial_class_counts=result.spatial_class_counts,
        structural=result.structural,
        systems=result.systems,
        storeys=result.storeys,
        missing_data=_missing_data(elements),
        geometry_status_counts=dict(Counter(e.derived.status.value for e in elements)),
        low_axis_quality_count=sum(1 for e in elements if e.derived.axis_quality == "LOW"),
        geometry_failures=result.geometry_failures,
        unsupported_classes=result.unsupported_classes,
        assumptions=result.assumptions,
    )
    report.findings = _findings(result, report)
    return report


def _missing_data(elements: list[MepElement]) -> list[MissingDataRow]:
    groups: dict[str, list[MepElement]] = defaultdict(list)
    for e in elements:
        groups[e.source.ifc_class].append(e)
    rows = []
    for cls, items in sorted(groups.items()):
        missing: Counter[str] = Counter()
        for e in items:
            s = e.source
            if not s.name:
                missing["name"] += 1
            if s.predefined_type in (None, "NOTDEFINED"):
                missing["predefined_type"] += 1
            if not s.systems:
                missing["system"] += 1
            if s.storey_guid is None:
                missing["storey"] += 1
            if not s.ports:
                missing["ports"] += 1
            if e.derived.status != GeometryStatus.OK:
                missing["geometry"] += 1
            if e.category == ElementCategory.SEGMENT:
                if s.dimensions.diameter is None and s.dimensions.width is None:
                    missing["cross_section_dimensions"] += 1
                if s.dimensions.ifc_length is None:
                    missing["ifc_length_quantity"] += 1
        rows.append(MissingDataRow(ifc_class=cls, count=len(items), missing=dict(missing)))
    return rows


def _findings(result: ExtractionResult, report: InspectionReport) -> list[str]:
    """Plain-language observations that affect later automated support design."""
    out: list[str] = []
    elements = result.elements
    n = len(elements)
    if n == 0:
        out.append("No IfcDistributionFlowElement instances: this file has no MEP content.")
    if sum(report.structural.class_counts.values()) == 0:
        out.append(
            "No IfcSlab/IfcBeam/IfcWall/IfcColumn in this file: supports cannot be anchored to structure "
            "without an additional architecture/structure IFC."
        )
    if n and all(len(e.source.ports) == 0 for e in elements):
        out.append("No IfcDistributionPort on any element: IFC connectivity is unavailable, topology will be geometric only.")
    elif n:
        with_ports = sum(1 for e in elements if e.source.ports)
        connected = sum(1 for e in elements if any(p.connected_port_guids for p in e.source.ports))
        out.append(f"{with_ports}/{n} elements have ports; {connected} have at least one IfcRelConnectsPorts link.")
    if report.low_axis_quality_count:
        out.append(f"{report.low_axis_quality_count} linear elements have an uncertain axis (short vs. cross-section).")
    if result.georeference.has_map_conversion:
        out.append("IfcMapConversion present (not applied); combining models needs an explicit coordinate decision.")
    segs = [e for e in elements if e.category == ElementCategory.SEGMENT]
    if segs:
        no_dim = sum(1 for e in segs if e.source.dimensions.diameter is None and e.source.dimensions.width is None)
        if no_dim:
            out.append(f"{no_dim}/{len(segs)} segments have no IFC cross-section dimension; sizes would be unknown for load/catalogue steps.")
        no_sys = sum(1 for e in segs if not e.source.systems)
        if no_sys:
            out.append(f"{no_sys}/{len(segs)} segments are not assigned to any system.")
    if result.unsupported_classes:
        out.append(f"Schema {result.schema_name} lacks classes: {', '.join(result.unsupported_classes)}.")
    return out
