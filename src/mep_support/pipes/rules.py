"""Pipe support rules and their provenance.

Authority hierarchy for the maximum support spacing of a steel pipe:
  A. ENGINEERING_STANDARD  PSK 7304 (current edition 2023/2024). Identified from the public PSK page, the numerical tables are NOT available
     -> SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE (no value, nothing inferred).
  B. ENGINEERING_GUIDANCE  Ahonen (2021) thesis, Appendix 1, which reproduces the tables of PSK 7304:2018 (the edition the thesis relied on).
     Usable only as guidance and only after the current-standard value was found unavailable; the edition is recorded on every rule.
  C. EXPERIMENTAL_ASSUMPTION only if neither exists.
A missing rule stays explicit.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from ..catalog.authority import SourceAuthority

THESIS_DOC = "thesis-ahonen-2021"
THESIS_PAGE_TABLE = 79
PSK_META_DOCS = ("psk-standardisointi-psk-7304", "psk-standardisointi-psk-73-series")


class Contents(StrEnum):
    GAS = "GAS"
    LIQUID = "LIQUID"
    UNSPECIFIED = "UNSPECIFIED"


class SupportMode(StrEnum):
    PINNED = "PINNED"  # thesis: 'Nivel' (free / jointed support): the smaller, conservative spacing
    RIGID = "RIGID"  # thesis: 'Jäykkä'
    UNSPECIFIED = "UNSPECIFIED"


class Orientation(StrEnum):
    HORIZONTAL = "HORIZONTAL"
    VERTICAL = "VERTICAL"
    SLOPED = "SLOPED"
    UNKNOWN = "UNKNOWN"


class SpacingStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE = "SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE"
    NOT_DOCUMENTED = "NOT_DOCUMENTED"


class PipeSupportRule(BaseModel):
    rule_id: str
    title: str
    applicable_pipe_materials: list[str]  # IFC material strings, e.g. 'Carbon Steel'
    od_mm_min: float | None = None
    od_mm_max: float | None = None
    dn: int | None = None
    orientation: Orientation = Orientation.HORIZONTAL
    contents: Contents = Contents.UNSPECIFIED
    insulation: str = "UNINSULATED"  # UNINSULATED | INSULATED_60MM | INSULATED_120MM | ANY
    support_type: SupportMode = SupportMode.UNSPECIFIED
    max_support_spacing_m: float | None = None
    spacing_status: SpacingStatus = SpacingStatus.NOT_DOCUMENTED
    bend_fitting_constraints: str = "FITTING_SUPPORT_RULE_NOT_DOCUMENTED"
    vertical_pipe_constraints: str = "NOT_DOCUMENTED"
    fixed_point_implications: str = "NOT_DOCUMENTED"
    sliding_support_implications: str = "NOT_DOCUMENTED"
    thermal_expansion_implications: str = "NOT_DOCUMENTED"
    source_document: str
    source_page: int | None = None
    source_locator: str | None = None
    source_authority: SourceAuthority
    source_edition: str
    relied_on_standard: str | None = None  # the standard / version the SOURCE itself relied on
    superseded_by_current_edition: bool | None = None
    verification_state: str = "MACHINE_EXTRACTED"
    applicability_confidence: str = "MEDIUM"
    note: str = ""


class RelatedStandard(BaseModel):
    number: str
    title: str
    edition: str
    relevance: str
    numerical_content: str = "NOT_AVAILABLE"
    source_document: str = PSK_META_DOCS[1]


RELATED_STANDARDS = [
    RelatedStandard(number="PSK 7304", title="Putkiston kannakointi. Teräsputket. Putkien suositeltavat kannakevälit.", edition="5th edition 2023 (listed 2023-12-05); the PSK page also shows a 2024 version published 2024-09-30 with a correction in O.2",
                    relevance="THE spacing standard for steel pipes (calculation method DN10-DN1200; tables by nominal size and contents; insulation corrections; bend corrections). Numerical tables not publicly available."),
    RelatedStandard(number="PSK 7306", title="Putkiston kannakointi. Ohjaukset ja kiintopisteet.", edition="5th edition 2023", relevance="guides and fixed points: needed for support FUNCTION decisions (vertical pipes, thermal movement); not used numerically here"),
    RelatedStandard(number="PSK 7307", title="Putkiston kannakointi. Putkisanka A. Kevyt. DN 10 - 500.", edition="5th edition 2023", relevance="standardised light pipe clamp A; Fischer clamp compliance with it is NOT documented"),
    RelatedStandard(number="PSK 7308", title="Putkiston kannakointi. Putkisanka B. Kevyt. DN 10 - 500.", edition="5th edition 2023", relevance="standardised light pipe clamp B; Fischer clamp compliance with it is NOT documented"),
    RelatedStandard(number="PSK 7310", title="Putkiston kannakointi. Putkisanka D. Raskas. DN 50 - 1200.", edition="5th edition 2023", relevance="standardised heavy clamp D; relevant to heavy lines such as DN150; Fischer compliance NOT documented"),
    RelatedStandard(number="PSK 7311", title="Putkiston kannakointi. Putkisanka E. Raskas. DN 25 - 600.", edition="5th edition 2023", relevance="standardised heavy clamp E; Fischer compliance NOT documented"),
    RelatedStandard(number="PSK 7340", title="Putkiston kannakointi. Orsikannakkeet (as cited by the thesis)", edition="edition cited by the thesis, not independently verified", relevance="standardised trapeze (beam) hangers; cited in the thesis only",
                    source_document=THESIS_DOC),
    RelatedStandard(number="SFS 5364", title="Putkien väliset asennusvälit (repealed per the thesis)", edition="repealed; replacement PSK 2410 was pending when the thesis was written", relevance="distances between pipes; not a support-spacing source", source_document=THESIS_DOC),
]


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def parse_thesis_table(pdf_path: Path) -> list[dict]:
    """Appendix 1 of the thesis (page 79): per DN, gas/liquid x pinned/rigid spacings and insulation correction factors, for carbon steel and stainless pipes."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    lines = [l.strip() for l in doc[THESIS_PAGE_TABLE - 1].get_text().split("\n") if l.strip()]
    rows, material = [], None
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("Hiiliteräsputkien"):
            material = "Carbon Steel"
        elif ln.startswith("RST-putkien"):
            material = "Stainless Steel"
        if re.fullmatch(r"\d{2,3}", ln) and i + 1 < len(lines) and re.fullmatch(r"[\d,]+ x [\d,]+", lines[i + 1]) and material:
            vals = []
            j = i + 2
            while j < len(lines) and len(vals) < 8 and re.fullmatch(r"[\d,]+", lines[j]):
                vals.append(_num(lines[j]))
                j += 1
            if len(vals) == 8:
                od, wall = (_num(x) for x in lines[i + 1].split(" x "))
                rows.append({"material": material, "dn": int(ln), "od_mm": od, "wall_mm": wall, "gas_pinned_m": vals[0], "gas_rigid_m": vals[1], "liquid_pinned_m": vals[2], "liquid_rigid_m": vals[3],
                             "insulation_factor_gas_60mm": vals[4], "insulation_factor_gas_120mm": vals[5], "insulation_factor_liquid_60mm": vals[6], "insulation_factor_liquid_120mm": vals[7]})
            i = j
            continue
        i += 1
    return rows


