"""One download containing every exportable segment in an area study."""

from __future__ import annotations

import io
import json
import math
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.element
import numpy as np

from mep_support.research.host_feasibility import _Hosts, ray_up_hits
from mep_support.research.hostgeom import load_hosts
from mep_support.supports.checker import check_duct_supports

from .data import element_for_study
from .ifc_export import _member, _tag, export_study_ifc
from .visual_mesh import tessellate


PIPE_BEND_PREVIEW_RULE = {
    "rule_id": "UC1_PIPE_BEND_90_PREVIEW",
    "provenance": "ASSUMPTION",
    "end_offset_m": 0.30,
    "end_offset_radius_factor": 1.5,
    "bend_start_offset_m": 0.015,
    "angle_min_deg": 75.0,
    "angle_max_deg": 90.0,
    "max_geometric_side_gap_m": 1.0,
    "band_width_m": 0.02,
    "band_thickness_m": 0.003,
    "free_end_rod_length_m": 1.0,
    "free_end_rod_diameter_m": 0.008,
    "min_same_segment_spacing_m": 0.30,
}
DUCT_BEND_PREVIEW_RULE = {**PIPE_BEND_PREVIEW_RULE, "rule_id": "UC1_DUCT_BEND_90_PREVIEW"}
PIPE_TERMINAL_END_PREVIEW_RULE = {
    **PIPE_BEND_PREVIEW_RULE,
    "rule_id": "UC1_PIPE_TERMINAL_END_PREVIEW",
    "end_offset_m": 0.15,
    "end_offset_radius_factor": 1.0,
    "bend_start_offset_m": None,
    "max_geometric_end_gap_m": 0.30,
}


def _intersects_area(low: np.ndarray, high: np.ndarray,
                     boxes: list[tuple[np.ndarray, np.ndarray]], margin_m: float = 0.30) -> bool:
    """Select whole source elements intersecting a measured focused duct box."""
    return any(np.all(high >= box_low - margin_m) and
               np.all(low <= box_high + margin_m) for box_low, box_high in boxes)


def _straight_pipe_axis(mesh: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, float] | None:
    """Measure a straight source pipe's principal axis and radius from its IFC mesh."""
    vertices = np.asarray(mesh.get("positions_m", []), dtype=float)
    if not len(vertices) or len(vertices) % 3 or not np.all(np.isfinite(vertices)):
        return None
    points = vertices.reshape(-1, 3)
    centred = points - points.mean(axis=0)
    _values, vectors = np.linalg.eigh(centred.T @ centred / len(points))
    axis = vectors[:, -1]
    side_a, side_b = vectors[:, -2], vectors[:, -3]
    stations, u, v = points @ axis, points @ side_a, points @ side_b
    u_mid, v_mid = (u.min() + u.max()) / 2, (v.min() + v.max()) / 2
    base = side_a * u_mid + side_b * v_mid
    start, end = base + axis * stations.min(), base + axis * stations.max()
    radial = points - (np.outer(stations, axis) + base)
    radius = float(np.quantile(np.linalg.norm(radial, axis=1), 0.75))
    length = float(np.linalg.norm(end - start))
    cross_extent = max(float(np.ptp(u)), float(np.ptp(v)))
    if (not math.isfinite(radius) or radius <= 0 or
            length < 1.5 * cross_extent or length < 0.20):
        return None
    return start, end, axis, radius


def _upward_rod_start(centre: np.ndarray, axis: np.ndarray,
                      radius: float, rule: dict) -> np.ndarray:
    up = np.array([0., 0., 1.])
    contact_radial = up - axis * float(np.dot(up, axis))
    if np.linalg.norm(contact_radial) < 0.1:
        across = np.array([1., 0., 0.])
        contact_radial = across - axis * float(np.dot(across, axis))
    contact_radial /= np.linalg.norm(contact_radial)
    return centre + contact_radial * (radius + rule["band_thickness_m"] +
                                      rule["free_end_rod_diameter_m"] / 2)


def _upward_rod_clear(start: np.ndarray, obstacles: list[dict], rule: dict) -> bool:
    """Check the preview rod centreline against nearby measured source meshes."""
    end_z = start[2] + rule["free_end_rod_length_m"]
    for mesh in obstacles:
        vertices = np.asarray(mesh.get("positions_m", []), dtype=float)
        indices = np.asarray(mesh.get("indices", []), dtype=int)
        if not len(vertices) or not len(indices) or len(vertices) % 3 or len(indices) % 3:
            continue
        points = vertices.reshape(-1, 3)
        if (start[0] < points[:, 0].min() or start[0] > points[:, 0].max() or
                start[1] < points[:, 1].min() or start[1] > points[:, 1].max() or
                end_z < points[:, 2].min() or start[2] > points[:, 2].max()):
            continue
        triangles = points[indices.reshape(-1, 3)]
        hits = ray_up_hits(start, triangles[:, 0], triangles[:, 1], triangles[:, 2])
        if np.any(hits <= rule["free_end_rod_length_m"]):
            return False
    return True


def _upward_support_station(near: np.ndarray, far: np.ndarray, axis: np.ndarray,
                            radius: float, rule: dict, obstacles: list[dict]
                            ) -> tuple[np.ndarray, float] | None:
    length = float(np.linalg.norm(far - near))
    if length <= 0:
        return None
    if rule["bend_start_offset_m"] is not None:
        primary = min(rule["bend_start_offset_m"], length / 2)
        offsets = (primary, min(0.15, length / 2), min(rule["end_offset_m"], length / 2))
    else:
        primary = min(rule["end_offset_m"], rule["end_offset_radius_factor"] * radius,
                      length / 2)
        offsets = (primary, min(rule["end_offset_m"], length / 2))
    for offset in dict.fromkeys(offsets):
        centre = near + (far - near) * (offset / length)
        if _upward_rod_clear(_upward_rod_start(centre, axis, radius, rule), obstacles, rule):
            return centre, offset
    return None


def _near_support_on_same_run(stations: list[tuple[np.ndarray, np.ndarray, float, object]],
                              centre: np.ndarray, axis: np.ndarray, radius: float,
                              separation_m: float):
    for existing_centre, existing_axis, existing_radius, assembly in stations:
        delta = centre - existing_centre
        if (np.linalg.norm(delta) < separation_m and
                abs(float(np.dot(axis, existing_axis))) >= 0.985 and
                np.linalg.norm(delta - existing_axis * float(np.dot(delta, existing_axis))) <
                max(0.02, 0.2 * min(radius, existing_radius))):
            return assembly
    return None


def _remove_schematic_assembly(file, assembly) -> None:
    for relation in list(assembly.IsDecomposedBy or ()):
        for part in list(relation.RelatedObjects):
            ifcopenshell.api.run("root.remove_product", file, product=part)
    ifcopenshell.api.run("root.remove_product", file, product=assembly)


