# Sprint 3 findings - manufacturer knowledge and product geometry (Walraven)

Source set, selection and status: `manufacturer_selection.md`, `source_inventory.json`. Normalized data:
`normalized_rules.json`, `normalized_products.json`. Geometry resolution per component: `geometry_inventory.json`.
Real Eng-HVAC ducts asked the question "which documented manufacturer support solution applies?": `demo_queries.json`.
Geometry QA view: `geometry_qa.html`.

## 1. What the manufacturer documentation provided

| Information | Where | Value |
|---|---|---|
| Rectangular-duct bracket articles | F 05 15 datasheet p.1 | 4125001 (Type L) and 4125003 (Type Z), thread M10, pack 50 |
| Maximum allowed load Fa,z per bracket | same table | 490 N and 230 N (load case, safety factor and test basis not defined) |
| Intended use | same, "Features" | "for fixing of rectangular air ducts"; hole Ø 4.5 mm for pop-rivet connection |
| Duct mass per metre | Duct Dimensions and Weights p.2-3 | 325 cells per variant (B x H, H >= B, 200-3150 mm), kg/m, non-insulated and insulated |
| M10 threaded rod articles | brochure p.17 | 630 3 010 (1 m), 630 3 210 (2 m), DIN 976-1, zinc-plated steel |
| BIS Aero Rail (duct rail) articles | brochure p.3 | 650 2 210 / 220 / 310 / 320, printed sections "25 x 20 x 1,0" and "25 x 40 x 1,2", steel S250GD+Z275 |

## 2. What was machine-readable, what needed interpretation

* **Machine-readable (PDF text layer, deterministic regex/table parse):** the bracket rows, the rod and rail article rows,
  and both duct-mass matrices. The mass parse is checked structurally (every row yields exactly as many values as
  columns with H >= B; 325 cells per table) - this is *not* human verification.
* **Needed interpretation (each recorded as such):**
  * the mass tables list only H >= B; using them for either orientation (sorted B,H) is an interpretation;
  * "M10" as a 10 mm rod diameter comes from the thread *designation* (method `DESIGNATION`), not a stated dimension;
  * that M10 brackets and M10 rods combine is inferred from matching thread designations; no document in the set describes
    this as a system;
  * the rail section "25 x 20 x 1,0" has no axis labels.
* **Not machine-readable:** the bracket drawing (dimensions are an image), the brochure's article numbers for the
  rectangular-duct brackets on p.4 (images).
* **Verification:** every extracted value is `MACHINE_EXTRACTED`; nothing is `MANUAL_VERIFIED` or
  `MACHINE_EXTRACTED_VERIFIED`. A person still has to compare the 4 loads/part numbers, the 650 mass cells, and the rod/rail rows
  with the PDFs before Sprint 4 relies on them.

## 3. What was missing

* **Maximum support spacing for rectangular ducts - not in any acquired document.** Recorded as rule
  `walraven.mep_support_spacing.rectangular_duct (renamed in Sprint 3.5, was max_support_spacing.bracket_rectangular)` with status `NOT_DOCUMENTED`, no value.
