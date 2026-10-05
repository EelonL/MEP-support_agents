# Research concept

## Question

Can an agentic LLM workflow improve automated MEP support (hanger / bracket / trapeze) design **when it is
constrained to the same deterministic geometry and validation tools** as a conventional rule-based pipeline?

The long-term system combines IFC semantic and geometric reasoning, deterministic engineering rules, product
catalogue data, constraint optimisation, and LLM agents for planning, interpretation and QA.

## Experimental design

**Baseline A - deterministic rule-based support design.** A fixed pipeline: IFC extraction -> topology -> rule-based
support placement -> catalogue selection -> deterministic validation. No LLM. Fully reproducible.

**Future Treatment B - agent-assisted hybrid design.** LLM agents plan, interpret ambiguous model situations
(e.g. which ambiguous connection is real, how to treat an unclassified element) and perform QA. They act **only
through the same deterministic tools** as Baseline A for geometry, coordinates, loads, product capacities, clash
detection and constraint validation. Agents propose; tools decide.

Both arms share the extraction, topology and validation code in this repository, so any measured difference is
attributable to the agentic layer and not to different geometry handling.

Candidate comparisons (to be fixed before running, not yet implemented): validation pass rate, number of
unresolved ambiguities, support count / material, run-to-run variability, cost, and human-review effort.

## Scope of this repository today

Only the shared foundation (Sprints 0-2): IFC extraction with provenance and a MEP network graph that separates
IFC-known from geometrically inferred connectivity and reports ambiguity explicitly. Baseline A and Treatment B do
not exist yet.

**No claim is made that the system performs structural engineering or code-compliant support design.** Nothing here
computes loads, spans, capacities or utilisation.

## Evidence chain (Sprint 3.6)

A support design decision is only as good as the evidence behind it. For one real rectangular duct the agent must construct
and reason over a **traceable evidence chain** that draws on several independent authorities, each kept distinct:
IFC (duct geometry), manufacturer documents (installation rules, channel capacity), manufacturer CAD (geometry),
a distributor catalogue (Finnish product identity only), and engineering guidance/standards (support spacing).
No single source is sufficient: a distributor is never an authority for capacity, smoke-duct rules never apply to normal
ventilation ducts, and support-member span is not MEP support spacing. Missing evidence propagates through the evidence
graph to every decision that depends on it, and values are never marked verified automatically.

Result on the Medical Clinic case: readiness NOT_READY (current Finnish spacing source not accessible, assembly and
load-case mapping undocumented). See `outputs/manufacturer_sprint36/findings.md`.

**No claim is made that the output is a code-compliant design.**

## First automated design (Sprint 4)

One real duct segment is designed end to end (layout, loads, channel and joint checks, host candidates, BOM). Every value carries one of
VERIFIED_SOURCE_DATA, UNVERIFIED_SOURCE_DATA, ENGINEERING_GUIDANCE, EXPERIMENTAL_ASSUMPTION or DERIVED_VALUE, and an assumption can never be
tagged as source data. The Sprint 3.6 evidence gate stays NOT_READY: the demo replaces each blocker with an explicit experimental assumption
(spacing, load case, rod count) and does not claim to have resolved it. **No code compliance is claimed.** See `outputs/design_sprint4/findings.md`.

## Run-aware agentic design (Sprint 5)

The design unit is now a continuous duct run reconstructed from IFC connectivity, not an isolated segment. A manager (a deterministic rule-based policy by default; an LLM
manager through the OpenAI Agents SDK is implemented but was not run live) orders typed deterministic tools: run analysis, evidence retrieval, support planning, spatial validation and
engineering review. The manager never supplies a number: tool arguments are identifiers and enums, and a value without evidence can only enter as a registered EXPERIMENTAL_ASSUMPTION or as an
UNRESOLVED decision. Every step emits a real-time event, and every decision keeps its evidence chain (assumptions, source documents, relocation and revision records). On the real run
the result is an infeasible layout reported with its causes; constraints are not weakened to obtain a design. **No claim is made that any result is a code-compliant design.**
See `outputs/design_sprint5/findings.md` and `docs/CODEX_HANDOFF.md`.

## Emerging experimental cases (Sprint 5.5)

**CASE A - pipe support design (research hypothesis: relatively deterministic, high automation potential).** The measured pipe outside diameter, material and orientation select clamp families
from a structured catalogue by deterministic range comparison; spacing comes from a rule base whose authority is explicit (current PSK 7304: value not available; thesis tables as
ENGINEERING_GUIDANCE). **CASE B - rectangular duct support design (Sprint 5: spatially constrained, assembly and host selection harder).**

This is recorded as a hypothesis, not a finding. What the first real run of Case A showed: clamp-size selection, stationing, host search and clash checking were fully automatic and reproducible,
but "diameter -> clamp" is only dimensional compatibility. Before any product is chosen the system must derive the service, the load cases and the required support functions; for a pressurised
hydronic pipe that exposed restraint, thermal and vertical-riser questions the evidence base cannot answer (a DEMO water-hammer screening with registered experimental assumptions was used to exercise
the workflow). The case is therefore automatable for gravity supports and unresolved for full engineering; whether it is *simpler* than Case B has to be judged on more runs. See
`outputs/design_sprint55/findings.md`. **No claim is made that any result is a code-compliant or fully engineered design.**

## Reproducibility

- Deterministic code paths; no randomness. Fixed canonical sign for axes.
- Tolerances are explicit parameters recorded in every inferred edge and in the exported JSON `config`.
- Input model path and schema are recorded in the inspection report; the environment is pinned in `README.md`.
- Intermediate results (extraction, report, graph, diagnostics) are exportable and inspectable.

## Data

Intended dataset: buildingSMART / NIST Medical Clinic IFC (MEP-containing variant). Not bundled, not downloaded
automatically. Findings about the actual file are to be added here after the first real run.
