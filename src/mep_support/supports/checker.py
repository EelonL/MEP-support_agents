"""Conservative IFC ventilation support constructability entry point.

R01–R06 follow iv_kannakkeiden_rakennettavuustarkastus.md. Missing design
evidence stays REVIEW; mesh bounding boxes only prove separation, never clash.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom

from ..provenance import Provenance, Sourced
from .context import inspect_optional_models
from .identify import SupportCandidate, identify_duct_supports
from .identify import _mesh, _SUBSTRATE_CLASSES
from .load_path import trace_r03


def _check(rule: str, status: str, reason: str, *, measured_mm=None, required_mm=None, location=None,
           measured_source: Sourced[float] | None = None) -> dict:
    row = {"rule_id": rule, "status": status, "measured_mm": measured_mm,
           "required_mm": required_mm, "location": location, "reason": reason}
    if measured_mm is not None:
        row["measured_source"] = (measured_source or Sourced(value=measured_mm, provenance=Provenance.DERIVED,
                                           origin="IFC world-coordinate tessellation", unit="mm")).model_dump(mode="json")
    if required_mm is not None:
        row["required_source"] = Sourced(value=required_mm, provenance=Provenance.RULE,
                                           origin="iv_kannakkeiden_rakennettavuustarkastus.md R01; project default",
                                           unit="mm").model_dump(mode="json")
    return row


def _bounds(mesh) -> tuple[tuple[float, ...], tuple[float, ...]]:
    xyz = mesh.value["vertices_m"]
    return tuple(min(xyz[i::3]) for i in range(3)), tuple(max(xyz[i::3]) for i in range(3))


def _rectangular_bounds(mesh):
    """Only certify an axis-aligned, closed rectangular solid, without a tolerance."""
    xyz = mesh.value["vertices_m"]
    vertices = [tuple(xyz[i:i + 3]) for i in range(0, len(xyz), 3)]
    axes = [set(vertex[i] for vertex in vertices) for i in range(3)]
    if any(len(axis) != 2 for axis in axes):
        return None
    corners = {(x, y, z) for x in axes[0] for y in axes[1] for z in axes[2]}
    if set(vertices) != corners:
        return None
    planes = set()
    areas = {}
    faces = mesh.value["triangles"]
    for i in range(0, len(faces), 3):
        triangle = [vertices[index] for index in faces[i:i + 3]]
        flat = [(axis, triangle[0][axis]) for axis in range(3)
                if len({vertex[axis] for vertex in triangle}) == 1]
        if len(flat) != 1 or len(set(triangle)) != 3:
            return None
        plane = flat[0]
        planes.add(plane)
        other = [axis for axis in range(3) if axis != plane[0]]
        u, v = other
        p, q, r = triangle
        twice_area = abs((Fraction(q[u]) - Fraction(p[u])) * (Fraction(r[v]) - Fraction(p[v])) -
                         (Fraction(q[v]) - Fraction(p[v])) * (Fraction(r[u]) - Fraction(p[u])))
        areas[plane] = areas.get(plane, 0) + twice_area / 2
    if planes != {(axis, value) for axis in range(3) for value in axes[axis]}:
        return None
    for (axis, _), area in areas.items():
        other = [i for i in range(3) if i != axis]
        expected = (Fraction(max(axes[other[0]])) - Fraction(min(axes[other[0]]))) * (
            Fraction(max(axes[other[1]])) - Fraction(min(axes[other[1]])))
        if area != expected:
            return None
    return tuple(min(axis) for axis in axes), tuple(max(axis) for axis in axes)


def _insulation(duct):
    """Return explicitly related insulation coverings; no covering is unknown."""
    covers = []
    for relation in getattr(duct, "HasCoverings", ()) or ():
        for cover in getattr(relation, "RelatedCoverings", ()) or ():
            if cover.is_a("IfcCovering") and getattr(cover, "PredefinedType", None) == "INSULATION":
                covers.append(cover)
    return covers


def _r01(candidate: SupportCandidate, products: dict[str, object], settings,
         rectangular_cache: dict[str, tuple | None] | None = None) -> dict:
    required = 50
    if rectangular_cache is None:
        rectangular_cache = {}
    def rectangular(product):
        guid = product.GlobalId
        if guid not in rectangular_cache:
            mesh = _mesh(product, settings)
            rectangular_cache[guid] = _rectangular_bounds(mesh) if mesh else None
        return rectangular_cache[guid]
    duct = products.get(candidate.duct_id)
    if duct is None:
        return _check("R01", "REVIEW", "Supported duct connection is unresolved", required_mm=required)
    duct_box = rectangular(duct)
    if duct_box is None:
        return _check("R01", "REVIEW", "Duct top surface cannot be measured with the certified rectangular geometry method",
                      required_mm=required, location=candidate.duct_id)
    covers = _insulation(duct)
    covering_box = None
    if covers:
        # Multiple or partial coverings need a separate surface/coverage calculation.
        if len(covers) == 1:
            covering_box = rectangular(covers[0])
        if covering_box is None:
            return _check("R01", "REVIEW", "Insulation geometry or coverage cannot be verified",
                          required_mm=required, location=candidate.duct_id)
        dlo, dhi = duct_box
        clo, chi = covering_box
        if not (all(clo[i] <= dlo[i] and chi[i] >= dhi[i] for i in (0, 1)) and
                clo[2] <= dhi[2] <= chi[2]):
            return _check("R01", "REVIEW", "Insulation does not demonstrably cover the duct top",
                          required_mm=required, location=candidate.duct_id)
    surface = covering_box or duct_box
    lo, hi = surface
    measurements = []
    unverified_hosts = []
    for guid, product in products.items():
        if guid in {candidate.duct_id, *(c.GlobalId for c in covers)} or not any(product.is_a(cls) for cls in _SUBSTRATE_CLASSES):
            continue
        host = rectangular(product)
        if host is None:
            unverified_hosts.append(guid)
            continue
        host_lo, host_hi = host
        if (all(max(lo[i], host_lo[i]) < min(hi[i], host_hi[i]) for i in (0, 1)) and
                host_hi[2] > hi[2]):
            measurements.append((host_lo[2] - hi[2], guid))
    if not measurements:
        return _check("R01", "REVIEW", "No measurable overhead structural surface covers the duct footprint",
                      required_mm=required, location=candidate.duct_id)
    gap_m, host_id = min(measurements)
    gap_mm = gap_m * 1000
    location = f"{candidate.duct_id} / {host_id}"
    if gap_mm < required:
        return _check("R01", "FAIL", "Measured overhead gap is below the project default",
                      measured_mm=gap_mm, required_mm=required, location=location)
    if not covers:
        return _check("R01", "REVIEW", "Bare duct gap measured; insulation state is not documented",
                      measured_mm=gap_mm, required_mm=required, location=location)
    if unverified_hosts:
        return _check("R01", "REVIEW", "Other structural surfaces could not be verified: " + ", ".join(sorted(unverified_hosts)),
                      measured_mm=gap_mm, required_mm=required, location=location)
    return _check("R01", "PASS", "Insulation outer surface and overhead structure have a verified rectangular gap",
                  measured_mm=gap_mm, required_mm=required, location=location)


def _r02(candidate: SupportCandidate, elements: list, occupied: set[str], external_hits: list[str],
         bounds_cache: dict[str, tuple | None], settings) -> dict:
    location = ", ".join(candidate.geometry_ids) or None
    if not candidate.geometry_ids:
        return _check("R02", "REVIEW", "Support geometry is missing", location=location)
    if candidate.candidate_component_ids:
        return _check("R02", "REVIEW", "Unresolved component grouping: " + ", ".join(candidate.candidate_component_ids), location=location)
    if any(reason.startswith("Component geometry missing") for reason in candidate.review_reasons):
        return _check("R02", "REVIEW", "Not all support parts have geometry", location=location)
    obstacles = []
    missing = []
    component_bounds = [_bounds(mesh) for mesh in candidate.geometry.values()]
    for product in elements:
        guid = getattr(product, "GlobalId", None)
        if not guid or guid in occupied or guid == candidate.duct_id:
            continue
        if guid not in bounds_cache:
            mesh = _mesh(product, settings)
            bounds_cache[guid] = _bounds(mesh) if mesh is not None else None
        box = bounds_cache[guid]
        if box is None:
            missing.append(guid)
            continue
        if any(all(lo[i] <= box[1][i] and box[0][i] <= hi[i] for i in range(3))
               for lo, hi in component_bounds):
            obstacles.append(guid)
    obstacles.extend(external_hits)
    if obstacles:
        return _check("R02", "REVIEW", "Potential contacts require exact clash and intentional-contact evidence: " +
                      ", ".join(sorted(set(obstacles))), location=location)
    if missing:
        return _check("R02", "REVIEW", "Obstacle geometry could not be verified: " +
                      ", ".join(sorted(set(missing))), location=location)
    if candidate.duct_id is None or not candidate.substrate_ids:
        return _check("R02", "REVIEW", "Supported duct or fixing substrate connection is unresolved",
                      location=location)
    if candidate.study and (candidate.assembly_completeness != "COMPLETE" or
                            "ASSUMPTION" in (candidate.geometry_provenance or "")):
        return _check("R02", "REVIEW", "Only schematic candidate geometry was screened; missing or assumed parts prevent collision clearance",
                      location=location)
    return _check("R02", "PASS", "All represented products are separated from the complete support geometry by their bounding boxes",
                  location=location)


def _proposed_spacing(candidates: list[SupportCandidate]) -> dict[str, Sourced[float]]:
    groups: dict[tuple[str, str], list[SupportCandidate]] = {}
    for candidate in candidates:
        if candidate.study and candidate.source_duct_guid and candidate.source_element_uid and candidate.station:
            groups.setdefault((candidate.source_duct_guid, candidate.source_element_uid), []).append(candidate)
    spacing = {}
    for group in groups.values():
        group.sort(key=lambda candidate: candidate.station.value)
        for left, right in zip(group, group[1:]):
            gap = round((right.station.value - left.station.value) * 1000, 3)
            if gap <= 0:
                continue
            for candidate in (left, right):
                if candidate.support_id not in spacing or gap > spacing[candidate.support_id].value:
                    spacing[candidate.support_id] = Sourced(
                        value=gap, provenance=Provenance.ASSUMPTION, unit="mm",
                        origin="Adjacent Pset_UC1SupportStudy.Station_m values; candidate layout uses assumed spacing/offset")
    return spacing


def _r04(candidate: SupportCandidate, spacing: Sourced[float] | None) -> dict:
    if spacing is None:
        return _check("R04", "REVIEW", "Proposed adjacent spacing or applicable product/project guidance is unavailable")
    return _check("R04", "REVIEW", "Proposed adjacent spacing measured; applicable product/project guidance and additional support needs are unverified",
                  measured_mm=spacing.value, location=candidate.support_id, measured_source=spacing)


def check_duct_supports(source: str | Path | ifcopenshell.file, *, source_hvac: str | Path | None = None,
                        structural: str | Path | None = None,
                        progress: Callable[[str], None] | None = None) -> dict:
    """Inspect one IFC and return the stable supports/checks JSON structure."""
    file = source if isinstance(source, ifcopenshell.file) else ifcopenshell.open(str(source))
    if progress is not None:
        progress("Identifying exported supports for R01–R06 checks")
    candidates = identify_duct_supports(file)
    if progress is not None:
        progress(f"Checking source and structural evidence for {len(candidates)} supports")
    alignment, potential_hosts, external_clashes, external_hosts = inspect_optional_models(
        file, candidates, source_hvac=source_hvac, structural=structural)
    proposed_spacing = _proposed_spacing(candidates)
    products = {product.GlobalId: product for product in file.by_type("IfcProduct")
                if getattr(product, "GlobalId", None)}
    if alignment["structural"]["status"] in ("ALIGNED", "LIKELY_ALIGNED"):
        products.update({product.GlobalId: product for product in external_hosts})
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    rectangular_cache: dict[str, tuple | None] = {}
    connections = {frozenset((rel.RelatingElement.GlobalId, rel.RelatedElement.GlobalId))
                   for rel in file.by_type("IfcRelConnectsElements")}
    elements = [product for product in file.by_type("IfcProduct") if product.is_a("IfcElement")]
    # Identification has already tessellated represented support parts. Reuse
    # those world-coordinate meshes when R02 screens other support assemblies.
    r02_bounds: dict[str, tuple | None] = {
        guid: _bounds(mesh)
        for candidate in candidates for guid, mesh in candidate.geometry.items()
    }
    rows = []
    for index, candidate in enumerate(candidates, 1):
        if progress is not None:
            progress(f"Checking R01–R06: support {index}/{len(candidates)}")
        occupied = {candidate.support_id, *candidate.component_ids}
        r03, r03_detail = trace_r03(candidate, file, products, potential_hosts[candidate.support_id], connections)
        checks = [
            _r01(candidate, products, settings, rectangular_cache),
            _r02(candidate, elements, occupied, external_clashes[candidate.support_id],
                 r02_bounds, settings),
            r03,
            _r04(candidate, proposed_spacing.get(candidate.support_id)),
            _check("R05", "REVIEW", "Service access and installation sequence are not verified"),
            _check("R06", "REVIEW", "Project load, fire, acoustic, and vibration requirements are unavailable"),
        ]
        if candidate.review_reasons:
            for check in checks:
                if check["status"] == "REVIEW":
                    check["reason"] += "; " + "; ".join(candidate.review_reasons)
        statuses = {check["status"] for check in checks}
        overall = "FAIL" if "FAIL" in statuses else "REVIEW" if "REVIEW" in statuses else "PASS"
        action = (r03_detail["suggested_action"] if overall in ("FAIL", "REVIEW") else None)
        if any(check["rule_id"] == "R01" and check["status"] == "FAIL" for check in checks):
            action = "Correct the verified clearance failure; " + (action or "")
        rows.append({"support_id": candidate.support_id, "component_ids": list(candidate.component_ids),
                     "candidate_component_ids": list(candidate.candidate_component_ids),
                     "duct_id": candidate.duct_id, "candidate_duct_ids": list(candidate.candidate_duct_ids),
                     "substrate_ids": list(candidate.substrate_ids),
                     "candidate_substrate_ids": list(candidate.candidate_substrate_ids),
                     "potential_substrate_ids": potential_hosts[candidate.support_id],
                     "potential_substrate_source": Sourced(
                         value=potential_hosts[candidate.support_id], provenance=Provenance.DERIVED,
                         origin="Aligned structural IFC world-mesh bounding-box overhead screen").model_dump(mode="json")
                     if potential_hosts[candidate.support_id] else None,
                     "nearby_clash_candidate_ids": external_clashes[candidate.support_id],
                     "nearby_clash_candidate_source": Sourced(
                         value=external_clashes[candidate.support_id], provenance=Provenance.DERIVED,
                         origin="Aligned source/structural IFC world-mesh bounding-box screen").model_dump(mode="json")
                     if external_clashes[candidate.support_id] else None,
                     "candidate_kind": "STUDY_CANDIDATE" if candidate.study else "IFC_IDENTIFIED_SUPPORT",
                     "design_status": candidate.design_status,
                     "assembly_completeness": candidate.assembly_completeness,
                     "candidate_status": candidate.candidate_status,
                     "host_search_scope": (str(structural) if alignment["structural"]["status"] in
                                           ("ALIGNED", "LIKELY_ALIGNED") else
                                           "Original study inputs not identified in this export")
                     if candidate.study else None,
                     "geometry_provenance": candidate.geometry_provenance,
                     "geometry_observations": {key: value.model_dump(mode="json")
                                               for key, value in candidate.geometry_observations.items()},
                     "source_duct_guid": candidate.source_duct_guid,
                     "source_duct_reference_source": Sourced(
                         value=candidate.source_duct_guid, provenance=Provenance.DERIVED,
                         origin="Pset_UC1SupportStudy.SourceDuctGUID references the original HVAC IFC"
                     ).model_dump(mode="json") if candidate.study and candidate.source_duct_guid else None,
                     "source_element_uid": candidate.source_element_uid,
                     "duct_association_source": Sourced(
                         value=candidate.duct_id, provenance=Provenance.DERIVED,
                         origin="Pset_UC1SupportStudy.SourceDuctGUID matched copied duct SourceGUID and SourceElementUID"
                     ).model_dump(mode="json") if candidate.study and candidate.duct_id else None,
                     "proposed_spacing_mm": proposed_spacing[candidate.support_id].model_dump(mode="json")
                     if candidate.support_id in proposed_spacing else None,
                     "overall_status": overall, "checks": checks,
                     "suggested_action": action})
    return {"supports": rows, "alignment": alignment}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Inspect ventilation duct supports in a local IFC")
    parser.add_argument("ifc", type=Path)
    parser.add_argument("--json", type=Path, dest="output")
    parser.add_argument("--source-hvac", type=Path, help="Optional original HVAC IFC for source and alignment checks")
    parser.add_argument("--structural", type=Path, help="Optional structural IFC; requires --source-hvac")
    args = parser.parse_args()
    result = check_duct_supports(args.ifc, source_hvac=args.source_hvac, structural=args.structural)
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
