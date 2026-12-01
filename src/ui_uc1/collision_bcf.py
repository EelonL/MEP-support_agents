"""IFC geometry contact screen and BCF 2.1 issue export for UC1 studies."""

from __future__ import annotations

import io
import base64
import json
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable
from xml.etree import ElementTree as ET

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

from mep_support.provenance import Provenance, Sourced
from mep_support.research.host_feasibility import ray_up_hits
from .bcf_snapshot import issue_camera, issue_snapshot

GEOMETRY_EPSILON_M = 1e-6

def _shape(settings, product):
    try:
        return ifcopenshell.geom.create_shape(settings, product)
    except (RuntimeError, ValueError, TypeError):
        return None


def _represented(file):
    return [product for product in file.by_type("IfcElement")
            if product.Representation is not None]


def _port_owner(port):
    """Resolve an IFC port's directly related element, if one is recorded."""
    for relation in getattr(port, "Nests", ()) or ():
        owner = relation.RelatingObject
        if owner.is_a("IfcElement"):
            return owner
    for relation in getattr(port, "ContainedIn", ()) or ():
        owner = relation.RelatedElement
        if owner.is_a("IfcElement"):
            return owner
    return None


def _explicit_connection_pairs(file) -> set[frozenset[str]]:
    """Read direct IFC connections; aggregation and shared systems are not connections."""
    pairs = set()
    for relation in file.by_type("IfcRelConnectsElements"):
        pairs.add(frozenset((relation.RelatingElement.GlobalId, relation.RelatedElement.GlobalId)))
    for relation in file.by_type("IfcRelConnectsPorts"):
        first = _port_owner(relation.RelatingPort)
        second = _port_owner(relation.RelatedPort)
        if first is not None and second is not None:
            pairs.add(frozenset((first.GlobalId, second.GlobalId)))
    return pairs


def _assembly_memberships(file) -> dict[str, set[str]]:
    """Map IFC root GUIDs to explicitly aggregated IfcElementAssembly ancestors."""
    parents: dict[str, set[str]] = {}
    assemblies = {item.GlobalId for item in file.by_type("IfcElementAssembly")}
    for relation in file.by_type("IfcRelAggregates"):
        parent = relation.RelatingObject.GlobalId
        for child in relation.RelatedObjects:
            parents.setdefault(child.GlobalId, set()).add(parent)
    result: dict[str, set[str]] = {}
    for guid in parents:
        found = set()
        visited = {guid}
        pending = list(parents[guid])
        while pending:
            parent = pending.pop()
            if parent in visited:
                continue
            visited.add(parent)
            if parent in assemblies:
                found.add(parent)
            pending.extend(parents.get(parent, ()))
        if found:
            result[guid] = found
    return result


def _expected_connection_reason(generated, source, explicit_pairs: set[frozenset[str]]) -> str | None:
    if frozenset((generated.GlobalId, source.GlobalId)) in explicit_pairs:
        return "Direct IfcRelConnectsElements or IfcRelConnectsPorts relationship"
    metadata = ifcopenshell.util.element.get_psets(generated).get("Pset_UC1SupportStudy", {})
    if (metadata.get("SourceDuctGUID") == source.GlobalId and
            source.is_a("IfcDuctSegment") and
            metadata.get("PartRole") in {"Round duct clamp candidate", "Channel"}):
        return "Generated clamp or channel explicitly references its source duct"
    if (metadata.get("IntendedSubstrateGUID") == source.GlobalId and
            source.is_a() in {"IfcSlab", "IfcBeam", "IfcWall"} and
            metadata.get("PartRole") == "Fixing" and
            metadata.get("FixingDetailSource")):
        return "Selected fixing detail explicitly references this verified structural substrate"
    return None


