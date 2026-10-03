# Manufacturer layer - design and Sprint 3 implementation notes

Status: **implemented in Sprint 3 in `src/mep_support/catalog/`** for one manufacturer (Walraven) and one narrow family; see
"Implementation status and changes from this design" at the end. Sections 1-6 are the original Sprint 2.5 design text.

Original status line: design only. It records what Sprint 3 needs, based on the current
domain model (`src/mep_support/domain.py`) and on what the Medical Clinic validation actually found
(`outputs/medical_clinic/validated/findings.md`).

## 1. Principle

> **Support placement must be driven by documented manufacturer engineering data.**

No rule of thumb, LLM output or default spacing may stand in for it. If the manufacturer data needed for a decision
is missing, the decision is *not made* and the gap is reported (`UNRESOLVED`), never filled.

Target workflow (each arrow is a deterministic, testable step; agents may only propose inputs/choices to these steps):

```
MEP IFC (extracted, with provenance)
  -> manufacturer applicability rules        which product families may serve this element + conditions
  -> manufacturer support-spacing rules      max span / spacing as a function of documented parameters
  -> manufacturer product selection          concrete SKUs with documented capacities
  -> manufacturer geometry                   see priority list below
  -> support placement                       positions along segments, host selection
  -> deterministic validation                capacity, spacing, host fixing, clash
```

## 2. Two provenance axes that must never be merged

The existing `Provenance` enum (`IFC | CATALOG | RULE | DERIVED | ASSUMPTION`) tags *where a value came from*.
Sprint 3 adds a **separate** pair of tags to every support-related object so engineering data and geometry cannot be
conflated:

```python
class EngineeringSource(StrEnum):
    MANUFACTURER_DOCUMENT   # a cited table/clause in a manufacturer document (document id + page/table/clause)
    STANDARD                # a cited standard clause (if the manufacturer data itself defers to a standard)
    ASSUMPTION              # explicit, user-visible assumption; always produces a warning in validation

class GeometrySource(StrEnum):            # in priority order
    MANUFACTURER_IFC        # 1. geometry from a manufacturer-supplied IFC
    MANUFACTURER_BIM_CAD    # 2. manufacturer BIM/CAD geometry (Revit family, STEP, DWG, ...) converted
    PARAMETRIC_GENERATED    # 3. rebuilt from documented manufacturer dimensions
    SIMPLIFIED_PROXY        # 4. proxy volumes for spatial analysis ONLY; never for fabrication/BOM/clash sign-off
```

Example: `engineering_source = MANUFACTURER_DOCUMENT`, `geometry_source = PARAMETRIC_GENERATED` is valid and honest:
the capacity comes from a datasheet while the 3D shape was reconstructed from the datasheet's dimension table.
A `SIMPLIFIED_PROXY` geometry makes any clash result `PROVISIONAL`.

## 3. Proposed domain objects (pydantic, new package `catalog/` + `supports/`)

```python
class ManufacturerDocument:           # the unit of traceability
    doc_id: str; manufacturer: str; title: str; revision: str; publication_date: date | None
    url: str | None; sha256: str | None; retrieved: date; licence_note: str | None

class SourceRef:                      # points *into* a document
    doc_id: str; locator: str         # "p. 42, Table 7" / "clause 3.2"
    quote: str | None                 # optional verbatim excerpt for audit

class Cited(BaseModel, Generic[T]):   # a catalogue value + its citation, analogous to Sourced[T]
    value: T; unit: str | None; engineering_source: EngineeringSource; ref: SourceRef | None

class ApplicabilityRule:
    rule_id; product_family_id
    domain: Domain (PIPE|DUCT|CABLE); medium/system classes: set[str] | None
    diameter_range / width_range / height_range: Range[Cited[float]] | None   # which MEP sizes it fits
    material: set[str] | None; insulation: set[str] | None
    orientation: set[Literal["HORIZONTAL","VERTICAL","SLOPED"]]
    host_types: set[Literal["SLAB_SOFFIT","BEAM","WALL","COLUMN","STEEL_PROFILE"]]
    temperature_range, environment (indoor/outdoor/corrosive), fire_rating: ... | None
    source: SourceRef

class SpacingRule:
    rule_id; product_family_id; applicability_rule_ids
    max_span: Cited[Table]            # span = f(nominal size, medium, insulation, fill state) - table, not a scalar
    end_distance_max / fitting_distance_max: Cited[float] | None
    load_assumptions_documented: str  # what weights the table was derived for (water-filled? insulated?)

class Product:
    sku; family_id; name; kind: Literal["HANGER","CLAMP","BRACKET","TRAPEZE","ROD","ANCHOR", ...]
    capacities: list[Capacity]        # each: load direction, load case, value, safety-factor convention, Cited
    dimensions: dict[str, Cited[float]]
    geometry_assets: list[GeometryAsset]

class GeometryAsset:
    geometry_source: GeometrySource
    uri: str | None; sha256: str | None; format: Literal["IFC","RVT_FAMILY","STEP","DWG","PARAMETRIC","PROXY"]
    generator: str | None             # for PARAMETRIC_GENERATED: generator id + version
    dimension_refs: list[SourceRef]   # which documented dimensions the parametric model used
    fidelity: Literal["EXACT","RECONSTRUCTED","PROXY"]

class SupportAssembly:                # a selected, placed solution
    components: list[Product]; engineering_source/geometry_source per component
    unresolved: list[UnresolvedItem]  # explicit missing-data records, never silently dropped
```

