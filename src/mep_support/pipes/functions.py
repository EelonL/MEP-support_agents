"""Load-based support function model (Sprint 5.5, section 17A-C).

Support design does NOT start from 'diameter -> clamp'. It starts from what the transported service does to the pipe:

  ServiceClassification -> LoadCaseSet (each case APPLICABLE / NOT_APPLICABLE / UNRESOLVED, with evidence)
                        -> RequiredSupportFunction (per design region, with its own rule chain)
                        -> BraceRequirement / BraceCandidate where lateral, axial or dynamic restraint cannot be excluded
                        -> product assemblies able to provide each function -> geometry -> documented capacities.

A load that cannot be calculated stays UNRESOLVED_LOAD_CASE. The absence of a calculated water-hammer (or thermal, thrust, ...) load is never read as zero.
Gravity supports and restraints are separate design objects with separate rule chains.
"""

from __future__ import annotations

import math
from enum import StrEnum

from pydantic import BaseModel, Field

from .model import PipeOrientation, PipeRegionKind, PipeRun, PipeSupportDesignRegion

STANDARD_GRAVITY = 9.80665
STEEL_DENSITY_KG_M3 = 7850.0  # assumed: no project source states a material density
WATER_DENSITY_KG_M3 = 1000.0  # assumed: the PSK tables use 1000 kg/m3 for liquid contents; the operating temperature is unknown


# ------------------------------------------------------------------------------------------------ service classification
class Medium(StrEnum):
    AIR = "AIR"
    WATER = "WATER"
    OTHER_LIQUID = "OTHER_LIQUID"
    GAS = "GAS"
    STEAM = "STEAM"
    UNKNOWN = "UNKNOWN"


class PressureRegime(StrEnum):
    PRESSURISED = "PRESSURISED"
    GRAVITY_OR_ATMOSPHERIC = "GRAVITY_OR_ATMOSPHERIC"
    UNKNOWN = "UNKNOWN"


class ThermalRegime(StrEnum):
    HEATED = "HEATED"
    AMBIENT = "AMBIENT"
    UNKNOWN = "UNKNOWN"


class ServiceClassification(BaseModel):
    medium: Medium
    pressure_regime: PressureRegime
    thermal_regime: ThermalRegime
    system_type: str | None
    system_name: str | None
    basis: str
    confidence: str  # LOW | MEDIUM | HIGH
    inferred: bool = True  # the IFC states a Revit system type, never the medium itself
    evidence_class: str = "DERIVED_VALUE"
    note: str = "inferred from the Revit system type string; the IFC does not state the medium, pressure or temperature"


_SERVICE_TABLE = [
    ("hydronic", Medium.WATER, PressureRegime.PRESSURISED, ThermalRegime.UNKNOWN, "MEDIUM", "a hydronic loop carries a water-based heat-carrier (glycol mixtures are possible); temperature not stated"),
    ("domestic hot", Medium.WATER, PressureRegime.PRESSURISED, ThermalRegime.HEATED, "HIGH", "domestic hot water"),
    ("domestic cold", Medium.WATER, PressureRegime.PRESSURISED, ThermalRegime.AMBIENT, "HIGH", "domestic cold water"),
    ("fire protection wet", Medium.WATER, PressureRegime.PRESSURISED, ThermalRegime.AMBIENT, "HIGH", "wet fire-protection (sprinkler) pipework is water-filled and pressurised"),
    ("fire protection dry", Medium.GAS, PressureRegime.PRESSURISED, ThermalRegime.AMBIENT, "LOW", "dry fire-protection pipework is gas-filled (air/nitrogen) - inferred"),
    ("sanitary", Medium.OTHER_LIQUID, PressureRegime.GRAVITY_OR_ATMOSPHERIC, ThermalRegime.UNKNOWN, "MEDIUM", "sanitary drainage: waste water, partly filled gravity flow"),
    ("storm", Medium.WATER, PressureRegime.GRAVITY_OR_ATMOSPHERIC, ThermalRegime.AMBIENT, "MEDIUM", "storm drainage: rain water, partly filled gravity flow"),
    ("vent", Medium.AIR, PressureRegime.GRAVITY_OR_ATMOSPHERIC, ThermalRegime.AMBIENT, "MEDIUM", "plumbing vent: air at atmospheric pressure"),
]


