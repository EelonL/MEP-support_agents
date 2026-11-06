"""Experimental, deterministic support study for a selected BIM4LCA duct segment."""

from __future__ import annotations

import math
from pathlib import Path

from mep_support.catalog.applicability import DuctShape, duct_from_element, lookup_duct_mass
from mep_support.catalog.models import RuleType
from mep_support.catalog.outputs36 import read_system_strings
from mep_support.catalog.s36_logic import (assess_gate, assess_spacing, classify_duct_system,
                                           default_mapping, geometry_evidence, load_bundle)
from mep_support.design.outputs import EVIDENCE_TEXT
from mep_support.design.workflow import design_duct_run
from mep_support.design.round_duct import design_round_duct_segment, named_round_duct


ROOT = Path(__file__).resolve().parents[2]


def design_case_segment(analysis: dict, uid: str, progress=lambda _message: None) -> dict:
    """Use the Sprint 4 calculator on one extracted UC1 duct; never borrow Medical Clinic geometry."""
    selected = next((e for ex in analysis["extractions"] for e in ex.elements if e.uid == uid), None)
    if selected is None or uid not in {n["id"] for n in analysis["topology"]["nodes"]}:
        return {"status": "BLOCKED", "reasons": ["Selected IFC element is unavailable in the BIM4LCA analysis."]}
    if selected.source.ifc_class != "IfcDuctSegment":
        return {"status": "BLOCKED", "reasons": ["Select a duct segment; this calculator does not design cable-tray supports."], "element_uid": uid}

    desc = duct_from_element(selected)
    reasons = []
    round_study = desc.shape == DuctShape.ROUND or (desc.shape == DuctShape.UNKNOWN and named_round_duct(selected))
    if desc.shape == DuctShape.UNKNOWN and not round_study:
        reasons.append("IFC width and height or round diameter are required; missing dimensions are not estimated.")
    elif desc.shape == DuctShape.ROUND and desc.diameter_mm is not None and desc.diameter_mm.value <= 0:
        reasons.append("A positive IFC round diameter is required; missing dimensions are not estimated.")
    elif desc.shape == DuctShape.RECTANGULAR and (desc.width_mm is None or desc.height_mm is None):
        reasons.append("Rectangular IFC width and height are required; missing dimensions are not estimated.")
    if desc.horizontal is False:
        reasons.append("The measured axis is not horizontal (more than 5° slope); this calculator handles horizontal segments only.")
    elif desc.horizontal is None:
        reasons.append("No measured axis is available to confirm horizontal orientation; this calculator requires one.")
    if selected.derived.start is None or selected.derived.end is None or selected.derived.bbox_min is None or selected.derived.bbox_max is None:
        reasons.append("The IFC segment has insufficient derived geometry for support placement.")
    elif math.dist(selected.derived.start.value, selected.derived.end.value) <= 0:
        reasons.append("The measured duct axis has zero length; no support positions can be calculated.")
    if reasons:
        return {"status": "BLOCKED", "reasons": reasons, "element_uid": uid}

    if round_study:
        progress("Loading slab and beam geometry from the selected IFC")
        import ifcopenshell
        from mep_support.research.hostgeom import load_hosts

        ex = next(ex for ex in analysis["extractions"] if any(e.uid == uid for e in ex.elements))
        host_load = load_hosts(ifcopenshell.open(str(Path(ex.path))), ex.model_id, classes=("IfcSlab", "IfcBeam"))
        progress("Calculating round duct candidate stations and host geometry")
        try:
            design = design_round_duct_segment(load_bundle(ROOT), selected, host_load.meshes)
        except (RuntimeError, ValueError, KeyError) as exc:
            return {"status": "BLOCKED", "element_uid": uid,
                    "reasons": [f"Round duct study could not complete: {exc}"]}
        design["evidence_class_definitions"] = EVIDENCE_TEXT
        return {"status": "UNRESOLVED", "element_uid": uid, "design": design,
                "host_counts": host_load.counts, "hosts_with_geometry": host_load.loaded,
                "validation_notes": ["Candidate stations use an experimental spacing assumption; ETS NORD NORDduct product identity is unconfirmed.",
                                     "Only one segment is studied; ends are not confirmed to be joints and adjacent fittings are not designed.",
                                     "The host ray is geometric only; no hanger, anchor, duct mass, load or capacity has been selected or checked.",
                                     "No claim is made that the output is a code-compliant design."]}

    progress("Checking documented product and duct-mass evidence")
    bundle = load_bundle(ROOT)
    mass = lookup_duct_mass(bundle.walraven.rules_for(RuleType.DUCT_MASS_PER_LENGTH),
                            desc.width_mm.value, desc.height_mm.value)
    if mass.status.value != "EXACT":
        return {"status": "BLOCKED", "element_uid": uid,
                "reasons": ["No exact duct mass entry exists for this IFC size in the available Walraven table; loads and capacity cannot be calculated."],
                "duct_size_mm": [desc.width_mm.value, desc.height_mm.value], "mass_lookup_status": mass.status.value}

    ex = next(ex for ex in analysis["extractions"] if any(e.uid == uid for e in ex.elements))
    path = Path(ex.path)
    strings = read_system_strings(path, selected.source.guid)
    names = [s.name for s in selected.source.systems if s.name]
    names += [str(value) for key, value in strings.items() if key.endswith("System Name") or key.endswith("System Type")]
    duct_system = classify_duct_system(desc.shape, names)
    if duct_system.value != "NORMAL_VENTILATION_RECTANGULAR":
        return {"status": "BLOCKED", "element_uid": uid,
                "reasons": [f"The IFC system is {duct_system.value}; the available experimental assumptions are for normal ventilation ducts only."]}

    progress("Loading slab and beam geometry from the selected IFC")
    import ifcopenshell
    from mep_support.research.hostgeom import load_hosts

    host_load = load_hosts(ifcopenshell.open(str(path)), ex.model_id, classes=("IfcSlab", "IfcBeam"))
    progress("Calculating support layout, loads, channel checks and host candidates")
    try:
        design = design_duct_run(bundle, selected, host_load.meshes, names)
    except (RuntimeError, ValueError, StopIteration, KeyError) as exc:
        return {"status": "BLOCKED", "element_uid": uid, "reasons": [f"Deterministic design could not complete: {exc}"],
                "host_counts": host_load.counts, "hosts_with_geometry": host_load.loaded}

    spacing = assess_spacing(bundle, duct_system)
    gate = assess_gate(bundle, spacing, default_mapping(bundle), geometry_evidence(bundle))
    design["sprint36_evidence_gate"] = {"classification": gate.classification.value, "blockers": gate.blockers}
    design["evidence_class_definitions"] = EVIDENCE_TEXT
    design["model_scope"] = "BIM4LCA selected IFC duct segment; slab and beam hosts from the same IFC only"
    return {"status": "UNRESOLVED", "element_uid": uid, "design": design,
            "host_counts": host_load.counts, "hosts_with_geometry": host_load.loaded,
            "validation_notes": ["Only one duct segment is studied; supports across fittings and neighbouring elements are not designed.",
                                 "Host hits are geometric candidates, not approved fixings; structural fixing and anchor capacities are unknown.",
                                 "Rod tension capacity and rod-path clashes with other services are not checked.",
                                 "Spacing, load case, rod count and duct insulation are experimental assumptions.",
                                 "No claim is made that the output is a code-compliant design."]}
