# Technical documentation

## Architecture

The repository is a Python 3.12+ research toolkit for inspecting IFC MEP models and studying support layouts. Its core is deterministic: Python reads IFC data, computes geometry and topology, evaluates evidence and rules, and records validation results. The UC1 interface calls its support-study functions through a local MCP server. Separately, a run-level manager can order typed design tools; its default policy is deterministic, and an OpenAI Agents SDK manager is optional. Neither MCP nor an AI manager supplies measured geometry, loads, capacities, or validation outcomes. The two interfaces display results and support review. Neither a rendered support nor a calculated candidate establishes structural suitability or code compliance.

```text
Local IFC files and documented catalogue/rule sources
    │
    ├─ ifc/ + geometry/ ──> typed extraction, world-space geometry, provenance
    │                         │
    │                         ├─ topology/ ──> graph + diagnostics
    │                         └─ research/ ──> alignment and host candidates
    │
    ├─ catalog/ ──────────> cited products, rules, applicability, readiness
    │
    └─ design/, runs/, pipes/, supports/
          └──────────────> candidate layouts, checks, unresolved decisions
                                 │
                    ┌────────────┴────────────────┐
                    │                             │
            UC1 Dash UI → local MCP tools   agents/ DesignSession
            (study calls only)             deterministic policy or
                    │                       optional LLM manager
                    └────────────┬────────────────┘
                                 │
                    JSON/GraphML/HTML, CLI, Dash UIs,
                    optional schematic IFC study exports
```

The main package is `src/mep_support/`. `src/ui/` is a general Dash model explorer, while `src/ui_uc1/` is a BIM4LCA 302TK01 case viewer and support study. `data/` holds local inputs and normalized manufacturer evidence; `outputs/` holds research artifacts and caches. The CLI entry point is `python -m mep_support` (also installed as `mep-support`). The older `ARCHITECTURE.md` and parts of `README.md` describe Sprints 0–2 and contain stale scope statements; the modules and case documents listed below describe later experiments.

### Core data flow

1. **Extract.** `ifc.extract.extract_model` reads flow elements, systems, storeys, ports, properties, units, and structural/spatial counts. `geometry/` obtains IFC tessellations and derives axes and bounds. `domain.py` separates IFC source fields from derived geometry and assumptions. Failed geometry and absent fields are reported explicitly.
2. **Connect.** `topology.builder.build_topology` creates a `networkx.MultiGraph` of physical elements. IFC port and element links remain distinct from `GEOMETRIC_INFERENCE` edges. Inference considers open points, domain and system compatibility, distances, and ambiguity; an inferred edge is never promoted to IFC evidence. `topology.io` exports JSON or GraphML, and `export.plotly_view` draws a debug view without performing analysis.
3. **Gather evidence.** `catalog/` ingests manufacturer and guidance data into typed, cited records, checks applicability, performs supported calculations, and reports readiness or missing evidence. `research/` probes source model quality, coordinate alignment, and nearby host geometry. A geometric hit identifies a possible substrate, not an approved fixing.
4. **Study candidates.** `design/` contains a single rectangular duct segment study; `runs/` reconstructs and studies continuous duct runs; `pipes/` covers the experimental pipe case. These paths generate candidates, calculate supported quantities, test spatial constraints, and preserve assumptions and unresolved decisions. `supports/` identifies modeled duct supports and performs conservative constructability checks.
5. **Orchestrate and present.** In UC1, the Dash callback calls `ui_uc1.mcp_study` through the Python MCP SDK for one segment or the focused area; those tools invoke the existing deterministic study functions. In the separate run-level workflow, `agents.session.DesignSession` exposes typed tools for run analysis, evidence, planning, spatial validation, and review. `agents.manager` runs a deterministic policy by default. `agents.openai_manager` can choose the same tools when the optional `agents` dependency and API key are available. Exporters create review artifacts, including schematic IFC candidates where applicable.

### Trust and provenance boundaries