def classify_service(system_type: str | None, system_name: str | None = None) -> ServiceClassification:
    t = (system_type or "").lower()
    for key, med, pr, th, conf, why in _SERVICE_TABLE:
        if key in t:
            return ServiceClassification(medium=med, pressure_regime=pr, thermal_regime=th, system_type=system_type, system_name=system_name, basis=f"system type '{system_type}': {why}", confidence=conf)
    return ServiceClassification(medium=Medium.UNKNOWN, pressure_regime=PressureRegime.UNKNOWN, thermal_regime=ThermalRegime.UNKNOWN, system_type=system_type, system_name=system_name,
                                 basis=f"system type '{system_type}' is not mapped to a medium; the medium is UNKNOWN and every load case that depends on it stays unresolved", confidence="LOW")


# ------------------------------------------------------------------------------------------------ load cases
class LoadCaseKind(StrEnum):
    PIPE_SELF_WEIGHT = "PIPE_SELF_WEIGHT"
    INSULATION_WEIGHT = "INSULATION_WEIGHT"
    CONTENT_WEIGHT = "CONTENT_WEIGHT"
    COMPONENT_WEIGHT = "COMPONENT_WEIGHT"
    PRESSURE_THRUST = "PRESSURE_THRUST"
    PRESSURE_TRANSIENT = "PRESSURE_TRANSIENT"
    WATER_HAMMER = "WATER_HAMMER"
    THERMAL_ACTION = "THERMAL_ACTION"
    OTHER_STATIC_ACTION = "OTHER_STATIC_ACTION"
    OTHER_DYNAMIC_ACTION = "OTHER_DYNAMIC_ACTION"


class LoadCaseStatus(StrEnum):
    APPLICABLE = "APPLICABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNRESOLVED = "UNRESOLVED"


class LoadCaseEvaluation(BaseModel):
    kind: LoadCaseKind
    status: LoadCaseStatus
    basis: str
    evidence_class: str  # DERIVED_VALUE | EXPERIMENTAL_ASSUMPTION | NO_EVIDENCE | UNVERIFIED_SOURCE_DATA ...
    inputs: dict = Field(default_factory=dict)
    missing_inputs: list[str] = Field(default_factory=list)
    line_load_n_per_m: float | None = None  # a number only when inputs and a deterministic method exist
    method: str | None = None
    unresolved_load_case: bool = False  # True: UNRESOLVED_LOAD_CASE, propagated into the readiness


class LoadCaseSet(BaseModel):
    cases: list[LoadCaseEvaluation]

    def get(self, kind: LoadCaseKind) -> LoadCaseEvaluation:
        return next(c for c in self.cases if c.kind == kind)

    def unresolved(self) -> list[LoadCaseEvaluation]:
        return [c for c in self.cases if c.status == LoadCaseStatus.UNRESOLVED]

    def gravity_line_load(self) -> tuple[float | None, list[str]]:
        """Sum of the APPLICABLE gravity cases and the list of gravity cases that are unresolved (so the sum is a LOWER bound when the list is not empty)."""
        total, open_ = 0.0, []
        for k in (LoadCaseKind.PIPE_SELF_WEIGHT, LoadCaseKind.INSULATION_WEIGHT, LoadCaseKind.CONTENT_WEIGHT, LoadCaseKind.COMPONENT_WEIGHT):
            c = self.get(k)
            if c.status == LoadCaseStatus.UNRESOLVED:
                open_.append(k.value)
            elif c.status == LoadCaseStatus.APPLICABLE and c.line_load_n_per_m is not None:
                total += c.line_load_n_per_m
        return (total if (self.get(LoadCaseKind.PIPE_SELF_WEIGHT).line_load_n_per_m is not None) else None), open_


