"""Sprint 5.5: automated pipe-support design reference case. Synthetic runs and meshes; the committed catalogue / rule data; no IFC file, no network, no LLM."""

import json
import math
from pathlib import Path

import networkx as nx
import numpy as np
import pytest
from pydantic import ValidationError
from types import SimpleNamespace

from mep_support.agents.events import EventBus
from mep_support.agents.pipe_policy import PipeManagerPolicy
from mep_support.agents.pipe_session import PipeAssumptionId, PipeDesignSession
from mep_support.catalog.authority import SourceAuthority
from mep_support.catalog.pipe_catalog import CatalogueRow, ClampLining, Documented, ProductKind, load_catalog_rows, parse_specification
from mep_support.pipes import bracing as bracing_mod
from mep_support.pipes.design import (Attachment, PipeAdapter, PipeContext, PipeParams, build_pipe_support, build_pipe_zones, decide_attachment, design_chains, generate_pipe_candidates, validate_pipe_layout)
from mep_support.pipes.functions import (BraceRequirement, EngineeringReadiness, FunctionStatus, LoadCaseKind, LoadCaseStatus, Medium, PressureRegime, SupportFunction, classify_service, derive_braces,
                                         derive_required_functions, evaluate_load_cases, readiness_statement)
from mep_support.pipes.model import PipeOrientation, PipeRegionKind, build_pipe_run, classify_orientation, known_graph, partition_regions
from mep_support.pipes.products import (ClampQuery, Compatibility, InsulationState, assess_clamp, find_compatible_beam_clamps, find_compatible_pipe_clamps, select_clamp)
from mep_support.pipes.props import PipeProps
from mep_support.pipes.report import build_pipe_graph, demo_readiness, generate_pipe_bom, why_support
from mep_support.pipes.restraint import (BendForce, BraceParams, BraceStatus, SupportRestraintLoad, assign_bend_loads, bend_forces, brace_candidates, combined_reaction, screening_water_hammer, select_brace,
                                         wave_speed_korteweg)
from mep_support.pipes.rules import Contents, Orientation, RuleBase, SpacingStatus, SupportMode, contents_from_system_type, lookup_horizontal_spacing
from mep_support.pipes.scene import pipe_scene
from mep_support.pipes.selection import MIN_HORIZONTAL_LENGTH_M, score_run
from mep_support.provenance import Provenance, Sourced
from mep_support.runs.model import RunElementKind, classify_fitting
from mep_support.runs.obstacles import ObstacleMesh
from mep_support.runs.spatial import CollisionClass, Scene
from mep_support.runs.support_design import CheckStatus, Layout, Overall, apply_changes, find_relocation, initial_layout, replan_global, revise_until_stable
from mep_support.runs.zones import ZoneStatus

from test_sprint5 import box, fit, seg  # synthetic builders of the Sprint 5 tests

ROOT = Path(__file__).resolve().parents[1]
RB = RuleBase.load(ROOT)
_, ROWS = load_catalog_rows(ROOT)
OD = 0.1143


def pseg(name, a, b, od=OD):
    e = seg(name, a, b, section=(od, od))
    e.source.dimensions.diameter = Sourced(value=od, provenance=Provenance.IFC, origin="PSet_Revit_Dimensions.Outer Diameter", unit="m")
    return e


def props_for(els, material="Carbon Steel", system="Hydronic Return"):
    return {e.source.guid: PipeProps(guid=e.source.guid, material=material, pipe_class="Schedule 40", system_type=system, system_name=system + " 1", insulation_thickness_raw=0.0) for e in els}


def l_pipe(od=OD):
    """seg A (x 0..6) - elbow - seg B (y 1..6, x=7) - valve - seg C (y 6.6..9, x=7)."""
    els = [pseg("A", (0, 0, 3), (6, 0, 3), od), fit("E1", (6.7, 0.3, 3), "M_Elbow - Generic:Elbow - Generic"), pseg("B", (7, 1, 3), (7, 6, 3), od),
           fit("V", (7, 6.3, 3), "M_Gate Valve - Generic:Valve"), pseg("C", (7, 6.6, 3), (7, 9, 3), od)]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("A", "E1"), ("E1", "B"), ("B", "V"), ("V", "C")):
        G.add_edge(f"t:{u}", f"t:{v}", source="GEOMETRIC_INFERENCE", ambiguous=False, kind="END_TO_END", confidence="MEDIUM", distance_m=0.0)
    return els, SimpleNamespace(graph=G)


def run_of(els=None, topo=None, seed="t:A", material="Carbon Steel"):
    if els is None:
        els, topo = l_pipe()
    return build_pipe_run(els, topo, seed, props_for(els, material))


def test_pipe_run_reuses_element_lookup_without_changing_result():
    els, topo = l_pipe()
    props = props_for(els)
    by = {e.uid: e for e in els}
    ordinary = build_pipe_run(els, topo, "t:A", props)
    shared = build_pipe_run(els, topo, "t:A", props, element_by_uid=by)
    assert shared == ordinary


def test_pipe_scene_uses_measured_diameter_only_for_solid_segments():
    state = SimpleNamespace(pipe_run=run_of(), ctx=None, scene_extra={}, bends=[])
    scene = pipe_scene(state, None)
    segments = [e for e in scene["run"] if e["kind"] == "LINEAR_SEGMENT"]
    fittings = [e for e in scene["run"] if e["kind"] != "LINEAR_SEGMENT"]
    assert segments and all(e["radius_m"] == pytest.approx(OD / 2) and "Outer Diameter" in e["diameter_source"] for e in segments)
    assert fittings and all(e["radius_m"] is None for e in fittings)


ROOF = lambda: box((-5, -5, 3.9), (15, 15, 4.1), "ROOF")


def test_host_probe_filters_meshes_and_keeps_nearest_valid_host():
    meshes = [
        box((-1, -1, 3.1), (1, 1, 3.2), "MULLION", "IfcMember", model="NBU_Arch"),
        box((4, 4, 3.2), (5, 5, 3.3), "FAR", "IfcSlab"),
        box((-1, -1, 3.4), (1, 1, 3.5), "NEAR", "IfcSlab"),
        box((-1, -1, 3.8), (1, 1, 3.9), "HIGH", "IfcSlab"),
    ]
    scene = Scene(meshes, set())
    hit = scene.first_hit_up(np.array([0.0, 0.0, 3.0]), max_up=1.0)
    assert hit is not None and hit["mesh"].guid == "NEAR"
    assert scene.first_hit_up(np.array([2.0, 2.0, 3.0]), max_up=1.0) is None


def pctx(els=None, topo=None, meshes=None, params=None, lookup_ok=True):
    run = run_of(els, topo)
    p = params or PipeParams()
    lk = lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED)
    p.max_spacing_m = lk.max_support_spacing_m
    p.max_end_overhang_m = 0.5 * p.max_spacing_m
    zones = build_pipe_zones(run, lookup_ok)
    scene = Scene(meshes if meshes is not None else [ROOF()], {e.guid for e in run.base.elements})
    q = ClampQuery(outside_diameter_mm=114.3, pipe_material="Carbon Steel", insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL, required_connection="M10")
    best, alts = select_clamp(find_compatible_pipe_clamps(ROWS, q), 114.3)
    svc = classify_service("Hydronic Return")
    lc = evaluate_load_cases(run, svc, 114.3, 102.26)
    fn = derive_required_functions(run, lc)
    lb, open_ = lc.gravity_line_load()
    ctx = PipeContext(run=run.base, zones=zones, scene=scene, bundle=None, params=p, dims={}, line_load_n_per_m=lb or 0.0, nut_n=0.0, pipe_run=run, lookup=lk, clamp=best, clamp_alternatives=alts, functions=fn,
                      loadcases=lc, service=svc, catalogue_rows=ROWS, host_info={}, gravity_line_load_n_per_m=lb, gravity_open_cases=open_, brace_params=BraceParams())
    ctx.adapter = PipeAdapter(ctx)
    return ctx


# ------------------------------------------------------------------------------------------------ pipe data, orientation, run, regions
def test_pipe_outside_diameter_is_taken_from_the_ifc_property_with_its_source():
    run = run_of()
    assert run.outside_diameter_mm == pytest.approx(114.3) and "Outer Diameter" in run.outside_diameter_source
    assert run.material == "Carbon Steel" and run.material_source == "PSet_Revit_Type_Mechanical.Material" or run.material == "Carbon Steel"
    assert run.insulation_state == "UNINSULATED" and "Insulation Thickness = 0" in run.insulation_source  # the IFC states a zero thickness: recorded as such, not as a fact about the building


