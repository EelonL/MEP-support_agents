"""Sprint 4.5: candidate stations for one measured horizontal round duct.

The IFC does not establish an ETS NORD product identity. The layout spacing is
therefore an explicit study assumption, never a manufacturer rule for this duct.
"""

from __future__ import annotations

import math

import numpy as np

from ..catalog.applicability import DuctShape, duct_from_element
from ..catalog.s36_models import DuctSystem, StatementKind
from ..domain import MepElement
from ..provenance import Provenance, Sourced
from ..research.host_feasibility import _Hosts
from ..research.hostgeom import HostMesh
from .tagged import assumption, derived, from_source
from .workflow import first_hit_up, layout_positions


def named_round_duct(element: MepElement) -> bool:
    """Use explicit IFC labels only to select a geometry-only study, never to infer diameter."""
    source = element.source
    label = " ".join(str(x or "") for x in (source.name, source.object_type, source.type_name)).casefold()
    return "pyöreä kanava" in label or "round duct" in label


def design_round_duct_segment(bundle, element: MepElement, host_meshes: list[HostMesh],
                              *, assumed_spacing_m: float = 2.0, end_offset_m: float = 0.30,
                              host_index: _Hosts | None = None,
                              fitting_candidates: list[dict] | None = None) -> dict:
    """Return geometry candidates, with loads, hardware and capacity unresolved."""
    desc = duct_from_element(element)
    if not (desc.shape == DuctShape.ROUND or (desc.shape == DuctShape.UNKNOWN and named_round_duct(element))):
        raise ValueError("a round duct identified by IFC dimensions or its IFC label is required")
    if desc.horizontal is not True or element.derived.bbox_max is None:
        raise ValueError("a measured horizontal axis and geometry bounds are required")
    if not (math.isfinite(assumed_spacing_m) and assumed_spacing_m > 0 and
            math.isfinite(end_offset_m) and end_offset_m >= 0):
        raise ValueError("study spacing and end offset must be finite and valid")
    start = np.asarray(element.derived.start.value, dtype=float)
    end = np.asarray(element.derived.end.value, dtype=float)
    length = float(np.linalg.norm(end - start))
    if not math.isfinite(length) or length <= 0:
        raise ValueError("the measured duct axis must have positive length")
    diameter_mm = desc.diameter_mm.value if desc.diameter_mm is not None else None
    if diameter_mm is not None and (not math.isfinite(diameter_mm) or diameter_mm <= 0):
        raise ValueError("the IFC diameter must be positive")

    tags = [
        derived("duct_length", round(length, 4), "m", ["IFC:centreline_start", "IFC:centreline_end"]),
        assumption("max_support_spacing", assumed_spacing_m, "m",
                   "Study layout parameter. The IFC does not identify the duct as ETS NORD NORDduct; this is not an applicable manufacturer rule."),
        assumption("end_offset", end_offset_m, "m",
                   "Station distance from each segment end; segment ends are not confirmed to be duct joints."),
    ]
    if desc.diameter_mm is not None:
        tags.append(derived("duct_diameter", diameter_mm, "mm",
                            [f"dimension:{desc.diameter_mm.provenance.value}:{desc.diameter_mm.origin}"],
                            "Unit-converted extracted dimension; original provenance is recorded in duct.diameter."))
    statements = [s for s in bundle.statements if s.applicable_system == DuctSystem.NORDDUCT_ROUND
                  and s.kind in (StatementKind.MAX_SUPPORT_SPACING, StatementKind.HANGER_DISTANCE_FROM_JOINT)]
    for statement in statements:
        tags.append(from_source(statement.statement_id, statement.value, statement.original_unit, statement.source,
                                note="NORDduct product identity is unconfirmed in this IFC; context only, not used as the spacing rule."))

    hosts = host_index if host_index is not None else _Hosts(host_meshes)
    fitting_candidates = fitting_candidates or []
    fitting_by_station: dict[float, list[dict]] = {}
    for candidate in fitting_candidates:
        station = float(candidate["station_m"])
        if not math.isfinite(station) or not 0 <= station <= length:
            raise ValueError("Elbow support candidate lies outside the measured duct segment")
        fitting_by_station.setdefault(round(station, 4), []).append(candidate)
    positions = sorted({round(station, 4) for station in layout_positions(length, assumed_spacing_m, end_offset_m)} |
                       set(fitting_by_station))
    supports = []
    for index, station in enumerate(positions):
        centre = start + (end - start) * (station / length)
        top = np.array([centre[0], centre[1], max(float(centre[2]), float(element.derived.bbox_max.value[2]))])
        hit = first_hit_up(hosts, top)
        host = None
        if hit is not None:
            mesh = hit["mesh"]
            host = {"guid": mesh.guid, "model": mesh.model_id, "class": mesh.host_class,
                    "name": mesh.name, "storey": mesh.storey,
                    "hit_point": [round(float(v), 4) for v in hit["point"]],
                    "classification": "GEOMETRIC_HOST_CANDIDATE", "anchor_design": "NOT_PERFORMED"}
        supports.append({
            "index": index, "station_m": round(station, 4),
            "fitting_context": fitting_by_station.get(round(station, 4), []),
            "centre": [round(float(v), 4) for v in centre],
            "centre_source": Sourced(value=tuple(float(v) for v in centre), provenance=Provenance.DERIVED,
                                      origin="linear interpolation of measured centreline start/end", unit="m").model_dump(mode="json"),
            "values": [derived("station", round(station, 4), "m",
                               ["duct_length", "max_support_spacing", "end_offset"]).model_dump(mode="json"),
                       derived("host_ray_start_z", round(float(top[2]), 4), "m",
                               ["station", "IFC:measured_bbox_max_z"],
                               "Geometric search origin, not a hanger attachment point.").model_dump(mode="json")],
            "host_candidate": host, "host_ray_start": [round(float(v), 4) for v in top],
            "host_ray_start_source": Sourced(value=tuple(float(v) for v in top), provenance=Provenance.DERIVED,
                                               origin="centreline station XY plus measured geometry upper Z bound", unit="m").model_dump(mode="json"),
            "rods": [], "channel_check": {"status": "NOT_CHECKED", "reason": "round duct mass and hanger assembly are unknown"},
            "rod_check": {"status": "NOT_CHECKED", "reason": "no round duct hanger or fixing has been selected"},
            "status": "GEOMETRIC_CANDIDATE_UNVERIFIED" if host else "NO_HOST_CANDIDATE_ABOVE",
        })
    return {
        "scope": "support plan for one horizontal round duct segment; detected 90-degree elbows add planned support stations when adjacent measured axes and topology are available",
        "duct": {"element_uid": element.uid, "ifc_class": element.source.ifc_class,
                 "name": element.source.name, "system": "ROUND_VENTILATION_PRODUCT_UNKNOWN",
                 "diameter_mm": diameter_mm,
                 "diameter": desc.diameter_mm.model_dump(mode="json") if desc.diameter_mm else None,
                 "length_m": round(length, 4),
                 "centreline": {"start": start.tolist(), "end": end.tolist()},
                 "storey": element.source.storey_name},
        "axis_basis": "measured centreline start/end; bounding box is not used to define the run axis",
        "assembly": None, "parameters": {"max_spacing_m": assumed_spacing_m, "end_offset_m": end_offset_m},
        "tagged_inputs": [tag.model_dump(mode="json") for tag in tags],
        "missing_inputs": ["IFC round diameter"] if diameter_mm is None else [],
        "supports": supports, "n_supports": len(supports),
        "fitting_support_candidates": fitting_candidates,
        "design_status": "CANDIDATE_STATIONS_ONLY", "bill_of_materials": [],
        "sprint36_evidence_gate": {"classification": "UNRESOLVED",
                                   "blockers": ["round duct product identity", "round duct mass per length",
                                                "hanger assembly and capacity", "structural fixing capacity"]},
    }
