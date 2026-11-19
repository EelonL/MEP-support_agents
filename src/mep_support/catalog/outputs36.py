"""Sprint 3.6: design case selection and the research log (outputs/manufacturer_sprint36/)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..domain import ElementCategory, GeometryStatus, MepElement
from .applicability import DuctShape, duct_from_element, lookup_duct_mass
from .authority import authority_map_json
from .calculation import SupportMemberSpan
from .models import RuleType
from .s36_logic import (
    CHANNEL_CODE,
    S36Bundle,
    STANDARD_GRAVITY,
    apply_s36_verification,
    assess_gate,
    assess_spacing,
    build_evidence_graph,
    check_fischer_channel,
    classify_duct_system,
    default_mapping,
    experimental_conservative_mapping,
    geometry_evidence,
    graph_json,
    s36_items,
    statement_applicability,
    trace_back,
    write_graph_html,
    write_graphml,
)
from .s36_models import DesignCase, DuctSystem, SystemMatch
from .verification import VerificationLog, build_queue, iter_items

TARGET_SIZE_MM = (400.0, 500.0)


def _w(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ design case
def pick_design_duct(elements: list[MepElement], topo, target=TARGET_SIZE_MM, tol_mm=2.0) -> tuple[MepElement | None, dict]:
    """One well-formed rectangular horizontal duct; prefers 500 x 400 mm; never fabricates a size."""
    g = topo.graph
    comps = sorted(topo.diagnostics.components, key=lambda c: -c.size)
    biggest = None
    if comps:
        import networkx as nx

        simple = nx.Graph(g)
        biggest = max(nx.connected_components(simple), key=len)
    cands = []
    for e in elements:
        d = e.derived
        if e.category != ElementCategory.SEGMENT or d.status != GeometryStatus.OK or d.axis_quality != "HIGH" or d.length is None or d.length.value < 2.0:
            continue
        if abs(d.orientation.value[2]) > 0.0871557:
            continue
        desc = duct_from_element(e)
        if desc.domain != "DUCT" or desc.shape != DuctShape.RECTANGULAR:
            continue
        sz = sorted((desc.width_mm.value, desc.height_mm.value))
        match = abs(sz[0] - target[0]) <= tol_mm and abs(sz[1] - target[1]) <= tol_mm
        deg = len({n for n in g.neighbors(e.uid)}) if e.uid in g else 0
        cands.append(((not match, deg < 2, e.uid not in (biggest or set()), -d.length.value, e.uid), e, match, deg))
    if not cands:
        return None, {"candidates": 0}
    cands.sort(key=lambda t: t[0])
    best = cands[0]
    return best[1], {"candidates": len(cands), "size_match_500x400": best[2], "ifc_degree": best[3], "n_with_size_match": sum(1 for c in cands if c[2])}


def read_system_strings(ifc_path: Path, guid: str, *, ifc_model=None) -> dict:
    import ifcopenshell
    import ifcopenshell.util.element as E

    m = ifc_model if ifc_model is not None else ifcopenshell.open(str(ifc_path))
    el = m.by_guid(guid)
    out = {}
    ps = E.get_psets(el)
    for pset, props in ps.items():
        for k, v in props.items():
            if k != "id" and "system" in "".join(c for c in k.lower() if c.isalnum()):
                out[f"{pset}.{k}"] = v
    out["provenance"] = "IFC property strings (vendor Pset), read directly from the IFC; not an IfcSystem assignment"
    return out


def host_candidates_for(e: MepElement, host_paths: list[Path], cache: Path | None) -> tuple[list[dict], dict]:
    from ..research.host_feasibility import FeasibilityConfig, run_feasibility
    import ifcopenshell

    from ..research.hostgeom import load_hosts as lh

    meshes, summary = [], {}
    for p in host_paths:
        hl = lh(ifcopenshell.open(str(p)), p.stem)
        meshes += hl.meshes
        summary[p.stem] = {"loaded": hl.loaded, "counts": hl.counts}
    rep = run_feasibility([e], meshes, FeasibilityConfig(n_samples=1), summary, None)
    hosts = []
    for key, h in (rep["samples"][0]["hosts"] if rep["samples"] else {}).items():
        if h.get("status") == "OK":
            hosts.append({"kind": key, "host_guid": h["host_guid"], "host_model": h["host_model"], "host_class": h["host_class"], "host_name": h.get("host_name"),
                          "host_storey": h.get("host_storey"), "distance_m": h["distance_m"], "classification": "GEOMETRIC_HOST_CANDIDATE",
                          "statement": "geometric proximity only; not an engineered fixing host"})
    return hosts, rep


def run_context(e: MepElement, topo) -> dict:
    g = topo.graph
    nb = []
    for _, v, d in g.edges(e.uid, data=True):
        nb.append({"uid": v, "ifc_class": g.nodes[v]["ifc_class"], "category": g.nodes[v]["category"], "name": g.nodes[v]["name"][:60], "connection": d["source"]})
    import networkx as nx

    simple = nx.Graph(g)
    cset = nx.node_connected_component(simple, e.uid)
    return {"neighbours": nb, "ifc_known_neighbours": sum(1 for n in nb if n["connection"] != "GEOMETRIC_INFERENCE"), "component_size": len(cset),
            "component_segments": sum(1 for n in cset if g.nodes[n]["category"] == "SEGMENT"), "storey": e.source.storey_name,
            "length_m": e.derived.length.value, "topology_note": "HVAC topology is IFC-port based (no inferred edges); port positions are not available"}


def build_design_case(b: S36Bundle, e: MepElement, topo, hosts: list[dict], hvac_ifc: Path, selection: dict) -> tuple[DesignCase, dict]:
    d = duct_from_element(e)
    sysstr = read_system_strings(hvac_ifc, e.source.guid)
    sys_names = [str(v) for k, v in sysstr.items() if k.endswith("System Name") or k.endswith("System Type")]
    dsys = classify_duct_system(d.shape, sys_names)
    ets = [statement_applicability(s, dsys) for s in b.statements]
    spacing = assess_spacing(b, dsys)
    mapping = default_mapping(b)
    geo = geometry_evidence(b)
    gate = assess_gate(b, spacing, mapping, geo)
    mass = lookup_duct_mass(b.walraven.rules_for(RuleType.DUCT_MASS_PER_LENGTH), d.width_mm.value, d.height_mm.value)
    ch = b.fischer.products["77347"]
    rules = {r.rule_id: r for r in b.fischer.rules}
    fe = {"channel": {"article": "77347", "code": CHANNEL_CODE, "mass_per_length_kg_per_m": ch.component.properties["mass_per_length"].value,
                      "frec_catalogue_n": {"1m": ch.component.properties["frec_1m_catalogue"].value, "2m": ch.component.properties["frec_2m_catalogue"].value,
                                           "3m": ch.component.properties["frec_3m_catalogue"].value}},
          "load_tables": [{"rule": r.rule_id, "status": r.status.value} for r in b.fischer.rules if r.table and r.table.get("profile") == CHANNEL_CODE and r.table.get("load_case", "").startswith("LC")],
          "edition_conflict": rules["fischer.support_member_capacity.fus_41_2_5.edition_conflict"].table["note"],
          "connection_capacity_documented": {pid: rules[f"fischer.connection_capacity.{pid}"].value for pid in ("77409", "559763")},
          "not_documented": [r.rule_id for r in b.fischer.rules if r.status.value == "NOT_DOCUMENTED"]}
    calcs = []
    line_mass = mass.values
    if mass.status.value == "EXACT":
        for mv in mass.values:
            calcs.append({"id": f"duct_line_load:{mv.variant}", "formula": "q = m' x g", "m_kg_per_m": mv.kg_per_m, "g_n_per_kg": STANDARD_GRAVITY, "result_n_per_m": round(mv.kg_per_m * STANDARD_GRAVITY, 2),
                          "authority": {"m'": "MANUFACTURER_DOCUMENT (Walraven duct weight table, cross-manufacturer data)", "g": "physical constant (DERIVED)"},
                          "note": "per-metre load; needs no spacing. Insulation state of the duct is unknown, so both variants are listed."})
        # capability demonstration with explicit experimental inputs
        w = mass.values[0].kg_per_m * STANDARD_GRAVITY * 2.0
        for label, mp in (("default_mapping_unmapped", None), ("experimental_conservative_mapping", experimental_conservative_mapping())):
            c = check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", SupportMemberSpan(value_mm=600.0, reason="EXPERIMENTAL: arbitrary 600 mm channel span"), w, mapping=mp)
            calcs.append({"id": f"capability_demo:{label}", "scope": "CAPABILITY DEMONSTRATION: tributary length 2.0 m and channel span 600 mm are explicit experimental inputs, NOT a spacing and NOT a design",
                          "calculation": c.model_dump(mode="json")})
    dahl = [cr.model_dump(mode="json") for cr in b.crossrefs if cr.manufacturer_product_id in ("77347", "559763")]
    case = DesignCase(
        ifc_guid=e.source.guid, ifc_class=e.source.ifc_class, element_uid=e.uid, name=e.source.name,
        dimensions={"width_mm": d.width_mm.model_dump(mode="json"), "height_mm": d.height_mm.model_dump(mode="json"), "length_m": e.derived.length.value,
                    "orientation": e.derived.orientation.value, "axis_method": e.derived.axis_method, "selection": selection, "insulation": "NOT STATED in the IFC"},
        duct_system=dsys, system=sysstr, run_context=run_context(e, topo), host_candidates=hosts, ets_nord_evidence=ets, spacing_evidence=spacing.model_dump(mode="json"),
        duct_mass=mass.model_dump(mode="json"),
        candidate_support_system={"assembly": b.fischer.assemblies[0].assembly_id, "description": b.fischer.assemblies[0].description, "components": [c.component_id for c in b.fischer.assemblies[0].components][:12],
                                  "undocumented": b.fischer.assemblies[0].undocumented},
        fischer_engineering_evidence=fe, fischer_geometry_evidence=geo, dahl_identities=dahl, load_case_mapping=mapping, calculations=calcs, gate=gate)
    return case, {"spacing": spacing, "mapping": mapping, "geo": geo, "gate": gate, "mass": mass, "dsys": dsys}


# ------------------------------------------------------------------------------------------------ verification queue
def build_queue36(b: S36Bundle, log: VerificationLog | None = None) -> list[dict]:
    items: list[dict] = []
    prio = {"1_support_spacing": 1, "2_channel_capacity": 2, "3_load_case_interpretation": 3, "4_product_identity": 4, "5_channel_dimensions": 5, "6_rod_compatibility": 6}
    decided = log.latest() if log else {}
    for it, tier, why, _ in s36_items(b):
        items.append({"tier": tier, "priority": prio[tier], "why": why, **it.model_dump(mode="json"), "decision": decided.get(it.item_id).decision.value if it.item_id in decided else None})
    for it, target in iter_items(b.fischer):
        s = it.subject
        if s.startswith("rule:fischer.support_member_capacity") and (CHANNEL_CODE.lower().replace(" ", "_").replace("/", "_").replace(",", "_") in s):
            tier, why = "2_channel_capacity", "digitised allowed load of the selected channel (load case" + s[-3:] + ")" if ".lc" in s else "recommended loads / edition conflict of the selected channel"
        elif s.startswith("rule:fischer.support_member_capacity"):
            continue  # other channels are not engineering-critical for the first case
        elif s.startswith("rule:fischer.connection_capacity") or "n_rec" in s or "v_rec" in s:
            tier, why = "2_channel_capacity", "capacity of the rod-to-channel connection element"
        elif ".geometry." in s or "section" in s or "moment" in s or "mass_per_length" in s or "cross_section" in s:
            tier, why = "5_channel_dimensions", "channel dimension / section property"
        elif any(k in s for k in ("thread", "steel_class", "stress_area", "strength", "documented_use", "application")):
            tier, why = "6_rod_compatibility", "rod / nut compatibility or material statement"
        elif any(k in s for k in ("article_row", "load_table_code")):
            tier, why = "4_product_identity", "manufacturer article identity"
        elif "frec" in s:
            tier, why = "2_channel_capacity", "catalogue recommended static load"
        else:
            tier, why = "5_channel_dimensions", "other Fischer property"
        items.append({"tier": tier, "priority": prio[tier], "why": why, **it.model_dump(mode="json"), "decision": decided.get(it.item_id).decision.value if it.item_id in decided else None})
    def sub(x):
        t = x["subject"]
        return 0 if t.startswith("spacing_source:RT 103447") else 1 if t.startswith("spacing_source") else 2 if t.startswith("ets:") else 0 if ("41_2_5" in t or "77347" in t) else 1

    items.sort(key=lambda x: (x["priority"], sub(x), x["subject"]))
    for i, x in enumerate(items, 1):
        x["rank"] = i
    return items


# ------------------------------------------------------------------------------------------------ markdown
def spacing_markdown(b: S36Bundle, spacing, dsys) -> str:
    L = ["# Support-spacing sources (Sprint 3.6)", "", f"Duct under study: rectangular normal ventilation duct ({dsys.value}). Outcome: **{spacing.availability.value}** - usable for placement: **{spacing.usable_for_placement}**.", "",
         spacing.explanation, "", "## Chain of Finnish guidance cards (Rakennustieto metadata, read from the public card pages)", "",
         "`RT 84-10818 / LVI 12-10370` (2004) -> replaced 24.02.2022 by `RT 103428` (published 24.02.2022) -> replaced 31.03.2022 by `RT 103447` *Putkistojen ja kanavien kannatus* (31.03.2022, current).",
         "RT 103447's public table of contents lists `8 ILMANVAIHTOKANAVAT: 8.1 Kannatusvälit, 8.2 Kannatustavat, 8.3 Savunhallintakanavat` and `3.2 Putkisto- ja kanavamattojen painon laskenta`: "
         "the current card contains duct support spacing and duct weight rules. Its content requires login or a licence ('Et ole kirjautunut sisään'), so **the values were not read and are not in the software**.", "",
         "## Sources and what each can give", "", "| source | authority | validity | accessibility | applies to rectangular ventilation duct | numeric value available |", "|---|---|---|---|---|---|"]
    for r in b.spacing_sources:
        L.append(f"| {r.source_id} | {r.authority.value} | {r.validity.value} | {r.accessibility.value} | {r.applies_to_rectangular_ventilation_ducts} | {('%g-%g m' % r.spacing_range_m) if r.spacing_range_m else '-'} |")
    L += ["", "## The only accessible numbers", "",
          "* Two Finnish theses (Ahonen 2021 p.14-15, Turunen 2025 p.23) report **2-2.5 m** for rectangular ducts, insulated or not, citing the 2004 card (RT 84-10818, page 17). It is a secondary report of a superseded card; "
          "Ahonen also notes that the card gives no basis or method for the values. Status in the software: `SECONDARY_REPORT_OF_SUPERSEDED`, not usable for placement.",
          "* ETS NORD's NORDduct manual gives **3 m** (all diameters, from the 2004 card's table 3) - ROUND ducts only. The NORDrect (normal rectangular) catalogues contain **no** spacing statement. "
          "The NORDsmoke-rect installation manual (RDM-028-0722) contains support rules for SMOKE-control ducts only (supports as close to joints as possible, one joint between two supports, hardware, compensators); "
          "its two drawing numbers (2000, 1500) are labels whose meaning the text does not define and are stored as `FIGURE_LABEL`, not as rules.", "",
          "## SFS-EN 12236:2002", "", "*Ventilation for buildings. Ductwork hangers and supports. Requirements for strength.* Its role is **strength requirements** for supports and hangers (loads, safety factors, fixing); "
          "ETS NORD refers to it for the recommended 1.5 safety factor. The public sales page (45 EUR for the standard) was read for metadata only; the standard was not obtained and no spacing is inferred from it.", "",
          "## Consequence", "", "A Fischer-based placement experiment cannot take its spacing from an accessible, current, authoritative source today. Options for the researcher: (1) obtain RT 103447 (licence/purchase) and enter section 8.1 through the "
          "verification workflow as `ENGINEERING_GUIDANCE`; (2) ask ETS NORD which spacing applies to NORDrect; (3) run the next sprint with the 2-2.5 m range only as an explicit `EXPERIMENTAL_INPUT`, labelled as a secondary report of a superseded card.", ""]
    return "\n".join(L)


def run_outputs36(b: S36Bundle, elements: list[MepElement], topo, hvac_ifc: Path, host_paths: list[Path], out: Path, cache: Path | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    e, sel = pick_design_duct(elements, topo)
    if e is None:
        raise RuntimeError("no suitable rectangular horizontal duct in the extraction")
    hosts, hrep = host_candidates_for(e, host_paths, cache)
    case, aux = build_design_case(b, e, topo, hosts, hvac_ifc, sel)
    spacing, mapping, geo, gate = aux["spacing"], aux["mapping"], aux["geo"], aux["gate"]
    _w(out / "design_case.json", case.model_dump(mode="json") | {"host_query": {"note": "geometric query only", "summary": hrep.get("summary")}})
    _w(out / "readiness.json", gate.model_dump(mode="json"))

    g = build_evidence_graph(b, {"duct": {"element_uid": e.uid, "ifc_class": e.source.ifc_class, "name": e.source.name}, "dimensions": {"width_mm": case.dimensions["width_mm"]["value"],
                                                                                                                                        "height_mm": case.dimensions["height_mm"]["value"]},
                                 "duct_system": case.duct_system.value, "host_candidates": hosts, "duct_mass": case.duct_mass}, spacing, gate, mapping, geo)
    write_graphml(g, out / "evidence_graph.graphml")
    _w(out / "evidence_graph.json", graph_json(g) | {"trace_of_decision": trace_back(g, "DECISION:placement_readiness"),
                                                      "blocked_by": json.loads(g.nodes["DECISION:placement_readiness"]["blocked_by"])})
    write_graph_html(g, out / "evidence_graph.html")

    inv = []
    for owner, docs in b.manifests.items():
        for d in docs:
            inv.append({"collection": owner, **d})
    _w(out / "source_inventory.json", inv)
    _w(out / "ets_nord_rules.json", {
        "note": "applicability is evaluated against the design-case duct system; a smoke-control rule never matches normal ventilation",
        "design_case_duct_system": case.duct_system.value,
        "statements": [s.model_dump(mode="json") for s in b.statements],
        "applicability_to_design_case": [a.model_dump(mode="json") for a in case.ets_nord_evidence],
        "applicability_to_other_duct_systems": {ds.value: [statement_applicability(s, ds).model_dump(mode="json") | {"statement": s.statement_id}
                                                         for s in b.statements if s.kind.value == "MAX_SUPPORT_SPACING"]
                                                for ds in (DuctSystem.NORDSMOKE_RECTANGULAR, DuctSystem.NORMAL_VENTILATION_RECTANGULAR, DuctSystem.NORDDUCT_ROUND)}})
    fr = b.fischer
    _w(out / "fischer_products.json", {"products": [p.model_dump(mode="json") for p in fr.products.values()], "components": [c.model_dump(mode="json") for c in fr.components.values()],
                                       "assembly": [a.model_dump(mode="json") for a in fr.assemblies],
                                       "rules_excluding_load_tables": [r.model_dump(mode="json") for r in fr.rules if not (r.table and r.table.get("load_case", "").startswith("LC"))]})
    _w(out / "fischer_load_tables.json", {"load_case_definitions": [d.model_dump(mode="json") for d in b.load_cases], "channels": b.load_tables["channels"], "notes": b.load_tables["notes"],
                                          "edition_conflict": next(r for r in fr.rules if r.rule_id.endswith("edition_conflict")).table,
                                          "catalogue_frec_vs_digitised": next(r for r in fr.rules if r.rule_id.endswith("catalogue_frec_2025")).table})
    _w(out / "fischer_geometry_inventory.json", {"resolution": geo, "manufacturer_cad_obtained": False,
                                                 "datasheet_dimensions_mm": {"section_width": 41, "section_height": 41, "wall_thickness": 2.5, "length_77347": 3000},
                                                 "cad_vs_datasheet_comparison": "not performed: no manufacturer CAD file was obtained (see _cad_portal)"})
    _w(out / "dahl_product_crossrefs.json", {"note": "identity only; Dahl is not an authority for capacity, geometry or load cases", "crossrefs": [c.model_dump(mode="json") for c in b.crossrefs],
                                              "not_found": ["fischer G threaded rod M10 (79744/79745/557092): Dahl lists other rods (Novipro 5021.M10, hot-dip 701363010), no fischer G row",
                                                            "FAW M10 (576593), HK 41/10,5 (547492): no Dahl row in the supplied catalogues"]})
    (out / "support_spacing_sources.md").write_text(spacing_markdown(b, spacing, case.duct_system), encoding="utf-8")
    _w(out / "source_authority_map.json", authority_map_json())
    queue = build_queue36(b, VerificationLog(b.root / "data/manufacturers/fischer/verification/decisions.json"))
    _w(out / "verification_queue.json", {"instructions": "Compare extracted_value with the page of the named document and record VERIFIED / REJECTED / CORRECTED with VerificationLog.record(). "
                                                         "Items are ordered by engineering importance (tier 1 first). Repository items use data/manufacturers/fischer/verification/decisions.json.",
                                         "n_items": len(queue), "items": queue})
    return {"gate": gate.classification.value, "duct": e.uid, "size": [case.dimensions["width_mm"]["value"], case.dimensions["height_mm"]["value"]], "hosts": len(hosts), "queue": len(queue),
            "spacing": spacing.availability.value}
