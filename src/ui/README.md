# Local MEP model explorer

Python/Dash interface for inspecting IFC files, exploring their topology, and
reviewing saved research runs. The implementation lives entirely in `src/ui`.

## Run

From the repository root in Windows PowerShell, with Python 3.12 or newer,
follow the root README setup and then start the UI:

```powershell
.\.venv\Scripts\python.exe -m ui
```

Open <http://127.0.0.1:8050/>. Pass `--port 8051` to use another local port.
You can select IFC files from your computer in the browser. The UI saves them
under `.\data\ifc\uploads\` and does not download models itself. IFC STEP files
up to 100 MB are accepted. After selecting files, click **Analyse files**. You
can also choose IFC files already placed under `.\data\ifc\`.

## What it shows

- **Inspect & explore:** upload one or more IFC files or choose existing local
  files, then set the geometric
  inference tolerance, then see the model quality summary, a filterable Plotly
  3D topology view, diagnostic issues, and detailed source/derived records.
  Download the full deterministic topology as JSON or GraphML.
- **Saved run review:** select an output directory containing
  `final_design.json`. The viewer shows its recorded status, validation,
  unresolved checks, assumptions, supports, source traces, BOM status, and
  metrics. It does not run the design workflow.

For more than one IFC, the files must already share a coordinate system;
`build_topology` does not register them. Missing IFC data remains missing.
Geometrically inferred connections retain `GEOMETRIC_INFERENCE`, and a
rejected or partial saved layout remains labeled invalid. No view claims
structural engineering or code compliance.

## Code layout

`data.py` resolves configured local files and calls the deterministic core.
Its two-entry server-side cache avoids re-extracting a large IFC on each UI
filter change, and invalidates when file size or modification time changes.
`figures.py` only builds presentation traces and issue rows from the recorded
topology. `app.py` defines Dash views and callbacks; `assets/style.css` handles
the responsive layout. `__main__.py` binds only to localhost.

The UI dependencies are optional (`.[ui]`). Normal core and CLI use does not
require Dash. Tests using synthetic IFC are in `tests/test_ui.py`.
