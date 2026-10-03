"""Deterministic ingestion of the Walraven source set used in Sprint 3.

Stages (each writes JSON next to the documents, nothing is fetched here):

1. ``extract``    PDF text layer -> ``extracted/*.json`` (raw rows with page numbers; MACHINE_EXTRACTED)
2. ``normalize``  extracted rows + a few documented gaps -> ``normalized/*.json`` (typed catalogue models)

Nothing is promoted to a verified status. Statements that could not be tied to a primary document we hold (the
bracket dimensions seen only in a web-search summary of a page that answered HTTP 403) are stored with
``UNKNOWN`` verification and the ``SECONDARY_WEB_SUMMARY`` method.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

from .models import (
    AssemblyRelation,
    Cited,
    EngineeringSource,
    ExtractionMethod,
    GeometryParameter,
    LicenceStatus,
    Manufacturer,
    ManufacturerDocument,
    ManufacturerProduct,
    ManufacturerRule,
    ProductApplicability,
    ProductAssembly,
    ProductComponent,
    QuantityKind,
    Range,
    RuleStatus,
    RuleType,
    VerificationStatus,
)

MID = "walraven"
RETRIEVED = date(2026, 10, 3)
BASE = "https://files.walraven.com/repository/rnd/documents"

DOC_BRACKET = "walraven-f0515-bracket-rect-ductwork-en-uk"
DOC_WEIGHTS = "walraven-duct-dimensions-weights-en-2019"
DOC_BROCHURE = "walraven-bis-ventilation-brochure-int"
DOC_WEB_BRACKET = "walraven-web-bracket-rect-ductwork-page"
DOC_BIM = "walraven-bim-library"

FILES = {
    DOC_BRACKET: "BIS-Support-Bracket-Rectangular-Ductwork-F-05-15-EN-UK.pdf",
    DOC_WEIGHTS: "Air-Duct-Dimensions-and-Weights-data-sheet-EN.pdf",
    DOC_BROCHURE: "BIS-Ventilation-Brochure-INT.pdf",
}


def mfr_dir(root: Path) -> Path:
    return root / "data" / "manufacturers" / MID


# ------------------------------------------------------------------------------------------------ manifest
def build_manifest(root: Path) -> list[ManufacturerDocument]:
    docs_dir = mfr_dir(root) / "documents"

    def sha(name: str) -> str | None:
        p = docs_dir / name
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

    note_licence = (
        "Walraven publishes the file for download but states no redistribution licence in the file; treated as "
        "reference-only and NOT committed to git."
    )
    return [
        ManufacturerDocument(
            document_id=DOC_BRACKET, manufacturer_id=MID,
            title="BIS Support Bracket Rectangular Ductwork (F 05 15)", document_type="DATASHEET",
            source_url=f"{BASE}/EN-UK/BIS%20Support%20Bracket%20Rectangular%20Ductwork%20-%20F%2005%2015%20(EN-UK).pdf",
            retrieval_date=RETRIEVED, version_date="03/2025", local_filename=FILES[DOC_BRACKET],
            licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note_licence, sha256=sha(FILES[DOC_BRACKET]),
            notes="One page: part numbers, types, thread, Fa,z. The drawing with dimensions is an image, not text.",
        ),
        ManufacturerDocument(
            document_id=DOC_WEIGHTS, manufacturer_id=MID,
            title="Air Duct Dimensions and Weights (data sheet)", document_type="DATASHEET",
            source_url=f"{BASE}/Air-Duct-Dimensions-and-Weights-data-sheet-EN.pdf", retrieval_date=RETRIEVED,
            version_date="03/2019", local_filename=FILES[DOC_WEIGHTS],
            licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note_licence, sha256=sha(FILES[DOC_WEIGHTS]),
            notes="Tabulated duct mass in kg/m by B x H, non-insulated and insulated. 'Tool for selecting fixing materials only.'",
        ),
        ManufacturerDocument(
            document_id=DOC_BROCHURE, manufacturer_id=MID,
            title="Walraven Fixings for Ventilation Systems (brochure)", document_type="BROCHURE",
            source_url=f"{BASE}/BIS-Ventilation-Brochure-INT.pdf", retrieval_date=RETRIEVED,
            version_date="04/2016 (page footers 02/2015-04/2016)", local_filename=FILES[DOC_BROCHURE],
            licence_status=LicenceStatus.NOT_REDISTRIBUTABLE, licence_note=note_licence, sha256=sha(FILES[DOC_BROCHURE]),
            notes="20 pages of article lists. Page 4 lists the rectangular-duct brackets but their article numbers are images.",
        ),
        ManufacturerDocument(
            document_id=DOC_WEB_BRACKET, manufacturer_id=MID,
            title="Walraven Support Bracket Rectangular Ductwork - product page", document_type="WEB_PAGE",
            source_url="https://www.walraven.com/en/products/walraven-support-bracket-rectangular-ductwork-2/",
            retrieval_date=RETRIEVED, local_filename=None, licence_status=LicenceStatus.UNKNOWN,
            acquisition_status="BLOCKED",
            notes=(
                "HTTP 403 (bot protection) for both curl and the fetch tool; no attempt was made to circumvent it. "
                "Overall envelope dimensions (4125001: height 100, width 30, depth 40 mm; 4125003: height 63, width 30, "
                "depth 76 mm) were seen only in a web-search result summary of this page. Secondary, unverified."
            ),
        ),
        ManufacturerDocument(
            document_id=DOC_BIM, manufacturer_id=MID,
            title="Walraven BIM library / BIMobject listing", document_type="BIM_OBJECT",
            source_url="https://www.walraven.com/us/bim/", retrieval_date=RETRIEVED, local_filename=None,
            licence_status=LicenceStatus.UNKNOWN, acquisition_status="BLOCKED",
            notes=(
                "Search results state free BIM objects (Revit, SketchUp, Archicad, Vectorworks) exist and that a Revit plug-in "
                "gives access. walraven.com and bimobject.com answered HTTP 403 (Cloudflare challenge); downloads also "
                "need an account. No manufacturer IFC or STEP file was obtained. Whether a rectangular-duct bracket object "
                "exists could not be confirmed."
            ),
        ),
    ]


# ------------------------------------------------------------------------------------------------ extraction
def _pages(pdf: Path) -> list[str]:
    import pypdf

    return [(p.extract_text() or "") for p in pypdf.PdfReader(str(pdf)).pages]


def extract_bracket(pdf: Path) -> dict:
    text = _pages(pdf)[0]
    rows = []
    for m in re.finditer(r"^(\d{7})\s+([A-Z])\s+(M\d+)\s+(\d+)\s+(\d+)\s*$", text, re.M):
        rows.append({"part_no": m[1], "type": m[2], "thread": m[3], "fa_z_n": int(m[4]), "pack": int(m[5]), "page": 1})
    feats = [ln.strip("■ ").strip() for ln in text.splitlines() if ln.strip().startswith("■")]
    return {"document_id": DOC_BRACKET, "rows": rows, "feature_statements": feats, "page": 1,
            "table_heading": "Part No. / Type / R / Fa,z (N) / Pack"}


def _parse_triangle(lines: list[str], cols: list[int]) -> dict[tuple[int, int], float]:
    """Upper-triangular table: row label B, values for the columns H >= B in order. Dashes are absent cells."""
    out: dict[tuple[int, int], float] = {}
    for ln in lines:
        toks = ln.replace(",", "").split()
        if not toks or not toks[0].isdigit():
            continue
        b = int(toks[0])
        vals = [t for t in toks[1:] if t != "-"]
        hs = [h for h in cols if h >= b]
        if len(vals) != len(hs):
            raise ValueError(f"row B={b}: {len(vals)} values for {len(hs)} columns")
        for h, v in zip(hs, vals):
            out[(b, h)] = float(v)
    return out


def extract_weights(pdf: Path) -> dict:
    pages = _pages(pdf)
    tables = {}
    for page_no, kind in ((2, "NON_INSULATED"), (3, "INSULATED")):
        lines = pages[page_no - 1].splitlines()
        # first matrix: H columns 560..3150; second matrix: H columns 200..500
        wide_cols = [560, 630, 710, 800, 900, 1000, 1120, 1250, 1400, 1600, 1800, 2000, 2240, 2500, 2800, 3150]
        narrow_cols = [200, 224, 250, 280, 315, 355, 400, 450, 500]
        split = next(i for i, ln in enumerate(lines) if ln.startswith("200 224 250"))
        wide_rows = [ln for ln in lines[:split] if re.match(r"^\d[\d,]* ", ln) and not ln.startswith("560 630")]
        narrow_rows = lines[split + 1:]
        narrow_rows = [ln for ln in narrow_rows if re.match(r"^\d{3} ", ln)][:9]
        # wide matrix rows contain H>=560 only; B rows 200..3150. Row B<=500 have values for ALL wide columns.
        wide: dict[tuple[int, int], float] = {}
        for ln in wide_rows:
            toks = ln.replace(",", "").split()
            b = int(toks[0])
            vals = [t for t in toks[1:] if t != "-"]
            hs = [h for h in wide_cols if h >= b]
            if len(vals) != len(hs):
                raise ValueError(f"{kind} wide row B={b}: {len(vals)} values for {len(hs)} columns")
            wide.update({(b, h): float(v) for h, v in zip(hs, vals)})
        narrow = _parse_triangle(narrow_rows, narrow_cols)
        merged = {**narrow, **wide}
        tables[kind] = {
            "page": page_no,
            "unit": "kg/m",
            "cells": [{"B_mm": b, "H_mm": h, "kg_per_m": v} for (b, h), v in sorted(merged.items())],
            "notes": [ln.strip() for ln in pages[page_no - 1].splitlines() if "Density" in ln or "Weights for flanges" in ln],
        }
    return {"document_id": DOC_WEIGHTS, "tables": tables,
            "caveat": "Table lists B (rows) x H (columns) with H >= B; symmetric use (sorted dimensions) is an interpretation."}


def extract_brochure(pdf: Path) -> dict:
    pages = _pages(pdf)
    rods, aero_rail = [], []
    for i, text in enumerate(pages, 1):
        for m in re.finditer(r"(630 \d (\d{3})) (M\d+) (\d) m (\d+)", text):
            rods.append({"part_no": m[1].replace(" ", ""), "printed": m[1], "thread": m[3], "length_m": int(m[4]), "pack": int(m[5]), "page": i})
        for m in re.finditer(r"(650 2 \d{3}) BIS Aero\S* (\d+) (\d+) x (\d+) x ([\d,]+) (\d+)", text):
            aero_rail.append({"part_no": m[1].replace(" ", ""), "printed": m[1], "name": f"BIS Aero Rail {m[2]}",
                              "section_as_printed": f"{m[3]} x {m[4]} x {m[5]}",
                              "numbers": [float(m[3]), float(m[4]), float(m[5].replace(',', '.'))],
                              "pack": int(m[6]), "page": i})
    material = {"aero_rail": "steel S250GD+Z275 (EN10346), minimal yield strength 250 N/mm2, pre-galvanized", "page": 3}
    rod_std = "according to DIN 976-1; material steel, zinc plated"
    return {"document_id": DOC_BROCHURE, "threaded_rods": rods, "aero_rails": aero_rail,
            "aero_rail_material_statement": material, "threaded_rod_statement": rod_std,
            "gaps": ["no maximum support spacing for rectangular ducts", "no load capacity for threaded rods",
                     "no loading table for BIS Aero Rail", "rectangular-duct bracket article numbers are images on page 4"]}


def run_extract(root: Path) -> None:
    d = mfr_dir(root)
    (d / "extracted").mkdir(parents=True, exist_ok=True)
    out = {
        "bracket.json": extract_bracket(d / "documents" / FILES[DOC_BRACKET]),
        "duct_weights.json": extract_weights(d / "documents" / FILES[DOC_WEIGHTS]),
        "brochure.json": extract_brochure(d / "documents" / FILES[DOC_BROCHURE]),
    }
    for name, data in out.items():
        (d / "extracted" / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ normalisation
def _src(doc, page=None, table=None, locator=None, quote=None, method=ExtractionMethod.PDF_TEXT_PARSE,
         status=VerificationStatus.MACHINE_EXTRACTED) -> EngineeringSource:
    return EngineeringSource(manufacturer_id=MID, document_id=doc, page=page, table=table, locator=locator, quote=quote,
                             extraction_method=method, verification_status=status)


def _web_src(locator: str) -> EngineeringSource:
    return _src(DOC_WEB_BRACKET, locator=locator, method=ExtractionMethod.SECONDARY_WEB_SUMMARY,
                status=VerificationStatus.UNKNOWN)


def run_normalize(root: Path) -> dict:
    d = mfr_dir(root)
    br = json.loads((d / "extracted" / "bracket.json").read_text(encoding="utf-8"))
    wt = json.loads((d / "extracted" / "duct_weights.json").read_text(encoding="utf-8"))
    bro = json.loads((d / "extracted" / "brochure.json").read_text(encoding="utf-8"))
    family = "BIS Support Bracket Rectangular Ductwork"

    stmt = next(s for s in br["feature_statements"] if "rectangular air ducts" in s)
    rect_app = ProductApplicability(
        mep_domain=Cited(value="DUCT", source=_src(DOC_BRACKET, 1, br["table_heading"], quote=stmt)),
        duct_shape=Cited(value="RECTANGULAR", source=_src(DOC_BRACKET, 1, "Features and benefits", quote=stmt)),
        documented_statements=[Cited(value=stmt, source=_src(DOC_BRACKET, 1, "Features and benefits", quote=stmt))],
    )

    web_dims = {"4125001": {"height": 100.0, "width": 30.0, "depth": 40.0},
                "4125003": {"height": 63.0, "width": 30.0, "depth": 76.0}}
    products: list[ManufacturerProduct] = []
    for r in br["rows"]:
        pid = r["part_no"]
        row_src = _src(DOC_BRACKET, r["page"], br["table_heading"], locator=f"row Part No. {pid}, Type {r['type']}")
        fa = Cited(value=float(r["fa_z_n"]), unit="N", source=row_src)
        comp = ProductComponent(
            component_id=pid, manufacturer_id=MID, product_family=family, name=f"{family} Type {r['type']}", kind="BRACKET",
            properties={
                "type": Cited(value=r["type"], source=row_src),
                "thread": Cited(value=r["thread"], source=row_src),
                "max_allowed_load_fa_z": fa,
                "pack_quantity": Cited(value=float(r["pack"]), unit="pieces", source=row_src),
                "pop_rivet_hole_diameter": Cited(value=4.5, unit="mm", source=_src(
                    DOC_BRACKET, 1, "Features and benefits", quote="with hole Ø 4.5 mm for pop-rivet connection")),
                "material": Cited(value="steel metal parts; TPE rubber silent block (black); zinc plated", source=_src(
                    DOC_BRACKET, 1, "Features and benefits")),
            },
            geometry_dimensions={
                k: GeometryParameter(name=f"envelope_{k}", value=v, unit="mm", source=_web_src(
                    f"{k} of article {pid} as quoted in a web-search summary"))
                for k, v in web_dims[pid].items()
            },
        )
        products.append(ManufacturerProduct(product_id=pid, manufacturer_id=MID, product_family=family,
                                            name=comp.name, component=comp, applicability=rect_app, max_allowed_load_n=fa))

    rods = []
    rod_src = lambda r: _src(DOC_BROCHURE, r["page"], "BIS Threaded Rods", locator=f"row {r['printed']}")  # noqa: E731
    for r in bro["threaded_rods"]:
        if r["thread"] != "M10":
            continue
        s = rod_src(r)
        diam = GeometryParameter(name="rod_diameter", value=10.0, unit="mm", source=_src(
            DOC_BROCHURE, r["page"], "BIS Threaded Rods", locator=f"designation '{r['thread']}' of {r['printed']}",
            method=ExtractionMethod.DESIGNATION))
        length = GeometryParameter(name="stock_length", value=r["length_m"] * 1000.0, unit="mm", source=s)
        rods.append(ProductComponent(
            component_id=r["part_no"], manufacturer_id=MID, product_family="BIS Threaded Rods",
            name=f"BIS Threaded Rod {r['thread']} {r['length_m']} m", kind="THREADED_ROD",
            properties={"thread": Cited(value=r["thread"], source=s),
                        "standard": Cited(value="DIN 976-1", source=_src(DOC_BROCHURE, r["page"], "BIS Threaded Rods")),
                        "material": Cited(value="steel, zinc plated", source=_src(DOC_BROCHURE, r["page"], "BIS Threaded Rods"))},
            geometry_dimensions={"rod_diameter": diam, "stock_length": length}))

    rails = []
    for r in bro["aero_rails"]:
        s = _src(DOC_BROCHURE, r["page"], "BIS Aero Rail", locator=f"row {r['printed']}", quote=r["section_as_printed"])
        rails.append(ProductComponent(
            component_id=r["part_no"], manufacturer_id=MID, product_family="BIS Aero Rail", name=r["name"], kind="RAIL",
            properties={"section_as_printed_mm": Cited(value=r["section_as_printed"], unit="mm", source=s),
                        "material": Cited(value=bro["aero_rail_material_statement"]["aero_rail"], source=_src(
                            DOC_BROCHURE, 3, "BIS Aero Rail"))},
            geometry_dimensions={}))  # axis labels and the lip geometry of the profile are not documented

    # --- rules -------------------------------------------------------------------------------------
    rules: list[ManufacturerRule] = []
    for p in products:
        rules.append(ManufacturerRule(
            rule_id=f"walraven.max_allowed_load.{p.product_id}", manufacturer_id=MID, rule_type=RuleType.MAX_ALLOWED_LOAD,
            status=RuleStatus.DOCUMENTED, applicability=rect_app, product_ids=[p.product_id],
            value=p.max_allowed_load_n.value, unit="N", engineering_source=p.max_allowed_load_n.source,
            description="Maximum allowed load Fa,z per bracket as printed in the datasheet. The datasheet does not define "
                        "the load case, safety factor or test basis."))
    rules.append(ManufacturerRule(
        rule_id="walraven.fixing.pop_rivet_hole", manufacturer_id=MID, rule_type=RuleType.FIXING_REQUIREMENT,
        status=RuleStatus.DOCUMENTED, applicability=rect_app, product_ids=[p.product_id for p in products],
        value=4.5, unit="mm", engineering_source=_src(DOC_BRACKET, 1, "Features and benefits",
                                                      quote="with hole Ø 4.5 mm for pop-rivet connection"),
        description="Bracket has a hole of diameter 4.5 mm for a pop-rivet connection to the duct. Rivet article, "
                    "number of rivets and duct wall requirements are not documented."))
    duct_app = ProductApplicability(
        mep_domain=Cited(value="DUCT", source=_src(DOC_WEIGHTS, 1)),
        duct_shape=Cited(value="RECTANGULAR", source=_src(DOC_WEIGHTS, 2, "Air Duct: Non-Insulated")),
        width_range_mm=Cited(value=Range(min=200, max=3150), unit="mm", source=_src(DOC_WEIGHTS, 2, "table header B")),
        height_range_mm=Cited(value=Range(min=200, max=3150), unit="mm", source=_src(DOC_WEIGHTS, 2, "table header H")))
    for kind, label in (("NON_INSULATED", "non-insulated"), ("INSULATED", "insulated")):
        t = wt["tables"][kind]
        rules.append(ManufacturerRule(
            rule_id=f"walraven.duct_mass.{kind.lower()}", manufacturer_id=MID, rule_type=RuleType.DUCT_MASS_PER_LENGTH,
            status=RuleStatus.DOCUMENTED, applicability=duct_app, unit="kg/m",
            table={"cells": t["cells"], "notes": t["notes"], "variant": label,
                   "interpretation": "H>=B triangle in the document; symmetric lookup by sorted (B,H) is an interpretation"},
            engineering_source=_src(DOC_WEIGHTS, t["page"], f"Air Duct: {label} - Declaration of weight in kg/m"),
            description=f"Documented duct mass per metre ({label}). Datasheet states it is a tool for selecting fixing "
                        "materials only; flange and bracing weights were estimated by the manufacturer."))
    searched = f"{DOC_BRACKET}, {DOC_BROCHURE}, {DOC_WEIGHTS}"
    rules.append(ManufacturerRule(
        rule_id="walraven.mep_support_spacing.rectangular_duct", manufacturer_id=MID, rule_type=RuleType.MEP_SUPPORT_SPACING,
        quantity=QuantityKind.MEP_SUPPORT_SPACING,
        status=RuleStatus.NOT_DOCUMENTED, applicability=rect_app, product_ids=[p.product_id for p in products],
        engineering_source=_src(DOC_BRACKET, method=ExtractionMethod.NOT_DOCUMENTED,
                                locator=f"searched: {searched}", status=VerificationStatus.UNKNOWN),
        description="No maximum support spacing for rectangular ducts appears in the acquired documents. Sprint 4 must not "
                    "place supports on a spacing until a documented value is added (or the manufacturer is asked)."))

    # --- assembly ------------------------------------------------------------------------------------
    rod_ids = [r.component_id for r in rods]
    rel_src = _src(DOC_BROCHURE, 17, "BIS Threaded Rods", locator="thread designation M10 on bracket (datasheet) and rod (brochure)",
                   method=ExtractionMethod.DESIGNATION)
    assembly = ProductAssembly(
        assembly_id="walraven.bracket_rectangular_duct.threaded_rod_hanger", manufacturer_id=MID, product_family=family,
        description=("Candidate threaded-rod hanger built from documented articles: rectangular-duct support bracket(s) "
                     "(M10 thread) on M10 threaded rod(s). The combination is inferred from matching thread designations; "
                     "no Walraven document in the acquired set describes it as a system."),
        components=[*[p.component for p in products], *rods],
        relations=[AssemblyRelation(parent_id=p.product_id, child_id=rid, quantity=None,
                                    role="M10 suspension rod for bracket", relation_source=rel_src)
                   for p in products for rid in rod_ids],
        undocumented=["number of brackets per duct / per support", "rivet article and rivet count", "rod load capacity",
                      "structural anchor / beam clamp choice and its capacity", "maximum support spacing",
                      "size range of ducts the brackets may carry", "installation orientation limits",
                      "rail (BIS Aero Rail) loading table for trapeze use"])

    n = d / "normalized"
    n.mkdir(parents=True, exist_ok=True)
    out = {
        "manufacturer.json": Manufacturer(manufacturer_id=MID, name="Walraven", website="https://www.walraven.com").model_dump(mode="json"),
        "products.json": [p.model_dump(mode="json") for p in products],
        "components.json": [c.model_dump(mode="json") for c in [*rods, *rails]],
        "rules.json": [r.model_dump(mode="json") for r in rules],
        "assemblies.json": [assembly.model_dump(mode="json")],
    }
    for name, data in out.items():
        (n / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    man = build_manifest(root)
    (d / "manifest.json").write_text(json.dumps([m.model_dump(mode="json") for m in man], indent=1), encoding="utf-8")
    return out


def run_all(root: Path) -> None:
    run_extract(root)
    run_normalize(root)
