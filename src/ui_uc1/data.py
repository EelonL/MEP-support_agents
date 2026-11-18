"""Deterministic-core adapters and bounded, server-side analysis cache."""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from functools import lru_cache
from pathlib import Path
from time import perf_counter

from mep_support.domain import ExtractionResult, MepElement
from mep_support.ifc.extract import extract_model
from mep_support.ifc.report import build_report
from mep_support.topology.builder import build_topology
from mep_support.topology.config import TopologyConfig
from mep_support.topology.io import to_dict

from .cache import cache_path, read_cache, write_cache
from .influence import scope_extractions


ROOT = Path(__file__).resolve().parents[2]
IFC_DIR = ROOT / "data" / "ifc"
OUTPUT_DIR = ROOT / "outputs"
MAX_UPLOAD_BYTES = 100_000_000


def _within(path: Path, directory: Path) -> bool:
    return path.resolve().is_relative_to(directory.resolve())


def available_ifcs() -> list[str]:
    """List only IFCs already placed in the configured local input directory."""
    if not IFC_DIR.is_dir():
        return []
    return sorted(str(p.relative_to(IFC_DIR)) for p in IFC_DIR.rglob("*.ifc") if p.is_file() and _within(p, IFC_DIR))


def uploaded_name(path: Path) -> str | None:
    """Recover the original display name from a stored upload path."""
    if path.parent != IFC_DIR / "uploads":
        return None
    match = re.fullmatch(r"[0-9a-f]{32}_(.+)", path.stem)
    return match.group(1) if match else None


def save_uploaded_ifc(filename: str, contents: str) -> str:
    """Save a user-selected IFC under data/ifc/uploads; return its picker name."""
    name = Path(str(filename).replace("\\", "/")).name
    if not name or Path(name).suffix.lower() != ".ifc":
        raise ValueError("Choose a file with the .ifc extension.")
    if not isinstance(contents, str) or "," not in contents:
        raise ValueError(f"{name}: upload data is missing.")
    header, encoded = contents.split(",", 1)
    if not header.startswith("data:") or not header.endswith(";base64"):
        raise ValueError(f"{name}: unsupported upload format.")
    if len(encoded) > 4 * ((MAX_UPLOAD_BYTES + 2) // 3):
        raise ValueError(f"{name}: file exceeds the 100 MB upload limit.")
    try:
        content = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise ValueError(f"{name}: upload data is invalid.") from exc
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(f"{name}: file exceeds the 100 MB upload limit.")
    if not content[:256].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"ISO-10303-21;"):
        raise ValueError(f"{name}: this is not an IFC STEP file.")
    safe_stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).stem)[:100] or "model"
    upload_dir = IFC_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    stored = upload_dir / f"{token}_{safe_stem}.ifc"
    temporary = upload_dir / f".{token}.part"
    try:
        with temporary.open("xb") as stream:
            stream.write(content)
        temporary.replace(stored)
    finally:
        temporary.unlink(missing_ok=True)
    return str(stored.relative_to(IFC_DIR))


def resolve_ifcs(names: list[str]) -> list[Path]:
    if not names:
        raise ValueError("Choose at least one IFC file.")
    paths = []
    for name in names:
        path = (IFC_DIR / name).resolve()
        if not _within(path, IFC_DIR) or not path.is_file() or path.suffix.lower() != ".ifc":
            raise ValueError(f"IFC file is unavailable: {name}")
        paths.append(path)
    return paths


def analysis_key(names: list[str], tolerance_m: float) -> tuple:
    paths = resolve_ifcs(names)
    cfg = TopologyConfig(tolerance_m=tolerance_m)
    return (tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in paths), cfg.tolerance_m)


@lru_cache(maxsize=2)
def analyse(key: tuple) -> dict:
    """Return original serialized models; do not interpret engineering values."""
    files, tolerance_m = key
    paths = [Path(row[0]) for row in files]
    if any(not _within(p, IFC_DIR) or not p.is_file() or (p.stat().st_mtime_ns, p.stat().st_size) != row[1:] for p, row in zip(paths, files)):
        raise ValueError("An input file changed. Select it and run analysis again.")
    ids = []
    for path in paths:
        base = uploaded_name(path) or path.stem
        name, n = base, 2
        while name in ids:
            name, n = f"{base}_{n}", n + 1
        ids.append(name)
    results = [extract_model(path, model_id) for path, model_id in zip(paths, ids)]
    topology = build_topology(results, TopologyConfig(tolerance_m=tolerance_m))
    return {
        "reports": [build_report(r).model_dump(mode="json") for r in results],
        "elements": {e.uid: e.model_dump(mode="json") for r in results for e in r.elements},
        "topology": to_dict(topology),
        "result": topology,
    }


def available_runs() -> list[str]:
    if not OUTPUT_DIR.is_dir():
        return []
    return sorted(str(p.parent.relative_to(OUTPUT_DIR)) for p in OUTPUT_DIR.rglob("final_design.json") if _within(p, OUTPUT_DIR))


def load_run(name: str) -> dict:
    directory = (OUTPUT_DIR / name).resolve()
    if not _within(directory, OUTPUT_DIR) or not (directory / "final_design.json").is_file():
        raise ValueError("Saved run is unavailable.")
    files = ("final_design", "metrics", "layout_validation", "unresolved_decisions", "assumptions_used", "bill_of_materials")
    out = {}
    for stem in files:
        path = directory / f"{stem}.json"
        out[stem] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    return out


