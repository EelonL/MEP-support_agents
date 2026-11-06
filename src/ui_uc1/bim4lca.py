"""Fetch and cache the public BIM4LCA office IFC exports for this fixed case."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from collections.abc import Callable

from .data import IFC_DIR

HVAC_URL = "https://www.nordicsustainableconstruction.com/Media/638596535832776143/HVAC.zip"
CASE_DIR = IFC_DIR / "bim4lca_uc1"
ARCHIVE = CASE_DIR / "HVAC.zip"


def _office_ifcs(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    candidates = [i for i in archive.infolist() if i.filename.lower().endswith(".ifc") and not i.is_dir()]
    office = [i for i in candidates if re.search(r"office|toimisto|\b(nbu|tbu)\b", i.filename, re.I)]
    if not office:
        raise ValueError("No office IFCs identified in BIM4LCA HVAC.zip; inspect the archive before selecting models.")
    return office


def ensure_case_files(progress: Callable[[str], None] | None = None) -> list[str]:
    """Download once, reuse the local archive and extracted IFCs on later starts."""
    report = progress or (lambda _message: None)
    CASE_DIR.mkdir(parents=True, exist_ok=True)
    if not ARCHIVE.is_file():
        report("Downloading BIM4LCA HVAC.zip from the source site")
        with tempfile.NamedTemporaryFile(dir=CASE_DIR, suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with urllib.request.urlopen(HVAC_URL, timeout=60) as response, temporary.open("wb") as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    total += len(chunk)
                    report(f"Downloading HVAC.zip: {total / 1_000_000:.1f} MB received")
            with zipfile.ZipFile(temporary) as archive:
                _office_ifcs(archive)
            os.replace(temporary, ARCHIVE)
        finally:
            temporary.unlink(missing_ok=True)
    report(f"Inspecting cached HVAC.zip ({ARCHIVE.stat().st_size / 1_000_000:.1f} MB)")
    with zipfile.ZipFile(ARCHIVE) as archive:
        selected = _office_ifcs(archive)
        report(f"Found {len(selected)} office IFCs ({sum(i.file_size for i in selected) / 1_000_000:.1f} MB unpacked)")
        names = []
        for item in selected:
            report(f"Preparing {Path(item.filename).name} ({item.file_size / 1_000_000:.1f} MB)")
            # Names encode the archive path and avoid collisions without trusting ZIP paths.
            safe = re.sub(r"[^A-Za-z0-9._-]", "_", item.filename)[:180]
            destination = CASE_DIR / safe
            if not destination.is_file() or destination.stat().st_size != item.file_size:
                with archive.open(item) as source, tempfile.NamedTemporaryFile(dir=CASE_DIR, suffix=".part", delete=False) as output:
                    temporary = Path(output.name)
                    shutil.copyfileobj(source, output)
                os.replace(temporary, destination)
            names.append(str(destination.relative_to(IFC_DIR)))
    return names
