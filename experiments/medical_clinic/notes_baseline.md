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
