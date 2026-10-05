"""Sprint 4: first automated support design for one real Eng-HVAC duct segment (rectangular duct hung on a fischer FUS channel with two rods).

Every number is tagged (see tagged.py). Nothing here is manufacturer-verified or code-compliant: the support spacing, the load case, the
rod count and the rod position are EXPERIMENTAL_ASSUMPTIONs because no accessible source states them. Structural fixings are not designed;
a support ends at a GEOMETRIC_HOST_CANDIDATE.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..catalog.applicability import duct_from_element, lookup_duct_mass
from ..catalog.calculation import CalcStatus, SupportMemberSpan
from ..catalog.models import RuleType
from ..catalog.s36_logic import CHANNEL_CODE, S36Bundle, STANDARD_GRAVITY, check_fischer_channel, classify_duct_system, experimental_conservative_mapping
from ..domain import MepElement
from ..research.host_feasibility import _Hosts, ray_up_hits
from ..research.hostgeom import HostMesh
from .tagged import Evidence, Tagged, assumption, derived, from_source

HOST_CLASSES = ("IfcSlab", "IfcBeam")
ROD_STOCK = ((1.0, "79744"), (2.0, "79745"), (3.0, "557092"))
CHANNEL_STOCK_M = 3.0
CHANNEL_HEIGHT_M = 0.041  # FUS 41/2,5: 41 mm section height (from the product designation)


@dataclass
class DesignParams:
    max_spacing_m: float = 2.0
    end_offset_m: float = 0.30  # first / last support from the end of the duct segment
    rod_offset_m: float = 0.05  # rod axis outside each side face of the duct
    channel_overhang_m: float = 0.10  # channel extends beyond each rod
    rods_per_support: int = 2
    insulated: bool = True  # the IFC does not say; the heavier variant is the conservative one
    max_host_search_m: float = 12.0


# ------------------------------------------------------------------------------------------------ geometry helpers
def first_hit_up(hosts: _Hosts, p: np.ndarray, classes=HOST_CLASSES, max_up: float = 12.0) -> dict | None:
    best = None
    for cls in classes:
        for m in hosts.by_class.get(cls, []):
            if not (m.bbox_min[0] <= p[0] <= m.bbox_max[0] and m.bbox_min[1] <= p[1] <= m.bbox_max[1]) or m.bbox_max[2] <= p[2]:
                continue
            A, B, C = hosts.tris(m)
            t = float(ray_up_hits(p, A, B, C).min())
            if np.isfinite(t) and t <= max_up and (best is None or t < best["up_m"]):
                best = {"up_m": t, "point": p + np.array([0.0, 0.0, t]), "mesh": m}
    return best


def layout_positions(length_m: float, max_spacing_m: float, end_offset_m: float) -> list[float]:
    """Distances along the segment. Equal pitch <= max_spacing between the first and last support, which sit end_offset from the ends."""
    usable = length_m - 2 * end_offset_m
    if usable <= 0:
        return [length_m / 2]
    n_int = max(1, math.ceil(usable / max_spacing_m - 1e-9))
    pitch = usable / n_int
    return [end_offset_m + i * pitch for i in range(n_int + 1)]


def tributary_lengths(pos: list[float], length_m: float) -> list[float]:
    out = []
    for i, x in enumerate(pos):
        left = (x - pos[i - 1]) / 2 if i > 0 else x  # towards the duct end: the whole overhang (conservative: the neighbour segment is not designed)
        right = (pos[i + 1] - x) / 2 if i < len(pos) - 1 else length_m - x
        out.append(left + right)
    return out


def _span_mm(horizontal_width_m: float, p: DesignParams) -> int:
    raw = (horizontal_width_m + 2 * p.rod_offset_m) * 1000
    return int(math.ceil(raw / 100.0 - 1e-9) * 100)  # the chart is sampled every 100 mm; round UP (longer span = lower capacity)


# ------------------------------------------------------------------------------------------------ the workflow
def design_duct_run(b: S36Bundle, e: MepElement, host_meshes: list[HostMesh], hvac_system_names: list[str], params: DesignParams | None = None) -> dict:
    p = params or DesignParams()
    d = e.derived
    desc = duct_from_element(e)
    dsys = classify_duct_system(desc.shape, hvac_system_names)
    s, t = np.array(d.start.value), np.array(d.end.value)
    L = float(np.linalg.norm(t - s))
    u = (t - s) / L
    tags: list[Tagged] = []

    def tag(x: Tagged) -> Tagged:
        tags.append(x)
        return x

    # ---- duct (IFC): dimensions have an inferred unit, so they are DERIVED_VALUEs, not source data
    w_mm, h_mm = desc.width_mm.value, desc.height_mm.value
    vert = (d.bbox_max.value[2] - d.bbox_min.value[2]) * 1000  # vertical extent of a (near-)horizontal duct = its vertical dimension
    hv_mm, wh_mm = (h_mm, w_mm) if abs(vert - h_mm) <= abs(vert - w_mm) else (w_mm, h_mm)
    tag(derived("duct_length", round(L, 4), "m", ["IFC:centreline_start", "IFC:centreline_end"], "centre-line from the IFC geometry (derived by the extractor)"))
    tag(derived("duct_vertical_dimension", hv_mm, "mm", ["IFC:Dimensions", "IFC:bbox_z_extent"],
                f"IFC Width/Height (unit inferred, see design_case); the dimension closest to the measured vertical extent {vert:.0f} mm is taken as vertical"))
    tag(derived("duct_horizontal_width", wh_mm, "mm", ["IFC:Dimensions", "IFC:bbox_z_extent"], "the other IFC dimension"))

    # ---- duct mass (Walraven weight table: another manufacturer's duct, the only duct weight table in the sources)
    mass = lookup_duct_mass(b.walraven.rules_for(RuleType.DUCT_MASS_PER_LENGTH), w_mm, h_mm)
    if mass.status.value != "EXACT":
        raise RuntimeError("no exact duct weight for this size; the line load cannot be computed (nothing is invented)")
    variant = "insulated" if p.insulated else "non-insulated"
    mv = next(v for v in mass.values if v.variant == variant)
    m_tag = tag(from_source("duct_mass_per_length", mv.kg_per_m, "kg/m", mv.source,
                            note=f"{variant}; Walraven duct weight table - a different manufacturer's duct than the one installed (unknown)"))
    tag(assumption("duct_insulation", variant, None, "the IFC does not state insulation; the heavier variant is used (conservative for load)"))
    q = mv.kg_per_m * STANDARD_GRAVITY
    tag(derived("duct_line_load", round(q, 3), "N/m", ["duct_mass_per_length", "g"], "q = m' x 9.80665"))

    # ---- assumptions that stand in for undocumented evidence
    spacing = next(r for r in b.spacing_sources if r.source_id.startswith("Ahonen"))
    tag(from_source("guidance_context_rectangular_duct_spacing_2.0-2.5m", list(spacing.spacing_range_m), "m", spacing.source, guidance=True,
                    note="SECONDARY report (thesis) of the SUPERSEDED RT 84-10818; the current RT 103447 was not accessible. Context only - not used as a rule."))
    tag(assumption("max_support_spacing", p.max_spacing_m, "m",
                   "no accessible current source gives a value; set at the lower end of the 2.0-2.5 m secondary/superseded guidance. NOT a Finnish rule, NOT manufacturer data"))
    tag(assumption("end_offset", p.end_offset_m, "m", "first/last support distance from the segment end; no accessible source (the ETS NORD hanger-from-joint rule is for round ducts)"))
    tag(assumption("rods_per_support", p.rods_per_support, None, "fischer documents only the caption 'Ventilation duct on suspended channel: FAW'; rod count is not stated"))
    tag(assumption("rod_offset_from_duct_side", p.rod_offset_m, "m", "rod axis position relative to the duct; not documented"))
    tag(assumption("channel_overhang_beyond_rod", p.channel_overhang_m, "m", "cut length of the channel; not documented"))
    mapping = experimental_conservative_mapping()
    tag(assumption("load_case_mapping", mapping.load_case.value, None, "fischer does not state which load case a duct on a suspended channel is; LC1 is the researcher's mechanics argument (smallest total capacity)"))

    ch = b.fischer.products["77347"].component
    tag(from_source("channel_mass_per_length", ch.properties["mass_per_length"].value, "kg/m", ch.properties["mass_per_length"].source,
                    note="catalogue 2025; the web page prints 2.53 kg/m (edition conflict recorded, unresolved)"))
    tag(from_source("channel_section_height", CHANNEL_HEIGHT_M, "m", ch.properties["mass_per_length"].source, note="from the product designation FUS 41/2,5"))
    nut_rule = next(r for r in b.fischer.rules if r.rule_id == "fischer.connection_capacity.559763")
    nut_n = nut_rule.value
    tag(from_source("nut_recommended_tension_load", nut_n, "N", nut_rule.engineering_source, note="FCN Clix M10 in FUS 2.5 mm; the table is for pipe clamps - applicability to a rod joint is NOT established"))
    tag(assumption("rod_tension_capacity", None, "N", "NOT DOCUMENTED by fischer for the G M10 rod; rod strength is therefore not checked and no value is invented"))

    # ---- layout, loads, checks, hosts
    pos = layout_positions(L, p.max_spacing_m, p.end_offset_m)
    trib = tributary_lengths(pos, L)
    span_mm = _span_mm(wh_mm / 1000, p)
    tag(derived("channel_span_between_rods", span_mm, "mm", ["duct_horizontal_width", "rod_offset_from_duct_side"], "rounded UP to the 100 mm grid of the Fischer chart"))
    cut_len = (span_mm / 1000) + 2 * p.channel_overhang_m
    hosts = _Hosts(host_meshes)
    nrm = np.cross(u, np.array([0.0, 0.0, 1.0]))
    nrm = nrm / np.linalg.norm(nrm)
    def rods_at(x: float) -> list[dict]:
        c = s + u * x
        z_channel_bottom = c[2] - hv_mm / 2000 - CHANNEL_HEIGHT_M
        rods = []
        for side in (-1, 1):
            rp = c + nrm * side * (wh_mm / 2000 + p.rod_offset_m)
            hit = first_hit_up(hosts, np.array([rp[0], rp[1], c[2] + hv_mm / 2000]), max_up=p.max_host_search_m)
            r = {"side": side, "rod_xy": [round(float(rp[0]), 4), round(float(rp[1]), 4)], "channel_bottom_z": round(float(z_channel_bottom), 4)}
            if hit is None:
                r |= {"host": None, "status": "NO_HOST_CANDIDATE_ABOVE", "rod_length_m": None}
            else:
                m: HostMesh = hit["mesh"]
                rl = float(hit["point"][2] - z_channel_bottom)
                stock = next(((l, a) for l, a in ROD_STOCK if l >= rl), None)
                r |= {"host": {"guid": m.guid, "model": m.model_id, "class": m.host_class, "name": m.name, "storey": m.storey, "hit_point": [round(float(v), 4) for v in hit["point"]],
                               "classification": "GEOMETRIC_HOST_CANDIDATE", "anchor_design": "NOT_PERFORMED", "evidence": Evidence.DERIVED_VALUE.value},
                      "rod_length_m": round(rl, 4), "rod_stock_article": stock[1] if stock else None, "rod_stock_length_m": stock[0] if stock else None,
                      "status": "OK" if stock else "ROD_LONGER_THAN_DOCUMENTED_STOCK_3M"}
            rods.append(r)
        return rods

    # ---- relocation: a support without a host candidate above both rods slides along the duct (step 0.05 m, at most 1.5 m) to the nearest position that has one,
    #      provided no gap to a neighbouring support then exceeds the assumed maximum spacing (a position that would break the spacing is not accepted)
    placed = list(pos)
    reloc: dict[int, float] = {}
    for i in range(len(placed)):
        if all(r["status"] == "OK" for r in rods_at(placed[i])):
            continue
        for k in range(1, 31):
            for sgn in ((1, -1) if i < len(placed) / 2 else (-1, 1)):
                x = pos[i] + sgn * 0.05 * k
                lo = placed[i - 1] if i > 0 else 0.0
                hi = placed[i + 1] if i < len(placed) - 1 else L
                ends_ok = (x - lo <= p.max_spacing_m + 1e-9 if i > 0 else x >= 0.0) and (hi - x <= p.max_spacing_m + 1e-9 if i < len(placed) - 1 else x <= L)
                if ends_ok and lo < x < hi and all(r["status"] == "OK" for r in rods_at(x)):
                    placed[i] = x
                    reloc[i] = pos[i]
                    break
            else:
                continue
            break
    pos = placed
    trib = tributary_lengths(pos, L)
    supports = []
    for i, (x, tl) in enumerate(zip(pos, trib)):
        c = s + u * x
        f_duct = q * tl
        calc = check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT",
                                     SupportMemberSpan(value_mm=float(span_mm), reason="EXPERIMENTAL: duct width + 2 x assumed rod offset, rounded up to 100 mm"), f_duct, mapping=mapping)
        sw = next((st.output.value for st in calc.steps if st.output_name == "self_weight"), None)
        rod_force = (f_duct + (sw or 0.0)) / p.rods_per_support
        rods = rods_at(x)
        nut_util = rod_force / nut_n
        ok_hosts = all(r["status"] == "OK" for r in rods)
        supports.append({
            "index": i, "station_m": round(x, 4), "relocated_from_m": round(reloc[i], 4) if i in reloc else None, "centre": [round(float(v), 4) for v in c], "tributary_length_m": round(tl, 4),
            "values": [derived("station", round(x, 4), "m", ["duct_length", "max_support_spacing", "end_offset"]).model_dump(mode="json"),
                       derived("tributary_length", round(tl, 4), "m", ["station"]).model_dump(mode="json"),
                       derived("duct_load_on_support", round(f_duct, 2), "N", ["duct_line_load", "tributary_length"]).model_dump(mode="json"),
                       derived("rod_force_each", round(rod_force, 2), "N", ["duct_load_on_support", "channel_mass_per_length", "rods_per_support"], "(duct + channel self-weight) / rods; rod/FAW/nut weights ignored").model_dump(mode="json")],
            "channel_check": {"status": calc.result.status.value, "load_case": "LC1_CENTRAL_POINT (EXPERIMENTAL mapping)", "demand_n": calc.result.value, "utilisation": calc.result.utilisation,
                              "passes": calc.result.passes, "unresolved": calc.result.unresolved_reasons, "evidence": "DERIVED_VALUE from UNVERIFIED_SOURCE_DATA (digitised chart) and EXPERIMENTAL_ASSUMPTION (load case)"},
            "nut_check": {"force_per_rod_n": round(rod_force, 2), "recommended_n": nut_n, "utilisation": round(nut_util, 4), "passes": nut_util <= 1.0,
                          "evidence": "DERIVED_VALUE vs UNVERIFIED_SOURCE_DATA; applicability to a rod joint not established"},
            "rod_check": {"status": "NOT_CHECKED", "reason": "rod tension capacity is not documented by fischer"},
            "rods": rods,
            "status": "PLACED_UNVERIFIED" if (ok_hosts and calc.result.status == CalcStatus.COMPUTED and calc.result.passes and nut_util <= 1.0) else "NEEDS_ATTENTION",
        })

    # ---- sensitivity of the demand to the assumed spacing (the assumption that matters most)
    sens = []
    for sp_m in (1.5, 2.0, 2.5, 3.0):
        ps = layout_positions(L, sp_m, p.end_offset_m)
        tr = tributary_lengths(ps, L)
        cals = [check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", SupportMemberSpan(value_mm=float(span_mm), reason="EXPERIMENTAL"), q * x, mapping=mapping) for x in tr]
        sens.append({"max_spacing_m": sp_m, "n_supports": len(ps), "max_tributary_m": round(max(tr), 3), "max_channel_utilisation": round(max(c.result.utilisation for c in cals), 4),
                     "evidence": "EXPERIMENTAL_ASSUMPTION (spacing) -> DERIVED_VALUE"})

    # ---- bill of materials (quantities are derived from the experimental layout)
    n = len(supports)
    rods_all = [r for sp in supports for r in sp["rods"]]
    rod_counts: dict[str, int] = {}
    for r in rods_all:
        if r.get("rod_stock_article"):
            rod_counts[r["rod_stock_article"]] = rod_counts.get(r["rod_stock_article"], 0) + 1
    per_stock = max(1, int(CHANNEL_STOCK_M // cut_len))
    dahl = {c.manufacturer_product_id: c.identity.lvi_number for c in b.crossrefs}
    bom = [{"article": "77347", "name": "fischer Channel FUS 41/2,5 - 3 m", "quantity": math.ceil(n / per_stock), "note": f"{n} pieces cut to {cut_len*1000:.0f} mm, {per_stock} per 3 m stock length (no kerf allowance)",
            "lvi_number": dahl.get("77347"), "evidence": "DERIVED_VALUE"}]
    for art, cnt in sorted(rod_counts.items()):
        name = b.fischer.components[art].name
        bom.append({"article": art, "name": name, "quantity": cnt, "note": "one stock rod per rod position, cut to length on site (cutting not documented)", "lvi_number": dahl.get(art), "evidence": "DERIVED_VALUE"})
    for art, why in (("559763", "FCN Clix M10 saddle nut: 1 per rod EXPERIMENTAL; the documents do not state the fitting count of a rod joint"),
                     ("576593", "FAW M10 adjustment wheel: 1 per rod EXPERIMENTAL; named only in the picture caption")):
        bom.append({"article": art, "name": b.fischer.components[art].name, "quantity": len(rods_all), "note": why, "lvi_number": dahl.get(art), "evidence": "EXPERIMENTAL_ASSUMPTION"})

    summary: dict[str, int] = {}
    for tg in tags:
        summary[tg.evidence.value] = summary.get(tg.evidence.value, 0) + 1
    all_ok = all(sp["status"] == "PLACED_UNVERIFIED" for sp in supports)
    result = {
        "scope": "one rectangular duct segment; the run continues through fittings that are NOT designed here",
        "duct": {"element_uid": e.uid, "ifc_class": e.source.ifc_class, "name": e.source.name, "system": dsys.value, "width_mm": w_mm, "height_mm": h_mm, "length_m": round(L, 4),
                 "centreline": {"start": [round(float(v), 4) for v in s], "end": [round(float(v), 4) for v in t]}, "storey": e.source.storey_name},
        "assembly": "fischer.ventilation_duct_on_suspended_fus_channel (caption-level evidence only)",
        "parameters": p.__dict__,
        "tagged_inputs": [tg.model_dump(mode="json") for tg in tags],
        "supports": supports,
        "sensitivity_to_assumed_spacing": sens,
        "bill_of_materials": bom,
        "evidence_class_counts_of_inputs": summary,
        "design_status": "DESIGN_GENERATED_UNVERIFIED" if all_ok else "DESIGN_GENERATED_WITH_OPEN_ISSUES",
        "n_supports": n,
        "end_overhangs_m": {"start": round(pos[0], 4), "end": round(L - pos[-1], 4),
                            "note": "duct length beyond the first/last support; whether this is acceptable next to a fitting is not established by any source"},
        "max_gap_between_supports_m": round(max(b2 - a for a, b2 in zip(pos, pos[1:])), 4) if len(pos) > 1 else None,
        "relocated_supports": {str(k): round(v, 4) for k, v in reloc.items()},
        "all_supports_have_host_candidates_and_pass": all_ok,
        "not_claimed": ["code compliance", "manufacturer approval of the assembly", "structural fixing / anchor capacity", "rod strength", "clash-free rod paths (only structural hosts were queried)",
                        "support continuity across fittings and neighbouring segments", "any value tagged EXPERIMENTAL_ASSUMPTION being a rule"],
    }
    return result
