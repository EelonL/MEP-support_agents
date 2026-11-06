"""IFC -> domain-model extraction (Sprint 1).

Pipeline: open IFC -> resolve units -> collect every IfcDistributionFlowElement ->
read SOURCE data (attributes, systems, storey, dimensions, ports, element relations) ->
compute DERIVED geometry with IfcOpenShell -> assemble an ``ExtractionResult``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import ifcopenshell
import ifcopenshell.util.element

from ..domain import (
    Assumption,
    DerivedGeometry,
    ElementCategory,
    ElementSource,
    ExtractionResult,
    GeometryFailure,
    GeometryStatus,
    MepElement,
    PortInfo,
    SystemInfo,
)
from ..geometry import shapes
from ..geometry.axis import DegenerateGeometry, fit_from_known_axis, fit_linear_axis
from ..geometry.extrusion import extrusion_axis
from ..provenance import Provenance, Sourced
from . import spatial
from .classes import (
    FLOW_ELEMENT_ROOT,
    REQUIRED_MEP_CLASSES,
    categorise,
    domain_from_class,
    safe_by_type,
    schema_has_class,
)
from .dimensions import reconcile_profile_dimensions, resolve_untyped_dimensions
from .properties import read_dimensions
from .units import project_length_unit

ProgressFn = Callable[[int, int], None]


def extract_model(
    path: str | Path,
    model_id: str | None = None,
    *,
    compute_geometry: bool = True,
    progress: ProgressFn | None = None,
    element_filter: Callable[[object], bool] | None = None,
) -> ExtractionResult:
    path = Path(path)
    ifc = ifcopenshell.open(str(path))
    return extract_from_file(
        ifc, model_id or path.stem, str(path), compute_geometry=compute_geometry, progress=progress,
        element_filter=element_filter,
    )


def extract_from_file(
    ifc: ifcopenshell.file,
    model_id: str,
    path: str = "<memory>",
    *,
    compute_geometry: bool = True,
    progress: ProgressFn | None = None,
    element_filter: Callable[[object], bool] | None = None,
) -> ExtractionResult:
    units = project_length_unit(ifc)
    scale = units.scale_to_metre

    result = ExtractionResult(
        model_id=model_id,
        path=path,
        schema_name=ifc.schema_identifier,
        units=units,
        coordinate_system=shapes.COORDINATE_SYSTEM,
        unsupported_classes=[c for c in REQUIRED_MEP_CLASSES if not schema_has_class(ifc, c)],
        product_class_counts=spatial.product_class_counts(ifc),
        spatial_class_counts=spatial.spatial_counts(ifc),
        structural=spatial.structural_summary(ifc),
        georeference=spatial.georeference_info(ifc, scale),
        assumptions=_global_assumptions(units),
    )

    settings = shapes.make_settings() if compute_geometry else None
    entities = safe_by_type(ifc, FLOW_ELEMENT_ROOT)
    if element_filter is not None:
        entities = [entity for entity in entities if element_filter(entity)]
    meshes = shapes.bulk_vertices(ifc, settings, entities) if compute_geometry else {}
    for i, entity in enumerate(entities):
        element = _extract_element(ifc, entity, model_id, scale, settings, meshes)
        result.elements.append(element)
        if element.derived.status not in (GeometryStatus.OK,) and compute_geometry:
            result.geometry_failures.append(
                GeometryFailure(
                    guid=element.source.guid,
                    ifc_class=element.source.ifc_class,
                    name=element.source.name,
                    status=element.derived.status,
                    message=element.derived.message,
                )
            )
        if progress:
            progress(i + 1, len(entities))

    result.storeys = spatial.storeys(ifc, scale)
    by_guid = {s.guid: s for s in result.storeys}
    for el in result.elements:
        if el.source.storey_guid in by_guid:
            by_guid[el.source.storey_guid].mep_element_count += 1

    result.systems = _system_infos(ifc, result)
    return result


# ---------------------------------------------------------------------------
def _extract_element(ifc, entity, model_id, scale, settings, meshes) -> MepElement:
    category = categorise(entity)
    ifc_class = entity.is_a()

    storey = spatial.find_storey(entity)
    el_type = ifcopenshell.util.element.get_type(entity)
    source = ElementSource(
        guid=entity.GlobalId,
        step_id=entity.id(),
        ifc_class=ifc_class,
        name=entity.Name,
        object_type=getattr(entity, "ObjectType", None),
        predefined_type=_str_or_none(getattr(entity, "PredefinedType", None)),
        tag=getattr(entity, "Tag", None),
        type_name=el_type.Name if el_type is not None else None,
        storey_guid=storey.GlobalId if storey is not None else None,
        storey_name=storey.Name if storey is not None else None,
        systems=spatial.element_systems(entity),
        dimensions=read_dimensions(ifc, entity, scale, want_profile=category == ElementCategory.SEGMENT),
        ports=_ports(entity, scale),
        connected_element_guids=_related_element_guids(entity),
    )

    found = domain_from_class(ifc_class, el_type.is_a() if el_type is not None else None)
    domain = (
        Sourced(value=found[0], provenance=Provenance.DERIVED, origin=found[1]) if found is not None else None
    )

    if settings is None:
        derived = DerivedGeometry(status=GeometryStatus.NO_REPRESENTATION, message="geometry not computed")
    else:
        derived = _derive_geometry(entity, category, settings, meshes, scale)
        if category == ElementCategory.SEGMENT:
            reconcile_profile_dimensions(source.dimensions, derived)
            resolve_untyped_dimensions(source.dimensions, derived, scale)

    return MepElement(
        model_id=model_id, source=source, category=category, domain=domain, derived=derived
    )


def _derive_geometry(entity, category, settings, meshes, scale) -> DerivedGeometry:
    if entity.Representation is None:
        return DerivedGeometry(status=GeometryStatus.NO_REPRESENTATION, message="no IfcProductDefinitionShape")
    verts = meshes.get(entity.id())
    if verts is None:  # not produced by the bulk iterator: retry singly to capture the real error message
        try:
            verts = shapes.element_vertices(settings, entity)
        except Exception as exc:  # IfcOpenShell raises RuntimeError and others
            return DerivedGeometry(status=GeometryStatus.FAILED, message=f"{type(exc).__name__}: {exc}")

    def d(value, origin, unit="m"):
        return Sourced(value=value, provenance=Provenance.DERIVED, origin=origin, unit=unit)

    lo, hi = verts.min(axis=0), verts.max(axis=0)
    centroid = verts.mean(axis=0)
    out = DerivedGeometry(
        status=GeometryStatus.OK,
        n_vertices=len(verts),
        centroid=d(_t3(centroid), "mean of world-space mesh vertices"),
        bbox_min=d(_t3(lo), "axis-aligned bbox of world-space mesh"),
        bbox_max=d(_t3(hi), "axis-aligned bbox of world-space mesh"),
    )
    if category != ElementCategory.SEGMENT:
        return out

    fit = None
    ext = extrusion_axis(entity, scale)
    if ext is not None:  # axis stated by the IFC; accepted only if it agrees with the mesh
        fit = fit_from_known_axis(verts, ext.start, ext.end, "IFC_EXTRUSION")
    if fit is None:
        try:
            fit = fit_linear_axis(verts)
        except DegenerateGeometry as exc:
            out.status = GeometryStatus.DEGENERATE
            out.message = str(exc)
            return out
    method = (
        "IfcExtrudedAreaSolid Depth/ExtrudedDirection through the placement chain (checked against the mesh)"
        if fit.method == "IFC_EXTRUSION"
        else "mesh principal-axis fit (see geometry/axis.py)"
    )
    out.start = d(_t3(fit.start), method)
    out.end = d(_t3(fit.end), method)
    out.length = d(round(fit.length, 9), method)
    out.orientation = d(_t3(fit.direction), method + "; sign canonical, not flow direction", unit=None)
    out.cross_section = d((fit.cross_section[0], fit.cross_section[1]), "mesh extents perpendicular to axis")
    out.axis_quality = fit.quality
    out.axis_method = fit.method
    if fit.quality == "LOW":
        out.message = "element is short relative to its cross-section; axis direction is uncertain"
    return out


def _ports(entity, scale) -> list[PortInfo]:
    import ifcopenshell.util.system as sysutil

    ports: list[PortInfo] = []
    try:
        port_entities = sysutil.get_ports(entity)
    except Exception:
        port_entities = []
    for p in port_entities:
        pos = None
        try:
            xyz = shapes.placement_origin_m(p.ObjectPlacement, scale)
        except Exception:
            xyz = None
        if xyz is not None:
            pos = Sourced(
                value=xyz,
                provenance=Provenance.DERIVED,
                origin="IfcDistributionPort.ObjectPlacement composed to world",
                unit="m",
            )
        connected: list[str] = []
        for rel in getattr(p, "ConnectedTo", None) or []:
            if rel.RelatedPort is not None:
                connected.append(rel.RelatedPort.GlobalId)
        for rel in getattr(p, "ConnectedFrom", None) or []:
            if rel.RelatingPort is not None:
                connected.append(rel.RelatingPort.GlobalId)
        connected = list(dict.fromkeys(connected))  # ConnectedTo/ConnectedFrom can repeat the same link
        ports.append(
            PortInfo(
                guid=p.GlobalId,
                name=p.Name,
                flow_direction=_str_or_none(getattr(p, "FlowDirection", None)),
                system_type=_str_or_none(getattr(p, "SystemType", None)),
                position=pos,
                connected_port_guids=connected,
            )
        )
    return ports


def _related_element_guids(entity) -> list[str]:
    guids: list[str] = []
    for rel in getattr(entity, "ConnectedTo", None) or []:
        if rel.is_a("IfcRelConnectsElements") and rel.RelatedElement is not None:
            guids.append(rel.RelatedElement.GlobalId)
    for rel in getattr(entity, "ConnectedFrom", None) or []:
        if rel.is_a("IfcRelConnectsElements") and rel.RelatingElement is not None:
            guids.append(rel.RelatingElement.GlobalId)
    return guids


def _system_infos(ifc, result: ExtractionResult) -> list[SystemInfo]:
    infos: dict[str, SystemInfo] = {}
    for ref in spatial.all_distribution_systems(ifc):
        infos[ref.guid] = SystemInfo(ref=ref)
    for el in result.elements:
        for ref in el.source.systems:
            infos.setdefault(ref.guid, SystemInfo(ref=ref)).member_count += 1
    return sorted(infos.values(), key=lambda s: (s.ref.name or "", s.ref.guid))


def _global_assumptions(units) -> list[Assumption]:
    items = [
        Assumption(
            key="coordinate_system",
            statement=shapes.COORDINATE_SYSTEM,
            affects="all coordinates",
        ),
        Assumption(
            key="linear_axis_source",
            statement=(
                "Centre-lines of linear elements come from the IfcExtrudedAreaSolid definition when the body is a "
                "single circle/rectangle extrusion that agrees with the mesh; otherwise they are fitted to the "
                "tessellated body (principal axis, assumes symmetric cross-sections). The IFC 'Axis' "
                "representation is not used."
            ),
            affects="start, end, length, orientation of segments",
        ),
        Assumption(
            key="orientation_not_flow",
            statement="start/end order and orientation sign are canonical, not flow direction.",
            affects="start, end, orientation",
        ),
    ]
    if units.provenance == Provenance.ASSUMPTION:
        items.append(Assumption(key="length_unit", statement=units.origin, affects="all lengths"))
    return items


def _t3(a) -> tuple[float, float, float]:
    # rounded to 1 nm so floating-point noise (e.g. -1.5e-17) never leaks into outputs
    return (round(float(a[0]), 9) + 0.0, round(float(a[1]), 9) + 0.0, round(float(a[2]), 9) + 0.0)


def _str_or_none(value) -> str | None:
    return None if value is None else str(value)
