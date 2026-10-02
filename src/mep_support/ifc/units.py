"""Explicit IFC length-unit handling.

Everything this package reports is in **metres**. IFC stores lengths in the project's
length unit (``IfcUnitAssignment``), so every IFC length is multiplied by
``UnitInfo.scale_to_metre``. If a file declares no length unit the IFC specification
leaves it undefined; we then assume metres and record an ASSUMPTION.
"""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.unit as ifc_unit

from ..domain import UnitInfo
from ..provenance import Provenance


def project_length_unit(ifc: ifcopenshell.file) -> UnitInfo:
    unit = None
    try:
        unit = ifc_unit.get_project_unit(ifc, "LENGTHUNIT")
    except Exception:
        unit = None
    if unit is None:
        return UnitInfo(
            length_unit="METRE",
            scale_to_metre=1.0,
            provenance=Provenance.ASSUMPTION,
            origin="No LENGTHUNIT in IfcUnitAssignment; metres assumed",
        )
    scale = unit_to_metre(unit)
    if scale is None:
        return UnitInfo(
            length_unit="METRE",
            scale_to_metre=1.0,
            provenance=Provenance.ASSUMPTION,
            origin=f"Unrecognised length unit {unit.is_a()}; metres assumed",
        )
    return UnitInfo(
        length_unit=_unit_label(unit),
        scale_to_metre=scale,
        provenance=Provenance.IFC,
        origin="IfcProject.UnitsInContext LENGTHUNIT",
    )


def unit_to_metre(unit) -> float | None:
    """Metres per one of ``unit`` for IfcSIUnit / IfcConversionBasedUnit, else None."""
    if unit is None:
        return None
    if unit.is_a("IfcSIUnit"):
        if unit.Name != "METRE":
            return None
        return float(ifc_unit.get_prefix_multiplier(unit.Prefix)) if unit.Prefix else 1.0
    if unit.is_a("IfcConversionBasedUnit"):
        factor = unit.ConversionFactor
        base = unit_to_metre(factor.UnitComponent)
        if base is None:
            return None
        return float(factor.ValueComponent.wrappedValue) * base
    return None


def _unit_label(unit) -> str:
    if unit.is_a("IfcSIUnit"):
        return f"{unit.Prefix or ''}{unit.Name}".upper()
    if unit.is_a("IfcConversionBasedUnit"):
        return str(unit.Name).upper()
    return unit.is_a()
