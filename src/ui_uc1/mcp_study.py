"""In-process MCP boundary for the deterministic UC1 support study.

The server owns the analysed case and caches. MCP callers provide identifiers,
not geometry, loads, capacities, or arbitrary file paths.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class StudyEnvelope(BaseModel):
    payload: dict


def create_study_server(analysis: dict, progress: Callable[[str], None], caches: dict):
    from mcp.server import MCPServer

    from .design_case import design_case_area, design_case_segment
    from .focus import duct_choices

    server = MCPServer("UC1 support study")
    focused_uids = [choice["value"] for choice in duct_choices(analysis)]
    focused_set = set(focused_uids)
    topology = analysis.get("topology")
    topology_ids = {node["id"] for node in topology["nodes"]} if topology else None
    source_index = {}
    for extraction in analysis.get("extractions") or []:
        path = Path(extraction.path) if hasattr(extraction, "path") else None
        for element in extraction.elements:
            source_index[element.uid] = (element, path, getattr(extraction, "model_id", element.model_id))

    @server.tool()
    async def list_study_segments() -> StudyEnvelope:
        """List the focused 302TK01 duct identifiers eligible for a segment study."""
        return StudyEnvelope(payload={"element_uids": focused_uids})

    @server.tool()
    async def run_segment_study(element_uid: str) -> StudyEnvelope:
        """Study one visible 302TK01 duct segment; return evidence and unresolved checks."""
        if element_uid not in focused_set:
            raise ValueError("The requested duct is outside the focused UC1 study area")
        context = {}
        if topology_ids is not None:
            context["topology_ids"] = topology_ids
        if element_uid in source_index:
            context["study_source"] = source_index[element_uid]
        return StudyEnvelope(payload=design_case_segment(analysis, element_uid, progress, **caches, **context))

    @server.tool()
    async def run_area_study() -> StudyEnvelope:
        """Study all focused 302TK01 duct segments, retaining rows needing review or reporting errors."""
        return StudyEnvelope(payload=design_case_area(analysis, progress, **caches))

    @server.tool()
    async def check_support_constructability(study_ifc_base64: str, source_hvac_name: str | None = None,
                                             structural_name: str | None = None) -> StudyEnvelope:
        """Return deterministic R01–R06 checks for a generated support IFC."""
        import base64
        import binascii

        import ifcopenshell

        from mep_support.supports.checker import check_duct_supports
        from .data import MAX_UPLOAD_BYTES, resolve_ifcs

        loaded_paths = set()
        for filename, mtime_ns, size in analysis.get("file_states") or ():
            path = Path(filename).resolve()
            if not path.is_file() or (path.stat().st_mtime_ns, path.stat().st_size) != (mtime_ns, size):
                raise ValueError("An IFC file changed after analysis; reload the BIM4LCA case")
            loaded_paths.add(path)
        source_hvac = None
        if source_hvac_name is not None:
            source_hvac = resolve_ifcs([source_hvac_name])[0]
            if source_hvac not in loaded_paths:
                raise ValueError("Source HVAC IFC is outside the analysed case")
        structural = resolve_ifcs([structural_name])[0] if structural_name is not None else None
        if structural is not None and source_hvac is None:
            raise ValueError("Source HVAC IFC is required to assess structural alignment")
        if len(study_ifc_base64) > 4 * ((MAX_UPLOAD_BYTES + 2) // 3):
            raise ValueError("Generated study IFC exceeds the 100 MB limit")
        try:
            content = base64.b64decode(study_ifc_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Generated study IFC is invalid") from exc
        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError("Generated study IFC exceeds the 100 MB limit")
        if not content.startswith(b"ISO-10303-21;"):
            raise ValueError("Generated study IFC is invalid")
        try:
            study = ifcopenshell.file.from_string(content.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise ValueError("Generated study IFC is invalid") from exc
        return StudyEnvelope(payload=check_duct_supports(
            study, source_hvac=source_hvac, structural=structural, progress=progress))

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
        return await _call_client(client, tool_name, arguments)


async def _call_client(client: Any, tool_name: str, arguments: dict) -> dict:
    result = await client.call_tool(tool_name, arguments)
    if result.is_error:
        message = "; ".join(getattr(block, "text", "") for block in result.content)
        raise RuntimeError(message or f"MCP tool {tool_name} failed")
    if not isinstance(result.structured_content, dict) or not isinstance(result.structured_content.get("payload"), dict):
        raise RuntimeError(f"MCP tool {tool_name} returned no structured result")
    return result.structured_content["payload"]


def call_study(analysis: dict, progress: Callable[[str], None], caches: dict,
               *, element_uid: str | None = None) -> dict:
    """Call the direct area or selected-segment MCP tool from a Dash worker."""
    server = create_study_server(analysis, progress, caches)
    if element_uid is not None:
        return asyncio.run(_call(server, "run_segment_study", {"element_uid": element_uid}))
    return asyncio.run(_call(server, "run_area_study", {}))


def call_collision_check(analysis: dict, progress: Callable[[str], None], caches: dict,
                         study_ifc: bytes, structural_name: str | None = None) -> dict:
    import base64

    server = create_study_server(analysis, progress, caches)
    return asyncio.run(_call(server, "check_support_collisions", {
        "study_ifc_base64": base64.b64encode(study_ifc).decode("ascii"),
        "structural_name": structural_name,
    }))


def call_constructability_check(analysis: dict, progress: Callable[[str], None], caches: dict,
                                study_ifc: bytes, source_hvac_name: str | None = None,
                                structural_name: str | None = None) -> dict:
    """Call the R01–R06 MCP tool for a generated support IFC."""
    server = create_study_server(analysis, progress, caches)
    return asyncio.run(_call(server, "check_support_constructability", {
        "study_ifc_base64": base64.b64encode(study_ifc).decode("ascii"),
        "source_hvac_name": source_hvac_name,
        "structural_name": structural_name,
    }))
