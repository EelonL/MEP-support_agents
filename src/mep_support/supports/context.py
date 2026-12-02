"""Optional, read-only source-model evidence for an IFC support study."""

from __future__ import annotations

from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

from .identify import SupportCandidate, _mesh, _SUBSTRATE_CLASSES


def _same_vertices(a, b) -> bool:
    """Allow only IFC serialization noise (1 µm), not an engineering tolerance."""
    av = np.asarray(a.value["vertices_m"], float).reshape(-1, 3)
    bv = np.asarray(b.value["vertices_m"], float).reshape(-1, 3)
    if not len(av) or not len(bv):
        return False
    for left, right in ((av, bv), (bv, av)):
        for start in range(0, len(left), 128):
            distance = np.sum((left[start:start + 128, None, :] - right[None, :, :]) ** 2, axis=2)
            if np.any(np.min(distance, axis=1) > 1e-12):
                return False
    return True


def _placements(file):
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    values = []
    for cls in ("IfcSite", "IfcBuilding"):
        entities = file.by_type(cls)
        if len(entities) != 1 or entities[0].ObjectPlacement is None:
            return None
        matrix = np.array(ifcopenshell.util.placement.get_local_placement(entities[0].ObjectPlacement))
        matrix[:3, 3] *= scale
        values.append(matrix)
    return values


def _storeys(file):
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    return {(entity.Name, float(entity.Elevation) * scale) for entity in file.by_type("IfcBuildingStorey")
            if entity.Name and entity.Elevation is not None}


def _structural_alignment(hvac, structural) -> dict:
    ha, sa = _placements(hvac), _placements(structural)
    if ha is None or sa is None or not all(np.allclose(a, b, rtol=0, atol=1e-12) for a, b in zip(ha, sa)):
        return {"status": "UNVERIFIED", "reason": "Site/building placements are missing or differ"}
    shared = _storeys(hvac) & _storeys(structural)
    if not shared:
        return {"status": "UNVERIFIED", "reason": "No identical named storey elevation is shared"}
    hm, sm = hvac.by_type("IfcMapConversion"), structural.by_type("IfcMapConversion")
    if bool(hm) != bool(sm) or (hm and [tuple(x) for x in hm] != [tuple(x) for x in sm]):
        return {"status": "UNVERIFIED", "reason": "Map conversion metadata differs"}
    return {"status": "ALIGNED" if hm else "LIKELY_ALIGNED",
            "reason": "Matching site/building placements (1e-12 numerical comparison) and named storey elevations; no transformation applied",
            "shared_storeys": len(shared)}