def evaluate_load_cases(run: PipeRun, service: ServiceClassification, od_mm: float | None, id_mm: float | None, steel_density: float = STEEL_DENSITY_KG_M3, water_density: float = WATER_DENSITY_KG_M3,
                        has_components: bool | None = None, water_hammer=None) -> LoadCaseSet:
    K, S = LoadCaseKind, LoadCaseStatus
    cases: list[LoadCaseEvaluation] = []
    fittings = len(run.base.fittings)
    comp_present = has_components if has_components is not None else fittings > 0

    # --- pipe self-weight
    mat = (run.material or "").lower()
    if od_mm is None or id_mm is None or "steel" not in mat:
        miss = [m for m, ok in (("outside diameter", od_mm is not None), ("inside diameter / wall thickness", id_mm is not None), ("steel material", "steel" in mat)) if not ok]
        cases.append(LoadCaseEvaluation(kind=K.PIPE_SELF_WEIGHT, status=S.UNRESOLVED, basis="a deterministic self-weight needs OD, wall thickness and a material density", evidence_class="NO_EVIDENCE", missing_inputs=miss, unresolved_load_case=True))
    else:
        a = math.pi / 4 * ((od_mm / 1000) ** 2 - (id_mm / 1000) ** 2)
        q = a * steel_density * STANDARD_GRAVITY
        cases.append(LoadCaseEvaluation(kind=K.PIPE_SELF_WEIGHT, status=S.APPLICABLE, basis="steel pipe wall: A = pi/4 (OD^2 - ID^2), q = A x rho x g", evidence_class="EXPERIMENTAL_ASSUMPTION",
                                        inputs={"od_mm": od_mm, "id_mm": id_mm, "steel_density_kg_m3": steel_density, "density_source": "assumed (no project source states a density)", "wall_mm": round((od_mm - id_mm) / 2, 3)},
                                        line_load_n_per_m=round(q, 3), method="q = pi/4 (OD^2 - ID^2) x rho x g (OD and ID from the IFC, density assumed)"))
    # --- insulation
    if run.insulation_state == "UNINSULATED":
        cases.append(LoadCaseEvaluation(kind=K.INSULATION_WEIGHT, status=S.NOT_APPLICABLE, basis="the IFC states Insulation Thickness = 0 (a real installation may differ)", evidence_class="DERIVED_VALUE"))
    else:
        cases.append(LoadCaseEvaluation(kind=K.INSULATION_WEIGHT, status=S.UNRESOLVED, basis="insulation thickness, density and cladding are unknown", evidence_class="NO_EVIDENCE",
                                        missing_inputs=["insulation thickness (unit not declared)", "insulation density", "cladding mass"], unresolved_load_case=True))
    # --- contents
    if service.medium == Medium.WATER and id_mm is not None:
        q = math.pi / 4 * (id_mm / 1000) ** 2 * water_density * STANDARD_GRAVITY
        full = service.pressure_regime == PressureRegime.PRESSURISED
        cases.append(LoadCaseEvaluation(kind=K.CONTENT_WEIGHT, status=S.APPLICABLE, basis=f"water-filled pipe ({service.basis}); {'full pipe' if full else 'gravity pipe: a full pipe is a conservative upper bound'}", evidence_class="EXPERIMENTAL_ASSUMPTION",
                                        inputs={"id_mm": id_mm, "water_density_kg_m3": water_density, "density_source": "assumed 1000 kg/m3; the operating temperature and any glycol content are unknown"}, line_load_n_per_m=round(q, 3),
                                        method="q = pi/4 ID^2 x rho x g, full pipe"))
    elif service.medium in (Medium.AIR, Medium.GAS):
        cases.append(LoadCaseEvaluation(kind=K.CONTENT_WEIGHT, status=S.NOT_APPLICABLE, basis="gas/air content weight is neglected (the PSK tables use 0 kg/m3 for gas); liquid load cases are NOT applied to this service", evidence_class="DERIVED_VALUE"))
    else:
        cases.append(LoadCaseEvaluation(kind=K.CONTENT_WEIGHT, status=S.UNRESOLVED, basis=f"medium {service.medium.value}: the content density and filling are unknown", evidence_class="NO_EVIDENCE", missing_inputs=["transported medium", "fluid density", "filling level"],
                                        unresolved_load_case=True))
    # --- components
    if comp_present:
        cases.append(LoadCaseEvaluation(kind=K.COMPONENT_WEIGHT, status=S.UNRESOLVED, basis=f"{fittings} fitting(s) in the run (elbows/tees/valves); no component masses are available in the model or the evidence base", evidence_class="NO_EVIDENCE",
                                        missing_inputs=["fitting and component masses"], unresolved_load_case=True))
    else:
        cases.append(LoadCaseEvaluation(kind=K.COMPONENT_WEIGHT, status=S.NOT_APPLICABLE, basis="no fittings or components in the run", evidence_class="DERIVED_VALUE"))
    # --- pressure actions
    pressurised = service.pressure_regime == PressureRegime.PRESSURISED
    liquid = service.medium in (Medium.WATER, Medium.OTHER_LIQUID)
    bends = sum(1 for e in run.base.fittings if e.kind.value in ("ELBOW", "TEE", "TRANSITION"))
    if service.pressure_regime == PressureRegime.GRAVITY_OR_ATMOSPHERIC:
        for kind in (K.PRESSURE_THRUST, K.PRESSURE_TRANSIENT, K.WATER_HAMMER):
            cases.append(LoadCaseEvaluation(kind=kind, status=S.NOT_APPLICABLE, basis=f"{service.basis}: gravity/atmospheric service (inferred, confidence {service.confidence})", evidence_class="DERIVED_VALUE"))
    else:
        cases.append(LoadCaseEvaluation(kind=K.PRESSURE_THRUST, status=S.UNRESOLVED if (pressurised or service.pressure_regime == PressureRegime.UNKNOWN) else S.NOT_APPLICABLE,
                                        basis=f"unbalanced pressure thrust acts at {bends} bend/branch/transition point(s) and at the run ends; the operating pressure is unknown", evidence_class="NO_EVIDENCE",
                                        missing_inputs=["operating pressure", "joint type (restrained or not)"], unresolved_load_case=True))
        if water_hammer is not None and liquid:
            wh = water_hammer
            ins = {"model": wh.model, "regime": wh.regime, "delta_p_pa": wh.delta_p_pa, "wave_speed_m_s": wh.wave_speed_m_s, "critical_time_s": wh.critical_time_s, "closure_time_s": wh.closure_time_s,
                   "input_provenance": {i.name: i.evidence for i in wh.inputs}}
            cases.append(LoadCaseEvaluation(kind=K.PRESSURE_TRANSIENT, status=S.APPLICABLE, basis="DEMO screening transient from registered experimental operating assumptions (flow velocity, valve closing time, fluid constants)", evidence_class="DERIVED_VALUE",
                                            inputs=ins, method=wh.model))
            cases.append(LoadCaseEvaluation(kind=K.WATER_HAMMER, status=S.APPLICABLE, basis=f"{wh.model} screening: dp = {wh.delta_p_pa / 1000:.1f} kPa (DERIVED_VALUE; its inputs are EXPERIMENTAL_ASSUMPTIONs). A DEMO load, not a surge analysis", evidence_class="DERIVED_VALUE",
                                            inputs=ins, method=wh.model))
        else:
            cases.append(LoadCaseEvaluation(kind=K.PRESSURE_TRANSIENT, status=S.UNRESOLVED, basis="pressurised service: pressure transients cannot be excluded; their magnitude is unknown", evidence_class="NO_EVIDENCE",
                                            missing_inputs=["transient pressure", "valve/pump operation"], unresolved_load_case=True))
            cases.append(LoadCaseEvaluation(kind=K.WATER_HAMMER, status=S.UNRESOLVED if liquid or service.medium == Medium.UNKNOWN else S.NOT_APPLICABLE,
                                            basis=("pressurised liquid service: water hammer cannot be excluded. The absence of a calculated water-hammer load is NOT zero load" if liquid or service.medium == Medium.UNKNOWN else "gas service"),
                                            evidence_class="NO_EVIDENCE", missing_inputs=["flow velocity", "valve closing time", "pressure wave speed"], unresolved_load_case=liquid or service.medium == Medium.UNKNOWN))
    # --- thermal and other actions
    if service.thermal_regime == ThermalRegime.AMBIENT and service.pressure_regime == PressureRegime.GRAVITY_OR_ATMOSPHERIC and service.medium in (Medium.AIR, Medium.WATER):
        cases.append(LoadCaseEvaluation(kind=K.THERMAL_ACTION, status=S.NOT_APPLICABLE, basis="ambient-temperature atmospheric service (inferred)", evidence_class="DERIVED_VALUE"))
    else:
        cases.append(LoadCaseEvaluation(kind=K.THERMAL_ACTION, status=S.UNRESOLVED, basis=f"thermal movement dL = alpha x L x dT may matter (steel pipe, {service.thermal_regime.value.lower()} service); operating and installation temperatures are not in the model: THERMAL_MOVEMENT_REVIEW_REQUIRED",
                                        evidence_class="NO_EVIDENCE", missing_inputs=["operating temperature", "installation temperature", "locations of restraining or compensating points"], unresolved_load_case=True))
    cases.append(LoadCaseEvaluation(kind=K.OTHER_STATIC_ACTION, status=S.UNRESOLVED, basis="snow, wind, seismic or other imposed static actions are not evaluated (no project data)", evidence_class="NO_EVIDENCE", missing_inputs=["design actions"], unresolved_load_case=True))
    cases.append(LoadCaseEvaluation(kind=K.OTHER_DYNAMIC_ACTION, status=S.UNRESOLVED, basis="pump / equipment vibration or other dynamic actions are not evaluated (no project data)", evidence_class="NO_EVIDENCE", missing_inputs=["equipment data"], unresolved_load_case=True))
    return LoadCaseSet(cases=cases)


