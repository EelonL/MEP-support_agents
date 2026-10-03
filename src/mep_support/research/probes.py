"""Raw IFC probes used to investigate data-quality questions on a real model.

These read the IFC directly (independent of the extraction pipeline) so findings about the
*file* are not contaminated by pipeline behaviour. Read-only; no model-specific logic.
"""

from __future__ import annotations

import statistics
from collections import Counter

import ifcopenshell
import ifcopenshell.util.element as E

from ..ifc.classes import FLOW_ELEMENT_ROOT, safe_by_type
from ..ifc.units import project_length_unit

_UNIT_FACTORS = {"1 (metre)": 1.0, "0.3048 (foot)": 0.3048, "0.001 (millimetre)": 0.001, "0.0254 (inch)": 0.0254}
_DIAM_KEYS = ("outerdiameter", "innerdiameter", "nominaldiameter", "diameter", "outsidediameter", "insidediameter")


def _norm(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def probe_mep(ifc: ifcopenshell.file) -> dict:
    scale = project_length_unit(ifc).scale_to_metre
    els = safe_by_type(ifc, FLOW_ELEMENT_ROOT)
    out: dict = {"flow_elements": len(els)}

    # --- classes and types
    out["exact_classes"] = dict(Counter(e.is_a() for e in els).most_common())
    tcount: Counter = Counter()
    for e in els:
        t = E.get_type(e)
        tcount[(e.is_a(), t.is_a() if t is not None else None)] += 1
    out["class_and_type_class"] = {f"{k[0]} -> {k[1]}": v for k, v in tcount.most_common()}

    # --- representations
    rep_ids: Counter = Counter()
    items: Counter = Counter()
    mapped_inner: Counter = Counter()
    non_unit_scale = 0
    no_rep = 0
    for e in els:
        if e.Representation is None:
            no_rep += 1
            continue
        for r in e.Representation.Representations:
            rep_ids[r.RepresentationIdentifier] += 1
            for it in r.Items or []:
                items[it.is_a()] += 1
                if it.is_a() == "IfcMappedItem":
                    tgt = it.MappingTarget
                    for attr in ("Scale", "Scale2", "Scale3"):
                        sc = getattr(tgt, attr, None)
                        if sc not in (None, 1.0):
                            non_unit_scale += 1
                            break
                    for inner in it.MappingSource.MappedRepresentation.Items or []:
                        mapped_inner[inner.is_a()] += 1
    out["no_representation"] = no_rep
    out["representation_identifiers"] = {str(k): v for k, v in rep_ids.items()}
    out["axis_representations"] = rep_ids.get("Axis", 0)
    out["representation_item_types"] = dict(items)
    out["mapped_item_inner_types"] = dict(mapped_inner)
    out["mapped_items_with_non_unit_scale"] = non_unit_scale

    # --- ports
    ports = safe_by_type(ifc, "IfcDistributionPort")
    rel_ports = safe_by_type(ifc, "IfcRelConnectsPorts")
    with_conn = 0
    for e in els:
        try:
            import ifcopenshell.util.system as S

            ps = S.get_ports(e)
        except Exception:
            ps = []
        if any(p.ConnectedTo or p.ConnectedFrom for p in ps):
            with_conn += 1
    out["ports"] = {
        "ports": len(ports),
        "with_object_placement": sum(1 for p in ports if p.ObjectPlacement is not None),
        "with_representation": sum(1 for p in ports if p.Representation is not None),
        "IfcRelConnectsPorts": len(rel_ports),
        "IfcRelConnectsElements": len(safe_by_type(ifc, "IfcRelConnectsElements")),
        "elements_with_at_least_one_connected_port": with_conn,
        "flow_directions": dict(Counter(str(p.FlowDirection) for p in ports)),
    }

    # --- systems
    sys_assigned = sum(1 for e in els if any(r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem")
                                             for r in (e.HasAssignments or [])))
    sys_props: Counter = Counter()
    sys_vals: dict[str, Counter] = {}
    with_sys_prop = 0
    for e in els:
        found = False
        for pset, props in E.get_psets(e).items():
            for k, v in props.items():
                if k != "id" and "system" in _norm(k):
                    sys_props[f"{pset}.{k}"] += 1
                    sys_vals.setdefault(f"{pset}.{k}", Counter())[str(v)] += 1
                    found = True
        with_sys_prop += found
    out["systems"] = {
        "IfcSystem": len(safe_by_type(ifc, "IfcSystem")),
        "IfcDistributionSystem": len(safe_by_type(ifc, "IfcDistributionSystem")),
        "IfcGroup": len(safe_by_type(ifc, "IfcGroup")),
        "elements_assigned_to_IfcSystem": sys_assigned,
        "elements_with_system_named_property": with_sys_prop,
        "system_property_keys": dict(sys_props.most_common(10)),
        "system_property_distinct_values": {k: len(v) for k, v in sys_vals.items()},
        "system_property_top_values": {k: dict(v.most_common(6)) for k, v in sys_vals.items()},
    }

    # --- dimensions and diameter semantics (segments only)
    segs = [e for e in els if e.is_a("IfcFlowSegment")]
    typed_diam: Counter = Counter()  # property typed as a length measure
    untyped_diam: Counter = Counter()  # IfcReal etc.
    for e in segs:
        for definition, _ in _defs(e):
            if definition is None or not definition.is_a("IfcPropertySet"):
                continue
            for p in definition.HasProperties or []:
                if p.is_a("IfcPropertySingleValue") and p.NominalValue is not None and _norm(p.Name) in _DIAM_KEYS:
                    key = f"{definition.Name}.{p.Name} [{p.NominalValue.is_a()}]"
                    (typed_diam if "Length" in p.NominalValue.is_a() else untyped_diam)[key] += 1
    out["segment_diameter_like_properties_length_typed"] = dict(typed_diam)
    out["segment_diameter_like_properties_untyped_real"] = dict(untyped_diam)
    out["diameter_semantics"] = _diameter_semantics(segs, scale)
    return out


def _defs(e):
    t = E.get_type(e)
    if t is not None:
        for d in getattr(t, "HasPropertySets", None) or []:
            yield d, True
    for r in getattr(e, "IsDefinedBy", None) or []:
        if r.is_a("IfcRelDefinesByProperties"):
            yield r.RelatingPropertyDefinition, False


def _profile_diameter(e, scale):
    from ..ifc.properties import _profile_dimensions

    d = _profile_dimensions(e, scale).get("profile_diameter")
    return d.value if d else None


def _diameter_semantics(segs, scale, limit=1500) -> dict:
    """Which property (with which unit factor) reproduces the swept-profile diameter?"""
    err: dict[str, list[float]] = {}
    n = 0
    for e in segs[:limit]:
        pd = _profile_diameter(e, scale)
        if not pd:
            continue
        n += 1
        for pset, props in E.get_psets(e).items():
            for k, v in props.items():
                if k == "id" or _norm(k) not in _DIAM_KEYS or not isinstance(v, (int, float)) or v <= 0:
                    continue
                for label, f in _UNIT_FACTORS.items():
                    err.setdefault(f"{pset}.{k} x{label}", []).append(abs(v * f - pd) / pd)
    best = {k: {"median_rel_error": round(statistics.median(v), 4), "n": len(v)} for k, v in err.items() if len(v) >= 5}
    ranked = dict(sorted(best.items(), key=lambda kv: kv[1]["median_rel_error"])[:8])
    return {"segments_with_profile_diameter_compared": n, "best_matches": ranked,
            "interpretation": "median_rel_error ~ 0 means that property (in that unit) equals the swept-profile diameter."}
