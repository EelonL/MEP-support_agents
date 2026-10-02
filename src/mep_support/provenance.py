"""Provenance tracking for every important value.

Every derived quantity in this project carries one of five provenance tags so a
reader (or a later validation step) can tell *where a number came from*:

IFC         read verbatim from the IFC file (unit-converted only)
CATALOG     read from a product catalogue            (not used before Sprint 3+)
RULE        produced by a documented engineering rule (not used before Sprint 3+)
DERIVED     computed deterministically from other values (geometry, arithmetic)
ASSUMPTION  a stated assumption that is not backed by data

A missing value stays missing (``None``); it is never replaced by an invented one.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Provenance(StrEnum):
    IFC = "IFC"
    CATALOG = "CATALOG"
    RULE = "RULE"
    DERIVED = "DERIVED"
    ASSUMPTION = "ASSUMPTION"


class Sourced(BaseModel, Generic[T]):
    """A value together with its provenance and a human-readable origin."""

    value: T
    provenance: Provenance
    origin: str  # e.g. "Pset_PipeSegmentTypeCommon.NominalDiameter" or "mesh PCA axis fit"
    unit: str | None = None  # unit of ``value`` after conversion, e.g. "m"


Vec3 = tuple[float, float, float]
