"""Regression tests for problems found by running the pipeline on the Medical Clinic IFC (Sprint 2.5).

Each test reproduces, on a tiny synthetic model, the structure that failed on the real model.
"""

import numpy as np
import pytest

from mep_support.domain import Domain, GeometryStatus
from mep_support.geometry import shapes
from mep_support.geometry.axis import fit_from_known_axis, fit_linear_axis
from mep_support.ifc.extract import extract_from_file
from mep_support.provenance import Provenance


# --- generic IfcFlowSegment: domain only via the type entity --------------------------------
@pytest.mark.parametrize(
    "type_class, expected",
    [("IfcPipeSegmentType", Domain.PIPE), ("IfcDuctSegmentType", Domain.DUCT)],
)
def test_domain_from_type_entity_for_generic_segments(make_model, extract, type_class, expected):
    m = make_model(schema="IFC4")
    el = m.pipe("S", (0, 0, 0), (1, 0, 0), cls="IfcFlowSegment")
    m.assign_type(el, type_class)
    e = extract(m).elements[0]
    assert e.source.ifc_class == "IfcFlowSegment"
    assert e.domain.value == expected
    assert type_class in e.domain.origin and e.domain.provenance == Provenance.DERIVED


def test_domain_stays_unknown_without_class_or_type_evidence(make_model, extract):
    m = make_model()
    m.pipe("S", (0, 0, 0), (1, 0, 0), cls="IfcFlowSegment")
    assert extract(m).elements[0].domain is None


# --- stubs shorter than their diameter: mesh PCA picks the wrong axis ---------------------------
def test_short_stub_axis_comes_from_the_extrusion_not_the_mesh(make_model, extract):
    m = make_model()
    m.pipe("Tap", (1, 2, 3), (1, 2.05, 3), diameter=0.2)  # 50 mm long, 200 mm diameter
    d = extract(m).elements[0].derived
    assert d.axis_method == "IFC_EXTRUSION" and d.axis_quality == "HIGH"
    assert d.length.value == pytest.approx(0.05, abs=1e-6)
    assert d.orientation.value == pytest.approx((0, 1, 0), abs=1e-6)
    assert np.allclose(sorted([d.start.value, d.end.value]), sorted([(1, 2, 3), (1, 2.05, 3)]), atol=1e-6)
    # ...and demonstrate why: the mesh fit alone is wrong for this element.
    verts = shapes.element_vertices(shapes.make_settings(), m.f.by_type("IfcPipeSegment")[0])
    pca = fit_linear_axis(verts)
    assert pca.quality == "LOW" and pca.length == pytest.approx(0.2, abs=1e-3)


def test_mapped_extrusion_composes_placement_and_mapping_target(make_model, extract):
    m = make_model()
    m.mapped_pipe("MP", (0, 0, 3), (2, 0, 3), diameter=0.1, map_offset_along_axis=0.5)
    d = extract(m).elements[0].derived
    assert d.status == GeometryStatus.OK and d.axis_method == "IFC_EXTRUSION"
    ends = sorted([d.start.value, d.end.value])
    assert np.allclose(ends, sorted([(0.5, 0, 3), (2.5, 0, 3)]), atol=1e-6)  # shifted by the mapping target
    assert d.length.value == pytest.approx(2.0, abs=1e-6)


def test_plan_profile_rectangle_extruded_vertically_keeps_the_mesh_axis(make_model, extract):
    """Revit-style horizontal duct: 3.0 x 0.3 m plan rectangle extruded 0.3 m up. The run is the long side."""
    m = make_model()
    m.host_box("IfcFlowSegment", "PlanDuct", (0, 0, 3.0), (3.0, 0.3, 3.3))
    d = extract(m).elements[0].derived
    assert d.axis_method == "MESH_PCA" and d.axis_quality == "HIGH"
    assert d.length.value == pytest.approx(3.0, abs=1e-6)
    assert abs(d.orientation.value[0]) == pytest.approx(1.0, abs=1e-6)  # along X, not along the extrusion (Z)


def test_ifc_axis_is_rejected_when_it_disagrees_with_the_mesh():
    verts = np.array([[x, y, z] for x in (0, 2) for y in (-0.05, 0.05) for z in (-0.05, 0.05)], float)
    assert fit_from_known_axis(verts, (0, 0, 0), (2, 0, 0), "IFC_EXTRUSION") is not None
    assert fit_from_known_axis(verts, (0, 0, 0), (2000, 0, 0), "IFC_EXTRUSION") is None  # wrong unit
    assert fit_from_known_axis(verts, (5, 5, 5), (7, 5, 5), "IFC_EXTRUSION") is None  # outside the mesh