def _inside_clamp_opening(generated, generated_shape, source_shape) -> bool:
    """Prove the source mesh stays within a round clamp's hollow opening.

    The clamp is a faceted approximation of a circular band. A source cylinder
    tangent to the intended inner radius may cross a tessellation triangle,
    despite having no meaningful material overlap.
    """
    metadata = ifcopenshell.util.element.get_psets(generated).get("Pset_UC1SupportStudy", {})
    if metadata.get("PartRole") != "Round duct clamp candidate":
        return False
    radius = metadata.get("Radius_m")
    if not isinstance(radius, (int, float)) or not np.isfinite(radius) or radius <= 0:
        return False
    clamp = np.asarray(generated_shape.geometry.verts, dtype=float).reshape(-1, 3)
    source = np.asarray(source_shape.geometry.verts, dtype=float).reshape(-1, 3)
    if len(clamp) < 8 or not len(source) or not np.all(np.isfinite(clamp)) or not np.all(np.isfinite(source)):
        return False
    centre = clamp.mean(axis=0)
    eigenvalues, eigenvectors = np.linalg.eigh(np.cov((clamp - centre).T))
    if eigenvalues[0] >= 0.25 * eigenvalues[1]:
        return False
    axis = eigenvectors[:, 0]
    clamp_offsets = clamp - centre
    clamp_radii = np.linalg.norm(clamp_offsets - np.outer(clamp_offsets @ axis, axis), axis=1)
    if abs(float(clamp_radii.min()) - radius) > max(0.002, 0.02 * radius):
        return False
    source_offsets = source - centre
    source_radii = np.linalg.norm(source_offsets - np.outer(source_offsets @ axis, axis), axis=1)
    return bool(float(source_radii.max()) <= radius + 0.002)


def _has_hollow_extrusion(product) -> bool:
    """Identify an explicit IFC void; mesh-clash distance is not wall thickness."""
    try:
        for representation in product.Representation.Representations:
            for item in representation.Items:
                solids = (item.MappingSource.MappedRepresentation.Items if item.is_a("IfcMappedItem")
                          else (item,))
                for solid in solids:
                    if solid.is_a("IfcExtrudedAreaSolid") and solid.SweptArea.is_a() in {
                            "IfcCircleHollowProfileDef", "IfcArbitraryProfileDefWithVoids"}:
                        return True
    except (AttributeError, TypeError):
        return False
    return False


def _circular_hollow_wall_point(generated, source_shape):
    """Prove and locate a rod-axis crossing through a circular hollow wall."""
    metadata = ifcopenshell.util.element.get_psets(generated).get("Pset_UC1SupportStudy", {})
    endpoints = _rod_axis_endpoints(generated, metadata)
    if endpoints is None:
        return None
    start, end = endpoints
    vertices = np.asarray(source_shape.geometry.verts, dtype=float).reshape(-1, 3)
    if len(vertices) < 12 or not np.all(np.isfinite(vertices)):
        return None
    centre = vertices.mean(axis=0)
    axis = np.linalg.svd(vertices - centre, full_matrices=False)[2][0]
    offsets = vertices - centre
    axial = offsets @ axis
    radial = np.linalg.norm(offsets - np.outer(axial, axis), axis=1)
    inner, outer = float(radial.min()), float(radial.max())
    if (inner <= 0 or outer - inner <= GEOMETRY_EPSILON_M or
            axial.max() - axial.min() <= 4 * outer or
            np.max(np.minimum(abs(radial - inner), abs(radial - outer))) > 0.0001):
        return None
    direction = end - start
    origin = start - centre
    normal_origin = origin - axis * float(origin @ axis)
    normal_direction = direction - axis * float(direction @ axis)
    a = float(normal_direction @ normal_direction)
    if a <= 1e-12:
        return None
    wall_radius = (inner + outer) / 2
    b = 2 * float(normal_origin @ normal_direction)
    c = float(normal_origin @ normal_origin) - wall_radius * wall_radius
    discriminant = b * b - 4 * a * c
    if discriminant < 0:
        return None
    points = []
    for t in ((-b - np.sqrt(discriminant)) / (2 * a),
              (-b + np.sqrt(discriminant)) / (2 * a)):
        if GEOMETRY_EPSILON_M < t < 1 - GEOMETRY_EPSILON_M:
            point = start + t * direction
            station = float((point - centre) @ axis)
            if axial.min() + GEOMETRY_EPSILON_M < station < axial.max() - GEOMETRY_EPSILON_M:
                points.append(point)
    return max(points, key=lambda point: point[2]) if points else None


def _rod_axis_endpoints(generated, metadata):
    """Read the exported rod axis; absent endpoint evidence is not a rod midspan."""
    if metadata.get("Start_m") and metadata.get("End_m"):
        try:
            return (np.asarray(json.loads(metadata["Start_m"]), dtype=float),
                    np.asarray(json.loads(metadata["End_m"]), dtype=float))
        except (ValueError, TypeError):
            return None
    return None


