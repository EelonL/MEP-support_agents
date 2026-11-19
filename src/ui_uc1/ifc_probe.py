"""Cheap, conservative IFC STEP entity checks before full model parsing."""

from __future__ import annotations

import re
from pathlib import Path


_OVERHEAD_HOST = re.compile(rb"IFC(?:SLAB|BEAM)", re.I)
_PROPERTY_NAME = re.compile(rb"IFCPROPERTY[A-Z0-9_]*\s*\(\s*'((?:''|[^'])*)'", re.I)
_X2 = re.compile(r"\\X2\\([0-9A-Fa-f]+)\\X0\\", re.I)
_X4 = re.compile(r"\\X4\\([0-9A-Fa-f]+)\\X0\\", re.I)
_X = re.compile(r"\\X\\([0-9A-Fa-f]{2})", re.I)
_CHUNK_BYTES = 4 * 1024 * 1024
_OVERLAP_BYTES = 16


def has_overhead_host_entities(path: Path) -> bool:
    """Return false only when no slab/beam class name occurs in the STEP file."""
    previous = b""
    with Path(path).open("rb") as stream:
        while chunk := stream.read(_CHUNK_BYTES):
            data = previous + chunk
            if _OVERHEAD_HOST.search(data):
                return True
            previous = data[-_OVERLAP_BYTES:]
    return False


def _decode_property_name(raw: bytes) -> str | None:
    """Decode the IFC escapes that may spell an ASCII system property name."""
    try:
        value = raw.decode("latin1").replace("''", "'")
        value = _X4.sub(lambda match: bytes.fromhex(match[1]).decode("utf-32-be"), value)
        value = _X2.sub(lambda match: bytes.fromhex(match[1]).decode("utf-16-be"), value)
        value = _X.sub(lambda match: chr(int(match[1], 16)), value)
    except (ValueError, UnicodeError):
        return None
    return None if "\\" in value else value


def has_study_system_properties(path: Path) -> bool:
    """Conservatively detect names used by the rectangular duct classifier."""
    with Path(path).open("rb") as stream:
        for line in stream:
            if b"IFCPROPERTY" not in line.upper():
                continue
            match = _PROPERTY_NAME.search(line)
            if match is None:
                return True  # unusual multiline or unsupported STEP formatting
            name = _decode_property_name(match[1])
            if name is None:
                return True  # unsupported escape: let IfcOpenShell decide
            if name.endswith(("System Name", "System Type")):
                return True
    return False
