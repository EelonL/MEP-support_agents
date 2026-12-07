"""Focused BIM4LCA case viewer; engineering values come from the deterministic core."""

from __future__ import annotations

import json
import io
import base64
import os
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Lock
from time import perf_counter

from dash import Dash, Input, Output, State, dash_table, dcc, html, no_update

from .bim4lca import ensure_case_files, ensure_structural_file
from .cache import cache_path, read_cache, write_cache
from .data import analyse_case, available_ifcs, resolve_ifcs
from .figures import (ambiguous_review, element_type_label, issue_target_from_cell, issues,
                      located_issues, make_figure)
from .focus import case_topology
from .sprint4 import load_sprint4
from .area_export import export_area_study_zip
from .export_download import clear_exports, latest_export, save_export
from .scene_mesh import CASES, build_scene_payload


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
                _box("Support locations", len(supports)),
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


def _bim4lca_area_view(area: dict, structural_name: str | None = None) -> html.Div:
    rows = area["results"]
    step_rows = area.get("step_durations", [])
    return html.Div([
        html.H3("Area support plan"),
        html.Div([_box("Duct segments", area["duct_count"]),
                  _box("Studies completed", area["studied_count"]),
                  _box("Needs review", area["review_count"]),
                  _box("Study time", f"{area.get('duration_seconds', 0):.1f} s"),
                  _box("Support locations", sum(r.get("design", {}).get("n_supports", 0) for r in rows)),
                  _box("90° elbow sides", sum(len(r.get("design", {}).get("fitting_support_candidates", []))
                                               for r in rows))],
                 className="stats"),
        html.P("The support plan places a support location on each adjacent straight duct segment of a detected horizontal 90° elbow when both measured axes and topology links are available and the segment calculation completes. The exported IFC contains these planned locations. The assumed offset is 300 mm from the measured segment end, or the midpoint if the segment is shorter than 600 mm. The segment end is not a verified fitting connection plane; the R04 compliance check remains REVIEW until the connection planes and an applicable project rule are verified.",
               className="note"),
        dash_table.DataTable(
            columns=[{"name": "Element UID", "id": "uid"}, {"name": "Status", "id": "status"},
                     {"name": "Supports", "id": "supports"}, {"name": "90° elbow sides", "id": "elbow_sides"},
                     {"name": "Reason", "id": "reason"}],
            data=[{"uid": r.get("element_uid"), "status": r["status"],
                   "supports": r.get("design", {}).get("n_supports", 0),
                   "elbow_sides": len(r.get("design", {}).get("fitting_support_candidates", [])),
                   "reason": "; ".join(r.get("reasons", []))} for r in rows],
            page_size=15, style_table={"overflowX": "auto"},
            style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"}),
        html.H4("Area calculation time by step"),
        dash_table.DataTable(
            columns=[{"name": "Step", "id": "step"}, {"name": "Time (s)", "id": "seconds"},
                     {"name": "Elements reached", "id": "elements"}],
            data=step_rows, page_size=20, style_table={"overflowX": "auto"},
            style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"}),
        html.Button("Export all area IFCs", id="study-export", n_clicks=0, className="primary",
                    disabled=area["studied_count"] == 0),
        dcc.Dropdown(id="study-structural-file",
                     options=[{"label": name, "value": name} for name in available_ifcs()],
                     value=structural_name,
                     placeholder="Aligned structural IFC (needed if source IFC has no slab or beam)"),
        dcc.Textarea(id="study-detail-json",
                     placeholder='Optional details by element UID and support number: {"model:guid": {"1": {...}}}',
                     style={"width": "100%", "minHeight": "90px"}),
        dcc.Checklist(id="study-preview-mode", options=[{"label": "Schematic preview rods for round clamps (unverified)",
                                                        "value": "enabled"}], value=["enabled"]),
        dcc.Checklist(id="study-include-pipes", options=[{"label": "Also export all_with_pipes.ifc with focused-area source geometry",
                                                          "value": "enabled"}], value=[]),
        html.Div([
            html.Label("Preview rod diameter (mm; M8-sized example)", htmlFor="study-preview-rod-diameter"),
            dcc.Input(id="study-preview-rod-diameter", type="number", min=0, step="any", value=8),
        ]),
        html.P("The ZIP contains one IFC for every focused duct with usable source geometry, including ducts needing review. all.ifc combines those source ducts, nearby source fittings, and generated duct support candidates; constructability_report.json contains R01–R06 checks. Select the pipe option to add all_with_pipes.ifc with whole source duct and pipe pieces intersecting the focused area, including adjacent bend pieces and matched terminals. The UC1 90° pipe and duct bend preview rules place two visible schematic candidates around measured straight sides; a bend without two usable sides is marked NOT_FIT and gets no off-pipe geometry. A pipe end near a terminal gets a priority candidate close to that end. Each candidate has a clamp around the straight pipe or duct and a free-ended 1 m rod pointing upward; the preview tests the local upward path and shares stations less than 0.30 m apart on one pipe segment; pipe_bend_support_review.json records the inferred connections and any fitting that could not fit. Their dimensions and free-ended rods are assumptions; no fixing, structural host suitability, load or spacing has been verified. Preview duct rods end at a measured overhead slab or beam hit when available; otherwise they are 1 m free-ended assumptions. Rod diameter is an unverified 8 mm visualization assumption and no fixing is implied.", className="note"),
    ])


def _assistant_result_view(response: dict, retained: dict) -> html.Div:
    actions = response.get("actions", [])
    if not actions:
        source = response.get("prior_study")
        prior = ("Answered from retained area study" if source and source["scope"] == "AREA" else
                 f"Answered from retained segment study · {source['element_uid']}"
                 if source and source["scope"] == "SEGMENT" else "No study invoked")
        return html.Div([html.P(prior, className="note")])
    blocks = []
    for action in actions:
        result = action["result"]
        label = f"MCP {action['tool']}" + (f" · {action['element_uid']}" if action["element_uid"] else " · focused area")
        if result.get("scope") == "AREA":
            step_rows = result.get("step_durations", [])
            blocks.append(html.Div([
                html.H4(label),
                html.Div([_box("Duct segments", result["duct_count"]),
                          _box("Completed candidates", result["studied_count"]),
                          _box("Needs review", result["review_count"]),
                          _box("Study time", f"{result.get('duration_seconds', 0):.1f} s")], className="stats"),
                dash_table.DataTable(columns=[{"name": "Element UID", "id": "uid"},
                                              {"name": "Status", "id": "status"},
                                              {"name": "Candidates", "id": "supports"},
                                              {"name": "Reason", "id": "reason"}],
                                     data=[{"uid": row.get("element_uid"), "status": row.get("status"),
                                            "supports": (row.get("design") or {}).get("n_supports"),
                                            "reason": "; ".join(row.get("reasons", []))}
                                           for row in result["results"]],
                                     page_size=10, style_table={"overflowX": "auto"}),
                html.H4("Area calculation time by step"),
                dash_table.DataTable(columns=[{"name": "Step", "id": "step"},
                                              {"name": "Time (s)", "id": "seconds"},
                                              {"name": "Elements reached", "id": "elements"}],
                                     data=step_rows, page_size=20,
                                     style_table={"overflowX": "auto"}),
            ]))
        else:
            blocks.append(html.Div([
                html.H4(label), html.P(f"Status: {result.get('status', 'ERROR')} · "
                                       f"Support locations: {(result.get('design') or {}).get('n_supports', 'unknown')}"),
                html.P("; ".join(result.get("reasons", [])) or "No blocking reason recorded."),
                html.Ul([html.Li(note) for note in result.get("validation_notes", [])]),
                html.Details([html.Summary("Full deterministic segment result"), _pretty(result)]),
            ]))
    return html.Div(blocks)


def create_app() -> Dash:
    app = Dash(__name__, title="BIM4LCA · UC1", assets_folder=str(Path(__file__).parent / "assets"),
               suppress_callback_exceptions=True)
    # Dash's asset URLs include a modification-time query parameter, so a long
    # cache lifetime is safe: editing an asset produces a new URL.
    app.server.config["SEND_FILE_MAX_AGE_DEFAULT"] = timedelta(days=365)
    progress_state = {"message": "Starting BIM4LCA case load…"}
    load_state = {"future": None}
    design_state = {"future": None, "displayed": None, "last_area_click": 0,
                    "message": "Preparing the BIM4LCA case for the area study.",
                    "completed_steps": {}}
    design_caches = {"host_cache": {}, "host_index_cache": {}, "bundle_cache": {},
                     "ifc_cache": {}, "probe_cache": {}}
    task_lock = Lock()
    task_progress = {"message": ""}
    export_state = {"future": None, "owner": None, "key": None, "started": None}
    assistant_states: dict[str, dict] = {}

    def case_key(analysis: dict | None, case: str) -> tuple | None:
        return (id(analysis), tuple(tuple(row) for row in analysis.get("file_states", [])), case) if analysis else None

    def files_current(analysis: dict) -> bool:
        try:
            return all(Path(path).is_file() and
                       (Path(path).stat().st_mtime_ns, Path(path).stat().st_size) == (mtime_ns, size)
                       for path, mtime_ns, size in analysis.get("file_states", []))
        except OSError:
            return False

    def session_state(session: str, key: tuple) -> dict:
        state = assistant_states.get(session)
        if state is None or state["key"] != key:
            state = {"key": key, "area": None, "segments": {}, "future": None,
                     "message": "", "response": None}
            assistant_states[session] = state
        return state

    def report_task_progress(message: str) -> None:
        task_progress["message"] = message
        print(f"[BIM4LCA UC1] Export: {message}", flush=True)

    def finish_export(done) -> None:
        try:
            error = done.exception()
            if error is not None:
                print("[BIM4LCA UC1] Export failed in background:", flush=True)
                traceback.print_exception(error)
            else:
                content, message = done.result()
                outcome = "stopped" if content is no_update else "ready for download"
                print(f"[BIM4LCA UC1] Export {outcome}: {message}", flush=True)
        finally:
            task_lock.release()

    def live_design_progress():
        completed = design_state["completed_steps"]
        if not completed:
            return design_state["message"]
        return html.Div([html.P(design_state["message"]),
                         html.H4("Area calculation time by step so far"),
                         dash_table.DataTable(
                             columns=[{"name": "Step", "id": "step"},
                                      {"name": "Time (s)", "id": "seconds"},
                                      {"name": "Elements reached", "id": "elements"}],
                             data=list(completed.values()), style_table={"overflowX": "auto"})])

    def report(message: str) -> None:
        progress_state["message"] = message
        print(f"[BIM4LCA UC1] {message}", flush=True)

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bim4lca-uc1")

    def load_case():
        variant = os.environ.get("BIM4LCA_UC1_VARIANT", "Concrete")
        files = ensure_case_files(report, variant=variant, allow_download=False)
        result = analyse_case(files, report)
        try:
            structural_name = ensure_structural_file(report, variant=variant, allow_download=False)
            structural_error = None
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            structural_name = None
            structural_error = str(exc)
            report(f"Matching structural IFC unavailable: {structural_error}")
        return files, result, structural_name, structural_error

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
            files, result, structural_name, structural_error = future.result()
            duct, _ = case_topology(result, "duct")
            duct_segments = sum(n.get("ifc_class") == "IfcDuctSegment" for n in duct)
            duct_fittings = len(duct) - duct_segments
            source = "completed analysis cache" if result["cache_stats"].get("analysis_hit") else "analysed IFC"
            scoped = result["cache_stats"].get("influence_elements")
            measured = result["cache_stats"].get("floor_elements")
            scope = f" · {scoped}/{measured} floor elements in influence range" if measured is not None else ""
            variant = "Timber" if all("Timber" in name for name in files) else "Concrete"
            structural_status = (f" · structural IFC: {Path(structural_name).name}" if structural_name else
                                 f" · structural IFC unavailable: {structural_error}")
            return (f"{variant} model ready · {duct_segments} target segments · {duct_fittings} related fittings · "
                    f"{source} in {result['cache_stats']['seconds']:.1f} s{scope}{structural_status}")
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

    @app.server.get("/uc1/exports/<session>")
    def serve_completed_export(session: str):
        from flask import Response, send_file

        try:
            future = export_state["future"]
            if export_state["owner"] == session and future is not None and not future.done():
                return Response("Export is still running. This page will retry in two seconds.",
                                status=202, mimetype="text/plain", headers={"Refresh": "2"})
            path = latest_export(session)
        except (ValueError, TypeError):
            return Response("Invalid export link", status=400, mimetype="text/plain")
        if path is None:
            return Response("No completed ZIP exists for this browser session. Run the export again.",
                            status=404, mimetype="text/plain")
        response = send_file(path, mimetype="application/zip", as_attachment=True,
                             download_name=path.name.removeprefix(f"{session}-"), conditional=False)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.layout = html.Div([
        dcc.Interval(id="case-poll", interval=2000, n_intervals=0),
        dcc.Interval(id="design-poll", interval=2000, n_intervals=0, disabled=True),
        dcc.Interval(id="assistant-poll", interval=1000, n_intervals=0, disabled=True),
        dcc.Interval(id="assistant-validity-poll", interval=10000, n_intervals=0),
        dcc.Store(id="case-ready", data=False),
        dcc.Store(id="case", data="duct"),
        dcc.Store(id="study-session", storage_type="session"),
        dcc.Store(id="selected-target"),
        dcc.Download(id="study-ifc-download"),
        html.Div(id="babylon-selection-sync", style={"display": "none"}),
        html.Header([
            html.Div([html.H1("BIM4LCA · UC1"), html.P("Office model · Level 03")], className="brand"),
        ]),
        html.P(id="case-status", role="status", className="load-status"),
        dcc.Tabs(id="main-tabs", value="network", className="main-tabs", children=[
            dcc.Tab(label="Network & issues", value="network"),
            dcc.Tab(label="Support study", value="support"),
        ]),
        html.Div(id="network-panel", children=[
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
        html.Div(id="support-panel", style={"display": "none"}, children=[
            html.Section([
                html.Div([html.H2("Support plan · 302TK01 area"),
                          html.P("Calculate support locations for all focused 302TK01 duct segments. Segments with missing inputs remain visible and are marked for review; the plan records unresolved engineering checks and does not claim code compliance.", className="note")]),
                html.Div([
                    html.Button("Run area study", id="design-area-click", n_clicks=0, className="primary"),
                    html.Button("Check collisions · download BCF", id="study-check", n_clicks=0,
                                disabled=True),
                ], className="study-actions"),
                html.P("Run a study first. BCF issues show measured penetration of a generated rod along its length "
                       "by an existing BIM element. Rod endpoint contacts, other support parts and mere touches are excluded. "
                       "Set optional structural details in the results below. To view BCF objects, extract the download, "
                       "load all.ifc and the original source IFCs in the BIM viewer, then import collisions.bcf. "
                       "The download includes OPEN_BCF.txt with the model names.", className="note"),
                html.Div(id="study-export-status", role="alert"),
                html.P(["If the browser does not download the ZIP automatically after export, use ",
                        html.A("Download completed ZIP", id="study-export-link", href="#"),
                        ". If the export is still running, the download page retries automatically."], className="note"),
                html.Div(id="study-task-progress", role="status", className="note"),
                dcc.Interval(id="study-task-poll", interval=1000, disabled=True),
                html.Div(id="bim4lca-design", children="Preparing the model for the area study."),
                html.Div(id="assistant-controls", children=[
                    html.H3("Ask about supports"),
                    html.P("Optional model-directed study. Select a duct in the viewer for questions about this duct.", className="note"),
                    dcc.Dropdown(id="assistant-duct", options=[], value=None,
                                 placeholder="Choose a focused duct for 'this duct' questions"),
                    dcc.Textarea(id="assistant-question", placeholder="Study all ducts in the focused area, or what evidence is missing for this duct?",
                                 style={"width": "100%", "minHeight": "80px"}),
                    html.Button("Ask about supports", id="assistant-submit", n_clicks=0, className="primary",
                                disabled=not bool(os.environ.get("OPENAI_API_KEY"))),
                    html.P("Set OPENAI_API_KEY on the server to enable questions. Run area study remains available."
                           if not os.environ.get("OPENAI_API_KEY") else "", className="note"),
                    html.Div(id="assistant-progress", role="status", className="note"),
                    html.Div(id="assistant-answer", role="status"),
                ]),
            ], className="card support-card"),
        ]),
    ], className="app-shell")

    app.clientside_callback(
        "function(n, current) { return current || crypto.randomUUID(); }",
        Output("study-session", "data"), Input("case-poll", "n_intervals"), State("study-session", "data"),
    )
    app.clientside_callback(
        "function(session) { return session ? '/uc1/exports/' + encodeURIComponent(session) : '#'; }",
        Output("study-export-link", "href"), Input("study-session", "data"),
    )
    app.clientside_callback(
        "function(tab) { return [tab === 'support' ? {display: 'none'} : {}, "
        "tab === 'support' ? {} : {display: 'none'}]; }",
        Output("network-panel", "style"), Output("support-panel", "style"), Input("main-tabs", "value"),
    )
    app.clientside_callback(
        "function(caseName, ready) { return window.uc1Babylon ? window.uc1Babylon.loadCase(caseName, ready) : 'Babylon viewer asset unavailable; use the topology diagram below.'; }",
        Output("babylon-status", "children"), Input("case", "data"), Input("case-ready", "data"),
    )

    @app.callback(Output("assistant-duct", "options"), Input("case-ready", "data"), Input("case", "data"))
    def assistant_duct_options(_ready, _case):
        from .focus import duct_choices

        analysis = _analysis()
        return duct_choices(analysis) if analysis is not None else []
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

    @app.callback(Output("bim4lca-design", "children"),
                  Output("design-area-click", "disabled"), Output("design-poll", "disabled"),
                  Output("study-check", "disabled"),
                  Input("design-poll", "n_intervals"), Input("design-area-click", "n_clicks"),
                  Input("case", "data"),
                  State("study-session", "data"))
    def update_design(_tick, area_clicks, case, session):
        from dash import ctx

        analysis = _analysis()
        key = case_key(analysis, case)
        if session and key:
            session_state(session, key)
        if ctx.triggered_id == "design-area-click" and area_clicks > design_state["last_area_click"]:
            active = design_state["future"]
            if active is not None and not active.done():
                return live_design_progress(), True, False, True
            design_state["last_area_click"] = area_clicks
            if analysis is None:
                design_state["future"] = None
                design_state["message"] = "Load and analyse the BIM4LCA case first."
            elif not files_current(analysis):
                design_state["future"] = None
                design_state["message"] = "An IFC file changed after analysis; reload the BIM4LCA case."
            elif not task_lock.acquire(blocking=False):
                return "Another support study or export is running. Try again when it finishes.", True, False, True
            else:
                design_state["message"] = "Studying all focused 302TK01 duct segments"
                design_state["completed_steps"] = {}
                design_state["displayed"] = None
                design_state["owner"] = session
                design_state["key"] = key

                def design_progress(message):
                    if "Completed step: " in message:
                        completion = message.split("Completed step: ", 1)[1]
                        phase, elapsed = completion.rsplit(" — ", 1)
                        seconds = float(elapsed.removesuffix(" s"))
                        row = design_state["completed_steps"].setdefault(
                            phase, {"step": phase, "seconds": 0.0, "elements": 0})
                        row["seconds"] = round(row["seconds"] + seconds, 3)
                        row["elements"] += 1
                        design_state["message"] = f"Calculating support plan: {phase} completed"
                    else:
                        design_state["message"] = message

                from .mcp_study import call_study

                try:
                    design_state["future"] = executor.submit(call_study, analysis, design_progress, design_caches)
                except Exception:
                    task_lock.release()
                    raise
                design_state["future"].add_done_callback(lambda _done: task_lock.release())
        future = design_state["future"]
        if future is not None and (design_state.get("owner") != session or design_state.get("key") != key or
                                   analysis is None or not files_current(analysis)):
            return "The case changed; run the area study for the current case.", True, True, True
        if future is None or not future.done():
            locked = task_lock.locked()
            button_disabled = future is not None or locked or analysis is None
            return live_design_progress(), button_disabled, future is None and not locked, True
        if design_state["displayed"] is future:
            if ctx.triggered_id != "design-poll":
                return (no_update,) * 4
            if task_lock.locked():
                return no_update, True, False, no_update
            return no_update, False, True, no_update
        try:
            result = future.result()
            if result.get("scope") != "AREA":
                raise ValueError("The area study returned an unexpected result scope")
            if session and key:
                session_state(session, key)["area"] = result
            design_state["displayed"] = future
            return _bim4lca_area_view(result, load_state["future"].result()[2]), True, False, result.get("studied_count", 0) <= 0
        except Exception as exc:
            return (html.Div([html.H3("Support study failed"), html.P(str(exc))], className="result-banner failed"),
                    False, True, True)

    @app.callback(Output("assistant-answer", "children"), Output("assistant-progress", "children"),
                  Output("assistant-poll", "disabled"), Output("assistant-submit", "disabled"),
                  Input("assistant-submit", "n_clicks"), Input("assistant-poll", "n_intervals"),
                  Input("case", "data"), Input("assistant-validity-poll", "n_intervals"),
                  State("study-session", "data"),
                  State("assistant-question", "value"), State("selected-target", "data"),
                  State("assistant-duct", "value"))
    def update_assistant(clicks, _tick, case, _validity_tick, session, question, selected_target, chosen_duct):
        from dash import ctx

        from .focus import duct_choices
        from .support_assistant import (OpenAIResponsesModel, ask_supports, configured,
                                        selected_duct_uid)

        analysis = _analysis()
        if analysis is None or not session:
            return "Load the case before asking about supports.", "", True, not configured()
        key = case_key(analysis, case)
        state = session_state(session, key)
        if not files_current(analysis):
            assistant_states.pop(session, None)
            return "An IFC file changed after analysis; reload the case.", "", True, not configured()
        if ctx.triggered_id == "assistant-submit" and clicks:
            if not configured():
                return "The assistant is unavailable. Run area study directly or configure OPENAI_API_KEY.", "", True, True
            if not isinstance(question, str) or not question.strip():
                return "Enter a support-study question.", "", True, False
            if state["future"] is not None and not state["future"].done():
                return no_update, state["message"], False, True
            if not task_lock.acquire(blocking=False):
                return "Another support study or export is running. Try again when it finishes.", "", True, False
            state["message"] = "Discovering UC1 study tools…"
            state["response"] = None
            focused_uids = [row["value"] for row in duct_choices(analysis)]
            selected_uid = (chosen_duct if chosen_duct in focused_uids else
                            selected_duct_uid(selected_target, focused_uids))
            retained = {"area": state["area"], "segments": dict(state["segments"])}

            def progress(message):
                state["message"] = message

            def is_current():
                return _analysis() is analysis and files_current(analysis)

            try:
                model = OpenAIResponsesModel()
                state["future"] = executor.submit(ask_supports, analysis, question.strip(), selected_uid,
                                                  retained, progress, design_caches, model, is_current)
            except Exception as exc:
                task_lock.release()
                return f"Assistant could not start: {exc}", "", True, False
            state["future"].add_done_callback(lambda _done: task_lock.release())
        future = state["future"]
        if ctx.triggered_id == "assistant-validity-poll" and state["response"] is not None:
            return no_update, "", True, not configured()
        if future is None:
            return ("" if ctx.triggered_id == "case" else no_update), "", True, not configured()
        if not future.done():
            return no_update, state["message"], False, True
        if state["key"] != key or assistant_states.get(session) is not state:
            return "The case changed; the prior response was discarded.", "", True, not configured()
        try:
            response = future.result()
        except Exception as exc:
            state["future"] = None
            return html.P(str(exc), className="result-banner failed"), "", True, not configured()
        if state["response"] is not response:
            state["response"] = response
            if response.get("area") is not None:
                state["area"] = response["area"]
            state["segments"].update(response.get("segments", {}))
        return html.Div([html.P(response["answer"]), _assistant_result_view(response, state)]), "", True, not configured()

    @app.callback(Output("study-ifc-download", "data"), Output("study-export-status", "children"),
                  Output("study-task-progress", "children"), Output("study-task-poll", "disabled"),
                  Output("study-export", "disabled"),
                  Output("study-check", "disabled", allow_duplicate=True),
                  Output("design-area-click", "disabled", allow_duplicate=True),
                  Output("study-check", "children"),
                  Input("study-export", "n_clicks"), Input("study-check", "n_clicks"),
                  Input("study-task-poll", "n_intervals"),
                  State("study-structural-file", "value"), State("study-detail-json", "value"),
                  State("study-preview-mode", "value"),
                  State("study-preview-rod-diameter", "value"),
                  State("study-include-pipes", "value"),
                  State("study-session", "data"), State("case", "data"),
                  prevent_initial_call=True)
    def export_selected(_clicks, _check_clicks, _poll, structural_name, detail_json,
                        preview_selection, preview_diameter, pipe_selection, session, case):
        from dash import ctx

        future = export_state["future"]
        triggered = ctx.triggered_id
        if triggered in ("study-export", "study-check"):
            clicks = _clicks if triggered == "study-export" else _check_clicks
            if not isinstance(clicks, int) or clicks < 1:
                return (no_update,) * 8
            if future is not None:
                return (no_update, "The current export is still being collected.", no_update, False,
                        True, True, True, no_update)
            if not task_lock.acquire(blocking=False):
                return (no_update, "A study, export, or collision check is already running.",
                        no_update, True, no_update, no_update, no_update, no_update)
            try:
                clear_exports(session)
            except (ValueError, TypeError) as exc:
                task_lock.release()
                return (no_update, f"Export could not start: {exc}", no_update, True,
                        no_update, no_update, no_update, no_update)
            checking = triggered == "study-check"
            task_progress["message"] = ("Preparing support IFC for collision checking" if checking else
                                        "Preparing support IFC export")
            export_state.update(owner=session, key=case_key(_analysis(), case),
                                started=perf_counter())
            try:
                future = executor.submit(_export_selected_unlocked, structural_name, detail_json,
                                         preview_selection, preview_diameter, pipe_selection,
                                         session, case, checking)
            except Exception:
                task_lock.release()
                raise
            export_state["future"] = future
            future.add_done_callback(finish_export)
            return (no_update, no_update, task_progress["message"], False, True, True, True,
                    "Checking collisions…" if checking else no_update)
        if triggered != "study-task-poll" or future is None:
            return (no_update,) * 8
        elapsed = perf_counter() - export_state["started"]
        if not future.done():
            phase = task_progress["message"] or "Preparing export"
            return (no_update, no_update, f"{phase} · {elapsed:.1f} s elapsed", False,
                    True, True, True, no_update)
        export_state["future"] = None
        task_progress["message"] = ""
        if export_state["owner"] != session or export_state["key"] != case_key(_analysis(), case):
            content, message = no_update, "The case changed during export; run it again for the current case."
        else:
            try:
                content, message = future.result()
            except Exception as exc:
                content, message = no_update, f"Export failed: {exc}"
        outcome = "Finished" if content is not no_update else "Stopped"
        progress_message = f"{outcome} after {elapsed:.1f} s"
        if content is no_update and isinstance(message, str):
            progress_message += f" · {message}"
        return (content, message, progress_message, True,
                False, False, False, "Check collisions · download BCF")

    def _export_selected_unlocked(structural_name, detail_json,
                                  preview_selection, preview_diameter, pipe_selection, session, case,
                                  checking):
        analysis = _analysis()
        if analysis is None or not files_current(analysis) or not session:
            return no_update, "Run the area study before exporting."
        state = session_state(session, case_key(analysis, case))
        result = state["area"]
        if result is None:
            return no_update, "Run the area study before exporting."
        if result.get("scope") != "AREA":
            return no_update, "Run the area study before exporting."
        try:
            selected_details = json.loads(detail_json) if detail_json and detail_json.strip() else {}
            structural_path = resolve_ifcs([structural_name])[0] if structural_name else None
            preview_diameter_m = (preview_diameter / 1000 if isinstance(preview_diameter, (int, float))
                                  and not isinstance(preview_diameter, bool) else preview_diameter)
            content = export_area_study_zip(
                result, _analysis(), structural_path=structural_path,
                selected_details=selected_details, preview_mode="enabled" in (preview_selection or []),
                preview_rod_diameter_m=preview_diameter_m,
                include_source_pipes="enabled" in (pipe_selection or []),
                progress=report_task_progress)
        except (ValueError, RuntimeError) as exc:
            return no_update, str(exc)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            combined = archive.read("all.ifc") if checking else None
        if checking:
            from .mcp_study import call_collision_check

            try:
                report = call_collision_check(_analysis(), report_task_progress, design_caches,
                                              combined, structural_name)
            except (ValueError, RuntimeError) as exc:
                return no_update, f"Collision check failed: {exc}"
            if report.get("check_status") == "NO_RODS":
                return no_update, (
                    "Collision check could not assess rod clashes: the generated IFC contains no rods. "
                    "Enable schematic preview rods or provide selected rod geometry, then run the check again. "
                    f"{report.get('rod_geometry_missing', 0)} rod elements had unavailable geometry. "
                    f"{manifest['exported_segments']}/{manifest['requested_segments']} duct segments were exported.")
            output = io.BytesIO(content)
            with zipfile.ZipFile(output, "a", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("collisions.bcf", base64.b64decode(report.pop("bcf_base64")))
                archive.writestr("collision_report.json", json.dumps(report, indent=2))
                source_models = sorted({issue["source_model"] for issue in report["issues"]})
                archive.writestr("OPEN_BCF.txt", "\n".join([
                    "BCF 2.1 collision review",
                    "",
                    "Extract this ZIP. Load all.ifc and the original source IFC model(s) listed below",
                    "in the same BIM viewer project, then import collisions.bcf.",
                    "BCF viewpoints reference IFC GUIDs; the BCF file does not contain model geometry.",
                    "Each topic also contains a rendered snapshot.png for visual review.",
                    "",
                    "Required source IFC model(s):",
                    *(f"- {name}" for name in source_models),
                    "",
                    "The original IFC models are not copied into this ZIP.",
                ]) + "\n")
            content = output.getvalue()
            message = (f"Checked {report['rod_count']} generated rods ({report['generated_count']} support elements) against "
                       f"{report['source_count']} BIM elements: {len(report['issues'])} rod penetrations away from end caps. "
                       f"{report.get('rod_geometry_missing', 0)} rod elements had unavailable geometry. "
                       f"{len(report.get('excluded_same_assembly', []))} same-assembly overlaps excluded. "
                       f"{len(report.get('excluded_intended_connections', []))} intended connections excluded. "
                       f"{len(report.get('excluded_rod_endpoints', []))} rod endpoint contacts excluded. "
                       f"{len(report.get('excluded_non_rod_pairs', []))} non-rod overlaps excluded. "
                       f"{len(report.get('excluded_hollow_openings', []))} hollow-opening contacts excluded. "
                       f"{report.get('unconfirmed_surface_intersections', 0)} surface-only contacts excluded. "
                       f"{report['contacts_without_proven_penetration']} nearby contacts excluded. "
                       f"{len(report['missing_geometry'])} elements lacked usable geometry.")
            filename = "uc1_area_collision_review.zip"
            save_export(session, content, filename)
            return dcc.send_bytes(content, filename), message
        pipe_note = (f" and all_with_pipes.ifc ({manifest['duct_elements']} source duct segments, "
                     f"{manifest['duct_fittings']} duct fittings, "
                     f"{manifest['pipe_elements']} source pipe elements including "
                     f"{manifest['pipe_fittings']} pipe fittings, and the generated supports; "
                     f"{manifest['pipe_bend_preview_clamps']} schematic pipe bend clamp candidates, "
                     f"{manifest['duct_bend_preview_clamps']} schematic duct bend clamp candidates, "
                     f"{manifest['terminal_end_preview_clamps']} pipe terminal-end support candidates, "
                     f"{sum(row['status'] == 'REVIEW' for row in manifest['pipe_bend_support_reviews'])} source bends need support review; "
                     f"{sum(row['status'] == 'NOT_FIT' for row in manifest['pipe_bend_support_reviews'] + manifest['duct_bend_support_reviews'])} bends did not fit the two-side rule; "
                     f"{len(manifest['missing_duct_geometry'])} focused pieces lacked usable geometry)"
                     if manifest["all_with_pipes_file"] else "")
        context_note = (f" plus {len(manifest['context_support_files'])} context ducts with bend support candidates"
                        if manifest.get("context_support_files") else "")
        message = (f"Exported {manifest['exported_segments']}/{manifest['requested_segments']} source duct segments"
                   f"{context_note} "
                   f"with support candidates on {manifest['supported_segments']}. "
                   f"The ZIP includes combined all.ifc{pipe_note} and constructability_report.json "
                   f"({manifest['checked_supports']} supports checked against R01–R06: "
                   f"{manifest['constructability_status_counts']['PASS']} PASS, "
                   f"{manifest['constructability_status_counts']['FAIL']} FAIL, "
                   f"{manifest['constructability_status_counts']['REVIEW']} REVIEW); "
                   "the manifest lists segments needing review or with study errors.")
        filename = "uc1_area_support_study.zip"
        save_export(session, content, filename)
        if "enabled" in (pipe_selection or []):
            return None, message + " The large ZIP is ready through the Download link."
        return dcc.send_bytes(content, filename), message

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
