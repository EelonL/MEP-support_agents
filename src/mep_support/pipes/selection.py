"""Deterministic ranking of candidate pipe runs from the real model. The score is a documented weighted sum of explicit criteria; the highest eligible score wins."""

from __future__ import annotations

from collections import Counter

import numpy as np
from pydantic import BaseModel, Field

from ..catalog.pipe_catalog import CatalogueRow
from ..domain import ElementCategory, MepElement
from ..runs.model import RunElementKind
from .model import PipeOrientation, PipeRun, build_pipe_run
from .products import ClampQuery, Compatibility, InsulationState, find_compatible_pipe_clamps
from .props import PipeProps
from .rules import Contents, RuleBase, SupportMode, lookup_horizontal_spacing

WEIGHTS = {"length": 0.25, "bends": 0.15, "horizontal_share": 0.15, "spacing_rule": 0.15, "clamp_exists": 0.10, "clear_boundaries": 0.10, "nearby_structure": 0.10}
MIN_HORIZONTAL_LENGTH_M = 6.0  # a run must be long enough to need more than one support (the lowest guidance spacing used is 5.3 m)


class RunCandidate(BaseModel):
    run_id: str
    seed_uid: str
    system_type: str | None
    material: str | None
    outside_diameter_mm: float | None
    insulation_state: str
    total_length_m: float
    n_segments: int
    n_fittings: int
    fitting_kinds: dict[str, int]
    lengths_by_orientation_m: dict[str, float]
    start_boundary: str | None
    end_boundary: str | None
    connectivity: str
    eligible: bool
    ineligible_reasons: list[str] = Field(default_factory=list)
    components: dict[str, float] = Field(default_factory=dict)
    score: float = 0.0
    spacing_rule_status: str | None = None
    compatible_clamps: int = 0
    host_fraction: float | None = None


def _bclear(kind) -> float:
    return 0.5 if kind in (RunElementKind.TEE, RunElementKind.ELBOW, RunElementKind.TRANSITION) or (kind is not None and kind.value == "OTHER_FITTING") else 0.0


def score_run(run: PipeRun, rb: RuleBase, rows: list[CatalogueRow], host_fraction: float | None) -> RunCandidate:
    base = run.base
    lens = run.lengths_by_orientation()
    kinds = Counter(e.kind.value for e in base.fittings)
    elbows = kinds.get("ELBOW", 0)
    reasons = []
    od = run.outside_diameter_mm
    if od is None:
        reasons.append("outside diameter not stated by the IFC")
    if run.material is None:
        reasons.append("pipe material not stated by the IFC")
    if run.material is not None and od is not None and lookup_horizontal_spacing(rb, run.material, od, Contents(run.contents), "UNINSULATED", SupportMode.PINNED).status == "UNRESOLVED":
        reasons.append("no support-spacing evidence path for this pipe (the reference case needs a steel pipe with known contents so the spacing workflow can be exercised; a pipe without a rule would only test the UNRESOLVED branch)")
    if lens["HORIZONTAL"] < MIN_HORIZONTAL_LENGTH_M:
        reasons.append(f"horizontal length {lens['HORIZONTAL']:.1f} m < {MIN_HORIZONTAL_LENGTH_M:g} m: too short to need several supports")
    contents = Contents(run.contents)
    sp = lookup_horizontal_spacing(rb, run.material, od, contents, run.insulation_state if run.insulation_state in ("UNINSULATED",) else "UNINSULATED", SupportMode.PINNED)
    comps = 0
    if od is not None:
        q = ClampQuery(outside_diameter_mm=od, pipe_material=run.material, insulation_state=InsulationState(run.insulation_state), orientation=PipeOrientation.HORIZONTAL, required_connection="M10")
        comps = sum(1 for a in find_compatible_pipe_clamps(rows, q) if a.result == Compatibility.COMPATIBLE)
    comp = {
        "length": min(lens["HORIZONTAL"] / 15.0, 1.0),
        "bends": 0.0 if elbows == 0 else 1.0 if elbows <= 6 else max(0.0, 1 - (elbows - 6) / 8),
        "horizontal_share": min((lens["HORIZONTAL"] / max(base.total_length_m, 1e-9)) / 0.6, 1.0),
        "spacing_rule": 1.0 if sp.status != "UNRESOLVED" else 0.0,
        "clamp_exists": 1.0 if comps else 0.0,
        "clear_boundaries": (_bclear(base.start_boundary.boundary_kind) + _bclear(base.end_boundary.boundary_kind)),
        "nearby_structure": host_fraction if host_fraction is not None else 0.0,
    }
    score = sum(WEIGHTS[k] * v for k, v in comp.items())
    return RunCandidate(run_id=run.run_id, seed_uid=base.seed_uid, system_type=run.system_type, material=run.material, outside_diameter_mm=od, insulation_state=run.insulation_state, total_length_m=round(base.total_length_m, 3),
                        n_segments=len(base.segments), n_fittings=len(base.fittings), fitting_kinds=dict(kinds), lengths_by_orientation_m=lens,
                        start_boundary=f"{base.start_boundary.boundary_kind.value if base.start_boundary.boundary_kind else 'NONE'}: {base.start_boundary.reason[:70]}",
                        end_boundary=f"{base.end_boundary.boundary_kind.value if base.end_boundary.boundary_kind else 'NONE'}: {base.end_boundary.reason[:70]}", connectivity=run.connectivity_provenance[:60],
                        eligible=not reasons, ineligible_reasons=reasons, components={k: round(v, 3) for k, v in comp.items()}, score=round(score, 4), spacing_rule_status=sp.status, compatible_clamps=comps, host_fraction=host_fraction)


