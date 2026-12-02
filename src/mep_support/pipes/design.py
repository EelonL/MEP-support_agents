"""Pipe gravity-support design: zones, chain-aware layout candidates, attachment geometry (clamp + vertical rod + host), clash checks, validation.

Scope: GRAVITY supports of HORIZONTAL regions only (design objects SUP-G-nnn). Restraint, fixed point, guide and vertical-riser functions are carried as unresolved
requirements by pipes/functions.py; this module never places them and never invents their forces.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from pydantic import BaseModel, Field

from ..catalog.pipe_catalog import CatalogueRow
from ..design.tagged import Tagged
from ..design.workflow import ROD_STOCK
from ..runs.model import RunElementKind
from ..runs.fitting_support import fitting_type
from ..runs.spatial import Collision, CollisionClass, Scene
from ..runs.support_design import Check, CheckStatus, Layout, LayoutValidationResult, Overall, Params5, Rod, RunContext, _in_unresolved
from ..runs.zones import CandidateSupport, LayoutCandidate, PlanParams, SupportZone, ZoneStatus, _build_candidate, usable_intervals
from .functions import LoadCaseSet, RequiredSupportFunction, ServiceClassification
from .model import PipeOrientation, PipeRegionKind, PipeRun
from .products import ClampAssessment, Compatibility, find_compatible_beam_clamps
from .rules import RuleLookup

VERTICAL_DECISION = "UNRESOLVED_VERTICAL_SUPPORT_DESIGN"
FITTING_DECISION = "FITTING_SUPPORT_RULE_NOT_DOCUMENTED"
NONHORIZONTAL_DECISION = "UNRESOLVED_NON_HORIZONTAL_SUPPORT_DESIGN"
MAX_ROD_STOCK_M = ROD_STOCK[-1][0]


@dataclass
class PipeParams(Params5):
    max_spacing_m: float = 5.3
    end_offset_m: float = 0.10
    max_end_overhang_m: float = 2.65
    relocation_step_m: float = 0.1
    relocation_window_m: float = 1.5
    clamp_width_m: float = 0.04  # proxy: the catalogue prints no clamp dimensions
    clamp_margin_m: float = 0.02  # proxy envelope beyond the pipe surface
    rod_thread: str = "M10"
    max_host_search_m: float = 12.0


@dataclass
class PipeContext(RunContext):
    pipe_run: PipeRun | None = None
    lookup: RuleLookup | None = None
    clamp: ClampAssessment | None = None
    clamp_alternatives: list[ClampAssessment] = field(default_factory=list)
    functions: list[RequiredSupportFunction] = field(default_factory=list)
    loadcases: LoadCaseSet | None = None
    service: ServiceClassification | None = None
    catalogue_rows: list[CatalogueRow] = field(default_factory=list)
    host_info: dict = field(default_factory=dict)  # host guid -> {family, flange_thickness_mm, ...}
    gravity_line_load_n_per_m: float | None = None
    gravity_open_cases: list[str] = field(default_factory=list)
    wh: object | None = None  # WaterHammerResult (DEMO screening)
    bends: list = field(default_factory=list)  # BendForce list
    brace_params: object | None = None
    rod_nominal_strength_n: float | None = None


# ------------------------------------------------------------------------------------------------ zones and chains
def build_pipe_zones(run: PipeRun, spacing_available: bool) -> list[SupportZone]:
    reg_of = {u: r for r in run.regions for u in r.element_uids}
    zones: list[SupportZone] = []
    for el in run.base.elements:
        r = reg_of.get(el.uid)
        zid = f"Z{el.index}"
        if el.kind == RunElementKind.LINEAR_SEGMENT and r is not None and r.kind == PipeRegionKind.HORIZONTAL_RUN:
            if spacing_available:
                zones.append(SupportZone(zone_id=zid, station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.ALLOWED, basis="EXPERIMENTAL_ASSUMPTION",
                                         reason="straight horizontal pipe segment: a gravity clamp may be placed (registered assumption); region " + r.region_id))
            else:
                zones.append(SupportZone(zone_id=zid, station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED, basis="NO_EVIDENCE",
                                         reason="no usable support-spacing evidence for this pipe", unresolved_decision="GRAVITY_SUPPORT_SPACING rule unresolved"))
        elif el.kind == RunElementKind.LINEAR_SEGMENT and r is not None and r.kind == PipeRegionKind.VERTICAL_RISER:
            zones.append(SupportZone(zone_id=zid, station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED, basis="NO_EVIDENCE",
                                     reason="vertical pipe: the horizontal spacing logic is not applied; gravity load transfer, fixed point and lateral restraint need separate evidence", unresolved_decision=VERTICAL_DECISION))
        elif el.kind == RunElementKind.LINEAR_SEGMENT:
            zones.append(SupportZone(zone_id=zid, station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED, basis="NO_EVIDENCE",
                                     reason="sloped or unclassified pipe: no support rule", unresolved_decision=NONHORIZONTAL_DECISION))
        else:
            zones.append(SupportZone(zone_id=zid, station_start=el.station_start, station_end=el.station_end, element_uid=el.uid, element_kind=el.kind, status=ZoneStatus.UNRESOLVED, basis="NO_EVIDENCE",
                                     reason=f"{el.kind.value.lower()} body: no authoritative support-near-fitting rule (PSK 7304 bend correction factors not available)", unresolved_decision=FITTING_DECISION))
    return zones


def design_chains(zones: list[SupportZone], total: float) -> list[tuple[float, float]]:
    """Station ranges between zones that break the gravity design (vertical / sloped / unclassified pipe). Bends and fittings inside a range stay in it: spacing continues across them."""
    breakers = sorted((z.station_start, z.station_end) for z in zones if z.status == ZoneStatus.UNRESOLVED and z.unresolved_decision in (VERTICAL_DECISION, NONHORIZONTAL_DECISION))
    out, pos = [], 0.0
    for a, b in breakers:
        if a - pos > 1e-9:
            out.append((pos, a))
        pos = max(pos, b)
    if total - pos > 1e-9:
        out.append((pos, total))
    return out


def chain_of(chains, x: float):
    for c in chains:
        if c[0] - 1e-9 <= x <= c[1] + 1e-9:
            return c
    return None


# ------------------------------------------------------------------------------------------------ geometry
class Attachment(BaseModel):
    strategy: str  # B_ROD_TO_OVERHEAD_HOST | D_BEAM_ATTACHMENT | F_UNRESOLVED
    host_class: str | None
    components: list[dict]  # each connection explicit: (from, to, interface)
    status: str  # DIMENSIONALLY_COMPATIBLE | UNRESOLVED
    reasons: list[str] = Field(default_factory=list)
    alternatives_rejected: list[str] = Field(default_factory=list)


class ClampGeom(BaseModel):
    a: list[float]
    b: list[float]
    radius_m: float
    width_m: float
    geometry_source: str = "SIMPLIFIED_PROXY"
    collisions: list[Collision] = Field(default_factory=list)


class PipeSupportGeom(BaseModel):
    station: float
    element_uid: str
    centre: list[float]
    direction: list[float]
    od_mm: float
    clamp: ClampGeom
    rods: list[Rod]
    attachment: Attachment
    nearby_vertical_hosts: list[dict] = Field(default_factory=list)

    @property
    def rod_hosts_ok(self) -> bool:
        return all(r.host is not None for r in self.rods)

    @property
    def blocking(self) -> list[Collision]:
        return [c for r in self.rods for c in r.collisions if c.classification == CollisionClass.BLOCKING] + [c for c in self.clamp.collisions if c.classification == CollisionClass.BLOCKING]

    @property
    def support_ok(self) -> bool:
        return self.rod_hosts_ok and all(r.stock_article for r in self.rods) and not self.blocking


def rod_stock_for(length_m: float):
    return next(((l, a) for l, a in ROD_STOCK if l >= length_m), None)


def decide_attachment(ctx: PipeContext, host: dict | None) -> Attachment:
    thread = ctx.params.rod_thread
    chain = [{"from": "PIPE", "to": f"CLAMP {ctx.clamp.row.family} {ctx.clamp.row.manufacturer_article}" if ctx.clamp else "CLAMP (unselected)", "interface": "clamp ring on the pipe OD (documented OD range)"},
             {"from": "CLAMP", "to": f"ROD G {thread}", "interface": f"thread {'/'.join(ctx.clamp.row.thread_interface) if ctx.clamp else '?'} (rod thread {thread})"}]
    if host is None:
        return Attachment(strategy="F_UNRESOLVED", host_class=None, components=chain, status="UNRESOLVED", reasons=["no host"], alternatives_rejected=[])
    rej = ["A_DIRECT_CLAMP_TO_STRUCTURE: not documented for these clamps", "C_RAIL_SYSTEM: no documented pipe-support configuration with FUS/FLS rails in the evidence base", "E_VERTICAL_PIPE_SUPPORT: not applicable to a horizontal pipe"]
    info = ctx.host_info.get(host["guid"], {})
    if host["class"] == "IfcBeam":
        tf = info.get("flange_thickness_mm")
        ass = find_compatible_beam_clamps(ctx.catalogue_rows, tf, thread)
        ok = [a for a in ass if a.result == Compatibility.COMPATIBLE]
        if ok:
            b = sorted(ok, key=lambda a: (a.row.flange_thickness_max_mm - a.row.flange_thickness_min_mm, a.row.manufacturer_article))[0].row
            chain.append({"from": f"ROD G {thread}", "to": f"BEAM CLAMP {b.family} {b.manufacturer_article} (Dahl LVI {b.lvi_number})", "interface": f"thread {thread}; flange thickness {tf:g} mm within the documented {b.flange_thickness_min_mm:g}-{b.flange_thickness_max_mm:g} mm"})
            chain.append({"from": "BEAM CLAMP", "to": f"HOST IfcBeam {host['name']}", "interface": "clamped onto the flange (flange width / edge distance NOT documented)"})
            return Attachment(strategy="D_BEAM_ATTACHMENT", host_class="IfcBeam", components=chain, status="DIMENSIONALLY_COMPATIBLE", reasons=[f"host profile {info.get('family')}, flange thickness {tf:g} mm (IFC type property)", "capacity of the clamp and the host flange is NOT verified"],
                              alternatives_rejected=rej + ["B_ROD_TO_OVERHEAD_HOST: a steel beam is clamped, not drilled"])
        why = next((a.reasons[0] for a in ass if a.result == Compatibility.INSUFFICIENT_EVIDENCE), ass[0].reasons[0] if ass else "no beam clamp in the catalogue")
        chain.append({"from": f"ROD G {thread}", "to": "BEAM ATTACHMENT (unselected)", "interface": why})
        return Attachment(strategy="F_UNRESOLVED", host_class="IfcBeam", components=chain, status="UNRESOLVED", reasons=[f"host {host['name']}: no documented beam clamp can be matched ({why})"], alternatives_rejected=rej)
    chain.append({"from": f"ROD G {thread}", "to": "FIXING TO HOST (unselected)", "interface": "anchor / fixing selection and engineering NOT performed"})
    chain.append({"from": "FIXING", "to": f"HOST {host['class']} {host['name']}", "interface": "GEOMETRIC_HOST_CANDIDATE only (not an engineered fixing host)"})
    return Attachment(strategy="B_ROD_TO_OVERHEAD_HOST", host_class=host["class"], components=chain, status="UNRESOLVED", reasons=["fixing product and structural capacity unresolved (ANCHOR_ENGINEERING_NOT_PERFORMED)"], alternatives_rejected=rej)


def build_pipe_support(ctx: PipeContext, station: float) -> PipeSupportGeom:
    key = round(station, 4)
    if key in ctx.cache:
        return ctx.cache[key]
    run, p = ctx.run, ctx.params
    el = run.element_at(station)
    pr = ctx.pipe_run
    if el is None or el.kind != RunElementKind.LINEAR_SEGMENT or pr.orientation_of_elements.get(el.uid) != PipeOrientation.HORIZONTAL:
        raise ValueError(f"station {station:.3f} is not on a horizontal pipe segment")
    c = np.array(run.station_to_xyz(station))
    d = np.array(run.direction_at(station))
    R = pr.outside_diameter_mm / 2000
    env = R + p.clamp_margin_m
    a, b = c - d * p.clamp_width_m / 2, c + d * p.clamp_width_m / 2
    clamp = ClampGeom(a=[round(float(v), 4) for v in a], b=[round(float(v), 4) for v in b], radius_m=round(env, 4), width_m=p.clamp_width_m,
                      collisions=ctx.scene.path_clearance(a, b, radius=env, warn_clearance=p.warn_clearance_m, subject="clamp", expected_guids={el.guid}))
    z0 = c[2] + env
    hit = ctx.scene.first_hit_up(np.array([c[0], c[1], z0]), max_up=p.max_host_search_m)
    rod = Rod(side="CENTRE", xy=[round(float(c[0]), 4), round(float(c[1]), 4)], z_bottom=round(float(z0), 4), status="NO_HOST_CANDIDATE_ABOVE")
    host = None
    if hit is not None:
        m = hit["mesh"]
        rl = float(hit["point"][2] - z0)
        stock = rod_stock_for(rl)
        host = {"guid": m.guid, "model": m.model_id, "class": m.ifc_class, "name": m.name, "hit_point": [round(float(v), 4) for v in hit["point"]], "classification": "GEOMETRIC_HOST_CANDIDATE", "anchor_design": "NOT_PERFORMED"}
        rod = rod.model_copy(update={"z_top": round(float(hit["point"][2]), 4), "length_m": round(rl, 4), "stock_article": stock[1] if stock else None, "stock_length_m": stock[0] if stock else None, "host": host,
                                     "status": "OK" if stock else f"ROD_LONGER_THAN_DOCUMENTED_STOCK_{MAX_ROD_STOCK_M:g}M"})
        rod.collisions = ctx.scene.path_clearance(np.array([c[0], c[1], z0]), hit["point"], radius=p.rod_radius_m, warn_clearance=p.warn_clearance_m, subject="rod", target_host_guid=m.guid, end_adjoining_tol=0.05)
    g = PipeSupportGeom(station=round(station, 4), element_uid=el.uid, centre=[round(float(v), 4) for v in c], direction=[round(float(v), 4) for v in d], od_mm=pr.outside_diameter_mm, clamp=clamp, rods=[rod],
                        attachment=decide_attachment(ctx, host), nearby_vertical_hosts=ctx.scene.nearby_vertical_hosts(c)[:3])
    ctx.cache[key] = g
    return g


class PipeAdapter:
    """Plugs the pipe design into the Sprint 5 relocation / revision / replanning engine (chain-aware spacing: a vertical riser breaks a design chain)."""

    def __init__(self, ctx: PipeContext):
        self.ctx = ctx

    # --- engine hooks -------------------------------------------------------------------------------
    def build(self, x: float) -> PipeSupportGeom:
        return build_pipe_support(self.ctx, x)

    def validate(self, layout: Layout) -> LayoutValidationResult:
        return validate_pipe_layout(self.ctx, layout)

    def feasibility_row(self, x: float) -> dict:
        g = build_pipe_support(self.ctx, x)
        reasons = []
        for r in g.rods:
            if r.host is None:
                reasons.append("rod: no host above")
            elif not r.stock_article:
                reasons.append(f"rod {r.length_m:.2f} m: longer than the documented {MAX_ROD_STOCK_M:g} m stock")
            for c in r.collisions:
                if c.classification == CollisionClass.BLOCKING:
                    reasons.append(f"rod blocked by {c.category} {c.ifc_class} {c.name or ''}"[:90])
        for c in g.clamp.collisions:
            if c.classification == CollisionClass.BLOCKING:
                reasons.append(f"clamp blocked by {c.category} {c.ifc_class} {c.name or ''}"[:90])
        warns = sum(1 for r in g.rods for c in r.collisions if c.classification == CollisionClass.CLEARANCE_WARNING) + sum(1 for c in g.clamp.collisions if c.classification == CollisionClass.CLEARANCE_WARNING)
        return {"ok": g.support_ok, "warnings": warns, "reasons": reasons}

    # --- chain-aware spacing ------------------------------------------------------------------------
    def _plan(self) -> PlanParams:
        p = self.ctx.params
        return PlanParams(p.max_spacing_m, p.end_offset_m, p.max_end_overhang_m, p.planning_slack, p.relocation_step_m)

    def chains(self):
        return design_chains(self.ctx.zones, self.ctx.run.total_length_m)

    def _usable_between(self, a: float, b: float) -> bool:
        return any(min(b, hi) - max(a, lo) > 1e-6 for lo, hi in usable_intervals(self.ctx.zones, self._plan()))

    def violations(self, xs: list[float]) -> list[tuple]:
        p = self.ctx.params
        out = []
        xs = sorted(xs)
        for c0, c1 in self.chains():
            inside = [x for x in xs if c0 - 1e-9 <= x <= c1 + 1e-9]
            if not inside:
                if c1 - c0 > p.max_end_overhang_m and self._usable_between(c0, c1):
                    out.append(("start", c0, c1))
                continue
            if inside[0] - c0 > p.max_end_overhang_m + 1e-9 and self._usable_between(c0, inside[0] - p.max_end_overhang_m):
                out.append(("start", c0, inside[0]))
            for a, b in zip(inside, inside[1:]):
                if b - a > p.max_spacing_m + 1e-9 and self._usable_between(a, b):
                    out.append(("gap", a, b))
            if c1 - inside[-1] > p.max_end_overhang_m + 1e-9 and self._usable_between(inside[-1] + p.max_end_overhang_m, c1):
                out.append(("end", inside[-1], c1))
        return out

    def _feasible_in(self, fm, c0, c1):
        return [r["station"] for r in fm.stations if r["ok"] and c0 - 1e-9 <= r["station"] <= c1 + 1e-9]

    def replan(self, fm) -> list[float] | None:
        p = self.ctx.params
        out: list[float] = []
        warn = {r["station"]: r["warnings"] for r in fm.stations}
        for c0, c1 in self.chains():
            if not self._usable_between(c0, c1) or c1 - c0 <= p.max_end_overhang_m:
                continue
            st = self._feasible_in(fm, c0, c1)
            n = len(st)
            INF = 10**9
            cost, prev = [INF] * n, [-1] * n
            for i, x in enumerate(st):
                if x - c0 <= p.max_end_overhang_m + 1e-9:
                    cost[i] = 1000 + warn.get(x, 0)
            for i in range(n):
                if cost[i] >= INF:
                    continue
                for j in range(i + 1, n):
                    gap = st[j] - st[i]
                    if gap > p.max_spacing_m + 1e-9:
                        break
                    if gap < p.min_support_separation_m:
                        continue
                    c = cost[i] + 1000 + warn.get(st[j], 0)
                    if c < cost[j]:
                        cost[j], prev[j] = c, i
            ends = [i for i in range(n) if cost[i] < INF and c1 - st[i] <= p.max_end_overhang_m + 1e-9]
            if not ends:
                return None
            k = min(ends, key=lambda i: (cost[i], -st[i]))
            part = []
            while k != -1:
                part.append(st[k])
                k = prev[k]
            out += sorted(part)
        return sorted(out)

    def best_effort(self, fm) -> list[float]:
        p = self.ctx.params
        out: list[float] = []
        for c0, c1 in self.chains():
            if not self._usable_between(c0, c1) or c1 - c0 <= p.max_end_overhang_m:
                continue
            st = self._feasible_in(fm, c0, c1)
            if not st:
                continue
            part = [st[0]]
            i = 0
            while i < len(st) - 1:
                reach = [k for k in range(i + 1, len(st)) if st[k] - part[-1] <= p.max_spacing_m + 1e-9]
                j = reach[-1] if reach else i + 1
                part.append(st[j])
                i = j
            out += part
        return sorted(out)

    def stretches(self, rows) -> list[dict]:
        from collections import Counter

        p = self.ctx.params
        out = []
        for ci, (c0, c1) in enumerate(self.chains()):
            if not self._usable_between(c0, c1) or c1 - c0 <= p.max_end_overhang_m:
                continue
            ok = [r["station"] for r in rows if r["ok"] and c0 - 1e-9 <= r["station"] <= c1 + 1e-9]
            pts = [None] + ok + [None]
            for lo, hi in zip(pts, pts[1:]):
                a = c0 if lo is None else lo
                b = c1 if hi is None else hi
                limit = p.max_end_overhang_m if (lo is None or hi is None) else p.max_spacing_m
                if b - a > limit + 1e-9 and self._usable_between(a + (0 if lo is None else 0), b):
                    cnt = Counter(reason for r in rows if a <= r["station"] <= b and not r["ok"] for reason in r["reasons"])
                    out.append({"chain": ci + 1, "from": round(a, 3), "to": round(b, 3), "length_m": round(b - a, 3), "limit_m": limit, "stations_tested": sum(1 for r in rows if a <= r["station"] <= b),
                                "main_causes": [{"cause": c, "stations": n} for c, n in cnt.most_common(4)]})
        return out


def probe_pipe_station(ctx: PipeContext, x: float) -> dict:
    try:
        g = build_pipe_support(ctx, x)
    except ValueError as exc:
        return {"feasible": False, "note": str(exc)}
    if not g.rod_hosts_ok:
        return {"feasible": False, "note": "no host candidate above the clamp"}
    if not g.support_ok:
        why = "; ".join(f"{c.subject} x {c.ifc_class} {c.name or ''}"[:70] for c in g.blocking) or f"rod longer than the documented {MAX_ROD_STOCK_M:g} m stock"
        return {"feasible": False, "note": "attachment path blocked or rod too long: " + why}
    return {"feasible": True, "note": "rod reaches a host candidate with a clear path"}


# ------------------------------------------------------------------------------------------------ candidate layouts (chain aware)
def _plan_chain(c0: float, c1: float, ivs: list[tuple[float, float]], s: float, overhang: float, strategy: str) -> list[float] | None:
    inside = [(max(a, c0), min(b, c1)) for a, b in ivs if b >= c0 and a <= c1 and min(b, c1) >= max(a, c0)]
    if not inside:
        return None
    if c1 - c0 <= overhang:
        return []
    first = next((a for a, b in inside if a - c0 <= overhang), inside[0][0])
    first = max(first, inside[0][0])
    xs = [first]
    guard = 0
    while c1 - xs[-1] > overhang + 1e-9 and guard < 800:
        guard += 1
        target = xs[-1] + s
        best = None
        for a, b in inside:
            if a - 1e-9 <= target <= b + 1e-9:
                best = target
            elif b < target and b > xs[-1] + 1e-9:
                best = b if best is None or b > best else best
        if best is None or best <= xs[-1] + 1e-9:
            nxt = next((a for a, b in inside if a > xs[-1] + 1e-9), None)
            if nxt is None:
                break
            best = nxt  # a gap larger than the spacing: kept, and reported as a failing check
        xs.append(best)
    if strategy == "EVEN_PITCH" and len(xs) > 1:
        n = len(xs)
        lo, hi = xs[0], xs[-1]
        ev = []
        for i in range(n):
            t = lo + (hi - lo) * i / (n - 1)
            cand = min(((abs(t - min(max(t, a), b)), min(max(t, a), b)) for a, b in inside))[1]
            ev.append(cand)
        xs = sorted(set(round(x, 4) for x in ev))
    return [round(x, 4) for x in xs]


def generate_pipe_candidates(ctx: PipeContext) -> list[LayoutCandidate]:
    p = ctx.params
    plan = PlanParams(p.max_spacing_m, p.end_offset_m, p.max_end_overhang_m, p.planning_slack, p.relocation_step_m)
    ivs = usable_intervals(ctx.zones, plan)
    chains = design_chains(ctx.zones, ctx.run.total_length_m)
    out: list[LayoutCandidate] = []
    seen: set[tuple] = set()
    probe = lambda x: probe_pipe_station(ctx, x)
    for strategy, s_eff, why in (("GREEDY_FARTHEST", p.max_spacing_m, "fewest supports: each next support as far as the spacing allows inside each design chain"),
                                 ("GREEDY_WITH_SLACK", p.max_spacing_m * p.planning_slack, f"spacing x{p.planning_slack}: leaves slack so a relocation does not immediately break the spacing"),
                                 ("EVEN_PITCH", p.max_spacing_m, "same count as the minimal layout per chain, spread evenly")):
        xs: list[float] = []
        for c0, c1 in chains:
            part = _plan_chain(c0, c1, ivs, s_eff, p.max_end_overhang_m, strategy)
            if part:
                xs += part
        if not xs:
            continue
        key = tuple(round(x, 2) for x in sorted(xs))
        if key in seen:
            continue
        seen.add(key)
        cand = _build_candidate(f"C{len(out) + 1}", strategy, why, xs, ctx.run, ctx.zones, plan, probe)
        cand.spacing_ok = all(b.station - a.station <= p.max_spacing_m + 1e-9 for a, b in zip(cand.supports, cand.supports[1:]) if chain_of(chains, a.station) == chain_of(chains, b.station))
        out.append(cand)
    # A spacing-only layout can leave both sides of a 90-degree elbow several
    # metres from a clamp. Offer an explicit, assumption-tagged layout with a
    # clamp on each adjacent straight pipe. The fitting body is never usable.
    elbow_stations = []
    for i, el in enumerate(ctx.run.elements):
        if el.kind != RunElementKind.ELBOW or fitting_type(ctx.run, i) != "ELBOW_90":
            continue
        before, after = ctx.run.elements[i - 1], ctx.run.elements[i + 1]
        if before.kind != RunElementKind.LINEAR_SEGMENT or after.kind != RunElementKind.LINEAR_SEGMENT:
            continue
        pair = []
        for target, segment in ((before.station_end - p.end_offset_m, before),
                                (after.station_start + p.end_offset_m, after)):
            if any(lo - 1e-9 <= target <= hi + 1e-9
                   and segment.station_start - 1e-9 <= target <= segment.station_end + 1e-9
                   for lo, hi in ivs):
                pair.append(target)
        if len(pair) == 2:
            elbow_stations.extend(pair)
    if elbow_stations:
        xs = sorted(set(round(x, 4) for x in elbow_stations))
        for c0, c1 in chains:
            part = _plan_chain(c0, c1, ivs, p.max_spacing_m, p.max_end_overhang_m, "GREEDY_FARTHEST")
            if part:
                xs.extend(part)
        xs = sorted(set(xs))
        # Fill any new gap created by the elbow anchors, staying on straight
        # usable intervals. An unfillable gap remains visible to validation.
        filled = list(xs)
        for a, b in zip(xs, xs[1:]):
            if chain_of(chains, a) != chain_of(chains, b):
                continue
            while b - a > p.max_spacing_m + 1e-9:
                options = [min(hi, a + p.max_spacing_m) for lo, hi in ivs
                           if lo <= a + p.max_spacing_m + 1e-9 and hi > a + 1e-9]
                if not options:
                    break
                nxt = max(options)
                if nxt <= a + 1e-9:
                    break
                filled.append(nxt)
                a = nxt
        key = tuple(round(x, 2) for x in sorted(filled))
        if key not in seen:
            cand = _build_candidate(f"C{len(out) + 1}", "ELBOW_BRACKET",
                                    "clamps on adjacent straight pipes at the registered edge offset; experimental placement assumption, fitting support rule unresolved",
                                    filled, ctx.run, ctx.zones, plan, probe)
            cand.spacing_ok = all(b.station - a.station <= p.max_spacing_m + 1e-9
                                  for a, b in zip(cand.supports, cand.supports[1:])
                                  if chain_of(chains, a.station) == chain_of(chains, b.station))
            out.append(cand)
    return out


# ------------------------------------------------------------------------------------------------ validation
def tributary_chain(ctx: PipeContext, stations: list[float]) -> list[float]:
    chains = design_chains(ctx.zones, ctx.run.total_length_m)
    ov = ctx.params.max_end_overhang_m
    out = []
    for i, x in enumerate(stations):
        ch = chain_of(chains, x) or (0.0, ctx.run.total_length_m)
        prev = stations[i - 1] if i and chain_of(chains, stations[i - 1]) == ch else None
        nxt = stations[i + 1] if i + 1 < len(stations) and chain_of(chains, stations[i + 1]) == ch else None
        left = (x - prev) / 2 if prev is not None else min(x - ch[0], ov)
        right = (nxt - x) / 2 if nxt is not None else min(ch[1] - x, ov)
        out.append(left + right)
    return out


def validate_pipe_layout(ctx: PipeContext, layout: Layout) -> LayoutValidationResult:
    p = ctx.params
    sups = layout.ordered()
    xs = [s.station for s in sups]
    checks: list[Check] = []
    chains = design_chains(ctx.zones, ctx.run.total_length_m)
    ivs = usable_intervals(ctx.zones, PlanParams(p.max_spacing_m, p.end_offset_m, p.max_end_overhang_m, p.planning_slack, p.relocation_step_m))
    lk = ctx.lookup
    ev = (lk.evidence_class if lk else "NONE") + " (spacing rule); registered assumptions for support mode, end offset and overhang"

    def add(cid, subject, status, msg, evidence="", **data):
        checks.append(Check(check_id=cid, subject=subject, status=status, message=msg, evidence=evidence, data=data))

    def usable_between(a, b):
        return any(min(b, hi) - max(a, lo) > 1e-6 for lo, hi in ivs)

    for ci, (c0, c1) in enumerate(chains):
        inside = [s for s in sups if c0 - 1e-9 <= s.station <= c1 + 1e-9]
        has_usable = usable_between(c0, c1)
        name = f"chain {ci + 1} [{c0:.2f}-{c1:.2f} m]"
        if not inside:
            if not has_usable or c1 - c0 <= p.max_end_overhang_m:
                add("spacing.chain", name, CheckStatus.UNRESOLVED if not has_usable else CheckStatus.PASS, "no usable support position in this chain: its gravity support is not designed by this layout" if not has_usable else "chain shorter than the end overhang", ev)
            else:
                add("spacing.chain", name, CheckStatus.FAIL, f"no support in a {c1 - c0:.2f} m chain that has usable stations", ev)
            continue
        s0, sN = inside[0].station, inside[-1].station
        for lbl, gap, a, b in (("start", s0 - c0, c0, c0 + max(0.0, s0 - c0 - p.max_end_overhang_m)), ("end", c1 - sN, c1 - max(0.0, c1 - sN - p.max_end_overhang_m), c1)):
            if gap <= p.max_end_overhang_m + 1e-9:
                add(f"spacing.{lbl}_overhang", name, CheckStatus.PASS, f"{lbl} overhang {gap:.2f} m <= {p.max_end_overhang_m:.2f} m", ev, gap_m=round(gap, 4))
            elif usable_between(a, b):
                add(f"spacing.{lbl}_overhang", name, CheckStatus.FAIL, f"{lbl} overhang {gap:.2f} m exceeds {p.max_end_overhang_m:.2f} m and stations exist in the excess", ev, gap_m=round(gap, 4))
            else:
                add(f"spacing.{lbl}_overhang", name, CheckStatus.UNRESOLVED, f"{lbl} overhang {gap:.2f} m exceeds {p.max_end_overhang_m:.2f} m but no usable station exists in the excess (fitting / riser zone)", "NO_EVIDENCE", gap_m=round(gap, 4))
        for u, v in zip(inside, inside[1:]):
            gap = v.station - u.station
            if gap <= p.max_spacing_m + 1e-9:
                add("spacing.gap", f"{u.support_id}->{v.support_id}", CheckStatus.PASS, f"gap {gap:.2f} m <= {p.max_spacing_m:.2f} m (measured along the pipe, across bends)", ev, gap_m=round(gap, 4))
            elif usable_between(u.station, v.station):
                add("spacing.gap", f"{u.support_id}->{v.support_id}", CheckStatus.FAIL, f"gap {gap:.2f} m exceeds {p.max_spacing_m:.2f} m", ev, gap_m=round(gap, 4))
            else:
                add("spacing.gap", f"{u.support_id}->{v.support_id}", CheckStatus.UNRESOLVED, f"gap {gap:.2f} m exceeds {p.max_spacing_m:.2f} m but no usable station lies between", "NO_EVIDENCE", gap_m=round(gap, 4))
    trib = tributary_chain(ctx, xs) if xs else []
    for s, tl in zip(sups, trib):
        sid = s.support_id
        z = next((z for z in ctx.zones if z.station_start - 1e-9 <= s.station <= z.station_end + 1e-9), None)
        if not (z and z.status == ZoneStatus.ALLOWED):
            add("zone.allowed", sid, CheckStatus.FAIL, f"station {s.station:.3f} m is in zone {z.zone_id if z else '-'} ({z.status.value if z else 'none'})", "EXPERIMENTAL_ASSUMPTION")
            continue
        g = build_pipe_support(ctx, s.station)
        r = g.rods[0]
        add("host.rod", sid, CheckStatus.PASS if r.host else CheckStatus.FAIL, (f"{r.host['class']} {r.host['name']}, rod {r.length_m:.3f} m (GEOMETRIC_HOST_CANDIDATE)" if r.host else "no structural host candidate above the clamp"), "DERIVED_VALUE (IFC geometry)", host=r.host)
        if r.host and not r.stock_article:
            add("assembly.rod_stock", sid, CheckStatus.FAIL, f"rod {r.length_m:.2f} m exceeds the longest documented stock ({MAX_ROD_STOCK_M:g} m)", "UNVERIFIED_SOURCE_DATA")
        for subject, cols, label in (("rod", r.collisions, "attachment path"), ("clamp", g.clamp.collisions, "clamp envelope")):
            blk = [c for c in cols if c.classification == CollisionClass.BLOCKING]
            wrn = [c for c in cols if c.classification == CollisionClass.CLEARANCE_WARNING]
            cid = "attachment.clash" if subject == "rod" else "clamp.clash"
            if blk:
                add(cid, sid, CheckStatus.FAIL, f"{label} blocked by " + "; ".join(f"{c.category} {c.ifc_class} {c.name or ''}"[:80] for c in blk), "DERIVED_VALUE (IFC geometry)", collisions=[c.model_dump() for c in blk])
            elif wrn:
                add(cid, sid, CheckStatus.WARN, f"{label} within the warning clearance of " + "; ".join(f"{c.ifc_class}" for c in wrn), "clearance: EXPERIMENTAL_ASSUMPTION", collisions=[c.model_dump() for c in wrn])
            elif subject == "clamp" or r.host:
                add(cid, sid, CheckStatus.PASS, f"no collision along the full {label} (target host and the clamped pipe excluded)", "DERIVED_VALUE (IFC geometry)")
        att = g.attachment
        add("attachment.product", sid, CheckStatus.PASS if att.status == "DIMENSIONALLY_COMPATIBLE" else CheckStatus.UNRESOLVED, f"{att.strategy}: " + "; ".join(att.reasons), "UNVERIFIED_SOURCE_DATA (catalogue ranges)", strategy=att.strategy)
        demand = None if ctx.gravity_line_load_n_per_m is None else ctx.gravity_line_load_n_per_m * tl
        add("capacity.clamp_rod_attachment", sid, CheckStatus.UNRESOLVED,
            "CAPACITY_NOT_VERIFIED: no clamp, rod or fixing capacity is documented; the gravity demand " + (f"{demand:.0f} N is a lower bound (unresolved gravity cases: {', '.join(ctx.gravity_open_cases)})" if demand is not None else "cannot be computed"),
            "NO_EVIDENCE", demand_n=None if demand is None else round(demand, 1), tributary_m=round(tl, 3), lower_bound=bool(ctx.gravity_open_cases))
    if ctx.wh is not None and ctx.brace_params is not None and xs:
        from .bracing import plan_braces

        bp = plan_braces(ctx, layout)
        for sp in bp.supports:
            sid = sp.support_id
            if sp.selected is None:
                add("brace.feasible", sid, CheckStatus.FAIL, f"no feasible diagonal brace for the {sp.load.horizontal_magnitude_n:.0f} N horizontal screening load ({sp.n_rejected} candidates rejected: {sp.rejection_summary})", "DERIVED_VALUE (IFC geometry + screening load)",
                    load_n=sp.load.horizontal_magnitude_n)
            else:
                b = sp.selected
                add("brace.feasible", sid, CheckStatus.PASS, f"brace {b.candidate_id}: {b.axial_sense.lower()} {b.axial_force_n:.0f} N at {b.actual_angle_deg:.1f} deg, {b.length_m:.2f} m to {b.host['class']} {b.host['name']} (GEOMETRIC_HOST_CANDIDATE)",
                    "DERIVED_VALUE", candidate=b.candidate_id, axial_n=b.axial_force_n, angle_deg=b.actual_angle_deg)
                add("combined.reaction", sid, CheckStatus.PASS, f"gravity + brace recorded together: rod tension {sp.reaction.rod_tension_n} N, resultant on structure {sp.reaction.resultant_on_structure_n} N; {sp.reaction.equilibrium_check}",
                    "DERIVED_VALUE", reaction=sp.reaction.model_dump(mode="json"))
                add("brace.member_capacity", sid, CheckStatus.UNRESOLVED, "no brace member, size or capacity is documented: MEMBER_CAPACITY not verified (the axial force is a demand only)", "NO_EVIDENCE", axial_n=b.axial_force_n)
                add("anchor.capacity", sid, CheckStatus.UNRESOLVED, "ANCHOR_CAPACITY_UNRESOLVED: the rod and brace hosts and fixings are NOT_ENGINEERED (no anchor/substrate evidence)", "NO_EVIDENCE")
        if bp.unassigned_bends:
            add("brace.unassigned", "bends", CheckStatus.UNRESOLVED, f"{len(bp.unassigned_bends)} bend load(s) have no gravity support in their design chain to carry a brace", "NO_EVIDENCE", bends=bp.unassigned_bends)
        if bp.vertical_components:
            add("riser.transient_vertical", "bends", CheckStatus.UNRESOLVED, f"{len(bp.vertical_components)} bend(s) next to a riser carry a vertical transient component that only the unresolved riser design can take", "NO_EVIDENCE", bends=bp.vertical_components)
    if lk is not None and lk.status == "UNRESOLVED":
        add("rule.gravity_spacing", "run", CheckStatus.UNRESOLVED, "; ".join(lk.reasons), "NO_EVIDENCE")
    elif lk is not None:
        add("rule.gravity_spacing", "run", CheckStatus.WARN if lk.status == "GUIDANCE_VALUE" else CheckStatus.PASS,
            f"spacing {lk.max_support_spacing_m} m from {lk.rule.source_authority.value} ({lk.rule.source_edition})" + ("; the CURRENT standard value is not available" if lk.status == "GUIDANCE_VALUE" else ""), lk.evidence_class)
    for z in ctx.zones:
        if z.status == ZoneStatus.UNRESOLVED and z.unresolved_decision:
            add("zone.unresolved", z.zone_id, CheckStatus.UNRESOLVED, f"{z.unresolved_decision}: {z.reason}", "NO_EVIDENCE", station=[round(z.station_start, 3), round(z.station_end, 3)])
    for f in ctx.functions:
        if f.status.value in ("UNRESOLVED", "REVIEW_REQUIRED") and f.function.value != "VERTICAL_LOAD_SUPPORT":
            add("function.unresolved", f.function_id, CheckStatus.UNRESOLVED, f"{f.function.value} ({f.region_kind}): {f.status.value} - {f.basis[:140]}", "NO_EVIDENCE", unresolved_load_cases=f.unresolved_load_cases)
    if ctx.loadcases is not None:
        for c in ctx.loadcases.unresolved():
            add("load_case.unresolved", c.kind.value, CheckStatus.UNRESOLVED, f"UNRESOLVED_LOAD_CASE {c.kind.value}: {c.basis[:140]}", "NO_EVIDENCE", missing=c.missing_inputs)
    statuses = [c.status for c in checks]
    fail = CheckStatus.FAIL in statuses
    overall = Overall.FAIL if fail else Overall.UNRESOLVED if CheckStatus.UNRESOLVED in statuses else Overall.PASS_WITH_WARNINGS if CheckStatus.WARN in statuses else Overall.PASS
    return LayoutValidationResult(layout_id=layout.layout_id, status=overall, geometric_status="FAIL" if fail else "NO_FAILURES", checks=checks, counts={k.value: statuses.count(k) for k in CheckStatus},
                                  issues=[c for c in checks if c.status == CheckStatus.FAIL])
