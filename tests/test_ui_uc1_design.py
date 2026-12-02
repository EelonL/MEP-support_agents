"""The UC1 study only calculates what the selected IFC geometry supports."""

from ui_uc1 import design_case
from ui_uc1.design_case import design_case_segment
from mep_support.design.round_duct import design_round_duct_segment
from mep_support.research.hostgeom import HostMesh
from mep_support.provenance import Provenance, Sourced
from types import SimpleNamespace
import numpy as np


def _analysis(element):
    return {"extractions": [type("Extraction", (), {"elements": [element]})()],
            "topology": {"nodes": [{"id": element.uid}]}}


def test_cable_tray_cannot_enter_duct_calculator(make_model, extract):
    model = make_model()
    model.tray("tray", (0, 0, 0), (2, 0, 0))
    element = extract(model).elements[0]
    result = design_case_segment(_analysis(element), element.uid)
    assert result["status"] == "REVIEW"
    assert "cable-tray" in result["reasons"][0]
    assert [step["step"] for step in result["step_durations"]] == ["Checking IFC inputs and geometry"]
    assert result["step_durations"][0]["seconds"] >= 0


def test_segment_timing_records_each_completed_phase(monkeypatch):
    clock = iter((0.0, 0.2, 0.7, 1.0, 1.0))
    monkeypatch.setattr(design_case, "perf_counter", lambda: next(clock))

    def calculate(_analysis, _uid, progress, **_kwargs):
        progress("Loading hosts")
        progress("Calculating layout")
        return {"status": "UNRESOLVED", "element_uid": "duct"}

    monkeypatch.setattr(design_case, "_design_case_segment", calculate)
    messages = []
    result = design_case.design_case_segment({}, "duct", progress=messages.append)
    assert result["step_durations"] == [
        {"step": "Checking IFC inputs and geometry", "seconds": 0.2},
        {"step": "Loading hosts", "seconds": 0.5},
        {"step": "Calculating layout", "seconds": 0.3},
    ]
    assert result["duration_seconds"] == 1.0
    assert sum("Completed step:" in message for message in messages) == 3


def test_unmeasured_duct_cannot_get_invented_supports(make_model, extract):
    model = make_model()
    model.duct("duct", (0, 0, 0), (2, 0, 0))
    element = extract(model).elements[0]
    element.derived.start = None
    result = design_case_segment(_analysis(element), element.uid)
    assert result["status"] == "REVIEW"
    assert "design" not in result
    assert any("geometry" in reason for reason in result["reasons"])


def test_round_duct_gets_candidate_stations_without_invented_loads(make_model, extract):
    model = make_model()
    model.duct("round duct", (0, 0, 0), (4, 0, 0))
    element = extract(model).elements[0]
    element.source.dimensions.width = None
    element.source.dimensions.height = None
    element.source.dimensions.diameter = Sourced(value=0.25, unit="m", provenance=Provenance.IFC,
                                                 origin="synthetic round diameter")
    bundle = SimpleNamespace(statements=[])
    vertices = np.array([[0, -1, 2], [5, -1, 2], [5, 1, 2], [0, 1, 2]], dtype=float)
    slab = HostMesh("synthetic", "slab", "IfcSlab", "IfcSlab", "slab above", "Level 03",
                    vertices, np.array([[0, 1, 2], [0, 2, 3]]), vertices.min(0), vertices.max(0))
    design = design_round_duct_segment(bundle, element, [slab])

    assert design["design_status"] == "CANDIDATE_STATIONS_ONLY"
    assert design["duct"]["diameter"]["provenance"] == "IFC"
    assert design["n_supports"] == 3
    assert all(s["host_candidate"]["classification"] == "GEOMETRIC_HOST_CANDIDATE"
               and s["channel_check"]["status"] == "NOT_CHECKED"
               for s in design["supports"])
    assert design["bill_of_materials"] == []
    start, end = design["duct"]["centreline"].values()
    for support in design["supports"]:
        fraction = support["station_m"] / design["duct"]["length_m"]
        assert np.allclose(support["centre"], np.array(start) + fraction * (np.array(end) - start), atol=1e-3)
        assert support["centre_source"]["provenance"] == "DERIVED"


