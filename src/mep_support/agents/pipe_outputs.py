"""Output files of the Sprint 5.5 pipe reference case (outputs/design_sprint55/)."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import networkx as nx

from ..catalog.outputs36 import _w
from ..pipes import bracing as bracing_mod
from ..pipes.design import build_pipe_support, design_chains
from ..pipes.report import build_pipe_graph, generate_pipe_bom, why_support
from ..runs.report import graph_to_json
from ..runs.spatial import CollisionClass
from ..runs.support_design import CheckStatus


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def source_inventory(root: Path) -> list[dict]:
    docs = []
    dahl = root / "data/manufacturers/dahl/documents/fischer-taskuesite-2025-web.pdf"
    docs.append({"document_id": "dahl-kannakkeet-kiinnitystarvikkeet-2025", "file": dahl.name, "sha256": _sha(dahl), "authority": "DISTRIBUTOR_CATALOG", "role": "clamp / rod / beam-clamp identity and documented ranges, Fischer article numbers and Dahl LVI numbers",
                 "committed": False, "note": "copyrighted; referenced by hash"})
    for did, fn, auth, role in (("thesis-ahonen-2021", "Ahonen_Peetu_2021_theseus.pdf", "ENGINEERING_GUIDANCE", "reproduces the PSK 7304:2018 spacing tables (Appendix 1), bend/vertical/thermal discussion; relied on PSK 7304:2018, SFS 5364, RT 84-10818"),
                                ("psk-standardisointi-psk-7304", "psk-psk-7304-3.html", "ENGINEERING_STANDARD", "identifies the current PSK 7304 (2023/2024); numerical tables not available"),
                                ("psk-standardisointi-psk-73-series", "psk-psk-73-kannakointistandardeja-julkaistu.html", "ENGINEERING_STANDARD", "identifies PSK 7304/7306/7307/7308/7310/7311 (5th edition 2023)")):
        p = root / "data/standards/finland/documents" / fn
        docs.append({"document_id": did, "file": fn, "sha256": _sha(p), "authority": auth, "role": role, "committed": False})
    for did, fn, auth, role in (("fischer-vku-threaded-rod-g", "VKU_THREADED-ROD-G_EN.pdf", "MANUFACTURER_DOCUMENT", "fischer G rod: thread M10, steel class 4.8, stress area, strengths (no recommended load)"),):
        p = root / "data/manufacturers/fischer/documents" / fn
        docs.append({"document_id": did, "file": fn, "sha256": _sha(p), "authority": auth, "role": role, "committed": False})
    docs.append({"document_id": "ifc-NBU_MedicalClinic_Eng-MEP", "file": "NBU_MedicalClinic_Eng-MEP.ifc", "authority": "IFC", "role": "pipe geometry, OD/ID, material, system type, insulation thickness; NO IFC port connections (connectivity inferred geometrically)"})
    for n in ("Arch", "Eng-CON", "Eng-HVAC", "Eng-ELE"):
        docs.append({"document_id": f"ifc-NBU_MedicalClinic_{n}", "file": f"NBU_MedicalClinic_{n}.ifc", "authority": "IFC", "role": "host geometry and obstacles"})
    return docs


def _collision_report(s) -> dict:
    ctx = s.ctx
    rep = {}
    for lid, lay in s.layouts.items():
        rows = []
        for sup in lay.ordered():
            try:
                g = build_pipe_support(ctx, sup.station)
            except ValueError:
                continue
            for subject, cols in (("rod", g.rods[0].collisions), ("clamp", g.clamp.collisions)):
                for c in cols:
                    rows.append({"support": sup.support_id, **c.model_dump(mode="json")})
        brace_rows = []
        if s.wh is not None and lid in s.braces_designed:
            plan = bracing_mod.plan_braces(ctx, lay)
            for sp in plan.supports:
                for c in sp.candidates:
                    for col in c.collisions:
                        if col.classification in (CollisionClass.BLOCKING, CollisionClass.CLEARANCE_WARNING):
                            brace_rows.append({"support": sp.support_id, "candidate": c.candidate_id, **col.model_dump(mode="json")})
        counts = {k.value: sum(1 for r in rows if r["classification"] == k.value) for k in CollisionClass}
        rep[lid] = {"counts_rod_and_clamp": counts, "collisions": rows, "brace_candidate_collisions": len(brace_rows), "brace_candidate_collision_sample": brace_rows[:40]}
    return rep


def metrics(s) -> dict:
    run, ctx = s.pipe_run, s.ctx
    lid = s.final["layout_id"]
    fv = s.validations[lid]
    first = s.layouts[min(s.layouts, key=lambda k: int(k[1:]))]
    v1 = s.validations.get(first.layout_id)
    lens = run.lengths_by_orientation()
    col = _collision_report(s)
    plan = bracing_mod.plan_braces(ctx, s.layouts[lid]) if s.wh is not None else None
    tg = s.tagged_inputs_pipe()
    src = [t for t in tg if t["evidence"] in ("UNVERIFIED_SOURCE_DATA", "VERIFIED_SOURCE_DATA")]
    guid = [t for t in tg if t["evidence"] == "ENGINEERING_GUIDANCE"]
    return {
        "pipe_run_length_m": round(run.total_length_m, 3), "ifc_elements": len(run.base.elements), "segments": len(run.base.segments), "fittings": len(run.base.fittings), "design_regions": len(run.regions),
        "horizontal_length_m": lens["HORIZONTAL"], "vertical_length_m": lens["VERTICAL"], "sloped_length_m": lens["SLOPED"], "unknown_length_m": lens["UNKNOWN"],
        "pipe_outside_diameter_mm": run.outside_diameter_mm, "material": run.material, "material_available": run.material is not None, "insulation_state": run.insulation_state, "insulation_available": run.insulation_state != "UNKNOWN",
        "clamp_rows_in_catalogue": sum(1 for a in s.clamp_assess), "dimensionally_compatible_clamps": sum(1 for a in s.clamp_assess if a.dimensionally_compatible), "compatible_clamps": sum(1 for a in s.clamp_assess if a.result.value == "COMPATIBLE"),
        "initial_supports": len(first.supports), "final_supports": len(s.layouts[lid].supports), "relocations": sum(1 for r in s.revisions for c in r.changes if c.action == "RELOCATE"), "insertions": sum(1 for r in s.revisions for c in r.changes if c.action == "INSERT"),
        "layout_revisions": len(s.revisions), "host_failures_initial": sum(1 for c in (v1.checks if v1 else []) if c.check_id == "host.rod" and c.status == CheckStatus.FAIL),
        "rod_clamp_collisions_blocking_initial": col[first.layout_id]["counts_rod_and_clamp"]["BLOCKING"], "rod_clamp_collisions_blocking_final": col[lid]["counts_rod_and_clamp"]["BLOCKING"],
        "restraint_supports": 0 if plan is None else len(plan.supports), "braces_selected": 0 if plan is None else sum(1 for x in plan.supports if x.selected), "brace_candidates_generated": 0 if plan is None else sum(len(x.candidates) for x in plan.supports),
        "source_backed_design_inputs": len(src), "guidance_backed_decisions": len(guid) + (1 if s.lookup and s.lookup.status == "GUIDANCE_VALUE" else 0), "experimental_assumptions_used": len(s.used),
        "unresolved_decisions": len({c.check_id for c in fv.checks if c.status == CheckStatus.UNRESOLVED}), "unresolved_load_cases": len(s.loadcases.unresolved()) if s.loadcases else None,
        "validation_counts_initial": v1.counts if v1 else None, "validation_counts_final": fv.counts, "rule_based_manager_tool_calls": len(s.tool_calls), "agent_decisions": len(s.decisions), "runtime_s": round(time.perf_counter() - s.t0, 2),
        "events": len(s.bus.events),
    }


def write_pipe_outputs(s) -> dict:
    out: Path = s.out_dir
    out.mkdir(parents=True, exist_ok=True)
    root = s.root
    ctx = s.ctx
    lid = s.final["layout_id"]
    lay, val = s.layouts[lid], s.validations[lid]
    run = s.pipe_run
    text = s.brief["text"]
    _w(out / "brief.json", {"brief": s.brief, "text_sha256": hashlib.sha256(text.encode()).hexdigest(), "manager_policy": getattr(s, "policy_name", None), "interpretation": getattr(s, "brief_interpretation", None)})
    _w(out / "source_inventory.json", source_inventory(root))
    cat = json.loads((root / "data/manufacturers/dahl/normalized/pipe_catalog.json").read_text(encoding="utf-8"))
    _w(out / "pipe_catalog.json", cat)
    rb = s.rb.data
    selected_dn = s.lookup.rule.dn if s.lookup and s.lookup.rule else None
    _w(out / "pipe_support_rules.json", {k: rb[k] for k in ("authority_order", "related_standards", "thesis_relied_on", "decision_structure")} | {
        "thesis_table_rows": rb["thesis_table_rows"], "rules_not_from_the_table": [r for r in rb["rules"] if not r["rule_id"].startswith("ahonen2021.app1")],
        "table_rules_for_the_selected_pipe": [r for r in rb["rules"] if r["rule_id"].startswith("ahonen2021.app1") and (selected_dn is None or f".dn{selected_dn}." in r["rule_id"]) and (run.material or "").lower().replace(" ", "_") in r["rule_id"]],
        "rule_lookup_for_the_selected_pipe": None if s.lookup is None else s.lookup.model_dump(mode="json"), "rule_queries": s.rule_queries})
    _w(out / "pipe_run_candidates.json", {"weights": __import__("mep_support.pipes.selection", fromlist=["WEIGHTS"]).WEIGHTS, "eligibility": "OD and material stated by the IFC; horizontal length >= 6 m; a support-spacing evidence path exists",
                                          "selected": s.selected_candidate.run_id if s.selected_candidate else None, "candidates": [c.model_dump(mode="json") for c in s.run_candidates]})
    _w(out / "selected_pipe_run.json", run.model_dump(mode="json") | {"service": s.service.model_dump(mode="json") if s.service else None, "inner_diameter_mm": s._inner_diameter_mm(),
                                                                       "selection": s.selected_candidate.model_dump(mode="json") if s.selected_candidate else None})
    _w(out / "support_design_regions.json", {"regions": [r.model_dump(mode="json") for r in run.regions], "zones": [z.model_dump(mode="json") for z in ctx.zones], "design_chains": design_chains(ctx.zones, ctx.run.total_length_m),
                                             "load_cases": s.loadcases.model_dump(mode="json") if s.loadcases else None, "required_support_functions": [f.model_dump(mode="json") for f in s.functions],
                                             "brace_requirements": [b.model_dump(mode="json") for b in s.brace_reqs], "brace_options_documented": [b.model_dump(mode="json") for b in s.brace_cands_doc]})
    near = [{"family": a.row.family, "range_mm": [a.row.od_min_mm, a.row.od_max_mm], "article": a.row.manufacturer_article, "reason": a.reasons[0]} for a in s.clamp_assess
            if a.result.value == "INCOMPATIBLE" and a.row.od_min_mm is not None and a.row.od_min_mm - 6 <= run.outside_diameter_mm <= a.row.od_max_mm + 6]
    _w(out / "compatible_clamps.json", {"query": {"outside_diameter_mm": run.outside_diameter_mm, "material": run.material, "insulation": run.insulation_state, "orientation": "HORIZONTAL", "required_connection": s.pparams.rod_thread},
                                        "counts": {k: sum(1 for a in s.clamp_assess if a.result.value == k) for k in ("COMPATIBLE", "POSSIBLY_COMPATIBLE", "INCOMPATIBLE", "INSUFFICIENT_EVIDENCE")},
                                        "meaning": "COMPATIBLE here means DIMENSIONALLY_COMPATIBLE with documented attributes; it is NOT ENGINEERING_SUITABLE (function, attachment and capacity are not verified)",
                                        "dimensionally_compatible": [a.model_dump(mode="json") for a in s.clamp_assess if a.dimensionally_compatible], "near_misses_rejected_by_exact_range_comparison": near, "selection_trace": s.selection_trace})
    rod = s.bundle.fischer.components["79744"].properties
    brace_plan = bracing_mod.plan_braces(ctx, lay) if s.wh is not None else None
    geoms = [build_pipe_support(ctx, sp.station) for sp in lay.ordered()]
    beam = sorted({c["to"] for g in geoms for c in g.attachment.components if c["to"].startswith("BEAM CLAMP")})
    _w(out / "selected_products.json", {
        "clamp": None if s.clamp is None else s.clamp.model_dump(mode="json"), "clamp_alternatives": [a.model_dump(mode="json") for a in s.clamp_alts], "clamp_selection_rule": "narrowest documented range, centre distance, family, article",
        "rod": {"manufacturer": "fischer", "family": "threaded rod G " + s.pparams.rod_thread, "articles": {"79744": "1 m", "79745": "2 m", "557092": "3 m"}, "thread": rod["thread"].value, "stress_area_mm2": rod["stress_area"].value, "fub_n_per_mm2": rod["ultimate_tensile_strength_fub"].value,
                "application": rod["application"].value, "dahl_lvi": None, "authority": "MANUFACTURER_DOCUMENT", "verification": "MACHINE_EXTRACTED", "note": "no recommended tension load is documented; no Dahl LVI number found for the fischer G rods in the supplied catalogues"},
        "attachments_used": beam, "attachment_strategies": sorted({g.attachment.strategy for g in geoms}), "brace_member": {"status": "NOT_SELECTED", "reason": "no documented brace product, member size or capacity"},
        "geometry_hierarchy": "MANUFACTURER_IFC -> MANUFACTURER_BIM_CAD -> PARAMETRIC_GENERATED -> SIMPLIFIED_PROXY: no manufacturer geometry was obtained; clamp = SIMPLIFIED_PROXY ring (no dimensions printed), rod = parametric cylinder from the documented thread diameter"})
    _w(out / "layout_candidates.json", {"candidates": [c.model_dump(mode="json") for c in s.candidates]})
    _w(out / "design_revisions.json", {"layouts": {k: v.model_dump(mode="json") for k, v in s.layouts.items()}, "revisions": [r.model_dump(mode="json") for r in s.revisions], "unfixable_failures": s.unfixable})
    sups = []
    traces = {}
    for sp in lay.ordered():
        g = build_pipe_support(ctx, sp.station)
        sups.append(sp.model_dump(mode="json") | {"design_object_type": "GRAVITY_SUPPORT", "geometry": g.model_dump(mode="json")})
        traces[sp.support_id] = why_support(ctx, lay, val, sp.support_id, s.revisions, sorted(s.used), brace_plan)
    restraint_objects = []
    if brace_plan is not None:
        for sp in brace_plan.supports:
            restraint_objects.append({"object_id": f"SUP-R-{sp.support_id.split('-')[-1]}", "type": "LATERAL_RESTRAINT" if sp.load.function == "LATERAL_RESTRAINT" else "AXIAL_RESTRAINT", "attached_to_assembly": sp.support_id, "load": sp.load.model_dump(mode="json"),
                                      "selected_brace": None if sp.selected is None else sp.selected.model_dump(mode="json"), "combined_reaction": sp.reaction.model_dump(mode="json"), "candidates_valid": sp.n_valid, "candidates_rejected": sp.n_rejected,
                                      "rejection_summary": sp.rejection_summary, "member": "NOT_SELECTED", "anchors": "NOT_ENGINEERED"})
    open_fn = [f.model_dump(mode="json") for f in s.functions if f.status.value in ("UNRESOLVED", "REVIEW_REQUIRED")]
    _w(out / "final_design.json", {
        "layout_id": lid, "accepted": s.final["accepted"], "status": val.status.value, "engineering_readiness": s.readiness.get("engineering_readiness"), "demo_readiness": s.readiness,
        "statement": s.readiness["engineering_statement"] if s.final["accepted"] else "NO FEASIBLE GRAVITY-SUPPORT LAYOUT: the layout below is the best effort and is NOT a valid design. " + s.readiness["engineering_statement"],
        "design_objects": {"gravity_supports": [x["support_id"] for x in sups], "restraints": [r["object_id"] for r in restraint_objects], "fixed_points": "UNRESOLVED (thermal review)", "guides": "UNRESOLVED (thermal review)", "vertical_riser_supports": "UNRESOLVED_VERTICAL_SUPPORT_DESIGN"},
        "gravity_supports": sups, "restraint_objects": restraint_objects, "support_traces": traces, "unresolved_functions": open_fn,
        "water_hammer_screening": None if s.wh is None else s.wh.model_dump(mode="json"), "bend_loads": [b.model_dump(mode="json") for b in s.bends], "tagged_inputs": s.tagged_inputs_pipe(),
        "feasibility_diagnostics": None if s.feasibility is None else {"infeasible_stretches": s.feasibility.infeasible_stretches, "stations_tested": len(s.feasibility.stations), "feasible": sum(1 for r in s.feasibility.stations if r["ok"])},
        "not_claimed": ["FULLY_ENGINEERED", "code compliance", "member capacity (clamp, rod, fixing, brace): CAPACITY_NOT_VERIFIED", "anchor engineering (NOT_ENGINEERED)", "vertical riser, fixed point, guide and thermal design", "PSK 7304 current-edition compliance (value not available)"]})
    _w(out / "water_hammer.json", None if s.wh is None else s.wh.model_dump(mode="json"))
    _w(out / "restraint_loads.json", {"model": "unbalanced bend force F = dp x A x (d_in - d_out) at every elbow, applied simultaneously; horizontal components assigned to the nearest gravity support of the same design chain (registered DEMO assumptions)",
                                      "bends": [b.model_dump(mode="json") for b in s.bends], "per_support": [] if brace_plan is None else [x.load.model_dump(mode="json") for x in brace_plan.supports],
                                      "unassigned": [] if brace_plan is None else brace_plan.unassigned_bends, "vertical_components": [] if brace_plan is None else brace_plan.vertical_components})
    _w(out / "brace_candidates.json", {"params": ctx.brace_params.model_dump(mode="json") if ctx.brace_params else None,
                                       "per_support": [] if brace_plan is None else [{"support": x.support_id, "load_n": x.load.horizontal_magnitude_n, "selected": x.selected.candidate_id if x.selected else None, "candidates": [c.model_dump(mode="json") for c in x.candidates]} for x in brace_plan.supports]})
    _w(out / "layout_validation.json", {"final": val.model_dump(mode="json"), "all_versions": {k: {"status": v.status.value, "counts": v.counts} for k, v in s.validations.items()}})
    _w(out / "collision_report.json", {"classes": [c.value for c in CollisionClass], "rod": "swept volume radius 5 mm from the clamp interface to the host, sampled every 10 mm plus exact axis-triangle crossing; clamp: proxy ring envelope; brace: line envelope", "per_layout": _collision_report(s)})
    bom = generate_pipe_bom(ctx, lay, brace_plan)
    bom["status"] = "VALID_LAYOUT" if s.final["accepted"] else "PARTIAL_BEST_EFFORT_LAYOUT_NOT_A_VALID_DESIGN"
    _w(out / "bill_of_materials.json", bom)
    g = build_pipe_graph(ctx, s.brief, lay, val, s.revisions, {k: t.model_dump(mode="json") for k, t in s.used.items()}, brace_plan, s.tagged_inputs_pipe())
    _w(out / "evidence_graph.json", graph_to_json(g))
    derived = []
    if s.wh is not None:
        derived.append({"name": "water_hammer_delta_p", "value": s.wh.delta_p_pa, "unit": "Pa", "evidence": "DERIVED_VALUE", "model": s.wh.model})
        derived += [{"name": f"bend_force:{b.bend_uid[-6:]}", "value": b.force_vector_n, "unit": "N", "evidence": "DERIVED_VALUE"} for b in s.bends]
    _w(out / "assumptions_used.json", {"definition": "EXPERIMENTAL_ASSUMPTIONs requested by registry id; none is manufacturer data. Calculated transients and forces are DERIVED_VALUEs, never assumptions.",
                                       "used": {k: t.model_dump(mode="json") for k, t in sorted(s.used.items())}, "not_used": sorted(set(s.pipe_registry) - set(s.used)), "derived_from_them": derived})
    unres = {}
    for c in val.checks:
        if c.status == CheckStatus.UNRESOLVED:
            unres.setdefault(c.check_id, {"check": c.check_id, "instances": 0, "message": c.message, "evidence": c.evidence})["instances"] += 1
    _w(out / "unresolved_decisions.json", {"unresolved_checks": list(unres.values()), "unresolved_load_cases": [c.model_dump(mode="json") for c in (s.loadcases.unresolved() if s.loadcases else [])], "unresolved_functions": open_fn,
                                           "rule_gaps": s.rule_queries, "unfixable_failures": s.unfixable, "no_feasible_layout": None if s.final["accepted"] else (s.feasibility.infeasible_stretches if s.feasibility else "not analysed")})
    m = metrics(s)
    s.metrics = m
    _w(out / "metrics.json", m)
    _w(out / "agent_decisions.json", {"policy": getattr(s, "policy_name", None), "decisions": s.decisions, "tool_calls": s.tool_calls})
    from .replay import write_replay_html

    write_replay_html(s, out / "demo.html")
    (out / "payloads.json").write_text(json.dumps(s.bus.payloads, default=str), encoding="utf-8")
    return {"layout": lid, "accepted": s.final["accepted"], "status": val.status.value, "metrics": m}
