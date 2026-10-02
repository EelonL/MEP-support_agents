import numpy as np
import pytest

from mep_support.domain import Domain, ElementCategory, GeometryStatus
from mep_support.ifc.report import build_report
from mep_support.provenance import Provenance


def test_pipe_endpoints_orientation_and_provenance(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 3), (0, 4, 3), diameter=0.1, system="CW", nominal=0.1)
    el = extract(m).elements[0]
    d = el.derived
    assert el.category == ElementCategory.SEGMENT
    assert d.status == GeometryStatus.OK
    assert d.start.value == pytest.approx((0, 0, 3), abs=1e-6)
    assert d.end.value == pytest.approx((0, 4, 3), abs=1e-6)
    assert d.length.value == pytest.approx(4.0)
    assert d.orientation.value == pytest.approx((0, 1, 0), abs=1e-6)
    for v in (d.start, d.end, d.length, d.orientation, d.centroid):
        assert v.provenance == Provenance.DERIVED
    assert el.domain.value == Domain.PIPE


def test_diagonal_pipe(make_model, extract):
    m = make_model()
    m.pipe("P", (1, 1, 1), (4, 5, 1), diameter=0.05)
    d = extract(m).elements[0].derived
    ends = sorted([d.start.value, d.end.value])
    assert np.allclose(ends, sorted([(1.0, 1.0, 1.0), (4.0, 5.0, 1.0)]), atol=1e-6)
    assert d.length.value == pytest.approx(5.0)


def test_dimensions_diameter_and_rectangular(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 0), (1, 0, 0), diameter=0.1)
    m.duct("D", (0, 1, 0), (2, 1, 0), width=0.4, height=0.25)
    els = {e.source.name: e for e in extract(m).elements}
    dia = els["P"].source.dimensions.diameter
    assert dia.value == pytest.approx(0.1) and dia.provenance == Provenance.DERIVED
    assert "Radius" in dia.origin
    dd = els["D"].source.dimensions
    assert dd.width.value == pytest.approx(0.4) and dd.width.provenance == Provenance.IFC
    assert dd.height.value == pytest.approx(0.25)
    assert dd.diameter is None
    assert els["D"].domain.value == Domain.DUCT


def test_cable_tray_domain(make_model, extract):
    m = make_model()
    m.tray("T", (0, 0, 0), (3, 0, 0))
    assert extract(m).elements[0].domain.value == Domain.CABLE


def test_missing_attributes_stay_missing(make_model, extract):
    m = make_model(with_storey=False)
    el = m.pipe("P", (0, 0, 0), (1, 0, 0))
    el.Name = None
    e = extract(m).elements[0]
    assert e.source.name is None
    assert e.source.storey_guid is None
    assert e.source.systems == []
    assert e.source.ports == []
    assert e.source.dimensions.ifc_length is None
    assert e.source.dimensions.width is None
    assert e.source.predefined_type is None


def test_no_representation_is_reported_not_invented(make_model, extract):
    m = make_model()
    m.f.create_entity("IfcPipeSegment", GlobalId="0" * 22, Name="Ghost")
    r = extract(m)
    e = r.elements[0]
    assert e.derived.status == GeometryStatus.NO_REPRESENTATION
    assert e.derived.start is None and e.derived.length is None
    assert [f.guid for f in r.geometry_failures] == [e.source.guid]


def test_systems_storey_and_ports(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 3), (2, 0, 3), system="Cold water", ports=True)
    e = extract(m).elements[0]
    assert [s.name for s in e.source.systems] == ["Cold water"]
    assert e.source.storey_name == "Level 1"
    assert len(e.source.ports) == 2
    assert {p.position.value for p in e.source.ports} == {(0.0, 0.0, 3.0), (2.0, 0.0, 3.0)}


def test_categories(make_model, extract):
    m = make_model()
    m.block("IfcPipeFitting", "F", (0, 0, 0))
    m.block("IfcFlowTerminal", "T", (1, 0, 0))
    m.block("IfcValve", "V", (2, 0, 0))
    m.block("IfcPump", "Pu", (3, 0, 0))
    cats = {e.source.name: e.category for e in extract(m).elements}
    assert cats == {
        "F": ElementCategory.FITTING,
        "T": ElementCategory.TERMINAL,
        "V": ElementCategory.CONTROLLER,
        "Pu": ElementCategory.EQUIPMENT,
    }


def test_ifc2x3_has_no_pipe_segment_class_but_does_not_crash():
    import ifcopenshell

    from mep_support.ifc.extract import extract_from_file

    f = ifcopenshell.file(schema="IFC2X3")  # raw file: no project, no units, no geometry
    f.create_entity("IfcFlowSegment", GlobalId="1" * 22, Name="legacy")
    r = extract_from_file(f, "old")
    assert "IfcPipeSegment" in r.unsupported_classes
    assert r.schema_name == "IFC2X3"
    assert r.elements[0].source.ifc_class == "IfcFlowSegment"


def test_report_counts_and_structural_context(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 0), (1, 0, 0), system="S")
    m.block("IfcFlowTerminal", "T", (1, 0, 0))
    m.structural("IfcSlab")
    m.structural("IfcWall", "W1")
    m.structural("IfcWall", "W2")
    rep = build_report(extract(m))
    assert rep.mep_class_counts["IfcPipeSegment"] == 1
    assert rep.mep_class_counts["IfcDuctSegment"] == 0
    assert rep.mep_class_counts["IfcDistributionSystem"] == 1
    assert rep.structural.class_counts == {"IfcSlab": 1, "IfcBeam": 0, "IfcWall": 2, "IfcColumn": 0}
    assert rep.spatial_class_counts["IfcBuildingStorey"] == 1
    assert [s.name for s in rep.storeys] == ["Level 1"]
    assert rep.storeys[0].mep_element_count == 2
    row = next(r for r in rep.missing_data if r.ifc_class == "IfcFlowTerminal")
    assert row.missing["system"] == 1 and row.missing["ports"] == 1
    assert rep.systems[0].member_count == 1


def test_report_is_json_serialisable(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 0), (1, 0, 0))
    assert build_report(extract(m)).model_dump_json()
