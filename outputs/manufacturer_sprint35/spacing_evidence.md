# MEP_SUPPORT_SPACING evidence search

**Result: MEP_SUPPORT_SPACING = NOT_DOCUMENTED** (rule `walraven.mep_support_spacing.rectangular_duct`).

Two different quantities are kept apart:

* MEP_SUPPORT_SPACING - distance between consecutive duct supports along the run. **No Walraven document in the acquired set states it.**
* SUPPORT_MEMBER_SPAN - span of a rail between its own supports (rods). Walraven documents this thoroughly (RapidStrut load tables) but it is not a duct support spacing and is never used as one. Rules carrying this quantity are excluded from the spacing lookup: walraven.support_member_capacity.rapidstrut.central_point_load, walraven.support_member_capacity.rapidstrut.two_equal_loads, walraven.support_member_capacity.rapidstrut.three_equal_loads, walraven.support_member_capacity.rapidstrut.uniformly_distributed_load, walraven.support_member_capacity.rapidstrut.edition_conflict.

## What was searched

Public Walraven documents only; no site scraping. Product pages and BIM objects that answered HTTP 403 were not circumvented. Full text of each PDF was scanned for spacing-related terms (`extracted/text_scan.json`; reproducible with `catalog-evidence`).

| document | edition | term hits | terms |
|---|---|---|---|
| walraven-f0515-bracket-rect-ductwork-en-uk | 03/2025 | 0 | - |
| walraven-duct-dimensions-weights-en-2019 | 03/2019 | 0 | - |
| walraven-bis-ventilation-brochure-int | 04/2016 (page footers 02/2015-04/2016) | 3 | pitch, span |
| walraven-rapidstrut-datasheet-int-2025 | PDF created 2025-02-11 (newest edition found) | 4 | span |
| walraven-rapidstrut-datasheet-en-2018 | 12/2018 (older edition) | 6 | span |
| walraven-me-catalogue-2019 | PDF created 2019-12-05; HTTP last-modified 2023-03-21; 152 pages | 15 | distance between support, every, pitch, spacing, span |

Every hit was read. None concerns the distance between duct supports: the hits are `span` in the channel notes (large spans / torsion), `spanner` (a tool), `pitch` (roof pitch), `every` (everyday use / marketing), `spacing` (anchor edge/axis spacing for concrete anchors), and one catalogue statement for a plastic-pipe rail ('allows for longer distance between supports') that concerns pipes, not ducts. This reading is mine, not a human verification.

Also searched, not found: any statement of the form 'fix ducts every ... m' in the ventilation brochure, the 2019 catalogue, both RapidStrut data sheets, the bracket datasheet and the duct weight data sheet. Web searches for a Walraven installation/design guide for rectangular duct supports returned only product pages (some blocked) and the same PDFs.

## Consequence for Sprint 4

supports cannot be positioned along the duct from manufacturer evidence; tributary length must be an explicit experimental input or come from an external standard (not activated).

Options: (1) ask Walraven (their site offers project engineering and calculation support) for the spacing rule and the duct-on-channel arrangement; (2) a later, explicit experiment may use an ENGINEERING_STANDARD source for spacing (designed in `catalog/standards.py`, intentionally inactive, no values populated); (3) run Sprint 4 only with the tributary length as a declared experimental input, which tests component-capacity logic but is **not** a manufacturer-driven placement.

Nothing here is inferred from photographs or example installations; none were used.
