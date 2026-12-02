"""The fixed UC1 case uses one building alternative at a time."""

import io
import zipfile
from pathlib import Path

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
    name = bim4lca.ensure_structural_file(variant="Concrete", allow_download=True)
    assert (tmp_path / name).read_text() == "concrete"
    assert name == bim4lca.ensure_structural_file(variant="Concrete")
    assert len(downloads) == 1


def test_local_office_ifcs_work_without_archive_or_network(tmp_path, monkeypatch):
    monkeypatch.setattr(bim4lca, "IFC_DIR", tmp_path)
    monkeypatch.setattr(bim4lca, "CASE_DIR", tmp_path / "bim4lca_uc1")
    monkeypatch.setattr(bim4lca, "ARCHIVE", tmp_path / "bim4lca_uc1" / "HVAC.zip")
    bim4lca.CASE_DIR.mkdir()
    for discipline in ("HVAC", "ELE"):
        (bim4lca.CASE_DIR / f"HVAC_IFC_{discipline}_NordicLCA_Office_Concrete_BuildingPermit.ifc").write_bytes(
            b"ISO-10303-21;\nEND-ISO-10303-21;")
    monkeypatch.setattr(bim4lca.urllib.request, "urlopen", lambda *_args, **_kwargs: (
        pytest.fail("startup must not download an archive")))
    names = bim4lca.ensure_case_files(variant="Concrete")
    assert len(names) == 2
    assert all((tmp_path / name).is_file() for name in names)


def test_missing_local_office_ifcs_do_not_trigger_download(tmp_path, monkeypatch):
    monkeypatch.setattr(bim4lca, "IFC_DIR", tmp_path)
    monkeypatch.setattr(bim4lca, "CASE_DIR", tmp_path / "bim4lca_uc1")
    monkeypatch.setattr(bim4lca, "ARCHIVE", tmp_path / "bim4lca_uc1" / "HVAC.zip")
    monkeypatch.setattr(bim4lca.urllib.request, "urlopen", lambda *_args, **_kwargs: (
        pytest.fail("startup must not download an archive")))
    with pytest.raises(FileNotFoundError, match="place the files locally"):
        bim4lca.ensure_case_files(variant="Concrete")


def test_extracted_ifc_is_published_after_both_file_handles_close(tmp_path, monkeypatch):
    monkeypatch.setattr(bim4lca, "CASE_DIR", tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("structure.ifc", "synthetic IFC")
    destination = tmp_path / "structure.ifc"
    output_handles = []
    source_handles = []
    original_path_open = Path.open
    original_replace = bim4lca.os.replace

    def tracked_path_open(path, *args, **kwargs):
        stream = original_path_open(path, *args, **kwargs)
        if path.suffix == ".part":
            output_handles.append(stream)
        return stream

    def checked_replace(source, target):
        assert output_handles and all(stream.closed for stream in output_handles)
        assert source_handles and all(stream.closed for stream in source_handles)
        original_replace(source, target)

    monkeypatch.setattr(Path, "open", tracked_path_open)
    monkeypatch.setattr(bim4lca.os, "replace", checked_replace)
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        original_archive_open = archive.open

        def tracked_archive_open(*args, **kwargs):
            stream = original_archive_open(*args, **kwargs)
            source_handles.append(stream)
            return stream

        monkeypatch.setattr(archive, "open", tracked_archive_open)
        bim4lca._extract_member(archive, archive.infolist()[0], destination)
    assert destination.read_text() == "synthetic IFC"
