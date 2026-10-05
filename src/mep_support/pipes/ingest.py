"""Build the Sprint 5.5 normalized data (pipe catalogue rows, pipe support rules) and their source manifests from the local documents."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from ..catalog.pipe_catalog import write_pipe_catalog
from .rules import write_rule_base

PSK_DOCS = [
    ("psk-standardisointi-psk-7304", "PSK 7304 (PSK Standardisointi product page; metadata only, tables not available)", "https://psk-standardisointi.fi/psk-7304-3/", "psk-psk-7304-3.html",
     "page lists the 2024 version (published 2024-09-30; correction in O.2); the standard's numerical tables are not publicly viewable"),
    ("psk-standardisointi-psk-73-series", "PSK 73 support standards published (PSK Standardisointi news page)", "https://psk-standardisointi.fi/psk-73-kannakointistandardeja-julkaistu/?lang=en", "psk-psk-73-kannakointistandardeja-julkaistu.html",
     "lists PSK 7304/7306/7307/7308/7310/7311 etc., 5th editions, news dated 2023-12-05"),
]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def update_standard_manifest(root: Path) -> None:
    mf = root / "data/standards/finland/manifest.json"
    docs = json.loads(mf.read_text(encoding="utf-8"))
    have = {d["document_id"] for d in docs}
    for did, title, url, fname, note in PSK_DOCS:
        if did in have:
            continue
        f = root / "data/standards/finland/documents" / fname
        docs.append({"document_id": did, "manufacturer_id": "finnish_guidance", "title": title, "document_type": "WEB_PAGE", "source_url": url, "retrieval_date": date.today().isoformat(), "version_date": note,
                     "local_filename": fname, "licence_status": "NOT_REDISTRIBUTABLE", "licence_note": "public web page, reference only, not committed", "sha256": _sha(f) if f.exists() else None,
                     "acquisition_status": "ACQUIRED" if f.exists() else "NOT_ACQUIRED", "notes": note, "source_authority": "ENGINEERING_STANDARD", "relevant_pages": None})
    mf.write_text(json.dumps(docs, indent=1, ensure_ascii=False), encoding="utf-8")


def build_all(root: Path) -> dict:
    update_standard_manifest(root)
    cat = write_pipe_catalog(root)
    rb = write_rule_base(root)
    return {"catalogue_rows": cat["extraction"]["rows"], "pipe_clamp_rows": cat["extraction"]["by_kind"].get("PIPE_CLAMP"), "rules": len(rb["rules"]), "thesis_table_rows": len(rb["thesis_table_rows"])}
