"""Experimental, deterministic support study for a selected BIM4LCA duct segment."""

from __future__ import annotations

import math
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from mep_support.catalog.applicability import DuctShape, duct_from_element, lookup_duct_mass
from mep_support.catalog.models import RuleType
from mep_support.catalog.outputs36 import read_system_strings
from mep_support.catalog.s36_models import InstallationStatement
from mep_support.catalog.s36_logic import (assess_gate, assess_spacing, classify_duct_system,
                                           default_mapping, geometry_evidence, load_bundle)
from mep_support.design.outputs import EVIDENCE_TEXT
from mep_support.design.workflow import design_duct_run
from mep_support.design.round_duct import design_round_duct_segment, named_round_duct
from .data import element_for_study
from .focus import duct_choices
from .fitting_layout import round_elbow_candidates
from .ifc_probe import has_overhead_host_entities, has_study_system_properties
from .cache import cache_path, read_cache, write_cache


ROOT = Path(__file__).resolve().parents[2]


def _design_case_segment(analysis: dict, uid: str, progress=lambda _message: None,
                        host_cache: dict | None = None, bundle_cache: dict | None = None,
                        ifc_cache: dict | None = None, study_source=None,
                        topology_ids: set[str] | None = None,
                        host_index_cache: dict | None = None,
                        probe_cache: dict | None = None) -> dict:
    """Use the Sprint 4 calculator on one extracted UC1 duct; never borrow Medical Clinic geometry."""
    study_source = study_source if study_source is not None else element_for_study(analysis, uid)
    selected = study_source[0] if study_source is not None else None
    if selected is None or uid not in (topology_ids if topology_ids is not None else
                                       {n["id"] for n in analysis["topology"]["nodes"]}):
        return {"status": "REVIEW", "reasons": ["Selected IFC element is unavailable in the BIM4LCA analysis."]}
    if selected.source.ifc_class != "IfcDuctSegment":
        return {"status": "REVIEW", "reasons": ["Select a duct segment; this calculator does not design cable-tray supports."], "element_uid": uid}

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
        return {"status": "REVIEW", "reasons": reasons, "element_uid": uid}

    ifc_cache = {} if ifc_cache is None else ifc_cache
    probe_cache = {} if probe_cache is None else probe_cache

    def probe(kind: str, path: Path) -> bool:
        key = (str(path), kind)
        if key not in probe_cache:
            state = path.stat()
            entry = cache_path("study_probe", ((str(path), state.st_mtime_ns, state.st_size),), case=kind)
            saved = read_cache(entry)
            if saved is not None and isinstance(saved.get("found"), bool):
                probe_cache[key] = saved["found"]
            else:
                probe_cache[key] = (has_overhead_host_entities(path) if kind == "host" else
                                    has_study_system_properties(path))
                try:
                    write_cache(entry, {"found": probe_cache[key]})
                except OSError:
                    pass
        return probe_cache[key]

    def selected_ifc():
        import ifcopenshell

        _, path, _ = study_source
        key = str(path)
        if key in ifc_cache:
            return ifc_cache[key]
        model = ifcopenshell.open(key)
        ifc_cache[key] = model
        return model

    def hosts_for_selected_ifc():
        from mep_support.research.hostgeom import HostLoadResult, load_hosts

        _, path, model_id = study_source
        key = str(path)
        if host_cache is not None and key in host_cache:
            return host_cache[key]
        if probe("host", path):
            loaded = load_hosts(selected_ifc(), model_id, classes=("IfcSlab", "IfcBeam"))
        else:
            loaded = HostLoadResult(meshes=[], counts={"IfcSlab": 0, "IfcBeam": 0},
                                    loaded={"IfcSlab": 0, "IfcBeam": 0},
                                    failed={"IfcSlab": [], "IfcBeam": []})
        if host_cache is not None:
            host_cache[key] = loaded
        return loaded

    def bundle_for_case():
        if bundle_cache is not None and "bundle" in bundle_cache:
            return bundle_cache["bundle"]
        bundle = load_bundle(ROOT)
        if bundle_cache is not None:
            bundle_cache["bundle"] = bundle
        return bundle

    def round_context_for_case():
        """Round geometry needs no Fischer/Walraven catalog to place study stations."""
        if bundle_cache is not None and "round_context" in bundle_cache:
            return bundle_cache["round_context"]
        path = ROOT / "data/manufacturers/etsnord/normalized/statements.json"
        try:
            statements = [InstallationStatement.model_validate(row)
                          for row in json.loads(path.read_text(encoding="utf-8"))]
            context = (SimpleNamespace(statements=statements), None)
        except (OSError, ValueError) as exc:
            context = (SimpleNamespace(statements=[]),
                       f"Optional ETS NORD statement context unavailable: {exc}")
        if bundle_cache is not None:
            bundle_cache["round_context"] = context
        return context

    def host_index_for_selected_ifc(host_load):
        from mep_support.research.host_feasibility import _Hosts

        key = str(study_source[1])
        if host_index_cache is not None and key in host_index_cache:
            return host_index_cache[key]
        index = _Hosts(host_load.meshes)
        if host_index_cache is not None:
            host_index_cache[key] = index
        return index

    if round_study:
        progress("Loading slab and beam geometry from the selected IFC")
        host_load = hosts_for_selected_ifc()
        progress("Calculating round duct candidate stations and host geometry")
        round_context, context_note = round_context_for_case()
        try:
            fitting_candidates = round_elbow_candidates(analysis, uid, 0.30)
            design = design_round_duct_segment(round_context, selected, host_load.meshes,
                                               host_index=host_index_for_selected_ifc(host_load),
                                               fitting_candidates=fitting_candidates)
        except (RuntimeError, ValueError, KeyError) as exc:
            return {"status": "REVIEW", "element_uid": uid,
                    "reasons": [f"Round duct study could not complete: {exc}"]}
        progress("Preparing round duct result")
        design["evidence_class_definitions"] = EVIDENCE_TEXT
        return {"status": "UNRESOLVED", "element_uid": uid, "design": design,
                "host_counts": host_load.counts, "hosts_with_geometry": host_load.loaded,
                "validation_notes": ["Planned support stations use an experimental spacing assumption; ETS NORD NORDduct product identity is unconfirmed.",
                                     *([context_note] if context_note else []),
                                     "The support plan places a support location on each adjacent straight segment of a detected horizontal 90-degree elbow when both measured axes and topology links are available and the segment calculation completes. The exported IFC contains these planned locations. The assumed offset is 0.30 m from a segment end (the midpoint on a segment shorter than 0.60 m), not a verified fitting-face distance. Inferred links stay inferred; R04 compliance remains REVIEW.",
                                     "Other fittings and cross-segment support adequacy are not designed.",
                                     "The host ray is geometric only; no hanger, anchor, duct mass, load or capacity has been selected or checked.",
                                     "No claim is made that the output is a code-compliant design."]}

    progress("Checking documented product and duct-mass evidence")
    try:
        bundle = bundle_for_case()
    except OSError as exc:
        return {"status": "REVIEW", "element_uid": uid,
                "reasons": [f"Local manufacturer evidence required for rectangular duct design is unavailable: {exc}"]}
    mass = lookup_duct_mass(bundle.walraven.rules_for(RuleType.DUCT_MASS_PER_LENGTH),
                            desc.width_mm.value, desc.height_mm.value)
    if mass.status.value != "EXACT":
        return {"status": "REVIEW", "element_uid": uid,
                "reasons": ["No exact duct mass entry exists for this IFC size in the available Walraven table; loads and capacity cannot be calculated."],
                "duct_size_mm": [desc.width_mm.value, desc.height_mm.value], "mass_lookup_status": mass.status.value}

    _, path, model_id = study_source
    strings = (read_system_strings(path, selected.source.guid, ifc_model=selected_ifc())
               if probe("system", path) else {})
    names = [s.name for s in selected.source.systems if s.name]
    names += [str(value) for key, value in strings.items() if key.endswith("System Name") or key.endswith("System Type")]
    duct_system = classify_duct_system(desc.shape, names)
    if duct_system.value != "NORMAL_VENTILATION_RECTANGULAR":
        return {"status": "REVIEW", "element_uid": uid,
                "reasons": [f"The IFC system is {duct_system.value}; the available experimental assumptions are for normal ventilation ducts only."]}

    progress("Loading slab and beam geometry from the selected IFC")
    host_load = hosts_for_selected_ifc()
    progress("Calculating support layout, loads, channel checks and host candidates")
    try:
        design = design_duct_run(bundle, selected, host_load.meshes, names,
                                 host_index=host_index_for_selected_ifc(host_load))
    except (RuntimeError, ValueError, StopIteration, KeyError) as exc:
        return {"status": "REVIEW", "element_uid": uid, "reasons": [f"Deterministic design could not complete: {exc}"],
                "host_counts": host_load.counts, "hosts_with_geometry": host_load.loaded}

    progress("Assessing evidence gate and preparing result")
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


