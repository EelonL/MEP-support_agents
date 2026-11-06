"""DuctRun: a continuous rectangular duct run reconstructed from IFC-known connectivity, with continuous stationing across fittings.

Connectivity authority: the IFC port connections (topology edges with source IFC_PORT). Geometry: segment centre-lines come from the extractor
(DERIVED); fitting centre-lines are NOT in the IFC as geometry the extractor can read (no port positions), so an elbow path is constructed from
the two adjacent segment axes (circular arc tangent to both when the tangent lengths agree, otherwise a quadratic Bezier). Those fitting paths
are flagged lower-confidence and are never presented as IFC data.
"""

from __future__ import annotations

import math
import re
from enum import StrEnum

import networkx as nx
import numpy as np
from pydantic import BaseModel, Field

from ..domain import ElementCategory, GeometryStatus, MepElement


class RunElementKind(StrEnum):
    LINEAR_SEGMENT = "LINEAR_SEGMENT"
    ELBOW = "ELBOW"
    TEE = "TEE"
    TRANSITION = "TRANSITION"
    OTHER_FITTING = "OTHER_FITTING"
    UNKNOWN = "UNKNOWN"


def classify_fitting(e: MepElement) -> tuple[RunElementKind, str]:
    """Kind from the Revit family name (the IFC predefined type is unset for these fittings). Returns (kind, subtype)."""
    if e.category == ElementCategory.SEGMENT:
        return RunElementKind.LINEAR_SEGMENT, ""
    n = (e.source.name or "") + " " + (e.source.type_name or "")
    low = n.lower()
    word = lambda w: re.search(rf"(?<![a-z]){w}(?![a-z])", low) is not None  # '_' and ':' separate words in family names such as M_Tee - Generic
    if "valve" in low:
        return RunElementKind.OTHER_FITTING, "VALVE"
    if word("elbow") or word("bend"):
        return RunElementKind.ELBOW, "ELBOW"
    if "takeoff" in low or "take off" in low or "tap" in low.split(":")[0]:
        return RunElementKind.OTHER_FITTING, "TAKEOFF"
    if word("tee") or word("wye") or word("cross"):
        return RunElementKind.TEE, "TEE"
    if word("transition") or word("reducer"):
        return RunElementKind.TRANSITION, "TRANSITION"
    if word("coupling") or word("union"):
        return RunElementKind.OTHER_FITTING, "COUPLING"
    if e.category == ElementCategory.FITTING:
        return RunElementKind.OTHER_FITTING, "OTHER"
    return RunElementKind.UNKNOWN, ""


class RunElement(BaseModel):
    index: int
    uid: str
    guid: str
    ifc_class: str
    name: str | None
    kind: RunElementKind
    subtype: str = ""
    station_start: float
    station_end: float
    path: list[list[float]]  # polyline, world metres
    length: float
    geometry_method: str  # IFC_AXIS | ARC_FROM_ADJACENT_AXES | BEZIER_FROM_ADJACENT_AXES | STRAIGHT_CONNECTOR
    confidence: str  # HIGH (IFC axis) | MEDIUM (constructed fitting path)
    cross_section_m: list[float] | None = None
    provenance: str = "DERIVED"


class RunBoundary(BaseModel):
    side: str  # START | END
    station: float
    xyz: list[float]
    boundary_element_uid: str | None
    boundary_element_name: str | None
    boundary_kind: RunElementKind | None
    reason: str


class RunBranch(BaseModel):
    at_station: float | None
    element_uid: str
    element_name: str | None
    kind: str
    traversed: bool = False
    reason: str


