"""Pure-numpy centre-line fitting for linear MEP elements (no IFC dependency).

Method (all DERIVED, deterministic):

1. Principal axis of the world-space mesh vertices (SVD). For extruded pipe/duct/tray
   bodies the vertices lie on the end cross-sections, so the first principal axis is the
   extrusion axis whenever the element is longer than its cross-section is wide.
2. Vertices are projected on that axis; the two extremes give the end stations.
3. The centre-line is placed at the middle of the *perpendicular bounding extents*, which
   is exact for symmetric sections (circle, rectangle) regardless of vertex distribution.
4. The axis sign is made canonical (largest-magnitude component positive) so results are
   reproducible. ``start``/``end`` therefore do **not** indicate flow direction.

``axis_quality`` is "LOW" when the element is shorter than ``min_elongation`` times its
widest cross-section extent; then the principal axis is not trustworthy (a short stub or
a near-cubic piece) and downstream code must treat start/end as uncertain.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AxisFit:
    start: np.ndarray
    end: np.ndarray
    direction: np.ndarray  # unit, start -> end
    length: float
    cross_section: tuple[float, float]  # extents along the two perpendicular principal axes
    quality: str  # "HIGH" | "LOW"
    centroid: np.ndarray
    method: str = "MESH_PCA"  # "MESH_PCA" | "IFC_EXTRUSION"


class DegenerateGeometry(ValueError):
    pass


def fit_linear_axis(verts: np.ndarray, min_elongation: float = 1.5, min_length: float = 1e-6) -> AxisFit:
    v = np.asarray(verts, dtype=float).reshape(-1, 3)
    if len(v) < 2:
        raise DegenerateGeometry("fewer than 2 vertices")
    centroid = v.mean(axis=0)
    centred = v - centroid
    # Rows of vt are principal directions, ordered by decreasing variance.
    _, _, vt = np.linalg.svd(centred, full_matrices=False)
    axis, e1, e2 = vt[0], vt[1], vt[2] if vt.shape[0] > 2 else np.zeros(3)

    axis = _canonical_sign(axis)
    t = centred @ axis
    length = float(t.max() - t.min())
    if length < min_length:
        raise DegenerateGeometry(f"axis length {length:.3g} m below minimum")

    if vt.shape[0] > 2:
        u = centred @ e1
        w = centred @ e2
    else:  # all points coplanar with one extra dimension collapsed
        u = np.zeros(len(v))
        w = np.zeros(len(v))
    u_mid, w_mid = (u.max() + u.min()) / 2, (w.max() + w.min()) / 2
    u_ext, w_ext = float(u.max() - u.min()), float(w.max() - w.min())
    base = centroid + e1 * u_mid + e2 * w_mid
    start = base + axis * t.min()
    end = base + axis * t.max()

    widest = max(u_ext, w_ext)
    quality = "HIGH" if length >= min_elongation * widest else "LOW"
    return AxisFit(
        start=start,
        end=end,
        direction=axis,
        length=length,
        cross_section=(u_ext, w_ext),
        quality=quality,
        centroid=centroid,
    )


def _canonical_sign(axis: np.ndarray) -> np.ndarray:
    axis = axis / np.linalg.norm(axis)
    i = int(np.argmax(np.abs(axis)))
    return axis if axis[i] >= 0 else -axis


def fit_from_known_axis(
    verts: np.ndarray, start: np.ndarray, end: np.ndarray, method: str, length_rtol: float = 0.01, bbox_tol: float = 2e-3
) -> AxisFit | None:
    """Accept an axis stated by the IFC (start/end) only if it agrees with the tessellated body.

    Checks: both ends lie inside the mesh bounding box (+-2 mm) and the mesh extent along the axis equals the
    axis length within 1 %. Cross-section extents are measured from the mesh. Returns None on disagreement so the
    caller can fall back to the mesh fit instead of trusting a wrong axis.
    """
    v = np.asarray(verts, float).reshape(-1, 3)
    start, end = np.asarray(start, float), np.asarray(end, float)
    length = float(np.linalg.norm(end - start))
    if len(v) < 3 or length < 1e-6:
        return None
    lo, hi = v.min(axis=0) - bbox_tol, v.max(axis=0) + bbox_tol
    if not all((lo <= p).all() and (p <= hi).all() for p in (start, end)):
        return None
    d = (end - start) / length
    t = v @ d
    if abs(float(t.max() - t.min()) - length) > length_rtol * length + bbox_tol:
        return None
    d_c = _canonical_sign(d)
    if d_c @ d < 0:
        start, end = end, start
    perp = v - np.outer(v @ d_c, d_c)
    perp = perp - perp.mean(axis=0)
    _, _, vt = np.linalg.svd(perp, full_matrices=False)
    ext = tuple(float(np.ptp(perp @ vt[i])) for i in range(2))
    return AxisFit(
        start=start, end=end, direction=d_c, length=length, cross_section=ext, quality="HIGH",
        centroid=v.mean(axis=0), method=method,
    )
