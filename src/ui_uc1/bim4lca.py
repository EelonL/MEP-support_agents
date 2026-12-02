"""Fetch and cache the public BIM4LCA office IFC exports for this fixed case."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
import zlib
from pathlib import Path
from collections.abc import Callable
from xml.etree import ElementTree as ET

from .data import IFC_DIR

HVAC_URL = "https://www.nordicsustainableconstruction.com/Media/638596535832776143/HVAC.zip"
STRUCTURAL_URL = "https://www.nordicsustainableconstruction.com/Media/638615141390369983/STRUCTURAL.zip"
CASE_DIR = IFC_DIR / "bim4lca_uc1"
ARCHIVE = CASE_DIR / "HVAC.zip"
STRUCTURAL_ARCHIVE = CASE_DIR / "STRUCTURAL.zip"


def _local_ifc(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as stream:
        return stream.read(256).lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"ISO-10303-21;")


def _local_office_ifcs(variant: str) -> list[Path]:
    if variant not in ("Concrete", "Timber"):
        raise ValueError("BIM4LCA office variant must be Concrete or Timber")
    paths = [CASE_DIR / f"HVAC_IFC_{discipline}_NordicLCA_Office_{variant}_BuildingPermit.ifc"
             for discipline in ("HVAC", "ELE")]
    return paths if all(_local_ifc(path) for path in paths) else []


def _office_ifcs(archive: zipfile.ZipFile, variant: str = "Concrete") -> list[zipfile.ZipInfo]:
    if variant not in ("Concrete", "Timber"):
        raise ValueError("BIM4LCA office variant must be Concrete or Timber")
    candidates = [i for i in archive.infolist() if i.filename.lower().endswith(".ifc") and not i.is_dir()]
    office = [i for i in candidates if re.search(r"office|toimisto|\b(nbu|tbu)\b", i.filename, re.I)]
    if not office:
        raise ValueError("No office IFCs identified in BIM4LCA HVAC.zip; inspect the archive before selecting models.")
    selected = [item for item in office if variant.casefold() in item.filename.casefold()]
    if not selected:
        raise ValueError(f"No {variant} office IFCs identified in BIM4LCA HVAC.zip")
    return selected


def _office_structural_ifc(archive: zipfile.ZipFile, variant: str) -> zipfile.ZipInfo:
    if variant not in ("Concrete", "Timber"):
        raise ValueError("BIM4LCA office variant must be Concrete or Timber")
    matches = [item for item in archive.infolist()
               if not item.is_dir() and item.filename.lower().endswith(".ifc") and
               (name := Path(item.filename).name.casefold()).startswith("struc") and
               "office" in name and variant.casefold() in name and "buildingpermit" in name]
    if len(matches) != 1:
        raise ValueError(f"Expected one {variant} office building-permit structural IFC; found {len(matches)}")
    return matches[0]


def _extract_member(archive: zipfile.ZipFile, item: zipfile.ZipInfo, destination: Path) -> None:
    """Publish an extracted IFC only after the ZIP and temporary file handles close."""
    with tempfile.NamedTemporaryFile(dir=CASE_DIR, suffix=".part", delete=False) as output:
        temporary = Path(output.name)
    try:
        with archive.open(item) as source, temporary.open("wb") as output:
            shutil.copyfileobj(source, output)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_structural_file(progress: Callable[[str], None] | None = None,
                           *, variant: str = "Concrete", allow_download: bool = False) -> str:
    """Cache the matching office structural IFC separately from the HVAC analysis inputs."""
    report = progress or (lambda _message: None)
    CASE_DIR.mkdir(parents=True, exist_ok=True)
    if variant not in ("Concrete", "Timber"):
        raise ValueError("BIM4LCA office variant must be Concrete or Timber")
    local = CASE_DIR / f"STRUCTURAL_STRUC_NordicLCA_Office_{variant}_BuildingPermit.ifc"
    if _local_ifc(local):
        report(f"Using local structural IFC: {local.name}")
        return str(local.relative_to(IFC_DIR))
    if not STRUCTURAL_ARCHIVE.is_file():
        if not allow_download:
            raise FileNotFoundError(f"Matching local structural IFC and {STRUCTURAL_ARCHIVE.name} are unavailable; "
                                    "place the files locally to use this case")
        report("Downloading BIM4LCA STRUCTURAL.zip from the source site")
        with tempfile.NamedTemporaryFile(dir=CASE_DIR, suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with urllib.request.urlopen(STRUCTURAL_URL, timeout=60) as response, temporary.open("wb") as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    total += len(chunk)
                    report(f"Downloading STRUCTURAL.zip: {total / 1_000_000:.1f} MB received")
            with zipfile.ZipFile(temporary) as archive:
                _office_structural_ifc(archive, variant)
            os.replace(temporary, STRUCTURAL_ARCHIVE)
        finally:
            temporary.unlink(missing_ok=True)
    with zipfile.ZipFile(STRUCTURAL_ARCHIVE) as archive:
        item = _office_structural_ifc(archive, variant)
        name = f"STRUCTURAL_{Path(item.filename).name}"
        destination = CASE_DIR / name
        report(f"Preparing {Path(item.filename).name} ({item.file_size / 1_000_000:.1f} MB)")
        if not destination.is_file() or destination.stat().st_size != item.file_size:
            _extract_member(archive, item, destination)
    return str(destination.relative_to(IFC_DIR))


def documented_structural_alignment(hvac, structural, structural_path: Path) -> dict | None:
    """Use the published UC1 office specification when Tekla's IFC placement metadata is sparse."""
    import ifcopenshell.util.unit

    variant = next((name for name in ("Concrete", "Timber") if
                    hvac.header.file_name.name == f"HVAC_NordicLCA_Office_{name}_BuildingPermit.ifc" and
                    structural.header.file_name.name == f"STRUC_NordicLCA_Office_{name}_BuildingPermit.ifc"), None)
    if variant is None or structural_path.resolve().parent != CASE_DIR.resolve():
        return None
    if not STRUCTURAL_ARCHIVE.is_file():
        return None
    try:
        with zipfile.ZipFile(STRUCTURAL_ARCHIVE) as archive:
            item = _office_structural_ifc(archive, variant)
            if structural_path.name != f"STRUCTURAL_{Path(item.filename).name}":
                return None
            with structural_path.open("rb") as stream:
                checksum = 0
                while chunk := stream.read(1024 * 1024):
                    checksum = zlib.crc32(chunk, checksum)
            if checksum != item.CRC or structural_path.stat().st_size != item.file_size:
                return None
            spec_name = (f"STRUCTURAL/SPECIFICATIONS/WORD/BIM_Specification_STRUC_NordicLCA_Office_"
                         f"{variant}_BuildingPermit.docx")
            with zipfile.ZipFile(archive.open(spec_name)) as document:
                root = ET.fromstring(document.read("word/document.xml"))
            namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            text = " ".join("".join(node.text or "" for node in paragraph.iter(namespace + "t"))
                            for paragraph in root.iter(namespace + "p"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError):
        return None
    if not all(value in text for value in ("25505183.456", "6706938.966", "N2000")):
        return None
    expected = ({"01_Kerros": 55.5, "02_Kerros": 59.7, "03_Kerros": 63.65,
                 "04_Kerros": 67.6, "05_Kerros": 71.92} if variant == "Concrete" else
                {"01_Kerros": 55.5, "02_Kerros": 59.7, "03_Kerros": 63.72,
                 "04_Kerros": 67.74, "05_Kerros": 72.31})
    scale = ifcopenshell.util.unit.calculate_unit_scale(hvac)
    storeys = {item.Name: float(item.Elevation) * scale for item in hvac.by_type("IfcBuildingStorey")
               if item.Name and item.Elevation is not None}
    if any(abs(storeys.get(name, float("inf")) - elevation) > 0.002 or
           f"{elevation:.3f}".replace(".", ",") not in text
           for name, elevation in expected.items()):
        return None
    if not structural.by_type("IfcSlab") and not structural.by_type("IfcBeam"):
        return None
    return {"status": "LIKELY_ALIGNED", "provenance": "DERIVED",
            "reason": "Matching official BIM4LCA office variant, archive IFC checksum, and documented "
                      "project origin and floor elevations; IFC site placements differ, so alignment remains inferred",
            "source_spec": spec_name}


def ensure_case_files(progress: Callable[[str], None] | None = None, *, variant: str = "Concrete",
                      allow_download: bool = False) -> list[str]:
    """Use one office alternative; their shared GUIDs have different placements."""
    report = progress or (lambda _message: None)
    CASE_DIR.mkdir(parents=True, exist_ok=True)
    local = _local_office_ifcs(variant)
    if local:
        report(f"Using {variant} office alternative from {len(local)} local extracted IFCs")
        return [str(path.relative_to(IFC_DIR)) for path in local]
    if not ARCHIVE.is_file():
        if not allow_download:
            raise FileNotFoundError(f"Local {variant} office IFCs and {ARCHIVE.name} are unavailable; "
                                    "place the files locally to use this case")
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
                _office_ifcs(archive, variant)
            os.replace(temporary, ARCHIVE)
        finally:
            temporary.unlink(missing_ok=True)
    report(f"Inspecting cached HVAC.zip ({ARCHIVE.stat().st_size / 1_000_000:.1f} MB)")
    with zipfile.ZipFile(ARCHIVE) as archive:
        selected = _office_ifcs(archive, variant)
        report(f"Using {variant} office alternative: {len(selected)} IFCs "
               f"({sum(i.file_size for i in selected) / 1_000_000:.1f} MB unpacked)")
        names = []
        for item in selected:
            report(f"Preparing {Path(item.filename).name} ({item.file_size / 1_000_000:.1f} MB)")
            # Names encode the archive path and avoid collisions without trusting ZIP paths.
            safe = re.sub(r"[^A-Za-z0-9._-]", "_", item.filename)[:180]
            destination = CASE_DIR / safe
            if not destination.is_file() or destination.stat().st_size != item.file_size:
                _extract_member(archive, item, destination)
            names.append(str(destination.relative_to(IFC_DIR)))
    return names
