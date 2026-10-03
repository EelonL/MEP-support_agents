"""Triangulated geometry of candidate support-host elements (slab, beam, wall, column).

Read-only geometry loading for the feasibility study. Coordinates are world metres in the
source model's own coordinate system; nothing is transformed between models.
"""

from __future__ import annotations

import multiprocessing
from dataclasses import dataclass

import ifcopenshell
import ifcopenshell.geom
import numpy as np

from ..ifc.classes import safe_by_type
from ..ifc.spatial import find_storey

HOST_CLASSES = ("IfcSlab", "IfcBeam", "IfcWall", "IfcColumn")


@dataclass
class HostMesh:
    model_id: str
    guid: str
    ifc_class: str  # exact class, e.g. IfcWallStandardCase
    host_class: str  # one of HOST_CLASSES
    name: str | None
    storey: str | None
    verts: np.ndarray  # (N,3) metres
    faces: np.ndarray  # (M,3) int
    bbox_min: np.ndarray
    bbox_max: np.ndarray


@dataclass
class HostLoadResult:
    meshes: list[HostMesh]
    counts: dict[str, int]  # host_class -> elements in file
    loaded: dict[str, int]  # host_class -> elements with geometry
    failed: dict[str, list[str]]  # host_class -> GUIDs without geometry (no representation or failure)


def load_hosts(ifc: ifcopenshell.file, model_id: str, classes=HOST_CLASSES) -> HostLoadResult:
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    entities, host_of = [], {}
    counts = {c: 0 for c in classes}
    failed: dict[str, list[str]] = {c: [] for c in classes}
    for c in classes:
        for e in safe_by_type(ifc, c):
            counts[c] += 1
            if e.Representation is None:
                failed[c].append(e.GlobalId)
                continue
            entities.append(e)
            host_of[e.id()] = c

    meshes: list[HostMesh] = []
    got: set[int] = set()
    if entities:
        it = ifcopenshell.geom.iterator(settings, ifc, multiprocessing.cpu_count(), include=entities)
        if it.initialize():
            while True:
                shape = it.get()
                e = ifc.by_id(shape.id)
                verts = np.asarray(shape.geometry.verts, float).reshape(-1, 3)
                faces = np.asarray(shape.geometry.faces, int).reshape(-1, 3)
                if len(verts) and len(faces):
                    st = find_storey(e)
                    meshes.append(
                        HostMesh(
                            model_id, e.GlobalId, e.is_a(), host_of[e.id()], e.Name,
                            st.Name if st is not None else None, verts, faces, verts.min(0), verts.max(0),
                        )
                    )
                    got.add(e.id())
                if not it.next():
                    break
    for e in entities:
        if e.id() not in got:
            failed[host_of[e.id()]].append(e.GlobalId)
    loaded = {c: sum(1 for m in meshes if m.host_class == c) for c in classes}
    return HostLoadResult(meshes, counts, loaded, failed)
