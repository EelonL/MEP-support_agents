"""Presentation-only Plotly traces from serialized topology."""

from __future__ import annotations

import json


EDGE_STYLE = {
    "IFC_PORT": ("IFC port", "#c4b5fd", "solid"),
    "IFC_CONNECTS_ELEMENTS": ("IFC element link", "#93c5fd", "solid"),
    "GEOMETRIC_INFERENCE": ("Geometric inference", "#fbbf24", "dash"),
    "AMBIGUOUS": ("Ambiguous inference", "#fb7185", "dot"),
}
DOMAIN_COLOR = {"PIPE": "#fb923c", "DUCT": "#22d3ee", "CABLE": "#a3e635", "": "#94a3b8"}


def make_support_figure(design: dict):
    """Show only coordinates emitted by the deterministic segment calculator."""
    import plotly.graph_objects as go

    fig = go.Figure()
    axis = design["duct"]["centreline"]
    start, end = axis["start"], axis["end"]
    fig.add_trace(go.Scatter3d(x=[start[0], end[0]], y=[start[1], end[1]], z=[start[2], end[2]],
                               mode="lines", line={"color": DOMAIN_COLOR["DUCT"], "width": 12}, name="IFC-derived duct axis"))
    for support in design["supports"]:
        if design.get("design_status") == "CANDIDATE_STATIONS_ONLY":
            centre = support["centre"]
            fig.add_trace(go.Scatter3d(x=[centre[0]], y=[centre[1]], z=[centre[2]], mode="markers",
                                       marker={"color": "#f59e0b", "size": 6}, name="Candidate hanger station",
                                       showlegend=support["index"] == 0))
            host = support["host_candidate"]
            if host is not None:
                bottom, top = support["host_ray_start"], host["hit_point"]
                fig.add_trace(go.Scatter3d(x=[bottom[0], top[0]], y=[bottom[1], top[1]], z=[bottom[2], top[2]],
                                           mode="lines", line={"color": "#f59e0b", "width": 3, "dash": "dash"},
                                           name="Geometric host ray", showlegend=support["index"] == 0))
            continue
        rods = support["rods"]
        if len(rods) == 2:
            a, b = rods
            fig.add_trace(go.Scatter3d(x=[a["rod_xy"][0], b["rod_xy"][0]],
                                       y=[a["rod_xy"][1], b["rod_xy"][1]],
                                       z=[a["channel_bottom_z"], b["channel_bottom_z"]],
                                       mode="lines", line={"color": "#22c55e", "width": 8},
                                       name="Experimental channel position", showlegend=support["index"] == 0))
        for rod in rods:
            host = rod.get("host")
            if host is None:
                continue
            hit = host["hit_point"]
            fig.add_trace(go.Scatter3d(x=[rod["rod_xy"][0], hit[0]], y=[rod["rod_xy"][1], hit[1]],
                                       z=[rod["channel_bottom_z"], hit[2]], mode="lines",
                                       line={"color": "#f59e0b", "width": 4}, name="Rod to geometric host candidate",
                                       showlegend=support["index"] == 0 and rod is rods[0]))
    fig.update_layout(margin={"l": 0, "r": 0, "t": 20, "b": 0},
                      scene={"aspectmode": "data", "xaxis_title": "X (m)", "yaxis_title": "Y (m)", "zaxis_title": "Z (m)"})
    return fig


