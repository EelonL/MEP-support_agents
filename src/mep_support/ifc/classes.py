"""IFC class groupings used by extraction and inspection.

Classes are looked up through the schema inheritance tree, so IFC2X3 / IFC4 / IFC4X3
files are all handled; classes missing from a schema are reported, not assumed.
"""

from __future__ import annotations

import ifcopenshell

from ..domain import Domain, ElementCategory

# Classes explicitly named in the research brief (reported individually in the inspection).
REQUIRED_MEP_CLASSES = (
    "IfcPipeSegment",
    "IfcPipeFitting",
    "IfcDuctSegment",
    "IfcDuctFitting",
    "IfcCableCarrierSegment",
    "IfcFlowTerminal",
    "IfcFlowController",
    "IfcDistributionSystem",
)

SPATIAL_CLASSES = ("IfcBuildingStorey", "IfcSpace")
STRUCTURAL_CLASSES = ("IfcSlab", "IfcBeam", "IfcWall", "IfcColumn")

# Extraction roots; the exact class of each element is retained on the element.
# IfcDistributionFlowElement covers segments, fittings, terminals, controllers and
# equipment in IFC2X3 and later.
_CATEGORY_ROOTS = (
    ("IfcFlowSegment", ElementCategory.SEGMENT),
    ("IfcFlowFitting", ElementCategory.FITTING),
    ("IfcFlowTerminal", ElementCategory.TERMINAL),
    ("IfcFlowController", ElementCategory.CONTROLLER),
)
FLOW_ELEMENT_ROOT = "IfcDistributionFlowElement"


def schema_has_class(ifc: ifcopenshell.file, class_name: str) -> bool:
    try:
        ifcopenshell.ifcopenshell_wrapper.schema_by_name(ifc.schema_identifier).declaration_by_name(class_name)
    except Exception:
        return False
    return True


def safe_by_type(ifc: ifcopenshell.file, class_name: str, include_subtypes: bool = True) -> list:
    """``ifc.by_type`` that returns [] for classes absent from the file's schema."""
    if not schema_has_class(ifc, class_name):
        return []
    return list(ifc.by_type(class_name, include_subtypes=include_subtypes))


def categorise(entity) -> ElementCategory:
    for root, category in _CATEGORY_ROOTS:
        try:
            if entity.is_a(root):
                return category
        except RuntimeError:  # root class not in this schema
            continue
    return ElementCategory.EQUIPMENT


def _domain_from_name(name: str) -> Domain | None:
    name = name.lower()
    if "cablecarrier" in name or "cable" in name or "conduit" in name:
        return Domain.CABLE
    if "pipe" in name:
        return Domain.PIPE
    if "duct" in name:
        return Domain.DUCT
    return None


def domain_from_class(ifc_class: str, type_class: str | None = None) -> tuple[Domain, str] | None:
    """(domain, origin) from the element's class name, else from its type entity's class; None if unknown.

    IFC2X3 exports (and some later ones) use the generic IfcFlowSegment / IfcFlowFitting for everything and
    state pipe vs duct only through the type entity (IfcPipeSegmentType, IfcDuctFittingType, ...).
    """
    d = _domain_from_name(ifc_class)
    if d is not None:
        return d, f"IFC class name {ifc_class}"
    if type_class:
        d = _domain_from_name(type_class)
        if d is not None:
            return d, f"IFC type entity class {type_class}"
    return None
