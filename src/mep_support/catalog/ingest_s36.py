"""Sprint 3.6 ingestion: Fischer (FUS channel system), ETS NORD (duct installation), Dahl (Finnish identity), Finnish spacing guidance.

All values are extracted deterministically from the local copies listed in each manufacturer's manifest; nothing is typed in without a
quote or a number that is checked against the document text (``_expect``). Everything stays MACHINE_EXTRACTED / UNKNOWN: no value is marked verified.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date
from pathlib import Path

from .authority import SourceAuthority
from .fischer_curves import digitise_page, value_at
from .models import (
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
    AssemblyRelation,
    ProductComponent,
    QuantityKind,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from .s36_models import (
    Accessibility,
    DuctSystem,
    FinnishProductIdentity,
    InstallationStatement,
    LoadCaseDefinition,
    LoadCaseId,
    LoadMeaning,
    ProductCrossRef,
    SourceValidity,
    SpacingSourceRecord,
    StatementKind,
)

RETRIEVED = date(2026, 10, 5)
FISCHER, ETS, DAHL, FIN = "fischer", "etsnord", "dahl", "finnish_guidance"
NOT_REDIST = LicenceStatus.NOT_REDISTRIBUTABLE

FUS_CHANNELS = ["FUS 21/1,5", "FUS 21/2,0", "FUS 21/2,5", "FUS 41/1,5", "FUS 41/2,0", "FUS 41/2,5", "FUS 62/2,5", "FUS 21D/2,0", "FUS 41D/2,5", "FUS 62D/2,5"]
LT_DOCS = {f"LT_FUS_EN_T{i}": f"LT_FUS_EN_T{i}.pdf" for i in range(1, 7)}
FB = "https://fiproductmedia.azureedge.net/media"


# ------------------------------------------------------------------------------------------------ helpers
def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t)


def _pdf_pages(path: Path, engine: str = "pypdf") -> list[str]:
    if engine == "pymupdf":
        import pymupdf

        return [p.get_text() for p in pymupdf.open(str(path))]
    import pypdf

    return [(p.extract_text() or "") for p in pypdf.PdfReader(str(path)).pages]


def _html_text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"(?s)<(script|style|noscript).*?</\1>", "", t)
    return html.unescape(_norm(re.sub(r"<[^>]+>", " ", t)))


def _expect(pages: list[str], page: int, quote: str) -> None:
    """The quote must occur on that page (whitespace-insensitive) - guards against page/quote drift."""
    if _norm(quote) not in _norm(pages[page - 1]):
        raise ValueError(f"quote not found on page {page}: {quote!r}")


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _src(mid, doc, page=None, table=None, locator=None, quote=None, method=ExtractionMethod.PDF_TEXT_PARSE,
         status=VerificationStatus.MACHINE_EXTRACTED) -> EngineeringSource:
    return EngineeringSource(manufacturer_id=mid, document_id=doc, page=page, table=table, locator=locator, quote=quote,
                             extraction_method=method, verification_status=status)


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def _doc(root, mid, did, title, typ, url, fname, subdir, authority, version=None, status="ACQUIRED", pages=None, notes=None, licence=NOT_REDIST):
    p = root / subdir / "documents" / fname if fname else None
    return ManufacturerDocument(document_id=did, manufacturer_id=mid, title=title, document_type=typ, source_url=url, retrieval_date=RETRIEVED,
                                version_date=version, local_filename=fname if (p and p.exists()) else None, licence_status=licence,
                                licence_note="no redistribution licence stated; reference only, not committed", sha256=_sha(p) if p else None,
                                acquisition_status=status, notes=notes, source_authority=authority.value, relevant_pages=pages)


# ------------------------------------------------------------------------------------------------ manifests
def build_manifests(root: Path) -> dict[str, list[ManufacturerDocument]]:
    fd = "data/manufacturers/fischer"
    fisch = [
        _doc(root, FISCHER, "fischer-vku-channel-fus-2025", "fischer Channel FUS - catalogue pages (VKU_CHANNEL-FUS_EN)", "CATALOGUE",
             f"{FB}/Marketing%20Materials/Catalog%20pages/VKU_CHANNEL-FUS_EN.pdf", "VKU_CHANNEL-FUS_EN.pdf", fd, SourceAuthority.MANUFACTURER_PRODUCT_DATA,
             "PDF created 2025-08-06", pages="2-3 (data rows), 4-5 (load-case chart pages)"),
        _doc(root, FISCHER, "fischer-vku-fus-system-2025", "fischer Channel system FUS - sales material (VKU_FUS_EN)", "BROCHURE",
             f"{FB}/Marketing%20Materials/Sales%20Materials/VKU_FUS_EN.pdf", "VKU_FUS_EN.pdf", fd, SourceAuthority.MANUFACTURER_PRODUCT_DATA,
             "footer 10/2025; PDF created 2026-01-13", pages="6 (applications), 12-14 (accessories, connection loads)"),
        _doc(root, FISCHER, "fischer-eta-21-0140", "ETA-21/0140 European Technical Assessment, fischer channel FUS", "DATASHEET",
             f"{FB}/Certification%20Documents/ETA%20European%20Technical%20Assessment/fischer/ZD_ETAB_21-0140_EN_V1.pdf", "ZD_ETAB_21-0140_EN_V1.pdf", fd,
             SourceAuthority.MANUFACTURER_DOCUMENT, "issued 2022-09-05 (replaces 2021-03-17 version)", pages="10 (suspension with threaded rod)"),
        _doc(root, FISCHER, "fischer-eta-22-0095", "ETA-22/0095 European Technical Assessment, fischer G threaded rods", "DATASHEET",
             f"{FB}/Certification%20Documents/ETA%20European%20Technical%20Assessment/fischer/ZD_ETAB_22-0095_EN_V1.pdf", "ZD_ETAB_22-0095_EN_V1.pdf", fd,
             SourceAuthority.MANUFACTURER_DOCUMENT, "issued 2022-03-11", pages="3 (Table 1, material)"),
        _doc(root, FISCHER, "fischer-vku-threaded-rod-g", "fischer Threaded rod G - catalogue pages", "CATALOGUE",
             f"{FB}/Marketing%20Materials/Catalog%20pages/VKU_THREADED-ROD-G_EN.pdf", "VKU_THREADED-ROD-G_EN.pdf", fd, SourceAuthority.MANUFACTURER_PRODUCT_DATA, pages="1-2"),
        _doc(root, FISCHER, "fischer-product-page-77347", "fischer Channel FUS 41/2.5 - 3 m (art. 77347) product page snapshot", "WEB_PAGE",
             "https://www.fischer-international.com/en/products/installation-systems/channel-system/channel-system-universal-fus/channels/channel-fus/77347-fus-41-2-5-3-m",
             "fischer-product-page-77347.html", fd, SourceAuthority.MANUFACTURER_PRODUCT_DATA, "undated web page",
             notes="Its technical data (Iy 6.44, 2.17/0.78/0.32 kN) differs from the 2025 catalogue pages (6.00, 2.14/0.76/0.34 kN): edition conflict."),
        _doc(root, FISCHER, "fischer-cad-portal", "fischer CAD data portal (CADClick) for article 77347", "BIM_OBJECT", "https://cad.fischer.de/ccHandler.aspx", None, fd,
             SourceAuthority.MANUFACTURER_CAD, status="REACHABLE_INTERACTIVE_NOT_DOWNLOADED", licence=LicenceStatus.UNKNOWN,
             notes=("The product page links 'CAD Data' to a CADENAS CADClick portal. The portal answers HTTP 200 but delivers files only through its interactive web "
                    "client; no direct STEP/IFC URL exists. Not downloaded: automating that client was judged outside 'normal public download mechanisms'. "
                    "No manufacturer CAD file was obtained.")),
    ]
    for i in range(1, 7):
        name = f"LT_FUS_EN_T{i}.pdf"
        fisch.append(_doc(root, FISCHER, f"fischer-lt-fus-t{i}", f"fischer Load Table FUS (T{i}) - vector charts", "DATASHEET",
                          f"{FB}/Load%20Tables/Load%20Tables%20fischer/{name}", name, fd, SourceAuthority.MANUFACTURER_DOCUMENT, "PDF created 2021-12", pages="1"))
    ets = [
        _doc(root, ETS, "etsnord-nordduct-manual", "NORDduct pyöreiden ilmastointikanavien käyttö-, asennus- ja huolto-ohjeet", "BROCHURE",
             "http://www.etsnord.fi/wp-content/uploads/2020/12/NORDduct-kaytto-asennus-ja-huoltoohjeet.pdf", "NORDduct-kaytto-asennus-huolto-ohje.pdf",
             "data/manufacturers/etsnord", SourceAuthority.MANUFACTURER_DOCUMENT, "PDF created 2017-05-22", pages="2 (3. Ilmanvaihtokanavien tukeminen)"),
        _doc(root, ETS, "etsnord-rdm28-nordsmoke-rect-install", "NORDsmoke - Suorakaidesavunhallintajärjestelmä Asennusohje (RDM-028-0722)", "BROCHURE",
             "https://pim.etsnord.com/data/RDM-28_NORDsmoke_rect_asennus_fi.pdf", "RDM-28_NORDsmoke_rect_asennus_fi.pdf", "data/manufacturers/etsnord",
             SourceAuthority.MANUFACTURER_DOCUMENT, "RDM-028-0722 (July 2022)", pages="4-5 (Kanavan kannakointi)", notes="SMOKE-CONTROL ducts, not normal ventilation."),
        _doc(root, ETS, "etsnord-nordsmoke-rect-catalogue", "NORDsmoke Suorakaidesavunhallintajärjestelmä (catalogue)", "CATALOGUE",
             "http://www.etsnord.fi/wp-content/uploads/2020/12/NORDsmoke-Suorakaidesavunhallintajarjestelma.pdf", "NORDsmoke-Suorakaidesavunhallintajarjestelma.pdf",
             "data/manufacturers/etsnord", SourceAuthority.MANUFACTURER_DOCUMENT, "PDF created 2020-06-01", pages="30 (accessories list)"),
        _doc(root, ETS, "etsnord-nordrect-rdt002", "NORDrect Suorakaidekanavajärjestelmä (RDT-002)", "CATALOGUE", "https://pim.etsnord.com/data/RDT-002_NORDrect_fi.pdf",
             "RDT-002_NORDrect_fi.pdf", "data/manufacturers/etsnord", SourceAuthority.MANUFACTURER_DOCUMENT, "RDT-002-1026 (PDF created 2022-04-01 per metadata)", pages="4 (material thickness)",
             notes="Normal-ventilation rectangular duct catalogue. Contains NO support-spacing statement (full text searched)."),
        _doc(root, ETS, "etsnord-nordrect-2020", "NORDrect Suorakaidekanavajärjestelmä (2020 edition)", "CATALOGUE",
             "http://www.etsnord.fi/wp-content/uploads/2020/12/NORDrect-Suorakaidekanavajarjestelma.pdf", "NORDrect-Suorakaidekanavajarjestelma-2020.pdf",
             "data/manufacturers/etsnord", SourceAuthority.MANUFACTURER_DOCUMENT, "PDF created 2020-02-27", notes="Same finding: no support-spacing statement."),
        _doc(root, ETS, "etsnord-nordsmoke-round-rdt23", "NORDsmoke Pyöreä savunhallintajärjestelmä (RDT-23)", "CATALOGUE",
             "https://pim.etsnord.com/data/RDT-23_NORDsmoke_round_fi.pdf", "RDT-23_NORDsmoke_round_fi.pdf", "data/manufacturers/etsnord",
             SourceAuthority.MANUFACTURER_DOCUMENT, "RDT-08-0422", pages="52 (installation accessories: KOLI, U-rail)"),
        ManufacturerDocument(document_id="etsnord-product-group-pages", manufacturer_id=ETS, title="etsnord.com / etsnord.fi product-group pages", document_type="WEB_PAGE",
                             source_url="https://www.etsnord.com/productgroups/nordrect/", retrieval_date=RETRIEVED, acquisition_status="BLOCKED",
                             notes="HTTP 403 (bot protection); not circumvented. The PDFs under pim.etsnord.com / etsnord.fi/wp-content were used instead.",
                             source_authority=SourceAuthority.MANUFACTURER_DOCUMENT.value),
    ]
    dahl = [
        _doc(root, DAHL, "dahl-fi-product-3219073", "Dahl.fi product page: Asennuskisko Fischer FUS 41/2,5 mm 3 m (LVI 3219073)", "WEB_PAGE",
             "https://www.dahl.fi/tuote/asennuskisko-fischer-fus-4125-mm-3-m-3219073/", "dahl-fi-product-3219073.html", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG,
             "undated web page"),
        _doc(root, DAHL, "dahl-fi-product-3285162", "Dahl.fi product page: Liukumutteri Fischer FCN Clix M10 (LVI 3285162)", "WEB_PAGE",
             "https://www.dahl.fi/tuote/liukumutteri-fischer-fcn-clix-m10-3285162/", "dahl-fi-product-3285162.html", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG),
        _doc(root, DAHL, "dahl-kannakkeet-kiinnitystarvikkeet-2025", "Dahl kannakkeet ja kiinnitystarvikkeet 2025 (fischer taskuesite)", "BROCHURE",
             "user-supplied file fischer-taskuesite-2025-web.pdf (from Dahl's pages)", "fischer-taskuesite-2025-web.pdf", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG,
             "2025 (PDF created 2025-01-08)", status="USER_SUPPLIED", pages="26-27 (FUS, FCN)"),
        _doc(root, DAHL, "dahl-ilmanvaihto-katalogi-2022", "Dahl ilmanvaihtokatalogi 2022", "CATALOGUE", "user-supplied file Dahl-ilmanvaihto-katalogi-2022-web.pdf",
             "Dahl-ilmanvaihto-katalogi-2022-web.pdf", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG, "2022-07 (PDF created 2022-07-01)", status="USER_SUPPLIED", pages="25 (IV-kannakkeet)"),
        _doc(root, DAHL, "dahl-teollisuustuoteluettelo-2022-2023", "Dahl teollisuustuoteluettelo 2022-2023", "CATALOGUE", "user-supplied file Dahl_teollisuustuoteluettelo_2022-2023.pdf",
             "Dahl_teollisuustuoteluettelo_2022-2023.pdf", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG, "2022-2023", status="USER_SUPPLIED",
             notes="Searched for FUS / 3219073 / 77347: no relevant entry."),
        _doc(root, "ahlsell", "ahlsell-fi-product-3219073", "Ahlsell.fi product page: Asennuskisko FUS 41/25 3 m (3219073F)", "WEB_PAGE",
             "https://www.ahlsell.fi/products/kiinnitystarvikkeet-kannakointi-ja-asennustarvikkeet/kannakointi-ja-asennustarvikkeet-1/asennuskiskot-kierretangot-ja-tarvikkeet/asennuskiskot/3219073f---asennuskisko-fus-4125-3-m",
             "ahlsell-fi-product-3219073.html", "data/manufacturers/dahl", SourceAuthority.DISTRIBUTOR_CATALOG, notes="A second distributor; used only to corroborate identity."),
    ]
    fin = [
        _doc(root, FIN, "rakennustieto-rt-84-10818", "RT 84-10818 Putkistojen ja kanavien kannakointi (card page; content paywalled)", "WEB_PAGE",
             "https://kortistot.rakennustieto.fi/kortit/RT%2084-10818", "rakennustieto-RT-84-10818.html", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE, "published 2004-03-01; replaced 2022-02-24"),
        _doc(root, FIN, "rakennustieto-lvi-12-10370", "LVI 12-10370 Putkistojen ja kanavien kannakointi (card page)", "WEB_PAGE", "https://kortistot.rakennustieto.fi/kortit/LVI%2012-10370",
             "rakennustieto-LVI-12-10370.html", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE, "replaced 2022-02-24"),
        _doc(root, FIN, "rakennustieto-rt-103428", "RT 103428 Putkistojen ja kanavien kannatus (card page)", "WEB_PAGE", "https://kortistot.rakennustieto.fi/kortit/RT%20103428",
             "rakennustieto-RT-103428.html", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE, "published 2022-02-24; replaced 2022-03-31"),
        _doc(root, FIN, "rakennustieto-rt-103447", "RT 103447 Putkistojen ja kanavien kannatus (card page; content paywalled)", "WEB_PAGE", "https://kortistot.rakennustieto.fi/kortit/RT%20103447",
             "rakennustieto-RT-103447.html", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE, "published 2022-03-31 (current)", pages="table of contents: 8.1 Kannatusvälit (ilmanvaihtokanavat)"),
        _doc(root, FIN, "sfs-en-12236-2002", "SFS-EN 12236:2002 Ventilation for buildings. Ductwork hangers and supports. Requirements for strength (sales page)", "WEB_PAGE",
             "https://sales.sfs.fi/fi/index/tuotteet/SFS/CEN/ID2/1/239887.html.stx", "sfs-EN-12236-2002.html", "data/standards/finland", SourceAuthority.ENGINEERING_STANDARD, "2002",
             notes="Standard sold at 45 EUR; only the public sales-page metadata was read."),
        _doc(root, FIN, "thesis-ahonen-2021", "Ahonen P.: Teollisuuden LVI-putkistojen ja ilmanvaihtokanavien kannakointi (thesis, Theseus)", "BROCHURE",
             "https://www.theseus.fi/bitstream/handle/10024/493189/Ahonen_Peetu.pdf", "Ahonen_Peetu_2021_theseus.pdf", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE,
             "PDF created 2021-03-18", pages="14-15", notes="Secondary report of RT 84-10818 (2004)."),
        _doc(root, FIN, "thesis-turunen-2025", "Turunen A.: Kannakointi osana LVI-suunnittelua (thesis, Theseus)", "BROCHURE",
             "https://www.theseus.fi/bitstream/handle/10024/880852/Turunen_Aleksi.pdf", "Turunen_Aleksi_2025_theseus.pdf", "data/standards/finland", SourceAuthority.ENGINEERING_GUIDANCE,
             "PDF created 2025-03-20", pages="23", notes="Secondary report; cites the 2004 card page 17 for the value."),
        ManufacturerDocument(document_id="ym-ilmakanavat-ohje", manufacturer_id=FIN, title="Ympäristöministeriö: Ilmakanavat ja kanavanosat (THohje 2015)", document_type="WEB_PAGE",
                             source_url="https://ym.fi/documents/1410903/38439968/33886-THohje_151108_ilmakanavat_ja_kanavanosat.pdf", retrieval_date=RETRIEVED,
                             acquisition_status="BLOCKED", notes="HTTP 403 / challenge page; not circumvented. Content not seen.", source_authority=SourceAuthority.ENGINEERING_GUIDANCE.value),
    ]
    return {FISCHER: fisch, ETS: ets, DAHL: dahl, FIN: fin}


def write_manifests(root: Path) -> dict[str, list[ManufacturerDocument]]:
    ms = build_manifests(root)
    _dump(root / "data/manufacturers/fischer/manifest.json", [d.model_dump(mode="json") for d in ms[FISCHER]])
    _dump(root / "data/manufacturers/etsnord/manifest.json", [d.model_dump(mode="json") for d in ms[ETS]])
    _dump(root / "data/manufacturers/dahl/manifest.json", [d.model_dump(mode="json") for d in ms[DAHL]])
    _dump(root / "data/standards/finland/manifest.json", [d.model_dump(mode="json") for d in ms[FIN]])
    return ms


# ------------------------------------------------------------------------------------------------ Fischer
def _parse_frec_rows(text: str) -> dict[str, dict]:
    rows = {}
    for m in re.finditer(r"(FUS 41/2,5 - \d m) (\d{6}) \S+ ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ([\d.–-]+) 1", text):
        rows[m[2].lstrip("0")] = {"name": m[1], "article": m[2].lstrip("0"), "mass_kg_per_m": float(m[3]), "area_cm2": float(m[4]), "iy_cm4": float(m[5]), "iz_cm4": float(m[6]),
                                  "wy_cm3": float(m[7]), "wz_cm3": float(m[8]), "frec_1m_kn": float(m[9]), "frec_2m_kn": float(m[10]),
                                  "frec_3m_kn": None if m[11] in "–-" else float(m[11])}
    return rows


def _web_values(text: str) -> dict:
    g = lambda pat: float(re.search(pat, text).group(1).replace(",", "."))  # noqa: E731
    return {"mass_kg_per_m": g(r"Profile weight ([\d,]+) kg/m"), "area_cm2": g(r"Channel cross section ([\d,]+) cm²"), "iy_cm4": g(r"\( l y \) ([\d,]+) cm"),
            "iz_cm4": g(r"\( l z \) ([\d,]+) cm"), "wy_cm3": g(r"\( W y \) ([\d,]+) cm³"), "wz_cm3": g(r"\( W z \) ([\d,]+) cm³"),
            "frec_1m_kn": g(r"1m length \( F rec \) ([\d,]+) kN"), "frec_2m_kn": g(r"2m length \( F rec \) ([\d,]+) kN"), "frec_3m_kn": g(r"3m length \( F rec \) ([\d,]+) kN")}


def digitise_all(root: Path) -> dict:
    import pymupdf

    out = {"channels": {}, "notes": [
        "Digitised from the vector curves of the manufacturer's PDF charts (not published as numbers). Axis calibration from gridlines; label-position check < 9 pt.",
        "Values above the plotted maximum are 'off chart' (None); no extrapolation or interpolation by the manufacturer is implied."]}
    for i in range(1, 6):
        doc_id = f"fischer-lt-fus-t{i}"
        page = pymupdf.open(str(root / f"data/manufacturers/fischer/documents/LT_FUS_EN_T{i}.pdf"))[0]
        for ch in digitise_page(page):
            code = ch.title.strip()
            if code not in FUS_CHANNELS:
                raise ValueError(f"unexpected chart title {code!r}")
            cases = {}
            for lc, cv in sorted(ch.curves.items()):
                lmax = ch.x_axis.max_value
                grid = [int(x) for x in range(0, int(lmax) + 1, 100)]
                vals = {str(L): (None if (v := value_at(cv, L)) is None else round(v, 1)) for L in grid}
                cases[str(lc)] = {"sampled_every_100mm_N": vals, "n_dense_points": len(cv.points), "off_chart_above_from_mm": cv.off_chart_above_from_mm,
                                  "leader_assignment_distance_pt": round(cv.assignment_distance_pt, 2)}
            out["channels"][code] = {"document_id": doc_id, "page": 1, "x_max_mm": ch.x_axis.max_value, "y_max_n": ch.y_axis.max_value,
                                     "label_check_pt": [round(ch.x_axis.residual_pt, 1), round(ch.y_axis.residual_pt, 1)], "n_gridlines_xy": ch.n_gridlines,
                                     "warnings": ch.warnings, "load_cases": cases,
                                     "resolution_note": f"1 page point = {abs(1 / ch.x_axis.b):.1f} mm in L and {abs(1 / ch.y_axis.b):.1f} N in F"}
    return out


def load_case_definitions(root: Path, tables: dict) -> list[LoadCaseDefinition]:
    p = root / "data/manufacturers/fischer/documents/LT_FUS_EN_T6.pdf"
    txt = _norm(_pdf_pages(p)[0])
    for q in ("Load case 1 Load case 2 Load case 3", "L / 2", "L / 3 L / 3", "F = q x L"):
        if q not in txt:
            raise ValueError(f"load-case figure text missing: {q}")
    ch = tables["channels"]["FUS 41/2,5"]["load_cases"]
    v = lambda lc, L: ch[lc]["sampled_every_100mm_N"][str(L)]  # noqa: E731
    ratios = {}
    for L in (1000, 1500, 2000):
        f1, f2, f3 = v("1", L), v("2", L), v("3", L)
        if None not in (f1, f2, f3):
            ratios[str(L)] = {"F2_over_F1": round(f2 / f1, 4), "F3_over_F1": round(f3 / f1, 4)}
    chk = {"method": ("simply supported channel of span L. Strength-governed (short spans): the moment capacity M is the same for all cases. LC1 central load: M = F L/4; "
                      "LC2 two loads F at L/3 and 2L/3: M = F L/3; LC3 uniform, total F: M = F L/8, so F2/F1 = 3/4 and F3/F1 = 2 if F is PER load in LC2 and TOTAL in LC3. "
                      "Deflection-governed (long spans, the tables use L/200): d1 = F1 L^3/(48 EI), d2 = 23 F2 L^3/(648 EI), d3 = 5 F3 L^3/(384 EI), so F2/F1 = 648/(23*48) = 0.587 and F3/F1 = 384/(5*48) = 1.6."),
           "expected": {"strength_governed": {"F2_over_F1": 0.75, "F3_over_F1": 2.0}, "deflection_governed": {"F2_over_F1": round(648 / (23 * 48), 4), "F3_over_F1": 1.6}},
           "digitised": ratios,
           "reading": "FUS 41/2,5 at L=1000 mm matches the strength-governed ratios and at L>=1500 mm the deflection-governed ratios, which supports 'F per point load' for LC2 and 'F total' for LC3",
           "caveat": "a derived consistency check on digitised curves, not a manufacturer statement; perforation and notch effects are not modelled"}
    s = lambda q: _src(FISCHER, "fischer-lt-fus-t6", 1, "load-case figure", quote=q)  # noqa: E731
    return [
        LoadCaseDefinition(load_case=LoadCaseId.LC1_CENTRAL_POINT, manufacturer_label="Load case 1", description="single force F at mid-span of the channel (span L)",
                           load_positions_fraction_of_span=[0.5], load_meaning=LoadMeaning.TOTAL_LOAD, meaning_basis="figure: one arrow F at L/2", source=s("L / 2 F"),
                           consistency_check=chk),
        LoadCaseDefinition(load_case=LoadCaseId.LC2_TWO_POINT_LOADS, manufacturer_label="Load case 2", description="two equal forces F, at L/3 and 2L/3",
                           load_positions_fraction_of_span=[1 / 3, 2 / 3], load_meaning=LoadMeaning.PER_POINT_LOAD,
                           meaning_basis="figure: two arrows each labelled F with L/3 spacing; per-load reading is supported by the moment-ratio check (F2/F1 ~ 0.75), not stated in text", source=s("L / 3 L / 3 F F"),
                           consistency_check=chk),
        LoadCaseDefinition(load_case=LoadCaseId.LC3_UNIFORM, manufacturer_label="Load case 3", description="uniformly distributed load q over the whole span, F = q x L",
                           load_positions_fraction_of_span=None, load_meaning=LoadMeaning.TOTAL_LOAD, meaning_basis="figure text 'F = q x L' (F is the total load)",
                           source=s("F = q x L"), consistency_check=chk),
    ]


def build_fischer(root: Path) -> dict:
    d = root / "data/manufacturers/fischer"
    docs = d / "documents"
    vku = _pdf_pages(docs / "VKU_CHANNEL-FUS_EN.pdf")
    fus = _pdf_pages(docs / "VKU_FUS_EN.pdf")
    rows, page_rows = {}, None
    for i, t in enumerate(vku, 1):
        r = _parse_frec_rows(_norm(t))
        if r:
            rows, page_rows = r, i
            break
    if "77347" not in rows:
        raise ValueError("FUS 41/2,5 rows not found in the catalogue pages")
    web = _web_values(_html_text(docs / "fischer-product-page-77347.html"))
    tables = digitise_all(root)
    _dump(d / "extracted/load_tables.json", tables)
    lcs = load_case_definitions(root, tables)
    _dump(d / "normalized/load_cases.json", [x.model_dump(mode="json") for x in lcs])
    _dump(d / "extracted/catalogue_rows.json", {"catalogue_2025": rows, "web_page_77347": web, "catalogue_page": page_rows})

    # connection loads (VKU_FUS p.14) and article rows (p.12-13)
    def page_of(rx):
        for i, t in enumerate(fus, 1):
            if re.search(rx, _norm(t)):
                return i
        raise ValueError(rx)

    p_conn = page_of(r"FCN 10 4,0 5,0 8,0 2,0 2,5 2,5 40")
    p_arts = page_of(r"FAW M10 576593")
    p_clix = page_of(r"FCN CLIX M 10 - Connector 559763")
    p_app = page_of(r"Ventilation duct on suspended")
    ct = _norm(fus[p_conn - 1])
    fcn10 = re.search(r"FCN 10 ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+) (\d+)", ct)
    clixm10 = re.search(r"FCN Clix M10 ([\d,]+) ([\d,]+) ([\d,]+) (\d+)", ct)
    if not (fcn10 and clixm10):
        raise ValueError("connection-load rows not found")
    kn = lambda s: float(s.replace(",", ".")) * 1000  # noqa: E731
    eta_pages = _pdf_pages(docs / "ZD_ETAB_21-0140_EN_V1.pdf")
    _expect(eta_pages, 10, "fischer saddle nuts FCN-Clix M10 or FCN-Clix M12 is possible")
    rod_eta = _pdf_pages(docs / "ZD_ETAB_22-0095_EN_V1.pdf")
    rt = _norm(rod_eta[2])
    m10 = re.search(r"M10 ([\d,]+) ([\d,]+) ([\d,]+)", rt)
    fub, fyb = re.search(r"fub = (\d+) N/mm", rt), re.search(r"fyb = (\d+) N/mm", rt)
    if not (m10 and fub and fyb):
        raise ValueError("rod ETA table not parsed")
    As = float(m10[1].replace(",", "."))
    ds = float(m10[2].replace(",", "."))

    def S(doc, page, table, loc=None, q=None, m=None, v=VerificationStatus.MACHINE_EXTRACTED, method=None):
        return _src(FISCHER, doc, page, table, loc, q, method or m or ExtractionMethod.PDF_TEXT_PARSE, v)

    app_stmt = Cited(value="Ventilation duct on suspended channel: FAW", source=S("fischer-vku-fus-system-2025", p_app, "Channel system FUS - application overview",
                                                                                 "caption of an application picture", "Ventilation duct on suspended channel: FAW"))
    applic = ProductApplicability(documented_statements=[app_stmt])

    def channel(art, name, length_mm):
        r = rows.get(art)
        src = lambda col: S("fischer-vku-channel-fus-2025", page_rows, "Technical data (FUS channels)", f"row {name}, column {col}")  # noqa: E731
        props = {"mass_per_length": Cited(value=r["mass_kg_per_m"], unit="kg/m", source=src("Profile weight")),
                 "cross_section_area": Cited(value=r["area_cm2"], unit="cm2", source=src("Channel cross section")),
                 "moment_of_inertia_iy": Cited(value=r["iy_cm4"], unit="cm4", source=src("Iy")), "moment_of_inertia_iz": Cited(value=r["iz_cm4"], unit="cm4", source=src("Iz")),
                 "section_modulus_wy": Cited(value=r["wy_cm3"], unit="cm3", source=src("Wy")), "section_modulus_wz": Cited(value=r["wz_cm3"], unit="cm3", source=src("Wz")),
                 "frec_1m_catalogue": Cited(value=r["frec_1m_kn"] * 1000, unit="N", source=src("Max. recommended static load for 1m length")),
                 "frec_2m_catalogue": Cited(value=r["frec_2m_kn"] * 1000, unit="N", source=src("Max. recommended static load for 2m length")),
                 "load_table_code": Cited(value="FUS 41/2,5", source=S("fischer-lt-fus-t3", 1, "chart title", method=ExtractionMethod.DESIGNATION))}
        if r["frec_3m_kn"] is not None:
            props["frec_3m_catalogue"] = Cited(value=r["frec_3m_kn"] * 1000, unit="N", source=src("Max. recommended static load for 3m length"))
        dsrc = S("fischer-vku-channel-fus-2025", page_rows, "article designation 'FUS 41/2,5'", f"{name}", method=ExtractionMethod.DESIGNATION)
        return ProductComponent(
            component_id=art, manufacturer_id=FISCHER, product_family="fischer Channel FUS", name=f"fischer Channel {name}", kind="RAIL", properties=props,
            geometry_dimensions={"section_width": GeometryParameter(name="section_width", value=41.0, unit="mm", source=dsrc),
                                 "section_height": GeometryParameter(name="section_height", value=41.0, unit="mm", source=dsrc),
                                 "wall_thickness": GeometryParameter(name="wall_thickness", value=2.5, unit="mm", source=dsrc),
                                 "length": GeometryParameter(name="length", value=float(length_mm), unit="mm", source=dsrc)})

    products = []
    for art, nm, L in (("77347", "FUS 41/2,5 - 3 m", 3000), ("92295", "FUS 41/2,5 - 2 m", 2000), ("77537", "FUS 41/2,5 - 6 m", 6000)):
        if art in rows:
            c = channel(art, nm, L)
            products.append(ManufacturerProduct(product_id=art, manufacturer_id=FISCHER, product_family="fischer Channel FUS", name=c.name, component=c, applicability=applic))

    def art_src(txt_row, page, table):
        return S("fischer-vku-fus-system-2025", page, table, f"row {txt_row}")

    hardware: list[ProductComponent] = []
    ap = _norm(fus[p_arts - 1])
    for art, code, nm, kind in (("576593", "FAW M10 576593", "fischer Adjustment wheel FAW M10", "SUSPENSION_ELEMENT"), ("547492", "HK 41/10,5 - Channel washer 547492", "fischer Channel washer HK 41/10,5", "WASHER")):
        if code.split(" - ")[0] not in ap and code not in ap:
            raise ValueError(f"article row {code} not found")
        hardware.append(ProductComponent(component_id=art, manufacturer_id=FISCHER, product_family="fischer FUS construction elements", name=nm, kind=kind,
                                         properties={"article_row": Cited(value=code, source=art_src(code, p_arts, "Elements for suspension and fixing"))}))
    cl = _norm(fus[p_clix - 1])
    if "FCN CLIX M 10 - Connector 559763" not in cl or "FCN 10 - Channel nut 77409" not in _norm(fus[p_arts - 1]) + cl:
        raise ValueError("FCN rows missing")
    n_src = S("fischer-vku-fus-system-2025", p_conn, "Connection channel to mounting channel / pipe clamp to mounting channel")
    clix = ProductComponent(
        component_id="559763", manufacturer_id=FISCHER, product_family="fischer FCN Clix", name="fischer FCN Clix M10 (saddle nut, gvz)", kind="SLIDE_NUT",
        properties={"thread": Cited(value="M10", source=art_src("FCN CLIX M 10 - Connector 559763", p_clix, "Connectors for universal use")),
                    "n_rec_fus_2_5": Cited(value=kn(clixm10[3]), unit="N", source=_src(FISCHER, "fischer-vku-fus-system-2025", p_conn, "Connection pipe clamp to mounting channel",
                                                                                      "row FCN Clix M10, column FUS 2,5mm Nrec (screw quality >= 4.6)")),
                    "t_inst": Cited(value=float(clixm10[4]), unit="Nm", source=n_src.model_copy(update={"locator": "row FCN Clix M10, Tinst"})),
                    "documented_use_in_eta": Cited(value="suspended systems: joint between channel and threaded rod with HK 41 washers/nuts or fischer saddle nuts FCN-Clix M10/M12",
                                                   source=S("fischer-eta-21-0140", 10, "Annex / conditions of use", q="fischer saddle nuts FCN-Clix M10 or FCN-Clix M12 is possible"))})
    fcn = ProductComponent(
        component_id="77409", manufacturer_id=FISCHER, product_family="fischer FCN", name="fischer FCN 10 channel nut", kind="SLIDE_NUT",
        properties={"thread": Cited(value="M10", source=art_src("FCN 10 - Channel nut 77409", p_arts, "Screw system with channel nut")),
                    "n_rec_fus_2_5": Cited(value=kn(fcn10[3]), unit="N", source=_src(FISCHER, "fischer-vku-fus-system-2025", p_conn, "Connection channel to mounting channel",
                                                                                    "row FCN 10, column FUS 2,5mm Nrec (screw quality >= 8.8)")),
                    "v_rec_fus_2_5": Cited(value=kn(fcn10[6]), unit="N", source=_src(FISCHER, "fischer-vku-fus-system-2025", p_conn, "Connection channel to mounting channel",
                                                                                    "row FCN 10, column FUS 2,5mm Vrec (screw quality >= 8.8)")),
                    "t_inst": Cited(value=float(fcn10[7]), unit="Nm", source=n_src.model_copy(update={"locator": "row FCN 10, Tinst"}))})
    rods = []
    for art, nm, L in (("79744", "G M10 x 1000", 1000), ("79745", "G M10 x 2000", 2000), ("557092", "G M10 x 3000", 3000)):
        rs = lambda tbl, loc=None, m=ExtractionMethod.PDF_TEXT_PARSE: S("fischer-vku-threaded-rod-g", 1, tbl, loc or f"row {nm}", m=m)  # noqa: E731
        es = lambda tbl: S("fischer-eta-22-0095", 3, tbl)  # noqa: E731
        rods.append(ProductComponent(
            component_id=art, manufacturer_id=FISCHER, product_family="fischer Threaded rod G", name=f"fischer threaded rod {nm}", kind="THREADED_ROD",
            properties={"thread": Cited(value="M10", source=rs("Technical data")), "steel_class": Cited(value="DIN 976 steel 4.8", source=rs("Properties", "Properties")),
                        "stress_area": Cited(value=As, unit="mm2", source=es("Table 1: Dimensions of fischer G threaded rods")),
                        "ultimate_tensile_strength_fub": Cited(value=float(fub[1]), unit="N/mm2", source=es("Information about the material")),
                        "yield_strength_fyb": Cited(value=float(fyb[1]), unit="N/mm2", source=es("Information about the material")),
                        "application": Cited(value="threaded rod G is for use in dry interior areas", source=rs("Properties", "Applications"))},
            geometry_dimensions={"rod_diameter": GeometryParameter(name="rod_diameter", value=10.0, unit="mm", source=rs("Technical data", "designation M10", ExtractionMethod.DESIGNATION)),
                                 "stock_length": GeometryParameter(name="stock_length", value=float(L), unit="mm", source=rs("Technical data"))}))

    # ---- rules -----------------------------------------------------------------------------------------------
    rules: list[ManufacturerRule] = []
    basis = {"permissible_steel_strain_n_mm2": 188, "deflection_limit": "L/200", "note": "fixings and screw fastenings must be calculated accordingly",
             "yield_basis": "increased yield strength per DIN EN 1993-1-3:2010-12 sec. 3.2.2"}
    for code, ch in tables["channels"].items():
        for lc, cdata in sorted(ch["load_cases"].items()):
            cells = [{"profile": code, "span_mm": int(L), "allowed_load_n": v} for L, v in cdata["sampled_every_100mm_N"].items()]
            slug = code.lower().replace(" ", "_").replace("/", "_").replace(",", "_")
            rules.append(ManufacturerRule(
                rule_id=f"fischer.support_member_capacity.{slug}.lc{lc}", manufacturer_id=FISCHER, rule_type=RuleType.SUPPORT_MEMBER_CAPACITY, quantity=QuantityKind.SUPPORT_MEMBER_SPAN,
                status=RuleStatus.DOCUMENTED, unit="N", product_ids=[p.product_id for p in products] if code == "FUS 41/2,5" else [],
                table={"load_case": f"LC{lc}", "profile": code, "span_unit": "mm", "load_unit": "N", "cells": cells, "calculation_basis": basis, "edition": "LT_FUS_EN charts, PDF created 2021-12",
                       "digitisation": {"method": "vector-path extraction, gridline calibration", "label_check_pt": ch["label_check_pt"], "resolution_note": ch["resolution_note"],
                                        "off_chart_above_from_mm": cdata["off_chart_above_from_mm"], "warnings": ch["warnings"]},
                       "meaning": "Maximum allowed load on the CHANNEL as a function of the channel's own span (SUPPORT_MEMBER_SPAN). Not duct support spacing. "
                                  "Values are digitised from a chart (not manufacturer-published numbers); no interpolation is implied."},
                engineering_source=_src(FISCHER, ch["document_id"], 1, f"chart {code}, load case {lc}", method=ExtractionMethod.PDF_TEXT_PARSE),
                description=f"Digitised allowed load vs span for {code}, load case {lc} (see load_cases.json for its geometry)."))
    f_cat = {"load_case": "UNSPECIFIED_IN_SOURCE", "profile": "FUS 41/2,5", "span_unit": "mm", "load_unit": "N", "kind": "catalogue_frec",
             "cells": [{"profile": "FUS 41/2,5", "span_mm": 1000, "allowed_load_n": rows["77347"]["frec_1m_kn"] * 1000},
                       {"profile": "FUS 41/2,5", "span_mm": 2000, "allowed_load_n": rows["77347"]["frec_2m_kn"] * 1000},
                       {"profile": "FUS 41/2,5", "span_mm": 3000, "allowed_load_n": rows["77347"]["frec_3m_kn"] * 1000}],
             "meaning": "'Max. recommended static load for 1/2/3 m length' - the catalogue does not say which load case; they equal the digitised load case 1 curve (see consistency)."}
    cons = {}
    lc1 = tables["channels"]["FUS 41/2,5"]["load_cases"]["1"]["sampled_every_100mm_N"]
    for c in f_cat["cells"]:
        dg = lc1.get(str(c["span_mm"]))
        cons[str(c["span_mm"])] = {"catalogue_n": c["allowed_load_n"], "digitised_lc1_n": dg, "difference_pct": None if dg is None else round(100 * (dg - c["allowed_load_n"]) / c["allowed_load_n"], 1)}
    f_cat["consistency_with_digitised_lc1"] = cons
    rules.append(ManufacturerRule(rule_id="fischer.support_member_capacity.fus_41_2_5.catalogue_frec_2025", manufacturer_id=FISCHER, rule_type=RuleType.SUPPORT_MEMBER_CAPACITY,
                                  quantity=QuantityKind.SUPPORT_MEMBER_SPAN, status=RuleStatus.DOCUMENTED, unit="N", product_ids=["77347"], table=f_cat,
                                  engineering_source=_src(FISCHER, "fischer-vku-channel-fus-2025", page_rows, "Technical data (FUS channels)", "row FUS 41/2,5 - 3 m, columns Frec"),
                                  description="Catalogue 2025 recommended static loads for 1, 2, 3 m."))
    conflict = {"kind": "edition_comparison", "compared": ["fischer-vku-channel-fus-2025 (PDF 2025-08-06)", "fischer-product-page-77347 (undated web page)"],
                "values": {k: {"catalogue_2025": rows["77347"][k], "web_page": web[k]} for k in web if k in rows["77347"]},
                "note": "The two sources disagree for the same article. The digitised load-table charts (2021-12) agree with the 2025 catalogue. Nothing establishes that either source "
                        "supersedes the other (the web page is undated), so no source is declared current; calculations use the load-table curves, not the web values."}
    rules.append(ManufacturerRule(rule_id="fischer.support_member_capacity.fus_41_2_5.edition_conflict", manufacturer_id=FISCHER, rule_type=RuleType.SUPPORT_MEMBER_CAPACITY,
                                  quantity=QuantityKind.SUPPORT_MEMBER_SPAN, status=RuleStatus.DOCUMENTED, unit="N", product_ids=["77347"], table=conflict,
                                  engineering_source=_src(FISCHER, "fischer-product-page-77347", None, "Technical Data", "web page vs catalogue", ExtractionMethod.PDF_TEXT_PARSE),
                                  description="Conflicting recommended loads/section properties between catalogue and web page."))
    for pid, comp in (("77409", fcn), ("559763", clix)):
        key = "n_rec_fus_2_5"
        rules.append(ManufacturerRule(
            rule_id=f"fischer.connection_capacity.{pid}", manufacturer_id=FISCHER, rule_type=RuleType.MAX_ALLOWED_LOAD, status=RuleStatus.DOCUMENTED, product_ids=[pid],
            value=comp.properties[key].value, unit="N", engineering_source=comp.properties[key].source,
            description=("Recommended static tension load of the channel nut in a 2.5 mm FUS channel. Conditions: " +
                         ("screw quality >= 8.8 (channel-to-channel table)" if pid == "77409" else "screw quality >= 4.6 (pipe-clamp table)") +
                         ". A G threaded rod is class 4.8; the documents do not state which table governs a rod suspension, so applicability to the rod-channel joint is NOT established.")))
    srch = ", ".join(d for d in ["fischer-vku-channel-fus-2025", "fischer-vku-fus-system-2025", "fischer-eta-21-0140", "fischer-eta-22-0095", "fischer-vku-threaded-rod-g", "fischer-lt-fus-t1..t6"])
    gap = lambda rid, rt, qk, desc, pids=(): ManufacturerRule(rule_id=rid, manufacturer_id=FISCHER, rule_type=rt, quantity=qk, status=RuleStatus.NOT_DOCUMENTED, product_ids=list(pids),  # noqa: E731
                                                             engineering_source=_src(FISCHER, "fischer-vku-fus-system-2025", method=ExtractionMethod.NOT_DOCUMENTED, locator=f"searched: {srch}",
                                                                                     status=VerificationStatus.UNKNOWN), description=desc)
    rules += [
        gap("fischer.mep_support_spacing.rectangular_duct", RuleType.MEP_SUPPORT_SPACING, QuantityKind.MEP_SUPPORT_SPACING,
            "No Fischer document states a distance between consecutive supports of a ventilation duct.", ["77347"]),
        gap("fischer.rod_tension_capacity.g_m10", RuleType.MAX_ALLOWED_LOAD, None,
            "No recommended/allowed tension load for the G M10 rod is printed (ETA-22/0095 gives only strengths: As, fub, fyb). The rod load chart LT_G-GS is a free-length compression chart.",
            ["79744", "79745", "557092"]),
        gap("fischer.load_case_mapping.duct_on_suspended_channel", RuleType.COMPATIBILITY, None,
            "Fischer does not state which load case (1, 2 or 3) corresponds to a rectangular duct resting on a suspended FUS channel.", ["77347"]),
        gap("fischer.rods_per_support.duct_on_suspended_channel", RuleType.FIXING_REQUIREMENT, None,
            "Number of rods per suspended channel, and the duct-to-channel attachment, are not documented (only the picture caption 'Ventilation duct on suspended channel: FAW').", ["77347"]),
    ]
    channel_pid = "77347"
    rel_src = S("fischer-vku-fus-system-2025", p_app, "Channel system FUS - application overview", "caption 'Ventilation duct on suspended channel: FAW'")
    asm = ProductAssembly(
        assembly_id="fischer.ventilation_duct_on_suspended_fus_channel", manufacturer_id=FISCHER, product_family="fischer Channel FUS",
        description=("Fischer's documented application 'Ventilation duct on suspended channel: FAW': a FUS channel hung on threaded rods with the FAW adjustment element. "
                     "The documents give only the caption; components are identified from the same brochure (FAW M10, G M10 rods, FCN Clix M10 / HK 41 as documented rod-to-channel joints in ETA-21/0140)."),
        components=[*(p.component for p in products), *hardware, clix, fcn, *rods],
        relations=[AssemblyRelation(parent_id=channel_pid, child_id="576593", quantity=None, role="suspension adjustment element (FAW) for the suspended channel", relation_source=rel_src),
                   *[AssemblyRelation(parent_id="576593", child_id=r.component_id, quantity=None, role="M10 threaded rod", relation_source=S("fischer-eta-21-0140", 10, "suspended systems",
                                                                                                                          "threaded rods ... for suspending the system")) for r in rods]],
        undocumented=["number of rods per suspended channel", "how the duct is attached to / rests on the channel", "which load case represents a duct on the channel",
                      "rod tension capacity", "safe load of the FAW element", "maximum distance between supports along the duct", "structural fixing / anchor (out of scope)"])
    mf = Manufacturer(manufacturer_id=FISCHER, name="fischerwerke GmbH & Co. KG (fischer)", website="https://www.fischer-international.com")
    n = d / "normalized"
    _dump(n / "manufacturer.json", mf.model_dump(mode="json"))
    _dump(n / "products.json", [p.model_dump(mode="json") for p in products])
    _dump(n / "components.json", [c.model_dump(mode="json") for c in [*hardware, clix, fcn, *rods]])
    _dump(n / "rules.json", [r.model_dump(mode="json") for r in rules])
    _dump(n / "assemblies.json", [asm.model_dump(mode="json")])
    return {"channels": len(tables["channels"]), "rules": len(rules), "products": [p.product_id for p in products]}


# ------------------------------------------------------------------------------------------------ ETS NORD statements
def build_ets(root: Path) -> list[InstallationStatement]:
    e = root / "data/manufacturers/etsnord/documents"
    nd = _pdf_pages(e / "NORDduct-kaytto-asennus-huolto-ohje.pdf")
    rd = _pdf_pages(e / "RDM-28_NORDsmoke_rect_asennus_fi.pdf")
    rect = _pdf_pages(e / "RDT-002_NORDrect_fi.pdf")
    # NORDduct table 3 rows (diameter, L [m], opening)
    tab = re.findall(r"^(\d{2,4}) (\d) (\d{3,4})$", nd[1], re.M)
    if len(tab) != 14 or {int(x[1]) for x in tab} != {3}:
        raise ValueError(f"NORDduct table 3 not parsed as expected: {tab}")
    S = lambda doc, page, table, q=None, loc=None, v=VerificationStatus.MACHINE_EXTRACTED: _src(ETS, doc, page, table, loc, q, ExtractionMethod.PDF_TEXT_PARSE, v)  # noqa: E731
    out: list[InstallationStatement] = []

    def add(**kw):
        out.append(InstallationStatement(**kw))

    q1 = "Ripustimet asennetaan mahdollisimman lähelle liitospaikkaa – kuitenkin enintään metrin päähän liitoskohdasta."
    _expect(nd, 2, "Ripustimet asennetaan mahdollisimman lähelle liitospaikkaa")
    add(statement_id="ets.nordduct.table3.max_support_distance", applicable_system=DuctSystem.NORDDUCT_ROUND, kind=StatementKind.MAX_SUPPORT_SPACING,
        text_original="Taulukko 3. Kanavan halkaisija 80...1600 mm: Max. Tukien välinen etäisyys L = 3 m (kaikilla halkaisijoilla); katso RT 84-10818-et 03.2004",
        value=3.0, original_unit="m", normalized_value=3000.0, normalized_unit="mm",
        interpretation_note="ROUND type-approved spiral ducts only. The table cites RT 84-10818 (2004), which was replaced in 2022; the value is a manufacturer's restatement of the superseded card.",
        source=S("etsnord-nordduct-manual", 2, "Taulukko 3", "Max. Tukien välinen etäisyys L m", "14 rows, diameter 80-1600 mm, L = 3 m"))
    add(statement_id="ets.nordduct.hanger_distance_from_joint", applicable_system=DuctSystem.NORDDUCT_ROUND, kind=StatementKind.HANGER_DISTANCE_FROM_JOINT, text_original=q1, value=1.0,
        original_unit="m", normalized_value=1000.0, normalized_unit="mm", interpretation_note="round ducts", source=S("etsnord-nordduct-manual", 2, "3. Ilmanvaihtokanavien tukeminen", q1[:60]))
    _expect(nd, 2, "vähintään 1,5-kertaisella varmuustekijällä (EVS-EN 12236:2002)")
    add(statement_id="ets.nordduct.support_safety_factor", applicable_system=DuctSystem.NORDDUCT_ROUND, kind=StatementKind.SUPPORT_SAFETY_FACTOR,
        text_original="Tuet on hyvä valita vähintään 1,5-kertaisella varmuustekijällä (EVS-EN 12236:2002).", value=1.5, original_unit="1", normalized_value=1.5, normalized_unit="1",
        interpretation_note="a recommendation ('on hyvä valita'), round ducts; points to EN 12236 for the strength requirement",
        source=S("etsnord-nordduct-manual", 2, "3. Ilmanvaihtokanavien tukeminen", "vähintään 1,5-kertaisella varmuustekijällä"))
    _expect(rd, 4, "Kahden kannakointipisteen välissä saa olla ainoastaan yksi liitoskohta")
    add(statement_id="ets.nordsmoke_rect.one_joint_between_supports", applicable_system=DuctSystem.NORDSMOKE_RECTANGULAR, kind=StatementKind.JOINTS_BETWEEN_SUPPORTS,
        text_original="Asenna kannakepisteet niin lähelle kanavan liitoksia kuin mahdollista. Kahden kannakointipisteen välissä saa olla ainoastaan yksi liitoskohta.", value=1.0,
        original_unit="joints", normalized_value=1.0, normalized_unit="joints", interpretation_note="SMOKE-CONTROL rectangular duct only; not a distance",
        source=S("etsnord-rdm28-nordsmoke-rect-install", 4, "3. Kanavan kannakointi ja lämpölaajenemisen kompensointi", "ainoastaan yksi liitoskohta"))
    _expect(rd, 4, "kierretankoa M8 , U-kiskoa 30x30x2")
    add(statement_id="ets.nordsmoke_rect.horizontal_support_hardware", applicable_system=DuctSystem.NORDSMOKE_RECTANGULAR, kind=StatementKind.SUPPORT_HARDWARE,
        text_original="Vaakakanavan kannakointiin ja kiinnitykseen käytetään teräskannakkeita, kierretankoa M8, U-kiskoa 30x30x2 tai L-profiili asennuskiskoa, kuusiomuttereita ja aluslevyjä.",
        interpretation_note="SMOKE-CONTROL duct hardware (M8 rod, 30x30x2 U-rail); says nothing about normal ventilation ducts or Fischer FUS",
        source=S("etsnord-rdm28-nordsmoke-rect-install", 4, "3. Kanavan kannakointi", "kierretankoa M8 , U-kiskoa 30x30x2"))
    add(statement_id="ets.nordsmoke_rect.compensator_rule", applicable_system=DuctSystem.NORDSMOKE_RECTANGULAR, kind=StatementKind.COMPENSATOR_RULE,
        text_original="Kompensaattoria on käytettävä kun kanavaosuus on yli 5 m pitkä. Kahden kompensaattorin välinen etäisyys max 10 m.", value=10.0, original_unit="m", normalized_value=10000.0,
        normalized_unit="mm", interpretation_note="thermal expansion of smoke ducts; not a support spacing", source=S("etsnord-rdm28-nordsmoke-rect-install", 4, "3. ...lämpölaajenemisen kompensointi", "Kahden kompensaattorin välinen etäisyys max 10 m"))
    for page, val in ((4, 2000.0), (5, 1500.0)):
        add(statement_id=f"ets.nordsmoke_rect.figure_label_{int(val)}_p{page}", applicable_system=DuctSystem.NORDSMOKE_RECTANGULAR, kind=StatementKind.FIGURE_LABEL,
            text_original=f"{'max ' if val == 2000 else ''}{int(val)} (dimension printed in an installation drawing)", value=val, original_unit="mm", normalized_value=val, normalized_unit="mm",
            usable_as_rule=False,
            interpretation_note=("The number is a drawing label near a compensator; the text does not define what distance it limits (support to compensator? support to support?). "
                                 "It must NOT be read as a support spacing without human interpretation of the figure."),
            source=S("etsnord-rdm28-nordsmoke-rect-install", page, "installation figure", f"label {int(val)}", "drawing text (extracted)"))
    # normal rectangular: thickness and the negative finding
    rt = _norm(rect[3] if len(rect) > 3 else "")
    p4 = next((i for i, t in enumerate(rect, 1) if "4.1 Materiaalien ainevahvuudet" in _norm(t)), None)
    if p4 is None:
        raise ValueError("thickness section not found")
    _expect(rect, p4, "800 < a, b ≤ 1400 0,9 mm")
    add(statement_id="ets.nordrect.material_thickness", applicable_system=DuctSystem.NORDRECT_RECTANGULAR, kind=StatementKind.MATERIAL_THICKNESS,
        text_original="Pidemmän sivun pituus a,b ≤ 800: 0,7 mm; 800 < a,b ≤ 1400: 0,9 mm; a,b > 1400: 1,0 mm (kuumasinkitty teräslevy)", value=0.9, original_unit="mm", normalized_value=0.9,
        normalized_unit="mm", interpretation_note="sheet thickness by longer side for hot-dip galvanised steel; for a 500 x 400 duct 0.7 mm. Not a mass (no flanges/profiles).",
        source=S("etsnord-nordrect-rdt002", p4, "4.1 Materiaalien ainevahvuudet", "800 < a, b <= 1400 0,9 mm"))
    scan = {}
    for did, f in (("etsnord-nordrect-rdt002", "RDT-002_NORDrect_fi.pdf"), ("etsnord-nordrect-2020", "NORDrect-Suorakaidekanavajarjestelma-2020.pdf")):
        pages = _pdf_pages(e / f)
        scan[did] = sum(len(re.findall(r"(?i)kannak|kannat|ripust|tukiväl|tukien väli", t)) for t in pages)
    add(statement_id="ets.nordrect.no_spacing_statement", applicable_system=DuctSystem.NORDRECT_RECTANGULAR, kind=StatementKind.NO_SPACING_STATEMENT,
        text_original="(negative finding) the NORDrect catalogues contain no statement on duct support spacing", usable_as_rule=False,
        interpretation_note=f"full-text search hits for kannak*/kannat*/ripust*/tukien väli in the NORDrect documents: {scan}. The normal-ventilation rectangular system documents no spacing; "
                            "the NORDsmoke-rect installation manual covers smoke ducts only.",
        source=_src(ETS, "etsnord-nordrect-rdt002", method=ExtractionMethod.NOT_DOCUMENTED, locator="full text of RDT-002 and the 2020 edition", status=VerificationStatus.UNKNOWN))
    return out


# ------------------------------------------------------------------------------------------------ Finnish spacing sources
def _card_meta(path: Path) -> dict:
    t = path.read_text(encoding="utf-8", errors="replace").replace('\\"', '"')
    g = lambda k: (re.search(rf'"{k}":"?([^",}}]+)', t) or [None, None])[1]  # noqa: E731
    i = t.find('"cardReferences"')
    refs = re.findall(r'"referenceTypeHeading":"([^"]+)","cardReferenceCode":"([^"]+)","name":"([^"]+)"', t[i:i + 3500]) if i >= 0 else []
    txt = _html_text(path)
    pub = re.search(r"Julkaistu:? (\d\d\.\d\d\.\d{4})", txt)
    rep = re.search(r"Korvattu (\d\d\.\d\d\.\d{4})", txt)
    return {"archive_state": g("archiveState"), "pages": g("pageCount"), "published": pub and pub[1], "replaced": rep and rep[1],
            "relations": [(h, c, n) for h, c, n in refs if h.startswith("Korva")]}


def build_spacing_sources(root: Path) -> list[SpacingSourceRecord]:
    d = root / "data/standards/finland/documents"
    old, lvi, c428, c447 = (_card_meta(d / f"rakennustieto-{n}.html") for n in ("RT-84-10818", "LVI-12-10370", "RT-103428", "RT-103447"))
    if not (old["replaced"] == "24.02.2022" and any(c == "RT 103428" for _, c, _ in old["relations"]) and c428["replaced"] == "31.03.2022"
            and any(c == "RT 103447" for _, c, _ in c428["relations"]) and any(c == "RT 103428" for _, c, _ in c447["relations"])):
        raise ValueError(f"unexpected Rakennustieto card relations: {old} {c428} {c447}")
    toc = _html_text(d / "rakennustieto-RT-103447.html")
    if "8 ILMANVAIHTOKANAVAT 8.1 Kannatusvälit" not in toc or "Et ole kirjautunut sisään" not in toc:
        raise ValueError("RT 103447 table of contents / paywall marker not found")
    ah = _pdf_pages(d / "Ahonen_Peetu_2021_theseus.pdf")
    tu = _pdf_pages(d / "Turunen_Aleksi_2025_theseus.pdf")
    pa = next(i for i, t in enumerate(ah, 1) if "Suorakaidekanaville suurimmaksi" in _norm(t))
    pt = next(i for i, t in enumerate(tu, 1) if "kannakointipisteiden väli on 2–2,5" in _norm(t))
    sfs = _html_text(d / "sfs-EN-12236-2002.html")
    if "Ductwork hangers and supports" not in sfs:
        raise ValueError("SFS page title not found")
    S = lambda doc, page=None, table=None, q=None, v=VerificationStatus.MACHINE_EXTRACTED, m=ExtractionMethod.PDF_TEXT_PARSE: _src(FIN, doc, page, table, None, q, m, v)  # noqa: E731
    return [
        SpacingSourceRecord(source_id="RT 84-10818 / LVI 12-10370", title="Putkistojen ja kanavien kannakointi", issuer="Rakennustieto / LVI-kortisto", authority=SourceAuthority.ENGINEERING_GUIDANCE,
                            published="2004-03-01", replaced_on="2022-02-24", replaced_by="RT 103428 -> RT 103447", validity=SourceValidity.SUPERSEDED, accessibility=Accessibility.METADATA_ONLY,
                            applies_to_rectangular_ventilation_ducts=True, role="old Finnish guidance card with section 4.1 'Kannakointivälit' for ventilation ducts",
                            note="Rakennustieto metadata: archive state 'Korvattu', 'Korvattu kortilla RT 103428'. Full text paywalled and not read.", url="https://kortistot.rakennustieto.fi/kortit/RT%2084-10818",
                            source=S("rakennustieto-rt-84-10818", None, "card metadata", "Korvattu 24.02.2022; Korvattu kortilla RT 103428", m=ExtractionMethod.PDF_TEXT_PARSE), retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="RT 103428", title="Putkistojen ja kanavien kannatus (interim)", issuer="Rakennustieto", authority=SourceAuthority.ENGINEERING_GUIDANCE, published="2022-02-24",
                            replaced_on="2022-03-31", replaced_by="RT 103447", validity=SourceValidity.SUPERSEDED, accessibility=Accessibility.METADATA_ONLY, applies_to_rectangular_ventilation_ducts=None,
                            role="first replacement of RT 84-10818; itself replaced five weeks later", url="https://kortistot.rakennustieto.fi/kortit/RT%20103428",
                            source=S("rakennustieto-rt-103428", None, "card metadata", "Julkaistu 24.02.2022 | Korvattu 31.03.2022"), retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="RT 103447", title="Putkistojen ja kanavien kannatus", issuer="Rakennustieto", authority=SourceAuthority.ENGINEERING_GUIDANCE, published="2022-03-31",
                            validity=SourceValidity.CURRENT, accessibility=Accessibility.METADATA_ONLY, applies_to_rectangular_ventilation_ducts=True,
                            role="CURRENT Finnish guidance card; table of contents lists '8 ILMANVAIHTOKANAVAT: 8.1 Kannatusvälit, 8.2 Kannatustavat, 8.3 Savunhallintakanavat' and "
                                 "'3.2 Putkisto- ja kanavamattojen painon laskenta'; scope text names air-duct support spacing",
                            note="Card content requires login/licence ('Et ole kirjautunut sisään'). The spacing VALUES are known to exist but are NOT accessible to this software.",
                            url="https://kortistot.rakennustieto.fi/kortit/RT%20103447",
                            source=S("rakennustieto-rt-103447", None, "table of contents (public part)", "8 ILMANVAIHTOKANAVAT 8.1 Kannatusvälit"), retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="Ahonen 2021 (Theseus) on RT 84-10818", title="Teollisuuden LVI-putkistojen ja ilmanvaihtokanavien kannakointi", issuer="student thesis (secondary)",
                            authority=SourceAuthority.ENGINEERING_GUIDANCE, published="2021-03", validity=SourceValidity.SECONDARY_REPORT_OF_SUPERSEDED, accessibility=Accessibility.SECONDARY_REPORT,
                            applies_to_rectangular_ventilation_ducts=True, role="quotes the 2004 card",
                            spacing_range_m=(2.0, 2.5), original_unit="m",
                            note="'Suorakaidekanaville suurimmaksi kannakointiväliksi suositellaan 2–2,5 metriä riippumatta siitä, ovatko kanavat eristettyjä vai eivät.' The thesis itself notes the card gives "
                                 "no basis or method for the values. Report of a SUPERSEDED card, 2021 (before the 2022 replacement); not a current authoritative value.",
                            url="https://www.theseus.fi/bitstream/handle/10024/493189/Ahonen_Peetu.pdf",
                            source=S("thesis-ahonen-2021", pa, "3.1.2 RT 84-10818 (LVI 12-10370)", "Suorakaidekanaville suurimmaksi kannakointiväliksi suositellaan 2–2,5 metriä"), retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="Turunen 2025 (Theseus) on RT 84-10818", title="Kannakointi osana LVI-suunnittelua", issuer="student thesis (secondary)", authority=SourceAuthority.ENGINEERING_GUIDANCE,
                            published="2025-03", validity=SourceValidity.SECONDARY_REPORT_OF_SUPERSEDED, accessibility=Accessibility.SECONDARY_REPORT, applies_to_rectangular_ventilation_ducts=True,
                            role="restates the value, citing 'Putkistojen ja kanavien kannakointi 2004: 17' (not the 2022 card), although it lists RT 103447 among sources",
                            spacing_range_m=(2.0, 2.5), original_unit="m",
                            note="'Tyyppihyväksyttyjen suorakaidekanavien kannakointipisteiden väli on 2–2,5 metriä sekä eristetyillä että eristämättömillä kanavilla.' Applies to type-approved ducts.",
                            url="https://www.theseus.fi/bitstream/handle/10024/880852/Turunen_Aleksi.pdf",
                            source=S("thesis-turunen-2025", pt, "5.4 Suorakaidekanavat", "Tyyppihyväksyttyjen suorakaidekanavien kannakointipisteiden väli on 2–2,5 metriä"), retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="ETS NORD NORDduct manual (round)", title="NORDduct pyöreiden ilmastointikanavien ... ohjeet", issuer="ETS NORD (manufacturer)", authority=SourceAuthority.MANUFACTURER_DOCUMENT,
                            published="2017", validity=SourceValidity.UNKNOWN, accessibility=Accessibility.FULL_TEXT_PUBLIC, applies_to_rectangular_ventilation_ducts=False,
                            applies_to_duct_system=DuctSystem.NORDDUCT_ROUND, role="3 m for ROUND ducts, citing RT 84-10818 table 3", spacing_range_m=(3.0, 3.0), original_unit="m",
                            note="Round spiral ducts only: cannot be applied to a rectangular duct.", source=_src(ETS, "etsnord-nordduct-manual", 2, "Taulukko 3", None, "Max. Tukien välinen etäisyys L m"),
                            retrieval_date=RETRIEVED),
        SpacingSourceRecord(source_id="SFS-EN 12236:2002", title="Ventilation for buildings. Ductwork hangers and supports. Requirements for strength", issuer="CEN / SFS", authority=SourceAuthority.ENGINEERING_STANDARD,
                            published="2002", validity=SourceValidity.UNKNOWN, accessibility=Accessibility.METADATA_ONLY, applies_to_rectangular_ventilation_ducts=True,
                            role="STRENGTH requirements for duct hangers and supports (loads, safety). It is referenced by ETS NORD for the 1.5 safety factor. The public sales page does not say it contains a "
                                 "support-spacing table; the standard is sold (45 EUR) and was not obtained.",
                            note="Scope: 'requirements for the construction and application of supports for sheet metal ductwork ... any shape (rectangular, circular and oval)'. No numeric spacing is inferred.",
                            url="https://sales.sfs.fi/fi/index/tuotteet/SFS/CEN/ID2/1/239887.html.stx", source=S("sfs-en-12236-2002", None, "sales-page metadata", "Ductwork hangers and supports. Requirements for strength"),
                            retrieval_date=RETRIEVED),
    ]


# ------------------------------------------------------------------------------------------------ Dahl
def build_dahl(root: Path) -> list[ProductCrossRef]:
    d = root / "data/manufacturers/dahl/documents"
    br = _pdf_pages(d / "fischer-taskuesite-2025-web.pdf")
    iv = _pdf_pages(d / "Dahl-ilmanvaihto-katalogi-2022-web.pdf")
    ah = _html_text(d / "ahlsell-fi-product-3219073.html")
    out: list[ProductCrossRef] = []

    def page_with(pages, rx):
        return next(i for i, t in enumerate(pages, 1) if re.search(rx, _norm(t)))

    def page_text(doc_html):
        return _html_text(d / doc_html)

    def ident(lvi, art, name, spec, brochure_rx=None, web=None, extra_corr=(), pika=None):
        corr = list(extra_corr)
        src_doc, src_page, url = "dahl-kannakkeet-kiinnitystarvikkeet-2025", None, None
        if web:
            w = page_text(web[0] + ".html")
            if f"LVI-numero {lvi}" not in w or f"Toimittajan tuotenumero {art}" not in w:
                raise ValueError(f"Dahl page {web[0]} does not state {lvi} / {art}")
            src_doc, url = web[1], web[2]
            pika = pika or re.search(r"Pikakoodi (\w+)", w)[1]
        if brochure_rx:
            pb = page_with(br, brochure_rx)
            if not web:
                src_doc, src_page = "dahl-kannakkeet-kiinnitystarvikkeet-2025", pb
            else:
                corr.append(f"dahl-kannakkeet-kiinnitystarvikkeet-2025 p.{pb}")
        return FinnishProductIdentity(lvi_number=lvi, pika_code=pika, manufacturer_id=FISCHER, manufacturer_article=art, product_name=name, specification=spec, document_id=src_doc, page=src_page,
                                      product_url=url, retrieval_date=RETRIEVED, corroborated_by=corr,
                                      source=_src(DAHL, src_doc, src_page, "product identity", f"LVI {lvi} <-> {art}", None, ExtractionMethod.PDF_TEXT_PARSE))

    if "Toimittajan tuotenumero: 77347" not in ah or "Tuotenumero 3219073" not in ah:
        raise ValueError("Ahlsell page does not corroborate 3219073/77347")
    out.append(ProductCrossRef(identity=ident("3219073", "77347", "Asennuskisko Fischer FUS", "41/2,5 mm 3 m", r"3219073 ZW85 9900 77347 41/2,5 mm 3 m",
                                              ("dahl-fi-product-3219073", "dahl-fi-product-3219073", "https://www.dahl.fi/tuote/asennuskisko-fischer-fus-4125-mm-3-m-3219073/"),
                                              ["ahlsell-fi-product-3219073 (second distributor)", "fischer-product-page-77347 (manufacturer; EAN 4006209773475)"]),
                               manufacturer_product_id="77347", manufacturer_catalogue_name="fischer Channel FUS 41/2.5 - 3 m", status="CONFIRMED_BY_DOCUMENTS"))
    out.append(ProductCrossRef(identity=ident("3285162", "559763", "Liukumutteri Fischer FCN Clix M10", "M10", r"3285162 SG46 9900 559763 Clix M10",
                                              ("dahl-fi-product-3285162", "dahl-fi-product-3285162", "https://www.dahl.fi/tuote/liukumutteri-fischer-fcn-clix-m10-3285162/"),
                                              [f"dahl-ilmanvaihto-katalogi-2022 p.{page_with(iv, r'3285162 SG46 9900 Clix M10')}"]),
                               manufacturer_product_id="559763", manufacturer_catalogue_name="fischer FCN Clix M10 (saddle nut, gvz)", status="CONFIRMED_BY_DOCUMENTS"))
    out.append(ProductCrossRef(identity=ident("3219081", "92295", "Asennuskisko Fischer FUS", "41/2,5 mm 2 m", r"3219081 UU91 9900 92295 41/2,5 mm 2 m",
                                              None, [f"dahl-ilmanvaihto-katalogi-2022 p.{page_with(iv, r'3219081 UU91 9900 41/2,5 2 m')}"]),
                               manufacturer_product_id="92295", manufacturer_catalogue_name="fischer Channel FUS 41/2.5 - 2 m", status="CONFIRMED_BY_DOCUMENTS"))
    return out


def run_all36(root: Path) -> dict:
    ms = write_manifests(root)
    f = build_fischer(root)
    ets = build_ets(root)
    _dump(root / "data/manufacturers/etsnord/normalized/statements.json", [s.model_dump(mode="json") for s in ets])
    sp = build_spacing_sources(root)
    _dump(root / "data/standards/finland/normalized/spacing_sources.json", [s.model_dump(mode="json") for s in sp])
    dh = build_dahl(root)
    _dump(root / "data/manufacturers/dahl/normalized/crossrefs.json", [c.model_dump(mode="json") for c in dh])
    return {"fischer": f, "ets_statements": len(ets), "spacing_sources": len(sp), "dahl_crossrefs": len(dh)}