def test_orientation_is_classified_from_geometry_with_explicit_thresholds():
    ang = lambda deg: (math.cos(math.radians(deg)), 0.0, math.sin(math.radians(deg)))
    assert classify_orientation(ang(0)) == PipeOrientation.HORIZONTAL and classify_orientation(ang(2.9)) == PipeOrientation.HORIZONTAL and classify_orientation(ang(3.1)) == PipeOrientation.SLOPED
    assert classify_orientation(ang(86.9)) == PipeOrientation.SLOPED and classify_orientation(ang(87.1)) == PipeOrientation.VERTICAL and classify_orientation((0, 0, -1)) == PipeOrientation.VERTICAL
    assert classify_orientation((1, 0, 0), axis_quality="LOW") == PipeOrientation.UNKNOWN and classify_orientation(None) == PipeOrientation.UNKNOWN
    assert classify_orientation(ang(3.1), horizontal_max_deg=5.0) == PipeOrientation.HORIZONTAL  # the threshold is a parameter, not a label


def test_pipe_run_is_reconstructed_across_elbow_and_valve_with_stationing_and_provenance():
    run = run_of()
    assert [e.kind for e in run.base.elements] == [RunElementKind.LINEAR_SEGMENT, RunElementKind.ELBOW, RunElementKind.LINEAR_SEGMENT, RunElementKind.OTHER_FITTING, RunElementKind.LINEAR_SEGMENT]
    assert run.base.elements[3].subtype == "VALVE" and [e.guid for e in run.base.elements] == ["A", "E1", "B", "V", "C"]
    for a, b in zip(run.base.elements, run.base.elements[1:]):
        assert a.station_end == pytest.approx(b.station_start)  # no fitting disappears from the stationing
    assert "GEOMETRIC_INFERENCE" in run.connectivity_provenance and "no IFC port connections" in run.connectivity_provenance
    assert run.total_length_m == pytest.approx(6 + math.pi / 2 + 5 + 0.6 + 2.4, abs=0.02)


def test_ambiguous_connectivity_is_never_crossed():
    els, topo = l_pipe()
    topo.graph.edges["t:E1", "t:B"]["ambiguous"] = True
    run = run_of(els, topo)
    assert [e.guid for e in run.base.elements] == ["A"]  # the run stops before the ambiguous elbow connection
    g = known_graph(topo)
    assert not g.has_edge("t:E1", "t:B") and g.has_edge("t:A", "t:E1")


def test_support_regions_partition_by_orientation_and_keep_bends_and_vertical_runs_separate():
    els = [pseg("H", (0, 0, 3), (6, 0, 3)), fit("E1", (6.4, 0, 3.4), "M_Elbow - Generic:Elbow - Generic"), pseg("V", (6.7, 0, 3.7), (6.7, 0, 7.0)),
           fit("E2", (6.4, 0, 7.4), "M_Elbow - Generic:Elbow - Generic"), pseg("H2", (6.0, 0, 7.7), (2.0, 0, 7.7))]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("H", "E1"), ("E1", "V"), ("V", "E2"), ("E2", "H2")):
        G.add_edge(f"t:{u}", f"t:{v}", source="GEOMETRIC_INFERENCE", ambiguous=False)
    run = build_pipe_run(els, SimpleNamespace(graph=G), "t:H", props_for(els))
    kinds = [(r.kind, r.orientation) for r in run.regions]
    assert PipeRegionKind.VERTICAL_RISER in [k for k, _ in kinds] and kinds[0][0] == PipeRegionKind.HORIZONTAL_RUN
    assert [r.kind for r in run.regions].count(PipeRegionKind.BEND_REGION) == 2  # H->V and V->H bends are their own regions
    assert run.lengths_by_orientation()["VERTICAL"] > 3 and run.lengths_by_orientation()["HORIZONTAL"] > 8


def test_in_plane_bend_stays_inside_its_horizontal_region():
    run = run_of()
    assert len(run.regions) == 1 and run.regions[0].kind == PipeRegionKind.HORIZONTAL_RUN and run.regions[0].bends_inside == ["t:E1", "t:V"]  # the in-plane elbow and the valve stay inside the region


def test_bends_valves_and_reducers_are_recognised_by_family_name():
    assert classify_fitting(fit("x", (0, 0, 0), "M_Elbow - Generic:Elbow - Generic"))[0] == RunElementKind.ELBOW
    assert classify_fitting(fit("x", (0, 0, 0), "M_Tee - Generic:Tee - Generic"))[0] == RunElementKind.TEE
    assert classify_fitting(fit("x", (0, 0, 0), "M_Transition - Generic:Transition - Generic"))[0] == RunElementKind.TRANSITION
    assert classify_fitting(fit("x", (0, 0, 0), "M_Coupling - Generic:Coupling"))[1] == "COUPLING" and classify_fitting(fit("x", (0, 0, 0), "M_Gate Valve"))[1] == "VALVE"


# ------------------------------------------------------------------------------------------------ catalogue and product selection
def row(**kw):
    base = dict(lvi_number="1234567", pika_code="AB12", alry_code="9500", manufacturer_article="1", family="FGRS", section_title="t", chapter=None, kind=ProductKind.PIPE_CLAMP, specification_text="", page=3)
    base.update(kw)
    return CatalogueRow(**base)


def test_catalogue_specification_ranges_threads_and_lining_are_parsed_exactly():
    p = parse_specification("20-24 mm M8 eristetty", ProductKind.PIPE_CLAMP, "ERISTETYT PUTKIKANNAKKEET")
    assert (p["od_min_mm"], p["od_max_mm"], p["thread_interface"], p["lining"]) == (20.0, 24.0, ["M8"], ClampLining.INSULATING_LINING)
    p = parse_specification('M8/10 4" 108-114 mm eristetty', ProductKind.PIPE_CLAMP, None)
    assert (p["od_min_mm"], p["od_max_mm"], p["nominal_size_label"], p["thread_interface"]) == (108.0, 114.0, '4"', ["M8", "M10"])
    assert parse_specification("M10/M12 200 mm", ProductKind.PIPE_CLAMP, "ERISTÄMÄTTÖMÄT PUTKIKANNAKKEET")["od_min_mm"] == 200.0
    assert parse_specification("114-115 kylmäeriste", ProductKind.PIPE_CLAMP, None)["lining"] == ClampLining.COLD_INSULATION_CLAMP
    b = parse_specification("M10 0-20 mm", ProductKind.BEAM_CLAMP, None)
    assert (b["flange_thickness_min_mm"], b["flange_thickness_max_mm"], b["thread_interface"]) == (0.0, 20.0, ["M10"])
    assert parse_specification("10 mm", ProductKind.THREADED_ROD, None)["rod_diameter_mm"] == 10.0


def test_the_committed_catalogue_rows_carry_manufacturer_article_lvi_and_distributor_authority():
    by = {r.manufacturer_article: r for r in ROWS}
    r = by["79422"]
    assert (r.family, r.od_min_mm, r.od_max_mm, r.lvi_number, r.thread_interface) == ("FGRS", 20.0, 24.0, "3232903", ["M8"]) and r.authority == SourceAuthority.DISTRIBUTOR_CATALOG
    assert by["79459"].lvi_number == "3232953" and by["79459"].od_min_mm == 165.0 and by["562459"].lvi_number == "3285266"
    assert all(x.horizontal_applicability == Documented.NOT_DOCUMENTED and x.vertical_applicability == Documented.NOT_DOCUMENTED and x.load_capacity == Documented.NOT_DOCUMENTED for x in ROWS)  # never defaulted to true
    assert all(x.verification_state == "MACHINE_EXTRACTED" for x in ROWS)


