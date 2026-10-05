"""PipeDesignSession: the typed deterministic tools for the Sprint 5.5 pipe-support reference case.

Same architecture as the Sprint 5 duct session (typed tools, ids/enums only as arguments, event stream, deterministic manager first, optional LLM manager later):
the manager can choose WHICH tool runs next and WHICH registered assumption is used; every number comes from deterministic code.
"""

from __future__ import annotations

import json
import time
from enum import StrEnum
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import ConfigDict

from ..catalog.pipe_catalog import load_catalog_rows
from ..design.tagged import Tagged, assumption
from ..domain import ElementCategory, Domain
from ..pipes import bracing as bracing_mod
from ..pipes.design import (MAX_ROD_STOCK_M, PipeAdapter, PipeContext, PipeParams, build_pipe_support, build_pipe_zones, design_chains, generate_pipe_candidates, probe_pipe_station, validate_pipe_layout)
from ..pipes.functions import (EngineeringReadiness, FunctionStatus, LoadCaseKind, LoadCaseStatus, SupportFunction, classify_service, derive_braces, derive_required_functions, evaluate_load_cases, readiness_statement,
                                assembly_evidence_for, STEEL_DENSITY_KG_M3, WATER_DENSITY_KG_M3)
from ..pipes.model import PipeOrientation, PipeRegionKind, PipeRun, build_pipe_run, load_pipe_model
from ..pipes.products import ClampQuery, Compatibility, InsulationState, SELECTION_RULE, find_compatible_pipe_clamps, select_clamp
from ..pipes.props import read_props
from ..pipes.report import build_pipe_graph, demo_readiness, generate_pipe_bom, why_support
from ..pipes.restraint import BraceParams, bend_forces, screening_water_hammer
from ..pipes.rules import Contents, Orientation, RuleBase, SupportMode, contents_from_system_type, lookup_horizontal_spacing, RELATED_STANDARDS
from ..pipes.selection import RunCandidate, enumerate_runs, host_fraction_fn, rank_candidates
from ..research.cache import cached_extraction
from ..runs.context import load_scene, run_region
from ..runs.obstacles import load_obstacles
from ..runs.spatial import CollisionClass, Scene
from ..runs.support_design import (Change, CheckStatus, DesignRevision, Layout, LayoutSupport, Overall, best_effort_stations, initial_layout, replan_global, revision_step, validate_layout)
from ..runs.zones import PlanParams
from .events import EventBus
from .session import DesignSession, EvidenceTopic, LayoutArgs, NoArgs, ToolResult, ToolSpec, _Args, CandidateArgs, TraceArgs


class PipeAssumptionId(StrEnum):
    A_SUPPORT_MODE_PINNED = "A_SUPPORT_MODE_PINNED"
    A_STEEL_DENSITY = "A_STEEL_DENSITY"
    A_WATER_DENSITY = "A_WATER_DENSITY"
    A_END_OFFSET = "A_END_OFFSET"
    A_MAX_END_OVERHANG = "A_MAX_END_OVERHANG"
    A_ROD_THREAD_M10 = "A_ROD_THREAD_M10"
    A_CLAMP_PROXY = "A_CLAMP_PROXY"
    A_CLEARANCE_WARNING = "A_CLEARANCE_WARNING"
    A_RELOCATION_WINDOW = "A_RELOCATION_WINDOW"
    A_STRAIGHT_HORIZONTAL_ALLOWED = "A_STRAIGHT_HORIZONTAL_ALLOWED"
    A_ENV_DRY_INTERIOR = "A_ENV_DRY_INTERIOR"
    A_FLOW_VELOCITY = "A_FLOW_VELOCITY"
    A_VALVE_CLOSING_TIME = "A_VALVE_CLOSING_TIME"
    A_WATER_BULK_MODULUS = "A_WATER_BULK_MODULUS"
    A_STEEL_YOUNGS_MODULUS = "A_STEEL_YOUNGS_MODULUS"
    A_SCREENING_LENGTH = "A_SCREENING_LENGTH"
    A_TRANSIENT_BEND_MODEL = "A_TRANSIENT_BEND_MODEL"
    A_BRACE_ANGLE_RANGE = "A_BRACE_ANGLE_RANGE"
    A_BRACE_ATTACH_HEIGHT = "A_BRACE_ATTACH_HEIGHT"
    A_BRACE_ENVELOPE = "A_BRACE_ENVELOPE"
    A_RESTRAINT_ASSIGNMENT = "A_RESTRAINT_ASSIGNMENT"


class PipeRuleTopic(StrEnum):
    GRAVITY_SUPPORT_SPACING = "GRAVITY_SUPPORT_SPACING"
    BEND_FITTINGS = "BEND_FITTINGS"
    VERTICAL_PIPE = "VERTICAL_PIPE"
    THERMAL_MOVEMENT = "THERMAL_MOVEMENT"
    RESTRAINT_AND_FIXED_POINTS = "RESTRAINT_AND_FIXED_POINTS"
    STANDARDS_OVERVIEW = "STANDARDS_OVERVIEW"


class SelectRunArgs(_Args):
    which: Literal["TOP_RANKED"] = "TOP_RANKED"


class PipeAssumptionArgs(_Args):
    assumption_id: PipeAssumptionId


class PipeRuleArgs(_Args):
    topic: PipeRuleTopic


class FindClampsArgs(_Args):
    required_connection: Literal["M8", "M10", "M12"] = "M10"
    environment: Literal["DRY_INTERIOR", "UNKNOWN"] = "DRY_INTERIOR"


PIPE_SPECIALISTS = ("RUN_ANALYSIS", "EVIDENCE", "SUPPORT_PLANNING", "SPATIAL_VALIDATION", "ENGINEERING_REVIEW")


def load_pipe_brief(root: Path) -> dict:
    return json.loads((root / "data/briefs/pipe_support_brief_v1.json").read_text(encoding="utf-8"))


