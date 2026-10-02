"""Configuration for topology construction. All distances are metres."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TopologyConfig(BaseModel):
    # Geometric inference is only attempted where IFC connectivity is absent.
    tolerance_m: float = Field(0.025, gt=0, description="max distance for an inferred connection")
    port_match_m: float = Field(
        0.05, gt=0, description="max distance between an IFC port and a segment end to treat that end as IFC-connected"
    )
    gap_search_radius_m: float = Field(
        0.30, gt=0, description="open ends closer than this (but beyond tolerance) are reported as potential discontinuities"
    )
    infer_t_branches: bool = Field(True, description="allow a segment end to connect to the interior of another segment")
    infer_aabb: bool = Field(
        True, description="allow a segment end to connect to a port-less element when inside its bounding box +/- tolerance"
    )
    aligned_angle_deg: float = Field(10.0, description="axes within this angle count as aligned in gap diagnostics")