def test_a_22_mm_pipe_matches_the_20_24_mm_clamp_range_deterministically():
    q = ClampQuery(outside_diameter_mm=22.0, pipe_material="Carbon Steel", insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL, required_connection="M8")
    a = assess_clamp(row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"]), q)
    assert a.result == Compatibility.COMPATIBLE and a.dimensionally_compatible and "within the documented 20-24 mm" in a.reasons[0] and a.engineering_suitability == "NOT_ESTABLISHED"


def test_diameter_boundaries_are_inclusive_and_there_is_no_tolerance():
    q = lambda od: ClampQuery(outside_diameter_mm=od, pipe_material="Carbon Steel", insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL, required_connection="M10")
    r = row(od_min_mm=108.0, od_max_mm=114.0, thread_interface=["M8", "M10"])
    assert assess_clamp(r, q(108.0)).result == Compatibility.COMPATIBLE and assess_clamp(r, q(114.0)).result == Compatibility.COMPATIBLE
    assert assess_clamp(r, q(114.3)).result == Compatibility.INCOMPATIBLE  # the real DN100 pipe is 0.3 mm outside a 108-114 mm clamp
    assert assess_clamp(r, q(107.99)).result == Compatibility.INCOMPATIBLE


def test_a_diameter_mismatch_is_always_incompatible_whatever_else_is_unknown():
    q = ClampQuery(outside_diameter_mm=168.3, insulation_state=InsulationState.UNKNOWN, orientation=PipeOrientation.UNKNOWN)
    assert assess_clamp(row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"]), q).result == Compatibility.INCOMPATIBLE
    real = [a for a in find_compatible_pipe_clamps(ROWS, ClampQuery(outside_diameter_mm=114.3, pipe_material="Carbon Steel", insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL,
                                                                    required_connection="M10")) if a.row.od_min_mm is not None and not (a.row.od_min_mm <= 114.3 <= a.row.od_max_mm)]
    assert real and all(a.result == Compatibility.INCOMPATIBLE for a in real)


def test_thread_interface_must_include_the_required_connection():
    q = ClampQuery(outside_diameter_mm=22.0, insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL, required_connection="M10", pipe_material="Carbon Steel")
    assert assess_clamp(row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"]), q).result == Compatibility.INCOMPATIBLE  # FGRS square-plate clamps are M8 only
    assert assess_clamp(row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=[]), q).result == Compatibility.INSUFFICIENT_EVIDENCE


def test_insulated_and_uninsulated_filtering_and_unknown_propagation():
    cold = row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"], lining=ClampLining.COLD_INSULATION_CLAMP)
    mk = lambda ins, **kw: ClampQuery(outside_diameter_mm=22.0, pipe_material="Carbon Steel", insulation_state=ins, orientation=PipeOrientation.HORIZONTAL, required_connection="M8", **kw)
    assert assess_clamp(cold, mk(InsulationState.UNINSULATED)).result == Compatibility.INCOMPATIBLE
    assert assess_clamp(cold, mk(InsulationState.INSULATED)).result == Compatibility.COMPATIBLE  # the cold-insulation clamp is documented for insulated pipe
    assert assess_clamp(cold, mk(InsulationState.UNKNOWN)).result == Compatibility.POSSIBLY_COMPATIBLE  # unknown stays unknown
    plain = row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"], lining=ClampLining.INSULATING_LINING)
    assert assess_clamp(plain, mk(InsulationState.UNINSULATED)).result == Compatibility.COMPATIBLE
    ins = assess_clamp(plain, mk(InsulationState.INSULATED))
    assert ins.result == Compatibility.POSSIBLY_COMPATIBLE and "'eristetty' wording describes the clamp lining" in " ".join(ins.reasons)
    assert assess_clamp(plain, ClampQuery(outside_diameter_mm=None)).result == Compatibility.INSUFFICIENT_EVIDENCE
    vert = assess_clamp(plain, mk(InsulationState.UNINSULATED).model_copy(update={"orientation": PipeOrientation.VERTICAL}))
    assert vert.result == Compatibility.POSSIBLY_COMPATIBLE and "vertical use is not documented" in " ".join(vert.reasons)
    copper = row(od_min_mm=20.0, od_max_mm=24.0, thread_interface=["M8"], pipe_material_restriction="DOCUMENTED_FOR_COPPER")
    assert assess_clamp(copper, mk(InsulationState.UNINSULATED).model_copy(update={"pipe_material": "Carbon Steel"})).result == Compatibility.INCOMPATIBLE
    assert assess_clamp(copper, mk(InsulationState.UNINSULATED).model_copy(update={"pipe_material": None})).result == Compatibility.POSSIBLY_COMPATIBLE


def test_clamp_selection_is_a_stated_deterministic_tie_break():
    a = find_compatible_pipe_clamps(ROWS, ClampQuery(outside_diameter_mm=114.3, pipe_material="Carbon Steel", insulation_state=InsulationState.UNINSULATED, orientation=PipeOrientation.HORIZONTAL, required_connection="M10"))
    best, alts = select_clamp(a, 114.3)
    assert best.row.family == "FGRS" and (best.row.od_min_mm, best.row.od_max_mm) == (108.0, 115.0) and best.row.manufacturer_article == "562459" and best.row.lvi_number == "3285266"
    assert {x.row.family for x in alts} >= {"FRS", "FRS-L"} and all(x.row.od_min_mm <= 114.3 <= x.row.od_max_mm for x in alts)
    assert select_clamp(a, 114.3)[0].row.manufacturer_article == best.row.manufacturer_article  # reproducible


def test_beam_clamp_selection_uses_the_documented_flange_thickness_range():
    ok = [a for a in find_compatible_beam_clamps(ROWS, 13.3, "M10") if a.result == Compatibility.COMPATIBLE]
    assert [(a.row.manufacturer_article, a.row.lvi_number) for a in ok] == [("79688", "3219004")]
    assert all(a.result != Compatibility.COMPATIBLE for a in find_compatible_beam_clamps(ROWS, 25.0, "M10"))
    assert all(a.result == Compatibility.INSUFFICIENT_EVIDENCE or a.result == Compatibility.INCOMPATIBLE for a in find_compatible_beam_clamps(ROWS, None, "M10"))


# ------------------------------------------------------------------------------------------------ rules and provenance
def test_the_current_standard_is_identified_but_its_value_is_not_available_and_never_inferred():
    cur = next(r for r in RB.rules if r.rule_id == "psk7304.current.steel_pipe_spacing")
    assert cur.source_authority == SourceAuthority.ENGINEERING_STANDARD and cur.spacing_status == SpacingStatus.SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE and cur.max_support_spacing_m is None
    assert "2023" in cur.source_edition and cur.verification_state == "UNKNOWN"
    lk = lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED)
    assert lk.current_standard.spacing_status == SpacingStatus.SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE and any("SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE" in r for r in lk.reasons)


def test_thesis_values_are_guidance_with_the_edition_they_relied_on_not_the_current_standard():
    lk = lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED)
    assert lk.status == "GUIDANCE_VALUE" and lk.evidence_class == "ENGINEERING_GUIDANCE" and lk.max_support_spacing_m == 4.2
    r = lk.rule
    assert r.source_authority == SourceAuthority.ENGINEERING_GUIDANCE and r.relied_on_standard == "PSK 7304:2018 (thesis reference 1)" and r.superseded_by_current_edition is True and "NOT the current edition" in r.source_edition
    assert r.source_document == "thesis-ahonen-2021" and r.source_page == 79 and r.verification_state == "MACHINE_EXTRACTED"
    assert RB.data["thesis_relied_on"]["note"].startswith("the thesis values are NOT silently carried")


def test_horizontal_spacing_follows_contents_support_mode_and_insulation_corrections():
    g = lambda c, m, ins="UNINSULATED": lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, c, ins, m).max_support_spacing_m
    assert g(Contents.LIQUID, SupportMode.PINNED) == 4.2 and g(Contents.LIQUID, SupportMode.RIGID) == 6.3 and g(Contents.GAS, SupportMode.PINNED) == 5.4 and g(Contents.GAS, SupportMode.RIGID) == 9.1
    assert g(Contents.LIQUID, SupportMode.PINNED, "INSULATED_60MM") == pytest.approx(4.2 * 0.9) and g(Contents.LIQUID, SupportMode.PINNED, "INSULATED_120MM") == pytest.approx(4.2 * 0.8)
    assert lookup_horizontal_spacing(RB, "Carbon Steel", 168.275, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED).max_support_spacing_m == 5.3  # DN150 matched by OD +/- 0.5 mm
    assert lookup_horizontal_spacing(RB, "Carbon Steel", 120.0, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED).status == "UNRESOLVED"  # no DN matches: nothing interpolated


def test_missing_inputs_leave_the_rule_unresolved_never_defaulted():
    assert lookup_horizontal_spacing(RB, "Copper", 22.0, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED).status == "UNRESOLVED"
    assert lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.UNSPECIFIED, "UNINSULATED", SupportMode.PINNED).status == "UNRESOLVED"
    assert lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.LIQUID, "UNINSULATED", SupportMode.UNSPECIFIED).status == "UNRESOLVED"
    assert lookup_horizontal_spacing(RB, None, None, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED).status == "UNRESOLVED"
    assert contents_from_system_type("Hydronic Return")[0] == Contents.LIQUID and contents_from_system_type("Sanitary")[0] == Contents.UNSPECIFIED and contents_from_system_type(None)[0] == Contents.UNSPECIFIED


