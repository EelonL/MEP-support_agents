# Sprint 3.5 findings - can Walraven documentation define one defensible rectangular HVAC duct support?

Short answer: **no. Sprint 4 readiness = NOT_READY** (deterministic: `readiness.json`, logic in `catalog/readiness.py`).

Files: `evidence_matrix.json/.md` (15 fields x 2 families), `support_family_comparison.md`, `engineering_calculations.json`,
`assembly_bom.json`, `verification_queue.json` (225 items), `spacing_evidence.md`, `test_cases.json` (4 Eng-HVAC ducts), `readiness.json`.

## What was added to the evidence base

Three further public Walraven documents (all in the manifest with URL, retrieval date, edition and SHA-256; PDFs not committed):

* *Walraven RapidStrut Channels - Technical Data Sheet (INT)*, PDF created 2025-02-11 - channel section properties and four load tables
  (central point load, two equal loads, three equal loads, uniformly distributed load) for 12 channel types over spans 200-6000 mm.
  360 cells per table were machine-extracted. Basis stated by the manufacturer: deflection L/200, overall safety factor 1.54, "1 kg = 9.8 N",
  values valid for the channel only, anchoring excluded, load beneath a channel must not exceed the slide-nut safe load.
* *BIS RapidStrut Profiles Technical Data sheet (EN)*, 12/2018 - the older edition. **The two editions disagree: the 2025 values are ~23% higher** for the
  same nominal load case (41x41x2.5, 400-800 mm). Recorded as a conflict, not resolved: the newer edition is used as primary and the conflict is a verification item.
* *Mechanical and Electrical catalogue* (152 pages, 2019) - article numbers for channels, M10 slide nuts, U-shaped washer, rubber absorption piece, threaded rod
  strength class 4.8; scanned for spacing rules.

## Acceptance questions

**1. Can Walraven documentation determine support spacing along the rectangular duct?** **No.** `MEP_SUPPORT_SPACING = NOT_DOCUMENTED`. All six acquired PDFs
were scanned in full for spacing-related terms (`spacing_scan` in `extracted/text_scan.json`); none of the 28 hits concerns the distance between duct supports
(`spacing_evidence.md`). The RapidStrut tables are **SUPPORT_MEMBER_SPAN** evidence (channel load versus channel span) and are explicitly excluded from the spacing
lookup (code and tests enforce the distinction). Consequence: supports cannot be positioned along the duct from manufacturer evidence.

**2. Can Walraven documentation determine a complete support assembly?** **No.**

| | Family A: BIS Support Bracket + M10 rod | Family B: RapidStrut channel trapeze + M10 rods |
|---|---|---|
| documented duct applicability | yes ("for fixing of rectangular air ducts") | **no** - nothing states RapidStrut carries ducts or how a duct is attached |
| duct size range | no | no |
| rod load capacity | no | no |
| connection capacity | no (no rivet value) | no (slide-nut safe load referenced, not printed) |
| rods / brackets per support | no | no |
| duct-to-member attachment | pop rivets: hole 4.5 mm documented, **no rivet article** | **not documented** |
| carrying-member capacity | Fa,z 490 N (Type L) / 230 N (Type Z), basis undefined | full tables by span and load case |
| required assembly fields missing | 6 of 10 | 5 of 10 |

Neither is ranked; the comparison is evidence completeness only.

**3. Can the assembly capacity be checked deterministically?** **Only member by member.** Implemented and tested with full traces (input, value, unit, source, formula,
output): duct dead load from the documented kg/m table, bracket load check against Fa,z, channel load check against the span table, channel self-weight from the
documented kg/m. **Not possible:** the threaded rod, the slide nut / rivet connection, and therefore the load path as a whole. The load on a support also needs a tributary
length, which would come from the undocumented spacing; it is an explicit experimental input and every calculation is labelled that way. The manufacturer also does not say
which of the four load idealisations represents a duct on a trapeze.

