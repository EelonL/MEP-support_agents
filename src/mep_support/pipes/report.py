"""BOM, 'why this support?' trace, evidence graph and demo readiness for the pipe case. All text is assembled from deterministic results."""

from __future__ import annotations

import networkx as nx

from ..runs.support_design import CheckStatus, Layout, LayoutValidationResult
from .design import PipeContext, build_pipe_support, tributary_chain


def _clamp_line(ctx: PipeContext) -> dict:
    r = ctx.clamp.row
    return {"family": r.family, "article": r.manufacturer_article, "lvi_number": r.lvi_number, "pika": r.pika_code, "od_range_mm": [r.od_min_mm, r.od_max_mm], "thread_interface": r.thread_interface, "lining": r.lining.value,
            "page": r.page, "document": r.document_id, "authority": r.authority.value, "scope": ctx.clamp.scope, "engineering_suitability": ctx.clamp.engineering_suitability}


def generate_pipe_bom(ctx: PipeContext, layout: Layout, brace_plan=None) -> dict:
    sups = layout.ordered()
    geoms = [build_pipe_support(ctx, s.station) for s in sups]
    items = []
    c = _clamp_line(ctx)
    items.append({"article": c["article"], "name": f"fischer pipe clamp {c['family']} ({c['od_range_mm'][0]:g}-{c['od_range_mm'][1]:g} mm, {'/'.join(c['thread_interface'])})", "quantity": len(sups), "lvi_number": c["lvi_number"],
                  "evidence": "UNVERIFIED_SOURCE_DATA (catalogue row)", "role": "PRIMARY SUPPORT: clamp", "note": "dimensionally compatible only; capacity not documented"})
    rods: dict[tuple, int] = {}
    for g in geoms:
        for r in g.rods:
            if r.stock_article:
                rods[(r.stock_article, r.stock_length_m)] = rods.get((r.stock_article, r.stock_length_m), 0) + 1
    for (art, ln), n in sorted(rods.items()):
        comp = ctx.bundle_components.get(art) if hasattr(ctx, "bundle_components") else None
        items.append({"article": art, "name": f"fischer threaded rod G {ctx.params.rod_thread} x {int(ln * 1000)} mm", "quantity": n, "lvi_number": None, "evidence": "UNVERIFIED_SOURCE_DATA (fischer VKU rod document)", "role": "SECONDARY SUPPORT: hanger rod",
                      "note": "no Dahl LVI number found in the supplied catalogues for this rod article; cut to length on site (cutting not documented)"})
    strat: dict[str, int] = {}
    beam_rows: dict[str, tuple] = {}
    for g in geoms:
        strat[g.attachment.strategy] = strat.get(g.attachment.strategy, 0) + 1
        for comp in g.attachment.components:
            if comp["to"].startswith("BEAM CLAMP"):
                beam_rows[comp["to"]] = beam_rows.get(comp["to"], (0,))
                beam_rows[comp["to"]] = (beam_rows[comp["to"]][0] + 1,)
    for name, (n,) in sorted(beam_rows.items()):
        items.append({"article": name.split()[3] if len(name.split()) > 3 else None, "name": name, "quantity": n, "lvi_number": name.split("LVI ")[-1].rstrip(")") if "LVI" in name else None, "evidence": "UNVERIFIED_SOURCE_DATA (catalogue row)",
                      "role": "ATTACHMENT: beam clamp", "note": "flange thickness range checked; flange width / capacity not documented"})
    unresolved_fix = sum(1 for g in geoms if g.attachment.strategy != "D_BEAM_ATTACHMENT")
    if unresolved_fix:
        items.append({"article": None, "name": "fixing of the rod to the host (anchor / other) - NOT SELECTED", "quantity": unresolved_fix, "lvi_number": None, "evidence": "NO_EVIDENCE", "role": "ATTACHMENT", "note": "ANCHOR_ENGINEERING_NOT_PERFORMED"})
    if brace_plan is not None:
        for sp in brace_plan.supports:
            b = sp.selected
            items.append({"article": None, "name": f"diagonal brace member for {sp.support_id}: NOT SELECTED" if b else f"brace for {sp.support_id}: no feasible geometry", "quantity": 1 if b else 0, "lvi_number": None, "evidence": "NO_EVIDENCE",
                          "role": "RESTRAINT", "note": (f"geometry {b.length_m:.2f} m at {b.actual_angle_deg:.1f} deg, axial force {b.axial_force_n:.0f} N {b.axial_sense}; no documented brace product, size or capacity" if b else "")})
    return {"layout": layout.layout_id, "supports": len(sups), "attachment_strategies": strat, "items": items, "note": "quantities follow from this layout; the layout may not be a valid design (see layout_validation.json)",
            "dahl_note": "LVI numbers are distributor identities (Dahl catalogue 2025), never capacity or geometry authority"}


