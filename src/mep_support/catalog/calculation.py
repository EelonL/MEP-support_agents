"""Deterministic, traced engineering calculations that manufacturer evidence supports (Sprint 3.5).

Rules of this module:

* Every number has a unit; mixing dimensions raises. No LLM arithmetic.
* Every calculation returns inputs, steps (formula, operands, output) and a status. Missing evidence yields
  ``UNRESOLVED`` with the reason - never a default.
* ``TributaryLength`` (how much duct one support carries) and ``SupportMemberSpan`` (span of the rail between rods) and
  ``MepSupportSpacing`` (distance between consecutive supports along the run) are three different types. A rail span table
  is never used as spacing evidence, and a tributary length is never derived from an undocumented spacing: it is an
  explicit experimental input until a documented spacing exists.
* Nothing here selects supports, counts them or places them.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from ..domain import Domain
from .applicability import DuctDescriptor, MassLookupStatus, lookup_duct_mass
from .models import (
    EngineeringSource,
    ExtractionMethod,
    QuantityKind,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from .repository import CatalogRepository

# ------------------------------------------------------------------------------------------------ units
# dimension exponents (length, mass, time) and factor to SI
_UNITS: dict[str, tuple[tuple[int, int, int], float]] = {
    "m": ((1, 0, 0), 1.0), "mm": ((1, 0, 0), 1e-3),
    "kg": ((0, 1, 0), 1.0),
    "N": ((1, 1, -2), 1.0), "kN": ((1, 1, -2), 1e3),
    "kg/m": ((-1, 1, 0), 1.0),
    "N/kg": ((1, 0, -2), 1.0),  # force per mass (gravity conversion)
    "N/m": ((0, 1, -2), 1.0),
    "1": ((0, 0, 0), 1.0),
}


class UnitError(ValueError):
    pass


class Quantity(BaseModel):
    value: float
    unit: str

    def _dim(self):
        if self.unit not in _UNITS:
            raise UnitError(f"unknown unit {self.unit!r}")
        return _UNITS[self.unit]

    def si(self) -> float:
        return self.value * self._dim()[1]

    def to(self, unit: str) -> "Quantity":
        if unit not in _UNITS:
            raise UnitError(f"unknown unit {unit!r}")
        if _UNITS[unit][0] != self._dim()[0]:
            raise UnitError(f"cannot convert {self.unit} to {unit}: different dimensions")
        return Quantity(value=self.si() / _UNITS[unit][1], unit=unit)

    def __mul__(self, other: "Quantity") -> "Quantity":
        return _combine(self, other, 1)

    def __truediv__(self, other: "Quantity") -> "Quantity":
        return _combine(self, other, -1)


def _combine(a: Quantity, b: Quantity, sign: int) -> Quantity:
    dim = tuple(x + sign * y for x, y in zip(a._dim()[0], b._dim()[0]))
    v = a.si() * b.si() if sign == 1 else a.si() / b.si()
    for u, (d, f) in _UNITS.items():  # express in the first registered unit with that dimension and factor 1
        if d == dim and f == 1.0:
            return Quantity(value=v, unit=u)
    raise UnitError(f"no registered unit for dimension {dim}")


# ------------------------------------------------------------------------------------------------ typed lengths
class TributaryLength(BaseModel):
    """Duct length one support carries. Experimental input until a documented MEP_SUPPORT_SPACING exists."""

    value_mm: float
    basis: str  # "EXPERIMENTAL_INPUT" or "MEP_SUPPORT_SPACING:<rule_id>"
    reason: str

    @property
    def derived_from_spacing(self) -> bool:
        return self.basis.startswith("MEP_SUPPORT_SPACING:")


class SupportMemberSpan(BaseModel):
    """Span of a rail/trapeze between its own supports. NOT a distance along the duct."""

    value_mm: float
    reason: str


class MepSupportSpacing(BaseModel):
    """Distance between consecutive supports along the duct run (documented or externally supplied)."""

    value_mm: float
    rule_id: str


# ------------------------------------------------------------------------------------------------ trace models
class InputSourceKind(StrEnum):
    MANUFACTURER = "MANUFACTURER"
    MEP_MODEL = "MEP_MODEL"
    EXPERIMENTAL_INPUT = "EXPERIMENTAL_INPUT"  # explicit, non-manufacturer, supplied by the caller
    DERIVED = "DERIVED"  # output of an earlier step


class CalculationInput(BaseModel):
    name: str
    value: float
    unit: str
    source_kind: InputSourceKind
    source: EngineeringSource | None = None
    source_text: str | None = None  # MEP provenance / experimental reason
    verification: VerificationStatus | None = None


class CalculationStep(BaseModel):
    step_id: str
    description: str
    formula: str
    operands: dict[str, Quantity]
    output_name: str
    output: Quantity


class CalcStatus(StrEnum):
    COMPUTED = "COMPUTED"
    UNRESOLVED = "UNRESOLVED"  # evidence or input missing; reasons listed
    REJECTED = "REJECTED"  # the request itself is not allowed (e.g. unknown or unmapped load case); nothing was computed


class CalculationResult(BaseModel):
    status: CalcStatus
    value: float | None = None
    unit: str | None = None
    utilisation: float | None = None  # demand / capacity, when the calculation is a check
    passes: bool | None = None  # None = cannot be decided
    unresolved_reasons: list[str] = Field(default_factory=list)


class EngineeringCalculation(BaseModel):
    calc_id: str
    purpose: str
    scope_label: str = "EXPERIMENTAL - capability test; not a support design"
    inputs: list[CalculationInput] = Field(default_factory=list)
    steps: list[CalculationStep] = Field(default_factory=list)
    result: CalculationResult
    warnings: list[str] = Field(default_factory=list)


def _unresolved(calc_id, purpose, reasons, inputs=None, warnings=None) -> EngineeringCalculation:
    return EngineeringCalculation(calc_id=calc_id, purpose=purpose, inputs=inputs or [],
                                  result=CalculationResult(status=CalcStatus.UNRESOLVED, unresolved_reasons=reasons),
                                  warnings=warnings or [])


# ------------------------------------------------------------------------------------------------ spacing lookup
class SpacingLookup(BaseModel):
    quantity: QuantityKind = QuantityKind.MEP_SUPPORT_SPACING
    status: str  # DOCUMENTED | NOT_DOCUMENTED
    rule_id: str | None = None
    value_mm: float | None = None
    source: EngineeringSource | None = None
    not_used_as_spacing: list[str] = Field(default_factory=list)  # evidence that exists but is about SUPPORT_MEMBER_SPAN
    consequence: str = ""


def get_mep_support_spacing(repo: CatalogRepository) -> SpacingLookup:
    """Only rules of type MEP_SUPPORT_SPACING count. Rail span/capacity tables are listed as explicitly excluded."""
    documented = [r for r in repo.rules if r.rule_type == RuleType.MEP_SUPPORT_SPACING and r.status == RuleStatus.DOCUMENTED]
    excluded = [r.rule_id for r in repo.rules if r.quantity == QuantityKind.SUPPORT_MEMBER_SPAN]
    if documented:
        r = documented[0]
        v = r.unit and Quantity(value=r.value, unit=r.unit).to("mm").value
        return SpacingLookup(status="DOCUMENTED", rule_id=r.rule_id, value_mm=v, source=r.engineering_source,
                             not_used_as_spacing=excluded)
    gap = next((r for r in repo.rules if r.rule_type == RuleType.MEP_SUPPORT_SPACING), None)
    return SpacingLookup(
        status="NOT_DOCUMENTED", rule_id=gap.rule_id if gap else None, source=gap.engineering_source if gap else None,
        not_used_as_spacing=excluded,
        consequence="supports cannot be positioned along the duct from manufacturer evidence; tributary length must be an explicit "
                    "experimental input or come from an external standard (not activated)")


# ------------------------------------------------------------------------------------------------ calculations
def gravity_conversion(repo: CatalogRepository) -> CalculationInput:
    """The manufacturer's own conversion ('1 kg = 9.8 N', RapidStrut data sheet p.3), so loads are consistent with its tables."""
    t = next(r for r in repo.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table and "calculation_basis" in r.table)
    val = float(t.table["calculation_basis"]["kg_to_n"])
    src = t.engineering_source.model_copy(update={"page": 3, "table": "Calculation method", "quote": "1 kg = 9.8 N (Newton)"})
    return CalculationInput(name="force_per_mass", value=val, unit="N/kg", source_kind=InputSourceKind.MANUFACTURER, source=src,
                            verification=src.verification_status)


