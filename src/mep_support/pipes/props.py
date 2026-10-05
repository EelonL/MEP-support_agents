"""Pipe properties read from the IFC property sets (material, class, system, insulation thickness) with their property paths."""

from __future__ import annotations

from pathlib import Path

import ifcopenshell
import ifcopenshell.util.element as ue
from pydantic import BaseModel

FOOT_M = 0.3048


class PipeProps(BaseModel):
    guid: str
    material: str | None = None
    material_path: str | None = None
    pipe_class: str | None = None
    connection_type: str | None = None
    system_type: str | None = None
    system_name: str | None = None
    insulation_thickness_raw: float | None = None  # IfcReal without declared unit
    family: str | None = None


def read_props(ifc_path: Path, guids: set[str]) -> dict[str, PipeProps]:
    ifc = ifcopenshell.open(str(ifc_path))
    out: dict[str, PipeProps] = {}
    for g in guids:
        try:
            e = ifc.by_guid(g)
        except Exception:
            continue
        ps = ue.get_psets(e)
        tm = ps.get("PSet_Revit_Type_Mechanical", {})
        m = ps.get("PSet_Revit_Mechanical", {})
        out[g] = PipeProps(guid=g, material=tm.get("Material"), material_path="PSet_Revit_Type_Mechanical.Material" if "Material" in tm else None, pipe_class=tm.get("Class"),
                           connection_type=tm.get("Connection Type"), system_type=m.get("System Type"), system_name=m.get("System Name"),
                           insulation_thickness_raw=m.get("Insulation Thickness"), family=(e.Name or "").split(":")[1] if e.Name and ":" in e.Name else None)
    return out
