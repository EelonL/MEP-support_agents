"""Product geometry resolver with an explicit, recorded priority.

Priority (highest first): MANUFACTURER_IFC > MANUFACTURER_BIM_CAD > PARAMETRIC_GENERATED > SIMPLIFIED_PROXY.

Every candidate source is assessed and the reason it was or was not used is recorded in
``GeometryResolution.assessments``. A lower source is only chosen when every higher one is unavailable, and the log says
why. Shapes are deterministic functions of cited parameters - nothing here accepts free-form coordinates.

Importers: none are implemented, deliberately. For the Walraven rectangular-duct bracket family no manufacturer IFC/STEP
file could be obtained (see data/manufacturers/walraven/manifest.json), so there is no real file to justify one. If a file
is present in ``geometry/`` the resolver reports it and states that no importer exists for the format.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field

from .models import (
    EngineeringSource,
    ExtractionMethod,
    GEOMETRY_PRIORITY,
    GeometryParameter,
    GeometrySource,
    GeometrySourceType,
    ProductComponent,
    ProductGeometry,
    VerificationStatus,
)

GENERATOR_VERSION = "mep_support.catalog.geometry/1"
PROXY_LABEL = "SIMPLIFIED PROXY - NOT MANUFACTURING GEOMETRY"


class SourceAssessment(BaseModel):
    source_type: GeometrySourceType
    available: bool
    reason: str
    missing_parameters: list[str] = Field(default_factory=list)


class GeometryResolution(BaseModel):
    component_id: str
    chosen: ProductGeometry | None
    chosen_source: GeometrySourceType | None
    assessments: list[SourceAssessment]
    decision_log: list[str]


class CallerParameter(BaseModel):
    """A design choice (e.g. cut length) supplied by the caller - explicitly NOT manufacturer data."""

    name: str
    value: float
    unit: str = "mm"
    reason: str


# ------------------------------------------------------------------------------------------------ meshes
def _box(sx: float, sy: float, sz: float) -> tuple[np.ndarray, np.ndarray]:
    x, y, z = sx / 2, sy / 2, sz / 2
    v = np.array([[sx_, sy_, sz_] for sx_ in (-x, x) for sy_ in (-y, y) for sz_ in (-z, z)], float)
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return v, f


def _cylinder_cadquery(diameter: float, length: float) -> tuple[np.ndarray, np.ndarray]:
    import cadquery as cq

    solid = cq.Workplane("XY").circle(diameter / 2.0).extrude(length).val()
    verts, tris = solid.tessellate(0.05)
    return np.array([[p.x, p.y, p.z] for p in verts], float), np.array(tris, int)


def cadquery_available() -> tuple[bool, str]:
    try:
        import cadquery  # noqa: F401

        return True, "CadQuery importable"
    except Exception as exc:  # DLL blocked, not installed, ...
        return False, f"CadQuery not importable ({type(exc).__name__})"


# ------------------------------------------------------------------------------------------------ resolver
class GeometryResolver:
    """Resolve geometry for one component.

    ``geometry_dir`` holds manufacturer files named ``<component_id>.<ext>`` (none exist for Walraven today).
    """

    IMPORTABLE: dict[GeometrySourceType, tuple[str, ...]] = {
        GeometrySourceType.MANUFACTURER_IFC: (".ifc",),
        GeometrySourceType.MANUFACTURER_BIM_CAD: (".stp", ".step", ".dxf", ".dwg", ".rfa"),
    }
    IMPLEMENTED_IMPORTERS: tuple[str, ...] = ()  # none: see module docstring

    def __init__(self, geometry_dir: Path | str | None):
        self.geometry_dir = Path(geometry_dir) if geometry_dir else None

    # -- tiers 1 and 2 --------------------------------------------------------------------------
    def _manufacturer_file(self, comp: ProductComponent, tier: GeometrySourceType) -> SourceAssessment:
        exts = self.IMPORTABLE[tier]
        found = []
        if self.geometry_dir and self.geometry_dir.exists():
            found = [p for p in self.geometry_dir.glob(f"{comp.component_id}*") if p.suffix.lower() in exts]
        if not found:
            return SourceAssessment(source_type=tier, available=False,
                                    reason=f"no {'/'.join(exts)} file for article {comp.component_id} in the geometry directory")
        usable = [p for p in found if p.suffix.lower() in self.IMPLEMENTED_IMPORTERS]
        if not usable:
            return SourceAssessment(source_type=tier, available=False,
                                    reason=f"file {found[0].name} present but no importer is implemented for {found[0].suffix} "
                                           "(importers are only built for formats with real source material)")
        return SourceAssessment(source_type=tier, available=True, reason=f"importable file {usable[0].name}")

    # -- tier 3 -----------------------------------------------------------------------------------
    @staticmethod
    def _parametric_recipe(comp: ProductComponent, caller: dict[str, CallerParameter]):
        """Return (assessment_without_type, parameters, builder) for components with a defined recipe."""
        if comp.kind == "THREADED_ROD":
            needed = {"rod_diameter": comp.geometry_dimensions.get("rod_diameter")}
            length = caller.get("length")
            missing = [k for k, v in needed.items() if v is None]
            usable_status = lambda g: g is not None and g.source.verification_status != VerificationStatus.UNKNOWN  # noqa: E731
            missing += [k for k, v in needed.items() if v is not None and not usable_status(v)]
            if length is None:
                missing.append("length (caller-supplied cut length; stock length is only an upper bound)")
            return missing, needed, length
        return None, {}, None  # no recipe: the documented dimensions cannot reconstruct this component

    def _parametric(self, comp, caller) -> tuple[SourceAssessment, dict, object]:
        miss, params, length = self._parametric_recipe(comp, caller)
        t = GeometrySourceType.PARAMETRIC_GENERATED
        if miss is None:
            return SourceAssessment(source_type=t, available=False, missing_parameters=["profile / body dimensions"],
                reason=f"no parametric recipe for {comp.kind}: the documented dimensions ({sorted(comp.geometry_dimensions) or 'none'}) "
                       "do not define the shape, and nothing is guessed"), {}, None
        if miss:
            return SourceAssessment(source_type=t, available=False, missing_parameters=miss,
                reason="insufficient documented parameters for reconstruction"), {}, None
        ok, why = cadquery_available()
        if not ok:
            return SourceAssessment(source_type=t, available=False, reason=why), {}, None
        return SourceAssessment(source_type=t, available=True,
                                reason="all recipe parameters documented (rod diameter from the M10 designation) + caller length"), params, length

    # -- tier 4 -------------------------------------------------------------------------------------
    @staticmethod
    def _proxy_params(comp: ProductComponent, caller) -> tuple[SourceAssessment, dict]:
        t = GeometrySourceType.SIMPLIFIED_PROXY
        d = comp.geometry_dimensions
        if comp.kind == "BRACKET":
            need = ["envelope_height", "envelope_width", "envelope_depth"]
            have = {"height": d.get("height"), "width": d.get("width"), "depth": d.get("depth")}
            if all(have.values()):
                return SourceAssessment(source_type=t, available=True,
                    reason="overall envelope dimensions documented (secondary, unverified source)"), have
            return SourceAssessment(source_type=t, available=False, missing_parameters=need,
                                    reason="envelope dimensions not documented"), {}
        if comp.kind == "RAIL" and "section_width" in d:  # RapidStrut channel: B x H x s documented as separate numbers
            if caller.get("length") is None:
                return SourceAssessment(source_type=t, available=False, missing_parameters=["length"],
                                        reason="channel length is a design choice and was not supplied"), {}
            return SourceAssessment(source_type=t, available=True,
                                    reason="overall section B x H documented; lip/flange geometry is not -> bounding box only"), {}
        if comp.kind == "RAIL":
            nums = comp.properties.get("section_as_printed_mm")
            length = caller.get("length")
            if nums is None or length is None:
                return SourceAssessment(source_type=t, available=False,
                    missing_parameters=[x for x, m in (("section", nums is None), ("length", length is None)) if m],
                    reason="rail section or caller length missing"), {}
            return SourceAssessment(source_type=t, available=True,
                reason="section numbers printed but axis labels and lip geometry not documented -> bounding box only"), {}
        if comp.kind == "THREADED_ROD":
            missing = [n for n, ok in (("rod_diameter", "rod_diameter" in d), ("length", "length" in caller)) if not ok]
            if missing:
                return SourceAssessment(source_type=t, available=False, missing_parameters=missing,
                                        reason="rod envelope needs a diameter and a caller-supplied length"), {}
            return SourceAssessment(source_type=t, available=True, reason="cylinder envelope"), {}
        return SourceAssessment(source_type=t, available=False, reason=f"no proxy rule for {comp.kind}"), {}

    # -- main ------------------------------------------------------------------------------------------
    def resolve(self, comp: ProductComponent, caller_params: list[CallerParameter] | None = None) -> GeometryResolution:
        caller = {p.name: p for p in (caller_params or [])}
        log: list[str] = []
        assess: list[SourceAssessment] = []
        chosen: ProductGeometry | None = None
        chosen_type: GeometrySourceType | None = None

        for tier in GEOMETRY_PRIORITY:
            if tier in self.IMPORTABLE:
                a = self._manufacturer_file(comp, tier)
                payload = None
            elif tier == GeometrySourceType.PARAMETRIC_GENERATED:
                a, params, length = self._parametric(comp, caller)
                payload = (params, length)
            else:
                a, params = self._proxy_params(comp, caller)
                payload = params
            assess.append(a)
            if chosen is not None:
                continue
            if not a.available:
                log.append(f"{tier.value} not used: {a.reason}")
                continue
            if tier in self.IMPORTABLE:  # unreachable until an importer exists
                raise NotImplementedError("manufacturer-file import is not implemented")
            chosen = (self._build_parametric(comp, *payload, caller) if tier == GeometrySourceType.PARAMETRIC_GENERATED
                      else self._build_proxy(comp, payload, caller))
            chosen_type = tier
            log.append(f"{tier.value} used: {a.reason}")
            if tier != GEOMETRY_PRIORITY[0]:
                log.append("higher-priority sources were unavailable (see assessments)")
        return GeometryResolution(component_id=comp.component_id, chosen=chosen, chosen_source=chosen_type,
                                  assessments=assess, decision_log=log)

    # -- builders ------------------------------------------------------------------------------------------
    @staticmethod
    def _caller_src(c: CallerParameter) -> EngineeringSource:
        # A caller choice is not manufacturer data; it is recorded as such through the ASSUMPTION type.
        from .models import EngineeringSourceType

        return EngineeringSource(type=EngineeringSourceType.ASSUMPTION, manufacturer_id="caller", document_id="caller",
                                 locator=c.reason, extraction_method=ExtractionMethod.MANUAL_ENTRY,
                                 verification_status=VerificationStatus.UNKNOWN)

    def _build_parametric(self, comp, params, length, caller) -> ProductGeometry:
        d = params["rod_diameter"]
        L = length.value
        v, f = _cylinder_cadquery(d.value, L)
        v = v - np.array([0, 0, L / 2])  # centre on the origin
        gp = {"rod_diameter": d, "length": GeometryParameter(name="length", value=L, unit="mm", source=self._caller_src(length))}
        src = GeometrySource(
            type=GeometrySourceType.PARAMETRIC_GENERATED, generator=f"{GENERATOR_VERSION} cadquery cylinder",
            parameter_sources={k: p.source for k, p in gp.items()}, non_manufacturing=False,
            notes="Plain cylinder at the nominal thread diameter; the thread form is not modelled. Length is a design choice.")
        return ProductGeometry(product_id=comp.component_id, component_id=comp.component_id, geometry_source=src, parameters=gp,
                               vertices_mm=[tuple(map(float, r)) for r in v], faces=[tuple(map(int, r)) for r in f],
                               key_dimensions_mm={"diameter": d.value, "length": L},
                               label="PARAMETRIC (cylinder at nominal diameter, thread not modelled)")

    def _build_proxy(self, comp, params, caller) -> ProductGeometry:
        notes = "Bounding envelope for spatial analysis only."
        if comp.kind == "BRACKET":
            gp = {f"envelope_{k}": p for k, p in params.items()}
            sx, sy, sz = params["width"].value, params["depth"].value, params["height"].value
            dims = {"height": sz, "width": sx, "depth": sy}
            status = {p.source.verification_status for p in params.values()}
            notes += (" Envelope dimensions come only from a web-search summary of a manufacturer page that could not be "
                      "fetched; unverified." if VerificationStatus.UNKNOWN in status else "")
        elif comp.kind == "RAIL" and "section_width" in comp.geometry_dimensions:
            L = caller["length"]
            sw, sh = comp.geometry_dimensions["section_width"], comp.geometry_dimensions["section_height"]
            gp = {"section_width": sw, "section_height": sh, "wall_thickness": comp.geometry_dimensions["wall_thickness"],
                  "length": GeometryParameter(name="length", value=L.value, source=self._caller_src(L))}
            sx, sy, sz = sw.value, sh.value, L.value
            dims = {"section_width": sw.value, "section_height": sh.value, "length": L.value}
            notes += " Solid box of the overall section; the C-profile lip/flange geometry and perforation are not documented."
        elif comp.kind == "RAIL":
            a, b, t = [float(x.replace(",", ".")) for x in str(comp.properties["section_as_printed_mm"].value).split(" x ")]
            L = caller["length"]
            gp = {"section_a": GeometryParameter(name="section_a", value=a, source=comp.properties["section_as_printed_mm"].source),
                  "section_b": GeometryParameter(name="section_b", value=b, source=comp.properties["section_as_printed_mm"].source),
                  "length": GeometryParameter(name="length", value=L.value, source=self._caller_src(L))}
            sx, sy, sz = a, b, L.value
            dims = {"section_a": a, "section_b": b, "length": L.value}
            notes += " Which printed number is width/height is not documented; wall thickness and lip geometry are ignored."
        else:  # rod envelope
            d = comp.geometry_dimensions.get("rod_diameter")
            L = caller.get("length")
            if d is None or L is None:
                raise ValueError("rod proxy needs rod_diameter and length")
            gp = {"rod_diameter": d, "length": GeometryParameter(name="length", value=L.value, source=self._caller_src(L))}
            sx = sy = d.value
            sz = L.value
            dims = {"diameter": d.value, "length": L.value}
        v, f = _box(sx, sy, sz)
        src = GeometrySource(type=GeometrySourceType.SIMPLIFIED_PROXY, generator=f"{GENERATOR_VERSION} box",
                             parameter_sources={k: p.source for k, p in gp.items()}, non_manufacturing=True, notes=notes)
        return ProductGeometry(product_id=comp.component_id, component_id=comp.component_id, geometry_source=src, parameters=gp,
                               vertices_mm=[tuple(map(float, r)) for r in v], faces=[tuple(map(int, r)) for r in f],
                               key_dimensions_mm=dims, label=PROXY_LABEL)
