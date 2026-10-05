"""The SUPPORT DESIGN MANAGER loop: brief -> autonomous tool calls -> outputs. No human step between start and finish."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .events import EventBus
from .policy import DeterministicManagerPolicy
from .session import DesignSession

MAX_STEPS = 400


def run_design(root: Path, out_dir: Path | None = None, policy=None, bus: EventBus | None = None, session_kwargs: dict | None = None) -> DesignSession:
    out_dir = out_dir or root / "outputs/design_sprint5"
    bus = bus or EventBus(None, out_dir / "agent_trace.jsonl")
    s = DesignSession(root, bus, out_dir=out_dir, **(session_kwargs or {}))
    run_with_policy(s, policy or DeterministicManagerPolicy())
    return s


def run_with_policy(s: DesignSession, policy) -> None:
    s.policy_name = getattr(policy, "name", type(policy).__name__)
    interp = policy.interpret_brief(s) if hasattr(policy, "interpret_brief") else None
    s.emit("BRIEF_RECEIVED", "manager", f"Design brief received ({s.brief['brief_id']} v{s.brief['version']}): {s.brief['text'].splitlines()[0]}",
           {"brief_id": s.brief["brief_id"], "version": s.brief["version"], "policy": s.policy_name, "interpretation": interp}, payload={"brief": s.brief, "interpretation": interp})
    for _ in range(MAX_STEPS):
        a = policy.next_action(s)
        if a is None:
            break
        s.decisions.append({"tool": a.tool, "args": a.args, "rationale": a.rationale, "decider": s.policy_name})
        s.emit("MANAGER_DECISION", "manager", f"Next: {a.tool} - {a.rationale}", {"tool": a.tool, "args": a.args, "decider": s.policy_name})
        res = s.call(a.tool, a.args, decider=s.policy_name)
        if not res["ok"] and a.tool == "finalize_design":
            break
    else:
        s.emit("ERROR", "manager", f"step limit {MAX_STEPS} reached without completing the design")
    s.bus.close()
