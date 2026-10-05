"""Evidence classes for every value that enters or leaves the Sprint 4 design. An assumption can never be tagged as source data."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator

from ..catalog.models import EngineeringSource, VerificationStatus


class Evidence(StrEnum):
    VERIFIED_SOURCE_DATA = "VERIFIED_SOURCE_DATA"  # printed in a source document AND confirmed by a human (verification log)
    UNVERIFIED_SOURCE_DATA = "UNVERIFIED_SOURCE_DATA"  # printed in / digitised from a source document, not human-verified
    ENGINEERING_GUIDANCE = "ENGINEERING_GUIDANCE"  # published guidance (may be secondary / superseded - the note says so)
    EXPERIMENTAL_ASSUMPTION = "EXPERIMENTAL_ASSUMPTION"  # chosen by the researcher for this demo; not from any source
    DERIVED_VALUE = "DERIVED_VALUE"  # computed deterministically from other tagged values or from the IFC geometry


SOURCE_CLASSES = {Evidence.VERIFIED_SOURCE_DATA, Evidence.UNVERIFIED_SOURCE_DATA, Evidence.ENGINEERING_GUIDANCE}


class Tagged(BaseModel):
    name: str
    value: Any
    unit: str | None = None
    evidence: Evidence
    source_document: str | None = None  # required for source/guidance classes, forbidden for assumptions and derived values
    source_page: int | None = None
    source_locator: str | None = None
    derived_from: list[str] = Field(default_factory=list)  # names of other tagged values (DERIVED_VALUE)
    note: str = ""

    @model_validator(mode="after")
    def _no_assumption_posing_as_source(self):
        if self.evidence in SOURCE_CLASSES and not self.source_document:
            raise ValueError(f"{self.name}: {self.evidence.value} requires a source document")
        if self.evidence in (Evidence.EXPERIMENTAL_ASSUMPTION, Evidence.DERIVED_VALUE) and self.source_document:
            raise ValueError(f"{self.name}: {self.evidence.value} must not cite a source document (cite it in 'note' as context only)")
        if self.evidence == Evidence.DERIVED_VALUE and not self.derived_from:
            raise ValueError(f"{self.name}: a derived value must list what it was derived from")
        return self


def from_source(name: str, value, unit: str | None, src: EngineeringSource, note: str = "", guidance: bool = False) -> Tagged:
    """Tag a value that carries an EngineeringSource. Only a human decision can make it VERIFIED_SOURCE_DATA."""
    verified = src.verification_status in (VerificationStatus.MANUAL_VERIFIED, VerificationStatus.MACHINE_EXTRACTED_VERIFIED)
    ev = Evidence.ENGINEERING_GUIDANCE if guidance else (Evidence.VERIFIED_SOURCE_DATA if verified else Evidence.UNVERIFIED_SOURCE_DATA)
    return Tagged(name=name, value=value, unit=unit, evidence=ev, source_document=src.document_id, source_page=src.page, source_locator=src.table or src.locator, note=note)


def assumption(name: str, value, unit: str | None, why: str) -> Tagged:
    return Tagged(name=name, value=value, unit=unit, evidence=Evidence.EXPERIMENTAL_ASSUMPTION, note=why)


def derived(name: str, value, unit: str | None, from_: list[str], note: str = "") -> Tagged:
    return Tagged(name=name, value=value, unit=unit, evidence=Evidence.DERIVED_VALUE, derived_from=from_, note=note)