## 4. Proposed interfaces (typing.Protocol; deterministic implementations)

```python
class CatalogRepository(Protocol):
    def documents(self) -> list[ManufacturerDocument]: ...
    def applicability(self, family_id: str | None = None) -> list[ApplicabilityRule]: ...
    def spacing(self, family_id: str) -> list[SpacingRule]: ...
    def products(self, family_id: str) -> list[Product]: ...

class ApplicabilityEvaluator(Protocol):
    def applicable_families(self, element: MepElement, context: ElementContext) -> Evaluation: ...
        # Evaluation = matches + for every non-match the first failing condition + for every unknown input an UNRESOLVED

class SpacingCalculator(Protocol):
    def max_span(self, element: MepElement, family_id: str, context: ElementContext) -> Cited[float] | Unresolved: ...

class ProductSelector(Protocol):
    def select(self, element, family_id, demand: LoadDemand) -> list[Product] | Unresolved: ...

class GeometryProvider(Protocol):        # resolves by the priority order in section 2
    def geometry_for(self, product: Product) -> GeometryAsset: ...

class SupportPlacer(Protocol):           # Sprint 3b+: consumes the above; no engineering numbers of its own
    def place(self, run: Run, spacing: ..., hosts: HostCandidates) -> list[PlacedSupport]: ...

class Validator(Protocol):
    def validate(self, placed: list[PlacedSupport]) -> ValidationReport: ...   # RULE-tagged checks, cited
```

`Evaluation`/`Unresolved` types force callers to handle missing data. LLM agents may call `ApplicabilityEvaluator`,
`SpacingCalculator`, `ProductSelector` as tools and may explain/QA the result, but cannot author their outputs.

## 5. What the current model must provide - gaps found by the Medical Clinic validation

| Sprint-3 input | Current state | Needed change |
|---|---|---|
| Domain (pipe/duct/cable) | Class-name only; real model uses generic `IfcFlowSegment` with the *type* entity carrying the domain | type-class fallback (done in Sprint 2.5) |
| Size (outer / nominal diameter, width, height) | Pset values are unit-less `IfcReal` in feet; not usable by declaration | geometry-validated unit inference (done in 2.5); nominal size only as a string (`"50 mm"`) - parse deliberately in Sprint 3 or keep unresolved |
| Medium / system | No `IfcSystem` or `IfcGroup`; only vendor Pset strings (`System Type`, `System Name`) | add an explicit, optional "system hint from property" field with `IFC` provenance and the property path; never treat as authoritative |
| Insulation, fill state, material | Mostly absent / vendor Psets | model as `UNRESOLVED` inputs; manufacturer rules must declare which they require |
| Orientation / slope | Derived from centre-line; LOW quality for short / curved elements | carry `axis_quality` into applicability (`UNRESOLVED` if LOW) |
| Run / connectivity | IFC ports connect elements but have **no placement**; inference only affects unlocated ends | locate IFC links by geometry (done in 2.5 only if justified); Sprint 3 needs **runs** (chains of segments+fittings) derived from the graph |
| Fitting positions | Fittings have no port positions | bounding-box distances only; manufacturer "distance to fitting" rules need port or end positions |
| Host candidates | Slab/beam/wall/column meshes load; slab-above and nearest-host queries work geometrically | add host *suitability* (material, thickness, fixing zone) only from manufacturer rules - not geometry |
| Coordinate alignment | MEP vs architecture/structure verdict in `coordinate_alignment.json` | multi-model queries must carry the verdict and refuse `NOT_ALIGNED` |
| Provenance for catalogue values | `Provenance.CATALOG/RULE` exist but are unused | add `EngineeringSource` + `SourceRef` as in section 2-3 |

## 6. Out of scope until Sprint 3 starts

Manufacturer selection, ingesting any catalogue, any spacing numbers, product capacity checks, placement, and any
generated geometry. This document must be reviewed (and the manufacturer chosen) before implementation.


## 7. Implementation status and changes from this design (Sprint 3)

