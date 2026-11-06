"""Deterministic spatial queries over triangle meshes: vertical host rays, rod-path and channel clash checks. No LLM touches any number here."""

from __future__ import annotations

from enum import StrEnum

import numpy as np
from pydantic import BaseModel

from ..research.host_feasibility import closest_points_on_triangles, ray_up_hits
from .obstacles import ObstacleMesh

ROD_HOST_CLASSES = ("IfcSlab", "IfcBeam", "IfcMember")  # reachable by a vertical hanger rod
NEARBY_HOST_CLASSES = ("IfcWall", "IfcWallStandardCase", "IfcColumn")  # informational: not reachable by a vertical rod


def host_classes_for_model(model_id: str) -> tuple[str, ...]:
    """Architectural IfcMember elements are mullions/rails, not structure; only the structural model's members count as hosts."""
    if "CON" in model_id.upper():
        return ROD_HOST_CLASSES
    return ("IfcSlab",)


def mesh_category(m: ObstacleMesh) -> str:
    if m.ifc_class in ROD_HOST_CLASSES + NEARBY_HOST_CLASSES and m.ifc_class in host_classes_for_model(m.model_id) + NEARBY_HOST_CLASSES:
        return "STRUCTURE"
    if m.ifc_class.startswith(("IfcFlow", "IfcDistribution", "IfcEnergyConversion")):
        return "SERVICE"
    return "ARCHITECTURE"


class CollisionClass(StrEnum):
    BLOCKING = "BLOCKING"
    CLEARANCE_WARNING = "CLEARANCE_WARNING"
    TOUCHING_TARGET_HOST = "TOUCHING_TARGET_HOST"
    EXPECTED_ASSEMBLY_CONTACT = "EXPECTED_ASSEMBLY_CONTACT"


class Collision(BaseModel):
    classification: CollisionClass
    subject: str  # e.g. "rod:L" | "channel"
    model: str
    guid: str
    ifc_class: str
    name: str | None
    category: str  # SERVICE | ARCHITECTURE | STRUCTURE | RUN_ELEMENT
    min_distance_m: float
    at: list[float]
    reason: str


