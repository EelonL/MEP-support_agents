"""Boundary between geometric host candidates and engineered fixing hosts.

GEOMETRIC_HOST_CANDIDATE   an IFC slab/beam/wall/column found near a duct by the host-feasibility query (geometry only).
ENGINEERED_FIXING_HOST     a host for which documented engineering evidence supports a specific fixing (anchor article with a
                           documented capacity for the host material, thickness, condition and edge distances).

A candidate is never converted automatically. ``promote_to_engineered`` needs complete, manufacturer-cited, human-verified
``FixingEvidence`` and raises ``HostPromotionError`` otherwise. In Sprint 3.5 no evidence of that kind exists, so no engineered
host can be created from the acquired documents.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from .models import Cited, EngineeringSourceType, VerificationStatus


class HostPromotionError(ValueError):
    pass


class FixingHostClass(StrEnum):
    GEOMETRIC_HOST_CANDIDATE = "GEOMETRIC_HOST_CANDIDATE"
    ENGINEERED_FIXING_HOST = "ENGINEERED_FIXING_HOST"


class GeometricHostCandidate(BaseModel):
    kind: Literal[FixingHostClass.GEOMETRIC_HOST_CANDIDATE] = FixingHostClass.GEOMETRIC_HOST_CANDIDATE
    host_guid: str
    host_model: str
    ifc_class: str
    distance_m: float
    provenance: str = "DERIVED (host_feasibility geometric query)"
    statement: str = "geometric proximity only; not evidence that anything can be fixed to this element"


class FixingEvidence(BaseModel):
    anchor_article: str
    host_material: Cited[str]
    host_thickness_mm: Cited[float]
    host_condition: Cited[str]  # e.g. cracked / non-cracked concrete, as the anchor documentation requires
    edge_and_axis_distances_ok: Cited[bool]
    anchor_allowed_load_n: Cited[float]
    anchor_rod_compatibility: Cited[str]


class EngineeredFixingHost(BaseModel):
    kind: Literal[FixingHostClass.ENGINEERED_FIXING_HOST] = FixingHostClass.ENGINEERED_FIXING_HOST
    candidate: GeometricHostCandidate
    evidence: FixingEvidence


class HostAssessment(BaseModel):
    classification: FixingHostClass
    can_be_engineered_fixing_host: bool
    missing_evidence: list[str]


REQUIRED_HOST_EVIDENCE = [
    "host material and strength class (not in the IFC extraction used here)",
    "host thickness / member size at the fixing location",
    "cracked or non-cracked condition and loading type",
    "edge distances and anchor axis distances",
    "anchor article with a documented capacity for this host (manufacturer anchor documentation or software result)",
    "documented compatibility between the anchor and the M10 rod / the support",
    "human verification of the above",
]


def assess_host(candidate: GeometricHostCandidate) -> HostAssessment:
    """What a candidate is, and what is missing for it to be an engineered fixing host. Never promotes."""
    return HostAssessment(classification=FixingHostClass.GEOMETRIC_HOST_CANDIDATE, can_be_engineered_fixing_host=False,
                          missing_evidence=list(REQUIRED_HOST_EVIDENCE))


def promote_to_engineered(candidate: GeometricHostCandidate, evidence: FixingEvidence | None) -> EngineeredFixingHost:
    if evidence is None:
        raise HostPromotionError("no fixing evidence: a geometric host candidate is not an engineered fixing host")
    cited = [evidence.host_material, evidence.host_thickness_mm, evidence.host_condition, evidence.edge_and_axis_distances_ok,
             evidence.anchor_allowed_load_n, evidence.anchor_rod_compatibility]
    for c in cited:
        if c.source.type != EngineeringSourceType.MANUFACTURER_DOCUMENT:
            raise HostPromotionError("all fixing evidence must be cited to a manufacturer document")
        if c.source.verification_status not in (VerificationStatus.MANUAL_VERIFIED, VerificationStatus.MACHINE_EXTRACTED_VERIFIED):
            raise HostPromotionError("fixing evidence must be human-verified before a host can be treated as engineered")
    return EngineeredFixingHost(candidate=candidate, evidence=evidence)


def candidates_from_feasibility(report: dict) -> list[GeometricHostCandidate]:
    out = []
    for s in report["samples"]:
        for h in s["hosts"].values():
            if h.get("status") == "OK":
                out.append(GeometricHostCandidate(host_guid=h["host_guid"], host_model=h["host_model"], ifc_class=h["host_class"],
                                                  distance_m=h["distance_m"]))
    return out
