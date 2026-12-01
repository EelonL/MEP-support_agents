"""Synthetic IFC geometry and BCF topics for UC1 collision review."""

import io
import json
import math
import zipfile
from xml.etree import ElementTree as ET

import ifcopenshell
import ifcopenshell.api
import pytest

from tests.fixtures.builder import SyntheticModel, run
from ui_uc1.collision_bcf import _is_intended_rod_endpoint, _representation_bounds, bcf_bytes, check_collisions


def _mark_rod(model, product, start=(0, 0, -0.5), end=(0, 0, 0.5)):
    pset = run("pset.add_pset", model.f, product=product, name="Pset_UC1SupportStudy")
    run("pset.edit_pset", model.f, pset=pset, properties={
        "PartRole": "Rod", "Start_m": json.dumps(start),
        "End_m": json.dumps(end)})


def test_penetration_generates_bcf_issue_with_both_real_ifc_guids(tmp_path):
    generated = SyntheticModel(unit="METRE")
    support = generated.block("IfcMember", "Support", (0, 0, 0), size=1)
    _mark_rod(generated, support)
    source = SyntheticModel(unit="MILLIMETRE")
    pipe = source.block("IfcPipeSegment", "Pipe", (0.25, 0.2, 0.1), size=1)
    path = tmp_path / "pipes.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["generated_count"] == report["source_count"] == 1
    assert report["rod_count"] == 1
    assert report["check_status"] == "CHECKED"
    assert len(report["issues"]) == 1
    assert report["issues"][0]["status"] == "REVIEW"
    assert report["issues"][0]["classification"] == "PENETRATION"
    assert report["issues"][0]["penetration_m"]["value"] > 0.002
    assert report["issues"][0]["penetration_m"]["provenance"] == "DERIVED"
    assert report["issues"][0]["generated_guid"] == support.GlobalId
    assert report["issues"][0]["source_guid"] == pipe.GlobalId
    with zipfile.ZipFile(io.BytesIO(bcf_bytes(report))) as archive:
        assert "bcf.version" in archive.namelist()
        markup_name = next(name for name in archive.namelist() if name.endswith("markup.bcf"))
        markup = ET.fromstring(archive.read(markup_name))
        assert [node.text for node in markup.findall("Header/File/Filename")] == ["all.ifc", "pipes.ifc"]
        assert all(node.attrib["isExternal"] == "true" for node in markup.findall("Header/File"))
        assert markup.find("Topic/Title") is not None
        comment = markup.find("Comment")
        assert comment is not None
        assert comment.find("Date") is not None
        assert comment.find("Author").text == "UC1 deterministic collision service"
        assert comment.find("Comment").text == (
            f"Generated IfcMember (GUID {support.GlobalId}) penetrates existing "
            f"IfcPipeSegment (GUID {pipe.GlobalId}) in pipes.ifc. "
            "IfcOpenShell measured positive penetration away from the rod end caps."
        )
        assert markup.find("Viewpoints/Viewpoint").text == "viewpoint.bcfv"
        assert markup.find("Viewpoints/Snapshot").text == "snapshot.png"
        assert comment.find("Viewpoint").attrib["Guid"] == markup.find("Viewpoints").attrib["Guid"]
        viewpoint_name = markup_name.replace("markup.bcf", "viewpoint.bcfv")
        viewpoint = ET.fromstring(archive.read(viewpoint_name))
        assert viewpoint.find("Components/Visibility") is not None
        assert viewpoint.find("Components/Visibility").attrib["DefaultVisibility"] == "false"
        assert {row.attrib["IfcGuid"] for row in viewpoint.findall("Components/Visibility/Exceptions/Component")} == {
            support.GlobalId, pipe.GlobalId}
        assert {row.attrib["IfcGuid"] for row in viewpoint.findall("Components/Selection/Component")} == {
            support.GlobalId, pipe.GlobalId}
        assert {row.attrib["Color"] for row in viewpoint.findall("Components/Coloring/Color")} == {
            "EB5A1E", "3273BE"}
        camera = viewpoint.find("OrthogonalCamera")
        assert camera is not None
        assert all(camera.find(f"{part}/{axis}") is not None
                   for part in ("CameraViewPoint", "CameraDirection", "CameraUpVector")
                   for axis in "XYZ")
        assert float(camera.find("ViewToWorldScale").text) > 0
        png = archive.read(markup_name.replace("markup.bcf", "snapshot.png"))
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png) > 1000


