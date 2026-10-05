# Sprint 5 findings - run-aware agentic support design (Medical Clinic, Eng-HVAC, Second Floor)

Brief: `data/briefs/research_demo_brief_v1.json` (v1.0, recorded in `brief.json` with its SHA-256). Started from the brief, no manual step.
Manager: **deterministic rule-based policy** (`deterministic_manager_v1`), not an LLM. The OpenAI Agents SDK manager exists (`openai_manager.py`) on the same typed
tools, but it was **never run live** here (no API key); only its construction and schemas are tested. Treat "agent decisions" below as policy decisions.

## Result: NO FEASIBLE LAYOUT under the registered constraints. Final status FAIL; no layout is accepted.

1. **Run.** 16.995 m, 5 IFC elements: 3 linear segments, 2 elbows (arc paths constructed from the adjacent axes, confidence MEDIUM). Starts at a rectangular takeoff, ends at a tee
   (the run is the branch of both junctions), 5 branches/taps recorded and not traversed. The first 2.2 m (vertical riser + elbow) are UNRESOLVED zones.
2. **Fittings.** 2 elbows in the run; the boundary fittings are a takeoff and a tee. No authoritative rule exists for supports near fittings, so those zones are UNRESOLVED.
3. **Initial layout.** 4 candidate layouts (32 candidate supports). V1 (greedy farthest, 9 supports) was chosen because it had the fewest infeasible supports (6 of 9 had no feasible host/path).
4. **Host failures.** At 248 grid stations only 93 are feasible. No structural host exists above stations about 4.9-7.3 m (the roof edge around the first elbow).
5. **Collisions.** V1 had 9 BLOCKING collisions: rods through other ducts (Eng-MEP duct 570026 beside the first segment, a duct 569296, round takeoffs, a flex duct near the tee) and a channel against a partition wall.
   Clearance warnings: 14. Rods reaching their host are TOUCHING_TARGET_HOST (not clashes).
6. **Relocations.** 0 succeeded: within the registered +/-1.5 m window every alternative was blocked or broke the spacing, and no insertion repaired it. Every local attempt is logged (`RELOCATION_TRY`).
7. **Revisions.** 1 stored revision (REV-1, V1 -> V2): the global replan, which tested all stations and found no layout satisfying the spacing. Local repairs failed for 13 FAIL checks first.
8. **Final support count.** V2 shows 4 individually feasible supports (stations 7.55, 9.55, 11.55, 13.20 m) - a best-effort picture, **not a valid design**.
9. **Spacing validation.** FAIL: start overhang 7.55 m and end overhang 3.80 m exceed the registered 1.0 m. The two stretches (0-7.55 m, 13.2-17.0 m) cannot be bridged at 2.0 m, 2.5 m or 3.0 m spacing
   (checked): causes are other ducts in the rod paths and no host above.
10. **Capacity checks available.** For the 4 best-effort supports: channel utilisation 0.054-0.058 (digitised LC1 chart, experimental load case, experimental duct mass); rod-joint 0.012-0.013 of a pipe-clamp recommended value whose
    applicability is not established. **Rod tension capacity: not documented, not checked.** The mass is about 17x below channel failure, so the capacity checks are not what limits this design.
11. **Assumptions used (11, all EXPERIMENTAL_ASSUMPTION):** spacing 2.0 m, end offset 0.30 m, end overhang 1.0 m, 2 rods, rod offset 50 mm, channel overhang 100 mm, load case LC1, duct mass 9.89 kg/m,
    clearance warning 25 mm, relocation window 1.5 m, straight horizontal segments allowed.
12. **Unresolved decisions.** Rod capacity; supports at/near elbows and the vertical riser (3 UNRESOLVED zones); assembly completeness (rods per support, attachment, FAW/nut count); duct weight carried by no support in unresolved zones;
    current Finnish spacing (RT 103447 not accessible); load-case mapping; the infeasible layout itself.
13. **BOM (of the best-effort V2 only):** 2 x FUS 41/2,5 3 m (LVI 3219073), 5 x G M10x1000, 3 x G M10x2000, 8 x FCN Clix (LVI 3285162, quantity assumed), 8 x FAW (quantity assumed). Not a purchasable design.
14. **Evidence completeness.** 5 source-backed inputs (all UNVERIFIED_SOURCE_DATA, none human-verified), 1 ENGINEERING_GUIDANCE (secondary, superseded; context only), 11 experimental assumptions.
    Nothing is VERIFIED_SOURCE_DATA.
15. **Runtime.** 46-123 s observed end to end across runs (geometry loaded from the local cache; a cold geometry cache takes several minutes more); 505 events, 43 tool calls.

## Duct mass (Walraven dependency removed)
The IFC has no material or mass for the duct and its Insulation property holds only the duct size (no insulation modelled). A mass can be computed from perimeter x sheet thickness x density, but the thickness comes from a
conditional ETS NORDrect statement (the IFC does not say the duct is NORDrect) and no project source gives a density, so the 9.89 kg/m is an **EXPERIMENTAL_ASSUMPTION**: bare galvanised steel (0.7 mm, 7850 kg/m3), no
insulation, flanges or joints. The Sprint 4 Walraven weight (22.4 kg/m, another manufacturer's duct) is not used. The lower mass makes loads about 2.3x smaller than in Sprint 4; this is not conservative if the duct is insulated.

## Sprint 4 re-checked (read-only, `sprint4_baseline_recheck.json`)
Only 3 of the 6 Sprint 4 supports pass the Sprint 5 rod-path and channel checks: Sprint 4 checked hosts only. The Sprint 4 outputs were not modified.

## What this does and does not show
- The deterministic checks are the authority; the manager only orders tool calls. The tool schemas contain no numbers (tested).
- The negative result depends on the registered constraints, the duct run chosen, and the model's crowded service space above it. It is not a claim that the duct cannot be supported in reality: other assemblies (e.g. hanging from the other ducts'
  supports, wall brackets) are not documented in the evidence base and were not considered.
- Geometry of the channel and rods is a simplified envelope (no manufacturer CAD); the rod envelope is a 5 mm radius swept volume sampled every 10 mm; the channel envelope has the half-section radius.
- No anchor/fixing is designed; hosts are GEOMETRIC_HOST_CANDIDATEs. Not a code-compliant design.
