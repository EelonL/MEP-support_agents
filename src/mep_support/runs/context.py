"""Build the RunContext: run, zones, scene (all nearby geometry), dims, duct mass (no Walraven dependency), connection capacity."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from ..catalog.s36_logic import S36Bundle, STANDARD_GRAVITY
from ..design.tagged import Tagged, assumption, derived
from ..domain import ElementCategory, MepElement
from .model import DuctRun, RunElementKind
from .obstacles import guids_in_region, load_obstacles
from .spatial import Scene
from .support_design import Params5, RunContext
from .zones import build_zones

STEEL_DENSITY_KG_M3 = 7850.0  # assumed; no project source states a density


def run_region(run: DuctRun, elements: dict[str, MepElement], xy_margin: float = 2.0, z_below: float = 1.5, z_above: float = 6.0):
    pts = np.array([p for e in run.elements for p in e.path])
    return pts.min(0) - np.array([xy_margin, xy_margin, z_below]), pts.max(0) + np.array([xy_margin, xy_margin, z_above])


def load_scene(run: DuctRun, ifc_dir: Path, extraction_cache: Path, obstacle_cache: Path, models: dict[str, str], extractions: dict, emit=None) -> Scene:
    """models: model name -> file stem; extractions: model name -> ExtractionResult for models whose placements are unreliable (MEP-type models)."""
    rmin, rmax = run_region(run, {})
    meshes = []
    for name, stem in models.items():
        path = ifc_dir / f"{stem}.ifc"
        ex = extractions.get(name)
        g = guids_in_region(ex, rmin, rmax) if ex is not None else None
        if emit:
            emit("OBSTACLE_GEOMETRY_LOADING", "spatial_validation", {"model": stem, "candidate_elements": None if g is None else len(g), "message": f"Loading nearby geometry of {stem}"})
        ms = load_obstacles(path, stem, rmin, rmax, cache_dir=obstacle_cache, guids=g)
        meshes += ms
        if emit:
            emit("OBSTACLE_GEOMETRY_LOADED", "spatial_validation", {"model": stem, "meshes": len(ms), "message": f"{stem}: {len(ms)} elements near the run"})
    return Scene(meshes, {e.guid for e in run.elements})


def thickness_mm_from_statement(text: str, max_side_mm: float) -> float | None:
    """Parse the verbatim ETS NORDrect thickness brackets ('a,b <= 800: 0,7 mm; 800 < a,b <= 1400: 0,9 mm; a,b > 1400: 1,0 mm')."""
    t = text.replace(",", ".")
    m = re.search(r"≤\s*800:\s*([0-9.]+)\s*mm;\s*800\s*<[^:]*≤\s*1400:\s*([0-9.]+)\s*mm;[^:]*>\s*1400:\s*([0-9.]+)\s*mm", t)
    if not m:
        return None
    lo, mid, hi = (float(x) for x in m.groups())
    return lo if max_side_mm <= 800 else mid if max_side_mm <= 1400 else hi


def duct_mass_investigation(b: S36Bundle, run: DuctRun, ifc_psets: dict | None = None) -> tuple[Tagged, dict]:
    w, h = run.section_mm
    st = next(s for s in b.statements if s.statement_id == "ets.nordrect.material_thickness")
    t_mm = thickness_mm_from_statement(st.text_original, max(w, h))
    perimeter_m = 2 * (w + h) / 1000
    inv = {
        "question": "can the duct self-weight be calculated deterministically from the IFC and documented material data?",
        "ifc_material": "none: the duct has no IfcMaterial / material association and no mass property",
        "ifc_insulation": "the 'Insulation' property set holds only 'Overall Size' equal to the duct size: no insulation thickness or material is modelled",
        "ifc_surface_area": "Mechanical.Area = 18.99 m2 for the 10.55 m segment = 1.8 m perimeter x 10.55 m (consistent with the section; used only as a cross-check)" if ifc_psets is None else ifc_psets,
        "sheet_thickness_source": {"statement": st.statement_id, "document": st.source.document_id, "page": st.source.page, "text": st.text_original,
                                   "applicability": "CONDITIONAL: the IFC does not state that this duct is an ETS NORDrect product", "selected_mm": t_mm},
        "density_source": "none in the project sources; 7850 kg/m3 (steel) is assumed",
        "walraven_duct_weight_table": "REMOVED: it describes another manufacturer's duct and is not used in Sprint 5",
        "result": "a mass can be calculated but only from a conditional thickness and an assumed density, so it is an EXPERIMENTAL_ASSUMPTION, not source data",
    }
    if t_mm is None:
        raise RuntimeError("could not parse the NORDrect thickness statement")
    m = perimeter_m * (t_mm / 1000) * STEEL_DENSITY_KG_M3
    tag = assumption("duct_mass_per_length", round(m, 3), "kg/m",
                     f"bare galvanised steel sheet: perimeter {perimeter_m:.2f} m x {t_mm} mm (ETS NORDrect statement, applicability CONDITIONAL) x {STEEL_DENSITY_KG_M3:.0f} kg/m3 (assumed). "
                     "No insulation, flanges, joints or stiffeners are included, so the real duct is heavier; see the mass sensitivity")
    return tag, inv


def build_context(b: S36Bundle, run: DuctRun, elements: dict[str, MepElement], scene: Scene, params: Params5 | None = None, ifc_psets: dict | None = None) -> tuple[RunContext, dict]:
    p = params or Params5()
    zones = build_zones(run)
    dims = {}
    for re_ in run.segments:
        e = elements[re_.uid]
        a, c = e.derived.cross_section.value
        zext = (e.derived.bbox_max.value[2] - e.derived.bbox_min.value[2])
        horizontal_z = abs(run.direction_at((re_.station_start + re_.station_end) / 2)[2]) < 0.0872
        if horizontal_z:
            hv = a if abs(zext - a) <= abs(zext - c) else c
            dims[re_.uid] = ((c if hv == a else a), hv)
    mass_tag, inv = duct_mass_investigation(b, run, ifc_psets)
    q = mass_tag.value * STANDARD_GRAVITY
    nut_rule = next(r for r in b.fischer.rules if r.rule_id == "fischer.connection_capacity.559763")
    ctx = RunContext(run=run, zones=zones, scene=scene, bundle=b, params=p, dims=dims, line_load_n_per_m=q, nut_n=float(nut_rule.value))
    ctx.assumptions["duct_mass_per_length"] = mass_tag
    return ctx, inv
