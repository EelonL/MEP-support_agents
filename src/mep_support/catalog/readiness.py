"""Deterministic Sprint 4 readiness gate."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .evidence import DOCUMENTED, REQUIRED_FOR_ASSEMBLY, EvidenceMatrix, EvidenceStatus, FamilyEvidence


class Readiness(StrEnum):
    READY_MANUFACTURER_ONLY = "READY_MANUFACTURER_ONLY"
    READY_WITH_EXTERNAL_SPACING_RULE = "READY_WITH_EXTERNAL_SPACING_RULE"
    NOT_READY = "NOT_READY"


_RANK = {Readiness.NOT_READY: 0, Readiness.READY_WITH_EXTERNAL_SPACING_RULE: 1, Readiness.READY_MANUFACTURER_ONLY: 2}


class FamilyReadiness(BaseModel):
    family_id: str
    readiness: Readiness
    spacing_documented_by_manufacturer: bool
    assembly_evidence_sufficient: bool
    missing_assembly_fields: list[str]
    missing_spacing: bool
    verification_blockers: list[str] = Field(default_factory=list)  # required fields documented but not human-verified
    explanation: str


class ReadinessGate(BaseModel):
    classification: Readiness
    best_family: str | None
    families: list[FamilyReadiness]
    explanation: str


def classify_family(f: FamilyEvidence) -> FamilyReadiness:
    """READY_MANUFACTURER_ONLY needs documented spacing AND a documented assembly; a documented assembly with undocumented
    spacing is READY_WITH_EXTERNAL_SPACING_RULE; anything else is NOT_READY. 'Documented' includes machine-extracted values; the
    ones not yet human-verified are listed as verification blockers."""
    missing = [fld for fld in REQUIRED_FOR_ASSEMBLY if f.get(fld).status not in DOCUMENTED]
    spacing_ok = f.get("mep_support_spacing").status in DOCUMENTED
    assembly_ok = not missing
    if assembly_ok and spacing_ok:
        r = Readiness.READY_MANUFACTURER_ONLY
    elif assembly_ok:
        r = Readiness.READY_WITH_EXTERNAL_SPACING_RULE
    else:
        r = Readiness.NOT_READY
    blockers = [fld for fld in REQUIRED_FOR_ASSEMBLY if f.get(fld).status != EvidenceStatus.DOCUMENTED_VERIFIED and fld not in missing]
    parts = []
    if missing:
        parts.append("missing assembly evidence: " + ", ".join(missing))
    if not spacing_ok:
        parts.append("MEP_SUPPORT_SPACING not documented by the manufacturer")
    return FamilyReadiness(family_id=f.family_id, readiness=r, spacing_documented_by_manufacturer=spacing_ok,
                           assembly_evidence_sufficient=assembly_ok, missing_assembly_fields=missing, missing_spacing=not spacing_ok,
                           verification_blockers=blockers, explanation="; ".join(parts) or "all required evidence documented")


def classify_readiness(m: EvidenceMatrix) -> ReadinessGate:
    fams = [classify_family(f) for f in m.families]
    best = max(fams, key=lambda x: (_RANK[x.readiness], -len(x.missing_assembly_fields)))
    return ReadinessGate(classification=best.readiness, best_family=best.family_id, families=fams,
                         explanation=f"best family {best.family_id}: {best.explanation}")
