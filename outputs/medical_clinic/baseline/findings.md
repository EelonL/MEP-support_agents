# Baseline findings (Sprint 0-2 code, unmodified)

Pipeline: Sprint 0-2 code exactly as committed (`git rev-parse --short HEAD` = 3b8d54f), run on
`NBU_MedicalClinic_Eng-MEP.ifc` (primary, 207 MB, no ports) and, as a second baseline in `hvac/`,
`NBU_MedicalClinic_Eng-HVAC.ifc` (27 MB, has IFC ports). Timings: MEP inspect 653 s, topology 945 s; HVAC 62 s / 65 s.
This directory is frozen; do not regenerate it.

## What the real files look like (from `probe.json`, `probe_hvac.json`)

- **IFC2X3, Revit 2011/2013 exports.** Everything is generic: `IfcFlowSegment`, `IfcFlowFitting`, `IfcFlowTerminal`.
  Pipe vs duct exists only on the *type entity* (`IfcPipeSegmentType`, `IfcDuctSegmentType`, ...). MEP: 4249 pipe +
  1703 duct segments, 4601 pipe + 2092 duct fittings. The baseline therefore reports `IfcPipeSegment` etc. as 0 and
  every element's domain as unknown.
- **Systems:** no `IfcSystem`/`IfcGroup` at all. System membership exists only as Revit property strings
  (`System Name`, `System Type`, `System Classification`) on ~87 % (MEP) / 100 % (HVAC) of elements. Within HVAC the
  strings are consistent along IFC connections (3683 same name vs 12 different, the 12 all at one multi-system
  air-handling unit whose name is a comma-joined list).
- **Ports:** MEP file: none, no connectivity of any kind. HVAC file: 7390 ports, 3695 `IfcRelConnectsPorts`, but **no
  port has an `ObjectPlacement` or representation**, so ports carry topology but no position.
- **Geometry:** MEP: every body is an `IfcMappedItem` wrapping `IfcFaceBasedSurfaceModel` / `IfcFacetedBrep` (no
  extrusions, no profiles). HVAC: extrusions (also mapped) plus Breps for flex ducts. No `Axis` representation in
  either file. No mapped item has a non-unit scale. Mapped/BRep geometry did **not** cause tessellation failures
  (0 failures in 16 012 + 3 704 elements).
- **Sizes:** pipe/duct sizes are property values typed `IfcReal` (no unit). HVAC: `Dimensions.Diameter` multiplied by
  0.3048 reproduces the swept-profile diameter with median relative error 0.0 over 641 segments, i.e. the unit is
  **feet** although the project unit is millimetre/metre. For the MEP pipes `Outer Diameter` / `Inner Diameter` /
  `Diameter` all exist (outer 0.198 ft = 60.3 mm, `Diameter` 0.164 ft = 50 mm nominal), so in this file `Diameter` is
  the **nominal** size and `Outer Diameter` the outside diameter; for HVAC round ducts `Diameter` is the actual size.
  Which one a property means depends on the element type - it cannot be assumed.
- **Storeys:** same four elevations in all models (-1.0, 0.0, 4.57, 9.25 m) but named differently
  ("Level 1" vs "First Floor").

## What the unmodified pipeline got right

Opened, converted units (HVAC is millimetre, MEP metre), tessellated all 19 716 elements without failure, read storeys,
ports and IFC connectivity (HVAC: 3695 `IFC_PORT` edges, 13 components, main component of 3495 elements), kept IFC
and inferred edges separate, never turned an inferred edge into an IFC edge, and flagged ambiguity explicitly.

## What failed or misled (baseline numbers in the table below)

1. **Domain unknown for every element** (type-entity information ignored).
2. **No usable size for 5952/5952 MEP segments** (and 209 of 1548 in HVAC): sizes are unit-less `IfcReal`, which the
   pipeline correctly refused to convert - but it had no way to establish the unit.
3. **640 (MEP) / 332 (HVAC) segments have LOW axis quality.** In HVAC all 332 are extrusions; 162 are round duct
   taps shorter than their diameter (e.g. 50 mm long, 200 mm diameter) where the mesh fit picked a cross-section
   direction as the axis.