def enumerate_runs(elements: list[MepElement], topo, props: dict[str, PipeProps], materials: tuple[str, ...] | None = None) -> dict[str, PipeRun]:
    """One PipeRun per distinct set of IFC elements, reconstructed from every well-formed pipe segment (a run reached from two ends is kept once)."""
    from .model import known_graph

    kg = known_graph(topo)  # built once: the graph has ~16k nodes
    by = {e.uid: e for e in elements}
    runs: dict[frozenset, PipeRun] = {}
    covered: set[str] = set()  # seeds already inside a reconstructed run are skipped (the same run reached from its other end is the same set of elements)
    for e in elements:
        if e.category != ElementCategory.SEGMENT or e.uid is None:
            continue
        p = props.get(e.source.guid)
        if p is None or (materials and p.material not in materials) or e.derived.axis_quality != "HIGH" or e.source.dimensions.diameter is None:
            continue
        if e.source.guid in covered:
            continue
        try:
            r = build_pipe_run(elements, topo, e.uid, props, graph=kg, element_by_uid=by)
        except Exception:
            continue
        key = frozenset(r.ifc_guids)
        covered |= set(r.ifc_guids)
        if key not in runs or r.run_id < runs[key].run_id:
            runs[key] = r
    return {r.run_id: r for r in runs.values()}


def rank_candidates(runs: dict[str, PipeRun], rb: RuleBase, rows: list[CatalogueRow], host_fraction_fn=None) -> list[RunCandidate]:
    out = [score_run(r, rb, rows, host_fraction_fn(r) if host_fraction_fn else None) for r in runs.values()]
    out.sort(key=lambda c: (not c.eligible, -c.score, c.run_id))
    return out


def host_fraction_fn(scene, step_m: float = 1.0, max_up_m: float = 3.0):
    """Share of 1 m stations on the horizontal segments of a run that have a structural host candidate within the longest documented rod (3 m) above the pipe."""
    def fn(run: PipeRun) -> float:
        hits = tot = 0
        for el in run.base.segments:
            if run.orientation_of_elements[el.uid] != PipeOrientation.HORIZONTAL:
                continue
            n = max(1, int(el.length // step_m))
            for k in range(n):
                x = el.station_start + (k + 0.5) * el.length / n
                c = np.array(run.base.station_to_xyz(x))
                tot += 1
                if scene.first_hit_up(np.array([c[0], c[1], c[2] + (run.outside_diameter_mm or 0) / 2000 + 0.02]), max_up=max_up_m) is not None:
                    hits += 1
        return hits / tot if tot else 0.0
    return fn

