"""Reading dimensions from property sets, quantity sets and swept-profile geometry.

Only values the IFC actually states are returned. Property values are converted to
metres using the unit the IFC associates with the property (explicit ``Unit`` or the
project length unit); values whose unit cannot be resolved are skipped, never guessed.
"""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit as ifc_unit

from ..domain import Dimensions
from ..provenance import Provenance, Sourced
from .units import unit_to_metre

_LENGTH_MEASURES = {"IfcLengthMeasure", "IfcPositiveLengthMeasure", "IfcNonNegativeLengthMeasure"}

# normalised property name -> candidate role
_PROP_ROLES = {
    "nominaldiameter": "nominal_diameter",
    "outerdiameter": "outer_diameter",
    "outsidediameter": "outer_diameter",
    "innerdiameter": "inner_diameter",
    "insidediameter": "inner_diameter",
    "diameter": "diameter",
    "nominalwidth": "nominal_width",
    "width": "width",
    "nominalheight": "nominal_height",
    "height": "height",
}
_QTO_LENGTH_NAMES = ("length", "netlength", "grosslength")

# selection precedence for the headline values
_DIAMETER_ORDER = ("profile_diameter", "outer_diameter", "nominal_diameter", "diameter")
_WIDTH_ORDER = ("profile_width", "nominal_width", "width")
_HEIGHT_ORDER = ("profile_height", "nominal_height", "height")


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _definitions(element):
    """(definition, from_type) pairs; type-level first so instance values override."""
    el_type = ifcopenshell.util.element.get_type(element)
    if el_type is not None:
        for d in getattr(el_type, "HasPropertySets", None) or []:
            yield d, True
    for rel in getattr(element, "IsDefinedBy", None) or []:
        if rel.is_a("IfcRelDefinesByProperties"):
            yield rel.RelatingPropertyDefinition, False


def read_dimensions(ifc: ifcopenshell.file, element, scale_to_metre: float, want_profile: bool) -> Dimensions:
    cands: dict[str, Sourced[float]] = {}
    untyped: dict[str, Sourced[float]] = {}
    qto_lengths: dict[str, Sourced[float]] = {}

    for definition, from_type in _definitions(element):
        if definition is None:
            continue
        tag = " [type]" if from_type else ""
        if definition.is_a("IfcPropertySet"):
            for prop in definition.HasProperties or []:
                if not prop.is_a("IfcPropertySingleValue") or prop.NominalValue is None:
                    continue
                role = _PROP_ROLES.get(_norm(prop.Name))
                if role is None:
                    continue
                if prop.NominalValue.is_a() == "IfcReal":
                    # Plain IfcReal carries no unit (exporters such as Revit write feet here). Keep the raw value
                    # separately; never convert it by assumption.
                    untyped[role] = Sourced(
                        value=float(prop.NominalValue.wrappedValue),
                        provenance=Provenance.IFC,
                        origin=f"{definition.Name}.{prop.Name}{tag} [IfcReal, unit not declared]",
                        unit=None,
                    )
                    continue
                if prop.NominalValue.is_a() not in _LENGTH_MEASURES:
                    continue
                metres = _to_metres(ifc, prop, float(prop.NominalValue.wrappedValue))
                if metres is not None:
                    cands[role] = Sourced(
                        value=metres,
                        provenance=Provenance.IFC,
                        origin=f"{definition.Name}.{prop.Name}{tag}",
                        unit="m",
                    )
        elif definition.is_a("IfcElementQuantity"):
            for q in definition.Quantities or []:
                if q.is_a("IfcQuantityLength") and _norm(q.Name) in _QTO_LENGTH_NAMES:
                    metres = _to_metres(ifc, q, float(q.LengthValue))
                    if metres is not None:
                        qto_lengths[_norm(q.Name)] = Sourced(
                            value=metres,
                            provenance=Provenance.IFC,
                            origin=f"{definition.Name}.{q.Name}{tag}",
                            unit="m",
                        )

    if want_profile:
        cands.update(_profile_dimensions(element, scale_to_metre))

    dims = Dimensions(candidates=cands, untyped_candidates=untyped)
    select_headline(dims)
    dims.ifc_length = _first(qto_lengths, _QTO_LENGTH_NAMES)
    return dims


def select_headline(dims: Dimensions) -> None:
    """(Re)select diameter / width / height from ``dims.candidates`` using the documented precedence."""
    dims.diameter = _first(dims.candidates, _DIAMETER_ORDER)
    dims.width = _first(dims.candidates, _WIDTH_ORDER)
    dims.height = _first(dims.candidates, _HEIGHT_ORDER)


def _first(source: dict[str, Sourced[float]], order) -> Sourced[float] | None:
    for key in order:
        if key in source:
            return source[key]
    return None


def _to_metres(ifc: ifcopenshell.file, prop, value: float) -> float | None:
    try:
        unit = ifc_unit.get_property_unit(prop, ifc)
    except Exception:
        return None
    scale = unit_to_metre(unit)
    return None if scale is None else value * scale


# ---------------------------------------------------------------------------
# Profile-based dimensions (swept disk / extruded circle / extruded rectangle)
# ---------------------------------------------------------------------------
def _iter_body_items(element, depth: int = 0):
    rep = getattr(element, "Representation", None)
    if rep is None:
        return
    for r in rep.Representations or []:
        if r.RepresentationIdentifier in (None, "Body", "Facetation", "SweptSolid"):
            yield from _walk_items(r.Items or [], depth)


def _walk_items(items, depth: int):
    for item in items:
        if item.is_a("IfcMappedItem") and depth < 4:
            mapped = item.MappingSource.MappedRepresentation
            yield from _walk_items(mapped.Items or [], depth + 1)
        else:
            yield item


def _profile_dimensions(element, scale: float) -> dict[str, Sourced[float]]:
    """Dimensions from the first swept solid of the Body representation."""
    out: dict[str, Sourced[float]] = {}
    for item in _iter_body_items(element):
        if item.is_a("IfcSweptDiskSolid"):
            out["profile_diameter"] = Sourced(
                value=2.0 * float(item.Radius) * scale,
                provenance=Provenance.DERIVED,
                origin="2 x IfcSweptDiskSolid.Radius",
                unit="m",
            )
            return out
        if item.is_a("IfcExtrudedAreaSolid"):
            prof = item.SweptArea
            if prof.is_a("IfcCircleProfileDef"):
                out["profile_diameter"] = Sourced(
                    value=2.0 * float(prof.Radius) * scale,
                    provenance=Provenance.DERIVED,
                    origin=f"2 x {prof.is_a()}.Radius",
                    unit="m",
                )
                return out
            if prof.is_a("IfcRectangleProfileDef"):
                out["profile_width"] = Sourced(
                    value=float(prof.XDim) * scale,
                    provenance=Provenance.IFC,
                    origin=f"{prof.is_a()}.XDim",
                    unit="m",
                )
                out["profile_height"] = Sourced(
                    value=float(prof.YDim) * scale,
                    provenance=Provenance.IFC,
                    origin=f"{prof.is_a()}.YDim",
                    unit="m",
                )
                return out
    return out
