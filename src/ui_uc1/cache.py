"""Versioned, local JSON cache for the fixed BIM4LCA UI case.

Only deterministic results are stored. A changed IFC or relevant source file gets
a new key; malformed cache entries are ignored and rebuilt.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
from pathlib import Path

import ifcopenshell


ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "outputs" / ".cache" / "ui_uc1"
_CODE_ROOT = ROOT / "src"
_BASE_CODE_FILES = (
    list((_CODE_ROOT / "mep_support" / "ifc").glob("*.py"))
    + list((_CODE_ROOT / "mep_support" / "geometry").glob("*.py"))
    + [_CODE_ROOT / "mep_support" / "domain.py", _CODE_ROOT / "mep_support" / "provenance.py"]
    + [Path(__file__).with_name(name) for name in ("cache.py", "data.py", "entity_filter.py")]
)
_TOPOLOGY_CODE_FILES = list((_CODE_ROOT / "mep_support" / "topology").glob("*.py")) + [Path(__file__).with_name("influence.py")]
_MESH_CODE_FILES = [
    Path(__file__), _CODE_ROOT / "mep_support" / "geometry" / "shapes.py",
    Path(__file__).with_name("visual_mesh.py"),
]
_CODE_FILES_BY_KIND = {
    "extraction": tuple(sorted(_BASE_CODE_FILES)),
    "topology": tuple(sorted(_BASE_CODE_FILES + _TOPOLOGY_CODE_FILES)),
    "analysis": tuple(sorted(_BASE_CODE_FILES + _TOPOLOGY_CODE_FILES)),
    "mesh": tuple(sorted(_MESH_CODE_FILES)),
    "scene": tuple(sorted(_BASE_CODE_FILES + _TOPOLOGY_CODE_FILES +
                          [Path(__file__).with_name(name) for name in ("focus.py", "figures.py", "scene_mesh.py", "visual_mesh.py")])),
    "study_probe": (Path(__file__), Path(__file__).with_name("ifc_probe.py")),
}


def code_digest(kind: str) -> str:
    """Hash the code used by one cache stage once per batch of elements."""
    if kind not in _CODE_FILES_BY_KIND:
        raise ValueError("Unknown UC1 cache kind")
    source = hashlib.sha256()
    for path in _CODE_FILES_BY_KIND[kind]:
        source.update(str(path.relative_to(ROOT)).encode())
        source.update(path.read_bytes())
    return source.hexdigest()


def cache_path(kind: str, files: tuple, *, case: str = "", model_id: str = "", tolerance_m: float = 0.025,
               stage_code_digest: str | None = None) -> Path:
    """Key cache entries to exact input file states and implementation code."""
    if kind not in _CODE_FILES_BY_KIND:
        raise ValueError("Unknown UC1 cache kind")
    key = {
        "version": 2,
        "kind": kind,
        "files": files,
        "case": case,
        "model_id": model_id,
        "tolerance_m": tolerance_m,
        "code": stage_code_digest if stage_code_digest is not None else code_digest(kind),
        "ifcopenshell": ifcopenshell.version if kind != "study_probe" else None,
    }
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]
    return CACHE_DIR / f"{kind}-{digest}.json.gz"


def read_cache(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else None
    except (OSError, EOFError, UnicodeError, ValueError):
        return None


def write_cache(path: Path, value: dict) -> None:
    """Replace atomically so an interrupted write cannot create a valid hit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
        with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=1) as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
