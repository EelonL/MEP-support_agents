"""Manufacturer knowledge models (Sprint 3).

Design rules (see docs/MANUFACTURER_LAYER_DESIGN.md):

* Engineering provenance (``EngineeringSource``: where a *number or statement* comes from) and geometry provenance
  (``GeometrySource``: where a *shape* comes from) are separate types and never share a field.
* Every engineering value is ``Cited`` and keeps its source. A value that is not documented is ``None`` - there is no
  default, no interpolation and no "typical" value anywhere in this package.
* Verification is explicit and never promoted automatically: ``MACHINE_EXTRACTED`` stays that way until a person
  records ``MANUAL_VERIFIED`` in the data file.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel, Field, model_validator

T = TypeVar("T")


# ---------------------------------------------------------------------------------------------- provenance
class VerificationStatus(StrEnum):
    MANUAL_VERIFIED = "MANUAL_VERIFIED"  # a person compared the value with the source document
    MACHINE_EXTRACTED = "MACHINE_EXTRACTED"  # parsed from the document by code; not checked by a person
    MACHINE_EXTRACTED_VERIFIED = "MACHINE_EXTRACTED_VERIFIED"  # machine extraction later confirmed by a person
    UNKNOWN = "UNKNOWN"  # origin cannot be tied to a primary document we hold


class ExtractionMethod(StrEnum):
    PDF_TEXT_PARSE = "PDF_TEXT_PARSE"  # deterministic parse of the PDF text layer (code in catalog/ingest_walraven.py)
    MANUAL_ENTRY = "MANUAL_ENTRY"  # typed in by a person from the document
    SECONDARY_WEB_SUMMARY = "SECONDARY_WEB_SUMMARY"  # seen only in a web-search summary of a page we could not fetch
    DESIGNATION = "DESIGNATION"  # implied by a standard designation in the document (e.g. "M10")
    NOT_DOCUMENTED = "NOT_DOCUMENTED"  # negative finding: searched documents do not contain it


class EngineeringSourceType(StrEnum):
    MANUFACTURER_DOCUMENT = "MANUFACTURER_DOCUMENT"
    STANDARD = "STANDARD"  # reserved: a cited standard clause (none used in Sprint 3)
    ASSUMPTION = "ASSUMPTION"  # reserved: explicit assumption (none allowed to drive a result in Sprint 3)


class EngineeringSource(BaseModel):
    type: EngineeringSourceType = EngineeringSourceType.MANUFACTURER_DOCUMENT
    manufacturer_id: str
    document_id: str  # key into the source manifest
    page: int | None = None
    table: str | None = None  # table / section / product-listing heading
    locator: str | None = None  # free-text position, e.g. "row 'Type L'"
    quote: str | None = None  # verbatim excerpt, kept short
    extraction_method: ExtractionMethod
    verification_status: VerificationStatus = VerificationStatus.MACHINE_EXTRACTED


class Cited(BaseModel, Generic[T]):
    """A manufacturer value with its engineering source. Unit is mandatory for numbers."""

    value: T
    unit: str | None = None
    source: EngineeringSource

    @property
    def verification(self) -> VerificationStatus:
        return self.source.verification_status


class GeometrySourceType(StrEnum):  # in priority order, highest first
    MANUFACTURER_IFC = "MANUFACTURER_IFC"
    MANUFACTURER_BIM_CAD = "MANUFACTURER_BIM_CAD"
    PARAMETRIC_GENERATED = "PARAMETRIC_GENERATED"
    SIMPLIFIED_PROXY = "SIMPLIFIED_PROXY"


GEOMETRY_PRIORITY: tuple[GeometrySourceType, ...] = tuple(GeometrySourceType)


class GeometrySource(BaseModel):
    type: GeometrySourceType
    source_file: str | None = None  # manufacturer file (IFC/STEP/...) when one exists
    file_format: str | None = None
    source_units: str | None = None
    transformation: str | None = None  # applied transform (units scale, axis change) - empty = none
    product_id: str | None = None  # id inside the manufacturer file
    generator: str | None = None  # PARAMETRIC_GENERATED / SIMPLIFIED_PROXY: generator id + version
    parameter_sources: dict[str, EngineeringSource] = Field(default_factory=dict)  # one per geometry parameter
    non_manufacturing: bool = False  # True for proxies and anything not equal to the manufacturer's geometry
    notes: str | None = None


# ---------------------------------------------------------------------------------------------- documents
class LicenceStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    NOT_REDISTRIBUTABLE = "NOT_REDISTRIBUTABLE"  # default for manufacturer catalogues: reference only
    REDISTRIBUTABLE = "REDISTRIBUTABLE"


class Manufacturer(BaseModel):
    manufacturer_id: str
    name: str
    website: str | None = None
    notes: str | None = None


class ManufacturerDocument(BaseModel):
    """One entry of the source manifest (data/manufacturers/<id>/manifest.json)."""

    document_id: str
    manufacturer_id: str
    title: str
    document_type: str  # DATASHEET | BROCHURE | CATALOGUE | BIM_OBJECT | CAD_FILE | WEB_PAGE
    source_url: str
    retrieval_date: date
    version_date: str | None = None  # as printed on the document, e.g. "03/2025"
    local_filename: str | None = None  # relative to data/manufacturers/<id>/documents; None = not held locally
    licence_status: LicenceStatus = LicenceStatus.UNKNOWN
    licence_note: str | None = None
    sha256: str | None = None
    acquisition_status: str = "ACQUIRED"  # ACQUIRED | BLOCKED | NOT_ATTEMPTED
    notes: str | None = None


# ---------------------------------------------------------------------------------------------- applicability
class Range(BaseModel):
    min: float | None = None
    max: float | None = None
    unit: str = "mm"


class ProductApplicability(BaseModel):
    """What the manufacturer documentation says about where a product may be used.

    Each field is ``None`` when the documentation is silent - NOT "unrestricted".
    """

    mep_domain: Cited[str] | None = None  # "DUCT"
    duct_shape: Cited[str] | None = None  # "RECTANGULAR" | "ROUND"
    width_range_mm: Cited[Range] | None = None
    height_range_mm: Cited[Range] | None = None
    diameter_range_mm: Cited[Range] | None = None
    orientation: Cited[str] | None = None  # documented orientation limits, if any
    documented_statements: list[Cited[str]] = Field(default_factory=list)  # verbatim claims, e.g. "for fixing of rectangular air ducts"


class RuleType(StrEnum):
    MAX_SUPPORT_SPACING = "MAX_SUPPORT_SPACING"
    MAX_ALLOWED_LOAD = "MAX_ALLOWED_LOAD"  # Fa,z of a product
    DUCT_MASS_PER_LENGTH = "DUCT_MASS_PER_LENGTH"  # tabulated duct weight, kg/m
    FIXING_REQUIREMENT = "FIXING_REQUIREMENT"
    COMPATIBILITY = "COMPATIBILITY"


class RuleStatus(StrEnum):
    DOCUMENTED = "DOCUMENTED"  # the value is in a document we hold
    NOT_DOCUMENTED = "NOT_DOCUMENTED"  # searched, not found: the rule exists as a recorded gap, value is None


class ManufacturerRule(BaseModel):
    rule_id: str
    manufacturer_id: str
    rule_type: RuleType
    status: RuleStatus
    applicability: ProductApplicability = Field(default_factory=ProductApplicability)
    product_ids: list[str] = Field(default_factory=list)  # products the rule is about (article numbers)
    value: float | None = None
    unit: str | None = None
    table: dict[str, object] | None = None  # structured table values (e.g. duct mass by B x H)
    engineering_source: EngineeringSource
    description: str = ""

    @model_validator(mode="after")
    def _undocumented_rules_carry_no_value(self):
        if self.status == RuleStatus.NOT_DOCUMENTED and (self.value is not None or self.table is not None):
            raise ValueError("a NOT_DOCUMENTED rule must not carry a value")
        if self.status == RuleStatus.DOCUMENTED and self.value is None and self.table is None:
            raise ValueError("a DOCUMENTED rule needs a value or a table")
        return self


# ---------------------------------------------------------------------------------------------- geometry
class GeometryParameter(BaseModel):
    name: str
    value: float
    unit: str = "mm"
    source: EngineeringSource  # engineering provenance of this dimension (NOT of the shape)


class ProductGeometry(BaseModel):
    """A resolved shape: triangle mesh in millimetres in the product's local frame, plus its provenance."""

    product_id: str
    component_id: str | None = None
    geometry_source: GeometrySource
    parameters: dict[str, GeometryParameter] = Field(default_factory=dict)
    vertices_mm: list[tuple[float, float, float]] = Field(default_factory=list)
    faces: list[tuple[int, int, int]] = Field(default_factory=list)
    key_dimensions_mm: dict[str, float] = Field(default_factory=dict)
    label: str = ""  # human-readable, e.g. "SIMPLIFIED PROXY - NOT MANUFACTURING GEOMETRY"


