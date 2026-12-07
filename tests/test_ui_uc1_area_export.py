"""Area study exports every source duct and records support review rows."""

import io
import json
import zipfile
from types import SimpleNamespace

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import ifcopenshell.util.placement
import pytest

from ui_uc1 import area_export, design_case
from ui_uc1.collision_bcf import check_collisions
from tests.fixtures.builder import SyntheticModel


def test_optional_pipe_ifc_keeps_whole_bend_pieces_within_focused_area(tmp_path):
    source = SyntheticModel(unit="METRE")
    on_floor = source.pipe("Study floor pipe", [0, 0, 2], [2, 0, 2])
    adjacent_fitting = source.pipe("Adjacent source bend", [2.05, 0, 2], [2.2, 0, 2],
                                   cls="IfcPipeFitting")
    adjacent_fitting.PredefinedType = "BEND"
    ifcopenshell.api.run("spatial.unassign_container", source.f, products=[adjacent_fitting])
    far_side_segment = source.pipe("Far side of source bend", [2.25, 0, 2], [2.8, 0, 2])
    far_on_floor = source.pipe("Far pipe on study floor", [20, 0, 2], [21, 0, 2])
    other = source.pipe("Other floor pipe", [0, 0, 5], [1, 0, 5])
    building = source.f.by_type("IfcBuilding")[0]
    other_storey = ifcopenshell.api.run("root.create_entity", source.f,
                                       ifc_class="IfcBuildingStorey", name="Level 2")
    ifcopenshell.api.run("aggregate.assign_object", source.f, products=[other_storey],
                         relating_object=building)
    ifcopenshell.api.run("spatial.assign_container", source.f, products=[other],
                         relating_structure=other_storey)
    path = tmp_path / "source.ifc"
    source.save(path)

    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.5, 1.5]),
                     area_export.np.array([1, 0.5, 2.5]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["pipe_elements"] == 3
    assert report["pipe_fittings"] == 1
    assert report["pipe_bend_support_reviews"][0]["fitting_guid"] == adjacent_fitting.GlobalId
    assert report["pipe_bend_support_reviews"][0]["status"] == "NOT_APPLICABLE"
    assert report["pipe_bend_preview_clamps"] == 0
    assert exported.by_guid(on_floor.GlobalId) is not None
    assert exported.by_guid(adjacent_fitting.GlobalId) is not None
    assert exported.by_guid(far_side_segment.GlobalId) is not None
    exported_guids = {item.GlobalId for cls in ("IfcPipeSegment", "IfcPipeFitting")
                      for item in exported.by_type(cls)}
    assert far_on_floor.GlobalId not in exported_guids
    assert other.GlobalId not in exported_guids
    with pytest.raises(ValueError, match="Measured focused duct bounds"):
        area_export._with_source_pipes(study.f, [path], {path: {"Level 1"}})


def test_optional_pipe_ifc_marks_both_sides_of_measured_right_angle_bend(tmp_path):
    source = SyntheticModel(unit="METRE")
    first = source.pipe("First straight side", [0, 0, 2], [0.95, 0, 2])
    second = source.pipe("Second straight side", [1.05, 0, 2], [1.05, 1, 2])
    bend = source.block("IfcPipeFitting", "90 degree source bend", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.2, 1.8]),
                     area_export.np.array([1.3, 1.3, 2.2]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["pipe_bend_preview_clamps"] == 2
    assert report["pipe_bend_support_reviews"][0]["bend_angle_deg"] == pytest.approx(90, abs=1)
    assert report["pipe_bend_support_reviews"][0]["measured_mm"] is None
    assert {item.GlobalId for item in exported.by_type("IfcPipeSegment")} == {
        first.GlobalId, second.GlobalId}
    assert exported.by_guid(bend.GlobalId) is not None
    clamps = exported.by_type("IfcDiscreteAccessory")
    assert len(clamps) == 2
    assert len(exported.by_type("IfcMember")) == 2
    assert len(exported.by_type("IfcElementAssembly")) == 2
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    for clamp in clamps:
        props = {prop.Name: prop.NominalValue.wrappedValue
                 for rel in clamp.IsDefinedBy
                 for prop in rel.RelatingPropertyDefinition.HasProperties}
        assert props["AssemblyCompleteness"] == "PREVIEW_ROD_NO_HOST"
        assert props["ConnectionSource"] == "GEOMETRIC_INFERENCE"
        assert props["R03Status"] == "REVIEW"
        assert props["Offset_m"] == pytest.approx(0.015)
        xyz = area_export.np.asarray(ifcopenshell.geom.create_shape(settings, clamp).geometry.verts).reshape(-1, 3)
        assert min(area_export.np.linalg.norm(xyz.mean(axis=0)[1:] - [0, 2]),
                   area_export.np.linalg.norm(xyz.mean(axis=0)[[0, 2]] - [1.05, 2])) < 0.01


def test_optional_ifc_marks_two_sides_of_measured_duct_bend(tmp_path):
    source = SyntheticModel(unit="METRE")
    first = source.pipe("First round duct side", [0, 0, 2], [0.95, 0, 2],
                        cls="IfcDuctSegment")
    second = source.pipe("Second round duct side", [1.05, 0, 2], [1.05, 1, 2],
                         cls="IfcDuctSegment")
    bend = source.block("IfcDuctFitting", "90 degree duct bend", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    meshes, missing = area_export.tessellate(path, {
        item.GlobalId: item.GlobalId for item in (first, second, bend)})
    assert not missing
    rows = [(path, item.GlobalId, item.is_a(), item.Name, mesh)
            for item in (first, second, bend)
            for mesh in meshes if mesh["uid"] == item.GlobalId]
    study = SyntheticModel(unit="METRE")
    old = ifcopenshell.api.run("root.create_entity", study.f,
                               ifc_class="IfcElementAssembly", name="Round duct support 1")
    ifcopenshell.api.run("spatial.assign_container", study.f, products=[old],
                         relating_structure=study.storey)
    area_export._tag(study.f, old, {"SourceDuctGUID": first.GlobalId,
                                    "AssemblyCompleteness": "SCHEMATIC_PREVIEW_NO_HOST",
                                    "ClampCenter_m": "[0.8, 0, 2]"})
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.2, 1.8]),
                     area_export.np.array([1.3, 1.3, 2.2]))],
        source_ducts=rows)
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["duct_bend_preview_clamps"] == 2
    assert report["duct_bend_support_reviews"][0]["bend_angle_deg"] == pytest.approx(90, abs=1)
    assert old.GlobalId in report["duct_bend_support_reviews"][0]["replaced_preview_support_guids"]
    clamps = exported.by_type("IfcDiscreteAccessory")
    assert len(clamps) == 2
    assert len(exported.by_type("IfcMember")) == 2
    assert len(exported.by_type("IfcElementAssembly")) == 2
    assert all(assembly.GlobalId != old.GlobalId for assembly in exported.by_type("IfcElementAssembly"))
    indexes = set()
    for clamp in clamps:
        props = {prop.Name: prop.NominalValue.wrappedValue
                 for rel in clamp.IsDefinedBy
                 for prop in rel.RelatingPropertyDefinition.HasProperties}
        assert props["RuleID"] == "UC1_DUCT_BEND_90_PREVIEW"
        assert props["BendSupportCountRequired"] == 2
        indexes.add(props["BendSupportIndex"])
    assert indexes == {1, 2}