def _is_intended_rod_endpoint(generated, source, source_shape) -> bool:
    """Exclude only a rod that stops at its recorded slab/beam's first surface."""
    metadata = ifcopenshell.util.element.get_psets(generated).get("Pset_UC1SupportStudy", {})
    if metadata.get("PartRole") not in {"Preview hanger rod", "Rod", "Hanger"}:
        return False
    host_guid = (metadata.get("HostCandidateGUID") or metadata.get("HostGUID") or
                 metadata.get("IntendedSubstrateGUID"))
    if host_guid != source.GlobalId or source.is_a() not in {"IfcSlab", "IfcBeam"}:
        return False
    endpoints = _rod_axis_endpoints(generated, metadata)
    if endpoints is None:
        return False
    start, end = endpoints
    if (start.shape != (3,) or end.shape != (3,) or
            not np.all(np.isfinite(start)) or not np.all(np.isfinite(end)) or
            np.linalg.norm(end[:2] - start[:2]) > GEOMETRY_EPSILON_M or end[2] <= start[2]):
        return False
    vertices = np.asarray(source_shape.geometry.verts, dtype=float).reshape(-1, 3)
    faces = np.asarray(source_shape.geometry.faces, dtype=int).reshape(-1, 3)
    if (not len(vertices) or not len(faces) or not np.all(np.isfinite(vertices)) or
            start[2] >= float(vertices[:, 2].min()) - GEOMETRY_EPSILON_M):
        return False
    triangles = vertices[faces]
    hit_distance = float(np.min(ray_up_hits(start, triangles[:, 0], triangles[:, 1], triangles[:, 2])))
    return bool(np.isfinite(hit_distance) and
                abs(hit_distance - (end[2] - start[2])) <= GEOMETRY_EPSILON_M)


def _rod_midspan_intersection(generated, source_shape, clash) -> bool:
    """Keep measured clashes along a rod, excluding only its end caps."""
    metadata = ifcopenshell.util.element.get_psets(generated).get("Pset_UC1SupportStudy", {})
    if metadata.get("PartRole") not in {"Preview hanger rod", "Rod", "Hanger"}:
        return False
    endpoints = _rod_axis_endpoints(generated, metadata)
    if endpoints is None:
        return False
    start, end = endpoints
    if (start.shape != (3,) or end.shape != (3,) or
            not np.all(np.isfinite(start)) or not np.all(np.isfinite(end))):
        return False
    length = float(np.linalg.norm(end - start))
    # Only the end-cap tolerance is excluded; a side clash near either end counts.
    end_zone = GEOMETRY_EPSILON_M
    if length <= 2 * end_zone:
        return False
    direction = (end - start) / length
    source_vertices = np.asarray(source_shape.geometry.verts, dtype=float).reshape(-1, 3)
    if not len(source_vertices) or not np.all(np.isfinite(source_vertices)):
        return False
    source_stations = (source_vertices - start) @ direction
    if source_stations.max() <= end_zone or source_stations.min() >= length - end_zone:
        return False
    witnesses = np.asarray((clash.p1, clash.p2), dtype=float).reshape(2, 3)
    if not np.all(np.isfinite(witnesses)):
        return False
    witness_stations = (witnesses - start) @ direction
    return bool(witness_stations.max() > end_zone and witness_stations.min() < length - end_zone)


def _ordered_pair(clash, generated_by_guid: dict, source_by_guid: dict):
    """IfcOpenShell may return a clash pair in either order."""
    a = ifcopenshell.entity_instance(clash.a)
    b = ifcopenshell.entity_instance(clash.b)
    if a.GlobalId in generated_by_guid and b.GlobalId in source_by_guid:
        return generated_by_guid[a.GlobalId], source_by_guid[b.GlobalId]
    if b.GlobalId in generated_by_guid and a.GlobalId in source_by_guid:
        return generated_by_guid[b.GlobalId], source_by_guid[a.GlobalId]
    return None