4. **Extraction speed:** 653 s for 16 012 elements (per-element `create_shape`).
5. **Topology of the port-less MEP file is dominated by low-confidence inference:** 13 933 inferred edges, of which
   12 920 are `AABB_PROXIMITY` (LOW) and 7067 are ambiguous; 4180 components with a 7493-element mega-component, 3282
   isolated elements (2435 of 3053 terminals have no connection). This is not a pipeline defect per se - the file
   carries no connectivity - but it shows how little can be trusted from bounding-box inference in a dense plumbing /
   fire / electrical model.
6. `inspect` prints "Schema IFC2X3 lacks classes: IfcPipeSegment ..." - true, but the real model is full of pipes.


## Quantitative results (generated from the output files)

| Metric | Value |
|---|---|
| IFC schema | IFC2X3 |
| Length unit | METRE (x1 m) |
| MEP (flow) elements | 16012 |
| Segments (linear) | 5952 |
| Geometry failures | 0 |
| LOW-quality centre lines | 640 |
| IfcSystem instances | 0 |
| Exact IFC classes | {'IfcFlowFitting': 6693, 'IfcFlowSegment': 5952, 'IfcFlowTerminal': 3053, 'IfcFlowController': 173, 'IfcFlowMovingDevice': 137, 'IfcEnergyConversionDevice': 3, 'IfcFlowStorageDevice': 1, 'IfcCableCarrierSegment': 0, 'IfcDistributionSystem': 0, 'IfcDuctFitting': 0, 'IfcDuctSegment': 0, 'IfcPipeFitting': 0, 'IfcPipeSegment': 0} |
| Categories | {'EQUIPMENT': 141, 'CONTROLLER': 173, 'FITTING': 6693, 'SEGMENT': 5952, 'TERMINAL': 3053} |
| Domain/category (from class or type) | {'UNKNOWN/EQUIPMENT': 141, 'UNKNOWN/CONTROLLER': 173, 'UNKNOWN/FITTING': 6693, 'UNKNOWN/SEGMENT': 5952, 'UNKNOWN/TERMINAL': 3053} |
| Geometry status | {'OK': 16012} |
| Missing-data counts (summed over elements) | {'predefined_type': 16012, 'system': 16012, 'ports': 16012, 'cross_section_dimensions': 5952, 'ifc_length_quantity': 5952} |
| Connections by source | {'GEOMETRIC_INFERENCE': 13933} |
| Inferred connection kinds / confidence | {'AABB_PROXIMITY': 12920, 'POINT_TO_POINT': 996, 'T_BRANCH': 17} / {'LOW': 13927, 'HIGH': 3, 'MEDIUM': 3} |
| Ambiguous edges / ambiguous open points | 7067 / 3835 |
| Connected components (all edges / IFC-only) | 4180 / 16012 |
| Largest components | [7493, 315, 90, 89, 77, 75, 75, 64, 58, 47] |
| Singleton components | 3282 |
| Isolated elements (segments) | 3282 (371) |
| Branch points / terminals / leaf elements | 3545 / 3053 / 2815 |
| Dead ends / potential discontinuities / rejected candidates | 941 / 135 / 0 |
| Elements without geometry | 0 |
| Segments skipped (IFC link without port position) | 0 |
| Dangling IFC references | 0 |
| Degree-0 fittings / segments / terminals | 471/6693 / 371/5952 / 2435/3053 |
| Edges by category pair | {'FITTING-SEGMENT [GEOMETRIC_INFERENCE]': 11479, 'SEGMENT-SEGMENT [GEOMETRIC_INFERENCE]': 1013, 'SEGMENT-TERMINAL [GEOMETRIC_INFERENCE]': 934, 'CONTROLLER-SEGMENT [GEOMETRIC_INFERENCE]': 350, 'EQUIPMENT-SEGMENT [GEOMETRIC_INFERENCE]': 157} |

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
- 640 linear elements have an uncertain axis (short vs. cross-section).
- 5952/5952 segments have no IFC cross-section dimension; sizes would be unknown for load/catalogue steps.
- 5952/5952 segments are not assigned to any system.
- Schema IFC2X3 lacks classes: IfcPipeSegment, IfcPipeFitting, IfcDuctSegment, IfcDuctFitting, IfcCableCarrierSegment, IfcDistributionSystem.