def test_separated_geometry_has_no_issue(tmp_path):
    generated = SyntheticModel(unit="METRE")
    generated.block("IfcMember", "Support", (0, 0, 0), size=1)
    source = SyntheticModel(unit="METRE")
    source.block("IfcPipeSegment", "Pipe", (5, 0, 0), size=1)
    path = tmp_path / "pipes.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert report["rod_count"] == 0
    assert report["check_status"] == "NO_RODS"
    assert report["source_count"] == 0
    with zipfile.ZipFile(io.BytesIO(bcf_bytes(report))) as archive:
        assert archive.namelist() == ["bcf.version", "project.bcfp"]


def test_mapped_ifc_broad_phase_skips_distant_product_without_tessellating_it(tmp_path, monkeypatch):
    generated = SyntheticModel(unit="METRE")
    _mark_rod(generated, generated.block("IfcMember", "Support", (0, 0, 0), size=1))
    source = SyntheticModel(unit="MILLIMETRE")
    near = source.mapped_pipe("Near", (-0.6, 0.1, 0.1), (0.6, 0.1, 0.1), diameter=0.2)
    far = source.mapped_pipe("Far", (10, 0, 0), (11, 0, 0), diameter=0.2)
    path = tmp_path / "mapped.ifc"
    source.save(path)
    import ui_uc1.collision_bcf as collision_bcf

    checked = []
    original = collision_bcf._shape

    def record_shape(settings, product):
        checked.append(product.GlobalId)
        return original(settings, product)

    monkeypatch.setattr(collision_bcf, "_shape", record_shape)
    report = check_collisions(generated.f.to_string().encode(), [path])

    assert near.GlobalId in checked
    assert far.GlobalId not in checked
    assert report["total_represented"] == 2
    assert report["source_count"] == 1
    assert report["broadphase_skipped"] == 1
    assert report["issues"][0]["source_guid"] == near.GlobalId


def test_source_candidates_are_limited_to_rod_area_not_distant_clamp_area(tmp_path):
    generated = SyntheticModel(unit="METRE")
    generated.block("IfcDiscreteAccessory", "Clamp far from rod", (0, 0, 0), size=1)
    rod = generated.block("IfcMember", "Rod", (10, 0, 0), size=1)
    _mark_rod(generated, rod, (10, 0, -0.5), (10, 0, 0.5))
    source = SyntheticModel(unit="METRE")
    outside = source.block("IfcCableCarrierSegment", "Outside rod area", (0.25, 0.2, 0.1), size=1)
    crossing = source.block("IfcCableCarrierSegment", "Crossing rod", (10.25, 0.2, 0.1), size=1)
    path = tmp_path / "trays.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["source_count"] == 1
    assert report["broadphase_skipped"] == 1
    assert {issue["source_guid"] for issue in report["issues"]} == {crossing.GlobalId}
    assert outside.GlobalId not in {issue["source_guid"] for issue in report["issues"]}