@pytest.mark.parametrize("second_studied", [True, False])
def test_area_zip_uses_same_final_duct_supports_in_all_ifc_views(
        tmp_path, monkeypatch, second_studied):
    source = SyntheticModel(unit="METRE")
    first = source.pipe("First round duct side", [0, 0, 2], [0.95, 0, 2],
                        cls="IfcDuctSegment")
    second = source.pipe("Second round duct side", [1.05, 0, 2], [1.05, 1, 2],
                         cls="IfcDuctSegment")
    bend = source.block("IfcDuctFitting", "90 degree duct bend", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, uid: (
        SimpleNamespace(source=SimpleNamespace(guid=uid.split(":")[1])), path, "source"))

    def result(duct, station, centre, start, end):
        return {"status": "UNRESOLVED", "element_uid": f"source:{duct.GlobalId}",
                "design": {"n_supports": 1, "assembly": None,
                           "design_status": "DESIGN_GENERATED_UNVERIFIED",
                           "supports": [{"index": 0, "station_m": station, "centre": centre,
                                         "status": "NO_HOST_CANDIDATE_ABOVE",
                                         "host_candidate": None}],
                           "duct": {"name": duct.Name, "storey": "Level 1",
                                    "diameter_mm": 100,
                                    "centreline": {"start": start, "end": end}}}}

    results = [result(first, 0.8, [0.8, 0, 2], [0, 0, 2], [0.95, 0, 2])]
    if second_studied:
        results.append(result(second, 0.2, [1.05, 0.2, 2],
                              [1.05, 0, 2], [1.05, 1, 2]))
    area = {"scope": "AREA", "results": results, "duct_count": len(results)}
    content = area_export.export_area_study_zip(area, {}, include_source_pipes=True)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        combined = ifcopenshell.file.from_string(archive.read("all.ifc").decode())
        with_pipes = ifcopenshell.file.from_string(archive.read("all_with_pipes.ifc").decode())
        individual = [ifcopenshell.file.from_string(archive.read(row["file"]).decode())
                      for row in [*manifest["segments"], *manifest["context_support_files"]]]
    assert manifest["duct_bend_preview_clamps"] == 2
    assert sum(len(row.get("replaced_preview_support_guids", []))
               for row in manifest["duct_bend_support_reviews"]) == 1 + int(second_studied)
    assert len(manifest["context_support_files"]) == int(not second_studied)

    def generated_guids(file):
        return {item.GlobalId for cls in ("IfcElementAssembly", "IfcMember",
                                          "IfcDiscreteAccessory", "IfcAnnotation")
                for item in file.by_type(cls)}

    combined_guids = generated_guids(combined)
    assert combined_guids == generated_guids(with_pipes)
    assert combined_guids == set.union(*(generated_guids(file) for file in individual))
    assert all(len(generated_guids(file)) > 0 for file in individual)


