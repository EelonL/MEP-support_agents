"""Plotly 3D debug view of a topology graph (visualisation only; no analysis here).

Reads node/edge attributes already stored on the graph and the diagnostics object.
Needs the optional ``plotly`` dependency (``pip install -e .[viz]``).
"""

from __future__ import annotations

from pathlib import Path

from ..topology.builder import TopologyResult

# Colour-blind-safe-ish categorical palette (Okabe-Ito).
_SEGMENT_COLOURS = {"PIPE": "#0072B2", "DUCT": "#56B4E9", "CABLE": "#E69F00", "": "#7F7F7F"}
_NODE_COLOURS = {
    "FITTING": "#009E73",
    "TERMINAL": "#CC79A7",
    "CONTROLLER": "#D55E00",
    "EQUIPMENT": "#F0E442",
    "SEGMENT": "#0072B2",
}
_EDGE_STYLE = {
    "IFC": ("IFC connection", "#2ca02c", "solid", 4),
    "INFERRED": ("Inferred (geometry)", "#ff7f0e", "dash", 5),
    "AMBIGUOUS": ("Inferred, AMBIGUOUS", "#d62728", "dot", 6),
}


def write_html(result: TopologyResult, path: str | Path, title: str = "MEP topology debug view") -> None:
    import plotly.graph_objects as go

    g = result.graph
    diag = result.diagnostics
    isolated = {r.uid for r in diag.isolated}
    fig = go.Figure()

    # 1. Segment centre-lines, grouped by domain; isolated segments drawn separately.
    groups: dict[tuple[str, bool], dict[str, list]] = {}
    for n, d in g.nodes(data=True):
        if d["category"] != "SEGMENT" or not d["start"] or not d["end"]:
            continue
        key = (d["domain"], n in isolated)
        grp = groups.setdefault(key, {"x": [], "y": [], "z": [], "t": []})
        for pt in (d["start"], d["end"]):
            grp["x"].append(pt[0]); grp["y"].append(pt[1]); grp["z"].append(pt[2])
            grp["t"].append(_hover(n, d))
        for k in ("x", "y", "z", "t"):
            grp[k].append(None)
    for (domain, iso), grp in sorted(groups.items()):
        label = f"{domain or 'unknown-domain'} segment" + (" - ISOLATED" if iso else "")
        fig.add_trace(
            go.Scatter3d(
                x=grp["x"], y=grp["y"], z=grp["z"], mode="lines", name=label, text=grp["t"], hoverinfo="text",
                line=dict(color="#d62728" if iso else _SEGMENT_COLOURS.get(domain, "#7F7F7F"), width=7 if iso else 4),
            )
        )

    # 2. Graph nodes (reference points) per category.
    by_cat: dict[str, dict[str, list]] = {}
    for n, d in g.nodes(data=True):
        if not d["ref_xyz"]:
            continue
        cat = d["category"]
        grp = by_cat.setdefault(cat, {"x": [], "y": [], "z": [], "t": []})
        grp["x"].append(d["ref_xyz"][0]); grp["y"].append(d["ref_xyz"][1]); grp["z"].append(d["ref_xyz"][2])
        grp["t"].append(_hover(n, d))
    for cat, grp in sorted(by_cat.items()):
        fig.add_trace(
            go.Scatter3d(
                x=grp["x"], y=grp["y"], z=grp["z"], mode="markers", name=f"node: {cat.lower()}", text=grp["t"],
                hoverinfo="text", marker=dict(size=3 if cat == "SEGMENT" else 5, color=_NODE_COLOURS.get(cat, "#999")),
                visible="legendonly" if cat == "SEGMENT" else True,
            )
        )

    # 3. Connections, drawn centre -> connection location -> centre.
    edge_groups: dict[str, dict[str, list]] = {}
    for u, v, _, d in g.edges(keys=True, data=True):
        a, b = g.nodes[u]["ref_xyz"], g.nodes[v]["ref_xyz"]
        loc = d.get("location")
        pts = [p for p in (a, loc, b) if p]
        if len(pts) < 2:
            continue
        if d["source"] != "GEOMETRIC_INFERENCE":
            cls = "IFC"
        else:
            cls = "AMBIGUOUS" if d.get("ambiguous") else "INFERRED"
        grp = edge_groups.setdefault(cls, {"x": [], "y": [], "z": [], "t": []})
        text = f"{d['source']} | {u} - {v}" + (
            f"<br>distance {d['distance_m'] * 1000:.1f} mm, tol {d['tolerance_m'] * 1000:.1f} mm, "
            f"confidence {d['confidence']}<br>{d['reason']}" if d["source"] == "GEOMETRIC_INFERENCE" else ""
        )
        for p in pts:
            grp["x"].append(p[0]); grp["y"].append(p[1]); grp["z"].append(p[2]); grp["t"].append(text)
        for k in ("x", "y", "z", "t"):
            grp[k].append(None)
    for cls, grp in edge_groups.items():
        label, colour, dash, width = _EDGE_STYLE[cls]
        fig.add_trace(
            go.Scatter3d(
                x=grp["x"], y=grp["y"], z=grp["z"], mode="lines", name=label, text=grp["t"], hoverinfo="text",
                line=dict(color=colour, width=width, dash=dash),
            )
        )

    # 4. Diagnostics markers.
    _markers(fig, "Dead end (open segment end)", [x.xyz for x in diag.dead_ends], "#d62728", "x", 5)
    _markers(
        fig, "Potential discontinuity", [x.xyz for x in diag.potential_discontinuities], "#9467bd", "diamond", 6,
        [f"gap {x.distance_m * 1000:.0f} mm, angle {x.angle_deg if x.angle_deg is None else round(x.angle_deg, 1)} deg"
         for x in diag.potential_discontinuities],
    )
    _markers(fig, "Ambiguous open point", [x.xyz for x in diag.ambiguous_connections], "#e377c2", "circle-open", 8)

    fig.update_layout(
        title=f"{title} - {diag.node_count} elements, "
        + ", ".join(f"{v} {k}" for k, v in sorted(diag.edge_counts.items())),
        scene=dict(aspectmode="data", xaxis_title="X [m]", yaxis_title="Y [m]", zaxis_title="Z [m]"),
        legend=dict(itemsizing="constant"),
        margin=dict(l=0, r=0, t=40, b=0),
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(path), include_plotlyjs="cdn")


def _markers(fig, name, pts, colour, symbol, size, text=None) -> None:
    import plotly.graph_objects as go

    if not pts:
        return
    fig.add_trace(
        go.Scatter3d(
            x=[p[0] for p in pts], y=[p[1] for p in pts], z=[p[2] for p in pts], mode="markers", name=name,
            text=text, hoverinfo="text" if text else "name",
            marker=dict(size=size, color=colour, symbol=symbol),
        )
    )


def _hover(uid: str, d: dict) -> str:
    return (
        f"{d['ifc_class']} {d['name']}<br>{uid}<br>system: {', '.join(d['systems']) or '-'}"
        f"<br>storey: {d['storey'] or '-'}"
    )
