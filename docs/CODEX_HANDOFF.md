# Handoff (end of Sprint 5)

**Branch:** `main` (origin: github.com/EelonL/MEP-support_agents). Sprint 4 = `42c3004` (pushed). Sprint 5 is one local commit on top, **not pushed**. Do not start Sprint 6 without instruction.

## Scope implemented
- Sprints 0-4 unchanged: IFC extraction + topology; Walraven/Fischer manufacturer layer; Sprint 3.6 evidence chain (ETS NORD, Fischer FUS, Dahl); Sprint 4 segment-level demo design (`outputs/design_sprint4/`, baseline - never edited).
- Sprint 5 (`src/mep_support/runs/`, `src/mep_support/agents/`):
  - `runs/model.py` DuctRun reconstruction from IFC port connectivity, stationing across fittings, station<->XYZ. Fitting paths are constructed (arc/Bezier from adjacent axes), confidence MEDIUM.
  - `runs/zones.py` SupportZones (fittings and non-horizontal segments UNRESOLVED; no invented fitting rules) and 4 candidate-layout strategies.
  - `runs/spatial.py`, `runs/obstacles.py` mesh scene (HVAC, MEP, ELE, Arch, CON), vertical host rays, rod/channel swept-volume clash checks (BLOCKING / CLEARANCE_WARNING / TOUCHING_TARGET_HOST / EXPECTED_ASSEMBLY_CONTACT).
  - `runs/support_design.py` two-rod trapeze geometry, loads/capacity (reuses Sprint 3.6 `check_fischer_channel`), `validate_layout`, relocation, `revision_step`, global replan (`feasibility_map`, `replan_global`).
  - `runs/context.py` duct mass without Walraven (EXPERIMENTAL_ASSUMPTION, see below). `runs/report.py` BOM, "why this support", evidence graph.
  - `agents/session.py` 20 typed tools (arguments = ids/enums only, no numbers), `agents/policy.py` deterministic manager, `agents/openai_manager.py` optional OpenAI Agents SDK manager (never run live), `agents/events.py` event stream, `agents/server.py` + `ui.py` live demo, `agents/replay.py` offline replay, `agents/outputs.py` all output files.

## Architecture decisions
- LLM never authoritative: all numbers come from deterministic code; the manager picks tools. Tool schemas are tested to contain no numeric fields. Unregistered assumption ids are rejected.
- One manager + typed tools grouped into 5 specialist responsibilities (no multi-agent theatre). The default policy is rule-based so runs are reproducible; the LLM manager uses identical tools.
- Constraints are never weakened to get a result: infeasibility is reported with causes. Spacing 2.0 m etc. are registered EXPERIMENTAL_ASSUMPTIONs (`DesignSession._build_registry`).
- Evidence classes (`design/tagged.py`): VERIFIED_SOURCE_DATA / UNVERIFIED_SOURCE_DATA / ENGINEERING_GUIDANCE / EXPERIMENTAL_ASSUMPTION / DERIVED_VALUE; an assumption cannot cite a source.

## Result of the real run (Medical Clinic, Second Floor, 17.0 m run)
No feasible layout under the registered constraints (FAIL). See `outputs/design_sprint5/findings.md`. 0 successful relocations (logic is covered by synthetic tests), 1 revision (global replan), best-effort 4 supports shown as NOT a valid design.

## Tests
`pytest` all green (see commit message for counts); 1 optional integration test skipped without `OPENAI_API_KEY`. No test needs a network, a live LLM or the IFC files (the Sprint 5 tests use synthetic meshes).

## Commands
```
python -m mep_support design-s5                  # headless run, prints the live event stream, writes outputs/design_sprint5/
python -m mep_support demo-s5                    # starts the design and a local live view at http://127.0.0.1:8765/
python -m mep_support design-s5 --llm            # OpenAI Agents SDK manager (pip install -e .[agents]; needs OPENAI_API_KEY) - untested live
```
`outputs/design_sprint5/demo.html` replays the recorded events with real timestamps (needs `plotly.min.js` next to it; written automatically, git-ignored). First run loads ~1250 meshes from the IFC models (cached in `outputs/.cache/obstacles`, ignored).

## Known blockers / caveats
- Current Finnish spacing (RT 103447) is not accessible; 2.0 m is an assumption. Rod tension capacity, load-case mapping, rods per support, support rules near fittings and for vertical ducts: undocumented.
- No manufacturer CAD; channel/rod geometry is a simplified envelope (rod radius 5 mm, channel half-section 20.5 mm).
- Duct mass is experimental (bare 0.7 mm steel, no insulation); not conservative if the duct is insulated.
- Run reconstruction treats a tee/takeoff where the run is the branch as a boundary and stops at any size change; fitting centre-lines are constructed.
- Obstacle geometry only covers elements near this run; IfcOpeningElement/IfcSpace are skipped; ceilings (IfcCovering) count as architecture obstacles.
- Nothing is human-verified; the verification queue (Sprint 3.6) is untouched.

## Recommended next sprint
(1) Obtain the current Finnish spacing source or a human decision on the registered assumptions and verify the top verification-queue items. (2) Add documented alternative assemblies for crowded ceilings (e.g. other hanger types, single-sided or wall-mounted supports) as evidence-backed options the agent can choose between. (3) Let the optimizer consider support-point clustering and rod offsets as registered, evidence-checked options. (4) Run the LLM manager live and compare it with the deterministic baseline on the same tools.
