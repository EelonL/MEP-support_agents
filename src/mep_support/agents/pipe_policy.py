"""Rule-based manager for the pipe reference case (no LLM). The same typed tools are exposed to the LLM manager; this policy is the reproducible baseline."""

from __future__ import annotations

from dataclasses import dataclass, field

from .pipe_session import PipeAssumptionId, PipeDesignSession, PipeRuleTopic


@dataclass
class Action:
    tool: str
    args: dict = field(default_factory=dict)
    rationale: str = ""


A = PipeAssumptionId
EARLY = (A.A_SUPPORT_MODE_PINNED, A.A_STEEL_DENSITY, A.A_WATER_DENSITY)
SURGE = (A.A_FLOW_VELOCITY, A.A_VALVE_CLOSING_TIME, A.A_WATER_BULK_MODULUS, A.A_STEEL_YOUNGS_MODULUS, A.A_SCREENING_LENGTH, A.A_TRANSIENT_BEND_MODEL)
PRODUCT = (A.A_ROD_THREAD_M10, A.A_ENV_DRY_INTERIOR)
GEOM = (A.A_END_OFFSET, A.A_MAX_END_OVERHANG, A.A_CLAMP_PROXY, A.A_CLEARANCE_WARNING, A.A_RELOCATION_WINDOW, A.A_STRAIGHT_HORIZONTAL_ALLOWED, A.A_BRACE_ANGLE_RANGE, A.A_BRACE_ATTACH_HEIGHT, A.A_BRACE_ENVELOPE, A.A_RESTRAINT_ASSIGNMENT)


class PipeManagerPolicy:
    name = "deterministic_pipe_manager_v1"

    def interpret_brief(self, s: PipeDesignSession) -> dict:
        t = s.brief["text"].lower()
        interp = {"select_products_deterministically": "deterministically" in t, "do_not_invent_values": "do not invent" in t, "validate_attachment_geometry": "attachment geometry" in t, "functions_before_products": "support functions" in t,
                  "demo_experimental_assumptions_allowed_for": "water-hammer screening" if "water-hammer" in t else None, "report_unresolved": "unresolved" in t, "method": "keyword interpretation by the deterministic policy (no LLM)"}
        s.brief_interpretation = interp
        return interp

    def next_action(self, s: PipeDesignSession) -> Action | None:
        if s.final is not None:
            return None
        if not s.run_candidates:
            return Action("list_pipe_run_candidates", {}, "the brief says 'the selected pipe run': enumerate and rank the real pipe runs first")
        if not s.run_selection_done:
            return Action("select_pipe_run", {"which": "TOP_RANKED"}, "select the highest-ranked eligible run (deterministic score)")
        if s.pipe_run is None:
            return Action("inspect_pipe_run", {}, "reconstruct the run, measure the outside diameter and classify orientation")
        for a in EARLY:
            if a.value not in s.used:
                return Action("use_registered_assumption", {"assumption_id": a.value}, "an input the evidence base lacks may only enter as a registered assumption")
        if not s.functions_done:
            return Action("determine_support_functions", {}, "determine service, load cases and required support functions BEFORE any product is considered")
        for t in PipeRuleTopic:
            if t.value not in s.rules_queried:
                return Action("get_support_rules", {"topic": t.value}, f"query the rule evidence for {t.value}")
        for a in SURGE:
            if a.value not in s.used:
                return Action("use_registered_assumption", {"assumption_id": a.value}, "demo water-hammer screening needs operating data: only registered experimental assumptions may supply it")
        if s.wh is None:
            return Action("calculate_water_hammer", {}, "pressurised liquid: derive the transient and the bend restraint loads deterministically")
        for a in PRODUCT:
            if a.value not in s.used:
                return Action("use_registered_assumption", {"assumption_id": a.value}, "the rod thread and environment are not documented as requirements; register them before product selection")
        if not s.clamp_assess:
            return Action("find_compatible_pipe_clamps", {"required_connection": s.pparams.rod_thread, "environment": "DRY_INTERIOR"}, "query the structured catalogue by the measured outside diameter (deterministic range comparison)")
        if s.clamp is None:
            return Action("select_clamp", {}, "select a dimensionally compatible clamp by the documented tie-break rule")
        for a in GEOM:
            if a.value not in s.used:
                return Action("use_registered_assumption", {"assumption_id": a.value}, "geometry and placement parameters without evidence are registered assumptions")
        if s.ctx is None:
            return Action("load_spatial_context", {}, "all geometric checks need the nearby geometry of every model")
        if not s.candidates:
            return Action("generate_support_stations", {}, "generate several candidate gravity-support layouts per design chain")
        if not s.layouts:
            usable = [c for c in s.candidates if c.spacing_ok] or s.candidates
            best = min(usable, key=lambda c: (c.n_host_infeasible, c.strategy != "ELBOW_BRACKET", len(c.supports), c.candidate_id))
            placement_note = ("; elbow-side placement is a registered assumption" if best.strategy == "ELBOW_BRACKET" else "")
            return Action("start_layout", {"candidate_id": best.candidate_id},
                          f"{best.candidate_id}: {best.strategy}, {best.n_host_infeasible} stations without a feasible host/attachment path{placement_note}")
        lid = s.current_layout
        val = s.validations.get(lid)
        done = {tc["tool"] for tc in s.tool_calls if tc["args"].get("layout_id") == lid}
        for tool, why in (("find_hosts", "host candidates"), ("check_attachment_paths", "full rod-path collision check"), ("check_support_geometry", "clamp envelope check"), ("design_braces", "restraint loads -> directional brace candidates -> combined reactions"),
                          ("validate_layout", "whole-layout validation")):
            if tool not in done and (tool != "validate_layout" or val is None):
                return Action(tool, {"layout_id": lid}, why)
        if val is None:
            return Action("validate_layout", {"layout_id": lid}, "validate")
        if val.issues and not s.replanned:
            skip = s.revision_skip.get(lid, set())
            pending = [i for i in val.issues if (i.subject.split(":")[0] if i.subject.startswith("SUP-") else f"{i.check_id}|{i.subject}") not in skip]
            if pending:
                return Action("revise_layout", {"layout_id": lid}, f"{len(val.issues)} FAIL check(s): try a deterministic relocation/insertion for {pending[0].subject}")
            return Action("replan_layout", {"layout_id": lid}, "local repairs are exhausted: replan globally over every feasible station")
        if s.replanned and "design_braces" not in {tc["tool"] for tc in s.tool_calls if tc["args"].get("layout_id") == lid}:
            return Action("design_braces", {"layout_id": lid}, "restraint design for the replanned layout")
        if s.bom is None or s.bom.get("layout") != lid:
            return Action("generate_bom", {"layout_id": lid}, "bill of materials of the current layout")
        return Action("finalize_design", {"layout_id": lid}, "accept only if no FAIL check remains; write outputs and the evidence trace")