def duct_dead_load(repo: CatalogRepository, duct: DuctDescriptor, tributary: TributaryLength | None,
                   insulated: bool | None = None) -> list[EngineeringCalculation]:
    """F = m' x L_t x g, for the documented mass table. Without an insulation state both variants are returned (no choice made)."""
    cid = f"duct_dead_load:{duct.element_uid}"
    purpose = "Dead load of a duct length from the manufacturer's tabulated mass per metre"
    if tributary is None:
        return [_unresolved(cid, purpose, ["tributary_length missing: there is no documented MEP_SUPPORT_SPACING and none was supplied "
                                           "as an explicit experimental input"])]
    if not isinstance(tributary, TributaryLength):
        raise TypeError("tributary must be a TributaryLength (not a SupportMemberSpan or MepSupportSpacing)")
    if duct.domain != Domain.DUCT.value or duct.width_mm is None or duct.height_mm is None:
        return [_unresolved(cid, purpose, ["a rectangular duct size from the IFC is required for the mass table"])]
    ml = lookup_duct_mass(repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH), duct.width_mm.value, duct.height_mm.value)
    if ml.status != MassLookupStatus.EXACT:
        return [_unresolved(cid, purpose, [f"duct mass: {ml.status.value} ({ml.note or 'size unknown'}); the table is not interpolated"],
                            warnings=[f"nearest tabulated sizes (mm): {ml.documented_neighbours_mm}"] if ml.documented_neighbours_mm else [])]
    g = gravity_conversion(repo)
    out = []
    for mv in ml.values:
        if insulated is not None and (mv.variant == "insulated") != insulated:
            continue
        inp = [
            CalculationInput(name="duct_width", value=duct.width_mm.value, unit="mm", source_kind=InputSourceKind.MEP_MODEL,
                             source_text=f"{duct.width_mm.provenance.value}: {duct.width_mm.origin}"),
            CalculationInput(name="duct_height", value=duct.height_mm.value, unit="mm", source_kind=InputSourceKind.MEP_MODEL,
                             source_text=f"{duct.height_mm.provenance.value}: {duct.height_mm.origin}"),
            CalculationInput(name="mass_per_length", value=mv.kg_per_m, unit="kg/m", source_kind=InputSourceKind.MANUFACTURER,
                             source=mv.source, verification=mv.source.verification_status,
                             source_text=f"{mv.variant}, table cell B={mv.b_mm} H={mv.h_mm}"),
            CalculationInput(name="tributary_length", value=tributary.value_mm, unit="mm", source_kind=InputSourceKind.EXPERIMENTAL_INPUT
                             if not tributary.derived_from_spacing else InputSourceKind.DERIVED, source_text=f"{tributary.basis}: {tributary.reason}"),
            g,
        ]
        mass = Quantity(value=mv.kg_per_m, unit="kg/m") * Quantity(value=tributary.value_mm, unit="mm").to("m")
        mass = mass.to("kg")
        force = mass * Quantity(value=g.value, unit="N/kg")
        steps = [
            CalculationStep(step_id="1", description="mass of the tributary duct length", formula="m = mass_per_length x tributary_length",
                            operands={"mass_per_length": Quantity(value=mv.kg_per_m, unit="kg/m"),
                                      "tributary_length": Quantity(value=tributary.value_mm, unit="mm")},
                            output_name="duct_mass", output=mass),
            CalculationStep(step_id="2", description="weight with the manufacturer's kg-to-N conversion", formula="F = m x force_per_mass",
                            operands={"duct_mass": mass, "force_per_mass": Quantity(value=g.value, unit="N/kg")},
                            output_name="duct_dead_load", output=force.to("N")),
        ]
        out.append(EngineeringCalculation(
            calc_id=f"{cid}:{mv.variant}", purpose=purpose, inputs=inp, steps=steps,
            result=CalculationResult(status=CalcStatus.COMPUTED, value=force.to("N").value, unit="N"),
            warnings=(["tributary_length is an experimental input, not a support spacing"] if not tributary.derived_from_spacing else [])
            + ["mass table includes the manufacturer's estimate for flanges and bracing; accessories and contents excluded",
               "values are MACHINE_EXTRACTED and not human-verified"]))
    return out


