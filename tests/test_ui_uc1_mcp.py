"""UC1 calls the deterministic study through real MCP tool messages."""

import asyncio

from mcp import Client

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
            assert {tool.name for tool in listed.tools} == {"list_study_segments", "run_area_study", "run_segment_study", "check_support_collisions"}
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


def test_direct_area_uses_one_area_tool_call(monkeypatch):
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [
        {"value": "model:first"}, {"value": "model:second"}])
    seen = []
    def area(_analysis, _progress, **_kwargs):
        seen.append("area")
        return {"scope": "AREA", "status": "UNRESOLVED", "duct_count": 2,
                "studied_count": 1, "blocked_count": 1,
                "results": [{"status": "UNRESOLVED", "element_uid": "model:first"},
                            {"status": "BLOCKED", "element_uid": "model:second", "reasons": ["Missing geometry"]}],
                "segment_durations": [{"element_uid": "model:first", "seconds": 0},
                                      {"element_uid": "model:second", "seconds": 0}]}
    monkeypatch.setattr(design_case, "design_case_area", area)
    result = call_study({}, lambda _message: None, {})
    assert seen == ["area"]
    assert (result["duct_count"], result["studied_count"], result["blocked_count"]) == (2, 1, 1)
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
