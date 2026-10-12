# mep-support-agent

Research software investigating **automated MEP support (hanger / bracket / trapeze) design from IFC models**
with a hybrid workflow: IFC semantic and geometric reasoning, deterministic engineering rules, product catalogue
data, constraint optimisation, and LLM agents for planning, interpretation and QA.

> **Status: Sprints 0-2 only** - project foundation, IFC MEP extraction, and MEP network topology.
> There is **no support placement, no product selection, no optimisation and no LLM agent yet**.
> Nothing in this repository performs structural engineering or code-compliant support design.

**Architectural principle.** LLMs are never authoritative for geometry, coordinates, loads, product capacities,
clash detection or constraint validation. Those are computed by deterministic Python tools, and every important
derived value keeps its provenance: `IFC | CATALOG | RULE | DERIVED | ASSUMPTION`.

See [ARCHITECTURE.md](ARCHITECTURE.md), [RESEARCH.md](RESEARCH.md), [AGENTS.md](AGENTS.md) and
[docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

## Setup

Python 3.12+.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows   (source .venv/bin/activate on Linux/macOS)
pip install -e .[dev]             # core deps + pytest + plotly
```

Core dependencies: ifcopenshell, numpy, scipy, networkx, pydantic, rich, typer. `plotly` (extra `viz`) is needed
only for `--html`. pandas and shapely are not used yet and are therefore not required; OR-Tools and the OpenAI
Agents SDK are intentionally not dependencies yet.

*Environment note.* On the development machine (Windows 11, Python 3.14) Windows application control blocked the
native binaries of ifcopenshell 0.9.0 and scipy 1.18.1, so the verified combination is **ifcopenshell 0.8.5 +
scipy 1.17.1**. If you see `DLL load failed ... blocked`, pin those versions. Other platforms should not need this.

### Get the data (optional)

The repository ships no IFC model and `pip install` downloads nothing. To fetch the buildingSMART / NIST
Medical Clinic dataset (an approximately 83 MB archive) into `data/ifc/medical_clinic/` (git-ignored):

```bash
python setup.py fetch                # download + extract the IFC files
python setup.py fetch --no-download  # re-extract from an already-downloaded archive
```

This extracts the primary MEP model plus the HVAC, architecture and structure models listed in
[data/ifc/medical_clinic/SOURCES.md](data/ifc/medical_clinic/SOURCES.md) (provenance and licence notes).
The archive licence is unverified: do not commit or redistribute the extracted files.

Then try it:

```bash
python -m mep_support inspect data/ifc/medical_clinic/NBU_MedicalClinic_Eng-MEP.ifc
```

## Input IFC

The intended open dataset is the buildingSMART / NIST **Medical Clinic** IFC dataset. Prefer an MEP-containing
version such as `NBU_MedicalClinic_MEP.ifc`, `MedicalClinic_MECH.ifc` or `MedicalClinic_HVAC.ifc`.

**This repository does not download anything and ships no IFC model.** Obtain the file yourself and place it in
[`data/ifc/`](data/ifc/) (git-ignored), e.g. `data/ifc/model.ifc`. The CLI accepts any path, and several files
(architecture + structure + MEP) can be passed at once.

## Usage

```bash
python -m mep_support inspect data/ifc/model.ifc
python -m mep_support inspect data/ifc/model.ifc --json outputs/report.json

python -m mep_support topology data/ifc/model.ifc \
    --json outputs/topology.json \
    --graphml outputs/topology.graphml \
    --html outputs/topology.html
```

`inspect` reports: IFC schema, length unit, element/class counts (MEP, structural, spatial), systems, storeys,
missing-data statistics, geometry extraction failures, and findings relevant to later support design.

`topology` builds the MEP graph (IFC-known connections kept separate from geometrically inferred ones), prints a
summary (components, isolated segments, branch points, terminals, ambiguous connections, potential
discontinuities) and exports JSON / GraphML / a Plotly 3D debug view. Useful options: `--tolerance` (metres,
default 0.025), `--gap-radius`, `--no-t-branches`, `--no-aabb`.

Outputs go wherever you point them; `outputs/` is git-ignored except small Sprint 2.5 results.

### Validation against the Medical Clinic dataset (Sprint 2.5)

Sources and licence notes: [data/ifc/medical_clinic/SOURCES.md](data/ifc/medical_clinic/SOURCES.md). Results:
`outputs/medical_clinic/` (`baseline/` is the frozen pre-fix run, `validated/` the rerun after fixes).

```bash
python -m mep_support probe  model.ifc --json probe.json            # raw IFC data-quality probes
python -m mep_support align  mep.ifc arch.ifc str.ifc --json coordinate_alignment.json
python -m mep_support hosts  --mep mep.ifc --host arch.ifc --host str.ifc --json host_feasibility.json --html hosts.html
python experiments/medical_clinic/run_stage.py validated             # everything, reproducibly
```

## Tests

```bash
python -m pytest
```

Unit tests use small synthetic IFC models generated in code (`tests/fixtures/builder.py`) - no large model is
needed. `tests/test_integration_external_model.py` runs against any `*.ifc` in `data/ifc/` and is skipped when
none is present.

## Layout

```
src/mep_support/
    ifc/            extraction: units, classes, properties, spatial context, report
    geometry/       centre-line fitting (pure numpy) and IfcOpenShell geometry access
    topology/       graph construction, geometric inference, diagnostics, export
    export/         Plotly debug view (visualisation only)
    supports/ catalog/ optimisation/ agents/ validation/ research/   placeholders for later sprints
data/{ifc,catalog,rules}/   inputs (IFC models are git-ignored)
tests/  docs/  experiments/
```


### Manufacturer knowledge layer (Sprint 3)

Walraven only, one narrow family (rectangular-duct bracket + M10 rod). Documents are referenced by URL and SHA-256 in
`data/manufacturers/walraven/manifest.json` and are **not** committed; fetch them from the manifest URLs into
`data/manufacturers/walraven/documents/` to rerun `python -m mep_support catalog-build`.

```bash
python -m mep_support catalog-demo data/ifc/medical_clinic/NBU_MedicalClinic_Eng-HVAC.ifc   # writes outputs/manufacturer_sprint3/
```

Results and the research log: `outputs/manufacturer_sprint3/` (start with `findings.md`). Design: `docs/MANUFACTURER_LAYER_DESIGN.md`.
CadQuery (optional extra `cad`: `pip install cadquery "cadquery-ocp<8"`) is used for parametric geometry.

**Sprint 3.5 (evidence completion).** `python -m mep_support catalog-evidence data/ifc/medical_clinic/NBU_MedicalClinic_Eng-HVAC.ifc` writes
`outputs/manufacturer_sprint35/` (evidence matrix, family comparison, traced calculations, BOM, verification queue, spacing evidence, test cases, readiness).
Result: Sprint 4 readiness **NOT_READY** - read `outputs/manufacturer_sprint35/findings.md`. Human verification of extracted values goes through
`catalog/verification.py` (append-only log in `data/manufacturers/walraven/verification/`). The extra optional dependency group `catalog` / `cad` is listed in `pyproject.toml`.