def analyse_case(names: list[str], progress) -> dict:
    """Analyse focused third-floor MEP, including pipes, with source and derived data intact."""
    files, tolerance_m = analysis_key(names, 0.025)
    paths = [Path(row[0]) for row in files]
    from .entity_filter import is_uc1_entity

    started = perf_counter()
    analysis_entry = cache_path("analysis", files, tolerance_m=tolerance_m)
    snapshot = read_cache(analysis_entry)
    if (snapshot is not None and snapshot.get("schema") == 1 and
            all(isinstance(snapshot.get(key), expected) for key, expected in
                (("reports", list), ("elements", dict), ("topology", dict)))):
        progress("Completed UC1 analysis loaded from cache")
        return {
            "reports": snapshot["reports"], "elements": snapshot["elements"],
            "topology": snapshot["topology"], "extractions": None,
            "file_states": files,
            "cache_stats": {"analysis_hit": True, "extraction_hits": len(paths),
                            "extraction_total": len(paths), "topology_hit": True,
                            "floor_elements": snapshot.get("floor_elements"),
                            "influence_elements": len(snapshot["elements"]),
                            "seconds": round(perf_counter() - started, 1)},
        }
    results = []
    extraction_hits = 0
    for index, (path, state) in enumerate(zip(paths, files), 1):
        step = perf_counter()
        entry = cache_path("extraction", (state,), model_id=path.stem, tolerance_m=tolerance_m)
        cached = read_cache(entry)
        extraction = None
        if cached is not None:
            try:
                extraction = ExtractionResult.model_validate(cached)
            except ValueError:
                pass
        if extraction is None:
            progress(f"Extracting IFC {index}/{len(paths)}: {path.name} ({state[2] / 1_000_000:.1f} MB); tessellating selected geometry")

            def element_progress(done: int, total: int) -> None:
                if done == 1 or done % 250 == 0 or done == total:
                    progress(f"Reading IFC {index}/{len(paths)}: {done}/{total} selected MEP elements")

            extraction = extract_model(path, path.stem, element_filter=is_uc1_entity, progress=element_progress)
            try:
                write_cache(entry, extraction.model_dump(mode="json"))
            except OSError as exc:
                progress(f"Extraction cache write skipped for {path.name}: {exc}")
            source = "computed"
        else:
            extraction_hits += 1
            source = "cache hit"
        results.append(extraction)
        progress(f"IFC {index}/{len(paths)} {source}: {len(extraction.elements)} MEP elements in {perf_counter() - step:.1f} s")

    config = TopologyConfig(tolerance_m=tolerance_m)
    results, floor_element_count = scope_extractions(results, config.gap_search_radius_m)
    progress(f"UC1 influence range: {sum(len(r.elements) for r in results)}/{floor_element_count} measured floor elements")

    topology_entry = cache_path("topology", files, tolerance_m=tolerance_m)
    topology_data = read_cache(topology_entry)
    topology_hit = bool(topology_data is not None and
                        {"nodes", "edges", "diagnostics", "config"} <= topology_data.keys() and
                        len(topology_data["nodes"]) == sum(len(r.elements) for r in results))
    if topology_hit:
        progress("Topology loaded from cache")
    else:
        progress("Building topology for the extracted MEP elements")
        step = perf_counter()
        topology_data = to_dict(build_topology(results, config))
        try:
            write_cache(topology_entry, topology_data)
        except OSError as exc:
            progress(f"Topology cache write skipped: {exc}")
        progress(f"Topology built in {perf_counter() - step:.1f} s")

    progress("Serializing analysis results")
    step = perf_counter()
    reports = [build_report(r).model_dump(mode="json") for r in results]
    elements = {e.uid: e.model_dump(mode="json") for r in results for e in r.elements}
    progress(f"Analysis serialized in {perf_counter() - step:.1f} s; total {perf_counter() - started:.1f} s")
    try:
        write_cache(analysis_entry, {"schema": 1, "reports": reports, "elements": elements,
                                     "floor_elements": floor_element_count,
                                     "topology": topology_data})
    except OSError as exc:
        progress(f"Completed analysis cache write skipped: {exc}")
    return {
        "reports": reports,
        "elements": elements,
        "topology": topology_data,
        "extractions": results,
        "file_states": files,
        "cache_stats": {"analysis_hit": False, "extraction_hits": extraction_hits, "extraction_total": len(paths),
                        "floor_elements": floor_element_count, "influence_elements": sum(len(r.elements) for r in results),
                        "topology_hit": topology_hit, "seconds": round(perf_counter() - started, 1)},
    }


def element_for_study(analysis: dict, uid: str) -> tuple[MepElement, Path | None, str] | None:
    """Reconstruct only the chosen typed element when a support study starts."""
    for extraction in analysis.get("extractions") or []:
        for element in extraction.elements:
            if element.uid == uid:
                return element, Path(extraction.path) if hasattr(extraction, "path") else None, getattr(extraction, "model_id", element.model_id)
    saved = analysis.get("elements", {}).get(uid)
    if saved is None:
        return None
    model_id = saved["model_id"]
    for path, mtime_ns, size in analysis.get("file_states") or ():
        candidate = Path(path)
        if candidate.stem == model_id and candidate.is_file() and (candidate.stat().st_mtime_ns, candidate.stat().st_size) == (mtime_ns, size):
            return MepElement.model_validate(saved), candidate, model_id
    return None
