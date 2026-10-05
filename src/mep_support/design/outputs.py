"""Sprint 4 outputs (outputs/design_sprint4/)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..catalog.outputs36 import _w, pick_design_duct, read_system_strings
from ..catalog.s36_logic import S36Bundle, assess_gate, assess_spacing, classify_duct_system, default_mapping, geometry_evidence
from ..catalog.applicability import duct_from_element
from ..domain import MepElement
from ..research.hostgeom import load_hosts
from .tagged import Evidence
from .workflow import DesignParams, design_duct_run

EVIDENCE_TEXT = {
    "VERIFIED_SOURCE_DATA": "printed in a source document and confirmed by a human decision in the verification log",
    "UNVERIFIED_SOURCE_DATA": "printed in / digitised from a source document; not yet human-verified",
    "ENGINEERING_GUIDANCE": "published guidance (here: secondary report of a superseded Finnish card) - context only",
    "EXPERIMENTAL_ASSUMPTION": "chosen by the researcher for this demonstration; NOT manufacturer data and NOT a rule",
    "DERIVED_VALUE": "computed deterministically from tagged inputs or from the IFC geometry",
}


def _html(design: dict, hvac_meshes_note: str, path: Path) -> None:
    import plotly.graph_objects as go

    fig = go.Figure()
    d = design["duct"]["centreline"]
    fig.add_trace(go.Scatter3d(x=[d["start"][0], d["end"][0]], y=[d["start"][1], d["end"][1]], z=[d["start"][2], d["end"][2]], mode="lines", line=dict(width=14, color="#4c78a8"), name="duct centre-line"))
    for k, sp in enumerate(design["supports"]):
        c = sp["centre"]
        for r in sp["rods"]:
            if r["host"]:
                top = r["host"]["hit_point"]
                bot = [r["rod_xy"][0], r["rod_xy"][1], r["channel_bottom_z"]]
                fig.add_trace(go.Scatter3d(x=[bot[0], top[0]], y=[bot[1], top[1]], z=[bot[2], top[2]], mode="lines+markers", line=dict(width=4, color="#e45756"), marker=dict(size=3),
                                           name="rod" if k == 0 and r["side"] == -1 else None, showlegend=k == 0 and r["side"] == -1,
                                           hovertext=f"support {sp['index']}: rod {r['rod_length_m']} m to {r['host']['class']} {r['host']['name']} (GEOMETRIC_HOST_CANDIDATE)"))
        a, b2 = [rr["rod_xy"] for rr in sp["rods"]]
        z = sp["rods"][0]["channel_bottom_z"]
        fig.add_trace(go.Scatter3d(x=[a[0], b2[0]], y=[a[1], b2[1]], z=[z, z], mode="lines", line=dict(width=8, color="#54a24b"), name="FUS channel", showlegend=k == 0,
                                   hovertext=f"support {sp['index']} at {sp['station_m']} m, channel utilisation {sp['channel_check']['utilisation']:.2f} (EXPERIMENTAL load case)"))
    fig.update_layout(title="Sprint 4 demo design: EXPERIMENTAL / UNVERIFIED - not a code-compliant design", scene=dict(aspectmode="data"), margin=dict(l=0, r=0, t=40, b=0))
    path.write_text(fig.to_html(include_plotlyjs="cdn"), encoding="utf-8")


def run_design4(b: S36Bundle, elements: list[MepElement], topo, hvac_ifc: Path, host_paths: list[Path], out: Path, params: DesignParams | None = None) -> dict:
    import ifcopenshell

    out.mkdir(parents=True, exist_ok=True)
    e, sel = pick_design_duct(elements, topo)
    if e is None:
        raise RuntimeError("no suitable rectangular horizontal duct in the extraction")
    meshes = []
    for p in host_paths:
        meshes += load_hosts(ifcopenshell.open(str(p)), p.stem).meshes
    sysstr = read_system_strings(hvac_ifc, e.source.guid)
    names = [str(v) for k, v in sysstr.items() if k.endswith("System Name") or k.endswith("System Type")]
    design = design_duct_run(b, e, meshes, names, params)
    spacing = assess_spacing(b, classify_duct_system(duct_from_element(e).shape, names))
    gate = assess_gate(b, spacing, default_mapping(b), geometry_evidence(b))
    design["selection"] = sel
    design["sprint36_evidence_gate"] = {"classification": gate.classification.value, "blockers": gate.blockers,
                                        "statement": "Sprint 3.6 found the evidence insufficient for a verified design. Sprint 4 proceeds by replacing each blocker with an explicit EXPERIMENTAL_ASSUMPTION; "
                                                     "this does not make the blockers resolved."}
    design["evidence_class_definitions"] = EVIDENCE_TEXT
    design["alignment_note"] = "HVAC and host models were judged LIKELY_ALIGNED in Sprint 2.5 (shared coordinates, not georeferenced); host distances are geometric only"
    _w(out / "design.json", design)
    _w(out / "assumptions_register.json", {"definitions": EVIDENCE_TEXT,
                                           "experimental_assumptions": [t for t in design["tagged_inputs"] if t["evidence"] == Evidence.EXPERIMENTAL_ASSUMPTION.value],
                                           "unverified_source_data": [t for t in design["tagged_inputs"] if t["evidence"] == Evidence.UNVERIFIED_SOURCE_DATA.value],
                                           "engineering_guidance": [t for t in design["tagged_inputs"] if t["evidence"] == Evidence.ENGINEERING_GUIDANCE.value],
                                           "verified_source_data": [t for t in design["tagged_inputs"] if t["evidence"] == Evidence.VERIFIED_SOURCE_DATA.value],
                                           "sensitivity_to_assumed_spacing": design["sensitivity_to_assumed_spacing"]})
    _w(out / "bill_of_materials.json", {"note": "quantities derive from an experimental layout; LVI numbers are identity only (Dahl)", "items": design["bill_of_materials"]})
    _html(design, "", out / "design.html")
    return {"status": design["design_status"], "supports": design["n_supports"], "inputs_by_class": design["evidence_class_counts_of_inputs"],
            "max_channel_utilisation": max(sp["channel_check"]["utilisation"] for sp in design["supports"]),
            "rods_without_host": sum(1 for sp in design["supports"] for r in sp["rods"] if r["host"] is None)}
