"""Deterministic tool interfaces for the future agent (no LLM involved).

Every function returns a typed pydantic model; prose appears only in ``note``/``detail`` fields that accompany the
structured result. Missing manufacturer data is returned as explicit gaps, never filled in.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .applicability import (
    ApplicabilityResult,
    ApplicabilityStatus,
    DuctDescriptor,
    MassLookup,
    evaluate_applicability,
    lookup_duct_mass,
)
from .geometry import CallerParameter, GeometryResolution, GeometryResolver
from .models import (
    AssemblyRelation,
    Cited,
    EngineeringSource,
    GeometrySource,
    ManufacturerRule,
    ProductAssembly,
    ProductComponent,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from .repository import CatalogRepository


# ------------------------------------------------------------------------------------------------ result models
class ProductSearchResult(BaseModel):
    duct_uid: str
    results: list[ApplicabilityResult]
    candidate_families: list[str]  # families with at least one non-rejected product
    note: str = ""


class RuleQueryResult(BaseModel):
    rules: list[ManufacturerRule]
    documented: list[str]  # rule_ids with values
    gaps: list[str]  # rule_ids recorded as NOT_DOCUMENTED


class ComponentsResult(BaseModel):
    product_id: str
    found: bool
    assembly: ProductAssembly | None = None
    components: list[ProductComponent] = Field(default_factory=list)
    relations: list[AssemblyRelation] = Field(default_factory=list)
    undocumented: list[str] = Field(default_factory=list)


class ProvenanceItem(BaseModel):
    subject: str  # e.g. "4125001.max_allowed_load_fa_z"
    value: str
    source: EngineeringSource
    document_title: str | None = None
    document_url: str | None = None
    document_acquisition: str | None = None
    licence_status: str | None = None


class ProvenanceReport(BaseModel):
    product_id: str
    found: bool
    engineering: list[ProvenanceItem] = Field(default_factory=list)
    engineering_unverified: list[str] = Field(default_factory=list)  # subjects whose status is not (MANUAL|..._VERIFIED)
    geometry: GeometrySource | None = None  # kept separate from engineering provenance
    geometry_resolution: GeometryResolution | None = None


class DuctManufacturerReport(BaseModel):
    duct: DuctDescriptor
    search: ProductSearchResult
    rules: RuleQueryResult
    mass: MassLookup
    components: list[ComponentsResult]


# ------------------------------------------------------------------------------------------------ tools
def find_applicable_products(repo: CatalogRepository, duct: DuctDescriptor) -> ProductSearchResult:
    results = [evaluate_applicability(p, duct) for p in repo.products.values()]
    fams = sorted({r.product_family for r in results if r.product_family
                   and r.status not in (ApplicabilityStatus.NOT_APPLICABLE, ApplicabilityStatus.PRODUCT_NOT_FOUND)})
    note = ""
    if duct.domain != "DUCT":
        note = "element is not identified as a duct; no duct product can apply"
    return ProductSearchResult(duct_uid=duct.element_uid, results=results, candidate_families=fams, note=note)


def get_manufacturer_rules(repo: CatalogRepository, rule_type: RuleType | None = None,
                           product_id: str | None = None) -> RuleQueryResult:
    rules = repo.rules_for(rule_type, product_id)
    return RuleQueryResult(rules=rules, documented=[r.rule_id for r in rules if r.status == RuleStatus.DOCUMENTED],
                           gaps=[r.rule_id for r in rules if r.status == RuleStatus.NOT_DOCUMENTED])


def validate_product_applicability(repo: CatalogRepository, product_id: str, duct: DuctDescriptor) -> ApplicabilityResult:
    p = repo.products.get(product_id)
    if p is None:
        return ApplicabilityResult(product_id=product_id, status=ApplicabilityStatus.PRODUCT_NOT_FOUND,
                                   missing_manufacturer_data=[f"article {product_id} is not in the {repo.manufacturer_id} catalogue"])
    return evaluate_applicability(p, duct)


def get_product_components(repo: CatalogRepository, product_id: str) -> ComponentsResult:
    if product_id not in repo.components:
        return ComponentsResult(product_id=product_id, found=False)
    asm = repo.assembly_for(product_id)
    if asm is None:
        return ComponentsResult(product_id=product_id, found=True, components=[repo.components[product_id]])
    rels = [r for r in asm.relations if product_id in (r.parent_id, r.child_id)]
    ids = {product_id} | {r.parent_id for r in rels} | {r.child_id for r in rels}
    return ComponentsResult(product_id=product_id, found=True, assembly=asm,
                            components=[c for c in asm.components if c.component_id in ids], relations=rels,
                            undocumented=asm.undocumented)


def get_product_geometry(repo: CatalogRepository, component_id: str,
                         caller_params: list[CallerParameter] | None = None) -> GeometryResolution | None:
    comp = repo.components.get(component_id)
    if comp is None:
        return None
    return GeometryResolver(repo.dir / "geometry").resolve(comp, caller_params)


def explain_product_provenance(repo: CatalogRepository, product_id: str,
                               caller_params: list[CallerParameter] | None = None) -> ProvenanceReport:
    comp = repo.components.get(product_id)
    if comp is None:
        return ProvenanceReport(product_id=product_id, found=False)
    items: list[ProvenanceItem] = []

    def add(subject: str, value, src: EngineeringSource):
        doc = repo.documents.get(src.document_id)
        items.append(ProvenanceItem(
            subject=subject, value=str(value), source=src, document_title=doc.title if doc else None,
            document_url=doc.source_url if doc else None, document_acquisition=doc.acquisition_status if doc else None,
            licence_status=doc.licence_status.value if doc else None))

    for k, c in comp.properties.items():
        add(f"{product_id}.{k}", f"{c.value} {c.unit or ''}".strip(), c.source)
    for k, g in comp.geometry_dimensions.items():
        add(f"{product_id}.geometry.{k}", f"{g.value} {g.unit}", g.source)
    p = repo.products.get(product_id)
    if p:
        for i, s in enumerate(p.applicability.documented_statements):
            add(f"{product_id}.applicability.statement[{i}]", s.value, s.source)
    for r in repo.rules_for(product_id=product_id):
        add(f"rule:{r.rule_id}", r.value if r.value is not None else r.status.value, r.engineering_source)
    ok = {VerificationStatus.MANUAL_VERIFIED, VerificationStatus.MACHINE_EXTRACTED_VERIFIED}
    unverified = [i.subject for i in items if i.source.verification_status not in ok]
    res = get_product_geometry(repo, product_id, caller_params)
    return ProvenanceReport(product_id=product_id, found=True, engineering=items, engineering_unverified=unverified,
                            geometry=res.chosen.geometry_source if res and res.chosen else None, geometry_resolution=res)


def build_duct_report(repo: CatalogRepository, duct: DuctDescriptor) -> DuctManufacturerReport:
    search = find_applicable_products(repo, duct)
    rules = get_manufacturer_rules(repo)
    mass = lookup_duct_mass(repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH),
                            duct.width_mm.value if duct.width_mm else None, duct.height_mm.value if duct.height_mm else None)
    cands = [r.product_id for r in search.results
             if r.status in (ApplicabilityStatus.CANDIDATE_CONDITIONS_UNDOCUMENTED, ApplicabilityStatus.APPLICABLE_DOCUMENTED)]
    return DuctManufacturerReport(duct=duct, search=search, rules=rules, mass=mass,
                                  components=[get_product_components(repo, pid) for pid in cands])
