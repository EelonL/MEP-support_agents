"""Optional model-directed UC1 study host; deterministic MCP tools own all calculations."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .mcp_study import _call_client, create_study_server

ALLOWED_TOOLS = frozenset({"run_area_study", "run_segment_study"})
MAX_TOOL_ROUNDS = 2
INSTRUCTIONS = (
    "You answer questions about the focused UC1 duct support study. Use only the offered study tools "
    "when a new calculation is needed. A whole-area request needs one run_area_study call. "
    "Use retained evidence for follow-ups without repeating a study. Ask for a duct UID or selection "
    "if 'this duct' is ambiguous. Never calculate or invent geometry, loads, capacities, hosts or statuses. "
    "UNRESOLVED means an unverified candidate, BLOCKED means missing study inputs, and ERROR means execution failed. "
    "Cite the relevant duct UID and recorded reason or uncertainty. Do not claim code compliance."
)


class StudyAssistantError(RuntimeError):
    """A provider, MCP, or schema failure visible to the Support study UI."""


class OpenAIResponsesModel:
    """Small server-side Responses API adapter; credentials never reach the browser."""

    def __init__(self, *, api_key: str | None = None, model: str | None = None):
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model = model or os.environ.get("UC1_SUPPORT_MODEL", "gpt-4.1")
        if not self.api_key:
            raise StudyAssistantError("Ask about supports is unavailable: OPENAI_API_KEY is not configured.")

    def respond(self, items: list[dict], tools: list[dict], previous_response_id: str | None) -> dict:
        payload = {"model": self.model, "instructions": INSTRUCTIONS, "input": items,
                   "tools": tools, "store": True}
        if previous_response_id:
            payload["previous_response_id"] = previous_response_id
        request = Request("https://api.openai.com/v1/responses",
                          data=json.dumps(payload).encode("utf-8"), method="POST",
                          headers={"Authorization": f"Bearer {self.api_key}",
                                   "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as exc:
            raise StudyAssistantError(f"Model provider returned HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise StudyAssistantError(f"Model provider is unavailable: {exc}.") from exc


def configured() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


def selected_duct_uid(token: str | None, focused_uids: list[str]) -> str | None:
    try:
        target = json.loads(token) if token else None
    except (TypeError, ValueError):
        return None
    return target[1] if isinstance(target, list) and len(target) == 2 and target[0] == "node" and target[1] in focused_uids else None


def _row_evidence(row: dict) -> dict:
    design = row.get("design") or {}
    return {"element_uid": row.get("element_uid"), "status": row.get("status"),
            "reasons": row.get("reasons", []), "validation_notes": row.get("validation_notes", []),
            "candidate_supports": design.get("n_supports"), "design_status": design.get("design_status"),
            "host_counts": row.get("host_counts"), "hosts_with_geometry": row.get("hosts_with_geometry")}


def compact_evidence(result: dict) -> dict:
    if result.get("scope") == "AREA":
        return {"scope": "AREA", "status": result.get("status"), "duct_count": result.get("duct_count"),
                "studied_count": result.get("studied_count"), "blocked_count": result.get("blocked_count"),
                "duration_seconds": result.get("duration_seconds"),
                "rows": [_row_evidence(row) for row in result.get("results", [])]}
    return {"scope": "SEGMENT", **_row_evidence(result)}


def _arguments(name: str, raw: str, focused_uids: set[str]) -> dict:
    try:
        args = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise StudyAssistantError("Model supplied invalid JSON tool arguments.") from exc
    if not isinstance(args, dict):
        raise StudyAssistantError("Model tool arguments must be a JSON object.")
    if name == "run_area_study" and args == {}:
        return args
    if name == "run_segment_study" and set(args) == {"element_uid"} and isinstance(args["element_uid"], str):
        if args["element_uid"] not in focused_uids:
            raise StudyAssistantError("The requested duct is outside the focused UC1 study area.")
        return args
    raise StudyAssistantError(f"Invalid arguments for {name}.")


async def _ask(analysis: dict, question: str, selected_uid: str | None, retained: dict,
               progress: Callable[[str], None], caches: dict, model, is_current: Callable[[], bool]) -> dict:
    from mcp import Client

    from .focus import duct_choices

    focused_uids = [choice["value"] for choice in duct_choices(analysis)]
    if selected_uid not in focused_uids:
        selected_uid = None
    if "this duct" in question.casefold() and selected_uid is None:
        return {"answer": "Select a focused duct or identify its element UID, then ask again.",
                "actions": [], "area": None, "segment": None, "segments": {}}
    if not is_current():
        raise StudyAssistantError("The case changed; reload it before asking about supports.")
    relevant_uids = {uid for uid in focused_uids if uid in question or uid == selected_uid}
    prior_area = compact_evidence(retained["area"]) if retained.get("area") else None
    if prior_area is not None and relevant_uids:
        prior_area["rows"] = [row for row in prior_area["rows"] if row["element_uid"] in relevant_uids]
    prior_segments = {uid: compact_evidence(row) for uid, row in retained.get("segments", {}).items()
                      if not relevant_uids or uid in relevant_uids}
    context = {"question": question, "scope": "focused 302TK01 duct segments",
               "focused_element_uids": focused_uids, "selected_element_uid": selected_uid,
               "prior_area": prior_area, "prior_segments": prior_segments}
    server = create_study_server(analysis, progress, caches)
    async with Client(server) as client:
        listed = await client.list_tools()
        offered = []
        for tool in listed.tools:
            if tool.name in ALLOWED_TOOLS:
                schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
                if not isinstance(schema, dict):
                    raise StudyAssistantError(f"MCP tool {tool.name} has no input schema.")
                offered.append({"type": "function", "name": tool.name,
                                "description": tool.description or "", "parameters": schema})
        if {tool["name"] for tool in offered} != ALLOWED_TOOLS:
            raise StudyAssistantError("Required UC1 study tools are unavailable.")
        inputs = [{"role": "user", "content": json.dumps(context, ensure_ascii=False)}]
        previous_id = None
        seen = set()
        actions = []
        area = segment = None
        segments = {}
        for _round in range(MAX_TOOL_ROUNDS + 1):
            progress("Asking the support-study assistant…")
            response = model.respond(inputs, offered, previous_id)
            if not is_current():
                raise StudyAssistantError("The case changed while the question was running; the response was discarded.")
            if not isinstance(response, dict) or not isinstance(response.get("output"), list):
                raise StudyAssistantError("Model provider returned an invalid response.")
            calls = [item for item in response["output"] if item.get("type") == "function_call"]
            if not calls:
                answer = " ".join(part.get("text", "") for item in response["output"]
                                  if item.get("type") == "message" for part in item.get("content", [])
                                  if part.get("type") == "output_text").strip()
                if not answer:
                    raise StudyAssistantError("Model provider returned no answer.")
                prior_study = None
                if not actions:
                    matching_segments = [uid for uid in relevant_uids if uid in retained.get("segments", {})]
                    if matching_segments:
                        prior_study = {"scope": "SEGMENT", "element_uid": sorted(matching_segments)[0]}
                    elif retained.get("area"):
                        prior_study = {"scope": "AREA"}
                return {"answer": answer, "actions": actions, "area": area,
                        "segment": segment, "segments": segments, "prior_study": prior_study}
            if _round >= MAX_TOOL_ROUNDS:
                raise StudyAssistantError("The assistant exceeded the study-tool round limit.")
            previous_id = response.get("id")
            if not previous_id:
                raise StudyAssistantError("Model provider omitted the response ID for tool results.")
            inputs = []
            for call in calls:
                name = call.get("name")
                if name not in ALLOWED_TOOLS:
                    raise StudyAssistantError(f"The model requested an unoffered tool: {name}.")
                args = _arguments(name, call.get("arguments"), set(focused_uids))
                if "this duct" in question.casefold() and selected_uid is not None and (
                    name != "run_segment_study" or args.get("element_uid") != selected_uid
                ):
                    raise StudyAssistantError("This-duct requests must study the selected focused duct UID.")
                if (name == "run_area_study" and seen) or any(row[0] == "run_area_study" for row in seen):
                    raise StudyAssistantError("An area study must be the only study invocation in this request.")
                marker = (name, json.dumps(args, sort_keys=True))
                if marker in seen:
                    raise StudyAssistantError(f"The model repeated {name} with the same arguments.")
                seen.add(marker)
                if not is_current():
                    raise StudyAssistantError("The case changed before the study tool could run.")
                progress(f"Running {name}" + (f" for {args['element_uid']}" if args else ""))
                try:
                    result = await _call_client(client, name, args)
                except Exception as exc:
                    raise StudyAssistantError(f"MCP {name} failed: {exc}") from exc
                if name == "run_area_study":
                    valid = result.get("scope") == "AREA" and isinstance(result.get("results"), list)
                else:
                    valid = result.get("element_uid") == args["element_uid"] and result.get("status") in {"UNRESOLVED", "BLOCKED", "ERROR"}
                if not valid:
                    raise StudyAssistantError(f"MCP {name} returned an invalid study result.")
                if not is_current():
                    raise StudyAssistantError("The case changed during the study; the result was discarded.")
                actions.append({"tool": name, "element_uid": args.get("element_uid"), "result": result})
                if name == "run_area_study":
                    area = result
                else:
                    segment = result
                    segments[args["element_uid"]] = result
                call_id = call.get("call_id")
                if not isinstance(call_id, str) or not call_id:
                    raise StudyAssistantError("Model tool call omitted its call ID.")
                inputs.append({"type": "function_call_output", "call_id": call_id,
                               "output": json.dumps(compact_evidence(result), ensure_ascii=False)})
        raise StudyAssistantError("The assistant did not finish its answer.")


def ask_supports(analysis: dict, question: str, selected_uid: str | None, retained: dict,
                 progress: Callable[[str], None], caches: dict, model,
                 is_current: Callable[[], bool]) -> dict:
    """Run the scoped tool-use loop in the Dash worker thread."""
    import asyncio

    try:
        return asyncio.run(_ask(analysis, question, selected_uid, retained, progress, caches, model, is_current))
    except ExceptionGroup as exc:
        pending = list(exc.exceptions)
        while pending:
            item = pending.pop(0)
            if isinstance(item, StudyAssistantError):
                raise item from exc
            if isinstance(item, ExceptionGroup):
                pending.extend(item.exceptions)
        raise StudyAssistantError(f"MCP session failed: {exc}") from exc
