"""Deterministic R04 checks and fitting-first stations for a reconstructed duct run.

Rules and fitting connection planes must be supplied explicitly by the project.
The reconstructed fitting curve is a visual proxy, not an IFC connection plane.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..provenance import Provenance, Sourced
from .model import DuctRun, RunElementKind


@dataclass(frozen=True)
class FittingSupportRule:
    fitting_type: str  # ELBOW_90 | ELBOW_45 | TEE | TRANSITION | STRAIGHT_JOINT
    required_sides: tuple[str, ...]  # BEFORE | AFTER | NEAREST | BRANCH
    max_distance_m: Sourced[float]
    source_reference: str
    measure_from: str = "FITTING_CONNECTION_PLANE_ALONG_SEGMENT_CENTRELINE"

    def __post_init__(self):
        if (not self.source_reference or self.measure_from != "FITTING_CONNECTION_PLANE_ALONG_SEGMENT_CENTRELINE"
                or not self.required_sides or len(set(self.required_sides)) != len(self.required_sides)
                or any(side not in ("BEFORE", "AFTER", "NEAREST", "BRANCH") for side in self.required_sides)
                or self.max_distance_m.provenance != Provenance.RULE
                or self.max_distance_m.unit != "m" or not math.isfinite(self.max_distance_m.value)
                or self.max_distance_m.value <= 0):
            raise ValueError("A fitting rule needs explicit sides, a positive metre distance, and a project rule source")


@dataclass(frozen=True)
class FittingFace:
    fitting_uid: str
    side: str
    segment_uid: str
    station_m: Sourced[float]
    connection_source: str  # IFC_PORT | IFC_ELEMENTS | PROJECT_VERIFIED | GEOMETRIC_INFERENCE

    def __post_init__(self):
        if (self.side not in ("BEFORE", "AFTER") or self.station_m.unit != "m"
                or self.station_m.provenance == Provenance.ASSUMPTION
                or not math.isfinite(self.station_m.value) or not self.station_m.origin
                or not self.connection_source):
            raise ValueError("A fitting face needs a measured station and its source")


def fitting_type(run: DuctRun, index: int) -> str | None:
    fitting = run.elements[index]
    if fitting.kind == RunElementKind.ELBOW:
        if index == 0 or index + 1 == len(run.elements):
            return None
        before, after = run.elements[index - 1], run.elements[index + 1]
        if before.kind != RunElementKind.LINEAR_SEGMENT or after.kind != RunElementKind.LINEAR_SEGMENT:
            return None
        a = np.asarray(before.path[-1], float) - np.asarray(before.path[-2], float)
        b = np.asarray(after.path[1], float) - np.asarray(after.path[0], float)
        angle = math.degrees(math.acos(float(np.clip(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)), -1, 1))))
        if abs(angle - 90) <= 5:
            return "ELBOW_90"
        if abs(angle - 45) <= 5:
            return "ELBOW_45"
        return None
    if fitting.kind == RunElementKind.TEE:
        return "TEE"
    if fitting.kind == RunElementKind.TRANSITION:
        return "TRANSITION"
    if fitting.subtype == "COUPLING":
        return "STRAIGHT_JOINT"
    return None


def fitting_checks(run: DuctRun, stations: list[float], rules: dict[str, FittingSupportRule],
                   faces: dict[tuple[str, str], FittingFace]) -> list[dict]:
    """One R04 result per required side. Missing rule, link, or plane is REVIEW."""
    results = []
    for index, fitting in enumerate(run.elements):
        if fitting.kind == RunElementKind.LINEAR_SEGMENT:
            continue
        kind = fitting_type(run, index)
        rule = rules.get(kind) if kind else None
        if rule is None or rule.fitting_type != kind:
            results.append({"fitting_uid": fitting.uid, "fitting_type": kind,
                            "fitting_type_source": Sourced(value=kind, provenance=Provenance.DERIVED,
                                origin="IFC fitting label and adjacent measured segment axes", unit=None).model_dump(mode="json") if kind else None,
                            "side": None, "status": "REVIEW", "measured_mm": None,
                            "required_mm": None, "reason": "Applicable fitting-specific project rule or fitting type is unavailable"})
            continue
        for side in rule.required_sides:
            if side == "BRANCH":
                results.append({"fitting_uid": fitting.uid, "fitting_type": kind, "side": side,
                                "fitting_type_source": Sourced(value=kind, provenance=Provenance.DERIVED,
                                    origin="IFC fitting label and adjacent measured segment axes", unit=None).model_dump(mode="json"),
                                "status": "REVIEW", "measured_mm": None,
                                "required_mm": rule.max_distance_m.value * 1000,
                                "required_source": rule.max_distance_m.model_dump(mode="json"),
                                "rule_source": rule.source_reference,
                                "reason": "Branch duct connectivity and its fitting connection plane are outside this run"})
                continue
            if side == "NEAREST":
                nearest = []
                missing_face = False
                for branch_side, offset in (("BEFORE", -1), ("AFTER", 1)):
                    neighbour_index = index + offset
                    neighbour = run.elements[neighbour_index] if 0 <= neighbour_index < len(run.elements) else None
                    face = faces.get((fitting.uid, branch_side))
                    if (neighbour is None or neighbour.kind != RunElementKind.LINEAR_SEGMENT or face is None
                            or face.segment_uid != neighbour.uid or face.fitting_uid != fitting.uid
                            or face.side != branch_side or face.connection_source not in
                            ("IFC_PORT", "IFC_ELEMENTS", "PROJECT_VERIFIED")):
                        missing_face = True
                        continue
                    nearest.extend((abs(station - face.station_m.value), station, face, neighbour.uid)
                                   for station in stations if neighbour.station_start - 1e-9 <= station <= neighbour.station_end + 1e-9)
                best = min(nearest, key=lambda item: item[0], default=None)
                ok = best is not None and best[0] <= rule.max_distance_m.value + 1e-9
                status = "PASS" if ok else "REVIEW" if missing_face else "FAIL"
                measured = best[0] * 1000 if best else None
                results.append({"fitting_uid": fitting.uid, "fitting_type": kind, "side": side,
                                "fitting_type_source": Sourced(value=kind, provenance=Provenance.DERIVED,
                                    origin="IFC fitting label and adjacent measured segment axes", unit=None).model_dump(mode="json"),
                                "status": status, "measured_mm": measured,
                                "required_mm": rule.max_distance_m.value * 1000,
                                "required_source": rule.max_distance_m.model_dump(mode="json"),
                                "rule_source": rule.source_reference,
                                "measurement_origin": rule.measure_from,
                                "segment_uid": best[3] if best else None,
                                "connection_source": best[2].connection_source if best else None,
                                "face_station_source": best[2].station_m.model_dump(mode="json") if best else None,
                                "measured_source": Sourced(value=measured, provenance=Provenance.DERIVED,
                                    origin=f"support station minus {best[2].station_m.origin}", unit="mm").model_dump(mode="json") if best else None,
                                "reason": "Nearest support at the straight joint is within the project limit" if ok
                                          else "Connection plane is unavailable on one side" if missing_face
                                          else "No support is close enough to the straight joint"})
                continue
            neighbour_index = index - 1 if side == "BEFORE" else index + 1
            neighbour = run.elements[neighbour_index] if 0 <= neighbour_index < len(run.elements) else None
            face = faces.get((fitting.uid, side))
            base = {"fitting_uid": fitting.uid, "fitting_type": kind, "side": side,
                    "fitting_type_source": Sourced(value=kind, provenance=Provenance.DERIVED,
                        origin="IFC fitting label and adjacent measured segment axes", unit=None).model_dump(mode="json"),
                    "segment_uid": neighbour.uid if neighbour else None,
                    "connection_source": face.connection_source if face else None,
                    "face_station_source": face.station_m.model_dump(mode="json") if face else None,
                    "measurement_origin": rule.measure_from,
                    "required_mm": rule.max_distance_m.value * 1000,
                    "required_source": rule.max_distance_m.model_dump(mode="json"),
                    "rule_source": rule.source_reference}
            if (neighbour is None or neighbour.kind != RunElementKind.LINEAR_SEGMENT or face is None
                    or face.fitting_uid != fitting.uid or face.side != side or face.segment_uid != neighbour.uid
                    or face.connection_source not in ("IFC_PORT", "IFC_ELEMENTS", "PROJECT_VERIFIED")
                    or not neighbour.station_start - 1e-9 <= face.station_m.value <= neighbour.station_end + 1e-9):
                results.append({**base, "status": "REVIEW", "measured_mm": None,
                                "reason": "Connected duct segment or verified fitting connection plane is unavailable"})
                continue
            candidates = [(abs(station - face.station_m.value), station) for station in stations
                          if neighbour.station_start - 1e-9 <= station <= neighbour.station_end + 1e-9
                          and (station <= face.station_m.value + 1e-9 if side == "BEFORE"
                               else station >= face.station_m.value - 1e-9)]
            nearest = min(candidates, default=None)
            measured = nearest[0] * 1000 if nearest else None
            status = "PASS" if nearest and nearest[0] <= rule.max_distance_m.value + 1e-9 else "FAIL"
            results.append({**base, "status": status, "measured_mm": measured,
                            "measured_source": Sourced(value=measured, provenance=Provenance.DERIVED,
                                origin=f"support station minus {face.station_m.origin}; {face.station_m.provenance.value} face station",
                                unit="mm").model_dump(mode="json") if measured is not None else None,
                            "support_station_m": nearest[1] if nearest else None,
                            "reason": "Nearest support on this duct side is within the project limit" if status == "PASS"
                                      else "Required support is missing or too far from this fitting side"})
    included = {element.uid for element in run.elements}
    for boundary in (run.start_boundary, run.end_boundary):
        if boundary.boundary_element_uid and boundary.boundary_element_uid not in included:
            results.append({"fitting_uid": boundary.boundary_element_uid,
                            "fitting_type": boundary.boundary_kind.value if boundary.boundary_kind else None,
                            "fitting_type_source": Sourced(value=boundary.boundary_kind.value,
                                provenance=Provenance.DERIVED, origin="IFC fitting label at run boundary",
                                unit=None).model_dump(mode="json") if boundary.boundary_kind else None,
                            "side": boundary.side, "status": "REVIEW", "measured_mm": None,
                            "required_mm": None,
                            "reason": "Fitting at the run boundary lacks a complete connected-branch layout or verified connection plane"})
    return results


def place_fitting_first(run: DuctRun, existing: list[float], rules: dict[str, FittingSupportRule],
                        faces: dict[tuple[str, str], FittingFace], usable: list[tuple[float, float]],
                        max_spacing_m: float) -> list[float]:
    """Reuse local supports, add missing fitting supports, then fill straight gaps."""
    if not math.isfinite(max_spacing_m) or max_spacing_m <= 0:
        raise ValueError("Maximum support spacing must be positive and finite")
    stations = sorted(set(existing))
    for _ in range(2):
        missing = [row for row in fitting_checks(run, stations, rules, faces)
                   if row["status"] == "FAIL"]
        if not missing:
            break
        changed = False
        for row in missing:
            limit = rules[row["fitting_type"]].max_distance_m.value
            sides = ("BEFORE", "AFTER") if row["side"] == "NEAREST" else (row["side"],)
            options = []
            for side in sides:
                face = faces.get((row["fitting_uid"], side))
                if face is None or face.connection_source not in ("IFC_PORT", "IFC_ELEMENTS", "PROJECT_VERIFIED"):
                    continue
                segment = next((el for el in run.elements if el.uid == face.segment_uid), None)
                if segment is None:
                    continue
                a = max(segment.station_start, face.station_m.value - limit) if side == "BEFORE" else face.station_m.value
                b = face.station_m.value if side == "BEFORE" else min(segment.station_end, face.station_m.value + limit)
                eligible = [(max(a, lo), min(b, hi)) for lo, hi in usable if max(a, lo) <= min(b, hi) + 1e-9]
                if eligible:
                    station = max(end for _, end in eligible) if side == "BEFORE" else min(start for start, _ in eligible)
                    options.append((abs(station - face.station_m.value), station))
            if not options:
                continue
            _, station = min(options)
            if all(abs(station - prior) > 1e-9 for prior in stations):
                stations.append(station)
                changed = True
        if not changed:
            break
    # Only straight usable intervals are filled. A gap across a fitting that cannot
    # satisfy the spacing limit remains visible to validation instead of being hidden.
    for lo, hi in usable:
        local = sorted(station for station in stations if lo - 1e-9 <= station <= hi + 1e-9)
        for left, right in zip(local, local[1:]):
            count = math.ceil((right - left) / max_spacing_m)
            stations.extend(left + (right - left) * i / count for i in range(1, count))
    return sorted(set(round(station, 6) for station in stations))
