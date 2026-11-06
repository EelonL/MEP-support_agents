from ui_uc1.focus import is_uc1_entity
from mep_support.topology.builder import build_topology
from mep_support.topology.io import to_dict
from ui_uc1.figures import issues
from ui_uc1.focus import case_topology


def test_uc1_filters_before_geometry(make_model, extract):
    model = make_model()
    model.storey.Name = "Level 03"
    model.duct("302TK01 supply", (0, 0, 0), (2, 0, 0))
    model.duct("other duct", (0, 2, 0), (2, 2, 0))
    model.block("IfcDuctFitting", "unlabelled duct elbow", (2, 0, 0))
    typed_fitting = model.block("IfcFlowFitting", "generic duct elbow", (2.5, 0, 0))
    model.assign_type(typed_fitting, "IfcDuctFittingType")
    model.tray("cable tray", (0, 4, 0), (2, 4, 0))
    model.pipe("other pipe", (0, 6, 0), (2, 6, 0))
    model.pipe("pipe fitting", (2, 6, 0), (2.5, 6, 0), cls="IfcPipeFitting")

    result = extract(model, element_filter=is_uc1_entity)
    assert {element.source.name for element in result.elements} == {
        "302TK01 supply", "other duct", "unlabelled duct elbow", "generic duct elbow"}
    assert all(element.derived.centroid is not None for element in result.elements)


def test_adjacent_floor_duct_provides_open_end_context_but_is_not_reported(make_model, extract):
    model = make_model()
    model.storey.Name = "Level 03"
    target = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    model.duct("continuation duct", (2, 0, 3), (4, 0, 3))

    result = extract(model, element_filter=is_uc1_entity)
    topology = to_dict(build_topology(result))
    analysis = {"topology": topology,
                "elements": {element.uid: element.model_dump(mode="json") for element in result.elements}}
    focused_nodes, _ = case_topology(analysis, "duct")
    target_uid = next(node["id"] for node in focused_nodes if node["guid"] == target.GlobalId)
    target_ends = [row["slot"] for row in topology["diagnostics"]["dead_ends"] if row["uid"] == target_uid]

    assert target_ends == ["START"]
    assert {row["element"] for row in issues(topology, {target_uid})} == {target_uid}
