"""Completed UC1 exports remain available through their browser session URL."""

from uuid import uuid4

import pytest

from ui_uc1 import export_download


def test_completed_zip_is_retrievable_after_another_export(tmp_path, monkeypatch):
    monkeypatch.setattr(export_download, "_DIRECTORY", tmp_path)
    session = str(uuid4())
    other_session = str(uuid4())
    assert export_download.latest_export(session) is None
    support = export_download.save_export(session, b"support zip", "uc1_area_support_study.zip")
    assert export_download.latest_export(session) == support
    assert support.read_bytes() == b"support zip"
    assert export_download.latest_export(other_session) is None
    collision = export_download.save_export(session, b"collision zip", "uc1_area_collision_review.zip")
    assert collision.read_bytes() == b"collision zip"
    assert {support.name, collision.name} == {path.name for path in tmp_path.iterdir()}


def test_export_link_rejects_invalid_session_and_filename(tmp_path, monkeypatch):
    monkeypatch.setattr(export_download, "_DIRECTORY", tmp_path)
    with pytest.raises(ValueError):
        export_download.latest_export("../another-session")
    with pytest.raises(ValueError):
        export_download.save_export(str(uuid4()), b"data", "other.zip")


def test_new_export_clears_previous_session_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(export_download, "_DIRECTORY", tmp_path)
    session = str(uuid4())
    other_session = str(uuid4())
    export_download.save_export(session, b"old support", "uc1_area_support_study.zip")
    export_download.save_export(session, b"old collision", "uc1_area_collision_review.zip")
    other = export_download.save_export(other_session, b"other", "uc1_area_support_study.zip")
    export_download.clear_exports(session)
    assert export_download.latest_export(session) is None
    assert export_download.latest_export(other_session) == other