def why_support(ctx: PipeContext, layout: Layout, val: LayoutValidationResult, support_id: str, revisions: list, assumptions_used: list[str], brace_plan=None, spacing_note: str = "") -> dict:
    sups = layout.ordered()
    i = next(k for k, s in enumerate(sups) if s.support_id == support_id)
    s = sups[i]
    g = build_pipe_support(ctx, s.station)
    pr, lk, p = ctx.pipe_run, ctx.lookup, ctx.params
    el = ctx.run.element_at(s.station)
    mine = [c for c in val.checks if c.subject.split(":")[0] == support_id]
    prev_x = sups[i - 1].station if i else None
    next_x = sups[i + 1].station if i + 1 < len(sups) else None
    if prev_x is not None and next_x is not None and abs(next_x - prev_x) > 0:
        req = (f"without it the gap {prev_x:.2f} -> {next_x:.2f} m would be {next_x - prev_x:.2f} m, "
               + (f"above the {p.max_spacing_m:g} m gravity-support spacing (from the rule below)" if next_x - prev_x > p.max_spacing_m else f"within {p.max_spacing_m:g} m"))
    else:
        req = f"end support of its design chain (registered overhang {p.max_end_overhang_m:g} m)"
    trib = dict(zip([x.support_id for x in sups], tributary_chain(ctx, [x.station for x in sups])))[support_id]
    plan = None if brace_plan is None else next((x for x in brace_plan.supports if x.support_id == support_id), None)
    rev = [r.model_dump(mode="json") for r in revisions if any(c.support_id == support_id for c in r.changes)]
    rejected_clamps: dict[str, int] = {}
    for a in ctx.clamp_alternatives:
        rejected_clamps["other usable clamp: " + f"{a.row.family} {a.row.manufacturer_article}"] = 1
    return {
        "support_id": support_id, "design_object_type": "GRAVITY_SUPPORT", "station_m": s.station,
        "pipe": {"element_guid": el.guid, "name": el.name, "run_id": pr.run_id, "outside_diameter_mm": pr.outside_diameter_mm, "od_source": pr.outside_diameter_source, "material": pr.material, "material_source": pr.material_source,
                 "orientation": pr.orientation_of_elements[el.uid].value, "system": pr.system_type, "insulation": pr.insulation_state, "insulation_source": pr.insulation_source, "contents": pr.contents},
        "service": None if ctx.service is None else ctx.service.model_dump(mode="json"),
        "rule": None if lk is None else {"status": lk.status, "max_support_spacing_m": lk.max_support_spacing_m, "source": lk.rule.source_document if lk.rule else None, "authority": lk.evidence_class, "edition": lk.rule.source_edition if lk.rule else None,
                                         "relied_on": lk.rule.relied_on_standard if lk.rule else None, "verification": lk.rule.verification_state if lk.rule else None,
                                         "current_standard": None if lk.current_standard is None else {"rule": lk.current_standard.rule_id, "status": lk.current_standard.spacing_status.value}, "reasons": lk.reasons},
        "clamp": _clamp_line(ctx) | {"selection_rule": "narrowest documented range, then centre distance, then family, article", "other_usable_clamps": [f"{a.row.family} {a.row.manufacturer_article} ({a.row.od_min_mm:g}-{a.row.od_max_mm:g} mm)" for a in ctx.clamp_alternatives[:6]]},
        "attachment": g.attachment.model_dump(mode="json") | {"rod_length_m": g.rods[0].length_m, "rod_article": g.rods[0].stock_article, "host": g.rods[0].host, "geometry": "clamp: SIMPLIFIED_PROXY; rod: parametric from the documented diameter; no manufacturer CAD"},
        "decision": {"required_because": req, "origin": s.origin, "desired_station_m": s.desired_station, "relocation": s.relocation, "revisions": rev, "tributary_length_m": round(trib, 3)},
        "restraint": None if plan is None else {"support_object": f"SUP-R-{support_id.split('-')[-1]}", "load": plan.load.model_dump(mode="json"), "selected_brace": None if plan.selected is None else plan.selected.model_dump(mode="json"),
                                                "reaction": plan.reaction.model_dump(mode="json"), "candidates": {"valid": plan.n_valid, "rejected": plan.n_rejected, "why_rejected": plan.rejection_summary}},
        "engineering_evidence": [{"check": c.check_id, "status": c.status.value, "message": c.message, "evidence": c.evidence} for c in mine],
        "assumptions": assumptions_used,
        "unresolved": [{"check": c.check_id, "message": c.message} for c in mine if c.status == CheckStatus.UNRESOLVED]
                      + [{"check": "load_case", "message": f"{c.kind.value}: {c.basis[:120]}"} for c in (ctx.loadcases.unresolved() if ctx.loadcases else [])],
    }


