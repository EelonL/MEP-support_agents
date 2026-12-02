"""Exercise the normal IFC checker entry point with small authored models."""

import json
import os
from pathlib import Path
import subprocess
import sys

import ifcopenshell
import ifcopenshell.api
import pytest

from mep_support.supports.checker import check_duct_supports
from tests.fixtures.builder import SyntheticModel


run = ifcopenshell.api.run


def _connect(model, a, b):
    model.relate_elements(a, b)


def _check(path, model):
    model.save(path)
    return check_duct_supports(path)["supports"]


def test_nested_assembly_parts_are_one_support_and_reach_r02(tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    slab = model.host_box("IfcSlab", "Host slab", [-1, -1, 3], [5, 1, 3.2])
    root = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="Ventilation duct support")
    nested = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="Rod and anchor group")
    rail = model.block("IfcMember", "Crossrail", [1, 0, 1.8])
    rod = model.block("IfcMember", "Threaded rod", [1, 0.2, 2.4])
    anchor = model.block("IfcMechanicalFastener", "Anchor bolt", [1, 0.2, 2.98])
    run("aggregate.assign_object", model.f, products=[nested, rail], relating_object=root)
    run("aggregate.assign_object", model.f, products=[rod, anchor], relating_object=nested)
    _connect(model, root, duct)
    _connect(model, anchor, slab)
    rows = _check(tmp_path / "nested.ifc", model)
    assert len(rows) == 1
    row = rows[0]
    assert row["support_id"] == root.GlobalId
    assert set(row["component_ids"]) == {nested.GlobalId, rail.GlobalId, rod.GlobalId, anchor.GlobalId}
    assert row["duct_id"] == duct.GlobalId
    assert row["substrate_ids"] == [slab.GlobalId]
    r02 = next(check for check in row["checks"] if check["rule_id"] == "R02")
    assert all(guid in r02["location"] for guid in (rail.GlobalId, rod.GlobalId, anchor.GlobalId))
    assert len(row["checks"]) == 6
    output = subprocess.check_output([sys.executable, "-m", "mep_support.supports.checker",
                                      str(tmp_path / "nested.ifc")], env=os.environ.copy(), text=True)
    assert json.loads(output)["supports"][0]["support_id"] == root.GlobalId


def test_ifc2x3_standalone_bracket_from_object_type_and_assigned_type(tmp_path):
    model = SyntheticModel(schema="IFC2X3", unit="MILLIMETRE")
    duct = model.pipe("Supply duct", [0, 0, 2], [4, 0, 2], cls="IfcFlowSegment")
    model.assign_type(duct, "IfcDuctSegmentType", name="Ventilation duct")
    bracket = model.block("IfcDiscreteAccessory", "Accessory", [1, 0, 1.8])
    bracket.ObjectType = "IV-kanavakannake"
    typ = model.assign_type(bracket, "IfcDiscreteAccessoryType", name="Hanger")
    typ.ElementType = "duct bracket"
    _connect(model, bracket, duct)
    rows = _check(tmp_path / "ifc2x3.ifc", model)
    assert len(rows) == 1
    assert rows[0]["support_id"] == bracket.GlobalId
    assert rows[0]["duct_id"] == duct.GlobalId


