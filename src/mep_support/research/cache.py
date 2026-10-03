"""Extraction cache so repeated analyses of a large IFC do not re-tessellate every element.

The cache file name embeds a hash of the extraction source code and the IFC file's size and
mtime, so editing the extractor or the model automatically invalidates it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..domain import ExtractionResult
from ..ifc.extract import extract_model

_CODE_DIRS = ("ifc", "geometry")


def _code_hash() -> str:
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha1()
    for d in _CODE_DIRS:
        for f in sorted((root / d).glob("*.py")):
            h.update(f.read_bytes())
    h.update((root / "domain.py").read_bytes())
    return h.hexdigest()[:10]


def cached_extraction(ifc_path: str | Path, cache_dir: str | Path | None, model_id: str | None = None) -> ExtractionResult:
    ifc_path = Path(ifc_path)
    if cache_dir is None:
        return extract_model(ifc_path, model_id)
    st = ifc_path.stat()
    key = hashlib.sha1(f"{_code_hash()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:10]
    cache = Path(cache_dir) / f"{ifc_path.stem}.{key}.extraction.json"
    if cache.exists():
        return ExtractionResult.model_validate_json(cache.read_text(encoding="utf-8"))
    result = extract_model(ifc_path, model_id)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(result.model_dump_json(), encoding="utf-8")
    return result
