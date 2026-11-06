"""Select the IFC entities included in the UC1 third-floor extraction."""

from __future__ import annotations

import re


THIRD_FLOOR = re.compile(r"(?:^|\D)(?:3|03)(?:\D|$)|third|kolmas|3\.\s*(?:krs|kerros)", re.I)


def is_uc1_entity(entity) -> bool:
    """Extract the full floor duct network so target-end checks have context."""
    from mep_support.ifc.spatial import find_storey

    from mep_support.domain import Domain
    from mep_support.ifc.classes import domain_from_class
    import ifcopenshell.util.element

    storey = find_storey(entity)
    on_floor = storey is not None and bool(THIRD_FLOOR.search(storey.Name or ""))
    cls = entity.is_a()
    element_type = ifcopenshell.util.element.get_type(entity)
    domain = domain_from_class(cls, element_type.is_a() if element_type is not None else None)
    if cls == "IfcDuctSegment":
        return on_floor
    if entity.is_a("IfcFlowFitting") and domain is not None and domain[0] == Domain.DUCT:
        return on_floor or storey is None
    return False
