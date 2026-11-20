"""Sprint 5: run-aware agentic support design. Synthetic runs and meshes only: no IFC file, no network, no LLM."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import numpy as np
import pytest
from pydantic import ValidationError

from mep_support.agents.events import EVENT_TYPES, EventBus
from mep_support.agents.manager import run_with_policy
from mep_support.agents.policy import Action, DeterministicManagerPolicy
from mep_support.agents.session import AssumptionId, DesignSession, EvidenceTopic
from mep_support.catalog.s36_logic import load_bundle
from mep_support.design.tagged import Evidence
from mep_support.domain import DerivedGeometry, ElementCategory, ElementSource, GeometryStatus, MepElement
from mep_support.provenance import Provenance, Sourced
from mep_support.runs.context import duct_mass_investigation, thickness_mm_from_statement
from mep_support.runs.model import RunElementKind, classify_fitting, reconstruct_run
from mep_support.runs.fitting_support import FittingFace, FittingSupportRule, fitting_checks, place_fitting_first
from mep_support.runs.obstacles import ObstacleMesh
from mep_support.runs.report import generate_bom, why_support
from mep_support.runs.spatial import CollisionClass, Scene
from mep_support.runs.support_design import (
    CheckStatus,
    Overall,
    Params5,
    RunContext,
    apply_changes,
    build_support,
    feasibility_map,
    find_relocation,
    initial_layout,
    replan_global,
    revision_step,
    revise_until_stable,
    validate_layout,
)
from mep_support.runs.zones import ZoneStatus, build_zones, generate_candidates

ROOT = Path(__file__).resolve().parents[1]
MODEL = "NBU_CON"  # a structural model name: IfcBeam / IfcMember count as hosts


@pytest.fixture(scope="module")
def bundle():
    return load_bundle(ROOT)


# ------------------------------------------------------------------------------------------------ synthetic builders
def S(v, o="test"):
    return Sourced(value=v, provenance=Provenance.DERIVED, origin=o, unit="m")


def seg(name, a, b, section=(0.4, 0.5)):
    a, b = np.array(a, float), np.array(b, float)
    d = DerivedGeometry(status=GeometryStatus.OK, start=S(tuple(a)), end=S(tuple(b)), length=S(float(np.linalg.norm(b - a))), orientation=S(tuple((b - a) / np.linalg.norm(b - a))),
                        cross_section=S(tuple(section)), axis_quality="HIGH", axis_method="IFC_EXTRUSION", centroid=S(tuple((a + b) / 2)),
                        bbox_min=S(tuple(np.minimum(a, b) - np.array([0.25, 0.25, 0.2]))), bbox_max=S(tuple(np.maximum(a, b) + np.array([0.25, 0.25, 0.2]))))
    return MepElement(model_id="t", source=ElementSource(guid=name, step_id=1, ifc_class="IfcFlowSegment", name=name), category=ElementCategory.SEGMENT, derived=d)


def fit(name, centroid, ifc_name):
    d = DerivedGeometry(status=GeometryStatus.OK, centroid=S(tuple(centroid)))
    return MepElement(model_id="t", source=ElementSource(guid=name, step_id=1, ifc_class="IfcFlowFitting", name=ifc_name), category=ElementCategory.FITTING, derived=d)


def l_run():
    """takeoff - segA (x 0..6) - elbow (corner 7,0) - segB (y 1..6 at x=7) - tee. Elbow tangent length 1 m -> circular arc."""
    els = [seg("A", (0, 0, 3), (6, 0, 3)), fit("E1", (6.7, 0.3, 3), "M_Rectangular Elbow - Radius:1.5 W"), seg("B", (7, 1, 3), (7, 6, 3)), fit("T", (7, 6.3, 3), "M_Rectangular Tee:Standard"),
           fit("TO", (-0.3, 0, 3), "M_Rectangular Takeoff:Standard"), seg("STUB", (6.9, 6.5, 3), (6.9, 7.0, 3), section=(0.2, 0.05)), fit("TR", (6.9, 6.4, 3), "M_Rectangular Transition - Angle:45")]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("A", "E1"), ("E1", "B"), ("B", "T"), ("A", "TO"), ("T", "TR"), ("TR", "STUB")):
        G.add_edge(f"t:{u}", f"t:{v}")
    return els, SimpleNamespace(graph=G)


def run_of(els, topo, seed="t:A"):
    return reconstruct_run(els, topo, seed)


def box(bmin, bmax, guid, cls="IfcSlab", model=MODEL, name=None) -> ObstacleMesh:
    x0, y0, z0 = bmin
    x1, y1, z1 = bmax
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return ObstacleMesh(model, guid, cls, name or guid, v, f, v.min(0), v.max(0))


def ctx_for(bundle, els, topo, meshes, params=None, seed="t:A"):
    run = run_of(els, topo, seed)
    by = {e.uid: e for e in els}
    dims = {s.uid: (0.5, 0.4) for s in run.segments if abs(run.direction_at((s.station_start + s.station_end) / 2)[2]) < 0.09}
    scene = Scene(meshes, {e.guid for e in run.elements})
    return RunContext(run=run, zones=build_zones(run), scene=scene, bundle=bundle, params=params or Params5(), dims=dims, line_load_n_per_m=97.0, nut_n=8000.0)


ROOF = lambda: box((-5, -5, 4.0), (15, 15, 4.2), "ROOF")  # slab 1 m above the duct top (duct centre z=3, height 0.4)


# ------------------------------------------------------------------------------------------------ run reconstruction
def test_run_is_reconstructed_across_fittings_with_typed_elements():
    els, topo = l_run()
    run = run_of(els, topo)
    assert [e.kind for e in run.elements] == [RunElementKind.LINEAR_SEGMENT, RunElementKind.ELBOW, RunElementKind.LINEAR_SEGMENT]
    assert [e.guid for e in run.elements] == ["A", "E1", "B"]  # original IFC GUIDs preserved
    assert len(run.segments) == 2 and len(run.fittings) == 1 and run.connectivity_provenance.startswith("IFC_PORT")
    assert run.elements[1].geometry_method == "ARC_FROM_ADJACENT_AXES" and run.elements[1].confidence == "MEDIUM" and run.geometry_confidence.startswith("MEDIUM")
    assert run.total_length_m == pytest.approx(6 + np.pi / 2 + 5, abs=1e-3)  # 6 m + quarter circle of radius 1 m + 5 m


def test_run_boundaries_are_detected_and_justified():
    els, topo = l_run()
    run = run_of(els, topo)
    assert run.start_boundary.boundary_kind == RunElementKind.OTHER_FITTING and "TAKEOFF" in run.start_boundary.reason
    assert run.end_boundary.boundary_kind == RunElementKind.TEE and "branch of this junction" in run.end_boundary.reason
    assert run.start_boundary.station == 0.0 and run.end_boundary.station == pytest.approx(run.total_length_m, abs=1e-3)
    # the elements beyond the tee (transition, different-size stub) are NOT part of the run
    assert all(e.guid not in ("TR", "STUB", "T", "TO") for e in run.elements)


def test_fitting_kinds_are_recognised():
    els, _ = l_run()
    kinds = {e.source.guid: classify_fitting(e)[0] for e in els}
    assert kinds["E1"] == RunElementKind.ELBOW and kinds["T"] == RunElementKind.TEE and kinds["TR"] == RunElementKind.TRANSITION and kinds["TO"] == RunElementKind.OTHER_FITTING
    assert classify_fitting(els[0])[0] == RunElementKind.LINEAR_SEGMENT
    unknown = fit("X", (0, 0, 0), "something")
    assert classify_fitting(unknown)[0] == RunElementKind.OTHER_FITTING


def test_a_run_does_not_cross_a_different_size_or_an_ambiguous_junction():
    els, topo = l_run()
    wrong = [e for e in els]
    wrong[2] = seg("B", (7, 1, 3), (7, 6, 3), section=(0.3, 0.5))  # different size beyond the elbow
    run = run_of(wrong, topo)
    assert [e.guid for e in run.elements] == ["A"] and "elbow" in run.end_boundary.reason


def test_stations_are_continuous_across_fittings_and_convert_to_xyz_and_back():
    els, topo = l_run()
    run = run_of(els, topo)
    for a, b in zip(run.elements, run.elements[1:]):
        assert a.station_end == pytest.approx(b.station_start)  # stationing continues across the fitting
    assert run.elements[0].station_start == 0 and run.elements[-1].station_end == pytest.approx(run.total_length_m)
    assert run.station_to_xyz(0.0) == pytest.approx([0, 0, 3]) and run.station_to_xyz(3.0) == pytest.approx([3, 0, 3])
    assert run.station_to_xyz(run.total_length_m) == pytest.approx([7, 6, 3], abs=1e-6)
    mid_arc = run.station_to_xyz(6 + np.pi / 4)
    assert mid_arc[0] == pytest.approx(6 + np.sin(np.pi / 4), abs=1e-3) and mid_arc[1] == pytest.approx(1 - np.cos(np.pi / 4), abs=1e-3)  # on the circle of radius 1 around (6,1)
    for st in (0.5, 3.0, 6.5, 7.9, 10.0):
        assert run.xyz_to_station(run.station_to_xyz(st)) == pytest.approx(st, abs=1e-3)
    assert run.xyz_to_station([20, 20, 3]) is None  # not near the run
    assert run.element_at(3.0).guid == "A" and run.element_at(7.0).guid == "E1" and run.element_at(10.0).guid == "B"
    with pytest.raises(ValueError):
        run.station_to_xyz(99)


def test_branches_and_taps_are_recorded_not_traversed():
    els, topo = l_run()
    run = run_of(els, topo)
    assert run.branches and all(not b.traversed for b in run.branches)
    assert any("transition" in (b.element_name or "").lower() for b in run.branches) or any(b.element_uid == "t:TR" for b in run.branches)  # what leaves the tee is recorded, not crossed


# ------------------------------------------------------------------------------------------------ zones and layout generation
def test_support_zones_do_not_invent_fitting_rules(bundle):
    els, topo = l_run()
    run = run_of(els, topo)
    z = {x.zone_id: x for x in build_zones(run)}
    assert z["Z0"].status == ZoneStatus.ALLOWED and z["Z2"].status == ZoneStatus.ALLOWED
    assert z["Z1"].status == ZoneStatus.UNRESOLVED and z["Z1"].unresolved_decision and "elbow" in z["Z1"].unresolved_decision
    assert not any(x.status in (ZoneStatus.REQUIRED, ZoneStatus.PREFERRED, ZoneStatus.DISCOURAGED, ZoneStatus.FORBIDDEN) for x in z.values())  # no authoritative source supplies these


def test_r04_elbow_checks_each_side_even_when_general_spacing_passes():
    els, topo = l_run()
    run = run_of(els, topo)
    bend = run.fittings[0]
    rule = FittingSupportRule("ELBOW_90", ("BEFORE", "AFTER"),
                              Sourced(value=0.3, provenance=Provenance.RULE,
                                      origin="project-approved fitting detail", unit="m"),
                              "project-approved Fira 90-degree elbow practice")
    faces = {(bend.uid, "BEFORE"): FittingFace(bend.uid, "BEFORE", run.segments[0].uid,
                                                S(bend.station_start, "verified upstream connection plane"), "IFC_PORT"),
             (bend.uid, "AFTER"): FittingFace(bend.uid, "AFTER", run.segments[1].uid,
                                               S(bend.station_end, "verified downstream connection plane"), "IFC_PORT")}
    stations = [bend.station_start - 0.1, bend.station_end + 0.6]
    assert stations[1] - stations[0] < 3.0  # general spacing is satisfied
    rows = [row for row in fitting_checks(run, stations, {"ELBOW_90": rule}, faces)
            if row["fitting_uid"] == bend.uid]
    assert [(row["side"], row["status"]) for row in rows] == [("BEFORE", "PASS"), ("AFTER", "FAIL")]
    assert rows[1]["measured_mm"] == pytest.approx(600)
    assert rows[1]["required_mm"] == pytest.approx(300)
    assert rows[1]["measured_source"]["provenance"] == "DERIVED"
    assert rows[1]["required_source"]["provenance"] == "RULE"
    assert fitting_checks(run, stations, {}, faces)[0]["status"] == "REVIEW"
    assert fitting_checks(run, stations, {"ELBOW_90": rule}, {})[0]["status"] == "REVIEW"
    inferred = {**faces, (bend.uid, "AFTER"): FittingFace(bend.uid, "AFTER", run.segments[1].uid,
                                                           S(bend.station_end, "geometric inference"), "GEOMETRIC_INFERENCE")}
    assert fitting_checks(run, stations, {"ELBOW_90": rule}, inferred)[1]["status"] == "REVIEW"
    planned = place_fitting_first(run, stations[:1], {"ELBOW_90": rule}, faces,
                                  [(0.1, bend.station_start - 0.1),
                                   (bend.station_end + 0.1, run.total_length_m - 0.1)], 3.0)
    planned_rows = [row for row in fitting_checks(run, planned, {"ELBOW_90": rule}, faces)
                    if row["fitting_uid"] == bend.uid]
    assert all(row["status"] == "PASS" for row in planned_rows)
    assert stations[0] in planned  # reuse the pre-existing near-side support


def test_r04_straight_joint_uses_nearest_side_and_tee_branch_stays_review():
    els, topo = l_run()
    run = run_of(els, topo)
    fitting = run.elements[1]
    faces = {(fitting.uid, "BEFORE"): FittingFace(fitting.uid, "BEFORE", run.segments[0].uid,
                                                  S(fitting.station_start, "joint plane before"), "IFC_PORT"),
             (fitting.uid, "AFTER"): FittingFace(fitting.uid, "AFTER", run.segments[1].uid,
                                                 S(fitting.station_end, "joint plane after"), "IFC_PORT")}
    limit = Sourced(value=0.6, provenance=Provenance.RULE, origin="project joint rule", unit="m")
    joint_run = run.model_copy(update={"elements": [run.elements[0], fitting.model_copy(
        update={"kind": RunElementKind.OTHER_FITTING, "subtype": "COUPLING"}), run.elements[2]]})
    rows = [row for row in fitting_checks(joint_run, [fitting.station_start - 0.5],
                          {"STRAIGHT_JOINT": FittingSupportRule("STRAIGHT_JOINT", ("NEAREST",), limit,
                                                                 "project joint rule")}, faces)
            if row["fitting_uid"] == fitting.uid]
    assert len(rows) == 1 and rows[0]["status"] == "PASS"
    tee_run = run.model_copy(update={"elements": [run.elements[0], fitting.model_copy(
        update={"kind": RunElementKind.TEE}), run.elements[2]]})
    tee_rule = FittingSupportRule("TEE", ("BEFORE", "AFTER", "BRANCH"), limit,
                                  "project tee rule")
    tee_rows = [row for row in fitting_checks(tee_run, [fitting.station_start - 0.5, fitting.station_end + 0.5],
                                             {"TEE": tee_rule}, faces) if row["fitting_uid"] == fitting.uid]
    assert [row["status"] for row in tee_rows] == ["PASS", "PASS", "REVIEW"]


def test_r04_revision_inserts_missing_elbow_side_before_spacing_repair(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF()], params=Params5(max_spacing_m=3.0, end_offset_m=0.1))
    bend = ctx.run.fittings[0]
    ctx.fitting_rules = {"ELBOW_90": FittingSupportRule(
        "ELBOW_90", ("BEFORE", "AFTER"),
        Sourced(value=0.3, provenance=Provenance.RULE, origin="project elbow rule", unit="m"),
        "project elbow rule")}
    ctx.fitting_faces = {
        (bend.uid, "BEFORE"): FittingFace(bend.uid, "BEFORE", ctx.run.segments[0].uid,
                                          S(bend.station_start, "verified connection plane"), "IFC_PORT"),
        (bend.uid, "AFTER"): FittingFace(bend.uid, "AFTER", ctx.run.segments[1].uid,
                                         S(bend.station_end, "verified connection plane"), "IFC_PORT")}
    layout = initial_layout("C", [bend.station_start - 0.1, bend.station_end + 0.6])
    before = validate_layout(ctx, layout)
    assert next(row for row in before.checks if row.subject == f"{bend.uid}:AFTER").status == CheckStatus.FAIL
    repaired, after, revision, unfixable = revision_step(ctx, layout, before, set(), None, 1)
    assert revision is not None and unfixable is None
    assert len(repaired.supports) == 3
    assert next(row for row in after.checks if row.subject == f"{bend.uid}:AFTER").status == CheckStatus.PASS


def test_vertical_segment_zone_is_unresolved():
    els = [seg("V", (0, 0, 0), (0, 0, 3))]
    topo = SimpleNamespace(graph=nx.Graph())
    topo.graph.add_node("t:V")
    run = reconstruct_run(els, topo, "t:V")
    (zone,) = build_zones(run)
    assert zone.status == ZoneStatus.UNRESOLVED and "not horizontal" in zone.reason


def test_layout_candidates_respect_zones_and_spacing(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF()], params=Params5(end_offset_m=0.1))  # 0.1 m edge offset: elbow arc 1.57 m + 2 x 0.1 m stays within the 2 m spacing
    cands = generate_candidates(ctx.run, ctx.zones, ctx.params.plan(), None)
    assert len(cands) >= 3 and len({tuple(round(s.station, 2) for s in c.supports) for c in cands}) == len(cands)  # distinct candidates, not just the first feasible one
    assert {c.strategy for c in cands} >= {"GREEDY_FARTHEST", "GREEDY_WITH_SLACK"}
    for c in cands:
        assert all(s.zone_status == "ALLOWED" for s in c.supports)  # never in an UNRESOLVED fitting zone
        assert c.start_gap_m == c.supports[0].station and c.supports[0].nearest_fitting is not None
        if c.spacing_ok:
            assert all(b.station - a.station <= 2.0 + 1e-9 for a, b in zip(c.supports, c.supports[1:]))  # spacing measured along the run, across the elbow


# ------------------------------------------------------------------------------------------------ support geometry
def test_two_rod_trapeze_geometry_is_deterministic(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF()])
    g = build_support(ctx, 3.0)
    p = ctx.params
    assert g.centre == pytest.approx([3, 0, 3]) and g.horizontal_width_m == 0.5 and g.vertical_height_m == 0.4
    left, right = g.rods
    assert {left.side, right.side} == {"LEFT", "RIGHT"}
    half = 0.25 + p.rod_offset_m
    assert abs(left.xy[1] - right.xy[1]) == pytest.approx(2 * half) and left.xy[0] == pytest.approx(3.0) and right.xy[0] == pytest.approx(3.0)
    assert left.z_bottom == pytest.approx(3 - 0.2 - 0.041)  # channel bottom: duct bottom minus the 41 mm section
    assert left.z_top == pytest.approx(4.0) and left.length_m == pytest.approx(4.0 - left.z_bottom, abs=1e-3)
    assert left.stock_article == "79745" and left.stock_length_m == 2.0  # shortest documented stock rod that is long enough (1.24 m > 1 m)
    assert g.channel.cut_length_m == pytest.approx(2 * (half + p.channel_overhang_m)) and g.channel.span_mm == 600
    with pytest.raises(ValueError):
        build_support(ctx, 6.9)  # on the elbow


def test_left_and_right_rods_can_reach_different_hosts(bundle):
    els, topo = l_run()
    meshes = [ROOF(), box((2.5, -0.5, 3.4), (3.5, 0.0, 3.6), "BEAM", "IfcBeam")]  # a beam just above the y<0 rod only
    ctx = ctx_for(bundle, els, topo, meshes)
    g = build_support(ctx, 3.0)
    hosts = {r.side: r.host for r in g.rods}
    assert {h["guid"] for h in hosts.values()} == {"ROOF", "BEAM"} and g.rod_hosts_ok
    rod_lens = sorted(r.length_m for r in g.rods)
    assert rod_lens[0] < rod_lens[1]
    assert all(h["classification"] == "GEOMETRIC_HOST_CANDIDATE" and h["anchor_design"] == "NOT_PERFORMED" for h in hosts.values())  # no engineered fixing claimed


def test_architectural_members_are_not_hosts(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF(), box((2.5, -0.5, 3.4), (3.5, 0.5, 3.6), "MULLION", "IfcMember", model="NBU_Arch")])
    g = build_support(ctx, 3.0)
    assert all(r.host["guid"] == "ROOF" for r in g.rods)


# ------------------------------------------------------------------------------------------------ collisions
def test_rod_path_collision_with_another_service_is_blocking_and_target_host_contact_is_not(bundle):
    els, topo = l_run()
    other_duct = box((2.8, 0.2, 3.5), (3.2, 0.9, 3.9), "OTHERDUCT", "IfcFlowSegment", model="NBU_MEP")  # across the +y rod path (rod at y=0.3)
    ctx = ctx_for(bundle, els, topo, [ROOF(), other_duct])
    g = build_support(ctx, 3.0)
    rod_left = next(r for r in g.rods if r.xy[1] > 0)
    cls = {c.guid: c.classification for c in rod_left.collisions}
    assert cls["OTHERDUCT"] == CollisionClass.BLOCKING and cls["ROOF"] == CollisionClass.TOUCHING_TARGET_HOST
    assert not g.support_ok and g.blocking
    rod_right = next(r for r in g.rods if r.xy[1] < 0)
    assert [c.classification for c in rod_right.collisions] == [CollisionClass.TOUCHING_TARGET_HOST]  # reaching the intended host is not a clash


def test_a_near_miss_is_a_clearance_warning_not_blocking(bundle):
    els, topo = l_run()
    near = box((3.0 + 0.012, 0.2, 3.5), (3.5, 0.9, 3.9), "NEAR", "IfcFlowSegment", model="NBU_MEP")  # ~12 mm from the rod axis at x=3.0 -> within radius+warning, outside radius
    ctx = ctx_for(bundle, els, topo, [ROOF(), near], params=Params5(warn_clearance_m=0.025))
    g = build_support(ctx, 3.0)
    rod = next(r for r in g.rods if r.xy[1] > 0)
    assert any(c.guid == "NEAR" and c.classification == CollisionClass.CLEARANCE_WARNING for c in rod.collisions)
    assert g.support_ok  # warnings do not make a support infeasible


def test_channel_collision_and_expected_contact_with_the_supported_duct(bundle):
    els, topo = l_run()
    duct_mesh = box((0, -0.25, 2.8), (6, 0.25, 3.2), "A", "IfcFlowSegment", model="NBU_HVAC")  # the supported duct itself (guid A)
    wall = box((2.5, 0.35, 2.7), (3.5, 0.6, 3.4), "WALL", "IfcWall", model="NBU_Arch")  # within the channel end (y up to 0.40 + envelope)
    ctx = ctx_for(bundle, els, topo, [ROOF(), duct_mesh, wall])
    g = build_support(ctx, 3.0)
    cls = {c.guid: c.classification for c in g.channel.collisions}
    assert cls["A"] == CollisionClass.EXPECTED_ASSEMBLY_CONTACT  # the duct resting on its channel is not an unintended collision
    assert cls["WALL"] == CollisionClass.BLOCKING
    assert not g.support_ok
    ctx2 = ctx_for(bundle, els, topo, [ROOF(), duct_mesh])
    assert build_support(ctx2, 3.0).support_ok


# ------------------------------------------------------------------------------------------------ validation, relocation, revision
def long_run():
    els = [seg("A", (0, 0, 3), (9, 0, 3))]
    G = nx.Graph()
    G.add_node("t:A")
    return els, SimpleNamespace(graph=G)


def test_maximum_spacing_is_validated_along_the_run(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF()])
    lay = initial_layout("T", [0.5, 5.9, 9.0, 10.5, 11.8])  # gap 0.5 -> 5.9 exceeds 2 m
    val = validate_layout(ctx, lay)
    gaps = [c for c in val.checks if c.check_id == "spacing.gap"]
    assert any(c.status == CheckStatus.FAIL and c.data["gap_m"] == pytest.approx(5.4) for c in gaps) and val.status == Overall.FAIL


def test_unresolved_evidence_never_becomes_pass(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (15, 5, 4.2), "ROOF")])
    lay = initial_layout("T", [0.6, 2.4, 4.2, 6.0, 7.8, 8.7])
    val = validate_layout(ctx, lay)
    assert not val.issues and val.status == Overall.UNRESOLVED  # no FAIL, but rod capacity / assembly / zones stay UNRESOLVED
    assert {c.check_id for c in val.checks if c.status == CheckStatus.UNRESOLVED} >= {"capacity.rod", "assembly.completeness"}
    assert all(c.status == CheckStatus.PASS for c in val.checks if c.check_id in ("spacing.gap", "host.rod", "rod_path.clash", "channel.clash"))
    cap = [c for c in val.checks if c.check_id == "capacity.channel"]
    assert cap and all(c.status == CheckStatus.PASS and "EXPERIMENTAL_ASSUMPTION" in c.evidence for c in cap)  # a pass that depends on assumptions says so


def test_unresolved_start_overhang_in_a_fitting_zone_is_not_a_failure(bundle):
    els, topo = l_run()
    ctx = ctx_for(bundle, els, topo, [ROOF()])
    lay = initial_layout("T", [0.4, 2.2, 4.0, 5.6, 7.9, 9.7, 11.5])
    val = validate_layout(ctx, lay)
    start = next(c for c in val.checks if c.check_id == "spacing.start_overhang")
    assert start.status == CheckStatus.PASS
    lay2 = initial_layout("T", [7.9, 9.7, 11.5])  # first support after the elbow: the overhang is 7.9 m, mostly a straight ALLOWED zone -> FAIL
    assert next(c for c in validate_layout(ctx, lay2).checks if c.check_id == "spacing.start_overhang").status == CheckStatus.FAIL


def blocked_scene():
    """roof with a hole: no host above x in [0.55, 0.85]; a support there must be relocated."""
    return [box((-5, -5, 4.0), (0.55, 5, 4.2), "ROOF1"), box((0.85, -5, 4.0), (15, 5, 4.2), "ROOF2")]


def test_support_relocation_moves_to_the_nearest_feasible_station_and_records_it(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, blocked_scene())
    lay = initial_layout("T", [0.7, 2.5, 4.3, 6.1, 7.9, 8.8])
    val = validate_layout(ctx, lay)
    assert any(i.check_id == "host.rod" and i.subject.startswith("SUP-001") for i in val.issues)
    plan = find_relocation(ctx, lay, "SUP-001", "no host above")
    ch = plan["changes"][0]
    assert ch.action == "RELOCATE" and ch.from_station == 0.7 and not (0.55 < ch.to_station < 0.85) and abs(ch.distance_moved_m) <= 0.25 + 1e-9
    assert build_support(ctx, ch.to_station).support_ok
    assert "host availability" in ch.constraints_affected
    new = apply_changes(lay, plan["changes"], "V2")
    s1 = next(s for s in new.supports if s.support_id == "SUP-001")
    assert s1.origin == "RELOCATED" and s1.relocation["original_station"] == 0.7 and s1.relocation["new_station"] == ch.to_station
    assert lay.supports[0].station == 0.7  # the previous layout is never overwritten


def test_relocation_that_breaks_the_spacing_triggers_an_insertion_or_fails(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, blocked_scene())
    lay = initial_layout("T", [0.5, 2.5, 4.5, 6.5, 8.4])  # only SUP-002 would be fine; make SUP-001 (0.5) fail instead: 0.5 has a host -> use a hole at 2.2-2.8
    ctx2 = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((3.9, -5, 4.0), (15, 5, 4.2), "R2")])
    lay2 = initial_layout("T", [0.5, 2.5, 4.4, 6.2, 8.0, 8.6])
    plan = find_relocation(ctx2, lay2, "SUP-002", "no host above")
    assert plan is not None
    actions = [c.action for c in plan["changes"]]
    assert actions in (["RELOCATE"], ["RELOCATE", "INSERT"])
    new = apply_changes(lay2, plan["changes"], "V2")
    xs = new.stations()
    assert all(b - a <= 2.0 + 1e-9 for a, b in zip(xs, xs[1:]))  # a relocation must NOT silently violate the spacing
    # no feasible alternative at all (roof only far away): relocation is refused rather than forced
    ctx3 = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((7.0, -5, 4.0), (15, 5, 4.2), "R2")])
    assert find_relocation(ctx3, lay2, "SUP-002", "no host above") is None


def test_revision_loop_stores_every_revision_and_never_overwrites(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((3.9, -5, 4.0), (15, 5, 4.2), "R2")])
    lay = initial_layout("T", [0.5, 2.5, 4.4, 6.2, 8.0, 8.6])
    final, revs, vals, unfixable = revise_until_stable(ctx, lay)
    assert revs and revs[0].parent_revision is None and all(b.parent_revision == a.revision_id for a, b in zip(revs, revs[1:]))
    assert revs[0].validation_before["status"] == "FAIL" and not unfixable
    assert final.layout_id == f"V{len(revs) + 1}" and vals[-1].status in (Overall.UNRESOLVED, Overall.PASS_WITH_WARNINGS, Overall.PASS)
    assert lay.supports[1].station == 2.5 and lay.layout_id == "V1"  # V1 is untouched
    assert revs[0].layout_after == "V2" and [c.action for c in revs[0].changes][0] in ("RELOCATE", "INSERT")
    ids = [s.support_id for s in final.supports]
    assert len(ids) == len(set(ids))  # stable unique support ids


def test_global_replan_reports_infeasibility_with_causes_instead_of_weakening_constraints(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((7.0, -5, 4.0), (15, 5, 4.2), "R2")])
    xs, fm = replan_global(ctx)
    assert xs is None and fm.infeasible_stretches
    st = fm.infeasible_stretches[0]
    assert st["length_m"] > ctx.params.max_spacing_m and st["main_causes"] and "no host above" in st["main_causes"][0]["cause"]
    ctx_ok = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (15, 5, 4.2), "ROOF")])
    xs2, _ = replan_global(ctx_ok)
    assert xs2 and all(b - a <= 2.0 + 1e-9 for a, b in zip(xs2, xs2[1:])) and len(xs2) == 5


# ------------------------------------------------------------------------------------------------ BOM and evidence trace after revision
def test_bom_and_trace_follow_the_revised_layout(bundle):
    els, topo = long_run()
    ctx = ctx_for(bundle, els, topo, [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((3.9, -5, 4.0), (15, 5, 4.2), "R2")])
    final, revs, vals, _ = revise_until_stable(ctx, initial_layout("T", [0.5, 2.5, 4.4, 6.2, 8.0, 8.6]))
    bom = generate_bom(ctx, final)
    n = len(final.supports)
    items = {i["article"]: i for i in bom["items"]}
    assert bom["supports"] == n and sum(i["quantity"] for a, i in items.items() if a in ("79744", "79745", "557092")) == 2 * n  # two rods per support
    assert items["559763"]["evidence"] == "EXPERIMENTAL_ASSUMPTION" and items["77347"]["lvi_number"] == "3219073"  # Dahl identity, nothing else from Dahl
    moved = next(s for s in final.supports if s.relocation)
    t = why_support(ctx, final, vals[-1], moved.support_id, revs, ["A_MAX_SPACING"])
    assert t["located_here_because"]["relocation"]["original_station"] == pytest.approx(moved.relocation["original_station"]) and t["located_here_because"]["revisions"]
    assert "registered maximum" in t["required_because"] or "end support" in t["required_because"]
    assert t["assumptions"] == ["A_MAX_SPACING"] and t["geometry"]["channel"]["manufacturer_cad"] is False and t["product"]["channel"]["lvi"] == "3219073"


# ------------------------------------------------------------------------------------------------ duct mass (no Walraven)
def test_duct_mass_is_an_experimental_assumption_without_the_walraven_table(bundle):
    els, topo = l_run()
    run = run_of(els, topo)
    run = run.model_copy(update={"section_mm": [400.0, 500.0]})
    tag, inv = duct_mass_investigation(bundle, run)
    assert tag.evidence == Evidence.EXPERIMENTAL_ASSUMPTION and tag.source_document is None
    assert tag.value == pytest.approx(2 * 0.9 * 0.0007 * 7850, abs=1e-3)  # perimeter x 0.7 mm x 7850 kg/m3
    assert "REMOVED" in inv["walraven_duct_weight_table"] and inv["sheet_thickness_source"]["applicability"].startswith("CONDITIONAL") and "no IfcMaterial" in inv["ifc_material"]
    assert thickness_mm_from_statement("a,b ≤ 800: 0,7 mm; 800 < a,b ≤ 1400: 0,9 mm; a,b > 1400: 1,0 mm", 1000) == 0.9


# ------------------------------------------------------------------------------------------------ agent layer
def mini_session(bundle, tmp_path, scene=None, els=None, topo=None):
    bus = EventBus("TEST", tmp_path / "trace.jsonl")
    s = DesignSession(ROOT, bus, out_dir=tmp_path)
    els, topo = (els, topo) if els else long_run()
    s.ctx = ctx_for(s.bundle, els, topo, scene or [box((-5, -5, 4.0), (2.2, 5, 4.2), "R1"), box((3.9, -5, 4.0), (15, 5, 4.2), "R2")])
    s.run = s.ctx.run
    s.duct_system = None
    return s


def test_tool_arguments_contain_no_numbers_so_the_agent_cannot_supply_engineering_values(tmp_path):
    s = DesignSession(ROOT, EventBus(None))
    for name, spec in s.specs.items():
        schema = json.dumps(spec.args_model.model_json_schema())
        assert '"number"' not in schema and '"integer"' not in schema, name  # ids and enums only
        assert spec.args_model.model_config.get("extra") == "forbid" and spec.specialist in ("RUN_ANALYSIS", "EVIDENCE", "SUPPORT_PLANNING", "SPATIAL_VALIDATION", "ENGINEERING_REVIEW")
    assert {"inspect_run", "get_run_topology", "get_applicable_evidence", "get_support_system", "generate_layout_candidates", "find_hosts", "check_rod_paths", "check_support_geometry",
            "calculate_loads", "check_capacity", "validate_layout", "revise_layout", "generate_bom", "trace_design_decision"} <= set(s.specs)


def test_the_agent_cannot_pass_a_number_or_an_unregistered_assumption(tmp_path):
    bus = EventBus("T")
    s = DesignSession(ROOT, bus)
    r = s.call("find_hosts", {"layout_id": "V1", "station": 4.2})  # an invented number is rejected by the typed schema
    assert not r["ok"] and "rejected" in r["summary"]
    r = s.call("use_registered_assumption", {"assumption_id": "A_MAX_SPACING_3M"})  # not a registered id
    assert not r["ok"]
    r = s.call("no_such_tool", {})
    assert not r["ok"]
    assert [e.event_type for e in bus.events].count("TOOL_CALL_REJECTED") == 3
    assert not s.tool_calls  # rejected calls are not executed


def test_events_are_emitted_by_the_real_workflow_with_real_timestamps(tmp_path):
    bus = EventBus("TEST", tmp_path / "trace.jsonl")
    s = DesignSession(ROOT, bus, out_dir=tmp_path)
    s.call("get_applicable_evidence", {"topic": EvidenceTopic.CHANNEL_CAPACITY.value})
    s.call("get_applicable_evidence", {"topic": EvidenceTopic.ROD_CAPACITY.value})
    types = [e.event_type for e in bus.events]
    assert types[:2] == ["TOOL_CALL_STARTED", "EVIDENCE_QUERY_STARTED"] and "EVIDENCE_FOUND" in types and "EVIDENCE_GAP_FOUND" in types and types[-1] == "TOOL_CALL_COMPLETED"
    assert all(e.event_type in EVENT_TYPES and e.run_id == "TEST" and e.message and e.timestamp for e in bus.events)
    t = [e.t_rel_s for e in bus.events]
    assert t == sorted(t) and t[-1] > t[0]  # measured, monotonic
    lines = (tmp_path / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == len(bus.events) and json.loads(lines[0])["actor"] == "EVIDENCE" and json.loads(lines[0])["event_type"] == "TOOL_CALL_STARTED"
    gap = next(e for e in bus.events if e.event_type == "EVIDENCE_GAP_FOUND")
    assert "rod" in gap.message.lower() and "tension" in json.dumps(gap.data).lower()


def test_events_and_revisions_are_consistent(bundle, tmp_path):
    s = mini_session(bundle, tmp_path)
    s.call("generate_layout_candidates", {})
    cand = next(c for c in s.candidates if c.strategy == "GREEDY_FARTHEST")
    s.call("start_layout", {"candidate_id": cand.candidate_id})
    s.call("validate_layout", {"layout_id": "V1"})
    fails = len(s.validations["V1"].issues)
    steps = 0
    while s.validations[s.current_layout].issues and steps < 10:
        r = s.call("revise_layout", {"layout_id": s.current_layout})
        steps += 1
        if not r["data"].get("repaired"):
            break
    relocations = sum(1 for rv in s.revisions for c in rv.changes if c.action == "RELOCATE")
    inserts = sum(1 for rv in s.revisions for c in rv.changes if c.action == "INSERT")
    evs = [e.event_type for e in s.bus.events]
    assert evs.count("SUPPORT_RELOCATED") == relocations and evs.count("SUPPORT_INSERTED") >= inserts - 0 and evs.count("LAYOUT_REVISION_STARTED") >= len(s.revisions)
    assert fails > 0 and len(s.revisions) >= 1 and set(s.layouts) == {f"V{i}" for i in range(1, len(s.revisions) + 2)}
    assert s.validations[s.current_layout].counts["FAIL"] < fails
    for rv in s.revisions:
        assert rv.layout_after in s.layouts and rv.validation_after["layout"] == rv.layout_after


def test_mock_llm_manager_cannot_bypass_the_boundary(bundle, tmp_path):
    """A mocked LLM policy proposes invalid actions; the same tools reject them and the design state does not change."""
    s = mini_session(bundle, tmp_path)

    class MockLLM:
        name = "mock_llm"
        def __init__(self):
            self.script = [Action("generate_layout_candidates", {}, "mock: plan"), Action("start_layout", {"candidate_id": "C1", "stations": "0.5,2.5"}, "mock: inject stations"),
                           Action("use_registered_assumption", {"assumption_id": "A_MAX_SPACING_4M"}, "mock: invent an assumption"), Action("start_layout", {"candidate_id": "C1"}, "mock: valid")]
        def interpret_brief(self, s):
            return {"method": "mock"}
        def next_action(self, s):
            return self.script.pop(0) if self.script else None

    run_with_policy(s, MockLLM())
    rej = [e for e in s.bus.events if e.event_type == "TOOL_CALL_REJECTED"]
    assert len(rej) == 2 and set(s.layouts) == {"V1"}  # only the valid start_layout created a layout; no injected stations
    assert s.policy_name == "mock_llm" and [d["decider"] for d in s.decisions] == ["mock_llm"] * 4
    assert s.layouts["V1"].stations() == [x.station for x in s.candidates[0].supports]


def test_deterministic_policy_is_reproducible_and_covers_the_workflow_order(bundle, tmp_path):
    s = DesignSession(ROOT, EventBus(None))
    pol = DeterministicManagerPolicy()
    pol.interpret_brief(s)
    assert s.brief_interpretation["vendor"] == "fischer" and s.brief_interpretation["assumptions_only_if_registered"] and "no LLM" in s.brief_interpretation["method"]
    assert pol.next_action(s).tool == "inspect_run"
    s.run = object()
    assert pol.next_action(s).tool == "get_run_topology"
    s.topology_viewed = True
    nxt = pol.next_action(s)
    assert nxt.tool == "get_applicable_evidence" and nxt.args["topic"] == EvidenceTopic.SPACING.value


def test_brief_is_versioned_and_recorded():
    s = DesignSession(ROOT, EventBus(None))
    assert s.brief["version"] == "1.0" and "Do not invent engineering values" in s.brief["text"] and "Clearly identify unresolved engineering decisions" in s.brief["text"]


@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="optional integration test: needs OPENAI_API_KEY (no live LLM in unit tests)")
def test_real_llm_manager_integration(tmp_path):
    from mep_support.agents.openai_manager import run_with_openai_manager

    s = DesignSession(ROOT, EventBus(None), out_dir=tmp_path)
    assert run_with_openai_manager(s)


def test_openai_manager_agent_builds_offline_from_the_same_typed_tools():
    pytest.importorskip("agents")
    from mep_support.agents.openai_manager import build_manager_agent

    s = DesignSession(ROOT, EventBus(None))
    agent = build_manager_agent(s)
    names = {t.name for t in agent.tools}
    assert names == set(s.specs) and all(t.params_json_schema.get("additionalProperties") is False for t in agent.tools)


# ------------------------------------------------------------------------------------------------ baselines are preserved
def test_sprint4_baseline_outputs_are_untouched():
    d = json.loads((ROOT / "outputs/design_sprint4/design.json").read_text(encoding="utf-8"))
    assert d["design_status"] == "DESIGN_GENERATED_UNVERIFIED" and d["n_supports"] == 6 and d["relocated_supports"]
    assert {t["name"] for t in d["tagged_inputs"]} >= {"duct_mass_per_length", "max_support_spacing"}  # the old Walraven-based design is kept as the segment-level baseline
    assert json.loads((ROOT / "outputs/manufacturer_sprint35/readiness.json").read_text(encoding="utf-8"))["classification"] == "NOT_READY"
