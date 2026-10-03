# Validated findings (after Sprint 2.5 fixes, re-run in Sprint 3)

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


## Quantitative results (generated from the output files)

| Metric | Value |
|---|---|
| IFC schema | IFC2X3 |
| Length unit | METRE (x1 m) |
| MEP (flow) elements | 16012 |
| Segments (linear) | 5952 |
| Geometry failures | 0 |
| LOW-quality centre lines | 634 |
| IfcSystem instances | 0 |
| Exact IFC classes | {'IfcFlowFitting': 6693, 'IfcFlowSegment': 5952, 'IfcFlowTerminal': 3053, 'IfcFlowController': 173, 'IfcFlowMovingDevice': 137, 'IfcEnergyConversionDevice': 3, 'IfcFlowStorageDevice': 1, 'IfcCableCarrierSegment': 0, 'IfcDistributionSystem': 0, 'IfcDuctFitting': 0, 'IfcDuctSegment': 0, 'IfcPipeFitting': 0, 'IfcPipeSegment': 0} |
| Categories | {'EQUIPMENT': 141, 'CONTROLLER': 173, 'FITTING': 6693, 'SEGMENT': 5952, 'TERMINAL': 3053} |
| Domain/category (from class or type) | {'UNKNOWN/EQUIPMENT': 141, 'UNKNOWN/CONTROLLER': 173, 'DUCT/FITTING': 2092, 'PIPE/FITTING': 4601, 'DUCT/SEGMENT': 1703, 'PIPE/SEGMENT': 4249, 'UNKNOWN/TERMINAL': 3053} |
| Geometry status | {'OK': 16012} |
| Missing-data counts (summed over elements) | {'predefined_type': 16012, 'system': 16012, 'ports': 16012, 'ifc_length_quantity': 5952, 'cross_section_dimensions': 421} |
| Connections by source | {'GEOMETRIC_INFERENCE': 13930} |
| Inferred connection kinds / confidence | {'AABB_PROXIMITY': 12917, 'POINT_TO_POINT': 996, 'T_BRANCH': 17} / {'LOW': 13924, 'HIGH': 3, 'MEDIUM': 3} |
| Ambiguous edges / ambiguous open points | 7062 / 3833 |
| Connected components (all edges / IFC-only) | 4183 / 16012 |
| Largest components | [7488, 315, 90, 84, 77, 75, 75, 64, 57, 47] |
| Singleton components | 3283 |
| Isolated elements (segments) | 3283 (371) |
| Branch points / terminals / leaf elements | 3542 / 3053 / 2815 |
| Dead ends / potential discontinuities / rejected candidates | 941 / 135 / 3 |
| Elements without geometry | 0 |
| Segments skipped (IFC link without port position) | 0 |
| Dangling IFC references | 0 |
| Degree-0 fittings / segments / terminals | 472/6693 / 371/5952 / 2435/3053 |
| Edges by category pair | {'FITTING-SEGMENT [GEOMETRIC_INFERENCE]': 11476, 'SEGMENT-SEGMENT [GEOMETRIC_INFERENCE]': 1013, 'SEGMENT-TERMINAL [GEOMETRIC_INFERENCE]': 934, 'CONTROLLER-SEGMENT [GEOMETRIC_INFERENCE]': 350, 'EQUIPMENT-SEGMENT [GEOMETRIC_INFERENCE]': 157} |

### Raw IFC facts (independent of the pipeline)

| Fact | Value |
|---|---|
| Flow elements (IfcDistributionFlowElement) | 16012 |
| Class -> type entity class (pipe vs duct lives here) | {'IfcFlowFitting -> IfcPipeFittingType': 4601, 'IfcFlowSegment -> IfcPipeSegmentType': 4249, 'IfcFlowFitting -> IfcDuctFittingType': 2092, 'IfcFlowSegment -> IfcDuctSegmentType': 1703, 'IfcFlowTerminal -> IfcLightFixtureType': 1073, 'IfcFlowTerminal -> IfcOutletType': 961, 'IfcFlowTerminal -> IfcAirTerminalType': 454, 'IfcFlowTerminal -> IfcFireSuppressionTerminalType': 418, 'IfcFlowController -> IfcValveType': 173, 'IfcFlowMovingDevice -> IfcFanType': 136, 'IfcFlowTerminal -> IfcSanitaryTerminalType': 119, 'IfcFlowTerminal -> IfcElectricApplianceType': 28, 'IfcEnergyConversionDevice -> IfcTransformerType': 2, 'IfcEnergyConversionDevice -> IfcChillerType': 1, 'IfcFlowMovingDevice -> IfcPumpType': 1, 'IfcFlowStorageDevice -> IfcTankType': 1} |
| Ports | {'ports': 0, 'with_object_placement': 0, 'with_representation': 0, 'IfcRelConnectsPorts': 0, 'IfcRelConnectsElements': 0, 'elements_with_at_least_one_connected_port': 0, 'flow_directions': {}} |
| Systems / groups / system-like properties | {'IfcSystem': 0, 'IfcDistributionSystem': 0, 'IfcGroup': 0, 'elements_assigned_to_IfcSystem': 0, 'elements_with_system_named_property': 13978, 'system_property_keys': {'PSet_Revit_Mechanical.System Type': 13948, 'PSet_Revit_Mechanical.System Name': 13911, 'PSet_Revit_Electrical - Circuiting.Distribution System': 30}} |
| Representation identifiers (Axis present?) | {'Body': 16012, 'Plan': 1633} |
| Representation item types (top level) | {'IfcMappedItem': 17645} |
| Inside IfcMappedItem | {'IfcFaceBasedSurfaceModel': 13389, 'IfcExtrudedAreaSolid': 5264, 'IfcFacetedBrep': 1108, 'IfcGeometricSet': 1633} |
| Mapped items with non-unit scale | 0 |
| Diameter-like segment properties typed as length measure | {} |
| Diameter-like segment properties typed IfcReal (no unit) | {'PSet_Revit_Dimensions.Diameter [IfcReal]': 5054, 'PSet_Revit_Dimensions.Outer Diameter [IfcReal]': 4249, 'PSet_Revit_Dimensions.Inner Diameter [IfcReal]': 4249} |
| Diameter semantics (which property x unit equals the profile diameter) | {} |