def _preview_pipe_band(file, body, storey, centre: np.ndarray, axis: np.ndarray,
                       radius: float, metadata: dict, *,
                       rule: dict = PIPE_BEND_PREVIEW_RULE,
                       name: str = "Schematic pipe bend clamp candidate - REVIEW",
                       style=None):
    """Show a clamp and free-ended rod for an unverified support candidate."""
    helper = np.array([0., 0., 1.]) if abs(axis[2]) < 0.9 else np.array([1., 0., 0.])
    u = np.cross(axis, helper)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    vertices = []
    for index in range(32):
        angle = 2 * math.pi * index / 32
        radial = math.cos(angle) * u + math.sin(angle) * v
        half_width = rule["band_width_m"] / 2
        thickness = rule["band_thickness_m"]
        for axial, offset in ((-half_width, 0.), (half_width, 0.),
                              (half_width, thickness), (-half_width, thickness)):
            vertices.append((centre + axis * axial + radial * (radius + offset)).tolist())
    faces = []
    for index in range(32):
        next_index = (index + 1) % 32
        for edge in range(4):
            a, b = 4 * index + edge + 1, 4 * next_index + edge + 1
            c, d = 4 * next_index + (edge + 1) % 4 + 1, 4 * index + (edge + 1) % 4 + 1
            faces.extend(((a, b, c), (a, c, d)))
    points = file.create_entity("IfcCartesianPointList3D", CoordList=vertices)
    band = file.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=True, CoordIndex=faces)
    if style is not None:
        file.create_entity("IfcStyledItem", Item=band, Styles=[style])
    shape = file.create_entity("IfcShapeRepresentation", ContextOfItems=body,
                               RepresentationIdentifier="Body", RepresentationType="Tessellation", Items=[band])
    product = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcDiscreteAccessory",
                                   name=name)
    product.PredefinedType = "BRACKET"
    product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[shape])
    ifcopenshell.api.run("spatial.assign_container", file, products=[product], relating_structure=storey)
    _tag(file, product, {**metadata, "AssemblyCompleteness": "PREVIEW_ROD_NO_HOST",
                         "FixingDesign": "NOT_PROVIDED", "ProductSelection": "NONE",
                         "R03Status": "REVIEW", "GeometryProvenance": "DERIVED pipe axis and radius; ASSUMPTION band width and thickness",
                         "RuleID": rule["rule_id"],
                         "RuleProvenance": rule["provenance"],
                         "BandWidth_m": rule["band_width_m"],
                         "BandWidthProvenance": "ASSUMPTION",
                         "BandThickness_m": rule["band_thickness_m"],
                         "BandThicknessProvenance": "ASSUMPTION"})
    rod_start = _upward_rod_start(centre, axis, radius, rule)
    rod_end = rod_start + np.array([0., 0., rule["free_end_rod_length_m"]])
    rod = _member(file, body, storey, "Schematic free-ended bend hanger - REVIEW",
            rod_start, rod_end, "round", rule["free_end_rod_diameter_m"],
            {**metadata, "AssemblyCompleteness": "PREVIEW_ROD_NO_HOST",
             "R03Status": "REVIEW", "HostConnection": "NONE",
             "PreviewRodLength_m": rule["free_end_rod_length_m"],
             "PreviewRodLengthProvenance": "ASSUMPTION",
             "PreviewRodDiameter_m": rule["free_end_rod_diameter_m"],
             "PreviewRodDiameterProvenance": "ASSUMPTION",
             "PreviewRodDirection": "WORLD_PLUS_Z",
             "PreviewRodDirectionProvenance": "RULE: upward preview direction in world coordinates"})
    assembly = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcElementAssembly",
                                    name="Schematic support at measured connection - REVIEW")
    ifcopenshell.api.run("spatial.assign_container", file, products=[assembly],
                         relating_structure=storey)
    ifcopenshell.api.run("aggregate.assign_object", file, products=[product, rod],
                         relating_object=assembly)
    _tag(file, assembly, {**metadata, "AssemblyCompleteness": "PREVIEW_ROD_NO_HOST",
                          "R03Status": "REVIEW", "HostConnection": "NONE",
                          "SupportLocationRule": rule["rule_id"],
                          "SupportLocationRuleProvenance": "ASSUMPTION"})
    return assembly


def _duct_bend_previews(file, body, storey, rows: list[tuple[Path, str, str, str, dict]],
                        source_models: dict[Path, object], style) -> list[dict]:
    """Place review clamps on both measured sides of round duct elbows."""
    measured = {}
    for path, guid, cls, _name, mesh in rows:
        if cls not in ("IfcDuctSegment", "IfcDuctFitting"):
            continue
        entity = source_models[path].by_guid(guid)
        if entity is None:
            continue
        points = np.asarray(mesh.get("positions_m", []), dtype=float).reshape(-1, 3)
        if len(points):
            measured[guid] = (path, entity, mesh, points.min(axis=0), points.max(axis=0))
    straight = {guid: axis for guid, (_path, entity, mesh, _low, _high) in measured.items()
                if entity.is_a() == "IfcDuctSegment" and len(mesh.get("positions_m", [])) >= 48
                if (axis := _straight_pipe_axis(mesh)) is not None
                if np.linalg.norm(axis[1] - axis[0]) >= max(0.20, 3 * axis[3])}
    systems = {guid: {relation.RelatingGroup.GlobalId for relation in entity.HasAssignments or ()
                      if relation.is_a("IfcRelAssignsToGroup") and relation.RelatingGroup.is_a("IfcSystem")}
               for guid, (_path, entity, _mesh, _low, _high) in measured.items()}
    old_preview_stations = []
    for assembly in file.by_type("IfcElementAssembly"):
        props = ifcopenshell.util.element.get_psets(assembly).get("Pset_UC1SupportStudy", {})
        source_guid = props.get("SourceDuctGUID")
        completeness = props.get("AssemblyCompleteness", "")
        if (source_guid not in straight or
                not (completeness.startswith("SCHEMATIC_PREVIEW_") or
                     completeness == "CLAMP_ONLY_NO_HOST")):
            continue
        try:
            centre = np.asarray(json.loads(props["ClampCenter_m"]), dtype=float)
        except (KeyError, ValueError, TypeError):
            continue
        if centre.shape == (3,):
            _start, _end, axis, radius = straight[source_guid]
            old_preview_stations.append((centre, axis, radius, assembly))
    new_stations = []
    reviews = []
    for guid, (path, entity, bend_mesh, low, high) in measured.items():
        if entity.is_a() != "IfcDuctFitting" or entity.PredefinedType != "BEND":
            continue
        adjacent = []
        for segment_guid, (start, end, axis, radius) in straight.items():
            if systems[guid] and systems[segment_guid] and not systems[guid] & systems[segment_guid]:
                continue
            start_gap = float(np.linalg.norm(np.maximum(np.maximum(low - start, start - high), 0.)))
            end_gap = float(np.linalg.norm(np.maximum(np.maximum(low - end, end - high), 0.)))
            if min(start_gap, end_gap) <= DUCT_BEND_PREVIEW_RULE["max_geometric_side_gap_m"]:
                adjacent.append((min(start_gap, end_gap), segment_guid, start, end, axis,
                                 radius, int(end_gap < start_gap)))
        pairs = []
        review_pairs = []
        other_pairs = []
        for index, first in enumerate(adjacent):
            for second in adjacent[index + 1:]:
                angle = math.degrees(math.acos(float(np.clip(abs(np.dot(first[4], second[4])), 0., 1.))))
                other_pairs.append((first[0] + second[0], angle))
                if DUCT_BEND_PREVIEW_RULE["angle_min_deg"] <= angle <= DUCT_BEND_PREVIEW_RULE["angle_max_deg"]:
                    pairs.append((first[0] + second[0], first, second, angle))
                elif angle > 60:
                    review_pairs.append((first[0] + second[0], first, second, angle))
        if not pairs:
            if not review_pairs:
                nearest_angle = min(other_pairs, key=lambda row: row[0])[1] if other_pairs else None
                not_right_angle = nearest_angle is not None and nearest_angle <= 60
                reviews.append({"fitting_guid": guid, "source_file": path.name,
                                "status": "NOT_APPLICABLE" if not_right_angle else "NOT_FIT",
                                "bend_angle_deg": round(nearest_angle, 1) if not_right_angle else None,
                                "preview_clamps": 0, "measured_mm": None,
                                "reason": ("Measured straight sides are not perpendicular" if not_right_angle else
                                           "Two usable straight sides were not found; no off-pipe support was drawn")})
                continue
            pairs = review_pairs
        _score, first, second, angle = min(pairs, key=lambda row: row[0])
        created = 0
        unfit_sides = []
        support_guids = []
        replaced_guids = []
        for support_index, side in enumerate((first, second), 1):
            _gap, segment_guid, start, end, axis, radius, near_end = side
            near, far = (start, end) if near_end == 0 else (end, start)
            station = _upward_support_station(
                near, far, axis, radius, DUCT_BEND_PREVIEW_RULE,
                [bend_mesh, measured[segment_guid][2]])
            if station is None:
                unfit_sides.append(support_index)
                continue
            centre, offset = station
            for existing in list(old_preview_stations):
                if _near_support_on_same_run([existing], centre, axis, radius, 0.30) is None:
                    continue
                replaced_guids.append(existing[3].GlobalId)
                old_id = existing[3].id()
                old_preview_stations = [row for row in old_preview_stations
                                        if row[3].id() != old_id]
                _remove_schematic_assembly(file, existing[3])
            shared = _near_support_on_same_run(new_stations, centre, axis, radius, 0.30)
            assembly = shared if shared else _preview_pipe_band(file, body, storey, centre, axis, radius,
                               {"SourceIFC": path.name, "SourceBendGUID": guid,
                                "SourceDuctGUID": segment_guid,
                                "CandidateStatus": "REVIEW", "ConnectionSource": "GEOMETRIC_INFERENCE",
                                "BendSupportIndex": support_index, "BendSupportCountRequired": 2,
                                "BendAngle_deg": round(angle, 1),
                                "BendAngleProvenance": "DERIVED from source duct mesh axes",
                                "Offset_m": offset, "OffsetProvenance": "ASSUMPTION",
                                "Radius_m": radius, "RadiusProvenance": "DERIVED from source duct mesh",
                                "IntendedHostDetail": "REQUIRED",
                                "StructuralModelOrDrawing": "REQUIRED"},
                               rule=DUCT_BEND_PREVIEW_RULE,
                               name="Schematic duct bend clamp candidate - REVIEW", style=style)
            if shared is None:
                new_stations.append((centre, axis, radius, assembly))
                created += 1
            support_guids.append(assembly.GlobalId)
        reviews.append({"fitting_guid": guid, "source_file": path.name,
                        "status": "REVIEW" if len(support_guids) == 2 else "NOT_FIT",
                        "bend_angle_deg": round(angle, 1), "preview_clamps": created,
                        "support_guids": support_guids,
                        "replaced_preview_support_guids": replaced_guids,
                        "upward_rod_unfit_sides": unfit_sides,
                        "measured_mm": None,
                        "reason": "Upward rod path checked against the bend and supported straight ducts; hanger, fixing, and structural host require review"})
    return reviews


