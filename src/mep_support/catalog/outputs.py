"""Write the Sprint 3 research log files (outputs/manufacturer_sprint3/)."""

from __future__ import annotations

import json
from pathlib import Path

from .demo import RAIL_EXAMPLE, STOCK_ROD_EXAMPLE, run_demo
from .geometry import GeometryResolver
from .models import ProductGeometry
from .repository import CatalogRepository


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def geometry_inventory(repo: CatalogRepository) -> list[dict]:
    out, resolver = [], GeometryResolver(repo.dir / "geometry")
    for cid, comp in sorted(repo.components.items()):
        caller = [STOCK_ROD_EXAMPLE] if comp.kind == "THREADED_ROD" else [RAIL_EXAMPLE]
        res = resolver.resolve(comp, caller)
        d = res.model_dump(mode="json")
        if d["chosen"]:
            d["chosen"]["n_vertices"] = len(d["chosen"].pop("vertices_mm"))
            d["chosen"]["n_faces"] = len(d["chosen"].pop("faces"))
        d["caller_parameters_used"] = [c.model_dump() for c in caller]
        d["name"] = comp.name
        out.append(d)
    return out


def write_outputs(repo: CatalogRepository, elements, out: Path, per_case: int = 2) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    inv = []
    for doc in repo.documents.values():
        e = doc.model_dump(mode="json")
        e["held_locally"] = bool(doc.local_filename and (repo.dir / "documents" / doc.local_filename).exists())
        inv.append(e)
    _dump(out / "source_inventory.json", inv)
    _dump(out / "normalized_rules.json", [r.model_dump(mode="json") for r in repo.rules])
    _dump(out / "normalized_products.json", {
        "products": [p.model_dump(mode="json") for p in repo.products.values()],
        "components": [c.model_dump(mode="json") for c in repo.components.values()],
        "assemblies": [a.model_dump(mode="json") for a in repo.assemblies]})
    gi = geometry_inventory(repo)
    _dump(out / "geometry_inventory.json", gi)
    answers = run_demo(repo, elements, out, per_case)

    geoms: list[ProductGeometry] = []
    names: dict[str, str] = {}
    resolver = GeometryResolver(repo.dir / "geometry")
    for cid, caller in (("4125001", []), ("4125003", []), ("6303010", [STOCK_ROD_EXAMPLE]), ("6502210", [RAIL_EXAMPLE])):
        res = resolver.resolve(repo.components[cid], caller)
        if res.chosen:
            geoms.append(res.chosen)
            names[cid] = repo.components[cid].name
    from ..export.product_view import write_product_html

    write_product_html(geoms, names, out / "geometry_qa.html")
    return {"answers": len(answers), "geometries": [g.component_id for g in geoms]}
