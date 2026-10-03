"""Write the Sprint 3.5 research log (outputs/manufacturer_sprint35/)."""

from __future__ import annotations

import json
from pathlib import Path

from ..domain import MepElement
from .applicability import DuctDescriptor, duct_from_element, lookup_duct_mass
from .bom import build_bom
from .calculation import (
    SupportMemberSpan,
    TributaryLength,
    check_bracket,
    check_channel,
    check_connection,
    check_rod,
    duct_dead_load,
    get_mep_support_spacing,
)
from .demo import select_demo_ducts, tabulated_sizes
from .evidence import EvidenceMatrix, EvidenceStatus, build_evidence_matrix, to_markdown
from .models import RuleType
from .readiness import classify_readiness
from .repository import CatalogRepository
from .verification import build_queue

EXPERIMENTAL_TRIBUTARY = TributaryLength(
    value_mm=1000.0, basis="EXPERIMENTAL_INPUT",
    reason="arbitrary 1 m used only to exercise the arithmetic; NOT a support spacing (none is documented)")
EXPERIMENTAL_SPAN = SupportMemberSpan(value_mm=600.0, reason="arbitrary tabulated channel span used only to exercise the lookup")

CRITERIA = [  # comparison criteria -> evidence fields
    ("applicability (duct type and size)", ["applicable_duct_type", "applicable_duct_size_range"]),
    ("supported load", ["duct_mass_or_supported_load"]),
    ("support member capacity", ["support_member_capacity"]),
    ("component selection (rods, connectors, articles)", ["threaded_rod_compatibility", "compatible_connectors", "component_article_numbers",
                                                          "number_of_rods_required"]),
    ("capacity of the whole load path (rod, connection)", ["threaded_rod_load_capacity", "connection_capacity"]),
    ("assembly geometry (dimensions)", ["component_dimensions"]),
    ("support spacing along the duct", ["mep_support_spacing"]),
]