def test_round_layout_adds_missing_elbow_station_and_keeps_context(make_model, extract):
    model = make_model()
    model.duct("round duct", (0, 0, 2), (4, 0, 2))
    duct = extract(model).elements[0]
    duct.source.dimensions.width = None
    duct.source.dimensions.height = None
    duct.source.dimensions.diameter = Sourced(value=0.25, unit="m", provenance=Provenance.IFC,
                                              origin="synthetic round diameter")
    fitting = {"station_m": 1.25, "fitting_uid": "model:bend", "connection_source": "GEOMETRIC_INFERENCE",
               "status": "REVIEW", "required_distance_m": None}
    design = design_round_duct_segment(SimpleNamespace(statements=[]), duct, [], fitting_candidates=[fitting])
    assert design["n_supports"] == 4
    assert [row["station_m"] for row in design["supports"]] == [0.3, 1.25, 2.0, 3.7]
    assert design["supports"][1]["fitting_context"] == [fitting]


def test_named_round_duct_uses_bounds_without_inventing_diameter(make_model, extract):
    model = make_model()
    model.duct("Pyöreä kanava", (0, 0, 0), (2, 0, 0))
    element = extract(model).elements[0]
    element.source.dimensions.width = None
    element.source.dimensions.height = None
    element.source.dimensions.diameter = None
    design = design_round_duct_segment(SimpleNamespace(statements=[]), element, [])
    assert design["duct"]["diameter"] is None
    assert design["duct"]["diameter_mm"] is None
    assert design["supports"][0]["host_ray_start"][2] == round(element.derived.bbox_max.value[2], 4)
    assert all(row["name"] != "duct_diameter" for row in design["tagged_inputs"])


def test_unclassified_section_needs_review(make_model, extract):
    model = make_model()
    model.duct("unclassified", (0, 0, 0), (2, 0, 0))
    element = extract(model).elements[0]
    element.source.dimensions.width = None
    element.source.dimensions.height = None
    element.source.dimensions.diameter = None
    result = design_case_segment(_analysis(element), element.uid)
    assert result["status"] == "REVIEW"
    assert any("missing dimensions" in reason for reason in result["reasons"])


def test_round_area_study_works_without_unrelated_fischer_catalog(make_model, extract, monkeypatch, tmp_path):
    model = make_model()
    model.pipe("Round duct", (0, 0, 2), (4, 0, 2), diameter=0.25, cls="IfcDuctSegment")
    path = tmp_path / "round.ifc"
    model.save(path)
    element = extract(model).elements[0]
    monkeypatch.setattr(design_case, "ROOT", tmp_path)  # no manufacturer files
    monkeypatch.setattr(design_case, "cache_path", lambda *_args, **_kwargs: tmp_path / "probe.json.gz")
    monkeypatch.setattr(design_case, "load_bundle", lambda _root: (_ for _ in ()).throw(
        AssertionError("round geometry must not load the complete catalog bundle")))
    result = design_case_segment(_analysis(element), element.uid,
                                 study_source=(element, path, "synthetic"))
    assert result["status"] == "UNRESOLVED"
    assert result["design"]["n_supports"] > 0
    assert any("Optional ETS NORD statement context unavailable" in note
               for note in result["validation_notes"])


def test_rectangular_study_reports_missing_required_catalog(make_model, extract, monkeypatch):
    model = make_model()
    model.duct("Rectangular duct", (0, 0, 2), (4, 0, 2), width=0.4, height=0.3)
    element = extract(model).elements[0]
    monkeypatch.setattr(design_case, "load_bundle", lambda _root: (_ for _ in ()).throw(
        FileNotFoundError("manufacturer.json")))
    result = design_case_segment(_analysis(element), element.uid)
    assert result["status"] == "REVIEW"
    assert "manufacturer.json" in result["reasons"][0]
