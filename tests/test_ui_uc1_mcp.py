"""UC1 calls the deterministic study through real MCP tool messages."""

import asyncio
import base64

from mcp import Client

from tests.fixtures.builder import SyntheticModel, run
from ui_uc1 import design_case
from ui_uc1.mcp_study import call_study, create_study_server


def test_uc1_study_tools_are_discoverable_and_return_structured_results(monkeypatch):
    analysis = {"case": "synthetic"}
    caches = {"host_cache": {}}
    seen = []
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [{"value": "model:duct"}])

    def segment(actual, uid, progress, **kwargs):
        seen.append(("segment", actual, uid, kwargs))
        progress("segment measured")
        return {"status": "UNRESOLVED", "element_uid": uid,
                "design": {"tagged_inputs": [{"evidence": "ASSUMPTION"}]}}

    monkeypatch.setattr(design_case, "design_case_segment", segment)
    def area(actual, progress, **kwargs):
        seen.append(("area", actual, kwargs))
        progress("area measured")
        return {"scope": "AREA", "status": "UNRESOLVED", "results": []}

    monkeypatch.setattr(design_case, "design_case_area", area)
    messages = []

    async def exercise():
        async with Client(create_study_server(analysis, messages.append, caches)) as client:
            listed = await client.list_tools()
            assert {tool.name for tool in listed.tools} == {"list_study_segments", "run_area_study", "run_segment_study", "check_support_constructability", "check_support_collisions"}
            listing = await client.call_tool("list_study_segments", {})
            assert listing.structured_content["payload"]["element_uids"] == ["model:duct"]
            result = await client.call_tool("run_segment_study", {"element_uid": "model:duct"})
            assert not result.is_error
            assert result.structured_content["payload"]["design"]["tagged_inputs"][0]["evidence"] == "ASSUMPTION"

    asyncio.run(exercise())
    assert messages == ["segment measured"]
    assert seen == [("segment", analysis, "model:duct", caches)]

    area = call_study(analysis, messages.append, caches)
    assert area["scope"] == "AREA"
    assert messages[-1] == "area measured"


def test_constructability_tool_returns_checks_and_rejects_untrusted_inputs(monkeypatch, tmp_path):
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [])
    model = SyntheticModel(unit="METRE")
    duct = model.duct("Supply duct", [0, 0, 2], [4, 0, 2])
    support = run("root.create_entity", model.f, ifc_class="IfcElementAssembly",
                  name="Ventilation duct support")
    rail = model.block("IfcMember", "Crossrail", [1, 0, 1.8])
    run("aggregate.assign_object", model.f, products=[rail], relating_object=support)
    model.relate_elements(support, duct)
    encoded = base64.b64encode(model.f.to_string().encode()).decode("ascii")
    source_path = tmp_path / "source.ifc"
    model.save(source_path)
    monkeypatch.setattr("ui_uc1.data.resolve_ifcs", lambda _names: [source_path])

    async def exercise():
        async with Client(create_study_server({"file_states": []}, lambda _: None, {})) as client:
            result = await client.call_tool("check_support_constructability",
                                            {"study_ifc_base64": encoded})
            assert not result.is_error
            row = result.structured_content["payload"]["supports"][0]
            assert row["support_id"] == support.GlobalId
            assert {check["rule_id"] for check in row["checks"]} == {
                "R01", "R02", "R03", "R04", "R05", "R06"}
            assert row["overall_status"] == "REVIEW"

            invalid = await client.call_tool("check_support_constructability",
                                             {"study_ifc_base64": "not-base64"})
            assert invalid.is_error
            outside = await client.call_tool("check_support_constructability",
                                             {"study_ifc_base64": encoded,
                                              "source_hvac_name": "source.ifc"})
            assert outside.is_error
        state = source_path.stat()
        analysis = {"file_states": [(str(source_path), state.st_mtime_ns, state.st_size)]}
        async with Client(create_study_server(analysis, lambda _: None, {})) as client:
            allowed = await client.call_tool("check_support_constructability",
                                             {"study_ifc_base64": encoded,
                                              "source_hvac_name": "source.ifc"})
            assert not allowed.is_error
            assert allowed.structured_content["payload"]["supports"][0]["support_id"] == support.GlobalId

    asyncio.run(exercise())


def test_direct_area_uses_one_area_tool_call(monkeypatch):
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [
        {"value": "model:first"}, {"value": "model:second"}])
    seen = []
    def area(_analysis, _progress, **_kwargs):
        seen.append("area")
        return {"scope": "AREA", "status": "UNRESOLVED", "duct_count": 2,
                "studied_count": 1, "review_count": 1,
                "results": [{"status": "UNRESOLVED", "element_uid": "model:first"},
                            {"status": "REVIEW", "element_uid": "model:second", "reasons": ["Missing geometry"]}],
                "segment_durations": [{"element_uid": "model:first", "seconds": 0},
                                      {"element_uid": "model:second", "seconds": 0}]}
    monkeypatch.setattr(design_case, "design_case_area", area)
    result = call_study({}, lambda _message: None, {})
    assert seen == ["area"]
    assert (result["duct_count"], result["studied_count"], result["review_count"]) == (2, 1, 1)
    assert result["results"][1]["reasons"] == ["Missing geometry"]
    assert [row["element_uid"] for row in result["segment_durations"]] == ["model:first", "model:second"]


def test_uc1_mcp_rejects_duct_outside_focused_area(monkeypatch):
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [{"value": "model:duct"}])

    async def exercise():
        async with Client(create_study_server({}, lambda _: None, {})) as client:
            result = await client.call_tool("run_segment_study", {"element_uid": "model:other"})
            assert result.is_error
            assert result.structured_content is None

    asyncio.run(exercise())