def test_rod_crossing_hollow_pipe_wall_has_no_false_depth_claim(tmp_path):
    generated = SyntheticModel(unit="METRE")
    rod = generated.pipe("Rod", (0, 0.011, 0), (0, 0.011, 1), diameter=0.008, cls="IfcMember")
    _mark_rod(generated, rod, (0, 0.011, 0), (0, 0.011, 1))
    source = SyntheticModel(unit="METRE")
    pipe = run("root.create_entity", source.f, ifc_class="IfcPipeSegment", name="Hollow pipe")
    profile = source.f.create_entity("IfcCircleHollowProfileDef", ProfileType="AREA",
                                     Radius=0.021, WallThickness=0.002)
    source._extrude(pipe, profile, 1)
    source._place(pipe, (-0.5, 0, 0.5), direction=(1, 0, 0))
    source._finish(pipe, None)
    path = tmp_path / "pipe.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert len(report["issues"]) == 1
    assert report["issues"][0]["source_guid"] == pipe.GlobalId
    assert report["issues"][0]["classification"] == "HOLLOW_PROFILE_INTERSECTION"
    assert report["issues"][0]["penetration_m"] is None
    wall_point = report["issues"][0]["wall_contact_point_m"]
    assert wall_point["provenance"] == "DERIVED"
    assert wall_point["value"][2] == pytest.approx(0.52, abs=0.01)
    assert abs(report["issues"][0]["bcf_camera"]["direction"][0]) < 0.2
    assert report["issues"][0]["bcf_camera"]["scale"] <= 0.6


def test_tangency_and_close_surfaces_are_not_bcf_issues(tmp_path):
    generated = SyntheticModel(unit="METRE")
    _mark_rod(generated, generated.block("IfcMember", "Support", (0, 0, 0), size=1))
    source = SyntheticModel(unit="METRE")
    source.block("IfcPipeSegment", "Touching", (1, 0, 0), size=1)
    source.block("IfcPipeSegment", "One millimetre away", (1.001, 0, 0), size=1)
    path = tmp_path / "touch.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert report["contacts_without_proven_penetration"] == 0
    with zipfile.ZipFile(io.BytesIO(bcf_bytes(report))) as archive:
        assert not any(name.endswith("markup.bcf") for name in archive.namelist())


def test_ring_opening_does_not_clash_with_pipe_inside_it(tmp_path):
    generated = SyntheticModel(unit="METRE")
    ring = run("root.create_entity", generated.f, ifc_class="IfcDiscreteAccessory", name="Hollow clamp")
    profile = generated.f.create_entity("IfcCircleHollowProfileDef", ProfileType="AREA",
                                        Radius=0.11, WallThickness=0.01)
    generated._extrude(ring, profile, 0.02)
    generated._place(ring, (-0.01, 0, 0), direction=(1, 0, 0))
    generated._finish(ring, None)
    source = SyntheticModel(unit="METRE")
    source.pipe("Pipe inside opening", (-1, 0, 0), (1, 0, 0), diameter=0.18)
    path = tmp_path / "pipe.ifc"
    source.save(path)
    assert check_collisions(generated.f.to_string().encode(), [path])["issues"] == []

    source = SyntheticModel(unit="METRE")
    source.pipe("Pipe crossing clamp material", (-0.5, 0, 0.105), (0.5, 0, 0.105), diameter=0.04)
    source.save(path)
    report = check_collisions(generated.f.to_string().encode(), [path])
    assert report["issues"] == []
    assert report["check_status"] == "NO_RODS"


