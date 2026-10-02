import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

import pytest  # noqa: E402

from builder import SyntheticModel  # noqa: E402
from mep_support.ifc.extract import extract_from_file  # noqa: E402


@pytest.fixture
def make_model():
    return SyntheticModel


@pytest.fixture
def extract():
    def _extract(model, model_id="syn", **kw):
        return extract_from_file(model.f, model_id, **kw)

    return _extract
