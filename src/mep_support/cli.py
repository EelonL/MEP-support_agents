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


@app.command("check-duct-supports")
def check_duct_supports_command(
    path: Annotated[Path, typer.Argument(help="Local IFC containing duct supports or study candidates.")],
    json_out: Annotated[Path | None, typer.Option("--json", help="Write the R01–R06 result as JSON.")] = None,
    source_hvac: Annotated[Path | None, typer.Option("--source-hvac", help="Original HVAC IFC for source matching.")] = None,
    structural: Annotated[Path | None, typer.Option("--structural", help="Structural IFC for potential host screening.")] = None,
) -> None:
    """Identify physical duct supports and run conservative constructability checks."""
    _check_files([p for p in (path, source_hvac, structural) if p is not None])
    from .supports.checker import check_duct_supports

    payload = json.dumps(check_duct_supports(path, source_hvac=source_hvac, structural=structural),
                         indent=2, ensure_ascii=False)
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(payload + "\n", encoding="utf-8")
    else:
        typer.echo(payload)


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


# ---------------------------------------------------------------------------
# Sprint 2.5: validation against real datasets
# ---------------------------------------------------------------------------
@app.command()
def probe(
    path: Path,
    json_out: Annotated[Path, typer.Option("--json", help="Write raw IFC probe results as JSON.")],
) -> None:
    """Raw IFC data-quality probes (representations, ports, systems, diameter semantics)."""
    _check_files([path])
    import ifcopenshell

    from .research.probes import probe_mep

    data = probe_mep(ifcopenshell.open(str(path)))
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    console.print(f"Probe results written to {json_out}")


