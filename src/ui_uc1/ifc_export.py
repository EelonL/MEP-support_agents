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
from mep_support.design.workflow import first_hit_up
from mep_support.research.host_feasibility import _Hosts
from mep_support.research.hostgeom import load_hosts
from mep_support.supports.context import _structural_alignment
from .bim4lca import documented_structural_alignment


ROUND_BAND_WIDTH = Sourced(value=0.020, provenance=Provenance.ASSUMPTION,
                           origin="Schematic clamp band width; not manufacturer CAD", unit="m")
ROUND_BAND_THICKNESS = Sourced(value=0.002, provenance=Provenance.ASSUMPTION,
                               origin="Schematic clamp band thickness; not manufacturer CAD", unit="m")
NO_HOST_PREVIEW_ROD_LENGTH = Sourced(value=1.0, provenance=Provenance.ASSUMPTION,
                                     origin="User-specified 1 m schematic rod when no overhead slab or beam is found",
                                     unit="m")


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
            metadata: dict[str, object], ifc_class: str = "IfcMember"):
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
    product = ifcopenshell.api.run("root.create_entity", file, ifc_class=ifc_class, name=name)
    product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[representation])
    ifcopenshell.api.run("geometry.edit_object_placement", file, product=product,
                         matrix=_frame(start, end), is_si=True)
    ifcopenshell.api.run("spatial.assign_container", file, products=[product], relating_structure=storey)
    _tag(file, product, metadata)
    return product


def _selected_detail_parts(file, context, storey, detail: dict, host, metadata: dict,
                           clamp_connection: np.ndarray) -> list:
    """Export only geometry explicitly supplied by the selected support detail."""
    components = detail.get("components")
    if not isinstance(components, list) or not components:
        raise ValueError("Selected support detail needs hanger or bracket geometry")
    configuration = detail.get("configuration")
    required_role = "Wall bracket" if configuration == "WALL_BRACKET" else "Hanger"
    if configuration not in ("HANGER", "WALL_BRACKET") or not any(
            component.get("role") == required_role for component in components):
        raise ValueError("Selected support detail needs a matching hanger or wall bracket")
    hit = detail.get("fixing_point_m")
    point = np.asarray(hit, dtype=float) if hit is not None else np.asarray([])
    if point.shape != (3,) or not np.all(np.isfinite(point)):
        raise ValueError("Selected support detail needs a finite fixing point")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    try:
        xyz = np.asarray(ifcopenshell.geom.create_shape(settings, host).geometry.verts).reshape(-1, 3)
    except (RuntimeError, ValueError) as exc:
        raise ValueError("Intended structural element has no usable geometry") from exc
    if not len(xyz) or np.any(point < xyz.min(axis=0) - 0.002) or np.any(point > xyz.max(axis=0) + 0.002):
        raise ValueError("Detail fixing point does not meet the intended structural element")
    if configuration == "HANGER":
        hanger = next(component for component in components if component.get("role") == "Hanger")
        endpoints = (np.asarray(hanger.get("start_m"), dtype=float),
                     np.asarray(hanger.get("end_m"), dtype=float))
        if any(endpoint.shape != (3,) or not np.all(np.isfinite(endpoint)) for endpoint in endpoints) or not (
                (np.linalg.norm(endpoints[0] - clamp_connection) <= 0.002 and
                 np.linalg.norm(endpoints[1] - point) <= 0.002) or
                (np.linalg.norm(endpoints[1] - clamp_connection) <= 0.002 and
                 np.linalg.norm(endpoints[0] - point) <= 0.002)):
            raise ValueError("Selected hanger must connect the clamp to the structural fixing point")
    parts = []
    for component in components:
        role = component.get("role")
        if role not in ("Hanger", "Wall bracket", "Fixing"):
            raise ValueError("Unsupported selected detail component role")
        if role == "Fixing" and not detail.get("fixing_source"):
            raise ValueError("Specified fixing geometry needs its detail source")
        shape = component.get("shape")
        width = component.get("width_m")
        if shape not in ("round", "square") or not isinstance(width, (int, float)) or not math.isfinite(width) or width <= 0:
            raise ValueError("Selected detail component needs a positive width and supported shape")
        if role == "Fixing":
            fixing_start = np.asarray(component.get("start_m"), dtype=float)
            fixing_end = np.asarray(component.get("end_m"), dtype=float)
            if fixing_start.shape != (3,) or fixing_end.shape != (3,) or not (
                    np.all(np.isfinite(fixing_start)) and np.all(np.isfinite(fixing_end))):
                raise ValueError("Selected fixing geometry needs finite endpoints")
            fixing_axis = fixing_end - fixing_start
            axis_length_sq = float(fixing_axis @ fixing_axis)
            if axis_length_sq <= 0:
                raise ValueError("Selected fixing geometry has no length")
            fraction = float((point - fixing_start) @ fixing_axis / axis_length_sq)
            closest = fixing_start + np.clip(fraction, 0, 1) * fixing_axis
            if fraction < 0 or fraction > 1 or np.linalg.norm(point - closest) > width / 2 + 0.002:
                raise ValueError("Selected fixing geometry does not meet its fixing point")
        start = clamp_connection if configuration == "HANGER" and role == "Hanger" else component.get("start_m")
        end = point if configuration == "HANGER" and role == "Hanger" else component.get("end_m")
        parts.append(_member(file, context, storey, str(component.get("name") or role),
                             start, end, shape, width,
                             {**metadata, "PartRole": role, "GeometryProvenance": "RULE: selected support detail",
                              "DetailSource": detail["source"], "IntendedSubstrateGUID": host.GlobalId,
                              "RodLength_m": float(np.linalg.norm(point - clamp_connection))
                              if configuration == "HANGER" and role == "Hanger" else None,
                              "FixingDetailSource": detail.get("fixing_source") if role == "Fixing" else None},
                             ifc_class="IfcMechanicalFastener" if role == "Fixing" else "IfcMember"))
    return parts


