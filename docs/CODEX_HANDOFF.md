# Handoff (end of Sprint 5.5)

**Branch:** `main` (origin: github.com/EelonL/MEP-support_agents). Pushed up to Sprint 5 (`def4a96`). Sprint 5.5 is one local commit on top, **not pushed**. Do not push or start Sprint 6 without instruction.

## Earlier sprints (unchanged outputs)
Sprints 0-3.6 (IFC extraction, topology, manufacturer/evidence layers), Sprint 4 (`outputs/design_sprint4/`, duct segment demo), Sprint 5 (`outputs/design_sprint5/`, duct run, infeasible, agentic). These outputs are baselines: never edit them.
Sprint 5 code was only *generalised* (adapter hooks in `runs/support_design.py`, fitting classification in `runs/model.py`); its decisions and metrics were re-run and are identical (tested by comparing stations and metrics).

## Sprint 5.5: pipe-support reference case (Case A)
- `catalog/pipe_catalog.py`: structured extraction of the Dahl/Fischer 2025 catalogue (608 rows: LVI, PIKA, article, OD range, thread, lining, beam-clamp flange range). Orientation, capacity and pipe-material restrictions are NOT_DOCUMENTED for every row.
- `pipes/rules.py`: `PipeSupportRule` model. Current PSK 7304 = `SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE` (public PSK pages, 5th ed. 2023 / 2024 version); thesis Appendix 1 (PSK 7304:2018 tables, DN20-400, gas/liquid, pinned/rigid, insulation factors) = ENGINEERING_GUIDANCE; related PSK 73xx standards recorded by title only.
- `pipes/model.py`: `PipeRun`, orientation (3 / 87 deg thresholds, measured axis only), `PipeSupportDesignRegion`. **Eng-MEP has no IFC port connections: connectivity is geometric inference, non-ambiguous edges only.**
- `pipes/selection.py`: deterministic ranking of 2487 reconstructed runs (eligibility needs a spacing evidence path). Selected `PIPE-8f3f9942`: Hydronic Return, carbon steel DN100 (OD 114.3 mm), 14.6 m, 4 elbows, 10.4 m horizontal + 3.8 m riser.
- `pipes/functions.py`: **load-based function model** - ServiceClassification, 10 load cases (APPLICABLE / NOT_APPLICABLE / UNRESOLVED), RequiredSupportFunction per region with separate rule chains, BraceRequirement/BraceCandidate. Functions come before products.
- `pipes/products.py`: deterministic clamp/beam-clamp queries -> COMPATIBLE / POSSIBLY_COMPATIBLE / INCOMPATIBLE / INSUFFICIENT_EVIDENCE; "compatible" = `DIMENSIONALLY_COMPATIBLE` only, `engineering_suitability = NOT_ESTABLISHED`. Selected FGRS 108-115 mm, article 562459, Dahl LVI 3285266.
- `pipes/restraint.py`: DEMO water-hammer screening (Korteweg wave speed, Joukowsky / Michaud), bend forces F = dp A (d_in - d_out), directional brace candidates (N = F_h / cos theta), combined reactions. Inputs = registered EXPERIMENTAL_ASSUMPTIONs, results = DERIVED_VALUEs.
- `pipes/design.py`, `pipes/bracing.py`, `pipes/report.py`, `pipes/scene.py`: zones/chains, clamp + vertical rod + host geometry, validation, evidence graph, BOM, why-this-support. Gravity supports are `SUP-G-nnn`, restraints `SUP-R-nnn` (separate objects).
- `agents/pipe_session.py` (22 typed tools, ids/enums only), `pipe_policy.py` (rule-based manager), `pipe_outputs.py`; the same `EventBus`, server and page as Sprint 5 (page extended with product selection, braces, pipe inspector).

## Architecture decisions
LLM never authoritative (no numeric tool arguments, tested). Constraints are never weakened. Evidence classes: VERIFIED_SOURCE_DATA / UNVERIFIED_SOURCE_DATA / ENGINEERING_GUIDANCE / EXPERIMENTAL_ASSUMPTION / DERIVED_VALUE; an assumption cannot cite a source and a calculated force is never an assumption.
The Sprint 5 relocation / revision / replanning engine is reused through `ctx.adapter` (build, validate, violations, replan, stretches).

## Real result (Medical Clinic)
Gravity supports at 0.5 / 4.3 / 8.5 m (one relocation 0.1 -> 0.5 m because of a reducer clash), 2 DEMO braces, riser/fixed points/guides/thermal/anchors/capacities unresolved. Validation UNRESOLVED, readiness `GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED`, **not FULLY_ENGINEERED**. See `outputs/design_sprint55/findings.md`.

## Tests
`pytest`: all green (see the commit message for the counts); 1 optional live-LLM test is skipped without `OPENAI_API_KEY`. No test needs a network, a live LLM or the IFC files.

## Commands
```
python -m mep_support design-s55     # headless pipe case, prints the event stream, writes outputs/design_sprint55/ (35 s warm, ~6 min first run)
python -m mep_support demo-s55       # live view at http://127.0.0.1:8766/ (starts the design immediately)
python -m mep_support design-s5      # duct case (Sprint 5)
```
The first run ranks all pipe runs (4 min) and loads geometry (3 min); caches live in `outputs/.cache` (git-ignored).

## Blockers / caveats
Current PSK 7304 value unavailable; spacing is superseded-edition guidance. Insulation, medium, temperatures, pressure, valve data are not in the IFC (assumed or unresolved). Host is a roof deck (fixing unselected). No manufacturer CAD; clamp is a proxy. Compression-brace buckling, brace members and anchors not engineered.
Fitting-to-fitting adjacency (elbow directly next to a tee) ends a run; reducers end a run.

## Recommended next experiment
Run the same case with the LLM manager (same tools, same assumptions) and compare decisions; then add a second steel run (e.g. PIPE-678cf7aa) and a documented fixing/anchor product with capacities so MEMBER_CAPACITY_CHECKED can become true for at least the gravity path.