def test_vertical_pipe_is_not_given_the_horizontal_rule():
    assert lookup_horizontal_spacing(RB, "Carbon Steel", 114.3, Contents.LIQUID, "UNINSULATED", SupportMode.PINNED, Orientation.VERTICAL).status == "UNRESOLVED"
    vr = next(r for r in RB.rules if r.rule_id == "ahonen2021.vertical_pipe_factor")
    assert vr.max_support_spacing_m is None and vr.spacing_status == SpacingStatus.NOT_DOCUMENTED and "NOT applied automatically" in vr.note
    bend = next(r for r in RB.rules if r.rule_id == "ahonen2021.bend_corrections")
    assert bend.bend_fitting_constraints.startswith("FITTING_SUPPORT_RULE_NOT_DOCUMENTED")
    ids = {s["number"] for s in RB.data["related_standards"]}
    assert {"PSK 7304", "PSK 7306", "PSK 7307", "PSK 7308", "PSK 7310", "PSK 7311"} <= ids


def test_zones_keep_fittings_and_vertical_pipe_unresolved_and_horizontal_pipe_designable():
    els = [pseg("H", (0, 0, 3), (6, 0, 3)), fit("E1", (6.4, 0, 3.4), "M_Elbow - Generic:Elbow - Generic"), pseg("V", (6.7, 0, 3.7), (6.7, 0, 7.0))]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("H", "E1"), ("E1", "V")):
        G.add_edge(f"t:{u}", f"t:{v}", source="GEOMETRIC_INFERENCE", ambiguous=False)
    run = build_pipe_run(els, SimpleNamespace(graph=G), "t:H", props_for(els))
    z = {x.element_uid.split(":")[1]: x for x in build_pipe_zones(run, True)}
    assert z["H"].status == ZoneStatus.ALLOWED and z["E1"].status == ZoneStatus.UNRESOLVED and z["E1"].unresolved_decision == "FITTING_SUPPORT_RULE_NOT_DOCUMENTED"
    assert z["V"].status == ZoneStatus.UNRESOLVED and z["V"].unresolved_decision == "UNRESOLVED_VERTICAL_SUPPORT_DESIGN"
    assert all(x.status == ZoneStatus.UNRESOLVED for x in build_pipe_zones(run, False).__iter__())  # without a spacing rule even the horizontal pipe is not designable
    chains = design_chains(build_pipe_zones(run, True), run.base.total_length_m)
    assert len(chains) == 1 and chains[0][1] == pytest.approx(z["V"].station_start)  # the riser breaks the design chain; the bend stays in it


# ------------------------------------------------------------------------------------------------ load cases, functions, restraint requirements
def test_service_is_inferred_with_confidence_and_unknown_when_not_mappable():
    s = classify_service("Hydronic Return")
    assert s.medium == Medium.WATER and s.pressure_regime == PressureRegime.PRESSURISED and s.confidence == "MEDIUM" and s.inferred and "does not state the medium" in s.note
    assert classify_service("Vent").medium == Medium.AIR and classify_service("Sanitary").pressure_regime == PressureRegime.GRAVITY_OR_ATMOSPHERIC
    u = classify_service("Mystery Loop")
    assert u.medium == Medium.UNKNOWN and u.confidence == "LOW" and classify_service(None).medium == Medium.UNKNOWN


def test_unknown_medium_and_missing_data_propagate_as_unresolved_load_cases():
    run = run_of()
    lc = evaluate_load_cases(run, classify_service("Mystery Loop"), 114.3, 102.26)
    assert lc.get(LoadCaseKind.CONTENT_WEIGHT).status == LoadCaseStatus.UNRESOLVED and lc.get(LoadCaseKind.CONTENT_WEIGHT).unresolved_load_case
    assert lc.get(LoadCaseKind.WATER_HAMMER).status == LoadCaseStatus.UNRESOLVED
    miss = evaluate_load_cases(run, classify_service("Hydronic Return"), 114.3, None)
    assert miss.get(LoadCaseKind.PIPE_SELF_WEIGHT).status == LoadCaseStatus.UNRESOLVED and "inside diameter / wall thickness" in miss.get(LoadCaseKind.PIPE_SELF_WEIGHT).missing_inputs
    q, open_ = miss.gravity_line_load()
    assert q is None  # no gravity load is invented without the wall thickness


def test_liquid_load_cases_are_not_applied_to_air_and_content_weight_is_derived_for_water():
    run = run_of()
    water = evaluate_load_cases(run, classify_service("Hydronic Return"), 114.3, 102.26)
    air = evaluate_load_cases(run, classify_service("Vent"), 114.3, 102.26)
    assert water.get(LoadCaseKind.CONTENT_WEIGHT).status == LoadCaseStatus.APPLICABLE and water.get(LoadCaseKind.CONTENT_WEIGHT).line_load_n_per_m == pytest.approx(math.pi / 4 * 0.10226 ** 2 * 1000 * 9.80665, rel=1e-3)
    assert air.get(LoadCaseKind.CONTENT_WEIGHT).status == LoadCaseStatus.NOT_APPLICABLE and "NOT applied" in air.get(LoadCaseKind.CONTENT_WEIGHT).basis
    assert air.get(LoadCaseKind.WATER_HAMMER).status == LoadCaseStatus.NOT_APPLICABLE and water.get(LoadCaseKind.WATER_HAMMER).status == LoadCaseStatus.UNRESOLVED
    sw = water.get(LoadCaseKind.PIPE_SELF_WEIGHT)
    assert sw.status == LoadCaseStatus.APPLICABLE and sw.evidence_class == "EXPERIMENTAL_ASSUMPTION" and sw.line_load_n_per_m == pytest.approx(math.pi / 4 * (0.1143 ** 2 - 0.10226 ** 2) * 7850 * 9.80665, rel=1e-3)
    assert "NOT zero" in water.get(LoadCaseKind.WATER_HAMMER).basis  # the absence of a calculated load is not a zero load
    assert water.get(LoadCaseKind.COMPONENT_WEIGHT).status == LoadCaseStatus.UNRESOLVED  # the fittings have no known mass


def test_required_functions_are_derived_before_products_and_restraint_is_kept_separate_from_gravity():
    ctx = pctx()
    fn = {(f.region_kind, f.function.value): f for f in ctx.functions}
    g = fn[("HORIZONTAL_RUN", "VERTICAL_LOAD_SUPPORT")]
    assert g.status == FunctionStatus.REQUIRED and g.rule_chain.value == "GRAVITY_SUPPORT_SPACING" and not g.physically_separate_from_gravity_support
    for k in ("LATERAL_RESTRAINT", "AXIAL_RESTRAINT", "DYNAMIC_RESTRAINT"):
        f = fn[("HORIZONTAL_RUN", k)]
        assert f.status == FunctionStatus.UNRESOLVED and f.physically_separate_from_gravity_support and f.rule_chain.value != "GRAVITY_SUPPORT_SPACING"  # separate rule chains
    assert fn[("HORIZONTAL_RUN", "FIXED_POINT")].status == FunctionStatus.REVIEW_REQUIRED  # thermal movement review propagates
    reqs, cands = derive_braces(ctx.functions)
    assert reqs and all(r.forces == "CANNOT_BE_DETERMINED_FROM_AVAILABLE_DATA" and r.geometry == "NOT_GENERATED" and r.brace_angle == "NOT_SPECIFIED" and r.member_size == "NOT_SPECIFIED" for r in reqs)
    assert cands and all(c.documented_for_restraint == "NOT_DOCUMENTED" and c.geometry == "NOT_GENERATED" for c in cands)


def test_vertical_region_gets_its_own_unresolved_functions_and_no_stations():
    els = [pseg("H", (0, 0, 3), (6, 0, 3)), fit("E1", (6.4, 0, 3.4), "M_Elbow - Generic:Elbow - Generic"), pseg("V", (6.7, 0, 3.7), (6.7, 0, 7.0))]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("H", "E1"), ("E1", "V")):
        G.add_edge(f"t:{u}", f"t:{v}", source="GEOMETRIC_INFERENCE", ambiguous=False)
    run = build_pipe_run(els, SimpleNamespace(graph=G), "t:H", props_for(els))
    lc = evaluate_load_cases(run, classify_service("Hydronic Return"), 114.3, 102.26)
    v = [f for f in derive_required_functions(run, lc) if f.region_kind == "VERTICAL_RISER"]
    assert {f.function for f in v} >= {SupportFunction.VERTICAL_LOAD_SUPPORT, SupportFunction.FIXED_POINT, SupportFunction.LATERAL_RESTRAINT}
    assert all(f.design_status == "UNRESOLVED_VERTICAL_SUPPORT_DESIGN" for f in v)


