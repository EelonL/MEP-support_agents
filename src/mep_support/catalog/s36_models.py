"""Sprint 3.6 models: ETS NORD installation statements, Finnish spacing sources, Dahl identities, load cases, design case, gate."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field

from .authority import SourceAuthority
from .models import EngineeringSource, VerificationStatus


# ------------------------------------------------------------------------------------------ duct systems and ETS NORD
class DuctSystem(StrEnum):
    """What kind of duct a statement or a duct is. A rule for one value never applies to another."""

    NORDSMOKE_RECTANGULAR = "NORDSMOKE_RECTANGULAR"  # smoke-control rectangular ducts
    NORDSMOKE_ROUND = "NORDSMOKE_ROUND"
    NORDDUCT_ROUND = "NORDDUCT_ROUND"  # normal ventilation, spiral round
    NORDRECT_RECTANGULAR = "NORDRECT_RECTANGULAR"  # normal ventilation, rectangular
    NORMAL_VENTILATION_RECTANGULAR = "NORMAL_VENTILATION_RECTANGULAR"  # a duct in the model whose product system is not stated
    UNKNOWN = "UNKNOWN"


class StatementKind(StrEnum):
    MAX_SUPPORT_SPACING = "MAX_SUPPORT_SPACING"
    HANGER_DISTANCE_FROM_JOINT = "HANGER_DISTANCE_FROM_JOINT"
    JOINTS_BETWEEN_SUPPORTS = "JOINTS_BETWEEN_SUPPORTS"
    SUPPORT_SAFETY_FACTOR = "SUPPORT_SAFETY_FACTOR"
    SUPPORT_HARDWARE = "SUPPORT_HARDWARE"
    COMPENSATOR_RULE = "COMPENSATOR_RULE"
    FIGURE_LABEL = "FIGURE_LABEL"  # a number printed in a drawing whose meaning the text does not define
    MATERIAL_THICKNESS = "MATERIAL_THICKNESS"
    NO_SPACING_STATEMENT = "NO_SPACING_STATEMENT"  # negative finding for a system


class InstallationStatement(BaseModel):
    statement_id: str
    applicable_system: DuctSystem
    kind: StatementKind
    text_original: str  # verbatim (Finnish)
    value: float | None = None
    original_unit: str | None = None
    normalized_value: float | None = None
    normalized_unit: str | None = None
    usable_as_rule: bool = True  # False for figure labels / negative findings
    interpretation_note: str = ""
    authority: SourceAuthority = SourceAuthority.MANUFACTURER_DOCUMENT
    source: EngineeringSource


class SystemMatch(StrEnum):
    MATCH = "MATCH"
    NO_MATCH = "NO_MATCH"
    CONDITIONAL_PRODUCT_SYSTEM_UNKNOWN = "CONDITIONAL_PRODUCT_SYSTEM_UNKNOWN"  # model duct does not say whose duct system it is


class StatementApplicability(BaseModel):
    statement_id: str
    applicable_system: DuctSystem
    duct_system: DuctSystem
    match: SystemMatch
    reason: str


# ------------------------------------------------------------------------------------------ spacing sources
class SourceValidity(StrEnum):
    CURRENT = "CURRENT"
    SUPERSEDED = "SUPERSEDED"
    SECONDARY_REPORT_OF_SUPERSEDED = "SECONDARY_REPORT_OF_SUPERSEDED"
    UNKNOWN = "UNKNOWN"


class Accessibility(StrEnum):
    FULL_TEXT_PUBLIC = "FULL_TEXT_PUBLIC"
    METADATA_ONLY = "METADATA_ONLY"  # card/standard exists and is described; content paywalled
    SECONDARY_REPORT = "SECONDARY_REPORT"  # a third party quotes the value


class SpacingSourceRecord(BaseModel):
    source_id: str
    title: str
    issuer: str
    authority: SourceAuthority
    published: str | None = None
    replaced_on: str | None = None
    replaced_by: str | None = None
    validity: SourceValidity
    accessibility: Accessibility
    applies_to_rectangular_ventilation_ducts: bool | None = None  # None = could not be established
    applies_to_duct_system: DuctSystem | None = None
    role: str = ""
    spacing_range_m: tuple[float, float] | None = None  # only when a value is actually accessible (possibly secondary)
    original_unit: str | None = None
    note: str = ""
    url: str | None = None
    source: EngineeringSource
    retrieval_date: date | None = None


class SpacingAvailability(StrEnum):
    CURRENT_VALUE_ACCESSIBLE = "CURRENT_VALUE_ACCESSIBLE"
    ONLY_SUPERSEDED_SECONDARY_VALUE = "ONLY_SUPERSEDED_SECONDARY_VALUE"
    KNOWN_TO_EXIST_NOT_ACCESSIBLE = "KNOWN_TO_EXIST_NOT_ACCESSIBLE"
    NONE = "NONE"


# ------------------------------------------------------------------------------------------ Dahl identity
class FinnishProductIdentity(BaseModel):
    distributor: str = "Dahl"
    lvi_number: str
    pika_code: str | None = None
    manufacturer_id: str
    manufacturer_article: str
    product_name: str
    specification: str | None = None
    document_id: str
    page: int | None = None
    product_url: str | None = None
    retrieval_date: date
    authority: SourceAuthority = SourceAuthority.DISTRIBUTOR_CATALOG
    corroborated_by: list[str] = Field(default_factory=list)  # other independent documents that print the same pair
    source: EngineeringSource
    note: str = ""


class ProductCrossRef(BaseModel):
    identity: FinnishProductIdentity
    manufacturer_product_id: str  # key in the manufacturer repository
    manufacturer_catalogue_name: str | None = None
    status: str  # CONFIRMED_BY_DOCUMENTS | SINGLE_SOURCE | CONFLICT
    verification_status: VerificationStatus = VerificationStatus.MACHINE_EXTRACTED
    engineering_authority_note: str = "identity only; the distributor is not an authority for capacity, geometry or load cases"


# ------------------------------------------------------------------------------------------ load cases
class LoadCaseId(StrEnum):
    LC1_CENTRAL_POINT = "LC1_CENTRAL_POINT"
    LC2_TWO_POINT_LOADS = "LC2_TWO_POINT_LOADS"
    LC3_UNIFORM = "LC3_UNIFORM"
    UNKNOWN = "UNKNOWN"


class LoadMeaning(StrEnum):
    PER_POINT_LOAD = "PER_POINT_LOAD"
    TOTAL_LOAD = "TOTAL_LOAD"


class LoadCaseDefinition(BaseModel):
    load_case: LoadCaseId
    manufacturer_label: str  # "Load case 1"
    description: str
    load_positions_fraction_of_span: list[float] | None  # None = uniformly distributed over the whole span
    load_meaning: LoadMeaning
    meaning_basis: str  # how the per-point/total reading was established
    source: EngineeringSource
    consistency_check: dict = Field(default_factory=dict)


class MappingStatus(StrEnum):
    DOCUMENTED = "DOCUMENTED"  # the manufacturer states which load case a given application corresponds to
    EXPERIMENTAL_CONSERVATIVE = "EXPERIMENTAL_CONSERVATIVE"  # researcher's mechanics argument, not manufacturer data
    UNMAPPED = "UNMAPPED"


class LoadCaseMapping(BaseModel):
    assembly: str
    load_case: LoadCaseId
    status: MappingStatus
    basis: str


# ------------------------------------------------------------------------------------------ readiness gate
class Gate36(StrEnum):
    READY_FOR_PLACEMENT = "READY_FOR_PLACEMENT"
    READY_FOR_PLACEMENT_WITH_UNVERIFIED_VALUES = "READY_FOR_PLACEMENT_WITH_UNVERIFIED_VALUES"
    BLOCKED_BY_SPACING = "BLOCKED_BY_SPACING"
    BLOCKED_BY_ASSEMBLY = "BLOCKED_BY_ASSEMBLY"
    BLOCKED_BY_CAPACITY = "BLOCKED_BY_CAPACITY"
    BLOCKED_BY_GEOMETRY = "BLOCKED_BY_GEOMETRY"
    NOT_READY = "NOT_READY"


class GateRequirement(BaseModel):
    name: str
    met: bool
    detail: str
    unverified: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)


class GateResult(BaseModel):
    classification: Gate36
    requirements: list[GateRequirement]
    blockers: list[str]  # every unmet requirement, in precedence order
    unverified_dependencies: list[str]
    note_not_required: str = ("structural anchor capacity is not required by this gate; the next sprint may only end a support at a "
                              "GEOMETRIC_HOST_CANDIDATE and must not claim an ENGINEERED_FIXING_HOST")
    explanation: str


# ------------------------------------------------------------------------------------------ design case
class DesignCase(BaseModel):
    """One real Eng-HVAC duct with every piece of evidence the next sprint would need. No support is placed."""

    ifc_guid: str
    ifc_class: str
    element_uid: str
    name: str | None = None
    dimensions: dict
    duct_system: DuctSystem
    system: dict  # IFC-sourced strings, with property paths
    run_context: dict
    host_candidates: list[dict]  # GEOMETRIC_HOST_CANDIDATE only
    ets_nord_evidence: list[StatementApplicability]
    spacing_evidence: dict
    duct_mass: dict
    candidate_support_system: dict
    fischer_engineering_evidence: dict
    fischer_geometry_evidence: dict
    dahl_identities: list[dict]
    load_case_mapping: LoadCaseMapping
    calculations: list[dict] = Field(default_factory=list)
    gate: GateResult | None = None
    statement: str = "No support is placed, counted or anchored; this is an evidence collection for one duct."
