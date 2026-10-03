"""ENGINEERING_STANDARD source class - DESIGNED, NOT ACTIVE (Sprint 3.5).

Purpose: a later experiment may take MEP support spacing from a recognised engineering standard while product capacity stays
manufacturer-driven, so that "manufacturer-only" and "manufacturer-product + engineering-standard rules" can be compared.

Guard rails now:
* ``STANDARD_SOURCES_ACTIVE`` is False. Nothing consults standard rules; ``activate_standard_rules`` refuses to run.
* ``ExternalSpacingRule`` has no numeric spacing value populated anywhere in the repository (a test enforces this).
* A ``ManufacturerRule`` cannot carry an ENGINEERING_STANDARD source (validation in models.py), so a standard value can never be
  mistaken for a manufacturer value.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .models import EngineeringSourceType, QuantityKind

STANDARD_SOURCES_ACTIVE = False


class SpacingBasis(StrEnum):
    MANUFACTURER_ONLY = "MANUFACTURER_ONLY"
    MANUFACTURER_PRODUCT_PLUS_ENGINEERING_STANDARD = "MANUFACTURER_PRODUCT_PLUS_ENGINEERING_STANDARD"


class StandardSource(BaseModel):
    type: EngineeringSourceType = EngineeringSourceType.ENGINEERING_STANDARD
    standard_id: str  # chosen by the researcher in the future experiment
    edition: str
    clause_or_table: str
    jurisdiction: str | None = None
    obtained_from: str | None = None  # how the researcher obtained the text (standards are usually licensed)
    verification_status: str = "UNKNOWN"


class ExternalSpacingRule(BaseModel):
    """Placeholder shape for a future standard-derived MEP_SUPPORT_SPACING rule. Not populated in this repository."""

    rule_id: str
    quantity: QuantityKind = QuantityKind.MEP_SUPPORT_SPACING
    standard: StandardSource
    value_mm: float | None = None
    applicability: str = ""
    status: str = "DESIGN_ONLY"
    notes: list[str] = Field(default_factory=list)


def external_spacing_rules() -> list[ExternalSpacingRule]:
    """Always empty while the source class is inactive."""
    return []


def activate_standard_rules() -> None:
    raise RuntimeError("ENGINEERING_STANDARD sources are designed but intentionally not active in Sprint 3.5; "
                       "activation is a future, explicitly documented research decision")