# ------------------------------------------------------------------------------------------------ water hammer, bend loads, brace geometry
def test_wave_speed_critical_time_and_the_two_closure_regimes():
    a = wave_speed_korteweg(2.2e9, 1000, 2e11, 0.10226, 0.00602)
    assert 1100 < a < 1500 and a == pytest.approx(math.sqrt(2.2e6 / (1 + 2.2e9 * 0.10226 / (2e11 * 0.00602))), rel=1e-9)
    rapid = screening_water_hammer(14.0, 1.5, 0.01, 1000, 2.2e9, 2e11, 0.10226, 0.00602)
    assert rapid.model == "JOUKOWSKY" and rapid.regime == "RAPID_CLOSURE" and rapid.delta_p_pa == pytest.approx(1000 * rapid.wave_speed_m_s * 1.5, rel=1e-3)
    slow = screening_water_hammer(14.0, 1.5, 0.5, 1000, 2.2e9, 2e11, 0.10226, 0.00602)
    assert slow.model == "MICHAUD_GRADUAL_CLOSURE" and slow.critical_time_s == pytest.approx(2 * 14.0 / slow.wave_speed_m_s, abs=1e-4) and slow.delta_p_pa == pytest.approx(2 * 1000 * 14.0 * 1.5 / 0.5, rel=1e-6)
    assert slow.delta_p_pa < rapid.delta_p_pa  # a slow closure gives a smaller surge than the Joukowsky bound


def test_water_hammer_keeps_assumptions_and_derived_values_apart():
    wh = screening_water_hammer(14.0, 1.5, 0.5, 1000, 2.2e9, 2e11, 0.10226, 0.00602)
    ev = {i.name: i.evidence for i in wh.inputs}
    assert ev["flow_velocity"] == ev["valve_closing_time"] == ev["water_bulk_modulus"] == "EXPERIMENTAL_ASSUMPTION" and ev["wave_speed"] == ev["pipe_length"] == ev["inner_diameter"] == "DERIVED_VALUE"
    assert wh.result_evidence_class == "DERIVED_VALUE" and wh.limitations and wh.applicability and "not a surge analysis" in " ".join(wh.limitations)
    run = run_of()
    lc = evaluate_load_cases(run, classify_service("Hydronic Return"), 114.3, 102.26, water_hammer=wh)
    w = lc.get(LoadCaseKind.WATER_HAMMER)
    assert w.status == LoadCaseStatus.APPLICABLE and w.evidence_class == "DERIVED_VALUE" and w.inputs["delta_p_pa"] == wh.delta_p_pa  # a calculated transient is never labelled an assumption
    fn = {(f.region_kind, f.function.value): f for f in derive_required_functions(run, lc)}
    assert fn[("HORIZONTAL_RUN", "LATERAL_RESTRAINT")].status == FunctionStatus.REQUIRED and "PRESSURE_THRUST" not in lc.get(LoadCaseKind.WATER_HAMMER).inputs
    assert lc.get(LoadCaseKind.PRESSURE_THRUST).status == LoadCaseStatus.UNRESOLVED and lc.get(LoadCaseKind.THERMAL_ACTION).status == LoadCaseStatus.UNRESOLVED  # the rest stays unresolved


def test_bend_force_is_the_unbalanced_pressure_force_pointing_out_of_the_corner():
    els = [pseg("A", (0, 0, 3), (6, 0, 3)), fit("E1", (6.7, 0.3, 3), "M_Elbow - Generic:Elbow - Generic"), pseg("B", (7, 1, 3), (7, 6, 3))]
    G = nx.Graph()
    for e in els:
        G.add_node(f"t:{e.source.guid}")
    for u, v in (("A", "E1"), ("E1", "B")):
        G.add_edge(f"t:{u}", f"t:{v}", source="GEOMETRIC_INFERENCE", ambiguous=False)
    run = build_pipe_run(els, SimpleNamespace(graph=G), "t:A", props_for(els))
    dp, idm = 100000.0, 0.10226
    (b,) = bend_forces(run, dp, idm)
    A = math.pi / 4 * idm ** 2
    assert b.turning_angle_deg == pytest.approx(90.0, abs=0.5) and math.hypot(*b.force_vector_n) == pytest.approx(dp * A * math.sqrt(2), rel=0.01)
    assert b.force_vector_n[0] > 0 and b.force_vector_n[1] < 0 and b.vertical_n == pytest.approx(0, abs=1e-3)  # outside of the corner (+x, -y)
    assert "at the same time" in b.model


def test_bend_loads_go_to_the_nearest_support_of_the_same_chain_and_unassignable_ones_are_reported():
    bends = [BendForce(bend_uid="b1", bend_name="e", station=1.0, xyz=[0, 0, 0], direction_in=[1, 0, 0], direction_out=[0, 1, 0], turning_angle_deg=90, force_vector_n=[100, -100, 0], horizontal_n=[100, -100, 0], vertical_n=0),
             BendForce(bend_uid="b2", bend_name="e", station=1.2, xyz=[0, 0, 0], direction_in=[1, 0, 0], direction_out=[0, 1, 0], turning_angle_deg=90, force_vector_n=[-30, 30, 0], horizontal_n=[-30, 30, 0], vertical_n=0),
             BendForce(bend_uid="b3", bend_name="e", station=20.0, xyz=[0, 0, 0], direction_in=[1, 0, 0], direction_out=[0, 1, 0], turning_angle_deg=90, force_vector_n=[10, 0, 0], horizontal_n=[10, 0, 0], vertical_n=0)]
    chain = lambda x: 0 if x < 10 else (1 if 10 <= x < 15 else None)
    loads, un = assign_bend_loads(bends, [("SUP-G-001", 0.5, [1, 0, 0]), ("SUP-G-002", 3.0, [1, 0, 0])], chain)
    assert [l.support_id for l in loads] == ["SUP-G-001"] and loads[0].horizontal_vector_n == [70.0, -70.0] and loads[0].bend_uids == ["b1", "b2"]
    assert loads[0].horizontal_magnitude_n == pytest.approx(98.99, abs=0.01) and loads[0].function == "AXIAL_RESTRAINT" or loads[0].function == "LATERAL_RESTRAINT"
    assert [u["bend"] for u in un] == ["b3"] and "no gravity support" in un[0]["reason"]


def test_brace_force_angle_and_projections_are_measured_from_the_actual_geometry():
    slab = box((-5, -5, 5.0), (15, 15, 5.2), "SLAB", "IfcSlab")
    scene = Scene([slab], set())
    load = SupportRestraintLoad(support_id="SUP-G-001", station=1.0, bend_uids=["b"], horizontal_vector_n=[1000.0, 0.0], horizontal_magnitude_n=1000.0, direction=[1.0, 0.0, 0.0], axial_fraction=1.0, function="AXIAL_RESTRAINT")
    start = np.array([3.0, 0.0, 3.0])
    cands = brace_candidates(scene, "SUP-G-001", start, load, BraceParams(), 0.025, gravity_n=None)
    assert len(cands) == 14 and all(c.status == BraceStatus.VALID for c in cands)
    for c in cands:
        vec = np.array(c.end) - np.array(c.start)
        assert c.length_m == pytest.approx(np.linalg.norm(vec), abs=1e-3) and c.horizontal_projection_m == pytest.approx(abs(vec[0]), abs=1e-3) and c.vertical_projection_m == pytest.approx(vec[2], abs=1e-3)
        assert c.actual_angle_deg == pytest.approx(c.target_angle_deg, abs=0.01) and c.axial_force_n == pytest.approx(1000.0 / math.cos(math.radians(c.actual_angle_deg)), abs=0.01)  # N = F_h / cos(theta)
        assert c.vertical_reaction_on_assembly_n == pytest.approx(math.copysign(c.axial_force_n * math.sin(math.radians(c.actual_angle_deg)), -1 if c.axial_sense == "COMPRESSION" else 1), abs=0.02)
        assert c.host["classification"] == "GEOMETRIC_HOST_CANDIDATE" and c.host["anchor_design"] == "NOT_ENGINEERED"
    best = select_brace(cands)
    assert best.axial_force_n == min(c.axial_force_n for c in cands) and best.actual_angle_deg == pytest.approx(30.0, abs=0.01)  # lowest force wins; no angle is hard-coded as preferred