@app.command()
def align(
    paths: PathsArg,
    json_out: Annotated[Path, typer.Option("--json", help="Write the coordinate-alignment report.")],
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Compare units, placements, georeference, storeys and bounding boxes of several IFC models (no transform applied)."""
    _check_files(paths)
    from .research.validate import align_models

    report, _ = align_models(paths, cache)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    for pair in report["pairs"]:
        console.print(f"{pair['models'][0]} vs {pair['models'][1]}: [bold]{pair['verdict']}[/bold]")
    console.print(f"Report written to {json_out}")


@app.command()
def hosts(
    mep: Annotated[Path, typer.Option(help="MEP IFC model.")],
    host: Annotated[list[Path], typer.Option(help="Host IFC model(s) (architecture / structure); repeatable.")],
    json_out: Annotated[Path, typer.Option("--json")],
    html: Annotated[Path | None, typer.Option("--html")] = None,
    alignment: Annotated[Path | None, typer.Option(help="coordinate_alignment.json to reference in the report.")] = None,
    samples: Annotated[int, typer.Option(help="Number of horizontal MEP segments to sample.")] = 60,
    seed: Annotated[int, typer.Option()] = 0,
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Geometric host-candidate feasibility for a sample of MEP segments (NOT support design)."""
    _check_files([mep, *host])
    from .research.host_feasibility import FeasibilityConfig
    from .research.validate import host_feasibility

    align_data = json.loads(alignment.read_text(encoding="utf-8")) if alignment else None
    report, meshes = host_feasibility(mep, host, cache, FeasibilityConfig(n_samples=samples, seed=seed), align_data)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    console.print(json.dumps(report["summary"], indent=1))
    if html:
        from .export.host_view import write_host_html

        write_host_html(report, meshes, html)
        console.print(f"HTML written to {html}")


@app.command("evaluate-inference")
def evaluate_inference(
    path: Path,
    json_out: Annotated[Path, typer.Option("--json")],
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Score geometric inference against the IFC's own connectivity (strip ports, infer, compare)."""
    _check_files([path])
    from .research.cache import cached_extraction
    from .research.validate import evaluate_inference_against_ifc

    res = evaluate_inference_against_ifc(cached_extraction(path, cache, path.stem))
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    console.print(json.dumps(res, indent=1))


@app.command("edge-consistency")
def edge_consistency(
    path: Path,
    json_out: Annotated[Path, typer.Option("--json")],
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Check IFC-stated connections against geometry (distance from segment ends / centre-line to the neighbour)."""
    _check_files([path])
    from .research.cache import cached_extraction
    from .research.validate import ifc_edge_consistency

    ex = cached_extraction(path, cache, path.stem)
    res = ifc_edge_consistency(ex, build_topology(ex))
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    console.print(json.dumps(res, indent=1))


# ---------------------------------------------------------------------------
# Sprint 3: manufacturer knowledge layer
# ---------------------------------------------------------------------------
@app.command("catalog-build")
def catalog_build(
    manufacturer: Annotated[str, typer.Option()] = "walraven",
) -> None:
    """Re-run extraction and normalization from the documents listed in the manufacturer manifest."""
    if manufacturer != "walraven":
        raise typer.BadParameter("only the walraven ingestion exists in Sprint 3")
    from .catalog.ingest_walraven import run_all

    root = Path(__file__).resolve().parents[2]
    docs = root / "data" / "manufacturers" / manufacturer / "documents"
    if not docs.exists() or not any(docs.iterdir()):
        console.print(f"[red]No documents in {docs}.[/red] Download them from the URLs in manifest.json (not redistributed).")
        raise typer.Exit(2)
    run_all(root)
    console.print("extracted/ and normalized/ rewritten")


@app.command("catalog-demo")
def catalog_demo(
    ifc: Annotated[Path, typer.Argument(help="MEP IFC (Sprint 3 uses Eng-HVAC).")],
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/manufacturer_sprint3"),
    manufacturer: Annotated[str, typer.Option()] = "walraven",
    per_case: Annotated[int, typer.Option(help="Ducts per demo case.")] = 2,
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Ask the manufacturer layer about representative horizontal ducts; write the Sprint 3 log files."""
    _check_files([ifc])
    from .catalog.outputs import write_outputs
    from .catalog.repository import CatalogRepository
    from .research.cache import cached_extraction

    repo = CatalogRepository(Path(__file__).resolve().parents[2], manufacturer)
    problems = repo.check_integrity()
    if problems:
        for p in problems:
            console.print(f"[red]{p.where}: {p.problem}[/red]")
        raise typer.Exit(1)
    ex = cached_extraction(ifc, cache, ifc.stem)
    console.print(write_outputs(repo, ex.elements, out, per_case))


@app.command("catalog-evidence")
def catalog_evidence(
    ifc: Annotated[Path, typer.Argument(help="MEP IFC (Eng-HVAC).")],
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/manufacturer_sprint35"),
    manufacturer: Annotated[str, typer.Option()] = "walraven",
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
    rebuild: Annotated[bool, typer.Option(help="Re-run extraction/normalization from the local PDFs first.")] = False,
) -> None:
    """Sprint 3.5: evidence matrix, family comparison, calculations, BOM, verification queue, spacing evidence, test cases."""
    _check_files([ifc])
    root = Path(__file__).resolve().parents[2]
    if rebuild:
        from .catalog.ingest_walraven_s35 import run_all35

        run_all35(root)
    from .catalog.outputs35 import run_outputs35
    from .catalog.repository import CatalogRepository
    from .research.cache import cached_extraction

    repo = CatalogRepository(root, manufacturer)
    problems = repo.check_integrity()
    if problems:
        for p in problems:
            console.print(f"[red]{p.where}: {p.problem}[/red]")
        raise typer.Exit(1)
    ex = cached_extraction(ifc, cache, ifc.stem)
    console.print(run_outputs35(repo, ex.elements, out, root))


@app.command("catalog-s36")
def catalog_s36(
    hvac: Annotated[Path, typer.Argument(help="Eng-HVAC IFC.")],
    host: Annotated[list[Path], typer.Option(help="Host IFC model(s) (architecture / structure); repeatable.")],
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/manufacturer_sprint36"),
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
    rebuild: Annotated[bool, typer.Option(help="Re-run the Sprint 3.6 ingestion from the local documents first.")] = False,
) -> None:
    """Sprint 3.6: Finnish HVAC evidence chain (ETS NORD + Fischer + Dahl + spacing guidance) for one real Eng-HVAC duct."""
    _check_files([hvac, *host])
    root = Path(__file__).resolve().parents[2]
    if rebuild:
        from .catalog.ingest_s36 import run_all36

        console.print(run_all36(root))
    from .catalog.outputs36 import run_outputs36
    from .catalog.s36_logic import load_bundle
    from .research.cache import cached_extraction
    from .topology.builder import build_topology

    b = load_bundle(root)
    problems = b.fischer.check_integrity()
    if problems:
        for p in problems:
            console.print(f"[red]{p.where}: {p.problem}[/red]")
        raise typer.Exit(1)
    ex = cached_extraction(hvac, cache, hvac.stem)
    console.print(run_outputs36(b, ex.elements, build_topology(ex), hvac, host, out, cache))


@app.command("design-s4")
def design_s4(
    hvac: Annotated[Path, typer.Argument(help="Eng-HVAC IFC.")],
    host: Annotated[list[Path], typer.Option(help="Host IFC model(s) (architecture / structure); repeatable.")],
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/design_sprint4"),
    cache: Annotated[Path | None, typer.Option(help="Directory for cached extractions.")] = None,
) -> None:
    """Sprint 4: first automated support design for one real Eng-HVAC duct (experimental assumptions are tagged, never presented as source data)."""
    _check_files([hvac, *host])
    root = Path(__file__).resolve().parents[2]
    from .catalog.s36_logic import load_bundle
    from .design.outputs import run_design4
    from .research.cache import cached_extraction
    from .topology.builder import build_topology

    ex = cached_extraction(hvac, cache, hvac.stem)
    console.print(run_design4(load_bundle(root), ex.elements, build_topology(ex), hvac, host, out))


@app.command("design-s5")
def design_s5(
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/design_sprint5"),
    llm: Annotated[bool, typer.Option(help="Use the OpenAI Agents SDK manager (needs OPENAI_API_KEY) instead of the deterministic policy.")] = False,
    quiet: Annotated[bool, typer.Option(help="Do not print the live event stream.")] = False,
) -> None:
    """Sprint 5: run-aware agentic support design for one continuous duct run. Starts from the stored brief; no manual step."""
    root = Path(__file__).resolve().parents[2]
    from .agents.events import EventBus
    from .agents.manager import run_with_policy
    from .agents.policy import DeterministicManagerPolicy
    from .agents.session import DesignSession

    bus = EventBus(None, out / "agent_trace.jsonl")
    if not quiet:
        skip = {"TOOL_CALL_STARTED", "SCENE_UPDATE", "RELOCATION_TRY"}
        bus.subscribe(lambda e: None if e.event_type in skip else console.print(f"[dim]{e.t_rel_s:7.1f}s[/dim] [cyan]{e.actor:20s}[/cyan] {e.message}", highlight=False))
    s = DesignSession(root, bus, out_dir=out)
    if llm:
        from .agents.openai_manager import run_with_openai_manager

        console.print(run_with_openai_manager(s))
    else:
        run_with_policy(s, DeterministicManagerPolicy())
    console.print(s.metrics)


@app.command("demo-s5")
def demo_s5(
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/design_sprint5"),
    port: Annotated[int, typer.Option(help="Local port.")] = 8765,
    no_browser: Annotated[bool, typer.Option(help="Do not open a browser window.")] = False,
) -> None:
    """Sprint 5 live demo: starts the design immediately and serves the real-time view (brief, agent activity, 3D model, status)."""
    root = Path(__file__).resolve().parents[2]
    from .agents.server import serve_live

    serve_live(root, out, port, open_browser=not no_browser)


@app.command("design-s55")
def design_s55(
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/design_sprint55"),
    quiet: Annotated[bool, typer.Option(help="Do not print the live event stream.")] = False,
) -> None:
    """Sprint 5.5: automated pipe-support design reference case (real Eng-MEP pipe run). Rule-based manager, no LLM, no API key."""
    root = Path(__file__).resolve().parents[2]
    from .agents.events import EventBus
    from .agents.manager import run_with_policy
    from .agents.pipe_policy import PipeManagerPolicy
    from .agents.pipe_session import PipeDesignSession

    bus = EventBus(None, out / "agent_trace.jsonl")
    if not quiet:
        skip = {"TOOL_CALL_STARTED", "SCENE_UPDATE", "RELOCATION_TRY"}
        bus.subscribe(lambda e: None if e.event_type in skip else console.print(f"[dim]{e.t_rel_s:7.1f}s[/dim] [cyan]{e.actor:20s}[/cyan] {e.message}", highlight=False))
    s = PipeDesignSession(root, bus, out_dir=out)
    run_with_policy(s, PipeManagerPolicy())
    console.print(s.metrics)


@app.command("demo-s55")
def demo_s55(
    out: Annotated[Path, typer.Option(help="Output directory.")] = Path("outputs/design_sprint55"),
    port: Annotated[int, typer.Option(help="Local port.")] = 8766,
    no_browser: Annotated[bool, typer.Option(help="Do not open a browser window.")] = False,
) -> None:
    """Sprint 5.5 live demo (pipe-support mode): starts the design immediately and serves the real-time view."""
    root = Path(__file__).resolve().parents[2]
    from .agents.server import serve_live_pipe

    serve_live_pipe(root, out, port, open_browser=not no_browser)