def _bbox_lines(lo: list[float], hi: list[float]) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Presentation outline of a derived, axis-aligned extent; never a solid IFC shape."""
    corners = [(lo[0], lo[1], lo[2]), (hi[0], lo[1], lo[2]), (hi[0], hi[1], lo[2]), (lo[0], hi[1], lo[2]),
               (lo[0], lo[1], hi[2]), (hi[0], lo[1], hi[2]), (hi[0], hi[1], hi[2]), (lo[0], hi[1], hi[2])]
    edges = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
             (0, 4), (1, 5), (2, 6), (3, 7))
    points = [p for a, b in edges for p in (corners[a], corners[b], (None, None, None))]
    return tuple([p[axis] for p in points] for axis in range(3))


def filtered_topology(topology: dict, model: str | None = None, system: str | None = None,
                      domain: str | None = None, edge_source: str | None = None) -> tuple[list[dict], list[dict]]:
    nodes = [n for n in topology["nodes"] if (not model or n.get("model_id") == model)
             and (not system or system in n.get("systems", [])) and (not domain or n.get("domain") == domain)]
    ids = {n["id"] for n in nodes}
    edges = [e for e in topology["edges"] if e["u"] in ids and e["v"] in ids
             and (not edge_source or e["source"] == edge_source)]
    return nodes, edges


def located_issues(topology: dict, nodes: list[dict], rows: list[dict]) -> list[dict]:
    """Use recorded diagnostic positions, falling back to the element reference point."""
    by_id = {node["id"]: node for node in nodes}
    diagnostics = topology["diagnostics"]
    points = []
    for row in rows:
        target = json.loads(row["target"])
        if target[0] != "issue":
            continue
        field, index = target[1:]
        item = diagnostics[field][index]
        uid = item.get("uid")
        node = by_id.get(uid)
        if node is None:
            continue
        xyz = item.get("xyz") or node.get("ref_xyz")
        if xyz is not None:
            points.append({"xyz": xyz, "target": row["target"], "kind": row["kind"], "element": uid})
    return points


def make_figure(nodes: list[dict], edges: list[dict], issue_points: list[dict] | None = None,
                selected_target: str | None = None, elements: dict | None = None):
    import plotly.graph_objects as go

    fig = go.Figure()
    by_id = {n["id"]: n for n in nodes}
    for domain in sorted({n.get("domain", "") for n in nodes}):
        xyz = [[], [], []]
        custom = []
        for node in nodes:
            if node.get("domain", "") != domain or not node.get("start") or not node.get("end"):
                continue
            for point in (node["start"], node["end"]):
                for axis in range(3):
                    xyz[axis].append(point[axis])
                custom.append(json.dumps(["node", node["id"]]))
            for axis in range(3):
                xyz[axis].append(None)
            custom.append(None)
        if custom:
            fig.add_trace(go.Scatter3d(x=xyz[0], y=xyz[1], z=xyz[2], mode="lines",
                                       line={"color": DOMAIN_COLOR.get(domain, DOMAIN_COLOR[""]), "width": 10},
                                       name=f"{domain or 'Unknown'} · derived axis", customdata=custom, hoverinfo="name"))
    # Reference-point markers provide reliable click targets even on thin 3D lines.
    located = [n for n in nodes if n.get("ref_xyz") and n.get("category") != "FITTING"]
    if located:
        fig.add_trace(go.Scatter3d(x=[n["ref_xyz"][0] for n in located], y=[n["ref_xyz"][1] for n in located],
                                   z=[n["ref_xyz"][2] for n in located], mode="markers", name="Elements · click for details",
                                   marker={"size": 5, "symbol": "circle", "color": [DOMAIN_COLOR.get(n.get("domain", ""), DOMAIN_COLOR[""]) for n in located],
                                           "opacity": 0.9},
                                   text=[f"{n.get('name') or n['ifc_class']}<br>{n['id']}" for n in located], hoverinfo="text",
                                   customdata=[json.dumps(["node", n["id"]]) for n in located]))
    fittings = [n for n in nodes if n.get("ref_xyz") and n.get("category") == "FITTING"]
    if fittings:
        fig.add_trace(go.Scatter3d(x=[n["ref_xyz"][0] for n in fittings], y=[n["ref_xyz"][1] for n in fittings],
                                   z=[n["ref_xyz"][2] for n in fittings], mode="markers", name="Fittings · larger circles",
                                   marker={"size": 9, "symbol": "circle", "color": [DOMAIN_COLOR.get(n.get("domain", ""), DOMAIN_COLOR[""]) for n in fittings],
                                           "line": {"color": "#f8fafc", "width": 2}},
                                   text=[f"{n.get('name') or n['ifc_class']}<br>{n['id']}" for n in fittings], hoverinfo="text",
                                   customdata=[json.dumps(["node", n["id"]]) for n in fittings]))
    issue_points = issue_points or []
    selected_issue = next((point for point in issue_points if point["target"] == selected_target), None)
    try:
        selection = json.loads(selected_target) if selected_target else None
    except (TypeError, ValueError):
        selection = None
    selected_uid = selected_issue["element"] if selected_issue else (
        selection[1] if isinstance(selection, list) and len(selection) > 1 and selection[0] == "node" else None)
    chosen = by_id.get(selected_uid) if selected_uid else None
    if chosen and chosen.get("start") and chosen.get("end"):
        a, b = chosen["start"], chosen["end"]
        fig.add_trace(go.Scatter3d(x=[a[0], b[0]], y=[a[1], b[1]], z=[a[2], b[2]], mode="lines",
                                   line={"color": "#facc15", "width": 16}, name="Selected derived axis", showlegend=False,
                                   customdata=[json.dumps(["node", selected_uid])] * 2, hoverinfo="name"))
    derived = (elements or {}).get(selected_uid, {}).get("derived", {}) if selected_uid else {}
    lo, hi = derived.get("bbox_min"), derived.get("bbox_max")
    if lo is not None and hi is not None:
        x, y, z = _bbox_lines(lo["value"], hi["value"])
        fig.add_trace(go.Scatter3d(x=x, y=y, z=z, mode="lines", line={"color": "#facc15", "width": 3, "dash": "dot"},
                                   name="Selected derived extent", showlegend=False, hovertemplate="Derived axis-aligned extent<extra></extra>"))
    for source in EDGE_STYLE:
        xyz = [[], [], []]
        custom = []
        for edge in edges:
            style = "AMBIGUOUS" if edge["source"] == "GEOMETRIC_INFERENCE" and edge.get("ambiguous") else edge["source"]
            if style != source:
                continue
            a, b = by_id[edge["u"]].get("ref_xyz"), by_id[edge["v"]].get("ref_xyz")
            if not a or not b:
                continue
            token = json.dumps(["edge", edge["u"], edge["v"], edge["key"]])
            for point in (a, edge.get("location"), b):
                if point is None:
                    continue
                for axis in range(3):
                    xyz[axis].append(point[axis])
                custom.append(token)
            for axis in range(3):
                xyz[axis].append(None)
            custom.append(None)
        if custom:
            label, color, dash = EDGE_STYLE[source]
            fig.add_trace(go.Scatter3d(x=xyz[0], y=xyz[1], z=xyz[2], mode="lines",
                                       line={"color": color, "width": 4, "dash": dash},
                                       name=label, customdata=custom, hoverinfo="name"))
    if chosen and chosen.get("ref_xyz") and selected_issue is None:
        xyz = chosen["ref_xyz"]
        fig.add_trace(go.Scatter3d(x=[xyz[0]], y=[xyz[1]], z=[xyz[2]], mode="markers", name="Selected element",
                                   marker={"size": 14, "symbol": "circle", "color": "#facc15",
                                           "line": {"color": "#111827", "width": 3}},
                                   customdata=[json.dumps(["node", selected_uid])], hoverinfo="name", showlegend=False))
    for selected, color, size, label in ((False, "#f43f5e", 6, "Issues to review"),
                                          (True, "#facc15", 14, "Selected issue")):
        points = [point for point in issue_points if (point["target"] == selected_target) == selected]
        if points:
            fig.add_trace(go.Scatter3d(
                x=[point["xyz"][0] for point in points], y=[point["xyz"][1] for point in points],
                z=[point["xyz"][2] for point in points], mode="markers", name=label,
                marker={"size": size, "color": color, "symbol": "circle",
                        "line": {"color": "#fff7ed" if not selected else "#111827", "width": 2 if not selected else 3}},
                text=[f"{point['kind']}<br>{point['element']}" for point in points], hoverinfo="text",
                customdata=[point["target"] for point in points]))
    axis = {"backgroundcolor": "#111827", "gridcolor": "#334155", "zerolinecolor": "#475569", "color": "#cbd5e1", "showbackground": True}
    fig.update_layout(margin={"l": 0, "r": 0, "t": 16, "b": 0},
                      scene={"aspectmode": "data", "bgcolor": "#111827", "xaxis": {**axis, "title": "X (m)"},
                             "yaxis": {**axis, "title": "Y (m)"}, "zaxis": {**axis, "title": "Z (m)"},
                             "camera": {"eye": {"x": 1.5, "y": 1.5, "z": 1.1}, "projection": {"type": "orthographic"}}},
                      paper_bgcolor="#111827", font={"color": "#e2e8f0"},
                      legend={"orientation": "h", "y": 1.02, "x": 0, "bgcolor": "#111827cc", "font": {"size": 11}},
                      uirevision="uc1-focus")
    return fig


def issues(topology: dict, visible_ids: set[str]) -> list[dict]:
    diagnostics = topology["diagnostics"]
    rows = []
    for field, label in (("ambiguous_connections", "Ambiguous connection"),
                         ("potential_discontinuities", "Potential discontinuity"),
                         ("dead_ends", "Unmatched end"),
                         ("isolated", "Isolated element")):
        for index, item in enumerate(diagnostics.get(field, [])):
            uid = item.get("uid")
            if uid and uid not in visible_ids:
                continue
            description = item.get("reason") or item.get("name") or item.get("ifc_class") or "Review in details"
            if field == "ambiguous_connections" and item.get("candidates"):
                description = ambiguous_review(item, topology.get("config", {}).get("tolerance_m"))["summary"]
            if "distance_m" in item:
                description = f"{item['distance_m']:.3f} m to {item.get('other_uid', 'another element')}"
            if "slot" in item:
                description = f"{item['slot']} · {description}"
            rows.append({"kind": label, "element": uid or "—", "description": description,
                         "target": json.dumps(["issue", field, index])})
    for uid in diagnostics.get("elements_without_geometry", []):
        if uid in visible_ids:
            rows.append({"kind": "No geometry", "element": uid, "description": "Cannot locate in the 3D view",
                         "target": json.dumps(["node", uid])})
    return rows


def issue_target_from_cell(active: dict | None, rows: list[dict] | None) -> str | None:
    """Resolve a Dash table click by stable row ID, independent of pagination."""
    if not active or not rows:
        return None
    token = active.get("row_id")
    return token if token in {row.get("target") for row in rows} else None


def element_type_label(elements: dict, uid: str) -> str:
    """Show the recorded IFC class and assigned type name, when available."""
    source = elements.get(uid, {}).get("source", {})
    ifc_class, type_name = source.get("ifc_class"), source.get("type_name")
    return " · ".join(value for value in (ifc_class, type_name) if value) or "—"


def ambiguous_review(item: dict, tolerance_m: float | None = None, elements: dict | None = None) -> dict:
    """Compare recorded geometric candidates without assigning a connection."""
    candidates = sorted(item.get("candidates") or [],
                        key=lambda row: (row["distance_m"], row["uid"], row.get("slot", "")))
    if not candidates:
        return {"summary": "No candidate distances recorded · unresolved", "rows": [],
                "threshold_note": "No geometric candidate can be ranked from this record."}
    distances = sorted({candidate["distance_m"] for candidate in candidates})
    rank_by_distance = {distance: rank for rank, distance in enumerate(distances, 1)}
    rows = [{"rank": rank_by_distance[candidate["distance_m"]], "element": candidate["uid"],
             "element_type": element_type_label(elements or {}, candidate["uid"]), "slot": candidate.get("slot") or "—",
             "match": candidate.get("kind") or "—", "distance_mm": round(candidate["distance_m"] * 1000, 6),
             "source": "DERIVED"} for candidate in candidates]
    nearest = candidates[0]["distance_m"]
    if len(candidates) == 1:
        summary = f"1 geometric candidate at {nearest * 1000:.3f} mm · unconfirmed"
        note = "A single geometric candidate is still not an IFC-known connection."
    else:
        second = candidates[1]["distance_m"]
        summary = (f"{len(candidates)} candidates · nearest {nearest * 1000:.3f} mm, "
                   f"next {second * 1000:.3f} mm · unresolved")
        if nearest < second:
            note = (f"For this open point alone, a distance cutoff from {nearest * 1000:.3f} mm "
                    f"to below {second * 1000:.3f} mm would retain only the nearest candidate. "
                    "This does not confirm a connection; changing the global cutoff can affect other points.")
        else:
            note = "The nearest candidates are tied by recorded distance; a distance cutoff cannot separate them."
    if tolerance_m is not None:
        note = f"Current inference tolerance: {tolerance_m * 1000:.3f} mm. " + note
    return {"summary": summary, "rows": rows, "threshold_note": note}
