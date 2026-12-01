"""Elbow candidates use measured axes and retain topology provenance."""

from ui_uc1.fitting_layout import round_elbow_candidates


def _element(cls, start=None, end=None, centroid=None, name="", system="302TK01"):
    derived = {}
    for key, value in (("start", start), ("end", end), ("centroid", centroid)):
        if value is not None:
            derived[key] = {"value": value, "provenance": "DERIVED", "origin": "synthetic IFC"}
    return {"source": {"ifc_class": cls, "name": name,
                       "systems": [{"guid": system}]}, "derived": derived}


def test_round_elbow_has_one_candidate_on_each_adjacent_straight():
    first, bend, second = "model:first", "model:bend", "model:second"
    analysis = {"elements": {
        first: _element("IfcDuctSegment", [0, 0, 2], [4, 0, 2]),
        bend: _element("IfcDuctFitting", centroid=[4, 0, 2], name="Pyöreä kanava - Kulmayhde"),
        second: _element("IfcDuctSegment", [4, 0, 2], [4, 4, 2]),
    }, "topology": {"edges": [
        {"u": first, "v": bend, "source": "GEOMETRIC_INFERENCE"},
        {"u": bend, "v": second, "source": "GEOMETRIC_INFERENCE"},
    ]}}
    a = round_elbow_candidates(analysis, first, 0.30)
    b = round_elbow_candidates(analysis, second, 0.30)
    assert [row["station_m"] for row in a] == [3.7]
    assert [row["station_m"] for row in b] == [0.3]
    assert all(row["status"] == "REVIEW" and row["required_distance_m"] is None
               and row["connection_source"] == "GEOMETRIC_INFERENCE"
               and row["station_source"]["provenance"] == "DERIVED"
               and row["end_offset_source"]["provenance"] == "ASSUMPTION"
               for row in a + b)
    analysis["elements"][second]["derived"]["end"]["value"] = [8, 0, 2]
    assert round_elbow_candidates(analysis, first, 0.30) == []


def test_short_segment_keeps_elbow_candidate_on_the_measured_duct():
    first, bend, second = "model:first", "model:bend", "model:second"
    analysis = {"elements": {
        first: _element("IfcDuctSegment", [0, 0, 2], [0.2, 0, 2]),
        bend: _element("IfcDuctFitting", centroid=[0.2, 0, 2], name="Elbow"),
        second: _element("IfcDuctSegment", [0.2, 0, 2], [0.2, 1, 2]),
    }, "topology": {"edges": [
        {"u": first, "v": bend, "source": "IFC_CONNECTS_ELEMENTS"},
        {"u": bend, "v": second, "source": "IFC_CONNECTS_ELEMENTS"},
    ]}}
    assert round_elbow_candidates(analysis, first, 0.30)[0]["station_m"] == 0.1


