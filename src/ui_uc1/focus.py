"""Deterministic IFC-attribute selection for the UC1 office context."""

from __future__ import annotations

from .entity_filter import THIRD_FLOOR, is_uc1_entity


def case_nodes(result: dict, case: str) -> list[dict]:
    """Select target segments and explicitly separate floor-wide fitting context."""
    if case == "duct_pipe":
        ids = {n["id"] for kind in ("duct", "pipe") for n in case_nodes(result, kind)}
        return [n for n in result["topology"]["nodes"] if n["id"] in ids]

    nodes = result["topology"]["nodes"]
    sources = {n["id"]: result["elements"].get(n["id"], {}).get("source", {}) for n in nodes}
    seed_ids = set()
    for node in nodes:
        source = sources[node["id"]]
        if not THIRD_FLOOR.search(source.get("storey_name") or ""):
            continue
        cls = source.get("ifc_class") or ""
        domain = node.get("domain") or ("PIPE" if "Pipe" in cls else "DUCT" if "Duct" in cls else "")
        fitting = node.get("category") == "FITTING" or cls in {"IfcDuctFitting", "IfcPipeFitting"}
        label = " ".join(str(source.get(k) or "") for k in ("name", "tag", "object_type", "type_name"))
        label += " " + " ".join(str(s.get("name") or "") for s in source.get("systems", []))
        if case in {"duct", "duct_context"} and cls == "IfcDuctSegment" and "302TK01" in label.upper():
            seed_ids.add(node["id"])
        elif case == "pipe" and domain == "PIPE" and not fitting:
            seed_ids.add(node["id"])

    adjacency: dict[str, set[str]] = {}
    for edge in result["topology"].get("edges", []):
        adjacency.setdefault(edge["u"], set()).add(edge["v"])
        adjacency.setdefault(edge["v"], set()).add(edge["u"])
    linked = {uid for seed in seed_ids for uid in adjacency.get(seed, set())}
    by_id = {node["id"]: node for node in nodes}
    related_fittings = set()
    frontier = list(seed_ids)
    visited = set(seed_ids)
    while frontier:
        current = frontier.pop()
        current_model = current.split(":", 1)[0] if ":" in current else None
        for uid in adjacency.get(current, set()):
            if uid in visited:
                continue
            node = by_id.get(uid)
            source = sources.get(uid, {})
            if node is None:
                continue
            other_model = uid.split(":", 1)[0] if ":" in uid else None
            if current_model and other_model and current_model != other_model:
                continue
            cls = source.get("ifc_class") or ""
            domain = node.get("domain") or ("DUCT" if "Duct" in cls else "")
            fitting = node.get("category") == "FITTING" or cls == "IfcDuctFitting"
            floor_name = source.get("storey_name")
            if domain != "DUCT" or not fitting or (floor_name and not THIRD_FLOOR.search(floor_name)):
                continue
            visited.add(uid)
            related_fittings.add(uid)
            frontier.append(uid)
    chosen = []
    for node in nodes:
        source = sources[node["id"]]
        floor_name = source.get("storey_name")
        on_floor = bool(THIRD_FLOOR.search(floor_name or ""))
        cls = source.get("ifc_class") or ""
        domain = node.get("domain") or ("PIPE" if "Pipe" in cls else "DUCT" if "Duct" in cls else "")
        fitting = node.get("category") == "FITTING" or cls in {"IfcDuctFitting", "IfcPipeFitting"}
        fitting_context = fitting and (on_floor or (not floor_name and node["id"] in linked))
        if case == "tray":
            match = on_floor and cls == "IfcCableCarrierSegment"
        elif case == "pipe":
            match = node["id"] in seed_ids or (domain == "PIPE" and fitting_context)
        elif case == "duct":
            label = " ".join(str(source.get(k) or "") for k in ("name", "tag", "object_type", "type_name"))
            label += " " + " ".join(str(s.get("name") or "") for s in source.get("systems", []))
            match = (node["id"] in seed_ids or node["id"] in related_fittings or
                     (domain == "DUCT" and fitting and "302TK01" in label.upper() and (on_floor or not floor_name)))
        elif case == "duct_context":
            match = node["id"] in seed_ids or (domain == "DUCT" and fitting_context)
        else:
            raise ValueError(f"Unknown UC1 case: {case}")
        if match:
            chosen.append(node)
    return chosen


def case_topology(result: dict, case: str) -> tuple[list[dict], list[dict]]:
    nodes = case_nodes(result, case)
    ids = {node["id"] for node in nodes}
    edges = [edge for edge in result["topology"]["edges"] if edge["u"] in ids and edge["v"] in ids]
    return nodes, edges


def duct_choices(result: dict) -> list[dict]:
    """List all extracted third-floor duct segments, longest study-ready first."""
    rows = []
    for node in result["topology"]["nodes"]:
        element = result["elements"][node["id"]]
        source, derived = element["source"], element["derived"]
        if source.get("ifc_class") != "IfcDuctSegment" or not THIRD_FLOOR.search(source.get("storey_name") or ""):
            continue
        dims = source.get("dimensions") or {}
        width = (dims.get("width") or {}).get("value")
        height = (dims.get("height") or {}).get("value")
        diameter = (dims.get("diameter") or {}).get("value")
        label_text = " ".join(str(source.get(k) or "") for k in ("name", "object_type", "type_name")).casefold()
        named_round = "pyöreä kanava" in label_text or "round duct" in label_text
        length = (derived.get("length") or {}).get("value")
        orientation = (derived.get("orientation") or {}).get("value")
        eligible = ((width is not None and height is not None or diameter is not None or named_round)
                    and length is not None and length > 0
                    and orientation is not None and abs(orientation[2]) <= 0.0871557)
        if width is not None and height is not None:
            size = f"{width * 1000:g} × {height * 1000:g} mm"
        elif diameter is not None:
            size = f"Ø {diameter * 1000:g} mm · round duct"
        elif named_round:
            size = "diameter missing · round duct · geometry-only study"
        else:
            size = "size missing"
        label = f"{length:.2f} m" if length is not None else "length missing"
        label += f" · {size} · {(source.get('name') or 'Unnamed duct')[:65]} · {(source.get('guid') or '')[:8]}"
        if not eligible:
            label += " · inputs incomplete"
        rows.append((not eligible, -(length or 0), node["id"], {"label": label, "value": node["id"]}))
    return [option for _, _, _, option in sorted(rows)]
