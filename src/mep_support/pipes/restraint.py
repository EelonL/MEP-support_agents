"""DEMO water-hammer screening, bend restraint loads, diagonal brace geometry and combined support reactions.

Everything here is deterministic Python. Missing operating data (flow velocity, valve closing time, bulk modulus, ...) enter ONLY as registered
EXPERIMENTAL_ASSUMPTIONs; the pressure transient, the forces, the brace geometry and the reactions computed from them are DERIVED_VALUEs - a calculated force is
never labelled an assumption. The result is a DEMO SCREENING LOAD used to exercise the automated workflow; it is not a pipe-stress or surge analysis.
"""

from __future__ import annotations

import math
from enum import StrEnum

import numpy as np
from pydantic import BaseModel, Field

from ..runs.model import DuctRun, RunElementKind
from ..runs.spatial import Collision, CollisionClass, Scene
from .model import PipeOrientation, PipeRun


class InputProvenance(BaseModel):
    name: str
    value: float | str
    unit: str | None
    evidence: str  # EXPERIMENTAL_ASSUMPTION | DERIVED_VALUE | UNVERIFIED_SOURCE_DATA (IFC dimensions are DERIVED_VALUE)
    note: str = ""


class WaterHammerResult(BaseModel):
    model: str  # JOUKOWSKY | MICHAUD_GRADUAL_CLOSURE
    regime: str  # RAPID_CLOSURE (t_c <= 2L/a) | GRADUAL_CLOSURE (t_c > 2L/a)
    critical_time_s: float
    closure_time_s: float
    wave_speed_m_s: float
    wave_speed_method: str
    length_m: float
    velocity_m_s: float
    delta_v_m_s: float
    delta_p_pa: float
    inputs: list[InputProvenance]
    applicability: list[str]
    limitations: list[str]
    result_evidence_class: str = "DERIVED_VALUE"
    note: str = "DEMO screening calculation: the inputs are registered experimental assumptions, the result is a derived value"


def wave_speed_korteweg(bulk_modulus_pa: float, density: float, youngs_modulus_pa: float, inner_diameter_m: float, wall_m: float, c1: float = 1.0) -> float:
    """Korteweg/Joukowsky pressure wave speed in an elastic pipe: a = sqrt( (K/rho) / (1 + c1 K D / (E e)) )."""
    return math.sqrt((bulk_modulus_pa / density) / (1.0 + c1 * bulk_modulus_pa * inner_diameter_m / (youngs_modulus_pa * wall_m)))