**4. Is sufficient product geometry available to model the assembly?** **Spatial proxies yes, manufacturer-faithful geometry no.** No manufacturer IFC/STEP/CAD file was
obtained (the Walraven BIM platform answers HTTP 200 but downloads are interactive; downloading was not attempted, so whether files exist for these articles is unknown).
Resolvable: channels as bounding boxes (documented B x H x s + caller length), bracket as an unverified envelope box, M10 rod as a parametric cylinder. **Not resolvable:**
slide nut, U-washer, absorption piece, pop rivet (no dimensions), and the real C-profile cross-section of the channel.

**5. What exact information is still missing?**

1. A manufacturer rule for the maximum distance between consecutive supports of a rectangular duct (or an equivalent design rule).
2. Statement/evidence that a RapidStrut channel (or the Aero rail - "especially designed for support of air ducts", article 650 2 210/220, but with no load data) carries a
   rectangular duct, and how the duct is attached.
3. Permitted duct size range for the brackets.
4. Load capacity of the M10 threaded rod (only thread, DIN 976-1 and strength class 4.8 are stated).
5. Safe load of the slide nut / hanger and of the rivet connection.
6. Number of rods (and brackets) per support; pop-rivet article and count.
7. Which load idealisation applies to a duct on a channel; resolution of the 2018/2025 table conflict.
8. Dimensions of slide nuts, washers, absorption pieces, rivets; the channel profile geometry; any manufacturer CAD/BIM file.
9. Insulation state of the Eng-HVAC ducts (not in the IFC) - decides which mass column applies.
10. Out of scope but needed later: anchor selection and capacity for the actual host (Walraven points to anchor calculation software that needs registration).
11. Human verification of every extracted value (225 items; none is verified).

**6. Is Sprint 4 READY_MANUFACTURER_ONLY, READY_WITH_EXTERNAL_SPACING_RULE, or NOT_READY?** **NOT_READY.** Not READY_WITH_EXTERNAL_SPACING_RULE, because even with a spacing
rule supplied from outside, the assembly itself cannot be selected and checked: rod capacity, connection capacity, rod count and (family B) duct applicability are missing.
Spacing is also missing in both families, so the manufacturer-only path is doubly closed.

## Other results

* **Eng-HVAC test cases** (4 ducts, `test_cases.json`): 250 x 250 and 500 x 400 ducts get exact documented masses (7.7 / 11.4 and 16.2 / 22.4 kg/m, non-insulated / insulated);
  a 300 x 300 duct has no tabulated mass (the table is not interpolated); one duct has no size in the IFC. No support was placed or counted.
* **Host boundary:** `GEOMETRIC_HOST_CANDIDATE` and `ENGINEERED_FIXING_HOST` are different types; a candidate cannot be promoted without manufacturer-cited, human-verified
  fixing evidence, which does not exist in the acquired documents.
* **ENGINEERING_STANDARD** source class is designed (`catalog/standards.py`) and inactive; no standard-derived value exists anywhere in the repository, and a manufacturer
  rule cannot carry such a source.
* **Renamed:** Sprint 3's `MAX_SUPPORT_SPACING` is now `MEP_SUPPORT_SPACING` (rule id `walraven.mep_support_spacing.rectangular_duct`); outputs of Sprint 3 were regenerated.
* **Medical Clinic regression:** Eng-HVAC inspect, topology diagnostics and the 60-sample host-feasibility result were re-run and are identical to the committed validated results
  (only the path string differs).

## What would change the answer

Obtaining the missing items 1, 2, 4, 5 and 6 from Walraven (their site advertises project engineering and calculation support) would move a family to
READY_MANUFACTURER_ONLY. Item 1 alone, from a recognised standard rather than the manufacturer, would at most give READY_WITH_EXTERNAL_SPACING_RULE and only if 2, 4, 5, 6 are also
resolved - and would need the inactive ENGINEERING_STANDARD path to be deliberately activated and documented first.
