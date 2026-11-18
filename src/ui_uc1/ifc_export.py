"""Export selected UC1 study candidates as explicitly unverified IFC geometry."""

from __future__ import annotations

import json
import math
from pathlib import Path

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import ifcopenshell.guid
import numpy as np

from mep_support.provenance import Provenance, Sourced


ROUND_BAND_WIDTH = Sourced(value=0.020, provenance=Provenance.ASSUMPTION,
                           origin="Schematic clamp band width; not manufacturer CAD", unit="m")
ROUND_BAND_THICKNESS = Sourced(value=0.002, provenance=Provenance.ASSUMPTION,
                               origin="Schematic clamp band thickness; not manufacturer CAD", unit="m")
ROUND_ROD_DIAMETER = Sourced(value=0.010, provenance=Provenance.ASSUMPTION,
                             origin="Schematic M10 rod envelope; rod product not selected", unit="m")


def _property(file, name: str, value: object):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        nominal = file.create_entity("IfcReal", float(value))
    else:
        nominal = file.create_entity("IfcText", str(value))
    return file.create_entity("IfcPropertySingleValue", Name=name, NominalValue=nominal)


def _tag(file, product, values: dict[str, object]) -> None:
    pset = file.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                              Name="Pset_UC1SupportStudy",
                              HasProperties=[_property(file, k, v) for k, v in values.items() if v is not None])
    file.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                       RelatedObjects=[product], RelatingPropertyDefinition=pset)


def _frame(start: np.ndarray, end: np.ndarray) -> np.ndarray:
    direction = end - start
    length = float(np.linalg.norm(direction))
    if not math.isfinite(length) or length <= 0:
        raise ValueError("Support geometry has a zero or invalid length")
    z = direction / length
    helper = np.array([0., 0., 1.]) if abs(z[2]) < 0.9 else np.array([1., 0., 0.])
    x = np.cross(helper, z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    matrix = np.eye(4)
    matrix[:3, :3] = np.column_stack((x, y, z))
    matrix[:3, 3] = start
    return matrix


def _member(file, context, storey, name: str, start, end, shape: str, width: float,
            metadata: dict[str, object]):
    start, end = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    if not np.all(np.isfinite(start)) or not np.all(np.isfinite(end)):
        raise ValueError("Support geometry contains non-finite coordinates")
    length = float(np.linalg.norm(end - start))
    if shape == "round":
        profile = file.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=width / 2)
    else:
        profile = file.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=width, YDim=width)
    solid = file.create_entity("IfcExtrudedAreaSolid", SweptArea=profile,
                               Position=file.create_entity("IfcAxis2Placement3D",
                                   Location=file.create_entity("IfcCartesianPoint", (0., 0., 0.))),
                               ExtrudedDirection=file.create_entity("IfcDirection", (0., 0., 1.)), Depth=length)
    representation = file.create_entity("IfcShapeRepresentation", ContextOfItems=context,
                                         RepresentationIdentifier="Body", RepresentationType="SweptSolid",
                                         Items=[solid])
    product = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcMember", name=name)
    product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[representation])
    ifcopenshell.api.run("geometry.edit_object_placement", file, product=product,
                         matrix=_frame(start, end), is_si=True)
    ifcopenshell.api.run("spatial.assign_container", file, products=[product], relating_structure=storey)
    _tag(file, product, metadata)
    return product