def _item_bounds(items):
    """Bound supported IFC solids directly in project units."""
    point_sets = []
    for item in items:
        if item.is_a("IfcPolygonalFaceSet") or item.is_a("IfcTriangulatedFaceSet"):
            points = np.asarray(item.Coordinates.CoordList, dtype=float)
            if points.ndim != 2 or points.shape[1] != 3 or not len(points):
                return None
        elif item.is_a("IfcExtrudedAreaSolid"):
            profile = item.SweptArea
            if profile.is_a("IfcCircleProfileDef"):
                radius = float(profile.Radius)
                lo, hi = np.array([-radius, -radius]), np.array([radius, radius])
            elif profile.is_a("IfcRectangleProfileDef"):
                half = np.array([float(profile.XDim), float(profile.YDim)]) / 2
                lo, hi = -half, half
            elif profile.is_a("IfcArbitraryClosedProfileDef"):
                curve = profile.OuterCurve
                if not curve.is_a("IfcIndexedPolyCurve"):
                    return None
                xy = np.asarray(curve.Points.CoordList, dtype=float)
                if xy.ndim != 2 or xy.shape[1] != 2 or not len(xy):
                    return None
                lo, hi = xy.min(axis=0), xy.max(axis=0)
                for segment in curve.Segments or ():
                    if segment.is_a("IfcLineIndex"):
                        continue
                    if not segment.is_a("IfcArcIndex"):
                        return None
                    try:
                        indices = np.asarray(segment[0], dtype=int)
                        if np.any(indices < 1) or np.any(indices > len(xy)):
                            return None
                        a, b, c = xy[indices - 1]
                        matrix = 2 * np.stack((b - a, c - a))
                        values = np.array([b @ b - a @ a, c @ c - a @ a])
                        centre = np.linalg.solve(matrix, values)
                    except (ValueError, IndexError, np.linalg.LinAlgError):
                        return None
                    radius = float(np.linalg.norm(a - centre))
                    if not np.isfinite(radius):
                        return None
                    lo = np.minimum(lo, centre - radius)
                    hi = np.maximum(hi, centre + radius)
            else:
                return None
            direction = np.asarray(item.ExtrudedDirection.DirectionRatios, dtype=float)
            length = np.linalg.norm(direction)
            if length <= 0:
                return None
            base = np.array([[x, y, 0.] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])])
            if getattr(profile, "Position", None) is not None:
                profile_position = ifcopenshell.util.placement.get_axis2placement(profile.Position)
                base = base @ profile_position[:3, :3].T + profile_position[:3, 3]
            points = np.concatenate((base, base + direction / length * float(item.Depth)))
            position = ifcopenshell.util.placement.get_axis2placement(item.Position)
            points = points @ position[:3, :3].T + position[:3, 3]
        else:
            return None
        if not np.all(np.isfinite(points)):
            return None
        point_sets.append(points)
    if not point_sets:
        return None
    points = np.concatenate(point_sets)
    return points.min(axis=0), points.max(axis=0)


def _representation_bounds(mapping):
    return _item_bounds(mapping.MappedRepresentation.Items)