def demo_readiness(ctx: PipeContext, layout: Layout, val: LayoutValidationResult, brace_plan) -> dict:
    """Distinguishes the demo milestones from FULLY_ENGINEERED (never claimed)."""
    geo_ok = val.geometric_status == "NO_FAILURES" and bool(layout.supports)
    loads = ctx.wh is not None and ctx.gravity_line_load_n_per_m is not None
    products = ctx.clamp is not None
    cap_checked = False  # no documented clamp, rod, fixing or brace capacity
    return {
        "GEOMETRICALLY_FEASIBLE": geo_ok,
        "LOADS_DERIVED": {"gravity": ctx.gravity_line_load_n_per_m is not None, "gravity_lower_bound": bool(ctx.gravity_open_cases), "water_hammer_screening": ctx.wh is not None, "bend_restraint_loads": bool(ctx.bends),
                          "all_load_cases": False, "note": "thrust, thermal and other actions remain unresolved"} if loads else False,
        "PRODUCTS_SELECTED": {"clamp": products, "rod": True, "attachment": "beam clamp where documented; fixings unselected", "brace_member": False} if products else False,
        "MEMBER_CAPACITY_CHECKED": cap_checked,
        "ANCHOR_CAPACITY_UNRESOLVED": True,
        "FULLY_ENGINEERED": False,
        "statement": "A demonstration result: geometry and screening loads were derived deterministically; member and anchor capacities were NOT verified, so the design is not FULLY_ENGINEERED.",
    }