def screening_water_hammer(length_m: float, velocity_m_s: float, closure_time_s: float, density: float, bulk_modulus_pa: float, youngs_modulus_pa: float, inner_diameter_m: float, wall_m: float,
                           provenance: dict[str, str] | None = None) -> WaterHammerResult:
    """t_crit = 2 L / a. Rapid closure (t_c <= t_crit): Joukowsky dp = rho a dv. Slower closure: Michaud screening model dp = 2 rho L dv / t_c (uniform deceleration, no friction)."""
    prov = provenance or {}
    a = wave_speed_korteweg(bulk_modulus_pa, density, youngs_modulus_pa, inner_diameter_m, wall_m)
    t_crit = 2 * length_m / a
    dv = velocity_m_s  # complete closure
    if closure_time_s <= t_crit:
        model, regime, dp = "JOUKOWSKY", "RAPID_CLOSURE", density * a * dv
        appl = [f"closure time {closure_time_s:g} s <= critical time 2L/a = {t_crit:.3f} s", "instantaneous-closure assumption holds for the full pressure rise", "single pipe of constant section between a pressure boundary and the closing valve"]
    else:
        model, regime, dp = "MICHAUD_GRADUAL_CLOSURE", "GRADUAL_CLOSURE", 2 * density * length_m * dv / closure_time_s
        appl = [f"closure time {closure_time_s:g} s > critical time 2L/a = {t_crit:.3f} s", "linear (uniform) deceleration of the whole column over the closure time", "friction and column separation neglected", "pressure peak capped by the Joukowsky value"]
        dp = min(dp, density * a * dv)
    lim = ["screening estimate for a single straight reach; real transients depend on valve characteristic, pump trip, branches and system layout", "the pipe length L is the run length between its boundaries, not a hydraulic model",
           "wave speed assumes a thin-walled elastic steel pipe with free axial movement (c1 = 1)", "not a surge analysis and not a pipe-stress analysis"]
    inp = [InputProvenance(name="pipe_length", value=round(length_m, 3), unit="m", evidence="DERIVED_VALUE", note="run length reconstructed from the IFC"),
           InputProvenance(name="inner_diameter", value=round(inner_diameter_m * 1000, 3), unit="mm", evidence="DERIVED_VALUE", note="IFC property, unit inferred and validated against the measured geometry"),
           InputProvenance(name="wall_thickness", value=round(wall_m * 1000, 3), unit="mm", evidence="DERIVED_VALUE", note="(OD - ID) / 2 from the IFC dimensions")]
    for nm, val, unit in (("flow_velocity", velocity_m_s, "m/s"), ("valve_closing_time", closure_time_s, "s"), ("fluid_density", density, "kg/m3"), ("water_bulk_modulus", bulk_modulus_pa, "Pa"), ("steel_youngs_modulus", youngs_modulus_pa, "Pa")):
        inp.append(InputProvenance(name=nm, value=val, unit=unit, evidence="EXPERIMENTAL_ASSUMPTION", note=prov.get(nm, "registered DEMO assumption; no project source")))
    inp.append(InputProvenance(name="wave_speed", value=round(a, 2), unit="m/s", evidence="DERIVED_VALUE", note="Korteweg formula from the pipe data and the assumed K and E (not itself assumed)"))
    return WaterHammerResult(model=model, regime=regime, critical_time_s=round(t_crit, 5), closure_time_s=closure_time_s, wave_speed_m_s=round(a, 2), wave_speed_method="a = sqrt((K/rho)/(1 + K D/(E e)))", length_m=length_m,
                             velocity_m_s=velocity_m_s, delta_v_m_s=dv, delta_p_pa=round(dp, 1), inputs=inp, applicability=appl, limitations=lim)


# ------------------------------------------------------------------------------------------------ bend forces (explicit mechanical model)
class BendForce(BaseModel):
    bend_uid: str
    bend_name: str | None
    station: float
    xyz: list[float]
    direction_in: list[float]
    direction_out: list[float]
    turning_angle_deg: float
    force_vector_n: list[float]  # force of the pressure on the pipe at the bend
    horizontal_n: list[float]  # (Fx, Fy, 0)
    vertical_n: float
    model: str = "UNBALANCED_BEND_FORCE: F = dp x A_internal x (d_in - d_out); the transient pressure is applied at every bend at the same time (a conservative screening envelope)"


