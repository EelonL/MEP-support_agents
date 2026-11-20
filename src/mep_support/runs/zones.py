"""Support zones and layout candidates along a DuctRun.

No fitting rule is active by default. A fitting body, and a segment the documented assembly cannot serve
(not horizontal), is UNRESOLVED. Project-supplied fitting rules can add local
stations before spacing completion; they do not turn the fitting body into a
supportable zone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Callable

from pydantic import BaseModel, Field

from .model import DuctRun, RunElement, RunElementKind
from .fitting_support import FittingFace, FittingSupportRule, place_fitting_first

HORIZONTAL_MAX_SLOPE = math.sin(math.radians(5.0))


class ZoneStatus(StrEnum):
    REQUIRED = "REQUIRED"
    PREFERRED = "PREFERRED"
    ALLOWED = "ALLOWED"
    DISCOURAGED = "DISCOURAGED"
    FORBIDDEN = "FORBIDDEN"
    UNRESOLVED = "UNRESOLVED"


class SupportZone(BaseModel):
    zone_id: str
    station_start: float
    station_end: float
    element_uid: str
    element_kind: RunElementKind
    status: ZoneStatus
    basis: str  # evidence class of the status
    reason: str
    unresolved_decision: str | None = None


@dataclass
class PlanParams:
    max_spacing_m: float = 2.0
    end_offset_m: float = 0.30  # minimum distance of a support from a fitting face / zone edge
    max_end_overhang_m: float = 1.0
    planning_slack: float = 0.9  # candidate-generation parameter (not an engineering requirement)
    station_step_m: float = 0.05


def is_horizontal(run: DuctRun, el: RunElement) -> bool:
    if el.kind != RunElementKind.LINEAR_SEGMENT:
        return False
    d = run.direction_at((el.station_start + el.station_end) / 2)
    return abs(d[2]) <= HORIZONTAL_MAX_SLOPE


def build_zones(run: DuctRun) -> list[SupportZone]:
    zones = []
    for el in run.elements:
        if el.kind == RunElementKind.LINEAR_SEGMENT and is_horizontal(run, el):
            zones.append(SupportZone(zone_id=f"Z{el.index}", station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.ALLOWED,
                                     basis="EXPERIMENTAL_ASSUMPTION", reason="horizontal straight segment: no accessible source forbids or requires a support here; the registered edge offset applies"))
        elif el.kind == RunElementKind.LINEAR_SEGMENT:
            zones.append(SupportZone(zone_id=f"Z{el.index}", station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED,
                                     basis="NO_EVIDENCE", reason="not horizontal: the documented fischer assembly is a duct on a suspended channel; no evidence for supporting a vertical/inclined duct",
                                     unresolved_decision="how to support a non-horizontal duct section"))
        else:
            zones.append(SupportZone(zone_id=f"Z{el.index}", station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED,
                                     basis="NO_EVIDENCE", reason=f"{el.kind.value.lower()} body: no authoritative source states support requirements near this fitting (ETS NORD hanger-from-joint rules cover round ducts only)",
                                     unresolved_decision=f"support requirements at/near the {el.kind.value.lower()}"))
    return zones


def usable_intervals(zones: list[SupportZone], p: PlanParams) -> list[tuple[float, float]]:
    out = []
    for z in zones:
        if z.status == ZoneStatus.ALLOWED:
            a, b = z.station_start + p.end_offset_m, z.station_end - p.end_offset_m
            if b >= a:
                out.append((a, b))
    return out


def _snap_down(x: float, ivs, step: float) -> float | None:
    """Largest usable station <= x (on the step grid inside an interval)."""
    best = None
    for a, b in ivs:
        if x >= a - 1e-9:
            c = min(x, b)
            best = c if best is None or c > best else best
    return best


def _snap_nearest(x: float, ivs) -> float | None:
    best = None
    for a, b in ivs:
        c = min(max(x, a), b)
        if best is None or abs(c - x) < abs(best - x):
            best = c
    return best


class CandidateSupport(BaseModel):
    station: float
    zone_id: str | None
    zone_status: str | None
    host_feasible: bool | None = None
    host_note: str = ""
    gap_to_previous_m: float | None = None
    nearest_fitting_face_m: float | None = None
    nearest_fitting: str | None = None


class LayoutCandidate(BaseModel):
    candidate_id: str
    strategy: str
    reason: str
    supports: list[CandidateSupport]
    max_gap_m: float | None
    spacing_ok: bool
    start_gap_m: float
    end_gap_m: float
    n_host_infeasible: int = 0
    infeasible_reason: str | None = None


def _fitting_faces(run: DuctRun) -> list[tuple[float, str]]:
    faces = []
    for e in run.fittings:
        faces += [(e.station_start, e.name or e.uid), (e.station_end, e.name or e.uid)]
    return faces


def _zone_at(zones, x):
    for z in zones:
        if z.station_start - 1e-9 <= x <= z.station_end + 1e-9 and z.status == ZoneStatus.ALLOWED:
            return z
    return None


def _build_candidate(cid: str, strategy: str, reason: str, xs: list[float], run: DuctRun, zones, p: PlanParams, probe) -> LayoutCandidate:
    xs = sorted(xs)
    faces = _fitting_faces(run)
    sup = []
    for i, x in enumerate(xs):
        z = _zone_at(zones, x)
        d, nm = min(((abs(x - f), n) for f, n in faces), default=(None, None))
        pr = probe(x) if probe else None
        sup.append(CandidateSupport(station=round(x, 4), zone_id=z.zone_id if z else None, zone_status=z.status.value if z else "OUTSIDE_ALLOWED_ZONES",
                                    host_feasible=None if pr is None else pr["feasible"], host_note="" if pr is None else pr["note"],
                                    gap_to_previous_m=round(x - xs[i - 1], 4) if i else None,
                                    nearest_fitting_face_m=None if d is None else round(d, 4), nearest_fitting=nm))
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    start_gap, end_gap = (xs[0] if xs else run.total_length_m), (run.total_length_m - xs[-1] if xs else run.total_length_m)
    ok = bool(xs) and all(g <= p.max_spacing_m + 1e-9 for g in gaps) and all(s.zone_status == "ALLOWED" for s in sup)
    bad = sum(1 for s in sup if s.host_feasible is False)
    return LayoutCandidate(candidate_id=cid, strategy=strategy, reason=reason, supports=sup, max_gap_m=round(max(gaps), 4) if gaps else None, spacing_ok=ok, start_gap_m=round(start_gap, 4),
                           end_gap_m=round(end_gap, 4), n_host_infeasible=bad)


def _greedy(run: DuctRun, ivs, s_eff: float, p: PlanParams) -> list[float] | None:
    if not ivs:
        return None
    xs = [ivs[0][0]]
    L = run.total_length_m
    guard = 0
    while L - xs[-1] > p.max_end_overhang_m + 1e-9 and guard < 500:
        guard += 1
        nxt = _snap_down(xs[-1] + s_eff, ivs, p.station_step_m)
        if nxt is None or nxt <= xs[-1] + 1e-9:
            return None  # an unusable stretch longer than the spacing: no continuous layout
        xs.append(nxt)
    return xs


def generate_candidates(run: DuctRun, zones: list[SupportZone], p: PlanParams, probe: Callable[[float], dict] | None = None,
                        *, fitting_rules: dict[str, FittingSupportRule] | None = None,
                        fitting_faces: dict[tuple[str, str], FittingFace] | None = None) -> list[LayoutCandidate]:
    ivs = usable_intervals(zones, p)
    out: list[LayoutCandidate] = []
    seen: set[tuple] = set()

    def add(strategy, reason, xs):
        if not xs:
            return
        key = tuple(round(x, 2) for x in sorted(xs))
        if key in seen:
            return
        seen.add(key)
        out.append(_build_candidate(f"C{len(out) + 1}", strategy, reason, xs, run, zones, p, probe))

    g1 = _greedy(run, ivs, p.max_spacing_m, p)
    if fitting_rules:
        local = place_fitting_first(run, [], fitting_rules, fitting_faces or {}, ivs, p.max_spacing_m)
        if local:
            add("FITTING_FIRST", "project fitting-side supports placed before straight-duct spacing completion", local)
    add("GREEDY_FARTHEST", "fewest supports: each next support as far as the registered maximum spacing allows, only inside ALLOWED zones", g1)
    g2 = _greedy(run, ivs, p.max_spacing_m * p.planning_slack, p)
    add("GREEDY_WITH_SLACK", f"as GREEDY_FARTHEST with spacing x{p.planning_slack}: leaves slack so a relocation does not immediately break the spacing", g2)
    if g1:  # even split between the first and last support of the greedy layout, snapped into the allowed zones
        n = len(g1)
        lo, hi = g1[0], max(g1[-1], run.total_length_m - p.end_offset_m)
        hi = _snap_nearest(min(hi, run.total_length_m - p.end_offset_m), ivs) or g1[-1]
        xs = [_snap_nearest(lo + (hi - lo) * i / max(n - 1, 1), ivs) for i in range(n)]
        add("EVEN_PITCH", "same count as the minimal layout, spread evenly over the run and snapped into ALLOWED zones", [x for x in xs if x is not None])
    br = []
    for a, b in ivs:  # bracket every usable interval at both edges (so each fitting has a support on its near side), then fill to the spacing limit
        br += [a, b]
    br = sorted(set(round(x, 4) for x in br))
    filled = list(br)
    changed = True
    while changed:
        changed = False
        filled.sort()
        for x0, x1 in zip(filled, filled[1:]):
            if x1 - x0 > p.max_spacing_m + 1e-9:
                same_iv = next((iv for iv in ivs if iv[0] - 1e-9 <= x0 and x1 <= iv[1] + 1e-9), None)
                if same_iv:
                    filled.append(round((x0 + x1) / 2, 4))
                    changed = True
                    break
    if filled and run.total_length_m - filled[-1] <= p.max_end_overhang_m + 1e-9:
        add("FITTING_BRACKET", "a support on the near side of every fitting (registered edge offset), then filled to the spacing limit; heuristic, not an engineering rule", filled)
    return out
