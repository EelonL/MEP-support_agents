"""Sprint 5 output files (outputs/design_sprint5/) written from the finished DesignSession."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from ..catalog.outputs36 import _w
from ..design.tagged import Evidence, from_source
from ..runs.report import build_graph5, generate_bom, graph_to_json, why_support
from ..runs.spatial import CollisionClass
from ..runs.support_design import CheckStatus, build_support


def tagged_inputs(s) -> list[dict]:
    """Every input the design used, with its evidence class. Registered assumptions come from the session registry (only the ones the manager actually used)."""
    b = s.bundle
    out = []
    ch = b.fischer.components["77347"].properties["mass_per_length"]
    out.append(from_source("channel_mass_per_length", ch.value, "kg/m", ch.source, note="catalogue 2025; the web page prints 2.53 kg/m (edition conflict, unresolved)"))
    out.append(from_source("channel_section_height", 0.041, "m", ch.source, note="from the product designation FUS 41/2,5"))
    nut = next(r for r in b.fischer.rules if r.rule_id == "fischer.connection_capacity.559763")
    out.append(from_source("nut_recommended_tension_load", nut.value, "N", nut.engineering_source, note="FCN Clix M10 in FUS 2.5 mm; pipe-clamp table, applicability to a rod joint NOT established"))
    rod = b.fischer.components["79744"].properties["thread"]
    out.append(from_source("rod_thread", rod.value, None, rod.source, note="G M10 threaded rod; nominal radius 5 mm used for the swept volume"))
    sp = next(r for r in b.spacing_sources if r.source_id.startswith("Ahonen"))
    out.append(from_source("guidance_context_rectangular_duct_spacing_2.0-2.5m", list(sp.spacing_range_m), "m", sp.source, guidance=True,
                           note="SECONDARY report of the SUPERSEDED RT 84-10818; context only, not used as a rule"))
    st = next(x for x in b.statements if x.statement_id == "ets.nordrect.material_thickness")
    out.append(from_source("context_nordrect_sheet_thickness", st.value, st.original_unit, st.source, note="applicability CONDITIONAL (the IFC does not say the duct is a NORDrect product); used only inside the experimental duct mass"))
    d = [t.model_dump(mode="json") for t in out]
    for k, t in sorted(s.used.items()):
        d.append(t.model_dump(mode="json") | {"registry_id": k})
    return d


def _collision_report(s) -> dict:
    ctx = s.ctx
    rep = {}
    for lid, lay in s.layouts.items():
        rows = []
        for sup in lay.ordered():
            try:
                g = build_support(ctx, sup.station)
            except ValueError:
                continue
            for subject, cols in [(f"rod:{r.side}", r.collisions) for r in g.rods] + [("channel", g.channel.collisions)]:
                for c in cols:
                    rows.append({"support": sup.support_id, **c.model_dump(mode="json")})
        counts = {k.value: sum(1 for r in rows if r["classification"] == k.value) for k in CollisionClass}
        rep[lid] = {"counts": counts, "collisions": rows}
    return rep


def sprint4_recheck(s) -> dict:
    """Read-only: the Sprint 4 segment-level supports, re-checked with the Sprint 5 clash checks (Sprint 4 outputs are not modified)."""
    f = s.root / "outputs/design_sprint4/design.json"
    if not f.exists():
        return {"available": False}
    d = json.loads(f.read_text(encoding="utf-8"))
    el = next((e for e in s.run.elements if e.uid == d["duct"]["element_uid"]), None)
    if el is None:
        return {"available": False, "reason": "the Sprint 4 duct is not part of the reconstructed run"}
    rows = []
    for sp in d["supports"]:
        st = el.station_start + sp["station_m"]
        xyz = s.run.station_to_xyz(st)
        match = sum((a - b) ** 2 for a, b in zip(xyz, sp["centre"])) ** 0.5 < 0.05
        g = build_support(s.ctx, st)
        rows.append({"sprint4_support": sp["index"], "sprint4_station_m": sp["station_m"], "run_station_m": round(st, 4), "same_position_as_sprint4": match, "rod_hosts_ok": g.rod_hosts_ok, "support_ok_under_sprint5_checks": g.support_ok,
                     "blocking": [f"{c.subject} x {c.category} {c.ifc_class} {c.name or ''}"[:100] for c in g.blocking]})
    return {"available": True, "note": "Sprint 4 checked hosts only; these are the same supports under the Sprint 5 full rod-path and channel clash checks",
            "supports": rows, "n_ok": sum(1 for r in rows if r["support_ok_under_sprint5_checks"]), "n_total": len(rows)}


def metrics(s) -> dict:
    run, ctx = s.run, s.ctx
    first = s.layouts[min(s.layouts, key=lambda k: int(k[1:]))]
    lid = s.final["layout_id"]
    fv = s.validations[lid]
    v1 = s.validations.get(first.layout_id)
    ci = tagged_inputs(s)
    col = _collision_report(s)
    src_backed = [t for t in ci if t["evidence"] in ("UNVERIFIED_SOURCE_DATA", "VERIFIED_SOURCE_DATA")]
    return {
        "run_length_m": run.total_length_m, "ifc_elements_in_run": len(run.elements), "fittings": len(run.fittings), "segments": len(run.segments), "branches_recorded": len(run.branches),
        "initial_support_candidates": sum(len(c.supports) for c in s.candidates), "candidate_layouts": len(s.candidates),
        "rejected_candidates": sum(1 for c in s.candidates if c.n_host_infeasible > 0 or not c.spacing_ok),
        "initial_supports": len(first.supports), "final_supports": len(s.layouts[lid].supports), "relocations": sum(1 for r in s.revisions for c in r.changes if c.action == "RELOCATE"),
        "insertions": sum(1 for r in s.revisions for c in r.changes if c.action == "INSERT"), "layout_revisions": len(s.revisions), "layout_versions": len(s.layouts),
        "rod_path_collisions_blocking_initial_layout": col[first.layout_id]["counts"]["BLOCKING"] if first.layout_id in col else None,
        "blocking_collisions_final_layout": col[lid]["counts"]["BLOCKING"], "validation_counts_initial": v1.counts if v1 else None, "validation_counts_final": fv.counts,
        "engineering_checks_passed_final": sum(1 for c in fv.checks if c.check_id.startswith("capacity.") and c.status == CheckStatus.PASS),
        "engineering_checks_unresolved_final": sum(1 for c in fv.checks if c.status == CheckStatus.UNRESOLVED),
        "source_backed_design_inputs": len(src_backed), "engineering_guidance_inputs": sum(1 for t in ci if t["evidence"] == "ENGINEERING_GUIDANCE"),
        "experimental_assumptions_used": len(s.used), "agent_tool_calls": len(s.tool_calls), "agent_decisions": len(s.decisions),
        "feasible_stations_on_grid": None if s.feasibility is None else sum(1 for r in s.feasibility.stations if r["ok"]),
        "stations_tested_on_grid": None if s.feasibility is None else len(s.feasibility.stations),
        "runtime_s": round(time.perf_counter() - s.t0, 2), "events": len(s.bus.events),
    }


def write_outputs(s) -> dict:
    out: Path = s.out_dir
    out.mkdir(parents=True, exist_ok=True)
    ctx = s.ctx
    lid = s.final["layout_id"]
    lay, val = s.layouts[lid], s.validations[lid]
    text = s.brief["text"]
    _w(out / "brief.json", {"brief": s.brief, "text_sha256": hashlib.sha256(text.encode()).hexdigest(), "interpretation": s.brief_interpretation if hasattr(s, "brief_interpretation") else None,
                            "manager_policy": s.policy_name if hasattr(s, "policy_name") else None})
    _w(out / "duct_run.json", s.run.model_dump(mode="json") | {"ifc_system_strings": s.system_strings, "duct_system": s.duct_system.value if s.duct_system else None})
    _w(out / "support_zones.json", {"policy": "no engineering rule near fittings is invented: fitting bodies and non-horizontal segments are UNRESOLVED; straight horizontal segments are ALLOWED by registered assumption",
                                    "zones": [z.model_dump(mode="json") for z in ctx.zones]})
    _w(out / "layout_candidates.json", {"candidates": [c.model_dump(mode="json") for c in s.candidates]})
    _w(out / "design_revisions.json", {"layouts": {k: v.model_dump(mode="json") for k, v in s.layouts.items()}, "revisions": [r.model_dump(mode="json") for r in s.revisions], "unfixable_failures": s.unfixable})
    sups = []
    for sup in lay.ordered():
        g = build_support(ctx, sup.station)
        sups.append(sup.model_dump(mode="json") | {"geometry": g.model_dump(mode="json")})
    traces = {sup.support_id: why_support(ctx, lay, val, sup.support_id, s.revisions, sorted(s.used)) for sup in lay.ordered()}
    ti = tagged_inputs(s)
    fm = s.feasibility
    _w(out / "final_design.json", {
        "layout_id": lid, "accepted": s.final["accepted"], "status": val.status.value,
        "statement": ("The layout satisfies every registered constraint that could be checked; engineering decisions remain UNRESOLVED (see unresolved_decisions.json). Not a code-compliant design."
                      if s.final["accepted"] else "NO FEASIBLE LAYOUT: the layout below is the best effort (individually feasible stations) and is NOT a valid design; failing checks are listed in layout_validation.json."),
        "supports": sups, "support_traces": traces, "tagged_inputs": ti, "feasibility_diagnostics": None if fm is None else {"infeasible_stretches": fm.infeasible_stretches,
                                                                                                                         "stations_tested": len(fm.stations), "feasible": sum(1 for r in fm.stations if r["ok"])},
        "not_claimed": ["code compliance", "manufacturer approval of the assembly", "structural fixing / anchor design (ENGINEERED_FIXING_HOST is never claimed)", "rod strength", "support requirements near fittings"]})
    _w(out / "layout_validation.json", {"final": val.model_dump(mode="json"), "all_versions": {k: {"status": v.status.value, "counts": v.counts} for k, v in s.validations.items()}})
    _w(out / "collision_report.json", {"classes": [c.value for c in CollisionClass], "rod": "swept volume of radius 5 mm (M10) from the channel to the host, sampled every 10 mm plus exact axis-triangle crossing; channel: capsule of half-section radius",
                                       "per_layout": _collision_report(s)})
    bom = generate_bom(ctx, lay)
    bom["status"] = "VALID_LAYOUT" if s.final["accepted"] else "PARTIAL_BEST_EFFORT_LAYOUT_NOT_A_VALID_DESIGN"
    _w(out / "bill_of_materials.json", bom)
    g = build_graph5(ctx, s.brief, lay, val, s.revisions, {k: t.model_dump(mode="json") for k, t in s.used.items()}, ti)
    _w(out / "evidence_graph.json", graph_to_json(g))
    _w(out / "assumptions_used.json", {"definition": "EXPERIMENTAL_ASSUMPTIONs the manager requested by registry id; none is manufacturer data", "used": {k: t.model_dump(mode="json") for k, t in sorted(s.used.items())},
                                       "not_used": sorted(set(s.registry) - set(s.used))})
    unres = {}
    for c in val.checks:
        if c.status == CheckStatus.UNRESOLVED:
            unres.setdefault(c.check_id, {"check": c.check_id, "instances": 0, "message": c.message, "evidence": c.evidence})["instances"] += 1
    _w(out / "unresolved_decisions.json", {"unresolved_checks": list(unres.values()), "evidence_gaps": [g_ for e in s.evidence_log for g_ in e["gaps"]], "unfixable_failures": s.unfixable,
                                           "no_feasible_layout": None if s.final["accepted"] else (fm.infeasible_stretches if fm else "not analysed")})
    _w(out / "sprint4_baseline_recheck.json", sprint4_recheck(s))
    m = metrics(s)
    s.metrics = m
    _w(out / "metrics.json", m)
    _w(out / "agent_decisions.json", {"policy": getattr(s, "policy_name", None), "decisions": s.decisions, "tool_calls": s.tool_calls})
    from .replay import write_replay_html

    write_replay_html(s, out / "demo.html")
    (out / "payloads.json").write_text(json.dumps(s.bus.payloads), encoding="utf-8")
    return {"layout": lid, "accepted": s.final["accepted"], "status": val.status.value, "metrics": m}