def design_case_segment(analysis: dict, uid: str, progress=lambda _message: None, **kwargs) -> dict:
    """Measure actual wall time spent in each deterministic study phase."""
    started = perf_counter()
    phase_started = started
    phase = "Checking IFC inputs and geometry"
    steps = []

    def report(message: str) -> None:
        nonlocal phase, phase_started
        now = perf_counter()
        seconds = round(now - phase_started, 3)
        steps.append({"step": phase, "seconds": seconds})
        progress(f"Completed step: {phase} — {seconds:.3f} s")
        phase = message
        phase_started = now
        progress(message)

    result = _design_case_segment(analysis, uid, progress=report, **kwargs)
    final_seconds = round(perf_counter() - phase_started, 3)
    steps.append({"step": phase, "seconds": final_seconds})
    progress(f"Completed step: {phase} — {final_seconds:.3f} s")
    result["step_durations"] = steps
    result["duration_seconds"] = round(perf_counter() - started, 3)
    return result


def design_case_area(analysis: dict, progress=lambda _message: None, *,
                     host_cache: dict | None = None, bundle_cache: dict | None = None,
                     ifc_cache: dict | None = None, host_index_cache: dict | None = None,
                     probe_cache: dict | None = None) -> dict:
    """Study every 302TK01 segment shown in the focused duct viewer."""
    choices = duct_choices(analysis)
    host_cache = {} if host_cache is None else host_cache
    host_index_cache = {} if host_index_cache is None else host_index_cache
    bundle_cache = {} if bundle_cache is None else bundle_cache
    ifc_cache = {} if ifc_cache is None else ifc_cache
    probe_cache = {} if probe_cache is None else probe_cache
    topology_ids = {node["id"] for node in analysis["topology"]["nodes"]}
    source_index = {}
    for extraction in analysis.get("extractions") or []:
        path = Path(extraction.path) if hasattr(extraction, "path") else None
        for element in extraction.elements:
            source_index[element.uid] = (element, path, getattr(extraction, "model_id", element.model_id))
    results = []
    durations = []
    started = perf_counter()
    for index, choice in enumerate(choices, 1):
        uid = choice["value"]
        progress(f"Studying area duct {index}/{len(choices)}: {uid}")
        step = perf_counter()
        try:
            result = design_case_segment(analysis, uid,
                                         progress=lambda message, index=index, uid=uid: progress(
                                             f"Area duct {index}/{len(choices)} {uid}: {message}"),
                                         host_cache=host_cache, bundle_cache=bundle_cache,
                                         ifc_cache=ifc_cache, study_source=source_index.get(uid),
                                         topology_ids=topology_ids, host_index_cache=host_index_cache,
                                         probe_cache=probe_cache)
        except Exception as exc:
            result = {"status": "ERROR", "element_uid": uid, "reasons": [f"Study failed: {exc}"]}
        results.append(result)
        durations.append({"element_uid": uid, "seconds": round(perf_counter() - step, 3)})
    phases: dict[str, dict] = {}
    for result in results:
        for timing in result.get("step_durations", []):
            name = timing["step"]
            row = phases.setdefault(name, {"step": name, "seconds": 0.0, "elements": 0})
            row["seconds"] += timing["seconds"]
            row["elements"] += 1
    step_durations = [{**row, "seconds": round(row["seconds"], 3)} for row in phases.values()]
    elapsed_seconds = perf_counter() - started
    return {"scope": "AREA", "status": "UNRESOLVED" if any(r["status"] == "UNRESOLVED" for r in results) else "REVIEW",
            "results": results, "duct_count": len(choices),
            "studied_count": sum(r["status"] == "UNRESOLVED" for r in results),
            "review_count": sum(r["status"] != "UNRESOLVED" for r in results),
            "duration_seconds": round(elapsed_seconds, 3), "segment_durations": durations,
            "step_durations": step_durations}