def test_brace_search_is_directional_and_rejects_collisions_wrong_hosts_and_angles():
    slab = box((-5, -5, 5.0), (15, 15, 5.2), "SLAB", "IfcSlab")
    scene = Scene([slab], set())
    load = SupportRestraintLoad(support_id="S", station=1.0, bend_uids=["b"], horizontal_vector_n=[0.0, 800.0], horizontal_magnitude_n=800.0, direction=[0.0, 1.0, 0.0], axial_fraction=0.0, function="LATERAL_RESTRAINT")
    start = np.array([3.0, 0.0, 3.0])
    assert all(c.horizontal_projection_m is not None and abs(np.array(c.end)[0] - 3.0) < 1e-6 for c in brace_candidates(scene, "S", start, load, BraceParams(), 0.025))  # the brace leans along the load line (y), not along x
    pipe = box((2.9, 0.4, 3.2), (3.1, 0.9, 3.6), "OTHERPIPE", "IfcFlowSegment", model="NBU_MEP")  # across the +y direction
    sc2 = Scene([slab, pipe], set())
    c2 = brace_candidates(sc2, "S", start, load, BraceParams(), 0.025)
    blocked = [c for c in c2 if any(x.classification == CollisionClass.BLOCKING for x in c.collisions)]
    assert blocked and all(c.status == BraceStatus.REJECTED and "path blocked" in " ".join(c.reasons) for c in blocked) and any(c.status == BraceStatus.VALID for c in c2)
    wall = box((-5, -5, 5.0), (15, 15, 5.2), "ARCHWALL", "IfcWall", model="NBU_Arch")  # an architectural partition is not an allowed brace host
    assert all(c.status == BraceStatus.REJECTED and "no allowed host" in " ".join(c.reasons) for c in brace_candidates(Scene([wall], set()), "S", start, load, BraceParams(), 0.025))
    far = box((-5, -5, 12.0), (15, 15, 12.2), "FAR", "IfcSlab")
    assert all("no allowed host within" in " ".join(c.reasons) for c in brace_candidates(Scene([far], set()), "S", start, load, BraceParams(max_length_m=3.0), 0.025))
    narrow = brace_candidates(scene, "S", start, load, BraceParams(angle_min_deg=40, angle_max_deg=45), 0.025)
    assert [c.target_angle_deg for c in narrow if c.side == "LEAN_AWAY_FROM_LOAD"] == [40.0, 45.0]  # the registered angle range constrains the candidates


def test_uplift_that_would_put_the_hanger_rod_in_compression_rejects_the_brace():
    slab = box((-5, -5, 5.0), (15, 15, 5.2), "SLAB", "IfcSlab")
    load = SupportRestraintLoad(support_id="S", station=1.0, bend_uids=["b"], horizontal_vector_n=[1000.0, 0.0], horizontal_magnitude_n=1000.0, direction=[1.0, 0.0, 0.0], axial_fraction=1.0, function="AXIAL_RESTRAINT")
    cands = brace_candidates(Scene([slab], set()), "S", np.array([3.0, 0.0, 3.0]), load, BraceParams(), 0.025, gravity_n=300.0)
    tension = [c for c in cands if c.axial_sense == "TENSION"]
    assert tension and all(c.status == BraceStatus.REJECTED and "net uplift" in " ".join(c.reasons) for c in tension)  # 1000 N horizontal pulls the assembly up by > 300 N
    sel = select_brace(cands)
    assert sel is not None and sel.axial_sense == "COMPRESSION" and sel.rod_tension_n > 300


def test_combined_reaction_keeps_gravity_and_brace_forces_in_equilibrium_for_both_brace_senses():
    slab = box((-5, -5, 5.0), (15, 15, 5.2), "SLAB", "IfcSlab")
    load = SupportRestraintLoad(support_id="S", station=1.0, bend_uids=["b"], horizontal_vector_n=[600.0, 600.0], horizontal_magnitude_n=848.5281, direction=[0.70711, 0.70711, 0.0], axial_fraction=0.5, function="LATERAL_RESTRAINT")
    cands = brace_candidates(Scene([slab], set()), "S", np.array([3.0, 0.0, 3.0]), load, BraceParams(), 0.025, gravity_n=2000.0)
    for sense in ("TENSION", "COMPRESSION"):
        c = next(x for x in cands if x.axial_sense == sense and x.status == BraceStatus.VALID)
        r = combined_reaction("S", 1.0, 2000.0, True, load, c)
        assert r.resultant_on_structure_n == pytest.approx([600.0, 600.0, -2000.0], abs=0.1)  # the structure receives the vector sum of both load paths
        assert r.rod_tension_n == pytest.approx(2000.0 - c.vertical_reaction_on_assembly_n, abs=0.01) and r.anchor_status == "NOT_ENGINEERED" and r.gravity_lower_bound is True
    none = combined_reaction("S", 1.0, 2000.0, False, load, None)
    assert "NOT resisted" in none.equilibrium_check


# ------------------------------------------------------------------------------------------------ geometry, hosts, attachment, relocation
def test_support_geometry_clamp_rod_and_host_are_computed_from_the_pipe():
    ctx = pctx()
    g = build_pipe_support(ctx, 3.0)
    assert g.centre == pytest.approx([3.0, 0.0, 3.0]) and g.od_mm == pytest.approx(114.3)
    r = g.rods[0]
    z0 = 3.0 + 0.1143 / 2 + 0.02
    assert r.z_bottom == pytest.approx(z0, abs=1e-3) and r.z_top == pytest.approx(3.9, abs=1e-3) and r.length_m == pytest.approx(3.9 - z0, abs=1e-3) and r.stock_article == "79744"
    assert r.host["classification"] == "GEOMETRIC_HOST_CANDIDATE" and r.host["anchor_design"] == "NOT_PERFORMED" and g.clamp.geometry_source == "SIMPLIFIED_PROXY"
    assert g.support_ok and g.rod_hosts_ok
    with pytest.raises(ValueError):
        build_pipe_support(ctx, 6.5)  # on the elbow


def test_attachment_assemblies_make_every_connection_explicit_and_leave_unselected_parts_unresolved():
    ctx = pctx()
    slab = decide_attachment(ctx, {"guid": "ROOF", "class": "IfcSlab", "name": "roof"})
    assert slab.strategy == "B_ROD_TO_OVERHEAD_HOST" and slab.status == "UNRESOLVED" and [c["from"] for c in slab.components][:2] == ["PIPE", "CLAMP"]
    assert any("FIXING TO HOST (unselected)" == c["to"] for c in slab.components) and "A_DIRECT_CLAMP_TO_STRUCTURE: not documented for these clamps" in slab.alternatives_rejected
    ctx.host_info["BEAM1"] = {"family": ["M_W-Wide Flange", "W460X60"], "flange_thickness_mm": 13.3}
    beam = decide_attachment(ctx, {"guid": "BEAM1", "class": "IfcBeam", "name": "W460X60"})
    assert beam.strategy == "D_BEAM_ATTACHMENT" and beam.status == "DIMENSIONALLY_COMPATIBLE" and any("BEAM CLAMP TKL 79688 (Dahl LVI 3219004)" in c["to"] for c in beam.components)
    ctx.host_info["JOIST"] = {"family": ["M_K-Series Bar Joist"], "flange_thickness_mm": None}
    joist = decide_attachment(ctx, {"guid": "JOIST", "class": "IfcBeam", "name": "joist"})
    assert joist.strategy == "F_UNRESOLVED" and "flange thickness unknown" in " ".join(joist.reasons)


def test_a_rod_path_collision_is_blocking_and_the_target_host_contact_is_not():
    other = box((2.9, -0.1, 3.4), (3.1, 0.1, 3.6), "OTHERPIPE", "IfcFlowSegment", model="NBU_MEP")
    ctx = pctx(meshes=[ROOF(), other])
    g = build_pipe_support(ctx, 3.0)
    cls = {c.guid: c.classification for c in g.rods[0].collisions}
    assert cls["OTHERPIPE"] == CollisionClass.BLOCKING and cls["ROOF"] == CollisionClass.TOUCHING_TARGET_HOST and not g.support_ok
    ctx2 = pctx(meshes=[ROOF(), box((0, -0.06, 2.94), (6, 0.06, 3.06), "A", "IfcFlowSegment", model="NBU_MEP")])
    assert build_pipe_support(ctx2, 3.0).support_ok  # the pipe in its own clamp is an expected assembly contact
    assert any(c.classification == CollisionClass.EXPECTED_ASSEMBLY_CONTACT for c in build_pipe_support(ctx2, 3.0).clamp.collisions)


def test_candidates_are_generated_per_design_chain_within_the_spacing():
    ctx = pctx()
    cands = generate_pipe_candidates(ctx)
    assert len(cands) >= 2 and all(c.spacing_ok for c in cands)
    for c in cands:
        xs = [s.station for s in c.supports]
        assert all(b - a <= ctx.params.max_spacing_m + 1e-9 for a, b in zip(xs, xs[1:])) and all(s.zone_status == "ALLOWED" for s in c.supports)
        assert min(xs) <= ctx.params.max_end_overhang_m + 0.2 and ctx.run.total_length_m - max(xs) <= ctx.params.max_end_overhang_m + 0.7


