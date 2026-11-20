"""DesignSession: the state of one run-level design and the typed deterministic tools the manager (deterministic policy or LLM) can call.

Authority boundary: tool arguments are identifiers and enums only (no floating point numbers). Every number a tool returns comes from deterministic
code in mep_support.runs / mep_support.catalog. An engineering value the evidence base lacks can only enter through a *registered* assumption id;
anything else is reported as an UNRESOLVED decision.
"""

from __future__ import annotations

import json
import time
from enum import StrEnum
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..catalog.s36_logic import assess_spacing, classify_duct_system, geometry_evidence, load_bundle
from ..catalog.applicability import DuctShape
from ..catalog.outputs36 import read_system_strings
from ..design.tagged import Tagged, assumption, from_source
from ..research.cache import cached_extraction
from ..runs.context import build_context, duct_mass_investigation, load_scene
from ..runs.model import DuctRun, reconstruct_run
from ..runs.report import build_graph5, generate_bom, graph_to_json, why_support
from ..runs.spatial import CollisionClass
from ..runs.support_design import (
    Change,
    CheckStatus,
    DesignRevision,
    Layout,
    LayoutValidationResult,
    Overall,
    Params5,
    RunContext,
    apply_changes,
    best_effort_stations,
    build_support,
    feasibility_map,
    initial_layout,
    probe_station,
    replan_global,
    revision_step,
    support_capacity,
    tributary_lengths_run,
    validate_layout,
)
from ..runs.zones import generate_candidates
from ..topology.builder import build_topology
from .events import EventBus

SEED_DUCT_SELECTOR = "SPRINT4_SELECTED_DUCT"


# ------------------------------------------------------------------------------------------------ argument models (identifiers and enums only)
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class InspectRunArgs(_Args):
    selector: Literal["SPRINT4_SELECTED_DUCT"] = SEED_DUCT_SELECTOR


class EvidenceTopic(StrEnum):
    SPACING = "SPACING"
    DUCT_MASS = "DUCT_MASS"
    FITTING_SUPPORT_REQUIREMENTS = "FITTING_SUPPORT_REQUIREMENTS"
    LOAD_CASE = "LOAD_CASE"
    CHANNEL_CAPACITY = "CHANNEL_CAPACITY"
    ROD_CAPACITY = "ROD_CAPACITY"
    SUPPORT_ASSEMBLY = "SUPPORT_ASSEMBLY"


class EvidenceArgs(_Args):
    topic: EvidenceTopic


class SelectSystemArgs(_Args):
    option_id: Literal["FISCHER_FUS_41_2_5_TWO_ROD_TRAPEZE"]


class AssumptionId(StrEnum):
    A_MAX_SPACING = "A_MAX_SPACING"
    A_END_OFFSET = "A_END_OFFSET"
    A_MAX_END_OVERHANG = "A_MAX_END_OVERHANG"
    A_RODS_PER_SUPPORT = "A_RODS_PER_SUPPORT"
    A_ROD_OFFSET = "A_ROD_OFFSET"
    A_CHANNEL_OVERHANG = "A_CHANNEL_OVERHANG"
    A_LOAD_CASE_LC1 = "A_LOAD_CASE_LC1"
    A_DUCT_MASS = "A_DUCT_MASS"
    A_CLEARANCE_WARNING = "A_CLEARANCE_WARNING"
    A_RELOCATION_WINDOW = "A_RELOCATION_WINDOW"
    A_STRAIGHT_HORIZONTAL_ALLOWED = "A_STRAIGHT_HORIZONTAL_ALLOWED"


class AssumptionArgs(_Args):
    assumption_id: AssumptionId


class CandidateArgs(_Args):
    candidate_id: str


class LayoutArgs(_Args):
    layout_id: str


class TraceArgs(_Args):
    subject: str = Field(description="a support id such as SUP-003, or RUN")


class ToolResult(BaseModel):
    ok: bool
    summary: str
    data: dict = Field(default_factory=dict)


