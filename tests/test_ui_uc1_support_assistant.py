"""Scripted model tests exercise the real UC1 MCP client and host dispatch."""

import json

import pytest

from ui_uc1 import design_case
from ui_uc1.mcp_study import call_study
from ui_uc1.support_assistant import (OpenAIResponsesModel, StudyAssistantError,
                                      ask_supports, compact_evidence, configured)


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def respond(self, items, tools, previous_response_id):
        self.requests.append((items, tools, previous_response_id))
        return self.responses.pop(0)


def call(name, arguments, call_id="call_1"):
    return {"id": "response_1", "output": [{"type": "function_call", "name": name,
                                              "arguments": json.dumps(arguments), "call_id": call_id}]}


def answer(text):
    return {"id": "response_2", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": text}]}]}


@pytest.fixture
def case(monkeypatch):
    uids = ["model:first", "model:second"]
    monkeypatch.setattr("ui_uc1.focus.duct_choices", lambda _analysis: [{"value": uid} for uid in uids])
    seen = []
    review = {"status": "REVIEW", "element_uid": uids[1], "reasons": ["Missing geometry"]}
    completed = {"status": "UNRESOLVED", "element_uid": uids[0],
                 "design": {"n_supports": 2}, "validation_notes": ["Anchor capacity is unknown."]}
    area = {"scope": "AREA", "status": "UNRESOLVED", "duct_count": 2, "studied_count": 1,
            "review_count": 1, "duration_seconds": 1.2, "results": [completed, review],
            "segment_durations": [{"element_uid": uid, "seconds": 0.6} for uid in uids]}

    def study_area(_analysis, _progress, **_kwargs):
        seen.append(("area", {}))
        return area

    def study_segment(_analysis, uid, _progress, **_kwargs):
        seen.append(("segment", uid))
        return completed if uid == uids[0] else review

    monkeypatch.setattr(design_case, "design_case_area", study_area)
    monkeypatch.setattr(design_case, "design_case_segment", study_segment)
    return uids, seen, area, completed


def run(question, model, *, selected=None, retained=None, current=lambda: True):
    return ask_supports({}, question, selected, retained or {"area": None, "segments": {}},
                        lambda _message: None, {}, model, current)


def test_area_request_uses_one_mcp_area_call_and_preserves_rows(case):
    _uids, seen, area, _completed = case
    model = ScriptedModel(call("run_area_study", {}), answer("One candidate row; one review row."))
    result = run("Study all ducts in the focused area", model)
    assert seen == [("area", {})]
    assert result["area"] == area
    assert result["actions"][0]["tool"] == "run_area_study"
    assert result["actions"][0]["result"]["results"][1]["reasons"] == ["Missing geometry"]
    assert {tool["name"] for tool in model.requests[0][1]} == {"run_area_study", "run_segment_study"}
    assert all(tool["description"] and tool["parameters"]["type"] == "object"
               for tool in model.requests[0][1])
    assert model.requests[1][0][0]["call_id"] == "call_1"
    assert json.loads(model.requests[1][0][0]["output"])["rows"][1]["element_uid"] == "model:second"


def test_selected_segment_request_preserves_uncertainty_and_does_not_replace_area(case):
    uids, seen, area, completed = case
    model = ScriptedModel(call("run_segment_study", {"element_uid": uids[0]}),
                          answer("model:first has two unverified candidates; anchor capacity is unknown."))
    result = run("Study this duct", model, selected=uids[0], retained={"area": area, "segments": {}})
    assert seen == [("segment", uids[0])]
    assert result["segment"] == completed and result["area"] is None
    assert result["actions"][0]["element_uid"] == uids[0]
    assert "Anchor capacity is unknown." in model.requests[1][0][0]["output"]


def test_this_duct_cannot_be_redirected_to_a_different_focused_uid(case):
    uids, seen, _area, _completed = case
    with pytest.raises(StudyAssistantError, match="selected focused duct UID"):
        run("Study this duct", ScriptedModel(call("run_segment_study", {"element_uid": uids[1]})),
            selected=uids[0])
    assert not seen


def test_ambiguous_this_duct_clarifies_without_model_or_tool(case):
    _uids, seen, _area, _completed = case
    model = ScriptedModel()
    result = run("Study this duct", model)
    assert "Select" in result["answer"]
    assert not seen and not model.requests


def test_review_followup_uses_retained_reason_without_new_tool(case):
    _uids, seen, area, _completed = case
    model = ScriptedModel(answer("model:second needs review because geometry is missing."))
    result = run("What evidence is missing for model:second?", model, retained={"area": area, "segments": {}})
    assert not seen and not result["actions"]
    assert result["prior_study"] == {"scope": "AREA"}
    initial_context = json.loads(model.requests[0][0][0]["content"])
    assert len(initial_context["prior_area"]["rows"]) == 1
    assert initial_context["prior_area"]["rows"][0]["element_uid"] == "model:second"
    assert initial_context["prior_area"]["rows"][0]["reasons"] == ["Missing geometry"]


@pytest.mark.parametrize("name,args,reason", [
    ("check_support_collisions", {}, "unoffered tool"),
    ("run_segment_study", {"element_uid": "outside"}, "outside the focused"),
    ("run_area_study", {"unexpected": True}, "Invalid arguments"),
])
def test_host_rejects_bad_tool_calls(case, name, args, reason):
    _uids, seen, _area, _completed = case
    with pytest.raises(StudyAssistantError, match=reason):
        run("Please study", ScriptedModel(call(name, args)))
    assert not seen


def test_case_change_during_provider_call_discards_response(case):
    _uids, seen, _area, _completed = case
    current = [True]

    class ChangingModel(ScriptedModel):
        def respond(self, items, tools, previous_response_id):
            current[0] = False
            return super().respond(items, tools, previous_response_id)

    with pytest.raises(StudyAssistantError, match="case changed"):
        run("Study all", ChangingModel(call("run_area_study", {})), current=lambda: current[0])
    assert not seen


def test_compact_evidence_does_not_send_geometry(case):
    _uids, _seen, area, _completed = case
    summary = compact_evidence(area)
    assert summary["rows"][0]["candidate_supports"] == 2
    assert "design" not in summary["rows"][0]


def test_unconfigured_provider_leaves_direct_area_action_available(case, monkeypatch):
    _uids, seen, area, _completed = case
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert not configured()
    with pytest.raises(StudyAssistantError, match="not configured"):
        OpenAIResponsesModel()
    assert call_study({}, lambda _message: None, {}) == area
    assert seen == [("area", {})]


def test_repeated_identical_study_request_is_rejected(case):
    _uids, seen, _area, _completed = case
    model = ScriptedModel(call("run_area_study", {}), call("run_area_study", {}))
    with pytest.raises(StudyAssistantError, match="only study invocation"):
        run("Study all", model)
    assert seen == [("area", {})]


def test_provider_and_mcp_failures_do_not_return_completed_studies(case, monkeypatch):
    _uids, seen, _area, _completed = case

    class FailedProvider:
        def respond(self, _items, _tools, _previous_response_id):
            raise StudyAssistantError("Model provider is unavailable.")

    with pytest.raises(StudyAssistantError, match="provider is unavailable"):
        run("Study all", FailedProvider())
    assert not seen

    def failed_area(_analysis, _progress, **_kwargs):
        raise RuntimeError("deterministic calculation failed")

    monkeypatch.setattr(design_case, "design_case_area", failed_area)
    with pytest.raises(StudyAssistantError, match="MCP run_area_study failed"):
        run("Study all", ScriptedModel(call("run_area_study", {})))


def test_malformed_model_response_is_rejected(case):
    with pytest.raises(StudyAssistantError, match="invalid response"):
        run("Study all", ScriptedModel({"output": "not a list"}))