def test_proxy_support_and_incomplete_grouping_are_review(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    proxy = model.block("IfcBuildingElementProxy", "duct hanger", [1, 0, 1.8])
    _connect(model, proxy, duct)
    anchor = model.block("IfcMechanicalFastener", "Anchor bolt", [1, 0, 2.8])
    model._pset(anchor, "Pset_DuctSupportGrouping", {})
    pset = next(rel.RelatingPropertyDefinition for rel in anchor.IsDefinedBy if rel.is_a("IfcRelDefinesByProperties"))
    pset.HasProperties = [model.f.create_entity("IfcPropertySingleValue", Name="SupportGUID",
                                                NominalValue=model.f.create_entity("IfcText", "unknown-support"))]
    rows = _check(tmp_path / "proxy.ifc", model)
    assert len(rows) == 1
    row = rows[0]
    assert row["support_id"] == proxy.GlobalId
    assert row["candidate_component_ids"] == [anchor.GlobalId]
    assert row["overall_status"] == "REVIEW"
    assert "grouping" in next(c for c in row["checks"] if c["rule_id"] == "R02")["reason"]
    assert all(c["measured_mm"] is None for c in row["checks"])


def test_ifc4x3_suspension_signal_requires_duct_relationship(tmp_path):
    model = SyntheticModel(schema="IFC4X3", unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    confirmed = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="Hanger")
    confirmed.PredefinedType = "SUSPENSIONASSEMBLY"
    _connect(model, confirmed, duct)
    unrelated = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="Hanger")
    unrelated.PredefinedType = "SUSPENSIONASSEMBLY"
    rows = _check(tmp_path / "suspension.ifc", model)
    assert [row["support_id"] for row in rows] == [confirmed.GlobalId]


def test_assembly_shape_replaces_child_shapes_in_r02(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    root = model.block("IfcElementAssembly", "duct hanger", [1, 0, 1.8])
    rod = model.block("IfcMember", "Threaded rod", [1, 0.2, 2.4])
    run("aggregate.assign_object", model.f, products=[rod], relating_object=root)
    _connect(model, root, duct)
    row = _check(tmp_path / "assembly_shape.ifc", model)[0]
    r02 = next(check for check in row["checks"] if check["rule_id"] == "R02")
    assert row["component_ids"] == [rod.GlobalId]
    assert r02["location"] == root.GlobalId


def test_separate_part_grouping_field_and_ambiguous_links(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    first = model.block("IfcBuildingElementProxy", "duct hanger", [1, 0, 1.8])
    second = model.block("IfcBuildingElementProxy", "duct hanger", [3, 0, 1.8])
    _connect(model, first, duct)
    _connect(model, second, duct)
    assigned = model.block("IfcMechanicalFastener", "Anchor bolt", [1, 0, 2.8])
    ambiguous = model.block("IfcMechanicalFastener", "Anchor bolt", [2, 0, 2.8])
    pset = model.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                 Name="Pset_DuctSupportGrouping", HasProperties=[
                                     model.f.create_entity("IfcPropertySingleValue", Name="SupportGUID",
                                                           NominalValue=model.f.create_entity("IfcText", first.GlobalId))])
    model.f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                          RelatedObjects=[assigned], RelatingPropertyDefinition=pset)
    _connect(model, ambiguous, first)
    _connect(model, ambiguous, second)
    rows = _check(tmp_path / "separate.ifc", model)
    by_id = {row["support_id"]: row for row in rows}
    assert len(rows) == 2
    assert assigned.GlobalId in by_id[first.GlobalId]["component_ids"]
    assert ambiguous.GlobalId in by_id[first.GlobalId]["candidate_component_ids"]
    assert ambiguous.GlobalId in by_id[second.GlobalId]["candidate_component_ids"]
    assert ambiguous.GlobalId not in by_id[first.GlobalId]["component_ids"]