## Raw IFC probes

```json
{
 "flow_elements": 16012,
 "exact_classes": {
  "IfcFlowFitting": 6693,
  "IfcFlowSegment": 5952,
  "IfcFlowTerminal": 3053,
  "IfcFlowController": 173,
  "IfcFlowMovingDevice": 137,
  "IfcEnergyConversionDevice": 3,
  "IfcFlowStorageDevice": 1
 },
 "class_and_type_class": {
  "IfcFlowFitting -> IfcPipeFittingType": 4601,
  "IfcFlowSegment -> IfcPipeSegmentType": 4249,
  "IfcFlowFitting -> IfcDuctFittingType": 2092,
  "IfcFlowSegment -> IfcDuctSegmentType": 1703,
  "IfcFlowTerminal -> IfcLightFixtureType": 1073,
  "IfcFlowTerminal -> IfcOutletType": 961,
  "IfcFlowTerminal -> IfcAirTerminalType": 454,
  "IfcFlowTerminal -> IfcFireSuppressionTerminalType": 418,
  "IfcFlowController -> IfcValveType": 173,
  "IfcFlowMovingDevice -> IfcFanType": 136,
  "IfcFlowTerminal -> IfcSanitaryTerminalType": 119,
  "IfcFlowTerminal -> IfcElectricApplianceType": 28,
  "IfcEnergyConversionDevice -> IfcTransformerType": 2,
  "IfcEnergyConversionDevice -> IfcChillerType": 1,
  "IfcFlowMovingDevice -> IfcPumpType": 1,
  "IfcFlowStorageDevice -> IfcTankType": 1
 },
 "no_representation": 0,
 "representation_identifiers": {
  "Body": 16012,
  "Plan": 1633
 },
 "axis_representations": 0,
 "representation_item_types": {
  "IfcMappedItem": 17645
 },
 "mapped_item_inner_types": {
  "IfcFaceBasedSurfaceModel": 13389,
  "IfcExtrudedAreaSolid": 5264,
  "IfcFacetedBrep": 1108,
  "IfcGeometricSet": 1633
 },
 "mapped_items_with_non_unit_scale": 0,
 "ports": {
  "ports": 0,
  "with_object_placement": 0,
  "with_representation": 0,
  "IfcRelConnectsPorts": 0,
  "IfcRelConnectsElements": 0,
  "elements_with_at_least_one_connected_port": 0,
  "flow_directions": {}
 },
 "systems": {
  "IfcSystem": 0,
  "IfcDistributionSystem": 0,
  "IfcGroup": 0,
  "elements_assigned_to_IfcSystem": 0,
  "elements_with_system_named_property": 13978,
  "system_property_keys": {
   "PSet_Revit_Mechanical.System Type": 13948,
   "PSet_Revit_Mechanical.System Name": 13911,
   "PSet_Revit_Electrical - Circuiting.Distribution System": 30
  },
  "system_property_distinct_values": {
   "PSet_Revit_Electrical - Circuiting.Distribution System": 2,
   "PSet_Revit_Mechanical.System Type": 20,
   "PSet_Revit_Mechanical.System Name": 28
  },
  "system_property_top_values": {
   "PSet_Revit_Electrical - Circuiting.Distribution System": {
    "120/208 Wye": 29,
    "480/277 Wye": 1
   },
   "PSet_Revit_Mechanical.System Type": {
    "Supply Air": 3011,
    "Sanitary": 2752,
    "Fire Protection Wet": 2555,
    "Domestic Cold Water": 1996,
    "Domestic Hot Water": 1978,
    "Return Air": 1368
   },
   "PSet_Revit_Mechanical.System Name": {
    "Fire Protection": 2555,
    "Sanitary 1": 2091,
    "Domestic Cold Water 1": 1996,
    "Domestic Hot Water 1": 1979,
    "Mechanical Supply Air 1": 1631,
    "Mechanical Supply Air 2": 1040
   }
  }
 },
 "segment_diameter_like_properties_length_typed": {},
 "segment_diameter_like_properties_untyped_real": {
  "PSet_Revit_Dimensions.Diameter [IfcReal]": 5054,
  "PSet_Revit_Dimensions.Outer Diameter [IfcReal]": 4249,
  "PSet_Revit_Dimensions.Inner Diameter [IfcReal]": 4249
 },
 "diameter_semantics": {
  "segments_with_profile_diameter_compared": 0,
  "best_matches": {},
  "interpretation": "median_rel_error ~ 0 means that property (in that unit) equals the swept-profile diameter."
 }
}
```

## Findings printed by `inspect`

- No IfcSlab/IfcBeam/IfcWall/IfcColumn in this file: supports cannot be anchored to structure without an additional architecture/structure IFC.
- No IfcDistributionPort on any element: IFC connectivity is unavailable, topology will be geometric only.
- 634 linear elements have an uncertain axis (short vs. cross-section).
- 421/5952 segments have no IFC cross-section dimension; sizes would be unknown for load/catalogue steps.
- 5952/5952 segments are not assigned to any system.
- Schema IFC2X3 lacks classes: IfcPipeSegment, IfcPipeFitting, IfcDuctSegment, IfcDuctFitting, IfcCableCarrierSegment, IfcDistributionSystem.
