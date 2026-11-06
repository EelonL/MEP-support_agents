"""3D scene state for the pipe demo (same JSON shape as the duct scene, plus braces and bends)."""

from __future__ import annotations

from ..runs.spatial import CollisionClass
from ..runs.support_design import CheckStatus
from .design import build_pipe_support
from .model import PipeOrientation

ORIENT_COLOR = {"HORIZONTAL": "#4c78a8", "VERTICAL": "#e45756", "SLOPED": "#f58518", "UNKNOWN": "#999999"}


def pipe_scene(s, layout_id: str | None, note: str = "") -> dict:
    run = s.pipe_run
    out: dict = {"note": note, "layout": layout_id, "mode": "pipe", "run": [], "candidates": [], "supports": [], "collisions": [], "obstacles": [], "host_meshes": [], "zones": [], "braces": [], "bends": [], "feasibility": []}
    if run is None:
        return out
    for e in run.base.elements:
        o = run.orientation_of_elements.get(e.uid, PipeOrientation.SLOPED)
        color = "#b279a2" if e.kind.value != "LINEAR_SEGMENT" else ORIENT_COLOR[o.value]
        out["run"].append({"uid": e.uid, "kind": e.kind.value, "name": e.name, "path": e.path, "color": color, "confidence": e.confidence, "station": [round(e.station_start, 3), round(e.station_end, 3)], "orientation": o.value,
                           "radius_m": run.outside_diameter_mm / 2000 if e.kind.value == "LINEAR_SEGMENT" and run.outside_diameter_mm is not None else None,
                           "diameter_source": run.outside_diameter_source if e.kind.value == "LINEAR_SEGMENT" else None})
    if s.ctx is not None:
        for z in s.ctx.zones:
            out["zones"].append({"zone_id": z.zone_id, "status": z.status.value, "station": [round(z.station_start, 3), round(z.station_end, 3)]})
    for c in s.scene_extra.get("candidates", []):
        for st, ok in zip(c["stations"], c["feasible"]):
            out["candidates"].append({"candidate": c["candidate_id"], "station": st, "xyz": run.base.station_to_xyz(st), "feasible": ok})
    for b in s.bends:
        out["bends"].append({"xyz": b.xyz, "force_n": b.force_vector_n, "horizontal_n": b.horizontal_n})
    if layout_id and s.ctx is not None and layout_id in s.layouts:
        lay = s.layouts[layout_id]
        val = s.validations.get(layout_id)
        failing = {c.subject.split(":")[0] for c in val.checks if c.status == CheckStatus.FAIL} if val else set()
        warn = {c.subject.split(":")[0] for c in val.checks if c.status == CheckStatus.WARN} if val else set()
        guids = set()
        host_guids = set()
        for sup in lay.ordered():
            g = build_pipe_support(s.ctx, sup.station)
            state = "PROPOSED" if val is None else "REJECTED" if sup.support_id in failing else "ACCEPTED_WITH_WARNINGS" if sup.support_id in warn else "ACCEPTED"
            r = g.rods[0]
            rs = "NO_HOST" if r.host is None else "BLOCKED" if any(c.classification == CollisionClass.BLOCKING for c in r.collisions) else "OK"
            rods = [{"side": "CENTRE", "bottom": [r.xy[0], r.xy[1], r.z_bottom], "top": [r.xy[0], r.xy[1], r.z_top] if r.z_top is not None else None, "state": rs,
                     "host": None if r.host is None else {"class": r.host["class"], "name": r.host["name"], "point": r.host["hit_point"]}, "length_m": r.length_m}]
            if r.host is not None:
                host_guids.add(r.host["guid"])
            for c in list(r.collisions) + list(g.clamp.collisions):
                if c.classification == CollisionClass.BLOCKING:
                    out["collisions"].append({"support": sup.support_id, "subject": c.subject, "at": c.at, "element": f"{c.ifc_class} {c.name or ''}"[:70], "category": c.category})
                    guids.add(c.guid)
            out["supports"].append({"support_id": sup.support_id, "station": sup.station, "state": state, "origin": sup.origin, "relocated": sup.relocation is not None, "centre": g.centre, "channel": {"a": g.clamp.a, "b": g.clamp.b}, "rods": rods})
        if s.wh is not None and layout_id in s.braces_designed:
            from .bracing import plan_braces

            plan = plan_braces(s.ctx, lay)
            for sp in plan.supports:
                b = sp.selected
                if b is not None:
                    out["braces"].append({"support_id": sp.support_id, "start": b.start, "end": b.end, "state": "SELECTED", "axial_n": b.axial_force_n, "angle_deg": b.actual_angle_deg, "sense": b.axial_sense})
                else:
                    c0 = next((c for c in sp.candidates), None)
                    if c0 is not None:
                        out["braces"].append({"support_id": sp.support_id, "start": c0.start, "end": c0.end or c0.start, "state": "NONE_FEASIBLE", "axial_n": None, "angle_deg": None, "sense": None})
                    for c in sp.candidates:
                        for col in c.collisions:
                            if col.classification == CollisionClass.BLOCKING:
                                guids.add(col.guid)
        for m in s.ctx.scene.meshes:
            if m.guid in guids and len(out["obstacles"]) < 30:
                out["obstacles"].append({"guid": m.guid, "name": f"{m.ifc_class} {m.name or ''}"[:60], "bmin": [round(float(v), 3) for v in m.bbox_min], "bmax": [round(float(v), 3) for v in m.bbox_max]})
            if m.guid in host_guids and len(out["host_meshes"]) < 4 and len(m.faces) <= 1500 and len(m.verts) <= 1500:
                out["host_meshes"].append({"guid": m.guid, "name": f"{m.ifc_class} {m.name or ''}"[:60], "vertices": m.verts.round(3).tolist(), "faces": m.faces.tolist()})
    return out
