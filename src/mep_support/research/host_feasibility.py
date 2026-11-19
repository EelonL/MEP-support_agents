"""Geometric support-host *feasibility* test (NOT support design).

For a reproducible sample of horizontal MEP segments, find the nearest slab above and the nearest
beam / wall / column. Distances are measured from stations along the derived centre-line (so they
are upper bounds of the true minimum), to the triangulated host geometry. The results are
geometric host *candidates* only: no loads, capacities, clearances to other services, fixing
conditions or code rules are considered, and none of the candidates is a valid support.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from ..domain import ElementCategory, GeometryStatus, MepElement
from .hostgeom import HOST_CLASSES, HostMesh

HORIZONTAL_MAX_SLOPE = np.sin(np.radians(5.0))
N_STATIONS = 7


@dataclass
class FeasibilityConfig:
    n_samples: int = 60
    seed: int = 0
    search_radius_m: float = 5.0
    max_slab_above_m: float = 12.0
    min_length_m: float = 0.3


# --------------------------------------------------------------------------- geometry kernels
def closest_points_on_triangles(p: np.ndarray, A: np.ndarray, B: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Closest point to ``p`` on each triangle (A,B,C) (Ericson, Real-Time Collision Detection 5.1.5)."""
    n = len(A)
    out = A.copy()
    with np.errstate(all="ignore"):
        ab, ac = B - A, C - A
        d1, d2 = np.einsum("ij,ij->i", ab, p - A), np.einsum("ij,ij->i", ac, p - A)
        d3, d4 = np.einsum("ij,ij->i", ab, p - B), np.einsum("ij,ij->i", ac, p - B)
        d5, d6 = np.einsum("ij,ij->i", ab, p - C), np.einsum("ij,ij->i", ac, p - C)
        vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
        done = np.zeros(n, bool)

        def put(mask, pts):
            nonlocal done
            mask = mask & ~done
            out[mask] = pts[mask]
            done |= mask

        put((d1 <= 0) & (d2 <= 0), A)
        put((d3 >= 0) & (d4 <= d3), B)
        put((vc <= 0) & (d1 >= 0) & (d3 <= 0), A + ab * (d1 / (d1 - d3))[:, None])
        put((d6 >= 0) & (d5 <= d6), C)
        put((vb <= 0) & (d2 >= 0) & (d6 <= 0), A + ac * (d2 / (d2 - d6))[:, None])
        put((va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0), B + (C - B) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))[:, None])
        denom = 1.0 / (va + vb + vc)
        inside = A + ab * (vb * denom)[:, None] + ac * (vc * denom)[:, None]
        put(np.ones(n, bool), inside)
    bad = ~np.isfinite(out).all(axis=1)  # degenerate (zero-area) triangles
    out[bad] = A[bad]
    return out


