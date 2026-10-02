import pytest

from mep_support.ifc.extract import extract_from_file
from mep_support.ifc.units import project_length_unit, unit_to_metre
from mep_support.provenance import Provenance


@pytest.mark.parametrize("unit, scale", [("MILLIMETRE", 0.001), ("METRE", 1.0), ("FOOT", 0.3048)])
def test_project_unit_scale(make_model, unit, scale):
    m = make_model(unit=unit)
    info = project_length_unit(m.f)
    assert info.scale_to_metre == pytest.approx(scale)
    assert info.provenance == Provenance.IFC


def test_missing_unit_is_an_explicit_assumption(make_model):
    m = make_model(unit=None)
    info = project_length_unit(m.f)
    assert info.scale_to_metre == 1.0
    assert info.provenance == Provenance.ASSUMPTION
    r = extract_from_file(m.f, "x")
    assert any(a.key == "length_unit" for a in r.assumptions)


@pytest.mark.parametrize("unit", ["MILLIMETRE", "METRE", "FOOT"])
def test_geometry_is_in_metres_whatever_the_file_unit(make_model, extract, unit):
    m = make_model(unit=unit)
    m.pipe("P", (1.0, 2.0, 3.0), (1.0, 2.0, 5.5), diameter=0.1)
    el = extract(m).elements[0]
    assert el.derived.start.value == pytest.approx((1.0, 2.0, 3.0), abs=1e-6)
    assert el.derived.end.value == pytest.approx((1.0, 2.0, 5.5), abs=1e-6)
    assert el.derived.length.value == pytest.approx(2.5, abs=1e-6)


def test_property_values_are_converted_to_metres(make_model, extract):
    m = make_model(unit="MILLIMETRE")
    m.pipe("P", (0, 0, 0), (1, 0, 0), diameter=0.1, nominal=0.08)
    dims = extract(m).elements[0].source.dimensions
    assert dims.candidates["nominal_diameter"].value == pytest.approx(0.08)
    assert dims.candidates["nominal_diameter"].provenance == Provenance.IFC
    assert dims.candidates["nominal_diameter"].unit == "m"


def test_unit_to_metre_rejects_non_length_units(make_model):
    m = make_model(unit="METRE")
    area = m.f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    assert unit_to_metre(area) is None