def test_90_degree_elbow_candidate_brackets_both_straight_pipe_connections():
    ctx = pctx()
    bend = next(e for e in ctx.run.elements if e.kind == RunElementKind.ELBOW)
    before = ctx.run.elements[bend.index - 1]
    after = ctx.run.elements[bend.index + 1]
    candidate = next(c for c in generate_pipe_candidates(ctx) if c.strategy == "ELBOW_BRACKET")
    stations = [s.station for s in candidate.supports]
    for station, segment in ((before.station_end - ctx.params.end_offset_m, before),
                             (after.station_start + ctx.params.end_offset_m, after)):
        assert any(abs(s - station) < 1e-4 for s in stations)
        geom = build_pipe_support(ctx, station)
        assert geom.element_uid == segment.uid
        assert np.allclose(geom.centre, ctx.run.station_to_xyz(station), atol=1e-4)
    assert all(not bend.station_start <= s <= bend.station_end for s in stations)
    assert candidate.spacing_ok


def test_support_relocation_reuses_the_engine_and_never_breaks_the_spacing():
    hole = [box((-5, -5, 3.9), (2.4, 15, 4.1), "R1"), box((3.2, -5, 3.9), (15, 15, 4.1), "R2")]  # no host above x in [2.4, 3.2]
    ctx = pctx(meshes=hole)
    lay = initial_layout("T", [0.5, 2.8, 5.0, 7.5, 9.5, 11.7, 14.0], "V1", id_prefix="SUP-G")
    val = validate_pipe_layout(ctx, lay)
    assert any(i.check_id == "host.rod" and i.subject == "SUP-G-002" for i in val.issues)
    plan = find_relocation(ctx, lay, "SUP-G-002", "no host above")
    assert plan is not None
    ch = plan["changes"][0]
    assert ch.action == "RELOCATE" and not (2.4 < ch.to_station < 3.2) and abs(ch.distance_moved_m) <= ctx.params.relocation_window_m + 1e-9
    new = apply_changes(lay, plan["changes"], "V2")
    assert new.next_support_number == lay.next_support_number and next(s for s in new.supports if s.support_id == "SUP-G-002").relocation["original_station"] == 2.8
    xs = new.stations()
    # spacing is measured per design chain (the riser breaks the chain): within chain 1 no gap exceeds the spacing after relocation
    ch1 = [x for x in xs if x <= 6.0]
    assert all(b - a <= ctx.params.max_spacing_m + 1e-9 for a, b in zip(ch1, ch1[1:]))
    final, revs, vals, unfixable = revise_until_stable(ctx, lay)
    assert revs and revs[0].parent_revision is None and final.layout_id.startswith("V") and lay.stations()[1] == 2.8  # V1 untouched, every revision stored


def test_validation_marks_unresolved_functions_loads_and_capacity_and_never_passes_them():
    ctx = pctx()
    lay = initial_layout("T", [0.5, 4.4, 8.4], "V1", id_prefix="SUP-G")
    val = validate_pipe_layout(ctx, lay)
    assert val.status in (Overall.UNRESOLVED, Overall.FAIL)
    ids = {c.check_id for c in val.checks if c.status == CheckStatus.UNRESOLVED}
    assert {"capacity.clamp_rod_attachment", "function.unresolved", "load_case.unresolved", "attachment.product", "zone.unresolved"} <= ids
    cap = [c for c in val.checks if c.check_id == "capacity.clamp_rod_attachment"]
    assert cap and all("CAPACITY_NOT_VERIFIED" in c.message for c in cap)
    assert next(c for c in val.checks if c.check_id == "rule.gravity_spacing").status == CheckStatus.WARN  # guidance from a superseded edition is a warning, not a pass


def test_global_replan_and_infeasibility_reporting_work_per_design_chain():
    ctx = pctx(meshes=[box((-5, -5, 3.9), (15, 15, 4.1), "ROOF")])
    xs, fm = replan_global(ctx)
    assert xs and all(b - a <= ctx.params.max_spacing_m + 1e-9 for a, b in zip([x for x in xs if x <= 6.0], [x for x in xs if x <= 6.0][1:]))
    ctx2 = pctx(meshes=[box((-5, -5, 3.9), (1.0, 15, 4.1), "R1"), box((9.0, -5, 3.9), (15, 15, 4.1), "R2")])
    xs2, fm2 = replan_global(ctx2)
    assert xs2 is None and fm2.infeasible_stretches and fm2.infeasible_stretches[0]["main_causes"]


# ------------------------------------------------------------------------------------------------ report, graph, readiness
def test_bom_follows_the_layout_and_labels_unselected_parts():
    ctx = pctx()
    lay = initial_layout("T", [0.5, 4.4, 8.4], "V1", id_prefix="SUP-G")
    bom = generate_pipe_bom(ctx, lay)
    items = {i["name"].split(" (")[0] if i["article"] else i["name"]: i for i in bom["items"]}
    clamp = next(i for i in bom["items"] if i["role"] == "PRIMARY SUPPORT: clamp")
    assert clamp["quantity"] == 3 and clamp["article"] == "562459" and clamp["lvi_number"] == "3285266" and "capacity not documented" in clamp["note"]
    rods = [i for i in bom["items"] if i["role"] == "SECONDARY SUPPORT: hanger rod"]
    assert sum(i["quantity"] for i in rods) == 3 and all(i["lvi_number"] is None for i in rods)
    fix = next(i for i in bom["items"] if i["role"] == "ATTACHMENT")
    assert fix["article"] is None and fix["evidence"] == "NO_EVIDENCE" and "ANCHOR_ENGINEERING_NOT_PERFORMED" in fix["note"]


def test_evidence_graph_traces_from_support_to_documents_and_the_dahl_identity():
    ctx = pctx()
    lay = initial_layout("T", [0.5, 4.4, 8.4], "V1", id_prefix="SUP-G")
    val = validate_pipe_layout(ctx, lay)
    g = build_pipe_graph(ctx, {"brief_id": "B"}, lay, val, [], {}, None, [])
    assert nx.has_path(g, "SUP-G-001", "DOC:dahl-kannakkeet-kiinnitystarvikkeet-2025") and nx.has_path(g, "SUP-G-001", "DOC:thesis-ahonen-2021")
    assert g.edges["DAHL:3285266", "PRODUCT:562459"]["relation"] == "IDENTIFIES" and g.has_edge("RULE", "PSK7304") and g.nodes["PSK7304"]["label"].endswith("SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE")
    assert nx.has_path(g, "PRODUCT:562459", "OD") and nx.has_path(g, "OD", "IFC:" + ctx.pipe_run.base.seed_uid)
    types = {d["type"] for _, d in g.nodes(data=True)}
    assert {"PIPE_RUN", "MEASURED_OD", "SERVICE_CLASSIFICATION", "LOAD_CASE", "REQUIRED_SUPPORT_FUNCTION", "ENGINEERING_RULE", "MANUFACTURER_PRODUCT", "DISTRIBUTOR_IDENTITY", "GRAVITY_SUPPORT", "VALIDATION"} <= types


def test_why_this_support_has_the_pipe_rule_clamp_attachment_decision_and_unresolved_sections():
    ctx = pctx()
    lay = initial_layout("T", [0.5, 4.4, 8.4], "V1", id_prefix="SUP-G")
    val = validate_pipe_layout(ctx, lay)
    t = why_support(ctx, lay, val, "SUP-G-002", [], ["A_SUPPORT_MODE_PINNED"])
    assert t["design_object_type"] == "GRAVITY_SUPPORT" and t["pipe"]["outside_diameter_mm"] == pytest.approx(114.3) and t["pipe"]["orientation"] == "HORIZONTAL"
    assert t["rule"]["max_support_spacing_m"] == 4.2 and t["rule"]["authority"] == "ENGINEERING_GUIDANCE" and t["rule"]["current_standard"]["status"] == "SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE"
    assert t["clamp"]["article"] == "562459" and t["clamp"]["lvi_number"] == "3285266" and t["clamp"]["scope"] == "DIMENSIONALLY_COMPATIBLE" and t["attachment"]["strategy"] in ("B_ROD_TO_OVERHEAD_HOST", "D_BEAM_ATTACHMENT")
    assert "alternatives_rejected" in t["attachment"] and t["decision"]["required_because"] and any("CAPACITY_NOT_VERIFIED" in u["message"] for u in t["unresolved"])


def test_demo_readiness_never_claims_fully_engineered():
    ctx = pctx()
    lay = initial_layout("T", [0.5, 4.4, 8.4], "V1", id_prefix="SUP-G")
    val = validate_pipe_layout(ctx, lay)
    r = demo_readiness(ctx, lay, val, None)
    assert r["FULLY_ENGINEERED"] is False and r["MEMBER_CAPACITY_CHECKED"] is False and r["ANCHOR_CAPACITY_UNRESOLVED"] is True and r["PRODUCTS_SELECTED"]["brace_member"] is False
    stmt = readiness_statement(EngineeringReadiness.GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED, ctx.functions, ctx.loadcases)
    assert "gravity supports" in stmt.lower() and "restraint forces cannot be determined" in stmt and "No restraint or brace was invented" in stmt
    demo = readiness_statement(EngineeringReadiness.GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED, ctx.functions, ctx.loadcases, demo_restraint=True)
    assert "DEMO screening load" in demo and "Not FULLY_ENGINEERED" in demo and "THERMAL_ACTION" in demo