Implemented: `catalog/models.py` (Manufacturer, ManufacturerDocument, ManufacturerRule, ManufacturerProduct, ProductComponent,
ProductAssembly, ProductGeometry, ProductApplicability, EngineeringSource, GeometrySource), `repository.py` (+ provenance
integrity check), `ingest_walraven.py`, `applicability.py`, `geometry.py` (resolver, CadQuery generator, proxy), `tools.py`
(agent-ready typed functions), `demo.py`, `outputs.py`, `export/product_view.py`. Data: `data/manufacturers/walraven/`.

Changes and the reason for each:

| Design (sections 2-4) | Implementation | Why |
|---|---|---|
| `Cited[T]` always has a `SourceRef` | `Cited.source` is an `EngineeringSource` that also carries `extraction_method` and `verification_status` | provenance needs how the value was obtained and whether anyone checked it, not only where it is |
| `EngineeringSource = MANUFACTURER_DOCUMENT / STANDARD / ASSUMPTION` | same three types; `ASSUMPTION` is used only to tag caller design choices (e.g. rod cut length) and never drives an engineering result | lets the geometry generator accept a length without pretending it is manufacturer data |
| `UnresolvedItem` returned by calculators | not built as a separate type. Gaps are explicit in results: `ManufacturerRule(status=NOT_DOCUMENTED)`, `ApplicabilityResult.missing_*`, `ProductAssembly.undocumented`, `MassLookup.status` | simpler, and a documented gap is a first-class, queryable record |
| `GeometryAsset` with `fidelity` | `GeometrySource.non_manufacturing` + `ProductGeometry.label` | one explicit flag is clearer than a three-level fidelity enum for the cases that occur |
| Importers per format | none implemented; the resolver reports a present file and states that no importer exists | no real manufacturer IFC/STEP could be obtained; importers are built only for formats with real material |
| Parametric generator in "geometry" | CadQuery, guarded import (`cadquery-ocp<8` works here; 8.x binary was blocked by Windows application control) | follows the brief; falls back cleanly when CadQuery is unavailable |
| `ProductSelector`, `SupportPlacer`, `Validator` | not implemented | Sprint 4 |
| Verified status | `VerificationStatus` = MANUAL_VERIFIED, MACHINE_EXTRACTED, MACHINE_EXTRACTED_VERIFIED, UNKNOWN; nothing promotes automatically and a test asserts none is set | required by the brief |

New design learning: a rule can legitimately be *known to be missing*. `MAX_SUPPORT_SPACING` for the bracket is stored as a
`NOT_DOCUMENTED` rule that records which documents were searched, so downstream code cannot confuse "no rule found" with
"no limit".


## 8. Sprint 3.5 additions (evidence completion)

New modules in `src/mep_support/catalog/`: `ingest_walraven_s35.py` (RapidStrut channel tables, rails, hardware, edition conflict, text scan),
`evidence.py` (evidence matrix), `calculation.py` (traced, unit-safe calculations), `bom.py`, `verification.py`, `standards.py`, `hosts.py`, `readiness.py`,
`outputs35.py`.

Architectural changes and why:

| Change | Why |
|---|---|
| `QuantityKind` = `MEP_SUPPORT_SPACING` vs `SUPPORT_MEMBER_SPAN`; `RuleType.SUPPORT_MEMBER_CAPACITY` for rail load-vs-span tables; rule validation forbids mixing them | the two quantities are both called "spacing" in practice; a rail span table must never be read as duct support spacing. Separate Python types (`TributaryLength`, `SupportMemberSpan`, `MepSupportSpacing`) make the mix-up a `TypeError` in calculations |
| `RuleType.MAX_SUPPORT_SPACING` renamed `MEP_SUPPORT_SPACING` | name the quantity precisely |
| `EngineeringSourceType.STANDARD` renamed `ENGINEERING_STANDARD`; designed in `standards.py`, inactive; `ManufacturerRule` rejects it | keeps "manufacturer-only" and "manufacturer product + standard rules" comparable later without any chance of a standard value posing as a manufacturer value |
| Evidence matrix computed from catalogue citations (worst required part wins) | no hand-typed status; verifying a value changes the matrix |
| Verification as an append-only hash-chained JSON log applied as an in-memory overlay (`VerificationStatus.REJECTED` added; `EngineeringSource.original_value/verification_note/verification_ref`) | provenance history can never be overwritten; normalized files stay as extracted |
| Calculation trace models (`CalculationInput/Step/Result`, `EngineeringCalculation`); manufacturer's own "1 kg = 9.8 N" used as the gravity conversion | traceability; consistency with the manufacturer's tables |
| `hosts.py`: `GeometricHostCandidate` vs `EngineeredFixingHost`, promotion needs verified manufacturer-cited evidence | geometry is not engineering |
| `readiness.py`: deterministic gate over the evidence matrix | explicit Sprint 4 go/no-go |

Scope boundary: the research scope ends at the top of the threaded rod. Anchors / building fixings are `NOT_REQUIRED_FOR_CURRENT_SCOPE` in the matrix and
`OUT_OF_SCOPE` in the BOM.
