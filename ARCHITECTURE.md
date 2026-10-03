# Architecture

## Principles

1. **Deterministic core, advisory agents.** Geometry, coordinates, loads, catalogue capacities, clash detection
   and constraint validation live in Python modules with unit tests. LLM agents (future) may only call these as
   tools and may not author such values.
2. **Provenance everywhere.** `mep_support.provenance.Provenance` = `IFC | CATALOG | RULE | DERIVED | ASSUMPTION`.
   Numeric values that matter are wrapped in `Sourced[T]` (value + provenance + origin string + unit).
3. **Missing stays missing.** A value absent from the IFC is `None`; it is never defaulted. Failed or absent
   geometry produces an explicit `GeometryStatus`, not a guess.
4. **Source / derived / assumption separation.** `ElementSource` (what the IFC says), `DerivedGeometry` (what we
   computed), `Assumption` (what we assumed) are separate models in `domain.py`.
5. **Inspectable intermediates.** Every stage returns a pydantic model or a graph that serialises to JSON.

## Data flow (Sprints 0-2)

```
IFC file(s)
  -> ifc.extract.extract_model()        ExtractionResult  (elements, systems, storeys, structural counts, failures)
       ifc.units        length unit -> metres (explicit; ASSUMPTION recorded if absent)
       ifc.properties   dimensions from Psets / Qtos / swept profile (unit-converted, unit-less values skipped)
       ifc.spatial      storey, systems, structural/spatial counts, georeference flags
       geometry.shapes  IfcOpenShell tessellation in world coordinates (metres)
       geometry.axis    centre-line fit: start, end, length, orientation, cross-section (pure numpy)
  -> ifc.report.build_report()          InspectionReport  (CLI `inspect`)
  -> topology.builder.build_topology()  TopologyResult: networkx.MultiGraph + TopologyDiagnostics
  -> topology.io / export.plotly_view   JSON, GraphML, HTML
```

## Decisions

**Coordinate system.** One documented system: the IFC project's global Cartesian system (placement chain composed
to world), in **metres**. IfcOpenShell returns tessellated geometry in metres regardless of file units; placement
translations and property values are converted explicitly with `UnitInfo.scale_to_metre`. Georeferencing
(`IfcMapConversion`) is detected and reported but not applied. Elements carry `model_id`, and graph node ids are
`"<model_id>:<GlobalId>"`, so several files can be loaded without GUID clashes; no inter-file registration exists
yet (callers must supply files in a shared system).

**Centre-lines from the tessellated body.** Principal-axis fit of world-space mesh vertices (`geometry/axis.py`).
This works for any representation type IfcOpenShell can tessellate (extrusions, swept disks, mapped items, BReps)
without interpreting each representation. Costs: relies on symmetric cross-sections and on the element being
longer than wide (`axis_quality = LOW` is flagged otherwise); the IFC `Axis` representation is not used.
Start/end order and orientation sign are canonical, **not** flow direction.

**Element categories.** All `IfcDistributionFlowElement` subtypes are extracted (segment / fitting / terminal /
controller / equipment), the exact IFC class is retained, so IFC2X3, IFC4 and IFC4X3 are handled; classes missing
from a schema are reported in `unsupported_classes`.

**Graph model.** Undirected `networkx.MultiGraph`; nodes are physical elements; parallel edges are allowed so an
IFC edge and an inferred edge can never be merged. Edge `source` is `IFC_PORT`, `IFC_CONNECTS_ELEMENTS` or
`GEOMETRIC_INFERENCE`. Inferred edges carry `distance_m`, `tolerance_m`, `confidence` (ordinal HIGH/MEDIUM/LOW
heuristic - not a probability), `reason`, `kind`, `ambiguous`, `location`.

**Inference rules** (`topology/builder.py` docstring has the authoritative list):

- only *open* connection points are considered: segment ends and ports without IFC connection;
- a segment end whose IFC connection has no port position is not matched at all (which end is taken is unknown);
- pairs already connected in IFC are never inferred;
- kinds: `POINT_TO_POINT` (end/port to end/port), `T_BRANCH` (end to interior of another segment),
  `AABB_PROXIMITY` (end to bounding box of a port-less element; always LOW confidence);
- different domains (pipe/duct/cable) or both-assigned-but-disjoint systems are rejected and listed;
- several valid partners for one open point -> all kept, flagged `ambiguous`, LOW, and listed.

**Visualisation** (`export/plotly_view.py`) reads graph attributes and diagnostics only; it contains no analysis.

## Placeholders

`supports/`, `catalog/`, `optimisation/`, `agents/`, `validation/`, `research/` contain only a docstring stating the
intended role. `optimisation` will add OR-Tools and `agents` the OpenAI Agents SDK as *optional* extras.

## Testing strategy

Synthetic IFC models (`tests/fixtures/builder.py`) with known geometry cover unit conversion, endpoint extraction,
missing attributes, IFC-known vs. inferred vs. ambiguous connections, isolated segments, provenance preservation in
JSON / GraphML, and the CLI. An integration test against a real model in `data/ifc/` is skipped when absent.


## Manufacturer knowledge layer (Sprints 3 and 3.5)

`src/mep_support/catalog/` holds the deterministic manufacturer layer. Principles: engineering provenance (`EngineeringSource`) and geometry provenance
(`GeometrySource`) are separate types; every manufacturer value is `Cited` with document, page, table, extraction method and verification status; a missing value is
`None` or an explicit `NOT_DOCUMENTED` rule; verification is a human, append-only step; `MEP_SUPPORT_SPACING` and `SUPPORT_MEMBER_SPAN` are different quantities.
Data flow: manifest (URL + SHA-256) -> `extracted/` (machine parse) -> `normalized/` (typed models) -> repository -> applicability / calculation / geometry resolver /
evidence matrix / BOM / readiness gate. Details and rationale: `docs/MANUFACTURER_LAYER_DESIGN.md`. No LLM is involved; the typed tool functions in `catalog/tools.py`
are the future agent interface.
