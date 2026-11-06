"""PipeRun, orientation classification and support design regions (Sprint 5.5).

Connectivity of the Eng-MEP model is NOT IFC-port based: the topology builder found no IFC connections for it, so every edge is a geometric inference.
The run reconstruction therefore only crosses edges that are not flagged ambiguous, and the run records this in its connectivity provenance.
"""

from __future__ import annotations

import math
from enum import StrEnum
from types import SimpleNamespace

import networkx as nx
import numpy as np
from pydantic import BaseModel, Field

from ..domain import ElementCategory, MepElement
from ..runs.model import DuctRun, RunElement, RunElementKind, reconstruct_run
from .props import PipeProps

HORIZONTAL_MAX_DEG = 3.0  # |angle to the horizontal plane| <= 3 degrees
VERTICAL_MIN_DEG = 87.0  # angle to the horizontal plane >= 87 degrees


class PipeOrientation(StrEnum):
    HORIZONTAL = "HORIZONTAL"
    VERTICAL = "VERTICAL"
    SLOPED = "SLOPED"
    UNKNOWN = "UNKNOWN"


def classify_orientation(direction, axis_quality: str | None = "HIGH", horizontal_max_deg: float = HORIZONTAL_MAX_DEG, vertical_min_deg: float = VERTICAL_MIN_DEG) -> PipeOrientation:
    """Orientation from the measured axis direction only (never from labels). The angle is measured from the horizontal plane."""
    if direction is None or axis_quality == "LOW":
        return PipeOrientation.UNKNOWN
    d = np.asarray(direction, float)
    n = float(np.linalg.norm(d))
    if n < 1e-9:
        return PipeOrientation.UNKNOWN
    ang = math.degrees(math.asin(min(1.0, abs(d[2]) / n)))
    if ang <= horizontal_max_deg:
        return PipeOrientation.HORIZONTAL
    if ang >= vertical_min_deg:
        return PipeOrientation.VERTICAL
    return PipeOrientation.SLOPED


class PipeRegionKind(StrEnum):
    HORIZONTAL_RUN = "HORIZONTAL_RUN"
    VERTICAL_RISER = "VERTICAL_RISER"
    SLOPED_RUN = "SLOPED_RUN"
    BEND_REGION = "BEND_REGION"
    BRANCH_BOUNDARY = "BRANCH_BOUNDARY"
    UNRESOLVED_REGION = "UNRESOLVED_REGION"


class PipeSupportDesignRegion(BaseModel):
    region_id: str
    kind: PipeRegionKind
    orientation: PipeOrientation
    station_start: float
    station_end: float
    element_uids: list[str]
    bends_inside: list[str] = Field(default_factory=list)  # in-plane elbows inside a horizontal region (their bodies stay UNRESOLVED zones)
    notes: str = ""

    @property
    def length_m(self) -> float:
        return self.station_end - self.station_start


class PipeRun(BaseModel):
    run_id: str
    base: DuctRun
    system_type: str | None
    system_name: str | None
    material: str | None
    material_source: str | None
    pipe_class: str | None
    outside_diameter_mm: float | None
    outside_diameter_source: str | None
    insulation_state: str  # UNINSULATED (IFC states thickness 0) | INSULATED | UNKNOWN
    insulation_source: str | None
    contents: str
    contents_source: str
    orientation_of_elements: dict[str, PipeOrientation]  # element uid -> orientation (fittings: of their chord)
    regions: list[PipeSupportDesignRegion]
    connectivity_provenance: str
    ifc_guids: list[str]

    @property
    def total_length_m(self) -> float:
        return self.base.total_length_m

    def lengths_by_orientation(self) -> dict[str, float]:
        out: dict[str, float] = {k.value: 0.0 for k in PipeOrientation}
        for e in self.base.segments:
            out[self.orientation_of_elements[e.uid].value] += e.length
        return {k: round(v, 3) for k, v in out.items()}


def known_graph(topo, include_inferred: bool = True) -> nx.Graph:
    """Connectivity graph for run reconstruction: IFC-known edges, plus (if no IFC connections exist) the inferred edges that are NOT ambiguous."""
    g = topo.graph
    out = nx.Graph()
    out.add_nodes_from(g.nodes(data=True))
    for u, v, d in g.edges(data=True):
        if d.get("ambiguous"):
            continue
        if d.get("source") == "GEOMETRIC_INFERENCE" and not include_inferred:
            continue
        out.add_edge(u, v, **{k: d.get(k) for k in ("source", "kind", "confidence", "distance_m")})
    return out


def element_orientation(run: DuctRun, el: RunElement, quality: dict[str, str]) -> PipeOrientation:
    d = run.direction_at((el.station_start + el.station_end) / 2)
    return classify_orientation(d, quality.get(el.uid, "HIGH"))


