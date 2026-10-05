"""Restraint plan for a layout: bend loads -> nearest gravity support -> diagonal brace candidates -> combined reaction at the support assembly."""

from __future__ import annotations

import numpy as np
from pydantic import BaseModel, Field

from ..runs.support_design import Layout
from .restraint import (BendForce, BraceGeometryCandidate, BraceParams, BraceStatus, CombinedReaction, SupportRestraintLoad, assign_bend_loads, brace_candidates, combined_reaction, select_brace)


class SupportBracePlan(BaseModel):
    support_id: str
    load: SupportRestraintLoad
    candidates: list[BraceGeometryCandidate]
    selected: BraceGeometryCandidate | None
    reaction: CombinedReaction
    n_valid: int
    n_rejected: int
    rejection_summary: dict[str, int] = Field(default_factory=dict)


class BracePlan(BaseModel):
    layout_id: str
    supports: list[SupportBracePlan]
    unassigned_bends: list[dict]
    vertical_components: list[dict]  # bend forces with a vertical component that only the (unresolved) riser design can carry


def plan_braces(ctx, layout: Layout) -> BracePlan:
    from .design import build_pipe_support, design_chains, chain_of, tributary_chain

    key = ("braces", tuple(round(x, 4) for x in layout.stations()))
    if key in ctx.cache:
        plan = ctx.cache[key]
        return plan.model_copy(update={"layout_id": layout.layout_id})
    chains = design_chains(ctx.zones, ctx.run.total_length_m)
    sups = layout.ordered()
    xs = [s.station for s in sups]
    geoms = {s.support_id: build_pipe_support(ctx, s.station) for s in sups}
    supports_in = [(s.support_id, s.station, geoms[s.support_id].direction) for s in sups]
    chain_idx = lambda x: next((i for i, c in enumerate(chains) if c[0] - 1e-9 <= x <= c[1] + 1e-9), None)
    loads, unassigned = assign_bend_loads(ctx.bends, supports_in, chain_idx)
    trib = dict(zip([s.support_id for s in sups], tributary_chain(ctx, xs))) if xs else {}
    gq, open_cases = ctx.gravity_line_load_n_per_m, ctx.gravity_open_cases
    out = []
    for ld in loads:
        g = geoms[ld.support_id]
        r = g.rods[0]
        if r.z_bottom is None:
            continue
        start = np.array([g.centre[0], g.centre[1], r.z_bottom + ctx.brace_params.attach_height_m])
        W = None if gq is None else gq * trib.get(ld.support_id, 0.0)
        cands = brace_candidates(ctx.scene, ld.support_id, start, ld, ctx.brace_params, ctx.params.warn_clearance_m, gravity_n=W)
        sel = select_brace(cands)
        react = combined_reaction(ld.support_id, ld.station, W, bool(open_cases), ld, sel)
        rej: dict[str, int] = {}
        for c in cands:
            if c.status == BraceStatus.REJECTED:
                for why in c.reasons:
                    k = why.split(" by ")[0] if why.startswith("path blocked") else why[:60]
                    rej[k] = rej.get(k, 0) + 1
        out.append(SupportBracePlan(support_id=ld.support_id, load=ld, candidates=cands, selected=sel, reaction=react, n_valid=sum(1 for c in cands if c.status == BraceStatus.VALID),
                                    n_rejected=sum(1 for c in cands if c.status == BraceStatus.REJECTED), rejection_summary=rej))
    vert = [{"bend": b.bend_uid, "station": b.station, "vertical_n": b.vertical_n, "note": "carried by the riser design, which is UNRESOLVED_VERTICAL_SUPPORT_DESIGN"} for b in ctx.bends if abs(b.vertical_n) >= 1.0]
    plan = BracePlan(layout_id=layout.layout_id, supports=out, unassigned_bends=unassigned, vertical_components=vert)
    ctx.cache[key] = plan
    return plan
