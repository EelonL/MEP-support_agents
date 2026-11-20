"""Identify complete ventilation duct supports from explicit IFC evidence.

Geometry is read from IFC in world metres. Proximity is retained as a candidate,
never promoted to an explicit duct, substrate, or component relationship.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import re

import ifcopenshell
import ifcopenshell.geom

from ..provenance import Provenance, Sourced


_DUCT_ROLE = re.compile(r"duct|ventilation|iv[ -]?kanava|kanavakannak", re.I)
_SUPPORT_ROLE = re.compile(r"support|hanger|bracket|suspension|kannak|ripustin", re.I)
_PART_ROLE = re.compile(r"\brod\b|threaded|anchor|bolt|fixing|\brail\b|crossrail|channel|kierretanko|ankkuri", re.I)
_SUBSTRATE_CLASSES = ("IfcSlab", "IfcBeam", "IfcWall", "IfcColumn", "IfcFooting", "IfcRoof")
_PART_CLASSES = ("IfcMember", "IfcMechanicalFastener", "IfcFastener", "IfcDiscreteAccessory", "IfcBuildingElementProxy")


@dataclass(frozen=True)
class SupportCandidate:
    support_id: str
    component_ids: tuple[str, ...]
    candidate_component_ids: tuple[str, ...]
    duct_id: str | None
    substrate_ids: tuple[str, ...]
    candidate_duct_ids: tuple[str, ...]
    candidate_substrate_ids: tuple[str, ...]
    review_reasons: tuple[str, ...]
    geometry_ids: tuple[str, ...]
    geometry: dict[str, Sourced[dict]] = field(repr=False)
    design_status: str | None = None
    assembly_completeness: str | None = None
    candidate_status: str | None = None
    geometry_provenance: str | None = None
    source_duct_guid: str | None = None
    source_element_uid: str | None = None
    station: Sourced[float] | None = None
    study: bool = False
    geometry_observations: dict[str, Sourced[float]] = field(default_factory=dict)


def _guid(entity) -> str | None:
    return getattr(entity, "GlobalId", None)


def _types(entity) -> list:
    relations = list(getattr(entity, "IsTypedBy", ()) or ())
    relations += [rel for rel in getattr(entity, "IsDefinedBy", ()) or () if rel.is_a("IfcRelDefinesByType")]
    return [rel.RelatingType for rel in relations if getattr(rel, "RelatingType", None)]


def _properties(entity) -> list[str]:
    values = []
    definitions = [getattr(rel, "RelatingPropertyDefinition", None)
                   for rel in getattr(entity, "IsDefinedBy", ()) or ()]
    definitions.extend(getattr(entity, "HasPropertySets", ()) or ())
    for definition in definitions:
        if definition is None or not definition.is_a("IfcPropertySet"):
            continue
        values.append(definition.Name or "")
        for prop in definition.HasProperties or ():
            values.append(prop.Name or "")
            nominal = getattr(prop, "NominalValue", None)
            if nominal is not None:
                values.append(str(nominal.wrappedValue))
    return values


def _study_properties(entity) -> dict[str, object] | None:
    for rel in getattr(entity, "IsDefinedBy", ()) or ():
        definition = getattr(rel, "RelatingPropertyDefinition", None)
        if definition is not None and definition.is_a("IfcPropertySet") and definition.Name == "Pset_UC1SupportStudy":
            return {prop.Name: prop.NominalValue.wrappedValue for prop in definition.HasProperties or ()
                    if getattr(prop, "NominalValue", None) is not None}
    return None


def _study_length(props: dict[str, object], key: str) -> Sourced[float] | None:
    value = props.get(key)
    tag = props.get(key.removesuffix("_m") + "Provenance")
    if not isinstance(value, (int, float)) or not math.isfinite(value) or tag not in Provenance._value2member_map_:
        return None
    return Sourced(value=float(value) * 1000, provenance=Provenance(tag),
                   origin=f"Pset_UC1SupportStudy.{key}", unit="mm")


def _labels(entity) -> str:
    values = [str(getattr(entity, key, "") or "") for key in ("Name", "Description", "ObjectType", "PredefinedType")]
    values.extend(_properties(entity))
    for typ in _types(entity):
        values.extend(str(getattr(typ, key, "") or "") for key in ("Name", "Description", "ElementType", "PredefinedType"))
        values.extend(_properties(typ))
    for source in [entity, *_types(entity)]:
        for rel in getattr(source, "HasAssociations", ()) or ():
            classification = getattr(rel, "RelatingClassification", None)
            if classification is not None:
                values.extend(str(getattr(classification, key, "") or "") for key in ("Name", "Identification", "ItemReference"))
    return " ".join(values)


def _is_duct(entity) -> bool:
    return (entity.is_a("IfcDuctSegment") or entity.is_a("IfcDuctFitting") or
            (entity.is_a("IfcFlowSegment") and
             (any(typ.is_a("IfcDuctSegmentType") for typ in _types(entity)) or _DUCT_ROLE.search(_labels(entity)))))


def _is_substrate(entity) -> bool:
    return any(entity.is_a(cls) for cls in _SUBSTRATE_CLASSES)


def _connections(file) -> dict[str, set[str]]:
    links: dict[str, set[str]] = {}
    for rel in file.by_type("IfcRelConnectsElements"):
        a, b = _guid(rel.RelatingElement), _guid(rel.RelatedElement)
        if a and b:
            links.setdefault(a, set()).add(b)
            links.setdefault(b, set()).add(a)
    return links


def _descendants(assembly) -> list:
    found, seen = [], set()

    def visit(parent):
        for rel in getattr(parent, "IsDecomposedBy", ()) or ():
            if not rel.is_a("IfcRelAggregates"):
                continue
            for part in rel.RelatedObjects:
                guid = _guid(part)
                if not guid or guid in seen:
                    continue
                seen.add(guid)
                found.append(part)
                visit(part)

    visit(assembly)
    return found


def _group_owner(entity) -> str | None:
    """Project field: Pset_DuctSupportGrouping.SupportGUID holds the root GUID."""
    for rel in getattr(entity, "IsDefinedBy", ()) or ():
        definition = getattr(rel, "RelatingPropertyDefinition", None)
        if definition is None or not definition.is_a("IfcPropertySet") or definition.Name != "Pset_DuctSupportGrouping":
            continue
        for prop in definition.HasProperties or ():
            if prop.Name == "SupportGUID" and getattr(prop, "NominalValue", None):
                return str(prop.NominalValue.wrappedValue)
    return None


def _mesh(entity, settings) -> Sourced[dict] | None:
    if getattr(entity, "Representation", None) is None:
        return None
    try:
        shape = ifcopenshell.geom.create_shape(settings, entity)
        vertices, faces = list(shape.geometry.verts), list(shape.geometry.faces)
    except (RuntimeError, ValueError, TypeError):
        return None
    if (not vertices or not faces or len(vertices) % 3 or len(faces) % 3 or
            not all(math.isfinite(v) for v in vertices) or
            any(i < 0 or i >= len(vertices) // 3 for i in faces)):
        return None
    return Sourced(value={"vertices_m": vertices, "triangles": faces}, provenance=Provenance.DERIVED,
                   origin="IfcOpenShell world-coordinate tessellation of IFC geometry", unit="m")


def _depth(entity) -> int:
    depth, seen = 0, set()
    while getattr(entity, "Decomposes", None):
        parent = entity.Decomposes[0].RelatingObject
        guid = _guid(parent)
        if not guid or guid in seen:
            break
        seen.add(guid)
        depth += 1
        entity = parent
    return depth


def _selected_geometry(root, members: dict[str, object], settings) -> tuple[dict[str, Sourced[dict]], list[str]]:
    geometry, missing, visited = {}, [], set()

    def visit(entity):
        guid = _guid(entity)
        if not guid or guid in visited:
            return
        visited.add(guid)
        mesh = _mesh(entity, settings)
        if mesh is not None:
            geometry[guid] = mesh
            visited.update(_guid(part) for part in _descendants(entity))
            return
        children = [part for rel in getattr(entity, "IsDecomposedBy", ()) or ()
                    if rel.is_a("IfcRelAggregates") for part in rel.RelatedObjects if _guid(part) in members]
        if children:
            for child in children:
                visit(child)
        else:
            missing.append(guid)

    visit(root)
    for guid, member in members.items():
        if guid not in visited:
            visit(member)
    return geometry, missing


def identify_duct_supports(source: str | Path | ifcopenshell.file) -> list[SupportCandidate]:
    """Return one candidate per physical support; never infer membership by distance."""
    file = source if isinstance(source, ifcopenshell.file) else ifcopenshell.open(str(source))
    products = {_guid(p): p for p in file.by_type("IfcProduct") if _guid(p)}
    links = _connections(file)
    roots: list[tuple[object, list]] = []
    consumed: set[str] = set()
    for assembly in sorted(file.by_type("IfcElementAssembly"), key=_depth):
        guid = _guid(assembly)
        if not guid or guid in consumed:
            continue
        children = _descendants(assembly)
        study = _study_properties(assembly)
        if study is not None:
            roots.append((assembly, children))
            consumed.update(_guid(part) for part in children)
            consumed.add(guid)
            continue
        labels = _labels(assembly)
        related = {x for member in [assembly, *children] for x in links.get(_guid(member), ())}
        connected_duct = any(_is_duct(products[x]) for x in related if x in products)
        if _SUPPORT_ROLE.search(labels) and (_DUCT_ROLE.search(labels) or connected_duct):
            roots.append((assembly, children))
            consumed.update(_guid(part) for part in children)
            consumed.add(guid)
    for entity in [*file.by_type("IfcDiscreteAccessory"), *file.by_type("IfcBuildingElementProxy")]:
        guid = _guid(entity)
        if not guid or guid in consumed:
            continue
        labels = _labels(entity)
        connected_duct = any(_is_duct(products[x]) for x in links.get(guid, ()) if x in products)
        if _SUPPORT_ROLE.search(labels) and (_DUCT_ROLE.search(labels) or connected_duct) and not _PART_ROLE.search(labels):
            roots.append((entity, []))
            consumed.add(guid)

    root_ids = {_guid(root) for root, _ in roots}
    root_members = {_guid(root): {_guid(root), *(_guid(part) for part in descendants)}
                    for root, descendants in roots}
    claims: dict[str, set[str]] = {}
    orphan_grouping: set[str] = set()
    for guid, entity in products.items():
        if guid in consumed or not any(entity.is_a(cls) for cls in _PART_CLASSES):
            continue
        owner = _group_owner(entity)
        targets = {owner} if owner in root_ids else set()
        targets.update(root_id for root_id, member_ids in root_members.items()
                       if links.get(guid, set()) & member_ids)
        if targets:
            claims[guid] = targets
        elif owner is not None:
            orphan_grouping.add(guid)

    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    results = []
    for root, descendants in roots:
        root_id = _guid(root)
        study = _study_properties(root)
        members = {g: p for p in descendants if (g := _guid(p))}
        unresolved = set()
        # Explicit connections and a documented grouping property may attach
        # separately exported parts. Shared geometry alone cannot establish it.
        for guid, targets in claims.items():
            if root_id not in targets:
                continue
            if len(targets) == 1:
                members[guid] = products[guid]
            else:
                unresolved.add(guid)
        if len(roots) == 1:
            unresolved.update(orphan_grouping)
        ids = {root_id, *members}
        connected = {other for guid in ids for other in links.get(guid, ())}
        ducts = sorted(g for g in connected if g in products and _is_duct(products[g]))
        source_guid = source_uid = None
        if study is not None:
            source_guid = study.get("SourceDuctGUID")
            source_uid = study.get("SourceElementUID")
            copied = sorted(g for g, product in products.items() if _is_duct(product) and
                            (props := _study_properties(product)) is not None and
                            props.get("SourceGUID") == source_guid and
                            props.get("SourceElementUID") == source_uid)
            if source_guid and source_uid and copied:
                ducts = copied
        substrates = sorted(g for g in connected if g in products and _is_substrate(products[g]))
        reasons = []
        if len(ducts) != 1:
            reasons.append("Source duct is referenced but not modeled in this support-only IFC"
                           if study is not None and source_guid and source_uid and not ducts else
                           "Supported duct connection is missing or ambiguous")
        if not substrates:
            reasons.append("Fixing substrate connection is missing")
        if unresolved:
            reasons.append("Separately exported parts have unresolved support grouping")
        geometry, missing = _selected_geometry(root, members, settings)
        for guid in missing:
            reasons.append(f"Component geometry missing: {guid}")
        if not geometry:
            reasons.append("Support geometry missing")
        station = None
        if study is not None and isinstance(study.get("Station_m"), (int, float)) and math.isfinite(study["Station_m"]):
            station = Sourced(value=float(study["Station_m"]), provenance=Provenance.DERIVED,
                              origin="Pset_UC1SupportStudy.Station_m; candidate layout uses assumed spacing/offset",
                              unit="m")
        if study is not None and study.get("DesignStatus") not in (None, "DESIGN_GENERATED_UNVERIFIED"):
            reasons.append(f"Study design status: {study['DesignStatus']}")
        if study is not None and study.get("AssemblyCompleteness") not in (None, "COMPLETE"):
            reasons.append(f"Assembly incomplete: {study['AssemblyCompleteness']}")
        observations = {}
        provenances = []
        if study is not None:
            for key in ("GeometryProvenance", "SourceGeometryProvenance"):
                if study.get(key):
                    provenances.append(str(study[key]))
            if radius := _study_length(study, "Radius_m"):
                observations["radius_mm"] = radius
            for part in descendants:
                part_study = _study_properties(part) or {}
                if part_study.get("GeometryProvenance"):
                    provenances.append(str(part_study["GeometryProvenance"]))
                for key, label in (("BandWidth_m", "band_width_mm"),
                                   ("BandThickness_m", "band_thickness_mm"),
                                   ("RodDiameter_m", "rod_diameter_mm")):
                    if measured := _study_length(part_study, key):
                        observations.setdefault(label, measured)
        results.append(SupportCandidate(
            support_id=root_id, component_ids=tuple(sorted(members)), candidate_component_ids=tuple(sorted(unresolved)),
            duct_id=ducts[0] if len(ducts) == 1 else None, substrate_ids=tuple(substrates),
            candidate_duct_ids=tuple(ducts), candidate_substrate_ids=tuple(substrates),
            review_reasons=tuple(dict.fromkeys(reasons)), geometry_ids=tuple(geometry), geometry=geometry,
            design_status=str(study.get("DesignStatus")) if study and study.get("DesignStatus") else None,
            assembly_completeness=str(study.get("AssemblyCompleteness")) if study and study.get("AssemblyCompleteness") else None,
            candidate_status=str(study.get("CandidateStatus")) if study and study.get("CandidateStatus") else None,
            geometry_provenance="; ".join(dict.fromkeys(provenances)) if provenances else None,
            source_duct_guid=str(study.get("SourceDuctGUID")) if study and study.get("SourceDuctGUID") else None,
            source_element_uid=str(study.get("SourceElementUID")) if study and study.get("SourceElementUID") else None,
            station=station, study=study is not None, geometry_observations=observations))
    return results
