"""Selected study rows produce IFC candidates at the measured world coordinates."""

import copy

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement
import numpy as np
import pytest

from ui_uc1.ifc_export import _round_radius, export_study_ifc
from ui_uc1.collision_bcf import check_collisions
from mep_support.supports.checker import check_duct_supports
from tests.fixtures.builder import SyntheticModel, run


def _source(tmp_path, *, round_duct=False):
    model = SyntheticModel(unit="MILLIMETRE")
    if round_duct:
        duct = model.pipe("302TK01", [0, 0, 2], [4, 0, 2], diameter=0.3, cls="IfcDuctSegment")
    else:
        duct = model.duct("302TK01", [0, 0, 2], [4, 0, 2], width=0.3, height=0.2)
    return {"source_path": tmp_path / "duct.ifc", "source_guid": duct.GlobalId}, model


def _rect_result():
    def row(index, x):
        return {"index": index, "station_m": x, "centre": [x, 0, 2], "status": "PLACED_UNVERIFIED",
                "rods": [{"side": side, "rod_xy": [x, -side * 0.2], "channel_bottom_z": 1.859,
                          "host": {"guid": "host", "hit_point": [x, -side * 0.2, 3]}}
                         for side in (-1, 1)]}
    return {"status": "UNRESOLVED", "element_uid": "model:duct", "design": {
        "assembly": "fischer", "design_status": "DESIGN_GENERATED_UNVERIFIED",
        "duct": {"storey": "Level 1", "centreline": {"start": [0, 0, 2], "end": [4, 0, 2]}},
        "parameters": {"channel_overhang_m": 0.1}, "supports": [row(0, 1), row(1, 3)]}}


def test_rectangular_export_selection_and_orientation(tmp_path):
    source, model = _source(tmp_path)
    model.save(source["source_path"])
    file = ifcopenshell.file.from_string(export_study_ifc(_rect_result(), [1], **source).decode())
    assert len(file.by_type("IfcElementAssembly")) == 1
    members = file.by_type("IfcMember")
    assert len(members) == 3
    channel = next(m for m in members if "channel" in m.Name)
    matrix = ifcopenshell.util.placement.get_local_placement(channel.ObjectPlacement)
    assert matrix[:3, 3] == pytest.approx([3, 0.3, 1.859])
    assert matrix[:3, 2] == pytest.approx([0, -1, 0])
    assert channel.Representation.Representations[0].Items[0].Depth == pytest.approx(0.6)
    assert not file.by_type("IfcFlowSegment")
    assert {p.Name for p in file.by_type("IfcPropertySet")} == {"Pset_UC1SupportStudy"}
    source_pset = next(rel.RelatingPropertyDefinition for rel in channel.IsDefinedBy)
    properties = {prop.Name: prop.NominalValue.wrappedValue for prop in source_pset.HasProperties}
    assert properties["SourceDuctGUID"] == source["source_guid"]
    assert properties["SourceGeometryProvenance"] == "DERIVED from IFC"


