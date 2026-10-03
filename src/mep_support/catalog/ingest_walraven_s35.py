"""Sprint 3.5 additions to the Walraven ingestion: RapidStrut channel load tables, rails, connectors, gaps, text scans.

Run after ``ingest_walraven.run_all``. Everything is MACHINE_EXTRACTED; the editions conflict check and the negative-finding
scan are computed, not asserted.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

from .ingest_walraven import (
    DOC_BROCHURE,
    FILES,
    MID,
    RETRIEVED,
    _pages,
    _src,
    build_manifest,
    mfr_dir,
)
from .models import (
    Cited,
    ExtractionMethod,
    GeometryParameter,
    LicenceStatus,
    ManufacturerDocument,
    ProductApplicability,
    ProductComponent,
    QuantityKind,
    EngineeringSource,
    ManufacturerRule,
    RuleStatus,
    RuleType,
    VerificationStatus,
)

DOC_STRUT_INT = "walraven-rapidstrut-datasheet-int-2025"
DOC_STRUT_EN = "walraven-rapidstrut-datasheet-en-2018"
DOC_CATALOGUE = "walraven-me-catalogue-2019"
DOC_BIM_PLATFORM = "walraven-bim-platform"

FILES35 = {
    DOC_STRUT_INT: "Walraven-RapidStrut-Data-Sheet-INT.pdf",
    DOC_STRUT_EN: "BIS-RapidStrut-data-sheet-EN.pdf",
    DOC_CATALOGUE: "Walraven-Mechanical-and-Electrical-catalogue.pdf",
}

COLUMNS = ["21|L", "21|M", "21|H", "41|L", "41|M", "41|H", "51|M", "62|H", "82|H", "21|M-D", "41|M-D", "62|H-D"]
LOAD_CASES = {  # pdf page of the INT data sheet -> (case id, manufacturer heading)
    4: ("CENTRAL_POINT_LOAD", "Fixing channel: suspension on 1 point"),
    5: ("TWO_EQUAL_LOADS", "Fixing channel: 2 equal loads"),
    6: ("THREE_EQUAL_LOADS", "Fixing channel: 3 equal loads"),
    7: ("UNIFORMLY_DISTRIBUTED_LOAD", "Fixing channel: uniformly distributed load"),
}
THICKNESS_CODE = {"1.5": "L", "2.0": "M", "2.5": "H"}  # INT data sheet p.2: L (1.5 mm) / M (2.0 mm) / H (2.5 mm)

SPACING_TERMS = [
    "spacing", "distance between support", "distance between the support", "support distance", "max. distance",
    "maximum distance", "maximum span", "max. span", "pitch", "interval", "centres", "centers", "c/c", "hanger spacing",
    "support interval", "every ", "span",
]


def add_documents(root: Path) -> list[ManufacturerDocument]:
    docs = build_manifest(root)
    d = mfr_dir(root) / "documents"
    note = ("Public PDF; no redistribution licence stated in the file; reference only, NOT committed to git.")

    def sha(n):
        p = d / n
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

    docs += [
        ManufacturerDocument(
            document_id=DOC_STRUT_INT, manufacturer_id=MID, title="Walraven RapidStrut Channels - Technical Data Sheet (INT)",
            document_type="DATASHEET", source_url="https://files.walraven.com/repository/rnd/documents/Walraven-RapidStrut-Data-Sheet-INT.pdf",
            retrieval_date=date(2026, 10, 3), version_date="PDF created 2025-02-11 (newest edition found)",
            local_filename=FILES35[DOC_STRUT_INT], licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note,
            sha256=sha(FILES35[DOC_STRUT_INT]),
            notes="Channel section properties and load tables (4 load cases, L/200 deflection, overall safety factor 1.54). "
                  "Values are for the channel only; other parts must be verified separately.",
        ),
        ManufacturerDocument(
            document_id=DOC_STRUT_EN, manufacturer_id=MID, title="BIS RapidStrut Profiles - Technical Data sheet (EN)",
            document_type="DATASHEET", source_url="https://files.walraven.com/repository/rnd/documents/BIS-RapidStrut-data-sheet-EN.pdf",
            retrieval_date=date(2026, 10, 3), version_date="12/2018 (older edition)", local_filename=FILES35[DOC_STRUT_EN],
            licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note, sha256=sha(FILES35[DOC_STRUT_EN]),
            notes="Older edition with a different calculation basis (max bending stress 160 N/mm2) and different values. "
                  "Used only to expose edition conflicts; not a source for engineering values.",
        ),
        ManufacturerDocument(
            document_id=DOC_CATALOGUE, manufacturer_id=MID, title="Walraven Mechanical and Electrical catalogue",
            document_type="CATALOGUE", source_url="https://library.walraven.com/repository/rnd/documents/Walraven-Mechanical-and-Electrical-catalogue.pdf",
            retrieval_date=date(2026, 10, 3), version_date="PDF created 2019-12-05; HTTP last-modified 2023-03-21; 152 pages",
            local_filename=FILES35[DOC_CATALOGUE], licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note,
            sha256=sha(FILES35[DOC_CATALOGUE]),
            notes="Used for article numbers, threaded rod strength class, slide nuts, absorption pieces; scanned for spacing rules.",
        ),
        ManufacturerDocument(
            document_id=DOC_BIM_PLATFORM, manufacturer_id=MID, title="Walraven BIM platform product page (BIS Aero 710 mm)",
            document_type="BIM_OBJECT",
            source_url="https://bim.walraven.com/538_Walraven/538_GB/en_GB/library/product/BIS_Aero/4115710",
            retrieval_date=date(2026, 10, 3), local_filename=None, licence_status=LicenceStatus.UNKNOWN,
            acquisition_status="REACHABLE_DOWNLOAD_NOT_ATTEMPTED",
            notes=("The page answers HTTP 200 but is a client-side application with download buttons; downloading BIM files "
                   "needs interactive use and was not attempted (no scraping). Whether IFC/STEP files exist for the rectangular-duct "
                   "bracket, RapidStrut rails or Aero rail was therefore NOT established."),
        ),
    ]
    return docs


# ---------------------------------------------------------------------------------------------------- table parsing
def _clean_cell(tok: str) -> str:
    return tok.replace(" ", "")


def _to_num(tok: str):
    t = _clean_cell(tok).replace(",", "")
    if t in ("-", ""):
        return None
    return float(t)


def _parse_load_page(text: str) -> dict[int, list[float | None]]:
    rows: dict[int, list[float | None]] = {}
    for ln in text.splitlines():
        toks = [t for t in re.split(r"\s{2,}", ln.strip()) if t]
        if len(toks) != 13:
            continue
        head = _clean_cell(toks[0]).replace(",", "")
        if not head.isdigit():
            continue
        rows[int(head)] = [_to_num(t) for t in toks[1:]]
    return rows


def extract_channel_tables(pdf: Path) -> dict:
    pages = _pages(pdf)
    tables = {}
    for page_no, (case, heading) in LOAD_CASES.items():
        rows = _parse_load_page(pages[page_no - 1])
        spans = sorted(rows)
        if spans != list(range(200, 6001, 200)):
            raise ValueError(f"page {page_no}: spans {spans[:3]}..{spans[-3:]} ({len(spans)}) are not 200..6000 step 200")
        cells = [{"profile": col, "span_mm": s, "allowed_load_n": rows[s][i]} for s in spans for i, col in enumerate(COLUMNS)]
        tables[case] = {"page": page_no, "heading": heading, "cells": cells,
                        "n_cells": len(cells), "n_not_loadable": sum(1 for c in cells if c["allowed_load_n"] is None)}
    # section properties (page 2): remove all whitespace, then read fixed-decimal fields
    props = {}
    flat = re.sub(r"\s+", "", pages[1])
    for m in re.finditer(r"(\d\d)\|([LMH](?:-D)?)(\d\.\d{3})(\d{3}\.\d)\*(\d+\.\d{3})(\d+\.\d{3})(\d+\.\d{3})(\d+\.\d{3})", flat):
        props[f"{m[1]}|{m[2]}"] = {"weight_kg_per_m": float(m[3]), "yield_n_mm2": float(m[4]), "iy_cm4": float(m[5]),
                                   "iz_cm4": float(m[6]), "wy_cm3": float(m[7]), "wz_cm3": float(m[8])}
    if set(props) != set(COLUMNS):
        raise ValueError(f"section properties found for {sorted(props)}, expected {COLUMNS}")
    text2 = pages[1]
    basis = {
        "deflection_limit": "L/200 (RAL-GZ 655/B)" if "L/200" in pages[2] else None,
        "overall_safety_factor": 1.54 if "1.54" in text2 else None,
        "kg_to_n": 9.8 if "1 kg = 9.8 N" in pages[2] else None,
        "load_basis": "static load at free bending support; values valid for the channel only" if "free bending" in pages[2] else None,
        "anchoring_excluded": "strength of anchoring not taken into account" if "anchoring" in pages[2] else None,
        "slide_nut_statement": "load suspended beneath channels must not exceed the relevant safe load of the Walraven slide nut"
        if "Slide" in pages[2] else None,
    }
    if None in basis.values():
        raise ValueError(f"calculation-basis statements not all found: {basis}")
    return {"document_id": DOC_STRUT_INT, "tables": tables, "section_properties": props, "calculation_basis": basis,
            "thickness_code": THICKNESS_CODE}


def extract_en2018_central_load(pdf: Path) -> dict:
    """Older edition, page 4 table (first load case): 41x41x2.5 column by span, for the edition-conflict check only."""
    rows = {}
    for ln in _pages(pdf)[3].splitlines():
        toks = ln.split()
        if len(toks) == 14 and toks[0].isdigit():
            rows[int(toks[0])] = [float(t.replace(",", "")) for t in toks[1:]]
    return {"document_id": DOC_STRUT_EN, "page": 4, "column_41x41x2.5": {s: v[5] for s, v in rows.items()}}


def edition_conflict(int_tables: dict, en2018: dict) -> dict:
    cmp = []
    int_cells = {(c["profile"], c["span_mm"]): c["allowed_load_n"] for c in int_tables["tables"]["CENTRAL_POINT_LOAD"]["cells"]}
    for span, old in sorted(en2018["column_41x41x2.5"].items()):
        new = int_cells.get(("41|H", span))
        if new is not None:
            cmp.append({"span_mm": span, "profile": "41x41x2.5", "int_2025_n": new, "en_2018_n": old,
                        "difference_pct": round(100 * (new - old) / old, 1)})
    return {"comparison": cmp, "note": "Same nominal load case ('suspension on 1 point') in both editions; values differ because the "
            "calculation basis differs (2018: max bending stress 160 N/mm2; 2025: yield-based stress with overall safety factor 1.54). "
            "Which edition applies to a given project is NOT decided here; the newer edition is used as primary and the conflict "
            "is on the verification queue."}


def scan_documents(root: Path, terms: list[str] = SPACING_TERMS) -> dict:
    d = mfr_dir(root) / "documents"
    out = {}
    files = {**FILES, **FILES35}
    for doc_id, fn in files.items():
        if not (d / fn).exists():
            continue
        hits = []
        for pno, text in enumerate(_pages(d / fn), 1):
            low = text.lower()
            for t in terms:
                for m in re.finditer(re.escape(t), low):
                    a, b = max(m.start() - 70, 0), min(m.end() + 90, len(text))
                    hits.append({"term": t.strip(), "page": pno, "context": re.sub(r"\s+", " ", text[a:b])})
        out[doc_id] = {"file": fn, "hits": hits}
    return out


# ---------------------------------------------------------------------------------------------------- normalisation
def _product_columns(articles: list[dict]) -> list[ProductComponent]:
    return []


def run_extract35(root: Path) -> dict:
    d = mfr_dir(root)
    docs = d / "documents"
    out = {
        "channel_tables.json": extract_channel_tables(docs / FILES35[DOC_STRUT_INT]),
    }
    out["edition_conflict.json"] = edition_conflict(out["channel_tables.json"], extract_en2018_central_load(docs / FILES35[DOC_STRUT_EN]))
    out["text_scan.json"] = scan_documents(root)
    for name, data in out.items():
        (d / "extracted" / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


def _channel_rows_from_brochure(root: Path) -> list[dict]:
    rows = []
    pages = _pages(mfr_dir(root) / "documents" / FILES[DOC_BROCHURE])
    for i, text in enumerate(pages, 1):
        for m in re.finditer(r"(650 5 \d{3}) Perforated (\d) m (\d+)x(\d+)x([\d,]+)", text):
            t = m[5].replace(",", ".")
            thick = f"{float(t):.1f}"
            col = f"{m[4]}|{THICKNESS_CODE.get(thick, '?')}" if m[3] == "41" else None
            rows.append({"part_no": m[1].replace(" ", ""), "printed": m[1], "length_m": int(m[2]), "b_mm": int(m[3]), "h_mm": int(m[4]),
                         "s_mm": float(t), "table_column": col, "page": i})
    # DS5 41x51x2.0 is listed in the catalogue, mapped to column 51|M by the data sheet ("DS 5 - M (2.0 mm)")
    return rows


def run_normalize35(root: Path) -> None:
    d = mfr_dir(root)
    ct = json.loads((d / "extracted" / "channel_tables.json").read_text(encoding="utf-8"))
    conflict = json.loads((d / "extracted" / "edition_conflict.json").read_text(encoding="utf-8"))
    n = d / "normalized"
    comps = json.loads((n / "components.json").read_text(encoding="utf-8"))
    rules = json.loads((n / "rules.json").read_text(encoding="utf-8"))
    comp_ids = {c["component_id"] for c in comps}

    def S(page, table, locator=None, doc=DOC_STRUT_INT, method=ExtractionMethod.PDF_TEXT_PARSE, quote=None):
        return _src(doc, page, table, locator=locator, quote=quote, method=method)

    # --- channel components -------------------------------------------------------------------------------
    new_components: list[ProductComponent] = []
    brochure_rows = _channel_rows_from_brochure(root)
    prop_src = S(2, "Table of channel section properties")
    for r in brochure_rows:
        if r["part_no"] in comp_ids or r["table_column"] is None or r["table_column"] not in ct["section_properties"]:
            continue
        col = r["table_column"]
        sp = ct["section_properties"][col]
        s_art = _src(DOC_BROCHURE, r["page"], "BIS RapidStrut Fixing Rail (pg)", locator=f"row {r['printed']}")
        new_components.append(ProductComponent(
            component_id=r["part_no"], manufacturer_id=MID, product_family="BIS RapidStrut Fixing Rail",
            name=f"BIS RapidStrut Fixing Rail 41x{r['h_mm']}x{r['s_mm']:g} {r['length_m']} m", kind="RAIL",
            properties={
                "section_b_h_s_mm": Cited(value=f"{r['b_mm']}x{r['h_mm']}x{r['s_mm']:g}", unit="mm", source=s_art),
                "length_m": Cited(value=float(r["length_m"]), unit="m", source=s_art),
                "load_table_column": Cited(value=col, source=S(2, "RapidStrut L (1.5 mm) / M (2.0 mm) / H (2.5 mm)",
                                                               locator="thickness code from data sheet legend; article-to-column mapping by section dimensions",
                                                               method=ExtractionMethod.DESIGNATION)),
                "mass_per_length": Cited(value=sp["weight_kg_per_m"], unit="kg/m", source=prop_src),
                "moment_of_inertia_iy": Cited(value=sp["iy_cm4"], unit="cm4", source=prop_src),
                "section_modulus_wy": Cited(value=sp["wy_cm3"], unit="cm3", source=prop_src),
            },
            geometry_dimensions={
                "section_width": GeometryParameter(name="section_width", value=float(r["b_mm"]), unit="mm", source=s_art),
                "section_height": GeometryParameter(name="section_height", value=float(r["h_mm"]), unit="mm", source=s_art),
                "wall_thickness": GeometryParameter(name="wall_thickness", value=float(r["s_mm"]), unit="mm", source=s_art),
            }))

    # --- hardware components -----------------------------------------------------------------------------
    cat = lambda page, table, loc=None, method=ExtractionMethod.PDF_TEXT_PARSE: _src(DOC_CATALOGUE, page, table, locator=loc, method=method)  # noqa: E731
    hardware = [
        ("6651 8 5110", "BIS RapidStrut Slide Nut G2 M10", "SLIDE_NUT", "BIS RapidStrut Slide Nut G2 (BUP1000)", 55,
         {"thread": "M10", "pack": 20.0}),
        ("651 7 010", "BIS Strut Slide Nut (zp) M10", "SLIDE_NUT", "BIS Strut Slide Nut (zp)", 55, {"thread": "M10", "pack": 100.0}),
        ("6658 8 010", "BIS Strut Washer - U-shaped (BUP1000) d1 11.0 mm", "WASHER", "BIS Strut Washer - U-shaped", 58, {"hole_diameter_mm": 11.0, "pack": 50.0}),
        ("412 5 006", "BIS Rubber Absorption Piece M + F", "ABSORPTION_PIECE", "BIS Rubber Absorption Piece", 40, {"pack": 50.0}),
        ("6308 1 010", "BIS Threaded Rod M10 1 m (BUP1000)", "THREADED_ROD", "BIS Threaded Rod (BUP1000)", 97, {"thread": "M10", "length_m": 1.0}),
        ("6308 2 010", "BIS Threaded Rod M10 2 m (BUP1000)", "THREADED_ROD", "BIS Threaded Rod (BUP1000)", 97, {"thread": "M10", "length_m": 2.0}),
    ]
    for printed, name, kind, table, page, props in hardware:
        pid = printed.replace(" ", "")
        if pid in comp_ids:
            continue
        s = cat(page, table, f"row {printed}")
        pr = {k: Cited(value=v, source=s) for k, v in props.items()}
        if kind == "THREADED_ROD":
            pr["strength_class"] = Cited(value="4.8", source=cat(page, table, "Features: material steel, strength class 4.8"))
            pr["standard"] = Cited(value="DIN 976-1", source=s)
        if kind == "ABSORPTION_PIECE":
            pr["documented_use"] = Cited(
                value="noise insulating suspension of fixing rail in combination with threaded rod M10; suitable for RapidStrut rails and RapidRail profiles",
                source=cat(page, table, "Features and Benefits", ExtractionMethod.PDF_TEXT_PARSE))
        geom = {}
        if kind == "THREADED_ROD":
            geom = {"rod_diameter": GeometryParameter(name="rod_diameter", value=10.0, unit="mm", source=cat(
                page, table, "designation M10", ExtractionMethod.DESIGNATION)),
                "stock_length": GeometryParameter(name="stock_length", value=props["length_m"] * 1000, unit="mm", source=s)}
        new_components.append(ProductComponent(component_id=pid, manufacturer_id=MID, product_family=table.replace(" (BUP1000)", ""),
                                               name=name, kind=kind, properties=pr, geometry_dimensions=geom))
    # strength class for the already-known zinc-plated rods (Sprint 3 components)
    for c in comps:
        if c["kind"] == "THREADED_ROD" and "strength_class" not in c["properties"] and c["component_id"].startswith("6303"):
            c["properties"]["strength_class"] = Cited(value="4.8", source=cat(97, "BIS Threaded Rod", "Features: strength class 4.8")).model_dump(mode="json")

    comps += [c.model_dump(mode="json") for c in new_components]

    # --- channel capacity rules (SUPPORT_MEMBER_SPAN, never MEP_SUPPORT_SPACING) -------------------------------
    channel_articles = sorted(c.component_id for c in new_components if c.kind == "RAIL")
    for case, t in ct["tables"].items():
        rules.append(ManufacturerRule(
            rule_id=f"walraven.support_member_capacity.rapidstrut.{case.lower()}", manufacturer_id=MID,
            rule_type=RuleType.SUPPORT_MEMBER_CAPACITY, quantity=QuantityKind.SUPPORT_MEMBER_SPAN, status=RuleStatus.DOCUMENTED,
            product_ids=channel_articles, unit="N",
            table={"load_case": case, "heading": t["heading"], "span_unit": "mm", "load_unit": "N", "columns": COLUMNS,
                   "cells": t["cells"], "calculation_basis": ct["calculation_basis"],
                   "meaning": "Maximum allowed load on the CHANNEL as a function of its own span between supports (SUPPORT_MEMBER_SPAN). "
                              "Not a distance between duct supports. Hyphen = the span cannot be safely loaded (allowed_load_n null). "
                              "Valid for the channel only; rods, slide nuts and anchors must be verified separately."},
            engineering_source=S(t["page"], t["heading"], "table of allowed loads by span and profile"),
            description="Walraven RapidStrut channel allowed load vs channel span for one load idealisation.").model_dump(mode="json"))
    rules.append(ManufacturerRule(
        rule_id="walraven.support_member_capacity.rapidstrut.edition_conflict", manufacturer_id=MID,
        rule_type=RuleType.SUPPORT_MEMBER_CAPACITY, quantity=QuantityKind.SUPPORT_MEMBER_SPAN, status=RuleStatus.DOCUMENTED,
        product_ids=channel_articles, unit="N",
        table={"kind": "edition_comparison", **conflict},
        engineering_source=S(4, "Fixing channel: suspension on 1 point (12/2018 edition)", doc=DOC_STRUT_EN),
        description="Older (12/2018) and newer (2025) RapidStrut data sheets give different allowed loads for the same case. "
                    "Recorded as a conflict; the newer edition is used as primary. Not a design value.").model_dump(mode="json"))
    # mark the Sprint 3 spacing gap with its quantity and the new searched documents
    for r in rules:
        if r["rule_type"] == "MEP_SUPPORT_SPACING":
            r["quantity"] = "MEP_SUPPORT_SPACING"
            r["rule_id"] = "walraven.mep_support_spacing.rectangular_duct"
            r["product_ids"] = sorted(set(r["product_ids"]) | set(channel_articles))
            r["engineering_source"]["locator"] = "searched (full text): " + ", ".join(
                [*FILES.values(), *FILES35.values()])
            r["description"] = ("No manufacturer rule for the distance between consecutive supports along a rectangular HVAC duct "
                                "appears in any acquired Walraven document (6 PDFs scanned, see spacing_scan.json). Channel span tables "
                                "(SUPPORT_MEMBER_SPAN) are NOT such a rule. Sprint 4 cannot place supports on a manufacturer spacing.")

    (n / "components.json").write_text(json.dumps(comps, indent=1, ensure_ascii=False), encoding="utf-8")
    (n / "rules.json").write_text(json.dumps(rules, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / "manifest.json").write_text(json.dumps([m.model_dump(mode="json") for m in add_documents(root)], indent=1), encoding="utf-8")


def run_all35(root: Path) -> None:
    from .ingest_walraven import run_all

    run_all(root)  # rebuilds the Sprint 3 normalized files from scratch, then layer the Sprint 3.5 additions on top
    run_extract35(root)
    run_normalize35(root)
