"""Conservative R03 evidence trace; membership and proximity are not fixings."""

from __future__ import annotations

from .identify import SupportCandidate, _study_properties


def _detail_properties(entity) -> dict[str, object]:
    """Optional project design detail; documentation is not validation."""
    for rel in getattr(entity, "IsDefinedBy", ()) or ():
        pset = getattr(rel, "RelatingPropertyDefinition", None)
        if pset is not None and pset.is_a("IfcPropertySet") and pset.Name == "Pset_DuctSupportDetail":
            return {prop.Name: prop.NominalValue.wrappedValue for prop in pset.HasProperties or ()
                    if getattr(prop, "NominalValue", None) is not None}
    return {}


def _role(product) -> str | None:
    study = _study_properties(product) or {}
    part_role = str(study.get("PartRole", "")).lower()
    name = str(getattr(product, "Name", "") or "").lower()
    text = f"{part_role} {name}"
    if product.is_a("IfcMechanicalFastener") or product.is_a("IfcFastener"):
        return "fixing"
    if any(word in text for word in ("clamp", "puristin")):
        return "clamp"
    if any(word in text for word in ("rod", "hanger", "kierretanko", "ripustin")):
        return "hanger_or_bracket"
    if any(word in text for word in ("bracket", "wall mount", "seinäkannake")):
        return "hanger_or_bracket"
    return None