def test_tessellated_clamp_opening_and_tangent_pipe_do_not_create_bcf_issue(tmp_path):
    generated = SyntheticModel(unit="METRE")
    ring = run("root.create_entity", generated.f, ifc_class="IfcDiscreteAccessory", name="Faceted clamp")
    radius = 0.1
    vertices = []
    faces = []
    for index in range(32):
        angle = 2 * math.pi * index / 32
        for axial, radial in ((-0.01, radius), (0.01, radius),
                              (0.01, radius + 0.002), (-0.01, radius + 0.002)):
            vertices.append((axial, radial * math.cos(angle), radial * math.sin(angle)))
    for index in range(32):
        following = (index + 1) % 32
        for edge in range(4):
            a, b = 4 * index + edge + 1, 4 * following + edge + 1
            c, d = 4 * following + (edge + 1) % 4 + 1, 4 * index + (edge + 1) % 4 + 1
            faces.extend(((a, b, c), (a, c, d)))
    points = generated.f.create_entity("IfcCartesianPointList3D", CoordList=vertices)
    band = generated.f.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=True, CoordIndex=faces)
    ring.Representation = generated.f.create_entity("IfcProductDefinitionShape", Representations=[
        generated.f.create_entity("IfcShapeRepresentation", ContextOfItems=generated.body,
                                  RepresentationIdentifier="Body", RepresentationType="Tessellation", Items=[band])])
    pset = run("pset.add_pset", generated.f, product=ring, name="Pset_UC1SupportStudy")
    run("pset.edit_pset", generated.f, pset=pset, properties={
        "PartRole": "Round duct clamp candidate", "Radius_m": radius})
    source = SyntheticModel(unit="METRE")
    source.pipe("Pipe in clamp opening", (-1, 0, 0), (1, 0, 0), diameter=0.2)
    path = tmp_path / "pipe.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert report["check_status"] == "NO_RODS"
    with zipfile.ZipFile(io.BytesIO(bcf_bytes(report))) as archive:
        assert not any(name.endswith("markup.bcf") for name in archive.namelist())

    # Clamp band contacts are outside the rod-only BCF scope.
    source = SyntheticModel(unit="METRE")
    source.pipe("Pipe crossing clamp band", (-1, 0, 0), (1, 0, 0), diameter=0.21)
    source.save(path)
    report = check_collisions(generated.f.to_string().encode(), [path])
    assert report["issues"] == []
    assert report["check_status"] == "NO_RODS"


def test_expected_clamp_contact_with_its_source_duct_is_excluded(tmp_path):
    generated = SyntheticModel(unit="METRE")
    clamp = generated.block("IfcMember", "Schematic clamp", (0, 0, 0), size=1)
    source = SyntheticModel(unit="METRE")
    duct = source.block("IfcDuctSegment", "Supported duct", (0.25, 0.2, 0.1), size=1)
    path = tmp_path / "duct.ifc"
    source.save(path)
    pset = ifcopenshell.api.run("pset.add_pset", generated.f, product=clamp,
                                name="Pset_UC1SupportStudy")
    ifcopenshell.api.run("pset.edit_pset", generated.f, pset=pset, properties={
        "SourceDuctGUID": duct.GlobalId, "PartRole": "Round duct clamp candidate"})

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []


def test_direct_ifc_element_connection_does_not_hide_rod_midspan_penetration(tmp_path):
    generated = SyntheticModel(unit="METRE")
    support = generated.block("IfcMember", "Support", (0, 0, 0), size=1)
    _mark_rod(generated, support)
    source = SyntheticModel(unit="METRE")
    tray = source.block("IfcCableCarrierSegment", "Connected tray", (0.25, 0.2, 0.1), size=1)
    # A source reference in the study IFC allows an explicit IFC connection
    # without importing the source geometry into the generated study.
    reference = run("root.create_entity", generated.f, ifc_class="IfcCableCarrierSegment", name="Source reference")
    reference.GlobalId = tray.GlobalId
    generated.relate_elements(support, reference)
    path = tmp_path / "tray.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert {issue["source_guid"] for issue in report["issues"]} == {tray.GlobalId}
    assert report["excluded_intended_connections"] == []


def test_same_ifc_assembly_excludes_rod_overlap(tmp_path):
    generated = SyntheticModel(unit="METRE")
    support = generated.block("IfcMember", "Support", (0, 0, 0), size=1)
    _mark_rod(generated, support)
    source = SyntheticModel(unit="METRE")
    tray = source.block("IfcCableCarrierSegment", "Tray", (0.25, 0.2, 0.1), size=1)
    assembly = run("root.create_entity", source.f, ifc_class="IfcElementAssembly", name="Shared assembly")
    source_member = run("root.create_entity", source.f, ifc_class="IfcMember", name="Support reference")
    source_member.GlobalId = support.GlobalId
    run("aggregate.assign_object", source.f, products=[tray, source_member], relating_object=assembly)
    path = tmp_path / "tray.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert report["excluded_same_assembly"] == [{
        "generated_guid": support.GlobalId, "source_guid": tray.GlobalId,
        "source_model": "tray.ifc", "assembly_guids": [assembly.GlobalId],
        "evidence": "Both elements are explicitly aggregated under the same IfcElementAssembly",
    }]
    assert report["excluded_intended_connections"] == []