def bend_forces(run: PipeRun, delta_p_pa: float, inner_diameter_m: float) -> list[BendForce]:
    A = math.pi / 4 * inner_diameter_m ** 2
    out = []
    els = run.base.elements
    for i, el in enumerate(els):
        if el.kind != RunElementKind.ELBOW:
            continue
        P = np.asarray(el.path, float)
        # leg directions: the axes of the adjoining straight segments (exact); the chord of the constructed arc only if a neighbour is not a segment
        if i > 0 and els[i - 1].kind == RunElementKind.LINEAR_SEGMENT:
            Q = np.asarray(els[i - 1].path, float)
            d_in = (Q[-1] - Q[-2]) / np.linalg.norm(Q[-1] - Q[-2])
        else:
            d_in = (P[1] - P[0]) / np.linalg.norm(P[1] - P[0])
        if i + 1 < len(els) and els[i + 1].kind == RunElementKind.LINEAR_SEGMENT:
            Q = np.asarray(els[i + 1].path, float)
            d_out = (Q[1] - Q[0]) / np.linalg.norm(Q[1] - Q[0])
        else:
            d_out = (P[-1] - P[-2]) / np.linalg.norm(P[-1] - P[-2])
        F = delta_p_pa * A * (d_in - d_out)
        ang = math.degrees(math.acos(float(np.clip(np.dot(d_in, d_out), -1, 1))))
        mid = P[len(P) // 2]
        out.append(BendForce(bend_uid=el.uid, bend_name=el.name, station=round((el.station_start + el.station_end) / 2, 4), xyz=[round(float(v), 4) for v in mid], direction_in=[round(float(v), 5) for v in d_in],
                             direction_out=[round(float(v), 5) for v in d_out], turning_angle_deg=round(ang, 3), force_vector_n=[round(float(v), 2) for v in F], horizontal_n=[round(float(F[0]), 2), round(float(F[1]), 2), 0.0],
                             vertical_n=round(float(F[2]), 2)))
    return out


class SupportRestraintLoad(BaseModel):
    support_id: str
    station: float
    bend_uids: list[str]
    horizontal_vector_n: list[float]
    horizontal_magnitude_n: float
    direction: list[float]  # unit horizontal vector of the load line
    axial_fraction: float  # |direction . pipe axis|: 1 = along the pipe (axial), 0 = across it (lateral)
    function: str  # AXIAL_RESTRAINT | LATERAL_RESTRAINT
    assignment_rule: str = "each bend load is assigned to the nearest gravity support in the same design chain (registered DEMO assumption)"


def assign_bend_loads(bends: list[BendForce], supports: list[tuple[str, float, list[float]]], chain_of_station, min_force_n: float = 1.0) -> tuple[list[SupportRestraintLoad], list[dict]]:
    """supports: (support_id, station, pipe axis direction). Returns the per-support horizontal loads and the bend loads that could not be assigned."""
    acc: dict[str, dict] = {}
    unassigned = []
    for b in bends:
        if math.hypot(b.horizontal_n[0], b.horizontal_n[1]) < min_force_n:
            continue
        ch = chain_of_station(b.station)
        cands = [(abs(s - b.station), sid, s, ax) for sid, s, ax in supports if chain_of_station(s) == ch and ch is not None]
        if not cands:
            unassigned.append({"bend": b.bend_uid, "station": b.station, "horizontal_n": b.horizontal_n, "reason": "no gravity support in the bend's design chain"})
            continue
        _, sid, s, ax = min(cands, key=lambda t: (t[0], t[1]))
        a = acc.setdefault(sid, {"station": s, "axis": ax, "F": np.zeros(2), "bends": []})
        a["F"] += np.array(b.horizontal_n[:2])
        a["bends"].append(b.bend_uid)
    out = []
    for sid, a in sorted(acc.items()):
        mag = float(np.linalg.norm(a["F"]))
        if mag < min_force_n:
            continue
        u = a["F"] / mag
        ax = np.asarray(a["axis"][:2], float)
        axn = ax / (np.linalg.norm(ax) or 1.0)
        frac = abs(float(np.dot(u, axn)))
        out.append(SupportRestraintLoad(support_id=sid, station=a["station"], bend_uids=a["bends"], horizontal_vector_n=[round(float(v), 2) for v in a["F"]], horizontal_magnitude_n=round(mag, 2),
                                        direction=[round(float(u[0]), 5), round(float(u[1]), 5), 0.0], axial_fraction=round(frac, 3), function="AXIAL_RESTRAINT" if frac >= 0.7071 else "LATERAL_RESTRAINT"))
    return out, unassigned


# ------------------------------------------------------------------------------------------------ brace geometry
class BraceParams(BaseModel):
    angle_min_deg: float = 30.0  # registered DEMO_ASSUMPTION, not engineering truth
    angle_max_deg: float = 60.0
    angle_step_deg: float = 5.0
    attach_height_m: float = 0.05  # brace attaches to the support assembly on the rod this far above the clamp interface (registered DEMO assumption)
    envelope_radius_m: float = 0.02  # clash envelope of the brace line; NOT a member size
    max_length_m: float = 6.0


class BraceStatus(StrEnum):
    VALID = "VALID"
    REJECTED = "REJECTED"


class BraceGeometryCandidate(BaseModel):
    candidate_id: str
    support_id: str
    side: str  # LEAN_TOWARD_LOAD (compression) | LEAN_AWAY_FROM_LOAD (tension)
    target_angle_deg: float
    start: list[float]
    end: list[float] | None
    length_m: float | None = None
    horizontal_projection_m: float | None = None
    vertical_projection_m: float | None = None
    actual_angle_deg: float | None = None
    load_direction: list[float]
    horizontal_force_n: float
    axial_force_n: float | None = None
    axial_sense: str | None = None  # COMPRESSION | TENSION
    vertical_reaction_on_assembly_n: float | None = None  # + upward on the assembly
    rod_tension_n: float | None = None  # gravity demand minus the upward brace component (a LOWER-bound gravity demand when load cases are unresolved)
    host: dict | None = None
    collisions: list[Collision] = Field(default_factory=list)
    status: BraceStatus = BraceStatus.REJECTED
    reasons: list[str] = Field(default_factory=list)


BRACE_HOST_CLASSES_STRUCTURAL = ("IfcSlab", "IfcBeam", "IfcMember", "IfcColumn", "IfcWall", "IfcWallStandardCase")


def brace_host_ok(model_id: str, ifc_class: str) -> bool:
    if "CON" in model_id.upper():
        return ifc_class in BRACE_HOST_CLASSES_STRUCTURAL
    return ifc_class == "IfcSlab"  # architectural partitions are not brace hosts


def ray_first_hit(scene: Scene, p: np.ndarray, d: np.ndarray, max_len: float, accept) -> dict | None:
    """First surface of an accepted host along the ray p + t d (directional search, not only vertical)."""
    best = None
    d = d / np.linalg.norm(d)
    for m in scene.meshes:
        if not accept(m.model_id, m.ifc_class):
            continue
        lo, hi = m.bbox_min, m.bbox_max
        tmin, tmax = 0.0, max_len
        ok = True
        for k in range(3):
            if abs(d[k]) < 1e-12:
                if p[k] < lo[k] or p[k] > hi[k]:
                    ok = False
                    break
            else:
                t1, t2 = (lo[k] - p[k]) / d[k], (hi[k] - p[k]) / d[k]
                tmin, tmax = max(tmin, min(t1, t2)), min(tmax, max(t1, t2))
                if tmin > tmax:
                    ok = False
                    break
        if not ok:
            continue
        A, B, C, *_ = scene.tris(m)
        e1, e2 = B - A, C - A
        h = np.cross(d, e2)
        a = np.einsum("ij,ij->i", e1, h)
        good = np.abs(a) > 1e-14
        with np.errstate(all="ignore"):
            f = 1.0 / a
            s = p - A
            u = f * np.einsum("ij,ij->i", s, h)
            q = np.cross(s, e1)
            v = f * (q @ d)
            t = f * np.einsum("ij,ij->i", e2, q)
        hit = good & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6) & (t <= max_len)
        if hit.any():
            tt = float(t[hit].min())
            if best is None or tt < best["t"]:
                best = {"t": tt, "point": p + tt * d, "mesh": m}
    return best