# ---------------------------------------------------------------------------------------------- products
class ProductComponent(BaseModel):
    component_id: str  # article number as printed by the manufacturer
    manufacturer_id: str
    product_family: str
    name: str
    kind: str  # BRACKET | THREADED_ROD | RAIL | CONNECTOR | ANCHOR | ...
    properties: dict[str, Cited[float | str]] = Field(default_factory=dict)  # thread, Fa,z, section, ... (all cited)
    geometry_dimensions: dict[str, GeometryParameter] = Field(default_factory=dict)  # documented dimensions usable for shapes


class ManufacturerProduct(BaseModel):
    """A purchasable article. For single-article products ``components`` is empty and the article is the component."""

    product_id: str  # article number
    manufacturer_id: str
    product_family: str
    name: str
    component: ProductComponent
    applicability: ProductApplicability = Field(default_factory=ProductApplicability)
    max_allowed_load_n: Cited[float] | None = None  # Fa,z, only if documented


class AssemblyRelation(BaseModel):
    parent_id: str
    child_id: str
    quantity: Cited[float] | None = None  # None = quantity not documented (never defaulted)
    role: str  # e.g. "suspension rod for bracket"
    relation_source: EngineeringSource | None = None  # where the combination is documented; None = not documented


class ProductAssembly(BaseModel):
    """A support as an assembly of components. Composition is only what documentation supports."""

    assembly_id: str
    manufacturer_id: str
    product_family: str
    description: str
    components: list[ProductComponent] = Field(default_factory=list)
    relations: list[AssemblyRelation] = Field(default_factory=list)
    undocumented: list[str] = Field(default_factory=list)  # parts a real support needs but the documents do not specify
