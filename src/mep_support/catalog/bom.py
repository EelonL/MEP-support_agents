"""Assembly bill of materials with per-line provenance (Sprint 3.5).

A line is either a manufacturer article (cited) or an explicit UNRESOLVED placeholder. Quantities are never defaulted: a quantity
is present only if a manufacturer document states it; otherwise it is ``None`` with the reason. Components are not added because
supports "normally" contain them.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .evidence import EvidenceMatrix
from .geometry import CallerParameter, GeometryResolver
from .models import EngineeringSource, ProductComponent
from .repository import CatalogRepository


class LineStatus(StrEnum):
    ARTICLE_CANDIDATES = "ARTICLE_CANDIDATES"  # documented article(s); which one is a selection not made here
    UNRESOLVED_PLACEHOLDER = "UNRESOLVED_PLACEHOLDER"  # needed part with no documented article
    OUT_OF_SCOPE = "OUT_OF_SCOPE"  # scope boundary (e.g. structural anchor)


class BomLine(BaseModel):
    role: str
    status: LineStatus
    article_candidates: list[str] = Field(default_factory=list)
    engineering_sources: dict[str, EngineeringSource] = Field(default_factory=dict)  # article -> source of the article reference
    quantity: float | None = None
    quantity_reason: str = "quantity not documented by the manufacturer; not defaulted"
    geometry_source: dict[str, str | None] = Field(default_factory=dict)  # article -> resolvable geometry source type (None = none)
    geometry_note: str = ""
    why_unresolved: str = ""
    why_included: str = ""


class AssemblyBom(BaseModel):
    family_id: str
    family: str
    duct_element_uid: str | None
    lines: list[BomLine]
    complete: bool  # True only if there is no placeholder
    unresolved_roles: list[str]
    evidence_note: str


def _geo(repo: CatalogRepository, ids: list[str], length_mm: float | None) -> dict[str, str | None]:
    out = {}
    res = GeometryResolver(repo.dir / "geometry")
    for i in ids:
        comp = repo.components[i]
        caller = [CallerParameter(name="length", value=length_mm, reason="BOM geometry probe only; not a design length")] if length_mm else []
        r = res.resolve(comp, caller)
        out[i] = r.chosen_source.value if r.chosen_source else None
    return out


def _first_src(comp: ProductComponent) -> EngineeringSource:
    p = next(iter(comp.properties.values()), None) or next(iter(comp.geometry_dimensions.values()))
    return p.source


def _line(repo, role, ids, why, length_mm=None) -> BomLine:
    return BomLine(role=role, status=LineStatus.ARTICLE_CANDIDATES, article_candidates=ids, why_included=why,
                   engineering_sources={i: _first_src(repo.components[i]) for i in ids}, geometry_source=_geo(repo, ids, length_mm),
                   geometry_note="geometry source is what the resolver can provide with a probe length for linear parts")


def build_bom(repo: CatalogRepository, matrix: EvidenceMatrix, family_id: str, duct_uid: str | None = None) -> AssemblyBom:
    fam = next(f for f in matrix.families if f.family_id == family_id)
    lines: list[BomLine] = []
    if family_id == "A":
        brackets = [p.product_id for p in repo.products.values()]
        rods = sorted(c.component_id for c in repo.components.values() if c.kind == "THREADED_ROD" and c.component_id.startswith("6303")
                      and c.properties["thread"].value == "M10")
        lines.append(_line(repo, "duct attachment: support bracket", brackets, "documented 'for fixing of rectangular air ducts'"))
        lines.append(_line(repo, "suspension: M10 threaded rod", rods, "bracket thread M10 (designation match)", 1000.0))
        lines.append(BomLine(role="duct attachment: pop rivets", status=LineStatus.UNRESOLVED_PLACEHOLDER,
                             why_unresolved="the datasheet documents a 4.5 mm hole for a pop-rivet connection but no rivet article, material or count",
                             why_included="needed to attach the bracket to the duct (hole documented)"))
    else:
        ch = sorted(c.component_id for c in repo.components.values() if c.product_family == "BIS RapidStrut Fixing Rail")
        rods = sorted(c.component_id for c in repo.components.values() if c.kind == "THREADED_ROD" and c.component_id.startswith("6303")
                      and c.properties["thread"].value == "M10")
        nuts = sorted(c.component_id for c in repo.components.values() if c.kind == "SLIDE_NUT")
        wash = sorted(c.component_id for c in repo.components.values() if c.kind == "WASHER")
        absorb = sorted(c.component_id for c in repo.components.values() if c.kind == "ABSORPTION_PIECE")
        lines.append(_line(repo, "carrying member: RapidStrut channel", ch, "channel load tables document its capacity", 1000.0))
        lines.append(_line(repo, "suspension: M10 threaded rod", rods, "M10 rod with the documented rubber absorption piece / M10 slide nut", 1000.0))
        lines.append(_line(repo, "connection: M10 slide nut", nuts, "documented M10 slide nut; its safe load is NOT printed"))
        lines.append(_line(repo, "connection: U-shaped washer", wash, "data sheet recommends U-formed washers on the open side when hanging from the ceiling"))
        lines.append(_line(repo, "noise insulation: rubber absorption piece (optional)", absorb,
                           "documented for rails in combination with M10 threaded rod; whether it is wanted is a design choice"))
        lines.append(BomLine(role="duct attachment to the channel", status=LineStatus.UNRESOLVED_PLACEHOLDER,
                             why_unresolved="no acquired document describes how a rectangular duct is attached to or rests on a RapidStrut channel",
                             why_included="a duct must be carried by the channel"))
    lines.append(BomLine(role="structural anchor / building fixing", status=LineStatus.OUT_OF_SCOPE,
                         why_included="scope ends at the top of the rod; no anchor is selected or asserted (see ENGINEERED_FIXING_HOST)",
                         quantity_reason="outside the current research scope"))
    unresolved = [ln.role for ln in lines if ln.status == LineStatus.UNRESOLVED_PLACEHOLDER]
    return AssemblyBom(family_id=family_id, family=fam.description, duct_element_uid=duct_uid, lines=lines, complete=not unresolved,
                       unresolved_roles=unresolved,
                       evidence_note="No quantity is documented for any line; quantities are None by design. Article candidates are not a selection.")
