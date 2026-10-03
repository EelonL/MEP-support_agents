"""Plotly 3D diagnostic: sampled MEP centre-lines with their candidate host geometry.

Visualisation only. Shows the sampled segments, the host meshes that were reported as nearest
candidates (semi-transparent), and connectors from the query station to the closest host point.
These are geometric candidates, not supports.
"""

from __future__ import annotations

from pathlib import Path

from ..research.hostgeom import HostMesh

_HOST_COLOURS = {"IfcSlab": "#8c8c8c", "IfcBeam": "#D55E00", "IfcWall": "#56B4E9", "IfcColumn": "#009E73"}
_KEYS = {"slab_above": "IfcSlab", "beam": "IfcBeam", "wall": "IfcWall", "column": "IfcColumn"}


def write_host_html(report: dict, meshes: list[HostMesh], path: str | Path) -> None:
    import plotly.graph_objects as go

    fig = go.Figure()
    wanted = {(h["host_model"], h["host_guid"]) for r in report["samples"] for h in r["hosts"].values()
              if h.get("status") == "OK"}
    by_class: dict[str, list[HostMesh]] = {}
    for m in meshes:
        if (m.model_id, m.guid) in wanted:
            by_class.setdefault(m.host_class, []).append(m)
    for cls, ms in sorted(by_class.items()):
        xs, ys, zs, i, j, k, off = [], [], [], [], [], [], 0
        for m in ms:
            xs += m.verts[:, 0].tolist(); ys += m.verts[:, 1].tolist(); zs += m.verts[:, 2].tolist()
            i += (m.faces[:, 0] + off).tolist(); j += (m.faces[:, 1] + off).tolist(); k += (m.faces[:, 2] + off).tolist()
            off += len(m.verts)
        fig.add_trace(go.Mesh3d(x=xs, y=ys, z=zs, i=i, j=j, k=k, name=f"host candidate: {cls} ({len(ms)})",
                                color=_HOST_COLOURS[cls], opacity=0.25, showlegend=True, hoverinfo="name"))

    lx, ly, lz, lt = [], [], [], []
    for r in report["samples"]:
        c = r["centreline"]
        for pt in (c["start"], c["end"]):
            lx.append(pt[0]); ly.append(pt[1]); lz.append(pt[2])
            lt.append(f"{r['mep_class']} {r['mep_guid']}<br>{r['mep_type_domain']} | {', '.join(r['systems']) or 'no system'}"
                      f"<br>dims {r['dimensions']}")
        lx.append(None); ly.append(None); lz.append(None); lt.append(None)
    fig.add_trace(go.Scatter3d(x=lx, y=ly, z=lz, text=lt, hoverinfo="text", mode="lines", name="sampled MEP segments",
                               line=dict(color="#0072B2", width=8)))

    for key, cls in _KEYS.items():
        x, y, z = [], [], []
        for r in report["samples"]:
            h = r["hosts"].get(key, {})
            if h.get("status") == "OK":
                for pt in (h["station"], h["closest_point"]):
                    x.append(pt[0]); y.append(pt[1]); z.append(pt[2])
                x.append(None); y.append(None); z.append(None)
        if x:
            fig.add_trace(go.Scatter3d(x=x, y=y, z=z, mode="lines", name=f"nearest {key.replace('_', ' ')} (query)",
                                       line=dict(color=_HOST_COLOURS[cls], width=3, dash="dot")))
    fig.update_layout(
        title="Host-candidate feasibility (geometry only - NOT support design)",
        scene=dict(aspectmode="data", xaxis_title="X [m]", yaxis_title="Y [m]", zaxis_title="Z [m]"),
        margin=dict(l=0, r=0, t=40, b=0),
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(path), include_plotlyjs="cdn")
