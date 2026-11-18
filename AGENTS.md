# AGENTS.md - guidance for AI coding agents and future LLM agents

## Non-negotiable rules

1. **LLMs are never authoritative** for geometry, coordinates, loads, product capacities, clash detection or
   engineering constraint validation. These come from deterministic Python tools with tests.
2. **Preserve provenance** (`IFC | CATALOG | RULE | DERIVED | ASSUMPTION`) on every important derived value. Use
   `Sourced[T]`; never strip provenance when copying values.
3. **Never invent missing values.** Missing IFC data stays `None`; report it. No mock outputs that look like real
   engineering results.
4. **Never promote an inferred connection to an IFC-known one.** Edge `source = "GEOMETRIC_INFERENCE"` is permanent.
5. **Do not claim** structural engineering or code-compliant design.
6. Do not download IFC models or other data silently.

## Current scope

Sprints 0-2 are implemented (foundation, IFC extraction, topology). Do not add support placement, optimisation,
product selection or LLM agents unless the task explicitly says so.

## Working conventions

- Python 3.12+, `src/` layout, `python -m pytest` must pass; add tests with synthetic IFC from
  `tests/fixtures/builder.py` rather than relying on large external models.
- All lengths are metres in the documented coordinate system (`docs/ASSUMPTIONS.md`). Convert IFC units explicitly.
- Keep analysis separate from visualisation; keep deterministic code separate from any future LLM code.
- Do not create empty modules; placeholders only where they clarify the architecture.

## Future agent tool contract (design intent)

Agents will receive typed, read-only tool functions (e.g. `get_topology_summary`, `list_ambiguous_connections`)
that return the pydantic models above, including provenance. Any value an agent writes back must be validated by
the deterministic layer and tagged `ASSUMPTION` or `RULE` as appropriate - never `IFC`.

## Duct support constructability R03

Trace the documented load path from duct through clamp, hanger or bracket, and fixing to the intended structural
substrate. `IfcRelAggregates` proves membership, not a physical connection; nearby geometry identifies only a
potential substrate. Include design details for fixings without separate IFC geometry. Give R03 `PASS` only after
the complete path, fixing suitability, and installation/tool access are verified; give `FAIL` for demonstrated
conflicts and `REVIEW` for missing evidence. For `CLAMP_ONLY_NO_HOST`, state that only a schematic clamp is modeled,
keep `measured_mm` null, and request the intended support detail plus the corresponding structural model or drawing.
See `iv_kannakkeiden_rakennettavuustarkastus.md` for the full rule and output contract.
