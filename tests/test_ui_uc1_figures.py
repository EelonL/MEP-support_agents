"""UC1 issue markers use only diagnostic or recorded element locations."""

import json
import sys
from types import ModuleType, SimpleNamespace

from ui_uc1.figures import issues, located_issues, make_figure


def test_located_issues_preserve_targets_and_skip_missing_geometry():
    nodes = [{"id": "duct", "ref_xyz": [1, 2, 3]}, {"id": "unlocated", "ref_xyz": None}]
    topology = {"diagnostics": {
        "ambiguous_connections": [{"uid": "duct", "slot": "END", "xyz": [4, 5, 6], "candidates": []}],
        "potential_discontinuities": [], "dead_ends": [],
        "isolated": [{"uid": "duct", "ifc_class": "IfcDuctSegment"}],
        "elements_without_geometry": ["unlocated"],
    }}
    rows = issues(topology, {"duct", "unlocated"})
    points = located_issues(topology, nodes, rows)

    assert [(point["kind"], point["xyz"]) for point in points] == [
        ("Ambiguous connection", [4, 5, 6]), ("Isolated element", [1, 2, 3])]
    assert [json.loads(point["target"]) for point in points] == [
        ["issue", "ambiguous_connections", 0], ["issue", "isolated", 0]]
    assert len(rows) == 3  # The unlocated issue remains available in the table.


def test_dead_end_is_presented_as_unmatched_not_confirmed_opening():
    topology = {"diagnostics": {"dead_ends": [
        {"uid": "duct", "slot": "END", "xyz": [1, 2, 3], "ifc_class": "IfcDuctSegment"},
    ]}}

    rows = issues(topology, {"duct"})

    assert rows == [{"kind": "Unmatched end", "element": "duct",
                     "description": "END · IfcDuctSegment", "target": '["issue", "dead_ends", 0]'}]


def test_ambiguous_issue_summarizes_candidate_count_and_distance():
    topology = {"diagnostics": {"ambiguous_connections": [
        {"uid": "duct", "slot": "START", "candidates": [
            {"uid": "a", "distance_m": 0.009}, {"uid": "b", "distance_m": 0.014},
        ]},
    ]}}

    rows = issues(topology, {"duct"})

    assert rows[0]["kind"] == "Ambiguous connection"
    assert rows[0]["description"] == "START · 2 plausible partners; closest 0.009 m"


def test_issue_markers_are_red_until_their_target_is_selected(monkeypatch):
    class Figure:
        def __init__(self):
            self.data = []

        def add_trace(self, trace):
            self.data.append(trace)

        def update_layout(self, **_kwargs):
            pass

    go = ModuleType("plotly.graph_objects")
    go.Figure = Figure
    go.Scatter3d = lambda **kwargs: SimpleNamespace(**kwargs)
    plotly = ModuleType("plotly")
    plotly.graph_objects = go
    monkeypatch.setitem(sys.modules, "plotly", plotly)
    monkeypatch.setitem(sys.modules, "plotly.graph_objects", go)

    nodes = [{"id": "duct", "ref_xyz": [1, 2, 3], "start": None, "end": None,
              "domain": "DUCT", "ifc_class": "IfcDuctSegment"}]
    points = [{"xyz": [1, 2, 3], "target": '["issue", "isolated", 0]',
               "kind": "Isolated element", "element": "duct"},
              {"xyz": [2, 3, 4], "target": '["issue", "dead_ends", 0]',
               "kind": "Unmatched end", "element": "duct"}]
    initial = make_figure(nodes, [], points)
    selected = make_figure(nodes, [], points, points[0]["target"])

    initial_marker = next(trace for trace in initial.data if trace.name == "Issues to review").marker
    assert initial_marker["color"] == "#f43f5e"
    assert initial_marker["symbol"] == "circle"
    assert initial_marker["size"] == 6
    assert initial_marker["line"]["width"] == 2
    assert not any(trace.name == "Selected issue" for trace in initial.data)
    assert next(trace for trace in selected.data if trace.name == "Selected issue").customdata == [points[0]["target"]]
    selected_issue = next(trace for trace in selected.data if trace.name == "Selected issue")
    assert selected_issue.marker["color"] == "#facc15"
    assert selected_issue.marker["size"] == 9
    assert next(trace for trace in selected.data if trace.name == "Selected issue").marker["symbol"] == "circle"
    assert next(trace for trace in selected.data if trace.name == "Issues to review").customdata == [points[1]["target"]]


def test_fittings_and_selected_nodes_use_large_round_markers(monkeypatch):
    class Figure:
        def __init__(self):
            self.data = []

        def add_trace(self, trace):
            self.data.append(trace)

        def update_layout(self, **_kwargs):
            pass

    go = ModuleType("plotly.graph_objects")
    go.Figure = Figure
    go.Scatter3d = lambda **kwargs: SimpleNamespace(**kwargs)
    plotly = ModuleType("plotly")
    plotly.graph_objects = go
    monkeypatch.setitem(sys.modules, "plotly", plotly)
    monkeypatch.setitem(sys.modules, "plotly.graph_objects", go)

    nodes = [{"id": "fitting", "ref_xyz": [1, 2, 3], "start": None, "end": None,
              "domain": "DUCT", "category": "FITTING", "ifc_class": "IfcDuctFitting", "name": "elbow"}]
    figure = make_figure(nodes, [], selected_target=json.dumps(["node", "fitting"]))
    fitting = next(trace for trace in figure.data if trace.name == "Fittings · larger circles")
    selected = next(trace for trace in figure.data if trace.name == "Selected element")
    assert fitting.marker["symbol"] == "circle"
    assert fitting.marker["size"] == 9
    assert fitting.marker["color"] == ["#22d3ee"]
    assert selected.marker["symbol"] == "circle"
    assert selected.marker["size"] == 14
