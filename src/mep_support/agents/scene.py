"""Semantic 3D scene state for the live view: derived only from deterministic results (run geometry, support geometry, collisions, validation)."""

from __future__ import annotations

from ..runs.spatial import CollisionClass
from ..runs.support_design import CheckStatus, build_support

RUN_COLORS = {"LINEAR_SEGMENT": "#4c78a8", "ELBOW": "#f58518", "TEE": "#b279a2", "TRANSITION": "#9d755d", "OTHER_FITTING": "#72b7b2", "UNKNOWN": "#999999"}


def scene_state(s, layout_id: str | None, note: str = "") -> dict:
    run = s.run
    out: dict = {"note": note, "layout": layout_id, "run": [], "candidates": [], "supports": [], "collisions": [], "obstacles": [], "feasibility": s.scene_extra.get("feasibility", []), "zones": []}
    if run is None:
        return out
    for e in run.elements:
        out["run"].append({"uid": e.uid, "kind": e.kind.value, "name": e.name, "path": e.path, "color": RUN_COLORS.get(e.kind.value, "#999"), "confidence": e.confidence,
                           "station": [round(e.station_start, 3), round(e.station_end, 3)]})
    if s.ctx is not None:
        for z in s.ctx.zones:
            out["zones"].append({"zone_id": z.zone_id, "status": z.status.value, "station": [round(z.station_start, 3), round(z.station_end, 3)]})
    for c in s.scene_extra.get("candidates", []):
        for st, ok in zip(c["stations"], c["feasible"]):
            out["candidates"].append({"candidate": c["candidate_id"], "station": st, "xyz": run.station_to_xyz(st), "feasible": ok})
    if layout_id and s.ctx is not None and layout_id in s.layouts:
        lay = s.layouts[layout_id]
        val = s.validations.get(layout_id)
        failing = {c.subject.split(":")[0] for c in val.checks if c.status == CheckStatus.FAIL} if val else set()
        warn = {c.subject.split(":")[0] for c in val.checks if c.status == CheckStatus.WARN} if val else set()
        guids = set()
        for sup in lay.ordered():
            g = build_support(s.ctx, sup.station)
            state = "PROPOSED" if val is None else "REJECTED" if sup.support_id in failing else "ACCEPTED_WITH_WARNINGS" if sup.support_id in warn else "ACCEPTED"
            rods = []
            for r in g.rods:
                rs = "NO_HOST" if r.host is None else "BLOCKED" if any(c.classification == CollisionClass.BLOCKING for c in r.collisions) else "OK"
                rods.append({"side": r.side, "bottom": [r.xy[0], r.xy[1], r.z_bottom], "top": [r.xy[0], r.xy[1], r.z_top] if r.z_top is not None else None, "state": rs,
                             "host": None if r.host is None else {"class": r.host["class"], "name": r.host["name"], "point": r.host["hit_point"]}, "length_m": r.length_m})
                for c in r.collisions:
                    if c.classification == CollisionClass.BLOCKING:
                        out["collisions"].append({"support": sup.support_id, "subject": c.subject, "at": c.at, "element": f"{c.ifc_class} {c.name or ''}"[:70], "category": c.category})
                        guids.add(c.guid)
            for c in g.channel.collisions:
                if c.classification == CollisionClass.BLOCKING:
                    out["collisions"].append({"support": sup.support_id, "subject": "channel", "at": c.at, "element": f"{c.ifc_class} {c.name or ''}"[:70], "category": c.category})
                    guids.add(c.guid)
            out["supports"].append({"support_id": sup.support_id, "station": sup.station, "state": state, "origin": sup.origin, "relocated": sup.relocation is not None, "centre": g.centre,
                                    "channel": {"a": g.channel.a, "b": g.channel.b}, "rods": rods})
        for m in s.ctx.scene.meshes:
            if m.guid in guids and len(out["obstacles"]) < 30:
                out["obstacles"].append({"guid": m.guid, "name": f"{m.ifc_class} {m.name or ''}"[:60], "bmin": [round(float(v), 3) for v in m.bbox_min], "bmax": [round(float(v), 3) for v in m.bbox_max]})
    return out