def test_append_segment_to_combined_ifc_keeps_one_project_and_only_generated_supports(tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    first = model.duct("First", [0, 0, 2], [4, 0, 2], width=0.3, height=0.2)
    second = model.duct("Second", [0, 1, 2], [4, 1, 2], width=0.3, height=0.2)
    path = tmp_path / "ducts.ifc"
    model.save(path)
    first_result = _rect_result()
    first_result["element_uid"] = f"model:{first.GlobalId}"
    combined = ifcopenshell.file.from_string(export_study_ifc(
        first_result, [0], source_path=path, source_guid=first.GlobalId).decode())
    second_result = copy.deepcopy(_rect_result())
    second_result["element_uid"] = f"model:{second.GlobalId}"
    second_result["design"]["duct"]["centreline"]["start"][1] = 1
    second_result["design"]["duct"]["centreline"]["end"][1] = 1
    for support in second_result["design"]["supports"]:
        support["centre"][1] = 1
        for rod in support["rods"]:
            rod["rod_xy"][1] += 1
            rod["host"]["hit_point"][1] += 1
    assert export_study_ifc(second_result, [0], source_path=path, source_guid=second.GlobalId,
                            target_ifc=combined, serialize=False) is None
    reopened = ifcopenshell.file.from_string(combined.to_string())
    assert len(reopened.by_type("IfcProject")) == 1
    assert len(reopened.by_type("IfcBuildingStorey")) == 1
    assert not reopened.by_type("IfcFlowSegment")
    assert len(reopened.by_type("IfcElementAssembly")) == 2
    assert len(reopened.by_type("IfcMember")) == 6
    source_ids = {prop.NominalValue.wrappedValue for assembly in reopened.by_type("IfcElementAssembly")
                  for rel in assembly.IsDefinedBy for prop in rel.RelatingPropertyDefinition.HasProperties
                  if prop.Name == "SourceDuctGUID"}
    assert source_ids == {first.GlobalId, second.GlobalId}


def test_export_reuses_verified_cached_source_mesh_without_reopening_ifc(tmp_path):
    mesh = {"uid": "model:duct", "provenance": "DERIVED",
            "origin": "IfcOpenShell cached world-coordinate tessellation",
            "positions_m": [0, 0, 2, 1, 0, 2, 1, 1, 2, 0, 1, 2],
            "indices": [0, 1, 2, 0, 2, 3]}
    exported = ifcopenshell.file.from_string(export_study_ifc(
        _rect_result(), [0], source_path=tmp_path / "not-opened.ifc",
        source_guid="source-guid", source_mesh=mesh).decode())
    assert not exported.by_type("IfcFlowSegment")
    assembly = exported.by_type("IfcElementAssembly")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["SourceMeshOrigin"] == mesh["origin"]
    assert len(exported.by_type("IfcMember")) == 3


def test_round_export_without_detail_is_incomplete_clamp(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = {"guid": "host", "hit_point": [1, 0, 3]}
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert not file.by_type("IfcAnnotation")
    assert not file.by_type("IfcFlowSegment")
    assert len(file.by_type("IfcElementAssembly")) == 1
    bracket = file.by_type("IfcDiscreteAccessory")[0]
    assert bracket.PredefinedType == "BRACKET"
    assert bracket.Representation.Representations[0].Items[0].is_a("IfcTriangulatedFaceSet")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    bracket_shape = ifcopenshell.geom.create_shape(settings, bracket)
    bracket_xyz = tuple(bracket_shape.geometry.verts)
    assert min(bracket_xyz[0::3]) == pytest.approx(0.99)
    assert max(bracket_xyz[0::3]) == pytest.approx(1.01)
    assert min(bracket_xyz[2::3]) == pytest.approx(2 - 0.152)
    assert max(bracket_xyz[2::3]) == pytest.approx(2 + 0.152)
    assert not file.by_type("IfcMember")
    assert not file.by_type("IfcMechanicalFastener")
    assembly = file.by_type("IfcElementAssembly")[0]
    assert {part.GlobalId for part in assembly.IsDecomposedBy[0].RelatedObjects} == {bracket.GlobalId}
    props = {p.Name: p.NominalValue.wrappedValue for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["AssemblyCompleteness"] == "CLAMP_ONLY_NO_HOST"
    assert "selected support detail" in props["MissingInput"]
    assert "aligned structural model" in props["MissingInput"]
    assert props["ProductSelection"] == "NONE"
    assert props["RadiusProvenance"] == "DERIVED"
    assert "circular IFC mesh" in props["RadiusOrigin"]
    inspected = check_duct_supports(file)["supports"]
    assert len(inspected) == 1
    assert inspected[0]["support_id"] == assembly.GlobalId
    assert set(inspected[0]["component_ids"]) == {bracket.GlobalId}
    assert inspected[0]["overall_status"] == "REVIEW"


def test_round_without_host_is_clamp_only_and_missing_diameter_stays_missing(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["duct"]["diameter_mm"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert len(file.by_type("IfcElementAssembly")) == 1
    assert len(file.by_type("IfcDiscreteAccessory")) == 1
    assert not file.by_type("IfcMember")
    assert result["design"]["duct"]["diameter_mm"] is None


def test_selected_hanger_detail_uses_aligned_slab_and_exports_fixing(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    structure = SyntheticModel(unit="MILLIMETRE")
    slab = structure.host_box("IfcSlab", "Slab", [0, -1, 2.3], [2, 1, 2.5])
    for item in (model, structure):
        building = item.storey.Decomposes[0].RelatingObject
        site = building.Decomposes[0].RelatingObject
        item._place(site, [0, 0, 0])
        item._place(building, [0, 0, 0])
    model.save(source["source_path"])
    structural_path = tmp_path / "structural.ifc"
    structure.save(structural_path)
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    result["design"]["supports"][0]["selected_support_detail"] = {
        "source": "Detail H-17", "configuration": "HANGER", "host_guid": slab.GlobalId,
        "fixing_point_m": [1, 0, 2.3], "fixing_source": "Anchor schedule A-2",
        "components": [
            {"name": "Selected hanger", "role": "Hanger", "shape": "round", "width_m": 0.01,
             "start_m": [1, 0, 2.152], "end_m": [1, 0, 2.3]},
            {"name": "Specified anchor", "role": "Fixing", "shape": "round", "width_m": 0.008,
             "start_m": [1, 0, 2.28], "end_m": [1, 0, 2.35]},
        ]}
    file = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], structural_path=structural_path, **source).decode())
    assembly = file.by_type("IfcElementAssembly")[0]
    assert len(file.by_type("IfcMechanicalFastener")) == 1
    assert {part.Name for part in assembly.IsDecomposedBy[0].RelatedObjects} == {
        "Schematic round duct clamp", "Selected hanger", "Specified anchor"}
    props = {p.Name: p.NominalValue.wrappedValue for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["IntendedSubstrateGUID"] == slab.GlobalId
    assert props["SupportDetailSource"] == "Detail H-17"
    assert props["FixingDetailSource"] == "Anchor schedule A-2"
    assert props["AssemblyCompleteness"] == "DETAIL_GEOMETRY_UNVERIFIED"
    hanger = next(part for part in assembly.IsDecomposedBy[0].RelatedObjects if part.Name == "Selected hanger")
    hanger_solid = hanger.Representation.Representations[0].Items[0]
    hanger_frame = ifcopenshell.util.placement.get_local_placement(hanger.ObjectPlacement)
    assert hanger_frame[:3, 3] == pytest.approx([1, 0, 2.152])
    assert hanger_frame[:3, 2] == pytest.approx([0, 0, 1])
    assert hanger_solid.Depth == pytest.approx(0.148)
    assert hanger_frame[:3, 3] + hanger_frame[:3, 2] * hanger_solid.Depth == pytest.approx([1, 0, 2.3])
    r03 = next(check for check in check_duct_supports(file)["supports"][0]["checks"] if check["rule_id"] == "R03")
    assert r03["status"] == "REVIEW" and r03["measured_mm"] is None
    assert r03["load_path"]["substrate"]["documented_ids"] == [slab.GlobalId]


def test_selected_detail_without_structure_names_missing_input(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["selected_support_detail"] = {
        "source": "Detail H-17", "configuration": "HANGER", "host_guid": "missing",
        "fixing_point_m": [1, 0, 2.3], "fixing_source": "Anchor schedule A-2",
        "components": [{"role": "Hanger", "name": "Selected hanger", "shape": "round", "width_m": 0.01,
                        "start_m": [1, 0, 2.152], "end_m": [1, 0, 2.3]},
                       {"role": "Fixing", "name": "Specified anchor", "shape": "round", "width_m": 0.008,
                        "start_m": [1, 0, 2.28], "end_m": [1, 0, 2.35]}]}
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assembly = file.by_type("IfcElementAssembly")[0]
    props = {p.Name: p.NominalValue.wrappedValue for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert "aligned structural model" in props["MissingInput"]
    assert "selected support detail" not in props["MissingInput"]
    assert "IntendedSubstrateGUID" not in props
    assert next(check for check in check_duct_supports(file)["supports"][0]["checks"] if check["rule_id"] == "R03")["status"] == "REVIEW"


def test_four_candidate_study_keeps_source_reference_and_proposed_spacing(tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    duct = model.pipe("Round duct", [0, 0, 2], [7, 0, 2], diameter=0.125,
                      cls="IfcDuctSegment")
    source_path = tmp_path / "source_hvac.ifc"
    model.save(source_path)
    result = _rect_result()
    result["element_uid"] = f"{source_path.stem}:{duct.GlobalId}"
    result["design"]["assembly"] = None
    result["design"]["duct"]["centreline"] = {"start": [0, 0, 2], "end": [7, 0, 2]}
    result["design"]["supports"] = [
        {"index": i, "station_m": 0.3 + i * 1.5919,
         "centre": [0.3 + i * 1.5919, 0, 2], "status": "NO_HOST_CANDIDATE_ABOVE",
         "host_candidate": None} for i in range(4)]
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0, 1, 2, 3], source_path=source_path, source_guid=duct.GlobalId).decode())
    report = check_duct_supports(exported, source_hvac=source_path)
    rows = report["supports"]
    assert not exported.by_type("IfcFlowSegment")
    assert len(rows) == 4
    assert {row["support_id"] for row in rows} == {
        assembly.GlobalId for assembly in exported.by_type("IfcElementAssembly")}
    assert {row["duct_id"] for row in rows} == {None}
    assert {row["source_duct_guid"] for row in rows} == {duct.GlobalId}
    assert all(len(row["component_ids"]) == 1 for row in rows)
    assert all(row["overall_status"] == "REVIEW" for row in rows)
    assert all(row["proposed_spacing_mm"]["value"] == pytest.approx(1591.9) for row in rows)
    assert all(row["proposed_spacing_mm"]["provenance"] == "ASSUMPTION" for row in rows)
    assert all(next(c for c in row["checks"] if c["rule_id"] == "R01")["measured_mm"] is None
               for row in rows)
    for row in rows:
        r03 = next(c for c in row["checks"] if c["rule_id"] == "R03")
        assert r03["status"] == "REVIEW" and r03["measured_mm"] is None
        assert "Only the schematic clamp is modeled" in r03["reason"]
        assert all(term in r03["reason"] for term in ("hanger or bracket", "fixing method", "structural substrate"))
        assert r03["load_path"]["clamp"]["ids"] == row["component_ids"]
        assert r03["load_path"]["substrate"]["documented_ids"] == []
        assert "intended support detail" in row["suggested_action"]
        assert "structural model or drawing" in row["suggested_action"]
    assert report["alignment"]["source_hvac"]["status"] == "UNVERIFIED"


def test_four_clamps_export_four_free_ended_preview_rods(tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    duct = model.pipe("Round duct", [0, 0, 2], [7, 0, 2], diameter=0.125,
                      cls="IfcDuctSegment")
    source_path = tmp_path / "source_hvac.ifc"
    model.save(source_path)
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["duct"]["centreline"] = {"start": [0, 0, 2], "end": [7, 0, 2]}
    result["design"]["supports"] = [
        {"index": i, "station_m": 0.3 + i * 1.59,
         "centre": [0.3 + i * 1.59, 0, 2], "status": "NO_HOST_CANDIDATE_ABOVE",
         "host_candidate": None} for i in range(4)]
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0, 1, 2, 3], source_path=source_path, source_guid=duct.GlobalId,
        preview_mode=True, preview_rod_length_m=1.0,
        preview_rod_diameter_m=0.008).decode())
    assemblies = exported.by_type("IfcElementAssembly")
    assert len(assemblies) == 4
    assert len(exported.by_type("IfcDiscreteAccessory")) == 4
    rods = exported.by_type("IfcMember")
    assert len(rods) == 4
    assert not exported.by_type("IfcMechanicalFastener")
    for assembly in assemblies:
        parts = assembly.IsDecomposedBy[0].RelatedObjects
        assert len(parts) == 2
        assert {part.is_a() for part in parts} == {"IfcDiscreteAccessory", "IfcMember"}
        rod = next(part for part in parts if part.is_a("IfcMember"))
        props = {p.Name: p.NominalValue.wrappedValue
                 for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
        assert props["RodLength_m"] == pytest.approx(1.0)
        assert props["RodDiameter_m"] == pytest.approx(0.008)
        assert props["RodLengthProvenance"] == "ASSUMPTION"
        assert props["RodDiameterProvenance"] == "ASSUMPTION"
        assert "no product selected" in props["RodDiameterOrigin"]
        assert "FREE_END" in props["PreviewStatus"]
        solid = rod.Representation.Representations[0].Items[0]
        assert solid.Depth == pytest.approx(1.0)
        assert solid.SweptArea.Radius == pytest.approx(0.004)
        frame = ifcopenshell.util.placement.get_local_placement(rod.ObjectPlacement)
        station = props["Station_m"]
        assert frame[:3, 3] == pytest.approx([station, 0, 2.0645], abs=0.001)
        assert frame[:3, 2] == pytest.approx([0, 0, 1])
        assert frame[:3, 3] + frame[:3, 2] * solid.Depth == pytest.approx([station, 0, 3.0645], abs=0.001)
        assembly_props = {p.Name: p.NominalValue.wrappedValue
                          for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
        assert assembly_props["AssemblyCompleteness"] == "SCHEMATIC_PREVIEW_NO_HOST"
    report = check_duct_supports(exported, source_hvac=source_path)
    assert len(report["supports"]) == 4
    for row in report["supports"]:
        r03 = next(c for c in row["checks"] if c["rule_id"] == "R03")
        assert r03["status"] == "REVIEW"
        assert r03["measured_mm"] is None
        assert "free end" in r03["reason"]
        assert "structural model or drawing" in row["suggested_action"]


@pytest.mark.parametrize("host_class", ["IfcSlab", "IfcBeam"])
def test_preview_rod_uses_measured_overhead_host_candidate(tmp_path, host_class):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = {
        "guid": "candidate-guid", "class": host_class,
        "classification": "GEOMETRIC_HOST_CANDIDATE", "hit_point": [1, 0, 3]}
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, preview_mode=True,
        preview_rod_diameter_m=0.008).decode())
    rod = exported.by_type("IfcMember")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    start = np.array([1, 0, 2.152])
    assert props["RodLength_m"] == pytest.approx(3 - start[2])
    assert props["RodLengthProvenance"] == "DERIVED"
    assert props["HostRelation"] == "GEOMETRIC_HOST_CANDIDATE; NO_FIXING"
    assert props["HostCandidateGUID"] == "candidate-guid"
    frame = ifcopenshell.util.placement.get_local_placement(rod.ObjectPlacement)
    solid = rod.Representation.Representations[0].Items[0]
    assert frame[:3, 3] + frame[:3, 2] * solid.Depth == pytest.approx([1, 0, 3])
    assembly = exported.by_type("IfcElementAssembly")[0]
    assembly_props = {p.Name: p.NominalValue.wrappedValue
                      for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert assembly_props["AssemblyCompleteness"] == "SCHEMATIC_PREVIEW_HOST_CANDIDATE"
    r03 = next(c for c in check_duct_supports(exported)["supports"][0]["checks"] if c["rule_id"] == "R03")
    assert r03["status"] == "REVIEW"


def test_preview_without_host_uses_assumed_one_metre_free_ended_rod(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, preview_mode=True, preview_rod_diameter_m=0.008).decode())
    rods = exported.by_type("IfcMember")
    assert len(rods) == 1
    rod_props = {p.Name: p.NominalValue.wrappedValue
                 for p in rods[0].IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert rod_props["RodLength_m"] == pytest.approx(1.0)
    assert rod_props["RodLengthProvenance"] == "ASSUMPTION"
    assert "User-specified 1 m" in rod_props["RodLengthOrigin"]
    assert "FREE_END" in rod_props["PreviewStatus"]
    assert len(exported.by_type("IfcDiscreteAccessory")) == 1
    assembly = exported.by_type("IfcElementAssembly")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["AssemblyCompleteness"] == "SCHEMATIC_PREVIEW_NO_HOST"
    assert props["PreviewRodLength_m"] == pytest.approx(1.0)
    assert props["PreviewRodLengthProvenance"] == "ASSUMPTION"
    assert "User-specified 1 m" in props["PreviewRodLengthOrigin"]


def test_preview_rod_uses_aligned_structural_slab(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    structure = SyntheticModel(unit="MILLIMETRE")
    slab = structure.host_box("IfcSlab", "Slab", [0, -1, 2.5], [2, 1, 2.7])
    for item in (model, structure):
        building = item.storey.Decomposes[0].RelatingObject
        site = building.Decomposes[0].RelatingObject
        item._place(site, [0, 0, 0])
        item._place(building, [0, 0, 0])
    model.save(source["source_path"])
    structural_path = tmp_path / "structure.ifc"
    structure.save(structural_path)
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, structural_path=structural_path,
        preview_mode=True, preview_rod_diameter_m=0.008).decode())
    rod = exported.by_type("IfcMember")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["HostCandidateGUID"] == slab.GlobalId
    assert props["RodLength_m"] == pytest.approx(2.5 - 2.152)
    assembly = exported.by_type("IfcElementAssembly")[0]
    assembly_props = {p.Name: p.NominalValue.wrappedValue
                      for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert assembly_props["HostRelation"] == "GEOMETRIC_HOST_CANDIDATE"
    assert "IntendedSubstrateGUID" not in assembly_props
    assert slab.GlobalId in assembly_props["HostCandidate"]


def test_documented_uc1_alignment_allows_measured_structural_hit(tmp_path, monkeypatch):
    import ui_uc1.ifc_export as exporter

    source, model = _source(tmp_path, round_duct=True)
    structure = SyntheticModel(unit="MILLIMETRE")
    slab = structure.host_box("IfcSlab", "Slab", [0, -1, 2.5], [2, 1, 2.7])
    model.save(source["source_path"])
    structural_path = tmp_path / "structure.ifc"
    structure.save(structural_path)
    monkeypatch.setattr(exporter, "_structural_alignment",
                        lambda *_args: {"status": "UNVERIFIED", "reason": "Sparse IFC placements"})
    monkeypatch.setattr(exporter, "documented_structural_alignment",
                        lambda *_args: {"status": "LIKELY_ALIGNED", "provenance": "DERIVED",
                                        "reason": "Matching published coordinate specification"})
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None

    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, structural_path=structural_path,
        preview_mode=True, preview_rod_diameter_m=0.008).decode())

    rod = exported.by_type("IfcMember")[0]
    rod_props = {p.Name: p.NominalValue.wrappedValue
                 for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert rod_props["HostCandidateGUID"] == slab.GlobalId
    assert rod_props["RodLengthProvenance"] == "DERIVED"
    assembly = exported.by_type("IfcElementAssembly")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in assembly.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["StructuralAlignment"] == "LIKELY_ALIGNED"
    assert props["StructuralAlignmentProvenance"] == "DERIVED"
    assert props["StructuralAlignmentReason"] == "Matching published coordinate specification"


def test_preview_rod_finds_same_ifc_slab_and_derives_length(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    slab = model.host_box("IfcSlab", "Overhead slab", [0, -1, 2.5], [2, 1, 2.7])
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, preview_mode=True, preview_rod_diameter_m=0.008).decode())

    rod = exported.by_type("IfcMember")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["HostCandidateGUID"] == slab.GlobalId
    assert props["RodLength_m"] == pytest.approx(2.5 - 2.152)
    assert props["RodLengthProvenance"] == "DERIVED"
    frame = ifcopenshell.util.placement.get_local_placement(rod.ObjectPlacement)
    solid = rod.Representation.Representations[0].Items[0]
    assert frame[:3, 3] + frame[:3, 2] * solid.Depth == pytest.approx([1, 0, 2.5])


def test_preview_rod_uses_nearest_hit_across_aligned_models(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    near_slab = model.host_box("IfcSlab", "Near source slab", [0, -1, 2.4], [2, 1, 2.6])
    structure = SyntheticModel(unit="MILLIMETRE")
    structure.host_box("IfcSlab", "Far structural slab", [0, -1, 2.8], [2, 1, 3.0])
    for item in (model, structure):
        building = item.storey.Decomposes[0].RelatingObject
        site = building.Decomposes[0].RelatingObject
        item._place(site, [0, 0, 0])
        item._place(building, [0, 0, 0])
    model.save(source["source_path"])
    structural_path = tmp_path / "structure.ifc"
    structure.save(structural_path)
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, structural_path=structural_path,
        preview_mode=True, preview_rod_diameter_m=0.008).decode())

    rod = exported.by_type("IfcMember")[0]
    props = {p.Name: p.NominalValue.wrappedValue
             for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["HostCandidateGUID"] == near_slab.GlobalId
    assert props["RodLength_m"] == pytest.approx(2.4 - 2.152)


def test_round_clamp_sits_on_duct_under_linked_insulation_and_rod_reaches_slab(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    duct = model.f.by_guid(source["source_guid"])
    covering = run("root.create_entity", model.f, ifc_class="IfcCovering", name="20 mm duct insulation")
    covering.PredefinedType = "INSULATION"
    profile = model.f.create_entity("IfcCircleHollowProfileDef", ProfileType="AREA",
                                    Radius=model._u(0.17), WallThickness=model._u(0.02))
    model._place(covering, [0, 0, 2], direction=(1, 0, 0))
    model._extrude(covering, profile, 4.0)
    model._finish(covering, None)
    model.f.create_entity("IfcRelCoversBldgElements", GlobalId=ifcopenshell.guid.new(),
                          RelatingBuildingElement=duct, RelatedCoverings=[covering])
    slab = model.host_box("IfcSlab", "Overhead slab", [0, -1, 2.6], [2, 1, 2.8])
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["host_candidate"] = None
    result["design"]["supports"][0]["fitting_context"] = [{
        "fitting_uid": "synthetic:elbow", "connection_source": "GEOMETRIC_INFERENCE",
        "station_m": 1.0, "status": "REVIEW", "required_distance_m": None}]
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], **source, preview_mode=True, preview_rod_diameter_m=0.008).decode())

    clamp = exported.by_type("IfcDiscreteAccessory")[0]
    clamp_props = {p.Name: p.NominalValue.wrappedValue
                   for p in clamp.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert clamp_props["SourceDuctRadius_m"] == pytest.approx(0.15)
    assert clamp_props["ClampRadius_m"] == pytest.approx(0.15)
    assert clamp_props["CoveringGUID"] == covering.GlobalId
    assert clamp_props["CoveringOuterRadius_m"] == pytest.approx(0.17)
    assert clamp_props["InsulationGeometryStatus"] == "MEASURED_AT_STATION"
    assert clamp_props["FittingReviewStatus"] == "REVIEW"
    assert json.loads(clamp_props["FittingCandidatesJSON"])[0]["connection_source"] == "GEOMETRIC_INFERENCE"
    assert clamp_props["ClampCenter_m"] == "[1.0, 0.0, 2.0]"
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(settings, clamp)
    clamp_vertices = np.array(shape.geometry.verts, dtype=float).reshape(-1, 3)
    assert clamp_vertices.mean(axis=0) == pytest.approx([1, 0, 2], abs=1e-6)
    assert clamp_vertices[:, 2].min() == pytest.approx(2 - 0.152)
    assert clamp_vertices[:, 2].max() == pytest.approx(2 + 0.152)
    rod = exported.by_type("IfcMember")[0]
    rod_props = {p.Name: p.NominalValue.wrappedValue
                 for p in rod.IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert rod_props["HostCandidateGUID"] == slab.GlobalId
    assert rod_props["RodLength_m"] == pytest.approx(2.6 - 2.152)
    assert rod_props["RodLengthProvenance"] == "DERIVED"
    clashes = check_collisions(exported.to_string().encode(), [source["source_path"]])
    assert not any(issue["source_guid"] == covering.GlobalId for issue in clashes["issues"])


def test_round_clamp_uses_duct_surface_when_linked_insulation_geometry_is_missing(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    duct = model.f.by_guid(source["source_guid"])
    covering = run("root.create_entity", model.f, ifc_class="IfcCovering", name="Insulation without shape")
    covering.PredefinedType = "INSULATION"
    model.f.create_entity("IfcRelCoversBldgElements", GlobalId=ifcopenshell.guid.new(),
                          RelatingBuildingElement=duct, RelatedCoverings=[covering])
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    exported = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert len(exported.by_type("IfcDiscreteAccessory")) == 1
    props = {p.Name: p.NominalValue.wrappedValue
             for p in exported.by_type("IfcElementAssembly")[0].IsDefinedBy[0].RelatingPropertyDefinition.HasProperties}
    assert props["ClampRadius_m"] == pytest.approx(0.15)
    assert props["InsulationGeometryStatus"] == "UNVERIFIED"
    assert "CoveringOuterRadius_m" not in props


def test_round_clamp_rejects_centre_off_measured_axis(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["supports"][0]["centre"] = [1, 0.01, 2]
    with pytest.raises(ValueError, match="Round clamp centre"):
        export_study_ifc(result, [0], **source)


@pytest.mark.parametrize("length,diameter", [(0.4, None), (0, 0.01),
                                               (0.4, -0.01), (float("nan"), 0.01)])
def test_preview_requires_explicit_positive_dimensions(tmp_path, length, diameter):
    with pytest.raises(ValueError, match="Preview rod"):
        export_study_ifc(_rect_result(), [0], source_path=tmp_path / "unused.ifc",
                         source_guid="unused", preview_mode=True,
                         preview_rod_length_m=length, preview_rod_diameter_m=diameter)


def test_preview_rejects_rod_wider_than_measured_duct(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    with pytest.raises(ValueError, match="smaller than the measured duct outer diameter"):
        export_study_ifc(result, [0], **source, preview_mode=True,
                         preview_rod_length_m=1.0, preview_rod_diameter_m=1.0)


def test_aligned_structural_hit_is_only_a_potential_substrate(tmp_path):
    source_model = SyntheticModel(unit="MILLIMETRE")
    duct = source_model.pipe("Round duct", [0, 0, 2], [4, 0, 2], diameter=0.125,
                             cls="IfcDuctSegment")
    structural_model = SyntheticModel(unit="MILLIMETRE")
    slab = structural_model.host_box("IfcSlab", "Slab", [0, -1, 2.3], [2, 1, 2.5])
    for model in (source_model, structural_model):
        building = model.storey.Decomposes[0].RelatingObject
        site = building.Decomposes[0].RelatingObject
        model._place(site, [0, 0, 0])
        model._place(building, [0, 0, 0])
    source_path, structure_path = tmp_path / "source_hvac.ifc", tmp_path / "structure.ifc"
    source_model.save(source_path)
    structural_model.save(structure_path)
    result = _rect_result()
    result["element_uid"] = f"{source_path.stem}:{duct.GlobalId}"
    result["design"]["assembly"] = None
    result["design"]["supports"] = [{"index": 0, "station_m": 1.0, "centre": [1, 0, 2],
                                      "status": "NO_HOST_CANDIDATE_ABOVE", "host_candidate": None}]
    exported = ifcopenshell.file.from_string(export_study_ifc(
        result, [0], source_path=source_path, source_guid=duct.GlobalId).decode())
    report = check_duct_supports(exported, source_hvac=source_path, structural=structure_path)
    row = report["supports"][0]
    assert report["alignment"]["structural"]["status"] == "LIKELY_ALIGNED"
    assert row["potential_substrate_ids"] == [slab.GlobalId]
    assert row["substrate_ids"] == []
    assert next(c for c in row["checks"] if c["rule_id"] == "R03")["status"] == "REVIEW"


def test_round_label_with_noncircular_ifc_shape_remains_annotation(tmp_path):
    source, model = _source(tmp_path)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert len(file.by_type("IfcAnnotation")) == 1
    assert not file.by_type("IfcElementAssembly")
    assert not file.by_type("IfcDiscreteAccessory")


def test_round_ifc_diameter_must_agree_with_measured_section(tmp_path):
    source, model = _source(tmp_path, round_duct=True)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["assembly"] = None
    result["design"]["duct"]["diameter_mm"] = 250
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert len(file.by_type("IfcAnnotation")) == 1
    assert not file.by_type("IfcDiscreteAccessory")


def test_hollow_round_profile_uses_outer_radius():
    angles = np.linspace(0, 2 * np.pi, 26, endpoint=False)
    vertices = np.array([[x, radius * np.cos(angle), radius * np.sin(angle)]
                         for x in (0., 2.) for radius in (0.0625, 0.0605) for angle in angles])
    measured = _round_radius(vertices, [0, 0, 0], [2, 0, 0], None)
    assert measured is not None
    assert measured.value == pytest.approx(0.0625)
    assert measured.provenance.value == "DERIVED"


def test_missing_host_does_not_create_a_rod(tmp_path):
    source, model = _source(tmp_path)
    model.save(source["source_path"])
    result = _rect_result()
    result["design"]["supports"][0]["rods"][0]["host"] = None
    file = ifcopenshell.file.from_string(export_study_ifc(result, [0], **source).decode())
    assert len(file.by_type("IfcElementAssembly")) == 1
    assert len(file.by_type("IfcMember")) == 2  # channel and one host-ended rod


def test_empty_and_invalid_selection_rejected(tmp_path):
    source, _ = _source(tmp_path)
    result = _rect_result()
    for rows in ([], [2], [-1], [True]):
        with pytest.raises(ValueError):
            export_study_ifc(result, rows, **source)


def test_missing_source_geometry_rejected(tmp_path):
    source, model = _source(tmp_path)
    model.save(source["source_path"])
    with pytest.raises(ValueError, match="Selected duct geometry is unavailable"):
        export_study_ifc(_rect_result(), [0], source_path=source["source_path"], source_guid="missing")
