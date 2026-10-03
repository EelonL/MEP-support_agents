"""Pydantic domain models for extracted MEP data.

The models keep three layers strictly apart:

SOURCE DATA   what the IFC file states            (``ElementSource``)
DERIVED DATA  what deterministic code computed    (``DerivedGeometry``)
ASSUMPTIONS   what we assumed without data        (``Assumption``)

All lengths are metres in the documented model coordinate system (see
``docs/ASSUMPTIONS.md``).
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .provenance import Provenance, Sourced, Vec3


class ElementCategory(StrEnum):
    SEGMENT = "SEGMENT"  # linear: IfcPipeSegment, IfcDuctSegment, IfcCableCarrierSegment, ...
    FITTING = "FITTING"
    TERMINAL = "TERMINAL"
    CONTROLLER = "CONTROLLER"
    EQUIPMENT = "EQUIPMENT"  # other IfcDistributionFlowElement (pumps, fans, tanks, ...)


class Domain(StrEnum):
    PIPE = "PIPE"
    DUCT = "DUCT"
    CABLE = "CABLE"


class GeometryStatus(StrEnum):
    OK = "OK"
    NO_REPRESENTATION = "NO_REPRESENTATION"  # element has no geometry in the file
    FAILED = "FAILED"  # IfcOpenShell raised / returned nothing
    DEGENERATE = "DEGENERATE"  # mesh produced but unusable (zero length etc.)


class Assumption(BaseModel):
    key: str
    statement: str
    provenance: Provenance = Provenance.ASSUMPTION
    affects: str = ""


# --------------------------------------------------------------------------
# SOURCE DATA
# --------------------------------------------------------------------------
class SystemRef(BaseModel):
    guid: str
    name: str | None = None
    long_name: str | None = None
    ifc_class: str
    predefined_type: str | None = None


class PortInfo(BaseModel):
    guid: str
    name: str | None = None
    flow_direction: str | None = None
    system_type: str | None = None
    position: Sourced[Vec3] | None = None  # from the port's IfcLocalPlacement chain
    connected_port_guids: list[str] = Field(default_factory=list)  # IfcRelConnectsPorts


class Dimensions(BaseModel):
    """Dimensions found in the IFC (property sets, quantities, profile).

    ``diameter`` / ``width`` / ``height`` are the *selected* values; ``origin`` on each
    says which IFC attribute was used. ``candidates`` keeps every value found so the
    selection can be audited. Nothing here is ever defaulted.
    """

    diameter: Sourced[float] | None = None
    width: Sourced[float] | None = None
    height: Sourced[float] | None = None
    ifc_length: Sourced[float] | None = None  # length stated in IFC (Qto), not measured
    candidates: dict[str, Sourced[float]] = Field(default_factory=dict)
    # Length-like properties typed as plain IfcReal: the IFC declares no unit, so they are NOT converted unless
    # the unit is later established from the geometry (see ifc/dimensions.py). Raw value, unit=None.
    untyped_candidates: dict[str, Sourced[float]] = Field(default_factory=dict)
    # Values read from the IFC but contradicted by the measured geometry (e.g. a plan-view profile whose X side is
    # the duct length). Kept for audit; never selected as diameter/width/height.
    rejected_candidates: dict[str, Sourced[float]] = Field(default_factory=dict)


class ElementSource(BaseModel):
    guid: str
    step_id: int
    ifc_class: str
    name: str | None = None
    object_type: str | None = None
    predefined_type: str | None = None
    tag: str | None = None
    type_name: str | None = None
    storey_guid: str | None = None
    storey_name: str | None = None
    systems: list[SystemRef] = Field(default_factory=list)
    dimensions: Dimensions = Field(default_factory=Dimensions)
    ports: list[PortInfo] = Field(default_factory=list)
    connected_element_guids: list[str] = Field(default_factory=list)  # IfcRelConnectsElements


# --------------------------------------------------------------------------
# DERIVED DATA
# --------------------------------------------------------------------------
class DerivedGeometry(BaseModel):
    status: GeometryStatus
    message: str | None = None
    n_vertices: int | None = None
    centroid: Sourced[Vec3] | None = None
    bbox_min: Sourced[Vec3] | None = None
    bbox_max: Sourced[Vec3] | None = None
    # Linear elements only:
    start: Sourced[Vec3] | None = None
    end: Sourced[Vec3] | None = None
    length: Sourced[float] | None = None
    orientation: Sourced[Vec3] | None = None  # unit vector start->end (sign canonical, NOT flow direction)
    cross_section: Sourced[tuple[float, float]] | None = None  # measured extents perpendicular to axis
    axis_quality: str | None = None  # "HIGH" | "LOW" (LOW = elongation too small to trust the axis)
    axis_method: str | None = None  # "IFC_EXTRUSION" (axis stated by the IFC extrusion) | "MESH_PCA"


class MepElement(BaseModel):
    model_id: str
    source: ElementSource
    category: ElementCategory
    domain: Sourced[Domain] | None = None  # derived from IFC class name; None if unknown
    derived: DerivedGeometry
    assumptions: list[Assumption] = Field(default_factory=list)

    @property
    def uid(self) -> str:
        return f"{self.model_id}:{self.source.guid}"

    @property
    def is_linear(self) -> bool:
        return self.category == ElementCategory.SEGMENT


# --------------------------------------------------------------------------
# MODEL-LEVEL CONTEXT
# --------------------------------------------------------------------------
class UnitInfo(BaseModel):
    length_unit: str  # e.g. "MILLIMETRE"
    scale_to_metre: float
    provenance: Provenance
    origin: str


class StoreyInfo(BaseModel):
    guid: str
    name: str | None = None
    elevation_m: Sourced[float] | None = None
    mep_element_count: int = 0


class SystemInfo(BaseModel):
    ref: SystemRef
    member_count: int = 0


class StructuralSummary(BaseModel):
    """Counts only. Structural geometry is not extracted until a later sprint."""

    class_counts: dict[str, int] = Field(default_factory=dict)
    with_representation: dict[str, int] = Field(default_factory=dict)
    with_storey: dict[str, int] = Field(default_factory=dict)


class GeoreferenceInfo(BaseModel):
    has_map_conversion: bool = False
    has_site_placement_offset: bool = False
    note: str = ""


class GeometryFailure(BaseModel):
    guid: str
    ifc_class: str
    name: str | None = None
    status: GeometryStatus
    message: str | None = None


class ExtractionResult(BaseModel):
    model_id: str
    path: str
    schema_name: str
    units: UnitInfo
    coordinate_system: str
    elements: list[MepElement] = Field(default_factory=list)
    systems: list[SystemInfo] = Field(default_factory=list)
    storeys: list[StoreyInfo] = Field(default_factory=list)
    product_class_counts: dict[str, int] = Field(default_factory=dict)
    spatial_class_counts: dict[str, int] = Field(default_factory=dict)
    structural: StructuralSummary = Field(default_factory=StructuralSummary)
    georeference: GeoreferenceInfo = Field(default_factory=GeoreferenceInfo)
    geometry_failures: list[GeometryFailure] = Field(default_factory=list)
    unsupported_classes: list[str] = Field(default_factory=list)  # requested classes absent from the schema
    assumptions: list[Assumption] = Field(default_factory=list)
