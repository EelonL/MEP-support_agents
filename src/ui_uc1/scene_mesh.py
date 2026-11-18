"""Read-only IFC tessellation for the Babylon viewer.

The payload is visualisation data. It never changes topology or engineering checks.
World-space IFC coordinates are in metres and are centred only for GPU precision.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .figures import issues, located_issues
from .focus import case_topology
from .visual_mesh import tessellate as _tessellate


CASES = frozenset({"duct", "duct_context", "duct_pipe", "pipe", "tray"})


def _focus_node(node: dict | None, case: str) -> bool:
    if node is None or node.get("category") != "SEGMENT":
        return False
    if case in {"duct", "duct_context", "duct_pipe"}:
        return node.get("ifc_class") == "IfcDuctSegment"
    return node.get("domain") == ("PIPE" if case == "pipe" else "CABLE")


def build_scene_payload(analysis: dict, case: str) -> dict:
    """Build a bounded scene for one of the UI's fixed focus cases."""
    if case not in CASES:
        raise ValueError(f"Unknown UC1 case: {case}")
    nodes, edges = case_topology(analysis, case)
    visible = {node["id"] for node in nodes}
    rows = issues(analysis["topology"], visible)
    markers = located_issues(analysis["topology"], nodes, rows)
    all_meshes = []
    missing = []
    file_paths = [Path(state[0]) for state in analysis.get("file_states", ())]
    if not file_paths:
        file_paths = [Path(extraction.path) for extraction in analysis.get("extractions") or []]
    for path in file_paths:
        wanted = {source["guid"]: uid for uid in visible
                  if (source := analysis["elements"].get(uid, {}).get("source", {})).get("guid")
                  and (analysis["elements"][uid].get("model_id") or uid.split(":", 1)[0]) == path.stem}
        if wanted:
            meshes, misses = _tessellate(path, wanted)
            all_meshes.extend(meshes)
            missing.extend(misses)

    node_by_id = {node["id"]: node for node in nodes}
    focus_meshes = [mesh for mesh in all_meshes if _focus_node(node_by_id.get(mesh["uid"]), case)]
    if all_meshes:
        low = np.array([float("inf")] * 3)
        high = np.array([float("-inf")] * 3)
        for mesh in focus_meshes or all_meshes:
            xyz = np.asarray(mesh["positions_m"], dtype=float).reshape(-1, 3)
            low = np.minimum(low, xyz.min(axis=0))
            high = np.maximum(high, xyz.max(axis=0))
        origin = ((low + high) / 2).tolist()
        for mesh in all_meshes:
            xyz = np.asarray(mesh.pop("positions_m"), dtype=float).reshape(-1, 3)
            mesh["positions_local_m"] = (xyz - origin).reshape(-1).tolist()
    else:
        refs = [n["ref_xyz"] for n in nodes if n.get("ref_xyz") and _focus_node(n, case)]
        if not refs:
            refs = [n["ref_xyz"] for n in nodes if n.get("ref_xyz")]
        origin = np.mean(refs, axis=0).tolist() if refs else [0.0, 0.0, 0.0]

    return {"case": case, "coordinate_system": "IFC project world coordinates, metres; no IfcMapConversion applied",
            "origin_m": {"value": origin, "provenance": "DERIVED", "origin": "centre of focused segment tessellation, falling back to visible meshes or references"},
            "meshes": all_meshes, "nodes": nodes, "edges": edges, "issues": markers, "missing_meshes": missing}