def build_pipe_graph(ctx: PipeContext, brief: dict, layout: Layout, val: LayoutValidationResult, revisions: list, used: dict, brace_plan, tagged: list[dict]) -> nx.DiGraph:
    g = nx.DiGraph()
    pr, lk = ctx.pipe_run, ctx.lookup
    g.add_node("BRIEF", type="BRIEF", label=brief["brief_id"])
    g.add_node(pr.run_id, type="PIPE_RUN", label=f"{pr.run_id} {pr.total_length_m:.1f} m {pr.material} OD {pr.outside_diameter_mm}")
    g.add_edge(pr.run_id, "BRIEF", relation="DERIVED_FROM")
    for e in pr.base.elements:
        g.add_node(f"IFC:{e.uid}", type="IFC_ELEMENT", label=f"{e.kind.value} {e.name or ''}"[:50], guid=e.guid)
        g.add_edge(pr.run_id, f"IFC:{e.uid}", relation="DERIVED_FROM")
    g.add_node("OD", type="MEASURED_OD", label=f"OD {pr.outside_diameter_mm} mm", source=pr.outside_diameter_source)
    g.add_edge("OD", f"IFC:{pr.base.seed_uid}", relation="DERIVED_FROM")
    if ctx.service is not None:
        g.add_node("SERVICE", type="SERVICE_CLASSIFICATION", label=f"{ctx.service.medium.value} ({ctx.service.confidence})")
        g.add_edge("SERVICE", f"IFC:{pr.base.seed_uid}", relation="DERIVED_FROM")
    if ctx.loadcases is not None:
        for c in ctx.loadcases.cases:
            g.add_node(f"LC:{c.kind.value}", type="LOAD_CASE", label=f"{c.kind.value} {c.status.value}", status=c.status.value, evidence=c.evidence_class)
            g.add_edge(f"LC:{c.kind.value}", "SERVICE", relation="DERIVED_FROM")
    for f in ctx.functions:
        g.add_node(f.function_id, type="REQUIRED_SUPPORT_FUNCTION", label=f"{f.function.value} {f.status.value} ({f.region_kind})", status=f.status.value)
        for lc in f.load_cases:
            if f"LC:{lc}" in g:
                g.add_edge(f.function_id, f"LC:{lc}", relation="DERIVED_FROM")
    if lk is not None:
        g.add_node("RULE", type="ENGINEERING_RULE", label=f"spacing {lk.max_support_spacing_m} m ({lk.evidence_class})", status=lk.status)
        g.add_edge("RULE", "OD", relation="APPLIES_TO")
        if lk.rule is not None:
            g.add_node(f"DOC:{lk.rule.source_document}", type="SOURCE_DOCUMENT", label=lk.rule.source_document)
            g.add_edge("RULE", f"DOC:{lk.rule.source_document}", relation="SUPPORTED_BY")
        if lk.current_standard is not None:
            g.add_node("PSK7304", type="ENGINEERING_STANDARD", label="PSK 7304 current: " + lk.current_standard.spacing_status.value)
            g.add_edge("RULE", "PSK7304", relation="SUPERSEDES_UNAVAILABLE")
    cl = ctx.clamp.row
    g.add_node("REQ:clamp_size", type="CLAMP_SIZE_REQUIREMENT", label=f"OD {pr.outside_diameter_mm} mm within range")
    g.add_edge("REQ:clamp_size", "OD", relation="DERIVED_FROM")
    g.add_node(f"PRODUCT:{cl.manufacturer_article}", type="MANUFACTURER_PRODUCT", label=f"fischer {cl.family} {cl.manufacturer_article} {cl.od_min_mm:g}-{cl.od_max_mm:g} mm")
    g.add_edge(f"PRODUCT:{cl.manufacturer_article}", "REQ:clamp_size", relation="SATISFIES_DIMENSIONALLY")
    g.add_node(f"DAHL:{cl.lvi_number}", type="DISTRIBUTOR_IDENTITY", label=f"Dahl LVI {cl.lvi_number}")
    g.add_edge(f"DAHL:{cl.lvi_number}", f"PRODUCT:{cl.manufacturer_article}", relation="IDENTIFIES")
    g.add_node(f"DOC:{cl.document_id}", type="SOURCE_DOCUMENT", label=cl.document_id)
    g.add_edge(f"PRODUCT:{cl.manufacturer_article}", f"DOC:{cl.document_id}", relation="SUPPORTED_BY")
    for k, t in used.items():
        g.add_node(f"ASSUMPTION:{k}", type="EXPERIMENTAL_ASSUMPTION", label=k, value=str(t.get("value")))
    if ctx.wh is not None:
        g.add_node("WH", type="DERIVED_VALUE", label=f"water hammer dp {ctx.wh.delta_p_pa / 1000:.1f} kPa ({ctx.wh.model})")
        for i in ctx.wh.inputs:
            if i.evidence == "EXPERIMENTAL_ASSUMPTION":
                for k in used:
                    if t_name(used[k]) == i.name:
                        g.add_edge("WH", f"ASSUMPTION:{k}", relation="USES_ASSUMPTION")
        g.add_edge("WH", "OD", relation="DERIVED_FROM")
    sups = layout.ordered()
    for s in sups:
        sid = s.support_id
        el = ctx.run.element_at(s.station)
        gm = build_pipe_support(ctx, s.station)
        g.add_node(sid, type="GRAVITY_SUPPORT", label=f"{sid} @ {s.station:.2f} m", station=s.station, origin=s.origin)
        g.add_edge(sid, f"IFC:{el.uid}", relation="APPLIES_TO")
        g.add_edge(sid, "RULE", relation="SUPPORTED_BY")
        g.add_edge(sid, f"PRODUCT:{cl.manufacturer_article}", relation="USES_PRODUCT")
        r = gm.rods[0]
        if r.host:
            hid = f"HOST:{r.host['guid']}"
            g.add_node(hid, type="GEOMETRIC_HOST_CANDIDATE", label=f"{r.host['class']} {r.host['name'] or ''}"[:50])
            g.add_edge(sid, hid, relation="HAS_GEOMETRY")
        for c in val.checks:
            if c.subject.split(":")[0] == sid:
                cid = f"CHECK:{c.check_id}:{sid}"
                g.add_node(cid, type="VALIDATION", label=f"{c.check_id} {c.status.value}", status=c.status.value)
                g.add_edge(sid, cid, relation="VALIDATED_BY")
    if brace_plan is not None:
        for sp in brace_plan.supports:
            rid = f"SUP-R-{sp.support_id.split('-')[-1]}"
            g.add_node(rid, type="LATERAL_RESTRAINT", label=f"{rid} brace " + (f"{sp.selected.candidate_id} {sp.selected.axial_force_n:.0f} N" if sp.selected else "NO FEASIBLE BRACE"))
            g.add_edge(rid, sp.support_id, relation="ATTACHED_TO_ASSEMBLY")
            if ctx.wh is not None:
                g.add_edge(rid, "WH", relation="DERIVED_FROM")
            if sp.selected and sp.selected.host:
                hid = f"HOST:{sp.selected.host['guid']}"
                g.add_node(hid, type="GEOMETRIC_HOST_CANDIDATE", label=f"{sp.selected.host['class']} {sp.selected.host['name'] or ''}"[:50])
                g.add_edge(rid, hid, relation="HAS_GEOMETRY")
    for r in revisions:
        g.add_node(r.revision_id, type="REVISION", label=f"{r.revision_id}: " + ", ".join(f"{c.action} {c.support_id}" for c in r.changes))
        for c in r.changes:
            if c.support_id in g:
                g.add_edge(c.support_id, r.revision_id, relation="DERIVED_FROM")
    return g


def t_name(tag) -> str:
    return tag.get("name") if isinstance(tag, dict) else tag.name
