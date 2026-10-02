"""Build the MEP network graph (Sprint 2).

Graph model (``networkx.MultiGraph``, undirected - flow direction is not reliable enough yet):

nodes  one per physical IFC flow element, keyed ``"<model_id>:<GlobalId>"``
edges  ``source`` is one of
         IFC_PORT              IfcRelConnectsPorts between two ports      (provenance IFC)
         IFC_CONNECTS_ELEMENTS IfcRelConnectsElements                     (provenance IFC)
         GEOMETRIC_INFERENCE   inferred from geometry                     (provenance DERIVED)

Rules
-----
* IFC connectivity is always taken as stated. Geometric inference is attempted only for
  *open* connection points: segment ends and ports that have no IFC connection.
* A pair already joined by IFC is never also inferred.
* An inferred edge always carries ``distance_m``, ``tolerance_m``, ``confidence``
  ("HIGH"|"MEDIUM"|"LOW" - an ordinal heuristic, not a probability), ``reason`` and ``kind``.
  It stays ``GEOMETRIC_INFERENCE`` for ever; nothing promotes it to IFC.
* Several plausible partners for one open point -> every candidate edge is kept, flagged
  ``ambiguous=True`` with confidence LOW, and listed in the diagnostics.
* Candidates between different domains (pipe vs duct) or between elements that both
  have systems but share none are rejected and listed, not connected.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
import numpy as np
from scipy.spatial import cKDTree

from ..domain import ExtractionResult, MepElement
from .config import TopologyConfig
from .diagnostics import (
    AmbiguousConnection,
    CandidateRef,
    DeadEnd,
    GapCandidate,
    RejectedCandidate,
    TopologyDiagnostics,
    analyse,
)

SRC_IFC_PORT = "IFC_PORT"
SRC_IFC_ELEMENTS = "IFC_CONNECTS_ELEMENTS"
SRC_INFERRED = "GEOMETRIC_INFERENCE"

KIND_POINT = "POINT_TO_POINT"  # open end/port meets another open end/port
KIND_BRANCH = "T_BRANCH"  # open end meets the interior of another segment
KIND_AABB = "AABB_PROXIMITY"  # open end lies in/near the box of an element that has no ports
_KIND_RANK = {KIND_POINT: 0, KIND_BRANCH: 1, KIND_AABB: 2}


@dataclass
class TopologyResult:
    graph: nx.MultiGraph
    config: TopologyConfig
    diagnostics: TopologyDiagnostics
    model_ids: list[str] = field(default_factory=list)


@dataclass
class _Open:
    uid: str
    slot: str
    xyz: np.ndarray
    is_segment_end: bool


@dataclass
class _Cand:
    uid: str
    slot: str
    kind: str
    distance: float
    xyz: np.ndarray  # matched point on the target (for location)


def build_topology(
    results: ExtractionResult | list[ExtractionResult], config: TopologyConfig | None = None
) -> TopologyResult:
    cfg = config or TopologyConfig()
    if isinstance(results, ExtractionResult):
        results = [results]
    elements: dict[str, MepElement] = {e.uid: e for r in results for e in r.elements}

    g = nx.MultiGraph(
        model_ids=",".join(r.model_id for r in results),
        tolerance_m=cfg.tolerance_m,
        coordinate_system=results[0].coordinate_system if results else "",
    )
    notes = dict(ambiguous=[], gaps=[], dead_ends=[], rejected=[], no_geometry=[], skipped_unlocated=[], dangling=0)

    for uid, el in elements.items():
        g.add_node(uid, **_node_attrs(el))
        if el.derived.centroid is None and el.derived.start is None:
            notes["no_geometry"].append(uid)

    located, ifc_pairs, connected_ports = _add_ifc_edges(g, elements, notes)
    opens = _open_points(elements, located, connected_ports, cfg, notes)
    _infer(g, elements, opens, ifc_pairs, cfg, notes)

    diagnostics = analyse(g, notes, cfg)
    return TopologyResult(graph=g, config=cfg, diagnostics=diagnostics, model_ids=[r.model_id for r in results])


# ---------------------------------------------------------------------------
# nodes
# ---------------------------------------------------------------------------
def _node_attrs(el: MepElement) -> dict:
    d = el.derived
    s = el.source
    return dict(
        kind="ELEMENT",
        model_id=el.model_id,
        guid=s.guid,
        ifc_class=s.ifc_class,
        category=el.category.value,
        domain=el.domain.value.value if el.domain else "",
        name=s.name or "",
        systems=[x.name or x.guid for x in s.systems],
        system_guids=[x.guid for x in s.systems],
        storey=s.storey_name or "",
        has_geometry=d.centroid is not None,
        ref_xyz=list(d.centroid.value) if d.centroid else None,
        start=list(d.start.value) if d.start else None,
        end=list(d.end.value) if d.end else None,
        axis_quality=d.axis_quality or "",
        provenance="IFC",  # the element exists in the IFC; its coordinates are DERIVED
    )


# ---------------------------------------------------------------------------
# IFC-known connectivity
# ---------------------------------------------------------------------------
def _add_ifc_edges(g, elements, notes):
    port_owner: dict[tuple[str, str], str] = {}
    port_pos: dict[tuple[str, str], list[float] | None] = {}
    for uid, el in elements.items():
        for p in el.source.ports:
            port_owner[(el.model_id, p.guid)] = uid
            port_pos[(el.model_id, p.guid)] = list(p.position.value) if p.position else None

    located: dict[str, list[np.ndarray | None]] = {uid: [] for uid in elements}
    connected_ports: set[tuple[str, str]] = set()
    seen_port_pairs: set[frozenset] = set()
    port_pairs: set[frozenset] = set()
    n = 0

    for uid, el in elements.items():
        for p in el.source.ports:
            for other in p.connected_port_guids:
                owner = port_owner.get((el.model_id, other))
                if owner is None:
                    notes["dangling"] += 1
                    continue
                if owner == uid:
                    continue
                connected_ports.add((el.model_id, p.guid))
                pos = port_pos[(el.model_id, p.guid)]
                located[uid].append(np.array(pos) if pos else None)
                key = frozenset({(uid, p.guid), (owner, other)})
                port_pairs.add(frozenset({uid, owner}))
                if key in seen_port_pairs:
                    continue
                seen_port_pairs.add(key)
                n += 1
                g.add_edge(
                    uid,
                    owner,
                    key=f"ifc:{n}",
                    source=SRC_IFC_PORT,
                    provenance="IFC",
                    port_a=p.guid,
                    port_b=other,
                    location=pos or port_pos[(el.model_id, other)],
                    ambiguous=False,
                )

    elem_pairs: set[frozenset] = set()
    for uid, el in elements.items():
        for guid in el.source.connected_element_guids:
            other = f"{el.model_id}:{guid}"
            if other not in elements or other == uid:
                if other not in elements:
                    notes["dangling"] += 1
                continue
            pair = frozenset({uid, other})
            if pair in port_pairs:  # already described, with better location data, by ports
                continue
            located[uid].append(None)
            if pair in elem_pairs:
                continue
            elem_pairs.add(pair)
            n += 1
            g.add_edge(
                uid, other, key=f"ifc:{n}", source=SRC_IFC_ELEMENTS, provenance="IFC", location=None, ambiguous=False
            )
    return located, port_pairs | elem_pairs, connected_ports


# ---------------------------------------------------------------------------
# open connection points
# ---------------------------------------------------------------------------
def _open_points(elements, located, connected_ports, cfg, notes) -> list[_Open]:
    out: list[_Open] = []
    for uid, el in elements.items():
        d = el.derived
        if el.is_linear:
            if not (d.start and d.end):
                continue
            ends = [("START", np.array(d.start.value)), ("END", np.array(d.end.value))]
            satisfied: set[int] = set()
            unlocated = 0
            for xyz in located[uid]:
                if xyz is None:
                    unlocated += 1
                    continue
                dist = [float(np.linalg.norm(p - xyz)) for _, p in ends]
                i = int(np.argmin(dist))
                if dist[i] <= cfg.port_match_m:
                    satisfied.add(i)
            remaining = [e for i, e in enumerate(ends) if i not in satisfied]
            if unlocated:
                # IFC says "connected" but not where; we cannot tell which end -> do not guess.
                if unlocated < len(remaining):
                    notes["skipped_unlocated"].append(uid)
                remaining = []
            out += [_Open(uid, slot, p, True) for slot, p in remaining]
        else:
            for p in el.source.ports:
                if p.position is None or (el.model_id, p.guid) in connected_ports:
                    continue
                out.append(_Open(uid, f"PORT:{p.guid}", np.array(p.position.value), False))
    return out


# ---------------------------------------------------------------------------
# geometric inference
# ---------------------------------------------------------------------------
def _compatible(a: MepElement, b: MepElement) -> str | None:
    """None if compatible, else the reason they must not be connected."""
    if a.domain and b.domain and a.domain.value != b.domain.value:
        return f"domain mismatch ({a.domain.value.value} vs {b.domain.value.value})"
    sa, sb = {s.guid for s in a.source.systems}, {s.guid for s in b.source.systems}
    if sa and sb and sa.isdisjoint(sb):
        return "system mismatch (both assigned, none shared)"
    return None


def _infer(g, elements, opens: list[_Open], ifc_pairs, cfg: TopologyConfig, notes) -> None:
    if not opens:
        return
    tol = cfg.tolerance_m
    P = np.array([o.xyz for o in opens])
    tree = cKDTree(P)

    seg_ids = [u for u, e in elements.items() if e.is_linear and e.derived.start and e.derived.end]
    S0 = np.array([elements[u].derived.start.value for u in seg_ids]).reshape(-1, 3)
    S1 = np.array([elements[u].derived.end.value for u in seg_ids]).reshape(-1, 3)
    seg_len = np.linalg.norm(S1 - S0, axis=1) if seg_ids else np.zeros(0)

    box_ids = [
        u
        for u, e in elements.items()
        if not e.is_linear and not e.source.ports and e.derived.bbox_min and e.derived.bbox_max
    ]
    LO = np.array([elements[u].derived.bbox_min.value for u in box_ids]).reshape(-1, 3)
    HI = np.array([elements[u].derived.bbox_max.value for u in box_ids]).reshape(-1, 3)

    edges: dict[tuple, dict] = {}
    touched: set[tuple[str, str]] = set()

    for i, o in enumerate(opens):
        cands: dict[str, _Cand] = {}

        def offer(c: _Cand) -> None:
            cur = cands.get(c.uid)
            if cur is None or (_KIND_RANK[c.kind], c.distance) < (_KIND_RANK[cur.kind], cur.distance):
                cands[c.uid] = c

        for j in tree.query_ball_point(o.xyz, tol):
            q = opens[j]
            if q.uid != o.uid:
                offer(_Cand(q.uid, q.slot, KIND_POINT, float(np.linalg.norm(q.xyz - o.xyz)), q.xyz))

        if cfg.infer_t_branches and o.is_segment_end and len(seg_ids):
            ab = S1 - S0
            denom = np.einsum("ij,ij->i", ab, ab)
            t = np.clip(np.einsum("ij,ij->i", o.xyz - S0, ab) / np.where(denom > 0, denom, 1), 0.0, 1.0)
            closest = S0 + ab * t[:, None]
            dist = np.linalg.norm(o.xyz - closest, axis=1)
            along = t * seg_len
            ok = (dist <= tol) & (along > tol) & (seg_len - along > tol)
            for k in np.flatnonzero(ok):
                if seg_ids[k] != o.uid:
                    offer(_Cand(seg_ids[k], "BODY", KIND_BRANCH, float(dist[k]), closest[k]))

        if cfg.infer_aabb and o.is_segment_end and len(box_ids):
            delta = np.maximum(np.maximum(LO - o.xyz, o.xyz - HI), 0.0)
            dist = np.linalg.norm(delta, axis=1)
            for k in np.flatnonzero(dist <= tol):
                if box_ids[k] != o.uid:
                    offer(_Cand(box_ids[k], "AABB", KIND_AABB, float(dist[k]), o.xyz))

        valid: list[_Cand] = []
        for c in sorted(cands.values(), key=lambda c: c.distance):
            if frozenset({o.uid, c.uid}) in ifc_pairs:
                continue  # IFC already connects this pair; never second-guess it
            reason = _compatible(elements[o.uid], elements[c.uid])
            if reason:
                notes["rejected"].append(
                    RejectedCandidate(uid=o.uid, slot=o.slot, other_uid=c.uid, distance_m=c.distance, reason=reason)
                )
                continue
            valid.append(c)
        if not valid:
            continue

        ambiguous = len(valid) > 1
        if ambiguous:
            notes["ambiguous"].append(
                AmbiguousConnection(
                    uid=o.uid,
                    slot=o.slot,
                    xyz=tuple(map(float, o.xyz)),
                    candidates=[
                        CandidateRef(uid=c.uid, slot=c.slot, kind=c.kind, distance_m=c.distance) for c in valid
                    ],
                )
            )
        touched.add((o.uid, o.slot))
        for c in valid:
            if c.kind == KIND_POINT:
                key = ("pp", frozenset({(o.uid, o.slot), (c.uid, c.slot)}))
                loc = (o.xyz + c.xyz) / 2
                touched.add((c.uid, c.slot))
            else:
                key = ("dir", o.uid, o.slot, c.uid, c.slot)
                loc = c.xyz
            if key in edges:
                edges[key]["ambiguous"] = edges[key]["ambiguous"] or ambiguous
                continue
            edges[key] = dict(
                a=o.uid, b=c.uid, slot_a=o.slot, slot_b=c.slot, kind=c.kind, distance=c.distance, ambiguous=ambiguous,
                loc=loc,
            )

    for n, e in enumerate(edges.values(), 1):
        a, b = elements[e["a"]], elements[e["b"]]
        conf = _confidence(e["kind"], e["distance"], tol, e["ambiguous"])
        g.add_edge(
            e["a"],
            e["b"],
            key=f"geo:{n}",
            source=SRC_INFERRED,
            provenance="DERIVED",
            kind=e["kind"],
            distance_m=e["distance"],
            tolerance_m=tol,
            confidence=conf,
            reason=_reason(e, a, b, tol, conf),
            ambiguous=e["ambiguous"],
            slot_a=e["slot_a"],
            slot_b=e["slot_b"],
            location=[float(x) for x in e["loc"]],
            angle_deg=_angle(a, b),
        )

    _gaps_and_dead_ends(elements, opens, tree, touched, ifc_pairs, cfg, notes)


def _confidence(kind: str, d: float, tol: float, ambiguous: bool) -> str:
    if ambiguous:
        return "LOW"
    if kind == KIND_POINT:
        return "HIGH" if d <= tol / 2 else "MEDIUM"
    if kind == KIND_BRANCH:
        return "MEDIUM"
    return "LOW"


def _reason(e, a: MepElement, b: MepElement, tol: float, conf: str) -> str:
    mm = f"{e['distance'] * 1000:.1f} mm"
    base = {
        KIND_POINT: f"open {e['slot_a']} of {a.source.ifc_class} is {mm} from open {e['slot_b']} of {b.source.ifc_class}",
        KIND_BRANCH: f"open {e['slot_a']} of {a.source.ifc_class} is {mm} from the interior of {b.source.ifc_class} (T-branch)",
        KIND_AABB: f"open {e['slot_a']} of {a.source.ifc_class} is {mm} from the bounding box of port-less {b.source.ifc_class}",
    }[e["kind"]]
    tail = f"; tolerance {tol * 1000:.1f} mm; no IFC connection recorded; confidence {conf}"
    if e["ambiguous"]:
        tail += "; several candidate partners for the same open point"
    return base + tail


def _angle(a: MepElement, b: MepElement) -> float | None:
    if a.derived.orientation is None or b.derived.orientation is None:
        return None
    u, v = np.array(a.derived.orientation.value), np.array(b.derived.orientation.value)
    return float(np.degrees(np.arccos(np.clip(abs(float(u @ v)), 0.0, 1.0))))


def _gaps_and_dead_ends(elements, opens, tree, touched, ifc_pairs, cfg, notes) -> None:
    seen: set[frozenset] = set()
    for i, o in enumerate(opens):
        if not o.is_segment_end or (o.uid, o.slot) in touched:
            continue
        best: tuple[float, _Open] | None = None
        for j in tree.query_ball_point(o.xyz, cfg.gap_search_radius_m):
            q = opens[j]
            if q.uid == o.uid or (q.uid, q.slot) in touched or frozenset({o.uid, q.uid}) in ifc_pairs:
                continue
            if _compatible(elements[o.uid], elements[q.uid]):
                continue
            d = float(np.linalg.norm(q.xyz - o.xyz))
            if best is None or d < best[0]:
                best = (d, q)
        if best is None:
            notes["dead_ends"].append(
                DeadEnd(uid=o.uid, slot=o.slot, xyz=tuple(map(float, o.xyz)), ifc_class=elements[o.uid].source.ifc_class)
            )
            continue
        d, q = best
        pair = frozenset({(o.uid, o.slot), (q.uid, q.slot)})
        if pair in seen:
            continue
        seen.add(pair)
        ang = _angle(elements[o.uid], elements[q.uid])
        notes["gaps"].append(
            GapCandidate(
                uid=o.uid,
                slot=o.slot,
                xyz=tuple(map(float, o.xyz)),
                other_uid=q.uid,
                other_slot=q.slot,
                distance_m=d,
                angle_deg=ang,
                aligned=None if ang is None else bool(ang <= cfg.aligned_angle_deg),
            )
        )