`provenance.Sourced[T]` holds a value, `IFC | CATALOG | RULE | DERIVED | ASSUMPTION` tag, origin, and optional unit. Important values must retain that information when copied or serialized. Later design studies also use `design.tagged.Tagged` and catalog citations to distinguish verified source data, unverified source data, guidance, experimental assumptions, and derived results. These labels have different meanings and must not be silently collapsed into “verified.”

Lengths are in metres in the IFC project's composed global Cartesian coordinates. IFC units are converted explicitly. Map conversion and true north are detected but are not applied; separate files must be aligned before cross-model spatial conclusions. See `docs/ASSUMPTIONS.md` for axis fitting, dimension precedence, and coordinate details. A missing IFC value stays `None` unless an explicitly recorded assumption is used in a research study. IFC models are not fetched by the core CLI without a user action.

## What the UC1 interface does

`ui_uc1` is a browser-based study of the 302TK01 supply-air duct in the BIM4LCA office model. When opened, it loads the selected building alternative, measures the third-floor duct and fitting geometry, and focuses the view on the 302TK01 duct and its nearby context. If the BIM4LCA files are absent from the local cache, the interface downloads the archive and reports its progress. The Concrete and Timber alternatives are treated as separate cases because their elements can share identifiers while occupying different positions.

The interface displays the duct as a three-dimensional model that users can rotate, zoom, and inspect. Clicking an element shows its IFC source information. It also shows connection links and review issues, such as duct ends without a recorded connection and places where several connections are geometrically possible. A nearby connection is presented as an inference, not as a confirmed physical joint. Elements whose solid geometry cannot be read remain visible as reference markers and are reported as incomplete data.

The support-study tab lets a user study one visible duct segment or all segments in the focused area. For a rectangular duct, the program uses the measured geometry and available local evidence to calculate a research support layout. For a horizontal round duct, it proposes support stations using an explicitly stated spacing assumption and searches for possible overhead slabs or beams. It records missing dimensions and unavailable evidence instead of filling them in. A segment without the necessary measured inputs is marked `BLOCKED`; a calculated candidate remains `UNRESOLVED` because its complete support and fixing have not been verified. The area study keeps blocked segments in its summary so they are not mistaken for completed designs.

### MCP boundary and AI use

The **Run study** and **Run study for all in the area** buttons call the `run_segment_study` and `run_area_study` MCP tools in `src/ui_uc1/mcp_study.py`. The Dash callback starts the call in a background worker. The MCP server and client run in the same Python process, so the analysed IFC case and caches stay in memory. The segment tool accepts a duct identifier only after checking that it belongs to the focused UC1 list; the area tool needs no argument. The server calls `design_case_segment` or `design_case_area` and returns a structured result with the same status, calculations, assumptions, and missing-evidence records as the deterministic functions.

This MCP connection provides a defined tool interface between the UC1 page and its study code. It does not connect to an external MCP service or call an AI model. The separate Sprint 5 LLM manager uses OpenAI Agents SDK function tools, not this UC1 MCP server. The IFC export button consumes the study result directly and calls the deterministic exporter; export itself is not an MCP tool. Thus, changing the transport for study requests does not change the authority or verification status of any engineering value.

#### MCP tools and calling functions

UC1 exposes two MCP tools. Both return a structured study result containing the calculation status and any recorded assumptions or missing evidence. The other functions in this table are local Python helpers that prepare and make the MCP call; they are not additional MCP tools.

| Function | What it does | When it is called |
| --- | --- | --- |
| `run_segment_study(element_uid)` — MCP tool | Confirms that the duct identifier is in the focused 302TK01 list, then calls the deterministic `design_case_segment` calculation for that segment. | After the user presses **Run study** and the UI has checked that the analysed IFC files are still current. |
| `run_area_study()` — MCP tool | Calls `design_case_area`, which studies every duct segment in the focused list and retains blocked or failed rows. | After the user presses **Run study for all in the area** and the same IFC file check passes. |
| `call_study(...)` — UI helper | Chooses the segment or area tool from the button request, creates the local MCP server, and starts the asynchronous call from the Dash worker thread. | Once for each accepted study button press. |
| `create_study_server(...)` — server helper | Registers the two MCP tools and gives them access to the already analysed case, progress reporting, and reusable caches. | Called by `call_study` for that study request. |
| `_call(...)` — client helper | Opens the in-process MCP client, invokes the chosen tool, checks for an MCP error, and returns the structured result to the UI. | Called by `call_study` after the server has been created. |

