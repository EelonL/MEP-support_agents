"""Structured extraction of the Dahl / Fischer 'kannakkeet ja kiinnitystarvikkeet 2025' catalogue (DISTRIBUTOR_CATALOG).

Every row of the catalogue carries a Dahl LVI number, a PIKA code, a manufacturer article number and a short 'TARKENNE' (specification). Product data are
extracted ONLY from what a row or a section title says. Orientation applicability, load capacity and pipe-material restrictions are not printed in this
catalogue, so they are NOT_DOCUMENTED (never defaulted to true). The meaning of 'eristetty' in this catalogue is a property of the CLAMP (an insulating
lining), not a statement about the insulation of the pipe it holds.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from .authority import SourceAuthority

DOC_ID = "dahl-kannakkeet-kiinnitystarvikkeet-2025"
DOC_FILE = "fischer-taskuesite-2025-web.pdf"


class Documented(StrEnum):
    DOCUMENTED_TRUE = "DOCUMENTED_TRUE"
    DOCUMENTED_FALSE = "DOCUMENTED_FALSE"
    NOT_DOCUMENTED = "NOT_DOCUMENTED"


class ClampLining(StrEnum):
    INSULATING_LINING = "INSULATING_LINING"  # 'eristetty'
    NO_LINING = "NO_LINING"  # 'eristämätön'
    COLD_INSULATION_CLAMP = "COLD_INSULATION_CLAMP"  # 'kylmäeriste' (Kylmäpidin FRSK)
    NOT_DOCUMENTED = "NOT_DOCUMENTED"


class ProductKind(StrEnum):
    PIPE_CLAMP = "PIPE_CLAMP"
    VENTILATION_CLAMP = "VENTILATION_CLAMP"
    THREADED_ROD = "THREADED_ROD"
    BEAM_CLAMP = "BEAM_CLAMP"
    RAIL = "RAIL"
    RAIL_ACCESSORY = "RAIL_ACCESSORY"
    FIXING = "FIXING"
    OTHER = "OTHER"


class CatalogueRow(BaseModel):
    manufacturer: str = "fischer"
    distributor: str = "Dahl"
    lvi_number: str
    pika_code: str
    alry_code: str
    manufacturer_article: str
    family: str | None  # manufacturer product family where the section title names one (FGRS, FRS, FTSR, ...)
    section_title: str
    chapter: str | None
    kind: ProductKind
    specification_text: str  # the TARKENNE text as printed (whitespace-normalised)
    od_min_mm: float | None = None
    od_max_mm: float | None = None
    nominal_size_label: str | None = None  # imperial label printed with the row, e.g. 1/2" or 2"
    thread_interface: list[str] = Field(default_factory=list)  # M8, M10, M12 as printed
    sleeve_thread: str | None = None  # 'muhva' (female socket) thread printed, e.g. 1/2"
    lining: ClampLining = ClampLining.NOT_DOCUMENTED
    material_or_coating: str | None = None
    flange_thickness_min_mm: float | None = None  # beam clamps
    flange_thickness_max_mm: float | None = None
    rod_diameter_mm: float | None = None  # threaded rods: the printed size
    horizontal_applicability: Documented = Documented.NOT_DOCUMENTED
    vertical_applicability: Documented = Documented.NOT_DOCUMENTED
    suspension_only: Documented = Documented.NOT_DOCUMENTED
    load_capacity: Documented = Documented.NOT_DOCUMENTED
    pipe_material_restriction: str = "NOT_DOCUMENTED"
    document_id: str = DOC_ID
    page: int
    authority: SourceAuthority = SourceAuthority.DISTRIBUTOR_CATALOG
    verification_state: str = "MACHINE_EXTRACTED"


_ROW = re.compile(r"^(\d{7}) +([A-Z0-9]{4}) +(\d{4,5}) +([A-Z0-9][A-Z0-9.\-]{3,}) +(.*)$")
_ROW_START = re.compile(r"^\d{7}\b")
COPPER_TUBE_PAGES = (16, 17)  # table of contents: "Kupariputkenpitimet, pinta-asennus" (printed pages 15-16 = PDF pages 16-17)
_FAMILIES = ("FRSN Triple", "FRS Triple", "FGRS", "FRSN", "FRSM", "FRSK", "FRS-L", "FRS", "FTSR", "FTSN", "FUS", "FLS", "FSM", "FCN", "FHS", "TKL", "FMPSU", "DPF", "DPP", "GPL", "GPSR", "FPX", "FBS", "FBN", "FIS")
_THREAD = re.compile(r"M(?:8|10|12|16|20)(?:\s*/\s*(?:M)?(?:8|10|12|16|20))*(?:/)?")
_RANGE = re.compile(r"(?<![\d/])(\d{1,3})\s*-\s*(\d{1,3})(?:\s*mm)?(?![\d/])")
_SINGLE = re.compile(r"(?<![\d/xX.-])(\d{2,3})\s*mm\b")
_IMPERIAL = re.compile(r"(\d(?: \d/\d)?|\d/\d)\"")
_SKIP = ("www.dahl.fi", "www.fischerfinland.fi", "LVI-NRO", "PIKA", "ALRY TUOTE-", "ALRY", "TUOTE-", "NRO", "TARKENNE", "TUOTE-NRO TARKENNE", "ALRY TUOTE-NRO TARKENNE")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def _family(title: str) -> str | None:
    for f in _FAMILIES:
        if re.search(rf"(?<![A-Za-z]){re.escape(f)}(?![A-Za-z-])", title):
            return f
    return None


def _kind(title: str, chapter: str | None, page: int) -> ProductKind:
    t = title.lower()
    c = (chapter or "").lower()
    if "ilmastointi" in t or "ilmastointi" in c or "kuilukannake" in t:
        return ProductKind.VENTILATION_CLAMP
    if "kierretanko" in t or "r-kierretanko" in t:
        return ProductKind.THREADED_ROD
    if "palkkipidin" in t:
        return ProductKind.BEAM_CLAMP
    if "asennuskisko" in t or "u-kattokisko" in t or "u-kisko" in t or "l-kisko" in t or "l-kattokisko" in t:
        return ProductKind.RAIL
    if any(w in t for w in ("liukumutteri", "kiskon jatko", "asennuskulma", "päätytuki", "kiinnityslevy", "konsolikannake", "kääntöpala", "pikakiinnityspala", "peitehattu", "runkolevy", "tr-vanne", "u-pultti")):
        return ProductKind.RAIL_ACCESSORY
    if page <= 16 and any(w in t for w in ("kannake", "pidin", "pitimet", "kylmäpidin", "viemärikannake")):
        return ProductKind.PIPE_CLAMP
    if page >= 35 or "tulppa" in t or "ankkuri" in t or "ruuvi" in t or "kierretappi" in t or "jatkoholkki" in t or "säätöruuvi" in t:
        return ProductKind.FIXING
    return ProductKind.OTHER


def parse_specification(spec: str, kind: ProductKind, chapter: str | None) -> dict:
    out: dict = {}
    s = _norm(spec)
    thr = []
    for m in _THREAD.finditer(s):
        raw = m.group(0).rstrip("/")
        parts = [p.strip() for p in raw.split("/") if p.strip()]
        for p in parts:
            p = p if p.startswith("M") else "M" + p
            if p not in thr:
                thr.append(p)
    out["thread_interface"] = thr
    imp = _IMPERIAL.search(s)
    if imp and "muhv" not in s[imp.end():imp.end() + 3]:
        out["nominal_size_label"] = imp.group(1) + '"'
    if "muhv" in s.lower():
        m = re.search(r"(\d/\d)\"\s*muh", s)
        out["sleeve_thread"] = (m.group(1) + '"') if m else "muhva"
    if kind in (ProductKind.PIPE_CLAMP,):
        s2 = _THREAD.sub(" ", s)
        rng = _RANGE.search(s2)
        if rng:
            out["od_min_mm"], out["od_max_mm"] = float(rng.group(1)), float(rng.group(2))
        else:
            sg = _SINGLE.search(s2)
            if sg:
                out["od_min_mm"] = out["od_max_mm"] = float(sg.group(1))
    if kind == ProductKind.BEAM_CLAMP:
        m = re.search(r"(\d{1,2})\s*-\s*(\d{1,2})\s*mm", s)
        if m:
            out["flange_thickness_min_mm"], out["flange_thickness_max_mm"] = float(m.group(1)), float(m.group(2))
    if kind == ProductKind.THREADED_ROD:
        m = re.search(r"(?<![\d/])(\d{1,2}) mm", s)
        if m:
            out["rod_diameter_mm"] = float(m.group(1))
    low = s.lower()
    ch = (chapter or "").upper()
    if "kylmäeriste" in low:
        out["lining"] = ClampLining.COLD_INSULATION_CLAMP
    elif re.search(r"\berist(\.|etty|\b)", low) or re.search(r"\ber\.?$", low) or "erist." in low:
        out["lining"] = ClampLining.INSULATING_LINING
    elif "ERISTÄMÄTTÖM" in ch:
        out["lining"] = ClampLining.NO_LINING
    elif "ERISTETYT" in ch and kind == ProductKind.PIPE_CLAMP:
        out["lining"] = ClampLining.INSULATING_LINING
    mat = []
    for k, v in (("hst", "stainless (HST)"), ("a4", "A4 stainless"), ("kuumasinkit", "hot-dip galvanised"), ("sinkitty", "galvanised"), ("zink", "zinc"), ("znk", "zinc")):
        if k in low:
            mat.append(v)
    out["material_or_coating"] = ", ".join(dict.fromkeys(mat)) or None
    return out


def _lines(page_text: str) -> list[str]:
    return [_norm(x) for x in page_text.split("\n")]


def extract_rows(pdf_path: Path) -> tuple[list[CatalogueRow], list[dict]]:
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    rows: list[CatalogueRow] = []
    problems: list[dict] = []
    chapter: str | None = None
    title: str = ""
    for pno, page in enumerate(doc, start=1):
        lines = [l for l in _lines(page.get_text())]
        n = len(lines)
        cur: list[str] | None = None

        def flush():
            nonlocal cur
            if cur is None:
                return
            text = _norm(" ".join(cur))
            m = _ROW.match(text)
            if not m:
                problems.append({"page": pno, "text": text[:120], "problem": "row did not match the LVI/PIKA/ALRY/article pattern"})
            else:
                lvi, pika, alry, art, spec = m.groups()
                kind = _kind(title, chapter, pno)
                fields = parse_specification(spec, kind, chapter)
                restr = "DOCUMENTED_FOR_COPPER" if (pno in COPPER_TUBE_PAGES and kind == ProductKind.PIPE_CLAMP) else "NOT_DOCUMENTED"
                rows.append(CatalogueRow(lvi_number=lvi, pika_code=pika, alry_code=alry, manufacturer_article=art, family=_family(title), section_title=title, chapter=chapter, kind=kind,
                                         specification_text=spec, page=pno, pipe_material_restriction=restr, **fields))
            cur = None

        i = 0
        while i < n:
            ln = lines[i]
            nxt = next((lines[j] for j in range(i + 1, n) if lines[j]), "")
            if not ln or ln in _SKIP or re.fullmatch(r"\d{1,2}", ln) or ln in ("ALRY", "TUOTE-", "NRO"):
                i += 1
                continue
            if nxt == "LVI-NRO":  # a section title
                flush()
                title = ln
                i += 1
                continue
            if ln.isupper() and not any(c.isdigit() for c in ln) and len(ln) > 8 and not _ROW_START.match(ln):
                flush()
                chapter = ln if not (chapter and ln.startswith(("MUHVILLA", "ERISTETYT")) and chapter.endswith("PUTKIPITIMET")) else chapter + " " + ln
                if ln in ("MUHVILLA",):
                    chapter = (chapter or "") if "MUHVILLA" in (chapter or "") else (chapter + " MUHVILLA")
                i += 1
                continue
            if _ROW_START.match(ln):
                flush()
                cur = [ln]
            elif cur is not None:
                cur.append(ln)
            i += 1
        flush()
    return rows, problems


def build_pipe_catalog(root: Path) -> dict:
    pdf = root / "data/manufacturers/dahl/documents" / DOC_FILE
    rows, problems = extract_rows(pdf)
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.kind.value] = counts.get(r.kind.value, 0) + 1
    fam: dict[str, int] = {}
    for r in rows:
        if r.kind == ProductKind.PIPE_CLAMP:
            fam[r.family or "?"] = fam.get(r.family or "?", 0) + 1
    return {
        "source": {"document_id": DOC_ID, "file": DOC_FILE, "sha256": sha, "authority": SourceAuthority.DISTRIBUTOR_CATALOG.value, "title": "Dahl kannakkeet ja kiinnitystarvikkeet 2025 (fischer taskuesite)",
                   "note": "distributor catalogue with explicit Fischer manufacturer article numbers; copyrighted, not committed"},
        "extraction": {"rows": len(rows), "by_kind": counts, "pipe_clamp_families": fam, "unparsed_rows": problems},
        "documentation_gaps": ["horizontal/vertical applicability, suspension-only use, load capacity and pipe-material restrictions are not printed in this catalogue: NOT_DOCUMENTED for every row",
                               "'eristetty' / 'eristämätön' describe the clamp (insulating lining), not the insulation of the pipe; pipe-insulation compatibility is documented only for the FRSK cold-insulation clamp (kylmäeriste)",
                               "no clamp dimensions are printed, so clamp geometry can only be a proxy"],
        "rows": [r.model_dump(mode="json") for r in rows],
    }


def write_pipe_catalog(root: Path) -> dict:
    cat = build_pipe_catalog(root)
    p = root / "data/manufacturers/dahl/normalized/pipe_catalog.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cat, indent=1, ensure_ascii=False), encoding="utf-8")
    return cat


def load_catalog_rows(root: Path) -> tuple[dict, list[CatalogueRow]]:
    p = root / "data/manufacturers/dahl/normalized/pipe_catalog.json"
    cat = json.loads(p.read_text(encoding="utf-8"))
    return cat, [CatalogueRow.model_validate(r) for r in cat["rows"]]
