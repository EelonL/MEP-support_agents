"""Topology diagnostics: components, isolated elements, branch points, terminals,
ambiguous connections and potential discontinuities.

Everything here is computed from the finished graph plus the notes the builder recorded
while inferring; nothing is inferred again.
"""

from __future__ import annotations

from collections import Counter

import networkx as nx
from pydantic import BaseModel, Field

from ..provenance import Vec3
from .config import TopologyConfig

SRC_INFERRED = "GEOMETRIC_INFERENCE"


class CandidateRef(BaseModel):
    uid: str
    slot: str
    kind: str
    distance_m: float


class AmbiguousConnection(BaseModel):
    uid: str
    slot: str
    xyz: Vec3
    candidates: list[CandidateRef]


class RejectedCandidate(BaseModel):
    uid: str
    slot: str
    other_uid: str
    distance_m: float
    reason: str


class GapCandidate(BaseModel):
    uid: str
    slot: str
    xyz: Vec3
    other_uid: str
    other_slot: str
    distance_m: float
    angle_deg: float | None = None
    aligned: bool | None = None


class DeadEnd(BaseModel):
    uid: str
    slot: str
    xyz: Vec3
    ifc_class: str


class ComponentInfo(BaseModel):
    index: int
    size: int
    class_counts: dict[str, int]
    systems: list[str]
    ifc_edges: int
    inferred_edges: int
    ambiguous_edges: int
    bbox_min: Vec3 | None = None
    bbox_max: Vec3 | None = None


class NodeRef(BaseModel):
    uid: str
    ifc_class: str
    name: str | None = None
    degree: int = 0


class TopologyDiagnostics(BaseModel):
    node_count: int
    edge_counts: dict[str, int]  # by source
    components: list[ComponentInfo]
    components_ifc_only: int  # component count if every inferred edge were ignored
    isolated: list[NodeRef]
    isolated_segments: list[NodeRef]
    branch_points: list[NodeRef]  # >= 3 distinct neighbours
    flow_terminals: list[NodeRef]  # IFC terminal elements
    leaf_nodes: list[NodeRef]  # degree-1 non-terminal elements
    ambiguous_connections: list[AmbiguousConnection]
    potential_discontinuities: list[GapCandidate]
    dead_ends: list[DeadEnd]  # segment ends with no connection of any kind
    rejected_candidates: list[RejectedCandidate]
    elements_without_geometry: list[str]
    inference_skipped_unlocated: list[str] = Field(default_factory=list)
    dangling_ifc_references: int = 0


def _ref(g: nx.MultiGraph, n: str) -> NodeRef:
    d = g.nodes[n]
    return NodeRef(uid=n, ifc_class=d["ifc_class"], name=d.get("name") or None, degree=len(set(g.neighbors(n))))


def analyse(g: nx.MultiGraph, notes: dict, config: TopologyConfig) -> TopologyDiagnostics:
    edge_counts = Counter(d["source"] for _, _, d in g.edges(data=True))

    simple_all = nx.Graph(g)  # collapse parallel edges for component / degree logic
    comps = []
    for i, nodes in enumerate(sorted(nx.connected_components(simple_all), key=lambda c: (-len(c), min(c)))):
        sub = g.subgraph(nodes)
        e = [d for _, _, d in sub.edges(data=True)]
        pts = [g.nodes[n]["ref_xyz"] for n in nodes if g.nodes[n].get("ref_xyz")]
        for n in nodes:  # include segment ends in the extent
            for k in ("start", "end"):
                if g.nodes[n].get(k):
                    pts.append(g.nodes[n][k])
        comps.append(
            ComponentInfo(
                index=i,
                size=len(nodes),
                class_counts=dict(Counter(g.nodes[n]["ifc_class"] for n in nodes)),
                systems=sorted({s for n in nodes for s in g.nodes[n].get("systems", [])}),
                ifc_edges=sum(1 for d in e if d["source"] != SRC_INFERRED),
                inferred_edges=sum(1 for d in e if d["source"] == SRC_INFERRED),
                ambiguous_edges=sum(1 for d in e if d.get("ambiguous")),
                bbox_min=tuple(min(p[k] for p in pts) for k in range(3)) if pts else None,
                bbox_max=tuple(max(p[k] for p in pts) for k in range(3)) if pts else None,
            )
        )

    ifc_only = nx.Graph()
    ifc_only.add_nodes_from(g.nodes)
    ifc_only.add_edges_from((u, v) for u, v, d in g.edges(data=True) if d["source"] != SRC_INFERRED)

    degree = {n: len(set(g.neighbors(n)) - {n}) for n in g.nodes}
    isolated = [n for n, k in degree.items() if k == 0]
    return TopologyDiagnostics(
        node_count=g.number_of_nodes(),
        edge_counts=dict(edge_counts),
        components=comps,
        components_ifc_only=nx.number_connected_components(ifc_only),
        isolated=[_ref(g, n) for n in isolated],
        isolated_segments=[_ref(g, n) for n in isolated if g.nodes[n]["category"] == "SEGMENT"],
        branch_points=[_ref(g, n) for n, k in degree.items() if k >= 3],
        flow_terminals=[_ref(g, n) for n in g.nodes if g.nodes[n]["category"] == "TERMINAL"],
        leaf_nodes=[
            _ref(g, n) for n, k in degree.items() if k == 1 and g.nodes[n]["category"] != "TERMINAL"
        ],
        ambiguous_connections=notes["ambiguous"],
        potential_discontinuities=notes["gaps"],
        dead_ends=notes["dead_ends"],
        rejected_candidates=notes["rejected"],
        elements_without_geometry=notes["no_geometry"],
        inference_skipped_unlocated=notes["skipped_unlocated"],
        dangling_ifc_references=notes["dangling"],
    )
