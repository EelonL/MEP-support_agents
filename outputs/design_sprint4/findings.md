# Sprint 4 - first automated HVAC support design (demo)

Duct: `NBU_MedicalClinic_Eng-HVAC` IfcFlowSegment, 500 x 400 mm, 10.55 m, Second Floor, normal ventilation (not smoke).
Assembly: rectangular duct on a suspended fischer FUS 41/2,5 channel, two M10 rods per support, rods ending at geometric host candidates.

**Result: DESIGN_GENERATED_UNVERIFIED** - 6 supports (stations 1.10, 2.29, 4.28, 6.27, 8.26, 10.25 m), every rod has a host candidate above it,
max channel utilisation 0.13, rod-joint utilisation far below 1. This is a demonstration of the workflow, **not** a verified or code-compliant design.

## What each number is (full list: `assumptions_register.json`, `design.json`)
| Class | Items |
|---|---|
| VERIFIED_SOURCE_DATA | none - no human verification has been recorded |
| UNVERIFIED_SOURCE_DATA | duct weight 22.4 kg/m (Walraven table, other manufacturer's duct, insulated variant); FUS channel mass 2.45 kg/m and height 41 mm; nut recommended tension 8000 N (pipe-clamp table; applicability to a rod joint not established); digitised FUS 41/2,5 capacity chart |
| ENGINEERING_GUIDANCE | 2.0-2.5 m rectangular-duct spacing: secondary thesis report of the SUPERSEDED RT 84-10818; context only, not used as a rule |
| EXPERIMENTAL_ASSUMPTION | max spacing 2.0 m; first/last support 0.30 m from the ends; 2 rods per support; rod 50 mm outside the duct side; channel overhang 100 mm; load case = LC1; insulation = insulated; BOM quantity of FCN Clix and FAW (1 per rod) |
| DERIVED_VALUE | duct length/orientation, vertical vs horizontal dimension, line load, stations, tributary lengths, loads, utilisations, rod lengths, host hit points, BOM counts |

The type system rejects an assumption that cites a source document, and a source-data tag without one (`tests/test_sprint4.py`).

## What the design does not establish
- Spacing: the current Finnish source (RT 103447) was not accessible. 2.0 m is the researcher's choice. Sensitivity (spacing 1.5 / 2.0 / 2.5 / 3.0 m): 8 / 6 / 5 / 5 supports, max utilisation 0.09 / 0.13 / 0.16 / 0.16.
- Load case: fischer does not say which one applies; LC1 is a mechanics argument for the smallest capacity, not manufacturer data. Chart values are digitised, not published.
- Rods: no rod tension capacity is documented, so rods are NOT checked (no value invented). The nut value's applicability is not established.
- Hosts: geometric candidates only (slab or beam first hit above each rod); no anchor/fixing design, no check that the hit is a suitable fixing zone (the beams are bar-joist web members).
- Support 0 was relocated from 0.30 m to 1.10 m because no host exists above it near the duct start; the first 1.10 m of duct overhangs the support next to a fitting, and no source says whether that is acceptable.
- Only one segment is designed; continuity across fittings and neighbouring segments is not. Rod paths were not checked for clashes with other services.
- BOM quantities follow from the experimental layout. Dahl LVI numbers exist only for the channel (3219073) and FCN Clix (3285162); no Dahl identity was found for the rods and FAW.

Regenerate: `python -m mep_support design-s4 <Eng-HVAC.ifc> --host <Arch.ifc> --host <Eng-CON.ifc> --cache outputs/medical_clinic/.cache/validated`
