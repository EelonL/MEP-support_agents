from ui_uc1.focus import case_topology, duct_choices
from ui_uc1.figures import issues


def test_focus_selects_only_matching_third_floor_ifc_elements():
    rows = [
        ("duct", "IfcDuctSegment", "3. kerros", "302TK01", []),
        ("tray", "IfcCableCarrierSegment", "Level 03", "tray", []),
        ("other_duct", "IfcDuctSegment", "3. kerros", "other", []),
        ("other_floor", "IfcCableCarrierSegment", "Level 2", "tray", []),
        ("unknown_floor", "IfcCableCarrierSegment", None, "tray", []),
        ("system_duct", "IfcDuctSegment", "Third floor", "", [{"name": "302TK01"}]),
        ("duct_fitting", "IfcDuctFitting", "Level 03", "elbow without identifier", []),
        ("linked_fitting", "IfcFlowFitting", None, "unassigned elbow", []),
        ("unlinked_fitting", "IfcDuctFitting", None, "unassigned other elbow", []),
        ("other_floor_fitting", "IfcDuctFitting", "Level 2", "other floor elbow", []),
        ("pipe", "IfcPipeSegment", "Level 03", "heating pipe", []),
        ("fitting", "IfcPipeFitting", "Level 03", "elbow", []),
        ("generic_pipe", "IfcFlowSegment", "Level 03", "pipe via type", []),
        ("other_floor_pipe", "IfcPipeSegment", "Level 2", "pipe", []),
    ]
    result = {
        "elements": {uid: {"source": {"ifc_class": cls, "storey_name": floor, "name": name, "systems": systems}}
                     for uid, cls, floor, name, systems in rows},
        "topology": {"nodes": [{"id": uid,
                                 "domain": "PIPE" if uid == "generic_pipe" else "DUCT" if uid == "linked_fitting" else "",
                                 "category": "FITTING" if "fitting" in uid else "SEGMENT"} for uid, *_ in rows],
                     "edges": [{"u": "duct", "v": "system_duct"}, {"u": "tray", "v": "other_floor"},
                               {"u": "pipe", "v": "fitting"},
                               {"u": "duct", "v": "linked_fitting", "source": "GEOMETRIC_INFERENCE"}]},
    }
    duct_nodes, duct_edges = case_topology(result, "duct")
    floor_context_nodes, floor_context_edges = case_topology(result, "duct_context")
    tray_nodes, tray_edges = case_topology(result, "tray")
    pipe_nodes, pipe_edges = case_topology(result, "pipe")
    context_nodes, context_edges = case_topology(result, "duct_pipe")
    assert {n["id"] for n in duct_nodes} == {"duct", "system_duct", "linked_fitting"}
    assert len(duct_edges) == 2
    assert next(e for e in duct_edges if e["v"] == "linked_fitting")["source"] == "GEOMETRIC_INFERENCE"
    assert {n["id"] for n in floor_context_nodes} == {"duct", "system_duct", "duct_fitting", "linked_fitting"}
    assert len(floor_context_edges) == 2
    assert {n["id"] for n in tray_nodes} == {"tray"}
    assert tray_edges == []
    assert {n["id"] for n in pipe_nodes} == {"pipe", "fitting", "generic_pipe"}
    assert len(pipe_edges) == 1
    assert {n["id"] for n in context_nodes} == {"duct", "system_duct", "linked_fitting",
                                                "pipe", "fitting", "generic_pipe"}
    assert len(context_edges) == 3
    result["topology"]["diagnostics"] = {"isolated": [
        {"uid": "duct_fitting", "ifc_class": "IfcDuctFitting"},
    ]}
    focused_issue_rows = issues(result["topology"], {n["id"] for n in duct_nodes})
    floor_issue_rows = issues(result["topology"], {n["id"] for n in floor_context_nodes})
    assert focused_issue_rows == []
    assert {row["element"] for row in floor_issue_rows} == {"duct_fitting"}


def test_duct_selector_picks_longest_measured_horizontal_segment_first():
    rows = [("short", 2.0, 0.0), ("long", 4.0, 0.0), ("vertical", 6.0, 1.0)]
    result = {
        "topology": {"nodes": [{"id": uid} for uid, *_ in rows]},
        "elements": {
            uid: {"source": {"ifc_class": "IfcDuctSegment", "storey_name": "Level 03", "name": "302TK01 supply",
                             "guid": uid, "dimensions": {"width": {"value": 0.5}, "height": {"value": 0.4}}},
                  "derived": {"length": {"value": length}, "orientation": {"value": [0, 0, z]}}}
            for uid, length, z in rows},
    }
    result["topology"]["nodes"].append({"id": "elbow", "domain": "DUCT", "category": "FITTING"})
    result["elements"]["elbow"] = {"source": {"ifc_class": "IfcDuctFitting", "storey_name": "Level 03", "name": "elbow"},
                                     "derived": {}}
    result["topology"]["nodes"].extend([{"id": "other_system"}, {"id": "round"}, {"id": "round_missing_size"}, {"id": "other_floor"}])
    result["elements"]["other_system"] = {
        "source": {"ifc_class": "IfcDuctSegment", "storey_name": "Level 03", "name": "Other ventilation",
                   "dimensions": {"width": {"value": 0.6}, "height": {"value": 0.3}}},
        "derived": {"length": {"value": 5.0}, "orientation": {"value": [1, 0, 0]}},
    }
    result["elements"]["round"] = {
        "source": {"ifc_class": "IfcDuctSegment", "storey_name": "Level 03", "name": "302TK01 Round ventilation",
                   "dimensions": {"diameter": {"value": 0.25}}},
        "derived": {"length": {"value": 8.0}, "orientation": {"value": [1, 0, 0]}},
    }
    result["elements"]["round_missing_size"] = {
        "source": {"ifc_class": "IfcDuctSegment", "storey_name": "Level 03", "name": "302TK01 Pyöreä kanava FeZn",
                   "dimensions": {}},
        "derived": {"length": {"value": 7.0}, "orientation": {"value": [1, 0, 0]}},
    }
    result["elements"]["other_floor"] = {
        "source": {"ifc_class": "IfcDuctSegment", "storey_name": "Level 02", "name": "Other floor",
                   "dimensions": {"width": {"value": 0.6}, "height": {"value": 0.3}}},
        "derived": {"length": {"value": 9.0}, "orientation": {"value": [1, 0, 0]}},
    }
    choices = duct_choices(result)
    assert [choice["value"] for choice in choices] == ["round", "round_missing_size", "long", "short", "vertical"]
    assert "8.00 m" in choices[0]["label"]
    assert "Ø 250 mm · round duct" in choices[0]["label"]
    assert "diameter missing · round duct" in choices[1]["label"]
    assert "500 × 400 mm" in choices[2]["label"]
    assert "inputs incomplete" in choices[-1]["label"]