The **Export selected to IFC** and **Export all area supports** buttons do not call these tools. They use the most recent study result and run the deterministic IFC export code.

Users can export selected candidates to a separate IFC study file, or export an area set with a manifest of successful and failed segments. The original building IFC is not changed. Rectangular candidates are shown with simplified channel and rod geometry. Round candidates can be shown as schematic clamps when the duct's circular section is verified; otherwise they remain station markers. Optional preview rods and selected support details can make a proposal easier to inspect, but preview dimensions are assumptions and a nearby structural surface is only a possible fixing location. The export does not confirm that the support can carry the load, that a fixing is suitable, that installation tools can reach it, or that the arrangement meets a building code. Those questions remain for the documented constructability checks and engineering review.

### How the UC1 area support study runs

Before the user starts the support study, UC1 loads or retrieves the selected BIM4LCA case and analyses its IFC files. It extracts third-floor MEP elements, measures the available duct and fitting geometry, and builds a connection graph for the focused 302TK01 area. From this analysis it prepares the list of visible third-floor duct segments, including segments with incomplete study inputs. This initial work makes the model and issues available in the viewer; it does not calculate support positions, loads, or fixings. Cached analysis may be reused when the source files and relevant code have not changed.

When the user presses **Run study for all in the area**, the interface first checks that the analysed IFC files have not changed. It then calls the local `run_area_study` MCP tool, which studies each duct segment in that focused list separately. For every segment it checks the IFC duct type, required dimensions, measured horizontal axis, and usable geometry. A segment with insufficient inputs is recorded as `BLOCKED` with a reason. For a horizontal round duct, the study calculates station positions along the measured centreline from an assumed 2 m maximum spacing and 0.30 m end offset, then looks upward from the measured duct bounds for slab or beam geometry in the same IFC. These hits are possible hosts only; the study does not calculate a round-duct load, select a hanger or fixing, or check capacity. A missing IFC diameter remains missing and does not prevent the geometry-only station study when the source label identifies a round duct. For a rectangular duct, the study requires an exact duct-mass entry in the local evidence table and a supported normal-ventilation system classification. It then calculates candidate stations, tributary duct loads, channel and joint checks, two-rod positions, and possible overhead host hits using the documented research assumptions. It does not verify anchors, rod tension capacity, or clashes along rod paths. The area result reports each segment's status, candidate count, reason, and study time. Adjacent segments and fittings are not designed as one continuous supported run, and completed candidates remain `UNRESOLVED`.

When the user selects **Export all area supports**, UC1 uses the saved area-study results; it does not run the support study again. It obtains the selected source ducts' IFC triangle meshes, reusing cached viewer meshes where possible and measuring missing meshes in batches. The exporter checks that a source duct has usable geometry and that the IFC alternatives have not mixed duplicate duct identifiers. For each completed segment it creates a separate metre-based IFC4 study file containing generated supports, then combines the successful segments into `all.ifc`. A manifest records every attempted segment, including blocked segments and export failures. The source ducts are referenced by identifier but are not copied into these files, and the original IFC files are unchanged.

Export also calculates the geometry needed to draw each candidate. For rectangular ducts it checks that the saved rod positions agree with the measured axis and draws a simplified cross channel and rods only where the study found overhead host hits. For round ducts it checks the source mesh for a circular section. A verified section becomes a schematic clamp; a section that cannot be verified becomes a station marker. If preview rods are enabled, the default 1.0 m length and 8 mm diameter are recorded as visualization assumptions, with free rod ends. If the length field is cleared, export searches for a measured overhead hit, using an aligned structural IFC first when one is supplied, and derives the rod length from the clamp to that hit; without a usable hit, export asks for an explicit length. A supplied support detail may add hanger, bracket, and fixing geometry only after the intended structural element and geometry are checked. None of these drawn parts or geometric hits verifies the full load path, fixing suitability, tool access, or construction approval; R03 remains `REVIEW` until that evidence is established.

