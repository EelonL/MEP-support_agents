"""Run-level support design: two-rod trapeze geometry, host search, rod-path / channel clash checks, loads and capacity, layout validation,
relocation and the revision loop. Everything numerical or geometric is here, deterministic, and reused by the agent tools (agents never compute).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Callable

import numpy as np
from pydantic import BaseModel, Field

from ..catalog.calculation import CalcStatus, SupportMemberSpan
from ..catalog.s36_logic import CHANNEL_CODE, S36Bundle, STANDARD_GRAVITY, check_fischer_channel, experimental_conservative_mapping
from ..design.tagged import Tagged
from ..design.workflow import CHANNEL_HEIGHT_M, CHANNEL_STOCK_M, ROD_STOCK, DesignParams, _span_mm
from .model import DuctRun, RunElementKind
from .fitting_support import FittingFace, FittingSupportRule, fitting_checks, place_fitting_first
from .spatial import Collision, CollisionClass, Scene
from .zones import PlanParams, SupportZone, ZoneStatus, usable_intervals

EmitFn = Callable[[str, str, dict], None]


def _build(ctx, x: float):
    ad = getattr(ctx, "adapter", None)
    return ad.build(x) if ad is not None else build_support(ctx, x)


def _validate(ctx, layout):
    ad = getattr(ctx, "adapter", None)
    return ad.validate(layout) if ad is not None else validate_layout(ctx, layout)


@dataclass
class Params5(DesignParams):
    max_end_overhang_m: float = 1.0
    warn_clearance_m: float = 0.025
    relocation_window_m: float = 1.5
    relocation_step_m: float = 0.05
    planning_slack: float = 0.9
    rod_radius_m: float = 0.005  # M10 nominal (fischer G M10 rod)
    min_support_separation_m: float = 0.10
    max_revisions: int = 12

    def plan(self) -> PlanParams:
        return PlanParams(self.max_spacing_m, self.end_offset_m, self.max_end_overhang_m, self.planning_slack, self.relocation_step_m)


@dataclass
class RunContext:
    run: DuctRun
    zones: list[SupportZone]
    scene: Scene
    bundle: S36Bundle
    params: Params5
    dims: dict[str, tuple[float, float]]  # element uid -> (horizontal width m, vertical height m)
    line_load_n_per_m: float
    nut_n: float
    assumptions: dict[str, Tagged] = field(default_factory=dict)
    cache: dict = field(default_factory=dict)
    adapter: object | None = None  # optional: an object with build(x) / validate(layout) / feasibility_row(x) so the same relocation and revision engine serves other assemblies (Sprint 5.5 pipes)
    fitting_rules: dict[str, FittingSupportRule] = field(default_factory=dict)
    fitting_faces: dict[tuple[str, str], FittingFace] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------ models
class Rod(BaseModel):
    side: str  # LEFT | RIGHT (relative to the run direction)
    xy: list[float]
    z_bottom: float
    z_top: float | None = None
    length_m: float | None = None
    stock_article: str | None = None
    stock_length_m: float | None = None
    host: dict | None = None
    status: str
    collisions: list[Collision] = Field(default_factory=list)


class ChannelGeom(BaseModel):
    a: list[float]
    b: list[float]
    cut_length_m: float
    span_mm: int
    section_m: float = CHANNEL_HEIGHT_M
    collisions: list[Collision] = Field(default_factory=list)


class SupportGeom(BaseModel):
    station: float
    element_uid: str
    centre: list[float]
    direction: list[float]
    normal: list[float]
    horizontal_width_m: float
    vertical_height_m: float
    channel: ChannelGeom
    rods: list[Rod]
    nearby_vertical_hosts: list[dict] = Field(default_factory=list)

    @property
    def rod_hosts_ok(self) -> bool:
        return all(r.host is not None for r in self.rods)

    @property
    def blocking(self) -> list[Collision]:
        return [c for r in self.rods for c in r.collisions if c.classification == CollisionClass.BLOCKING] + [c for c in self.channel.collisions if c.classification == CollisionClass.BLOCKING]

    @property
    def support_ok(self) -> bool:
        return self.rod_hosts_ok and all(r.stock_article for r in self.rods) and not self.blocking


class LayoutSupport(BaseModel):
    support_id: str
    station: float
    origin: str  # CANDIDATE:<id> | RELOCATED | INSERTED
    desired_station: float
    reason: str
    relocation: dict | None = None


class Layout(BaseModel):
    layout_id: str
    candidate_id: str
    parent: str | None = None
    supports: list[LayoutSupport]
    next_support_number: int
    id_prefix: str = "SUP"

    def ordered(self) -> list[LayoutSupport]:
        return sorted(self.supports, key=lambda s: s.station)

    def stations(self) -> list[float]:
        return [s.station for s in self.ordered()]


class CheckStatus(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    UNRESOLVED = "UNRESOLVED"


class Check(BaseModel):
    check_id: str
    subject: str
    status: CheckStatus
    message: str
    evidence: str = ""  # evidence classes this check depends on
    data: dict = Field(default_factory=dict)


class Overall(StrEnum):
    PASS = "PASS"
    PASS_WITH_WARNINGS = "PASS_WITH_WARNINGS"
    FAIL = "FAIL"
    UNRESOLVED = "UNRESOLVED"


class LayoutValidationResult(BaseModel):
    layout_id: str
    status: Overall
    geometric_status: str
    checks: list[Check]
    counts: dict[str, int]
    issues: list[Check]  # the FAIL checks, in the order the revision loop handles them


class Change(BaseModel):
    action: str  # RELOCATE | INSERT
    support_id: str
    from_station: float | None
    to_station: float
    distance_moved_m: float | None
    reason: str
    constraints_affected: list[str]
    assumptions_affected: list[str]


class DesignRevision(BaseModel):
    revision_id: str
    parent_revision: str | None
    candidate_id: str
    changes: list[Change]
    reason: str
    validation_before: dict
    validation_after: dict
    layout_after: str


# ------------------------------------------------------------------------------------------------ support geometry
def build_support(ctx: RunContext, station: float) -> SupportGeom:
    key = round(station, 4)
    if key in ctx.cache:
        return ctx.cache[key]
    p, run = ctx.params, ctx.run
    el = run.element_at(station)
    if el is None or el.kind != RunElementKind.LINEAR_SEGMENT:
        raise ValueError(f"station {station:.3f} is not on a linear segment")
    wh, hv = ctx.dims[el.uid]
    c = np.array(run.station_to_xyz(station))
    d = np.array(run.direction_at(station))
    uh = np.array([d[0], d[1], 0.0])
    uh = uh / np.linalg.norm(uh)
    n = np.cross(uh, np.array([0.0, 0.0, 1.0]))
    n = n / np.linalg.norm(n)
    z_bottom_duct = c[2] - hv / 2
    z_ch_c = z_bottom_duct - CHANNEL_HEIGHT_M / 2
    z_rod_bottom = z_bottom_duct - CHANNEL_HEIGHT_M
    half = wh / 2 + p.rod_offset_m
    cut = 2 * (half + p.channel_overhang_m)
    ch_a, ch_b = c + n * (half + p.channel_overhang_m), c - n * (half + p.channel_overhang_m)
    ch_a[2] = ch_b[2] = z_ch_c
    chan = ChannelGeom(a=[round(float(v), 4) for v in ch_a], b=[round(float(v), 4) for v in ch_b], cut_length_m=round(cut, 4), span_mm=_span_mm(wh, p))
    rods = []
    for side, sgn in (("LEFT", 1), ("RIGHT", -1)):
        rp = c + n * sgn * half
        hit = ctx.scene.first_hit_up(np.array([rp[0], rp[1], c[2] + hv / 2]), max_up=p.max_host_search_m)
        r = Rod(side=side, xy=[round(float(rp[0]), 4), round(float(rp[1]), 4)], z_bottom=round(float(z_rod_bottom), 4), status="NO_HOST_CANDIDATE_ABOVE")
        if hit is not None:
            m = hit["mesh"]
            rl = float(hit["point"][2] - z_rod_bottom)
            stock = next(((l, a) for l, a in ROD_STOCK if l >= rl), None)
            r = r.model_copy(update={"z_top": round(float(hit["point"][2]), 4), "length_m": round(rl, 4), "stock_article": stock[1] if stock else None, "stock_length_m": stock[0] if stock else None,
                                     "host": {"guid": m.guid, "model": m.model_id, "class": m.ifc_class, "name": m.name, "hit_point": [round(float(v), 4) for v in hit["point"]],
                                              "classification": "GEOMETRIC_HOST_CANDIDATE", "anchor_design": "NOT_PERFORMED"},
                                     "status": "OK" if stock else "ROD_LONGER_THAN_DOCUMENTED_STOCK_3M"})
            bottom = np.array([rp[0], rp[1], z_rod_bottom])
            r.collisions = ctx.scene.path_clearance(bottom, hit["point"], radius=p.rod_radius_m, warn_clearance=p.warn_clearance_m, subject=f"rod:{side}", target_host_guid=m.guid, end_adjoining_tol=0.05)
        rods.append(r)
    chan.collisions = ctx.scene.path_clearance(ch_a, ch_b, radius=CHANNEL_HEIGHT_M / 2, warn_clearance=p.warn_clearance_m, subject="channel",
                                               expected_guids={el.guid})
    nearby = ctx.scene.nearby_vertical_hosts(c)
    g = SupportGeom(station=round(station, 4), element_uid=el.uid, centre=[round(float(v), 4) for v in c], direction=[round(float(v), 4) for v in d], normal=[round(float(v), 4) for v in n],
                    horizontal_width_m=wh, vertical_height_m=hv, channel=chan, rods=rods, nearby_vertical_hosts=nearby[:3])
    ctx.cache[key] = g
    return g


def probe_station(ctx: RunContext, station: float) -> dict:
    """Cheap host-feasibility probe used while generating candidates (full clash checks come with validation)."""
    try:
        g = build_support(ctx, station)
    except ValueError as exc:
        return {"feasible": False, "note": str(exc)}
    if not g.rod_hosts_ok:
        return {"feasible": False, "note": "no host candidate above " + ", ".join(r.side for r in g.rods if r.host is None) + " rod"}
    if not g.support_ok:
        return {"feasible": False, "note": "rod/channel path blocked or rod longer than documented stock: " + "; ".join(f"{c.subject} vs {c.ifc_class} {c.name or ''}"[:70] for c in g.blocking)}
    return {"feasible": True, "note": "both rods reach a host candidate with a clear path"}


# ------------------------------------------------------------------------------------------------ loads and capacity
def tributary_lengths_run(ctx: RunContext, stations: list[float]) -> list[float]:
    """Tributary length of each support along the run (stationing continues across fittings). Duct beyond the end supports is limited to the registered
    end overhang; the load of any unresolved zone beyond that is carried by no support and is reported as UNRESOLVED."""
    L, ov = ctx.run.total_length_m, ctx.params.max_end_overhang_m
    out = []
    for i, x in enumerate(stations):
        left = (x - stations[i - 1]) / 2 if i else min(x, ov)
        right = (stations[i + 1] - x) / 2 if i < len(stations) - 1 else min(L - x, ov)
        out.append(left + right)
    return out


def support_capacity(ctx: RunContext, station: float, trib_m: float) -> dict:
    g = build_support(ctx, station)
    f_duct = ctx.line_load_n_per_m * trib_m
    calc = check_fischer_channel(ctx.bundle, CHANNEL_CODE, "LC1_CENTRAL_POINT", SupportMemberSpan(value_mm=float(g.channel.span_mm), reason="EXPERIMENTAL: duct width + 2 x rod offset, rounded up to 100 mm"),
                                 f_duct, mapping=experimental_conservative_mapping())
    sw = next((st.output.value for st in calc.steps if st.output_name == "self_weight"), 0.0)
    rod_force = (f_duct + sw) / ctx.params.rods_per_support
    return {"tributary_m": round(trib_m, 4), "duct_load_n": round(f_duct, 2), "channel_status": calc.result.status.value, "channel_utilisation": calc.result.utilisation, "channel_passes": calc.result.passes,
            "allowed_load_n": next((i.value for i in calc.inputs if i.name == "allowed_load"), None), "channel_unresolved": calc.result.unresolved_reasons, "rod_force_each_n": round(rod_force, 2),
            "nut_utilisation": round(rod_force / ctx.nut_n, 4), "nut_passes": rod_force <= ctx.nut_n, "rod_capacity": "NOT_CHECKED: rod tension capacity is not documented by fischer"}


# ------------------------------------------------------------------------------------------------ validation
def _in_unresolved(ctx: RunContext, a: float, b: float) -> bool:
    """True if [a, b] lies entirely inside zones whose status is UNRESOLVED."""
    if b - a <= 1e-9:
        return True
    pos = a
    for z in sorted(ctx.zones, key=lambda z: z.station_start):
        if z.status == ZoneStatus.UNRESOLVED and z.station_start - 1e-9 <= pos <= z.station_end + 1e-9:
            pos = max(pos, z.station_end)
            if pos >= b - 1e-9:
                return True
    return pos >= b - 1e-9


def validate_layout(ctx: RunContext, layout: Layout) -> LayoutValidationResult:
    p, run = ctx.params, ctx.run
    sups = layout.ordered()
    xs = [s.station for s in sups]
    L = run.total_length_m
    checks: list[Check] = []

    def add(cid, subject, status, msg, ev="", **data):
        checks.append(Check(check_id=cid, subject=subject, status=status, message=msg, evidence=ev, data=data))

    spacing_ev = "max_support_spacing: EXPERIMENTAL_ASSUMPTION"
    for row in fitting_checks(run, xs, ctx.fitting_rules, ctx.fitting_faces):
        status = {"PASS": CheckStatus.PASS, "FAIL": CheckStatus.FAIL,
                  "REVIEW": CheckStatus.UNRESOLVED}[row["status"]]
        data = {key: value for key, value in row.items() if key not in ("status", "reason")}
        add("R04.fitting", f"{row['fitting_uid']}:{row['side'] or 'RULE'}", status,
            row["reason"], row.get("rule_source", "NO_EVIDENCE"), **data)
    for i in range(len(xs) - 1):
        gap = xs[i + 1] - xs[i]
        ok = gap <= p.max_spacing_m + 1e-9
        add("spacing.gap", f"{sups[i].support_id}->{sups[i + 1].support_id}", CheckStatus.PASS if ok else CheckStatus.FAIL,
            f"gap {gap:.3f} m {'<=' if ok else '>'} registered maximum {p.max_spacing_m:g} m (measured along the run, across fittings)", spacing_ev, gap_m=round(gap, 4), a=xs[i], b=xs[i + 1])
    if xs:
        for side, gap, a, b in (("start", xs[0], 0.0, max(0.0, xs[0] - p.max_end_overhang_m)), ("end", L - xs[-1], min(L, xs[-1] + p.max_end_overhang_m), L)):
            if gap <= p.max_end_overhang_m + 1e-9:
                add(f"spacing.{side}_overhang", side, CheckStatus.PASS, f"{side} overhang {gap:.3f} m <= registered {p.max_end_overhang_m:g} m", "max_end_overhang: EXPERIMENTAL_ASSUMPTION", gap_m=round(gap, 4))
            elif _in_unresolved(ctx, a, b):
                add(f"spacing.{side}_overhang", side, CheckStatus.UNRESOLVED,
                    f"{side} overhang {gap:.3f} m exceeds {p.max_end_overhang_m:g} m, but the excess lies entirely in UNRESOLVED zone(s) (vertical riser / fitting): no evidence to support or exempt it",
                    "NO_EVIDENCE", gap_m=round(gap, 4), unresolved_interval=[round(a, 3), round(b, 3)])
            else:
                add(f"spacing.{side}_overhang", side, CheckStatus.FAIL, f"{side} overhang {gap:.3f} m exceeds registered {p.max_end_overhang_m:g} m", "max_end_overhang: EXPERIMENTAL_ASSUMPTION", gap_m=round(gap, 4))
    else:
        add("spacing.gap", "run", CheckStatus.FAIL, "no supports")
    trib = tributary_lengths_run(ctx, xs) if xs else []
    for s, tl in zip(sups, trib):
        sid = s.support_id
        z = next((z for z in ctx.zones if z.station_start - 1e-9 <= s.station <= z.station_end + 1e-9), None)
        add("zone.allowed", sid, CheckStatus.PASS if z and z.status == ZoneStatus.ALLOWED else CheckStatus.FAIL,
            f"station {s.station:.3f} m is in zone {z.zone_id if z else '-'} ({z.status.value if z else 'none'})", "EXPERIMENTAL_ASSUMPTION (straight horizontal segment allowed)")
        if not (z and z.status == ZoneStatus.ALLOWED):
            continue
        g = build_support(ctx, s.station)
        for r in g.rods:
            add("host.rod", f"{sid}:{r.side}", CheckStatus.PASS if r.host else CheckStatus.FAIL,
                (f"{r.host['class']} {r.host['name']} {r.length_m:.3f} m above the channel (GEOMETRIC_HOST_CANDIDATE)" if r.host else "no structural host candidate above this rod"), "DERIVED_VALUE (IFC geometry)",
                host=r.host)
            if r.host and not r.stock_article:
                add("assembly.rod_stock", f"{sid}:{r.side}", CheckStatus.FAIL, f"rod length {r.length_m:.2f} m exceeds the longest documented stock (3 m); no coupler is documented", "UNVERIFIED_SOURCE_DATA")
            blk = [c for c in r.collisions if c.classification == CollisionClass.BLOCKING]
            wrn = [c for c in r.collisions if c.classification == CollisionClass.CLEARANCE_WARNING]
            if blk:
                add("rod_path.clash", f"{sid}:{r.side}", CheckStatus.FAIL, "rod path blocked by " + "; ".join(f"{c.category} {c.ifc_class} {c.name or ''}"[:80] for c in blk), "DERIVED_VALUE (IFC geometry)", collisions=[c.model_dump() for c in blk])
            elif wrn:
                add("rod_path.clash", f"{sid}:{r.side}", CheckStatus.WARN, "rod path within the warning clearance of " + "; ".join(f"{c.ifc_class} {c.name or ''}"[:60] for c in wrn), "clearance: EXPERIMENTAL_ASSUMPTION",
                    collisions=[c.model_dump() for c in wrn])
            elif r.host:
                add("rod_path.clash", f"{sid}:{r.side}", CheckStatus.PASS, "no collision along the full rod path (target host excluded)", "DERIVED_VALUE (IFC geometry)")
        blk = [c for c in g.channel.collisions if c.classification == CollisionClass.BLOCKING]
        wrn = [c for c in g.channel.collisions if c.classification == CollisionClass.CLEARANCE_WARNING]
        add("channel.clash", sid, CheckStatus.FAIL if blk else CheckStatus.WARN if wrn else CheckStatus.PASS,
            ("channel blocked by " + "; ".join(f"{c.category} {c.ifc_class} {c.name or ''}"[:80] for c in blk)) if blk else ("channel within warning clearance of " + "; ".join(f"{c.ifc_class}" for c in wrn)) if wrn else "no collision (the supported duct resting on the channel is an expected assembly contact)",
            "DERIVED_VALUE (IFC geometry)", collisions=[c.model_dump() for c in blk + wrn])
        cap = support_capacity(ctx, s.station, tl)
        add("capacity.channel", sid, CheckStatus.PASS if cap["channel_status"] == CalcStatus.COMPUTED.value and cap["channel_passes"] else CheckStatus.UNRESOLVED if cap["channel_status"] != CalcStatus.COMPUTED.value else CheckStatus.FAIL,
            f"channel utilisation {cap['channel_utilisation']:.3f} (digitised LC1 chart, experimental load-case mapping, duct mass experimental)" if cap["channel_utilisation"] is not None else "channel capacity not computable",
            "UNVERIFIED_SOURCE_DATA + EXPERIMENTAL_ASSUMPTION (load case, duct mass)", **cap)
        add("capacity.nut", sid, CheckStatus.PASS if cap["nut_passes"] else CheckStatus.FAIL, f"rod joint force {cap['rod_force_each_n']:.0f} N vs recommended {ctx.nut_n:.0f} N (pipe-clamp table; applicability to a rod joint not established)",
            "UNVERIFIED_SOURCE_DATA", utilisation=cap["nut_utilisation"])
        add("capacity.rod", sid, CheckStatus.UNRESOLVED, cap["rod_capacity"], "NO_EVIDENCE")
    for z in ctx.zones:
        if z.status == ZoneStatus.UNRESOLVED and z.unresolved_decision:
            add("zone.unresolved", z.zone_id, CheckStatus.UNRESOLVED, f"{z.unresolved_decision}: {z.reason}", "NO_EVIDENCE", station=[round(z.station_start, 3), round(z.station_end, 3)])
    add("assembly.completeness", "assembly", CheckStatus.UNRESOLVED, "rods per support, duct-to-channel attachment and the FAW/nut quantities are not documented (caption-level evidence only)", "NO_EVIDENCE")
    add("loads.unresolved_zones", "run", CheckStatus.UNRESOLVED, "the duct weight inside UNRESOLVED zones beyond the registered end overhang is carried by no support in this design", "NO_EVIDENCE")
    statuses = [c.status for c in checks]
    geo_fail = any(c.status == CheckStatus.FAIL for c in checks)
    overall = Overall.FAIL if geo_fail else Overall.UNRESOLVED if CheckStatus.UNRESOLVED in statuses else Overall.PASS_WITH_WARNINGS if CheckStatus.WARN in statuses else Overall.PASS
    counts = {k.value: statuses.count(k) for k in CheckStatus}
    issues = [c for c in checks if c.status == CheckStatus.FAIL]
    return LayoutValidationResult(layout_id=layout.layout_id, status=overall, geometric_status="FAIL" if geo_fail else "NO_FAILURES", checks=checks, counts=counts, issues=issues)


# ------------------------------------------------------------------------------------------------ relocation and revision
def _stations_near(ctx: RunContext, x0: float) -> list[float]:
    p = ctx.params
    ivs = usable_intervals(ctx.zones, p.plan())
    out = []
    k = 0
    while k * p.relocation_step_m <= p.relocation_window_m + 1e-9:
        for sgn in ((1, -1) if k else (1,)):
            x = round(x0 + sgn * k * p.relocation_step_m, 4)
            if any(a - 1e-9 <= x <= b + 1e-9 for a, b in ivs):
                out.append(x)
        k += 1
    return out


def _violations(ctx, xs: list[float]) -> list[tuple]:
    """Spacing violations of a set of stations: ('gap', a, b), ('start', lo, x0), ('end', xN, hi). The adapter (if any) supplies its own, e.g. chain-aware, rules."""
    ad = getattr(ctx, "adapter", None)
    if ad is not None and hasattr(ad, "violations"):
        return ad.violations(xs)
    p, L = ctx.params, ctx.run.total_length_m
    xs = sorted(xs)
    out = [("gap", xs[i], xs[i + 1]) for i in range(len(xs) - 1) if xs[i + 1] - xs[i] > p.max_spacing_m + 1e-9]
    if xs and L - xs[-1] > p.max_end_overhang_m + 1e-9:
        out.append(("end", xs[-1], L))
    if xs and xs[0] - 0.0 > p.max_end_overhang_m + 1e-9 and not _in_unresolved(ctx, 0.0, xs[0] - p.max_end_overhang_m):
        out.append(("start", 0.0, xs[0]))
    return out


def _gaps_ok(ctx: RunContext, xs: list[float]) -> tuple[bool, list[str]]:
    bad = [f"{k} {a:.2f}->{b:.2f} = {b - a:.2f} m" for k, a, b in _violations(ctx, xs)]
    return (not bad), bad


def find_relocation(ctx: RunContext, layout: Layout, support_id: str, reason: str, emit: EmitFn | None = None) -> dict | None:
    """Search for an allowed station near the failing support. Returns a plan: {'changes': [...], 'note': ...} or None."""
    p = ctx.params
    cur = next(s for s in layout.supports if s.support_id == support_id)
    others = [s.station for s in layout.supports if s.support_id != support_id]
    first_conflict = None
    tested = 0
    for x in _stations_near(ctx, cur.station):
        if abs(x - cur.station) < 1e-9 or any(abs(x - o) < p.min_support_separation_m for o in others):
            continue
        tested += 1
        g = _build(ctx, x)
        if emit:
            emit("RELOCATION_TRY", "spatial_validation", {"support_id": support_id, "station": x, "delta_m": round(x - cur.station, 3), "support_ok": g.support_ok,
                                                           "message": f"Testing alternative station {x:.2f} m for {support_id}: {'feasible' if g.support_ok else 'blocked'}"})
        if not g.support_ok:
            continue
        ok, bad = _gaps_ok(ctx, others + [x])
        if ok:
            return {"changes": [Change(action="RELOCATE", support_id=support_id, from_station=cur.station, to_station=x, distance_moved_m=round(x - cur.station, 4), reason=reason,
                                       constraints_affected=["host availability", "rod-path clearance"], assumptions_affected=[])], "tested": tested}
        if first_conflict is None:
            first_conflict = (x, bad)
    if first_conflict is not None:  # relocation breaks the spacing: try to add one support in the violated gap
        x, bad = first_conflict
        ins = _find_insertion(ctx, others + [x], emit)
        if ins is not None:
            return {"changes": [Change(action="RELOCATE", support_id=support_id, from_station=cur.station, to_station=x, distance_moved_m=round(x - cur.station, 4), reason=reason,
                                       constraints_affected=["host availability", "rod-path clearance", "max_support_spacing (violated by this move)"], assumptions_affected=["max_support_spacing"]),
                                ins], "tested": tested, "spacing_conflict": bad}
    return None


def _find_insertion(ctx: RunContext, xs: list[float], emit: EmitFn | None = None, reason: str = "relocation would exceed the registered spacing") -> Change | None:
    """Insert one support at a station that passes the support checks and repairs the first violated gap / overhang."""
    p = ctx.params
    xs = sorted(xs)
    for kind, a, b in _violations(ctx, xs):
        lo, hi = (a, b)
        if kind == "gap":
            cands = sorted(set(round(x, 4) for x in _all_between(ctx, lo, hi)), key=lambda x: abs(x - (lo + hi) / 2))
            ok = lambda x: x - lo <= p.max_spacing_m + 1e-9 and hi - x <= p.max_spacing_m + 1e-9
        elif kind == "end":
            cands = sorted(set(round(x, 4) for x in _all_between(ctx, lo, hi)), key=lambda x: -x)
            ok = lambda x: x - lo <= p.max_spacing_m + 1e-9 and hi - x <= p.max_end_overhang_m + 1e-9
        else:  # start
            cands = sorted(set(round(x, 4) for x in _all_between(ctx, lo, hi)))
            ok = lambda x: hi - x <= p.max_spacing_m + 1e-9 and x - lo <= p.max_end_overhang_m + 1e-9
        for x in cands:
            if ok(x) and _build(ctx, x).support_ok:
                if emit:
                    emit("SUPPORT_INSERTED", "support_planning", {"station": x, "message": f"Inserting a support at {x:.2f} m to repair the {kind} {lo:.2f}->{hi:.2f} m"})
                return Change(action="INSERT", support_id="", from_station=None, to_station=x, distance_moved_m=None, reason=reason if kind == "gap" else f"{kind} overhang exceeds the registered limit",
                              constraints_affected=["max_support_spacing" if kind == "gap" else "max_end_overhang"], assumptions_affected=["max_support_spacing" if kind == "gap" else "max_end_overhang"])
        return None
    return None


def _all_between(ctx: RunContext, a: float, b: float) -> list[float]:
    p = ctx.params
    out = []
    for lo, hi in usable_intervals(ctx.zones, p.plan()):
        x = max(lo, a + p.min_support_separation_m)
        x = math.ceil(x / p.relocation_step_m - 1e-9) * p.relocation_step_m
        while x <= min(hi, b - p.min_support_separation_m) + 1e-9:
            out.append(round(x, 4))
            x += p.relocation_step_m
    return out


def apply_changes(layout: Layout, changes: list[Change], new_id: str) -> Layout:
    sups = [s.model_copy(deep=True) for s in layout.supports]
    n = layout.next_support_number
    out_changes = []
    for ch in changes:
        if ch.action == "RELOCATE":
            s = next(x for x in sups if x.support_id == ch.support_id)
            s.relocation = {"original_station": ch.from_station, "new_station": ch.to_station, "distance_moved_m": ch.distance_moved_m, "reason": ch.reason,
                            "constraints_affected": ch.constraints_affected, "assumptions_affected": ch.assumptions_affected}
            s.station, s.origin = ch.to_station, "RELOCATED"
        else:
            sid = f"{layout.id_prefix}-{n:03d}"
            n += 1
            ch.support_id = sid
            sups.append(LayoutSupport(support_id=sid, station=ch.to_station, origin="INSERTED", desired_station=ch.to_station, reason=ch.reason))
    return Layout(layout_id=new_id, candidate_id=layout.candidate_id, parent=layout.layout_id, supports=sups, next_support_number=n, id_prefix=layout.id_prefix)


def initial_layout(candidate_id: str, stations: list[float], layout_id: str = "V1", id_prefix: str = "SUP") -> Layout:
    sups = [LayoutSupport(support_id=f"{id_prefix}-{i + 1:03d}", station=x, origin=f"CANDIDATE:{candidate_id}", desired_station=x, reason="required to keep the run within the registered spacing") for i, x in enumerate(sorted(stations))]
    return Layout(layout_id=layout_id, candidate_id=candidate_id, supports=sups, next_support_number=len(sups) + 1, id_prefix=id_prefix)


def revision_step(ctx: RunContext, layout: Layout, val: LayoutValidationResult, skip: set[str], parent_rev: str | None, rev_no: int, emit: EmitFn | None = None, new_layout_id: str | None = None):
    """One revision: take the first FAIL issue that is not in ``skip`` and repair it (relocate; relocate + insert; insert). Returns
    (layout, validation, revision | None, unfixable | None); revision and unfixable are both None when no issue is left to handle."""
    def key(i):
        return i.subject.split(":")[0] if i.subject.startswith("SUP-") else f"{i.check_id}|{i.subject}"  # one repair attempt per failing support

    issue = next((i for i in val.issues if key(i) not in skip), None)
    if issue is None:
        return layout, val, None, None
    sid = issue.subject.split(":")[0] if issue.subject.startswith("SUP-") else None
    if emit:
        emit("LAYOUT_REVISION_STARTED", "support_planning", {"layout": layout.layout_id, "issue": issue.check_id, "subject": issue.subject,
                                                             "message": f"{layout.layout_id}: {issue.check_id} failed for {issue.subject}: {issue.message[:110]}"})
    if issue.check_id == "R04.fitting":
        current = layout.stations()
        proposed = place_fitting_first(ctx.run, current, ctx.fitting_rules, ctx.fitting_faces,
                                       usable_intervals(ctx.zones, ctx.params.plan()), ctx.params.max_spacing_m)
        additions = [x for x in proposed if all(abs(x - old) > 1e-6 for old in current)]
        face = ctx.fitting_faces.get((issue.data.get("fitting_uid"), issue.data.get("side")))
        additions.sort(key=lambda x: abs(x - face.station_m.value) if face else x)
        station = next((x for x in additions if all(abs(x - old) >= ctx.params.min_support_separation_m
                                                    for old in current) and _build(ctx, x).support_ok and
                        any(row["fitting_uid"] == issue.data.get("fitting_uid") and
                            row["side"] == issue.data.get("side") and row["status"] == "PASS"
                            for row in fitting_checks(ctx.run, current + [x], ctx.fitting_rules,
                                                      ctx.fitting_faces))), None)
        plan = ({"changes": [Change(action="INSERT", support_id="", from_station=None, to_station=station,
                                    distance_moved_m=None, reason=f"{issue.check_id}: {issue.message[:140]}",
                                    constraints_affected=["R04 fitting-side support"], assumptions_affected=[])]}
                if station is not None else None)
    elif sid and issue.check_id in ("host.rod", "rod_path.clash", "channel.clash", "assembly.rod_stock", "zone.allowed", "attachment.clash", "clamp.clash", "brace.feasible"):
        plan = find_relocation(ctx, layout, sid, f"{issue.check_id}: {issue.message[:140]}", emit)
    else:  # spacing failure: insert a support
        ch = _find_insertion(ctx, layout.stations(), emit, reason=f"{issue.check_id}: {issue.message[:140]}")
        plan = {"changes": [ch]} if ch else None
    if plan is None:
        skip.add(key(issue))
        if emit:
            emit("REVISION_FAILED", "support_planning", {"subject": issue.subject, "message": f"No deterministic repair found for {issue.check_id} at {issue.subject} within the relocation window"})
        return layout, val, None, {"layout": layout.layout_id, "check": issue.check_id, "subject": issue.subject, "message": issue.message, "tried": "relocation within the registered window; insertion"}
    nxt = apply_changes(layout, plan["changes"], new_layout_id or f"V{rev_no + 1}")
    nval = _validate(ctx, nxt)
    rev = DesignRevision(revision_id=f"REV-{rev_no}", parent_revision=parent_rev, candidate_id=layout.candidate_id, changes=plan["changes"],
                         reason=f"{issue.check_id} failed for {issue.subject}: {issue.message}", validation_before={"layout": layout.layout_id, "status": val.status.value, "counts": val.counts},
                         validation_after={"layout": nxt.layout_id, "status": nval.status.value, "counts": nval.counts}, layout_after=nxt.layout_id)
    for ch in plan["changes"]:
        if emit and ch.action == "RELOCATE":
            emit("SUPPORT_RELOCATED", "support_planning", {"support_id": ch.support_id, "from": ch.from_station, "to": ch.to_station,
                                                           "message": f"{ch.support_id} relocated by {ch.distance_moved_m:+.2f} m ({ch.from_station:.2f} -> {ch.to_station:.2f} m)"})
    return nxt, nval, rev, None


def revise_until_stable(ctx: RunContext, layout: Layout, emit: EmitFn | None = None):
    """Repeat revision_step until no repairable failure is left. Returns (final layout, revisions, validation of every version, unfixable failures)."""
    revisions, unfixable = [], []
    cur, val = layout, _validate(ctx, layout)
    validations = [val]
    skip: set[str] = set()
    parent = None
    while val.issues and len(revisions) < ctx.params.max_revisions:
        cur, val, rev, bad = revision_step(ctx, cur, val, skip, parent, len(revisions) + 1, emit)
        if bad:
            unfixable.append(bad)
        elif rev is None:
            break
        else:
            revisions.append(rev)
            validations.append(val)
            parent = rev.revision_id
    return cur, revisions, validations, unfixable


# ------------------------------------------------------------------------------------------------ global replanning
class FeasibilityMap(BaseModel):
    step_m: float
    stations: list[dict]  # {station, ok, warnings, reasons}
    infeasible_stretches: list[dict]


def feasibility_map(ctx: RunContext, emit: EmitFn | None = None) -> FeasibilityMap:
    """Full host / rod-path / channel feasibility of every usable station on the registered step grid. Deterministic; cached."""
    if "feasibility" in ctx.cache:
        return ctx.cache["feasibility"]
    p = ctx.params
    ivs = usable_intervals(ctx.zones, p.plan())
    rows = []
    for a, b in ivs:
        k = math.ceil(a / p.relocation_step_m - 1e-9)
        while k * p.relocation_step_m <= b + 1e-9:
            x = round(k * p.relocation_step_m, 4)
            if getattr(ctx, "adapter", None) is not None:
                row = ctx.adapter.feasibility_row(x)
                rows.append({"station": x, **row})
                k += 1
                continue
            g = build_support(ctx, x)
            reasons = []
            for r in g.rods:
                if r.host is None:
                    reasons.append(f"{r.side} rod: no host above")
                elif not r.stock_article:
                    reasons.append(f"{r.side} rod: longer than documented stock")
                for c in r.collisions:
                    if c.classification == CollisionClass.BLOCKING:
                        reasons.append(f"{r.side} rod blocked by {c.category} {c.ifc_class} {c.name or ''}"[:90])
            for c in g.channel.collisions:
                if c.classification == CollisionClass.BLOCKING:
                    reasons.append(f"channel blocked by {c.category} {c.ifc_class} {c.name or ''}"[:90])
            warns = sum(1 for r in g.rods for c in r.collisions if c.classification == CollisionClass.CLEARANCE_WARNING) + sum(1 for c in g.channel.collisions if c.classification == CollisionClass.CLEARANCE_WARNING)
            rows.append({"station": x, "ok": g.support_ok, "warnings": warns, "reasons": reasons})
            k += 1
    ok_x = [r["station"] for r in rows if r["ok"]]
    L = ctx.run.total_length_m
    stretches = []
    if getattr(ctx, "adapter", None) is not None and hasattr(ctx.adapter, "stretches"):
        fm = FeasibilityMap(step_m=p.relocation_step_m, stations=rows, infeasible_stretches=ctx.adapter.stretches(rows))
        ctx.cache["feasibility"] = fm
        if emit:
            emit("FEASIBILITY_MAP_COMPLETED", "spatial_validation", {"tested": len(rows), "feasible": len(ok_x), "unbridgeable_stretches": len(fm.infeasible_stretches),
                                                                     "message": f"Tested {len(rows)} stations: {len(ok_x)} feasible, {len(fm.infeasible_stretches)} stretch(es) cannot be bridged"})
        return fm
    pts = [None] + ok_x + [None]
    for lo, hi in zip(pts, pts[1:]):
        a = 0.0 if lo is None else lo
        b = L if hi is None else hi
        limit = p.max_end_overhang_m if (lo is None or hi is None) else p.max_spacing_m
        if b - a > limit + 1e-9 and not (lo is None and _in_unresolved(ctx, 0.0, max(0.0, b - p.max_end_overhang_m))):
            from collections import Counter

            cnt = Counter(reason for r in rows if a <= r["station"] <= b and not r["ok"] for reason in r["reasons"])
            stretches.append({"from": round(a, 3), "to": round(b, 3), "length_m": round(b - a, 3), "limit_m": limit, "stations_tested": sum(1 for r in rows if a <= r["station"] <= b),
                              "main_causes": [{"cause": c, "stations": n} for c, n in cnt.most_common(4)]})
    fm = FeasibilityMap(step_m=p.relocation_step_m, stations=rows, infeasible_stretches=stretches)
    ctx.cache["feasibility"] = fm
    if emit:
        emit("FEASIBILITY_MAP_COMPLETED", "spatial_validation", {"tested": len(rows), "feasible": len(ok_x), "unbridgeable_stretches": len(stretches),
                                                                 "message": f"Tested {len(rows)} stations: {len(ok_x)} feasible, {len(stretches)} stretch(es) longer than the registered spacing have no feasible support"})
    return fm


def replan_global(ctx: RunContext, emit: EmitFn | None = None) -> tuple[list[float] | None, FeasibilityMap]:
    """Minimum-support layout over all feasible stations satisfying the registered gaps (ties: fewest clearance warnings). None if none exists."""
    fm = feasibility_map(ctx, emit)
    ad = getattr(ctx, "adapter", None)
    if ad is not None and hasattr(ad, "replan"):
        return ad.replan(fm), fm
    p, L = ctx.params, ctx.run.total_length_m
    cand = [r for r in fm.stations if r["ok"]]
    n = len(cand)
    if n == 0:
        return None, fm
    INF = 10**9
    start_ok = lambda x: x <= p.max_end_overhang_m + 1e-9 or _in_unresolved(ctx, 0.0, x - p.max_end_overhang_m)
    cost = [INF] * n
    prev = [-1] * n
    for i, r in enumerate(cand):
        if start_ok(r["station"]):
            cost[i] = 1000 + r["warnings"]
    for i in range(n):
        if cost[i] >= INF:
            continue
        for j in range(i + 1, n):
            gap = cand[j]["station"] - cand[i]["station"]
            if gap > p.max_spacing_m + 1e-9:
                break
            if gap < p.min_support_separation_m:
                continue
            c = cost[i] + 1000 + cand[j]["warnings"]
            if c < cost[j]:
                cost[j], prev[j] = c, i
    ends = [i for i in range(n) if cost[i] < INF and L - cand[i]["station"] <= p.max_end_overhang_m + 1e-9]
    if not ends:
        return None, fm
    best = min(ends, key=lambda i: (cost[i], -cand[i]["station"]))
    out = []
    while best != -1:
        out.append(cand[best]["station"])
        best = prev[best]
    return sorted(out), fm


def best_effort_stations(ctx: RunContext, fm: FeasibilityMap) -> list[float]:
    """When no layout satisfies every registered constraint: the individually feasible stations, farthest-first within the spacing, jumping over
    unbridgeable stretches (they stay as FAIL spacing checks). Used only to show what CAN be supported; never presented as a valid design."""
    p = ctx.params
    ad = getattr(ctx, "adapter", None)
    if ad is not None and hasattr(ad, "best_effort"):
        return ad.best_effort(fm)
    ok = [r["station"] for r in fm.stations if r["ok"]]
    if not ok:
        return []
    out = [ok[0]]
    i = 0
    while i < len(ok) - 1:
        reach = [k for k in range(i + 1, len(ok)) if ok[k] - out[-1] <= p.max_spacing_m + 1e-9]
        j = reach[-1] if reach else i + 1
        out.append(ok[j])
        i = j
    return out