def _source_duct(file, context, storey, path: Path, guid: str, uid: str, name: str) -> np.ndarray:
    """Include the source duct's measured IFC triangles in world metres."""
    source_file = ifcopenshell.open(str(path))
    try:
        source = source_file.by_guid(guid)
    except RuntimeError as exc:
        raise ValueError("Selected duct geometry is unavailable in the source IFC") from exc
    if source is None or not source.is_a("IfcDuctSegment") or source.Representation is None:
        raise ValueError("Selected duct geometry is unavailable in the source IFC")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    try:
        shape = ifcopenshell.geom.create_shape(settings, source)
    except (RuntimeError, ValueError) as exc:
        raise ValueError("Selected duct geometry is unavailable: IFC tessellation failed") from exc
    vertices = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
    faces = np.asarray(shape.geometry.faces, dtype=int).reshape(-1, 3)
    if not len(vertices) or not len(faces):
        raise ValueError("Selected duct geometry is unavailable: empty triangle mesh")
    if not np.all(np.isfinite(vertices)) or np.any(faces < 0) or np.any(faces >= len(vertices)):
        raise ValueError("Selected duct mesh has invalid coordinates or triangle indices")
    points = file.create_entity("IfcCartesianPointList3D", CoordList=vertices.tolist())
    surface = file.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=False,
                                 CoordIndex=(faces + 1).tolist())
    representation = file.create_entity("IfcShapeRepresentation", ContextOfItems=context,
                                         RepresentationIdentifier="Body", RepresentationType="Tessellation",
                                         Items=[surface])
    product = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcDuctSegment",
                                   name=name or "Source duct segment")
    product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[representation])
    ifcopenshell.api.run("spatial.assign_container", file, products=[product], relating_structure=storey)
    _tag(file, product, {"SourceElementUID": uid, "SourceGUID": guid,
                         "GeometryProvenance": "DERIVED from IFC tessellation",
                         "CoordinateSystem": "Source IFC world coordinates, metres",
                         "Representation": "Source duct triangle mesh"})
    return vertices


def _round_radius(vertices: np.ndarray, start, end, stated_diameter_mm: float | None) -> Sourced[float] | None:
    """Verify a circular mesh section around the measured axis; never fill an IFC diameter field."""
    start, end = np.asarray(start, float), np.asarray(end, float)
    direction = end - start
    length = float(np.linalg.norm(direction))
    if not math.isfinite(length) or length <= 0 or not np.all(np.isfinite(vertices)):
        return None
    direction /= length
    vertical = np.array([0., 0., 1.])
    side = np.cross(direction, vertical)
    side_length = float(np.linalg.norm(side))
    if side_length <= 0.95:  # this study handles horizontal ducts only
        return None
    side /= side_length
    radial = vertices - start - np.outer((vertices - start) @ direction, direction)
    radii = np.linalg.norm(radial, axis=1)
    maximum = float(np.max(radii))
    if maximum <= 0 or not math.isfinite(maximum):
        return None
    # Hollow ducts have inner and outer circular vertex rings. Keep only the
    # outer ring, so a bracket never cuts into the IFC duct wall.
    outer_ring = radii >= maximum - max(0.0005, 0.005 * maximum)
    perimeter = radial[outer_ring]
    outer = radii[outer_ring]
    if len(outer) < 8 or float(np.ptp(outer)) > max(0.0005, 0.01 * maximum):
        return None
    angles = np.unique(np.round(np.mod(np.arctan2(perimeter @ vertical, perimeter @ side), 2 * math.pi), 3))
    if len(angles) < 8 or float(np.max(np.diff(np.r_[angles, angles[0] + 2 * math.pi]))) > math.pi / 4 + 0.01:
        return None
    radius = float(np.median(outer))
    if stated_diameter_mm is not None:
        diameter = float(stated_diameter_mm) / 1000
        if not math.isfinite(diameter) or diameter <= 0 or abs(2 * radius - diameter) > max(0.005, 0.05 * diameter):
            return None
        return Sourced(value=radius, provenance=Provenance.DERIVED,
                       origin="IFC diameter verified against circular IFC mesh", unit="m")
    return Sourced(value=radius, provenance=Provenance.DERIVED,
                   origin="Measured circular IFC mesh; IFC diameter remains missing", unit="m")