### How support rules are implemented and checked

The rules are implemented as Python functions with explicit inputs and recorded outcomes. IFC extraction provides dimensions, geometry, and identifiers; the catalogue layer provides cited product values and installation statements. Before a value is used, the code checks whether it applies to the duct shape, system, size, and calculation in question. For example, the rectangular UC1 study requires an exact duct-mass entry and a normal-ventilation system classification. A statement about a named manufacturer's round duct is shown as context when that product identity cannot be confirmed from the IFC; it is not applied as a rule. Missing or inapplicable evidence blocks the calculation that needs it or leaves its result unresolved.

Some UC1 placement values are research assumptions, not approved design rules. The round-duct study places stations using an assumed 2 m maximum gap and 0.30 m distance from each segment end. The rectangular study also records its spacing, end offset, rod count, and load-case mapping as assumptions. Deterministic functions then compute positions, tributary lengths, loads, and selected channel checks from those stated inputs. A channel or joint comparison can report whether a calculated demand is below the available table value, but its source quality and the assumed load-case mapping remain visible. The code does not turn that comparison into approval of the complete support. Round-duct candidates have no load or capacity calculation, and missing rod or fixing capacities are never filled in.

The separate `check-duct-supports` command applies the R01–R06 constructability rules to modeled support assemblies or exported study candidates. R01 measures overhead clearance only for the limited closed rectangular geometry it can verify; its 50 mm threshold is a project default, not a universal code value. R02 screens represented parts against surrounding geometry with bounding boxes, so an overlap is a contact candidate for review rather than proof of a clash. R03 examines the documented path from duct to clamp, hanger or bracket, fixing, and intended structural substrate. Assembly membership and a nearby slab or beam do not prove physical connection or fixing suitability. R04 reports proposed spacing but requires applicable project or product guidance before it can be accepted. R05 and R06 remain open when access, installation, load, fire, acoustic, or vibration evidence is missing. The checker is not run automatically by the UC1 study or its export; it must be invoked separately with the support IFC and, where available, the source HVAC and structural IFCs.

Each constructability rule returns `PASS` only for a condition the implementation can verify, `FAIL` for a demonstrated conflict, or `REVIEW` when evidence is insufficient. The overall result is `FAIL` if any rule fails, otherwise `REVIEW` if any rule remains open, and `PASS` only if every rule passes. Reported measurements include their source; an unmeasured value is `null`. In the current implementation, R03 does not verify fixing capacity or tool access, so a study candidate with only a schematic clamp remains `REVIEW` and asks for the intended support detail and the corresponding structural model or drawing. The exact rule wording and output fields are defined in `iv_kannakkeiden_rakennettavuustarkastus.md`.

## Package map

| Area | Main responsibility |
| --- | --- |
| `ifc/`, `geometry/`, `domain.py`, `provenance.py` | Typed IFC extraction, unit conversion, world geometry, source and derived records. |
| `topology/` | Network construction, inference configuration, diagnostics, serialization. |
| `research/` | Model probes, coordinate alignment, host feasibility, cached research geometry. |
| `catalog/` | Manufacturer and rule ingestion, source authority, verification, applicability, calculations, evidence graph, BOM and readiness. |
| `design/`, `runs/`, `pipes/` | Experimental segment, duct-run, and pipe-run support studies. |
| `supports/` | IFC support identification, load-path tracing, R01–R06 constructability reporting. |
| `agents/` | Typed session tools, deterministic manager, optional LLM manager, event trace and live review server. |
| `export/`, `ui/`, `ui_uc1/` | Views and study exports. UC1 calls its study functions through an in-process MCP server; presentation does not change analysis results. |