def build_rule_base(root: Path) -> dict:
    thesis = root / "data/standards/finland/documents/Ahonen_Peetu_2021_theseus.pdf"
    table = parse_thesis_table(thesis)
    rules: list[PipeSupportRule] = []
    rules.append(PipeSupportRule(
        rule_id="psk7304.current.steel_pipe_spacing", title="PSK 7304 current edition: recommended support spacing of steel pipes", applicable_pipe_materials=["Carbon Steel", "Stainless Steel"], od_mm_min=None, od_mm_max=None,
        orientation=Orientation.HORIZONTAL, contents=Contents.UNSPECIFIED, insulation="ANY", support_type=SupportMode.UNSPECIFIED, max_support_spacing_m=None, spacing_status=SpacingStatus.SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE,
        source_document=PSK_META_DOCS[0], source_authority=SourceAuthority.ENGINEERING_STANDARD, source_edition="5th edition 2023 / 2024 version (PSK Standardisointi)", relied_on_standard=None,
        verification_state="UNKNOWN", applicability_confidence="HIGH",
        note="SOURCE_IDENTIFIED_VALUE_NOT_AVAILABLE: the standard exists and is current; its tables are not publicly available and were not acquired. No value is inferred."))
    for r in table:
        for contents, pin_key, rig_key, f60, f120 in ((Contents.GAS, "gas_pinned_m", "gas_rigid_m", "insulation_factor_gas_60mm", "insulation_factor_gas_120mm"),
                                                      (Contents.LIQUID, "liquid_pinned_m", "liquid_rigid_m", "insulation_factor_liquid_60mm", "insulation_factor_liquid_120mm")):
            for mode, key in ((SupportMode.PINNED, pin_key), (SupportMode.RIGID, rig_key)):
                for ins, fac in (("UNINSULATED", 1.0), ("INSULATED_60MM", r[f60]), ("INSULATED_120MM", r[f120])):
                    rules.append(PipeSupportRule(
                        rule_id=f"ahonen2021.app1.{r['material'].lower().replace(' ', '_')}.dn{r['dn']}.{contents.value.lower()}.{mode.value.lower()}.{ins.lower()}",
                        title=f"{r['material']} DN{r['dn']} ({r['od_mm']} x {r['wall_mm']}), {contents.value.lower()}, {mode.value.lower()} support, {ins.lower()}",
                        applicable_pipe_materials=[r["material"]], od_mm_min=r["od_mm"] - 0.5, od_mm_max=r["od_mm"] + 0.5, dn=r["dn"], orientation=Orientation.HORIZONTAL, contents=contents, insulation=ins, support_type=mode,
                        max_support_spacing_m=round(r[key] * fac, 3) if ins == "UNINSULATED" else round(r[key] * fac, 3), spacing_status=SpacingStatus.AVAILABLE,
                        vertical_pipe_constraints="PSK 7304 (per the thesis): 1.6-1.7 x the horizontal spacing if no other value can be justified; vertical pipes can only be carried by fixed points, spring or constant-force hangers",
                        fixed_point_implications="a vertical pipe's weight must always be carried by a fixed point; two fixed points on one vertical stretch need thermal compensation between them (thesis section 8.1)",
                        sliding_support_implications="sliding supports may guide vertical pipes but do not carry the pipe weight (thesis section 8.1)",
                        thermal_expansion_implications="movement dL = alpha x L x dT between restraining/compensating points; in LVI pipework usually minor, but must be considered (thesis chapter 5)",
                        source_document=THESIS_DOC, source_page=THESIS_PAGE_TABLE, source_locator=f"Appendix 1, {r['material']} table, DN{r['dn']}", source_authority=SourceAuthority.ENGINEERING_GUIDANCE,
                        source_edition="Ahonen 2021 (Theseus) reproducing PSK 7304:2018; NOT the current edition", relied_on_standard="PSK 7304:2018 (thesis reference 1)", superseded_by_current_edition=True,
                        applicability_confidence="MEDIUM",
                        note=("table values are minimum values for the thinnest wall class (E10C1A carbon / E0H1A stainless), content density 0 or 1000 kg/m3; insulation corrected with the printed factor for 60/120 mm insulation of density 140 kg/m3"
                              + ("" if ins == "UNINSULATED" else f"; factor {fac}"))))
    rules.append(PipeSupportRule(
        rule_id="ahonen2021.vertical_pipe_factor", title="Vertical pipe spacing relative to the horizontal spacing (PSK 7304 via thesis)", applicable_pipe_materials=["Carbon Steel", "Stainless Steel"], orientation=Orientation.VERTICAL,
        contents=Contents.UNSPECIFIED, insulation="ANY", max_support_spacing_m=None, spacing_status=SpacingStatus.NOT_DOCUMENTED, vertical_pipe_constraints="1.6-1.7 x the horizontal spacing; informational only: the support FUNCTION (fixed point / spring) is the real design question",
        source_document=THESIS_DOC, source_page=12, source_locator="2.2.2 Pystyputkien kannakevälit", source_authority=SourceAuthority.ENGINEERING_GUIDANCE, source_edition="Ahonen 2021 citing PSK 7304:2018", relied_on_standard="PSK 7304:2018",
        superseded_by_current_edition=True, note="NOT applied automatically: a factor on the horizontal spacing says nothing about whether a clamp can carry a vertical pipe"))
    rules.append(PipeSupportRule(
        rule_id="ahonen2021.bend_corrections", title="Bend (L/U/Z geometry) corrections to the spacing", applicable_pipe_materials=["Carbon Steel", "Stainless Steel"], insulation="ANY", spacing_status=SpacingStatus.NOT_DOCUMENTED,
        bend_fitting_constraints="FITTING_SUPPORT_RULE_NOT_DOCUMENTED: PSK 7304 gives correction-factor tables by support distance from the corner (L, U, Z), the thesis describes them but does not reproduce the numbers",
        source_document=THESIS_DOC, source_page=11, source_locator="2.2.1 Putkikäyrien vaikutus kannakeväliin", source_authority=SourceAuthority.ENGINEERING_GUIDANCE, source_edition="Ahonen 2021 citing PSK 7304:2018",
        relied_on_standard="PSK 7304:2018", superseded_by_current_edition=True, note="the thesis calls the factors indicative and conservative; complicated cases need a flexibility analysis"))
    rules.append(PipeSupportRule(
        rule_id="ahonen2021.hanger_rod_angle", title="Hanger rod deviation from vertical", applicable_pipe_materials=["Carbon Steel", "Stainless Steel"], insulation="ANY", spacing_status=SpacingStatus.NOT_DOCUMENTED,
        thermal_expansion_implications="a hanger rod may deviate at most 4 degrees from vertical, so hangers suit lines with little thermal and dynamic movement",
        source_document=THESIS_DOC, source_page=33, source_locator="8.1 Teräsputkistojen kannakointi", source_authority=SourceAuthority.ENGINEERING_GUIDANCE, source_edition="Ahonen 2021 citing its references 24 and 30",
        relied_on_standard="not stated in the sentence", note="used as a geometric check: the designed rod is exactly vertical (0 degrees)"))
    return {
        "authority_order": ["ENGINEERING_STANDARD (current PSK 7304) -> value not available", "ENGINEERING_GUIDANCE (thesis reproduction of PSK 7304:2018)", "EXPERIMENTAL_ASSUMPTION (registered)"],
        "related_standards": [s.model_dump(mode="json") for s in RELATED_STANDARDS],
        "thesis_table_rows": table,
        "thesis_relied_on": {"pipes": "PSK 7304:2018 (Putkiston kannakointi. Teräsputket)", "ducts": "RT 84-10818 (2004), SFS-EN 12236 (2002), SFS 3543 (1987)", "pipe distances": "SFS 5364 (repealed)", "note": "the thesis values are NOT silently carried into the current standard"},
        "decision_structure": ["1 pipe material and nominal size (OD -> DN)", "2 contents (gas / liquid) and insulation (correction factor)", "3 support mode assumed in the table (pinned = conservative, rigid = longer)", "4 orientation: horizontal table does not apply to vertical or sloped pipe",
                                "5 bends L/U/Z: correction factors by support distance from the corner", "6 support FUNCTION: fixed point, guide, sliding support, spring hanger", "7 thermal expansion between fixed/compensating points", "8 secondary structure and building attachment (rod angle <= 4 degrees)"],
        "rules": [r.model_dump(mode="json") for r in rules],
    }