class DuctRun(BaseModel):
    run_id: str
    system: str | None
    section_mm: list[float]
    elements: list[RunElement]
    total_length_m: float
    start_boundary: RunBoundary
    end_boundary: RunBoundary
    branches: list[RunBranch]
    geometry_confidence: str
    connectivity_provenance: str = "IFC_PORT (topology edges; no geometric inference used to join elements)"
    seed_uid: str
    notes: list[str] = Field(default_factory=list)

    @property
    def segments(self) -> list[RunElement]:
        return [e for e in self.elements if e.kind == RunElementKind.LINEAR_SEGMENT]

    @property
    def fittings(self) -> list[RunElement]:
        return [e for e in self.elements if e.kind != RunElementKind.LINEAR_SEGMENT]

    # ---- stationing -------------------------------------------------------------------------------------
    def element_at(self, station: float) -> RunElement | None:
        if station < -1e-9 or station > self.total_length_m + 1e-9:
            return None
        for e in self.elements:
            if e.station_start - 1e-9 <= station <= e.station_end + 1e-9:
                return e
        return None

    def station_to_xyz(self, station: float) -> list[float]:
        e = self.element_at(station)
        if e is None:
            raise ValueError(f"station {station} outside the run [0, {self.total_length_m}]")
        return _point_on_path(np.asarray(e.path, float), station - e.station_start)

    def direction_at(self, station: float) -> list[float]:
        e = self.element_at(station)
        if e is None:
            raise ValueError("station outside the run")
        P = np.asarray(e.path, float)
        seg_len = np.linalg.norm(np.diff(P, axis=0), axis=1)
        cum = np.concatenate([[0], np.cumsum(seg_len)])
        i = int(np.clip(np.searchsorted(cum, station - e.station_start, side="right") - 1, 0, len(seg_len) - 1))
        d = P[i + 1] - P[i]
        return (d / np.linalg.norm(d)).tolist()

    def xyz_to_station(self, xyz, tol_m: float = 0.05) -> float | None:
        """Station of the nearest point on the run centre-line within ``tol_m``; None if farther or ambiguous (two far-apart stations equally close)."""
        p = np.asarray(xyz, float)
        best = []
        for e in self.elements:
            P = np.asarray(e.path, float)
            seg_len = np.linalg.norm(np.diff(P, axis=0), axis=1)
            cum = np.concatenate([[0], np.cumsum(seg_len)])
            for i in range(len(P) - 1):
                a, b = P[i], P[i + 1]
                ab = b - a
                t = float(np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0, 1))
                d = float(np.linalg.norm(p - (a + t * ab)))
                best.append((d, e.station_start + cum[i] + t * seg_len[i]))
        best.sort()
        if not best or best[0][0] > tol_m:
            return None
        for d, st in best[1:]:
            if d > best[0][0] + 1e-6 + 0.5 * tol_m:
                break
            if abs(st - best[0][1]) > 0.25:
                return None  # ambiguous
        return best[0][1]


def _point_on_path(P: np.ndarray, s: float) -> list[float]:
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    s = float(np.clip(s, 0, cum[-1]))
    i = int(np.clip(np.searchsorted(cum, s, side="right") - 1, 0, len(seg) - 1))
    t = (s - cum[i]) / seg[i] if seg[i] > 0 else 0.0
    return (P[i] + t * (P[i + 1] - P[i])).tolist()


# ------------------------------------------------------------------------------------------------ fitting path construction
def _line_intersection(p1, d1, p2, d2):
    """Closest points between lines p1+s*d1 and p2+t*d2 (3D). Returns (s, t, gap) or None if parallel."""
    A = np.array([[np.dot(d1, d1), -np.dot(d1, d2)], [np.dot(d1, d2), -np.dot(d2, d2)]])
    if abs(np.linalg.det(A)) < 1e-9:
        return None
    b = np.array([np.dot(p2 - p1, d1), np.dot(p2 - p1, d2)])
    s, t = np.linalg.solve(A, b)
    return float(s), float(t), float(np.linalg.norm((p1 + s * d1) - (p2 + t * d2)))


def fitting_path(a: np.ndarray, da: np.ndarray, b: np.ndarray, db: np.ndarray, n: int = 48) -> tuple[np.ndarray, str]:
    """Path from segment end ``a`` (leaving along ``da``) to the next segment start ``b`` (continuing along ``db``)."""
    if np.linalg.norm(np.cross(da, db)) < 1e-3:  # collinear: straight connector
        return np.array([a, b]), "STRAIGHT_CONNECTOR"
    hit = _line_intersection(a, da, b, -db)
    if hit is None or hit[2] > 0.05:
        c = (a + b) / 2  # axes do not meet (offset): quadratic Bezier through the mid-point as control
        method = "BEZIER_FROM_ADJACENT_AXES"
    else:
        s, t, _ = hit
        c = a + s * da
        T1, T2 = abs(s), abs(t)
        if abs(T1 - T2) <= 0.02 and s > 0 and t > 0:  # equal tangent lengths: circular arc tangent to both axes
            theta = math.acos(np.clip(np.dot(da, db), -1, 1))  # turning angle
            r = T1 / math.tan(theta / 2)
            m = ((a - c) / np.linalg.norm(a - c) + (b - c) / np.linalg.norm(b - c))
            m = m / np.linalg.norm(m)
            centre = c + m * (r / math.cos(theta / 2))  # on the bisector at r / sin(interior angle / 2)
            u0, u1 = (a - centre), (b - centre)
            ang = math.acos(np.clip(np.dot(u0, u1) / (np.linalg.norm(u0) * np.linalg.norm(u1)), -1, 1))
            nrm = np.cross(u0, u1)
            nrm = nrm / np.linalg.norm(nrm)
            pts = []
            for k in range(n + 1):
                phi = ang * k / n
                pts.append(centre + u0 * math.cos(phi) + np.cross(nrm, u0) * math.sin(phi))
            return np.array(pts), "ARC_FROM_ADJACENT_AXES"
        method = "BEZIER_FROM_ADJACENT_AXES"
    ts = np.linspace(0, 1, n + 1)
    return np.array([(1 - t) ** 2 * a + 2 * (1 - t) * t * c + t * t * b for t in ts]), method