def _with_source_pipes(supports_ifc, paths: list[Path],
                       selected_storeys: dict[Path, set[str]] | None = None,
                       progress: Callable[[str], None] | None = None,
                       area_boxes: list[tuple[np.ndarray, np.ndarray]] | None = None,
                       source_ducts: list[tuple[Path, str, str, str, dict]] | None = None,
                       output_path: Path | None = None,
                       duct_bend_reviews: list[dict] | None = None
                       ) -> tuple[bytes | None, dict]:
    """Add whole source pieces intersecting the measured focused duct area."""
    if not area_boxes:
        raise ValueError("Measured focused duct bounds are required for source pipe export")
    area_low = np.min([low for low, _high in area_boxes], axis=0)
    area_high = np.max([high for _low, high in area_boxes], axis=0)
    file = ifcopenshell.file.from_string(supports_ifc.to_string())
    body = next(context for context in file.by_type("IfcGeometricRepresentationSubContext")
                if context.ContextIdentifier == "Body")
    review_colour = file.create_entity("IfcColourRgb", Red=0.22, Green=0.25, Blue=0.28)
    review_shading = file.create_entity("IfcSurfaceStyleShading", SurfaceColour=review_colour)
    review_style = file.create_entity("IfcSurfaceStyle", Name="UC1 dark support candidate",
                                      Side="BOTH", Styles=[review_shading])
    building = file.by_type("IfcBuilding")[0]
    storey = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuildingStorey",
                                 name="Source MEP geometry (world coordinates)")
    ifcopenshell.api.run("aggregate.assign_object", file, products=[storey], relating_object=building)
    included, pipe_fittings, missing = 0, 0, []
    bend_reviews = []
    terminal_end_reviews, terminal_elements, missing_terminal = [], 0, []
    source_models = {}
    exported_source = []

    def add_mesh(ifc_class: str, name: str, path: Path, guid: str, mesh: dict) -> None:
        vertices, indices = mesh["positions_m"], mesh["indices"]
        points = file.create_entity("IfcCartesianPointList3D",
                                    CoordList=[tuple(vertices[i:i + 3]) for i in range(0, len(vertices), 3)])
        surface = file.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=False,
                                     CoordIndex=[tuple(indices[i + j] + 1 for j in range(3))
                                                 for i in range(0, len(indices), 3)])
        shape = file.create_entity("IfcShapeRepresentation", ContextOfItems=body,
                                   RepresentationIdentifier="Body", RepresentationType="Tessellation",
                                   Items=[surface])
        product = ifcopenshell.api.run("root.create_entity", file, ifc_class=ifc_class, name=name)
        product.GlobalId = guid
        product.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[shape])
        ifcopenshell.api.run("geometry.edit_object_placement", file, product=product,
                             matrix=np.eye(4), is_si=True)
        exported_source.append(product)
        _tag(file, product, {"SourceIFC": path.name, "SourceGUID": guid,
                             "GeometryProvenance": "DERIVED from IFC world-coordinate tessellation",
                             "CoordinateUnit": "m"})

    duct_count = fitting_count = 0
    for path, guid, ifc_class, name, mesh in source_ducts or []:
        vertices, indices = mesh.get("positions_m"), mesh.get("indices")
        if not vertices or not indices or len(vertices) % 3 or len(indices) % 3:
            raise ValueError(f"Focused source duct or fitting {guid} has no usable triangle mesh")
        try:
            file.by_guid(guid)
        except RuntimeError:
            pass
        else:
            continue
        add_mesh(ifc_class, name, path, guid, mesh)
        if ifc_class == "IfcDuctSegment":
            duct_count += 1
        else:
            fitting_count += 1
    seen: dict[str, Path] = {}
    for path in paths:
        allowed_storeys = selected_storeys.get(path) if selected_storeys is not None else None
        if selected_storeys is not None and not allowed_storeys:
            continue
        source = ifcopenshell.open(str(path))
        source_models[path] = source
        pipes = sorted({entity.GlobalId: entity for cls in ("IfcPipeSegment", "IfcPipeFitting")
                        for entity in source.by_type(cls) if entity.GlobalId and
                        (allowed_storeys is None or not entity.ContainedInStructure or any(
                            relation.RelatingStructure.Name in allowed_storeys
                            for relation in entity.ContainedInStructure or ()))}.values(),
                       key=lambda entity: entity.GlobalId)
        duplicate = next((entity.GlobalId for entity in pipes
                          if entity.GlobalId in seen and seen[entity.GlobalId] != path), None)
        if duplicate is not None:
            raise ValueError(f"Source pipe {duplicate} occurs in multiple IFC models")
        wanted = {entity.GlobalId: f"{path.stem}:{entity.GlobalId}" for entity in pipes
                  if entity.GlobalId not in seen}
        if not wanted:
            continue
        if progress is not None:
            progress(f"Screening {len(wanted)} studied-storey pipe candidates from {path.name}; only focused-area pieces will be exported")
        meshes, failures = tessellate(path, wanted)
        missing.extend({"source_file": path.name, **row} for row in failures)
        by_uid = {mesh["uid"]: mesh for mesh in meshes}
        measured = {}
        for entity in pipes:
            guid = entity.GlobalId
            if guid not in wanted:
                continue
            seen[guid] = path
            mesh = by_uid.get(wanted[guid])
            if mesh is None:
                continue
            vertices, indices = mesh["positions_m"], mesh["indices"]
            if len(vertices) % 3 or len(indices) % 3 or not vertices or not indices:
                missing.append({"source_file": path.name, "uid": wanted[guid],
                                "reason": "Invalid source pipe triangle mesh"})
                continue
            xyz = np.asarray(vertices, dtype=float).reshape(-1, 3)
            low, high = xyz.min(axis=0), xyz.max(axis=0)
            measured[guid] = (entity, mesh, low, high)
        # Keep whole IFC pieces in the focused duct area. A storey-wide
        # selection included thousands of unrelated pipes.
        selected = {guid for guid, (_entity, _mesh, low, high) in measured.items()
                    if _intersects_area(low, high, area_boxes)}
        straight_all = {guid: axis for guid, (entity, mesh, _low, _high) in measured.items()
                        if entity.is_a() == "IfcPipeSegment"
                        if (axis := _straight_pipe_axis(mesh)) is not None}
        systems = {guid: {relation.RelatingGroup.GlobalId for relation in entity.HasAssignments or ()
                          if relation.is_a("IfcRelAssignsToGroup") and
                          relation.RelatingGroup.is_a("IfcSystem")}
                   for guid, (entity, _mesh, _low, _high) in measured.items()}
        # Include fittings at selected pipe ends and their immediate straight
        # sides, without expanding recursively through a network.
        for guid, (entity, _mesh, low, high) in measured.items():
            if entity.is_a() != "IfcPipeFitting" or guid in selected:
                continue
            for segment_guid in selected & straight_all.keys():
                if systems[guid] and systems[segment_guid] and not systems[guid] & systems[segment_guid]:
                    continue
                start, end, _axis, _radius = straight_all[segment_guid]
                if min(np.linalg.norm(np.maximum(np.maximum(low - point, point - high), 0.))
                       for point in (start, end)) <= 0.30:
                    selected.add(guid)
                    break
        for guid in list(selected):
            entity, bend_mesh, low, high = measured[guid]
            if entity.is_a() != "IfcPipeFitting":
                continue
            nearby = []
            for segment_guid, (start, end, _axis, _radius) in straight_all.items():
                if systems[guid] and systems[segment_guid] and not systems[guid] & systems[segment_guid]:
                    continue
                gap = min(np.linalg.norm(np.maximum(np.maximum(low - point, point - high), 0.))
                          for point in (start, end))
                if gap <= PIPE_BEND_PREVIEW_RULE["max_geometric_side_gap_m"]:
                    nearby.append((gap, segment_guid))
            perpendicular = []
            if entity.PredefinedType == "BEND":
                for index, first in enumerate(nearby):
                    for second in nearby[index + 1:]:
                        angle = math.degrees(math.acos(float(np.clip(abs(np.dot(
                            straight_all[first[1]][2], straight_all[second[1]][2])), 0., 1.))))
                        if PIPE_BEND_PREVIEW_RULE["angle_min_deg"] <= angle <= PIPE_BEND_PREVIEW_RULE["angle_max_deg"]:
                            perpendicular.append((first[0] + second[0], first[1], second[1]))
            if perpendicular:
                _score, first_guid, second_guid = min(perpendicular)
                selected.update((first_guid, second_guid))
            else:
                side_count = 3 if entity.PredefinedType == "JUNCTION" else 2
                selected.update(segment_guid for _gap, segment_guid in sorted(nearby)[:side_count])
        for guid in sorted(selected):
            entity, mesh, _low, _high = measured[guid]
            add_mesh(entity.is_a(), entity.Name or entity.is_a(), path, guid, mesh)
            included += 1
            if entity.is_a() == "IfcPipeFitting":
                pipe_fittings += 1
            if progress is not None and included % 250 == 0:
                progress(f"Writing optional pipe IFC: {included} pipe elements added")
        straight = {guid: axis for guid, axis in straight_all.items() if guid in selected}
        straight_rows = [(guid, axis) for guid, axis in straight.items()
                         if np.linalg.norm(axis[1] - axis[0]) >= max(0.20, 3 * axis[3])]
        starts = np.asarray([row[1][0] for row in straight_rows]).reshape(-1, 3)
        ends = np.asarray([row[1][1] for row in straight_rows]).reshape(-1, 3)
        pipe_support_stations = []
        terminal_candidates = sorted((entity for entity in source.by_type("IfcFlowTerminal")
                                      if entity.GlobalId and not entity.is_a("IfcAirTerminal") and
                                      (allowed_storeys is None or not entity.ContainedInStructure or any(
                                          relation.RelatingStructure.Name in allowed_storeys
                                          for relation in entity.ContainedInStructure))),
                                     key=lambda entity: entity.GlobalId)
        if terminal_candidates and straight:
            if progress is not None:
                progress(f"Screening {len(terminal_candidates)} source terminal candidates for pipe-end supports")
            terminal_wanted = {entity.GlobalId: f"{path.stem}:{entity.GlobalId}"
                               for entity in terminal_candidates}
            terminal_meshes, terminal_failures = tessellate(path, terminal_wanted)
            missing_terminal.extend({"source_file": path.name, **row} for row in terminal_failures)
            terminal_by_uid = {mesh["uid"]: mesh for mesh in terminal_meshes}
            best_for_end = {}
            for terminal in terminal_candidates:
                mesh = terminal_by_uid.get(terminal_wanted[terminal.GlobalId])
                if mesh is None:
                    continue
                xyz = np.asarray(mesh.get("positions_m", []), dtype=float).reshape(-1, 3)
                if not len(xyz):
                    continue
                low, high = xyz.min(axis=0), xyz.max(axis=0)
                if not _intersects_area(low, high, area_boxes):
                    continue
                terminal_systems = {relation.RelatingGroup.GlobalId
                                    for relation in terminal.HasAssignments or ()
                                    if relation.is_a("IfcRelAssignsToGroup") and
                                    relation.RelatingGroup.is_a("IfcSystem")}
                for segment_guid, (start, end, axis, radius) in straight.items():
                    if terminal_systems and systems[segment_guid] and not terminal_systems & systems[segment_guid]:
                        continue
                    for end_index, point in enumerate((start, end)):
                        gap = float(np.linalg.norm(np.maximum(np.maximum(low - point, point - high), 0.)))
                        if gap > PIPE_TERMINAL_END_PREVIEW_RULE["max_geometric_end_gap_m"]:
                            continue
                        key = (segment_guid, end_index)
                        if key not in best_for_end or gap < best_for_end[key][0]:
                            best_for_end[key] = (gap, terminal, mesh)
            added_terminals = set()
            for (segment_guid, end_index), (gap, terminal, mesh) in sorted(best_for_end.items()):
                if terminal.GlobalId not in added_terminals:
                    add_mesh(terminal.is_a(), terminal.Name or terminal.is_a(), path,
                             terminal.GlobalId, mesh)
                    added_terminals.add(terminal.GlobalId)
                    terminal_elements += 1
                start, end, axis, radius = straight[segment_guid]
                near, far = (start, end) if end_index == 0 else (end, start)
                station = _upward_support_station(
                    near, far, axis, radius, PIPE_TERMINAL_END_PREVIEW_RULE,
                    [mesh, measured[segment_guid][1]])
                if station is None:
                    terminal_end_reviews.append({"source_file": path.name,
                                                 "pipe_guid": segment_guid,
                                                 "terminal_guid": terminal.GlobalId,
                                                 "pipe_end_index": end_index,
                                                 "status": "NOT_FIT", "preview_clamps": 0,
                                                 "measured_mm": None,
                                                 "reason": "No upward rod path clear of the terminal and straight pipe meshes"})
                    continue
                centre, offset = station
                shared = _near_support_on_same_run(
                    pipe_support_stations, centre, axis, radius,
                    PIPE_TERMINAL_END_PREVIEW_RULE["min_same_segment_spacing_m"])
                assembly = shared if shared else _preview_pipe_band(file, body, storey, centre, axis, radius,
                                   {"SourceIFC": path.name, "SourcePipeGUID": segment_guid,
                                    "SourceTerminalGUID": terminal.GlobalId,
                                    "CandidateStatus": "REVIEW",
                                    "ConnectionSource": "GEOMETRIC_INFERENCE",
                                    "PlacementPriority": "TERMINAL_END_OVERRIDES_SPACING",
                                    "MinSamePipeSupportSpacing_m": PIPE_TERMINAL_END_PREVIEW_RULE["min_same_segment_spacing_m"],
                                    "MinSamePipeSupportSpacingProvenance": "ASSUMPTION",
                                    "TerminalEndGap_m": gap,
                                    "TerminalEndGapProvenance": "DERIVED from IFC meshes",
                                    "Offset_m": offset, "OffsetProvenance": "ASSUMPTION",
                                    "Radius_m": radius, "RadiusProvenance": "DERIVED from source pipe mesh",
                                    "IntendedHostDetail": "REQUIRED",
                                    "StructuralModelOrDrawing": "REQUIRED"},
                                   rule=PIPE_TERMINAL_END_PREVIEW_RULE,
                                   name="Schematic pipe terminal-end support - REVIEW",
                                   style=review_style)
                if shared is None:
                    pipe_support_stations.append((centre, axis, radius, assembly))
                terminal_end_reviews.append({"source_file": path.name,
                                             "pipe_guid": segment_guid,
                                             "terminal_guid": terminal.GlobalId,
                                             "pipe_end_index": end_index,
                                             "geometric_gap_m": gap,
                                             "connection_source": "GEOMETRIC_INFERENCE",
                                             "placement_priority": "TERMINAL_END_OVERRIDES_SPACING",
                                             "support_guid": assembly.GlobalId,
                                             "preview_clamps": 0 if shared else 1,
                                             "shared_support": bool(shared),
                                             "status": "REVIEW", "measured_mm": None})
        for guid in sorted(selected):
            entity, bend_mesh, low, high = measured[guid]
            if entity.is_a() != "IfcPipeFitting" or entity.PredefinedType != "BEND":
                continue
            adjacent = []
            start_gaps = np.linalg.norm(np.maximum(np.maximum(low - starts, starts - high), 0.), axis=1)
            end_gaps = np.linalg.norm(np.maximum(np.maximum(low - ends, ends - high), 0.), axis=1)
            for index in np.flatnonzero(np.minimum(start_gaps, end_gaps) <=
                                         PIPE_BEND_PREVIEW_RULE["max_geometric_side_gap_m"]):
                segment_guid, (start, end, axis, radius) = straight_rows[index]
                if systems[guid] and systems[segment_guid] and not systems[guid] & systems[segment_guid]:
                    continue
                adjacent.append((float(min(start_gaps[index], end_gaps[index])), segment_guid,
                                 start, end, axis, radius, int(end_gaps[index] < start_gaps[index])))
            pairs = []
            review_pairs = []
            other_pairs = []
            for index, first in enumerate(adjacent):
                for second in adjacent[index + 1:]:
                    angle = math.degrees(math.acos(float(np.clip(abs(np.dot(first[4], second[4])), 0., 1.))))
                    other_pairs.append((first[0] + second[0], angle))
                    if PIPE_BEND_PREVIEW_RULE["angle_min_deg"] <= angle <= PIPE_BEND_PREVIEW_RULE["angle_max_deg"]:
                        pairs.append((first[0] + second[0], first, second, angle))
                    elif angle > 60:
                        review_pairs.append((first[0] + second[0], first, second, angle))
            if not pairs:
                if not review_pairs:
                    nearest_angle = min(other_pairs, key=lambda row: row[0])[1] if other_pairs else None
                    not_right_angle = nearest_angle is not None and nearest_angle <= 60
                    bend_reviews.append({"fitting_guid": guid, "source_file": path.name,
                                         "status": "NOT_APPLICABLE" if not_right_angle else "NOT_FIT",
                                         "bend_angle_deg": round(nearest_angle, 1) if not_right_angle else None,
                                         "preview_clamps": 0, "measured_mm": None,
                                         "reason": ("The measured straight sides do not form a 90-degree bend."
                                                    if not_right_angle else
                                                    "Two usable straight pipe sides were not found; no off-pipe support was drawn")})
                    continue
                pairs = review_pairs
            _score, first, second, angle = min(pairs, key=lambda row: row[0])
            created = 0
            support_guids = []
            unfit_sides = []
            for support_index, side in enumerate((first, second), 1):
                _gap, segment_guid, start, end, axis, radius, near_end = side
                near, far = (start, end) if near_end == 0 else (end, start)
                station = _upward_support_station(
                    near, far, axis, radius, PIPE_BEND_PREVIEW_RULE,
                    [bend_mesh, measured[segment_guid][1]])
                if station is None:
                    unfit_sides.append(support_index)
                    continue
                centre, offset = station
                shared = _near_support_on_same_run(
                    pipe_support_stations, centre, axis, radius,
                    PIPE_BEND_PREVIEW_RULE["min_same_segment_spacing_m"])
                assembly = shared if shared else _preview_pipe_band(file, body, storey, centre, axis, radius,
                                   {"SourceIFC": path.name, "SourceBendGUID": guid,
                                    "SourcePipeGUID": segment_guid,
                                    "CandidateStatus": "REVIEW",
                                    "ConnectionSource": "GEOMETRIC_INFERENCE",
                                    "BendSupportIndex": support_index,
                                    "BendSupportCountRequired": 2,
                                    "MinSamePipeSupportSpacing_m": PIPE_BEND_PREVIEW_RULE["min_same_segment_spacing_m"],
                                    "MinSamePipeSupportSpacingProvenance": "ASSUMPTION",
                                    "SystemMembershipSource": "IFC" if systems[guid] else "UNKNOWN",
                                    "RuleID": PIPE_BEND_PREVIEW_RULE["rule_id"],
                                    "RuleProvenance": "ASSUMPTION",
                                    "BendAngle_deg": round(angle, 1),
                                    "BendAngleProvenance": "DERIVED from source pipe mesh axes",
                                    "Offset_m": offset, "OffsetProvenance": "ASSUMPTION",
                                    "OffsetOrigin": "Assumed distance from the measured pipe end nearest the bend, or segment midpoint if shorter",
                                    "Radius_m": radius, "RadiusProvenance": "DERIVED from source pipe mesh",
                                    "IntendedHostDetail": "REQUIRED",
                                    "StructuralModelOrDrawing": "REQUIRED"}, style=review_style)
                if shared is None:
                    pipe_support_stations.append((centre, axis, radius, assembly))
                    created += 1
                support_guids.append(assembly.GlobalId)
            bend_reviews.append({"fitting_guid": guid, "source_file": path.name,
                                 "status": "REVIEW" if len(support_guids) == 2 else "NOT_FIT",
                                 "bend_angle_deg": round(angle, 1),
                                 "angle_provenance": "DERIVED from source pipe mesh axes",
                                 "connection_source": "GEOMETRIC_INFERENCE",
                                 "system_membership_source": "IFC" if systems[guid] else "UNKNOWN",
                                 "rule_id": PIPE_BEND_PREVIEW_RULE["rule_id"],
                                 "rule_provenance": "ASSUMPTION",
                                 "support_guids": support_guids,
                                 "upward_rod_unfit_sides": unfit_sides,
                                 "preview_clamps": created, "measured_mm": None,
                                 "reason": "Supports are centered on straight pipes and distinct stations are at least 0.30 m apart on one segment; upward rod path checked locally. Fixing and host remain unverified."})
    if exported_source:
        if progress is not None:
            progress(f"Assigning {duct_count} ducts, {fitting_count} duct fittings and {included} pipes to the source-geometry storey")
        # All these products were created here and have no existing spatial
        # containment. A single relation avoids the API's per-product
        # placement rewrite across thousands of world-coordinate meshes.
        file.create_entity("IfcRelContainedInSpatialStructure",
                           GlobalId=ifcopenshell.guid.new(),
                           RelatedElements=exported_source, RelatingStructure=storey)
    for path, _guid, _cls, _name, _mesh in source_ducts or []:
        if path not in source_models:
            source_models[path] = ifcopenshell.open(str(path))
    if duct_bend_reviews is None:
        duct_bend_reviews = _duct_bend_previews(file, body, storey, source_ducts or [],
                                                source_models, review_style)
    if progress is not None:
        progress("Serializing optional pipe IFC; this large write may take several minutes")
    if output_path is None:
        content = file.to_string().encode("utf-8")
    else:
        file.write(str(output_path))
        content = None
    return content, {"duct_elements": duct_count,
                                              "duct_fittings": fitting_count,
                                              "pipe_elements": included,
                                              "pipe_fittings": pipe_fittings,
                                              "pipe_area_bounds_m": {
                                                  "min": area_low.tolist(), "max": area_high.tolist(),
                                                  "provenance": "DERIVED from measured focused duct bounds"},
                                              "pipe_bend_preview_clamps": sum(row["preview_clamps"] for row in bend_reviews),
                                              "pipe_bend_support_reviews": bend_reviews,
                                              "duct_bend_preview_clamps": sum(row["preview_clamps"] for row in duct_bend_reviews),
                                              "duct_bend_support_reviews": duct_bend_reviews,
                                              "terminal_elements": terminal_elements,
                                              "terminal_end_preview_clamps": sum(row["preview_clamps"] for row in terminal_end_reviews),
                                              "terminal_end_support_reviews": terminal_end_reviews,
                                              "missing_terminal_geometry": missing_terminal,
                                              "missing_pipe_geometry": missing}