def test_distinct_ifc_assemblies_do_not_exclude_rod_overlap(tmp_path):
    generated = SyntheticModel(unit="METRE")
    rod = generated.block("IfcMember", "Rod", (0, 0, 0), size=1)
    _mark_rod(generated, rod)
    first_assembly = run("root.create_entity", generated.f, ifc_class="IfcElementAssembly", name="First")
    run("aggregate.assign_object", generated.f, products=[rod], relating_object=first_assembly)
    source = SyntheticModel(unit="METRE")
    tray = source.block("IfcCableCarrierSegment", "Tray", (0.25, 0.2, 0.1), size=1)
    second_assembly = run("root.create_entity", source.f, ifc_class="IfcElementAssembly", name="First")
    run("aggregate.assign_object", source.f, products=[tray], relating_object=second_assembly)
    path = tmp_path / "tray.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert {issue["source_guid"] for issue in report["issues"]} == {tray.GlobalId}
    assert report["excluded_same_assembly"] == []


def test_study_assembly_with_source_guid_reference_excludes_overlap(tmp_path):
    generated = SyntheticModel(unit="METRE")
    rod = generated.block("IfcMember", "Rod", (0, 0, 0), size=1)
    _mark_rod(generated, rod)
    source = SyntheticModel(unit="METRE")
    tray = source.block("IfcCableCarrierSegment", "Tray", (0.25, 0.2, 0.1), size=1)
    reference = run("root.create_entity", generated.f, ifc_class="IfcCableCarrierSegment", name="Source reference")
    reference.GlobalId = tray.GlobalId
    assembly = run("root.create_entity", generated.f, ifc_class="IfcElementAssembly", name="Shared")
    run("aggregate.assign_object", generated.f, products=[rod, reference], relating_object=assembly)
    path = tmp_path / "tray.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert report["excluded_same_assembly"][0]["assembly_guids"] == [assembly.GlobalId]


def test_direct_ifc_port_connection_does_not_hide_rod_midspan_penetration(tmp_path):
    generated = SyntheticModel(unit="METRE")
    support = generated.block("IfcMember", "Support", (0, 0, 0), size=1)
    _mark_rod(generated, support)
    source = SyntheticModel(unit="METRE")
    tray = source.block("IfcCableCarrierSegment", "Connected tray", (0.25, 0.2, 0.1), size=1)
    reference = run("root.create_entity", generated.f, ifc_class="IfcCableCarrierSegment", name="Source reference")
    reference.GlobalId = tray.GlobalId
    generated.connect(generated.port(support, (0, 0, 0)), generated.port(reference, (0, 0, 0)))
    path = tmp_path / "tray.ifc"
    source.save(path)

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert {issue["source_guid"] for issue in report["issues"]} == {tray.GlobalId}
    assert report["excluded_intended_connections"] == []


def test_selected_fixing_host_contact_and_preview_without_axis_are_not_issues(tmp_path):
    generated = SyntheticModel(unit="METRE")
    fixing = generated.block("IfcMechanicalFastener", "Selected fixing", (0, 0, 0), size=1)
    preview = generated.block("IfcMember", "Preview hanger rod", (0, 0, 0), size=1)
    source = SyntheticModel(unit="METRE")
    slab = source.block("IfcSlab", "Host slab", (0.25, 0.2, 0.1), size=1)
    path = tmp_path / "structure.ifc"
    source.save(path)
    for element, role in ((fixing, "Fixing"), (preview, "Preview hanger rod")):
        pset = run("pset.add_pset", generated.f, product=element, name="Pset_UC1SupportStudy")
        run("pset.edit_pset", generated.f, pset=pset, properties={
            "PartRole": role, "IntendedSubstrateGUID": slab.GlobalId,
            "FixingDetailSource": "selected detail"})

    report = check_collisions(generated.f.to_string().encode(), [path])

    assert report["issues"] == []
    assert {row["generated_guid"] for row in report["excluded_intended_connections"]} == {fixing.GlobalId}
    assert {row["generated_guid"] for row in report["excluded_rod_endpoints"]} == {preview.GlobalId}


