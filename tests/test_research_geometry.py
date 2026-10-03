import numpy as np
import pytest

from mep_support.research.host_feasibility import (
    FeasibilityConfig,
    closest_points_on_triangles,
    ray_up_hits,
    run_feasibility,
)
from mep_support.research.hostgeom import load_hosts


def _tri(a, b, c):
    return np.array([a], float), np.array([b], float), np.array([c], float)


@pytest.mark.parametrize(
    "p, expected",
    [
        ((0.2, 0.2, 1.0), (0.2, 0.2, 0.0)),  # above the face
        ((-1.0, -1.0, 0.0), (0.0, 0.0, 0.0)),  # vertex region A
        ((2.0, -1.0, 0.0), (1.0, 0.0, 0.0)),  # vertex region B
        ((0.5, -1.0, 0.0), (0.5, 0.0, 0.0)),  # edge AB
        ((1.0, 1.0, 0.0), (0.5, 0.5, 0.0)),  # edge BC
        ((-1.0, 0.5, 0.3), (0.0, 0.5, 0.0)),  # edge AC
    ],
)
def test_closest_point_on_triangle(p, expected):
    A, B, C = _tri((0, 0, 0), (1, 0, 0), (0, 1, 0))
    cp = closest_points_on_triangles(np.array(p, float), A, B, C)[0]
    assert cp == pytest.approx(expected, abs=1e-9)


def test_degenerate_triangle_does_not_produce_nan():
    A, B, C = _tri((0, 0, 0), (1, 0, 0), (2, 0, 0))
    assert np.isfinite(closest_points_on_triangles(np.array([0.5, 1.0, 0]), A, B, C)).all()


def test_ray_up_hits_only_triangles_above():
    A, B, C = _tri((0, 0, 2), (4, 0, 2), (0, 4, 2))
    assert ray_up_hits(np.array([1.0, 1.0, 0.0]), A, B, C)[0] == pytest.approx(2.0)
    assert np.isinf(ray_up_hits(np.array([1.0, 1.0, 3.0]), A, B, C)[0])  # triangle is below the point
    assert np.isinf(ray_up_hits(np.array([5.0, 5.0, 0.0]), A, B, C)[0])  # outside in XY


def test_load_hosts_reports_counts_failures_and_world_coordinates(make_model):
    m = make_model()
    m.host_box("IfcSlab", "S", (0, 0, 4.0), (10, 10, 4.2))
    m.host_box("IfcBeam", "B", (0, 4, 3.5), (10, 4.3, 4.0))
    m.f.create_entity("IfcWall", GlobalId="3" * 22, Name="NoGeom")
    hl = load_hosts(m.f, "syn")
    assert hl.counts["IfcSlab"] == 1 and hl.loaded["IfcSlab"] == 1
    assert hl.counts["IfcWall"] == 1 and hl.loaded["IfcWall"] == 0 and len(hl.failed["IfcWall"]) == 1
    slab = next(x for x in hl.meshes if x.host_class == "IfcSlab")
    assert slab.bbox_min == pytest.approx([0, 0, 4.0], abs=1e-6)
    assert slab.bbox_max == pytest.approx([10, 10, 4.2], abs=1e-6)


def test_feasibility_finds_slab_beam_wall_distances(make_model, extract):
    m = make_model()
    m.pipe("P", (1, 1, 3), (5, 1, 3), diameter=0.1, system="S")
    m.pipe("Vertical", (8, 8, 0), (8, 8, 3))  # not horizontal: never sampled
    m.host_box("IfcSlab", "S", (0, 0, 4.0), (10, 10, 4.2))
    m.host_box("IfcBeam", "B", (0, 2.0, 3.5), (10, 2.3, 3.9))
    m.host_box("IfcWall", "W", (-0.2, 0, 0), (0, 10, 4.0))
    hl = load_hosts(m.f, "syn")
    rep = run_feasibility(extract(m).elements, hl.meshes, FeasibilityConfig(n_samples=10), {}, None)
    assert rep["sampled"] == 1 and rep["eligible_horizontal_segments"] == 1
    h = rep["samples"][0]["hosts"]
    assert h["slab_above"]["status"] == "OK" and h["slab_above"]["distance_m"] == pytest.approx(1.0, abs=1e-3)
    assert h["slab_above"]["clearance_from_mep_top_m"] == pytest.approx(0.95, abs=1e-3)
    assert h["beam"]["distance_m"] == pytest.approx(np.hypot(1.0, 0.5), abs=1e-3)
    assert h["wall"]["status"] == "OK"
    assert h["wall"]["distance_m"] == pytest.approx(1.0, abs=1e-3)  # nearest station is the start at x=1
    assert h["column"]["status"] == "NO_HOST_GEOMETRY_LOADED"
    assert rep["samples"][0]["centreline"]["provenance"] == "DERIVED"
    assert "NOT valid supports" in rep["purpose"] or "NOT" in rep["purpose"]


def test_sampling_is_reproducible(make_model, extract):
    m = make_model()
    for i in range(30):
        m.pipe(f"P{i}", (i, 0, 3), (i + 0.9, 0, 3))
    els = extract(m).elements
    hl = load_hosts(m.f, "syn")
    a = run_feasibility(els, hl.meshes, FeasibilityConfig(n_samples=8, seed=3), {}, None)
    b = run_feasibility(els, hl.meshes, FeasibilityConfig(n_samples=8, seed=3), {}, None)
    c = run_feasibility(els, hl.meshes, FeasibilityConfig(n_samples=8, seed=4), {}, None)
    ids = lambda r: [s["mep_guid"] for s in r["samples"]]  # noqa: E731
    assert ids(a) == ids(b) and ids(a) != ids(c)
