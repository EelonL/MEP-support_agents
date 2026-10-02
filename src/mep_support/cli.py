"""Command line interface: ``python -m mep_support <command>``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .ifc.extract import extract_model
from .ifc.report import InspectionReport, build_report
from .topology.builder import build_topology
from .topology.config import TopologyConfig
from .topology.summary import summary_text

app = typer.Typer(add_completion=False, no_args_is_help=True, help="MEP support research toolkit (Sprints 0-2).")
console = Console()

PathsArg = Annotated[list[Path], typer.Argument(help="One or more IFC files (see README for where to put them).")]


def _check_files(paths: list[Path]) -> None:
    missing = [p for p in paths if not p.is_file()]
    if missing:
        for p in missing:
            console.print(f"[red]IFC file not found:[/red] {p}")
        console.print(
            "Place the model in [bold]data/ifc/[/bold] (see README.md, 'Input IFC'). "
            "No file is downloaded automatically."
        )
        raise typer.Exit(2)


def _model_ids(paths: list[Path]) -> list[str]:
    ids: list[str] = []
    for p in paths:
        base, k = p.stem, 2
        mid = base
        while mid in ids:
            mid, k = f"{base}_{k}", k + 1
        ids.append(mid)
    return ids


def _extract_all(paths: list[Path], geometry: bool = True):
    results = []
    for path, mid in zip(paths, _model_ids(paths)):
        with console.status(f"Extracting {path.name} ..."):
            results.append(extract_model(path, mid, compute_geometry=geometry))
    return results


@app.command()
def inspect(
    paths: PathsArg,
    json_out: Annotated[Path | None, typer.Option("--json", help="Write the full report as JSON.")] = None,
    no_geometry: Annotated[bool, typer.Option("--no-geometry", help="Skip geometry (fast, counts only).")] = False,
) -> None:
    """Inspect IFC file(s): schema, element/class counts, systems, storeys, missing data, geometry failures."""
    _check_files(paths)
    reports = [build_report(r) for r in _extract_all(paths, geometry=not no_geometry)]
    for rep in reports:
        _print_report(rep)
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = reports[0].model_dump(mode="json") if len(reports) == 1 else [r.model_dump(mode="json") for r in reports]
        json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        console.print(f"JSON report written to {json_out}")


@app.command()
def topology(
    paths: PathsArg,
    json_out: Annotated[Path | None, typer.Option("--json", help="Write graph + diagnostics as JSON.")] = None,
    graphml: Annotated[Path | None, typer.Option("--graphml", help="Write the graph as GraphML.")] = None,
    html: Annotated[Path | None, typer.Option("--html", help="Write a Plotly 3D debug view (needs plotly).")] = None,
    tolerance: Annotated[float, typer.Option(help="Geometric inference tolerance [m].")] = TopologyConfig().tolerance_m,
    port_match: Annotated[float, typer.Option(help="Port-to-segment-end match distance [m].")] = TopologyConfig().port_match_m,
    gap_radius: Annotated[float, typer.Option(help="Search radius for potential discontinuities [m].")] = TopologyConfig().gap_search_radius_m,
    t_branches: Annotated[bool, typer.Option(help="Infer segment-end-to-segment-interior connections.")] = True,
    aabb: Annotated[bool, typer.Option(help="Infer connections to port-less elements by bounding box.")] = True,
) -> None:
    """Build the MEP network graph, print diagnostics, and optionally export it."""
    _check_files(paths)
    if len(paths) > 1:
        console.print(
            "[yellow]Warning:[/yellow] several files are merged assuming they already share one coordinate system; "
            "no registration is performed."
        )
    results = _extract_all(paths)
    cfg = TopologyConfig(
        tolerance_m=tolerance,
        port_match_m=port_match,
        gap_search_radius_m=gap_radius,
        infer_t_branches=t_branches,
        infer_aabb=aabb,
    )
    topo = build_topology(results, cfg)
    console.print(summary_text(topo))

    from .topology import io as topo_io

    if json_out:
        topo_io.write_json(topo, json_out)
        console.print(f"JSON written to {json_out}")
    if graphml:
        topo_io.write_graphml(topo, graphml)
        console.print(f"GraphML written to {graphml}")
    if html:
        try:
            from .export.plotly_view import write_html

            write_html(topo, html)
        except ImportError:
            console.print("[red]plotly is not installed.[/red] Run: pip install -e .[viz]")
            raise typer.Exit(1)
        console.print(f"HTML view written to {html}")


# ---------------------------------------------------------------------------
def _kv_table(title: str, data: dict, key_header: str = "Class") -> Table:
    t = Table(title=title, title_justify="left")
    t.add_column(key_header)
    t.add_column("Count", justify="right")
    for k, v in data.items():
        t.add_row(k, str(v))
    return t


def _print_report(r: InspectionReport) -> None:
    console.rule(f"[bold]{r.model_id}[/bold]  ({r.path})")
    console.print(f"IFC schema: [bold]{r.schema_name}[/bold]")
    console.print(
        f"Length unit: {r.units.length_unit} (x{r.units.scale_to_metre:g} -> m) [{r.units.provenance.value}: {r.units.origin}]"
    )
    console.print(f"Coordinates: {r.coordinate_system}")
    console.print(f"Georeference: {r.georeference.note}")
    console.print(_kv_table("MEP classes (exact IFC class of extracted flow elements)", r.mep_class_counts))
    console.print(_kv_table("MEP categories", r.mep_category_counts, "Category"))
    console.print(_kv_table("Structural classes", r.structural.class_counts))
    console.print(_kv_table("Spatial classes", r.spatial_class_counts))

    st = Table(title="Storeys", title_justify="left")
    for col in ("Name", "Elevation [m]", "MEP elements"):
        st.add_column(col)
    for s in r.storeys:
        st.add_row(s.name or "-", f"{s.elevation_m.value:.3f}" if s.elevation_m else "-", str(s.mep_element_count))
    console.print(st)

    sy = Table(title="Systems", title_justify="left")
    for col in ("Name", "Class", "PredefinedType", "Members"):
        sy.add_column(col)
    for s in r.systems:
        sy.add_row(s.ref.name or "-", s.ref.ifc_class, s.ref.predefined_type or "-", str(s.member_count))
    console.print(sy)

    md = Table(title="Missing data (count of elements lacking the field)", title_justify="left")
    md.add_column("Class")
    md.add_column("Elements", justify="right")
    md.add_column("Missing")
    for row in r.missing_data:
        md.add_row(row.ifc_class, str(row.count), ", ".join(f"{k}={v}" for k, v in row.missing.items()) or "-")
    console.print(md)

    console.print(f"Geometry status: {r.geometry_status_counts}")
    if r.geometry_failures:
        gf = Table(title=f"Geometry extraction failures ({len(r.geometry_failures)}; first 15)", title_justify="left")
        for col in ("Class", "GUID", "Status", "Message"):
            gf.add_column(col)
        for f in r.geometry_failures[:15]:
            gf.add_row(f.ifc_class, f.guid, f.status.value, f.message or "")
        console.print(gf)
    if r.findings:
        console.print("[bold]Findings relevant to support design[/bold]")
        for f in r.findings:
            console.print(f"  - {f}")