def brace_candidates(scene: Scene, support_id: str, start: np.ndarray, load: SupportRestraintLoad, bp: BraceParams, warn_clearance_m: float, run_guids: set[str] = frozenset(),
                     gravity_n: float | None = None) -> list[BraceGeometryCandidate]:
    """Single ideal axial brace resisting the horizontal force F_h on a vertical plane through the load line: N = F_h / cos(theta). Every candidate's XYZ, length, projections and angle
    are measured from the actual start and the actual host hit; the host search is a ray along the brace direction and the whole path is clash-checked."""
    Fh = load.horizontal_magnitude_n
    Fhat = np.array(load.direction)
    out: list[BraceGeometryCandidate] = []
    k = 0
    angles = np.arange(bp.angle_min_deg, bp.angle_max_deg + 1e-9, bp.angle_step_deg)
    for side, sgn, sense in (("LEAN_AWAY_FROM_LOAD", -1.0, "TENSION"), ("LEAN_TOWARD_LOAD", 1.0, "COMPRESSION")):
        for th in angles:
            k += 1
            b = np.array([sgn * math.cos(math.radians(th)) * Fhat[0], sgn * math.cos(math.radians(th)) * Fhat[1], math.sin(math.radians(th))])
            c = BraceGeometryCandidate(candidate_id=f"{support_id}-B{k:02d}", support_id=support_id, side=side, target_angle_deg=float(th), start=[round(float(v), 4) for v in start], end=None, load_direction=list(load.direction),
                                       horizontal_force_n=Fh)
            hit = ray_first_hit(scene, start, b, bp.max_length_m, brace_host_ok)
            if hit is None:
                c.reasons.append(f"no allowed host within {bp.max_length_m:g} m along the brace direction")
                out.append(c)
                continue
            end = hit["point"]
            vec = end - start
            horiz = float(np.hypot(vec[0], vec[1]))
            vert = float(vec[2])
            ang = math.degrees(math.atan2(vert, horiz))
            m = hit["mesh"]
            c.end = [round(float(v), 4) for v in end]
            c.length_m = round(float(np.linalg.norm(vec)), 4)
            c.horizontal_projection_m, c.vertical_projection_m, c.actual_angle_deg = round(horiz, 4), round(vert, 4), round(ang, 3)
            c.host = {"guid": m.guid, "model": m.model_id, "class": m.ifc_class, "name": m.name, "hit_point": c.end, "classification": "GEOMETRIC_HOST_CANDIDATE", "anchor_design": "NOT_ENGINEERED"}
            if not (bp.angle_min_deg - 0.01 <= ang <= bp.angle_max_deg + 0.01):
                c.reasons.append(f"actual angle {ang:.2f} deg violates the registered DEMO range {bp.angle_min_deg:g}-{bp.angle_max_deg:g}")
            n_axial = Fh / math.cos(math.radians(ang)) if abs(math.cos(math.radians(ang))) > 1e-9 else None
            c.axial_force_n = None if n_axial is None else round(n_axial, 2)
            c.axial_sense = sense
            if n_axial is not None:
                vcomp = n_axial * math.sin(math.radians(ang))
                c.vertical_reaction_on_assembly_n = round(-vcomp if sense == "COMPRESSION" else vcomp, 2)  # compression pushes the assembly down, tension pulls it up
                if gravity_n is not None:
                    c.rod_tension_n = round(gravity_n - c.vertical_reaction_on_assembly_n, 2)
                    if c.rod_tension_n < 0:
                        c.reasons.append(f"net uplift: the brace would unload the hanger rod below zero (rod tension {c.rod_tension_n:.0f} N): a hanger rod cannot take compression")
            c.collisions = scene.path_clearance(start, end, radius=bp.envelope_radius_m, warn_clearance=warn_clearance_m, subject=f"brace:{c.candidate_id}", target_host_guid=m.guid, end_adjoining_tol=0.05, exclude_guids=set())
            blk = [x for x in c.collisions if x.classification == CollisionClass.BLOCKING]
            if blk:
                c.reasons.append("path blocked by " + "; ".join(f"{x.category} {x.ifc_class} {x.name or ''}"[:70] for x in blk))
            if not c.reasons:
                c.status = BraceStatus.VALID
            out.append(c)
    return out