def _w(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def comparison_markdown(m: EvidenceMatrix) -> str:
    doc = lambda s: s != EvidenceStatus.NOT_DOCUMENTED and s != EvidenceStatus.NOT_REQUIRED_FOR_CURRENT_SCOPE  # noqa: E731
    L = ["# Support family comparison - evidence completeness only", "",
         "No family is ranked. For each criterion: is the manufacturer evidence sufficient to *calculate/determine* it? "
         "Sufficient means every mapped field has documented evidence (machine-extracted counts as documented but is flagged).", "",
         "| criterion | Family A (bracket + rod) | Family B (RapidStrut trapeze + rods) |", "|---|---|---|"]
    detail = []
    for crit, flds in CRITERIA:
        cells = []
        for f in m.families:
            sts = {x: f.get(x).status for x in flds}
            miss = [x for x, s in sts.items() if not doc(s) and s != EvidenceStatus.NOT_REQUIRED_FOR_CURRENT_SCOPE]
            unver = [x for x, s in sts.items() if s == EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED]
            if miss:
                cells.append("**INSUFFICIENT** - missing: " + ", ".join(miss))
            else:
                cells.append("sufficient" + (" (machine-extracted, unverified)" if unver else ""))
        L.append(f"| {crit} | " + " | ".join(cells) + " |")
    L += ["", "## Family A - BIS Support Bracket Rectangular Ductwork on M10 rod", "",
          "* Strength: the only family with a manufacturer statement that it is for rectangular air ducts, and a printed per-bracket allowed load (Type L 490 N, Type Z 230 N).",
          "* Weaknesses: no duct size range, no bracket count per support, no rivet article, no rod capacity, no spacing, bracket dimensions only as an unverified envelope.", "",
          "## Family B - BIS RapidStrut channel trapeze on M10 rods", "",
          "* Strength: full channel allowed-load tables as a function of channel span (4 load idealisations, 12 channel types), documented section properties and self-weight, articles for M10 slide nuts, washers and absorption pieces.",
          "* Weaknesses: the documents never say RapidStrut carries rectangular ducts or how a duct is attached; no rod capacity; no slide-nut safe load; no rod count; "
          "the older (2018) and newer (2025) editions disagree by ~23%; the manufacturer does not say which load idealisation applies to a duct.", "",
          "## Conclusion", "",
          "**Neither family has sufficient manufacturer evidence for a complete, checkable support.** Family B can compute the capacity of the carrying member; Family A can compare a load with a bracket "
          "allowed load. Neither can establish rod or connection capacity, and neither documents where supports must be placed along the duct. No complete solution is built here by "
          "combining undocumented assumptions.", ""]
    return "\n".join(L)


def spacing_markdown(scan: dict, repo: CatalogRepository, m: EvidenceMatrix) -> str:
    sp = get_mep_support_spacing(repo)
    rows = []
    for doc_id, v in scan.items():
        terms = sorted({h["term"] for h in v["hits"]})
        rows.append(f"| {doc_id} | {repo.documents[doc_id].version_date or ''} | {len(v['hits'])} | {', '.join(terms) or '-'} |")
    return "\n".join([
        "# MEP_SUPPORT_SPACING evidence search", "",
        f"**Result: MEP_SUPPORT_SPACING = {sp.status}** (rule `{sp.rule_id}`).", "",
        "Two different quantities are kept apart:", "",
        "* MEP_SUPPORT_SPACING - distance between consecutive duct supports along the run. **No Walraven document in the acquired set states it.**",
        "* SUPPORT_MEMBER_SPAN - span of a rail between its own supports (rods). Walraven documents this thoroughly (RapidStrut load tables) but it is not a duct support spacing "
        "and is never used as one. Rules carrying this quantity are excluded from the spacing lookup: " + ", ".join(sp.not_used_as_spacing) + ".", "",
        "## What was searched", "",
        "Public Walraven documents only; no site scraping. Product pages and BIM objects that answered HTTP 403 were not circumvented. Full text of each PDF was scanned for "
        "spacing-related terms (`extracted/text_scan.json`; reproducible with `catalog-evidence`).", "",
        "| document | edition | term hits | terms |", "|---|---|---|---|", *rows, "",
        "Every hit was read. None concerns the distance between duct supports: the hits are `span` in the channel notes (large spans / torsion), `spanner` (a tool), "
        "`pitch` (roof pitch), `every` (everyday use / marketing), `spacing` (anchor edge/axis spacing for concrete anchors), and one catalogue statement for a plastic-pipe "
        "rail ('allows for longer distance between supports') that concerns pipes, not ducts. This reading is mine, not a human verification.", "",
        "Also searched, not found: any statement of the form 'fix ducts every ... m' in the ventilation brochure, the 2019 catalogue, both RapidStrut data sheets, the bracket datasheet and "
        "the duct weight data sheet. Web searches for a Walraven installation/design guide for rectangular duct supports returned only product pages (some blocked) and the same PDFs.", "",
        "## Consequence for Sprint 4", "",
        sp.consequence + ".", "",
        "Options: (1) ask Walraven (their site offers project engineering and calculation support) for the spacing rule and the duct-on-channel arrangement; (2) a later, explicit "
        "experiment may use an ENGINEERING_STANDARD source for spacing (designed in `catalog/standards.py`, intentionally inactive, no values populated); (3) run Sprint 4 only "
        "with the tributary length as a declared experimental input, which tests component-capacity logic but is **not** a manufacturer-driven placement.", "",
        "Nothing here is inferred from photographs or example installations; none were used.", ""])


def run_outputs35(repo: CatalogRepository, elements: list[MepElement], out: Path, root: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    matrix = build_evidence_matrix(repo)
    _w(out / "evidence_matrix.json", matrix.model_dump(mode="json"))
    (out / "evidence_matrix.md").write_text(to_markdown(matrix), encoding="utf-8")
    (out / "support_family_comparison.md").write_text(comparison_markdown(matrix), encoding="utf-8")
    gate = classify_readiness(matrix)
    _w(out / "readiness.json", gate.model_dump(mode="json"))

    queue = build_queue(repo)
    _w(out / "verification_queue.json", {
        "instructions": "Compare each extracted_value with the document page; record VERIFIED / REJECTED / CORRECTED with "
                        "catalog.verification.VerificationLog.record(...) into data/manufacturers/walraven/verification/decisions.json (append-only hash chain).",
        "n_items": len(queue), "items": [q.model_dump(mode="json") for q in queue]})

    scan = json.loads((repo.dir / "extracted" / "text_scan.json").read_text(encoding="utf-8"))
    (out / "spacing_evidence.md").write_text(spacing_markdown(scan, repo, matrix), encoding="utf-8")

    # --- test cases ---------------------------------------------------------------------------------------
    chosen = select_demo_ducts(elements, tabulated_sizes(repo), per_case=2)
    picks, seen_case = [], {}
    for case, e in chosen:
        if case in ("rect_tabulated_size", "rect_size_not_in_manufacturer_table", "size_missing_in_ifc") and seen_case.get(case, 0) < (2 if case == "rect_tabulated_size" else 1):
            picks.append((case, e))
            seen_case[case] = seen_case.get(case, 0) + 1
    cases, calcs, boms = [], [], []
    for case, e in picks:
        d = duct_from_element(e)
        mass = lookup_duct_mass(repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH), d.width_mm.value if d.width_mm else None,
                                d.height_mm.value if d.height_mm else None)
        fam = {}
        for f in matrix.families:
            fam[f.family_id] = {"description": f.description, "components": f.components,
                                "evidence": {e2.field: e2.status.value for e2 in f.entries},
                                "remaining_unknowns": sorted({g for e2 in f.entries for g in e2.gaps} |
                                                              {e2.field for e2 in f.entries if e2.status == EvidenceStatus.NOT_DOCUMENTED})}
        cap = {"bracket_allowed_load_n": {p.product_id: p.max_allowed_load_n.value for p in repo.products.values() if p.max_allowed_load_n},
               "channel_load_cases": [r.table["load_case"] for r in repo.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table
                                      and r.table.get("kind") != "edition_comparison"],
               "rod_capacity": "NOT_DOCUMENTED", "slide_nut_capacity": "NOT_DOCUMENTED"}
        cases.append({"case": case, "duct": d.model_dump(mode="json"),
                      "manufacturer_duct_mass": mass.model_dump(mode="json"), "families": fam, "capacity_evidence": cap,
                      "mep_support_spacing": get_mep_support_spacing(repo).model_dump(mode="json"),
                      "note": "No support is placed and no support count is determined."})
        # capability demonstration, explicit experimental inputs
        entry = {"duct_uid": d.element_uid, "case": case, "calculations": []}
        loads = duct_dead_load(repo, d, EXPERIMENTAL_TRIBUTARY)
        entry["calculations"] += [c.model_dump(mode="json") for c in loads]
        entry["calculations"] += [c.model_dump(mode="json") for c in duct_dead_load(repo, d, None)]
        if loads and loads[0].result.value is not None:
            f_n = loads[0].result.value  # first variant (non-insulated); the insulated variant is also listed above, no choice is made
            entry["calculations"].append(check_bracket(repo, "4125001", f_n, 2).model_dump(mode="json"))
            entry["calculations"].append(check_bracket(repo, "4125001", f_n, None).model_dump(mode="json"))
            entry["calculations"].append(check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", EXPERIMENTAL_SPAN, f_n).model_dump(mode="json"))
            entry["calculations"].append(check_channel(repo, "41|H", "CENTRAL_POINT_LOAD", EXPERIMENTAL_SPAN, f_n).model_dump(mode="json"))
            entry["calculations"].append(check_rod(repo, "6303010", f_n).model_dump(mode="json"))
            entry["calculations"].append(check_connection(repo, "665185110", f_n).model_dump(mode="json"))
        calcs.append(entry)
    for fid, duct in (("A", picks[0][1].uid if picks else None), ("B", picks[0][1].uid if picks else None)):
        boms.append(build_bom(repo, matrix, fid, duct).model_dump(mode="json"))
    _w(out / "test_cases.json", cases)
    _w(out / "engineering_calculations.json", {
        "scope": "CAPABILITY TEST ONLY. Tributary length (1000 mm) and channel span (600 mm) are arbitrary explicit experimental inputs, not support design; "
                 "no spacing is documented. Results show that the arithmetic is traceable and where evidence is missing.",
        "experimental_inputs": {"tributary": EXPERIMENTAL_TRIBUTARY.model_dump(), "channel_span": EXPERIMENTAL_SPAN.model_dump()},
        "cases": calcs})
    _w(out / "assembly_bom.json", boms)
    return {"readiness": gate.classification.value, "cases": len(cases), "queue_items": len(queue)}