def _studied_storeys(analysis: dict, sources: dict) -> dict[Path, set[str]] | None:
    """Limit optional pipes to storeys containing studied duct segments."""
    if not analysis.get("elements"):
        return None
    selected: dict[Path, set[str]] = {}
    for uid, source in sources.items():
        if source is None or source[1] is None:
            continue
        element = analysis["elements"].get(uid, {})
        name = (element.get("source") or {}).get("storey_name")
        if name:
            selected.setdefault(Path(source[1]), set()).add(name)
    return selected or None


def _focused_duct_boxes(area: dict, analysis: dict) -> list[tuple[np.ndarray, np.ndarray]]:
    """Use measured world-space bounds of the ducts in this area study."""
    boxes = []
    for result in area["results"]:
        element = analysis.get("elements", {}).get(result["element_uid"], {})
        derived = element.get("derived") or {}
        low = (derived.get("bbox_min") or {}).get("value")
        high = (derived.get("bbox_max") or {}).get("value")
        if low is None or high is None:
            continue
        low_xyz, high_xyz = np.asarray(low, dtype=float), np.asarray(high, dtype=float)
        if low_xyz.shape == (3,) and high_xyz.shape == (3,) and np.all(np.isfinite(low_xyz)) and np.all(np.isfinite(high_xyz)):
            boxes.append((low_xyz, high_xyz))
    return boxes


