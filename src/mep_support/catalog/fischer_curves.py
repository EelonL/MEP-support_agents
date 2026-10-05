"""Digitise vector load charts (Fischer FUS 'Load Tables', LT_FUS_EN_T1..T5) into numbers.

The Fischer load documents are charts, not tables: allowed load F [N] versus channel length L [mm] for three load cases. The
curves are vector paths in the PDF, so their coordinates are exact up to the chart's drawing resolution; this module reads them
deterministically (no image processing) and maps page coordinates to (L, F) through the printed axis tick labels.

Everything produced here is MACHINE_EXTRACTED / DERIVED data with a stated calibration residual. It is NOT a manufacturer table:
the manufacturer does not publish these numbers, and the digitisation uncertainty is recorded per chart. Parts of a curve that
leave the plot area (short spans, load beyond the axis maximum) are marked ``off_chart`` and carry no value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Axis:
    a: float  # page = a + b * value
    b: float
    max_value: float
    residual_pt: float

    def value(self, page: float) -> float:
        return (page - self.a) / self.b


@dataclass
class CurveData:
    load_case: int
    points: list[tuple[float, float]]  # dense (L mm, F N), sorted by L, clipped to the plot area
    off_chart_above_from_mm: float | None  # curve leaves the top of the plot for L below this value
    assignment_distance_pt: float


@dataclass
class ChartData:
    title: str
    x_axis: Axis
    y_axis: Axis
    curves: dict[int, CurveData] = field(default_factory=dict)
    n_gridlines: tuple[int, int] = (0, 0)
    warnings: list[str] = field(default_factory=list)


class DigitiseError(ValueError):
    pass


def _bez(p0, c1, c2, p3, n=60):
    t = np.linspace(0, 1, n)[:, None]
    p = [np.asarray(x, float) for x in (p0, c1, c2, p3)]
    return (1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t**2 * p[2] + t**3 * p[3]


def _poly(items):
    pts = []
    for it in items:
        if it[0] == "c":
            pts.append(_bez(it[1], it[2], it[3], it[4]))
        elif it[0] == "l":
            pts.append(np.array([[it[1].x, it[1].y], [it[2].x, it[2].y]], float))
    return np.vstack(pts) if pts else np.zeros((0, 2))


def _axis_from_gridlines(positions: list[float], labels: list[tuple[float, float]], reverse: bool, tol_pt: float = 9.0) -> Axis:
    """Calibrate from the gridlines (exact positions): value 0 at the first line, the largest printed label at the last line,
    uniform in between. The printed labels are used only to read the maximum and to check the calibration (each label must
    sit within ``tol_pt`` of the gridline that the calibration assigns its value to)."""
    if len(positions) < 3 or len(labels) < 3:
        raise DigitiseError("too few gridlines or labels")
    vmax = max(v for v, _ in labels)
    pos = sorted(positions, reverse=reverse)  # first = value 0
    p0, p1 = pos[0], pos[-1]
    b = (p1 - p0) / vmax
    res = max(abs(p0 + b * v - c) for v, c in labels)
    if res > tol_pt:
        raise DigitiseError(f"label positions disagree with the gridline calibration by {res:.1f} pt")
    return Axis(a=float(p0), b=float(b), max_value=float(vmax), residual_pt=float(res))


def digitise_page(page) -> list[ChartData]:
    """Digitise every chart on a PyMuPDF page (charts are found as groups of 0.25 pt gridlines, left to right)."""
    drawings = page.get_drawings()
    words = page.get_text("words")
    grid = [d for d in drawings if d["type"] == "s" and abs((d["width"] or 0) - 0.25) < 0.01]
    hl = [d for d in grid if abs(d["rect"].y0 - d["rect"].y1) < 0.01]
    vl = [d for d in grid if abs(d["rect"].x0 - d["rect"].x1) < 0.01]
    if not hl or not vl:
        raise DigitiseError("no gridlines found")
    # one chart per cluster of horizontal gridlines sharing the same x extent
    clusters: dict[tuple[float, float], list] = {}
    for d in hl:
        clusters.setdefault((round(d["rect"].x0), round(d["rect"].x1)), []).append(d)
    charts = []
    for (x0k, x1k), lines in sorted(clusters.items()):
        ys = sorted({round(d["rect"].y0, 1) for d in lines}, reverse=True)
        xs = sorted({round(d["rect"].x0, 1) for d in vl if x0k - 2 <= d["rect"].x0 <= x1k + 2})
        px0, px1, py0, py1 = xs[0], xs[-1], ys[0], ys[-1]
        num = [w for w in words if re.fullmatch(r"\d+", w[4])]
        xl = [(float(w[4]), (w[0] + w[2]) / 2) for w in num if px0 - 12 <= (w[0] + w[2]) / 2 <= px1 + 12 and py0 + 1 < (w[1] + w[3]) / 2 < py0 + 16]
        yl = [(float(w[4]), (w[1] + w[3]) / 2) for w in num if px0 - 40 <= (w[0] + w[2]) / 2 <= px0 - 1 and py1 - 8 <= (w[1] + w[3]) / 2 <= py0 + 8]
        xa = _axis_from_gridlines(xs, xl, reverse=False)
        ya = _axis_from_gridlines(ys, yl, reverse=True)
        title = " ".join(w[4] for w in sorted(words, key=lambda w: w[0]) if px0 - 25 <= w[0] <= px0 + 30 and w[1] < 8)
        ch = ChartData(title=title, x_axis=xa, y_axis=ya, n_gridlines=(len(xs), len(ys)))
        inside = lambda r: px0 - 1 <= r.x0 and r.x1 <= x1k + 400 and r.y1 >= -2000  # noqa: E731 (curves may extend outside)
        curves = [d for d in drawings if d["type"] == "s" and abs((d["width"] or 0) - 1.9) < 0.01 and d["items"][0][0] == "c"
                  and px0 - 12 <= min(i[1].x for i in d["items"]) <= px1 + 12]
        # leader lines and label words ("Load case N") inside the plot
        labels = []
        for i, w in enumerate(words):
            if w[4] == "Load" and px0 <= w[0] <= px1 and py1 - 5 <= w[1] <= py0:
                m = [x for x in words[i : i + 4] if re.fullmatch(r"[123]", x[4])]
                if m:
                    labels.append((int(m[0][4]), (w[0], w[1], m[0][2], m[0][3])))
        leaders = [d for d in drawings if d["type"] == "s" and abs((d["width"] or 0) - 0.5) < 0.01 and d["items"][0][0] == "l"
                   and px0 <= d["rect"].x0 and d["rect"].x1 <= px1 + 1]
        polys = [_poly(d["items"]) for d in curves]
        for ld in leaders:
            a, b = ld["items"][0][1], ld["items"][0][2]
            A, B = np.array([a.x, a.y]), np.array([b.x, b.y])

            def dist_to_box(P, box):
                dx = max(box[0] - P[0], 0, P[0] - box[2])
                dy = max(box[1] - P[1], 0, P[1] - box[3])
                return float(np.hypot(dx, dy))

            best = min(((min(dist_to_box(A, bx), dist_to_box(B, bx)), lc, bx) for lc, bx in labels), default=None, key=lambda t: t[0])
            if best is None or best[0] > 6:
                continue
            tip = B if dist_to_box(A, best[2]) < dist_to_box(B, best[2]) else A
            dists = [float(np.min(np.hypot(p[:, 0] - tip[0], p[:, 1] - tip[1]))) for p in polys]
            j = int(np.argmin(dists))
            lc = best[1]
            pts = polys[j]
            L = np.array([xa.value(x) for x in pts[:, 0]])
            F = np.array([ya.value(y) for y in pts[:, 1]])
            order = np.argsort(L)
            L, F = L[order], F[order]
            keep = (L >= -1e-6) & (L <= xa.max_value + 1e-6) & (F >= -1e-6) & (F <= ya.max_value + 1e-6)
            off = L[(F > ya.max_value + 1e-6) & (L >= 0) & (L <= xa.max_value)]
            ch.curves[lc] = CurveData(load_case=lc, points=[(float(l), float(f)) for l, f in zip(L[keep], F[keep])],
                                      off_chart_above_from_mm=float(off.max()) if len(off) else None, assignment_distance_pt=dists[j])
            if dists[j] > 2.5:
                ch.warnings.append(f"load case {lc}: leader tip {dists[j]:.1f} pt from the curve (assignment less certain)")
        if sorted(ch.curves) != [1, 2, 3]:
            ch.warnings.append(f"curves assigned to load cases {sorted(ch.curves)} (expected 1,2,3)")
        charts.append(ch)
    return charts


def value_at(curve: CurveData, length_mm: float) -> float | None:
    """F at an exact length from the digitised polyline (linear between dense points); None if off the plotted curve."""
    pts = curve.points
    tol = 2.0  # mm: the plotted curve ends at the axis maximum to within the drawing resolution
    if not pts or length_mm < pts[0][0] - tol or length_mm > pts[-1][0] + tol:
        return None
    length_mm = min(max(length_mm, pts[0][0]), pts[-1][0])
    if curve.off_chart_above_from_mm is not None and length_mm <= curve.off_chart_above_from_mm:
        return None
    L = np.array([p[0] for p in pts])
    F = np.array([p[1] for p in pts])
    return float(np.interp(length_mm, L, F))