def _round_bracket(file, context, storey, centre: np.ndarray, axis: np.ndarray,
                   radius: float, metadata: dict[str, object]):
    """Schematic closed band, not manufacturer CAD or a selected product."""
    axis = axis / np.linalg.norm(axis)
    side = np.cross(axis, np.array([0., 0., 1.]))
    side /= np.linalg.norm(side)
    vertical = np.array([0., 0., 1.])
    strip_width, strip_thickness = ROUND_BAND_WIDTH.value, ROUND_BAND_THICKNESS.value
    vertices = []
    segments = 32
    for index in range(segments):
        angle = 2 * math.pi * index / segments
        radial = math.cos(angle) * side + math.sin(angle) * vertical
        for axial, r in ((-strip_width / 2, radius), (strip_width / 2, radius),
                         (strip_width / 2, radius + strip_thickness),
                         (-strip_width / 2, radius + strip_thickness)):
            vertices.append((centre + axis * axial + radial * r).tolist())
    faces = []
    for index in range(segments):
        following = (index + 1) % segments
        for edge in range(4):
            a, b = 4 * index + edge + 1, 4 * following + edge + 1
            c, d = 4 * following + (edge + 1) % 4 + 1, 4 * index + (edge + 1) % 4 + 1
            faces.extend(((a, b, c), (a, c, d)))
    points = file.create_entity("IfcCartesianPointList3D", CoordList=vertices)
    band = file.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=True, CoordIndex=faces)
    representation = file.create_entity("IfcShapeRepresentation", ContextOfItems=context,
                                         RepresentationIdentifier="Body", RepresentationType="Tessellation", Items=[band])
    product = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcDiscreteAccessory",
                                   name="Schematic round duct clamp")
    product.PredefinedType = "BRACKET"
    product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[representation])
    ifcopenshell.api.run("spatial.assign_container", file, products=[product], relating_structure=storey)
    _tag(file, product, {**metadata, "PartRole": "Round duct clamp candidate",
                         "GeometryProvenance": "DERIVED diameter; ASSUMPTION band width and thickness",
                         "BandWidth_m": strip_width, "BandThickness_m": strip_thickness,
                         "BandWidthProvenance": ROUND_BAND_WIDTH.provenance.value,
                         "BandThicknessProvenance": ROUND_BAND_THICKNESS.provenance.value,
                         "ProductSelection": "NONE; schematic envelope only"})
    return product


def _station_annotation(file, context, storey, centre: np.ndarray, index: int,
                        metadata: dict[str, object], host_candidate, reason: str) -> None:
    annotation = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcAnnotation",
                                       name=f"Candidate station {index + 1}")
    strokes = []
    for endpoints in (((-0.05, 0., 0.), (0.05, 0., 0.)),
                      ((0., -0.05, 0.), (0., 0.05, 0.))):
        strokes.append(file.create_entity("IfcPolyline", Points=[
            file.create_entity("IfcCartesianPoint", point) for point in endpoints]))
    marker = file.create_entity("IfcGeometricCurveSet", Elements=strokes)
    representation = file.create_entity("IfcShapeRepresentation", ContextOfItems=context,
                                         RepresentationIdentifier="Annotation",
                                         RepresentationType="GeometricSet", Items=[marker])
    annotation.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[representation])
    matrix = np.eye(4)
    matrix[:3, 3] = centre
    ifcopenshell.api.run("geometry.edit_object_placement", file, product=annotation,
                         matrix=matrix, is_si=True)
    ifcopenshell.api.run("spatial.assign_container", file, products=[annotation], relating_structure=storey)
    _tag(file, annotation, {**metadata, "Representation": "Point annotation; no hanger hardware",
                            "Reason": reason,
                            "HostCandidate": json.dumps(host_candidate, sort_keys=True)})