def test_rectangular_duct_clearance_below_default_is_fail_with_provenance(tmp_path):
    model = SyntheticModel(unit="MILLIMETRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    slab = model.host_box("IfcSlab", "Low slab", [-1, -1, 2.19], [5, 1, 2.3])
    hanger = model.block("IfcDiscreteAccessory", "duct hanger", [1, 0, 1.7])
    _connect(model, hanger, duct)
    row = _check(tmp_path / "low.ifc", model)[0]
    r01 = next(check for check in row["checks"] if check["rule_id"] == "R01")
    assert r01["status"] == "FAIL"
    assert r01["measured_mm"] == pytest.approx(40, abs=0.01)
    assert r01["required_mm"] == 50
    assert r01["location"] == f"{duct.GlobalId} / {slab.GlobalId}"
    assert r01["measured_source"]["provenance"] == "DERIVED"
    assert r01["required_source"]["provenance"] == "RULE"
    assert row["overall_status"] == "FAIL"


def test_large_bare_duct_gap_and_missing_obstacle_remain_review(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    model.host_box("IfcSlab", "High slab", [-1, -1, 2.35], [5, 1, 2.5])
    unrepresented = model.structural("IfcWall", "Unrepresented wall")
    hanger = model.block("IfcDiscreteAccessory", "duct hanger", [1, 0, 1.7])
    _connect(model, hanger, duct)
    row = _check(tmp_path / "unknown.ifc", model)[0]
    checks = {check["rule_id"]: check for check in row["checks"]}
    assert checks["R01"]["status"] == "REVIEW"
    assert checks["R01"]["measured_mm"] == pytest.approx(200, abs=0.01)
    assert "insulation" in checks["R01"]["reason"]
    assert checks["R02"]["status"] == "REVIEW"
    assert unrepresented.GlobalId in checks["R02"]["reason"]


def test_explicit_insulation_outer_surface_can_pass_r01(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    cover = model.host_box("IfcCovering", "Duct insulation", [0, -0.2, 1.8], [4, 0.2, 2.2])
    cover.PredefinedType = "INSULATION"
    model.f.create_entity("IfcRelCoversBldgElements", GlobalId=ifcopenshell.guid.new(),
                          RelatingBuildingElement=duct, RelatedCoverings=[cover])
    model.host_box("IfcSlab", "Slab", [-1, -1, 2.27], [5, 1, 2.5])
    hanger = model.block("IfcDiscreteAccessory", "duct hanger", [1, 0, 1.7])
    _connect(model, hanger, duct)
    row = _check(tmp_path / "insulated.ifc", model)[0]
    r01 = next(check for check in row["checks"] if check["rule_id"] == "R01")
    assert r01["status"] == "PASS"
    assert r01["measured_mm"] == pytest.approx(70, abs=0.01)
    assert row["overall_status"] == "REVIEW"


def test_other_support_is_considered_by_r02(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    first = model.block("IfcDiscreteAccessory", "duct hanger", [1, 0, 1.7])
    second = model.block("IfcDiscreteAccessory", "duct hanger", [1, 0, 1.7])
    _connect(model, first, duct)
    _connect(model, second, duct)
    rows = _check(tmp_path / "overlapping_supports.ifc", model)
    by_id = {row["support_id"]: row for row in rows}
    for own, other in ((first, second), (second, first)):
        r02 = next(check for check in by_id[own.GlobalId]["checks"] if check["rule_id"] == "R02")
        assert r02["status"] == "REVIEW"
        assert other.GlobalId in r02["reason"]


def test_r02_tessellates_shared_obstacle_once(monkeypatch):
    from mep_support.supports import checker

    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    obstacle = model.host_box("IfcCableCarrierSegment", "Cable tray",
                              [0, 1, 1.5], [4, 1.2, 1.8])
    for x in (1, 2, 3):
        hanger = model.block("IfcDiscreteAccessory", "duct hanger", [x, 0, 1.7])
        _connect(model, hanger, duct)
    original = checker._mesh
    calls = []

    def counting_mesh(entity, settings):
        calls.append(entity.GlobalId)
        return original(entity, settings)

    monkeypatch.setattr(checker, "_mesh", counting_mesh)
    rows = checker.check_duct_supports(model.f)["supports"]
    assert len(rows) == 3
    assert calls.count(obstacle.GlobalId) == 1


def test_r02_reuses_identified_support_meshes(monkeypatch):
    import mep_support.supports.checker as checker
    import mep_support.supports.identify as identify

    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    hangers = [model.block("IfcDiscreteAccessory", "duct hanger", [x, 0, 1.7]) for x in (1, 3)]
    for hanger in hangers:
        _connect(model, hanger, duct)
    original = identify._mesh
    calls = []

    def counting_mesh(entity, settings):
        calls.append(entity.GlobalId)
        return original(entity, settings)

    monkeypatch.setattr(identify, "_mesh", counting_mesh)
    monkeypatch.setattr(checker, "_mesh", counting_mesh)
    progress = []
    rows = checker.check_duct_supports(model.f, progress=progress.append)["supports"]
    assert len(rows) == 2
    assert all(calls.count(hanger.GlobalId) == 1 for hanger in hangers)
    assert progress[-1] == "Checking R01–R06: support 2/2"


def test_r01_reuses_shared_duct_and_host_meshes(monkeypatch):
    import mep_support.supports.checker as checker

    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    slab = model.host_box("IfcSlab", "Shared slab", [-1, -1, 3], [5, 1, 3.2])
    hangers = [model.block("IfcDiscreteAccessory", "duct hanger", [x, 0, 1.7]) for x in (1, 3)]
    for hanger in hangers:
        _connect(model, hanger, duct)
    original = checker._mesh
    calls = []

    def counting_mesh(entity, settings):
        calls.append(entity.GlobalId)
        return original(entity, settings)

    monkeypatch.setattr(checker, "_mesh", counting_mesh)
    assert len(checker.check_duct_supports(model.f)["supports"]) == 2
    assert calls.count(duct.GlobalId) == 1
    # R01 and R02 keep separate caches because their geometry checks differ.
    assert calls.count(slab.GlobalId) == 2


def test_available_uc1_study_ifc_is_kept_as_candidates():
    fixture = Path(__file__).resolve().parents[1] / "outputs/bim4lca_uc1_round_support_check.ifc"
    rows = check_duct_supports(fixture)["supports"]
    file = ifcopenshell.open(str(fixture))
    assemblies = file.by_type("IfcElementAssembly")
    copied = file.by_type("IfcDuctSegment")[0]
    assert len(rows) == len(assemblies) == 3
    assert {row["support_id"] for row in rows} == {assembly.GlobalId for assembly in assemblies}
    assert {row["duct_id"] for row in rows} == {copied.GlobalId}
    assert all(row["candidate_kind"] == "STUDY_CANDIDATE" for row in rows)
    assert all(row["design_status"] == "CANDIDATE_STATIONS_ONLY" for row in rows)
    assert all(row["assembly_completeness"] == "CLAMP_ONLY_NO_HOST" for row in rows)
    assert all(len(row["component_ids"]) == 1 for row in rows)
    assert all(row["geometry_observations"]["radius_mm"]["provenance"] == "DERIVED" for row in rows)
    assert all(row["geometry_observations"]["band_width_mm"]["provenance"] == "ASSUMPTION"
               for row in rows)
    assert all(row["overall_status"] == "REVIEW" for row in rows)
    assert all(next(c for c in row["checks"] if c["rule_id"] == "R01")["measured_mm"] is None
               for row in rows)
    for row in rows:
        r03 = next(c for c in row["checks"] if c["rule_id"] == "R03")
        assert r03["status"] == "REVIEW" and r03["measured_mm"] is None
        assert "Only the schematic clamp is modeled" in r03["reason"]
        assert "structural model or drawing" in row["suggested_action"]


def test_r03_reads_documented_fixing_without_separate_fixing_geometry(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    slab = model.host_box("IfcSlab", "Slab", [-1, -1, 3], [5, 1, 3.2])
    assembly = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="duct hanger")
    clamp = model.block("IfcDiscreteAccessory", "duct clamp", [1, 0, 1.8])
    rod = model.block("IfcMember", "threaded rod", [1, 0, 2.4])
    run("aggregate.assign_object", model.f, products=[clamp, rod], relating_object=assembly)
    _connect(model, assembly, duct)
    _connect(model, rod, slab)
    values = {"Configuration": "SUSPENDED_ROUND", "DesignReference": "Detail D-01",
              "FixingMethod": "Specified anchor in slab", "IntendedSubstrateGUID": slab.GlobalId,
              "ConnectionDetail": "Clamp to rod to anchor"}
    pset = model.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                 Name="Pset_DuctSupportDetail", HasProperties=[
                                     model.f.create_entity("IfcPropertySingleValue", Name=key,
                                                           NominalValue=model.f.create_entity("IfcText", value))
                                     for key, value in values.items()])
    model.f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                          RelatedObjects=[assembly], RelatingPropertyDefinition=pset)
    row = _check(tmp_path / "detail.ifc", model)[0]
    r03 = next(check for check in row["checks"] if check["rule_id"] == "R03")
    assert r03["status"] == "REVIEW" and r03["measured_mm"] is None
    assert r03["load_path"]["fixing"]["method"] == "Specified anchor in slab"
    assert r03["load_path"]["substrate"]["documented_ids"] == [slab.GlobalId]
    assert "suitability" in r03["reason"] and "tool access" in r03["reason"]


@pytest.mark.parametrize("with_reference", [False, True])
def test_r03_fails_documented_fixing_to_distribution_element(tmp_path, with_reference):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    assembly = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="duct hanger")
    _connect(model, assembly, duct)
    values = {"FixingMethod": "Anchor", "IntendedSubstrateGUID": duct.GlobalId}
    if with_reference:
        values["DesignReference"] = "Detail D-02"
    pset = model.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                 Name="Pset_DuctSupportDetail", HasProperties=[
                                     model.f.create_entity("IfcPropertySingleValue", Name=key,
                                                           NominalValue=model.f.create_entity("IfcText", value))
                                     for key, value in values.items()])
    model.f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                          RelatedObjects=[assembly], RelatingPropertyDefinition=pset)
    row = _check(tmp_path / "wrong_substrate.ifc", model)[0]
    r03 = next(check for check in row["checks"] if check["rule_id"] == "R03")
    assert r03["status"] == "FAIL" and r03["measured_mm"] is None
    assert "distribution element" in r03["reason"]
    assert row["overall_status"] == "FAIL"
    assert "Correct the documented fixing substrate" in row["suggested_action"]


