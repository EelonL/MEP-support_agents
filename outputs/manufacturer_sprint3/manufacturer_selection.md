# Manufacturer selection - Sprint 3

**Selected: Walraven** (single manufacturer; no mixing). Searched 2026-10-03 for Hilti and Walraven as suggested.

## Why Walraven

| Criterion | Walraven | Hilti (what the search showed) |
|---|---|---|
| Public technical documents without login | Yes - datasheets and brochures are plain PDFs at `files.walraven.com` | Product pages and BIMobject listings; detailed technical data not located in a directly downloadable form in this search |
| Rectangular-duct support product | Yes - *BIS Support Bracket Rectangular Ductwork* (F 05 15), article 4125001 / 4125003, M10, Fa,z 490 N / 230 N | Several duct-bracket families (MVA series, MQ channel); no document retrieved |
| Dimensional information for the duct side | Yes - *Air Duct Dimensions and Weights* data sheet: kg/m by B x H, insulated and non-insulated | Not located |
| Component data for an assembly | Yes - M10 threaded rod, BIS Aero Rail (duct rail), RapidStrut/RapidRail rails in the ventilation brochure | Not located |
| BIM/CAD | Stated to exist (BIM library, Revit plug-in, BIMobject) but behind bot protection and an account | Stated to exist on BIMobject |

Hilti may well be equally suitable; the deciding factor was that Walraven's documents could be obtained, parsed and cited
within a narrow download set. This is a practical choice, not a quality judgement of either manufacturer.

## Scope kept narrow

First support family: **threaded-rod hanger built on the BIS Support Bracket for rectangular ductwork** (bracket riveted to
the duct, M10 thread, M10 threaded rod above). Chosen because it is the only family in the acquired documents that is
explicitly "for fixing of rectangular air ducts" and carries a documented capacity. Eng-HVAC is dominated by rectangular
ducts, so it matches the source data. A trapeze on BIS Aero Rail is *not* pursued in Sprint 3: the rail's loading table is
in a separate datasheet that was not acquired.

## Documents acquired (3) and attempted (2)

| id | what | status |
|---|---|---|
| `walraven-f0515-bracket-rect-ductwork-en-uk` | one-page datasheet, 03/2025 | acquired, sha256 in manifest |
| `walraven-duct-dimensions-weights-en-2019` | 3-page datasheet, 03/2019 | acquired |
| `walraven-bis-ventilation-brochure-int` | 20-page brochure, 2015-2016 footers | acquired |
| `walraven-web-bracket-rect-ductwork-page` | product page with drawing dimensions | **blocked** (HTTP 403); not circumvented |
| `walraven-bim-library` | BIM objects | **blocked** (Cloudflare challenge, account needed); not circumvented |

Nothing was scraped beyond these requests. The PDFs are not committed (no redistribution licence stated); the manifest
holds URL, retrieval date and SHA-256 so they can be re-fetched and verified.
