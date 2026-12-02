"""Local, session-scoped storage for completed UC1 ZIP exports."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from uuid import UUID


_NAMES = ("uc1_area_support_study.zip", "uc1_area_collision_review.zip")
_DIRECTORY = Path(tempfile.gettempdir()) / "mep-support-uc1-exports"


def _session_key(session: str) -> str:
    # Browser session IDs are UUIDs; rejecting other strings also prevents paths
    # supplied in a URL from escaping the local export directory.
    return str(UUID(session))


def save_export(session: str, content: bytes, filename: str) -> Path:
    if filename not in _NAMES:
        raise ValueError("Unknown UC1 export filename")
    key = _session_key(session)
    _DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = _DIRECTORY / f"{key}-{filename}"
    with tempfile.NamedTemporaryFile(dir=_DIRECTORY, prefix=f".{key}-", delete=False) as temporary:
        temporary.write(content)
        temporary_path = Path(temporary.name)
    try:
        os.replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)
    return destination


def latest_export(session: str) -> Path | None:
    key = _session_key(session)
    available = [path for name in _NAMES if (path := _DIRECTORY / f"{key}-{name}").is_file()]
    return max(available, key=lambda path: path.stat().st_mtime_ns) if available else None


def clear_exports(session: str) -> None:
    """Remove a session's previous completed ZIP before starting a new run."""
    key = _session_key(session)
    for name in _NAMES:
        (_DIRECTORY / f"{key}-{name}").unlink(missing_ok=True)
