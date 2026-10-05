"""Optional LLM manager built on the OpenAI Agents SDK (extra: pip install 'mep-support-agent[agents]'; needs OPENAI_API_KEY).

Architecture decision: ONE manager Agent whose tools are the typed deterministic tools of DesignSession, grouped by the five specialist responsibilities
(RUN_ANALYSIS, EVIDENCE, SUPPORT_PLANNING, SPATIAL_VALIDATION, ENGINEERING_REVIEW) in the tool descriptions. Separate specialist agents would add LLM calls
and nondeterminism without adding authority, so they are not created. The Agents SDK is used because it gives typed function tools, a bounded run loop
and tracing; the same tools also run under the deterministic policy, which is the reproducible baseline.

The manager cannot supply numbers: every tool schema contains identifiers and enums only (tested). It is NOT exercised by the unit tests (no live API).
"""

from __future__ import annotations

import json
import os

from .manager import MAX_STEPS
from .session import DesignSession

INSTRUCTIONS = """You are the SUPPORT DESIGN MANAGER for a research demonstration of automated HVAC duct support design.
Goal: follow the design brief by calling the provided tools until finalize_design has been called.
Rules you must obey:
- You never compute or invent numbers (stations, loads, capacities, spacings, clearances, dimensions). Tools compute everything; you only choose which tool to call next and with which identifier.
- If evidence is missing, use use_registered_assumption with a registered id, or leave the decision unresolved. Never present an assumption as manufacturer data.
- Suggested order: inspect_run, get_run_topology, get_applicable_evidence for every topic, select_support_system, use_registered_assumption for each assumption you need,
  load_spatial_context, generate_layout_candidates, start_layout (pick the candidate with the fewest host-infeasible supports), find_hosts, check_rod_paths, check_support_geometry,
  calculate_loads, check_capacity, validate_layout, then revise_layout while it repairs failures, replan_layout when local repairs are exhausted, generate_bom, finalize_design.
- A layout with FAIL checks must not be accepted; finalize_design reports that no feasible layout exists in that case. Do not weaken constraints.
Reply with a one-paragraph summary when finalize_design has completed."""


PIPE_INSTRUCTIONS = """You are the SUPPORT DESIGN MANAGER for the pipe-support reference case of a research demonstration.
Goal: follow the design brief by calling the provided tools until finalize_design has been called.
Rules you must obey:
- You never compute or invent numbers (diameters, spacings, loads, forces, angles, coordinates). Tools compute everything; you only choose which tool to call next and with which identifier.
- Determine the service, load cases and required support functions BEFORE selecting products. Diameter compatibility alone is only DIMENSIONALLY_COMPATIBLE, never engineering suitability.
- Missing evidence: use use_registered_assumption with a registered id, or leave the decision unresolved. Registered assumptions may supply the demo water-hammer inputs; a calculated transient or force is a derived value, never an assumption.
- Suggested order: list_pipe_run_candidates, select_pipe_run, inspect_pipe_run, assumptions (support mode, densities), determine_support_functions, get_support_rules for every topic, assumptions for the water-hammer inputs,
  calculate_water_hammer, assumptions (rod thread, environment), find_compatible_pipe_clamps, select_clamp, remaining assumptions, load_spatial_context, generate_support_stations, start_layout, find_hosts,
  check_attachment_paths, check_support_geometry, design_braces, validate_layout, revise_layout while it repairs failures, replan_layout when local repairs are exhausted, generate_bom, finalize_design.
- A layout with FAIL checks must not be accepted. Do not weaken constraints; report unresolved decisions.
Reply with a one-paragraph summary when finalize_design has completed."""


def build_manager_agent(session: DesignSession, model: str | None = None, instructions: str | None = None):
    from agents import Agent, FunctionTool

    tools = []
    for name, spec in session.specs.items():
        schema = spec.args_model.model_json_schema()
        schema.setdefault("properties", {})
        schema["additionalProperties"] = False
        schema["required"] = list(schema["properties"])

        def make(tool_name: str):
            async def invoke(ctx, args_json: str):
                args = json.loads(args_json or "{}")
                res = session.call(tool_name, args, decider="llm_manager")
                return json.dumps(res)[:12000]
            return invoke

        tools.append(FunctionTool(name=name, description=f"[{spec.specialist}] {spec.description}", params_json_schema=schema, on_invoke_tool=make(name), strict_json_schema=True))
    return Agent(name="SUPPORT DESIGN MANAGER", instructions=instructions or INSTRUCTIONS, tools=tools, model=model or os.environ.get("MEP_AGENT_MODEL", "gpt-4.1"))


def run_with_openai_manager(session: DesignSession, model: str | None = None, pipe: bool = False) -> str:
    """Run the whole design under the LLM manager. Requires OPENAI_API_KEY; raises a clear error otherwise."""
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set: the LLM manager cannot run (the deterministic policy needs no key)")
    from agents import Runner

    session.policy_name = f"openai_agents_manager:{model or os.environ.get('MEP_AGENT_MODEL', 'gpt-4.1')}"
    session.brief_interpretation = {"method": "interpreted by the LLM manager"}
    session.emit("BRIEF_RECEIVED", "manager", f"Design brief received ({session.brief['brief_id']} v{session.brief['version']})", {"policy": session.policy_name}, payload={"brief": session.brief})
    agent = build_manager_agent(session, model, PIPE_INSTRUCTIONS if pipe else None)
    result = Runner.run_sync(agent, session.brief["text"], max_turns=MAX_STEPS)
    session.bus.close()
    return str(result.final_output)