def select_brace(cands: list[BraceGeometryCandidate]) -> BraceGeometryCandidate | None:
    """Deterministic: valid candidates only; lowest axial force, then shortest, then tension before compression (no buckling question), then candidate id. No preferred angle is hard-coded."""
    valid = [c for c in cands if c.status == BraceStatus.VALID]
    if not valid:
        return None
    return sorted(valid, key=lambda c: (c.axial_force_n, c.length_m, 0 if c.axial_sense == "TENSION" else 1, c.candidate_id))[0]


class CombinedReaction(BaseModel):
    support_id: str
    station: float
    gravity_demand_n: float | None  # downward load on the assembly (a LOWER BOUND when gravity load cases are unresolved)
    gravity_lower_bound: bool
    horizontal_load_vector_n: list[float]
    brace_candidate_id: str | None
    brace_axial_force_n: float | None
    brace_sense: str | None
    brace_vertical_on_assembly_n: float | None  # + upward
    rod_tension_n: float | None  # vertical rod demand = gravity - upward brace component
    reaction_on_rod_host_n: list[float]  # force on the structure at the rod host
    reaction_on_brace_host_n: list[float] | None
    resultant_on_structure_n: list[float]  # sum of the two reactions: must equal the applied load
    equilibrium_check: str
    anchor_status: str = "NOT_ENGINEERED"
    note: str = "gravity support and brace are NOT checked independently: their forces meet at this support assembly and the structure receives the vector sum"