`optimisation/` and `validation/` do not constitute a general optimization or structural validation engine. The project-specific study and checker modules above implement their own bounded checks.

## Inputs, outputs, and entry points

Install the core with `python -m pip install -e .`; add `.[ui]`, `.[viz]`, `.[catalog]`, `.[cad]`, or `.[agents]` only for the corresponding optional features. The `ui` extra includes Dash, Plotly, and the Python MCP SDK required by UC1 support-study calls. IFC models normally live under `data/ifc/`, but the CLI accepts explicit paths. Manufacturer records are under `data/manufacturers/` and Finnish guidance under `data/standards/finland/`; the manifest, extracted, normalized, and human verification layers are distinct. See `docs/MANUFACTURER_LAYER_DESIGN.md` for the evidence contract.

Common commands:

```bash
python -m mep_support inspect model.ifc --json outputs/inspection.json
python -m mep_support topology model.ifc --json outputs/topology.json --graphml outputs/topology.graphml
python -m mep_support check-duct-supports supports.ifc --source-hvac hvac.ifc --structural structure.ifc --json outputs/support_checks.json
python -m ui
python -m ui_uc1 --port 8040
```

The CLI also exposes research commands such as `probe`, `align`, `hosts`, `catalog-*`, and `design-s*`; inspect `python -m mep_support --help` and each command's help for required inputs. Output JSON carries statuses and evidence so that an incomplete study remains reviewable. The UC1 viewer can download the BIM4LCA archive when its local cache is absent, as documented in `src/ui_uc1/README.md`; this behavior is separate from the core CLI and should be considered before starting that UI.

## Constructability and R03

`supports.checker` identifies each support assembly, gathers its components, and reports one row per R01–R06 rule with `PASS`, `FAIL`, or `REVIEW`. Missing measurements are `null`. R01 uses limited rectangular geometry for overhead clearance; R02 screens bounding-box overlaps and reports potential clashes for review; R04–R06 require applicable project evidence. The full rule and JSON contract are in `iv_kannakkeiden_rakennettavuustarkastus.md`.

For R03, trace the documented path from duct through clamp, hanger or bracket, and fixing to the intended structural substrate. `IfcRelAggregates` shows assembly membership, not physical connection. A nearby slab or beam is only a potential host. A fixing can be documented without separate IFC geometry, but its suitability and installation/tool access still need independent verification. The current checker does not calculate fixing capacity or verify tool access, so a document reference alone does not earn `PASS`. A demonstrated conflict earns `FAIL`; missing evidence earns `REVIEW`. For `CLAMP_ONLY_NO_HOST`, it reports that only a schematic clamp is modeled, leaves `measured_mm` null, and requests the intended support detail and corresponding structural model or drawing.

## Research status and limitations

The later studies are implemented experiments, despite the older Sprint 0–2 status text in `README.md`. Sprint 3–3.6 builds an evidence chain and records readiness gaps. Sprint 4 generates a single rectangular duct support study using explicit experimental assumptions. Sprint 5 uses a run-aware manager and can report an infeasible layout rather than weaken constraints. Sprint 5.5 explores pipe support selection and restraint questions; dimensional clamp compatibility alone is not engineering suitability. The UC1 round-duct path may export schematic clamps, preview rods, or stations for review. No path establishes a complete, approved structural fixing or a code-compliant design. See `RESEARCH.md`, the relevant `outputs/*/findings.md`, and `src/ui_uc1/README.md` for case-specific results.

## Verification and extension

Install `.[dev,ui]`, then run `python -m pytest`. Tests use small synthetic IFC models from `tests/fixtures/builder.py`; an external-model integration test skips when no local IFC is present. `tests/test_ui_uc1_mcp.py` checks MCP tool discovery, structured study results, and rejection of a duct outside the focused area. When extending the system, keep geometry and engineering checks in deterministic Python, preserve source labels across each output boundary, use explicit units and tolerances, and leave unsupported conclusions unresolved. New UI or agent behavior should consume typed results instead of inventing measurements or changing validation statuses.