# ------------------------------------------------------------------------------------------------ required support functions
class SupportFunction(StrEnum):
    VERTICAL_LOAD_SUPPORT = "VERTICAL_LOAD_SUPPORT"
    LATERAL_RESTRAINT = "LATERAL_RESTRAINT"
    AXIAL_RESTRAINT = "AXIAL_RESTRAINT"
    GUIDE = "GUIDE"
    FIXED_POINT = "FIXED_POINT"
    SLIDING_SUPPORT = "SLIDING_SUPPORT"
    DYNAMIC_RESTRAINT = "DYNAMIC_RESTRAINT"


class FunctionStatus(StrEnum):
    REQUIRED = "REQUIRED"
    NOT_REQUIRED = "NOT_REQUIRED"
    UNRESOLVED = "UNRESOLVED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class RuleChainName(StrEnum):
    GRAVITY_SUPPORT_SPACING = "GRAVITY_SUPPORT_SPACING"
    LATERAL_RESTRAINT_SPACING = "LATERAL_RESTRAINT_SPACING"
    FIXED_POINT_LOCATION = "FIXED_POINT_LOCATION"
    GUIDE_LOCATION = "GUIDE_LOCATION"
    DYNAMIC_RESTRAINT_REQUIREMENT = "DYNAMIC_RESTRAINT_REQUIREMENT"


