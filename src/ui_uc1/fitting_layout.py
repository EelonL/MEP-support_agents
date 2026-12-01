"""Find round duct ends beside measured horizontal 90-degree elbows.

Topology edges identify candidates only. Their IFC or inferred source is kept,
and the duct end is a placement proxy rather than a verified fitting face.
"""

from __future__ import annotations

import math

import numpy as np

from mep_support.provenance import Provenance, Sourced


_ELBOW_LABELS = ("kulmayhde", "käyrä", "elbow")


def _point(element: dict, key: str) -> np.ndarray | None:
    value = (element.get("derived", {}).get(key) or {}).get("value")
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    point = np.asarray(value, dtype=float)
    return point if np.all(np.isfinite(point)) else None


def round_elbow_candidates(analysis: dict, segment_uid: str, end_offset_m: float) -> list[dict]:
    """Return one candidate station per adjacent 90-degree elbow on this segment.

    The offset is the study's existing ASSUMPTION measured from a segment end.
    A short segment uses its midpoint so the candidate remains on the duct.
    """
    if not math.isfinite(end_offset_m) or end_offset_m < 0:
        raise ValueError("Elbow candidate end offset must be finite and nonnegative")
    elements = analysis.get("elements") or {}
    segment = elements.get(segment_uid)
    if segment is None:
        return []
    start, end = _point(segment, "start"), _point(segment, "end")
    if start is None or end is None:
        return []
    axis = end - start
    length = float(np.linalg.norm(axis))
    if length <= 0:
        return []
    axis /= length
    edges = analysis.get("topology", {}).get("edges", [])
    neighbours: dict[str, list[dict]] = {}
    for edge in edges:
        if edge.get("u") == segment_uid:
            neighbours.setdefault(edge.get("v"), []).append(edge)
        elif edge.get("v") == segment_uid:
            neighbours.setdefault(edge.get("u"), []).append(edge)
    candidates = []
    for fitting_uid, links in neighbours.items():
        fitting = elements.get(fitting_uid)
        if fitting is None or fitting.get("source", {}).get("ifc_class") != "IfcDuctFitting":
            continue
        label = " ".join(str(fitting["source"].get(key) or "") for key in
                         ("name", "object_type", "type_name")).casefold()
        if not any(word in label for word in _ELBOW_LABELS):
            continue
        centroid = _point(fitting, "centroid")
        if centroid is None:
            continue
        linked_segments: dict[str, dict] = {}
        for edge in edges:
            other_uid = (edge.get("v") if edge.get("u") == fitting_uid else
                         edge.get("u") if edge.get("v") == fitting_uid else None)
            other = elements.get(other_uid)
            if other is not None and other.get("source", {}).get("ifc_class") == "IfcDuctSegment":
                linked_segments[other_uid] = edge
        if len(linked_segments) != 2 or segment_uid not in linked_segments:
            continue
        other_uid = next(uid for uid in linked_segments if uid != segment_uid)
        other = elements[other_uid]
        other_start, other_end = _point(other, "start"), _point(other, "end")
        if other_start is None or other_end is None:
            continue
        other_axis = other_end - other_start
        other_length = float(np.linalg.norm(other_axis))
        if other_length <= 0:
            continue
        other_axis /= other_length
        if abs(axis[2]) > 0.0872 or abs(other_axis[2]) > 0.0872:
            continue
        angle = math.degrees(math.acos(float(np.clip(abs(np.dot(axis, other_axis)), 0, 1))))
        if abs(angle - 90) > 5:
            continue
        # A fitting on a different model or a different explicit system is not
        # evidence that these two segments form one duct run.
        if len({uid.split(":", 1)[0] for uid in (segment_uid, fitting_uid, other_uid)}) != 1:
            continue
        systems = [set(s.get("guid") for s in elements[uid]["source"].get("systems", []) if s.get("guid"))
                   for uid in (segment_uid, fitting_uid, other_uid)]
        if all(systems) and not set.intersection(*systems):
            continue
        at_start = float(np.linalg.norm(start - centroid)) < float(np.linalg.norm(end - centroid))
        offset = min(end_offset_m, length / 2)
        station = offset if at_start else length - offset
        candidates.append({
            "fitting_uid": fitting_uid,
            "fitting_guid": fitting["source"].get("guid"),
            "other_segment_uid": other_uid,
            "other_segment_guid": other["source"].get("guid"),
            "station_m": round(station, 4),
            "station_source": Sourced(value=round(station, 4), provenance=Provenance.DERIVED,
                origin="measured segment end and assumed study end offset", unit="m").model_dump(mode="json"),
            "end_offset_source": Sourced(value=end_offset_m, provenance=Provenance.ASSUMPTION,
                origin="experimental round duct segment-end offset", unit="m").model_dump(mode="json"),
            "side": "START" if at_start else "END",
            "angle_deg": round(angle, 2),
            "angle_source": Sourced(value=round(angle, 2), provenance=Provenance.DERIVED,
                origin="angle between measured adjacent duct segment axes", unit="deg").model_dump(mode="json"),
            "connection_source": linked_segments[segment_uid].get("source"),
            "other_connection_source": linked_segments[other_uid].get("source"),
            "status": "REVIEW",
            "measurement_origin": "measured duct segment end; fitting connection plane unverified",
            "required_distance_m": None,
        })
    return sorted(candidates, key=lambda row: (row["station_m"], row["fitting_uid"]))
