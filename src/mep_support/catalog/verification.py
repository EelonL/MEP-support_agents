"""Manual source-verification workflow (JSON, append-only, no UI).

A researcher compares an extracted value with the manufacturer document and records one decision:

VERIFIED   the extracted value matches the document
REJECTED   the extracted value is wrong and no replacement is given (the value is then treated as not documented)
CORRECTED  the extracted value was wrong; the researcher supplies the right one (the original is always retained)

The decision log is a hash chain: every entry stores the hash of the previous one, so editing or deleting history is
detected. The normalized data files are never modified; ``apply_verification`` returns an in-memory overlay in which
sources carry MANUAL_VERIFIED / REJECTED and corrected values keep ``original_value``.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from .models import Cited, EngineeringSource, ManufacturerRule, RuleType, VerificationStatus
from .repository import CatalogRepository


class Decision(StrEnum):
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    CORRECTED = "CORRECTED"


class ItemKind(StrEnum):
    SCALAR = "SCALAR"
    TABLE = "TABLE"


class VerificationItem(BaseModel):
    item_id: str
    manufacturer: str
    document_id: str
    document_title: str | None = None
    page: int | None = None
    table: str | None = None
    locator: str | None = None
    subject: str
    extracted_value: str  # scalar value, or a table digest for TABLE items
    unit: str | None = None
    kind: ItemKind = ItemKind.SCALAR
    current_status: VerificationStatus
    n_cells: int | None = None  # TABLE items


class DecisionEntry(BaseModel):
    seq: int
    item_id: str
    decision: Decision
    verifier: str
    timestamp: str
    note: str = ""
    corrected_value: str | None = None  # CORRECTED scalar
    corrected_cells: dict[str, float | None] | None = None  # CORRECTED table: "B,H" or "profile,span" -> value
    prev_hash: str
    entry_hash: str = ""


def _hash(prev: str, payload: dict) -> str:
    return hashlib.sha256((prev + json.dumps(payload, sort_keys=True, ensure_ascii=False)).encode("utf-8")).hexdigest()


def _item_id(s: EngineeringSource, subject: str) -> str:
    raw = f"{s.manufacturer_id}|{s.document_id}|{s.page}|{s.table}|{s.locator}|{subject}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------------------------- enumeration
def iter_items(repo: CatalogRepository):
    """Yield (VerificationItem, target) where target is the Cited/EngineeringSource/rule the item refers to."""
    seen: set[str] = set()

    def doc_title(s):
        d = repo.documents.get(s.document_id)
        return d.title if d else None

    def make(s: EngineeringSource, subject, value, unit=None, kind=ItemKind.SCALAR, n_cells=None):
        iid = _item_id(s, subject)
        if iid in seen:
            return None
        seen.add(iid)
        return VerificationItem(item_id=iid, manufacturer=s.manufacturer_id, document_id=s.document_id, document_title=doc_title(s),
                                page=s.page, table=s.table, locator=s.locator, subject=subject, extracted_value=str(value), unit=unit,
                                kind=kind, current_status=s.verification_status, n_cells=n_cells)

    for p in repo.products.values():
        for k, c in p.component.properties.items():
            if k in ("max_allowed_load_fa_z", "thread", "pop_rivet_hole_diameter", "type"):
                it = make(c.source, f"{p.product_id}.{k}", c.value, c.unit)
                if it:
                    yield it, c
        for k, g in p.component.geometry_dimensions.items():
            it = make(g.source, f"{p.product_id}.geometry.{k}", g.value, g.unit)
            if it:
                yield it, g
    for cid, comp in sorted(repo.components.items()):
        if comp.component_id in repo.products:
            continue
        for k, c in comp.properties.items():
            if isinstance(c.value, (int, float)) or k in ("thread", "strength_class", "section_b_h_s_mm", "load_table_column", "documented_use", "standard"):
                it = make(c.source, f"{cid}.{k}", c.value, c.unit)
                if it:
                    yield it, c
        for k, g in comp.geometry_dimensions.items():
            it = make(g.source, f"{cid}.geometry.{k}", g.value, g.unit)
            if it:
                yield it, g
    for r in repo.rules:
        if r.table and "cells" in r.table and r.table.get("kind") != "edition_comparison":
            digest = hashlib.sha256(json.dumps(r.table["cells"], sort_keys=True).encode()).hexdigest()[:16]
            it = make(r.engineering_source, f"rule:{r.rule_id}", f"table digest {digest}", r.unit, ItemKind.TABLE, len(r.table["cells"]))
            if it:
                yield it, r
        elif r.value is not None and r.rule_type != RuleType.MAX_ALLOWED_LOAD:  # Fa,z is verified through the product property
            it = make(r.engineering_source, f"rule:{r.rule_id}", r.value, r.unit)
            if it:
                yield it, r
        if r.table and "calculation_basis" in r.table:
            for k, v in r.table["calculation_basis"].items():
                if k in ("overall_safety_factor", "kg_to_n", "deflection_limit"):
                    it = make(r.engineering_source, f"basis:{r.rule_id}.{k}", v)
                    if it:
                        yield it, (r, k)


def build_queue(repo: CatalogRepository) -> list[VerificationItem]:
    return [it for it, _ in iter_items(repo)]


# --------------------------------------------------------------------------------------------- decision log
class VerificationLog:
    GENESIS = "0" * 64

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def entries(self) -> list[DecisionEntry]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        es = [DecisionEntry.model_validate(e) for e in raw["entries"]]
        self._check_chain(es)
        return es

    @classmethod
    def _check_chain(cls, es: list[DecisionEntry]) -> None:
        prev = cls.GENESIS
        for i, e in enumerate(es, 1):
            payload = e.model_dump(mode="json", exclude={"entry_hash"})
            if e.seq != i or e.prev_hash != prev or e.entry_hash != _hash(prev, payload):
                raise ValueError(f"verification log was altered at entry {i} (history is append-only)")
            prev = e.entry_hash

    def record(self, item_id: str, decision: Decision, verifier: str, note: str = "", corrected_value: str | None = None,
               corrected_cells: dict | None = None, timestamp: str | None = None) -> DecisionEntry:
        if decision == Decision.CORRECTED and corrected_value is None and not corrected_cells:
            raise ValueError("CORRECTED needs corrected_value (scalar) or corrected_cells (table)")
        if decision != Decision.CORRECTED and (corrected_value is not None or corrected_cells):
            raise ValueError("only CORRECTED may carry a corrected value")
        if not verifier:
            raise ValueError("a verifier name is required")
        es = self.entries()
        prev = es[-1].entry_hash if es else self.GENESIS
        e = DecisionEntry(seq=len(es) + 1, item_id=item_id, decision=decision, verifier=verifier, note=note,
                          timestamp=timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          corrected_value=corrected_value, corrected_cells=corrected_cells, prev_hash=prev)
        e.entry_hash = _hash(prev, e.model_dump(mode="json", exclude={"entry_hash"}))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"schema": 1, "entries": [x.model_dump(mode="json") for x in [*es, e]]}, indent=1,
                                        ensure_ascii=False), encoding="utf-8")
        return e

    def history(self, item_id: str) -> list[DecisionEntry]:
        return [e for e in self.entries() if e.item_id == item_id]

    def latest(self) -> dict[str, DecisionEntry]:
        out: dict[str, DecisionEntry] = {}
        for e in self.entries():
            out[e.item_id] = e
        return out


# --------------------------------------------------------------------------------------------- overlay
def apply_verification(repo: CatalogRepository, log: VerificationLog) -> CatalogRepository:
    """Return a deep copy of ``repo`` with human decisions applied. The original objects and files are untouched."""
    latest = log.latest()
    ov = copy.deepcopy(repo)
    for item, target in iter_items(ov):
        e = latest.get(item.item_id)
        if e is None:
            continue
        src: EngineeringSource = target.engineering_source if isinstance(target, ManufacturerRule) else (
            target[0].engineering_source if isinstance(target, tuple) else target.source)
        src.verification_note = e.note
        src.verification_ref = f"{e.seq}:{e.entry_hash[:12]}"
        if e.decision == Decision.VERIFIED:
            src.verification_status = VerificationStatus.MANUAL_VERIFIED
        elif e.decision == Decision.REJECTED:
            src.verification_status = VerificationStatus.REJECTED
        else:  # CORRECTED
            src.verification_status = VerificationStatus.MANUAL_VERIFIED
            if item.kind == ItemKind.TABLE and isinstance(target, ManufacturerRule):
                src.original_value = item.extracted_value
                applied = []
                for c in target.table["cells"]:
                    key = f"{c.get('B_mm', c.get('profile'))},{c.get('H_mm', c.get('span_mm'))}"
                    if key in (e.corrected_cells or {}):
                        field = "kg_per_m" if "kg_per_m" in c else "allowed_load_n"
                        applied.append({"key": key, "original": c[field], "corrected": e.corrected_cells[key]})
                        c[field] = e.corrected_cells[key]
                target.table["corrected_cells"] = applied
            elif isinstance(target, tuple):
                r, k = target
                src.original_value = str(r.table["calculation_basis"][k])
                r.table["calculation_basis"][k] = _coerce(e.corrected_value, r.table["calculation_basis"][k])
            elif isinstance(target, ManufacturerRule):
                src.original_value = str(target.value)
                target.value = float(e.corrected_value)
            else:
                src.original_value = str(target.value)
                target.value = _coerce(e.corrected_value, target.value)
    # Fa,z lives in three places (component property, product, rule); the verified property is the single truth
    for p in ov.products.values():
        c = p.component.properties.get("max_allowed_load_fa_z")
        if c is not None:
            p.max_allowed_load_n = c
            for r in ov.rules:
                if r.rule_type == RuleType.MAX_ALLOWED_LOAD and p.product_id in r.product_ids:
                    r.value, r.engineering_source = c.value, c.source
    return ov


def _coerce(text, like):
    if isinstance(like, bool):
        return text.lower() in ("1", "true", "yes")
    if isinstance(like, (int, float)):
        return float(text)
    return text
