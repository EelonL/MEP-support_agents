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


def domain_from_class(ifc_class: str) -> Domain | None:
    """Domain is taken from the exact IFC class name only; otherwise unknown."""
    name = ifc_class.lower()
    if "cablecarrier" in name or "cable" in name or "conduit" in name:
        return Domain.CABLE
    if "pipe" in name:
        return Domain.PIPE
    if "duct" in name:
        return Domain.DUCT
    return None
