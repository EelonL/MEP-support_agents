"""Manager policies: who decides which deterministic tool to call next.

DeterministicManagerPolicy is a rule-based baseline (no LLM). The LLM manager (OpenAI Agents SDK, see openai_manager.py) uses the SAME tools through
the SAME typed schemas; neither can supply a number: tool arguments are ids and enums only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .session import AssumptionId, DesignSession, EvidenceTopic, SEED_DUCT_SELECTOR

NEEDED_ASSUMPTIONS = (AssumptionId.A_MAX_SPACING, AssumptionId.A_END_OFFSET, AssumptionId.A_MAX_END_OVERHANG, AssumptionId.A_RODS_PER_SUPPORT, AssumptionId.A_ROD_OFFSET,
                      AssumptionId.A_CHANNEL_OVERHANG, AssumptionId.A_LOAD_CASE_LC1, AssumptionId.A_DUCT_MASS, AssumptionId.A_CLEARANCE_WARNING, AssumptionId.A_RELOCATION_WINDOW,
                      AssumptionId.A_STRAIGHT_HORIZONTAL_ALLOWED)


@dataclass
class Action:
    tool: str
    args: dict = field(default_factory=dict)
    rationale: str = ""


class DeterministicManagerPolicy:
    name = "deterministic_manager_v1"

    def interpret_brief(self, s: DesignSession) -> dict:
        t = s.brief["text"].lower()
        interp = {"storey": s.brief.get("target_storey"), "vendor": "fischer" if "fischer" in t else None, "use_source_data_first": "documented source data" in t,
                  "assumptions_only_if_registered": "registered experimental assumptions" in t, "check_rod_paths": "rod paths" in t, "revise_when_necessary": "revise" in t,
                  "report_unresolved": "unresolved" in t, "method": "keyword interpretation by the deterministic policy (no LLM)"}
        s.brief_interpretation = interp
        return interp

    def next_action(self, s: DesignSession) -> Action | None:
        if s.final is not None:
            return None
        if s.run is None:
            return Action("inspect_run", {"selector": SEED_DUCT_SELECTOR}, "the brief names a duct run; reconstruct it from IFC connectivity first")
        if not s.topology_viewed:
            return Action("get_run_topology", {}, "inspect fittings, boundaries and branches before planning")
        for t in EvidenceTopic:
            if t.value not in s.queried_topics:
                return Action("get_applicable_evidence", {"topic": t.value}, f"the brief asks for documented source data first: query {t.value}")
        if s.system_option is None:
            return Action("select_support_system", {"option_id": "FISCHER_FUS_41_2_5_TWO_ROD_TRAPEZE"}, "the brief names the Fischer system; the only documented option is the FUS trapeze")
        for a in NEEDED_ASSUMPTIONS:
            if a.value not in s.used:
                return Action("use_registered_assumption", {"assumption_id": a.value}, "evidence gap: only a registered assumption may fill it")
        if s.ctx is None:
            return Action("load_spatial_context", {}, "all geometric checks need the nearby geometry of every model")
        if not s.candidates:
            return Action("generate_layout_candidates", {}, "generate several candidate layouts instead of committing to the first")
        if not s.layouts:
            usable = [c for c in s.candidates if c.spacing_ok] or s.candidates
            best = min(usable, key=lambda c: (c.n_host_infeasible, len(c.supports), c.candidate_id))
            return Action("start_layout", {"candidate_id": best.candidate_id},
                          f"{best.candidate_id} has the fewest supports without a feasible host/path ({best.n_host_infeasible}) among spacing-satisfying candidates")
        lid = s.current_layout
        val = s.validations.get(lid)
        done = {tc["tool"] for tc in s.tool_calls if tc["args"].get("layout_id") == lid}
        for tool, why in (("find_hosts", "host candidates for both rods"), ("check_rod_paths", "full rod-path collision check"), ("check_support_geometry", "channel collision check"),
                          ("calculate_loads", "loads from the registered duct mass"), ("check_capacity", "capacity checks the evidence allows"), ("validate_layout", "whole-layout validation")):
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
        if val.issues and s.replanned and not s.bom:
            return Action("generate_bom", {"layout_id": lid}, "no valid layout exists: report what the best-effort layout would need")
        if s.bom is None:
            return Action("generate_bom", {"layout_id": lid}, "layout has no FAIL check: generate the BOM")
        return Action("finalize_design", {"layout_id": lid}, "accept only if no FAIL check remains; write outputs and the evidence trace")
