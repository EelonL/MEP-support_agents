"""Triangle meshes of everything near a duct run (other services, architecture, structure), for deterministic clash checks.

Meshes are cached per model and region. Elements are pre-filtered by their placement origin (cheap) and then by their mesh bounding box.
"""

from __future__ import annotations

import hashlib
import multiprocessing
from dataclasses import dataclass
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

SKIP_CLASSES = ("IfcSpace", "IfcOpeningElement", "IfcAnnotation", "IfcGrid", "IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcVirtualElement", "IfcZone")


@dataclass
class ObstacleMesh:
    model_id: str
    guid: str
    ifc_class: str
    name: str | None
    verts: np.ndarray
    faces: np.ndarray
    bbox_min: np.ndarray
    bbox_max: np.ndarray


def _key(path: Path, rmin, rmax, margin) -> str:
    st = path.stat()
    s = f"{st.st_size}|{int(st.st_mtime)}|{np.round(rmin, 2).tolist()}|{np.round(rmax, 2).tolist()}|{margin}|v2"
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def guids_in_region(extraction, region_min, region_max, margin: float = 1.0) -> set[str]:
    """GUIDs of extracted elements whose bounding box meets the region (placement origins are unreliable for Revit ducts/pipes, so use the extraction's bbox)."""
    rmin, rmax = np.asarray(region_min, float) - margin, np.asarray(region_max, float) + margin
    out = set()
    for e in extraction.elements:
        d = e.derived
        if d.bbox_min is None or d.bbox_max is None:
            continue
        if np.all(np.asarray(d.bbox_max.value) >= rmin) and np.all(np.asarray(d.bbox_min.value) <= rmax):
            out.add(e.source.guid)
    return out


def load_obstacles(path: Path, model_id: str, region_min, region_max, margin: float = 1.0, placement_margin: float | None = None, cache_dir: Path | None = None,
                   guids: set[str] | None = None) -> list[ObstacleMesh]:
    rmin, rmax = np.asarray(region_min, float) - margin, np.asarray(region_max, float) + margin
    cache = None
    if cache_dir is not None:
        cache = Path(cache_dir) / f"{path.stem}.{_key(path, rmin, rmax, margin)}{'.g' + str(len(guids)) if guids is not None else ''}.obstacles.npz"
        if cache.exists():
            z = np.load(cache, allow_pickle=True)
            meta = z["meta"]
            out = []
            for i, (guid, cls, name) in enumerate(meta):
                v, f = z[f"v{i}"], z[f"f{i}"]
                out.append(ObstacleMesh(model_id, guid, cls, name or None, v, f, v.min(0), v.max(0)))
            return out
    ifc = ifcopenshell.open(str(path))
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
    ents = []
    for e in ifc.by_type("IfcProduct"):
        if e.Representation is None or e.ObjectPlacement is None or any(e.is_a(c) for c in SKIP_CLASSES):
            continue
        if guids is not None and e.GlobalId not in guids:
            continue
        if placement_margin is not None:
            try:
                o = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)[:3, 3] * scale
            except Exception:
                continue
            if not (np.all(o >= rmin - placement_margin) and np.all(o <= rmax + placement_margin)):
                continue
        ents.append(e)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    out: list[ObstacleMesh] = []
    if ents:
        it = ifcopenshell.geom.iterator(settings, ifc, multiprocessing.cpu_count(), include=ents)
        if it.initialize():
            while True:
                sh = it.get()
                e = ifc.by_id(sh.id)
                v = np.asarray(sh.geometry.verts, float).reshape(-1, 3)
                f = np.asarray(sh.geometry.faces, int).reshape(-1, 3)
                if len(v) and len(f) and np.all(v.max(0) >= rmin) and np.all(v.min(0) <= rmax):
                    out.append(ObstacleMesh(model_id, e.GlobalId, e.is_a(), e.Name, v, f, v.min(0), v.max(0)))
                if not it.next():
                    break
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        arrs = {"meta": np.array([(m.guid, m.ifc_class, m.name or "") for m in out], dtype=object)}
        for i, m in enumerate(out):
            arrs[f"v{i}"], arrs[f"f{i}"] = m.verts, m.faces
        np.savez_compressed(cache, **arrs)
    return out
