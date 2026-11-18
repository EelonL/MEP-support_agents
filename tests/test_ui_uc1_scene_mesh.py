"""Babylon payload uses real IFC triangles and reports absent meshes."""

from types import SimpleNamespace

import pytest

from ui_uc1 import cache, scene_mesh, visual_mesh
from ui_uc1.scene_mesh import build_scene_payload


def _analysis(path, guid: str, uid: str) -> dict:
    return {
        "elements": {uid: {"source": {"guid": guid, "ifc_class": "IfcDuctSegment", "name": "302TK01 supply",
                                      "storey_name": "Level 03", "systems": []}}},
        "topology": {"nodes": [{"id": uid, "domain": "DUCT", "category": "SEGMENT",
                                "ifc_class": "IfcDuctSegment", "name": "302TK01 supply", "ref_xyz": [1, 0, 3]}],
                     "edges": [], "diagnostics": {"ambiguous_connections": [], "potential_discontinuities": [],
                                                    "dead_ends": [], "isolated": [], "elements_without_geometry": []}},
        "extractions": [SimpleNamespace(path=str(path), elements=[SimpleNamespace(uid=uid, source=SimpleNamespace(guid=guid))])],
    }


def test_babylon_payload_tessellates_selected_ifc_element(make_model, tmp_path):
    model = make_model()
    model.storey.Name = "Level 03"
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    uid = f"office:{duct.GlobalId}"

    payload = build_scene_payload(_analysis(path, duct.GlobalId, uid), "duct")

    assert payload["coordinate_system"].startswith("IFC project world coordinates")
    assert payload["origin_m"]["provenance"] == "DERIVED"
    assert payload["missing_meshes"] == []
    mesh = payload["meshes"][0]
    assert mesh["uid"] == uid
    assert mesh["provenance"] == "DERIVED"
    assert len(mesh["positions_local_m"]) >= 24 and len(mesh["positions_local_m"]) % 3 == 0
    assert len(mesh["indices"]) >= 36 and len(mesh["indices"]) % 3 == 0
    assert max(abs(x) for x in mesh["positions_local_m"]) < 2


def test_babylon_reuses_element_triangles_when_scene_is_rebuilt(make_model, tmp_path, monkeypatch):
    model = make_model()
    model.storey.Name = "Level 03"
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    uid = f"office:{duct.GlobalId}"
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

    first = build_scene_payload(_analysis(path, duct.GlobalId, uid), "duct")
    mesh_files = list((tmp_path / "cache").glob("mesh-*.json.gz"))
    assert len(mesh_files) == 1

    def unexpected_open(_path):
        raise AssertionError("Cached triangle geometry should avoid reopening the IFC")

    monkeypatch.setattr(visual_mesh.ifcopenshell, "open", unexpected_open)
    second = build_scene_payload(_analysis(path, duct.GlobalId, uid), "duct")

    assert second == first


def test_babylon_builds_from_completed_analysis_without_extraction_models(make_model, tmp_path):
    model = make_model()
    model.storey.Name = "Level 03"
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    uid = f"office:{duct.GlobalId}"
    analysis = _analysis(path, duct.GlobalId, uid)
    stat = path.stat()
    analysis["file_states"] = ((str(path), stat.st_mtime_ns, stat.st_size),)
    analysis["extractions"] = None

    payload = build_scene_payload(analysis, "duct")

    assert [mesh["uid"] for mesh in payload["meshes"]] == [uid]


def test_babylon_payload_rejects_unknown_case(make_model, tmp_path):
    model = make_model()
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    with pytest.raises(ValueError, match="Unknown UC1 case"):
        build_scene_payload(_analysis(path, duct.GlobalId, f"office:{duct.GlobalId}"), "all_models")


def test_babylon_payload_reports_missing_ifc_shape(make_model, tmp_path):
    model = make_model()
    model.storey.Name = "Level 03"
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    duct.Representation = None
    path = tmp_path / "office.ifc"
    model.save(path)
    uid = f"office:{duct.GlobalId}"

    payload = build_scene_payload(_analysis(path, duct.GlobalId, uid), "duct")

    assert payload["meshes"] == []
    assert payload["missing_meshes"] == [{"uid": uid, "reason": "IFC element or shape representation unavailable"}]


def test_babylon_origin_stays_near_focused_duct_when_context_is_far_away(monkeypatch, tmp_path):
    target = "office:target"
    fitting = "office:fitting"
    analysis = {
        "elements": {
            target: {"source": {"guid": "target", "ifc_class": "IfcDuctSegment", "name": "302TK01",
                                  "storey_name": "Level 03", "systems": []}},
            fitting: {"source": {"guid": "fitting", "ifc_class": "IfcDuctFitting", "name": "Context",
                                   "storey_name": "Level 03", "systems": []}},
        },
        "topology": {"nodes": [
            {"id": target, "domain": "DUCT", "category": "SEGMENT", "ifc_class": "IfcDuctSegment",
             "name": "302TK01", "ref_xyz": [1_000_000, 0, 3]},
            {"id": fitting, "domain": "DUCT", "category": "FITTING", "ifc_class": "IfcDuctFitting",
             "name": "Context", "ref_xyz": [-1_000_000, 0, 3]},
        ], "edges": [], "diagnostics": {"ambiguous_connections": [], "potential_discontinuities": [],
                                             "dead_ends": [], "isolated": [], "elements_without_geometry": []}},
        "extractions": [SimpleNamespace(path=str(tmp_path / "office.ifc"), elements=[
            SimpleNamespace(uid=target, source=SimpleNamespace(guid="target")),
            SimpleNamespace(uid=fitting, source=SimpleNamespace(guid="fitting")),
        ])],
    }

    def meshes(_path, _wanted):
        return [
            {"uid": target, "positions_m": [1_000_000, 0, 3, 1_000_002, 0, 3, 1_000_000, 1, 3], "indices": [0, 1, 2]},
            {"uid": fitting, "positions_m": [-1_000_000, 0, 3, -999_999, 0, 3, -1_000_000, 1, 3], "indices": [0, 1, 2]},
        ], []

    monkeypatch.setattr(scene_mesh, "_tessellate", meshes)
    payload = build_scene_payload(analysis, "duct_context")
    assert payload["origin_m"]["value"][0] == 1_000_001
    focused = next(mesh for mesh in payload["meshes"] if mesh["uid"] == target)
    assert max(abs(x) for x in focused["positions_local_m"]) <= 1
