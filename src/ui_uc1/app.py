"""Focused BIM4LCA case viewer; engineering values come from the deterministic core."""

from __future__ import annotations

import json
import io
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from time import perf_counter

from dash import Dash, Input, Output, State, dash_table, dcc, html, no_update

from .bim4lca import ensure_case_files
from .cache import cache_path, read_cache, write_cache
from .data import analyse_case, available_ifcs, element_for_study, resolve_ifcs
from .figures import (ambiguous_review, element_type_label, issue_target_from_cell, issues,
                      located_issues, make_figure, make_support_figure)
from .focus import case_topology, duct_choices
from .sprint4 import load_sprint4
from .design_case import design_case_area, design_case_segment
from .area_export import export_area_study_zip
from .ifc_export import export_study_ifc
from .scene_mesh import CASES, build_scene_payload
from .visual_mesh import tessellate


def _box(title: str, value: object) -> html.Div:
    return html.Div([html.Span(title), html.Strong(str(value))], className="stat")


def _pretty(value: object) -> html.Pre:
    return html.Pre(json.dumps(value, ensure_ascii=False, indent=2), className="detail-json")


def _sprint4_view() -> html.Div:
    artifacts = load_sprint4()
    if artifacts is None:
        return html.Section([
            html.H2("Sprint 4 · Medical Clinic duct segment"),
            html.P("Saved Sprint 4 artifacts are unavailable under outputs/design_sprint4/."),
        ], className="card")

    design = artifacts["design"]
    assumptions = artifacts["assumptions_register"]
    duct = design["duct"]
    gate = design["sprint36_evidence_gate"]
    supports = design["supports"]
    input_rows = design["tagged_inputs"]
    bom = artifacts["bill_of_materials"]
    return html.Div([
        html.Section([
            html.H2("Sprint 4 · first automated duct segment design"),
            html.P("Saved research demonstration: Medical Clinic, Second Floor. This is a different IFC model and duct from the BIM4LCA UC1 viewer."),
            html.P(f"{duct['name']} · {duct['width_mm']:g} × {duct['height_mm']:g} mm · {duct['length_m']:g} m"),
            html.Div([
                _box("Design status", design["design_status"]),
                _box("Evidence gate", gate["classification"]),
                _box("Candidate supports", len(supports)),
            ], className="stats"),
            html.P("No claim is made that the output is a code-compliant design. This is a generated, unverified research result; no structural fixing or anchor capacity is established.", className="result-banner failed"),
            html.P(gate["statement"]),
            html.P("Evidence blockers: " + ", ".join(gate["blockers"])),
        ], className="card"),
        html.Section([
            html.H2("Layout and checks"),
            html.P("Stations and checks below come from the saved design. Host hits are geometric candidates; rod tension capacity and rod-path clashes were not checked."),
            dash_table.DataTable(
                columns=[{"name": "Support", "id": "support"}, {"name": "Station (m)", "id": "station_m"},
                         {"name": "Status", "id": "status"}, {"name": "Channel check", "id": "channel"},
                         {"name": "Rod check", "id": "rod"}],
                data=[{"support": s["index"] + 1, "station_m": s["station_m"], "status": s["status"],
                       "channel": s["channel_check"]["status"], "rod": s["rod_check"]["status"]} for s in supports],
                style_table={"overflowX": "auto"}, style_cell={"textAlign": "left"},
            ),
            html.Details([html.Summary("Full support records, including loads, capacity checks and host candidates"), _pretty(supports)]),
        ], className="card"),
        html.Section([
            html.H2("Evidence and assumptions"),
            html.P("Evidence classes are shown as recorded. No input is marked VERIFIED_SOURCE_DATA."),
            dash_table.DataTable(
                columns=[{"name": "Input", "id": "name"}, {"name": "Value", "id": "value"},
                         {"name": "Unit", "id": "unit"}, {"name": "Evidence", "id": "evidence"}],
                data=[{"name": row["name"], "value": str(row["value"]) if row["value"] is not None else "Missing",
                       "unit": row["unit"] or "", "evidence": row["evidence"]} for row in input_rows],
                style_table={"overflowX": "auto"}, style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"},
            ),
            html.Details([html.Summary("Full assumption register and source details"), _pretty(assumptions)]),
        ], className="card"),
        html.Section([
            html.H2("Bill of materials for the experimental layout"),
            html.P(bom["note"]),
            dash_table.DataTable(
                columns=[{"name": "Article", "id": "article"}, {"name": "Product", "id": "name"},
                         {"name": "Quantity", "id": "quantity"}, {"name": "Evidence", "id": "evidence"}],
                data=bom["items"], style_table={"overflowX": "auto"}, style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"},
            ),
            html.Details([html.Summary("Full BOM records"), _pretty(bom)]),
        ], className="card"),
    ])