def trace_r03(candidate: SupportCandidate, file, products: dict[str, object],
              potential_hosts: list[str], connections: set[frozenset[str]] | None = None) -> tuple[dict, dict]:
    """Return an R03 check and a transparent path of available design evidence."""
    root = file.by_guid(candidate.support_id)
    details = _detail_properties(root)
    study_detail = _study_properties(root) or {}
    parts = [products[guid] for guid in candidate.component_ids if guid in products]
    by_role = {role: [part.GlobalId for part in parts if _role(part) == role]
               for role in ("clamp", "hanger_or_bracket", "fixing")}
    configuration = str(details.get("Configuration") or "UNSPECIFIED")
    design_reference = str(details.get("DesignReference") or "")
    fixing_method = str(details.get("FixingMethod") or "")
    intended_substrate = str(details.get("IntendedSubstrateGUID") or study_detail.get("IntendedSubstrateGUID") or "")
    if candidate.study:
        for part in parts:
            study = _study_properties(part) or {}
            if study.get("HostGUID") and not intended_substrate:
                # This is only a geometric host candidate in the UC1 export.
                potential_hosts = sorted(set([*potential_hosts, str(study["HostGUID"])]))
    substrate = sorted(set(candidate.substrate_ids) | ({intended_substrate} if intended_substrate else set()))
    if connections is None:
        connections = {frozenset((rel.RelatingElement.GlobalId, rel.RelatedElement.GlobalId))
                       for rel in file.by_type("IfcRelConnectsElements")}
    part_ids = {candidate.support_id, *candidate.component_ids}
    connected_pairs = sorted(tuple(sorted(edge)) for edge in connections
                             if len(edge) == 2 and edge & part_ids)
    wall_bracket = configuration in ("WALL_BRACKET", "WALL_MOUNTED_BRACKET")
    interfaces = by_role["hanger_or_bracket"] if wall_bracket else by_role["clamp"]
    def linked(left, right):
        return any(frozenset((a, b)) in connections for a in left for b in right if a != b)

    documented_connections = bool(details.get("ConnectionDetail") and design_reference)
    connection_checks = {
        "duct_to_support": linked([candidate.duct_id] if candidate.duct_id else [],
                                  [candidate.support_id, *interfaces]),
        "clamp_to_hanger_or_bracket": wall_bracket or linked(by_role["clamp"], by_role["hanger_or_bracket"]),
        "hanger_or_bracket_to_fixing": linked(by_role["hanger_or_bracket"], by_role["fixing"]),
        "fixing_to_substrate": linked(by_role["fixing"], substrate),
    }
    path = {
        "configuration": configuration,
        "duct": {"id": candidate.duct_id, "source_guid": candidate.source_duct_guid,
                 "evidence": "Source GUID/UID reference; duct geometry is not exported" if candidate.study and not candidate.duct_id else
                 "Source GUID/UID association" if candidate.study else
                 "IfcRelConnectsElements" if candidate.duct_id else "missing"},
        "clamp": {"ids": by_role["clamp"], "evidence": "IfcRelAggregates membership" if by_role["clamp"] else "missing"},
        "hanger_or_bracket": {"ids": by_role["hanger_or_bracket"],
                              "evidence": "Modeled part" if by_role["hanger_or_bracket"] else
                              "Design detail" if details.get("HangerOrBracketDetail") else "missing"},
        "fixing": {"ids": by_role["fixing"], "method": fixing_method or None,
                   "evidence": "Modeled part" if by_role["fixing"] else
                   "Pset_DuctSupportDetail" if fixing_method and design_reference else "missing"},
        "substrate": {"documented_ids": substrate, "potential_ids": sorted(set(potential_hosts)),
                      "evidence": "Explicit IFC connection or design detail" if substrate else "missing"},
        "ifc_connections": connected_pairs,
        "connection_checks": connection_checks,
        "connection_detail": details.get("ConnectionDetail"),
        "design_reference": design_reference or None,
        "support_detail_source": study_detail.get("SupportDetailSource"),
        "fixing_detail_source": study_detail.get("FixingDetailSource"),
        "missing_input": study_detail.get("MissingInput"),
        "suitability_reference": details.get("SuitabilityReference"),
        "tool_access_reference": details.get("ToolAccessReference"),
    }
    missing = []
    if candidate.duct_id is None:
        missing.append("supported duct association")
    bare_clamp_only = (candidate.study and candidate.assembly_completeness == "CLAMP_ONLY_NO_HOST" and
                       not any(details.get(key) for key in ("HangerOrBracketDetail", "FixingMethod",
                                                              "IntendedSubstrateGUID", "ConnectionDetail")))
    preview_no_host = candidate.study and candidate.assembly_completeness == "SCHEMATIC_PREVIEW_NO_HOST"
    if bare_clamp_only:
        missing.append("hanger or bracket")
        missing.append("fixing method")
        missing.append("intended structural substrate")
        missing.append("fixing suitability")
        missing.append("installation and tool access")
        reason = ("Only the schematic clamp is modeled; hanger or bracket, fixing method, "
                  "and intended structural substrate remain unverified; fixing suitability and "
                  "installation/tool access are also unverified")
    else:
        if not wall_bracket and not by_role["clamp"] and not details.get("ClampDetail"):
            missing.append("clamp or duct-to-support interface")
        if not by_role["hanger_or_bracket"] and not details.get("HangerOrBracketDetail"):
            missing.append("hanger or bracket")
        if not by_role["fixing"] and not (fixing_method and design_reference):
            missing.append("fixing method")
        if not substrate:
            missing.append("intended structural substrate")
        if not all(connection_checks.values()) and not documented_connections:
            missing.append("connections between load-path parts")
        if not details.get("SuitabilityReference"):
            missing.append("substrate and fixing suitability evidence")
        if not details.get("ToolAccessReference"):
            missing.append("installation and tool access evidence")
        reason = ("Missing or unverified R03 evidence: " + ", ".join(missing) if missing else
                  "Documented load path, suitability, and tool access require independent verification")
        if preview_no_host:
            reason = "Unverified schematic preview rod has a free end and no structural host; " + reason
    if potential_hosts and not substrate:
        reason += "; nearby structural elements are potential substrates only"
    if study_detail.get("MissingInput"):
        reason += "; missing input: " + str(study_detail["MissingInput"])
    # An unsupported capacity or access claim in a property set is never a PASS.
    conflicting = products.get(intended_substrate) if intended_substrate else None
    failed = conflicting is not None and conflicting.is_a("IfcDistributionElement")
    if failed:
        reason = (f"Documented intended structural substrate {intended_substrate} is a distribution element "
                  f"({conflicting.is_a()}), not a structural host")
        if design_reference:
            reason += f"; design reference {design_reference}"
    check = {"rule_id": "R03", "status": "FAIL" if failed else "REVIEW", "measured_mm": None, "required_mm": None,
             "location": candidate.support_id, "reason": reason, "load_path": path}
    action = ("Correct the documented fixing substrate and support detail" if failed else
              "Provide the intended support detail and corresponding structural model or drawing"
              if bare_clamp_only or preview_no_host else
              "Provide the missing load-path, fixing, substrate, suitability, and access evidence")
    return check, {"missing": missing, "suggested_action": action}
