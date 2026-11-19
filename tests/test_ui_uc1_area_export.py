"""Area study exports every completed segment and accounts for blocked ones."""

import io
import json
import zipfile
from types import SimpleNamespace

import ifcopenshell

from ui_uc1 import area_export, design_case
from tests.fixtures.builder import SyntheticModel


def test_area_study_runs_every_retained_duct_and_keeps_blocked_rows(monkeypatch):
    monkeypatch.setattr(design_case, "duct_choices", lambda _analysis: [
        {"value": "model:first"}, {"value": "model:second"}, {"value": "model:third"}])
    seen = []

    def study(_analysis, uid, **_kwargs):
        seen.append(uid)
        return ({"status": "BLOCKED", "element_uid": uid, "reasons": ["Missing geometry"]}
                if uid == "model:second" else
                {"status": "UNRESOLVED", "element_uid": uid, "design": {"n_supports": 2}})

    monkeypatch.setattr(design_case, "design_case_segment", study)
    result = design_case.design_case_area({"topology": {"nodes": []}})
    assert seen == ["model:first", "model:second", "model:third"]
    assert (result["duct_count"], result["studied_count"], result["blocked_count"]) == (3, 2, 1)
    assert result["results"][1]["reasons"] == ["Missing geometry"]
    assert len(result["segment_durations"]) == 3
    assert result["duration_seconds"] >= 0


def test_area_zip_contains_all_completed_segments_and_manifest(monkeypatch, tmp_path):
    area = {"scope": "AREA", "results": [
        {"status": "UNRESOLVED", "element_uid": "model:first",
         "design": {"n_supports": 2, "supports": [{"index": 0}, {"index": 1}]}},
        {"status": "BLOCKED", "element_uid": "model:second", "reasons": ["Missing geometry"]},
        {"status": "UNRESOLVED", "element_uid": "model:third",
         "design": {"n_supports": 1, "supports": [{"index": 0}]}},
    ]}
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, uid: (
        SimpleNamespace(source=SimpleNamespace(guid=uid.split(":")[1])), tmp_path / "source.ifc", "model"))
    mesh_batches = []

    def cached_meshes(_path, wanted):
        mesh_batches.append(set(wanted.values()))
        return ([{"uid": uid, "provenance": "DERIVED", "positions_m": [0, 0, 0],
                  "indices": [0, 0, 0], "origin": "test IFC mesh"} for uid in wanted.values()], [])

    monkeypatch.setattr(area_export, "tessellate", cached_meshes)
    calls = []

    def export(result, indices, **kwargs):
        calls.append((result["element_uid"], indices, kwargs["preview_mode"],
                      kwargs["preview_rod_length_m"], kwargs["preview_rod_diameter_m"]))
        return result["element_uid"].encode()

    monkeypatch.setattr(area_export, "export_study_ifc", export)
    content = area_export.export_area_study_zip(area, {})
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["requested_segments"] == 3
        assert manifest["exported_segments"] == 2
        assert len(archive.namelist()) == 3
        assert archive.read(manifest["segments"][0]["file"]) == b"model:first"
        assert archive.read(manifest["segments"][2]["file"]) == b"model:third"
        assert manifest["segments"][1]["file"] is None
        assert manifest["segments"][1]["reasons"] == ["Missing geometry"]
    assert calls == [("model:first", [0, 1], True, 1.0, 0.008),
                     ("model:third", [0], True, 1.0, 0.008)]
    assert mesh_batches == [{"model:first", "model:third"}]


def test_area_zip_default_round_ifc_has_duct_and_schematic_rods(monkeypatch, tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    duct = model.pipe("Round duct", [0, 0, 2], [4, 0, 2], diameter=0.125,
                      cls="IfcDuctSegment")
    path = tmp_path / "source.ifc"
    model.save(path)
    uid = f"source:{duct.GlobalId}"
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, _uid: (
        SimpleNamespace(source=SimpleNamespace(guid=duct.GlobalId)), path, "source"))
    supports = [{"index": i, "station_m": x, "centre": [x, 0, 2],
                 "status": "NO_HOST_CANDIDATE_ABOVE", "host_candidate": None}
                for i, x in enumerate((1.0, 3.0))]
    result = {"scope": "AREA", "results": [{"status": "UNRESOLVED", "element_uid": uid,
              "design": {"n_supports": 2, "supports": supports, "assembly": None,
                         "design_status": "DESIGN_GENERATED_UNVERIFIED",
                         "duct": {"name": "Round duct", "storey": "Level 1", "diameter_mm": 125,
                                  "centreline": {"start": [0, 0, 2], "end": [4, 0, 2]}}}}]}
    content = area_export.export_area_study_zip(result, {})
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        exported = ifcopenshell.file.from_string(archive.read(manifest["segments"][0]["file"]).decode())
    assert len(exported.by_type("IfcDuctSegment")) == 1
    assert len(exported.by_type("IfcElementAssembly")) == 2
    assert len(exported.by_type("IfcDiscreteAccessory")) == 2
    rods = exported.by_type("IfcMember")
    assert len(rods) == 2
    for rod in rods:
        properties = {prop.Name: prop.NominalValue.wrappedValue
                      for prop in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
        assert properties["RodLength_m"] == 1.0
        assert properties["RodDiameter_m"] == 0.008
        assert properties["RodLengthProvenance"] == "ASSUMPTION"
        assert properties["RodDiameterProvenance"] == "ASSUMPTION"
        assert "FREE_END" in properties["PreviewStatus"]
