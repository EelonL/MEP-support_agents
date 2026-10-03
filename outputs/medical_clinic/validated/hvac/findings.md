# Validated findings - HVAC model



## Quantitative results (generated from the output files)

| Metric | Value |
|---|---|
| IFC schema | IFC2X3 |
| Length unit | MILLIMETRE (x0.001 m) |
| MEP (flow) elements | 3704 |
| Segments (linear) | 1548 |
| Geometry failures | 0 |
| LOW-quality centre lines | 170 |
| IfcSystem instances | 0 |
| Exact IFC classes | {'IfcFlowFitting': 1590, 'IfcFlowSegment': 1548, 'IfcFlowTerminal': 440, 'IfcFlowController': 115, 'IfcFlowMovingDevice': 8, 'IfcEnergyConversionDevice': 3, 'IfcCableCarrierSegment': 0, 'IfcDistributionSystem': 0, 'IfcDuctFitting': 0, 'IfcDuctSegment': 0, 'IfcPipeFitting': 0, 'IfcPipeSegment': 0} |
| Categories | {'EQUIPMENT': 11, 'CONTROLLER': 115, 'FITTING': 1590, 'SEGMENT': 1548, 'TERMINAL': 440} |
| Domain/category (from class or type) | {'UNKNOWN/EQUIPMENT': 11, 'UNKNOWN/CONTROLLER': 115, 'PIPE/FITTING': 38, 'DUCT/FITTING': 1552, 'DUCT/SEGMENT': 1509, 'PIPE/SEGMENT': 39, 'UNKNOWN/TERMINAL': 440} |
| Geometry status | {'OK': 3704} |
| Missing-data counts (summed over elements) | {'predefined_type': 3704, 'system': 3704, 'ports': 4, 'ifc_length_quantity': 1548, 'cross_section_dimensions': 209} |
| Connections by source | {'IFC_PORT': 3695} |
| Inferred connection kinds / confidence | {} / {} |
| Ambiguous edges / ambiguous open points | 0 / 0 |
| Connected components (all edges / IFC-only) | 13 / 13 |
| Largest components | [3495, 135, 43, 7, 7, 4, 3, 3, 3, 1] |
| Singleton components | 4 |
| Isolated elements (segments) | 4 (1) |
| Branch points / terminals / leaf elements | 233 / 440 / 40 |
| Dead ends / potential discontinuities / rejected candidates | 2 / 0 / 0 |
| Elements without geometry | 0 |
| Segments skipped (IFC link without port position) | 0 |
| Dangling IFC references | 0 |
| Degree-0 fittings / segments / terminals | 2/1590 / 1/1548 / 1/440 |
| Edges by category pair | {'FITTING-SEGMENT [IFC_PORT]': 2792, 'FITTING-TERMINAL [IFC_PORT]': 238, 'SEGMENT-TERMINAL [IFC_PORT]': 201, 'SEGMENT-SEGMENT [IFC_PORT]': 182, 'CONTROLLER-SEGMENT [IFC_PORT]': 138, 'CONTROLLER-FITTING [IFC_PORT]': 92, 'FITTING-FITTING [IFC_PORT]': 32, 'EQUIPMENT-SEGMENT [IFC_PORT]': 16, 'EQUIPMENT-FITTING [IFC_PORT]': 4} |

## Findings printed by `inspect`

- No IfcSlab/IfcBeam/IfcWall/IfcColumn in this file: supports cannot be anchored to structure without an additional architecture/structure IFC.
- 3700/3704 elements have ports; 3700 have at least one IfcRelConnectsPorts link.
- 170 linear elements have an uncertain axis (short vs. cross-section).
- 209/1548 segments have no IFC cross-section dimension; sizes would be unknown for load/catalogue steps.
- 1548/1548 segments are not assigned to any system.
- Schema IFC2X3 lacks classes: IfcPipeSegment, IfcPipeFitting, IfcDuctSegment, IfcDuctFitting, IfcCableCarrierSegment, IfcDistributionSystem.