class RequiredSupportFunction(BaseModel):
    function_id: str
    function: SupportFunction
    region_id: str
    region_kind: str
    status: FunctionStatus
    basis: str
    load_cases: list[str] = Field(default_factory=list)  # load cases (kinds) this function answers
    unresolved_load_cases: list[str] = Field(default_factory=list)
    rule_chain: RuleChainName | None = None
    design_status: str = "NOT_DESIGNED"  # STATIONS_GENERATED | NOT_DESIGNED | UNRESOLVED_VERTICAL_SUPPORT_DESIGN | ...
    physically_separate_from_gravity_support: bool = False


GRAVITY_KINDS = (LoadCaseKind.PIPE_SELF_WEIGHT, LoadCaseKind.INSULATION_WEIGHT, LoadCaseKind.CONTENT_WEIGHT, LoadCaseKind.COMPONENT_WEIGHT)


def _unres(lc: LoadCaseSet, kinds) -> list[str]:
    return [k.value for k in kinds if lc.get(k).status == LoadCaseStatus.UNRESOLVED]


def _applic(lc: LoadCaseSet, kinds) -> list[str]:
    return [k.value for k in kinds if lc.get(k).status == LoadCaseStatus.APPLICABLE]


def derive_required_functions(run: PipeRun, lc: LoadCaseSet) -> list[RequiredSupportFunction]:
    """Required support functions per design region, BEFORE any product is considered. Restraint functions are never silently dropped."""
    out: list[RequiredSupportFunction] = []
    F, S = SupportFunction, FunctionStatus
    lateral_kinds = (LoadCaseKind.PRESSURE_THRUST, LoadCaseKind.PRESSURE_TRANSIENT, LoadCaseKind.WATER_HAMMER, LoadCaseKind.OTHER_DYNAMIC_ACTION, LoadCaseKind.OTHER_STATIC_ACTION)
    axial_kinds = (LoadCaseKind.PRESSURE_THRUST, LoadCaseKind.PRESSURE_TRANSIENT, LoadCaseKind.WATER_HAMMER, LoadCaseKind.THERMAL_ACTION)
    dyn_kinds = (LoadCaseKind.PRESSURE_TRANSIENT, LoadCaseKind.WATER_HAMMER, LoadCaseKind.OTHER_DYNAMIC_ACTION)
    therm = (LoadCaseKind.THERMAL_ACTION,)

    def add(region: PipeSupportDesignRegion, f: SupportFunction, status: FunctionStatus, basis: str, cases, chain: RuleChainName | None, separate: bool = False, design: str = "NOT_DESIGNED"):
        out.append(RequiredSupportFunction(function_id=f"FN-{region.region_id}-{f.value}", function=f, region_id=region.region_id, region_kind=region.kind.value, status=status, basis=basis,
                                           load_cases=_applic(lc, cases) + _unres(lc, cases), unresolved_load_cases=_unres(lc, cases), rule_chain=chain, physically_separate_from_gravity_support=separate, design_status=design))

    def restraint_status(kinds):
        # a derived (screening) action makes the function REQUIRED; the actions that stay unresolved remain listed on it (they are never read as zero)
        return S.REQUIRED if _applic(lc, kinds) else (S.UNRESOLVED if _unres(lc, kinds) else S.NOT_REQUIRED)

    for r in run.regions:
        if r.kind == PipeRegionKind.HORIZONTAL_RUN:
            grav_ok = bool(_applic(lc, GRAVITY_KINDS))
            add(r, F.VERTICAL_LOAD_SUPPORT, S.REQUIRED if grav_ok else S.UNRESOLVED, "gravity actions on a horizontal pipe: " + (", ".join(_applic(lc, GRAVITY_KINDS)) or "none computable") + (f"; unresolved: {', '.join(_unres(lc, GRAVITY_KINDS))}" if _unres(lc, GRAVITY_KINDS) else ""),
                GRAVITY_KINDS, RuleChainName.GRAVITY_SUPPORT_SPACING, design="STATIONS_GENERATED")
            st = restraint_status(lateral_kinds)
            add(r, F.LATERAL_RESTRAINT, st, "ordinary vertical rod hangers do not resist lateral or longitudinal actions; the lateral actions cannot be excluded or quantified" if st == S.UNRESOLVED else "no lateral action applies",
                lateral_kinds, RuleChainName.LATERAL_RESTRAINT_SPACING, True)
            st = restraint_status(axial_kinds)
            add(r, F.AXIAL_RESTRAINT, st, "pressure thrust and thermal movement act along the pipe; not resisted by rod hangers", axial_kinds, RuleChainName.LATERAL_RESTRAINT_SPACING, True)
            st = restraint_status(dyn_kinds)
            add(r, F.DYNAMIC_RESTRAINT, st, "pressure transients / water hammer / other dynamic actions cannot be excluded for a pressurised liquid service" if st == S.UNRESOLVED else "no dynamic action applies",
                dyn_kinds, RuleChainName.DYNAMIC_RESTRAINT_REQUIREMENT, True)
            th = S.REVIEW_REQUIRED if _unres(lc, therm) else (S.REQUIRED if _applic(lc, therm) else S.NOT_REQUIRED)
            for f, chain in ((F.FIXED_POINT, RuleChainName.FIXED_POINT_LOCATION), (F.GUIDE, RuleChainName.GUIDE_LOCATION), (F.SLIDING_SUPPORT, RuleChainName.GUIDE_LOCATION)):
                add(r, f, th, "thermal movement review: where a pipe is restrained, guided or allowed to slide depends on the thermal action, which is unresolved (THERMAL_MOVEMENT_REVIEW_REQUIRED)" if th != S.NOT_REQUIRED else "no thermal action",
                    therm, chain, True)
        elif r.kind == PipeRegionKind.VERTICAL_RISER:
            add(r, F.VERTICAL_LOAD_SUPPORT, S.REQUIRED, "a vertical pipe's weight (self, contents, insulation, components) must be carried to the structure; the load path is not determined by any documented evidence",
                GRAVITY_KINDS, RuleChainName.GRAVITY_SUPPORT_SPACING, design="UNRESOLVED_VERTICAL_SUPPORT_DESIGN")
            add(r, F.FIXED_POINT, S.UNRESOLVED, "per the thesis (citing PSK 7304) a vertical pipe's weight is carried by a fixed point, spring or constant-force hanger; clamp-and-rod hangers are not such supports; location rule not available", therm + GRAVITY_KINDS,
                RuleChainName.FIXED_POINT_LOCATION, True, "UNRESOLVED_VERTICAL_SUPPORT_DESIGN")
            add(r, F.LATERAL_RESTRAINT, restraint_status(lateral_kinds), "a vertical riser needs lateral guidance; spacing and forces unknown", lateral_kinds, RuleChainName.LATERAL_RESTRAINT_SPACING, True, "UNRESOLVED_VERTICAL_SUPPORT_DESIGN")
            add(r, F.GUIDE, S.UNRESOLVED if _unres(lc, therm) else S.NOT_REQUIRED, "guides along a riser depend on thermal movement (unresolved)", therm, RuleChainName.GUIDE_LOCATION, True, "UNRESOLVED_VERTICAL_SUPPORT_DESIGN")
        elif r.kind == PipeRegionKind.SLOPED_RUN or r.kind == PipeRegionKind.UNRESOLVED_REGION:
            add(r, F.VERTICAL_LOAD_SUPPORT, S.UNRESOLVED, f"{r.kind.value.lower()}: the horizontal spacing table does not apply and no rule exists for inclined pipe", GRAVITY_KINDS, RuleChainName.GRAVITY_SUPPORT_SPACING, design="NOT_DESIGNED")
        elif r.kind == PipeRegionKind.BEND_REGION:
            add(r, F.VERTICAL_LOAD_SUPPORT, S.UNRESOLVED, "FITTING_SUPPORT_RULE_NOT_DOCUMENTED: support near an elbow (L/U/Z correction factors not available)", GRAVITY_KINDS, RuleChainName.GRAVITY_SUPPORT_SPACING)
            add(r, F.AXIAL_RESTRAINT, restraint_status(axial_kinds), "pressure thrust acts at bends", axial_kinds, RuleChainName.LATERAL_RESTRAINT_SPACING, True)
    return out


