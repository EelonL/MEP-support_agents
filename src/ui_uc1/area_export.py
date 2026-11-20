"""One download containing every exportable segment in an area study."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import ifcopenshell

from mep_support.research.host_feasibility import _Hosts
from mep_support.research.hostgeom import load_hosts

from .data import element_for_study
from .ifc_export import export_study_ifc
from .visual_mesh import tessellate


def export_area_study_zip(area: dict, analysis: dict, *, structural_path: Path | None = None,
                          selected_details: dict | None = None, preview_mode: bool = True,
                          preview_rod_length_m: float | None = None,
                          preview_rod_diameter_m: float | None = 0.008,
                          progress: Callable[[str], None] | None = None) -> bytes:
    """Export every completed segment; list blocked or failed rows in the manifest."""
    if area.get("scope") != "AREA":
        raise ValueError("An area study is required for area export")
    details = {} if selected_details is None else selected_details
    if not isinstance(details, dict):
        raise ValueError("Area support details must be an object keyed by element UID")
    manifest = {"scope": "302TK01 duct segments shown in the focused viewer",
                "requested_segments": len(area["results"]), "exported_segments": 0,
                "all_file": "all.ifc",
                "segments": []}
    sources = {}
    wanted_by_path = {}
    source_by_guid = {}
    for result in area["results"]:
        if result["status"] != "UNRESOLVED":
            continue
        uid = result["element_uid"]
        source = element_for_study(analysis, uid)
        sources[uid] = source
        if source is not None and source[1] is not None:
            guid = source[0].source.guid
            previous = source_by_guid.get(guid)
            if previous is not None and previous != source[1]:
                raise ValueError(f"Source duct {guid} occurs in multiple IFC models. "
                                 "Choose one building alternative before exporting all.ifc.")
            source_by_guid[guid] = source[1]
            wanted_by_path.setdefault(source[1], {})[source[0].source.guid] = uid
    meshes = {}
    mesh_failures = {}
    for path, wanted in wanted_by_path.items():
        try:
            found, missing = tessellate(path, wanted)
        except Exception as exc:
            mesh_failures.update({uid: f"IFC mesh extraction failed: {exc}" for uid in wanted.values()})
            continue
        meshes.update({mesh["uid"]: mesh for mesh in found})
        mesh_failures.update({row["uid"]: row["reason"] for row in missing})
    structural_ifc = ifcopenshell.open(str(structural_path)) if structural_path is not None else None
    needs_preview_hosts = any(r["status"] == "UNRESOLVED" and r["design"].get("assembly") is None
                              for r in area["results"])
    structural_host_index = (_Hosts(load_hosts(structural_ifc, str(structural_path),
                                               classes=("IfcSlab", "IfcBeam")).meshes)
                             if structural_ifc is not None and preview_mode and
                             preview_rod_length_m is None and needs_preview_hosts else None)
    source_ifcs = {}
    source_host_indices = {}
    covering_cache = {}
    combined_ifc = None
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for index, result in enumerate(area["results"], 1):
            if progress is not None and (index == 1 or index % 5 == 0 or index == len(area["results"])):
                progress(f"Preparing support IFCs: {index}/{len(area['results'])} duct segments")
            uid = result.get("element_uid")
            record = {"element_uid": uid, "study_status": result["status"],
                      "support_count": result.get("design", {}).get("n_supports", 0),
                      "file": None, "reasons": result.get("reasons", [])}
            if result["status"] == "UNRESOLVED":
                source = sources.get(uid)
                if source is None or source[1] is None:
                    record["reasons"] = ["Selected IFC duct source is unavailable for export"]
                elif uid not in meshes:
                    record["reasons"] = [mesh_failures.get(uid, "Selected IFC duct mesh is unavailable for export")]
                else:
                    segment_details = details.get(uid, {})
                    if not isinstance(segment_details, dict):
                        raise ValueError(f"Support details for {uid} must be keyed by support number")
                    supports = [{**support, **({"selected_support_detail": segment_details[str(support["index"] + 1)]}
                                              if str(support["index"] + 1) in segment_details else {})}
                                for support in result["design"]["supports"]]
                    prepared = {**result, "design": {**result["design"], "supports": supports}}
                    try:
                        needs_source_hosts = (preview_mode and preview_rod_length_m is None and
                                              prepared["design"].get("assembly") is None)
                        if (structural_ifc is not None or needs_source_hosts) and source[1] not in source_ifcs:
                            source_ifcs[source[1]] = ifcopenshell.open(str(source[1]))
                        if needs_source_hosts and source[1] not in source_host_indices:
                            source_host_indices[source[1]] = _Hosts(load_hosts(
                                source_ifcs[source[1]], str(source[1]),
                                classes=("IfcSlab", "IfcBeam")).meshes)
                        export_options = dict(
                            source_path=source[1], source_guid=source[0].source.guid,
                            structural_path=structural_path, preview_mode=preview_mode,
                            preview_rod_length_m=preview_rod_length_m,
                            preview_rod_diameter_m=preview_rod_diameter_m,
                            source_mesh=meshes[uid], source_ifc=source_ifcs.get(source[1]),
                            structural_ifc=structural_ifc, structural_host_index=structural_host_index,
                            source_host_index=source_host_indices.get(source[1]),
                            covering_cache=covering_cache)
                        content = export_study_ifc(prepared, list(range(len(supports))), **export_options)
                        if combined_ifc is None:
                            combined_ifc = ifcopenshell.file.from_string(content.decode("utf-8"))
                        else:
                            candidate_ifc = ifcopenshell.file.from_string(combined_ifc.to_string())
                            export_study_ifc(prepared, list(range(len(supports))),
                                             **export_options, target_ifc=candidate_ifc)
                            combined_ifc = candidate_ifc
                    except Exception as exc:
                        record["reasons"] = [f"IFC export failed: {exc}"]
                    else:
                        filename = f"duct_{index:03d}_{source[0].source.guid}.ifc"
                        archive.writestr(filename, content)
                        record["file"] = filename
                        manifest["exported_segments"] += 1
            manifest["segments"].append(record)
        if combined_ifc is not None:
            archive.writestr("all.ifc", combined_ifc.to_string().encode("utf-8"))
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    if manifest["exported_segments"] == 0:
        reasons = "; ".join(f"{row['element_uid']}: {', '.join(row['reasons'])}"
                            for row in manifest["segments"] if row["reasons"])
        raise ValueError(f"No area segment could be exported. {reasons[:1000]}")
    return output.getvalue()