class PipeDesignSession(DesignSession):
    MEP = "Eng-MEP"

    def __init__(self, root: Path, bus: EventBus, params: PipeParams | None = None, ifc_dir: Path | None = None, out_dir: Path | None = None, cache_dir: Path | None = None):
        super().__init__(root, bus, ifc_dir=ifc_dir, out_dir=out_dir or root / "outputs/design_sprint55", cache_dir=cache_dir, hvac_name="Eng-HVAC", host_names=("Arch", "Eng-CON"), service_names=("Eng-MEP", "Eng-ELE"))
        self.brief = load_pipe_brief(root)
        self.pparams = params or PipeParams()
        self.rb = RuleBase.load(root)
        _, self.rows = load_catalog_rows(root)
        self.model_ex = None
        self.model_topo = None
        self.props: dict = {}
        self.run_candidates: list[RunCandidate] = []
        self.pipe_run: PipeRun | None = None
        self.selected_candidate: RunCandidate | None = None
        self.service = None
        self.loadcases = None
        self.functions = []
        self.brace_reqs = []
        self.brace_cands_doc = []
        self.lookup = None
        self.clamp_assess = []
        self.clamp = None
        self.clamp_alts = []
        self.rule_queries: list[dict] = []
        self.wh = None
        self.bends = []
        self.selection_trace: list[dict] = []
        self.pipe_registry: dict[str, Tagged] = {}
        self.run_selection_done = False
        self.eng_readiness = None
        self.functions_done = False
        self.rules_queried: set[str] = set()
        self.braces_designed: set[str] = set()
        self.readiness = None
        self.specs = self._pipe_specs()
        self._fns = {
            "list_pipe_run_candidates": self.p_list_candidates, "select_pipe_run": self.p_select_run, "inspect_pipe_run": self.p_inspect_run, "determine_support_functions": self.p_determine_functions,
            "get_support_rules": self.p_get_rules, "use_registered_assumption": self.p_use_assumption, "calculate_water_hammer": self.p_water_hammer, "find_compatible_pipe_clamps": self.p_find_clamps,
            "select_clamp": self.p_select_clamp, "load_spatial_context": self.p_load_context, "generate_support_stations": self.p_generate_stations, "start_layout": self.p_start_layout, "find_hosts": self.p_find_hosts,
            "check_attachment_paths": self.p_check_attachment, "check_support_geometry": self.p_check_clamps, "design_braces": self.p_design_braces, "validate_layout": self.p_validate, "revise_layout": self.p_revise,
            "replan_layout": self.p_replan, "generate_bom": self.p_bom, "trace_design_decision": self.p_trace, "finalize_design": self.p_finalize,
        }
        self._build_registry_pipe()

    # ---- specs ---------------------------------------------------------------------------------------
    def _pipe_specs(self) -> dict[str, ToolSpec]:
        S = ToolSpec
        rows = [
            ("list_pipe_run_candidates", "RUN_ANALYSIS", "Enumerate and deterministically rank the real pipe runs of the Eng-MEP model.", NoArgs),
            ("select_pipe_run", "RUN_ANALYSIS", "Select the top-ranked eligible pipe run.", SelectRunArgs),
            ("inspect_pipe_run", "RUN_ANALYSIS", "Reconstruct the selected run, measure its outside diameter and classify its orientation regions.", NoArgs),
            ("determine_support_functions", "ENGINEERING_REVIEW", "Classify the service, evaluate every load case (applicable / not applicable / unresolved) and derive the required support functions per region.", NoArgs),
            ("get_support_rules", "EVIDENCE", "Support-rule evidence for one topic (authority, edition, value or SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE).", PipeRuleArgs),
            ("use_registered_assumption", "EVIDENCE", "Use one registered EXPERIMENTAL_ASSUMPTION by id (the only way a value without evidence enters the design).", PipeAssumptionArgs),
            ("calculate_water_hammer", "ENGINEERING_REVIEW", "Deterministic DEMO water-hammer screening (Joukowsky / Michaud) and the bend restraint loads derived from it.", NoArgs),
            ("find_compatible_pipe_clamps", "EVIDENCE", "Query the structured Dahl/Fischer catalogue by the pipe's measured outside diameter and the required connection (deterministic range comparison).", FindClampsArgs),
            ("select_clamp", "EVIDENCE", "Select a dimensionally compatible clamp by the documented deterministic tie-break rule.", NoArgs),
            ("load_spatial_context", "SPATIAL_VALIDATION", "Load the geometry of all nearby models for deterministic checks and build the design context.", NoArgs),
            ("generate_support_stations", "SUPPORT_PLANNING", "Generate candidate gravity-support layouts per design chain with host feasibility.", NoArgs),
            ("start_layout", "SUPPORT_PLANNING", "Turn a candidate into a design layout.", CandidateArgs),
            ("find_hosts", "SPATIAL_VALIDATION", "Geometric host candidates of every support in a layout.", LayoutArgs),
            ("check_attachment_paths", "SPATIAL_VALIDATION", "Full swept-volume collision check of every hanger rod path.", LayoutArgs),
            ("check_support_geometry", "SPATIAL_VALIDATION", "Collision check of every clamp envelope.", LayoutArgs),
            ("design_braces", "SUPPORT_PLANNING", "Assign bend restraint loads to supports, generate directional brace candidates, select deterministically and record the combined support reactions.", LayoutArgs),
            ("validate_layout", "ENGINEERING_REVIEW", "Deterministic validation: PASS / PASS_WITH_WARNINGS / FAIL / UNRESOLVED.", LayoutArgs),
            ("revise_layout", "SUPPORT_PLANNING", "One deterministic revision step (relocate / insert) for a failing layout.", LayoutArgs),
            ("replan_layout", "SUPPORT_PLANNING", "Global replanning over every feasible station per design chain; reports infeasibility with causes.", LayoutArgs),
            ("generate_bom", "SUPPORT_PLANNING", "Bill of materials for a layout.", LayoutArgs),
            ("trace_design_decision", "ENGINEERING_REVIEW", "Why a support exists, from the deterministic design trace.", TraceArgs),
            ("finalize_design", "ENGINEERING_REVIEW", "Accept (only if no FAIL remains) or reject the layout and write all outputs.", LayoutArgs),
        ]
        return {n: S(name=n, specialist=sp, description=d, args_model=a) for n, sp, d, a in rows}

    # ---- assumption registry -------------------------------------------------------------------------
    def _build_registry_pipe(self) -> None:
        p, bp = self.pparams, BraceParams()
        R = self.pipe_registry
        A = assumption
        R["A_SUPPORT_MODE_PINNED"] = A("support_mode", "PINNED", None, "the PSK 7304 tables give a pinned ('Nivel') and a rigid ('Jäykkä') spacing; the real support mode is not known, the smaller pinned value is the conservative choice")
        R["A_STEEL_DENSITY"] = A("steel_density", STEEL_DENSITY_KG_M3, "kg/m3", "no project source states a material density")
        R["A_WATER_DENSITY"] = A("fluid_density", WATER_DENSITY_KG_M3, "kg/m3", "water at an unknown operating temperature; the PSK tables use 1000 kg/m3 for liquids")
        R["A_END_OFFSET"] = A("end_offset", p.end_offset_m, "m", "minimum distance of a clamp centre from a fitting face (clamp envelope clearance); no accessible source")
        R["A_MAX_END_OVERHANG"] = A("max_end_overhang", "0.5 x the spacing", "m", "largest pipe length beyond the first/last support of a design chain; half the spacing, no accessible source")
        R["A_ROD_THREAD_M10"] = A("rod_thread", p.rod_thread, None, "the documented fischer G rod is M10 and the clamps have M8/M10 interfaces; no load-based selection of M8/M10/M12 is possible (no capacities)")
        R["A_CLAMP_PROXY"] = A("clamp_proxy", {"width_m": p.clamp_width_m, "margin_m": p.clamp_margin_m}, "m", "the catalogue prints no clamp dimensions; the clamp is a SIMPLIFIED_PROXY ring around the pipe (width, margin beyond the pipe surface)")
        R["A_CLEARANCE_WARNING"] = A("clearance_warning", p.warn_clearance_m, "m", "clearance beyond the rod/clamp envelope below which a CLEARANCE_WARNING is raised; not a code value")
        R["A_RELOCATION_WINDOW"] = A("relocation_window", p.relocation_window_m, "m", f"how far a failing support may move (grid step {p.relocation_step_m:g} m)")
        R["A_STRAIGHT_HORIZONTAL_ALLOWED"] = A("straight_horizontal_segment_allowed", True, None, "gravity clamps may be placed on straight horizontal pipe segments; fitting bodies, risers and sloped pipe stay UNRESOLVED")
        R["A_ENV_DRY_INTERIOR"] = A("environment", "DRY_INTERIOR", None, "the pipe is inside the building; the fischer G rod is documented only for dry interior areas")
        R["A_FLOW_VELOCITY"] = A("flow_velocity", 1.5, "m/s", "DEMO normal flow velocity; the IFC carries no flow data for this system")
        R["A_VALVE_CLOSING_TIME"] = A("valve_closing_time", 0.5, "s", "DEMO effective valve closing time; no project data")
        R["A_WATER_BULK_MODULUS"] = A("water_bulk_modulus", 2.2e9, "Pa", "typical value for water; no project source")
        R["A_STEEL_YOUNGS_MODULUS"] = A("steel_youngs_modulus", 2.0e11, "Pa", "typical value for carbon steel; no project source")
        R["A_SCREENING_LENGTH"] = A("screening_length", "run length", "m", "the pipe length L in 2L/a is the reconstructed run length between its boundaries (no hydraulic model)")
        R["A_TRANSIENT_BEND_MODEL"] = A("transient_bend_model", "F = dp x A x (d_in - d_out) at every elbow simultaneously", None, "explicit mechanical screening model for the restraint load; not a pipe-stress analysis")
        R["A_BRACE_ANGLE_RANGE"] = A("brace_angle_range", {"min_deg": bp.angle_min_deg, "max_deg": bp.angle_max_deg, "step_deg": bp.angle_step_deg}, "deg", "DEMO_ASSUMPTION: candidate brace angles from the horizontal; no preferred angle is treated as engineering truth")
        R["A_BRACE_ATTACH_HEIGHT"] = A("brace_attach_height", bp.attach_height_m, "m", "the brace attaches to the support assembly on the rod this far above the clamp interface (DEMO)")
        R["A_BRACE_ENVELOPE"] = A("brace_envelope_radius", bp.envelope_radius_m, "m", "clash envelope of the brace line (NOT a member size; no member is documented)")
        R["A_RESTRAINT_ASSIGNMENT"] = A("restraint_assignment", "nearest gravity support in the same design chain", None, "which support assembly carries a bend's restraint load (DEMO)")

    def tagged_inputs_pipe(self) -> list[dict]:
        """Inputs of the design with their evidence class: source data, guidance, and the registered assumptions that were actually used."""
        from ..design.tagged import from_source

        out: list[Tagged] = []
        rod = self.bundle.fischer.components["79744"].properties
        for k, label in (("thread", "rod_thread"), ("stress_area", "rod_stress_area"), ("ultimate_tensile_strength_fub", "rod_fub")):
            out.append(from_source(label, rod[k].value, rod[k].unit, rod[k].source, note="fischer G M10 rod; strengths only, no recommended load"))
        if self.clamp is not None:
            r = self.clamp.row
            out.append(Tagged(name="clamp_od_range_mm", value=[r.od_min_mm, r.od_max_mm], unit="mm", evidence="UNVERIFIED_SOURCE_DATA", source_document=r.document_id, source_page=r.page, source_locator=f"{r.family} article {r.manufacturer_article}",
                              note=f"distributor catalogue row; Dahl LVI {r.lvi_number}"))
        if self.lookup is not None and self.lookup.rule is not None and self.lookup.status == "GUIDANCE_VALUE":
            ru = self.lookup.rule
            out.append(Tagged(name="gravity_support_spacing_m", value=ru.max_support_spacing_m, unit="m", evidence="ENGINEERING_GUIDANCE", source_document=ru.source_document, source_page=ru.source_page, source_locator=ru.source_locator,
                              note=f"{ru.source_edition}; the current PSK 7304 value is not available"))
        d = [t.model_dump(mode="json") for t in out]
        for k, t in sorted(self.used.items()):
            d.append(t.model_dump(mode="json") | {"registry_id": k})
        return d

    # ---- helpers ---------------------------------------------------------------------------------------
    def _ctx(self) -> PipeContext:
        if self.ctx is None:
            raise RuntimeError("spatial context not loaded: call load_spatial_context first")
        return self.ctx

    def push_scene(self, note: str, layout_id: str | None = None) -> None:
        from ..pipes.scene import pipe_scene

        self.emit("SCENE_UPDATE", "viewer", note, {"layout": layout_id or self.current_layout}, payload=pipe_scene(self, layout_id or self.current_layout, note))

    def _inner_diameter_mm(self) -> float | None:
        e = self.elements.get(self.pipe_run.base.seed_uid)
        c = e.source.dimensions.candidates.get("inner_diameter") if e else None
        return None if c is None else round(c.value * 1000, 3)

    # ---- tools: run selection ---------------------------------------------------------------------------
    def p_list_candidates(self, a: NoArgs) -> ToolResult:
        d = self.ifc_dir
        mep = d / f"NBU_MedicalClinic_{self.MEP}.ifc"
        cache = self.root / "outputs/.cache/pipe_ranking.json"
        self.emit("PIPE_RUN_CANDIDATES_RANKED", "RUN_ANALYSIS", "Loading the Eng-MEP model and enumerating pipe runs", {"phase": "start"})
        self.model_ex, self.model_topo = load_pipe_model(mep, self.cache_dir)
        key = f"{mep.stat().st_size}|{int(mep.stat().st_mtime)}|v3"
        pipes = [e for e in self.model_ex.elements if e.category == ElementCategory.SEGMENT and e.domain and e.domain.value == Domain.PIPE]
        self.props = read_props(mep, {e.source.guid for e in pipes})
        self.elements = {e.uid: e for e in self.model_ex.elements}
        if cache.exists() and json.loads(cache.read_text(encoding="utf-8")).get("key") == key:
            self.run_candidates = [RunCandidate.model_validate(c) for c in json.loads(cache.read_text(encoding="utf-8"))["candidates"]]
            note = "ranking loaded from the local cache (same IFC file and ranking code)"
        else:
            runs = enumerate_runs(self.model_ex.elements, self.model_topo, self.props)
            sel = [r for r in runs.values() if r.base.total_length_m >= 5.0]
            pts = np.array([p for r in sel for e in r.base.elements for p in e.path])
            rmin, rmax = pts.min(0) - np.array([2, 2, 1.5]), pts.max(0) + np.array([2, 2, 4])
            meshes = []
            for n in ("Arch", "Eng-CON"):
                p = d / f"NBU_MedicalClinic_{n}.ifc"
                meshes += load_obstacles(p, p.stem, rmin, rmax, cache_dir=self.obstacle_cache)
            fn = host_fraction_fn(Scene(meshes, set()))
            self.run_candidates = rank_candidates({r.run_id: r for r in sel}, self.rb, self.rows, fn)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"key": key, "candidates": [c.model_dump(mode="json") for c in self.run_candidates]}), encoding="utf-8")
            note = f"{len(runs)} distinct pipe runs reconstructed, {len(sel)} of at least 5 m ranked"
        el = [c for c in self.run_candidates if c.eligible]
        top = self.run_candidates[:5]
        self.emit("PIPE_RUN_CANDIDATES_RANKED", "RUN_ANALYSIS", f"Ranked {len(self.run_candidates)} pipe runs ({len(el)} eligible): {note}",
                  {"n": len(self.run_candidates), "eligible": len(el), "top": [{"run_id": c.run_id, "score": c.score, "system": c.system_type, "material": c.material, "od_mm": c.outside_diameter_mm, "length_m": c.total_length_m} for c in top]},
                  payload={"ranking": [c.model_dump(mode="json") for c in self.run_candidates]})
        return ToolResult(ok=True, summary=f"{len(self.run_candidates)} runs ranked, {len(el)} eligible", data={"top": [c.model_dump(mode="json") for c in top]})

    def p_select_run(self, a: SelectRunArgs) -> ToolResult:
        el = [c for c in self.run_candidates if c.eligible]
        if not el:
            return ToolResult(ok=False, summary="no eligible run")
        c = el[0]
        self.selected_candidate = c
        why = (f"highest eligible score {c.score:.3f}: " + ", ".join(f"{k} {v:.2f}" for k, v in c.components.items()))
        self.emit("PIPE_RUN_SELECTED", "RUN_ANALYSIS", f"Selected {c.run_id}: {c.system_type}, {c.material} OD {c.outside_diameter_mm} mm, {c.total_length_m:.1f} m, {c.fitting_kinds}; {why}", {"run_id": c.run_id, "score": c.score, "components": c.components},
                  payload=c.model_dump(mode="json"))
        self.run_selection_done = True
        return ToolResult(ok=True, summary=c.run_id, data=c.model_dump(mode="json"))

    def p_inspect_run(self, a: NoArgs) -> ToolResult:
        c = self.selected_candidate
        self.emit("RUN_RECONSTRUCTION_STARTED", "RUN_ANALYSIS", f"Reconstructing {c.run_id} from the inferred connectivity")
        run = build_pipe_run(self.model_ex.elements, self.model_topo, c.seed_uid, self.props)
        self.pipe_run = run
        self.run = run.base
        self.system_strings = {}
        kinds: dict[str, int] = {}
        for e in run.base.fittings:
            kinds[e.kind.value] = kinds.get(e.kind.value, 0) + 1
        lens = run.lengths_by_orientation()
        self.emit("RUN_RECONSTRUCTION_COMPLETED", "RUN_ANALYSIS", f"Reconstructed {run.total_length_m:.1f} m pipe run: {len(run.base.segments)} segments, {len(run.base.fittings)} fittings ({kinds}); connectivity: inferred geometrically (no IFC ports in Eng-MEP)",
                  {"run_id": run.run_id, "length_m": run.total_length_m, "kinds": kinds}, payload=run.model_dump(mode="json"))
        self.emit("PIPE_DIAMETER_DETERMINED", "RUN_ANALYSIS", f"Pipe outside diameter: {run.outside_diameter_mm} mm ({run.outside_diameter_source[:70] if run.outside_diameter_source else 'unknown'}); material {run.material}; insulation {run.insulation_state}",
                  {"od_mm": run.outside_diameter_mm, "material": run.material, "insulation": run.insulation_state, "inner_diameter_mm": self._inner_diameter_mm()})
        self.emit("PIPE_ORIENTATION_CLASSIFIED", "RUN_ANALYSIS", f"Orientation by measured axis: horizontal {lens['HORIZONTAL']:.1f} m, vertical {lens['VERTICAL']:.1f} m, sloped {lens['SLOPED']:.1f} m, unknown {lens['UNKNOWN']:.1f} m; {len(run.regions)} design regions",
                  {"lengths": lens, "regions": [{"id": r.region_id, "kind": r.kind.value, "from": round(r.station_start, 2), "to": round(r.station_end, 2)} for r in run.regions]})
        self.push_scene("pipe run reconstructed")
        return ToolResult(ok=True, summary=f"{run.total_length_m:.1f} m, {len(run.regions)} regions", data={"run_id": run.run_id, "lengths": lens, "regions": [r.model_dump(mode="json") for r in run.regions]})

    # ---- tools: functions and rules ---------------------------------------------------------------------
    def p_determine_functions(self, a: NoArgs) -> ToolResult:
        run = self.pipe_run
        svc = classify_service(run.system_type, run.system_name)
        self.service = svc
        self.emit("SERVICE_CLASSIFIED", "ENGINEERING_REVIEW", f"Service: {svc.medium.value} ({svc.pressure_regime.value.lower()}, {svc.thermal_regime.value.lower()}); confidence {svc.confidence}; {svc.basis}", svc.model_dump(mode="json"))
        steel = self.pipe_registry["A_STEEL_DENSITY"].value if "A_STEEL_DENSITY" in self.used else STEEL_DENSITY_KG_M3
        water = self.pipe_registry["A_WATER_DENSITY"].value if "A_WATER_DENSITY" in self.used else WATER_DENSITY_KG_M3
        lc = evaluate_load_cases(run, svc, run.outside_diameter_mm, self._inner_diameter_mm(), steel, water, water_hammer=self.wh)
        self.loadcases = lc
        self.emit("LOAD_CASES_EVALUATED", "ENGINEERING_REVIEW", f"Load cases: {sum(1 for c in lc.cases if c.status == LoadCaseStatus.APPLICABLE)} applicable, {sum(1 for c in lc.cases if c.status == LoadCaseStatus.NOT_APPLICABLE)} not applicable, {len(lc.unresolved())} unresolved",
                  {"cases": {c.kind.value: c.status.value for c in lc.cases}}, payload=lc.model_dump(mode="json"))
        for c in lc.unresolved():
            self.emit("LOAD_CASE_UNRESOLVED", "ENGINEERING_REVIEW", f"UNRESOLVED_LOAD_CASE {c.kind.value}: {c.basis[:120]}", {"kind": c.kind.value, "missing": c.missing_inputs})
        self.functions = derive_required_functions(run, lc)
        self.brace_reqs, self.brace_cands_doc = derive_braces(self.functions)
        by_fn: dict[str, int] = {}
        for f in self.functions:
            by_fn[f"{f.function.value}:{f.status.value}"] = by_fn.get(f"{f.function.value}:{f.status.value}", 0) + 1
        self.emit("SUPPORT_FUNCTIONS_DERIVED", "ENGINEERING_REVIEW", f"Required support functions derived for {len(run.regions)} regions: " + ", ".join(f"{k} x{v}" for k, v in sorted(by_fn.items())), {"functions": by_fn},
                  payload=[f.model_dump(mode="json") for f in self.functions])
        if any(f.region_kind == "VERTICAL_RISER" for f in self.functions):
            self.emit("VERTICAL_SUPPORT_UNRESOLVED", "ENGINEERING_REVIEW", "UNRESOLVED_VERTICAL_SUPPORT_DESIGN: how a vertical riser's weight is transferred (fixed point / spring hanger) and guided is not determined by the evidence; the horizontal spacing logic is NOT applied to it", {})
        if any(f.status == FunctionStatus.REVIEW_REQUIRED for f in self.functions):
            self.emit("THERMAL_MOVEMENT_REVIEW_REQUIRED", "ENGINEERING_REVIEW", "THERMAL_MOVEMENT_REVIEW_REQUIRED: steel pipe in a hydronic system with unknown temperatures; fixed points, guides and sliding supports need engineering consideration", {})
        self.functions_done = True
        lb, open_ = lc.gravity_line_load()
        return ToolResult(ok=True, summary=f"{len(lc.unresolved())} unresolved load cases", data={"gravity_line_load_n_per_m": lb, "gravity_unresolved": open_, "functions": by_fn})

    def p_get_rules(self, a: PipeRuleArgs) -> ToolResult:
        run = self.pipe_run
        t = a.topic
        self.rules_queried.add(t.value)
        self.emit("SUPPORT_RULE_QUERY", "EVIDENCE", f"Querying support-rule evidence: {t.value}")
        if t == PipeRuleTopic.GRAVITY_SUPPORT_SPACING:
            contents, why = contents_from_system_type(run.system_type)
            mode = SupportMode.PINNED if "A_SUPPORT_MODE_PINNED" in self.used else SupportMode.UNSPECIFIED
            ins = "UNINSULATED" if run.insulation_state == "UNINSULATED" else "UNKNOWN"
            lk = lookup_horizontal_spacing(self.rb, run.material, run.outside_diameter_mm, contents, ins if ins != "UNKNOWN" else "UNINSULATED", mode)
            if run.insulation_state != "UNINSULATED" and lk.status != "UNRESOLVED":
                lk = lk.model_copy(update={"status": "UNRESOLVED", "reasons": lk.reasons + ["pipe insulation unknown: a correction factor may apply"]})
            self.lookup = lk
            if lk.current_standard is not None:
                self.emit("SUPPORT_RULE_UNRESOLVED", "EVIDENCE", f"CURRENT standard PSK 7304 ({lk.current_standard.source_edition}): {lk.current_standard.spacing_status.value} - the numerical table is not available; no value inferred", {"rule": lk.current_standard.rule_id})
            if lk.status == "GUIDANCE_VALUE":
                self.emit("SUPPORT_RULE_FOUND", "EVIDENCE", f"Spacing {lk.max_support_spacing_m} m ({run.material} OD {run.outside_diameter_mm} mm = DN{lk.rule.dn}, {contents.value.lower()}, {mode.value.lower()} support): ENGINEERING_GUIDANCE from {lk.rule.source_edition}",
                          {"spacing_m": lk.max_support_spacing_m, "rule": lk.rule.rule_id, "authority": "ENGINEERING_GUIDANCE"})
            else:
                self.emit("SUPPORT_RULE_UNRESOLVED", "EVIDENCE", "Gravity support spacing unresolved: " + "; ".join(lk.reasons), {})
            self.rule_queries.append({"topic": t.value, "status": lk.status, "reasons": lk.reasons})
            return ToolResult(ok=True, summary=f"{lk.status} {lk.max_support_spacing_m}", data=lk.model_dump(mode="json"))
        msgs = {
            PipeRuleTopic.BEND_FITTINGS: ("FITTING_SUPPORT_RULE_NOT_DOCUMENTED: PSK 7304 gives L/U/Z bend correction factors, the numbers are not available (the thesis describes them without reproducing them)", False),
            PipeRuleTopic.VERTICAL_PIPE: ("vertical pipe: PSK 7304 (via the thesis) suggests 1.6-1.7 x the horizontal spacing, but vertical weight can only be carried by fixed points / spring hangers - UNRESOLVED_VERTICAL_SUPPORT_DESIGN; the factor is informational and NOT applied", False),
            PipeRuleTopic.THERMAL_MOVEMENT: ("thermal movement dL = alpha x L x dT needs the operating temperature (unknown); fixed point / guide / sliding rules are in PSK 7306 (content not available) - THERMAL_MOVEMENT_REVIEW_REQUIRED", False),
            PipeRuleTopic.RESTRAINT_AND_FIXED_POINTS: ("no documented restraint spacing or brace rule: LATERAL_RESTRAINT_SPACING and FIXED_POINT_LOCATION are NOT_DOCUMENTED; restraint is placed only where a derived (screening) load requires it", False),
            PipeRuleTopic.STANDARDS_OVERVIEW: ("current PSK 73 series identified: " + ", ".join(f"{s.number} ({s.edition.split(' ')[0]} {s.edition.split(' ')[1] if len(s.edition.split(' ')) > 1 else ''})" for s in RELATED_STANDARDS[:6]) + "; only PSK 7304 is a spacing standard; none of the numerical content is available", True),
        }
        m, found = msgs[t]
        self.emit("SUPPORT_RULE_FOUND" if found else "SUPPORT_RULE_UNRESOLVED", "EVIDENCE", m, {"topic": t.value})
        self.rule_queries.append({"topic": t.value, "status": "FOUND" if found else "UNRESOLVED", "reasons": [m]})
        return ToolResult(ok=True, summary=m[:80], data={"message": m})

    def p_use_assumption(self, a: PipeAssumptionArgs) -> ToolResult:
        t = self.pipe_registry.get(a.assumption_id.value)
        self.used[a.assumption_id.value] = t
        self.emit("ASSUMPTION_USED", "EVIDENCE", f"Using registered EXPERIMENTAL_ASSUMPTION {a.assumption_id.value}: {t.name} = {t.value}{(' ' + t.unit) if t.unit else ''}", {"assumption": a.assumption_id.value, "evidence": t.evidence.value})
        return ToolResult(ok=True, summary=f"{t.name} = {t.value}", data=t.model_dump(mode="json"))

    def p_water_hammer(self, a: NoArgs) -> ToolResult:
        need = ("A_FLOW_VELOCITY", "A_VALVE_CLOSING_TIME", "A_WATER_BULK_MODULUS", "A_STEEL_YOUNGS_MODULUS", "A_WATER_DENSITY")
        missing = [n for n in need if n not in self.used]
        if missing:
            self.emit("UNRESOLVED_DECISION", "ENGINEERING_REVIEW", f"water hammer cannot be calculated: unregistered inputs {missing}", {})
            return ToolResult(ok=False, summary=f"missing registered assumptions {missing}")
        run = self.pipe_run
        idm = self._inner_diameter_mm() / 1000
        wall = (run.outside_diameter_mm / 1000 - idm) / 2
        U = lambda k: self.pipe_registry[k].value
        wh = screening_water_hammer(run.total_length_m, U("A_FLOW_VELOCITY"), U("A_VALVE_CLOSING_TIME"), U("A_WATER_DENSITY"), U("A_WATER_BULK_MODULUS"), U("A_STEEL_YOUNGS_MODULUS"), idm, wall,
                                    {k: self.pipe_registry[a_].note for k, a_ in (("flow_velocity", "A_FLOW_VELOCITY"), ("valve_closing_time", "A_VALVE_CLOSING_TIME"), ("fluid_density", "A_WATER_DENSITY"), ("water_bulk_modulus", "A_WATER_BULK_MODULUS"),
                                                                                  ("steel_youngs_modulus", "A_STEEL_YOUNGS_MODULUS"))})
        self.wh = wh
        self.emit("WATER_HAMMER_CALCULATED", "ENGINEERING_REVIEW", f"Water hammer ({wh.model}, {wh.regime.lower()}): a = {wh.wave_speed_m_s:.0f} m/s, 2L/a = {wh.critical_time_s:.3f} s vs closure {wh.closure_time_s:g} s, dp = {wh.delta_p_pa / 1000:.1f} kPa (DERIVED_VALUE; inputs are EXPERIMENTAL_ASSUMPTIONs; DEMO screening)",
                  {"model": wh.model, "delta_p_pa": wh.delta_p_pa}, payload=wh.model_dump(mode="json"))
        self.bends = bend_forces(run, wh.delta_p_pa, idm)
        top = sorted(self.bends, key=lambda b: -float(np.hypot(*b.horizontal_n[:2])))[:3]
        self.emit("RESTRAINT_LOAD_DERIVED", "ENGINEERING_REVIEW", f"Bend restraint screening loads derived at {len(self.bends)} elbows (F = dp x A x (d_in - d_out)); largest horizontal {float(np.hypot(*top[0].horizontal_n[:2])):.0f} N" if top else "no elbows in the run",
                  {"bends": len(self.bends)}, payload=[b.model_dump(mode="json") for b in self.bends])
        if self.ctx is not None:
            self.ctx.wh, self.ctx.bends = wh, self.bends
            self.ctx.cache = {k: v for k, v in self.ctx.cache.items() if not (isinstance(k, tuple) and k and k[0] == "braces")}
        self.p_determine_functions(NoArgs())  # re-derive: the transient is now an applicable derived load case
        req = [f for f in self.functions if f.status == FunctionStatus.REQUIRED and f.function in (SupportFunction.LATERAL_RESTRAINT, SupportFunction.AXIAL_RESTRAINT, SupportFunction.DYNAMIC_RESTRAINT)]
        if req:
            self.emit("BRACE_REQUIRED", "ENGINEERING_REVIEW", f"{len(req)} restraint function(s) are now REQUIRED by the derived screening transient; the unresolved load cases (thrust, thermal, other actions) stay listed", {"functions": [f.function_id for f in req]})
        return ToolResult(ok=True, summary=f"dp {wh.delta_p_pa / 1000:.1f} kPa", data=wh.model_dump(mode="json"))

    # ---- tools: products ----------------------------------------------------------------------------------
    def p_find_clamps(self, a: FindClampsArgs) -> ToolResult:
        run = self.pipe_run
        if "A_ROD_THREAD_M10" in self.used and a.required_connection != self.pparams.rod_thread:
            return ToolResult(ok=False, summary=f"required connection must equal the registered rod thread {self.pparams.rod_thread}")
        q = ClampQuery(outside_diameter_mm=run.outside_diameter_mm, pipe_material=run.material, insulation_state=InsulationState(run.insulation_state), orientation=PipeOrientation.HORIZONTAL, system=run.system_type,
                       environment=a.environment, required_connection=a.required_connection)
        self.emit("CLAMP_CATALOG_QUERY", "EVIDENCE", f"Catalogue query (Dahl/Fischer 2025): pipe outside diameter {q.outside_diameter_mm} mm, {q.pipe_material}, {q.insulation_state.value.lower()}, horizontal, connection {q.required_connection}, {q.environment}", q.model_dump(mode="json"))
        res = find_compatible_pipe_clamps(self.rows, q)
        self.clamp_assess = res
        counts: dict[str, int] = {}
        for r in res:
            counts[r.result.value] = counts.get(r.result.value, 0) + 1
        for r in sorted([r for r in res if r.dimensionally_compatible], key=lambda r: (r.row.family or "", r.row.manufacturer_article)):
            self.emit("CLAMP_CANDIDATE_FOUND", "EVIDENCE", f"{r.result.value}: {r.row.family} {r.row.od_min_mm:g}-{r.row.od_max_mm:g} mm {'/'.join(r.row.thread_interface)} (article {r.row.manufacturer_article}, Dahl LVI {r.row.lvi_number}) - {r.scope}",
                      {"article": r.row.manufacturer_article, "result": r.result.value})
        inc = [r for r in res if r.result == Compatibility.INCOMPATIBLE and r.row.od_min_mm is not None and (r.row.od_min_mm - 6 <= run.outside_diameter_mm <= r.row.od_max_mm + 6)]
        self.selection_trace = [
            {"step": 1, "what": "required support functions determined", "result": [f"{f.function.value} ({f.status.value})" for f in self.functions if f.region_kind == "HORIZONTAL_RUN"][:7]},
            {"step": 2, "what": "assemblies documented for VERTICAL_LOAD_SUPPORT on horizontal pipe", "result": assembly_evidence_for(SupportFunction.VERTICAL_LOAD_SUPPORT, PipeOrientation.HORIZONTAL)},
            {"step": 3, "what": "diameter filter (documented range, exact comparison)", "result": f"{sum(1 for r in res if r.dimensionally_compatible)} of {len(res)} pipe-clamp rows are dimensionally compatible"},
            {"step": 4, "what": "orientation filter", "result": "horizontal rod suspension: documented by the thread interface; vertical use is NOT documented for any clamp"},
            {"step": 5, "what": "material / environment filter", "result": f"{run.material}, {a.environment}: no documented restriction in the catalogue rows used"},
            {"step": 6, "what": "attachment compatibility", "result": f"clamp thread must include {a.required_connection} (rod thread)"},
            {"step": 7, "what": "geometry validation", "result": "performed per station (host, rod path, clamp envelope)"},
            {"step": 8, "what": "documented capacities", "result": "none documented for clamps, rods or fixings: CAPACITY_NOT_VERIFIED"},
        ]
        near = [f"{r.row.family} {r.row.od_min_mm:g}-{r.row.od_max_mm:g} mm: {r.reasons[0]}" for r in inc[:4]]
        return ToolResult(ok=True, summary=f"{counts}", data={"counts": counts, "near_misses": near, "selection_trace": self.selection_trace})

    def p_select_clamp(self, a: NoArgs) -> ToolResult:
        run = self.pipe_run
        best, alts = select_clamp(self.clamp_assess, run.outside_diameter_mm)
        if best is None:
            self.emit("UNRESOLVED_DECISION", "EVIDENCE", "no dimensionally compatible clamp in the catalogue for this pipe", {})
            return ToolResult(ok=False, summary="no clamp")
        self.clamp, self.clamp_alts = best, alts
        r = best.row
        self.emit("CLAMP_SELECTED", "EVIDENCE", f"Selected fischer {r.family} {r.od_min_mm:g}-{r.od_max_mm:g} mm {'/'.join(r.thread_interface)}: manufacturer article {r.manufacturer_article}, Dahl LVI {r.lvi_number}. Reason: {best.reasons[0]}. {best.scope} only; support function, attachment and capacity not verified. "
                  f"{len(alts)} other usable clamp(s); tie-break: {SELECTION_RULE}", {"article": r.manufacturer_article, "lvi": r.lvi_number, "family": r.family}, payload={"selected": best.model_dump(mode="json"), "alternatives": [x.model_dump(mode="json") for x in alts]})
        return ToolResult(ok=True, summary=f"{r.family} {r.manufacturer_article} LVI {r.lvi_number}", data=best.model_dump(mode="json"))

    # ---- tools: spatial context and layouts -------------------------------------------------------------------
    def p_load_context(self, a: NoArgs) -> ToolResult:
        run = self.pipe_run
        em = self._em("SPATIAL_VALIDATION")
        models = {n: f"NBU_MedicalClinic_{n}" for n in ("Eng-MEP", "Eng-HVAC", "Eng-ELE", "Arch", "Eng-CON")}
        for n in ("Eng-HVAC", "Eng-ELE"):
            if n not in self.extractions:
                path = self.ifc_dir / f"NBU_MedicalClinic_{n}.ifc"
                self.extractions[n] = cached_extraction(path, self.cache_dir, path.stem)
        self.extractions["Eng-MEP"] = self.model_ex
        scene = load_scene(run.base, self.ifc_dir, self.cache_dir, self.obstacle_cache, models, self.extractions, emit=em)
        # host beam profile properties (flange thickness etc.) from the structural model
        host_info = {}
        import ifcopenshell
        import ifcopenshell.util.element as ue

        con = ifcopenshell.open(str(self.ifc_dir / "NBU_MedicalClinic_Eng-CON.ifc"))
        for m in scene.meshes:
            if m.ifc_class == "IfcBeam" and "CON" in m.model_id.upper() and m.guid not in host_info:
                ps = ue.get_psets(con.by_guid(m.guid))
                td = ps.get("PSet_Revit_Type_Dimensions", {})
                tf = td.get("tf")
                host_info[m.guid] = {"family": (m.name or "").split(":")[0:2], "flange_thickness_mm": round(tf * 1000, 3) if isinstance(tf, (int, float)) else None, "flange_width_mm": round(td["bf"] * 1000, 3) if "bf" in td else None,
                                     "source": "PSet_Revit_Type_Dimensions.tf (type property; metres)" if tf is not None else "no flange properties (not an I-section)"}
        p = self.pparams
        lk = self.lookup
        if lk is not None and lk.max_support_spacing_m:
            p.max_spacing_m = float(lk.max_support_spacing_m)
            p.max_end_overhang_m = round(0.5 * p.max_spacing_m, 3)
        zones = build_pipe_zones(run, bool(lk and lk.status != "UNRESOLVED"))
        lb, open_ = (self.loadcases.gravity_line_load() if self.loadcases else (None, []))
        ctx = PipeContext(run=run.base, zones=zones, scene=scene, bundle=self.bundle, params=p, dims={}, line_load_n_per_m=lb or 0.0, nut_n=0.0, pipe_run=run, lookup=lk, clamp=self.clamp, clamp_alternatives=self.clamp_alts,
                          functions=self.functions, loadcases=self.loadcases, service=self.service, catalogue_rows=self.rows, host_info=host_info, gravity_line_load_n_per_m=lb, gravity_open_cases=open_, wh=self.wh, bends=self.bends,
                          brace_params=self._brace_params())
        ctx.adapter = PipeAdapter(ctx)
        self.ctx = ctx
        self.emit("OBSTACLE_GEOMETRY_LOADED", "SPATIAL_VALIDATION", f"Spatial context ready: {len(scene.meshes)} elements near the run; {len(host_info)} host beams with profile data", {"meshes": len(scene.meshes)})
        return ToolResult(ok=True, summary=f"{len(scene.meshes)} elements", data={"meshes": len(scene.meshes), "zones": [z.model_dump(mode="json") for z in zones]})

    def _brace_params(self) -> BraceParams:
        v = self.pipe_registry["A_BRACE_ANGLE_RANGE"].value
        return BraceParams(angle_min_deg=v["min_deg"], angle_max_deg=v["max_deg"], angle_step_deg=v["step_deg"], attach_height_m=self.pipe_registry["A_BRACE_ATTACH_HEIGHT"].value,
                           envelope_radius_m=self.pipe_registry["A_BRACE_ENVELOPE"].value)

    def p_generate_stations(self, a: NoArgs) -> ToolResult:
        ctx = self._ctx()
        ctx.wh, ctx.bends = self.wh, self.bends
        self.candidates = generate_pipe_candidates(ctx)
        for c in self.candidates:
            self.emit("SUPPORT_STATIONS_GENERATED", "SUPPORT_PLANNING", f"Candidate {c.candidate_id} ({c.strategy}): {len(c.supports)} gravity supports, max gap {c.max_gap_m} m, {c.n_host_infeasible} without a feasible host/attachment path",
                      {"candidate": c.candidate_id, "stations": [s.station for s in c.supports], "host_infeasible": c.n_host_infeasible}, payload=c.model_dump(mode="json"))
            for s in c.supports:
                if s.host_feasible is False:
                    self.emit("HOST_NOT_FOUND", "SPATIAL_VALIDATION", f"{c.candidate_id} @ {s.station:.2f} m: {s.host_note[:100]}", {"candidate": c.candidate_id, "station": s.station})
        self.scene_extra["candidates"] = [{"candidate_id": c.candidate_id, "stations": [s.station for s in c.supports], "feasible": [s.host_feasible for s in c.supports]} for c in self.candidates]
        self.push_scene("candidate gravity-support layouts generated")
        return ToolResult(ok=True, summary=f"{len(self.candidates)} candidates", data={"candidates": [{"candidate_id": c.candidate_id, "strategy": c.strategy, "n_supports": len(c.supports), "max_gap_m": c.max_gap_m, "host_infeasible": c.n_host_infeasible} for c in self.candidates]})

    def p_start_layout(self, a: CandidateArgs) -> ToolResult:
        c = next((x for x in self.candidates if x.candidate_id == a.candidate_id), None)
        if c is None:
            return ToolResult(ok=False, summary="unknown candidate")
        lid = f"V{len(self.layouts) + 1}"
        lay = initial_layout(c.candidate_id, [s.station for s in c.supports], lid, id_prefix="SUP-G")
        self.layouts[lid] = lay
        self.current_layout = lid
        self.emit("LAYOUT_CREATED", "SUPPORT_PLANNING", f"Layout {lid} created from candidate {c.candidate_id} ({len(lay.supports)} gravity supports)", {"layout": lid})
        self.push_scene(f"layout {lid} created", lid)
        return ToolResult(ok=True, summary=f"{lid}: {len(lay.supports)} supports", data={"layout_id": lid, "stations": lay.stations()})

    def _sg(self, lid: str):
        ctx = self._ctx()
        lay = self._layout(lid)
        return ctx, lay, [(s, build_pipe_support(ctx, s.station)) for s in lay.ordered()]

    def p_find_hosts(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._sg(a.layout_id)
        n_ok = 0
        for s, g in sg:
            r = g.rods[0]
            if r.host:
                n_ok += 1
                self.emit("HOST_FOUND", "SPATIAL_VALIDATION", f"{s.support_id}: {r.host['class']} {r.host['name'] or ''} {r.length_m:.2f} m above the clamp (GEOMETRIC_HOST_CANDIDATE); attachment {g.attachment.strategy}", {"support": s.support_id})
            else:
                self.emit("HOST_NOT_FOUND", "SPATIAL_VALIDATION", f"{s.support_id} at {s.station:.2f} m: no structural host above the clamp", {"support": s.support_id})
        return ToolResult(ok=True, summary=f"{n_ok}/{len(sg)} supports have a host candidate", data={"with_host": n_ok})

    def p_check_attachment(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._sg(a.layout_id)
        nb = 0
        for s, g in sg:
            blk = [c for c in g.rods[0].collisions if c.classification == CollisionClass.BLOCKING]
            if blk:
                nb += 1
                self.emit("ATTACHMENT_COLLISION", "SPATIAL_VALIDATION", f"{s.support_id} rod path conflicts with {blk[0].category} {blk[0].ifc_class} {blk[0].name or ''}"[:140], {"support": s.support_id, "guid": blk[0].guid})
            elif g.rods[0].host:
                self.emit("ATTACHMENT_PATH_CLEAR", "SPATIAL_VALIDATION", f"{s.support_id} rod path clear over {g.rods[0].length_m:.2f} m", {"support": s.support_id})
        return ToolResult(ok=True, summary=f"{nb} blocked attachment path(s)", data={"blocked": nb})

    def p_check_clamps(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._sg(a.layout_id)
        nb = sum(1 for s, g in sg if any(c.classification == CollisionClass.BLOCKING for c in g.clamp.collisions))
        return ToolResult(ok=True, summary=f"{nb} blocked clamp envelope(s)", data={"blocked": nb})

    def p_design_braces(self, a: LayoutArgs) -> ToolResult:
        ctx = self._ctx()
        lay = self._layout(a.layout_id)
        if self.wh is None:
            return ToolResult(ok=False, summary="no derived transient load: run calculate_water_hammer first")
        ctx.wh, ctx.bends, ctx.brace_params = self.wh, self.bends, self._brace_params()
        plan = bracing_mod.plan_braces(ctx, lay)
        self.braces_designed.add(lay.layout_id)
        for sp in plan.supports:
            self.emit("BRACE_CANDIDATES_GENERATED", "SUPPORT_PLANNING", f"{sp.support_id}: horizontal screening load {sp.load.horizontal_magnitude_n:.0f} N ({sp.load.function.lower()}, from {len(sp.load.bend_uids)} bend(s)); {len(sp.candidates)} directional brace candidates, {sp.n_valid} valid, {sp.n_rejected} rejected",
                      {"support": sp.support_id, "valid": sp.n_valid, "rejected": sp.n_rejected})
            for why, n in sp.rejection_summary.items():
                self.emit("BRACE_COLLISION", "SPATIAL_VALIDATION", f"{sp.support_id}: {n} brace candidate(s) rejected - {why}", {"support": sp.support_id})
            if sp.selected:
                b = sp.selected
                self.emit("BRACE_SELECTED", "SUPPORT_PLANNING", f"{sp.support_id}: brace {b.candidate_id} {b.axial_sense.lower()} N = F_h/cos(theta) = {sp.load.horizontal_magnitude_n:.0f}/cos({b.actual_angle_deg:.1f} deg) = {b.axial_force_n:.0f} N, {b.length_m:.2f} m to {b.host['class']} {b.host['name']}; "
                          f"vertical reaction on the assembly {b.vertical_reaction_on_assembly_n:+.0f} N", {"support": sp.support_id, "candidate": b.candidate_id})
                self.emit("COMBINED_REACTION_RECORDED", "ENGINEERING_REVIEW", f"{sp.support_id}: rod tension {sp.reaction.rod_tension_n} N, resultant on structure {sp.reaction.resultant_on_structure_n} N; anchors NOT_ENGINEERED", sp.reaction.model_dump(mode="json"))
            else:
                self.emit("UNRESOLVED_DECISION", "ENGINEERING_REVIEW", f"{sp.support_id}: NO feasible brace for the screening load - the restraint cannot be provided at this support", {"support": sp.support_id})
        return ToolResult(ok=True, summary=f"{len(plan.supports)} supports with restraint load; {sum(1 for s in plan.supports if s.selected)} braces selected", data={"supports": [{"support": s.support_id, "load_n": s.load.horizontal_magnitude_n, "selected": s.selected.candidate_id if s.selected else None} for s in plan.supports],
                                                                                                                                                                  "unassigned": plan.unassigned_bends})

    # ---- tools: validation, revision, finalisation ---------------------------------------------------------------
    def p_validate(self, a: LayoutArgs) -> ToolResult:
        ctx = self._ctx()
        lay = self._layout(a.layout_id)
        ctx.wh, ctx.bends = self.wh, self.bends
        val = validate_pipe_layout(ctx, lay)
        self.validations[lay.layout_id] = val
        self.current_layout = lay.layout_id
        msg = f"{lay.layout_id} validation: {val.status.value} (PASS {val.counts['PASS']}, WARN {val.counts['WARN']}, FAIL {val.counts['FAIL']}, UNRESOLVED {val.counts['UNRESOLVED']})"
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", msg, {"layout": lay.layout_id, "status": val.status.value, "counts": val.counts}, payload=val.model_dump(mode="json"))
        self.push_scene(f"{lay.layout_id} validated: {val.status.value}", lay.layout_id)
        return ToolResult(ok=True, summary=msg, data={"status": val.status.value, "counts": val.counts, "fail_issues": [{"check": i.check_id, "subject": i.subject, "message": i.message} for i in val.issues]})

    def p_revise(self, a: LayoutArgs) -> ToolResult:
        ctx = self._ctx()
        lay = self._layout(a.layout_id)
        val = self.validations.get(lay.layout_id) or validate_pipe_layout(ctx, lay)
        skip = self.revision_skip.setdefault(lay.layout_id, set())
        n = len(self.layouts) + 1
        nxt, nval, rev, bad = revision_step(ctx, lay, val, skip, self.revisions[-1].revision_id if self.revisions else None, len(self.revisions) + 1, self._em("SUPPORT_PLANNING"), new_layout_id=f"V{n}")
        if bad:
            self.unfixable.append(bad)
            return ToolResult(ok=True, summary=f"no deterministic repair for {bad['check']} at {bad['subject']}", data={"repaired": False, "unfixable": bad})
        if rev is None:
            return ToolResult(ok=True, summary="no failing issue left to handle", data={"repaired": False})
        self.layouts[nxt.layout_id] = nxt
        self.validations[nxt.layout_id] = nval
        self.revisions.append(rev)
        self.revision_skip[nxt.layout_id] = set(skip)
        self.current_layout = nxt.layout_id
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", f"{nxt.layout_id} validation: {nval.status.value} (FAIL {nval.counts['FAIL']})", {"layout": nxt.layout_id, "status": nval.status.value, "counts": nval.counts})
        self.push_scene(f"{nxt.layout_id} created by {rev.revision_id}", nxt.layout_id)
        return ToolResult(ok=True, summary=f"{rev.revision_id}: {nxt.layout_id} {nval.status.value}", data={"repaired": True, "layout_id": nxt.layout_id, "status": nval.status.value, "changes": [c.model_dump(mode="json") for c in rev.changes]})

    def p_replan(self, a: LayoutArgs) -> ToolResult:
        ctx = self._ctx()
        lay = self._layout(a.layout_id)
        self.replanned = True
        xs, fm = replan_global(ctx, self._em("SPATIAL_VALIDATION"))
        self.feasibility = fm
        feasible = xs is not None
        stations = xs if feasible else best_effort_stations(ctx, fm)
        nid = f"V{len(self.layouts) + 1}"
        n = lay.next_support_number
        sups = []
        for x in stations:
            same = next((s for s in lay.supports if abs(s.station - x) < 1e-6), None)
            if same:
                sups.append(same.model_copy(deep=True))
            else:
                sups.append(LayoutSupport(support_id=f"SUP-G-{n:03d}", station=x, origin="REPLAN" if feasible else "REPLAN_BEST_EFFORT", desired_station=x,
                                          reason="chosen by the global replanner over all feasible stations of each design chain" if feasible else "individually feasible station; the layout around it cannot satisfy the registered spacing"))
                n += 1
        new = Layout(layout_id=nid, candidate_id="REPLAN" if feasible else "REPLAN_BEST_EFFORT", parent=lay.layout_id, supports=sups, next_support_number=n, id_prefix="SUP-G")
        old = {s.support_id: s.station for s in lay.supports}
        changes = [Change(action="REMOVE", support_id=sid, from_station=x, to_station=x, distance_moved_m=None, reason="not part of the replanned layout", constraints_affected=["host availability", "attachment-path clearance"], assumptions_affected=[])
                   for sid, x in old.items() if sid not in {s.support_id for s in sups}]
        changes += [Change(action="INSERT", support_id=s.support_id, from_station=None, to_station=s.station, distance_moved_m=None, reason=s.reason, constraints_affected=["gravity support spacing"], assumptions_affected=["A_SUPPORT_MODE_PINNED"])
                    for s in sups if s.support_id not in old]
        val = validate_pipe_layout(ctx, new)
        rev = DesignRevision(revision_id=f"REV-{len(self.revisions) + 1}", parent_revision=self.revisions[-1].revision_id if self.revisions else None, candidate_id=new.candidate_id, changes=changes,
                             reason=("global replan: a layout satisfying every registered constraint exists" if feasible else "global replan: NO layout satisfies the registered constraints; showing the individually feasible stations"),
                             validation_before={"layout": lay.layout_id, "status": self.validations[lay.layout_id].status.value if lay.layout_id in self.validations else None}, validation_after={"layout": nid, "status": val.status.value, "counts": val.counts}, layout_after=nid)
        self.revisions.append(rev)
        self.layouts[nid] = new
        self.validations[nid] = val
        self.current_layout = nid
        msg = (f"Global replan found a feasible layout {nid}: {len(sups)} gravity supports; validation {val.status.value}" if feasible else
               f"Global replan: NO feasible layout under the registered constraints; {len(fm.infeasible_stretches)} stretch(es) cannot be bridged. {nid} shows the {len(sups)} individually feasible stations")
        self.emit("REPLAN_COMPLETED", "SUPPORT_PLANNING", msg, {"feasible": feasible, "layout": nid, "stretches": fm.infeasible_stretches})
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", f"{nid} validation: {val.status.value} (FAIL {val.counts['FAIL']})", {"layout": nid, "status": val.status.value, "counts": val.counts}, payload=val.model_dump(mode="json"))
        self.push_scene(msg, nid)
        return ToolResult(ok=True, summary=msg, data={"feasible": feasible, "layout_id": nid, "status": val.status.value, "stretches": fm.infeasible_stretches})

    def p_bom(self, a: LayoutArgs) -> ToolResult:
        ctx = self._ctx()
        lay = self._layout(a.layout_id)
        plan = bracing_mod.plan_braces(ctx, lay) if self.wh is not None else None
        bom = generate_pipe_bom(ctx, lay, plan)
        self.bom = bom
        n = sum(i["quantity"] for i in bom["items"])
        self.emit("BOM_GENERATED", "SUPPORT_PLANNING", f"BOM for {lay.layout_id}: {len(bom['items'])} lines, {n} pieces ({bom['supports']} gravity supports)", {"layout": lay.layout_id}, payload=bom)
        return ToolResult(ok=True, summary=f"{len(bom['items'])} lines", data=bom)

    def p_trace(self, a: TraceArgs) -> ToolResult:
        ctx = self._ctx()
        lay, val = self._layout(self.current_layout), self.validations[self.current_layout]
        if a.subject not in {s.support_id for s in lay.supports}:
            return ToolResult(ok=False, summary="unknown support")
        plan = bracing_mod.plan_braces(ctx, lay) if self.wh is not None else None
        return ToolResult(ok=True, summary=f"trace of {a.subject}", data=why_support(ctx, lay, val, a.subject, self.revisions, sorted(self.used), plan))

    def p_finalize(self, a: LayoutArgs) -> ToolResult:
        from .pipe_outputs import write_pipe_outputs

        lay = self._layout(a.layout_id)
        ctx = self._ctx()
        val = self.validations.get(a.layout_id) or validate_pipe_layout(ctx, lay)
        accepted = val.status != Overall.FAIL
        plan = bracing_mod.plan_braces(ctx, lay) if self.wh is not None else None
        self.readiness = demo_readiness(ctx, lay, val, plan)
        eng = EngineeringReadiness.GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED if accepted else EngineeringReadiness.GRAVITY_SUPPORT_INFEASIBLE
        self.eng_readiness = eng
        self.readiness["engineering_readiness"] = eng.value
        self.readiness["engineering_statement"] = readiness_statement(eng, self.functions, self.loadcases, demo_restraint=self.wh is not None)
        if accepted:
            self.emit("FINAL_PIPE_LAYOUT_ACCEPTED", "ENGINEERING_REVIEW", f"{lay.layout_id} accepted as the final pipe layout: no FAIL check ({val.status.value}); engineering decisions remain unresolved", {"layout": lay.layout_id, "status": val.status.value})
        else:
            self.emit("FINAL_PIPE_LAYOUT_FAILED", "ENGINEERING_REVIEW", f"{lay.layout_id} is NOT accepted: {val.counts['FAIL']} FAIL check(s) remain; no feasible layout was found", {"layout": lay.layout_id})
        self.emit("DEMO_READINESS", "ENGINEERING_REVIEW", "Demo readiness: GEOMETRICALLY_FEASIBLE " + str(self.readiness["GEOMETRICALLY_FEASIBLE"]) + "; MEMBER_CAPACITY_CHECKED False; ANCHOR_CAPACITY_UNRESOLVED True; FULLY_ENGINEERED False", self.readiness)
        self.final = {"layout_id": lay.layout_id, "accepted": accepted, "status": val.status.value}
        summary = write_pipe_outputs(self)
        self.emit("DESIGN_COMPLETED", "manager", f"Design completed in {time.perf_counter() - self.t0:.1f} s: {'layout accepted' if accepted else 'no feasible layout'} ({val.status.value})", summary)
        return ToolResult(ok=True, summary="completed", data=summary)