def inspect_optional_models(study_file, candidates: list[SupportCandidate], *,
                            source_hvac: str | Path | None = None,
                            structural: str | Path | None = None) -> tuple[dict, dict[str, list[str]], dict[str, list[str]], list]:
    """Verify source copy and structural coordinates before reporting possible hosts."""
    report = {"source_hvac": {"status": "NOT_PROVIDED"}, "structural": {"status": "NOT_PROVIDED"}}
    potential: dict[str, list[str]] = {candidate.support_id: [] for candidate in candidates}
    clashes: dict[str, list[str]] = {candidate.support_id: [] for candidate in candidates}
    if source_hvac is None:
        if structural is not None:
            report["structural"] = {"status": "UNVERIFIED", "reason": "Source HVAC model is required for alignment"}
        return report, potential, clashes, []
    # A support-only study has no copied duct to compare with the source IFC.
    # Opening a large source model cannot change that result.
    source_keys = {(candidate.source_duct_guid, candidate.duct_id)
                   for candidate in candidates if candidate.study and candidate.duct_id}
    if not source_keys:
        report["source_hvac"] = {
            "status": "UNVERIFIED", "input": str(source_hvac), "matched_ducts": 0,
            "checked_ducts": 0,
            "reason": "Support-only IFC has no copied duct mesh for alignment verification",
        }
        if structural is not None:
            report["structural"] = {"status": "UNVERIFIED", "reason": "Source HVAC match is required first"}
        return report, potential, clashes, []
    hvac = ifcopenshell.open(str(source_hvac))
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    source_checks = {}
    for candidate in candidates:
        if not candidate.study or not candidate.duct_id:
            continue
        key = (candidate.source_duct_guid, candidate.duct_id)
        if key in source_checks:
            continue
        prefix = (candidate.source_element_uid or "").rsplit(":", 1)
        if len(prefix) != 2 or not prefix[0] or prefix[1] != candidate.source_duct_guid:
            source_checks[key] = False
            continue
        source = hvac.by_guid(candidate.source_duct_guid) if candidate.source_duct_guid else None
        copied = study_file.by_guid(candidate.duct_id)
        source_mesh = _mesh(source, settings) if source is not None else None
        copy_mesh = _mesh(copied, settings) if copied is not None else None
        source_checks[key] = bool(source_mesh and copy_mesh and _same_vertices(source_mesh, copy_mesh))
    verified = bool(source_checks) and all(source_checks.values())
    report["source_hvac"] = {"status": "ALIGNED" if verified else "UNVERIFIED",
                             "input": str(source_hvac),
                             "matched_ducts": sum(source_checks.values()), "checked_ducts": len(source_checks),
                             "reason": "Source GUID, source UID, and copied world mesh agree" if verified else
                             "Support-only IFC has no copied duct mesh for alignment verification" if not source_checks else
                             "Source identity or copied world mesh could not be verified"}
    if verified:
        source_ids = {candidate.source_duct_guid for candidate in candidates if candidate.source_duct_guid}
        source_storeys = set()
        for guid in source_ids:
            entity = hvac.by_guid(guid)
            source_storeys.update(rel.RelatingStructure.id() for rel in getattr(entity, "ContainedInStructure", ()) or ())
        scoped = [product for product in hvac.by_type("IfcElement") if product.GlobalId not in source_ids and
                  product.Representation is not None and
                  any(rel.RelatingStructure.id() in source_storeys
                      for rel in getattr(product, "ContainedInStructure", ()) or ())]
        bounds = {}
        for candidate in candidates:
            if candidate.geometry:
                xyz = np.concatenate([np.asarray(mesh.value["vertices_m"]).reshape(-1, 3)
                                      for mesh in candidate.geometry.values()])
                bounds[candidate.support_id] = (xyz.min(axis=0), xyz.max(axis=0))
        checked = 0
        if scoped:
            iterator = ifcopenshell.geom.iterator(settings, hvac, 4, include=scoped)
            if iterator.initialize():
                while True:
                    shape = iterator.get()
                    product = hvac.by_id(shape.id)
                    coords = list(shape.geometry.verts)
                    if coords:
                        xyz = np.asarray(coords).reshape(-1, 3)
                        lo, hi = xyz.min(axis=0), xyz.max(axis=0)
                        for support_id, (slo, shi) in bounds.items():
                            if np.all(lo <= shi) and np.all(slo <= hi):
                                clashes[support_id].append(product.GlobalId)
                        checked += 1
                    if not iterator.next():
                        break
        report["source_hvac"]["clash_search_scope"] = "Represented IfcElement objects directly contained in the source duct storey; bounding boxes only"
        report["source_hvac"]["searched_elements"] = checked
        report["source_hvac"]["unverified_elements"] = len(scoped) - checked
    if structural is None:
        return report, potential, clashes, []
    if not verified:
        report["structural"] = {"status": "UNVERIFIED", "reason": "Source HVAC match is required first"}
        return report, potential, clashes, []
    structure = ifcopenshell.open(str(structural))
    report["structural"] = _structural_alignment(hvac, structure)
    report["structural"]["input"] = str(structural)
    if report["structural"]["status"] not in ("ALIGNED", "LIKELY_ALIGNED"):
        return report, potential, clashes, []
    hosts = [product for product in structure.by_type("IfcProduct")
             if any(product.is_a(cls) for cls in _SUBSTRATE_CLASSES)]
    meshes = [(host, _mesh(host, settings)) for host in hosts]
    for candidate in candidates:
        if not candidate.study or not candidate.geometry:
            continue
        verts = [v for mesh in candidate.geometry.values() for v in np.asarray(mesh.value["vertices_m"]).reshape(-1, 3)]
        top = max(v[2] for v in verts)
        lo = np.min(verts, axis=0)
        hi = np.max(verts, axis=0)
        for host, mesh in meshes:
            if mesh is None:
                continue
            xyz = np.asarray(mesh.value["vertices_m"]).reshape(-1, 3)
            h_lo, h_hi = xyz.min(axis=0), xyz.max(axis=0)
            if h_hi[2] > top and all(max(lo[i], h_lo[i]) <= min(hi[i], h_hi[i]) for i in (0, 1)):
                potential[candidate.support_id].append(host.GlobalId)
            if np.all(h_lo <= hi) and np.all(lo <= h_hi):
                clashes[candidate.support_id].append(host.GlobalId)
    return report, potential, clashes, hosts
