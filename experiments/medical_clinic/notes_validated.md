Pipeline: Sprint 2.5 code (see git log), same input files as `../baseline/`. Reproduce with
`python experiments/medical_clinic/run_stage.py validated`. Side results: `../coordinate_alignment.json`,
`../host_feasibility.json` / `.html`, `hvac/ifc_edge_consistency.json`, `hvac/inference_vs_ifc.json`.

## Erratum (found in Sprint 3, fixed, stage re-run)

The first version of this stage had two measurement errors that the Sprint 2.5 checks did not catch: (1) rectangular duct
`width` was taken from the swept profile's X side, which for Revit "plan profile" ducts is the run length (14.4 m);
(2) cross-section extents were measured along principal axes, so a 300 mm square duct came out as 424 mm, which also
prevented the unit inference from succeeding for some ducts. Both are fixed (`reconcile_profile_dimensions`,
`min_area_rect_extents`; regression tests in `tests/test_real_model_regressions.py`), and the numbers below come from the
re-run. HVAC LOW-quality axes are now 167 (were 170) and HVAC segments without a usable size 284 (a plan-profile width of 14.4 m
used to count as a size; it no longer does). MEP: 634 LOW axes (were 640), 421 segments without size (were 464). The frozen `baseline/` is unchanged.

## Fixes made (each has a regression test in `tests/test_real_model_regressions.py`)

| Problem demonstrated on the real model | Fix | Effect (MEP / HVAC) |
|---|---|---|
| Pipe vs duct only on the type entity; domain unknown for all elements | domain falls back to the type-entity class | unknown -> 0 for segments/fittings (MEP: 4249 pipe + 1703 duct segments) |
| Round duct taps shorter than their diameter got a wrong mesh axis | axis taken from a circular `IfcExtrudedAreaSolid` (also through `IfcMappedItem`), accepted only if it agrees with the mesh | HVAC LOW axis 332 -> 167 (after the erratum fix below) |
| Sizes are unit-less `IfcReal` (feet) | unit established per element only if exactly one unit reproduces the measured cross-section within 3 %; otherwise left unconverted | MEP segments without size 5952 -> 421 (mostly flex ducts and bent duct pieces) |
| 11 min extraction | multi-threaded geometry iterator, failed elements retried singly | MEP inspect 653 s -> ~320 s (HVAC 62 s -> 36 s) |

A fix I made and then **reverted** because validation exposed it: using rectangular extrusions for the axis. Revit models
a horizontal rectangular duct as a *plan* rectangle (14425 x 300 mm) extruded 300 mm upward, so the extrusion axis gave
a 0.3 m "duct" for a 14.4 m duct. This only showed up when IFC connectivity (HVAC) was checked against geometry
(`ifc_edge_consistency.json`: segments beyond 0.5 m from their IFC neighbour fell from 789 to 15). Rectangular ducts
now use the mesh fit; the 167 remaining LOW HVAC segments are rectangular pieces that are too short/bent for a
trustworthy axis, and the 634 LOW MEP segments are mostly ~1 cm pipe couplings and short duct pieces. They stay
LOW - explicit uncertainty rather than a guess.

Not fixed on purpose: port positions (none exist in the file), system assignment (only vendor strings),
`AABB_PROXIMITY` inference density (a topology property of port-less data), flex-duct sizes.

## Remaining topology uncertainty

- **MEP file (no ports): topology is not trustworthy for run building.** 13 930 inferred edges, 93 % bounding-box
  based (LOW), 51 % ambiguous, 4183 components, a 7488-element mega-component, 3283 isolated elements (2435 of 3053
  terminals unconnected).
- **HVAC file (IFC ports):** 3695 IFC connections, 13 components, one of 3495 elements. IFC connections are
  geometrically plausible: 85 % of segment/neighbour pairs are within 100 mm of the segment *centre-line* (end
  distances are larger because takeoffs/taps join a duct's side), p99 0.24 m, 15 pairs beyond 0.5 m (largest 0.89 m,
  at a large air-handling unit box). Port positions are unavailable, so which end a connection uses is unknown.
- **How good would inference be on a port-less model?** Stripping the HVAC ports and inferring from geometry
  reproduces 65 % of the IFC connections with 99.8 % precision (but 1293 components instead of 13). The MEP model is
  much denser, so these numbers are optimistic for it.
- The two files are different exports (no shared GUIDs), so MEP-file inference cannot be scored against HVAC IFC.

## Alignment (`coordinate_alignment.json`)

All six model pairs: **LIKELY_ALIGNED**, none ALIGNED (no `IfcMapConversion` anywhere, so alignment can be inferred
but not proven from IFC). Evidence: identical site/building placements (origin, 0 deg), identical storey elevations
(-1.0, 0.0, 4.57, 9.25 m, 4/4 within 50 mm), bounding boxes overlapping 95-100 % with horizontal centre offsets of
2-10 % of the diagonal (MEP vs architecture 1.2 m x 4.0 m, expected since contents differ), Z overlap > 9.9 m.
Caveat: HVAC's `IfcSite` lat/long differs from the other models by ~16 km although its local geometry coincides - the
metadata is inconsistent; only the local coordinates were relied on. Units differ (HVAC millimetre, others metre) and
are converted. No model was transformed.

## Host feasibility (`host_feasibility.json`, `host_feasibility.html`)

Geometry engine works: 972 + 1083 host elements loaded with zero failures; 60 horizontal MEP segments sampled
(2922 eligible, seeded stratified by storey x domain). Every sample got a slab above (median 0.91 m from the
centre-line, max 4.4 m), a nearest beam (median 0.74 m), wall (median 0.13 m) and column (median 2.0 m). These are
**geometric candidates only**. Things that limit meaning: only 16 `IfcSlab` exist in total (floor build-ups may be
modelled as `IfcCovering`/`IfcRoof`, not queried), the architecture model has 0 `IfcBeam` but 534 `IfcMember`
(not a host class here), "nearest" ignores suitability, thickness, fixing zones and other services, and distances are
sampled at 7 stations per centre-line.

## Readiness for Sprint 3

Ready for **design work**, not yet for **placement on the MEP file**: use the HVAC export (IFC connectivity, all
ducts typed, sizes resolvable) for run-based experiments, and treat the MEP export as a geometry/size source until
runs can be reconstructed. See `docs/MANUFACTURER_LAYER_DESIGN.md` for what Sprint 3 needs from the domain model.
