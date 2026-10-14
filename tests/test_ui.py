"""UI adapters must preserve deterministic results and their provenance."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from ui import data
from ui.figures import filtered_topology, issues


def test_local_ifc_analysis_keeps_inference_and_missing_data(make_model, tmp_path, monkeypatch):
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    data.analyse.cache_clear()
    model = make_model()
    model.pipe("A", (0, 0, 3), (2, 0, 3))
    model.pipe("B", (2.01, 0, 3), (4, 0, 3))
    model.save(tmp_path / "small.ifc")

    result = data.analyse(data.analysis_key(["small.ifc"], 0.025))
    assert result["topology"]["diagnostics"]["edge_counts"]["GEOMETRIC_INFERENCE"] == 1
    edge = next(e for e in result["topology"]["edges"] if e["source"] == "GEOMETRIC_INFERENCE")
    assert edge["provenance"] == "DERIVED"
    assert result["reports"][0]["missing_data"]
    element = next(iter(result["elements"].values()))
    assert element["source"]["dimensions"]["diameter"]["provenance"] == "IFC"
    assert element["source"]["dimensions"]["ifc_length"] is None
    nodes, edges = filtered_topology(result["topology"], edge_source="GEOMETRIC_INFERENCE")
    assert len(nodes) == 2 and len(edges) == 1
    assert edges[0]["source"] == "GEOMETRIC_INFERENCE"
    data.analyse.cache_clear()


def test_ifc_picker_cannot_escape_configured_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    (tmp_path.parent / "outside.ifc").write_text("not a model", encoding="utf-8")
    with pytest.raises(ValueError):
        data.resolve_ifcs(["../outside.ifc"])


def test_browser_upload_is_selectable_and_analysed(make_model, tmp_path, monkeypatch):
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    data.analyse.cache_clear()
    model = make_model()
    model.pipe("Uploaded pipe", (0, 0, 3), (2, 0, 3))
    source = Path(model.save(tmp_path / "source.ifc"))
    payload = "data:application/octet-stream;base64," + base64.b64encode(source.read_bytes()).decode("ascii")

    picked = data.save_uploaded_ifc(r"C:\models\pipe.ifc", payload)
    assert picked.startswith("uploads/") or picked.startswith("uploads\\")
    assert picked in data.available_ifcs()
    assert data.resolve_ifcs([picked])[0].read_bytes() == source.read_bytes()
    result = data.analyse(data.analysis_key([picked], 0.025))
    assert result["topology"]["diagnostics"]["node_count"] == 1
    assert result["reports"][0]["model_id"] == "pipe"
    data.analyse.cache_clear()


def test_browser_upload_rejects_wrong_type_and_oversize(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    payload = "data:application/octet-stream;base64," + base64.b64encode(b"ISO-10303-21;\nEND-ISO-10303-21;").decode("ascii")
    with pytest.raises(ValueError, match="extension"):
        data.save_uploaded_ifc("notes.txt", payload)
    monkeypatch.setattr(data, "MAX_UPLOAD_BYTES", 8)
    with pytest.raises(ValueError, match="upload limit"):
        data.save_uploaded_ifc("model.ifc", payload)
    assert not (tmp_path / "uploads").exists()


def test_issue_row_points_to_original_diagnostic():
    topology = {"diagnostics": {"ambiguous_connections": [{"uid": "hidden", "slot": "end"},
                                                            {"uid": "shown", "slot": "start", "candidates": []}],
                                "potential_discontinuities": [], "dead_ends": [], "isolated": [],
                                "elements_without_geometry": []}}
    row = issues(topology, {"shown"})[0]
    assert json.loads(row["target"]) == ["issue", "ambiguous_connections", 1]


def test_saved_run_reviewer_keeps_rejected_status(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "OUTPUT_DIR", tmp_path)
    run = tmp_path / "run1"
    run.mkdir()
    (run / "final_design.json").write_text(json.dumps({"accepted": False, "status": "FAIL", "supports": []}), encoding="utf-8")
    assert data.available_runs() == ["run1"]
    assert data.load_run("run1")["final_design"]["accepted"] is False
    with pytest.raises(ValueError):
        data.load_run("../elsewhere")
