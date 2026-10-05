"""Source-authority model (Sprint 3.6): which kind of source controls which property of a design decision.

Different authorities are never collapsed into one category. In particular a DISTRIBUTOR_CATALOG may identify a product (article
number, Finnish LVI number, name) but is never the authority for engineering capacity, load-case semantics, geometry or spacing.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class SourceAuthority(StrEnum):
    MANUFACTURER_DOCUMENT = "MANUFACTURER_DOCUMENT"  # datasheets, manuals, installation instructions, European Technical Assessments
    MANUFACTURER_PRODUCT_DATA = "MANUFACTURER_PRODUCT_DATA"  # catalogue/product-database values published by the manufacturer
    MANUFACTURER_CAD = "MANUFACTURER_CAD"  # CAD/BIM geometry published by the manufacturer
    DISTRIBUTOR_CATALOG = "DISTRIBUTOR_CATALOG"  # a reseller's catalogue (identity only)
    ENGINEERING_STANDARD = "ENGINEERING_STANDARD"  # a recognised standard
    ENGINEERING_GUIDANCE = "ENGINEERING_GUIDANCE"  # guidance cards / design guides (e.g. Finnish RT/LVI cards)
    IFC = "IFC"
    DERIVED = "DERIVED"
    EXPERIMENTAL_INPUT = "EXPERIMENTAL_INPUT"


class AuthorityError(ValueError):
    pass


class AuthorityEntry(BaseModel):
    property: str
    authority: SourceAuthority
    authority_label: str  # who, concretely
    rationale: str
    allowed_authorities: list[SourceAuthority]


A = SourceAuthority
# property -> (controlling authority, who, rationale, authorities that may *contribute* evidence for the property)
_ENTRIES = [
    ("duct_dimensions", A.IFC, "Eng-HVAC IFC (Revit export)", "the model is the design input",
     [A.IFC, A.DERIVED]),
    ("duct_installation_requirement", A.MANUFACTURER_DOCUMENT, "ETS NORD installation documents",
     "installation conditions of a duct system are the duct manufacturer's; applies only to the matching system (e.g. NORDsmoke-rect is not normal ventilation)",
     [A.MANUFACTURER_DOCUMENT]),
    ("duct_mass_per_length", A.MANUFACTURER_DOCUMENT, "Walraven 'Air Duct Dimensions and Weights' data sheet",
     "tabulated mass of rectangular ducts; cross-manufacturer data, not NORDrect-specific", [A.MANUFACTURER_DOCUMENT]),
    ("mep_support_spacing", A.ENGINEERING_GUIDANCE, "Rakennustieto RT/LVI cards (current: RT 103447)",
     "distance between consecutive duct supports is a design-guidance quantity; the numeric value must come from the current card, not a distributor",
     [A.ENGINEERING_GUIDANCE, A.ENGINEERING_STANDARD, A.MANUFACTURER_DOCUMENT]),
    ("support_member_span", A.MANUFACTURER_DOCUMENT, "Fischer load tables", "span of the channel between its own supports; never spacing",
     [A.MANUFACTURER_DOCUMENT]),
    ("channel_capacity", A.MANUFACTURER_DOCUMENT, "Fischer FUS load tables / catalogue / ETA-21/0140",
     "capacity is published by the manufacturer; a distributor never overrides it", [A.MANUFACTURER_DOCUMENT, A.MANUFACTURER_PRODUCT_DATA]),
    ("load_case_definition", A.MANUFACTURER_DOCUMENT, "Fischer load tables (load-case figure)", "geometry of each load case",
     [A.MANUFACTURER_DOCUMENT]),
    ("channel_geometry", A.MANUFACTURER_CAD, "Fischer CAD/BIM", "shape comes from manufacturer CAD when available; otherwise a labelled proxy",
     [A.MANUFACTURER_CAD, A.MANUFACTURER_DOCUMENT]),
    ("product_identifier", A.MANUFACTURER_PRODUCT_DATA, "Fischer article number", "the manufacturer defines its own article numbers",
     [A.MANUFACTURER_DOCUMENT, A.MANUFACTURER_PRODUCT_DATA, A.DISTRIBUTOR_CATALOG]),
    ("finnish_product_identifier", A.DISTRIBUTOR_CATALOG, "Dahl (LVI number)", "the LVI number is the Finnish trade identifier assigned in the distributor/LVI catalogue",
     [A.DISTRIBUTOR_CATALOG]),
    ("rod_material_and_dimensions", A.MANUFACTURER_DOCUMENT, "Fischer ETA-22/0095", "assessed material strengths and cross-section of the threaded rod",
     [A.MANUFACTURER_DOCUMENT]),
    ("structural_fixing_capacity", A.MANUFACTURER_DOCUMENT, "anchor manufacturer ETA / software", "out of the current research scope; geometry never provides it",
     [A.MANUFACTURER_DOCUMENT]),
    ("support_placement_tributary_length", A.EXPERIMENTAL_INPUT, "researcher", "until a current spacing rule is accessible it can only be an explicit experimental input",
     [A.EXPERIMENTAL_INPUT, A.ENGINEERING_GUIDANCE]),
]

AUTHORITY_MAP: dict[str, AuthorityEntry] = {
    p: AuthorityEntry(property=p, authority=a, authority_label=who, rationale=why, allowed_authorities=allowed) for p, a, who, why, allowed in _ENTRIES
}

# properties for which a distributor is NEVER an acceptable source
DISTRIBUTOR_FORBIDDEN = {"channel_capacity", "load_case_definition", "channel_geometry", "mep_support_spacing", "support_member_span",
                         "rod_material_and_dimensions", "structural_fixing_capacity", "duct_installation_requirement"}


def assert_authority(property_name: str, authority: SourceAuthority) -> None:
    """Raise AuthorityError if ``authority`` may not be used as evidence for ``property_name``."""
    entry = AUTHORITY_MAP.get(property_name)
    if entry is None:
        raise AuthorityError(f"unknown property {property_name!r}")
    if authority == SourceAuthority.DISTRIBUTOR_CATALOG and property_name in DISTRIBUTOR_FORBIDDEN:
        raise AuthorityError(f"a distributor catalogue is not an authority for {property_name}")
    if authority not in entry.allowed_authorities:
        raise AuthorityError(f"{authority.value} may not supply {property_name} (allowed: {[a.value for a in entry.allowed_authorities]})")


def authority_map_json() -> dict:
    return {p: e.model_dump(mode="json") for p, e in AUTHORITY_MAP.items()} | {
        "_note": "machine-readable mapping of which source authority controls which design property; distributors are identity-only"}