class Scene:
    def __init__(self, meshes: list[ObstacleMesh], run_guids: set[str]):
        self.meshes = meshes
        self.run_guids = run_guids
        self._tri: dict[tuple[str, str], tuple] = {}
        self.bmin = np.array([m.bbox_min for m in meshes]) if meshes else np.zeros((0, 3))
        self.bmax = np.array([m.bbox_max for m in meshes]) if meshes else np.zeros((0, 3))
        self._host_indices = np.array([i for i, m in enumerate(meshes) if m.ifc_class in host_classes_for_model(m.model_id)], dtype=int)

    def tris(self, m: ObstacleMesh):
        k = (m.model_id, m.guid)
        if k not in self._tri:
            T = m.verts[m.faces]
            self._tri[k] = (T[:, 0], T[:, 1], T[:, 2], T.min(1), T.max(1))
        return self._tri[k]

    def role(self, m: ObstacleMesh) -> str:
        return "RUN_ELEMENT" if m.guid in self.run_guids else mesh_category(m)

    # ---- hosts ------------------------------------------------------------------------------------------
    def first_hit_up(self, p: np.ndarray, max_up: float = 12.0) -> dict | None:
        best = None
        indices = self._host_indices
        within = ((self.bmin[indices, 0] <= p[0]) & (p[0] <= self.bmax[indices, 0])
                  & (self.bmin[indices, 1] <= p[1]) & (p[1] <= self.bmax[indices, 1])
                  & (self.bmax[indices, 2] > p[2]))
        for i in indices[within]:
            m = self.meshes[i]
            A, B, C, *_ = self.tris(m)
            t = float(ray_up_hits(p, A, B, C).min())
            if np.isfinite(t) and t <= max_up and (best is None or t < best["up_m"]):
                best = {"up_m": t, "point": p + np.array([0.0, 0.0, t]), "mesh": m}
        return best

    def nearby_vertical_hosts(self, p: np.ndarray, radius: float = 2.0) -> list[dict]:
        out = []
        for m in self.meshes:
            if m.ifc_class not in NEARBY_HOST_CLASSES:
                continue
            gap = np.maximum(np.maximum(m.bbox_min - p, p - m.bbox_max), 0)
            if np.linalg.norm(gap) > radius:
                continue
            A, B, C, *_ = self.tris(m)
            d = float(np.linalg.norm(closest_points_on_triangles(p, A, B, C) - p, axis=1).min())
            if d <= radius:
                out.append({"guid": m.guid, "class": m.ifc_class, "model": m.model_id, "name": m.name, "distance_m": round(d, 4)})
        return sorted(out, key=lambda x: x["distance_m"])

    # ---- clash ------------------------------------------------------------------------------------------
    def _near(self, lo: np.ndarray, hi: np.ndarray, pad: float) -> list[int]:
        ok = np.all(self.bmax >= lo - pad, axis=1) & np.all(self.bmin <= hi + pad, axis=1)
        return list(np.nonzero(ok)[0])

    def path_clearance(self, a: np.ndarray, b: np.ndarray, *, radius: float, warn_clearance: float, subject: str, target_host_guid: str | None = None,
                       exclude_guids: set[str] = frozenset(), expected_guids: set[str] = frozenset(), step: float = 0.01,
                       end_adjoining_tol: float | None = None) -> list[Collision]:
        """Collisions of a straight swept volume (axis a-b, ``radius``) with every mesh.

        BLOCKING: the axis crosses a triangle, or the sampled axis-to-surface distance is <= radius + step/2 (conservative against the sampling error).
        CLEARANCE_WARNING: within radius + warn_clearance. The intended host (``target_host_guid``) is TOUCHING_TARGET_HOST; ``expected_guids`` are
        EXPECTED_ASSEMBLY_CONTACT; ``exclude_guids`` are not tested.
        """
        a, b = np.asarray(a, float), np.asarray(b, float)
        L = float(np.linalg.norm(b - a))
        n = max(2, int(np.ceil(L / step)) + 1)
        pts = a + (b - a) * np.linspace(0, 1, n)[:, None]
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        out: list[Collision] = []
        for i in self._near(lo, hi, radius + warn_clearance + step):
            m = self.meshes[i]
            if m.guid in exclude_guids:
                continue
            A, B, C, tmin, tmax = self.tris(m)
            keep = np.all(tmax >= lo - (radius + warn_clearance + step), axis=1) & np.all(tmin <= hi + (radius + warn_clearance + step), axis=1)
            if not keep.any():
                continue
            A, B, C = A[keep], B[keep], C[keep]
            dmin, where = np.inf, None
            for p in pts:
                d = np.linalg.norm(closest_points_on_triangles(p, A, B, C) - p, axis=1)
                j = int(np.argmin(d))
                if d[j] < dmin:
                    dmin, where = float(d[j]), p
            crossing = False
            if L > 1e-9:
                dirn = (b - a) / L
                if np.allclose(dirn, [0, 0, 1], atol=1e-6):
                    t = ray_up_hits(a, A, B, C)
                    crossing = bool(np.any(t <= L))
                else:
                    crossing = _segment_crosses(a, b, A, B, C)
            role = self.role(m)
            if dmin > radius + warn_clearance + step / 2 and not crossing:
                continue
            hard = crossing or dmin <= radius + step / 2
            if m.guid == target_host_guid:
                cls, why = CollisionClass.TOUCHING_TARGET_HOST, "the rod ends at its intended host"
            elif end_adjoining_tol is not None and role == "STRUCTURE" and float(np.linalg.norm(where - b)) <= end_adjoining_tol:
                cls, why = CollisionClass.TOUCHING_TARGET_HOST, "structural element adjoining the intended host at the rod end (e.g. a beam under a deck)"
            elif m.guid in expected_guids:
                cls, why = CollisionClass.EXPECTED_ASSEMBLY_CONTACT, "the supported duct rests on its own support"
            elif hard:
                cls, why = CollisionClass.BLOCKING, "the swept volume meets this element" + (" (axis crosses its surface)" if crossing else "")
            else:
                cls, why = CollisionClass.CLEARANCE_WARNING, f"closer than the registered warning clearance ({warn_clearance * 1000:.0f} mm beyond the rod radius)"
            out.append(Collision(classification=cls, subject=subject, model=m.model_id, guid=m.guid, ifc_class=m.ifc_class, name=m.name, category=role, min_distance_m=round(dmin, 4),
                                 at=[round(float(v), 4) for v in where], reason=why))
        return out


def _segment_crosses(a, b, A, B, C) -> bool:
    d = b - a
    L = float(np.linalg.norm(d))
    d = d / L
    e1, e2 = B - A, C - A
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-14
    with np.errstate(all="ignore"):
        f = 1.0 / det
        s = a - A
        u = f * np.einsum("ij,ij->i", s, h)
        q = np.cross(s, e1)
        v = f * (q @ d)
        t = f * np.einsum("ij,ij->i", e2, q)
    return bool(np.any(ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= L)))