def check_bracket(repo: CatalogRepository, product_id: str, load_n: float, brackets_sharing_load: int | None) -> EngineeringCalculation:
    cid = f"bracket_check:{product_id}"
    purpose = "Compare the load per bracket with the documented maximum allowed load Fa,z"
    p = repo.products.get(product_id)
    if p is None or p.max_allowed_load_n is None:
        return _unresolved(cid, purpose, [f"no documented Fa,z for article {product_id}"])
    if brackets_sharing_load is None or brackets_sharing_load < 1:
        return _unresolved(cid, purpose, ["number of brackets sharing the load is not documented for this family and was not supplied "
                                          "as an explicit experimental input"])
    fa = p.max_allowed_load_n
    per = Quantity(value=load_n, unit="N") / Quantity(value=float(brackets_sharing_load), unit="1")
    util = per.si() / Quantity(value=fa.value, unit=fa.unit or "N").si()
    inp = [CalculationInput(name="applied_load", value=load_n, unit="N", source_kind=InputSourceKind.DERIVED, source_text="from a preceding calculation"),
           CalculationInput(name="brackets_sharing_load", value=float(brackets_sharing_load), unit="1",
                            source_kind=InputSourceKind.EXPERIMENTAL_INPUT, source_text="explicit experimental input; not documented"),
           CalculationInput(name="max_allowed_load_fa_z", value=fa.value, unit=fa.unit or "N", source_kind=InputSourceKind.MANUFACTURER,
                            source=fa.source, verification=fa.source.verification_status)]
    steps = [CalculationStep(step_id="1", description="load per bracket", formula="F_b = F / n",
                             operands={"F": Quantity(value=load_n, unit="N"), "n": Quantity(value=float(brackets_sharing_load), unit="1")},
                             output_name="load_per_bracket", output=per.to("N")),
             CalculationStep(step_id="2", description="utilisation", formula="u = F_b / Fa,z",
                             operands={"F_b": per.to("N"), "Fa,z": Quantity(value=fa.value, unit="N")},
                             output_name="utilisation", output=Quantity(value=util, unit="1"))]
    return EngineeringCalculation(
        calc_id=cid, purpose=purpose, inputs=inp, steps=steps,
        result=CalculationResult(status=CalcStatus.COMPUTED, value=per.to("N").value, unit="N", utilisation=util, passes=util <= 1.0),
        warnings=["Fa,z load case, safety factor and test basis are not defined in the datasheet",
                  "bracket mass is not documented and is not included"])


