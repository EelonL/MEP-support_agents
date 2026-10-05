"""Structured real-time event stream. Events are emitted by the running workflow (tools and the manager), never scripted; timestamps are wall-clock."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

EVENT_TYPES = {
    "BRIEF_RECEIVED", "RUN_RECONSTRUCTION_STARTED", "RUN_RECONSTRUCTION_COMPLETED", "EVIDENCE_QUERY_STARTED", "EVIDENCE_FOUND", "EVIDENCE_GAP_FOUND", "ASSUMPTION_USED",
    "SUPPORT_SYSTEM_SELECTED", "OBSTACLE_GEOMETRY_LOADING", "OBSTACLE_GEOMETRY_LOADED", "LAYOUT_CANDIDATE_GENERATED", "HOST_SEARCH_STARTED", "HOST_FOUND", "HOST_NOT_FOUND",
    "ROD_PATH_CHECK_STARTED", "ROD_COLLISION_FOUND", "CHANNEL_CHECK_STARTED", "CHANNEL_COLLISION_FOUND", "LAYOUT_REVISION_STARTED", "RELOCATION_TRY", "SUPPORT_RELOCATED", "SUPPORT_INSERTED",
    "REVISION_FAILED", "FEASIBILITY_MAP_COMPLETED", "REPLAN_COMPLETED", "ENGINEERING_CHECK_COMPLETED", "LAYOUT_VALIDATED", "UNRESOLVED_DECISION", "FINAL_LAYOUT_ACCEPTED",
    "PIPE_RUN_CANDIDATES_RANKED", "PIPE_RUN_SELECTED", "PIPE_DIAMETER_DETERMINED", "PIPE_ORIENTATION_CLASSIFIED", "SERVICE_CLASSIFIED", "LOAD_CASES_EVALUATED", "LOAD_CASE_UNRESOLVED", "SUPPORT_FUNCTIONS_DERIVED",
    "SUPPORT_RULE_QUERY", "SUPPORT_RULE_FOUND", "SUPPORT_RULE_UNRESOLVED", "CLAMP_CATALOG_QUERY", "CLAMP_CANDIDATE_FOUND", "CLAMP_SELECTED", "SUPPORT_STATIONS_GENERATED", "ATTACHMENT_PATH_CLEAR", "ATTACHMENT_COLLISION",
    "VERTICAL_SUPPORT_UNRESOLVED", "THERMAL_MOVEMENT_REVIEW_REQUIRED", "FINAL_PIPE_LAYOUT_ACCEPTED", "FINAL_PIPE_LAYOUT_FAILED", "WATER_HAMMER_CALCULATED", "RESTRAINT_LOAD_DERIVED", "BRACE_REQUIRED", "BRACE_CANDIDATES_GENERATED",
    "BRACE_SELECTED", "BRACE_COLLISION", "COMBINED_REACTION_RECORDED", "DEMO_READINESS",
    "NO_FEASIBLE_LAYOUT", "BOM_GENERATED", "DESIGN_COMPLETED", "TOOL_CALL_STARTED", "TOOL_CALL_COMPLETED", "TOOL_CALL_REJECTED", "MANAGER_DECISION", "LAYOUT_CREATED", "SCENE_UPDATE", "ERROR",
}


class Event(BaseModel):
    seq: int
    timestamp: str
    t_rel_s: float
    run_id: str | None
    actor: str  # specialist / tool / manager
    event_type: str
    message: str
    payload_ref: str | None = None
    data: dict = Field(default_factory=dict)  # small structured summary; large payloads are referenced


class EventBus:
    def __init__(self, run_id: str | None = None, jsonl_path: Path | None = None):
        self.run_id = run_id
        self.events: list[Event] = []
        self.payloads: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._t0 = time.perf_counter()
        self._fh = None
        self._subs: list[Callable[[Event], None]] = []
        if jsonl_path is not None:
            jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(jsonl_path, "w", encoding="utf-8")

    def subscribe(self, fn: Callable[[Event], None]) -> None:
        self._subs.append(fn)

    def emit(self, event_type: str, actor: str, message: str, data: dict | None = None, payload: dict | None = None) -> Event:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type {event_type}")
        with self._lock:
            ref = None
            if payload is not None:
                ref = f"p{len(self.payloads):04d}"
                self.payloads[ref] = payload
            ev = Event(seq=len(self.events), timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), t_rel_s=round(time.perf_counter() - self._t0, 4), run_id=self.run_id,
                       actor=actor, event_type=event_type, message=message, payload_ref=ref, data=_jsonable(data or {}))
            self.events.append(ev)
            if self._fh:
                self._fh.write(ev.model_dump_json() + "\n")
                self._fh.flush()
        for fn in self._subs:
            fn(ev)
        return ev

    def since(self, seq: int) -> list[Event]:
        with self._lock:
            return list(self.events[seq:])

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: o.model_dump(mode="json") if hasattr(o, "model_dump") else (float(o) if hasattr(o, "__float__") else str(o))))
