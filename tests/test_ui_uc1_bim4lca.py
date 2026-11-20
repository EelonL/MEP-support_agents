"""The fixed UC1 case uses one building alternative at a time."""

import io
import zipfile

import pytest

from ui_uc1 import bim4lca
from ui_uc1.bim4lca import _office_ifcs, _office_structural_ifc


def test_office_ifcs_choose_one_building_alternative():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in ("HVAC_IFC_HVAC_NordicLCA_Office_Concrete_BuildingPermit.ifc",
                     "HVAC_IFC_ELE_NordicLCA_Office_Concrete_BuildingPermit.ifc",
                     "HVAC_IFC_HVAC_NordicLCA_Office_Timber_BuildingPermit.ifc",
                     "HVAC_IFC_ELE_NordicLCA_Office_Timber_BuildingPermit.ifc"):
            archive.writestr(name, "synthetic")
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        concrete = _office_ifcs(archive)
        timber = _office_ifcs(archive, "Timber")
        assert len(concrete) == len(timber) == 2
        assert all("Concrete" in item.filename for item in concrete)
        assert all("Timber" in item.filename for item in timber)
        with pytest.raises(ValueError, match="Concrete or Timber"):
            _office_ifcs(archive, "Both")


def test_matching_structural_ifc_is_downloaded_once_and_kept_separate(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("STRUCTURAL/IFC/STRUC_NordicLCA_Office_Concrete_BuildingPermit.ifc", "concrete")
        archive.writestr("STRUCTURAL/IFC/STRUC_NordicLCA_Office_Timber_BuildingPermit.ifc", "timber")
        archive.writestr("STRUCTURAL/IFC/STRUC_NordicLCA_Housing_Concrete_BuildingPermit.ifc", "housing")
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        assert "Concrete" in _office_structural_ifc(archive, "Concrete").filename
        assert "Timber" in _office_structural_ifc(archive, "Timber").filename
    monkeypatch.setattr(bim4lca, "IFC_DIR", tmp_path)
    monkeypatch.setattr(bim4lca, "CASE_DIR", tmp_path / "bim4lca_uc1")
    monkeypatch.setattr(bim4lca, "STRUCTURAL_ARCHIVE", tmp_path / "bim4lca_uc1" / "STRUCTURAL.zip")
    downloads = []

    def fetch(url, timeout):
        downloads.append((url, timeout))
        return io.BytesIO(buffer.getvalue())

    monkeypatch.setattr(bim4lca.urllib.request, "urlopen", fetch)
    name = bim4lca.ensure_structural_file(variant="Concrete")
    assert (tmp_path / name).read_text() == "concrete"
    assert name == bim4lca.ensure_structural_file(variant="Concrete")
    assert len(downloads) == 1
