# Assumptions and conventions (Sprints 0-2)

## UC1 90° pipe bend preview rule

`UC1_PIPE_BEND_90_PREVIEW` is a project visualization **ASSUMPTION**, not a product rule or approved support design.
For a source `IfcPipeFitting` marked `BEND`, the exporter measures neighboring straight pipe axes from IFC meshes. If two sides form an unoriented angle of 75–90°, their measured ends are within 1.0 m of the fitting bounds, and their explicit IFC system assignments agree where available, it places one schematic support on each straight side. The preferred band centre is 0.015 m inside the measured straight end nearest the bend: a 0.020 m wide band then starts 0.005 m from that end. This bend-entrance offset is a visualization `ASSUMPTION` for the marked positions in `Sample.png`, not a load or spacing rule. Short collars and low-elongation meshes are excluded as clamp hosts; the band centre and plane use the measured straight section's bounding-centred axis. Shared system membership and geometric proximity remain `GEOMETRIC_INFERENCE` for the connection; they do not prove a physical connection.

Each measured 90° bend receives two schematic candidates, one around each measured straight side. The same rule is applied to round `IfcDuctFitting` bends as `UC1_DUCT_BEND_90_PREVIEW`. If two straight sides cannot be located, the fitting is marked `NOT_FIT`; no support ring is drawn on the elbow or floating in space. Each candidate has a clamp band centered on the measured straight pipe or duct axis and a free-ended 1 m by 8 mm preview rod pointing in world +Z, both `ASSUMPTION`. The rod has no verified hanger, fixing, or structural host. Loads, product capacity, spacing, and host suitability remain unverified. Candidates are `PREVIEW_ROD_NO_HOST` and `REVIEW`; the bend review report keeps `measured_mm` null and requests the intended support detail and corresponding structural model or drawing. A measured bend whose nearest straight sides form at most 60° is marked `NOT_APPLICABLE` for this 90° rule.

For vertical bends, the exporter tests the upward preview rod centreline against the measured fitting and supported straight segment meshes. It tries 0.015 m from the straight end, then 0.15 m and 0.30 m where the segment is long enough. If none has a clear upward path, that side is `NOT_FIT` and no sideways rod is drawn. This local test does not establish a clear path through other building systems or a suitable structural host.

`UC1_PIPE_TERMINAL_END_PREVIEW` has placement priority over ordinary spacing: for a source pipe end within 0.30 m of a non-air `IfcFlowTerminal` mesh, it places a schematic clamp and free-ended rod one measured pipe radius back from that end, capped at 0.15 m and at the midpoint of a shorter segment. Matching IFC system membership is required when both elements have it. The connection remains `GEOMETRIC_INFERENCE`, never IFC-known. The terminal is copied into the optional IFC so this assumption can be inspected visually. The candidate remains `PREVIEW_ROD_NO_HOST` and `REVIEW`; no fixing, load path, or host suitability is claimed.

Distinct generated supports on the same straight pipe run must be at least 0.30 m apart, even when the run is split across collinear IFC segments. Terminal-end candidates are placed first. A bend side or second terminal within 0.30 m reuses that support assembly and records its GUID in the review report; it does not draw a second clamp. On ducts, an existing schematic preview support within 0.30 m on the same measured straight run is replaced by the bend-entrance candidate in `all_with_pipes.ifc`; selected detail supports are retained. This is a visualization spacing assumption, not an engineering support-spacing verification.

## Coordinate system and units

- All lengths are **metres**.
- Coordinates are the IFC project's global Cartesian system: each product's `IfcLocalPlacement` chain composed
  to world. Axes are as authored (normally X east, Y north, Z up). `IfcMapConversion` and true north are **not**
  applied (detected and reported in the inspection).
- File length unit comes from `IfcProject.UnitsInContext` (SI prefixes and conversion-based units such as foot are
  supported). If a file has no length unit, metres are assumed and an `ASSUMPTION` is recorded in the
  extraction (`key = length_unit`).
- Property/quantity values are converted using the unit the IFC attaches to the property (explicit unit or the
  project default). Values whose unit cannot be resolved, or that are not length measures, are skipped.
- Coordinates are rounded to 1 nm to suppress floating-point noise.

## Linear element centre-lines

- Two methods, both provenance `DERIVED`, recorded per element in `DerivedGeometry.axis_method`:
  - `IFC_EXTRUSION`: body is a single *circular* `IfcExtrudedAreaSolid` (directly or via one `IfcMappedItem`); the
    axis is the extrusion axis composed through the placement chain, accepted only if it agrees with the mesh
    (ends inside the mesh box, mesh extent along the axis within 1 % of the depth).
  - `MESH_PCA`: principal-axis fit of the tessellated body. Assumes (nearly) symmetric cross-sections; not valid for
    L/C-shaped trays or profiles whose bounding-box centre is not the centre line.
- Rectangular extrusions are *not* trusted for the axis: Revit-style exports model horizontal rectangular ducts as a
  plan rectangle (e.g. 14425 x 300 mm) extruded 300 mm vertically, so the run is the profile's long side.
- `axis_quality = LOW` when length < 1.5 x widest cross-section extent (mesh fit only): direction may be wrong.
- `start`/`end` and the sign of `orientation` are canonical (largest-magnitude component positive). They are **not**
  flow direction; flow direction, if needed, must come from port `FlowDirection` (stored as source data).
- Port positions come from `IfcDistributionPort.ObjectPlacement` composed to world (`DERIVED` from IFC placement).

## Dimensions

- `diameter`: precedence swept-profile (2 x radius, DERIVED) > `OuterDiameter` > `NominalDiameter` > `Diameter`
  property. The chosen origin is stored in `Sourced.origin`; all candidates are stored in `Dimensions.candidates`.
  Nominal and outer diameters differ in practice - later steps must choose deliberately.
- `width`/`height`: swept rectangle profile `XDim`/`YDim` > `NominalWidth`/`NominalHeight` > `Width`/`Height`.
  Profile-axis order is not mapped to the world; "width" is the profile's local X.
- Profile dimensions ignore scale operators on mapped items.
- Length-like properties typed as plain `IfcReal` carry **no unit**. They are kept raw in
  `Dimensions.untyped_candidates` (`unit=None`). Only if exactly one of {foot, inch, millimetre, metre, project unit}
  makes the value reproduce the *measured* cross-section within 3 % is it converted (provenance `DERIVED`, origin
  states the unit and the evidence); otherwise it stays unconverted. Revit writes feet.
- `diameter` may therefore be an outer diameter (profile / `Outer Diameter`) or, failing those, a nominal or
  plain `Diameter`; the origin string says which. Do not treat it as nominal size without checking the origin.
- Domain (pipe/duct/cable) comes from the element class name, else from its type entity class
  (`IfcPipeSegmentType`, `IfcDuctFittingType`, ...); otherwise unknown. System membership is only taken from
  `IfcSystem` assignments; vendor property strings such as `System Name` are not interpreted.

## Topology

- Default inference tolerance 25 mm, port-to-end match 50 mm, gap search radius 300 mm. These are arbitrary
  starting values for research, not engineering tolerances.
- Confidence is an ordinal label from fixed rules (point-to-point within half the tolerance = HIGH, T-branch =
  MEDIUM, bounding-box proximity or ambiguity = LOW). It is not a probability.
- The graph is undirected. Terminals are IFC `IfcFlowTerminal` elements; "leaf" means degree 1 and not a terminal.
- Elements without geometry are nodes but cannot take part in inference.
- Structural elements (slab, beam, wall, column) are only counted in Sprints 0-2; their geometry is not used.
