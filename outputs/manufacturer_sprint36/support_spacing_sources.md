# Support-spacing sources (Sprint 3.6)

Duct under study: rectangular normal ventilation duct (NORMAL_VENTILATION_RECTANGULAR). Outcome: **ONLY_SUPERSEDED_SECONDARY_VALUE** - usable for placement: **False**.

The current authoritative source (RT 103447) has a chapter on duct support spacing, but its content is paywalled and was not accessible; the only accessible number (2-2.5 m for rectangular ducts) is a secondary report of the superseded 2004 card. No ETS NORD statement applies to a normal-ventilation rectangular duct (NORDsmoke rules are smoke-duct only; NORDduct 3 m is for round ducts).

## Chain of Finnish guidance cards (Rakennustieto metadata, read from the public card pages)

`RT 84-10818 / LVI 12-10370` (2004) -> replaced 24.02.2022 by `RT 103428` (published 24.02.2022) -> replaced 31.03.2022 by `RT 103447` *Putkistojen ja kanavien kannatus* (31.03.2022, current).
RT 103447's public table of contents lists `8 ILMANVAIHTOKANAVAT: 8.1 Kannatusvälit, 8.2 Kannatustavat, 8.3 Savunhallintakanavat` and `3.2 Putkisto- ja kanavamattojen painon laskenta`: the current card contains duct support spacing and duct weight rules. Its content requires login or a licence ('Et ole kirjautunut sisään'), so **the values were not read and are not in the software**.

## Sources and what each can give

| source | authority | validity | accessibility | applies to rectangular ventilation duct | numeric value available |
|---|---|---|---|---|---|
| RT 84-10818 / LVI 12-10370 | ENGINEERING_GUIDANCE | SUPERSEDED | METADATA_ONLY | True | - |
| RT 103428 | ENGINEERING_GUIDANCE | SUPERSEDED | METADATA_ONLY | None | - |
| RT 103447 | ENGINEERING_GUIDANCE | CURRENT | METADATA_ONLY | True | - |
| Ahonen 2021 (Theseus) on RT 84-10818 | ENGINEERING_GUIDANCE | SECONDARY_REPORT_OF_SUPERSEDED | SECONDARY_REPORT | True | 2-2.5 m |
| Turunen 2025 (Theseus) on RT 84-10818 | ENGINEERING_GUIDANCE | SECONDARY_REPORT_OF_SUPERSEDED | SECONDARY_REPORT | True | 2-2.5 m |
| ETS NORD NORDduct manual (round) | MANUFACTURER_DOCUMENT | UNKNOWN | FULL_TEXT_PUBLIC | False | 3-3 m |
| SFS-EN 12236:2002 | ENGINEERING_STANDARD | UNKNOWN | METADATA_ONLY | True | - |

## The only accessible numbers

* Two Finnish theses (Ahonen 2021 p.14-15, Turunen 2025 p.23) report **2-2.5 m** for rectangular ducts, insulated or not, citing the 2004 card (RT 84-10818, page 17). It is a secondary report of a superseded card; Ahonen also notes that the card gives no basis or method for the values. Status in the software: `SECONDARY_REPORT_OF_SUPERSEDED`, not usable for placement.
* ETS NORD's NORDduct manual gives **3 m** (all diameters, from the 2004 card's table 3) - ROUND ducts only. The NORDrect (normal rectangular) catalogues contain **no** spacing statement. The NORDsmoke-rect installation manual (RDM-028-0722) contains support rules for SMOKE-control ducts only (supports as close to joints as possible, one joint between two supports, hardware, compensators); its two drawing numbers (2000, 1500) are labels whose meaning the text does not define and are stored as `FIGURE_LABEL`, not as rules.

## SFS-EN 12236:2002

*Ventilation for buildings. Ductwork hangers and supports. Requirements for strength.* Its role is **strength requirements** for supports and hangers (loads, safety factors, fixing); ETS NORD refers to it for the recommended 1.5 safety factor. The public sales page (45 EUR for the standard) was read for metadata only; the standard was not obtained and no spacing is inferred from it.

## Consequence

A Fischer-based placement experiment cannot take its spacing from an accessible, current, authoritative source today. Options for the researcher: (1) obtain RT 103447 (licence/purchase) and enter section 8.1 through the verification workflow as `ENGINEERING_GUIDANCE`; (2) ask ETS NORD which spacing applies to NORDrect; (3) run the next sprint with the 2-2.5 m range only as an explicit `EXPERIMENTAL_INPUT`, labelled as a secondary report of a superseded card.
