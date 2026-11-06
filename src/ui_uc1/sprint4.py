"""Read the saved Sprint 4 Medical Clinic demonstration without recomputing it."""

from __future__ import annotations

import json
from pathlib import Path


SPRINT4_DIR = Path(__file__).resolve().parents[2] / "outputs" / "design_sprint4"


def load_sprint4(directory: Path = SPRINT4_DIR) -> dict | None:
    """Return original artifacts, preserving their evidence tags and missing values."""
    paths = {name: directory / f"{name}.json" for name in ("design", "bill_of_materials", "assumptions_register")}
    if not all(path.is_file() for path in paths.values()):
        return None
    return {name: json.loads(path.read_text(encoding="utf-8")) for name, path in paths.items()}