# ------------------------------------------------------------------------------------------------ bracing
class BraceRequirement(BaseModel):
    requirement_id: str
    region_id: str
    directions: list[str]  # LATERAL | AXIAL | DYNAMIC
    status: str  # UNRESOLVED_RESTRAINT_REQUIREMENT | REQUIRED
    reason: str
    unresolved_load_cases: list[str]
    forces: str = "CANNOT_BE_DETERMINED_FROM_AVAILABLE_DATA"
    brace_angle: str = "NOT_SPECIFIED"
    member_size: str = "NOT_SPECIFIED"
    capacity: str = "NOT_DOCUMENTED"
    geometry: str = "NOT_GENERATED"  # generated only after a supported assembly strategy has been identified
    rule_chain: str = "LATERAL_RESTRAINT_SPACING: NOT_DOCUMENTED"


class BraceCandidate(BaseModel):
    candidate_id: str
    description: str
    components_in_catalogue: list[str]
    documented_for_restraint: str  # NOT_DOCUMENTED | DOCUMENTED
    geometry: str = "NOT_GENERATED"
    reasons: list[str]


def derive_braces(functions: list[RequiredSupportFunction]) -> tuple[list[BraceRequirement], list[BraceCandidate]]:
    reqs: list[BraceRequirement] = []
    for fn in functions:
        if fn.function in (SupportFunction.LATERAL_RESTRAINT, SupportFunction.AXIAL_RESTRAINT, SupportFunction.DYNAMIC_RESTRAINT) and fn.status in (FunctionStatus.UNRESOLVED, FunctionStatus.REQUIRED):
            dirs = {"LATERAL_RESTRAINT": "LATERAL", "AXIAL_RESTRAINT": "AXIAL", "DYNAMIC_RESTRAINT": "DYNAMIC"}[fn.function.value]
            reqs.append(BraceRequirement(requirement_id=f"BR-{fn.region_id}-{dirs}", region_id=fn.region_id, directions=[dirs], status="UNRESOLVED_RESTRAINT_REQUIREMENT", reason=fn.basis,
                                         unresolved_load_cases=fn.unresolved_load_cases))
    cands = [
        BraceCandidate(candidate_id="BC-1", description="diagonal brace formed from a modular rail system (FUS / FLS rails with channel nuts)", components_in_catalogue=["FUS", "FLS", "FCN", "FSM"], documented_for_restraint="NOT_DOCUMENTED",
                       reasons=["the catalogue documents the rail components, but no brace angle, member size, capacity or attachment detail for restraining a pipe", "no geometry is generated until a documented assembly strategy exists"]),
        BraceCandidate(candidate_id="BC-2", description="standardised guide / fixed-point supports (PSK 7306)", components_in_catalogue=[], documented_for_restraint="NOT_DOCUMENTED",
                       reasons=["PSK 7306 is identified but its content is not available; no Fischer/Dahl product is documented as a guide or fixed point"]),
    ]
    return reqs, cands


