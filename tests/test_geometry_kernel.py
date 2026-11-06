"""The faster IFC kernel keeps an OpenCascade path when unavailable."""

from types import SimpleNamespace

import ifcopenshell.geom
import numpy as np
import pytest

from mep_support.geometry import shapes


class _Iterator:
    def initialize(self):
        return True

    def get(self):
        return SimpleNamespace(id=7)

    def next(self):
        return False


def test_iterator_prefers_hybrid_kernel(monkeypatch):
    calls = []

    def make_iterator(_settings, _ifc, _threads, *, include, **options):
        calls.append((include, options.get("geometry_library")))
        return _Iterator()

    monkeypatch.setattr(shapes.ifcopenshell.geom, "iterator", make_iterator)
    output = list(shapes.iter_shapes(None, None, ["selected"], 4))

    assert [(shape.id, library) for shape, library in output] == [(7, shapes.FAST_GEOMETRY_LIBRARY)]
    assert calls == [(["selected"], shapes.FAST_GEOMETRY_LIBRARY)]


def test_iterator_and_single_shape_fall_back_to_opencascade(monkeypatch):
    calls = []

    def make_iterator(_settings, _ifc, _threads, *, include, **options):
        calls.append(options.get("geometry_library", "opencascade"))
        if options:
            raise RuntimeError("hybrid kernel unavailable")
        return _Iterator()

    def make_shape(_settings, _entity, **options):
        calls.append(options.get("geometry_library", "opencascade"))
        if options:
            raise RuntimeError("hybrid kernel unavailable")
        return SimpleNamespace(id=8)

    monkeypatch.setattr(shapes.ifcopenshell.geom, "iterator", make_iterator)
    monkeypatch.setattr(shapes.ifcopenshell.geom, "create_shape", make_shape)
    monkeypatch.setattr(shapes, "_fallback_reported", False)

    output = list(shapes.iter_shapes(None, None, ["selected"], 4))
    shape, library = shapes.create_shape(None, "selected")

    assert [(item.id, kernel) for item, kernel in output] == [(7, "opencascade")]
    assert (shape.id, library) == (8, "opencascade")
    assert calls == [shapes.FAST_GEOMETRY_LIBRARY, "opencascade",
                     shapes.FAST_GEOMETRY_LIBRARY, "opencascade"]


def test_hybrid_and_opencascade_preserve_synthetic_duct_bounds(make_model):
    model = make_model()
    duct = model.duct("synthetic duct", (0, 0, 3), (2, 0, 3))
    settings = shapes.make_settings()
    try:
        hybrid = ifcopenshell.geom.create_shape(settings, duct, geometry_library=shapes.FAST_GEOMETRY_LIBRARY)
    except (TypeError, ValueError, RuntimeError, OSError):
        pytest.skip("Hybrid kernel unavailable in this IfcOpenShell build")
    reference = ifcopenshell.geom.create_shape(settings, duct)
    fast_vertices = np.asarray(hybrid.geometry.verts).reshape(-1, 3)
    reference_vertices = np.asarray(reference.geometry.verts).reshape(-1, 3)

    assert len(hybrid.geometry.faces) > 0
    np.testing.assert_allclose(fast_vertices.min(axis=0), reference_vertices.min(axis=0), atol=1e-6)
    np.testing.assert_allclose(fast_vertices.max(axis=0), reference_vertices.max(axis=0), atol=1e-6)
