"""IfcOpenShell geometry access with a single documented coordinate convention.

Coordinate system: the IFC project's global Cartesian system obtained by composing the
``IfcLocalPlacement`` chain of each product (``use-world-coords``), expressed in metres.
IfcOpenShell's tessellation output is already in metres whatever the project unit is;
placement matrices read via ``ifcopenshell.util.placement`` are in project units and are
scaled here explicitly. No georeferencing (``IfcMapConversion``) is applied.
"""

from __future__ import annotations

import multiprocessing

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement
import numpy as np

from ..provenance import Vec3

COORDINATE_SYSTEM = (
    "IFC project global Cartesian system (IfcLocalPlacement chain composed to world), "
    "metres, axes as authored (normally X east / Y north / Z up). "
    "IfcMapConversion / true-north are NOT applied."
)


def make_settings() -> ifcopenshell.geom.settings:
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    return settings


def element_vertices(settings, entity) -> np.ndarray:
    """World-space mesh vertices (N,3) in metres. Raises on failure or empty result."""
    shape = ifcopenshell.geom.create_shape(settings, entity)
    verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
    if verts.size == 0:
        raise ValueError("empty mesh")
    return verts


def placement_origin_m(placement, scale_to_metre: float) -> Vec3 | None:
    """World position of an IfcObjectPlacement in metres, or None if absent."""
    if placement is None:
        return None
    matrix = ifcopenshell.util.placement.get_local_placement(placement)
    xyz = np.asarray(matrix)[:3, 3] * scale_to_metre
    return (float(xyz[0]), float(xyz[1]), float(xyz[2]))


def bulk_vertices(ifc: ifcopenshell.file, settings, entities) -> dict[int, np.ndarray]:
    """World-space vertices (metres) for many entities at once, keyed by STEP id.

    Uses the multi-threaded IfcOpenShell iterator (measured on the Medical Clinic models: 16x faster than per-element
    ``create_shape`` for the HVAC segments, about 2x for the whole 16 000-element MEP extraction where other costs
    dominate). Entities missing from the result are NOT errors here; the caller
    retries them singly to obtain a precise error message.
    """
    todo = [e for e in entities if e.Representation is not None]
    out: dict[int, np.ndarray] = {}
    if not todo:
        return out
    it = ifcopenshell.geom.iterator(settings, ifc, multiprocessing.cpu_count(), include=todo)
    if it.initialize():
        while True:
            shape = it.get()
            verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
            if verts.size:
                out[shape.id] = verts
            if not it.next():
                break
    return out
