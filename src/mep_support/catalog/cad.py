"""Manufacturer CAD/BIM provenance records and the CAD-vs-datasheet dimension check (Sprint 3.6).

No manufacturer CAD file for the Fischer FUS channel could be obtained in Sprint 3.6, and no importer exists (importers are only built
for formats with real files). This module therefore holds the *record format* and the comparison logic, tested on synthetic data, so that
a real file can be registered later without inventing anything.
"""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from .models import GeometrySource, GeometrySourceType


class CadRecord(BaseModel):
    manufacturer_id: str
    manufacturer_article: str
    source_url: str
    retrieval_date: date
    file_format: str  # STEP | IFC | DWG | RFA ...
    local_file: str
    sha256: str
    units: str  # as stated by the file or the portal; "UNKNOWN" if neither says
    coordinate_system: str = "UNKNOWN"
    bounding_dimensions_mm: dict[str, float]  # measured from the file by the importer (supplied by the caller; no importer exists yet)
    transformation_applied: str = ""  # e.g. "scaled x0.001 to mm" - empty means none
    product_identifier_in_file: str | None = None


def register_cad_file(path: Path, *, manufacturer_id: str, article: str, url: str, file_format: str, units: str, bounding_dimensions_mm: dict[str, float],
                      coordinate_system: str = "UNKNOWN", transformation: str = "", retrieved: date | None = None, product_id_in_file: str | None = None) -> CadRecord:
    return CadRecord(manufacturer_id=manufacturer_id, manufacturer_article=article, source_url=url, retrieval_date=retrieved or date.today(), file_format=file_format,
                     local_file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), units=units, coordinate_system=coordinate_system,
                     bounding_dimensions_mm=bounding_dimensions_mm, transformation_applied=transformation, product_identifier_in_file=product_id_in_file)


def geometry_source_from_cad(rec: CadRecord) -> GeometrySource:
    """MANUFACTURER_CAD geometry (geometry axis only; engineering provenance stays separate)."""
    ifc = rec.file_format.upper() == "IFC"
    return GeometrySource(type=GeometrySourceType.MANUFACTURER_IFC if ifc else GeometrySourceType.MANUFACTURER_BIM_CAD, source_file=rec.local_file, file_format=rec.file_format,
                          source_units=rec.units, transformation=rec.transformation_applied or None, product_id=rec.product_identifier_in_file or rec.manufacturer_article,
                          non_manufacturing=False, notes=f"sha256 {rec.sha256[:16]}; coordinate system {rec.coordinate_system}")


class DimensionComparison(BaseModel):
    dimension: str
    cad_mm: float
    datasheet_mm: float
    difference_mm: float
    within_tolerance: bool


class CadDatasheetComparison(BaseModel):
    article: str
    tolerance_mm: float
    comparisons: list[DimensionComparison] = Field(default_factory=list)
    missing_in_cad: list[str] = Field(default_factory=list)
    agrees: bool


def compare_cad_to_datasheet(rec: CadRecord, datasheet_mm: dict[str, float], tolerance_mm: float = 0.5) -> CadDatasheetComparison:
    comps, missing = [], []
    for k, v in datasheet_mm.items():
        if k not in rec.bounding_dimensions_mm:
            missing.append(k)
            continue
        c = rec.bounding_dimensions_mm[k]
        comps.append(DimensionComparison(dimension=k, cad_mm=c, datasheet_mm=v, difference_mm=round(c - v, 4), within_tolerance=abs(c - v) <= tolerance_mm))
    return CadDatasheetComparison(article=rec.manufacturer_article, tolerance_mm=tolerance_mm, comparisons=comps, missing_in_cad=missing,
                                  agrees=bool(comps) and not missing and all(c.within_tolerance for c in comps))
