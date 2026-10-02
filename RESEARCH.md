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

## Reproducibility

- Deterministic code paths; no randomness. Fixed canonical sign for axes.
- Tolerances are explicit parameters recorded in every inferred edge and in the exported JSON `config`.
- Input model path and schema are recorded in the inspection report; the environment is pinned in `README.md`.
- Intermediate results (extraction, report, graph, diagnostics) are exportable and inspectable.

## Data

Intended dataset: buildingSMART / NIST Medical Clinic IFC (MEP-containing variant). Not bundled, not downloaded
automatically. Findings about the actual file are to be added here after the first real run.
