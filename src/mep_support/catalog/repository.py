"""Read-only access to a manufacturer's normalized data, with provenance integrity checks."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from .models import (
    Cited,
    EngineeringSource,
    Manufacturer,
    ManufacturerDocument,
    ManufacturerProduct,
    ManufacturerRule,
    ProductAssembly,
    ProductComponent,
    RuleType,
)


class IntegrityProblem(BaseModel):
    where: str
    problem: str


class CatalogRepository:
    def __init__(self, root: Path | str, manufacturer_id: str):
        self.root = Path(root)
        self.manufacturer_id = manufacturer_id
        d = self.root / "data" / "manufacturers" / manufacturer_id
        self.dir = d
        n = d / "normalized"
        self.manufacturer = Manufacturer.model_validate_json((n / "manufacturer.json").read_text(encoding="utf-8"))
        self.documents: dict[str, ManufacturerDocument] = {
            m["document_id"]: ManufacturerDocument.model_validate(m)
            for m in json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        }
        self.products: dict[str, ManufacturerProduct] = {
            p["product_id"]: ManufacturerProduct.model_validate(p)
            for p in json.loads((n / "products.json").read_text(encoding="utf-8"))
        }
        self.components: dict[str, ProductComponent] = {
            c["component_id"]: ProductComponent.model_validate(c)
            for c in json.loads((n / "components.json").read_text(encoding="utf-8"))
        }
        for p in self.products.values():
            self.components.setdefault(p.component.component_id, p.component)
        self.rules: list[ManufacturerRule] = [
            ManufacturerRule.model_validate(r) for r in json.loads((n / "rules.json").read_text(encoding="utf-8"))
        ]
        self.assemblies: list[ProductAssembly] = [
            ProductAssembly.model_validate(a) for a in json.loads((n / "assemblies.json").read_text(encoding="utf-8"))
        ]
        for a in self.assemblies:
            for c in a.components:
                self.components.setdefault(c.component_id, c)

    # -- queries ------------------------------------------------------------------------------
    def rules_for(self, rule_type: RuleType | None = None, product_id: str | None = None) -> list[ManufacturerRule]:
        return [r for r in self.rules
                if (rule_type is None or r.rule_type == rule_type)
                and (product_id is None or not r.product_ids or product_id in r.product_ids)]

    def assembly_for(self, product_id: str) -> ProductAssembly | None:
        for a in self.assemblies:
            if any(c.component_id == product_id for c in a.components):
                return a
        return None

    # -- integrity -----------------------------------------------------------------------------
    def iter_sources(self):
        """Every EngineeringSource reachable from the catalogue, with a path for error messages."""
        def from_cited(path: str, c):
            if isinstance(c, Cited):
                yield path, c.source

        def from_app(path, app):
            for f in ("mep_domain", "duct_shape", "width_range_mm", "height_range_mm", "diameter_range_mm", "orientation"):
                yield from from_cited(f"{path}.{f}", getattr(app, f))
            for i, s in enumerate(app.documented_statements):
                yield from from_cited(f"{path}.statement[{i}]", s)

        for p in self.products.values():
            yield from from_app(f"product {p.product_id}.applicability", p.applicability)
            yield from from_cited(f"product {p.product_id}.fa_z", p.max_allowed_load_n)
        for cid, c in self.components.items():
            for k, v in c.properties.items():
                yield from from_cited(f"component {cid}.{k}", v)
            for k, g in c.geometry_dimensions.items():
                yield f"component {cid}.geometry.{k}", g.source
        for r in self.rules:
            yield f"rule {r.rule_id}", r.engineering_source
            yield from from_app(f"rule {r.rule_id}.applicability", r.applicability)
        for a in self.assemblies:
            for rel in a.relations:
                if rel.relation_source:
                    yield f"assembly {a.assembly_id}.relation {rel.parent_id}->{rel.child_id}", rel.relation_source
                yield from from_cited(f"assembly {a.assembly_id}.quantity", rel.quantity)

    def check_integrity(self) -> list[IntegrityProblem]:
        problems = []
        for where, s in self.iter_sources():
            if s.manufacturer_id != self.manufacturer_id:
                problems.append(IntegrityProblem(where=where, problem=f"foreign manufacturer {s.manufacturer_id}"))
            if s.document_id not in self.documents:
                problems.append(IntegrityProblem(where=where, problem=f"document {s.document_id} not in manifest"))
        for doc in self.documents.values():
            if doc.local_filename:
                f = self.dir / "documents" / doc.local_filename
                if f.exists():
                    import hashlib

                    if hashlib.sha256(f.read_bytes()).hexdigest() != doc.sha256:
                        problems.append(IntegrityProblem(where=f"document {doc.document_id}", problem="checksum differs from manifest"))
        return problems

    def source_summary(self, s: EngineeringSource) -> str:
        doc = self.documents.get(s.document_id)
        title = doc.title if doc else s.document_id
        bits = [title]
        if s.page:
            bits.append(f"p.{s.page}")
        if s.table:
            bits.append(s.table)
        return ", ".join(bits)