def partition_regions(run: DuctRun, orient: dict[str, PipeOrientation]) -> list[PipeSupportDesignRegion]:
    """Maximal groups of same-orientation segments; an elbow joins a group only when both neighbouring segments share its orientation (an in-plane bend).
    An elbow between different orientations is its own BEND_REGION. Nothing here applies a spacing rule."""
    els = run.elements
    regions: list[PipeSupportDesignRegion] = []
    kind_of = {PipeOrientation.HORIZONTAL: PipeRegionKind.HORIZONTAL_RUN, PipeOrientation.VERTICAL: PipeRegionKind.VERTICAL_RISER, PipeOrientation.SLOPED: PipeRegionKind.SLOPED_RUN, PipeOrientation.UNKNOWN: PipeRegionKind.UNRESOLVED_REGION}
    i = 0
    n = len(els)
    while i < n:
        e = els[i]
        if e.kind == RunElementKind.LINEAR_SEGMENT:
            o = orient[e.uid]
            j = i
            bends: list[str] = []
            uids = [e.uid]
            while j + 2 < n and els[j + 1].kind != RunElementKind.LINEAR_SEGMENT and els[j + 2].kind == RunElementKind.LINEAR_SEGMENT and orient[els[j + 2].uid] == o:
                bends.append(els[j + 1].uid)
                uids += [els[j + 1].uid, els[j + 2].uid]
                j += 2
            regions.append(PipeSupportDesignRegion(region_id=f"R{len(regions) + 1}", kind=kind_of[o], orientation=o, station_start=e.station_start, station_end=els[j].station_end, element_uids=uids, bends_inside=bends))
            i = j + 1
        else:
            prev_o = orient.get(els[i - 1].uid) if i > 0 else None
            next_o = orient.get(els[i + 1].uid) if i + 1 < n else None
            regions.append(PipeSupportDesignRegion(region_id=f"R{len(regions) + 1}", kind=PipeRegionKind.BEND_REGION, orientation=PipeOrientation.SLOPED, station_start=e.station_start, station_end=e.station_end, element_uids=[e.uid],
                                                   notes=f"{e.kind.value.lower()} between {prev_o.value if prev_o else '?'} and {next_o.value if next_o else '?'} pipe: no evidence for support requirements here"))
            i += 1
    return regions


def build_pipe_run(elements: list[MepElement], topo, seed_uid: str, props: dict[str, PipeProps], include_inferred: bool = True, graph: nx.Graph | None = None,
                   element_by_uid: dict[str, MepElement] | None = None) -> PipeRun:
    kg = graph if graph is not None else known_graph(topo, include_inferred)
    by = element_by_uid if element_by_uid is not None else {e.uid: e for e in elements}
    base = reconstruct_run(elements, SimpleNamespace(graph=kg), seed_uid, element_by_uid=by)
    quality = {e.uid: (by[e.uid].derived.axis_quality or "LOW") for e in base.segments}
    orient = {e.uid: (element_orientation(base, e, quality) if e.kind == RunElementKind.LINEAR_SEGMENT else PipeOrientation.SLOPED) for e in base.elements}
    seed = by[seed_uid]
    pp = props.get(seed.source.guid)
    od = seed.source.dimensions.diameter
    od_src = od.origin if od else None
    ins_raw = pp.insulation_thickness_raw if pp else None
    if pp is None or ins_raw is None:
        ins, ins_src = "UNKNOWN", None
    elif ins_raw == 0:
        ins, ins_src = "UNINSULATED", "PSet_Revit_Mechanical.Insulation Thickness = 0 (the IFC states no insulation thickness; a real installation may differ)"
    else:
        ins, ins_src = "INSULATED", f"PSet_Revit_Mechanical.Insulation Thickness = {ins_raw} (unit not declared)"
    from .rules import contents_from_system_type

    contents, csrc = contents_from_system_type(pp.system_type if pp else None)
    regions = partition_regions(base, orient)
    conn = ("GEOMETRIC_INFERENCE (non-ambiguous edges only): the Eng-MEP model contains no IFC port connections, so continuity of the run is inferred from segment/fitting end proximity, not read from IFC"
            if include_inferred else base.connectivity_provenance)
    return PipeRun(run_id="PIPE-" + base.run_id.split("-", 1)[1], base=base, system_type=pp.system_type if pp else None, system_name=pp.system_name if pp else None, material=pp.material if pp else None,
                   material_source=pp.material_path if pp else None, pipe_class=pp.pipe_class if pp else None, outside_diameter_mm=round(od.value * 1000, 3) if od else None, outside_diameter_source=od_src, insulation_state=ins,
                   insulation_source=ins_src, contents=contents.value, contents_source=csrc, orientation_of_elements=orient, regions=regions, connectivity_provenance=conn,
                   ifc_guids=[e.guid for e in base.elements])


def load_pipe_model(ifc_path, cache_dir):
    """Cached extraction + connectivity graph of a model (the topology build of Eng-MEP takes ~45 s). Returns (extraction, topo-like object with .graph)."""
    import hashlib
    import pickle
    from pathlib import Path

    from ..research.cache import cached_extraction
    from ..topology.builder import build_topology

    ifc_path = Path(ifc_path)
    ex = cached_extraction(ifc_path, cache_dir, ifc_path.stem)
    st = ifc_path.stat()
    key = hashlib.sha1(f"{st.st_size}|{int(st.st_mtime)}|{len(ex.elements)}".encode()).hexdigest()[:10]
    f = Path(cache_dir) / f"{ifc_path.stem}.{key}.topology.pkl"
    if f.exists():
        with open(f, "rb") as fh:
            return ex, pickle.load(fh)
    topo = build_topology(ex)
    ns = SimpleNamespace(graph=topo.graph)
    with open(f, "wb") as fh:
        pickle.dump(ns, fh)
    return ex, ns