def _source_duct_vertices(path: Path, guid: str, uid: str,
                          mesh: dict | None = None) -> tuple[np.ndarray, str]:
    """Read measured source geometry without adding the duct to the study IFC."""
    if mesh is None:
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
        mesh_origin = "IfcOpenShell world-coordinate tessellation of source IFC"
    else:
        if mesh.get("uid") != uid or mesh.get("provenance") != "DERIVED":
            raise ValueError("Cached duct mesh does not match the selected IFC element")
        vertices = np.asarray(mesh["positions_m"], dtype=float).reshape(-1, 3)
        faces = np.asarray(mesh["indices"], dtype=int).reshape(-1, 3)
        mesh_origin = mesh.get("origin")
    if not len(vertices) or not len(faces):
        raise ValueError("Selected duct geometry is unavailable: empty triangle mesh")
    if not np.all(np.isfinite(vertices)) or np.any(faces < 0) or np.any(faces >= len(vertices)):
        raise ValueError("Selected duct mesh has invalid coordinates or triangle indices")
    return vertices, mesh_origin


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


def _insulation_sections(source_ifc, source_guid: str, start_axis, end_axis) -> tuple[list[dict], bool]:
    """Measure coverings explicitly attached to this duct, in source world metres."""
    duct = source_ifc.by_guid(source_guid)
    direction = np.asarray(end_axis, dtype=float) - np.asarray(start_axis, dtype=float)
    direction /= np.linalg.norm(direction)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    sections = []
    unknown_covering = False
    for relation in getattr(duct, "HasCoverings", ()) or ():
        if not relation.is_a("IfcRelCoversBldgElements"):
            continue
        for covering in relation.RelatedCoverings:
            if not covering.is_a("IfcCovering") or covering.PredefinedType != "INSULATION":
                continue
            if covering.Representation is None:
                unknown_covering = True
                continue
            try:
                shape = ifcopenshell.geom.create_shape(settings, covering)
                vertices = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                outer = _round_radius(vertices, start_axis, end_axis, None)
            except (RuntimeError, ValueError, TypeError):
                outer = None
            if outer is None or not len(vertices):
                unknown_covering = True
                continue
            stations = (vertices - np.asarray(start_axis, dtype=float)) @ direction
            sections.append({"guid": covering.GlobalId, "radius": outer,
                             "start_m": float(stations.min()), "end_m": float(stations.max())})
    return sections, unknown_covering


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
                                       name=f"Planned support station {index + 1}")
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
                     source_path: Path, source_guid: str,
                     structural_path: Path | None = None,
                     preview_mode: bool = False,
                     preview_rod_length_m: float | None = None,
                     preview_rod_diameter_m: float | None = None,
                     source_mesh: dict | None = None,
                     source_ifc=None, structural_ifc=None,
                     structural_host_index: _Hosts | None = None,
                     source_host_index: _Hosts | None = None,
                     covering_cache: dict | None = None,
                     target_ifc=None, serialize: bool = True) -> bytes | None:
    """Return a metre-unit IFC4 containing only selected study candidates.

    The file is a separate study artifact, not a modified copy of the source IFC.
    A target IFC appends another segment to an existing study project. The area
    exporter skips serialization for appends because it writes the combined
    project once after all segments have been added.
    """
    if result.get("status") != "UNRESOLVED" or not isinstance(result.get("design"), dict):
        raise ValueError("Only a completed, unresolved support study can be exported")
    if preview_mode:
        if (isinstance(preview_rod_diameter_m, bool) or not isinstance(preview_rod_diameter_m, (int, float)) or
                not math.isfinite(preview_rod_diameter_m) or preview_rod_diameter_m <= 0):
            raise ValueError("Preview rod diameter must be an explicit positive finite value in metres")
        if preview_rod_length_m is not None and (
                isinstance(preview_rod_length_m, bool) or not isinstance(preview_rod_length_m, (int, float)) or
                not math.isfinite(preview_rod_length_m) or preview_rod_length_m <= 0):
            raise ValueError("Preview rod length must be an explicit positive finite value in metres")
        preview_diameter = Sourced(value=float(preview_rod_diameter_m), provenance=Provenance.ASSUMPTION,
                                   origin="Schematic preview parameter; UI may prefill an M8-sized 8 mm example, no product selected",
                                   unit="m")
    design = result["design"]
    supports = design["supports"]
    indices = sorted(set(selected_indices))
    if not indices or any(type(i) is not int or i < 0 or i >= len(supports) for i in indices):
        raise ValueError("Select at least one valid support row")
    if any(supports[i]["index"] != i for i in indices):
        raise ValueError("Support rows no longer match the study")
    round_study = design["assembly"] is None
    source_model = (source_ifc if source_ifc is not None else
                    ifcopenshell.open(str(source_path))) if round_study else source_ifc
    structural = (structural_ifc if structural_ifc is not None else
                  ifcopenshell.open(str(structural_path)) if structural_path is not None else None)
    alignment = _structural_alignment(source_model if source_model is not None else
                                      ifcopenshell.open(str(source_path)), structural) if structural else None
    if alignment is not None and alignment["status"] == "UNVERIFIED" and structural_path is not None:
        alignment = (documented_structural_alignment(source_model if source_model is not None else
                                                     ifcopenshell.open(str(source_path)),
                                                     structural, Path(structural_path)) or alignment)
    structural_ready = alignment is not None and alignment["status"] in ("ALIGNED", "LIKELY_ALIGNED")
    structural_hosts = None
    if round_study and preview_mode and preview_rod_length_m is None and structural_ready:
        structural_hosts = (structural_host_index if structural_host_index is not None else
                            _Hosts(load_hosts(structural, str(structural_path),
                                              classes=("IfcSlab", "IfcBeam")).meshes))
    source_hosts = None
    if round_study and preview_mode and preview_rod_length_m is None:
        source_hosts = (source_host_index if source_host_index is not None else
                        _Hosts(load_hosts(source_model, str(source_path),
                                          classes=("IfcSlab", "IfcBeam")).meshes))
    if target_ifc is None:
        file = ifcopenshell.api.run("project.create_file", version="IFC4")
        project = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcProject", name="UC1 support study")
        ifcopenshell.api.run("unit.assign_unit", file, length={"is_metric": True, "raw": "METRE"})
        model = ifcopenshell.api.run("context.add_context", file, context_type="Model")
        body = ifcopenshell.api.run("context.add_context", file, context_type="Model",
                                    context_identifier="Body", target_view="MODEL_VIEW", parent=model)
        site = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcSite", name="Study site")
        building = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuilding", name="Study building")
        for parent, child in ((project, site), (site, building)):
            ifcopenshell.api.run("aggregate.assign_object", file, products=[child], relating_object=parent)
    else:
        file = target_ifc
        body = next((context for context in file.by_type("IfcGeometricRepresentationSubContext")
                     if context.ContextIdentifier == "Body"), None)
        buildings = file.by_type("IfcBuilding")
        if len(file.by_type("IfcProject")) != 1 or len(buildings) != 1 or body is None:
            raise ValueError("Combined study IFC has no usable project, building, or Body context")
        building = buildings[0]
    storey_name = design["duct"].get("storey") or "Source storey unknown"
    storey = next((candidate for candidate in file.by_type("IfcBuildingStorey")
                   if candidate.Name == storey_name), None)
    if storey is None:
        storey = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuildingStorey",
                                      name=storey_name)
        ifcopenshell.api.run("aggregate.assign_object", file, products=[storey], relating_object=building)
    duct = design["duct"]
    source_vertices, mesh_origin = _source_duct_vertices(Path(source_path), source_guid,
                                                         result["element_uid"], mesh=source_mesh)
    round_section = (_round_radius(source_vertices, duct["centreline"]["start"], duct["centreline"]["end"],
                                   duct.get("diameter_mm")) if round_study else None)
    insulation_sections, unknown_insulation = [], False
    if round_study:
        cache_key = (str(source_path), source_guid)
        if covering_cache is not None and cache_key in covering_cache:
            insulation_sections, unknown_insulation = covering_cache[cache_key]
        else:
            insulation_sections, unknown_insulation = _insulation_sections(
                source_model, source_guid, duct["centreline"]["start"], duct["centreline"]["end"])
            if covering_cache is not None:
                covering_cache[cache_key] = (insulation_sections, unknown_insulation)
    if preview_mode and round_section is not None and preview_diameter.value >= 2 * round_section.value:
        raise ValueError("Preview rod diameter must be smaller than the measured duct outer diameter")
    common = {"SourceElementUID": result["element_uid"], "SourceDuctGUID": source_guid,
              "SourceMeshOrigin": mesh_origin, "StudyStatus": result["status"],
              "DesignStatus": design["design_status"], "SourceGeometryProvenance": "DERIVED from IFC",
              "LayoutProvenance": "DERIVED from IFC geometry and ASSUMPTION spacing/offset",
              "EngineeringApproval": "UNRESOLVED", "CoordinateSystem": "Source IFC world coordinates, metres"}
    for i in indices:
        support = supports[i]
        station = support["station_m"]
        metadata = {**common, "SupportIndex": i + 1, "Station_m": station,
                    "StationProvenance": "DERIVED", "CandidateStatus": support["status"]}
        if support.get("fitting_context"):
            metadata["FittingCandidatesJSON"] = json.dumps(support["fitting_context"], ensure_ascii=False)
            metadata["FittingReviewStatus"] = "REVIEW"
        centre = np.asarray(support["centre"], dtype=float)
        if not np.all(np.isfinite(centre)):
            raise ValueError("Support centre has non-finite coordinates")
        if round_study:
            if round_section is None:
                _station_annotation(file, body, storey, centre, i, metadata,
                                    support.get("host_candidate"),
                                    "Circular duct section could not be verified")
                continue
            radius = round_section.value
            start_axis = np.asarray(duct["centreline"]["start"], dtype=float)
            end_axis = np.asarray(duct["centreline"]["end"], dtype=float)
            axis = end_axis - start_axis
            axis_length = float(np.linalg.norm(axis))
            axis /= axis_length
            station_on_axis = float((centre - start_axis) @ axis)
            closest_axis_point = start_axis + station_on_axis * axis
            if (not -0.002 <= station_on_axis <= axis_length + 0.002 or
                    abs(station_on_axis - float(station)) > 0.002 or
                    float(np.linalg.norm(centre - closest_axis_point)) > 0.002):
                raise ValueError("Round clamp centre is not at its measured duct-axis station")
            covering_at_station = [row for row in insulation_sections
                                   if row["start_m"] - ROUND_BAND_WIDTH.value / 2 <= station_on_axis <=
                                   row["end_m"] + ROUND_BAND_WIDTH.value / 2]
            covering = max(covering_at_station, key=lambda row: row["radius"].value) if covering_at_station else None
            if covering is not None:
                if covering["radius"].value < radius - 0.002:
                    raise ValueError("Linked insulation outer radius is smaller than the source duct radius")
            clamp_metadata = {**metadata, "SourceDuctRadius_m": round_section.value,
                              "ClampRadius_m": radius, "ClampRadiusProvenance": "DERIVED",
                              "ClampCenter_m": json.dumps(centre.tolist()),
                              "ClampCenterProvenance": "DERIVED: measured duct axis and station",
                              "CoveringGUID": covering["guid"] if covering else None,
                              "CoveringOuterRadius_m": covering["radius"].value if covering else None,
                              "CoveringOuterRadiusProvenance": covering["radius"].provenance.value if covering else None,
                              "InsulationGeometryStatus": "UNVERIFIED" if unknown_insulation else
                                                          "MEASURED_AT_STATION" if covering else "NO_LINKED_COVERING_AT_STATION"}
            assembly = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcElementAssembly",
                                            name=f"Round duct support {i + 1}")
            assembly.PredefinedType = "USERDEFINED"
            assembly.ObjectType = "Schematic round duct clamp and optional rod"
            ifcopenshell.api.run("spatial.assign_container", file, products=[assembly], relating_structure=storey)
            host = support.get("host_candidate")
            detail = support.get("selected_support_detail")
            detail_ready = (isinstance(detail, dict) and bool(detail.get("source")) and
                            bool(detail.get("host_guid")) and bool(detail.get("fixing_point_m")) and
                            isinstance(detail.get("components"), list) and bool(detail["components"]) and
                            detail.get("configuration") in ("HANGER", "WALL_BRACKET") and
                            all(isinstance(part, dict) and all(part.get(key) is not None for key in
                                ("role", "shape", "width_m", "start_m", "end_m")) for part in detail["components"]) and
                            any(part["role"] == "Fixing" for part in detail["components"]) and
                            bool(detail.get("fixing_source")))
            parts = [_round_bracket(file, body, storey, centre, axis, radius,
                                    {**clamp_metadata, "Radius_m": radius,
                                     "RadiusProvenance": "DERIVED",
                                     "RadiusOrigin": round_section.origin})]
            clamp_connection = centre + np.array([0., 0., radius + ROUND_BAND_THICKNESS.value])
            completeness = "CLAMP_ONLY_NO_HOST"
            intended_host = None
            preview_host = None
            if detail_ready and structural_ready:
                try:
                    intended_host = structural.by_guid(detail["host_guid"])
                except (RuntimeError, TypeError):
                    intended_host = None
                if intended_host is not None and not any(intended_host.is_a(cls) for cls in ("IfcSlab", "IfcBeam", "IfcWall")):
                    intended_host = None
                if intended_host is not None and detail["configuration"] == "WALL_BRACKET" and not intended_host.is_a("IfcWall"):
                    intended_host = None
                if intended_host is not None and detail["configuration"] == "HANGER" and not any(
                        intended_host.is_a(cls) for cls in ("IfcSlab", "IfcBeam")):
                    intended_host = None
                if intended_host is not None:
                    try:
                        selected_parts = _selected_detail_parts(file, body, storey, detail, intended_host,
                                                                metadata, clamp_connection)
                    except ValueError as exc:
                        if str(exc) not in ("Intended structural element has no usable geometry",
                                            "Detail fixing point does not meet the intended structural element"):
                            raise
                        intended_host = None
                    else:
                        parts.extend(selected_parts)
                        completeness = "DETAIL_GEOMETRY_UNVERIFIED"
            if preview_mode and completeness == "CLAMP_ONLY_NO_HOST":
                start = clamp_connection
                proposed_host = None
                end = None
                preview_length = None
                preview_status = None
                if preview_rod_length_m is None:
                    hits = [hit for hosts in (structural_hosts, source_hosts) if hosts is not None
                            if (hit := first_hit_up(hosts, start, classes=("IfcSlab", "IfcBeam"))) is not None]
                    if hits:
                        nearest = min(hits, key=lambda hit: hit["up_m"])
                        mesh = nearest["mesh"]
                        proposed_host = {"guid": mesh.guid, "model": mesh.model_id,
                                         "class": mesh.host_class, "name": mesh.name,
                                         "hit_point": nearest["point"].tolist(),
                                         "classification": "GEOMETRIC_HOST_CANDIDATE",
                                         "anchor_design": "NOT_PERFORMED"}
                    if (proposed_host is None and isinstance(host, dict) and
                            host.get("class") in ("IfcSlab", "IfcBeam") and
                            host.get("classification") == "GEOMETRIC_HOST_CANDIDATE"):
                        hit = np.asarray(host.get("hit_point"), dtype=float)
                        if (hit.shape == (3,) and np.all(np.isfinite(hit)) and
                                np.linalg.norm(hit[:2] - start[:2]) <= 0.002 and hit[2] > start[2]):
                            proposed_host = host
                    if proposed_host is not None:
                        preview_host = proposed_host
                        end = np.asarray(proposed_host["hit_point"], dtype=float)
                        preview_length = Sourced(value=float(end[2] - start[2]), provenance=Provenance.DERIVED,
                                                 origin="IFC overhead host hit minus IFC duct section and assumed clamp band thickness", unit="m")
                    else:
                        preview_length = NO_HOST_PREVIEW_ROD_LENGTH
                        end = start + np.array([0., 0., preview_length.value])
                else:
                    preview_length = Sourced(value=float(preview_rod_length_m), provenance=Provenance.ASSUMPTION,
                                             origin="Explicit schematic preview parameter", unit="m")
                    end = start + np.array([0., 0., preview_length.value])
                if end is not None:
                    preview_status = ("UNVERIFIED; GEOMETRIC_HOST_CANDIDATE; NO_FIXING" if proposed_host else
                                      "UNVERIFIED; FREE_END; NO_STRUCTURAL_HOST")
                    parts.append(_member(file, body, storey, f"Unverified preview hanger rod {i + 1}",
                                         start, end, "round", preview_diameter.value,
                                     {**clamp_metadata, "PartRole": "Preview hanger rod",
                                          "PreviewStatus": preview_status,
                                          "GeometryProvenance": "DERIVED host endpoint; ASSUMPTION clamp band and rod diameter" if proposed_host else "DERIVED clamp start; ASSUMPTION rod length and diameter",
                                          "RodLength_m": preview_length.value,
                                          "RodLengthProvenance": preview_length.provenance.value,
                                          "RodLengthOrigin": preview_length.origin,
                                          "RodDiameter_m": preview_diameter.value,
                                          "RodDiameterProvenance": preview_diameter.provenance.value,
                                          "RodDiameterOrigin": preview_diameter.origin,
                                          "Start_m": json.dumps(start.tolist()),
                                          "End_m": json.dumps(end.tolist()),
                                          "EndpointProvenance": "DERIVED from IFC host hit and duct section; ASSUMPTION clamp band" if proposed_host else "DERIVED from IFC duct section and ASSUMPTION rod length",
                                          "HostRelation": "GEOMETRIC_HOST_CANDIDATE; NO_FIXING" if proposed_host else "NONE; FREE_END",
                                          "HostCandidateGUID": proposed_host["guid"] if proposed_host else None,
                                          "FixingDesign": "NOT_PROVIDED"}))
                    completeness = "SCHEMATIC_PREVIEW_HOST_CANDIDATE" if proposed_host else "SCHEMATIC_PREVIEW_NO_HOST"
            ifcopenshell.api.run("aggregate.assign_object", file, products=parts, relating_object=assembly)
            _tag(file, assembly, {**clamp_metadata, "Radius_m": radius,
                                  "RadiusProvenance": "DERIVED",
                                  "RadiusOrigin": round_section.origin,
                                  "AssemblyCompleteness": completeness, "ProductSelection": "NONE",
                                  "PreviewStatus": preview_status if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "RodOmissionReason": "No usable overhead slab or beam hit" if preview_mode and
                                                       completeness == "CLAMP_ONLY_NO_HOST" else None,
                                  "PreviewRodLength_m": preview_length.value if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "PreviewRodLengthProvenance": preview_length.provenance.value if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "PreviewRodLengthOrigin": preview_length.origin if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "PreviewRodDiameter_m": preview_diameter.value if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "PreviewRodDiameterProvenance": preview_diameter.provenance.value if completeness.startswith("SCHEMATIC_PREVIEW_") else None,
                                  "LoadAndCapacityCheck": "NOT_PERFORMED", "FixingDesign": "NOT_PERFORMED",
                                  "SourceDuctGUID": source_guid,
                                  "HostCandidate": json.dumps(preview_host or host, sort_keys=True),
                                  "HostRelation": "GEOMETRIC_HOST_CANDIDATE" if preview_host or host else "NONE",
                                  "IntendedSubstrateGUID": intended_host.GlobalId if intended_host else None,
                                  "IntendedSubstrateProvenance": "RULE: selected detail GUID verified in aligned structural IFC" if intended_host else None,
                                  "StructuralModel": str(structural_path) if structural_path else None,
                                  "StructuralAlignment": alignment["status"] if alignment else "NOT_PROVIDED",
                                  "StructuralAlignmentReason": alignment["reason"] if alignment else None,
                                  "StructuralAlignmentProvenance": alignment.get("provenance", "DERIVED") if alignment else None,
                                  "SupportDetailSource": detail.get("source") if detail_ready else None,
                                  "SupportDetailProvenance": "RULE: selected support detail" if detail_ready else None,
                                  "FixingDetailSource": detail.get("fixing_source") if detail_ready else None,
                                  "MissingInput": "; ".join(x for x, missing in (("selected support detail or its geometry", not detail_ready),
                                          ("aligned structural model", not structural_ready),
                                          ("intended slab, beam, or wall geometry", detail_ready and structural_ready and intended_host is None))
                                          if missing) or None})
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
                                        name=f"Duct support {i + 1}")
        assembly.PredefinedType = "USERDEFINED"
        assembly.ObjectType = "UC1 experimental suspended channel support"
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
    return file.to_string().encode("utf-8") if serialize else None