def test_short_elbow_collar_cannot_set_clamp_angle(tmp_path):
    source = SyntheticModel(unit="METRE")
    long_side = source.pipe("Long straight side", [0, 0, 2], [0.8, 0, 2],
                            cls="IfcDuctSegment")
    collar = source.pipe("Short collar", [0.85, 0, 2], [0.95, 0, 2],
                         cls="IfcDuctSegment")
    other_side = source.pipe("Other straight side", [1.05, 0, 2], [1.05, 1, 2],
                             cls="IfcDuctSegment")
    bend = source.block("IfcDuctFitting", "90 degree bend", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    meshes, missing = area_export.tessellate(path, {
        item.GlobalId: item.GlobalId for item in (long_side, collar, other_side, bend)})
    assert not missing
    rows = [(path, item.GlobalId, item.is_a(), item.Name, mesh)
            for item in (long_side, collar, other_side, bend)
            for mesh in meshes if mesh["uid"] == item.GlobalId]
    content, report = area_export._with_source_pipes(
        SyntheticModel(unit="METRE").f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.2, 1.8]),
                     area_export.np.array([1.3, 1.3, 2.2]))],
        source_ducts=rows)
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["duct_bend_preview_clamps"] == 2
    source_guids = set()
    for clamp in exported.by_type("IfcDiscreteAccessory"):
        props = {prop.Name: prop.NominalValue.wrappedValue
                 for rel in clamp.IsDefinedBy
                 for prop in rel.RelatingPropertyDefinition.HasProperties}
        source_guids.add(props["SourceDuctGUID"])
    assert source_guids == {long_side.GlobalId, other_side.GlobalId}
    assert collar.GlobalId not in source_guids