def _path_len(P: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(P, axis=0), axis=1).sum())


# ------------------------------------------------------------------------------------------------ reconstruction
def _section(e: MepElement) -> tuple[float, float] | None:
    cs = e.derived.cross_section
    return tuple(sorted(cs.value)) if cs else None


def _same_section(e: MepElement, ref: tuple[float, float], tol: float) -> bool:
    s = _section(e)
    return s is not None and all(abs(a - b) <= tol for a, b in zip(s, ref))


def _axis(e: MepElement) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    s, t = np.array(e.derived.start.value), np.array(e.derived.end.value)
    u = (t - s) / np.linalg.norm(t - s)
    return s, t, u


def reconstruct_run(elements: list[MepElement], topo, seed_uid: str, section_tol_m: float = 0.005, collinear_deg: float = 10.0, system: str | None = None,
                    element_by_uid: dict[str, MepElement] | None = None) -> DuctRun:
    g: nx.MultiGraph | nx.Graph = topo.graph
    by = element_by_uid if element_by_uid is not None else {e.uid: e for e in elements}
    seed = by[seed_uid]
    ref = _section(seed)
    cos_lim = math.cos(math.radians(collinear_deg))
    branches: list[RunBranch] = []
    notes: list[str] = []

    def end_connected_fittings(seg: MepElement) -> tuple[list[str], list[str]]:
        """Neighbours that attach beyond the segment's ends (run continuation) vs taps along its length (branches)."""
        s, t, u = _axis(seg)
        L = float(np.linalg.norm(t - s))
        ends, taps = [], []
        for v in g.neighbors(seg.uid):
            ev = by.get(v)
            if ev is None or ev.derived.centroid is None:
                continue
            c = np.array(ev.derived.centroid.value)
            par = float(np.dot(c - s, u))
            (ends if (par < 0.0 or par > L) else taps).append(v)
        return ends, taps

    def seg_end_toward(seg: MepElement, fit: MepElement) -> tuple[np.ndarray, np.ndarray]:
        s, t, u = _axis(seg)
        c = np.array(fit.derived.centroid.value)
        return (s, -u) if np.linalg.norm(c - s) <= np.linalg.norm(c - t) else (t, u)  # (end point, outward direction)

    # ---- walk outwards from the seed in both directions; chain = list of ("seg"|"fit", element)
    def walk(first_dir: int) -> tuple[list[MepElement], RunBoundary | None, tuple[str, str, str] | None]:
        chain: list[MepElement] = []
        cur, prev = seed, None
        ends, taps = end_connected_fittings(seed)
        # pick the end-connected fitting on the requested side of the seed axis
        s0, t0, u0 = _axis(seed)
        cand = []
        for v in ends:
            par = float(np.dot(np.array(by[v].derived.centroid.value) - s0, u0))
            if (par > 0) == (first_dir > 0):
                cand.append(v)
        if first_dir == 1:
            for v in taps:
                branches.append(RunBranch(at_station=None, element_uid=v, element_name=by[v].source.name, kind=classify_fitting(by[v])[1] or "FITTING", reason="tap along the segment (not an end connection)"))
        if not cand:
            return chain, None, ("NONE", "", "segment end connects to nothing in the IFC graph")
        nxt = by[cand[0]] if len(cand) == 1 else None
        if nxt is None:
            return chain, None, ("AMBIGUOUS", cand[0], f"{len(cand)} fittings on one end of {seed.source.name}")
        prev, cur = seed, nxt
        guard = 0
        while guard < 200:
            guard += 1
            kind, sub = classify_fitting(cur)
            if cur.category == ElementCategory.SEGMENT:
                chain.append(cur)
                ends_c, taps_c = end_connected_fittings(cur)
                for v in taps_c:
                    branches.append(RunBranch(at_station=None, element_uid=v, element_name=by[v].source.name, kind=classify_fitting(by[v])[1] or "FITTING", reason="tap along the segment"))
                forward = [v for v in ends_c if v != prev.uid]
                if not forward:
                    return chain, None, ("NONE", "", "segment end connects to nothing")
                if len(forward) > 1:
                    return chain, None, ("AMBIGUOUS", forward[0], "more than one fitting at a segment end")
                prev, cur = cur, by[forward[0]]
                continue
            # a fitting
            if kind == RunElementKind.ELBOW:
                onward = [v for v in g.neighbors(cur.uid) if v != prev.uid and by.get(v) is not None]
                segs = [by[v] for v in onward if by[v].category == ElementCategory.SEGMENT and _same_section(by[v], ref, section_tol_m)]
                if len(segs) == 1 and len(onward) == 1:
                    chain.append(cur)
                    prev, cur = cur, segs[0]
                    continue
                return chain, None, ("BOUNDARY", cur.uid, f"elbow does not lead to exactly one same-size segment ({len(onward)} onward neighbours)")
            if kind == RunElementKind.OTHER_FITTING and sub in ("COUPLING", "VALVE"):
                onward = [v for v in g.neighbors(cur.uid) if v != prev.uid and by.get(v) is not None]
                segs = [by[v] for v in onward if by[v].category == ElementCategory.SEGMENT and _same_section(by[v], ref, section_tol_m)]
                if len(segs) == 1 and len(onward) == 1:
                    chain.append(cur)
                    prev, cur = cur, segs[0]
                    continue
                return chain, None, ("BOUNDARY", cur.uid, f"{sub.lower()} does not lead to exactly one same-size segment ({len(onward)} onward neighbours)")
            if kind in (RunElementKind.TEE, RunElementKind.OTHER_FITTING):
                onward = [v for v in g.neighbors(cur.uid) if v != prev.uid and by.get(v) is not None]
                segs = [by[v] for v in onward if by[v].category == ElementCategory.SEGMENT and _same_section(by[v], ref, section_tol_m)]
                p_end, p_dir = seg_end_toward(prev, cur) if prev.category == ElementCategory.SEGMENT else (None, None)
                through = []
                if p_dir is not None:
                    for sg in segs:
                        sp, ep, up = _axis(sg)
                        c = np.array(cur.derived.centroid.value)
                        out = up if np.linalg.norm(c - sp) <= np.linalg.norm(c - ep) else -up
                        if float(np.dot(out, p_dir)) >= cos_lim:
                            through.append(sg)
                for v in onward:
                    if all(v != t.uid for t in through):
                        branches.append(RunBranch(at_station=None, element_uid=v, element_name=by[v].source.name, kind=(classify_fitting(by[v])[1] or by[v].category.value),
                                                  reason=f"leaves {sub or kind.value} {cur.source.name}: not collinear with the run or a different size"))
                if len(through) == 1:
                    chain.append(cur)
                    prev, cur = cur, through[0]
                    continue
                return chain, None, ("BOUNDARY", cur.uid, f"{sub or kind.value}: no collinear same-size continuation (the run is the branch of this junction)")
            if kind == RunElementKind.TRANSITION:
                return chain, None, ("BOUNDARY", cur.uid, "transition: the cross-section changes, so the run (and its loads) ends here")
            return chain, None, ("BOUNDARY", cur.uid, f"{cur.source.ifc_class} {cur.source.name}: not traversed")
        return chain, None, ("BOUNDARY", cur.uid, "traversal limit")

    back_chain, _, back_end = walk(-1)
    fwd_chain, _, fwd_end = walk(1)
    branches = [b for i, b in enumerate(branches) if all(b.element_uid != c.element_uid for c in branches[:i])]
    ordered: list[MepElement] = list(reversed(back_chain)) + [seed] + fwd_chain
    # orientation: station 0 is the end reached by walking against the seed segment's extracted axis direction (deterministic)
    end_a, end_b = back_end, fwd_end

    # ---- geometry and stationing
    pts_prev = None
    elems: list[RunElement] = []
    station = 0.0
    for i, e in enumerate(ordered):
        if e.category == ElementCategory.SEGMENT:
            s, t, u = _axis(e)
            if pts_prev is not None:
                nxt_pt = s if np.linalg.norm(s - pts_prev) <= np.linalg.norm(t - pts_prev) else t
                a, b = (s, t) if nxt_pt is s else (t, s)
            else:  # first segment: orient away from the first fitting if there is one, else as extracted
                if i + 1 < len(ordered):
                    c = np.array(ordered[i + 1].derived.centroid.value)
                    a, b = (s, t) if np.linalg.norm(c - t) <= np.linalg.norm(c - s) else (t, s)
                else:
                    a, b = s, t
            P = np.array([a, b])
            elems.append(RunElement(index=i, uid=e.uid, guid=e.source.guid, ifc_class=e.source.ifc_class, name=e.source.name, kind=RunElementKind.LINEAR_SEGMENT,
                                    station_start=station, station_end=station + _path_len(P), path=P.tolist(), length=_path_len(P), geometry_method="IFC_AXIS", confidence="HIGH",
                                    cross_section_m=list(_section(e) or [])))
            station += _path_len(P)
            pts_prev = b
        else:
            kind, sub = classify_fitting(e)
            prev_seg = ordered[i - 1] if i > 0 else None
            next_seg = ordered[i + 1] if i + 1 < len(ordered) else None
            if prev_seg is None or next_seg is None:
                raise RuntimeError("a fitting at the run boundary was included in the chain")
            a_el, b_el = elems[-1], None
            a = np.array(a_el.path[-1])
            da = np.array(a_el.path[-1]) - np.array(a_el.path[-2])
            da = da / np.linalg.norm(da)
            s, t, u = _axis(next_seg)
            b, db_dir = (s, u) if np.linalg.norm(s - a) <= np.linalg.norm(t - a) else (t, -u)
            P, method = fitting_path(a, da, b, db_dir)
            elems.append(RunElement(index=i, uid=e.uid, guid=e.source.guid, ifc_class=e.source.ifc_class, name=e.source.name, kind=kind, subtype=sub, station_start=station,
                                    station_end=station + _path_len(P), path=P.tolist(), length=_path_len(P), geometry_method=method, confidence="MEDIUM"))
            station += _path_len(P)
            pts_prev = P[-1]
    total = station

    def boundary(side: str, info, st: float, xyz) -> RunBoundary:
        kind_, uid_, why = info
        el = by.get(uid_) if uid_ else None
        return RunBoundary(side=side, station=round(st, 4), xyz=[round(float(v), 4) for v in xyz], boundary_element_uid=uid_ or None,
                           boundary_element_name=el.source.name if el else None, boundary_kind=classify_fitting(el)[0] if el else None, reason=why)

    # re-order so that the START boundary corresponds to the "back" walk, END to the "forward" walk
    start_b = boundary("START", end_a, 0.0, elems[0].path[0])
    end_b = boundary("END", end_b, total, elems[-1].path[-1])
    # branch stations: project the branch fitting centroid onto the run
    run_stub = DuctRun(run_id="", system=system, section_mm=[round(v * 1000, 1) for v in ref], elements=elems, total_length_m=float(total), start_boundary=start_b, end_boundary=end_b,
                       branches=[], geometry_confidence="", seed_uid=seed_uid)
    for b in branches:
        ev = by[b.element_uid]
        st = run_stub.xyz_to_station(ev.derived.centroid.value, tol_m=1.5) if ev.derived.centroid else None
        b.at_station = None if st is None else round(st, 3)
    guids = ",".join(e.guid for e in elems)
    import hashlib

    rid = "RUN-" + hashlib.sha1(guids.encode()).hexdigest()[:8]
    conf = "HIGH" if all(e.confidence == "HIGH" for e in elems) else "MEDIUM (fitting paths are constructed from the adjacent segment axes, not read from the IFC)"
    if any(e.geometry_method == "BEZIER_FROM_ADJACENT_AXES" for e in elems):
        notes.append("at least one fitting path is a Bezier because the adjacent axes do not meet or the tangent lengths differ")
    return run_stub.model_copy(update={"run_id": rid, "branches": sorted(branches, key=lambda x: (x.at_station is None, x.at_station or 0)), "geometry_confidence": conf, "notes": notes})
