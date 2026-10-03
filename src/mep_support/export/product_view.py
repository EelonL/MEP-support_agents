"""Geometry QA view for manufacturer products (diagnostic, not an application UI).

Shows each resolved product geometry in 3D with its geometry source, a visible warning label for proxies, the key
dimensions, and a table listing every geometry parameter with its engineering source and verification status.
"""

from __future__ import annotations

import html
from pathlib import Path

import numpy as np

from ..catalog.models import GeometrySourceType, ProductGeometry

_COLOURS = {
    GeometrySourceType.MANUFACTURER_IFC.value: "#009E73",
    GeometrySourceType.MANUFACTURER_BIM_CAD.value: "#0072B2",
    GeometrySourceType.PARAMETRIC_GENERATED.value: "#E69F00",
    GeometrySourceType.SIMPLIFIED_PROXY.value: "#999999",
}


def write_product_html(geoms: list[ProductGeometry], names: dict[str, str], path: str | Path) -> None:
    import plotly.graph_objects as go

    fig = go.Figure()
    x_off = 0.0
    rows = []
    for g in geoms:
        v = np.array(g.vertices_mm, float)
        f = np.array(g.faces, int)
        ext = v.max(0) - v.min(0)
        # lay objects out in a row, each centred on its own bounding box; long objects are shown along X
        v = v - (v.max(0) + v.min(0)) / 2
        v[:, 0] += x_off + ext[0] / 2
        st = g.geometry_source.type.value
        fig.add_trace(go.Mesh3d(
            x=v[:, 0], y=v[:, 1], z=v[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2], color=_COLOURS[st], opacity=0.85, flatshading=True,
            name=f"{g.component_id} {st}", showlegend=True, hovertext=g.label, hoverinfo="text"))
        top = v.max(0)[2] + 0.08 * max(ext.max(), 1)
        fig.add_trace(go.Scatter3d(
            x=[x_off + ext[0] / 2], y=[0], z=[top], mode="text", showlegend=False,
            text=[f"{g.component_id}<br>{st}" + ("<br>NOT MANUFACTURING GEOMETRY" if g.geometry_source.non_manufacturing else "")],
            textposition="top center"))
        x_off += ext[0] + 0.25 * max(ext.max(), 1) + 20
        dims = ", ".join(f"{k} = {val:g} mm" for k, val in g.key_dimensions_mm.items())
        prm = "".join(
            f"<tr><td>{html.escape(k)}</td><td>{p.value:g} {p.unit}</td><td>{html.escape(p.source.type.value)}</td>"
            f"<td>{html.escape(p.source.document_id)}{' p.' + str(p.source.page) if p.source.page else ''}"
            f"{' - ' + html.escape(p.source.locator) if p.source.locator else ''}</td>"
            f"<td>{html.escape(p.source.extraction_method.value)} / <b>{html.escape(p.source.verification_status.value)}</b></td></tr>"
            for k, p in g.parameters.items())
        rows.append(
            f"<h3>{html.escape(g.component_id)} - {html.escape(names.get(g.component_id, ''))}</h3>"
            f"<p><b>Geometry source:</b> {st} &nbsp; <b>{html.escape(g.label)}</b><br><b>Key dimensions:</b> {html.escape(dims)}<br>"
            f"<i>{html.escape(g.geometry_source.notes or '')}</i><br><small>generator: {html.escape(g.geometry_source.generator or '-')}</small></p>"
            f"<table><tr><th>parameter</th><th>value</th><th>source type</th><th>document / locator</th><th>extraction / verification</th></tr>{prm}</table>")
    fig.update_layout(scene=dict(aspectmode="data", xaxis_title="mm", yaxis_title="mm", zaxis_title="mm"),
                      margin=dict(l=0, r=0, t=30, b=0), height=520, legend=dict(itemsizing="constant"),
                      title="Manufacturer product geometry QA (geometry source colour-coded)")
    body = fig.to_html(full_html=False, include_plotlyjs="cdn")
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>Product geometry QA</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;max-width:1100px}}table{{border-collapse:collapse;font-size:13px}}
td,th{{border:1px solid #bbb;padding:3px 7px;text-align:left}}.warn{{background:#fff3cd;padding:8px;border:1px solid #e0c36a}}</style></head><body>
<h2>Manufacturer product geometry - QA view</h2>
<p class="warn">Colour = geometry source: green MANUFACTURER_IFC, blue MANUFACTURER_BIM_CAD, orange PARAMETRIC_GENERATED, grey SIMPLIFIED_PROXY.
Grey proxies are bounding envelopes for spatial analysis and must not be used as manufacturing geometry. This is a QA diagnostic,
not the application UI.</p>{body}{''.join(rows)}</body></html>"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc, encoding="utf-8")
