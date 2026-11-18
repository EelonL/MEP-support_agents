"""The BIM4LCA cache reuses deterministic results and invalidates changed inputs."""

import gzip
import json

from ui_uc1 import cache, data


def test_cache_keys_change_with_ifc_state_and_case(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    state = (("/example/office.ifc", 100, 500),)
    first = cache.cache_path("scene", state, case="duct")
    assert first == cache.cache_path("scene", state, case="duct")
    assert first != cache.cache_path("scene", state, case="pipe")
    assert first != cache.cache_path("scene", (("/example/office.ifc", 101, 500),), case="duct")
    assert first != cache.cache_path("topology", state)
    assert first != cache.cache_path("analysis", state)
    mesh = cache.cache_path("mesh", state, model_id="office:duct-a")
    assert mesh != cache.cache_path("mesh", state, model_id="office:duct-b")
    assert mesh != cache.cache_path("mesh", (("/example/office.ifc", 101, 500),), model_id="office:duct-a")


def test_visualization_changes_do_not_invalidate_extraction_or_topology(tmp_path, monkeypatch):
    base = tmp_path / "extract.py"
    scene = tmp_path / "scene.py"
    base.write_text("extract version 1")
    scene.write_text("scene version 1")
    monkeypatch.setattr(cache, "ROOT", tmp_path)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(cache, "_CODE_FILES_BY_KIND", {
        "extraction": (base,), "topology": (base,), "scene": (base, scene),
    })
    files = (("/example/office.ifc", 100, 500),)
    extraction = cache.cache_path("extraction", files)
    topology = cache.cache_path("topology", files)
    first_scene = cache.cache_path("scene", files, case="duct")

    scene.write_text("scene version 2")
    assert cache.cache_path("extraction", files) == extraction
    assert cache.cache_path("topology", files) == topology
    assert cache.cache_path("scene", files, case="duct") != first_scene

    base.write_text("extract version 2")
    assert cache.cache_path("extraction", files) != extraction
    assert cache.cache_path("topology", files) != topology


def test_stage_code_dependencies_keep_view_selection_out_of_extraction():
    extraction = {path.name for path in cache._CODE_FILES_BY_KIND["extraction"]}
    topology = {path.name for path in cache._CODE_FILES_BY_KIND["topology"]}
    analysis = {path.name for path in cache._CODE_FILES_BY_KIND["analysis"]}
    mesh = {path.name for path in cache._CODE_FILES_BY_KIND["mesh"]}
    scene = {path.name for path in cache._CODE_FILES_BY_KIND["scene"]}

    assert "entity_filter.py" in extraction
    assert "focus.py" not in extraction | topology
    assert "focus.py" not in analysis
    assert "report.py" in analysis
    assert {"shapes.py", "visual_mesh.py"} <= mesh
    assert {"focus.py", "figures.py", "scene_mesh.py"}.isdisjoint(mesh)
    assert {"focus.py", "figures.py", "scene_mesh.py"} <= scene


def test_cache_round_trip_and_corrupt_entry(tmp_path):
    path = tmp_path / "test.json.gz"
    value = {"provenance": "GEOMETRIC_INFERENCE", "missing": None, "xyz": [1.0, 2.0, 3.0]}
    cache.write_cache(path, value)
    assert cache.read_cache(path) == value
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(["invalid top-level value"], stream)
    assert cache.read_cache(path) is None
    path.write_bytes(b"truncated gzip")
    assert cache.read_cache(path) is None


def test_analyse_case_reuses_filtered_extraction_and_topology(make_model, tmp_path, monkeypatch):
    model = make_model()
    model.storey.Name = "Level 03"
    model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

    first = data.analyse_case([path.name], lambda _message: None)
    assert not first["cache_stats"]["analysis_hit"]
    assert first["cache_stats"]["extraction_hits"] == 0
    assert not first["cache_stats"]["topology_hit"]
    assert first["topology"]["nodes"]

    def unexpected(*_args, **_kwargs):
        raise AssertionError("The cached result should avoid extraction and topology building")

    monkeypatch.setattr(data, "extract_model", unexpected)
    monkeypatch.setattr(data, "build_topology", unexpected)
    monkeypatch.setattr(data.ExtractionResult, "model_validate", unexpected)
    monkeypatch.setattr(data, "build_report", unexpected)
    second = data.analyse_case([path.name], lambda _message: None)
    assert second["cache_stats"]["analysis_hit"]
    assert second["cache_stats"]["extraction_hits"] == 1
    assert second["cache_stats"]["topology_hit"]
    assert second["extractions"] is None
    assert second["elements"] == first["elements"]
    assert second["topology"] == first["topology"]


def test_cached_analysis_reconstructs_only_selected_study_element(make_model, tmp_path, monkeypatch):
    model = make_model()
    model.storey.Name = "Level 03"
    duct = model.duct("302TK01 supply", (0, 0, 3), (2, 0, 3))
    path = tmp_path / "office.ifc"
    model.save(path)
    monkeypatch.setattr(data, "IFC_DIR", tmp_path)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

    data.analyse_case([path.name], lambda _message: None)
    warm = data.analyse_case([path.name], lambda _message: None)
    selected, source_path, model_id = data.element_for_study(warm, f"office:{duct.GlobalId}")

    assert selected.source.guid == duct.GlobalId
    assert source_path == path
    assert model_id == "office"
    assert warm["extractions"] is None
