"""Integration test against a real model placed in data/ifc/ (skipped when absent).

Drop e.g. NBU_MedicalClinic_MEP.ifc into data/ifc/. These assertions are deliberately
weak sanity checks - they must hold for any MEP-bearing IFC, not only the Medical Clinic.
"""

from pathlib import Path

import pytest

from mep_support.ifc.extract import extract_model
from mep_support.ifc.report import build_report
from mep_support.topology.builder import build_topology

IFC_DIR = Path(__file__).resolve().parents[1] / "data" / "ifc"
MODELS = sorted(IFC_DIR.glob("*.ifc")) if IFC_DIR.exists() else []

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not MODELS, reason="no IFC model in data/ifc/ (see README 'Input IFC')"),
]


@pytest.fixture(scope="module")
def extraction():
    return extract_model(MODELS[0])


def test_extraction_has_mep_elements_in_metres(extraction):
    assert extraction.elements, "model contains no IfcDistributionFlowElement"
    assert extraction.units.scale_to_metre > 0
    lengths = [e.derived.length.value for e in extraction.elements if e.derived.length]
    assert lengths, "no linear element produced a length"
    assert max(lengths) < 500, "implausibly long segment: unit conversion problem?"


def test_report_and_topology_run(extraction):
    report = build_report(extraction)
    assert report.schema_name
    topo = build_topology(extraction)
    assert topo.graph.number_of_nodes() == len(extraction.elements)
    for _, _, d in topo.graph.edges(data=True):
        if d["source"] == "GEOMETRIC_INFERENCE":
            assert d["distance_m"] <= d["tolerance_m"] + 1e-12
            assert d["reason"] and d["confidence"]