def combined_reaction(support_id: str, station: float, gravity_n: float | None, lower_bound: bool, load: SupportRestraintLoad | None, brace: BraceGeometryCandidate | None) -> CombinedReaction:
    W = gravity_n
    Hvec = [0.0, 0.0, 0.0] if load is None else [load.horizontal_vector_n[0], load.horizontal_vector_n[1], 0.0]
    if brace is None or brace.axial_force_n is None or W is None:
        rod_T = W
        rod_react = [0.0, 0.0, -(rod_T or 0.0)]
        return CombinedReaction(support_id=support_id, station=station, gravity_demand_n=None if W is None else round(W, 2), gravity_lower_bound=lower_bound, horizontal_load_vector_n=Hvec, brace_candidate_id=None, brace_axial_force_n=None,
                                brace_sense=None, brace_vertical_on_assembly_n=None, rod_tension_n=None if rod_T is None else round(rod_T, 2), reaction_on_rod_host_n=rod_react, reaction_on_brace_host_n=None,
                                resultant_on_structure_n=rod_react, equilibrium_check="no brace: the horizontal load is NOT resisted by any designed member" if load is not None else "gravity only")
    Vb = brace.vertical_reaction_on_assembly_n  # + up on the assembly
    T = W - Vb  # vertical equilibrium of the assembly: T + Vb = W
    b = np.array(brace.end) - np.array(brace.start)
    bhat = b / np.linalg.norm(b)
    N = brace.axial_force_n
    on_brace_host = N * bhat if brace.axial_sense == "COMPRESSION" else -N * bhat  # compression pushes the host away from the assembly; tension pulls it toward the assembly
    rod_react = np.array([0.0, 0.0, -T])  # the rod in tension pulls the rod host down
    res = rod_react + on_brace_host
    applied = np.array([Hvec[0], Hvec[1], -W])  # what the structure must receive: the horizontal load and the gravity load
    chk = float(np.linalg.norm(res - applied))
    return CombinedReaction(support_id=support_id, station=station, gravity_demand_n=round(W, 2), gravity_lower_bound=lower_bound, horizontal_load_vector_n=Hvec, brace_candidate_id=brace.candidate_id, brace_axial_force_n=N,
                            brace_sense=brace.axial_sense, brace_vertical_on_assembly_n=round(Vb, 2), rod_tension_n=round(T, 2), reaction_on_rod_host_n=[round(float(v), 2) for v in rod_react],
                            reaction_on_brace_host_n=[round(float(v), 2) for v in on_brace_host], resultant_on_structure_n=[round(float(v), 2) for v in res],
                            equilibrium_check=f"|resultant on structure - applied load| = {chk:.3f} N (horizontal {load.horizontal_magnitude_n:.1f} N + gravity {W:.1f} N)")