def check_channel(repo: CatalogRepository, table_column: str, load_case: str, span: SupportMemberSpan, load_n: float,
                  include_self_weight: bool = True, lookup: str = "EXACT") -> EngineeringCalculation:
    """Capacity of a RapidStrut channel at a SUPPORT_MEMBER_SPAN. ``span`` must be a SupportMemberSpan (type-enforced)."""
    if not isinstance(span, SupportMemberSpan):
        raise TypeError("span must be a SupportMemberSpan; a duct support spacing is a different quantity")
    cid = f"channel_check:{table_column}:{load_case}:{span.value_mm:g}"
    purpose = "Compare the load on a RapidStrut channel with its documented allowed load at the given channel span"
    rule = next((r for r in repo.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table
                 and r.table.get("load_case") == load_case), None)
    if rule is None:
        return _unresolved(cid, purpose, [f"no documented channel load table for load case {load_case}"])
    cells = {(c["profile"], c["span_mm"]): c["allowed_load_n"] for c in rule.table["cells"]}
    spans = sorted({s for (_, s) in cells})
    lookup_span, note = span.value_mm, None
    if span.value_mm not in spans:
        if lookup == "EXACT":
            return _unresolved(cid, purpose, [f"span {span.value_mm:g} mm is not a tabulated span; the table is not interpolated "
                                              f"(tabulated every 200 mm, 200..6000)"])
        nxt = next((s for s in spans if s >= span.value_mm), None)
        if nxt is None:
            return _unresolved(cid, purpose, ["span exceeds the table"])
        lookup_span = nxt
        note = (f"CONSERVATIVE_NEXT_LARGER_SPAN: used the {nxt} mm column for a {span.value_mm:g} mm span. This is an engineering "
                "argument (allowed load does not increase with span), not a manufacturer statement.")
    if (table_column, lookup_span) not in cells:
        return _unresolved(cid, purpose, [f"profile {table_column} is not in the table"])
    cap = cells[(table_column, lookup_span)]
    inputs = [
        CalculationInput(name="channel_span", value=span.value_mm, unit="mm", source_kind=InputSourceKind.EXPERIMENTAL_INPUT, source_text=span.reason),
        CalculationInput(name="applied_load", value=load_n, unit="N", source_kind=InputSourceKind.DERIVED, source_text="from a preceding calculation"),
        CalculationInput(name="allowed_load", value=cap if cap is not None else float("nan"), unit="N", source_kind=InputSourceKind.MANUFACTURER,
                         source=rule.engineering_source, verification=rule.engineering_source.verification_status,
                         source_text=f"{load_case}, profile {table_column}, span {lookup_span} mm" + (f"; {note}" if note else "")),
    ]
    warns = ["capacity is for the channel only: rod, slide nut/connection and anchor capacity are separate and not covered",
             "the manufacturer does not say which load idealisation represents a duct on a trapeze; the caller chose " + load_case,
             "values are MACHINE_EXTRACTED and not human-verified; older 12/2018 edition gives ~23% lower values (see edition conflict)"]
    if note:
        warns.append(note)
    if cap is None:
        return EngineeringCalculation(calc_id=cid, purpose=purpose, inputs=inputs, warnings=warns,
                                      result=CalculationResult(status=CalcStatus.COMPUTED, passes=False, unit="N",
                                                               unresolved_reasons=["the manufacturer marks this span as not safely loadable"]))
    steps, demand = [], Quantity(value=load_n, unit="N")
    if include_self_weight:
        col = next((c for c in repo.components.values() if c.properties.get("load_table_column") and c.properties["load_table_column"].value == table_column), None)
        if col is None or "mass_per_length" not in col.properties:
            return _unresolved(cid, purpose, [f"channel mass per metre for {table_column} not available"], inputs, warns)
        w = col.properties["mass_per_length"]
        g = gravity_conversion(repo)
        sw = (Quantity(value=w.value, unit="kg/m") * Quantity(value=span.value_mm, unit="mm").to("m")).to("kg") * Quantity(value=g.value, unit="N/kg")
        inputs.append(CalculationInput(name="channel_mass_per_length", value=w.value, unit="kg/m", source_kind=InputSourceKind.MANUFACTURER,
                                       source=w.source, verification=w.source.verification_status, source_text=f"article {col.component_id}"))
        inputs.append(g)
        steps.append(CalculationStep(step_id="1", description="channel self-weight over its span", formula="F_sw = mass_per_length x span x force_per_mass",
                                     operands={"mass_per_length": Quantity(value=w.value, unit="kg/m"), "span": Quantity(value=span.value_mm, unit="mm"),
                                               "force_per_mass": Quantity(value=g.value, unit="N/kg")}, output_name="self_weight", output=sw.to("N")))
        demand = Quantity(value=load_n + sw.to("N").value, unit="N")
    util = demand.si() / cap
    steps.append(CalculationStep(step_id=str(len(steps) + 1), description="utilisation against the documented allowed load",
                                 formula="u = (F + F_sw) / allowed_load", operands={"demand": demand, "allowed_load": Quantity(value=cap, unit="N")},
                                 output_name="utilisation", output=Quantity(value=util, unit="1")))
    return EngineeringCalculation(calc_id=cid, purpose=purpose, inputs=inputs, steps=steps, warnings=warns,
                                  result=CalculationResult(status=CalcStatus.COMPUTED, value=demand.si(), unit="N", utilisation=util, passes=util <= 1.0))


def check_rod(repo: CatalogRepository, rod_id: str, load_n: float) -> EngineeringCalculation:
    """There is no manufacturer capacity for the rods in the acquired documents, so this can only report that."""
    c = repo.components.get(rod_id)
    cap = None if c is None else c.properties.get("max_allowed_load")
    if cap is None:
        return _unresolved(f"rod_check:{rod_id}", "Check the threaded rod against a documented capacity",
                           ["no documented load capacity for the threaded rod (only thread size and strength class 4.8 are stated); a "
                            "capacity derived from DIN 976-1/strength class would be an external-standard value and is not used"])
    raise NotImplementedError("rod capacity exists in the data but no rule for using it is defined yet")


def check_connection(repo: CatalogRepository, component_id: str, load_n: float) -> EngineeringCalculation:
    return _unresolved(f"connection_check:{component_id}", "Check the rod-to-channel connection (slide nut / hanger) against its safe load",
                       ["the RapidStrut data sheet requires the slide nut safe load to be respected but the acquired documents do not "
                        "print a value for it"])
