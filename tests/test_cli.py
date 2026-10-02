import json

import pytest
from typer.testing import CliRunner

from mep_support.cli import app

runner = CliRunner()


@pytest.fixture
def ifc_path(make_model, tmp_path):
    m = make_model()
    _, _, b1 = m.pipe("P1", (0, 0, 3), (2, 0, 3), system="CW", ports=True)
    _, a2, _ = m.pipe("P2", (2, 0, 3), (2, 3, 3), system="CW", ports=True)
    m.connect(b1, a2)
    m.pipe("P3", (5, 0, 3), (6, 0, 3), system="CW")
    m.pipe("P4", (6.01, 0, 3), (8, 0, 3), system="CW")
    m.structural("IfcSlab")
    return m.save(tmp_path / "model.ifc")


def test_missing_file_gives_helpful_message():
    res = runner.invoke(app, ["inspect", "does_not_exist.ifc"])
    assert res.exit_code == 2
    assert "data/ifc" in res.output.replace("\\", "/")


def test_inspect_prints_and_writes_json(ifc_path, tmp_path):
    out = tmp_path / "report.json"
    res = runner.invoke(app, ["inspect", ifc_path, "--json", str(out)])
    assert res.exit_code == 0, res.output
    assert "IFC4" in res.output
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["schema_name"] == "IFC4"
    assert rep["mep_class_counts"]["IfcPipeSegment"] == 4
    assert rep["structural"]["class_counts"]["IfcSlab"] == 1
    assert rep["units"]["scale_to_metre"] == pytest.approx(0.001)


def test_topology_writes_all_outputs(ifc_path, tmp_path):
    j, g, h = tmp_path / "t.json", tmp_path / "t.graphml", tmp_path / "t.html"
    res = runner.invoke(app, ["topology", ifc_path, "--json", str(j), "--graphml", str(g), "--html", str(h)])
    assert res.exit_code == 0, res.output
    assert "Connected components" in res.output
    data = json.loads(j.read_text(encoding="utf-8"))
    assert data["diagnostics"]["edge_counts"] == {"IFC_PORT": 1, "GEOMETRIC_INFERENCE": 1}
    assert g.read_text(encoding="utf-8").startswith("<?xml")
    html = h.read_text(encoding="utf-8")
    assert "plotly" in html.lower() and "GEOMETRIC_INFERENCE" in html


def test_topology_tolerance_option(ifc_path):
    res = runner.invoke(app, ["topology", ifc_path, "--tolerance", "0.001"])
    assert res.exit_code == 0, res.output
    assert "1.0 mm" in res.output
