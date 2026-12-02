"""Source-model screening avoids reading a model when no copied duct exists."""

from pathlib import Path
from types import SimpleNamespace

from mep_support.supports.context import inspect_optional_models
from tests.fixtures.builder import SyntheticModel


def test_support_only_ifc_does_not_open_source_hvac(tmp_path):
    support_file = SyntheticModel(unit="METRE").f
    candidate = SimpleNamespace(support_id="support", study=True, duct_id=None)
    source_path = tmp_path / "large_source.ifc"
    structure_path = tmp_path / "structure.ifc"

    alignment, hosts, clashes, external = inspect_optional_models(
        support_file, [candidate], source_hvac=source_path, structural=structure_path)

    assert not Path(source_path).exists()
    assert alignment["source_hvac"] == {
        "status": "UNVERIFIED", "input": str(source_path), "matched_ducts": 0,
        "checked_ducts": 0,
        "reason": "Support-only IFC has no copied duct mesh for alignment verification",
    }
    assert alignment["structural"]["status"] == "UNVERIFIED"
    assert hosts == {"support": []}
    assert clashes == {"support": []}
    assert external == []
