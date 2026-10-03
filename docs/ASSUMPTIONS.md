# Assumptions and conventions (Sprints 0-2)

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
