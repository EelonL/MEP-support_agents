"""Explicit downloader for the buildingSMART / NIST Medical Clinic IFC dataset.

This is NOT a packaging setup.py. Nothing runs on ``pip install`` and nothing is
ever downloaded implicitly. The download only happens when you run this file
yourself:

    python setup.py fetch

It fetches the TIB / DURAARK archive of the NBIMS-US "Medical Clinic" example
files (see data/ifc/medical_clinic/SOURCES.md for provenance and licence notes)
and extracts the IFC files into data/ifc/medical_clinic/ (git-ignored).
Do not commit the extracted files.
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent

ARCHIVE_URL = "https://tib.eu/data/duraark/BuildingData/01_IFC/NBU_MedicalClinic_ifc.zip"
ARCHIVE_BYTES = 82_736_494  # per HTTP Last-Modified header / BIMData listing, see SOURCES.md
ARCHIVE_NAME = "NBU_MedicalClinic_ifc.zip"

TARGET_DIR = REPO_ROOT / "data" / "ifc" / "medical_clinic"
INTERESTING = [
    "NBU_MedicalClinic_Eng-MEP.ifc",
    "NBU_MedicalClinic_Eng-HVAC.ifc",
    "NBU_MedicalClinic_Arch.ifc",
    "NBU_MedicalClinic_Eng-CON.ifc",
]
CHUNK = 64 * 1024


def _progress(done: int, total: int) -> None:
    pct = 100.0 * done / total if total else 0.0
    sys.stdout.write(f"\r{done / 1_000_000:7.1f} / {total / 1_000_000:.1f} MB ({pct:5.1f}%)")
    sys.stdout.flush()


def download(url: str, dest: Path, expected_bytes: int) -> Path:
    if dest.exists() and dest.stat().st_size == expected_bytes:
        print(f"Archive already present: {dest}")
        return dest

    print(f"Downloading {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    done = 0
    try:
        with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length", expected_bytes))
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                _progress(done, total)
        print()
    except Exception as exc:  # noqa: BLE001 - report any network/IO failure plainly
        tmp.unlink(missing_ok=True)
        sys.exit(f"Download failed: {exc}")

    if done != expected_bytes:
        print(
            f"Warning: expected {expected_bytes} bytes, got {done}. "
            "The archive may have changed; verify against SOURCES.md before use."
        )
    tmp.replace(dest)
    return dest


def extract(archive: Path, target_dir: Path) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = Path(info.filename).name
            if not name.lower().endswith(".ifc"):
                continue
            dest = target_dir / name
            if dest.exists() and dest.stat().st_size == info.file_size:
                print(f"Already extracted: {dest}")
            else:
                with zf.open(info) as src, dest.open("wb") as out:
                    while True:
                        chunk = src.read(CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
                print(f"Extracted: {dest}")
            written.append(dest)
    return written


def fetch(url: str, skip_download: bool) -> None:
    archive = TARGET_DIR / ARCHIVE_NAME
    if skip_download:
        if not archive.exists():
            sys.exit(f"--no-download given but {archive} does not exist.")
    else:
        download(url, archive, ARCHIVE_BYTES)
    written = extract(archive, TARGET_DIR)

    print()
    print("Files in data/ifc/medical_clinic/:")
    for name in INTERESTING:
        mark = "ok" if (TARGET_DIR / name).exists() else "missing"
        print(f"  [{mark}] {name}")
    if not any((TARGET_DIR / n).exists() for n in INTERESTING):
        print(f"Warning: no expected IFC file extracted; archive contained {len(written)} IFC file(s).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser("fetch", help="download and extract the Medical Clinic IFC files")
    p_fetch.add_argument("--url", default=ARCHIVE_URL, help="archive URL (default: TIB / DURAARK)")
    p_fetch.add_argument(
        "--no-download",
        action="store_true",
        help=f"use the already-downloaded archive at {TARGET_DIR / ARCHIVE_NAME}",
    )
    args = parser.parse_args(argv)
    if args.command == "fetch":
        fetch(args.url, args.no_download)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
