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
    u_ext, w_ext = min_area_rect_extents(np.column_stack([u, w]))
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


def min_area_rect_extents(points_2d: np.ndarray) -> tuple[float, float]:
    """Side lengths (long, short) of the minimum-area bounding rectangle of 2D points.

    Extents along *principal* axes are not stable for near-square or round sections (a square measured along its
    diagonals gives sqrt(2) x its side). The minimum-area rectangle is invariant to the arbitrary in-plane rotation.
    """
    from scipy.spatial import ConvexHull

    pts = np.asarray(points_2d, float)
    if len(pts) == 0:
        return 0.0, 0.0
    if len(pts) < 3:
        ext = sorted([float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1]))], reverse=True)
        return ext[0], ext[1]
    try:
        hull = pts[ConvexHull(pts).vertices]
    except Exception:  # collinear / degenerate
        ext = sorted([float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1]))], reverse=True)
        return ext[0], ext[1]
    edges = np.roll(hull, -1, axis=0) - hull
    ang = np.arctan2(edges[:, 1], edges[:, 0])
    best = None
    for a in ang:
        c, s = np.cos(a), np.sin(a)
        r = hull @ np.array([[c, -s], [s, c]])
        w, h = float(np.ptp(r[:, 0])), float(np.ptp(r[:, 1]))
        if best is None or w * h < best[0]:
            best = (w * h, w, h)
    _, w, h = best
    return (max(w, h), min(w, h))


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
    ext = min_area_rect_extents(np.column_stack([perp @ vt[0], perp @ vt[1]]))
    return AxisFit(
        start=start, end=end, direction=d_c, length=length, cross_section=ext, quality="HIGH",
        centroid=v.mean(axis=0), method=method,
    )