def write_rule_base(root: Path) -> dict:
    rb = build_rule_base(root)
    p = root / "data/standards/finland/normalized/pipe_support_rules.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rb, indent=1, ensure_ascii=False), encoding="utf-8")
    return rb


class RuleBase:
    def __init__(self, data: dict):
        self.data = data
        self.rules = [PipeSupportRule.model_validate(r) for r in data["rules"]]
        self.table = data["thesis_table_rows"]

    @classmethod
    def load(cls, root: Path) -> "RuleBase":
        return cls(json.loads((root / "data/standards/finland/normalized/pipe_support_rules.json").read_text(encoding="utf-8")))


class RuleLookup(BaseModel):
    status: str  # CURRENT_STANDARD_VALUE | GUIDANCE_VALUE | UNRESOLVED
    max_support_spacing_m: float | None = None
    rule: PipeSupportRule | None = None
    current_standard: PipeSupportRule | None = None
    evidence_class: str = "NONE"
    reasons: list[str] = Field(default_factory=list)
    considered: list[str] = Field(default_factory=list)


def lookup_horizontal_spacing(rb: RuleBase, material: str | None, od_mm: float | None, contents: Contents, insulation: str, mode: SupportMode, orientation: Orientation = Orientation.HORIZONTAL) -> RuleLookup:
    """Deterministic spacing lookup. Never infers a missing value; a value from a superseded edition is only returned as ENGINEERING_GUIDANCE."""
    reasons: list[str] = []
    if orientation != Orientation.HORIZONTAL:
        return RuleLookup(status="UNRESOLVED", reasons=[f"the horizontal spacing table does not apply to {orientation.value} pipe"])
    if material is None or od_mm is None:
        return RuleLookup(status="UNRESOLVED", reasons=["pipe material or outside diameter unknown"])
    cur = next((r for r in rb.rules if r.source_authority == SourceAuthority.ENGINEERING_STANDARD and material in r.applicable_pipe_materials), None)
    if cur is not None and cur.spacing_status == SpacingStatus.AVAILABLE and cur.max_support_spacing_m is not None:
        return RuleLookup(status="CURRENT_STANDARD_VALUE", max_support_spacing_m=cur.max_support_spacing_m, rule=cur, current_standard=cur, evidence_class="ENGINEERING_STANDARD")
    if cur is not None:
        reasons.append(f"{cur.title}: {cur.spacing_status.value}")
    if contents == Contents.UNSPECIFIED:
        return RuleLookup(status="UNRESOLVED", current_standard=cur, reasons=reasons + ["pipe contents (gas / liquid) unknown: the tables differ by contents"])
    if mode == SupportMode.UNSPECIFIED:
        return RuleLookup(status="UNRESOLVED", current_standard=cur, reasons=reasons + ["support mode (pinned / rigid) not specified"])
    cands = [r for r in rb.rules if r.source_authority == SourceAuthority.ENGINEERING_GUIDANCE and r.spacing_status == SpacingStatus.AVAILABLE and material in r.applicable_pipe_materials and r.od_mm_min is not None
             and r.od_mm_min <= od_mm <= r.od_mm_max and r.contents == contents and r.support_type == mode and r.insulation == insulation and r.orientation == orientation]
    if len(cands) == 1:
        c = cands[0]
        return RuleLookup(status="GUIDANCE_VALUE", max_support_spacing_m=c.max_support_spacing_m, rule=c, current_standard=cur, evidence_class="ENGINEERING_GUIDANCE",
                          reasons=reasons + [f"{c.title}: {c.max_support_spacing_m} m from {c.source_edition}"], considered=[c.rule_id])
    return RuleLookup(status="UNRESOLVED", current_standard=cur, reasons=reasons + [f"{len(cands)} matching guidance rules for {material}, OD {od_mm} mm, {contents.value}, {mode.value}, {insulation}"])


def contents_from_system_type(system_type: str | None) -> tuple[Contents, str]:
    """Contents inferred from the Revit system type (DERIVED; the IFC does not state the fluid)."""
    t = (system_type or "").lower()
    if any(k in t for k in ("hydronic", "domestic hot", "domestic cold", "fire protection wet", "chilled", "heating")):
        return Contents.LIQUID, f"system type '{system_type}' implies a water-based liquid (inferred, not stated by the IFC)"
    if any(k in t for k in ("sanitary", "vent", "storm")):
        return Contents.UNSPECIFIED, f"system type '{system_type}': partly filled / gravity pipe, contents not defined by the tables"
    return Contents.UNSPECIFIED, "system type unknown or not mapped"
