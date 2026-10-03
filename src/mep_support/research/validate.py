"""Orchestration for validation against real IFC datasets (Sprint 2.5)."""

from __future__ import annotations

import itertools
from pathlib import Path

import ifcopenshell
import numpy as np

from .alignment import ModelProfile, compare, profile_model
from .cache import cached_extraction
from .host_feasibility import FeasibilityConfig, run_feasibility
from .hostgeom import HostLoadResult, HostMesh, load_hosts


def _model_ids(paths: list[Path]) -> list[str]:
    return [p.stem for p in paths]


def _bbox(extraction, host_load: HostLoadResult | None):
    los, his, src = [], [], []
    if extraction is not None and extraction.elements:
        for e in extraction.elements:
            if e.derived.bbox_min:
                los.append(e.derived.bbox_min.value)
                his.append(e.derived.bbox_max.value)
        if los:
            src.append(f"{len(los)} MEP elements")
    if host_load is not None and host_load.meshes:
        los += [m.bbox_min.tolist() for m in host_load.meshes]
        his += [m.bbox_max.tolist() for m in host_load.meshes]
        src.append(f"{len(host_load.meshes)} host elements (slab/beam/wall/column)")
    if not los:
        return None, None, ""
    return np.min(los, axis=0), np.max(los, axis=0), " + ".join(src)


def align_models(paths: list[Path], cache_dir: Path | None = None) -> tuple[dict, dict[str, HostLoadResult]]:
    profiles: list[ModelProfile] = []
    hosts: dict[str, HostLoadResult] = {}
    for p, mid in zip(paths, _model_ids(paths)):
        ifc = ifcopenshell.open(str(p))
        has_mep = bool(ifc.by_type("IfcDistributionFlowElement"))
        extraction = cached_extraction(p, cache_dir, mid) if has_mep else None
        hl = load_hosts(ifc, mid)
        hosts[mid] = hl
        lo, hi, src = _bbox(extraction, hl)
        profiles.append(profile_model(ifc, mid, str(p), lo, hi, src))
    pairs = [compare(a, b) for a, b in itertools.combinations(profiles, 2)]
    return {"models": [pr.as_dict() for pr in profiles], "pairs": pairs}, hosts


def host_feasibility(
    mep_path: Path, host_paths: list[Path], cache_dir: Path | None, cfg: FeasibilityConfig,
    alignment: dict | None = None, host_loads: dict[str, HostLoadResult] | None = None,
) -> tuple[dict, list[HostMesh]]:
    extraction = cached_extraction(mep_path, cache_dir, mep_path.stem)
    meshes: list[HostMesh] = []
    host_summary = {}
    for p in host_paths:
        hl = (host_loads or {}).get(p.stem) or load_hosts(ifcopenshell.open(str(p)), p.stem)
        meshes += hl.meshes
        host_summary[p.stem] = {"counts": hl.counts, "loaded": hl.loaded,
                                "without_geometry": {k: len(v) for k, v in hl.failed.items()},
                                "without_geometry_guids_sample": {k: v[:5] for k, v in hl.failed.items() if v}}
    report = run_feasibility(extraction.elements, meshes, cfg, host_summary, alignment)
    report["mep_model"] = mep_path.stem
    return report, meshes