def _mapped_bounds(product, unit_scale: float, map_bounds: dict[int, tuple | None]):
    """Conservative world AABB from mapped or direct IFC geometry before tessellation.

    Supported IFC profiles and face coordinates are read without tessellation.
    If an element uses another representation or a transform cannot be read,
    return None so it remains a candidate for the exact geometry pass.
    """
    try:
        placement = ifcopenshell.util.placement.get_local_placement(product.ObjectPlacement)
        bounds = []
        for representation in product.Representation.Representations:
            if representation.RepresentationType == "MappedRepresentation":
                for item in representation.Items:
                    if not item.is_a("IfcMappedItem"):
                        return None
                    mapping = item.MappingSource
                    key = mapping.id()
                    if key not in map_bounds:
                        try:
                            map_bounds[key] = _representation_bounds(mapping)
                        except (RuntimeError, ValueError, TypeError, AttributeError):
                            map_bounds[key] = None
                    local = map_bounds[key]
                    if local is None:
                        return None
                    lo, hi = local
                    corners = np.array([[x, y, z] for x in (lo[0], hi[0])
                                        for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                    transform = placement @ ifcopenshell.util.placement.get_mappeditem_transformation(item)
                    world = (corners @ transform[:3, :3].T + transform[:3, 3]) * unit_scale
                    bounds.append((world.min(axis=0), world.max(axis=0)))
            else:
                local = _item_bounds(representation.Items)
                if local is None:
                    return None
                lo, hi = local
                corners = np.array([[x, y, z] for x in (lo[0], hi[0])
                                    for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                world = (corners @ placement[:3, :3].T + placement[:3, 3]) * unit_scale
                bounds.append((world.min(axis=0), world.max(axis=0)))
        if not bounds:
            return None
        return np.min([row[0] for row in bounds], axis=0), np.max([row[1] for row in bounds], axis=0)
    except (RuntimeError, ValueError, TypeError, AttributeError, IndexError):
        return None


def check_collisions(study_ifc: bytes, source_paths: list[Path],
                     progress: Callable[[str], None] | None = None) -> dict:
    """Report only measured penetrations or crossing surfaces, never proximity."""
    study = ifcopenshell.file.from_string(study_ifc.decode("utf-8"))
    study_connections = _explicit_connection_pairs(study)
    study_assemblies = _assembly_memberships(study)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    tree = ifcopenshell.geom.tree()
    announce = progress or (lambda _message: None)
    generated = []
    generated_shapes = {}
    missing = []
    generated_bounds = []
    rod_count = 0
    rod_geometry_missing = 0
    for product in _represented(study):
        metadata = ifcopenshell.util.element.get_psets(product).get("Pset_UC1SupportStudy", {})
        is_rod = metadata.get("PartRole") in {"Preview hanger rod", "Rod", "Hanger"}
        shape = _shape(settings, product)
        if shape is None:
            missing.append({"guid": product.GlobalId, "model": "study", "reason": "Geometry unavailable"})
            if is_rod:
                rod_geometry_missing += 1
            continue
        tree.add_element(shape)
        generated.append(product)
        generated_shapes[product.GlobalId] = shape
        if is_rod:
            rod_count += 1
        vertices = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
        if is_rod and len(vertices):
            generated_bounds.append((vertices.min(axis=0), vertices.max(axis=0)))
    if generated_bounds:
        support_los = np.stack([row[0] for row in generated_bounds])
        support_his = np.stack([row[1] for row in generated_bounds])
        search_lo = support_los.min(axis=0)
        search_hi = support_his.max(axis=0)
    else:
        search_lo = search_hi = None
    if rod_count == 0:
        announce("No represented rods in the generated study IFC; source collision screening skipped")
        source_paths = []
    source_count = 0
    total_represented = 0
    broadphase_skipped = 0
    unbounded_candidates = 0
    by_model = {}
    shapes_by_model = {}
    connections_by_model = {}
    assemblies_by_model = {}
    for path in source_paths:
        announce(f"Opening {path.name} for collision screening")
        file = ifcopenshell.open(str(path))
        connections_by_model[path.name] = study_connections | _explicit_connection_pairs(file)
        assemblies_by_model[path.name] = _assembly_memberships(file)
        unit_scale = ifcopenshell.util.unit.calculate_unit_scale(file)
        map_bounds: dict[int, tuple | None] = {}
        products = []
        source_shapes = {}
        represented = _represented(file)
        total_represented += len(represented)
        candidates = []
        for index, product in enumerate(represented, 1):
            if index % 1000 == 0:
                announce(f"Screened {index}/{len(represented)} IFC elements in {path.name}; "
                         f"{len(candidates)} candidates")
            if search_lo is None:
                broadphase_skipped += 1
                continue
            bounds = _mapped_bounds(product, unit_scale, map_bounds)
            if bounds is None:
                unbounded_candidates += 1
            elif np.any(bounds[1] < search_lo) or np.any(bounds[0] > search_hi):
                broadphase_skipped += 1
                continue
            elif not np.any(np.all(bounds[1] >= support_los, axis=1) &
                            np.all(bounds[0] <= support_his, axis=1)):
                broadphase_skipped += 1
                continue
            candidates.append(product)
        announce(f"Checking {len(candidates)} nearby elements in {path.name}")
        for index, product in enumerate(candidates, 1):
            shape = _shape(settings, product)
            if shape is None:
                missing.append({"guid": product.GlobalId, "model": path.name, "reason": "Geometry unavailable"})
                continue
            tree.add_element(shape)
            source_count += 1
            products.append(product)
            source_shapes[product.GlobalId] = shape
            if index % 100 == 0:
                announce(f"Tessellated {index}/{len(candidates)} candidates in {path.name}")
        by_model[path.name] = products
        shapes_by_model[path.name] = source_shapes
    issues = []
    excluded_intended_connections = []
    excluded_same_assembly = []
    excluded_hollow_openings = []
    excluded_rod_endpoints = []
    excluded_non_rod_pairs = []
    unconfirmed_surface_pairs = set()
    seen = set()
    contacts_without_proven_penetration = 0
    generated_by_guid = {product.GlobalId: product for product in generated}
    for model, targets in by_model.items():
        source_by_guid = {product.GlobalId: product for product in targets}
        confirmed = {}
        for clash in tree.clash_intersection_many(generated, targets, tolerance=0.0, check_all=True):
            pair = _ordered_pair(clash, generated_by_guid, source_by_guid)
            if pair is None:
                continue
            first, second = pair
            if tree.get_clash_type(clash.clash_type) in {"protrusion", "pierce"} and clash.distance > GEOMETRY_EPSILON_M:
                confirmed[(first.GlobalId, second.GlobalId)] = (clash, "PENETRATION")
        for clash in tree.clash_collision_many(generated, targets, allow_touching=False):
            pair = _ordered_pair(clash, generated_by_guid, source_by_guid)
            if pair is None:
                continue
            first, second = pair
            if (first.GlobalId, second.GlobalId) not in confirmed:
                unconfirmed_surface_pairs.add((first.GlobalId, model, second.GlobalId))
        for (first_guid, second_guid), (clash, classification) in confirmed.items():
            first, second = generated_by_guid[first_guid], source_by_guid[second_guid]
            generated_shape = generated_shapes[first_guid]
            source_shape = shapes_by_model[model][second_guid]
            if _inside_clamp_opening(first, generated_shape, source_shape):
                excluded_hollow_openings.append({"generated_guid": first_guid, "source_guid": second_guid,
                                                 "source_model": model,
                                                 "evidence": "Source mesh remains inside the measured round clamp opening"})
                continue
            if _is_intended_rod_endpoint(first, second, source_shape):
                excluded_rod_endpoints.append({"generated_guid": first_guid, "source_guid": second_guid,
                                               "source_model": model,
                                               "evidence": "Rod axis ends at the first IFC slab or beam surface above"})
                continue
            source_assemblies = assemblies_by_model[model]
            first_assemblies = (study_assemblies.get(first_guid, set()) |
                                source_assemblies.get(first_guid, set()))
            second_assemblies = (study_assemblies.get(second_guid, set()) |
                                 source_assemblies.get(second_guid, set()))
            shared_assemblies = sorted(first_assemblies & second_assemblies)
            if shared_assemblies:
                excluded_same_assembly.append({"generated_guid": first_guid, "source_guid": second_guid,
                                               "source_model": model, "assembly_guids": shared_assemblies,
                                               "evidence": "Both elements are explicitly aggregated under the same IfcElementAssembly"})
                continue
            metadata = ifcopenshell.util.element.get_psets(first).get("Pset_UC1SupportStudy", {})
            is_rod = metadata.get("PartRole") in {"Preview hanger rod", "Rod", "Hanger"}
            connection_reason = (None if is_rod else
                                 _expected_connection_reason(first, second, connections_by_model[model]))
            if connection_reason:
                excluded_intended_connections.append({"generated_guid": first_guid, "source_guid": second_guid,
                                                       "source_model": model, "evidence": connection_reason})
                continue
            if not _rod_midspan_intersection(first, source_shape, clash):
                record = {"generated_guid": first_guid, "source_guid": second_guid, "source_model": model}
                if is_rod:
                    excluded_rod_endpoints.append({**record, "evidence": "Clash is confined to a rod end cap"})
                else:
                    excluded_non_rod_pairs.append({**record, "evidence": "Generated part is not a rod"})
                continue
            key = (first_guid, model, second_guid)
            if key in seen:
                continue
            seen.add(key)
            if len(issues) % 5 == 0:
                announce(f"Rendering 3D BCF snapshot for collision {len(issues) + 1}")
            hollow_source = _has_hollow_extrusion(second)
            wall_point = (_circular_hollow_wall_point(first, source_shape) if hollow_source else None)
            clash_point = (wall_point if wall_point is not None else
                           (np.asarray(clash.p1, dtype=float) + np.asarray(clash.p2, dtype=float)) / 2)
            camera = issue_camera(generated_shape, source_shape, clash_point)
            snapshot = issue_snapshot(generated_shape, source_shape, camera)
            issues.append({"generated_guid": first.GlobalId, "generated_class": first.is_a(),
                           "generated_name": first.Name,
                           "source_guid": second.GlobalId, "source_class": second.is_a(),
                           "source_name": second.Name, "source_model": model,
                           "status": "REVIEW", "provenance": "DERIVED",
                           "classification": "HOLLOW_PROFILE_INTERSECTION" if hollow_source else classification,
                           "wall_contact_point_m": (Sourced(value=clash_point.tolist(),
                                                            provenance=Provenance.DERIVED,
                                                            origin="Rod axis crossing of measured hollow source wall",
                                                            unit="m").model_dump(mode="json")
                                                    if wall_point is not None else None),
                           "bcf_camera": {"position": camera["position"].tolist(),
                                          "direction": camera["direction"].tolist(),
                                          "up": camera["up"].tolist(), "scale": camera["scale"]},
                           "bcf_snapshot_base64": base64.b64encode(snapshot).decode("ascii"),
                           "penetration_m": (None if hollow_source else
                                             Sourced(value=float(clash.distance),
                                                     provenance=Provenance.DERIVED,
                                                     origin="IfcOpenShell intersection of generated and source IFC geometry",
                                                     unit="m").model_dump(mode="json")),
                           "reason": ("Rod axis crosses a measured circular hollow wall; IfcOpenShell's "
                                      "reported distance is not a reliable wall penetration depth" if wall_point is not None
                                      else "IfcOpenShell found a rod intersection with a hollow-profile element; "
                                      "its reported distance is not a reliable wall penetration depth" if hollow_source
                                      else "IfcOpenShell measured positive penetration away from the rod end caps")})
        for clash in tree.clash_clearance_many(generated, targets, clearance=0.0):
            pair = _ordered_pair(clash, generated_by_guid, source_by_guid)
            if pair is None:
                continue
            first, second = pair
            if ((first.GlobalId, second.GlobalId) not in confirmed and
                    not _expected_connection_reason(first, second, connections_by_model[model])):
                contacts_without_proven_penetration += 1
    return {"issues": issues, "generated_count": len(generated),
            "rod_count": rod_count, "rod_geometry_missing": rod_geometry_missing,
            "check_status": ("NO_RODS" if rod_count == 0 else
                             "INCOMPLETE_ROD_GEOMETRY" if rod_geometry_missing else "CHECKED"),
            "source_count": source_count, "total_represented": total_represented,
            "broadphase_skipped": broadphase_skipped,
            "unbounded_candidates": unbounded_candidates, "missing_geometry": missing,
            "contacts_without_proven_penetration": contacts_without_proven_penetration,
            "excluded_intended_connections": excluded_intended_connections,
            "excluded_same_assembly": excluded_same_assembly,
            "excluded_hollow_openings": excluded_hollow_openings,
            "excluded_rod_endpoints": excluded_rod_endpoints,
            "excluded_non_rod_pairs": excluded_non_rod_pairs,
            "unconfirmed_surface_intersections": len(unconfirmed_surface_pairs),
            "method": "IfcOpenShell world-coordinate intersection checks with zero clearance; "
                      "1 µm numerical tolerance for positive penetration and rod end caps; "
                      "hollow clamp openings screened separately; "
                      "surface-only crossings excluded from BCF without depth evidence",
            "comparison_scope": "Generated rods away from their end caps versus source IFC elements whose "
                                "measured bounds overlap a rod; unbounded source geometry remains a candidate; "
                                "no existing-versus-existing or non-rod BCF topics",
            "limitation": "Coplanar overlap and some non-manifold solids may escape intersection detection; "
                          "no issues does not establish clash-free placement",
            "coordinate_system": "IFC project world coordinates in metres; source models must be aligned"}


def bcf_bytes(report: dict) -> bytes:
    """Write a BCF 2.1 ZIP with one topic per demonstrated collision."""
    output = io.BytesIO()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        version = ET.Element("Version", VersionId="2.1")
        archive.writestr("bcf.version", ET.tostring(version, encoding="utf-8", xml_declaration=True))
        project = ET.Element("ProjectExtension")
        project_info = ET.SubElement(project, "Project", ProjectId=str(uuid.uuid4()))
        ET.SubElement(project_info, "Name").text = "UC1 support collision review"
        ET.SubElement(project, "ExtensionSchema").text = (
            "https://raw.githubusercontent.com/buildingSMART/BCF-XML/release_2_1/Schemas/extensions.xsd"
        )
        archive.writestr("project.bcfp", ET.tostring(project, encoding="utf-8", xml_declaration=True))
        for issue in report["issues"]:
            topic_id = str(uuid.uuid4())
            root = ET.Element("Markup")
            header = ET.SubElement(root, "Header")
            for filename in ("all.ifc", issue["source_model"]):
                model_file = ET.SubElement(header, "File", isExternal="true")
                ET.SubElement(model_file, "Filename").text = filename
            topic = ET.SubElement(root, "Topic", Guid=topic_id, TopicType="Issue", TopicStatus="Open")
            ET.SubElement(topic, "Title").text = (f"Review {issue['generated_class']} / {issue['source_class']} "
                                                   f"{issue['classification'].lower().replace('_', ' ')}")
            ET.SubElement(topic, "CreationDate").text = stamp
            ET.SubElement(topic, "CreationAuthor").text = "UC1 deterministic collision service"
            ET.SubElement(topic, "Description").text = (
                f"{issue['reason']}. Generated {issue['generated_guid']}; "
                f"source {issue['source_guid']} in {issue['source_model']}. "
                "Confirm whether the represented overlap is an intended construction detail."
            )
            viewpoint_id = str(uuid.uuid4())
            generated = f"{issue['generated_class']} (GUID {issue['generated_guid']})"
            source = f"{issue['source_class']} (GUID {issue['source_guid']})"
            relation = ("penetrates" if issue["classification"] == "PENETRATION" else
                        "intersects the surface of")
            comment = ET.SubElement(root, "Comment", Guid=str(uuid.uuid4()))
            ET.SubElement(comment, "Date").text = stamp
            ET.SubElement(comment, "Author").text = "UC1 deterministic collision service"
            ET.SubElement(comment, "Comment").text = (
                f"Generated {generated} {relation} existing {source} "
                f"in {issue['source_model']}. {issue['reason']}."
            )
            ET.SubElement(comment, "Viewpoint", Guid=viewpoint_id)
            viewpoints = ET.SubElement(root, "Viewpoints", Guid=viewpoint_id)
            ET.SubElement(viewpoints, "Viewpoint").text = "viewpoint.bcfv"
            ET.SubElement(viewpoints, "Snapshot").text = "snapshot.png"
            view = ET.Element("VisualizationInfo", Guid=viewpoint_id)
            components = ET.SubElement(view, "Components")
            selection = ET.SubElement(components, "Selection")
            for guid in (issue["generated_guid"], issue["source_guid"]):
                ET.SubElement(selection, "Component", IfcGuid=guid)
            visibility = ET.SubElement(components, "Visibility", DefaultVisibility="false")
            exceptions = ET.SubElement(visibility, "Exceptions")
            for guid in (issue["generated_guid"], issue["source_guid"]):
                ET.SubElement(exceptions, "Component", IfcGuid=guid)
            coloring = ET.SubElement(components, "Coloring")
            for guid, color in ((issue["generated_guid"], "EB5A1E"),
                                (issue["source_guid"], "3273BE")):
                ET.SubElement(ET.SubElement(coloring, "Color", Color=color), "Component", IfcGuid=guid)
            camera = issue["bcf_camera"]
            orthogonal = ET.SubElement(view, "OrthogonalCamera")
            for tag, coordinates in (("CameraViewPoint", camera["position"]),
                                     ("CameraDirection", camera["direction"]),
                                     ("CameraUpVector", camera["up"])):
                element = ET.SubElement(orthogonal, tag)
                for axis, value in zip("XYZ", coordinates):
                    ET.SubElement(element, axis).text = repr(float(value))
            ET.SubElement(orthogonal, "ViewToWorldScale").text = repr(float(camera["scale"]))
            prefix = f"{topic_id}/"
            archive.writestr(prefix + "markup.bcf", ET.tostring(root, encoding="utf-8", xml_declaration=True))
            archive.writestr(prefix + "viewpoint.bcfv", ET.tostring(view, encoding="utf-8", xml_declaration=True))
            archive.writestr(prefix + "snapshot.png", base64.b64decode(issue["bcf_snapshot_base64"]))
    return output.getvalue()
