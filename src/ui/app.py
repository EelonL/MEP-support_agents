"""Dash application. All engineering results come from mep_support or saved artifacts."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from dash import Dash, Input, Output, State, dash_table, dcc, html, no_update

from mep_support.topology.io import write_graphml

from .data import IFC_DIR, analyse, analysis_key, available_ifcs, available_runs, load_run, save_uploaded_ifc, uploaded_name
from .figures import filtered_topology, issues, make_figure


def _options(values: list[str]) -> list[dict]:
    return [{"label": value, "value": value} for value in values]


def _ifc_options() -> list[dict]:
    options = []
    for value in available_ifcs():
        path = Path(value)
        original = uploaded_name(IFC_DIR / path)
        label = f"{original}{path.suffix} · uploaded {path.stem[:6]}" if original else value
        options.append({"label": label, "value": value})
    return options


def _analysis(selection: dict | None) -> dict | None:
    if not selection:
        return None
    return analyse(analysis_key(selection["files"], selection["tolerance_m"]))


def _box(title: str, value: object) -> html.Div:
    return html.Div([html.Span(title), html.Strong(str(value))], className="stat")


def _pretty(value: object) -> html.Pre:
    return html.Pre(json.dumps(value, ensure_ascii=False, indent=2), className="detail-json")


def create_app() -> Dash:
    app = Dash(__name__, title="MEP model explorer", assets_folder=str(Path(__file__).parent / "assets"))
    app.layout = html.Div([
        dcc.Store(id="analysis-key"),
        html.Header([html.Div([html.H1("MEP model explorer"), html.P("IFC inspection, topology, and saved research runs")]),
                     html.Span("Local · files stay here", className="badge")]),
        dcc.Tabs([
            dcc.Tab(label="Inspect & explore", children=[
                html.Div([
                    html.Section([
                        html.H2("1 · Choose IFC files"),
                        html.P("Choose IFC files from your computer or use files already in data/ifc. Nothing is downloaded."),
                        dcc.Upload(id="upload-ifc", multiple=True, accept=".ifc", className="upload-box",
                                   children=html.Div(["Drop IFC files here or ", html.Span("browse your computer", className="upload-link")])),
                        html.P("IFC STEP files only · 100 MB maximum per file", className="note"),
                        html.P(id="upload-status", role="status"),
                        dcc.Dropdown(id="files", options=_ifc_options(), multi=True,
                                     placeholder="Select one or more IFC files"),
                        html.Label("Inference tolerance (m)", htmlFor="tolerance"),
                        dcc.Input(id="tolerance", type="number", min=0.0001, step=0.001, value=0.025),
                        html.Button("Analyse files", id="analyse", n_clicks=0, className="primary"),
                        dcc.Loading(html.P(id="analysis-status", role="status"), type="circle"),
                        html.P("Multiple IFC files must already share a coordinate system; topology does not register them.", className="note"),
                    ], className="card controls"),
                    html.Section([
                        html.H2("2 · Model quality"),
                        html.Div(id="summary", children="Choose files and run analysis."),
                    ], className="card summary"),
                ], className="top-grid"),
                html.Div([
                    html.Section([
                        html.Div([html.H2("3 · Topology"),
                                  html.Div([html.Button("Download JSON", id="export-json", n_clicks=0),
                                            html.Button("Download GraphML", id="export-graphml", n_clicks=0)], className="actions")], className="section-head"),
                        html.Div([
                            dcc.Dropdown(id="model-filter", placeholder="All models", clearable=True),
                            dcc.Dropdown(id="system-filter", placeholder="All systems", clearable=True),
                            dcc.Dropdown(id="domain-filter", placeholder="All domains", clearable=True),
                            dcc.Dropdown(id="edge-filter", placeholder="All edge sources", clearable=True),
                        ], className="filters"),
                        dcc.Graph(id="topology", figure=make_figure([], []), config={"displaylogo": False}, style={"height": "540px"}),
                        html.P("Solid green/blue = IFC link · dashed orange = inferred · dotted red = ambiguous. Select a marker for source details.", className="note"),
                    ], className="card scene"),
                    html.Section([html.H2("Selection"), html.Div(id="detail", children="Select an element, connection, or issue.")], className="card detail"),
                ], className="explore-grid"),
                html.Section([html.H2("Issues to review"),
                              dash_table.DataTable(id="issues", columns=[{"name": "Issue", "id": "kind"},
                                                                         {"name": "Element", "id": "element"},
                                                                         {"name": "Note", "id": "description"},
                                                                         {"name": "Target", "id": "target"}],
                                                   hidden_columns=["target"], data=[], page_size=12, cell_selectable=True,
                                                   style_cell={"textAlign": "left", "whiteSpace": "normal", "height": "auto"},
                                                   style_table={"overflowX": "auto"})], className="card"),
            ]),
            dcc.Tab(label="Saved run review", children=[
                html.Section([html.H2("Review an existing run"),
                              html.P("Displays recorded results. A partial or failed layout is never presented as valid."),
                              dcc.Dropdown(id="run", options=_options(available_runs()), placeholder="Select a saved design run"),
                              html.Div(id="run-detail")], className="card run-card"),
            ]),
        ]),
        dcc.Download(id="json-download"), dcc.Download(id="graphml-download"),
        html.Footer("Research software · geometry and checks are computed by the deterministic Python core · no structural or code-compliance claim"),
    ], className="app-shell")

    @app.callback(Output("files", "options"), Output("files", "value"), Output("upload-status", "children"),
                  Input("upload-ifc", "contents"), State("upload-ifc", "filename"), State("files", "value"),
                  prevent_initial_call=True)
    def receive_files(contents, filenames, selected):
        if not contents:
            return no_update, no_update, no_update
        payloads = contents if isinstance(contents, list) else [contents]
        names = filenames if isinstance(filenames, list) else [filenames]
        if len(payloads) != len(names):
            return no_update, no_update, "Upload failed: file names did not match the received data."
        saved, errors = [], []
        for name, payload in zip(names, payloads):
            try:
                saved.append(save_uploaded_ifc(name, payload))
            except (ValueError, OSError) as exc:
                errors.append(str(exc))
        chosen = list(dict.fromkeys([*(selected or []), *saved]))
        message = []
        if saved:
            message.append(f"Added {len(saved)} IFC file(s). Click Analyse files to inspect them.")
        message.extend(errors)
        return _ifc_options(), chosen, html.Div([html.P(line) for line in message])

    @app.callback(Output("analysis-key", "data"), Output("analysis-status", "children"),
                  Input("analyse", "n_clicks"), State("files", "value"), State("tolerance", "value"), prevent_initial_call=True)
    def start_analysis(_clicks, files, tolerance):
        try:
            names = files or []
            key = analysis_key(names, float(tolerance))
            result = analyse(key)
            return {"files": names, "tolerance_m": float(tolerance)}, f"Analysed {len(result['reports'])} file(s)."
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            return None, str(exc)

    @app.callback(Output("summary", "children"), Output("model-filter", "options"),
                  Output("system-filter", "options"), Output("domain-filter", "options"), Output("edge-filter", "options"),
                  Input("analysis-key", "data"))
    def update_summary(selection):
        result = _analysis(selection)
        if result is None:
            return "Choose files and run analysis.", [], [], [], []
        reports = result["reports"]
        topo = result["topology"]
        diag = topo["diagnostics"]
        cards = html.Div([
            _box("Elements", diag["node_count"]), _box("Components", len(diag["components"])),
            _box("Inferred edges", diag["edge_counts"].get("GEOMETRIC_INFERENCE", 0)),
            _box("Ambiguous points", len(diag["ambiguous_connections"])),
            _box("Geometry failures", sum(len(r["geometry_failures"]) for r in reports)),
        ], className="stats")
        sections = [cards]
        for report in reports:
            sections.append(html.Details([
                html.Summary(f"{report['model_id']} · {report['schema_name']} · {report['units']['length_unit']}"),
                html.P(report["coordinate_system"]),
                html.H3("Findings"), html.Ul([html.Li(x) for x in report["findings"]]) if report["findings"] else html.P("No findings recorded."),
                html.H3("MEP classes"), _pretty(report["mep_class_counts"]),
                html.H3("Structural classes"), _pretty(report["structural"]),
                html.H3("Systems and storeys"), _pretty({"systems": report["systems"], "storeys": report["storeys"]}),
                html.H3("Georeference"), _pretty(report["georeference"]),
                html.H3("Missing data"), _pretty(report["missing_data"]),
                html.H3("Assumptions"), _pretty(report["assumptions"]),
                html.H3("Geometry failures"), _pretty(report["geometry_failures"]),
            ]))
        nodes = topo["nodes"]
        return (sections, _options(sorted({n["model_id"] for n in nodes})),
                _options(sorted({s for n in nodes for s in n.get("systems", [])})),
                _options(sorted({n["domain"] for n in nodes if n.get("domain")})),
                _options(sorted(diag["edge_counts"])))

    @app.callback(Output("issues", "data"),
                  Input("analysis-key", "data"), Input("model-filter", "value"), Input("system-filter", "value"),
                  Input("domain-filter", "value"), Input("edge-filter", "value"))
    def update_issues(selection, model, system, domain, edge_source):
        result = _analysis(selection)
        if result is None:
            return []
        nodes, _edges = filtered_topology(result["topology"], model, system, domain, edge_source)
        return issues(result["topology"], {n["id"] for n in nodes})

    @app.callback(Output("topology", "figure"),
                  Input("analysis-key", "data"), Input("model-filter", "value"), Input("system-filter", "value"),
                  Input("domain-filter", "value"), Input("edge-filter", "value"),
                  Input("issues", "active_cell"), State("issues", "data"))
    def update_scene(selection, model, system, domain, edge_source, active, rows):
        result = _analysis(selection)
        if result is None:
            return make_figure([], [])
        nodes, edges = filtered_topology(result["topology"], model, system, domain, edge_source)
        selected_uid = None
        if active and rows and active["row"] < len(rows):
            selected_uid = rows[active["row"]].get("element")
        return make_figure(nodes, edges, selected_uid)

    @app.callback(Output("detail", "children"), Input("topology", "clickData"), Input("issues", "active_cell"),
                  State("issues", "data"), State("analysis-key", "data"))
    def show_detail(click, active, rows, selection):
        from dash import ctx

        result = _analysis(selection)
        if result is None:
            return "Select an element, connection, or issue."
        token = None
        if ctx.triggered_id == "issues" and active and rows and active["row"] < len(rows):
            token = rows[active["row"]].get("target")
        elif click and click.get("points"):
            token = click["points"][0].get("customdata")
        if not token:
            return "Select an element, connection, or issue."
        try:
            target = json.loads(token)
            if target[0] == "node":
                element = result["elements"][target[1]]
                return [html.H3(element["source"].get("name") or element["source"]["ifc_class"]),
                        html.P(target[1], className="mono"),
                        html.H4("IFC source"), _pretty(element["source"]),
                        html.H4("Derived geometry"), _pretty(element["derived"]),
                        html.H4("Domain and provenance"), _pretty(element.get("domain"))]
            if target[0] == "edge":
                edge = next(e for e in result["topology"]["edges"] if (e["u"], e["v"], e["key"]) == tuple(target[1:]))
                return [html.H3("Connection"), html.P(edge["source"]),
                        html.P("Ambiguous geometric inference" if edge.get("ambiguous") else ""), _pretty(edge)]
            if target[0] == "issue":
                item = result["topology"]["diagnostics"][target[1]][target[2]]
                return [html.H3(target[1].replace("_", " ").title()), _pretty(item)]
        except (ValueError, KeyError, IndexError, StopIteration, TypeError):
            pass
        return "Selection is no longer available."

    @app.callback(Output("run-detail", "children"), Input("run", "value"))
    def show_run(name):
        if not name:
            return "Select a run to review its recorded result."
        try:
            data = load_run(name)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            return html.P(str(exc), className="error")
        final = data["final_design"] or {}
        unresolved = data["unresolved_decisions"] or {}
        metrics = data["metrics"] or {}
        status = final.get("status", "UNKNOWN")
        return [html.Div([html.Strong(f"{status} · {'recorded accepted layout' if final.get('accepted') else 'not a valid layout'}"),
                          html.P(final.get("statement", "No status statement recorded."))],
                         className="result-banner" + (" accepted" if final.get("accepted") else " failed")),
                html.Div([_box("Supports", len(final.get("supports", []))),
                          _box("Unresolved checks", len(unresolved.get("unresolved_checks", []))),
                          _box("Runtime (s)", metrics.get("runtime_s", "unknown"))], className="stats"),
                html.Details([html.Summary("Unresolved decisions"), _pretty(unresolved)], open=True),
                html.Details([html.Summary("Validation"), _pretty(data["layout_validation"])], open=True),
                html.Details([html.Summary("Supports and source traces"), _pretty({"supports": final.get("supports"),
                                                                                   "support_traces": final.get("support_traces")})]),
                html.Details([html.Summary("Assumptions used"), _pretty(data["assumptions_used"])]),
                html.Details([html.Summary("Bill of materials · recorded status"), _pretty(data["bill_of_materials"])]),
                html.Details([html.Summary("Metrics"), _pretty(metrics)]),
                html.P("This interface does not assert structural engineering or code compliance.", className="note")]

    @app.callback(Output("json-download", "data"), Input("export-json", "n_clicks"),
                  State("analysis-key", "data"), prevent_initial_call=True)
    def export_json(_clicks, selection):
        result = _analysis(selection)
        if result is None:
            return no_update
        return dcc.send_string(json.dumps(result["topology"], indent=2, ensure_ascii=False), "topology.json")

    @app.callback(Output("graphml-download", "data"), Input("export-graphml", "n_clicks"),
                  State("analysis-key", "data"), prevent_initial_call=True)
    def export_graphml(_clicks, selection):
        result = _analysis(selection)
        if result is None:
            return no_update
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "topology.graphml"
            write_graphml(result["result"], path)
            return dcc.send_bytes(path.read_bytes(), "topology.graphml")

    return app