def export_study_ifc(result: dict, selected_indices: list[int], *,
                     source_path: Path, source_guid: str) -> bytes:
    """Return a metre-unit IFC4 containing only selected study candidates.

    The file is a separate study artifact, not a modified copy of the source IFC.
    """
    if result.get("status") != "UNRESOLVED" or not isinstance(result.get("design"), dict):
        raise ValueError("Only a completed, unresolved support study can be exported")
    design = result["design"]
    supports = design["supports"]
    indices = sorted(set(selected_indices))
    if not indices or any(type(i) is not int or i < 0 or i >= len(supports) for i in indices):
        raise ValueError("Select at least one valid support row")
    if any(supports[i]["index"] != i for i in indices):
        raise ValueError("Support rows no longer match the study")
    round_study = design["assembly"] is None
    file = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcProject", name="UC1 support study")
    ifcopenshell.api.run("unit.assign_unit", file, length={"is_metric": True, "raw": "METRE"})
    model = ifcopenshell.api.run("context.add_context", file, context_type="Model")
    body = ifcopenshell.api.run("context.add_context", file, context_type="Model",
                                context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    site = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcSite", name="Study site")
    building = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuilding", name="Study building")
    storey = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuildingStorey",
                                  name=design["duct"].get("storey") or "Source storey unknown")
    for parent, child in ((project, site), (site, building), (building, storey)):
        ifcopenshell.api.run("aggregate.assign_object", file, products=[child], relating_object=parent)
    duct = design["duct"]
    source_vertices = _source_duct(file, body, storey, Path(source_path), source_guid, result["element_uid"],
                                   duct.get("name") or "")
    round_section = (_round_radius(source_vertices, duct["centreline"]["start"], duct["centreline"]["end"],
                                   duct.get("diameter_mm")) if round_study else None)
    common = {"SourceElementUID": result["element_uid"], "StudyStatus": result["status"],
              "DesignStatus": design["design_status"], "SourceGeometryProvenance": "DERIVED from IFC",
              "LayoutProvenance": "DERIVED from IFC geometry and ASSUMPTION spacing/offset",
              "EngineeringApproval": "UNRESOLVED", "CoordinateSystem": "Source IFC world coordinates, metres"}
    for i in indices:
        support = supports[i]
        station = support["station_m"]
        metadata = {**common, "SupportIndex": i + 1, "Station_m": station,
                    "StationProvenance": "DERIVED", "CandidateStatus": support["status"]}
        centre = np.asarray(support["centre"], dtype=float)
        if not np.all(np.isfinite(centre)):
            raise ValueError("Support centre has non-finite coordinates")
        if round_study:
            if round_section is None:
                _station_annotation(file, body, storey, centre, i, metadata,
                                    support.get("host_candidate"), "Circular duct section could not be verified")
                continue
            radius = round_section.value
            start_axis = np.asarray(duct["centreline"]["start"], dtype=float)
            end_axis = np.asarray(duct["centreline"]["end"], dtype=float)
            axis = end_axis - start_axis
            axis /= np.linalg.norm(axis)
            assembly = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcElementAssembly",
                                            name=f"Unverified round duct support candidate {i + 1}")
            assembly.PredefinedType = "USERDEFINED"
            assembly.ObjectType = "Schematic round duct clamp and optional rod candidate"
            ifcopenshell.api.run("spatial.assign_container", file, products=[assembly], relating_structure=storey)
            host = support.get("host_candidate")
            parts = [_round_bracket(file, body, storey, centre, axis, radius,
                                    {**metadata, "Radius_m": radius,
                                     "RadiusProvenance": round_section.provenance.value,
                                     "RadiusOrigin": round_section.origin})]
            completeness = "CLAMP_ONLY_NO_HOST"
            if host is not None:
                hit = np.asarray(host["hit_point"], dtype=float)
                top = centre + np.array([0., 0., radius + ROUND_BAND_THICKNESS.value])
                if (hit.shape == (3,) and np.all(np.isfinite(hit)) and
                        np.linalg.norm(hit[:2] - top[:2]) <= 0.002 and hit[2] > top[2]):
                    parts.append(_member(file, body, storey, f"Schematic round duct rod {i + 1}", top,
                                         hit, "round", ROUND_ROD_DIAMETER.value,
                                         {**metadata, "PartRole": "Rod candidate", "HostGUID": host["guid"],
                                          "HostRelation": "GEOMETRIC_HOST_CANDIDATE",
                                          "RodDiameter_m": ROUND_ROD_DIAMETER.value,
                                          "RodDiameterProvenance": ROUND_ROD_DIAMETER.provenance.value,
                                          "AnchorDesign": "NOT_PERFORMED"}))
                    completeness = "CLAMP_AND_ROD_NO_FIXING"
                else:
                    completeness = "CLAMP_ONLY_INVALID_HOST_GEOMETRY"
            ifcopenshell.api.run("aggregate.assign_object", file, products=parts, relating_object=assembly)
            _tag(file, assembly, {**metadata, "Radius_m": radius,
                                  "RadiusProvenance": round_section.provenance.value,
                                  "RadiusOrigin": round_section.origin,
                                  "AssemblyCompleteness": completeness, "ProductSelection": "NONE",
                                  "LoadAndCapacityCheck": "NOT_PERFORMED", "FixingDesign": "NOT_PERFORMED",
                                  "SourceDuctGUID": source_guid,
                                  "HostCandidate": json.dumps(host, sort_keys=True),
                                  "HostRelation": "GEOMETRIC_HOST_CANDIDATE" if host else "NONE"})
            continue
        rods = support["rods"]
        if len(rods) != 2 or {r["side"] for r in rods} != {-1, 1}:
            raise ValueError("Rectangular support does not have two calculated rod positions")
        parameters = design["parameters"]
        start_axis = np.asarray(duct["centreline"]["start"], dtype=float)
        end_axis = np.asarray(duct["centreline"]["end"], dtype=float)
        axis = end_axis - start_axis
        axis[2] = 0
        axis_length = np.linalg.norm(axis)
        if not math.isfinite(axis_length) or axis_length <= 0:
            raise ValueError("Rectangular duct has no horizontal axis")
        normal = np.cross(axis / axis_length, np.array([0., 0., 1.]))
        by_side = {r["side"]: r for r in rods}
        minus, plus = by_side[-1], by_side[1]
        rod_xy = [np.asarray(r["rod_xy"], dtype=float) for r in (minus, plus)]
        if any(not np.all(np.isfinite(p)) for p in rod_xy):
            raise ValueError("Rod coordinates are invalid")
        # Check calculated positions against the measured duct axis before exporting.
        if np.linalg.norm((rod_xy[1] - rod_xy[0]) - normal[:2] * np.linalg.norm(rod_xy[1] - rod_xy[0])) > 0.002:
            raise ValueError("Calculated rod orientation disagrees with the duct axis")
        bottom = float(minus["channel_bottom_z"])
        if abs(bottom - float(plus["channel_bottom_z"])) > 0.001:
            raise ValueError("Calculated channel elevations disagree")
        overhang = float(parameters["channel_overhang_m"])
        channel_start = np.array([*rod_xy[0], bottom]) - normal * overhang
        channel_end = np.array([*rod_xy[1], bottom]) + normal * overhang
        assembly = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcElementAssembly",
                                        name=f"Unverified duct support {i + 1}")
        assembly.PredefinedType = "USERDEFINED"
        assembly.ObjectType = "UC1 experimental suspended channel candidate"
        ifcopenshell.api.run("spatial.assign_container", file, products=[assembly], relating_structure=storey)
        _tag(file, assembly, {**metadata, "ChannelOverhang_m": overhang,
                              "ChannelOverhangProvenance": "ASSUMPTION",
                              "RodCountProvenance": "ASSUMPTION", "HardwareGeometry": "Schematic envelope"})
        parts = [_member(file, body, storey, f"Schematic FUS channel {i + 1}", channel_start,
                         channel_end, "square", 0.041,
                         {**metadata, "PartRole": "Channel", "Article": "77347",
                          "Start_m": json.dumps(channel_start.tolist()), "End_m": json.dumps(channel_end.tolist()),
                          "EndpointProvenance": "DERIVED from IFC axis and ASSUMPTION offsets",
                          "CrossSection": "Schematic 41 mm square envelope, not product CAD",
                          "CrossSectionProvenance": "CATALOG designation"})]
        for rod in rods:
            host = rod.get("host")
            if host is None:
                continue
            hit = host["hit_point"]
            if len(hit) != 3 or math.dist(rod["rod_xy"], hit[:2]) > 0.002:
                raise ValueError("Host hit is not vertically aligned with its rod")
            if hit[2] <= bottom:
                raise ValueError("Host hit must be above the channel")
            parts.append(_member(file, body, storey, f"Schematic rod {i + 1} side {rod['side']}",
                                 [*rod["rod_xy"], bottom], hit, "round", 0.01,
                                 {**metadata, "PartRole": "Rod", "HostGUID": host["guid"],
                                  "Start_m": json.dumps([*rod["rod_xy"], bottom]), "End_m": json.dumps(hit),
                                  "EndpointProvenance": "DERIVED geometric host candidate",
                                  "HostRelation": "GEOMETRIC_HOST_CANDIDATE",
                                  "RodDiameter": "M10 nominal; schematic cylinder",
                                  "RodDiameterProvenance": "CATALOG designation",
                                  "AnchorDesign": "NOT_PERFORMED"}))
        ifcopenshell.api.run("aggregate.assign_object", file, products=parts, relating_object=assembly)
    return file.to_string().encode("utf-8")
