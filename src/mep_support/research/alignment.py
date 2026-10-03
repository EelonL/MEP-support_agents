"""Multi-model coordinate compatibility check (no transformation is ever applied).

Compares units, site/building placements, IfcMapConversion, storey elevations and world
bounding boxes of two or more IFC models and classifies each pair as

ALIGNED         identical IfcMapConversion in both models + consistent geometry + matching storeys
LIKELY_ALIGNED  consistent geometry and (matching storeys or identical local placements), but the
                IFC contains no shared IfcMapConversion, so alignment is inferred, not proven. Equal site
                latitude/longitude is recorded as supporting evidence only: it says the models describe the same
                site, not that their local origins coincide
NOT_ALIGNED     bounding boxes disjoint / far apart, or storeys contradict each other
UNKNOWN         not enough information

The evidence for every verdict is returned as a list of named checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import ifcopenshell
import ifcopenshell.util.placement as plc
import numpy as np

from ..ifc.classes import safe_by_type
from ..ifc.spatial import storeys as read_storeys
from ..ifc.units import project_length_unit

ELEVATION_TOL_M = 0.05
XY_OVERLAP_MIN = 0.5
CENTRE_OFFSET_MAX = 0.25  # of the larger horizontal diagonal
CENTRE_OFFSET_FAIL = 0.5


@dataclass
class ModelProfile:
    model_id: str
    path: str
    schema: str
    length_unit: str
    scale_to_metre: float
    placements: list[dict] = field(default_factory=list)
    map_conversions: list[dict] = field(default_factory=list)
    site_georef: list[dict] = field(default_factory=list)
    storeys: list[dict] = field(default_factory=list)
    bbox_min: list[float] | None = None
    bbox_max: list[float] | None = None
    bbox_source: str = ""

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def profile_model(
    ifc: ifcopenshell.file, model_id: str, path: str, bbox_min, bbox_max, bbox_source: str
) -> ModelProfile:
    units = project_length_unit(ifc)
    s = units.scale_to_metre
    prof = ModelProfile(model_id, path, ifc.schema_identifier, units.length_unit, s)
    for cls in ("IfcSite", "IfcBuilding"):
        for e in safe_by_type(ifc, cls):
            if e.ObjectPlacement is None:
                prof.placements.append({"class": cls, "name": e.Name, "origin_m": None, "rotation_z_deg": None})
                continue
            m = np.asarray(plc.get_local_placement(e.ObjectPlacement))
            rot = float(np.degrees(np.arctan2(m[1, 0], m[0, 0])))
            prof.placements.append(
                {"class": cls, "name": e.Name, "origin_m": [round(float(v) * s, 6) for v in m[:3, 3]],
                 "rotation_z_deg": round(rot, 6)}
            )
            if cls == "IfcSite":
                prof.site_georef.append(
                    {"ref_latitude": _dms(e.RefLatitude), "ref_longitude": _dms(e.RefLongitude),
                     "ref_elevation_m": None if e.RefElevation is None else float(e.RefElevation) * s}
                )
    for mc in safe_by_type(ifc, "IfcMapConversion"):
        prof.map_conversions.append(
            {"eastings": mc.Eastings, "northings": mc.Northings, "orthogonal_height": mc.OrthogonalHeight,
             "x_axis_abscissa": mc.XAxisAbscissa, "x_axis_ordinate": mc.XAxisOrdinate, "scale": mc.Scale}
        )
    prof.storeys = [
        {"name": st.name, "elevation_m": st.elevation_m.value if st.elevation_m else None} for st in read_storeys(ifc, s)
    ]
    if bbox_min is not None:
        prof.bbox_min, prof.bbox_max = [float(v) for v in bbox_min], [float(v) for v in bbox_max]
        prof.bbox_source = bbox_source
    return prof


def _dms(v):
    return None if v is None else list(v)


def compare(a: ModelProfile, b: ModelProfile) -> dict:
    checks: list[dict] = []

    def add(name, result, detail):
        checks.append({"check": name, "result": result, "detail": detail})

    add("length_units", "INFO", f"{a.model_id}: {a.length_unit} (x{a.scale_to_metre:g} m); "
        f"{b.model_id}: {b.length_unit} (x{b.scale_to_metre:g} m). Both are converted to metres before comparison.")

    # --- explicit georeference
    explicit = False
    if a.map_conversions and b.map_conversions:
        explicit = a.map_conversions == b.map_conversions
        add("map_conversion", "MATCH" if explicit else "MISMATCH", "IfcMapConversion present in both models")
    elif a.map_conversions or b.map_conversions:
        add("map_conversion", "MISMATCH", "IfcMapConversion present in only one model")
    else:
        add("map_conversion", "ABSENT", "no IfcMapConversion in either model; no explicit shared georeference")
    ga = [g for g in a.site_georef if g["ref_latitude"] or g["ref_longitude"]]
    gb = [g for g in b.site_georef if g["ref_latitude"] or g["ref_longitude"]]
    if ga and gb:
        same = ga[0] == gb[0]  # supporting evidence only; never sufficient for ALIGNED
        add("site_geographic_reference", "MATCH" if same else "MISMATCH",
            f"{ga[0]} vs {gb[0]}" + ("" if same else
            " - metadata disagree although local geometry may still coincide; local coordinates are what matter here"))
    else:
        add("site_geographic_reference", "ABSENT", "IfcSite RefLatitude/RefLongitude not set in both models")

    # --- local placements
    pa = [(p["class"], p["origin_m"], p["rotation_z_deg"]) for p in a.placements]
    pb = [(p["class"], p["origin_m"], p["rotation_z_deg"]) for p in b.placements]
    identical = bool(pa) and pa == pb and all(p[1] is not None for p in pa)
    if not pa or not pb:
        add("site_building_placement", "UNKNOWN", "site/building placement missing in at least one model")
    else:
        add("site_building_placement", "IDENTICAL" if identical else "DIFFERENT", f"{pa} vs {pb}")

    # --- storeys
    ea = [s["elevation_m"] for s in a.storeys if s["elevation_m"] is not None]
    eb = [s["elevation_m"] for s in b.storeys if s["elevation_m"] is not None]
    storey_frac = None
    if ea and eb:
        small, large = (ea, eb) if len(ea) <= len(eb) else (eb, ea)
        hit = sum(1 for x in small if any(abs(x - y) <= ELEVATION_TOL_M for y in large))
        storey_frac = hit / len(small)
        add("storey_elevations", "MATCH" if storey_frac >= 0.75 else ("PARTIAL" if storey_frac > 0 else "MISMATCH"),
            f"{hit}/{len(small)} storey elevations match within {ELEVATION_TOL_M * 1000:.0f} mm; "
            f"{a.model_id}={sorted(round(x, 3) for x in ea)} {b.model_id}={sorted(round(x, 3) for x in eb)}")
    else:
        add("storey_elevations", "UNKNOWN", "no storey elevations in at least one model")

    # --- bounding boxes
    geom = None
    if a.bbox_min and b.bbox_min:
        lo_a, hi_a, lo_b, hi_b = map(np.array, (a.bbox_min, a.bbox_max, b.bbox_min, b.bbox_max))
        inter = np.minimum(hi_a, hi_b) - np.maximum(lo_a, lo_b)
        area = lambda lo, hi: float(max(hi[0] - lo[0], 0) * max(hi[1] - lo[1], 0))  # noqa: E731
        inter_area = float(max(inter[0], 0) * max(inter[1], 0))
        overlap = inter_area / max(min(area(lo_a, hi_a), area(lo_b, hi_b)), 1e-12)
        ca, cb = (lo_a + hi_a) / 2, (lo_b + hi_b) / 2
        diag = max(np.linalg.norm((hi_a - lo_a)[:2]), np.linalg.norm((hi_b - lo_b)[:2]))
        offset = float(np.linalg.norm((ca - cb)[:2]) / diag)
        z_overlap = float(inter[2])
        geom = overlap >= XY_OVERLAP_MIN and offset <= CENTRE_OFFSET_MAX and z_overlap > 0
        far = overlap == 0 or offset > CENTRE_OFFSET_FAIL or z_overlap <= 0
        add("bounding_boxes", "CONSISTENT" if geom else ("DISJOINT" if far else "PARTIAL"),
            f"XY overlap {overlap:.2f} of the smaller box; horizontal centre offset {offset:.2f} of the larger diagonal "
            f"({(ca - cb)[0]:.2f}, {(ca - cb)[1]:.2f}, {(ca - cb)[2]:.2f}) m; Z overlap {z_overlap:.2f} m. "
            f"{a.model_id} [{a.bbox_source}] min={np.round(lo_a, 2).tolist()} max={np.round(hi_a, 2).tolist()}; "
            f"{b.model_id} [{b.bbox_source}] min={np.round(lo_b, 2).tolist()} max={np.round(hi_b, 2).tolist()}")
    else:
        far = False
        add("bounding_boxes", "UNKNOWN", "geometry extent unavailable for at least one model")

    storey_ok = storey_frac is not None and storey_frac >= 0.75
    storey_bad = storey_frac is not None and storey_frac == 0
    if geom is None:
        verdict = "UNKNOWN"
    elif far or storey_bad:
        verdict = "NOT_ALIGNED"
    elif explicit and geom and storey_ok:
        verdict = "ALIGNED"
    elif geom and (storey_ok or identical):
        verdict = "LIKELY_ALIGNED"
    else:
        verdict = "UNKNOWN"
    return {"models": [a.model_id, b.model_id], "verdict": verdict, "checks": checks,
            "note": "No transformation was applied or is implied; LIKELY_ALIGNED means a shared project origin is "
                    "inferred from consistent geometry, not stated by the IFC."}