* Permitted duct size range for the brackets; orientation limits.
* Load capacity of the threaded rods; bracket count and rivet count per support; rivet article.
* Anchor / beam-clamp choice and capacity for fixing to the building (out of scope here, but undocumented for this family).
* Load tables for BIS Aero Rail. A separate datasheet (`BIS-RapidStrut-data-sheet-EN.pdf`, 3.9 MB, "rail section
  properties and load tables") exists at `files.walraven.com` but was deliberately **not** acquired in Sprint 3.
* Insulation state of the Eng-HVAC ducts (not in the IFC) - decides which mass column applies.
* Mass for Eng-HVAC's most common size: **300 x 300 mm is not a tabulated size** (series jumps 280 -> 315); the table is
  not interpolated, so the result is `SIZE_NOT_TABULATED` with the neighbouring tabulated sizes listed.

## 4. Geometry

* **Real manufacturer geometry: none obtained.** The BIM library and the bracket's product page were unreachable
  (HTTP 403 / Cloudflare challenge, account needed) and were not circumvented. Search results claim BIM objects exist, but
  it could not be confirmed that one exists for the rectangular-duct bracket. `MANUFACTURER_IFC` and `MANUFACTURER_BIM_CAD`
  are therefore recorded as unavailable for every component, and no importer was written (no real file to justify one).
* **Parametric reconstruction was required only where it was possible:** the M10 threaded rod (cylinder at the nominal
  10 mm diameter via CadQuery; thread form not modelled; length is a caller design choice, with the documented 1 m stock
  length used only as a labelled demonstration). Generated in the QA view.
* **Not reconstructable (insufficient documented dimensions):** the brackets (only an overall envelope, from a secondary
  web-search summary, status `UNKNOWN`) and the Aero rails (printed numbers without axis labels, no lip geometry, no length).
  These fall back to `SIMPLIFIED_PROXY` bounding boxes, labelled "NOT MANUFACTURING GEOMETRY"; the bracket envelope
  (100 x 30 x 40 mm / 63 x 30 x 76 mm) is flagged unverified.

## 5. Eng-HVAC demonstration (10 ducts, 5 cases)

| Case | Result |
|---|---|
| Rectangular, size in manufacturer table (e.g. 250 x 250, 500 x 400) | bracket family = `CANDIDATE_CONDITIONS_UNDOCUMENTED`; mass exact (e.g. 7.7 / 11.4 kg/m for 250 x 250) |
| Rectangular, size not in table (300 x 300) | same candidate status; mass `SIZE_NOT_TABULATED` |
| Round (200 mm taps) | `NOT_APPLICABLE` (documented use is rectangular ducts) |
| Rectangular with no size in the IFC | `UNRESOLVED_INPUT` (measured cross-section shown, not used for lookup) |
| Hydronic pipe | `NOT_APPLICABLE` (domain) |

No candidate is ever `APPLICABLE_DOCUMENTED`: the manufacturer documents no size range or orientation limit, so the best
honest answer is "candidate, with these gaps". No supports were placed, counted, anchored or checked for capacity.

## 6. Issue found in Sprint 2.5 results while preparing this sprint

Eng-HVAC rectangular ducts are modelled as a *plan* rectangle (length x width) extruded by their height. Sprint 2.5 took the
profile X side as the duct "width" (14.4 m for a 14.4 m duct) and measured cross-sections along principal axes (a 300 mm
square came out as 424 mm). Both are fixed (`reconcile_profile_dimensions`, minimum-area rectangle; regression tests added).
The Sprint 2.5 validated outputs were regenerated; the baseline folder is untouched. Without this fix the manufacturer layer
would have been fed wrong duct sizes.

## 7. Is the information sufficient for Sprint 4 (support placement)?

**No, not for placing supports on a documented spacing.** The decisive rule - maximum support spacing - is not documented
for this family in the acquired set, the rod capacity is unknown, and the bracket count per support is unknown. What Sprint 4
*can* do with what exists: identify bracket-eligible rectangular duct runs, compute duct mass per metre where the size is
tabulated, and compare mass to the documented 490 N / 230 N per-bracket limit as a *derived* (not manufacturer-stated)
check - which still needs a spacing to be meaningful.

Options, in order of fidelity to the principle:

1. Acquire the manufacturer's rail datasheets (`BIS-RapidStrut-data-sheet-EN.pdf`, the Aero/RapidRail "Technical Details")
   and switch the first family to a rail trapeze, whose load tables express capacity versus span; then spacing follows from
   documented loads.
2. Ask Walraven for the spacing/size-range statements for the bracket.
3. Do not substitute a standard's spacing unless the project explicitly relaxes "manufacturer-driven" for that value (it
   would then be tagged `STANDARD`, not `MANUFACTURER_DOCUMENT`).

Independently, a human must verify the machine-extracted values (section 2) and Eng-HVAC lacks an insulation flag.
