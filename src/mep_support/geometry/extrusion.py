"""Centre-line from the IFC extrusion definition, for circular profiles only.

A circular profile extruded by ``Depth`` along ``ExtrudedDirection`` can only mean a round pipe/duct whose axis is the
extrusion axis, so the IFC states the axis exactly: it starts at the profile origin and runs ``Depth`` along the
direction. Composing the placement chain gives world coordinates. This beats a mesh principal-axis fit for stubs
shorter than their diameter, where the mesh fit picks a cross-section direction (Medical Clinic HVAC: round duct taps
50 mm long with 200 mm diameter).

Rectangular profiles are deliberately NOT used. The Medical Clinic export models horizontal rectangular ducts as a
*plan* rectangle (profile 14425 x 300 mm) extruded 300 mm *vertically*; the run direction is then the profile's long
side, not the extrusion axis. Trusting the extrusion there produced a 0.3 m "duct" for a 14.4 m duct (caught by checking
IFC connectivity against geometry). For rectangles the mesh fit is used and, if it is ambiguous, flagged LOW.

Anything else (BReps, face-based surface models, arbitrary profiles, several solids) returns None and the caller
falls back to the mesh fit.
"""

from __future__ import annotations

from dataclasses import dataclass

import ifcopenshell.util.placement as plc
import numpy as np

_AXIAL_PROFILES = ("IfcCircleProfileDef",)  # subclasses (hollow circle) included by is_a


@dataclass(frozen=True)
class ExtrusionAxis:
    start: np.ndarray  # world, metres
    end: np.ndarray
    profile_class: str
    mapped: bool


def extrusion_axis(entity, scale_to_metre: float) -> ExtrusionAxis | None:
    solid, mapping = _single_extrusion(entity)
    if solid is None:
        return None
    profile = solid.SweptArea
    if not any(profile.is_a(c) for c in _AXIAL_PROFILES):
        return None
    try:
        m_elem = np.asarray(plc.get_local_placement(entity.ObjectPlacement)) if entity.ObjectPlacement else np.eye(4)
        m_map = plc.get_mappeditem_transformation(mapping) if mapping is not None else np.eye(4)
        if m_map is None:  # 2D mapping targets are not handled
            return None
        m_map = np.asarray(m_map)
        m_ext = np.asarray(plc.get_axis2placement(solid.Position)) if solid.Position is not None else np.eye(4)
        m_prof = np.eye(4)
        if getattr(profile, "Position", None) is not None:
            m_prof = np.asarray(plc.get_axis2placement(profile.Position))
    except Exception:
        return None
    direction = np.asarray(solid.ExtrudedDirection.DirectionRatios, float)
    direction = direction / np.linalg.norm(direction)
    p0 = m_ext @ (m_prof @ np.array([0.0, 0.0, 0.0, 1.0]))
    p1 = m_ext @ (m_prof @ np.array([0.0, 0.0, 0.0, 1.0]) + np.append(direction * float(solid.Depth), 0.0))
    # ExtrudedDirection is expressed in the solid's own (Position) frame, so it is added before m_ext.
    world = m_elem @ m_map
    start, end = (world @ p0)[:3] * scale_to_metre, (world @ p1)[:3] * scale_to_metre
    return ExtrusionAxis(start, end, profile.is_a(), mapping is not None)


def _single_extrusion(entity):
    rep = getattr(entity, "Representation", None)
    if rep is None:
        return None, None
    items = []
    for r in rep.Representations or []:
        if r.RepresentationIdentifier in (None, "Body", "SweptSolid"):
            items += list(r.Items or [])
    if len(items) != 1:
        return None, None
    item = items[0]
    if item.is_a("IfcExtrudedAreaSolid"):
        return item, None
    if item.is_a("IfcMappedItem"):
        inner = list(item.MappingSource.MappedRepresentation.Items or [])
        if len(inner) == 1 and inner[0].is_a("IfcExtrudedAreaSolid"):
            return inner[0], item
    return None, None