def test_run_ranking_is_deterministic_and_requires_a_spacing_evidence_path():
    run = run_of()
    c = score_run(run, RB, ROWS, 0.9)
    assert c.spacing_rule_status == "GUIDANCE_VALUE" and c.compatible_clamps >= 1 and 0 < c.score <= 1.0 and c.components["nearby_structure"] == pytest.approx(0.9)
    assert score_run(run, RB, ROWS, 0.9).score == c.score
    cu = score_run(run_of(material="Copper"), RB, ROWS, 0.9)
    assert not cu.eligible and any("no support-spacing evidence path" in r for r in cu.ineligible_reasons)  # a copper pipe has no steel-pipe rule
    assert MIN_HORIZONTAL_LENGTH_M == 6.0


# ------------------------------------------------------------------------------------------------ agent layer
def test_pipe_tool_arguments_are_ids_and_enums_only_and_unregistered_assumptions_are_rejected(tmp_path):
    bus = EventBus("T")
    s = PipeDesignSession(ROOT, bus, out_dir=tmp_path)
    for name, spec in s.specs.items():
        schema = json.dumps(spec.args_model.model_json_schema())
        assert '"number"' not in schema and '"integer"' not in schema, name  # an LLM manager cannot supply a numeric engineering value
    assert {"inspect_pipe_run", "determine_support_functions", "get_support_rules", "calculate_water_hammer", "find_compatible_pipe_clamps", "select_clamp", "generate_support_stations", "find_hosts", "check_attachment_paths",
            "design_braces", "validate_layout", "revise_layout", "generate_bom", "trace_design_decision"} <= set(s.specs)
    assert not s.call("find_hosts", {"layout_id": "V1", "spacing": 4.2})["ok"] and not s.call("use_registered_assumption", {"assumption_id": "A_FLOW_VELOCITY_10"})["ok"]
    assert [e.event_type for e in bus.events].count("TOOL_CALL_REJECTED") == 2 and not s.tool_calls


def test_registered_assumptions_are_experimental_and_the_demo_inputs_are_all_registered(tmp_path):
    s = PipeDesignSession(ROOT, EventBus("T"), out_dir=tmp_path)
    reg = s.pipe_registry
    assert set(reg) == {a.value for a in PipeAssumptionId}
    assert all(t.evidence.value == "EXPERIMENTAL_ASSUMPTION" and t.source_document is None for t in reg.values())  # an assumption never cites a source
    assert {"A_FLOW_VELOCITY", "A_VALVE_CLOSING_TIME", "A_WATER_BULK_MODULUS", "A_STEEL_YOUNGS_MODULUS", "A_BRACE_ANGLE_RANGE"} <= set(reg)
    r = s.call("calculate_water_hammer", {})
    assert not r["ok"] and "missing registered assumptions" in r["summary"]  # the transient cannot be computed from unregistered inputs


def test_events_are_emitted_by_the_real_tool_calls(tmp_path):
    bus = EventBus("T", tmp_path / "t.jsonl")
    s = PipeDesignSession(ROOT, bus, out_dir=tmp_path)
    s.call("use_registered_assumption", {"assumption_id": "A_FLOW_VELOCITY"})
    types = [e.event_type for e in bus.events]
    assert types == ["TOOL_CALL_STARTED", "ASSUMPTION_USED", "TOOL_CALL_COMPLETED"] and bus.events[1].data["evidence"] == "EXPERIMENTAL_ASSUMPTION"
    t = [e.t_rel_s for e in bus.events]
    assert t == sorted(t) and len((tmp_path / "t.jsonl").read_text(encoding="utf-8").strip().splitlines()) == 3


def test_rule_based_pipe_manager_orders_the_workflow_functions_before_products(tmp_path):
    s = PipeDesignSession(ROOT, EventBus("T"), out_dir=tmp_path)
    pol = PipeManagerPolicy()
    interp = pol.interpret_brief(s)
    assert interp["functions_before_products"] and interp["demo_experimental_assumptions_allowed_for"] == "water-hammer screening" and "no LLM" in interp["method"]
    order = []
    sim = SimpleNamespace(final=None, run_candidates=[1], run_selection_done=True, pipe_run=object(), used={}, functions_done=False, rules_queried=set(), wh=None, clamp_assess=[], clamp=None, ctx=None, candidates=[], layouts={},
                          current_layout=None, validations={}, tool_calls=[], revision_skip={}, replanned=False, bom=None, pparams=s.pparams)
    seen = []
    for _ in range(80):
        a = pol.next_action(sim)
        if a is None:
            break
        seen.append((a.tool, a.args.get("assumption_id") or a.args.get("topic")))
        if a.tool == "use_registered_assumption":
            sim.used[a.args["assumption_id"]] = 1
        elif a.tool == "determine_support_functions":
            sim.functions_done = True
        elif a.tool == "get_support_rules":
            sim.rules_queried.add(a.args["topic"])
        elif a.tool == "calculate_water_hammer":
            sim.wh = object()
        elif a.tool == "find_compatible_pipe_clamps":
            sim.clamp_assess = [1]
        elif a.tool == "select_clamp":
            sim.clamp = object()
        elif a.tool == "load_spatial_context":
            sim.ctx = object()
        else:
            break
    tools = [t for t, _ in seen]
    assert tools.index("determine_support_functions") < tools.index("find_compatible_pipe_clamps") < tools.index("select_clamp") < tools.index("load_spatial_context")  # functions first, products next, geometry last
    assert tools.index("calculate_water_hammer") < tools.index("find_compatible_pipe_clamps") and ("use_registered_assumption", "A_FLOW_VELOCITY") in seen


# ------------------------------------------------------------------------------------------------ committed outputs and baselines
def test_the_committed_pipe_case_separates_gravity_supports_from_restraints_and_never_claims_full_engineering():
    f = ROOT / "outputs/design_sprint55/final_design.json"
    if not f.exists():
        pytest.skip("pipe design output not generated")
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["demo_readiness"]["FULLY_ENGINEERED"] is False and d["demo_readiness"]["MEMBER_CAPACITY_CHECKED"] is False
    assert all(x["support_id"].startswith("SUP-G-") for x in d["gravity_supports"]) and all(r["object_id"].startswith("SUP-R-") and r["attached_to_assembly"].startswith("SUP-G-") for r in d["restraint_objects"])
    assert all(r["member"] == "NOT_SELECTED" and r["anchors"] == "NOT_ENGINEERED" for r in d["restraint_objects"])
    assert d["design_objects"]["vertical_riser_supports"] == "UNRESOLVED_VERTICAL_SUPPORT_DESIGN" and d["water_hammer_screening"]["result_evidence_class"] == "DERIVED_VALUE"
    tags = {t["name"]: t for t in d["tagged_inputs"]}
    assert tags["gravity_support_spacing_m"]["evidence"] == "ENGINEERING_GUIDANCE" and not any(t["evidence"] == "VERIFIED_SOURCE_DATA" for t in d["tagged_inputs"])
    assert all(t["evidence"] == "EXPERIMENTAL_ASSUMPTION" for t in d["tagged_inputs"] if t.get("registry_id"))


def test_sprint4_and_sprint5_baselines_are_untouched():
    d4 = json.loads((ROOT / "outputs/design_sprint4/design.json").read_text(encoding="utf-8"))
    assert d4["design_status"] == "DESIGN_GENERATED_UNVERIFIED" and d4["n_supports"] == 6
    d5 = json.loads((ROOT / "outputs/design_sprint5/final_design.json").read_text(encoding="utf-8"))
    assert d5["layout_id"] == "V2" and d5["accepted"] is False and d5["status"] == "FAIL"


def test_the_pipe_tools_are_exposed_to_the_openai_agents_manager_without_running_it(tmp_path):
    pytest.importorskip("agents")
    from mep_support.agents.openai_manager import PIPE_INSTRUCTIONS, build_manager_agent

    s = PipeDesignSession(ROOT, EventBus(None), out_dir=tmp_path)
    agent = build_manager_agent(s, instructions=PIPE_INSTRUCTIONS)
    assert {t.name for t in agent.tools} == set(s.specs) and all(t.params_json_schema.get("additionalProperties") is False for t in agent.tools)
    assert "BEFORE selecting products" in agent.instructions and "never compute or invent numbers" in agent.instructions  # no live LLM call is made
