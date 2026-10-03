"""Establish the unit of undeclared (plain IfcReal) length properties from the geometry.

Some exporters write sizes such as "Outer Diameter" as ``IfcReal`` without a unit - Revit writes feet even
when the project unit is millimetre or metre. The IFC gives no way to know that. What *can* be tested is whether
a candidate unit reproduces the **measured** cross-section of the element: if exactly one unit factor makes a
diameter-like (or width/height) property agree with the mesh within ``TOLERANCE``, that factor is adopted for all
undeclared length properties of that element and the result is tagged DERIVED with the evidence in ``origin``.
If zero or several factors fit, the values stay unconverted (``untyped_candidates``) - nothing is guessed.
"""

from __future__ import annotations

from ..domain import DerivedGeometry, Dimensions
from ..provenance import Provenance, Sourced
from .properties import select_headline

TOLERANCE = 0.03
_FACTOR_NAMES = {0.3048: "foot", 0.0254: "inch", 0.001: "millimetre", 1.0: "metre"}
_ROUND_ROLES = ("outer_diameter", "diameter")
_BOX_ROLES = ("width", "height")


def reconcile_profile_dimensions(dims: Dimensions, derived: DerivedGeometry, rtol: float = 0.05) -> None:
    """Drop swept-profile sizes that the measured cross-section contradicts, then reselect the headline values.

    A rectangle profile is only a cross-section if the element is extruded along its run. Revit-style exports model a
    horizontal rectangular duct as a *plan* rectangle (length x width) extruded by its height; taking XDim as the duct
    "width" then gives the run length (14.4 m). Circle profiles are checked the same way.
    """
    if derived.cross_section is None:
        return
    long_, short = derived.cross_section.value
    p = dims.candidates
    bad: list[str] = []
    if "profile_width" in p and "profile_height" in p:
        a, b = sorted((p["profile_width"].value, p["profile_height"].value), reverse=True)
        if abs(a - long_) > rtol * long_ or abs(b - short) > rtol * max(short, 1e-9):
            bad += ["profile_width", "profile_height"]
    if "profile_diameter" in p and abs(p["profile_diameter"].value - long_) > rtol * long_:
        bad.append("profile_diameter")
    for k in bad:
        v = p.pop(k)
        dims.rejected_candidates[k] = v.model_copy(
            update={"origin": v.origin + f"; REJECTED: measured cross-section is {long_:.4f} x {short:.4f} m"}
        )
    if bad:
        select_headline(dims)


def resolve_untyped_dimensions(dims: Dimensions, derived: DerivedGeometry, project_scale_to_metre: float) -> None:
    if not dims.untyped_candidates or derived.cross_section is None:
        return
    a, b = sorted(derived.cross_section.value)
    if b <= 0:
        return
    factors = dict(_FACTOR_NAMES)
    factors.setdefault(project_scale_to_metre, "project length unit")
    u = dims.untyped_candidates

    def fits(f: float) -> bool:
        for role in _ROUND_ROLES:
            if role in u and abs(u[role].value * f - b) <= TOLERANCE * b:
                return True
        if all(r in u for r in _BOX_ROLES):
            w, h = sorted((u["width"].value * f, u["height"].value * f))
            if abs(w - a) <= TOLERANCE * a and abs(h - b) <= TOLERANCE * b:
                return True
        return False

    matching = [f for f in factors if fits(f)]
    if len(matching) != 1:
        return
    f = matching[0]
    note = (
        f"; unit set to {factors[f]} (x{f:g} m) because it reproduces the measured cross-section "
        f"{a:.4f} x {b:.4f} m within {TOLERANCE:.0%}"
    )
    for role, raw in u.items():
        dims.candidates.setdefault(
            role,
            Sourced(value=raw.value * f, provenance=Provenance.DERIVED, origin=raw.origin + note, unit="m"),
        )
    select_headline(dims)