# --- Pset sizes as undeclared IfcReal (feet) ----------------------------------------------------------
def test_untyped_real_sizes_are_converted_only_when_geometry_confirms_the_unit(make_model, extract):
    m = make_model()
    el = m.pipe("P", (0, 0, 0), (2, 0, 0), diameter=0.0603)
    m.real_pset(el, "Dimensions", {"Outer Diameter": 0.0603 / 0.3048, "Inner Diameter": 0.0525 / 0.3048})
    dims = extract(m).elements[0].source.dimensions
    cand = dims.candidates["outer_diameter"]
    assert cand.value == pytest.approx(0.0603, abs=1e-6) and cand.provenance == Provenance.DERIVED
    assert "foot" in cand.origin and "IfcReal" in cand.origin
    assert dims.candidates["inner_diameter"].value == pytest.approx(0.0525, abs=1e-6)  # same unit, same element
    assert dims.untyped_candidates["outer_diameter"].unit is None  # the raw value is preserved untouched


def test_untyped_real_sizes_stay_unconverted_when_no_unit_fits(make_model, extract):
    m = make_model()
    el = m.pipe("P", (0, 0, 0), (2, 0, 0), diameter=0.0603)
    m.real_pset(el, "Dimensions", {"Outer Diameter": 7.77})  # matches no plausible unit
    dims = extract(m).elements[0].source.dimensions
    assert "outer_diameter" not in dims.candidates
    assert dims.untyped_candidates["outer_diameter"].value == 7.77


def test_untyped_duct_sizes_in_feet_resolved_for_a_mesh_only_element(make_model, extract):
    """Without a profile (mesh only) the geometry-confirmed unit is what makes the sizes usable."""
    m = make_model()
    el = m.duct("D", (0, 0, 0), (3, 0, 0), width=0.3, height=0.2)
    # remove the profile-derived values' influence by checking the candidates, not the headline
    m.real_pset(el, "Dimensions", {"Width": 0.3 / 0.3048, "Height": 0.2 / 0.3048})
    dims = extract(m).elements[0].source.dimensions
    assert dims.untyped_candidates["width"].value == pytest.approx(0.3 / 0.3048)
    assert dims.candidates["width"].value == pytest.approx(0.3, abs=1e-6)  # typed profile value kept (setdefault)


# --- bulk geometry ----------------------------------------------------------------------------------
def test_bulk_vertices_equal_single_shape_vertices(make_model):
    m = make_model()
    m.pipe("A", (0, 0, 0), (2, 0, 0))
    m.duct("B", (0, 1, 0), (2, 1, 1))
    ents = m.f.by_type("IfcDistributionFlowElement")
    settings = shapes.make_settings()
    bulk = shapes.bulk_vertices(m.f, settings, ents)
    assert set(bulk) == {e.id() for e in ents}
    for e in ents:
        single = shapes.element_vertices(settings, e)
        assert np.allclose(np.sort(bulk[e.id()], axis=0), np.sort(single, axis=0), atol=1e-9)


def test_elements_missing_from_the_bulk_result_are_retried_individually(make_model, monkeypatch):
    m = make_model()
    m.pipe("A", (0, 0, 0), (2, 0, 0))
    monkeypatch.setattr(shapes, "bulk_vertices", lambda *a, **k: {})
    e = extract_from_file(m.f, "x").elements[0]
    assert e.derived.status == GeometryStatus.OK and e.derived.length.value == pytest.approx(2.0, abs=1e-6)


def test_extraction_result_survives_json_roundtrip_for_caching(make_model, extract):
    from mep_support.domain import ExtractionResult

    m = make_model()
    el = m.pipe("P", (0, 0, 0), (2, 0, 0), diameter=0.0603)
    m.real_pset(el, "Dimensions", {"Outer Diameter": 0.0603 / 0.3048})
    r = extract(m)
    assert ExtractionResult.model_validate_json(r.model_dump_json()) == r


# --- found while preparing Sprint 3: plan-profile ducts reported the run length as their width ---------------
def test_plan_profile_width_is_rejected_and_cross_section_measured(make_model, extract):
    m = make_model()
    m.host_box("IfcFlowSegment", "PlanDuct", (0, 0, 3.0), (3.0, 0.3, 3.3))  # profile 3.0 x 0.3, extruded 0.3
    e = extract(m).elements[0]
    dims = e.source.dimensions
    assert dims.width is None and dims.height is None  # NOT 3.0 m
    assert set(dims.rejected_candidates) == {"profile_width", "profile_height"}
    assert "REJECTED" in dims.rejected_candidates["profile_width"].origin
    assert e.derived.cross_section.value == pytest.approx((0.3, 0.3), abs=1e-6)


def test_square_section_is_not_measured_along_its_diagonal(make_model, extract):
    m = make_model()
    m.duct("D", (0, 0, 0), (3, 0, 0), width=0.3, height=0.3)
    ext = extract(m).elements[0].derived.cross_section.value
    assert ext == pytest.approx((0.3, 0.3), abs=1e-6)  # principal axes would give 0.424


def test_matching_rectangle_profile_is_kept(make_model, extract):
    m = make_model()
    m.duct("D", (0, 0, 0), (3, 0, 0), width=0.4, height=0.25)
    dims = extract(m).elements[0].source.dimensions
    assert dims.width.value == pytest.approx(0.4) and not dims.rejected_candidates