def test_rod_end_cap_is_excluded_but_near_end_side_and_overrun_are_issues(tmp_path):
    source = SyntheticModel(unit="METRE")
    slab = source.host_box("IfcSlab", "Overhead slab", [-0.3, -0.3, 1], [0.3, 0.3, 1.2])
    tray = source.host_box("IfcCableCarrierSegment", "Crossing tray",
                           [-0.3, -0.3, 0.4], [0.3, 0.3, 0.5])
    near_end = source.host_box("IfcPipeSegment", "Near-end side crossing",
                               [-0.3, -0.3, 0.02], [0.3, 0.3, 0.04])
    path = tmp_path / "hosts.ifc"
    source.save(path)

    def rod_to(end_z):
        generated = SyntheticModel(unit="METRE")
        rod = generated.pipe("Preview hanger rod", (0, 0, 0), (0, 0, end_z),
                             diameter=0.008, cls="IfcMember")
        pset = run("pset.add_pset", generated.f, product=rod, name="Pset_UC1SupportStudy")
        run("pset.edit_pset", generated.f, pset=pset, properties={
            "PartRole": "Preview hanger rod", "HostCandidateGUID": slab.GlobalId,
            "Start_m": json.dumps([0, 0, 0]), "End_m": json.dumps([0, 0, end_z])})
        return generated, rod

    generated, rod = rod_to(1.0)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    slab_shape = ifcopenshell.geom.create_shape(settings, slab)
    assert _is_intended_rod_endpoint(rod, slab, slab_shape)
    report = check_collisions(generated.f.to_string().encode(), [path])
    assert {issue["source_guid"] for issue in report["issues"]} == {tray.GlobalId, near_end.GlobalId}

    overrun, rod = rod_to(1.01)
    assert not _is_intended_rod_endpoint(rod, slab, slab_shape)
    report = check_collisions(overrun.f.to_string().encode(), [path])
    assert {issue["source_guid"] for issue in report["issues"]} == {tray.GlobalId, near_end.GlobalId, slab.GlobalId}


def test_indexed_arc_extrusion_bounds_cover_full_circle():
    file = ifcopenshell.file(schema="IFC4")
    points = file.create_entity("IfcCartesianPointList2D", CoordList=[
        (-1., 0.), (0., 1.), (1., 0.), (0., -1.)])
    curve = file.create_entity("IfcIndexedPolyCurve", Points=points, Segments=[
        file.create_entity("IfcArcIndex", (1, 2, 3)),
        file.create_entity("IfcArcIndex", (3, 4, 1))], SelfIntersect=False)
    profile = file.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve)
    origin = file.create_entity("IfcAxis2Placement3D", Location=file.create_entity(
        "IfcCartesianPoint", (0., 0., 0.)))
    solid = file.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, Position=origin,
                               ExtrudedDirection=file.create_entity("IfcDirection", (0., 0., 1.)), Depth=2.)
    representation = file.create_entity("IfcShapeRepresentation", RepresentationIdentifier="Body",
                                        RepresentationType="SweptSolid", Items=[solid])
    mapping = file.create_entity("IfcRepresentationMap", MappingOrigin=origin,
                                 MappedRepresentation=representation)

    lower, upper = _representation_bounds(mapping)

    assert tuple(lower) == (-1., -1., 0.)
    assert tuple(upper) == (1., 1., 2.)