def test_optional_pipe_ifc_does_not_label_measured_45_degree_bend_as_90(tmp_path):
    source = SyntheticModel(unit="METRE")
    source.pipe("First straight side", [0, 0, 2], [0.95, 0, 2])
    source.pipe("Diagonal side", [1.05, 0, 2], [1.75, 0.7, 2])
    bend = source.block("IfcPipeFitting", "45 degree source bend", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.2, 1.8]),
                     area_export.np.array([2, 1, 2.2]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["pipe_bend_support_reviews"][0]["status"] == "NOT_APPLICABLE"
    assert report["pipe_bend_support_reviews"][0]["bend_angle_deg"] == pytest.approx(45, abs=1)
    assert report["pipe_bend_preview_clamps"] == 0
    assert not exported.by_type("IfcDiscreteAccessory")


def test_unpaired_bend_does_not_get_off_pipe_support(tmp_path):
    source = SyntheticModel(unit="METRE")
    bend = source.block("IfcPipeFitting", "Bend without straight sides", [1, 0, 2], size=0.1)
    bend.PredefinedType = "BEND"
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.5, 1.5]),
                     area_export.np.array([2, 0.5, 2.5]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["pipe_bend_preview_clamps"] == 0
    assert report["pipe_bend_support_reviews"][0]["bend_angle_deg"] is None
    assert report["pipe_bend_support_reviews"][0]["status"] == "NOT_FIT"
    assert not exported.by_type("IfcDiscreteAccessory")
    assert not exported.by_type("IfcMember")


def test_pipe_end_near_terminal_gets_priority_support(tmp_path):
    source = SyntheticModel(unit="METRE")
    pipe = source.pipe("Terminal branch", [0, 0, 2], [0.95, 0, 2])
    terminal = source.block("IfcWasteTerminal", "Waste terminal", [1, 0, 2], size=0.1)
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([0, -0.2, 1.8]),
                     area_export.np.array([1.2, 0.2, 2.2]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert exported.by_guid(pipe.GlobalId) is not None
    assert exported.by_guid(terminal.GlobalId) is not None
    assert report["terminal_elements"] == 1
    assert report["terminal_end_preview_clamps"] == 1
    assert report["terminal_end_support_reviews"][0]["placement_priority"] == \
        "TERMINAL_END_OVERRIDES_SPACING"
    assert len(exported.by_type("IfcDiscreteAccessory")) == 1
    assert len(exported.by_type("IfcMember")) == 1
    clamp = exported.by_type("IfcDiscreteAccessory")[0]
    props = {prop.Name: prop.NominalValue.wrappedValue
             for rel in clamp.IsDefinedBy
             for prop in rel.RelatingPropertyDefinition.HasProperties}
    assert props["Offset_m"] == pytest.approx(min(0.15, props["Radius_m"]))


def test_vertical_pipe_terminal_support_rod_points_world_up(tmp_path):
    source = SyntheticModel(unit="METRE")
    source.pipe("Vertical pipe", [0, 0, 2], [0, 0, 2.95])
    source.block("IfcWasteTerminal", "Terminal", [0, 0, 3], size=0.1)
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([-0.2, -0.2, 1.8]),
                     area_export.np.array([0.2, 0.2, 3.2]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert report["terminal_end_preview_clamps"] == 1
    rod = exported.by_type("IfcMember")[0]
    placement = ifcopenshell.util.placement.get_local_placement(rod.ObjectPlacement)
    assert placement[:3, 2] == pytest.approx([0, 0, 1])


def test_pipe_segment_does_not_get_two_supports_closer_than_30cm(tmp_path):
    source = SyntheticModel(unit="METRE")
    source.pipe("Short pipe", [0, 0, 2], [0.35, 0, 2])
    source.block("IfcWasteTerminal", "Terminal one", [0, 0, 2], size=0.1)
    source.block("IfcWasteTerminal", "Terminal two", [0.35, 0, 2], size=0.1)
    path = tmp_path / "source.ifc"
    source.save(path)
    study = SyntheticModel(unit="METRE")
    content, report = area_export._with_source_pipes(
        study.f, [path], {path: {"Level 1"}},
        area_boxes=[(area_export.np.array([-0.2, -0.2, 1.8]),
                     area_export.np.array([0.55, 0.2, 2.2]))])
    exported = ifcopenshell.file.from_string(content.decode())
    assert len(report["terminal_end_support_reviews"]) == 2
    assert report["terminal_end_preview_clamps"] == 1
    assert sum(row["shared_support"] for row in report["terminal_end_support_reviews"]) == 1
    assert len(exported.by_type("IfcElementAssembly")) == 1


def test_spacing_reuses_collinear_run_across_segment_guids_only():
    centre = area_export.np.array([0.0, 0.0, 2.0])
    axis = area_export.np.array([1.0, 0.0, 0.0])
    marker = object()
    stations = [(centre, axis, 0.05, marker)]
    assert area_export._near_support_on_same_run(
        stations, area_export.np.array([0.2, 0.0, 2.0]), axis, 0.05, 0.30) is marker
    assert area_export._near_support_on_same_run(
        stations, area_export.np.array([0.2, 0.1, 2.0]), axis, 0.05, 0.30) is None


def test_area_study_runs_every_retained_duct_and_keeps_review_rows(monkeypatch):
    monkeypatch.setattr(design_case, "duct_choices", lambda _analysis: [
        {"value": "model:first"}, {"value": "model:second"}, {"value": "model:third"}])
    seen = []

    def study(_analysis, uid, **_kwargs):
        seen.append(uid)
        return ({"status": "REVIEW", "element_uid": uid, "reasons": ["Missing geometry"]}
                if uid == "model:second" else
                {"status": "UNRESOLVED", "element_uid": uid, "design": {"n_supports": 2},
                 "step_durations": [{"step": "Checking IFC inputs and geometry", "seconds": 0.1},
                                    {"step": "Calculating layout", "seconds": 0.2}]})

    monkeypatch.setattr(design_case, "design_case_segment", study)
    result = design_case.design_case_area({"topology": {"nodes": []}})
    assert seen == ["model:first", "model:second", "model:third"]
    assert (result["duct_count"], result["studied_count"], result["review_count"]) == (3, 2, 1)
    assert result["results"][1]["reasons"] == ["Missing geometry"]
    assert len(result["segment_durations"]) == 3
    assert result["step_durations"] == [
        {"step": "Checking IFC inputs and geometry", "seconds": 0.2, "elements": 2},
        {"step": "Calculating layout", "seconds": 0.4, "elements": 2},
    ]
    assert result["duration_seconds"] >= 0


def test_area_zip_contains_all_completed_segments_and_manifest(monkeypatch, tmp_path):
    area = {"scope": "AREA", "results": [
        {"status": "UNRESOLVED", "element_uid": "model:first",
         "design": {"assembly": "rectangular", "n_supports": 2,
                    "supports": [{"index": 0}, {"index": 1}]}},
        {"status": "REVIEW", "element_uid": "model:second", "reasons": ["Missing geometry"]},
        {"status": "UNRESOLVED", "element_uid": "model:third",
         "design": {"assembly": "rectangular", "n_supports": 1, "supports": [{"index": 0}]}},
    ]}
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, uid: (
        SimpleNamespace(source=SimpleNamespace(guid=uid.split(":")[1])), tmp_path / "source.ifc", "model"))
    mesh_batches = []

    def cached_meshes(_path, wanted):
        mesh_batches.append(set(wanted.values()))
        return ([{"uid": uid, "provenance": "DERIVED", "positions_m": [0, 0, 0, 1, 0, 0, 0, 1, 0],
                  "indices": [0, 1, 2], "origin": "test IFC mesh"} for uid in wanted.values()], [])

    monkeypatch.setattr(area_export, "tessellate", cached_meshes)
    calls = []

    def export(result, indices, **kwargs):
        calls.append((result["element_uid"], indices, kwargs["preview_mode"],
                      kwargs["preview_rod_length_m"], kwargs["preview_rod_diameter_m"]))
        file = kwargs.get("target_ifc") or area_export._new_source_study_ifc()
        file.create_entity("IfcBuildingElementProxy", GlobalId=ifcopenshell.guid.new(),
                           Name=result["element_uid"])
        return file.to_string().encode()

    monkeypatch.setattr(area_export, "export_study_ifc", export)
    progress = []
    content = area_export.export_area_study_zip(area, {}, progress=progress.append)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["requested_segments"] == 3
        assert manifest["exported_segments"] == 3
        assert manifest["supported_segments"] == 2
        assert manifest["all_file"] == "all.ifc"
        assert manifest["all_with_pipes_file"] is None
        assert manifest["constructability_report_file"] == "constructability_report.json"
        assert manifest["pipe_elements"] == 0
        assert "all_with_pipes.ifc" not in archive.namelist()
        assert len(archive.namelist()) == 6
        assert json.loads(archive.read("constructability_report.json"))["supports"] == []
        first = ifcopenshell.file.from_string(archive.read(manifest["segments"][0]["file"]).decode())
        second = ifcopenshell.file.from_string(archive.read(manifest["segments"][1]["file"]).decode())
        third = ifcopenshell.file.from_string(archive.read(manifest["segments"][2]["file"]).decode())
        combined = ifcopenshell.file.from_string(archive.read("all.ifc").decode())
        assert [item.Name for item in first.by_type("IfcBuildingElementProxy")] == ["model:first"]
        assert [item.Name for item in third.by_type("IfcBuildingElementProxy")] == ["model:third"]
        assert {item.Name for item in combined.by_type("IfcBuildingElementProxy")} == {"model:first", "model:third"}
        assert len(second.by_type("IfcDuctSegment")) == 1
        assert len(combined.by_type("IfcDuctSegment")) == 3
        assert manifest["segments"][1]["file"] is not None
        assert manifest["segments"][1]["reasons"] == ["Missing geometry"]
    assert calls == [("model:first", [0, 1], True, None, 0.008),
                     ("model:third", [0], True, None, 0.008),
                     ("model:third", [0], True, None, 0.008)]
    assert mesh_batches == [{"model:first", "model:second", "model:third"}]
    assert progress[0] == "Reading source duct geometry for export"
    assert "Preparing support IFCs: 1/3 duct segments" in progress
    assert "Writing combined all.ifc" in progress
    assert "Checking R01–R06 constructability for exported supports" in progress
    assert "Identifying exported supports for R01–R06 checks" in progress


def test_area_export_rejects_overlapping_building_alternatives(monkeypatch, tmp_path):
    area = {"scope": "AREA", "results": [
        {"status": "UNRESOLVED", "element_uid": "concrete:same"},
        {"status": "UNRESOLVED", "element_uid": "timber:same"},
    ]}
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, uid: (
        SimpleNamespace(source=SimpleNamespace(guid="shared-guid")),
        tmp_path / ("concrete.ifc" if uid.startswith("concrete") else "timber.ifc"), uid.split(":")[0]))
    with pytest.raises(ValueError, match="multiple IFC models"):
        area_export.export_area_study_zip(area, {})


def test_area_export_rejects_partial_focused_duct_set(monkeypatch):
    area = {"scope": "AREA", "results": [
        {"status": "REVIEW", "element_uid": "model:missing", "reasons": ["Needs review"]}]}
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, _uid: None)
    with pytest.raises(ValueError, match="Exported 0/1 focused source duct segments"):
        area_export.export_area_study_zip(area, {})