def _bim4lca_design_view(result: dict) -> html.Div:
    if result["status"] == "BLOCKED":
        return html.Div([
            html.H3("Design blocked"),
            html.Ul([html.Li(reason) for reason in result["reasons"]]),
            html.Details([html.Summary("Full readiness record"), _pretty(result)]),
        ], className="result-banner failed")
    design = result["design"]
    gate = design["sprint36_evidence_gate"]
    return html.Div([
        html.H3(design["duct"]["name"] or design["duct"]["element_uid"]),
        html.Div([
            _box("Study status", result["status"]),
            _box("Layout status", design["design_status"]),
            _box("Evidence gate", gate["classification"]),
            _box("Candidate supports", design["n_supports"]),
        ], className="stats"),
        html.P("No claim is made that the output is a code-compliant design. This layout is experimental and unresolved.", className="result-banner failed"),
        html.P("Evidence blockers: " + ", ".join(gate["blockers"])),
        html.P(f"Same-IFC host geometry loaded: {result['hosts_with_geometry']}"),
        dcc.Graph(figure=make_support_figure(design), config={"displaylogo": False, "scrollZoom": True},
                  style={"height": "min(65vh, 650px)", "minHeight": "420px"}),
        html.H3("Candidate layout"),
        dash_table.DataTable(
            id="study-supports",
            row_selectable="multi", selected_rows=list(range(len(design["supports"]))),
            columns=[{"name": "Support", "id": "support"}, {"name": "Station (m)", "id": "station_m"},
                     {"name": "Status", "id": "status"}, {"name": "Host candidates", "id": "hosts"},
                     {"name": "Study host gap (m)", "id": "host_gap_m"},
                     {"name": "Channel check", "id": "channel"}, {"name": "Rod check", "id": "rod"}],
            data=[{"support": s["index"] + 1, "station_m": s["station_m"], "status": s["status"],
                   "hosts": (sum(r["host"] is not None for r in s["rods"])
                             if s["rods"] else int(s.get("host_candidate") is not None)),
                   "host_gap_m": (round(s["host_candidate"]["hit_point"][2] - s["host_ray_start"][2], 4)
                                  if s.get("host_candidate") and s.get("host_ray_start") else None),
                   "channel": s["channel_check"]["status"], "rod": s["rod_check"]["status"]}
                  for s in design["supports"]], style_table={"overflowX": "auto"}, style_cell={"textAlign": "left"}),
        html.Button("Export selected to IFC", id="study-export", className="primary"),
        html.Div(id="study-export-status", role="alert"),
        dcc.Dropdown(id="study-structural-file",
                     options=[{"label": name, "value": name} for name in available_ifcs()],
                     placeholder="Aligned structural IFC (optional)"),
        dcc.Textarea(id="study-detail-json", placeholder='Selected details by support number, for example {"1": {...}}',
                     style={"width": "100%", "minHeight": "90px"}),
        dcc.Checklist(id="study-preview-mode", options=[{"label": "Schematic preview rods for round clamps (unverified)", "value": "enabled"}], value=["enabled"]),
        html.Div([
            html.Label("Schematic rod length (m; 1.0 m assumption, blank uses overhead slab/beam hit)", htmlFor="study-preview-rod-length"),
            dcc.Input(id="study-preview-rod-length", type="number", min=0, step="any", value=1.0),
            html.Label("Preview rod diameter (mm; M8-sized example)", htmlFor="study-preview-rod-diameter"),
            dcc.Input(id="study-preview-rod-diameter", type="number", min=0, step="any", value=8),
        ]),
        html.P("8 mm is a prefilled visualization assumption. M8 and M10 are both offered for some round-duct clamps; select and check the actual hanger, rod and fixing separately.", className="note"),
        html.P("Select support rows above. The IFC includes the selected duct geometry. Round stations with a verified circular section export schematic clamp assemblies. With a blank length override, preview rods extend from the clamp to each measured overhead slab or beam candidate, using the aligned structural IFC first when supplied. The table shows the study's same-IFC gap from the duct top; the exported rod starts above the clamp band and may use a different structural hit. If no overhead candidate exists, enter a length override. A geometric hit does not verify a fixing. Stations without a verified section remain annotations. Fixing geometry requires a selected detail and aligned structural model. R03 remains REVIEW until the full load path, fixing suitability, and access are verified."),
        html.H3("Unresolved checks"),
        html.Ul([html.Li(note) for note in result["validation_notes"]]),
        html.H3("Tagged inputs"),
        dash_table.DataTable(
            columns=[{"name": "Input", "id": "name"}, {"name": "Value", "id": "value"},
                     {"name": "Unit", "id": "unit"}, {"name": "Evidence", "id": "evidence"}],
            data=[{"name": row["name"], "value": str(row["value"]) if row["value"] is not None else "Missing",
                   "unit": row["unit"] or "", "evidence": row["evidence"]} for row in design["tagged_inputs"]],
            style_table={"overflowX": "auto"}, style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"}),
        html.H3("Bill of materials" if design["bill_of_materials"] else "No hardware or bill of materials selected"),
        dash_table.DataTable(
            columns=[{"name": "Article", "id": "article"}, {"name": "Product", "id": "name"},
                     {"name": "Quantity", "id": "quantity"}, {"name": "Evidence", "id": "evidence"}],
            data=design["bill_of_materials"], style_table={"overflowX": "auto"},
            style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"}),
        html.Details([html.Summary("Full design, assumptions, provenance and BOM"), _pretty(design)]),
    ])


def _bim4lca_area_view(area: dict) -> html.Div:
    rows = area["results"]
    return html.Div([
        html.H3("Area support study"),
        html.Div([_box("Duct segments", area["duct_count"]),
                  _box("Studies completed", area["studied_count"]),
                  _box("Blocked or failed", area["blocked_count"]),
                  _box("Study time", f"{area.get('duration_seconds', 0):.1f} s"),
                  _box("Candidate supports", sum(r.get("design", {}).get("n_supports", 0) for r in rows))],
                 className="stats"),
        html.P("Each segment is studied independently. Supports across fittings and neighbouring segments are not designed. Results remain unverified.",
               className="result-banner failed"),
        dash_table.DataTable(
            columns=[{"name": "Element UID", "id": "uid"}, {"name": "Status", "id": "status"},
                     {"name": "Supports", "id": "supports"}, {"name": "Time (s)", "id": "seconds"},
                     {"name": "Reason", "id": "reason"}],
            data=[{"uid": r.get("element_uid"), "status": r["status"],
                   "supports": r.get("design", {}).get("n_supports", 0),
                   "seconds": area.get("segment_durations", [{}] * len(rows))[i].get("seconds"),
                   "reason": "; ".join(r.get("reasons", []))} for i, r in enumerate(rows)],
            page_size=15, style_table={"overflowX": "auto"},
            style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"}),
        dash_table.DataTable(id="study-supports", data=[], selected_rows=[], style_table={"display": "none"}),
        html.Button("Export all area supports", id="study-export", className="primary",
                    disabled=area["studied_count"] == 0),
        html.Div(id="study-export-status", role="alert"),
        dcc.Dropdown(id="study-structural-file",
                     options=[{"label": name, "value": name} for name in available_ifcs()],
                     placeholder="Aligned structural IFC (optional)"),
        dcc.Textarea(id="study-detail-json",
                     placeholder='Optional details by element UID and support number: {"model:guid": {"1": {...}}}',
                     style={"width": "100%", "minHeight": "90px"}),
        dcc.Checklist(id="study-preview-mode", options=[{"label": "Schematic preview rods for round clamps (unverified)",
                                                        "value": "enabled"}], value=["enabled"]),
        html.Div([
            html.Label("Schematic rod length (m; 1.0 m assumption, blank uses overhead slab/beam hit)",
                       htmlFor="study-preview-rod-length"),
            dcc.Input(id="study-preview-rod-length", type="number", min=0, step="any", value=1.0),
            html.Label("Preview rod diameter (mm; M8-sized example)", htmlFor="study-preview-rod-diameter"),
            dcc.Input(id="study-preview-rod-diameter", type="number", min=0, step="any", value=8),
        ]),
        html.P("The ZIP has one IFC per completed segment and a manifest for every segment. Each IFC includes its source duct and all support candidates. Schematic 1 m, 8 mm rods are on by default for round clamps; their free ends and dimensions are unverified assumptions, with no fixing implied.", className="note"),
    ])


def create_app() -> Dash:
    app = Dash(__name__, title="BIM4LCA · UC1", assets_folder=str(Path(__file__).parent / "assets"),
               suppress_callback_exceptions=True)
    # Dash's asset URLs include a modification-time query parameter, so a long
    # cache lifetime is safe: editing an asset produces a new URL.
    app.server.config["SEND_FILE_MAX_AGE_DEFAULT"] = timedelta(days=365)
    progress_state = {"message": "Starting BIM4LCA case load…"}
    load_state = {"future": None}
    design_state = {"future": None, "last_click": 0, "last_area_click": 0,
                    "message": "Preparing the BIM4LCA case; select a duct segment when loading finishes."}
    design_caches = {"host_cache": {}, "host_index_cache": {}, "bundle_cache": {},
                     "ifc_cache": {}, "probe_cache": {}}

    def report(message: str) -> None:
        progress_state["message"] = message
        print(f"[BIM4LCA UC1] {message}", flush=True)

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bim4lca-uc1")

    def load_case():
        files = ensure_case_files(report)
        result = analyse_case(files, report)
        return files, result

    def log_failure(done):
        error = done.exception()
        if error is not None:
            print("[BIM4LCA UC1] Background case loading failed:", flush=True)
            traceback.print_exception(error)

    def _analysis() -> dict | None:
        future = load_state["future"]
        if future is None:
            return None
        if not future.done():
            return None
        try:
            return future.result()[1]
        except Exception:
            return None

    def _status() -> str:
        future = load_state["future"]
        if future is None:
            return progress_state["message"]
        if not future.done():
            return progress_state["message"]
        try:
            files, result = future.result()
            duct, _ = case_topology(result, "duct")
            duct_segments = sum(n.get("ifc_class") == "IfcDuctSegment" for n in duct)
            duct_fittings = len(duct) - duct_segments
            source = "completed analysis cache" if result["cache_stats"].get("analysis_hit") else "analysed IFC"
            scoped = result["cache_stats"].get("influence_elements")
            measured = result["cache_stats"].get("floor_elements")
            scope = f" · {scoped}/{measured} floor elements in influence range" if measured is not None else ""
            return (f"Model ready · {duct_segments} target segments · {duct_fittings} related fittings · "
                    f"{source} in {result['cache_stats']['seconds']:.1f} s{scope}")
        except Exception as exc:
            return f"BIM4LCA processing failed: {exc}"

    @app.server.get("/uc1/meshes/<case>")
    def serve_meshes(case: str):
        from flask import jsonify, request, send_file

        if case not in CASES:
            return jsonify({"error": "Unknown case"}), 404
        analysis = _analysis()
        if analysis is None:
            return jsonify({"error": "BIM4LCA analysis is not ready"}), 503
        for path, mtime_ns, size in analysis["file_states"]:
            candidate = Path(path)
            if not candidate.is_file() or (candidate.stat().st_mtime_ns, candidate.stat().st_size) != (mtime_ns, size):
                return jsonify({"error": "An IFC file changed after analysis; reload the BIM4LCA case"}), 409
        started = perf_counter()
        cache_source = "disk"
        entry = cache_path("scene", analysis["file_states"], case=case)
        if not entry.is_file():
            cache_source = "computed"
            try:
                payload = build_scene_payload(analysis, case)
            except Exception:
                app.server.logger.exception("BIM4LCA mesh extraction failed")
                return jsonify({"error": "IFC mesh extraction failed; inspect the server log"}), 500
            try:
                write_cache(entry, payload)
            except OSError as exc:
                app.server.logger.warning("BIM4LCA scene cache write skipped: %s", exc)
            del payload
        elif entry.stat().st_size == 0:
            entry.unlink(missing_ok=True)
            return jsonify({"error": "Cached IFC scene is empty; reload the BIM4LCA case"}), 500
        app.server.logger.info("BIM4LCA scene %s: %s in %.1f s", case, cache_source, perf_counter() - started)
        if request.accept_encodings["gzip"] > 0 and entry.is_file():
            # Stream the compressed cache file instead of allocating a second,
            # potentially multi-hundred-megabyte bytes object for the response.
            response = send_file(entry, mimetype="application/json", conditional=False)
            response.headers["Content-Encoding"] = "gzip"
        else:
            payload = read_cache(entry)
            if payload is None:
                return jsonify({"error": "Cached IFC scene could not be read; reload the BIM4LCA case"}), 500
            response = jsonify(payload)
        response.headers["Vary"] = "Accept-Encoding"
        response.headers["X-UC1-Cache"] = cache_source
        response.headers["X-UC1-Seconds"] = f"{perf_counter() - started:.1f}"
        response.headers["X-UC1-Bytes"] = str(response.calculate_content_length() or 0)
        return response

    app.layout = html.Div([
        dcc.Interval(id="case-poll", interval=2000, n_intervals=0),
        dcc.Interval(id="design-poll", interval=2000, n_intervals=0, disabled=True),
        dcc.Store(id="case-ready", data=False),
        dcc.Store(id="case", data="duct"),
        dcc.Store(id="selected-target"),
        dcc.Download(id="study-ifc-download"),
        html.Div(id="babylon-selection-sync", style={"display": "none"}),
        html.Header([
            html.Div([html.H1("BIM4LCA · UC1"), html.P("Office model · Level 03")], className="brand"),
        ]),
        html.P(id="case-status", role="status", className="load-status"),
        html.Section([
            html.Div([
                html.Div([html.H2("302TK01"), html.Span("Supply air duct", className="eyebrow")]),
                html.Div([
                    html.Button("Fit", id="babylon-fit", title="Fit model to view"),
                    html.Button("Connections", id="babylon-links", title="Show or hide connections"),
                    html.Button("Issues", id="babylon-issues", title="Show or hide review markers"),
                    html.Button("X-ray", id="babylon-xray", title="Toggle translucent geometry"),
                ], className="scene-toolbar"),
            ], className="scene-heading"),
            html.Div([html.Div(html.Div("Preparing the model…", className="babylon-empty"), id="babylon-host"),
                      html.Div("Drag to rotate · wheel to zoom · right-drag to pan", id="babylon-hover")],
                     className="babylon-frame"),
            html.Div([
                html.Div([
                    html.Span([html.I(className="swatch duct"), "302TK01"]),
                    html.Span([html.I(className="swatch issue"), "Review marker"]),
                    html.Span([html.I(className="swatch known-link"), "IFC link"]),
                    html.Span([html.I(className="swatch inferred-link"), "Inferred link"]),
                ], className="scene-legend"),
                html.P(id="babylon-status", children="Preparing model", className="viewer-status"),
            ], className="scene-footer"),
        ], className="card scene hero-scene"),
        dcc.Tabs([
            dcc.Tab(label="Network & issues", children=[
                html.Div([
                    html.Section([
                        html.Div([html.H2("Review issues"), html.P("Only 302TK01 and related fittings are listed; the retained influence network provides endpoint context. An unmatched end means no partner was found in the extracted model, not a confirmed physical opening.", className="note")]),
                        dash_table.DataTable(id="issues", columns=[{"name": "Issue", "id": "kind"},
                                                                   {"name": "Element", "id": "element"},
                                                                   {"name": "Element type", "id": "element_type"},
                                                                   {"name": "Note", "id": "description"},
                                                                   {"name": "Target", "id": "target"}],
                                             hidden_columns=["target"], data=[], page_size=10, page_current=0, cell_selectable=True,
                                             style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"},
                                             style_table={"overflowX": "auto"})
                    ], className="card"),
                    html.Section([
                        html.H2("Selected element"),
                        html.Div(id="detail", children="Select a duct, connection or review marker."),
                    ], className="card detail"),
                ], className="review-grid"),
                html.Section([
                    html.Details(id="topology-details", children=[
                        html.Summary("Topology diagram", id="topology-summary", n_clicks=0),
                        dcc.Graph(id="topology", figure={"data": [], "layout": {}},
                                  config={"displaylogo": False, "scrollZoom": True, "responsive": True},
                                  style={"height": "min(70vh, 720px)", "minHeight": "460px"}),
                    ]),
                ], className="card topology-card"),
            ]),
            dcc.Tab(label="Support study", children=[
                html.Section([
                    html.Div([html.H2("Experimental support study · 302TK01 area"),
                              html.P("Choose a 302TK01 rectangular or round duct segment shown in the focused viewer. A measured horizontal axis and IFC dimensions are required. Round duct stations are geometric candidates only; results are unverified and not code-compliant.", className="note")]),
                    dcc.Dropdown(id="duct-segment", options=[], value=None, placeholder="Preparing duct segments…", clearable=False),
                    html.Button("Run study", id="design-click", n_clicks=0, className="primary"),
                    html.Button("Run study for all in the area", id="design-area-click", n_clicks=0),
                    html.Div(id="bim4lca-design", children="Preparing the model; select a segment when loading finishes."),
                ], className="card support-card"),
            ]),
        ], className="main-tabs"),
    ], className="app-shell")

    app.clientside_callback(
        "function(caseName, ready) { return window.uc1Babylon ? window.uc1Babylon.loadCase(caseName, ready) : 'Babylon viewer asset unavailable; use the topology diagram below.'; }",
        Output("babylon-status", "children"), Input("case", "data"), Input("case-ready", "data"),
    )
    app.clientside_callback(
        "function(target) { if (window.uc1Babylon) window.uc1Babylon.selectTarget(target); "
        "if (target && target.startsWith('[\"issue\",')) { const details = document.getElementById('topology-details'); "
        "if (details) details.open = true; } return window.dash_clientside.no_update; }",
        Output("babylon-selection-sync", "children"), Input("selected-target", "data"),
    )

    @app.callback(Output("issues", "style_data_conditional"), Output("issues", "page_current"),
                  Input("selected-target", "data"), Input("issues", "data"),
                  State("issues", "page_size"), State("issues", "page_current"))
    def sync_issue_row(token, rows, page_size, current_page):
        if not token or not rows:
            return [], no_update
        row = next((index for index, item in enumerate(rows) if item.get("target") == token), None)
        if row is None:
            return [], no_update
        page = row // (page_size or 10)
        return ([{"if": {"row_index": row}, "backgroundColor": "#facc15", "color": "#111827",
                  "fontWeight": "bold"}], no_update if page == current_page else page)

    @app.callback(Output("case-status", "children"), Output("case-poll", "disabled"), Output("case-ready", "data"),
                  Input("case-poll", "n_intervals"),
                  State("case-status", "children"), State("case-ready", "data"))
    def update_status(_tick, previous_status, previous_ready):
        if load_state["future"] is None:
            future = executor.submit(load_case)
            load_state["future"] = future
            future.add_done_callback(log_failure)
        future = load_state["future"]
        message = _status()
        ready = _analysis() is not None
        return (message if message != previous_status else no_update,
                future.done(), ready if ready != previous_ready else no_update)

    @app.callback(Output("duct-segment", "options"), Output("duct-segment", "value"), Input("case-ready", "data"))
    def update_duct_choices(_ready):
        analysis = _analysis()
        choices = duct_choices(analysis) if analysis is not None else []
        return choices, choices[0]["value"] if choices else None

    @app.callback(Output("bim4lca-design", "children"), Output("design-click", "disabled"),
                  Output("design-area-click", "disabled"), Output("design-poll", "disabled"),
                  Input("design-poll", "n_intervals"), Input("design-click", "n_clicks"),
                  Input("design-area-click", "n_clicks"),
                  State("duct-segment", "value"))
    def update_design(_tick, clicks, area_clicks, uid):
        from dash import ctx

        if (ctx.triggered_id == "design-click" and clicks > design_state["last_click"] or
                ctx.triggered_id == "design-area-click" and area_clicks > design_state["last_area_click"]):
            area_requested = ctx.triggered_id == "design-area-click"
            design_state["last_area_click" if area_requested else "last_click"] = area_clicks if area_requested else clicks
            design_state["future"] = None
            analysis = _analysis()
            if analysis is None:
                design_state["message"] = "Load and analyse the BIM4LCA case first."
            elif any(not Path(path).is_file() or
                     (Path(path).stat().st_mtime_ns, Path(path).stat().st_size) != (mtime_ns, size)
                     for path, mtime_ns, size in analysis["file_states"]):
                design_state["message"] = "An IFC file changed after analysis; reload the BIM4LCA case."
            elif not area_requested and uid not in {option["value"] for option in duct_choices(analysis)}:
                design_state["message"] = "The selected third-floor duct segment is unavailable in the loaded IFC case."
            else:
                design_state["message"] = ("Studying all focused 302TK01 duct segments" if area_requested else
                                           "Checking BIM4LCA support-study inputs")

                def design_progress(message):
                    design_state["message"] = message

                if area_requested:
                    design_state["future"] = executor.submit(design_case_area, analysis, design_progress,
                                                               **design_caches)
                else:
                    design_state["future"] = executor.submit(design_case_segment, analysis, uid, design_progress,
                                                               **design_caches)
        future = design_state["future"]
        if future is None or not future.done():
            return design_state["message"], future is not None, future is not None, future is None
        try:
            result = future.result()
            view = _bim4lca_area_view(result) if result.get("scope") == "AREA" else _bim4lca_design_view(result)
            return view, False, False, True
        except Exception as exc:
            return html.Div([html.H3("Support study failed"), html.P(str(exc))], className="result-banner failed"), False, False, True

    @app.callback(Output("study-ifc-download", "data"), Output("study-export-status", "children"),
                  Input("study-export", "n_clicks"),
                  State("study-supports", "selected_rows"), State("duct-segment", "value"),
                  State("study-structural-file", "value"), State("study-detail-json", "value"),
                  State("study-preview-mode", "value"), State("study-preview-rod-length", "value"),
                  State("study-preview-rod-diameter", "value"),
                  prevent_initial_call=True)
    def export_selected(_clicks, rows, uid, structural_name, detail_json,
                        preview_selection, preview_length, preview_diameter):
        future = design_state["future"]
        if future is None or not future.done():
            return no_update, "Run the support study before exporting."
        result = future.result()
        if result.get("scope") == "AREA":
            try:
                selected_details = json.loads(detail_json) if detail_json and detail_json.strip() else {}
                structural_path = resolve_ifcs([structural_name])[0] if structural_name else None
                preview_diameter_m = (preview_diameter / 1000 if isinstance(preview_diameter, (int, float))
                                      and not isinstance(preview_diameter, bool) else preview_diameter)
                content = export_area_study_zip(
                    result, _analysis(), structural_path=structural_path,
                    selected_details=selected_details, preview_mode="enabled" in (preview_selection or []),
                    preview_rod_length_m=preview_length, preview_rod_diameter_m=preview_diameter_m)
            except (ValueError, RuntimeError) as exc:
                return no_update, str(exc)
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                manifest = json.loads(archive.read("manifest.json"))
            message = (f"Exported {manifest['exported_segments']}/{manifest['requested_segments']} duct segments. "
                       "The manifest lists blocked or failed segments.")
            return dcc.send_bytes(content, "uc1_area_support_study.zip"), message
        if not rows:
            return no_update, "Select at least one support row to export."
        if result.get("element_uid") != uid or result.get("status") != "UNRESOLVED":
            return no_update, "The selected duct has no completed support study to export."
        try:
            source = element_for_study(_analysis(), uid)
            if source is None or source[1] is None:
                raise ValueError("Selected IFC duct source is unavailable for export")
            selected_details = json.loads(detail_json) if detail_json and detail_json.strip() else {}
            if not isinstance(selected_details, dict):
                raise ValueError("Support details must be a JSON object keyed by support number")
            result = {**result, "design": {**result["design"], "supports": [
                {**support, **({"selected_support_detail": selected_details[str(support["index"] + 1)]}
                             if str(support["index"] + 1) in selected_details else {})}
                for support in result["design"]["supports"]]}}
            structural_path = resolve_ifcs([structural_name])[0] if structural_name else None
            source_meshes, missing_meshes = tessellate(source[1], {source[0].source.guid: uid})
            if missing_meshes or not source_meshes:
                raise ValueError("Selected IFC duct mesh is unavailable for export")
            # The form asks for millimetres; the exporter and IFC use metres.
            preview_diameter_m = (preview_diameter / 1000 if isinstance(preview_diameter, (int, float))
                                  and not isinstance(preview_diameter, bool) else preview_diameter)
            content = export_study_ifc(result, rows, source_path=source[1], source_guid=source[0].source.guid,
                                       structural_path=structural_path,
                                       preview_mode="enabled" in (preview_selection or []),
                                       preview_rod_length_m=preview_length,
                                       preview_rod_diameter_m=preview_diameter_m,
                                       source_mesh=source_meshes[0])
        except ValueError as exc:
            return no_update, str(exc)
        return dcc.send_bytes(content, f"uc1_support_study_{uid.replace(':', '_')[:80]}.ifc"), ""

    @app.callback(Output("issues", "data"), Input("case-ready", "data"), Input("case", "data"))
    def update_issues(_ready, case):
        result = _analysis()
        if result is None:
            return []
        nodes, _ = case_topology(result, case)
        return [{**row, "id": row["target"],
                 "element_type": element_type_label(result["elements"], row["element"])}
                for row in issues(result["topology"], {n["id"] for n in nodes})]

    @app.callback(Output("selected-target", "data"), Input("case", "data"),
                  Input("issues", "active_cell"), Input("topology", "clickData"),
                  State("issues", "data"), State("selected-target", "data"))
    def select_target(_case, active, click, rows, current):
        from dash import ctx

        if ctx.triggered_id == "case":
            return None
        if ctx.triggered_id == "issues" and active and rows:
            token = issue_target_from_cell(active, rows)
            if token is None:
                return no_update
            return no_update if token == current else token
        if ctx.triggered_id == "topology" and click and click.get("points"):
            token = click["points"][0].get("customdata")
            return no_update if token == current else token
        return no_update

    @app.callback(Output("topology", "figure"), Input("topology-summary", "n_clicks"),
                  Input("case-ready", "data"), Input("case", "data"), Input("selected-target", "data"))
    def update_scene(summary_clicks, _ready, case, selected_target):
        if (not summary_clicks or summary_clicks % 2 == 0) and not (selected_target or "").startswith('["issue",'):
            return no_update
        result = _analysis()
        if result is None:
            return make_figure([], [])
        nodes, edges = case_topology(result, case)
        rows = issues(result["topology"], {node["id"] for node in nodes})
        points = located_issues(result["topology"], nodes, rows)
        return make_figure(nodes, edges, points, selected_target, result["elements"])

    @app.callback(Output("detail", "children"), Input("selected-target", "data"))
    def show_detail(token):
        result = _analysis()
        if result is None:
            return "Select an element, connection, or issue."
        if not token:
            return "Select an element, connection, or issue."
        try:
            target = json.loads(token)
            if target[0] == "node":
                element = result["elements"][target[1]]
                return [html.H3(element["source"].get("name") or element["source"]["ifc_class"]),
                        html.P(target[1], className="mono"),
                        html.H4("Source attributes"), _pretty(element["source"]),
                        html.H4("Derived geometry"), _pretty(element["derived"]),
                        html.H4("Domain and provenance"), _pretty(element.get("domain"))]
            if target[0] == "edge":
                edge = next(e for e in result["topology"]["edges"] if (e["u"], e["v"], e["key"]) == tuple(target[1:]))
                return [html.H3("Connection"), html.P(edge["source"]),
                        html.P("Ambiguous geometric inference" if edge.get("ambiguous") else ""), _pretty(edge)]
            if target[0] == "issue":
                item = result["topology"]["diagnostics"][target[1]][target[2]]
                if target[1] == "ambiguous_connections":
                    review = ambiguous_review(item, result["topology"].get("config", {}).get("tolerance_m"),
                                              result["elements"])
                    return [html.H3("Ambiguous connection"),
                            html.P("Several nearby elements could connect at this point. Each candidate remains a geometric inference; none is confirmed by IFC connectivity."),
                            html.P(review["summary"]),
                            dash_table.DataTable(columns=[{"name": "Rank", "id": "rank"},
                                                          {"name": "Element", "id": "element"},
                                                          {"name": "Element type", "id": "element_type"},
                                                          {"name": "Candidate slot", "id": "slot"},
                                                          {"name": "Match", "id": "match"},
                                                          {"name": "Distance (mm)", "id": "distance_mm"},
                                                          {"name": "Source", "id": "source"}],
                                                 data=review["rows"],
                                                 style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"},
                                                 style_table={"overflowX": "auto"}),
                            html.P(review["threshold_note"], className="note"),
                            _pretty(item)]
                if target[1] == "dead_ends":
                    return [html.H3("Unmatched end"),
                            html.P("No partner was found for this segment end in the extracted model. This does not confirm a physical opening."),
                            _pretty(item)]
                return [html.H3(target[1].replace("_", " ").title()), _pretty(item)]
        except (ValueError, KeyError, IndexError, StopIteration, TypeError):
            pass
        return "Selection is no longer available."

    return app
