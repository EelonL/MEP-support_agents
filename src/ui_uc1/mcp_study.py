"""In-process MCP boundary for the deterministic UC1 support study.

The server owns the analysed case and caches. MCP callers provide identifiers,
not geometry, loads, capacities, or arbitrary file paths.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel


class StudyEnvelope(BaseModel):
    payload: dict


def create_study_server(analysis: dict, progress: Callable[[str], None], caches: dict):
    from mcp.server import MCPServer

    from .design_case import design_case_area, design_case_segment
    from .focus import duct_choices

    server = MCPServer("UC1 support study")

    @server.tool()
    async def run_segment_study(element_uid: str) -> StudyEnvelope:
        """Study one visible 302TK01 duct segment; return evidence and unresolved checks."""
        if element_uid not in {choice["value"] for choice in duct_choices(analysis)}:
            raise ValueError("The requested duct is outside the focused UC1 study area")
        return StudyEnvelope(payload=design_case_segment(analysis, element_uid, progress, **caches))

    @server.tool()
    async def run_area_study() -> StudyEnvelope:
        """Study every visible 302TK01 duct segment, retaining blocked rows."""
        return StudyEnvelope(payload=design_case_area(analysis, progress, **caches))

    @server.tool()
    async def check_support_collisions(study_ifc_base64: str, structural_name: str | None = None) -> StudyEnvelope:
        """Check generated IFC parts against loaded BIM models and return BCF 2.1 issues."""
        from pathlib import Path

        from .collision_bcf import bcf_bytes, check_collisions
        from .data import resolve_ifcs

        paths = []
        for filename, mtime_ns, size in analysis["file_states"]:
            path = Path(filename)
            if not path.is_file() or (path.stat().st_mtime_ns, path.stat().st_size) != (mtime_ns, size):
                raise ValueError("An IFC file changed after analysis; reload the BIM4LCA case")
            paths.append(path)
        if structural_name:
            structural = resolve_ifcs([structural_name])[0]
            if structural not in paths:
                paths.append(structural)
        content = base64.b64decode(study_ifc_base64, validate=True)
        if not content.startswith(b"ISO-10303-21;"):
            raise ValueError("Generated study IFC is invalid")
        progress("Checking generated support geometry against IFC elements")
        report = check_collisions(content, paths, progress=progress)
        progress(f"Writing BCF review topics for {len(report['issues'])} measured intersections")
        report["bcf_base64"] = base64.b64encode(bcf_bytes(report)).decode("ascii")
        for issue in report["issues"]:
            issue.pop("bcf_snapshot_base64", None)
        return StudyEnvelope(payload=report)

    return server


async def _call(server: Any, tool_name: str, arguments: dict) -> dict:
    from mcp import Client

    async with Client(server) as client:
        result = await client.call_tool(tool_name, arguments)
    if result.is_error:
        message = "; ".join(getattr(block, "text", "") for block in result.content)
        raise RuntimeError(message or f"MCP tool {tool_name} failed")
    if not isinstance(result.structured_content, dict) or not isinstance(result.structured_content.get("payload"), dict):
        raise RuntimeError(f"MCP tool {tool_name} returned no structured result")
    return result.structured_content["payload"]


def call_study(analysis: dict, progress: Callable[[str], None], caches: dict,
               *, element_uid: str | None = None) -> dict:
    """Call the local MCP tool from a synchronous Dash worker thread."""
    server = create_study_server(analysis, progress, caches)
    tool_name = "run_area_study" if element_uid is None else "run_segment_study"
    arguments = {} if element_uid is None else {"element_uid": element_uid}
    return asyncio.run(_call(server, tool_name, arguments))


def call_collision_check(analysis: dict, progress: Callable[[str], None], caches: dict,
                         study_ifc: bytes, structural_name: str | None = None) -> dict:
    import base64

    server = create_study_server(analysis, progress, caches)
    return asyncio.run(_call(server, "check_support_collisions", {
        "study_ifc_base64": base64.b64encode(study_ifc).decode("ascii"),
        "structural_name": structural_name,
    }))
