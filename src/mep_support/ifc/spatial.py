"""Spatial / structural context and system membership (no MEP geometry here)."""

from __future__ import annotations

from collections import Counter

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.system

from ..domain import (
    GeoreferenceInfo,
    StoreyInfo,
    StructuralSummary,
    SystemRef,
)
from ..geometry.shapes import placement_origin_m
from ..provenance import Provenance, Sourced
from .classes import STRUCTURAL_CLASSES, SPATIAL_CLASSES, safe_by_type


def find_storey(element):
    """Climb containment / aggregation until an IfcBuildingStorey is found (or None)."""
    current = element
    for _ in range(8):
        if current is None:
            return None
        if current.is_a("IfcBuildingStorey"):
            return current
        nxt = ifcopenshell.util.element.get_container(current)
        if nxt is None:
            nxt = ifcopenshell.util.element.get_aggregate(current)
        current = nxt
    return None


def system_ref(system) -> SystemRef:
    return SystemRef(
        guid=system.GlobalId,
        name=getattr(system, "Name", None),
        long_name=getattr(system, "LongName", None),
        ifc_class=system.is_a(),
        predefined_type=_enum_str(getattr(system, "PredefinedType", None)),
    )


def element_systems(element) -> list[SystemRef]:
    try:
        return [system_ref(s) for s in ifcopenshell.util.system.get_element_systems(element)]
    except Exception:
        return []


def all_distribution_systems(ifc: ifcopenshell.file) -> list[SystemRef]:
    return [system_ref(s) for s in safe_by_type(ifc, "IfcDistributionSystem")]


def storeys(ifc: ifcopenshell.file, scale_to_metre: float) -> list[StoreyInfo]:
    out = []
    for s in safe_by_type(ifc, "IfcBuildingStorey"):
        elev = None
        if getattr(s, "Elevation", None) is not None:
            elev = Sourced(
                value=float(s.Elevation) * scale_to_metre,
                provenance=Provenance.IFC,
                origin="IfcBuildingStorey.Elevation",
                unit="m",
            )
        out.append(StoreyInfo(guid=s.GlobalId, name=s.Name, elevation_m=elev))
    out.sort(key=lambda s: (s.elevation_m is None, s.elevation_m.value if s.elevation_m else 0.0))
    return out


def spatial_counts(ifc: ifcopenshell.file) -> dict[str, int]:
    return {c: len(safe_by_type(ifc, c)) for c in SPATIAL_CLASSES}


def structural_summary(ifc: ifcopenshell.file) -> StructuralSummary:
    summary = StructuralSummary()
    for cls in STRUCTURAL_CLASSES:
        items = safe_by_type(ifc, cls)
        summary.class_counts[cls] = len(items)
        summary.with_representation[cls] = sum(1 for i in items if i.Representation is not None)
        summary.with_storey[cls] = sum(1 for i in items if find_storey(i) is not None)
    return summary


def georeference_info(ifc: ifcopenshell.file, scale_to_metre: float) -> GeoreferenceInfo:
    has_map = len(safe_by_type(ifc, "IfcMapConversion")) > 0
    offset = False
    for site in safe_by_type(ifc, "IfcSite"):
        origin = placement_origin_m(site.ObjectPlacement, scale_to_metre)
        if origin is not None and any(abs(c) > 1e-9 for c in origin):
            offset = True
    note = (
        "IfcMapConversion present but NOT applied; models from different sources need an explicit "
        "shared-coordinate decision before being combined."
        if has_map
        else "No IfcMapConversion; coordinates are in the project local system."
    )
    if offset:
        note += " IfcSite placement is offset from the origin (it IS included in world coordinates)."
    return GeoreferenceInfo(has_map_conversion=has_map, has_site_placement_offset=offset, note=note)


def product_class_counts(ifc: ifcopenshell.file) -> dict[str, int]:
    counts = Counter(p.is_a() for p in safe_by_type(ifc, "IfcProduct"))
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _enum_str(value) -> str | None:
    if value is None:
        return None
    return str(value)
