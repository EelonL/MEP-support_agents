"""Quantitative findings (markdown) from pipeline outputs plus raw IFC probes.

Pure reporting: every number is read from ``inspect.json``, ``topology.json`` and ``probe.json``.
Interpretation text is added by hand in the findings file, kept clearly separate from the numbers.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def collect_metrics(out_dir: Path) -> dict:
    insp = _load(out_dir / "inspect.json")
    topo = _load(out_dir / "topology.json")
    probe = _load(out_dir / "probe.json")
    m: dict = {}
    if insp:
        m["schema"] = insp["schema_name"]
        m["unit"] = f"{insp['units']['length_unit']} (x{insp['units']['scale_to_metre']:g} m)"
        m["mep_class_counts"] = insp["mep_class_counts"]
        m["mep_category_counts"] = insp["mep_category_counts"]
        m["geometry_status_counts"] = insp["geometry_status_counts"]
        m["geometry_failures"] = len(insp["geometry_failures"])
        m["low_axis_quality"] = insp["low_axis_quality_count"]
        m["ifc_systems"] = len(insp["systems"])
        miss: Counter = Counter()
        elems = 0
        for row in insp["missing_data"]:
            elems += row["count"]
            for k, v in row["missing"].items():
                miss[k] += v
        m["mep_elements"] = elems
        m["missing"] = dict(miss)
        m["segments"] = insp["mep_category_counts"].get("SEGMENT", 0)
        m["findings_from_tool"] = insp["findings"]
    if topo:
        nodes = {n["id"]: n for n in topo["nodes"]}
        d = topo["diagnostics"]
        m["nodes"] = len(nodes)
        m["domain_counts"] = dict(Counter((n["domain"] or "UNKNOWN") + "/" + n["category"] for n in nodes.values()))
        m["edge_counts"] = d["edge_counts"]
        m["ambiguous_edges"] = sum(1 for e in topo["edges"] if e.get("ambiguous"))
        m["ambiguous_open_points"] = len(d["ambiguous_connections"])
        m["isolated"] = len(d["isolated"])
        m["isolated_segments"] = len(d["isolated_segments"])
        m["components"] = len(d["components"])
        m["components_ifc_only"] = d["components_ifc_only"]
        sizes = sorted((c["size"] for c in d["components"]), reverse=True)
        m["component_sizes_top10"] = sizes[:10]
        m["singleton_components"] = sum(1 for s in sizes if s == 1)
        m["branch_points"] = len(d["branch_points"])
        m["flow_terminals"] = len(d["flow_terminals"])
        m["leaf_nodes"] = len(d["leaf_nodes"])
        m["dead_ends"] = len(d["dead_ends"])
        m["potential_discontinuities"] = len(d["potential_discontinuities"])
        m["rejected_candidates"] = len(d["rejected_candidates"])
        m["elements_without_geometry"] = len(d["elements_without_geometry"])
        m["inference_skipped_unlocated"] = len(d["inference_skipped_unlocated"])
        m["dangling_ifc_references"] = d["dangling_ifc_references"]
        pair: Counter = Counter()
        for e in topo["edges"]:
            a, b = sorted((nodes[e["u"]]["category"], nodes[e["v"]]["category"]))
            pair[f"{a}-{b} [{e['source']}]"] += 1
        m["edges_by_category_pair"] = dict(pair.most_common())
        deg: Counter = Counter()
        for e in topo["edges"]:
            deg[e["u"]] += 1
            deg[e["v"]] += 1
        for cat in ("FITTING", "SEGMENT", "TERMINAL"):
            ids = [i for i, n in nodes.items() if n["category"] == cat]
            m[f"degree0_{cat.lower()}"] = sum(1 for i in ids if deg[i] == 0)
            m[f"n_{cat.lower()}"] = len(ids)
        kinds = Counter(e["kind"] for e in topo["edges"] if e["source"] == "GEOMETRIC_INFERENCE")
        conf = Counter(e["confidence"] for e in topo["edges"] if e["source"] == "GEOMETRIC_INFERENCE")
        m["inferred_kinds"] = dict(kinds)
        m["inferred_confidence"] = dict(conf)
    if probe:
        m["probe"] = probe
    return m


def render_markdown(title: str, metrics: dict, header_notes: str = "") -> str:
    m = metrics
    L = [f"# {title}", "", header_notes, "", "## Quantitative results (generated from the output files)", ""]

    def row(label, value):
        L.append(f"| {label} | {value} |")

    L += ["| Metric | Value |", "|---|---|"]
    for label, key in [
        ("IFC schema", "schema"), ("Length unit", "unit"), ("MEP (flow) elements", "mep_elements"),
        ("Segments (linear)", "segments"), ("Geometry failures", "geometry_failures"),
        ("LOW-quality centre lines", "low_axis_quality"), ("IfcSystem instances", "ifc_systems"),
    ]:
        if key in m:
            row(label, m[key])
    row("Exact IFC classes", m.get("mep_class_counts"))
    row("Categories", m.get("mep_category_counts"))
    row("Domain/category (from class or type)", m.get("domain_counts"))
    row("Geometry status", m.get("geometry_status_counts"))
    row("Missing-data counts (summed over elements)", m.get("missing"))
    if "edge_counts" in m:
        row("Connections by source", m["edge_counts"])
        row("Inferred connection kinds / confidence", f"{m['inferred_kinds']} / {m['inferred_confidence']}")
        row("Ambiguous edges / ambiguous open points", f"{m['ambiguous_edges']} / {m['ambiguous_open_points']}")
        row("Connected components (all edges / IFC-only)", f"{m['components']} / {m['components_ifc_only']}")
        row("Largest components", m["component_sizes_top10"])
        row("Singleton components", m["singleton_components"])
        row("Isolated elements (segments)", f"{m['isolated']} ({m['isolated_segments']})")
        row("Branch points / terminals / leaf elements", f"{m['branch_points']} / {m['flow_terminals']} / {m['leaf_nodes']}")
        row("Dead ends / potential discontinuities / rejected candidates",
            f"{m['dead_ends']} / {m['potential_discontinuities']} / {m['rejected_candidates']}")
        row("Elements without geometry", m["elements_without_geometry"])
        row("Segments skipped (IFC link without port position)", m["inference_skipped_unlocated"])
        row("Dangling IFC references", m["dangling_ifc_references"])
        row("Degree-0 fittings / segments / terminals",
            f"{m['degree0_fitting']}/{m['n_fitting']} / {m['degree0_segment']}/{m['n_segment']} / "
            f"{m['degree0_terminal']}/{m['n_terminal']}")
        row("Edges by category pair", m["edges_by_category_pair"])
    p = m.get("probe")
    if p:
        L += ["", "### Raw IFC facts (independent of the pipeline)", "", "| Fact | Value |", "|---|---|"]
        row("Flow elements (IfcDistributionFlowElement)", p["flow_elements"])
        row("Class -> type entity class (pipe vs duct lives here)", p["class_and_type_class"])
        row("Ports", p["ports"])
        row("Systems / groups / system-like properties", {k: p["systems"][k] for k in (
            "IfcSystem", "IfcDistributionSystem", "IfcGroup", "elements_assigned_to_IfcSystem",
            "elements_with_system_named_property", "system_property_keys")})
        row("Representation identifiers (Axis present?)", p["representation_identifiers"])
        row("Representation item types (top level)", p["representation_item_types"])
        row("Inside IfcMappedItem", p["mapped_item_inner_types"])
        row("Mapped items with non-unit scale", p["mapped_items_with_non_unit_scale"])
        row("Diameter-like segment properties typed as length measure", p["segment_diameter_like_properties_length_typed"])
        row("Diameter-like segment properties typed IfcReal (no unit)", p["segment_diameter_like_properties_untyped_real"])
        row("Diameter semantics (which property x unit equals the profile diameter)", p["diameter_semantics"]["best_matches"])
        L += ["", "## Raw IFC probes", "", "```json", json.dumps({k: v for k, v in p.items()}, indent=1, default=str), "```"]
    if m.get("findings_from_tool"):
        L += ["", "## Findings printed by `inspect`", ""] + [f"- {f}" for f in m["findings_from_tool"]]
    return "\n".join(L) + "\n"
