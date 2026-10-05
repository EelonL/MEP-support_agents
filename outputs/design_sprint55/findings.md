# Sprint 5.5 findings - automated pipe-support design, reference case A (Medical Clinic, Eng-MEP)

Brief: `data/briefs/pipe_support_brief_v1.json` (v1.0). Manager: **deterministic rule-based policy, no LLM, no API key** (`deterministic_pipe_manager_v1`).
The OpenAI Agents SDK manager can drive the same typed tools (`agents/openai_manager.py` is the duct case's manager; the pipe tools use the same `ToolSpec` architecture) but was **not run**.

## Result: PARTIALLY RESOLVED. Gravity supports designed (V2, 3 supports); validation UNRESOLVED; not FULLY_ENGINEERED.
"Gravity supports were designed automatically for the horizontal region. The water-hammer action was derived as a DEMO screening load from registered experimental assumptions and diagonal braces were designed
geometrically for the resulting bend loads; their members and anchors are NOT selected / NOT engineered. Other actions and functions remain unresolved."

## The 24 acceptance items
1. **Why this run.** 2487 pipe runs were reconstructed from the model; the 308 of at least 5 m were scored (length, bends, horizontal share, spacing-rule availability, a dimensionally compatible clamp, clear boundaries,
   host availability above). Only **4 were eligible** because eligibility requires a support-spacing evidence path (a steel pipe with known contents) - a deliberate choice, otherwise the case would only test the UNRESOLVED branch
   (the sanitary plastic and copper fire-protection runs score higher on geometry but are ineligible). **PIPE-8f3f9942 won with 0.866**: 14.6 m, 4 bends, 10.4 m horizontal, 92 % of stations with a host above. Runner-up PIPE-678cf7aa
   (9.7 m, 1 bend, 0.859); the 46 m and 55 m steel runs scored 0.81 and 0.79 (13-14 elbows are penalised as too complex). The run was not chosen for guaranteed success: it contains a riser and a reducer boundary.
2. **System.** Revit system type "Hydronic Return" (system name "Hydronic Return 1"). Service inferred as WATER, pressurised, confidence MEDIUM (a hydronic loop; glycol possible; temperature not stated).
3. **Material.** Carbon Steel, Schedule 40, threaded (IFC type properties).
4. **Outside diameter.** 114.3 mm (IFC `PSet_Revit_Dimensions.Outer Diameter`, unit inferred and validated against the measured geometry); inner diameter 102.26 mm (wall 6.0 mm).
5. **Insulation.** UNINSULATED *as stated by the IFC* (`Insulation Thickness = 0`); a real installation may differ.
6. **Run.** 14.64 m, 9 IFC elements (5 segments + 4 fittings). **Connectivity is geometric inference (non-ambiguous edges only): the Eng-MEP model contains no IFC port connections.**
7. **Regions.** Horizontal 10.43 m, vertical 3.84 m, sloped 0. Five design regions: R1 horizontal (0-10.33 m, with in-plane bends), R2 bend H->V, R3 vertical riser, R4 bend V->H, R5 0.28 m horizontal stub.
8. **Fittings.** 4 elbows (88.1 deg each). Boundaries: a reducer (TRANSITION) at the start, an unconnected end. No fitting disappeared from the stationing.
9. **Spacing evidence.** *Current PSK 7304 (5th edition 2023, 2024 version): SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE - no value inferred.* Used instead: Ahonen (2021) Appendix 1, which reproduces **PSK 7304:2018**: DN100, liquid, pinned
   support = **4.2 m** (rigid 6.3 m) as **ENGINEERING_GUIDANCE from a superseded edition**; the pinned mode is a registered assumption. Vertical factor 1.6-1.7 x and bend correction factors are recorded but NOT applied (bend values not available).
10. **Clamp candidates.** 216 pipe-clamp rows: **5 dimensionally compatible** (FGRS 108-115, FRS 108-116 x3, FRS-L 110-119; all M8/M10), 197 incompatible, 14 insufficient evidence. Near miss rejected by the exact range comparison: **FTSR/FTSN 108-114 mm
    (the pipe is 0.3 mm larger)** and the FRS Triple 108-114 clamps.
11. **Selected product.** fischer **FGRS** pipe clamp 108-115 mm, M8/M10 Universal, insulating lining. Reason: narrowest documented range among the compatible ones (stated tie-break). This is DIMENSIONALLY_COMPATIBLE only.
12. **Manufacturer article.** 562459. 13. **Dahl LVI.** 3285266 (distributor identity only). The rod: fischer G M10 (79744/79745/557092, no Dahl LVI found in the supplied catalogues).
14. **Attachment strategy.** B_ROD_TO_OVERHEAD_HOST: clamp -> M10 thread -> G M10 rod (0.60 m, 1 m stock) -> fixing (UNSELECTED) -> roof deck (IfcSlab "EPDM membrane on rigid insulation on metal deck", a GEOMETRIC_HOST_CANDIDATE).
    The beam-clamp strategy (TKL M10 article 79688, LVI 3219004, flange 0-20 mm) is implemented for I-sections with a known flange thickness but was not triggered; FUS/FLS rails and direct clamping are not documented for pipes.
15. **Initial stations.** C1 (greedy, 3 supports): 0.10, 4.30, 8.50 m; C2 (with slack): 4 supports. C1 chosen (fewest host/path failures).
16. **Host failures.** 0 in V1 (a roof deck lies 0.6 m above the pipe along the whole horizontal region).
17. **Collisions.** V1: 1 BLOCKING - the clamp envelope at 0.10 m against the start reducer; 3 CLEARANCE_WARNINGs of the rod paths. Final: 0 blocking.
18. **Relocations.** 1: SUP-G-001 0.10 -> **0.50 m** (+0.40 m), then spacing, host and clash were revalidated.
19. **Final support count.** 3 gravity supports (0.5, 4.3, 8.5 m; gaps 3.8 and 4.2 m <= 4.2 m) + 2 restraint objects (SUP-R-001, SUP-R-003). **The riser and its bends are not supported by this design** (UNRESOLVED_VERTICAL_SUPPORT_DESIGN).
20. **Capacity checks available.** None. No clamp, rod, fixing or brace capacity is documented (the G rod has only strengths: A_s 58 mm2, f_ub 400 N/mm2, no recommended load): **CAPACITY_NOT_VERIFIED**. A static (gravity) demand per support is reported
    as a lower bound because component weights are unresolved.
21. **Assumptions.** 21 registered EXPERIMENTAL_ASSUMPTIONs: support mode pinned, steel/water density, end offset 0.10 m, overhang 0.5 x spacing, M10 rod thread, clamp proxy (40 mm wide, 20 mm margin), clearance 25 mm,
    relocation window 1.5 m, dry interior, **flow velocity 1.5 m/s, valve closing time 0.5 s, K = 2.2 GPa, E = 200 GPa**, screening length = run length, bend-force model, brace angles 30-60 deg step 5, brace attach height 50 mm, brace envelope 20 mm,
    restraint assignment (nearest support in the chain).
22. **Unresolved decisions.** Unresolved load cases: component weight, pressure thrust, thermal action, other static and dynamic actions. Thermal-movement review (fixed points, guides, sliding supports); the vertical riser (load path, fixed point, guides); support near
    elbows (FITTING_SUPPORT_RULE_NOT_DOCUMENTED); one bend load with no support in its chain (the 0.28 m horizontal stub) and the vertical bend components; fixing/anchor selection and engineering; brace member, size and capacity; the current PSK 7304 value.
23. **Final status.** V2 accepted with overall validation **UNRESOLVED** (0 FAIL). Engineering readiness: `GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED`. Demo milestones: GEOMETRICALLY_FEASIBLE yes; LOADS_DERIVED partly (gravity lower bound, water-hammer screening,
    bend loads; not all load cases); PRODUCTS_SELECTED clamp and rod (attachment and brace member not); MEMBER_CAPACITY_CHECKED no; ANCHOR_CAPACITY_UNRESOLVED yes; **FULLY_ENGINEERED no**.
24. **Runtime.** 33 s with warm caches; 359 s on the first run (ranking 199 s, geometry loading 155 s).

## Load-based function model (the architectural correction)
The design starts from the service, not from "diameter -> clamp": ServiceClassification (WATER, inferred, MEDIUM) -> 10 load cases -> required support functions per region -> product assemblies. For the horizontal region VERTICAL_LOAD_SUPPORT is REQUIRED
(spacing rule chain GRAVITY_SUPPORT_SPACING); lateral/axial/dynamic restraint are separate objects with their own rule chains (LATERAL_RESTRAINT_SPACING, DYNAMIC_RESTRAINT_REQUIREMENT: NOT_DOCUMENTED) and FIXED_POINT/GUIDE/SLIDING are
REVIEW_REQUIRED (THERMAL_MOVEMENT_REVIEW_REQUIRED). Before the demo screening, water hammer was UNRESOLVED ("the absence of a calculated load is not zero"); the registered assumptions turned it into a derived load, and the restraint functions became REQUIRED.

## Demo water-hammer screening (all numbers are deterministic Python)
Wave speed a = 1361 m/s (Korteweg, from the IFC pipe data and assumed K, E); critical time 2L/a = 0.022 s < closure 0.5 s -> **gradual closure (Michaud)**: delta_p = 2 rho L v / t_c = **87.9 kPa** (DERIVED_VALUE; the inputs are EXPERIMENTAL_ASSUMPTIONs).
Screening restraint load: unbalanced bend force F = dp x A x (d_in - d_out) at every elbow, simultaneously: **710 N** per 88 deg bend (including a vertical component at the riser bends). Assigned to the nearest gravity support of the same chain:
SUP-R-001 **1004 N** horizontal, SUP-R-003 **710 N**. This is a screening load to exercise the workflow, not a surge or pipe-stress analysis.

## Braces and combined reactions
Directional ray search (14 candidates per support: 7 angles x tension/compression), whole-path clash check, N = F_h / cos(theta) from the actual geometry. SUP-R-001: 3 valid / 11 rejected (7 because a tension brace would unload the hanger rod below zero, 4 blocked);
selected **compression brace 50 deg, 0.72 m, 1561 N** to the roof deck. SUP-R-003: **tension brace 30 deg, 1.11 m, 819 N** to the roof deck. Gravity and brace forces are recorded together at the assembly (rod tension, resultant on the structure; equilibrium
residual < 0.05 N). Compression-brace buckling, member capacity, anchors: NOT checked / NOT_ENGINEERED.

## What this does and does not show
- Deterministic product selection, stationing, host search, full attachment-path clash checking and relocation work automatically on a real pipe run, with complete provenance.
- The result depends on guidance from a superseded standard edition, on 21 registered assumptions and on a roof deck as host; it is not a code-compliant or fully engineered design.
- Case A was *not* simpler to engineer: it needed a function/load-case model that exposed restraint, thermal and riser questions the evidence base cannot answer. Whether it is simpler to automate than case B stays a hypothesis.
- Geometry of clamp and brace is a proxy (no manufacturer CAD); the catalogue prints no clamp dimensions or capacities; the "eristetty" wording describes the clamp lining, not the pipe insulation.