class ToolSpec(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    name: str
    specialist: str
    description: str
    args_model: type[BaseModel]


SPECIALISTS = ("RUN_ANALYSIS", "EVIDENCE", "SUPPORT_PLANNING", "SPATIAL_VALIDATION", "ENGINEERING_REVIEW")


def load_brief(root: Path) -> dict:
    return json.loads((root / "data/briefs/research_demo_brief_v1.json").read_text(encoding="utf-8"))


class DesignSession:
    def __init__(self, root: Path, bus: EventBus, params: Params5 | None = None, ifc_dir: Path | None = None, out_dir: Path | None = None, cache_dir: Path | None = None,
                 hvac_name: str = "Eng-HVAC", host_names: tuple[str, ...] = ("Arch", "Eng-CON"), service_names: tuple[str, ...] = ("Eng-MEP", "Eng-ELE")):
        self.root = root
        self.bus = bus
        self.params = params or Params5()
        self.ifc_dir = ifc_dir or root / "data/ifc/medical_clinic"
        self.out_dir = out_dir or root / "outputs/design_sprint5"
        self.cache_dir = cache_dir or root / "outputs/medical_clinic/.cache/validated"
        self.obstacle_cache = root / "outputs/.cache/obstacles"
        self.hvac_name, self.host_names, self.service_names = hvac_name, host_names, service_names
        self.brief = load_brief(root)
        self.bundle = load_bundle(root)
        self.t0 = time.perf_counter()
        # state
        self.extractions: dict = {}
        self.elements: dict = {}
        self.run: DuctRun | None = None
        self.seed_uid: str | None = None
        self.system_strings: dict = {}
        self.duct_system = None
        self.mass_tag: Tagged | None = None
        self.mass_investigation: dict | None = None
        self.ctx: RunContext | None = None
        self.candidates: list = []
        self.layouts: dict[str, Layout] = {}
        self.validations: dict[str, LayoutValidationResult] = {}
        self.revisions: list[DesignRevision] = []
        self.revision_skip: dict[str, set[str]] = {}
        self.unfixable: list[dict] = []
        self.feasibility = None
        self.registry: dict[str, Tagged] = {}
        self.used: dict[str, Tagged] = {}
        self.evidence_log: list[dict] = []
        self.system_option: str | None = None
        self.queried_topics: set[str] = set()
        self.topology_viewed = False
        self.replanned = False
        self.final: dict | None = None
        self.tool_calls: list[dict] = []
        self.decisions: list[dict] = []
        self.current_layout: str | None = None
        self.bom: dict | None = None
        self.metrics: dict = {}
        self.scene_extra: dict = {}
        self.specs = self._specs()
        self._fns: dict[str, Callable] = {
            "inspect_run": self.t_inspect_run, "get_run_topology": self.t_get_run_topology, "get_applicable_evidence": self.t_get_applicable_evidence, "get_support_system": self.t_get_support_system,
            "select_support_system": self.t_select_support_system, "use_registered_assumption": self.t_use_assumption, "load_spatial_context": self.t_load_spatial_context,
            "generate_layout_candidates": self.t_generate_candidates, "start_layout": self.t_start_layout, "find_hosts": self.t_find_hosts, "check_rod_paths": self.t_check_rod_paths,
            "check_support_geometry": self.t_check_support_geometry, "calculate_loads": self.t_calculate_loads, "check_capacity": self.t_check_capacity, "validate_layout": self.t_validate_layout,
            "revise_layout": self.t_revise_layout, "replan_layout": self.t_replan_layout, "generate_bom": self.t_generate_bom, "trace_design_decision": self.t_trace, "finalize_design": self.t_finalize,
        }

    # ---- plumbing ----------------------------------------------------------------------------------------
    def _specs(self) -> dict[str, ToolSpec]:
        S = ToolSpec
        rows = [
            ("inspect_run", "RUN_ANALYSIS", "Reconstruct the continuous duct run containing the selected duct from IFC connectivity.", InspectRunArgs),
            ("get_run_topology", "RUN_ANALYSIS", "Elements, stations, boundaries and branches of the reconstructed run.", NoArgs),
            ("get_applicable_evidence", "EVIDENCE", "Evidence (source data / guidance) and gaps for one topic; never invents values.", EvidenceArgs),
            ("get_support_system", "EVIDENCE", "Documented support-system options (assembly, components, undocumented parts).", NoArgs),
            ("select_support_system", "EVIDENCE", "Choose one documented support-system option to design with.", SelectSystemArgs),
            ("use_registered_assumption", "EVIDENCE", "Use one registered EXPERIMENTAL_ASSUMPTION by id (the only way a value without evidence enters the design).", AssumptionArgs),
            ("load_spatial_context", "SPATIAL_VALIDATION", "Load the geometry of all nearby models (services, architecture, structure) for deterministic checks.", NoArgs),
            ("generate_layout_candidates", "SUPPORT_PLANNING", "Build support zones and generate several candidate layouts with host feasibility.", NoArgs),
            ("start_layout", "SUPPORT_PLANNING", "Turn a candidate layout into a design layout (V1).", CandidateArgs),
            ("find_hosts", "SPATIAL_VALIDATION", "Geometric host candidates for both rods of every support in a layout.", LayoutArgs),
            ("check_rod_paths", "SPATIAL_VALIDATION", "Full swept-volume collision check of every rod path in a layout.", LayoutArgs),
            ("check_support_geometry", "SPATIAL_VALIDATION", "Collision check of the FUS channel of every support in a layout.", LayoutArgs),
            ("calculate_loads", "ENGINEERING_REVIEW", "Duct load per support from the registered duct mass and the layout.", LayoutArgs),
            ("check_capacity", "ENGINEERING_REVIEW", "Channel and joint capacity checks that evidence allows; rod capacity is reported as not checked.", LayoutArgs),
            ("validate_layout", "ENGINEERING_REVIEW", "Deterministic validation of a layout: PASS / PASS_WITH_WARNINGS / FAIL / UNRESOLVED.", LayoutArgs),
            ("revise_layout", "SUPPORT_PLANNING", "One deterministic revision step for a failing layout (relocate / insert); stores a DesignRevision.", LayoutArgs),
            ("replan_layout", "SUPPORT_PLANNING", "Global replanning over every feasible station; reports infeasibility with causes when no layout satisfies the registered constraints.", LayoutArgs),
            ("generate_bom", "SUPPORT_PLANNING", "Bill of materials for a layout.", LayoutArgs),
            ("trace_design_decision", "ENGINEERING_REVIEW", "Why a support exists, from the deterministic design trace.", TraceArgs),
            ("finalize_design", "ENGINEERING_REVIEW", "Accept (only if no FAIL remains) or reject the layout and write all outputs.", LayoutArgs),
        ]
        return {n: S(name=n, specialist=sp, description=d, args_model=a) for n, sp, d, a in rows}

    def emit(self, etype: str, actor: str, message: str, data: dict | None = None, payload: dict | None = None):
        return self.bus.emit(etype, actor, message, data, payload)

    def call(self, tool: str, args: dict | None = None, decider: str = "manager") -> dict:
        spec = self.specs.get(tool)
        if spec is None:
            self.emit("TOOL_CALL_REJECTED", decider, f"unknown tool {tool}")
            return ToolResult(ok=False, summary=f"unknown tool {tool}").model_dump()
        try:
            parsed = spec.args_model.model_validate(args or {})
        except Exception as exc:
            self.emit("TOOL_CALL_REJECTED", decider, f"{tool}: arguments rejected by the typed schema ({str(exc).splitlines()[0]})", {"tool": tool, "args": args})
            return ToolResult(ok=False, summary=f"arguments rejected: {exc}").model_dump()
        a = parsed.model_dump(mode="json")
        self.emit("TOOL_CALL_STARTED", spec.specialist, f"{tool}({', '.join(f'{k}={v}' for k, v in a.items())})", {"tool": tool, "args": a})
        t = time.perf_counter()
        try:
            res: ToolResult = self._fns[tool](parsed)
        except Exception as exc:  # report, never hide
            self.emit("ERROR", spec.specialist, f"{tool} failed: {type(exc).__name__}: {exc}", {"tool": tool})
            res = ToolResult(ok=False, summary=f"{type(exc).__name__}: {exc}")
        dt = time.perf_counter() - t
        self.tool_calls.append({"tool": tool, "specialist": spec.specialist, "args": a, "ok": res.ok, "duration_s": round(dt, 3), "decider": decider})
        self.emit("TOOL_CALL_COMPLETED", spec.specialist, f"{tool}: {res.summary}", {"tool": tool, "ok": res.ok, "duration_s": round(dt, 3)})
        return res.model_dump(mode="json")

    def _em(self, actor: str) -> Callable[[str, str, dict], None]:
        def f(etype: str, a: str, data: dict) -> None:
            self.emit(etype, actor, data.get("message", etype), {k: v for k, v in data.items() if k != "message"})
        return f

    def need_ctx(self) -> RunContext:
        if self.ctx is None:
            raise RuntimeError("spatial context not loaded: call load_spatial_context first")
        return self.ctx

    def _layout(self, lid: str) -> Layout:
        if lid not in self.layouts:
            raise KeyError(f"unknown layout {lid}; known: {sorted(self.layouts)}")
        return self.layouts[lid]

    def _scene(self, layout_id: str | None = None, note: str = "") -> dict:
        from .scene import scene_state

        return scene_state(self, layout_id or self.current_layout, note)

    def push_scene(self, note: str, layout_id: str | None = None) -> None:
        self.emit("SCENE_UPDATE", "viewer", note, {"layout": layout_id or self.current_layout}, payload=self._scene(layout_id, note))

    # ---- tools -------------------------------------------------------------------------------------------
    def t_inspect_run(self, a: InspectRunArgs) -> ToolResult:
        self.emit("RUN_RECONSTRUCTION_STARTED", "RUN_ANALYSIS", "Reconstructing the duct run from IFC-known connectivity")
        hv_path = self.ifc_dir / f"NBU_MedicalClinic_{self.hvac_name}.ifc"
        self.extractions[self.hvac_name] = cached_extraction(hv_path, self.cache_dir, hv_path.stem)
        topo = build_topology(self.extractions[self.hvac_name])
        self.elements = {e.uid: e for e in self.extractions[self.hvac_name].elements}
        seed = None
        s4 = self.root / "outputs/design_sprint4/design.json"
        if s4.exists():
            seed = json.loads(s4.read_text(encoding="utf-8"))["duct"]["element_uid"]
        if seed is None or seed not in self.elements:
            from ..catalog.outputs36 import pick_design_duct

            e, _ = pick_design_duct(self.extractions[self.hvac_name].elements, topo)
            seed = e.uid
        self.seed_uid = seed
        self.system_strings = read_system_strings(hv_path, self.elements[seed].source.guid)
        names = [str(v) for k, v in self.system_strings.items() if k.endswith("System Name") or k.endswith("System Type")]
        run = reconstruct_run(self.extractions[self.hvac_name].elements, topo, seed, system=names[0] if names else None)
        self.run = run
        self.duct_system = classify_duct_system(DuctShape.RECTANGULAR, names)
        self.mass_tag, self.mass_investigation = duct_mass_investigation(self.bundle, run)
        self._build_registry()
        kinds: dict[str, int] = {}
        for e in run.elements:
            kinds[e.kind.value] = kinds.get(e.kind.value, 0) + 1
        msg = (f"Reconstructed {run.total_length_m:.1f} m duct run ({len(run.segments)} segments, {len(run.fittings)} fittings: "
               + ", ".join(f"{v} {k.lower()}" for k, v in kinds.items() if k != "LINEAR_SEGMENT") + f"); starts at {run.start_boundary.boundary_kind.value if run.start_boundary.boundary_kind else 'free end'}, "
               f"ends at {run.end_boundary.boundary_kind.value if run.end_boundary.boundary_kind else 'free end'}")
        self.emit("RUN_RECONSTRUCTION_COMPLETED", "RUN_ANALYSIS", msg, {"run_id": run.run_id, "length_m": run.total_length_m, "kinds": kinds, "branches": len(run.branches)}, payload=run.model_dump(mode="json"))
        self.push_scene("run reconstructed")
        return ToolResult(ok=True, summary=msg, data={"run_id": run.run_id, "total_length_m": run.total_length_m, "elements": len(run.elements), "kinds": kinds, "section_mm": run.section_mm,
                                                       "geometry_confidence": run.geometry_confidence})

    def t_get_run_topology(self, a: NoArgs) -> ToolResult:
        run = self.run
        self.topology_viewed = True
        els = [{"index": e.index, "kind": e.kind.value, "name": e.name, "guid": e.guid, "station_start": round(e.station_start, 3), "station_end": round(e.station_end, 3), "method": e.geometry_method,
                "confidence": e.confidence} for e in run.elements]
        return ToolResult(ok=True, summary=f"{len(els)} elements, {len(run.branches)} branches/taps; boundaries: {run.start_boundary.reason[:60]} | {run.end_boundary.reason[:60]}",
                          data={"elements": els, "start_boundary": run.start_boundary.model_dump(mode="json"), "end_boundary": run.end_boundary.model_dump(mode="json"),
                                "branches": [b.model_dump(mode="json") for b in run.branches]})

    def _build_registry(self) -> None:
        p = self.params
        R = self.registry
        R["A_MAX_SPACING"] = assumption("max_support_spacing", p.max_spacing_m, "m", "no accessible current source gives a value; the lower end of the 2.0-2.5 m secondary/superseded guidance. NOT a Finnish rule")
        R["A_END_OFFSET"] = assumption("end_offset", p.end_offset_m, "m", "minimum distance of a support from a fitting face / zone edge; no accessible source")
        R["A_MAX_END_OVERHANG"] = assumption("max_end_overhang", p.max_end_overhang_m, "m", "largest duct length beyond the first/last support; no accessible source")
        R["A_RODS_PER_SUPPORT"] = assumption("rods_per_support", p.rods_per_support, None, "fischer documents only the caption 'Ventilation duct on suspended channel: FAW'")
        R["A_ROD_OFFSET"] = assumption("rod_offset_from_duct_side", p.rod_offset_m, "m", "rod axis outside each duct side face; not documented")
        R["A_CHANNEL_OVERHANG"] = assumption("channel_overhang_beyond_rod", p.channel_overhang_m, "m", "channel cut length beyond each rod; not documented")
        R["A_LOAD_CASE_LC1"] = assumption("load_case_mapping", "LC1_CENTRAL_POINT", None, "fischer does not state which load case a duct on a suspended channel is; LC1 gives the smallest capacity (researcher's mechanics argument)")
        R["A_DUCT_MASS"] = self.mass_tag
        R["A_CLEARANCE_WARNING"] = assumption("clearance_warning", p.warn_clearance_m, "m", "clearance beyond the rod/channel envelope below which a CLEARANCE_WARNING is raised; not a code value")
        R["A_RELOCATION_WINDOW"] = assumption("relocation_window", p.relocation_window_m, "m", "how far a failing support may be moved by the relocation engine (step 0.05 m)")
        R["A_STRAIGHT_HORIZONTAL_ALLOWED"] = assumption("straight_horizontal_segment_allowed", True, None, "supports are allowed on horizontal straight segments; fitting bodies and non-horizontal segments stay UNRESOLVED")

    def t_use_assumption(self, a: AssumptionArgs) -> ToolResult:
        t = self.registry.get(a.assumption_id.value)
        if t is None:
            self.emit("UNRESOLVED_DECISION", "EVIDENCE", f"no registered assumption {a.assumption_id.value}: the decision stays UNRESOLVED")
            return ToolResult(ok=False, summary="not registered")
        self.used[a.assumption_id.value] = t
        self.emit("ASSUMPTION_USED", "EVIDENCE", f"Using registered EXPERIMENTAL_ASSUMPTION {a.assumption_id.value}: {t.name} = {t.value}{(' ' + t.unit) if t.unit else ''}", {"assumption": a.assumption_id.value, "value": t.value, "evidence": t.evidence.value})
        return ToolResult(ok=True, summary=f"{t.name} = {t.value}", data=t.model_dump(mode="json"))

    def t_get_applicable_evidence(self, a: EvidenceArgs) -> ToolResult:
        topic = a.topic
        self.queried_topics.add(topic.value)
        self.emit("EVIDENCE_QUERY_STARTED", "EVIDENCE", f"Querying the evidence base: {topic.value}")
        b = self.bundle
        found, gaps = [], []
        if topic == EvidenceTopic.SPACING:
            sp = assess_spacing(b, self.duct_system)
            if sp.usable_for_placement:
                found.append({"item": "support spacing", "value": sp.usable_value_mm})
            gaps.append({"item": "MEP support spacing for a rectangular ventilation duct", "why": f"availability {sp.availability.value}: current source {sp.current_authoritative_source} not accessible; ETS NORD rules do not apply to this duct system ({self.duct_system.value})"})
            for v in sp.secondary_superseded_values:
                found.append({"item": "secondary, superseded guidance (context only)", "evidence": "ENGINEERING_GUIDANCE", "value": v})
        elif topic == EvidenceTopic.DUCT_MASS:
            inv = self.mass_investigation
            gaps.append({"item": "duct self-weight from a source", "why": inv["result"]})
            found.append({"item": "duct sheet thickness (conditional ETS NORDrect statement)", "evidence": "UNVERIFIED_SOURCE_DATA", "value": inv["sheet_thickness_source"]["selected_mm"], "applicability": "CONDITIONAL"})
        elif topic == EvidenceTopic.FITTING_SUPPORT_REQUIREMENTS:
            gaps.append({"item": "support requirements near elbows, tees and transitions", "why": "no authoritative source; ETS NORD hanger-from-joint rules cover round ducts only"})
        elif topic == EvidenceTopic.LOAD_CASE:
            gaps.append({"item": "which fischer load case a duct on a suspended channel is", "why": "not documented; the experimental LC1 mapping is a registered assumption"})
            found.append({"item": "load-case definitions (LC1 central point, LC2 two points, LC3 uniform)", "evidence": "UNVERIFIED_SOURCE_DATA", "source": "fischer-lt-fus-t6"})
        elif topic == EvidenceTopic.CHANNEL_CAPACITY:
            found.append({"item": "FUS 41/2,5 allowed load by span for three load cases", "evidence": "UNVERIFIED_SOURCE_DATA", "source": "fischer-lt-fus-t3 (digitised chart; not manufacturer-published numbers)"})
            found.append({"item": "channel nut recommended tension 8000 N (pipe-clamp table)", "evidence": "UNVERIFIED_SOURCE_DATA", "source": "fischer-vku-fus-system-2025 p.14", "caveat": "applicability to a rod joint not established"})
        elif topic == EvidenceTopic.ROD_CAPACITY:
            gaps.append({"item": "G M10 rod tension capacity", "why": "NOT_DOCUMENTED (only strengths in the ETA); rod strength is not checked"})
        elif topic == EvidenceTopic.SUPPORT_ASSEMBLY:
            asm = b.fischer.assemblies[0]
            found.append({"item": "documented assembly caption and components", "evidence": "UNVERIFIED_SOURCE_DATA", "components": [c.component_id for c in asm.components][:10]})
            for u in asm.undocumented:
                gaps.append({"item": u, "why": "not documented in the supplied fischer documents"})
        for f in found:
            self.emit("EVIDENCE_FOUND", "EVIDENCE", f"{topic.value}: {f['item']}", f)
        for g in gaps:
            self.emit("EVIDENCE_GAP_FOUND", "EVIDENCE", f"{topic.value}: GAP - {g['item']}", g)
        self.evidence_log.append({"topic": topic.value, "found": found, "gaps": gaps})
        return ToolResult(ok=True, summary=f"{len(found)} item(s) found, {len(gaps)} gap(s)", data={"found": found, "gaps": gaps})

    def t_get_support_system(self, a: NoArgs) -> ToolResult:
        asm = self.bundle.fischer.assemblies[0]
        opt = {"option_id": "FISCHER_FUS_41_2_5_TWO_ROD_TRAPEZE", "assembly": asm.assembly_id, "description": asm.description,
               "components": [{"article": c.component_id, "name": c.name} for c in asm.components][:12], "undocumented": asm.undocumented,
               "applicability": "horizontal ducts hung from above; the documents give no support method for vertical ducts or fittings"}
        return ToolResult(ok=True, summary="1 documented option", data={"options": [opt]})

    def t_select_support_system(self, a: SelectSystemArgs) -> ToolResult:
        self.system_option = a.option_id
        self.emit("SUPPORT_SYSTEM_SELECTED", "EVIDENCE", f"Selected support system {a.option_id} (fischer FUS 41/2,5 channel on two G M10 rods; caption-level evidence)", {"option": a.option_id})
        return ToolResult(ok=True, summary=a.option_id)

    def t_load_spatial_context(self, a: NoArgs) -> ToolResult:
        from ..runs.zones import build_zones

        em = self._em("SPATIAL_VALIDATION")
        models = {n: f"NBU_MedicalClinic_{n}" for n in (self.hvac_name, *self.service_names, *self.host_names)}
        for n in self.service_names:
            path = self.ifc_dir / f"NBU_MedicalClinic_{n}.ifc"
            if n not in self.extractions:
                self.extractions[n] = cached_extraction(path, self.cache_dir, path.stem)
        scene = load_scene(self.run, self.ifc_dir, self.cache_dir, self.obstacle_cache, models, self.extractions, emit=em)
        ctx, _ = build_context(self.bundle, self.run, self.elements, scene, self.params)
        ctx.assumptions.update({k: v for k, v in self.registry.items()})
        self.ctx = ctx
        self.emit("OBSTACLE_GEOMETRY_LOADED", "SPATIAL_VALIDATION", f"Spatial context ready: {len(scene.meshes)} elements near the run", {"meshes": len(scene.meshes)})
        return ToolResult(ok=True, summary=f"{len(scene.meshes)} elements", data={"meshes": len(scene.meshes), "zones": [z.model_dump(mode="json") for z in ctx.zones]})

    def t_generate_candidates(self, a: NoArgs) -> ToolResult:
        ctx = self.need_ctx()
        probe = lambda x: probe_station(ctx, x)
        self.candidates = generate_candidates(self.run, ctx.zones, ctx.params.plan(), probe,
                                              fitting_rules=ctx.fitting_rules, fitting_faces=ctx.fitting_faces)
        for c in self.candidates:
            self.emit("LAYOUT_CANDIDATE_GENERATED", "SUPPORT_PLANNING",
                      f"Candidate {c.candidate_id} ({c.strategy}): {len(c.supports)} supports, max gap {c.max_gap_m} m, spacing {'OK' if c.spacing_ok else 'not satisfied'}, {c.n_host_infeasible} support(s) without a feasible host/path",
                      {"candidate": c.candidate_id, "stations": [s.station for s in c.supports], "host_infeasible": c.n_host_infeasible}, payload=c.model_dump(mode="json"))
            for s in c.supports:
                if s.host_feasible is False:
                    self.emit("HOST_NOT_FOUND", "SPATIAL_VALIDATION", f"{c.candidate_id} @ {s.station:.2f} m: {s.host_note[:100]}", {"candidate": c.candidate_id, "station": s.station})
        self.scene_extra["candidates"] = [{"candidate_id": c.candidate_id, "stations": [s.station for s in c.supports], "feasible": [s.host_feasible for s in c.supports]} for c in self.candidates]
        self.push_scene("candidate layouts generated")
        return ToolResult(ok=True, summary=f"{len(self.candidates)} candidates", data={"candidates": [{"candidate_id": c.candidate_id, "strategy": c.strategy, "n_supports": len(c.supports), "max_gap_m": c.max_gap_m, "spacing_ok": c.spacing_ok,
                                                                                                          "host_infeasible": c.n_host_infeasible, "reason": c.reason} for c in self.candidates]})

    def t_start_layout(self, a: CandidateArgs) -> ToolResult:
        c = next((x for x in self.candidates if x.candidate_id == a.candidate_id), None)
        if c is None:
            return ToolResult(ok=False, summary=f"unknown candidate {a.candidate_id}")
        lid = f"V{len(self.layouts) + 1}"
        lay = initial_layout(c.candidate_id, [s.station for s in c.supports], lid)
        self.layouts[lid] = lay
        self.current_layout = lid
        self.emit("LAYOUT_CREATED", "SUPPORT_PLANNING", f"Layout {lid} created from candidate {c.candidate_id} ({len(lay.supports)} supports)", {"layout": lid, "candidate": c.candidate_id})
        self.push_scene(f"layout {lid} created", lid)
        return ToolResult(ok=True, summary=f"{lid}: {len(lay.supports)} supports", data={"layout_id": lid, "stations": lay.stations()})

    def _supports(self, lid: str):
        ctx = self.need_ctx()
        lay = self._layout(lid)
        return ctx, lay, [(s, build_support(ctx, s.station)) for s in lay.ordered()]

    def t_find_hosts(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._supports(a.layout_id)
        self.emit("HOST_SEARCH_STARTED", "SPATIAL_VALIDATION", f"Searching host candidates for {len(sg)} supports of {lay.layout_id}")
        rows = []
        for s, g in sg:
            for r in g.rods:
                if r.host:
                    self.emit("HOST_FOUND", "SPATIAL_VALIDATION", f"{s.support_id} {r.side} rod: {r.host['class']} {r.host['name'] or ''} {r.length_m:.2f} m above the channel (GEOMETRIC_HOST_CANDIDATE)",
                              {"support": s.support_id, "side": r.side, "host": r.host["guid"]})
                else:
                    self.emit("HOST_NOT_FOUND", "SPATIAL_VALIDATION", f"{s.support_id} {r.side} rod at {s.station:.2f} m: no structural host above", {"support": s.support_id, "side": r.side})
                rows.append({"support": s.support_id, "side": r.side, "host": r.host, "rod_length_m": r.length_m, "status": r.status})
        both_different = sum(1 for _, g in sg if g.rod_hosts_ok and g.rods[0].host["guid"] != g.rods[1].host["guid"])
        return ToolResult(ok=True, summary=f"{sum(1 for r in rows if r['host'])}/{len(rows)} rods have a host candidate; {both_different} support(s) have different hosts left/right", data={"rods": rows, "different_hosts_left_right": both_different})

    def t_check_rod_paths(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._supports(a.layout_id)
        self.emit("ROD_PATH_CHECK_STARTED", "SPATIAL_VALIDATION", f"Checking the full path of {2 * len(sg)} rods in {lay.layout_id} against all nearby geometry")
        n_block = n_warn = 0
        for s, g in sg:
            for r in g.rods:
                for c in r.collisions:
                    if c.classification == CollisionClass.BLOCKING:
                        n_block += 1
                        self.emit("ROD_COLLISION_FOUND", "SPATIAL_VALIDATION", f"{s.support_id} {r.side} rod conflicts with {c.category} {c.ifc_class} {c.name or ''}"[:140],
                                  {"support": s.support_id, "side": r.side, "guid": c.guid, "at": c.at})
                    elif c.classification == CollisionClass.CLEARANCE_WARNING:
                        n_warn += 1
        self.push_scene(f"rod paths of {lay.layout_id} checked", lay.layout_id)
        return ToolResult(ok=True, summary=f"{n_block} blocking collision(s), {n_warn} clearance warning(s)", data={"blocking": n_block, "warnings": n_warn})

    def t_check_support_geometry(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._supports(a.layout_id)
        self.emit("CHANNEL_CHECK_STARTED", "SPATIAL_VALIDATION", f"Checking the FUS channels of {lay.layout_id}")
        n = 0
        for s, g in sg:
            for c in g.channel.collisions:
                if c.classification == CollisionClass.BLOCKING:
                    n += 1
                    self.emit("CHANNEL_COLLISION_FOUND", "SPATIAL_VALIDATION", f"{s.support_id} channel conflicts with {c.category} {c.ifc_class} {c.name or ''}"[:140], {"support": s.support_id, "guid": c.guid})
        return ToolResult(ok=True, summary=f"{n} blocking channel collision(s)", data={"blocking": n})

    def t_calculate_loads(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._supports(a.layout_id)
        xs = lay.stations()
        tr = tributary_lengths_run(ctx, xs)
        rows = [{"support": s.support_id, "tributary_m": round(t, 3), "duct_load_n": round(ctx.line_load_n_per_m * t, 1)} for (s, _), t in zip(sg, tr)]
        self.emit("ENGINEERING_CHECK_COMPLETED", "ENGINEERING_REVIEW", f"Loads for {lay.layout_id}: line load {ctx.line_load_n_per_m:.1f} N/m (duct mass is an EXPERIMENTAL_ASSUMPTION)", {"layout": lay.layout_id, "check": "loads"})
        return ToolResult(ok=True, summary=f"line load {ctx.line_load_n_per_m:.1f} N/m", data={"line_load_n_per_m": round(ctx.line_load_n_per_m, 3), "supports": rows})

    def t_check_capacity(self, a: LayoutArgs) -> ToolResult:
        ctx, lay, sg = self._supports(a.layout_id)
        tr = tributary_lengths_run(ctx, lay.stations())
        rows = [{"support": s.support_id, **support_capacity(ctx, s.station, t)} for (s, _), t in zip(sg, tr)]
        worst = max((r["channel_utilisation"] or 0) for r in rows) if rows else 0
        self.emit("ENGINEERING_CHECK_COMPLETED", "ENGINEERING_REVIEW", f"Capacity of {lay.layout_id}: max channel utilisation {worst:.2f} (digitised chart, experimental LC1 and mass); rod capacity not checked", {"layout": lay.layout_id, "check": "capacity"})
        return ToolResult(ok=True, summary=f"max channel utilisation {worst:.3f}; rod capacity NOT_CHECKED", data={"supports": rows})

    def t_validate_layout(self, a: LayoutArgs) -> ToolResult:
        ctx = self.need_ctx()
        lay = self._layout(a.layout_id)
        val = validate_layout(ctx, lay)
        self.validations[lay.layout_id] = val
        self.current_layout = lay.layout_id
        msg = f"{lay.layout_id} validation: {val.status.value} (PASS {val.counts['PASS']}, WARN {val.counts['WARN']}, FAIL {val.counts['FAIL']}, UNRESOLVED {val.counts['UNRESOLVED']})"
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", msg, {"layout": lay.layout_id, "status": val.status.value, "counts": val.counts}, payload=val.model_dump(mode="json"))
        seen = set()
        for c in val.checks:
            if c.status == CheckStatus.UNRESOLVED and c.check_id not in seen:
                seen.add(c.check_id)
                self.emit("UNRESOLVED_DECISION", "ENGINEERING_REVIEW", f"{c.check_id}: {c.message[:150]}", {"check": c.check_id, "subject": c.subject})
        self.push_scene(f"{lay.layout_id} validated: {val.status.value}", lay.layout_id)
        return ToolResult(ok=True, summary=msg, data={"status": val.status.value, "counts": val.counts, "fail_issues": [{"check": i.check_id, "subject": i.subject, "message": i.message} for i in val.issues]})

    def t_revise_layout(self, a: LayoutArgs) -> ToolResult:
        ctx = self.need_ctx()
        lay = self._layout(a.layout_id)
        val = self.validations.get(lay.layout_id) or validate_layout(ctx, lay)
        skip = self.revision_skip.setdefault(lay.layout_id, set())
        n = len(self.layouts) + 1
        nxt, nval, rev, bad = revision_step(ctx, lay, val, skip, self.revisions[-1].revision_id if self.revisions else None, len(self.revisions) + 1, self._em("SUPPORT_PLANNING"), new_layout_id=f"V{n}")
        if bad:
            self.unfixable.append(bad)
            return ToolResult(ok=True, summary=f"no deterministic repair for {bad['check']} at {bad['subject']}", data={"repaired": False, "unfixable": bad, "remaining_fail_issues": len(val.issues)})
        if rev is None:
            return ToolResult(ok=True, summary="no failing issue left to handle", data={"repaired": False, "remaining_fail_issues": 0})
        self.layouts[nxt.layout_id] = nxt
        self.validations[nxt.layout_id] = nval
        self.revisions.append(rev)
        self.revision_skip[nxt.layout_id] = set(skip)
        self.current_layout = nxt.layout_id
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", f"{nxt.layout_id} validation: {nval.status.value} (FAIL {nval.counts['FAIL']})", {"layout": nxt.layout_id, "status": nval.status.value, "counts": nval.counts})
        self.push_scene(f"{nxt.layout_id} created by {rev.revision_id}", nxt.layout_id)
        return ToolResult(ok=True, summary=f"{rev.revision_id}: {nxt.layout_id} {nval.status.value}", data={"repaired": True, "layout_id": nxt.layout_id, "status": nval.status.value, "counts": nval.counts,
                                                                                                           "changes": [c.model_dump(mode="json") for c in rev.changes]})

    def t_replan_layout(self, a: LayoutArgs) -> ToolResult:
        ctx = self.need_ctx()
        lay = self._layout(a.layout_id)
        self.replanned = True
        xs, fm = replan_global(ctx, self._em("SPATIAL_VALIDATION"))
        self.feasibility = fm
        self.scene_extra["feasibility"] = [{"station": r["station"], "ok": r["ok"]} for r in fm.stations]
        feasible = xs is not None
        stations = xs if feasible else best_effort_stations(ctx, fm)
        if not stations:
            self.emit("NO_FEASIBLE_LAYOUT", "SUPPORT_PLANNING", "No feasible support station exists on the run", {"stretches": fm.infeasible_stretches})
            return ToolResult(ok=True, summary="no feasible station at all", data={"feasible": False, "stretches": fm.infeasible_stretches})
        nid = f"V{len(self.layouts) + 1}"
        n = lay.next_support_number
        sups = []
        from ..runs.support_design import LayoutSupport

        for x in stations:
            same = next((s for s in lay.supports if abs(s.station - x) < 1e-6), None)
            if same:
                sups.append(same.model_copy(deep=True))
            else:
                sups.append(LayoutSupport(support_id=f"SUP-{n:03d}", station=x, origin="REPLAN" if feasible else "REPLAN_BEST_EFFORT", desired_station=x,
                                          reason="chosen by the global replanner over all feasible stations" if feasible else "individually feasible station; the layout around it cannot satisfy the registered spacing"))
                n += 1
        new = Layout(layout_id=nid, candidate_id="REPLAN" if feasible else "REPLAN_BEST_EFFORT", parent=lay.layout_id, supports=sups, next_support_number=n)
        old = {s.support_id: s.station for s in lay.supports}
        changes = [Change(action="REMOVE", support_id=sid, from_station=x, to_station=x, distance_moved_m=None, reason="not part of the replanned layout", constraints_affected=["host availability", "rod-path clearance"], assumptions_affected=[])
                   for sid, x in old.items() if sid not in {s.support_id for s in sups}]
        changes += [Change(action="INSERT", support_id=s.support_id, from_station=None, to_station=s.station, distance_moved_m=None, reason=s.reason, constraints_affected=["max_support_spacing"], assumptions_affected=["max_support_spacing"])
                    for s in sups if s.support_id not in old]
        val = validate_layout(ctx, new)
        rev = DesignRevision(revision_id=f"REV-{len(self.revisions) + 1}", parent_revision=self.revisions[-1].revision_id if self.revisions else None, candidate_id=new.candidate_id, changes=changes,
                             reason=("global replan: a layout satisfying every registered constraint exists" if feasible else "global replan: NO layout satisfies the registered constraints; showing the individually feasible stations"),
                             validation_before={"layout": lay.layout_id, "status": (self.validations.get(lay.layout_id).status.value if self.validations.get(lay.layout_id) else None)},
                             validation_after={"layout": nid, "status": val.status.value, "counts": val.counts}, layout_after=nid)
        self.revisions.append(rev)
        self.layouts[nid] = new
        self.validations[nid] = val
        self.current_layout = nid
        if feasible:
            msg = f"Global replan found a feasible layout {nid}: {len(sups)} supports; validation {val.status.value}"
        else:
            msg = f"Global replan: NO feasible layout under the registered constraints; {len(fm.infeasible_stretches)} stretch(es) cannot be bridged. {nid} shows the {len(sups)} individually feasible stations"
        self.emit("REPLAN_COMPLETED", "SUPPORT_PLANNING", msg, {"feasible": feasible, "layout": nid, "stretches": fm.infeasible_stretches})
        if not feasible:
            self.emit("NO_FEASIBLE_LAYOUT", "SUPPORT_PLANNING", "No layout satisfies the registered spacing, host and clearance constraints", {"stretches": fm.infeasible_stretches})
        self.emit("LAYOUT_VALIDATED", "ENGINEERING_REVIEW", f"{nid} validation: {val.status.value} (FAIL {val.counts['FAIL']})", {"layout": nid, "status": val.status.value, "counts": val.counts}, payload=val.model_dump(mode="json"))
        self.push_scene(msg, nid)
        return ToolResult(ok=True, summary=msg, data={"feasible": feasible, "layout_id": nid, "status": val.status.value, "counts": val.counts, "stretches": fm.infeasible_stretches})

    def t_generate_bom(self, a: LayoutArgs) -> ToolResult:
        ctx = self.need_ctx()
        bom = generate_bom(ctx, self._layout(a.layout_id))
        self.bom = bom
        n = sum(i["quantity"] for i in bom["items"])
        self.emit("BOM_GENERATED", "SUPPORT_PLANNING", f"BOM for {a.layout_id}: {len(bom['items'])} article lines, {n} pieces ({bom['supports']} supports)", {"layout": a.layout_id}, payload=bom)
        return ToolResult(ok=True, summary=f"{len(bom['items'])} lines", data=bom)

    def t_trace(self, a: TraceArgs) -> ToolResult:
        ctx = self.need_ctx()
        lid = self.current_layout
        if a.subject == "RUN":
            return ToolResult(ok=True, summary="run trace", data={"run": self.run.model_dump(mode="json")["run_id"], "revisions": [r.model_dump(mode="json") for r in self.revisions]})
        lay, val = self._layout(lid), self.validations[lid]
        if a.subject not in {s.support_id for s in lay.supports}:
            return ToolResult(ok=False, summary=f"{a.subject} is not a support of {lid}")
        t = why_support(ctx, lay, val, a.subject, self.revisions, sorted(self.used))
        return ToolResult(ok=True, summary=f"trace of {a.subject}", data=t)

    def t_finalize(self, a: LayoutArgs) -> ToolResult:
        from .outputs import write_outputs

        lay = self._layout(a.layout_id)
        val = self.validations.get(a.layout_id) or validate_layout(self.need_ctx(), lay)
        accepted = val.status != Overall.FAIL
        if accepted:
            self.emit("FINAL_LAYOUT_ACCEPTED", "ENGINEERING_REVIEW", f"{lay.layout_id} accepted as the final layout: no FAIL check ({val.status.value}); unresolved engineering decisions remain", {"layout": lay.layout_id, "status": val.status.value})
        else:
            self.emit("NO_FEASIBLE_LAYOUT", "ENGINEERING_REVIEW", f"{lay.layout_id} is NOT accepted: {val.counts['FAIL']} FAIL check(s) remain; no feasible layout was found", {"layout": lay.layout_id})
        self.final = {"layout_id": lay.layout_id, "accepted": accepted, "status": val.status.value}
        summary = write_outputs(self)
        self.emit("DESIGN_COMPLETED", "manager", f"Design completed in {time.perf_counter() - self.t0:.1f} s: {'layout accepted' if accepted else 'no feasible layout'} ({val.status.value})", summary)
        return ToolResult(ok=True, summary="completed", data=summary)
