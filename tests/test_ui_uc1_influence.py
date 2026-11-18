"""UC1 scope keeps every measured or IFC-linked candidate in the target neighborhood."""

from ui_uc1.entity_filter import is_uc1_entity
from ui_uc1.influence import scope_extractions


def test_scope_keeps_nearby_and_ifc_linked_ducts_but_excludes_distant_network(make_model, extract):
    model = make_model()
    model.storey.Name = "Level 03"
    target = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    continuation = model.duct("unlabelled continuation", (2.05, 0, 3), (4, 0, 3))
    distant = model.duct("unrelated supply", (20, 0, 3), (22, 0, 3))
    linked = model.duct("explicitly linked", (40, 0, 3), (42, 0, 3))
    model.relate_elements(target, linked)

    result = extract(model, element_filter=is_uc1_entity)
    scoped, measured_count = scope_extractions([result], 0.30)
    guids = {element.source.guid for element in scoped[0].elements}

    assert measured_count == 4
    assert guids == {target.GlobalId, continuation.GlobalId, linked.GlobalId}
    assert distant.GlobalId not in guids
    assert all(element.derived.bbox_min is not None for element in scoped[0].elements)


def test_scope_keeps_target_with_missing_geometry_and_does_not_invent_position(make_model, extract):
    model = make_model()
    model.storey.Name = "Level 03"
    target = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    target.Representation = None
    model.duct("distant", (20, 0, 3), (22, 0, 3))

    result = extract(model, element_filter=is_uc1_entity)
    scoped, _ = scope_extractions([result], 0.30)

    assert [element.source.guid for element in scoped[0].elements] == [target.GlobalId]
    assert scoped[0].elements[0].derived.bbox_min is None
