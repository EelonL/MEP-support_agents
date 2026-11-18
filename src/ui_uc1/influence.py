"""Conservative, deterministic UC1 neighborhood for topology and review results.

Geometry must first be measured for floor candidates: an IFC name or placement alone
cannot prove that an unmeasured element lies outside the connection search range.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque

import numpy as np
from scipy.spatial import cKDTree

from mep_support.domain import ExtractionResult


TARGET = "302TK01"


def _target(element) -> bool:
    source = element.source
    if source.ifc_class not in {"IfcDuctSegment", "IfcDuctFitting", "IfcFlowFitting"}:
        return False
    labels = [source.name, source.tag, source.object_type, source.type_name]
    labels.extend(system.name for system in source.systems)
    return TARGET in " ".join(str(value or "") for value in labels).upper()


def _envelope(element):
    points = []
    derived = element.derived
    for value in (derived.bbox_min, derived.bbox_max, derived.start, derived.end):
        if value is not None:
            points.append(value.value)
    points.extend(port.position.value for port in element.source.ports if port.position is not None)
    if not points:
        return None
    xyz = np.asarray(points, dtype=float)
    return xyz.min(axis=0), xyz.max(axis=0)


def influential_ids(results: list[ExtractionResult], radius_m: float) -> set[str]:
    """Keep target elements and every possible IFC/nearby connection chain.

    The radius covers the topology gap search (which is wider than inference).
    Axis-aligned envelopes are a conservative broad phase; inclusion is allowed to
    overestimate influence, but it must not discard a possible candidate.
    """
    elements = {element.uid: element for result in results for element in result.elements}
    seeds = {uid for uid, element in elements.items() if _target(element)}
    if not seeds:
        return set()

    links: dict[str, set[str]] = defaultdict(set)
    port_owner = {(element.model_id, port.guid): uid for uid, element in elements.items()
                  for port in element.source.ports}
    for uid, element in elements.items():
        for guid in element.source.connected_element_guids:
            other = f"{element.model_id}:{guid}"
            if other in elements:
                links[uid].add(other)
                links[other].add(uid)
        for port in element.source.ports:
            for guid in port.connected_port_guids:
                other = port_owner.get((element.model_id, guid))
                if other and other != uid:
                    links[uid].add(other)
                    links[other].add(uid)

    envelopes = {uid: extent for uid, element in elements.items()
                 if (extent := _envelope(element)) is not None}
    located = list(envelopes)
    lows = np.array([envelopes[uid][0] for uid in located]).reshape(-1, 3)
    highs = np.array([envelopes[uid][1] for uid in located]).reshape(-1, 3)
    centres = (lows + highs) / 2
    half_diagonals = np.linalg.norm((highs - lows) / 2, axis=1)
    tree = cKDTree(centres) if located else None
    max_half_diagonal = float(half_diagonals.max()) if located else 0.0
    index = {uid: i for i, uid in enumerate(located)}

    chosen = set(seeds)
    frontier = deque(seeds)
    while frontier:
        uid = frontier.popleft()
        neighbours = set(links[uid])
        i = index.get(uid)
        if i is not None:
            nearby = tree.query_ball_point(centres[i], half_diagonals[i] + max_half_diagonal + radius_m)
            for j in nearby:
                if located[j] == uid:
                    continue
                separation = np.maximum(np.maximum(lows[i] - highs[j], lows[j] - highs[i]), 0.0)
                if np.linalg.norm(separation) <= radius_m:
                    neighbours.add(located[j])
        for other in neighbours - chosen:
            chosen.add(other)
            frontier.append(other)
    return chosen


def scope_extractions(results: list[ExtractionResult], radius_m: float) -> tuple[list[ExtractionResult], int]:
    """Retain measured candidates that could influence the target network."""
    ids = influential_ids(results, radius_m)
    scoped = []
    for result in results:
        elements = [element for element in result.elements if element.uid in ids]
        guids = {element.source.guid for element in elements}
        systems = Counter(system.guid for element in elements for system in element.source.systems)
        storeys = Counter(element.source.storey_guid for element in elements if element.source.storey_guid)
        scoped.append(result.model_copy(update={
            "elements": elements,
            "geometry_failures": [failure for failure in result.geometry_failures if failure.guid in guids],
            "systems": [system.model_copy(update={"member_count": systems[system.ref.guid]})
                        for system in result.systems],
            "storeys": [storey.model_copy(update={"mep_element_count": storeys[storey.guid]})
                       for storey in result.storeys],
        }))
    return scoped, sum(len(result.elements) for result in results)