def ray_up_hits(p: np.ndarray, A: np.ndarray, B: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Distances t>0 at which the ray p + t*(0,0,1) hits each triangle (inf if no hit). Moller-Trumbore."""
    d = np.array([0.0, 0.0, 1.0])
    e1, e2 = B - A, C - A
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    t = np.full(len(A), np.inf)
    ok = np.abs(a) > 1e-14
    with np.errstate(all="ignore"):
        f = 1.0 / a
        s = p - A
        u = f * np.einsum("ij,ij->i", s, h)
        q = np.cross(s, e1)
        v = f * (q @ d)
        tt = f * np.einsum("ij,ij->i", e2, q)
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (tt > 1e-6)
    t[hit] = tt[hit]
    return t


class _Hosts:
    """Per-class spatial prefilter (AABB) over host meshes."""

    def __init__(self, meshes: list[HostMesh]):
        self.by_class: dict[str, list[HostMesh]] = defaultdict(list)
        for m in meshes:
            self.by_class[m.host_class].append(m)
        self._bounds = {cls: (np.stack([m.bbox_min for m in rows]),
                              np.stack([m.bbox_max for m in rows]))
                        for cls, rows in self.by_class.items()}
        self._tris: dict[tuple[str, str], tuple] = {}

    def vertical_candidates(self, host_class: str, p: np.ndarray) -> list[HostMesh]:
        bounds = self._bounds.get(host_class)
        if bounds is None:
            return []
        lower, upper = bounds
        mask = ((lower[:, 0] <= p[0]) & (p[0] <= upper[:, 0]) &
                (lower[:, 1] <= p[1]) & (p[1] <= upper[:, 1]) &
                (upper[:, 2] > p[2]))
        return [self.by_class[host_class][i] for i in np.flatnonzero(mask)]

    def tris(self, m: HostMesh):
        key = (m.model_id, m.guid)
        if key not in self._tris:
            T = m.verts[m.faces]
            self._tris[key] = (T[:, 0], T[:, 1], T[:, 2])
        return self._tris[key]

    def nearest(self, host_class: str, p: np.ndarray, radius: float):
        best = None
        for m in self.by_class.get(host_class, []):
            gap = np.maximum(np.maximum(m.bbox_min - p, p - m.bbox_max), 0)
            if np.linalg.norm(gap) > radius or (best and np.linalg.norm(gap) >= best["distance_m"]):
                continue
            A, B, C = self.tris(m)
            cp = closest_points_on_triangles(p, A, B, C)
            dist = np.linalg.norm(cp - p, axis=1)
            i = int(np.argmin(dist))
            if dist[i] <= radius and (best is None or dist[i] < best["distance_m"]):
                best = {"mesh": m, "distance_m": float(dist[i]), "point": cp[i]}
        return best

    def slab_above(self, p: np.ndarray, max_up: float):
        best = None
        for m in self.by_class.get("IfcSlab", []):
            if not (m.bbox_min[0] <= p[0] <= m.bbox_max[0] and m.bbox_min[1] <= p[1] <= m.bbox_max[1]):
                continue
            if m.bbox_max[2] <= p[2]:
                continue
            A, B, C = self.tris(m)
            t = float(ray_up_hits(p, A, B, C).min())
            if t <= max_up and (best is None or t < best["distance_m"]):
                best = {"mesh": m, "distance_m": t, "point": p + np.array([0, 0, t])}
        return best


# --------------------------------------------------------------------------- sampling
def eligible_segments(elements: list[MepElement], cfg: FeasibilityConfig) -> list[MepElement]:
    out = []
    for e in elements:
        d = e.derived
        if e.category != ElementCategory.SEGMENT or d.status != GeometryStatus.OK or d.axis_quality != "HIGH":
            continue
        if d.length.value < cfg.min_length_m or abs(d.orientation.value[2]) > HORIZONTAL_MAX_SLOPE:
            continue
        out.append(e)
    return sorted(out, key=lambda e: e.uid)


def stratified_sample(candidates: list[MepElement], cfg: FeasibilityConfig) -> list[MepElement]:
    """Round-robin over (storey, domain) groups with a fixed seed -> reproducible."""
    rng = np.random.RandomState(cfg.seed)
    groups: dict[tuple, list[MepElement]] = defaultdict(list)
    for e in candidates:
        key = (e.source.storey_name or "", e.domain.value.value if e.domain else "")
        groups[key].append(e)
    for g in groups.values():
        rng.shuffle(g)
    keys = sorted(groups)
    out: list[MepElement] = []
    while len(out) < cfg.n_samples and any(groups[k] for k in keys):
        for k in keys:
            if groups[k] and len(out) < cfg.n_samples:
                out.append(groups[k].pop())
    return out


# --------------------------------------------------------------------------- the test
def run_feasibility(
    elements: list[MepElement], meshes: list[HostMesh], cfg: FeasibilityConfig, host_load: dict, alignment: dict | None
) -> dict:
    hosts = _Hosts(meshes)
    cands = eligible_segments(elements, cfg)
    sample = stratified_sample(cands, cfg)
    samples = []
    for e in sample:
        d = e.derived
        s, t = np.array(d.start.value), np.array(d.end.value)
        stations = [s + (t - s) * k for k in np.linspace(0.0, 1.0, N_STATIONS)]
        half_section = max(d.cross_section.value) / 2 if d.cross_section else 0.0
        rec = {
            "mep_guid": e.source.guid, "model_id": e.model_id, "mep_class": e.source.ifc_class,
            "mep_type_domain": e.domain.value.value if e.domain else None,
            "systems": [x.name or x.guid for x in e.source.systems], "storey": e.source.storey_name,
            "dimensions": {k: getattr(e.source.dimensions, k).value if getattr(e.source.dimensions, k) else None
                           for k in ("diameter", "width", "height")},
            "centreline": {"start": d.start.value, "end": d.end.value, "midpoint": list(map(float, (s + t) / 2)),
                           "length_m": d.length.value, "cross_section_extents_m": d.cross_section.value,
                           "provenance": "DERIVED"},
            "hosts": {}, "geometry_query_status": "OK",
        }
        try:
            sa = None
            for p in stations:
                r = hosts.slab_above(p, cfg.max_slab_above_m)
                if r and (sa is None or r["distance_m"] < sa[0]["distance_m"]):
                    sa = (r, p)
            rec["hosts"]["slab_above"] = _fmt(sa[0], sa[1], half_section) if sa else _none(hosts, "IfcSlab")
            for key, cls in (("beam", "IfcBeam"), ("wall", "IfcWall"), ("column", "IfcColumn")):
                best = None
                for p in stations:
                    r = hosts.nearest(cls, p, cfg.search_radius_m)
                    if r and (best is None or r["distance_m"] < best[0]["distance_m"]):
                        best = (r, p)
                rec["hosts"][key] = _fmt(best[0], best[1], half_section) if best else _none(hosts, cls)
        except Exception as exc:  # report, never hide
            rec["geometry_query_status"] = f"ERROR: {type(exc).__name__}: {exc}"
        samples.append(rec)

    summary = {}
    for key in ("slab_above", "beam", "wall", "column"):
        st = defaultdict(int)
        dist = []
        for r in samples:
            h = r["hosts"].get(key, {"status": "NOT_RUN"})
            st[h["status"]] += 1
            if h["status"] == "OK":
                dist.append(h["distance_m"])
        summary[key] = {"status_counts": dict(st), "distance_m": _stats(dist)}
    return {
        "purpose": "Geometric host-candidate feasibility only. These are NOT valid supports.",
        "config": cfg.__dict__,
        "alignment_verdicts": None if alignment is None else {
            "pairs": [{"models": a["models"], "verdict": a["verdict"]} for a in alignment["pairs"]]},
        "host_geometry": host_load,
        "eligible_horizontal_segments": len(cands),
        "sampled": len(samples),
        "distance_method": f"minimum over {N_STATIONS} stations along the derived centre-line of the distance to host "
                           "triangles (slab above = first upward ray hit); an upper bound of the true minimum",
        "summary": summary,
        "samples": samples,
    }


def _fmt(r: dict, station: np.ndarray, half_section: float) -> dict:
    m: HostMesh = r["mesh"]
    cp = r["point"]
    out = {"status": "OK", "host_guid": m.guid, "host_model": m.model_id, "host_class": m.ifc_class, "host_name": m.name,
           "host_storey": m.storey, "distance_m": round(r["distance_m"], 4),
           "closest_point": [round(float(v), 4) for v in cp], "station": [round(float(v), 4) for v in station],
           "vertical_offset_m": round(float(cp[2] - station[2]), 4),
           "horizontal_offset_m": round(float(np.linalg.norm((cp - station)[:2])), 4),
           "provenance": "DERIVED"}
    if m.host_class == "IfcSlab":
        out["clearance_from_mep_top_m"] = round(r["distance_m"] - half_section, 4)
    return out


def _none(hosts: _Hosts, cls: str) -> dict:
    if not hosts.by_class.get(cls):
        return {"status": "NO_HOST_GEOMETRY_LOADED"}
    return {"status": "NONE_WITHIN_RANGE"}


def _stats(v: list[float]) -> dict | None:
    if not v:
        return None
    a = np.array(v)
    return {"n": len(v), "min": round(float(a.min()), 3), "median": round(float(np.median(a)), 3),
            "p90": round(float(np.percentile(a, 90)), 3), "max": round(float(a.max()), 3)}
