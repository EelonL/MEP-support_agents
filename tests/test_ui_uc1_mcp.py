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

    def area(actual, progress, **kwargs):
        seen.append(("area", actual, kwargs))
        progress("area measured")
        return {"scope": "AREA", "status": "UNRESOLVED", "results": [segment(actual, "model:duct", progress, **kwargs)]}

    monkeypatch.setattr(design_case, "design_case_segment", segment)
    monkeypatch.setattr(design_case, "design_case_area", area)
    messages = []

    async def exercise():
        async with Client(create_study_server(analysis, messages.append, caches)) as client:
            listed = await client.list_tools()
            assert {tool.name for tool in listed.tools} == {"run_segment_study", "run_area_study", "check_support_collisions"}
            result = await client.call_tool("run_segment_study", {"element_uid": "model:duct"})
            assert not result.is_error
            assert result.structured_content["payload"]["design"]["tagged_inputs"][0]["evidence"] == "ASSUMPTION"

    asyncio.run(exercise())
    assert messages == ["segment measured"]
    assert seen == [("segment", analysis, "model:duct", caches)]

    assert call_study(analysis, messages.append, caches)["scope"] == "AREA"
    assert messages[-2:] == ["area measured", "segment measured"]


def test_uc1_mcp_rejects_duct_outside_focused_area(monkeypatch):
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [{"value": "model:duct"}])

    async def exercise():
        async with Client(create_study_server({}, lambda _: None, {})) as client:
            result = await client.call_tool("run_segment_study", {"element_uid": "model:other"})
            assert result.is_error
            assert result.structured_content is None

    asyncio.run(exercise())
