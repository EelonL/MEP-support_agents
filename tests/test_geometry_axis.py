import numpy as np
import pytest

from mep_support.geometry.axis import DegenerateGeometry, fit_linear_axis


def _cylinder_ends(start, end, r, n=16):
    start, end = np.asarray(start, float), np.asarray(end, float)
    d = (end - start) / np.linalg.norm(end - start)
    h = np.array([1.0, 0, 0]) if abs(d[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(d, h)
    u /= np.linalg.norm(u)
    w = np.cross(d, u)
    ang = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = np.outer(np.cos(ang), u) * r + np.outer(np.sin(ang), w) * r
    return np.vstack([ring + start, ring + end])


def _ends(fit):
    return sorted([tuple(np.round(fit.start, 6)), tuple(np.round(fit.end, 6))])


@pytest.mark.parametrize(
    "start,end", [((0, 0, 0), (2, 0, 0)), ((1, 1, 1), (1, 1, 4)), ((0, 0, 0), (1.0, 2.0, 2.0))]
)
def test_axis_endpoints_recovered(start, end):
    fit = fit_linear_axis(_cylinder_ends(start, end, 0.05))
    expected = sorted([tuple(map(float, start)), tuple(map(float, end))])
    assert np.allclose(_ends(fit), expected, atol=1e-6)
    assert fit.length == pytest.approx(np.linalg.norm(np.subtract(end, start)))
    assert fit.quality == "HIGH"
    assert np.linalg.norm(fit.direction) == pytest.approx(1.0)
    assert fit.cross_section == pytest.approx((0.1, 0.1), abs=0.01)


def test_sign_is_canonical():
    a = fit_linear_axis(_cylinder_ends((0, 0, 0), (2, 0, 0), 0.05))
    b = fit_linear_axis(_cylinder_ends((2, 0, 0), (0, 0, 0), 0.05))
    assert np.allclose(a.direction, b.direction)
    assert np.allclose(a.start, b.start, atol=1e-9)


def test_short_stub_is_flagged_low_quality():
    fit = fit_linear_axis(_cylinder_ends((0, 0, 0), (0.06, 0, 0), 0.05))
    assert fit.quality == "LOW"


def test_degenerate_inputs():
    with pytest.raises(DegenerateGeometry):
        fit_linear_axis(np.zeros((1, 3)))
    with pytest.raises(DegenerateGeometry):
        fit_linear_axis(np.zeros((8, 3)))