def ifc_edge_consistency(extraction, topo) -> dict:
    """Is IFC-stated connectivity geometrically plausible?

    For every IFC edge touching a linear segment, two distances to the other element's bounding box
    (0 = touching/inside): from the nearer of the segment's two *ends*, and from the whole *centre-line* (sampled
    every ~50 mm). Takeoffs/taps join a duct's side, so only the centre-line distance is expected to be small for
    those; large values for both mean the IFC connection and the geometry disagree.
    """
    els = {e.uid: e for e in extraction.elements} if not isinstance(extraction, list) else {
        e.uid: e for r in extraction for e in r.elements}
    dists, line_dists, skipped = [], [], 0
    for u, v, d in topo.graph.edges(data=True):
        if d["source"] == "GEOMETRIC_INFERENCE":
            continue
        for a, b in ((u, v), (v, u)):
            ea, eb = els[a], els[b]
            if not (ea.is_linear and ea.derived.start and eb.derived.bbox_min):
                continue
            lo, hi = np.array(eb.derived.bbox_min.value), np.array(eb.derived.bbox_max.value)
            best = min(
                float(np.linalg.norm(np.maximum(np.maximum(lo - np.array(p.value), np.array(p.value) - hi), 0)))
                for p in (ea.derived.start, ea.derived.end)
            )
            dists.append(best)
            s0, s1 = np.array(ea.derived.start.value), np.array(ea.derived.end.value)
            n = max(int(np.linalg.norm(s1 - s0) / 0.05), 2) + 1
            pts = s0 + (s1 - s0) * np.linspace(0, 1, n)[:, None]
            gap = np.maximum(np.maximum(lo - pts, pts - hi), 0)
            line_dists.append(float(np.linalg.norm(gap, axis=1).min()))
            break
        else:
            skipped += 1
    if not dists:
        return {"ifc_edges_with_a_segment": 0, "edges_without_usable_geometry": skipped}
    x, y = np.array(dists), np.array(line_dists)
    return {
        "ifc_edges_with_a_segment": len(x), "edges_without_usable_geometry": skipped,
        "segment_end_to_neighbour_bbox_distance_m": {
            "median": round(float(np.median(x)), 4), "p90": round(float(np.percentile(x, 90)), 4),
            "p99": round(float(np.percentile(x, 99)), 4), "max": round(float(x.max()), 3)},
        "end_fraction_within_25mm": round(float((x <= 0.025).mean()), 4),
        "end_fraction_within_100mm": round(float((x <= 0.1).mean()), 4),
        "end_edges_beyond_500mm": int((x > 0.5).sum()),
        "centreline_to_neighbour_bbox_distance_m": {
            "median": round(float(np.median(y)), 4), "p90": round(float(np.percentile(y, 90)), 4),
            "p99": round(float(np.percentile(y, 99)), 4), "max": round(float(y.max()), 3)},
        "centreline_fraction_within_25mm": round(float((y <= 0.025).mean()), 4),
        "centreline_fraction_within_100mm": round(float((y <= 0.1).mean()), 4),
        "centreline_edges_beyond_500mm": int((y > 0.5).sum()),
        "interpretation": "end distance large but centre-line distance ~0 means the IFC connection is at the side of "
                          "the segment (takeoff/tap/tee), not at an end.",
    }


def evaluate_inference_against_ifc(extraction, config=None) -> dict:
    """Score geometric inference against IFC-stated connectivity on the SAME model.

    Ports and element relations are stripped, the geometric inference runs on its own, and its edges are compared
    with the edges IFC states. Meaningful only for models that carry IFC connectivity; it measures how well the
    inference would do on a port-less model of similar modelling style. IFC connectivity is treated as ground
    truth, which it is not guaranteed to be (see ``ifc_edge_consistency``).
    """
    from collections import Counter

    from ..topology.builder import build_topology

    truth = build_topology(extraction, config)
    t_pairs = {frozenset((u, v)) for u, v, d in truth.graph.edges(data=True) if d["source"] != "GEOMETRIC_INFERENCE"}
    stripped = extraction.model_copy(deep=True)
    for e in stripped.elements:
        e.source.ports = []
        e.source.connected_element_guids = []
    inf = build_topology(stripped, config)
    rows = []
    for u, v, d in inf.graph.edges(data=True):
        rows.append((frozenset((u, v)), d["kind"], d["confidence"], bool(d.get("ambiguous"))))
    i_pairs = {r[0] for r in rows}
    tp = i_pairs & t_pairs

    def score(sel):
        pairs = {r[0] for r in rows if sel(r)}
        hit = len(pairs & t_pairs)
        return {"inferred_pairs": len(pairs), "true_positive": hit,
                "precision": round(hit / len(pairs), 4) if pairs else None}

    kinds = sorted({r[1] for r in rows})
    return {
        "ifc_connected_pairs_ground_truth": len(t_pairs),
        "inferred_pairs": len(i_pairs),
        "recovered_ground_truth_pairs": len(tp),
        "recall": round(len(tp) / len(t_pairs), 4) if t_pairs else None,
        "precision_all": round(len(tp) / len(i_pairs), 4) if i_pairs else None,
        "precision_unambiguous": score(lambda r: not r[3]),
        "precision_ambiguous": score(lambda r: r[3]),
        "by_kind": {k: score(lambda r, k=k: r[1] == k) for k in kinds},
        "by_confidence": {c: score(lambda r, c=c: r[2] == c) for c in ("HIGH", "MEDIUM", "LOW")},
        "edge_counts": dict(Counter(r[1] for r in rows)),
        "components_ground_truth": len(truth.diagnostics.components),
        "components_inferred": len(inf.diagnostics.components),
    }