def _new_source_study_ifc():
    """Create a metre-unit study project for a source duct without a support plan."""
    file = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcProject",
                                   name="UC1 source duct study")
    ifcopenshell.api.run("unit.assign_unit", file, length={"is_metric": True, "raw": "METRE"})
    model = ifcopenshell.api.run("context.add_context", file, context_type="Model")
    ifcopenshell.api.run("context.add_context", file, context_type="Model",
                         context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    site = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcSite", name="Study site")
    building = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuilding", name="Study building")
    ifcopenshell.api.run("aggregate.assign_object", file, products=[site], relating_object=project)
    ifcopenshell.api.run("aggregate.assign_object", file, products=[building], relating_object=site)
    return file


def _individual_from_combined(file, combined, guid: str):
    """Copy one duct and its final support objects, retaining their IFC GUIDs."""
    for existing in [*file.by_type("IfcElementAssembly"), *file.by_type("IfcAnnotation")]:
        props = ifcopenshell.util.element.get_psets(existing).get("Pset_UC1SupportStudy", {})
        if props.get("SourceDuctGUID") != guid:
            continue
        if existing.is_a("IfcElementAssembly"):
            _remove_schematic_assembly(file, existing)
        else:
            ifcopenshell.api.run("root.remove_product", file, product=existing)
    storey = next((item for item in file.by_type("IfcBuildingStorey")
                   if item.Name == "Focused source ducts (world coordinates)"), None)
    if storey is None:
        building = file.by_type("IfcBuilding")[0]
        storey = ifcopenshell.api.run("root.create_entity", file,
                                      ifc_class="IfcBuildingStorey",
                                      name="Focused source ducts (world coordinates)")
        ifcopenshell.api.run("aggregate.assign_object", file, products=[storey],
                             relating_object=building)
    identities: dict[int, object] = {}
    for source in [*combined.by_type("IfcElementAssembly"),
                   *combined.by_type("IfcAnnotation")]:
        props = ifcopenshell.util.element.get_psets(source).get("Pset_UC1SupportStudy", {})
        if props.get("SourceDuctGUID") != guid:
            continue
        copied = ifcopenshell.api.run("project.append_asset", file, library=combined,
                                     element=source, reuse_identities=identities)
        if source.is_a("IfcElementAssembly"):
            parts = [ifcopenshell.api.run("project.append_asset", file, library=combined,
                                         element=part, reuse_identities=identities)
                     for relation in source.IsDecomposedBy or ()
                     for part in relation.RelatedObjects]
            if parts:
                ifcopenshell.api.run("aggregate.assign_object", file, products=parts,
                                     relating_object=copied)
        if ifcopenshell.util.element.get_container(copied) is None:
            ifcopenshell.api.run("spatial.assign_container", file, products=[copied],
                                 relating_structure=storey)
    return file


def _add_studied_duct(file, path: Path, guid: str, mesh: dict, study_status: str,
                      ifc_class: str = "IfcDuctSegment", name: str = "Focused source duct") -> None:
    """Copy measured source duct triangles into a support study IFC."""
    vertices, indices = mesh.get("positions_m"), mesh.get("indices")
    if not vertices or not indices or len(vertices) % 3 or len(indices) % 3:
        raise ValueError(f"Source duct {guid} has no usable triangle mesh")
    try:
        file.by_guid(guid)
    except RuntimeError:
        pass
    else:
        return
    body = next(context for context in file.by_type("IfcGeometricRepresentationSubContext")
                if context.ContextIdentifier == "Body")
    building = file.by_type("IfcBuilding")[0]
    storey = next((item for item in file.by_type("IfcBuildingStorey")
                   if item.Name == "Focused source ducts (world coordinates)"), None)
    if storey is None:
        storey = ifcopenshell.api.run("root.create_entity", file, ifc_class="IfcBuildingStorey",
                                     name="Focused source ducts (world coordinates)")
        ifcopenshell.api.run("aggregate.assign_object", file, products=[storey], relating_object=building)
    points = file.create_entity("IfcCartesianPointList3D",
                                CoordList=[tuple(float(value) for value in vertices[i:i + 3])
                                           for i in range(0, len(vertices), 3)])
    surface = file.create_entity("IfcTriangulatedFaceSet", Coordinates=points, Closed=False,
                                 CoordIndex=[tuple(indices[i + j] + 1 for j in range(3))
                                             for i in range(0, len(indices), 3)])
    shape = file.create_entity("IfcShapeRepresentation", ContextOfItems=body,
                               RepresentationIdentifier="Body", RepresentationType="Tessellation",
                               Items=[surface])
    duct = ifcopenshell.api.run("root.create_entity", file, ifc_class=ifc_class, name=name)
    duct.GlobalId = guid
    duct.Representation = file.create_entity("IfcProductDefinitionShape", Representations=[shape])
    ifcopenshell.api.run("geometry.edit_object_placement", file, product=duct,
                         matrix=np.eye(4), is_si=True)
    ifcopenshell.api.run("spatial.assign_container", file, products=[duct], relating_structure=storey)
    _tag(file, duct, {"SourceIFC": path.name, "SourceGUID": guid,
                     "SourceStudyStatus": study_status,
                     "GeometryProvenance": "DERIVED from IFC world-coordinate tessellation",
                     "CoordinateUnit": "m"})


def _context_duct_rows(paths: set[Path], existing_guids: set[str],
                       selected_storeys: dict[Path, set[str]] | None,
                       area_boxes: list[tuple[np.ndarray, np.ndarray]],
                       source_ifcs: dict, progress: Callable[[str], None] | None
                       ) -> tuple[list[tuple[Path, str, str, str, dict]], list[dict]]:
    """Keep whole duct pieces and fittings intersecting the focused area."""
    rows, missing = [], []
    for path in sorted(paths):
        if not path.is_file():
            continue
        source = source_ifcs.get(path) or ifcopenshell.open(str(path))
        source_ifcs[path] = source
        allowed = selected_storeys.get(path) if selected_storeys is not None else None
        wanted = {}
        metadata = {}
        for cls in ("IfcDuctSegment", "IfcDuctFitting"):
            for entity in source.by_type(cls):
                if not entity.GlobalId or entity.GlobalId in existing_guids:
                    continue
                if allowed is not None and entity.ContainedInStructure and not any(
                        relation.RelatingStructure.Name in allowed
                        for relation in entity.ContainedInStructure):
                    continue
                uid = f"{path.stem}:{entity.GlobalId}"
                wanted[entity.GlobalId] = uid
                metadata[uid] = (path, entity.GlobalId, cls, entity.Name or cls)
        if not wanted:
            continue
        if progress is not None:
            progress(f"Reading {len(wanted)} source duct and fitting candidates from {path.name}")
        try:
            found, failures = tessellate(path, wanted)
        except Exception as exc:
            found = []
            failures = [{"uid": uid, "reason": f"IFC mesh extraction failed: {exc}"}
                        for uid in wanted.values()]
        missing.extend({"source_file": path.name, **row} for row in failures)
        for mesh in found:
            xyz = np.asarray(mesh.get("positions_m", []), dtype=float).reshape(-1, 3)
            margin = 1.0 if metadata[mesh["uid"]][2] == "IfcDuctSegment" else 0.30
            if len(xyz) and _intersects_area(xyz.min(axis=0), xyz.max(axis=0), area_boxes, margin):
                rows.append((*metadata[mesh["uid"]], mesh))
    return rows, missing


def export_area_study_zip(area: dict, analysis: dict, *, structural_path: Path | None = None,
                          selected_details: dict | None = None, preview_mode: bool = True,
                          preview_rod_length_m: float | None = None,
                          preview_rod_diameter_m: float | None = 0.008,
                          include_source_pipes: bool = False,
                          progress: Callable[[str], None] | None = None) -> bytes:
    """Export every focused source duct, with support geometry where available."""
    if area.get("scope") != "AREA":
        raise ValueError("An area study is required for area export")
    details = {} if selected_details is None else selected_details
    if not isinstance(details, dict):
        raise ValueError("Area support details must be an object keyed by element UID")
    manifest = {"scope": "302TK01 duct segments shown in the focused viewer",
                "requested_segments": len(area["results"]), "exported_segments": 0,
                "supported_segments": 0,
                "all_file": "all.ifc",
                "all_with_pipes_file": "all_with_pipes.ifc" if include_source_pipes else None,
                "pipe_bend_support_review_file": "pipe_bend_support_review.json" if include_source_pipes else None,
                "constructability_report_file": "constructability_report.json",
                "duct_elements": 0, "duct_fittings": 0, "pipe_elements": 0,
                "pipe_fittings": 0, "pipe_bend_preview_clamps": 0,
                "pipe_bend_support_reviews": [],
                "duct_bend_preview_clamps": 0, "duct_bend_support_reviews": [],
                "terminal_elements": 0, "terminal_end_preview_clamps": 0,
                "terminal_end_support_reviews": [], "missing_terminal_geometry": [],
                "missing_duct_geometry": [], "missing_pipe_geometry": [],
                "segments": [], "context_support_files": []}
    sources = {}
    wanted_by_path = {}
    source_by_guid = {}
    for result in area["results"]:
        uid = result["element_uid"]
        source = element_for_study(analysis, uid)
        sources[uid] = source
        if source is not None and source[1] is not None:
            guid = source[0].source.guid
            previous = source_by_guid.get(guid)
            if previous is not None and previous != source[1]:
                raise ValueError(f"Source duct {guid} occurs in multiple IFC models. "
                                 "Choose one building alternative before exporting all.ifc.")
            source_by_guid[guid] = source[1]
            wanted_by_path.setdefault(source[1], {})[source[0].source.guid] = uid
    if progress is not None:
        progress("Reading source duct geometry for export")
    meshes = {}
    mesh_failures = {}
    for path, wanted in wanted_by_path.items():
        if progress is not None:
            progress(f"Reading duct meshes from {path.name}: {len(wanted)} segments")
        try:
            found, missing = tessellate(path, wanted)
        except Exception as exc:
            mesh_failures.update({uid: f"IFC mesh extraction failed: {exc}" for uid in wanted.values()})
            continue
        meshes.update({mesh["uid"]: mesh for mesh in found})
        mesh_failures.update({row["uid"]: row["reason"] for row in missing})
    if progress is not None:
        progress("Opening the selected structural model and preparing support geometry")
    structural_ifc = ifcopenshell.open(str(structural_path)) if structural_path is not None else None
    needs_preview_hosts = any(r["status"] == "UNRESOLVED" and r["design"].get("assembly") is None
                              for r in area["results"])
    structural_host_index = (_Hosts(load_hosts(structural_ifc, str(structural_path),
                                               classes=("IfcSlab", "IfcBeam")).meshes)
                             if structural_ifc is not None and preview_mode and
                             preview_rod_length_m is None and needs_preview_hosts else None)
    source_ifcs = {}
    exported_source_paths: set[Path] = set()
    exported_uids: set[str] = set()
    source_host_indices = {}
    covering_cache = {}
    combined_ifc = None
    individual_files = {}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for index, result in enumerate(area["results"], 1):
            if progress is not None:
                progress(f"Preparing support IFCs: {index}/{len(area['results'])} duct segments")
            uid = result.get("element_uid")
            source = sources.get(uid)
            record = {"element_uid": uid, "study_status": result["status"],
                      "support_count": result.get("design", {}).get("n_supports", 0),
                      "file": None, "reasons": result.get("reasons", [])}
            if result["status"] == "UNRESOLVED":
                if source is None or source[1] is None:
                    record["reasons"] = ["Selected IFC duct source is unavailable for export"]
                elif uid not in meshes:
                    record["reasons"] = [mesh_failures.get(uid, "Selected IFC duct mesh is unavailable for export")]
                else:
                    segment_details = details.get(uid, {})
                    if not isinstance(segment_details, dict):
                        raise ValueError(f"Support details for {uid} must be keyed by support number")
                    supports = [{**support, **({"selected_support_detail": segment_details[str(support["index"] + 1)]}
                                              if str(support["index"] + 1) in segment_details else {})}
                                for support in result["design"]["supports"]]
                    prepared = {**result, "design": {**result["design"], "supports": supports}}
                    try:
                        needs_source_hosts = (preview_mode and preview_rod_length_m is None and
                                              prepared["design"].get("assembly") is None)
                        if (structural_ifc is not None or needs_source_hosts) and source[1] not in source_ifcs:
                            source_ifcs[source[1]] = ifcopenshell.open(str(source[1]))
                        if needs_source_hosts and source[1] not in source_host_indices:
                            source_host_indices[source[1]] = _Hosts(load_hosts(
                                source_ifcs[source[1]], str(source[1]),
                                classes=("IfcSlab", "IfcBeam")).meshes)
                        export_options = dict(
                            source_path=source[1], source_guid=source[0].source.guid,
                            structural_path=structural_path, preview_mode=preview_mode,
                            preview_rod_length_m=preview_rod_length_m,
                            preview_rod_diameter_m=preview_rod_diameter_m,
                            source_mesh=meshes[uid], source_ifc=source_ifcs.get(source[1]),
                            structural_ifc=structural_ifc, structural_host_index=structural_host_index,
                            source_host_index=source_host_indices.get(source[1]),
                            covering_cache=covering_cache)
                        content = export_study_ifc(prepared, list(range(len(supports))), **export_options)
                        if combined_ifc is None:
                            combined_ifc = ifcopenshell.file.from_string(content.decode("utf-8"))
                            combined_ifc.set_history_size(1)
                        else:
                            combined_ifc.begin_transaction()
                            try:
                                export_study_ifc(prepared, list(range(len(supports))),
                                                 **export_options, target_ifc=combined_ifc,
                                                 serialize=False)
                            except Exception:
                                combined_ifc.discard_transaction()
                                raise
                            else:
                                combined_ifc.end_transaction()
                    except Exception as exc:
                        record["reasons"] = [f"IFC export failed: {exc}"]
                    else:
                        filename = f"duct_{index:03d}_{source[0].source.guid}.ifc"
                        try:
                            segment_ifc = ifcopenshell.file.from_string(content.decode("utf-8"))
                            _add_studied_duct(segment_ifc, Path(source[1]),
                                               source[0].source.guid, meshes[uid], result["status"])
                            individual_files[filename] = (segment_ifc, source[0].source.guid)
                        except Exception as exc:
                            record["reasons"] = [f"Source duct export failed: {exc}"]
                        else:
                            record["file"] = filename
                            record["support_export_status"] = "GENERATED"
                            manifest["supported_segments"] += 1
            if record["file"] is None and source is not None and source[1] is not None and uid in meshes:
                try:
                    source_only = _new_source_study_ifc()
                    _add_studied_duct(source_only, Path(source[1]), source[0].source.guid,
                                       meshes[uid], result["status"])
                    filename = f"duct_{index:03d}_{source[0].source.guid}.ifc"
                    individual_files[filename] = (source_only, source[0].source.guid)
                except Exception as exc:
                    record["reasons"] = [*record["reasons"], f"Source duct export failed: {exc}"]
                else:
                    record["file"] = filename
                    record["support_export_status"] = "REVIEW; source geometry only"
            if record["file"] is not None:
                manifest["exported_segments"] += 1
                exported_source_paths.add(Path(source[1]))
                exported_uids.add(uid)
            elif source is None or source[1] is None:
                record["reasons"] = [*record["reasons"], "Source IFC duct unavailable for export"]
            elif uid not in meshes:
                record["reasons"] = [*record["reasons"], mesh_failures.get(uid, "Source IFC duct mesh unavailable")]
            manifest["segments"].append(record)
        if combined_ifc is None and exported_uids:
            combined_ifc = _new_source_study_ifc()
        if combined_ifc is not None:
            for result in area["results"]:
                uid = result["element_uid"]
                if uid in exported_uids:
                    source = sources[uid]
                    _add_studied_duct(combined_ifc, Path(source[1]), source[0].source.guid,
                                       meshes[uid], result["status"])
            selected_storeys = _studied_storeys(analysis, sources)
            area_boxes = _focused_duct_boxes(area, analysis)
            for result in area["results"]:
                mesh = meshes.get(result["element_uid"])
                if mesh is None:
                    continue
                xyz = np.asarray(mesh["positions_m"], dtype=float).reshape(-1, 3)
                if len(xyz):
                    area_boxes.append((xyz.min(axis=0), xyz.max(axis=0)))
            studied_guids = {sources[uid][0].source.guid for uid in exported_uids}
            context_rows, missing_context = _context_duct_rows(
                exported_source_paths, studied_guids, selected_storeys,
                area_boxes, source_ifcs, progress) if area_boxes else ([], [])
            manifest["missing_duct_geometry"].extend(missing_context)
            manifest["duct_selection_scope"] = (
                "all focused studied ducts plus whole source duct and fitting elements intersecting "
                "the measured focused duct boxes with a 0.30 m margin")
            for path, guid, cls, name, mesh in context_rows:
                _add_studied_duct(combined_ifc, path, guid, mesh, "CONTEXT", cls, name)
            duct_bend_rows = list(context_rows)
            for result in area["results"]:
                uid = result["element_uid"]
                if uid in exported_uids:
                    source = sources[uid]
                    duct_bend_rows.append((Path(source[1]), source[0].source.guid,
                                           "IfcDuctSegment",
                                           getattr(source[0].source, "name", None) or "Focused source duct",
                                           meshes[uid]))
            source_models = {path: source_ifcs.get(path) or ifcopenshell.open(str(path))
                             for path in exported_source_paths if path.is_file()}
            body = next(context for context in combined_ifc.by_type(
                "IfcGeometricRepresentationSubContext") if context.ContextIdentifier == "Body")
            building = combined_ifc.by_type("IfcBuilding")[0]
            preview_storey = ifcopenshell.api.run("root.create_entity", combined_ifc,
                                                   ifc_class="IfcBuildingStorey",
                                                   name="Schematic bend support candidates")
            ifcopenshell.api.run("aggregate.assign_object", combined_ifc,
                                 products=[preview_storey], relating_object=building)
            review_colour = combined_ifc.create_entity(
                "IfcColourRgb", Red=0.22, Green=0.25, Blue=0.28)
            review_shading = combined_ifc.create_entity(
                "IfcSurfaceStyleShading", SurfaceColour=review_colour)
            review_style = combined_ifc.create_entity(
                "IfcSurfaceStyle", Name="UC1 dark support candidate",
                Side="BOTH", Styles=[review_shading])
            duct_bend_reviews = _duct_bend_previews(
                combined_ifc, body, preview_storey,
                [row for row in duct_bend_rows if row[0] in source_models],
                source_models, review_style)
            manifest["duct_bend_support_reviews"] = duct_bend_reviews
            manifest["duct_bend_preview_clamps"] = sum(
                row["preview_clamps"] for row in duct_bend_reviews)
            for filename, (individual, guid) in individual_files.items():
                individual = _individual_from_combined(individual, combined_ifc, guid)
                archive.writestr(filename, individual.to_string().encode("utf-8"))
            studied_guids = {source[0].source.guid for uid, source in sources.items()
                             if uid in exported_uids}
            generated_guids = {
                props["SourceDuctGUID"]
                for item in [*combined_ifc.by_type("IfcElementAssembly"),
                             *combined_ifc.by_type("IfcAnnotation")]
                if (props := ifcopenshell.util.element.get_psets(item).get(
                    "Pset_UC1SupportStudy", {})).get("SourceDuctGUID")}
            context_supports = generated_guids - studied_guids
            context_by_guid = {guid: (path, mesh) for path, guid, cls, _name, mesh in context_rows
                               if cls == "IfcDuctSegment" and guid in context_supports}
            if context_supports != context_by_guid.keys():
                missing = sorted(context_supports - context_by_guid.keys())
                raise ValueError(f"Generated supports have no exportable source duct: {missing[:5]}")
            for index, guid in enumerate(sorted(context_supports), 1):
                path, mesh = context_by_guid[guid]
                individual = _new_source_study_ifc()
                _add_studied_duct(individual, path, guid, mesh, "CONTEXT")
                _individual_from_combined(individual, combined_ifc, guid)
                filename = f"duct_context_{index:03d}_{guid}.ifc"
                archive.writestr(filename, individual.to_string().encode("utf-8"))
                manifest["context_support_files"].append(
                    {"source_guid": guid, "source_file": path.name, "file": filename})
            if progress is not None:
                progress("Writing combined all.ifc")
            archive.writestr("all.ifc", combined_ifc.to_string().encode("utf-8"))
            if progress is not None:
                progress("Checking R01–R06 constructability for exported supports")
            source_hvac = next(iter(exported_source_paths)) if len(exported_source_paths) == 1 else None
            if source_hvac is not None and not source_hvac.is_file():
                source_hvac = None
            report = check_duct_supports(combined_ifc, source_hvac=source_hvac,
                                         structural=structural_path if source_hvac is not None else None,
                                         progress=progress)
            archive.writestr("constructability_report.json",
                             json.dumps(report, ensure_ascii=False, indent=2))
            if progress is not None:
                progress("Writing constructability report and ZIP manifest")
            manifest["checked_supports"] = len(report["supports"])
            manifest["constructability_status_counts"] = {
                status: sum(row["overall_status"] == status for row in report["supports"])
                for status in ("PASS", "FAIL", "REVIEW")}
            if include_source_pipes:
                if progress is not None:
                    progress("Adding source pipe geometry to the optional IFC")
                pipe_paths = sorted({Path(row[0]) for row in (analysis.get("file_states") or [])
                                     if Path(row[0]).is_file()} | {Path(path) for path in wanted_by_path
                                                                 if Path(path).is_file()})
                if not area_boxes:
                    raise ValueError("Measured focused duct bounds are required for source geometry export")
                if progress is not None and selected_storeys is not None:
                    progress("Screening studied-storey pipes against focused duct geometry")
                with tempfile.TemporaryDirectory(prefix="uc1_pipe_export_") as temp_dir:
                    pipe_ifc_path = Path(temp_dir) / "all_with_pipes.ifc"
                    _content, pipe_report = _with_source_pipes(
                        combined_ifc, pipe_paths, selected_storeys, progress, area_boxes,
                        duct_bend_rows, output_path=pipe_ifc_path,
                        duct_bend_reviews=duct_bend_reviews)
                    if progress is not None:
                        progress("Adding optional pipe IFC to ZIP without compression")
                    archive.write(pipe_ifc_path, "all_with_pipes.ifc",
                                  compress_type=zipfile.ZIP_STORED)
                pipe_report["duct_elements"] += len(combined_ifc.by_type("IfcDuctSegment"))
                pipe_report["duct_fittings"] += len(combined_ifc.by_type("IfcDuctFitting"))
                manifest.update(pipe_report)
                archive.writestr("pipe_bend_support_review.json",
                                 json.dumps({"scope": "source bend and pipe terminal-end support previews",
                                             "supports": pipe_report["pipe_bend_support_reviews"],
                                             "duct_bends": pipe_report["duct_bend_support_reviews"],
                                             "terminal_ends": pipe_report["terminal_end_support_reviews"]},
                                            ensure_ascii=False, indent=2))
                manifest["pipe_selection_scope"] = (
                    "whole source pipe and fitting elements intersecting the measured focused duct boxes "
                    "with a 0.30 m margin, plus adjacent bend pieces; source geometry is not clipped")
                if progress is not None:
                    progress("Writing ZIP manifest")
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    if manifest["exported_segments"] != manifest["requested_segments"]:
        reasons = "; ".join(f"{row['element_uid']}: {', '.join(row['reasons'])}"
                            for row in manifest["segments"] if row["file"] is None)
        raise ValueError(f"Exported {manifest['exported_segments']}/{manifest['requested_segments']} "
                         f"focused source duct segments; export requires every segment. {reasons[:1000]}")
    return output.getvalue()