def test_failed_append_rolls_back_without_losing_other_segments(monkeypatch, tmp_path):
    names = ("first", "broken", "last")
    area = {"scope": "AREA", "results": [
        {"status": "UNRESOLVED", "element_uid": f"model:{name}",
         "design": {"assembly": "rectangular", "n_supports": 1,
                    "supports": [{"index": 0}]}} for name in names]}
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, uid: (
        SimpleNamespace(source=SimpleNamespace(guid=uid.split(":")[1])),
        tmp_path / "source.ifc", "model"))
    monkeypatch.setattr(area_export, "tessellate", lambda _path, wanted: (
        [{"uid": uid, "positions_m": [0, 0, 0, 1, 0, 0, 0, 1, 0], "indices": [0, 1, 2]}
         for uid in wanted.values()], []))

    def export(result, _indices, **kwargs):
        file = kwargs.get("target_ifc") or area_export._new_source_study_ifc()
        file.create_entity("IfcBuildingElementProxy", GlobalId=ifcopenshell.guid.new(),
                           Name=result["element_uid"])
        if result["element_uid"] == "model:broken" and kwargs.get("target_ifc") is not None:
            raise ValueError("bad second segment")
        return file.to_string().encode()

    monkeypatch.setattr(area_export, "export_study_ifc", export)
    with zipfile.ZipFile(io.BytesIO(area_export.export_area_study_zip(area, {}))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        combined = ifcopenshell.file.from_string(archive.read("all.ifc").decode())
    assert manifest["exported_segments"] == 3
    assert manifest["supported_segments"] == 2
    assert "bad second segment" in manifest["segments"][1]["reasons"][0]
    assert {item.Name for item in combined.by_type("IfcBuildingElementProxy")} == {
        "model:first", "model:last"}


def test_area_zip_default_round_ifc_uses_assumed_rods_without_overhead_host(monkeypatch, tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    model.storey.Name = "Level 3"
    duct = model.pipe("Round duct", [0, 0, 2], [4, 0, 2], diameter=0.125,
                      cls="IfcDuctSegment")
    review_duct = model.pipe("302TK01 duct without support study", [4.3, 0, 2],
                              [5, 0, 2], diameter=0.125, cls="IfcDuctSegment")
    context_duct = model.pipe("Nearby duct context", [3.95, 0.2, 2],
                              [4.5, 0.2, 2], diameter=0.125, cls="IfcDuctSegment")
    duct_fitting = model.pipe("302TK01 source duct fitting", [4, 0, 2], [4, 0.3, 2],
                              diameter=0.125, cls="IfcDuctFitting")
    crossing = model.host_box("IfcCableCarrierSegment", "Crossing tray",
                              [0.8, -0.1, 2.5], [1.2, 0.1, 2.6])
    pipe = model.pipe("Source pipe", [0, 0.3, 2], [4, 0.3, 2], diameter=0.1)
    pipe_fitting = model.pipe("Nearby source pipe bend", [4, 0.35, 2], [4, 0.65, 2],
                              diameter=0.1, cls="IfcPipeFitting")
    path = tmp_path / "source.ifc"
    model.save(path)
    uid = f"source:{duct.GlobalId}"
    monkeypatch.setattr(area_export, "element_for_study", lambda _analysis, element_uid: (
        SimpleNamespace(source=SimpleNamespace(guid=element_uid.split(":")[1])), path, "source"))
    supports = [{"index": i, "station_m": x, "centre": [x, 0, 2],
                 "status": "NO_HOST_CANDIDATE_ABOVE", "host_candidate": None}
                for i, x in enumerate((1.0, 3.0))]
    review_uid = f"source:{review_duct.GlobalId}"
    context_uid = f"source:{context_duct.GlobalId}"
    result = {"scope": "AREA", "results": [{"status": "UNRESOLVED", "element_uid": uid,
              "design": {"n_supports": 2, "supports": supports, "assembly": None,
                         "design_status": "DESIGN_GENERATED_UNVERIFIED",
                         "duct": {"name": "Round duct", "storey": "Level 3", "diameter_mm": 125,
                                  "centreline": {"start": [0, 0, 2], "end": [4, 0, 2]}}}},
              {"status": "REVIEW", "element_uid": review_uid,
               "reasons": ["No verified support input"]}]}
    default_content = area_export.export_area_study_zip(result, {})
    with zipfile.ZipFile(io.BytesIO(default_content)) as archive:
        default_manifest = json.loads(archive.read("manifest.json"))
        assert default_manifest["all_with_pipes_file"] is None
        assert "all_with_pipes.ifc" not in archive.namelist()
        assert not ifcopenshell.file.from_string(archive.read("all.ifc").decode()).by_type("IfcPipeSegment")
    fitting_uid = f"source:{duct_fitting.GlobalId}"
    analysis = {"elements": {
        uid: {"model_id": "source", "source": {
            "guid": duct.GlobalId, "ifc_class": "IfcDuctSegment",
            "name": "302TK01 round duct", "storey_name": "Level 3"},
              "derived": {"bbox_min": {"value": [0, -0.2, 1.8]},
                          "bbox_max": {"value": [4, 0.2, 2.2]}}},
        fitting_uid: {"model_id": "source", "source": {
            "guid": duct_fitting.GlobalId, "ifc_class": "IfcDuctFitting",
            "name": "302TK01 source duct fitting", "storey_name": "Level 3"}},
        review_uid: {"model_id": "source", "source": {
            "guid": review_duct.GlobalId, "ifc_class": "IfcDuctSegment",
            "name": "302TK01 duct without support study", "storey_name": "Level 3"}},
        context_uid: {"model_id": "source", "source": {
            "guid": context_duct.GlobalId, "ifc_class": "IfcDuctSegment",
            "name": "Nearby duct context", "storey_name": "Level 3"},
            "derived": {"bbox_min": {"value": [3.9, 0.1, 1.9]},
                        "bbox_max": {"value": [4.55, 0.3, 2.1]}}}},
        "topology": {"nodes": [{"id": uid, "domain": "DUCT", "category": "SEGMENT"},
                               {"id": context_uid, "domain": "DUCT", "category": "SEGMENT"},
                               {"id": fitting_uid, "domain": "DUCT", "category": "FITTING"},
                               {"id": review_uid, "domain": "DUCT", "category": "SEGMENT"}],
                     "edges": []}}
    content = area_export.export_area_study_zip(result, analysis, include_source_pipes=True)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert archive.getinfo("all_with_pipes.ifc").compress_type == zipfile.ZIP_STORED
        exported = ifcopenshell.file.from_string(archive.read(manifest["segments"][0]["file"]).decode())
        combined = ifcopenshell.file.from_string(archive.read("all.ifc").decode())
        with_pipes = ifcopenshell.file.from_string(archive.read("all_with_pipes.ifc").decode())
        report = json.loads(archive.read("constructability_report.json"))
        pipe_review = json.loads(archive.read("pipe_bend_support_review.json"))
    assert manifest["exported_segments"] == 2
    assert manifest["supported_segments"] == 1
    assert manifest["pipe_elements"] == 2
    assert manifest["pipe_fittings"] == 1
    assert pipe_review["scope"] == "source bend and pipe terminal-end support previews"
    assert manifest["duct_elements"] == 3
    assert manifest["duct_fittings"] == 1
    assert manifest["all_with_pipes_file"] == "all_with_pipes.ifc"
    assert manifest["checked_supports"] == 2
    assert manifest["constructability_status_counts"] == {"PASS": 0, "FAIL": 0, "REVIEW": 2}
    assert len(report["supports"]) == 2
    assert all([check["rule_id"] for check in row["checks"]] ==
               ["R01", "R02", "R03", "R04", "R05", "R06"] for row in report["supports"])
    assert all(row["overall_status"] == "REVIEW" for row in report["supports"])
    assert not manifest["missing_pipe_geometry"]
    assert not exported.by_type("IfcPipeSegment")
    assert not combined.by_type("IfcPipeSegment")
    assert {item.GlobalId for item in combined.by_type("IfcDuctSegment")} == {
        duct.GlobalId, review_duct.GlobalId, context_duct.GlobalId}
    assert {item.GlobalId for item in combined.by_type("IfcDuctFitting")} == {duct_fitting.GlobalId}
    assert len(with_pipes.by_type("IfcProject")) == 1
    assert {item.GlobalId for item in with_pipes.by_type("IfcDuctSegment")} == {
        duct.GlobalId, review_duct.GlobalId, context_duct.GlobalId}
    assert {item.GlobalId for item in with_pipes.by_type("IfcDuctFitting")} == {duct_fitting.GlobalId}
    assert len(with_pipes.by_type("IfcElementAssembly")) == len(combined.by_type("IfcElementAssembly"))
    assert len(with_pipes.by_type("IfcMember")) == len(combined.by_type("IfcMember"))
    assert len(with_pipes.by_type("IfcDiscreteAccessory")) == len(combined.by_type("IfcDiscreteAccessory"))
    assert {item.GlobalId for item in with_pipes.by_type("IfcPipeSegment")} == {pipe.GlobalId}
    assert {item.GlobalId for item in with_pipes.by_type("IfcPipeFitting")} == {
        pipe_fitting.GlobalId}
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(settings, with_pipes.by_guid(pipe.GlobalId))
    coords = shape.geometry.verts
    assert min(coords[1::3]) == pytest.approx(0.25, abs=0.01)
    assert len(exported.by_type("IfcElementAssembly")) == 2
    assert len(exported.by_type("IfcDiscreteAccessory")) == 2
    rods = exported.by_type("IfcMember")
    assert len(rods) == 2
    report = check_collisions(combined.to_string().encode(), [path])
    assert report["check_status"] == "CHECKED"
    assert report["rod_count"] == 2
    assert {issue["source_guid"] for issue in report["issues"]} == {crossing.GlobalId}
    for assembly in exported.by_type("IfcElementAssembly"):
        properties = {prop.Name: prop.NominalValue.wrappedValue
                      for prop in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
        assert properties["AssemblyCompleteness"] == "SCHEMATIC_PREVIEW_NO_HOST"
        assert properties["PreviewRodLength_m"] == 1.0
        assert properties["PreviewRodLengthProvenance"] == "ASSUMPTION"
