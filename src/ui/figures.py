"""Presentation-only Plotly traces from serialized topology."""

from __future__ import annotations

import json


EDGE_STYLE = {
    "IFC_PORT": ("IFC port", "#18835b", "solid"),
    "IFC_CONNECTS_ELEMENTS": ("IFC element link", "#176c9a", "solid"),
    "GEOMETRIC_INFERENCE": ("Geometric inference", "#db7b18", "dash"),
    "AMBIGUOUS": ("Ambiguous inference", "#bf3b50", "dot"),
}
DOMAIN_COLOR = {"PIPE": "#2271b2", "DUCT": "#42a6b7", "CABLE": "#9b6dce", "": "#64748b"}


def filtered_topology(topology: dict, model: str | None = None, system: str | None = None,
                      domain: str | None = None, edge_source: str | None = None) -> tuple[list[dict], list[dict]]:
    nodes = [n for n in topology["nodes"] if (not model or n.get("model_id") == model)
             and (not system or system in n.get("systems", [])) and (not domain or n.get("domain") == domain)]
    ids = {n["id"] for n in nodes}
    edges = [e for e in topology["edges"] if e["u"] in ids and e["v"] in ids
             and (not edge_source or e["source"] == edge_source)]
    return nodes, edges


def make_figure(nodes: list[dict], edges: list[dict], selected_uid: str | None = None):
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
                                       line={"color": DOMAIN_COLOR.get(domain, DOMAIN_COLOR[""]), "width": 7},
                                       name=f"{domain or 'Unknown'} segments", customdata=custom, hoverinfo="name"))
    # Reference-point markers provide reliable click targets even on thin 3D lines.
    located = [n for n in nodes if n.get("ref_xyz")]
    if located:
        fig.add_trace(go.Scatter3d(x=[n["ref_xyz"][0] for n in located], y=[n["ref_xyz"][1] for n in located],
                                   z=[n["ref_xyz"][2] for n in located], mode="markers", name="Elements · click for details",
                                   marker={"size": 5, "color": [DOMAIN_COLOR.get(n.get("domain", ""), DOMAIN_COLOR[""]) for n in located]},
                                   text=[f"{n.get('name') or n['ifc_class']}<br>{n['id']}" for n in located], hoverinfo="text",
                                   customdata=[json.dumps(["node", n["id"]]) for n in located]))
    chosen = by_id.get(selected_uid) if selected_uid else None
    if chosen and chosen.get("ref_xyz"):
        xyz = chosen["ref_xyz"]
        fig.add_trace(go.Scatter3d(x=[xyz[0]], y=[xyz[1]], z=[xyz[2]], mode="markers",
                                   marker={"size": 11, "color": "#cf3347", "symbol": "circle-open", "line": {"width": 4}},
                                   name="Selected issue", showlegend=False,
                                   customdata=[json.dumps(["node", selected_uid])]))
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
                                       line={"color": color, "width": 5, "dash": dash},
                                       name=label, customdata=custom, hoverinfo="name"))
    fig.update_layout(margin={"l": 0, "r": 0, "t": 0, "b": 0},
                      scene={"aspectmode": "data", "xaxis_title": "X (m)", "yaxis_title": "Y (m)", "zaxis_title": "Z (m)"},
                      paper_bgcolor="#fff", legend={"orientation": "h", "y": -0.06})
    return fig


def issues(topology: dict, visible_ids: set[str]) -> list[dict]:
    diagnostics = topology["diagnostics"]
    rows = []
    for field, label in (("ambiguous_connections", "Ambiguous connection"),
                         ("potential_discontinuities", "Potential discontinuity"),
                         ("dead_ends", "Open end"), ("isolated", "Isolated element")):
        for index, item in enumerate(diagnostics.get(field, [])):
            uid = item.get("uid")
            if uid and uid not in visible_ids:
                continue
            description = item.get("reason") or item.get("name") or item.get("ifc_class") or "Review in details"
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