def test_r03_wall_bracket_uses_documented_configuration_without_clamp(tmp_path):
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    wall = model.host_box("IfcWall", "Wall", [0, -0.5, 1], [4, -0.3, 3])
    assembly = run("root.create_entity", model.f, ifc_class="IfcElementAssembly", name="duct bracket")
    bracket = model.block("IfcMember", "wall bracket", [1, -0.2, 2])
    run("aggregate.assign_object", model.f, products=[bracket], relating_object=assembly)
    _connect(model, assembly, duct)
    _connect(model, bracket, wall)
    pset = model.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                 Name="Pset_DuctSupportDetail", HasProperties=[
                                     model.f.create_entity("IfcPropertySingleValue", Name="Configuration",
                                                           NominalValue=model.f.create_entity("IfcText", "WALL_BRACKET"))])
    model.f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                          RelatedObjects=[assembly], RelatingPropertyDefinition=pset)
    row = _check(tmp_path / "wall_bracket.ifc", model)[0]
    r03 = next(check for check in row["checks"] if check["rule_id"] == "R03")
    assert r03["status"] == "REVIEW"
    assert r03["load_path"]["configuration"] == "WALL_BRACKET"
    assert r03["load_path"]["hanger_or_bracket"]["ids"] == [bracket.GlobalId]
    assert "clamp or duct-to-support interface" not in r03["reason"]


def test_r03_study_detail_can_document_fixing_without_geometry():
    fixture = Path(__file__).resolve().parents[1] / "outputs/bim4lca_uc1_round_support_check.ifc"
    file = ifcopenshell.open(str(fixture))
    assembly = file.by_type("IfcElementAssembly")[0]
    pset = file.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                              Name="Pset_DuctSupportDetail", HasProperties=[
                                  file.create_entity("IfcPropertySingleValue", Name=key,
                                                     NominalValue=file.create_entity("IfcText", value))
                                  for key, value in {"DesignReference": "Detail D-03",
                                                     "FixingMethod": "Specified anchor"}.items()])
    file.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                       RelatedObjects=[assembly], RelatingPropertyDefinition=pset)
    row = next(row for row in check_duct_supports(file)["supports"]
               if row["support_id"] == assembly.GlobalId)
    r03 = next(check for check in row["checks"] if check["rule_id"] == "R03")
    assert r03["status"] == "REVIEW"
    assert r03["load_path"]["fixing"]["method"] == "Specified anchor"
    assert "fixing method" not in r03["reason"]
    assert "intended structural substrate" in r03["reason"]
