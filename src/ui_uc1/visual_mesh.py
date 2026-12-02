"""Per-element IFC triangle cache for the read-only Babylon scene."""

from __future__ import annotations

import logging
import math
import multiprocessing
from pathlib import Path

import ifcopenshell

from mep_support.geometry import shapes

from .cache import cache_path, code_digest, read_cache, write_cache


_log = logging.getLogger(__name__)


def _valid_mesh(value: dict | None, uid: str) -> bool:
    if not value or value.get("uid") != uid or value.get("provenance") != "DERIVED":
        return False
    vertices, faces = value.get("positions_m"), value.get("indices")
    if not isinstance(vertices, list) or not isinstance(faces, list):
        return False
    if not vertices or not faces or len(vertices) % 3 or len(faces) % 3:
        return False
    vertex_count = len(vertices) // 3
    return (all(isinstance(v, (int, float)) and math.isfinite(v) for v in vertices)
            and all(type(i) is int and 0 <= i < vertex_count for i in faces)
            and isinstance(value.get("origin"), str))


def tessellate(path: Path, wanted: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Reuse exact IFC triangles by file state and element UID; report real misses."""
    state = path.stat()
    file_key = ((str(path), state.st_mtime_ns, state.st_size),)
    mesh_code_digest = code_digest("mesh")
    meshes: list[dict] = []
    pending: dict[str, tuple[str, Path]] = {}
    missing: list[dict] = []
    for guid, uid in wanted.items():
        entry = cache_path("mesh", file_key, model_id=uid, stage_code_digest=mesh_code_digest)
        cached = read_cache(entry)
        if _valid_mesh(cached, uid):
            meshes.append(cached)
        else:
            pending[guid] = (uid, entry)
    _log.info("IFC element mesh cache for %s: %d hits, %d to tessellate", path.name, len(meshes), len(pending))
    if not pending:
        return meshes, missing

    ifc = ifcopenshell.open(str(path))
    entities = []
    by_step = {}
    for guid, (uid, entry) in pending.items():
        entity = ifc.by_guid(guid)
        if entity is None or entity.Representation is None:
            missing.append({"uid": uid, "reason": "IFC element or shape representation unavailable"})
            continue
        entities.append(entity)
        by_step[entity.id()] = (uid, entry)
    if not entities:
        return meshes, missing

    settings = shapes.make_settings()
    seen = set()

    def add_shape(shape, library: str) -> None:
        target = by_step.get(shape.id)
        if target is None:
            return
        uid, entry = target
        if uid in seen:
            return
        vertices = list(shape.geometry.verts)
        faces = list(shape.geometry.faces)
        if not vertices or not faces or len(vertices) % 3 or len(faces) % 3:
            missing.append({"uid": uid, "reason": "IFC tessellation has no triangle mesh"})
            seen.add(uid)
            return
        mesh = {"uid": uid, "positions_m": vertices, "indices": faces,
                "provenance": "DERIVED", "origin": f"IfcOpenShell {library} world-coordinate tessellation of IFC geometry"}
        meshes.append(mesh)
        seen.add(uid)
        try:
            write_cache(entry, mesh)
        except OSError as exc:
            _log.warning("IFC mesh cache write skipped for %s: %s", uid, exc)

    try:
        for shape, library in shapes.iter_shapes(settings, ifc, entities, min(4, multiprocessing.cpu_count())):
            add_shape(shape, library)
    except Exception:
        # Retry shapes not returned by the iterator individually.
        pass
    for entity in entities:
        uid, _entry = by_step[entity.id()]
        if uid in seen:
            continue
        try:
            shape, library = shapes.create_shape(settings, entity)
            add_shape(shape, library)
        except Exception as exc:
            missing.append({"uid": uid, "reason": f"IFC geometry extraction failed: {type(exc).__name__}"})
    return meshes, missing
