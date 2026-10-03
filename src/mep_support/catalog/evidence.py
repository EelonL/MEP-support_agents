"""Evidence matrix: for each support family and each value needed to specify and check a rectangular HVAC duct support,
how well does the acquired manufacturer documentation cover it?

Statuses are COMPUTED from the catalogue (the verification status of the citations behind each field) - not typed in. A field
that is only partly covered takes the WORST status of the parts it needs (a field is only as good as its weakest required
part); the individual citations are listed so nothing is hidden by that summary.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .calculation import get_mep_support_spacing
from .models import (
    Cited,
    ManufacturerRule,
    QuantityKind,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from .repository import CatalogRepository


class EvidenceStatus(StrEnum):
    DOCUMENTED_VERIFIED = "DOCUMENTED_VERIFIED"
    DOCUMENTED_MACHINE_EXTRACTED = "DOCUMENTED_MACHINE_EXTRACTED"
    DOCUMENTED_UNVERIFIED = "DOCUMENTED_UNVERIFIED"  # seen, but not in a primary document we hold (or marked UNKNOWN)
    NOT_DOCUMENTED = "NOT_DOCUMENTED"
    NOT_REQUIRED_FOR_CURRENT_SCOPE = "NOT_REQUIRED_FOR_CURRENT_SCOPE"


_ORDER = {EvidenceStatus.NOT_DOCUMENTED: 0, EvidenceStatus.DOCUMENTED_UNVERIFIED: 1,
          EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED: 2, EvidenceStatus.DOCUMENTED_VERIFIED: 3}
DOCUMENTED = {EvidenceStatus.DOCUMENTED_VERIFIED, EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED, EvidenceStatus.DOCUMENTED_UNVERIFIED}


def status_from_verification(v: VerificationStatus) -> EvidenceStatus:
    return {
        VerificationStatus.MANUAL_VERIFIED: EvidenceStatus.DOCUMENTED_VERIFIED,
        VerificationStatus.MACHINE_EXTRACTED_VERIFIED: EvidenceStatus.DOCUMENTED_VERIFIED,
        VerificationStatus.MACHINE_EXTRACTED: EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED,
        VerificationStatus.UNKNOWN: EvidenceStatus.DOCUMENTED_UNVERIFIED,
        VerificationStatus.REJECTED: EvidenceStatus.NOT_DOCUMENTED,
    }[v]


class Citation(BaseModel):
    subject: str
    value: str
    source: str  # human-readable "title, p.N, table"
    document_id: str
    verification: VerificationStatus
    note: str = ""


class EvidenceEntry(BaseModel):
    field: str
    family: str
    status: EvidenceStatus
    summary: str
    citations: list[Citation] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)  # concrete missing items inside this field
    searched: list[str] = Field(default_factory=list)  # documents searched for a NOT_DOCUMENTED finding


class FamilyEvidence(BaseModel):
    family_id: str
    description: str
    components: list[str]  # article numbers or "UNRESOLVED: ..." placeholders
    entries: list[EvidenceEntry]

    def get(self, field: str) -> EvidenceEntry:
        return next(e for e in self.entries if e.field == field)


class EvidenceMatrix(BaseModel):
    manufacturer_id: str
    families: list[FamilyEvidence]
    documents_searched: list[str]


FIELDS = [
    ("applicable_duct_type", "documented statement that the product serves (rectangular) air ducts"),
    ("applicable_duct_size_range", "documented permitted duct size range"),
    ("duct_mass_or_supported_load", "documented duct mass per metre / load to be supported"),
    ("mep_support_spacing", "documented distance between consecutive supports along the duct (MEP_SUPPORT_SPACING)"),
    ("support_member_capacity", "documented capacity of the member that carries the duct"),
    ("threaded_rod_compatibility", "documented rod thread/size compatibility with the carrying member"),
    ("threaded_rod_load_capacity", "documented load capacity of the threaded rod"),
    ("number_of_rods_required", "documented number of rods (or brackets) per support"),
    ("rail_or_bracket_capacity", "documented allowed load of the rail or bracket"),
    ("rail_allowable_span", "documented allowable rail span (SUPPORT_MEMBER_SPAN - not duct support spacing)"),
    ("compatible_connectors", "documented articles that connect the members"),
    ("connection_capacity", "documented safe load of the connection (slide nut / rivet)"),
    ("structural_fixing_anchor_compatibility", "documented anchor/fixing compatibility with the rod"),
    ("component_dimensions", "documented dimensions of every component needed to model the assembly"),
    ("component_article_numbers", "article numbers of every component"),
]

# fields the readiness gate requires for "the support assembly can be selected and checked from manufacturer evidence"
REQUIRED_FOR_ASSEMBLY = [
    "applicable_duct_type", "applicable_duct_size_range", "duct_mass_or_supported_load", "support_member_capacity",
    "threaded_rod_compatibility", "threaded_rod_load_capacity", "number_of_rods_required", "compatible_connectors",
    "connection_capacity", "component_article_numbers",
]


def _cite(repo: CatalogRepository, subject: str, c: Cited | None = None, src=None, value=None, note="") -> Citation:
    s = src or c.source
    return Citation(subject=subject, value=str(value if value is not None else c.value) + (f" {c.unit}" if c is not None and c.unit else ""),
                    source=repo.source_summary(s), document_id=s.document_id, verification=s.verification_status, note=note)


def _worst(statuses: list[EvidenceStatus]) -> EvidenceStatus:
    return min(statuses, key=lambda s: _ORDER[s])


def _entry(field, family, cites: list[Citation], summary, gaps=None, searched=None, force_missing=False) -> EvidenceEntry:
    """Status = worst status among the citations (NOT_DOCUMENTED if there are none). Gaps starting 'REQUIRED:' are applied in _finalise."""
    st = EvidenceStatus.NOT_DOCUMENTED if (force_missing or not cites) else _worst([status_from_verification(c.verification) for c in cites])
    return EvidenceEntry(field=field, family=family, status=st, summary=summary, citations=cites, gaps=gaps or [], searched=searched or [])


def _nr(field, family, summary) -> EvidenceEntry:
    return EvidenceEntry(field=field, family=family, status=EvidenceStatus.NOT_REQUIRED_FOR_CURRENT_SCOPE, summary=summary)


def build_evidence_matrix(repo: CatalogRepository) -> EvidenceMatrix:
    searched = sorted(d for d, doc in repo.documents.items() if doc.acquisition_status == "ACQUIRED")
    fam_a = _family_bracket(repo, searched)
    fam_b = _family_trapeze(repo, searched)
    return EvidenceMatrix(manufacturer_id=repo.manufacturer_id, families=[fam_a, fam_b], documents_searched=searched)


# ----------------------------------------------------------------------------------------------- shared pieces
def _mass_cites(repo):
    cs = []
    for r in repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH):
        cs.append(_cite(repo, f"{r.rule_id} ({len(r.table['cells'])} cells, 200-3150 mm, H>=B)", src=r.engineering_source, value="table"))
    return cs


def _spacing_entry(repo, family, searched) -> EvidenceEntry:
    sp = get_mep_support_spacing(repo)
    if sp.status == "DOCUMENTED":
        return EvidenceEntry(field="mep_support_spacing", family=family, status=status_from_verification(sp.source.verification_status),
                             summary=f"documented {sp.value_mm} mm (rule {sp.rule_id})",
                             citations=[_cite(repo, sp.rule_id, src=sp.source, value=sp.value_mm)])
    return EvidenceEntry(
        field="mep_support_spacing", family=family, status=EvidenceStatus.NOT_DOCUMENTED,
        summary="No manufacturer rule for the distance between consecutive duct supports was found. Rail span tables exist but are "
                "SUPPORT_MEMBER_SPAN evidence and are excluded: " + ", ".join(sp.not_used_as_spacing),
        searched=searched, gaps=[sp.consequence])


def _rod_entries(repo, family, searched):
    cap = _entry("threaded_rod_load_capacity", family, [], "No load capacity is printed for the M10 threaded rods; only thread size, "
                 "DIN 976-1 and steel strength class 4.8 are stated. A capacity derived from the class would be an external-standard value.",
                 gaps=["rod tensile capacity (manufacturer)"], searched=searched, force_missing=True)
    return cap


def _article_numbers(repo, ids: list[str], placeholders: list[str]) -> tuple[list[Citation], list[str]]:
    cites = []
    for i in ids:
        c = repo.components[i]
        key = next(iter(c.properties.values()), None) or next(iter(c.geometry_dimensions.values()), None)
        src = key.source
        cites.append(_cite(repo, f"article {i}", src=src, value=c.name))
    return cites, [f"REQUIRED: {p}" for p in placeholders]


# ----------------------------------------------------------------------------------------------- family A
def _family_bracket(repo: CatalogRepository, searched: list[str]) -> FamilyEvidence:
    fam = "A: BIS Support Bracket Rectangular Ductwork on M10 threaded rod"
    prods = [p for p in repo.products.values() if p.product_family == "BIS Support Bracket Rectangular Ductwork"]
    rods = [c.component_id for c in repo.components.values() if c.kind == "THREADED_ROD" and c.properties.get("thread") and c.properties["thread"].value == "M10"
            and c.component_id.startswith("6303")]
    E: list[EvidenceEntry] = []
    E.append(_entry("applicable_duct_type", fam, [_cite(repo, f"{p.product_id} applicability", p.applicability.documented_statements[0]) for p in prods],
                    "Datasheet states 'for fixing of rectangular air ducts' (round ducts have a separate bracket family)."))
    E.append(EvidenceEntry(field="applicable_duct_size_range", family=fam, status=EvidenceStatus.NOT_DOCUMENTED,
                           summary="No permitted duct width/height range is printed for the brackets.", searched=searched,
                           gaps=["duct width/height limits", "duct mass limit other than the bracket Fa,z"]))
    E.append(_entry("duct_mass_or_supported_load", fam, _mass_cites(repo), "Tabulated duct mass (kg/m) by B x H for insulated and non-insulated ducts; "
                    "sizes not in the table (e.g. 300 x 300) have no value.", gaps=["sizes between tabulated sizes (no interpolation)",
                                                                                      "insulation state of the actual duct"]))
    E.append(_spacing_entry(repo, fam, searched))
    E.append(_entry("support_member_capacity", fam, [_cite(repo, f"{p.product_id} Fa,z", p.max_allowed_load_n) for p in prods if p.max_allowed_load_n],
                    "Maximum allowed load Fa,z per bracket (L 490 N, Z 230 N); load case, safety factor and test basis are not defined."))
    rel = [rel for a in repo.assemblies for rel in a.relations if rel.relation_source and rel.parent_id in {p.product_id for p in prods}]
    E.append(_entry("threaded_rod_compatibility", fam, [_cite(repo, f"{r.parent_id} -> {r.child_id}", src=r.relation_source, value=r.role) for r in rel],
                    "Compatibility is inferred from matching thread designations (bracket R = M10, rod M10); no document states the combination as a system.",
                    gaps=["explicit manufacturer statement of the combination"]))
    E.append(_rod_entries(repo, fam, searched))
    E.append(EvidenceEntry(field="number_of_rods_required", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="Neither the number of brackets per support nor the number of rods is documented.", gaps=["brackets per support", "rods per support"]))
    E.append(_entry("rail_or_bracket_capacity", fam, [_cite(repo, f"{p.product_id} Fa,z", p.max_allowed_load_n) for p in prods if p.max_allowed_load_n],
                    "Bracket allowed load (same evidence as support_member_capacity)."))
    E.append(_nr("rail_allowable_span", fam, "This family has no rail, so there is no SUPPORT_MEMBER_SPAN."))
    E.append(EvidenceEntry(field="compatible_connectors", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="Bracket-to-duct uses pop rivets (hole 4.5 mm is documented) but no rivet article or count is documented.",
                           gaps=["REQUIRED: pop-rivet article", "rivet count"],
                           citations=[_cite(repo, "pop-rivet hole", prods[0].component.properties["pop_rivet_hole_diameter"])]))
    E.append(EvidenceEntry(field="connection_capacity", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="No safe load for the rivet connection to the duct wall is documented.", gaps=["rivet shear/pull-out capacity"]))
    E.append(_nr("structural_fixing_anchor_compatibility", fam,
                 "Outside the research scope (scope ends at the top of the rod). The catalogue lists anchors and points to manufacturer calculation "
                 "software, but no anchor-to-rod compatibility or capacity is documented here; see ENGINEERED_FIXING_HOST."))
    dims = [_cite(repo, f"{p.product_id}.geometry.{k}", g) for p in prods for k, g in p.component.geometry_dimensions.items()]
    dims += [_cite(repo, f"{r}.geometry.rod_diameter", repo.components[r].geometry_dimensions["rod_diameter"]) for r in rods]
    E.append(_entry("component_dimensions", fam, dims, "Bracket: overall envelope only, from a secondary source (unverified); rod: diameter from the M10 designation.",
                    gaps=["REQUIRED: bracket body/profile dimensions", "REQUIRED: pop-rivet dimensions"]))
    arts, miss = _article_numbers(repo, [p.product_id for p in prods] + rods, ["pop-rivet article"])
    E.append(_entry("component_article_numbers", fam, arts, "Brackets 4125001/4125003 and M10 rods are identified; the pop rivet has no article.", gaps=miss))
    return FamilyEvidence(family_id="A", description=fam,
                          components=[p.product_id for p in prods] + rods + ["UNRESOLVED: pop rivet (no article documented)"], entries=_finalise(E))


# ----------------------------------------------------------------------------------------------- family B
def _family_trapeze(repo: CatalogRepository, searched: list[str]) -> FamilyEvidence:
    fam = "B: BIS RapidStrut channel trapeze on M10 threaded rods"
    channels = sorted(c.component_id for c in repo.components.values() if c.product_family == "BIS RapidStrut Fixing Rail")
    cap_rules = [r for r in repo.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table and r.table.get("kind") != "edition_comparison"]
    conflict = [r for r in repo.rules if r.table and r.table.get("kind") == "edition_comparison"]
    rods = [c.component_id for c in repo.components.values() if c.kind == "THREADED_ROD" and c.component_id.startswith("6303")
            and c.properties["thread"].value == "M10"]
    nuts = [c for c in repo.components.values() if c.kind == "SLIDE_NUT"]
    washers = [c for c in repo.components.values() if c.kind == "WASHER"]
    absorb = [c for c in repo.components.values() if c.kind == "ABSORPTION_PIECE"]
    E: list[EvidenceEntry] = []
    E.append(EvidenceEntry(field="applicable_duct_type", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="The RapidStrut data sheet describes a universal channel (example load: hanging pipes); it makes no statement about "
                                   "supporting rectangular ducts. (The BIS Aero Rail is 'especially designed for support of air ducts' but has no load data.)",
                           gaps=["statement that RapidStrut channels carry rectangular ducts", "duct-to-channel attachment"]))
    E.append(EvidenceEntry(field="applicable_duct_size_range", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="No duct size range (the channel capacity is independent of duct size and given only as load vs span)."))
    E.append(_entry("duct_mass_or_supported_load", fam, _mass_cites(repo), "Same documented duct mass table as family A."))
    E.append(_spacing_entry(repo, fam, searched))
    cc = [_cite(repo, f"{r.table['load_case']} ({len(r.table['cells'])} cells)", src=r.engineering_source, value="load table") for r in cap_rules]
    E.append(_entry("support_member_capacity", fam, cc, "Allowed channel load by span for 4 load idealisations and 12 channel types (L/200 deflection, overall "
                    "safety factor 1.54). Valid for the channel only. Editions 12/2018 and 2025 disagree by ~23%.",
                    gaps=["which load idealisation represents a duct on a trapeze (manufacturer does not say)", "torsion measures for flanks >= 62 mm are mentioned, not quantified"]))
    ab = [_cite(repo, f"{c.component_id} documented use", c.properties["documented_use"]) for c in absorb]
    nut_c = [_cite(repo, f"{c.component_id} thread", c.properties["thread"]) for c in nuts]
    E.append(_entry("threaded_rod_compatibility", fam, ab + nut_c,
                    "Rubber absorption piece is documented for rails in combination with M10 threaded rod; M10 slide nuts exist (thread designation)."))
    E.append(_rod_entries(repo, fam, searched))
    E.append(EvidenceEntry(field="number_of_rods_required", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="Not documented. (Tables assume a free-bending support at each end; how many rods a trapeze needs is not stated.)",
                           gaps=["rods per trapeze"]))
    E.append(_entry("rail_or_bracket_capacity", fam, cc, "Channel allowed load vs span (same evidence as support_member_capacity)."))
    E.append(_entry("rail_allowable_span", fam, cc, "The tables give allowed LOAD at each channel SPAN (SUPPORT_MEMBER_SPAN, 200-6000 mm); they define no maximum "
                    "span as such and are not duct support spacing."))
    conn = [_cite(repo, f"{c.component_id}", src=next(iter(c.properties.values())).source, value=c.name) for c in nuts + washers + absorb]
    E.append(_entry("compatible_connectors", fam, conn, "Slide nut M10, U-shaped washer and rubber absorption piece articles; rail connectors (for splicing) are not needed for a single-span trapeze.",
                    gaps=["explicit statement of the rod-through-channel arrangement"]))
    E.append(EvidenceEntry(field="connection_capacity", family=fam, status=EvidenceStatus.NOT_DOCUMENTED, searched=searched,
                           summary="The data sheet says the load must not exceed the safe load of the slide nut, but no slide-nut value is printed in any acquired document.",
                           gaps=["slide nut safe load (M10)"]))
    E.append(_nr("structural_fixing_anchor_compatibility", fam,
                 "Outside the research scope (scope ends at the top of the rod). The data sheet explicitly excludes anchoring strength from the channel tables."))
    dims = [_cite(repo, f"{c}.geometry.section", repo.components[c].geometry_dimensions["section_width"]) for c in channels[:1]]
    dims += [_cite(repo, f"{r}.geometry.rod_diameter", repo.components[r].geometry_dimensions["rod_diameter"]) for r in rods[:1]]
    E.append(_entry("component_dimensions", fam, dims, "Channel overall section B x H x s is documented; slide nut, U washer and absorption piece have no printed dimensions; "
                    "the C-profile lip/flange geometry is not documented in text.",
                    gaps=["REQUIRED: slide nut dimensions", "REQUIRED: washer outline", "channel lip/flange geometry"]))
    arts, miss = _article_numbers(repo, [*channels[:3], *rods[:2], *(n.component_id for n in nuts[:1]), *(w.component_id for w in washers)], [])
    E.append(_entry("component_article_numbers", fam, arts, "Channels, M10 rods, M10 slide nut and U-washer articles are identified.", gaps=miss))
    fe = FamilyEvidence(family_id="B", description=fam, components=[*channels, *rods, *(n.component_id for n in nuts), *(w.component_id for w in washers),
                                                                   *(a.component_id for a in absorb)], entries=_finalise(E))
    if conflict:
        fe.get("support_member_capacity").gaps.append("EDITION CONFLICT: 2018 vs 2025 tables differ (rule walraven.support_member_capacity.rapidstrut.edition_conflict)")
    return fe


def _finalise(entries: list[EvidenceEntry]) -> list[EvidenceEntry]:
    """A field that needs a part nobody documents is NOT_DOCUMENTED, whatever else is cited ('weakest required part'); then order."""
    out = []
    for e in entries:
        if e.status in DOCUMENTED and any(g.startswith("REQUIRED:") for g in e.gaps):
            e = e.model_copy(update={"status": EvidenceStatus.NOT_DOCUMENTED})
        out.append(e)
    order = {f: i for i, (f, _) in enumerate(FIELDS)}
    return sorted(out, key=lambda e: order[e.field])


def to_markdown(m: EvidenceMatrix) -> str:
    L = ["# Evidence matrix - rectangular HVAC duct support (Walraven)", "",
         "Status vocabulary: DOCUMENTED_VERIFIED / DOCUMENTED_MACHINE_EXTRACTED / DOCUMENTED_UNVERIFIED / NOT_DOCUMENTED / NOT_REQUIRED_FOR_CURRENT_SCOPE.",
         "Nothing is DOCUMENTED_VERIFIED until a person records a decision in the verification log.", "",
         "Documents searched: " + ", ".join(m.documents_searched), ""]
    short = {"DOCUMENTED_VERIFIED": "VERIFIED", "DOCUMENTED_MACHINE_EXTRACTED": "MACHINE_EXTRACTED", "DOCUMENTED_UNVERIFIED": "UNVERIFIED",
             "NOT_DOCUMENTED": "**NOT_DOCUMENTED**", "NOT_REQUIRED_FOR_CURRENT_SCOPE": "not required (scope)"}
    L += ["| field | " + " | ".join(f"Family {f.family_id}" for f in m.families) + " |", "|---|" + "---|" * len(m.families)]
    for fld, desc in FIELDS:
        L.append(f"| {fld} | " + " | ".join(short[f.get(fld).status.value] for f in m.families) + " |")
    for f in m.families:
        L += ["", f"## {f.description}", "", "Components: " + ", ".join(f.components), ""]
        for e in f.entries:
            L.append(f"### {e.field} - {e.status.value}")
            L.append(e.summary)
            for c in e.citations[:6]:
                L.append(f"- cite: {c.subject} = {c.value} [{c.verification.value}] ({c.source})")
            if len(e.citations) > 6:
                L.append(f"- ... {len(e.citations) - 6} more citations in evidence_matrix.json")
            for g in e.gaps:
                L.append(f"- gap: {g}")
            if e.searched:
                L.append(f"- searched (negative finding): {len(e.searched)} acquired documents")
            L.append("")
    return "\n".join(L)