# ------------------------------------------------------------------------------------------------ function -> assembly evidence
FUNCTION_ASSEMBLY_EVIDENCE = {
    SupportFunction.VERTICAL_LOAD_SUPPORT: {"horizontal_pipe": {"assemblies": ["pipe clamp + threaded rod to an overhead host (beam clamp or fixing)"], "status": "COMPONENTS_DOCUMENTED_CAPACITY_NOT_DOCUMENTED",
                                                                "evidence": "the catalogue lists clamps with M8/M10 thread interfaces, rods and beam clamps; it prints no load capacity for any of them"},
                                            "vertical_pipe": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no clamp is documented as carrying a vertical pipe's weight; fixed points / spring hangers are not in the catalogue"}},
    SupportFunction.LATERAL_RESTRAINT: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented lateral restraint or brace assembly"}},
    SupportFunction.AXIAL_RESTRAINT: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented axial restraint"}},
    SupportFunction.GUIDE: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented guide product (PSK 7306 content not available)"}},
    SupportFunction.FIXED_POINT: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented fixed-point product (PSK 7306 content not available)"}},
    SupportFunction.SLIDING_SUPPORT: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented sliding support"}},
    SupportFunction.DYNAMIC_RESTRAINT: {"any": {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "no documented dynamic restraint / snubber"}},
}


def assembly_evidence_for(function: SupportFunction, orientation: PipeOrientation) -> dict:
    d = FUNCTION_ASSEMBLY_EVIDENCE[function]
    key = "horizontal_pipe" if (function == SupportFunction.VERTICAL_LOAD_SUPPORT and orientation == PipeOrientation.HORIZONTAL) else "vertical_pipe" if function == SupportFunction.VERTICAL_LOAD_SUPPORT else "any"
    return d.get(key, {"assemblies": [], "status": "NO_DOCUMENTED_ASSEMBLY", "evidence": "orientation not covered"})


class EngineeringReadiness(StrEnum):
    GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED = "GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED"
    GRAVITY_SUPPORT_DESIGNED_COMPLETE = "GRAVITY_SUPPORT_DESIGNED_COMPLETE"
    GRAVITY_SUPPORT_INFEASIBLE = "GRAVITY_SUPPORT_INFEASIBLE"
    NOT_ASSESSED = "NOT_ASSESSED"


def readiness_statement(readiness: EngineeringReadiness, functions: list[RequiredSupportFunction], lc: LoadCaseSet | None, demo_restraint: bool = False) -> str:
    unresolved = sorted(c.kind.value for c in lc.unresolved()) if lc is not None else sorted({k for f in functions for k in f.unresolved_load_cases})
    if readiness == EngineeringReadiness.GRAVITY_SUPPORT_DESIGNED_RESTRAINT_UNRESOLVED:
        if demo_restraint:
            return ("Gravity supports were designed automatically for the horizontal region(s). The water-hammer action was derived as a DEMO screening load from registered experimental assumptions, and diagonal braces were designed geometrically "
                    "for the resulting bend loads; their members and anchors are NOT selected / NOT engineered. Other actions and functions remain unresolved "
                    f"(unresolved load cases: {', '.join(unresolved) or 'none listed'}; thermal-movement review, fixed points, guides and the vertical riser). Not FULLY_ENGINEERED.")
        return ("Gravity supports were designed automatically for the horizontal region(s), but the available evidence indicates that lateral, axial and dynamic restraint (and thermal-movement review) must also be considered. "
                f"The required restraint forces cannot be determined from the available data (unresolved load cases: {', '.join(unresolved) or 'none listed'}). No restraint or brace was invented.")
    if readiness == EngineeringReadiness.GRAVITY_SUPPORT_INFEASIBLE:
        return "No gravity-support layout satisfying the registered constraints was found; restraint functions are in any case unresolved."
    return readiness.value
