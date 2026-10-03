"""Sprint 3.5: manufacturer engineering evidence completion. No network; PDFs are optional."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from mep_support.catalog import ingest_walraven_s35 as s35
from mep_support.catalog import standards
from mep_support.catalog.applicability import DuctDescriptor, DuctShape, MepValue
from mep_support.catalog.bom import LineStatus, build_bom
from mep_support.catalog.calculation import (
    CalcStatus,
    InputSourceKind,
    MepSupportSpacing,
    Quantity,
    SupportMemberSpan,
    TributaryLength,
    UnitError,
    check_bracket,
    check_channel,
    check_connection,
    check_rod,
    duct_dead_load,
    get_mep_support_spacing,
)
from mep_support.catalog.evidence import FIELDS, REQUIRED_FOR_ASSEMBLY, EvidenceEntry, EvidenceMatrix, EvidenceStatus, FamilyEvidence, build_evidence_matrix
from mep_support.catalog.hosts import (
    FixingEvidence,
    FixingHostClass,
    GeometricHostCandidate,
    HostPromotionError,
    assess_host,
    candidates_from_feasibility,
    promote_to_engineered,
)
from mep_support.catalog.models import (
    Cited,
    EngineeringSource,
    EngineeringSourceType,
    ExtractionMethod,
    ManufacturerRule,
    QuantityKind,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from mep_support.catalog.readiness import Readiness, classify_family, classify_readiness
from mep_support.catalog.repository import CatalogRepository
from mep_support.catalog.verification import Decision, VerificationLog, apply_verification, build_queue
from mep_support.provenance import Provenance

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def repo():
    return CatalogRepository(ROOT, "walraven")


@pytest.fixture(scope="module")
def matrix(repo):
    return build_evidence_matrix(repo)


def duct(w=250.0, h=250.0):
    mv = lambda v: MepValue(value=v, unit="mm", provenance=Provenance.IFC, origin="test")  # noqa: E731
    return DuctDescriptor(element_uid="m:g", ifc_class="IfcFlowSegment", domain="DUCT", shape=DuctShape.RECTANGULAR,
                          width_mm=mv(w), height_mm=mv(h), horizontal=True)


TRIB = TributaryLength(value_mm=1000.0, basis="EXPERIMENTAL_INPUT", reason="test")
SPAN = SupportMemberSpan(value_mm=600.0, reason="test")


# ------------------------------------------------------------------ MEP_SUPPORT_SPACING vs SUPPORT_MEMBER_SPAN
def test_rail_span_tables_exist_but_are_not_duct_support_spacing(repo):
    tables = [r for r in repo.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY and r.table.get("kind") != "edition_comparison"]
    assert len(tables) == 4 and all(r.status == RuleStatus.DOCUMENTED and r.quantity == QuantityKind.SUPPORT_MEMBER_SPAN for r in tables)
    sp = get_mep_support_spacing(repo)
    assert sp.status == "NOT_DOCUMENTED" and sp.value_mm is None
    assert {r.rule_id for r in tables} <= set(sp.not_used_as_spacing)  # listed as explicitly excluded
    assert "cannot be positioned along the duct" in sp.consequence


def test_rule_quantity_cannot_be_mixed_up():
    src = EngineeringSource(manufacturer_id="m", document_id="d", extraction_method=ExtractionMethod.PDF_TEXT_PARSE)
    with pytest.raises(ValidationError):  # a rail capacity table claiming to be duct spacing
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.SUPPORT_MEMBER_CAPACITY, quantity=QuantityKind.MEP_SUPPORT_SPACING,
                         status=RuleStatus.DOCUMENTED, table={"cells": []}, engineering_source=src)
    with pytest.raises(ValidationError):  # a spacing rule that declares itself to be a member span
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.MEP_SUPPORT_SPACING, quantity=QuantityKind.SUPPORT_MEMBER_SPAN,
                         status=RuleStatus.DOCUMENTED, value=2.0, unit="m", engineering_source=src)
    with pytest.raises(ValidationError):  # spacing rule without any quantity declaration
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.MEP_SUPPORT_SPACING, status=RuleStatus.NOT_DOCUMENTED,
                         engineering_source=src)


def test_types_of_spacing_span_and_tributary_are_not_interchangeable(repo):
    with pytest.raises(TypeError):
        check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", TRIB, 100.0)  # tributary length is not a channel span
    with pytest.raises(TypeError):
        check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", MepSupportSpacing(value_mm=600.0, rule_id="x"), 100.0)
    with pytest.raises(TypeError):
        duct_dead_load(repo, duct(), SPAN)  # a rail span is not a tributary length


def test_a_documented_spacing_rule_would_be_found_and_converted(repo):
    r = repo.rules_for(RuleType.MEP_SUPPORT_SPACING)[0].model_copy(deep=True)
    r.status, r.value, r.unit = RuleStatus.DOCUMENTED, 1.5, "m"
    mod = CatalogRepository(ROOT, "walraven")
    mod.rules = [x for x in mod.rules if x.rule_type != RuleType.MEP_SUPPORT_SPACING] + [r]
    sp = get_mep_support_spacing(mod)
    assert sp.status == "DOCUMENTED" and sp.value_mm == pytest.approx(1500.0)


# ------------------------------------------------------------------ manufacturer vs engineering standard
def test_engineering_standard_is_designed_but_inactive(repo):
    assert standards.STANDARD_SOURCES_ACTIVE is False
    assert standards.external_spacing_rules() == []
    with pytest.raises(RuntimeError):
        standards.activate_standard_rules()
    assert EngineeringSourceType.ENGINEERING_STANDARD != EngineeringSourceType.MANUFACTURER_DOCUMENT
    blob = " ".join(p.read_text(encoding="utf-8") for p in (ROOT / "data/manufacturers/walraven/normalized").glob("*.json"))
    assert "ENGINEERING_STANDARD" not in blob  # no standard-derived value is populated anywhere


def test_a_manufacturer_rule_cannot_carry_a_standard_source():
    std = EngineeringSource(type=EngineeringSourceType.ENGINEERING_STANDARD, manufacturer_id="m", document_id="d",
                            extraction_method=ExtractionMethod.MANUAL_ENTRY)
    with pytest.raises(ValidationError):
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.MEP_SUPPORT_SPACING, quantity=QuantityKind.MEP_SUPPORT_SPACING,
                         status=RuleStatus.DOCUMENTED, value=2.0, unit="m", engineering_source=std)
    rule = standards.ExternalSpacingRule(rule_id="future", standard=standards.StandardSource(
        standard_id="TBD", edition="TBD", clause_or_table="TBD"))
    assert rule.value_mm is None and rule.status == "DESIGN_ONLY"
    assert standards.SpacingBasis.MANUFACTURER_ONLY != standards.SpacingBasis.MANUFACTURER_PRODUCT_PLUS_ENGINEERING_STANDARD


# ------------------------------------------------------------------ calculation provenance and units
def test_dead_load_trace_has_inputs_sources_formulas_and_outputs(repo):
    calcs = duct_dead_load(repo, duct(250, 250), TRIB)
    assert {c.calc_id.rsplit(":", 1)[1] for c in calcs} == {"non-insulated", "insulated"}  # no insulation choice is made for the caller
    c = next(c for c in calcs if c.calc_id.endswith("non-insulated"))
    assert c.result.status == CalcStatus.COMPUTED and c.result.value == pytest.approx(7.7 * 1.0 * 9.8) and c.result.unit == "N"
    by = {i.name: i for i in c.inputs}
    assert by["mass_per_length"].source_kind == InputSourceKind.MANUFACTURER and by["mass_per_length"].source.page == 2
    assert by["mass_per_length"].verification == VerificationStatus.MACHINE_EXTRACTED
    assert by["tributary_length"].source_kind == InputSourceKind.EXPERIMENTAL_INPUT  # visibly not manufacturer data
    assert by["force_per_mass"].source.document_id == "walraven-rapidstrut-datasheet-int-2025" and by["force_per_mass"].value == 9.8
    assert by["duct_width"].source_kind == InputSourceKind.MEP_MODEL
    assert [s.formula for s in c.steps] == ["m = mass_per_length x tributary_length", "F = m x force_per_mass"]
    assert all(s.output.unit and s.operands for s in c.steps)
    assert "EXPERIMENTAL" in c.scope_label and any("not a support spacing" in w for w in c.warnings)


def test_units_are_checked():
    assert Quantity(value=1500, unit="mm").to("m").value == pytest.approx(1.5)
    assert Quantity(value=2, unit="kN").to("N").value == pytest.approx(2000)
    with pytest.raises(UnitError):
        Quantity(value=1, unit="kg").to("N")  # mass is not force
    with pytest.raises(UnitError):
        Quantity(value=1, unit="parsec").si()
    f = Quantity(value=7.7, unit="kg/m") * Quantity(value=1000, unit="mm").to("m") * Quantity(value=9.8, unit="N/kg")
    assert f.unit == "N" and f.value == pytest.approx(75.46)
    with pytest.raises(UnitError):
        Quantity(value=1, unit="N").to("kg")


def test_missing_tributary_length_leaves_the_load_unresolved(repo):
    (c,) = duct_dead_load(repo, duct(), None)
    assert c.result.status == CalcStatus.UNRESOLVED and c.result.value is None
    assert "MEP_SUPPORT_SPACING" in c.result.unresolved_reasons[0] and "experimental" in c.result.unresolved_reasons[0]


def test_untabulated_duct_size_is_not_interpolated(repo):
    (c,) = duct_dead_load(repo, duct(300, 300), TRIB)
    assert c.result.status == CalcStatus.UNRESOLVED and "SIZE_NOT_TABULATED" in c.result.unresolved_reasons[0]
    assert any("[280, 280]" in w or "(280, 280)" in w for w in c.warnings) or c.warnings  # neighbours are informational


# ------------------------------------------------------------------ capacity checking
def test_channel_capacity_is_looked_up_exactly_and_utilisation_is_traced(repo):
    c = check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", SupportMemberSpan(value_mm=1000.0, reason="t"), 1000.0)
    allowed = next(i for i in c.inputs if i.name == "allowed_load")
    assert allowed.value == 4675.0 and allowed.source.page == 7 and allowed.source_kind == InputSourceKind.MANUFACTURER
    sw = 2.526 * 1.0 * 9.8  # documented 41|H mass per metre over the span
    assert c.result.value == pytest.approx(1000.0 + sw) and c.result.utilisation == pytest.approx((1000.0 + sw) / 4675.0) and c.result.passes
    fail = check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", SupportMemberSpan(value_mm=1000.0, reason="t"), 5000.0)
    assert fail.result.passes is False
    assert any("load idealisation" in w for w in c.warnings) and any("channel only" in w for w in c.warnings)


def test_channel_span_not_in_table_is_unresolved_unless_conservative_lookup_is_requested(repo):
    s = SupportMemberSpan(value_mm=650.0, reason="t")
    assert check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", s, 100.0).result.status == CalcStatus.UNRESOLVED
    c = check_channel(repo, "41|H", "UNIFORMLY_DISTRIBUTED_LOAD", s, 100.0, lookup="CONSERVATIVE_NEXT_LARGER_SPAN")
    assert c.result.status == CalcStatus.COMPUTED and any("not a manufacturer statement" in w for w in c.warnings)
    assert next(i for i in c.inputs if i.name == "allowed_load").source_text.startswith("UNIFORMLY_DISTRIBUTED_LOAD, profile 41|H, span 800")


def test_span_marked_not_loadable_by_the_manufacturer_fails(repo):
    c = check_channel(repo, "21|L", "CENTRAL_POINT_LOAD", SupportMemberSpan(value_mm=3800.0, reason="t"), 1.0)
    assert c.result.passes is False and "not safely loadable" in c.result.unresolved_reasons[0]


def test_bracket_check_needs_an_explicit_count_and_never_defaults(repo):
    assert check_bracket(repo, "4125001", 300.0, None).result.status == CalcStatus.UNRESOLVED
    c = check_bracket(repo, "4125001", 300.0, 1)
    assert c.result.utilisation == pytest.approx(300 / 490) and c.result.passes
    assert check_bracket(repo, "4125003", 300.0, 1).result.passes is False  # Type Z: 230 N
    assert check_bracket(repo, "9999999", 1.0, 1).result.status == CalcStatus.UNRESOLVED


def test_rod_and_connection_capacity_cannot_be_checked(repo):
    r = check_rod(repo, "6303010", 100.0)
    assert r.result.status == CalcStatus.UNRESOLVED and "external-standard" in r.result.unresolved_reasons[0]
    assert check_connection(repo, "665185110", 100.0).result.status == CalcStatus.UNRESOLVED


# ------------------------------------------------------------------ evidence matrix and readiness
def test_matrix_covers_every_requested_field_with_only_the_allowed_statuses(matrix):
    assert [f for f, _ in FIELDS][:3] == ["applicable_duct_type", "applicable_duct_size_range", "duct_mass_or_supported_load"]
    for fam in matrix.families:
        assert [e.field for e in fam.entries] == [f for f, _ in FIELDS]
        assert {e.status for e in fam.entries} <= set(EvidenceStatus)
        assert all(e.status != EvidenceStatus.DOCUMENTED_VERIFIED for e in fam.entries)  # nothing is human-verified yet


def test_matrix_findings_for_the_two_families(matrix):
    a, b = matrix.families
    for fam in (a, b):
        assert fam.get("mep_support_spacing").status == EvidenceStatus.NOT_DOCUMENTED
        assert fam.get("threaded_rod_load_capacity").status == EvidenceStatus.NOT_DOCUMENTED
        assert fam.get("connection_capacity").status == EvidenceStatus.NOT_DOCUMENTED
        assert fam.get("structural_fixing_anchor_compatibility").status == EvidenceStatus.NOT_REQUIRED_FOR_CURRENT_SCOPE
    assert a.get("applicable_duct_type").status == EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED
    assert b.get("applicable_duct_type").status == EvidenceStatus.NOT_DOCUMENTED
    assert b.get("rail_allowable_span").status == EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED
    assert a.get("rail_allowable_span").status == EvidenceStatus.NOT_REQUIRED_FOR_CURRENT_SCOPE
    assert a.get("component_dimensions").status == EvidenceStatus.NOT_DOCUMENTED  # bracket envelope unverified + missing parts
    assert any("EDITION CONFLICT" in g for g in b.get("support_member_capacity").gaps)


def _family(statuses: dict[str, EvidenceStatus], fid="T") -> FamilyEvidence:
    return FamilyEvidence(family_id=fid, description="t", components=[], entries=[
        EvidenceEntry(field=f, family=fid, status=statuses.get(f, EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED), summary="") for f, _ in FIELDS])


def test_readiness_gate_logic():
    ok = EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED
    nd = EvidenceStatus.NOT_DOCUMENTED
    assert classify_family(_family({})).readiness == Readiness.READY_MANUFACTURER_ONLY
    assert classify_family(_family({"mep_support_spacing": nd})).readiness == Readiness.READY_WITH_EXTERNAL_SPACING_RULE
    assert classify_family(_family({"mep_support_spacing": nd, "threaded_rod_load_capacity": nd})).readiness == Readiness.NOT_READY
    assert classify_family(_family({"connection_capacity": nd})).readiness == Readiness.NOT_READY  # assembly gap even with spacing
    assert classify_family(_family({"component_dimensions": nd})).readiness == Readiness.READY_MANUFACTURER_ONLY  # geometry is not required
    # unverified secondary evidence does not count as documented-enough for a required field
    assert classify_family(_family({"applicable_duct_type": EvidenceStatus.DOCUMENTED_UNVERIFIED})).readiness == Readiness.READY_MANUFACTURER_ONLY
    r = classify_family(_family({"applicable_duct_type": EvidenceStatus.DOCUMENTED_UNVERIFIED}))
    assert "applicable_duct_type" in r.verification_blockers  # documented but not human-verified is reported, not hidden
    gate = classify_readiness(EvidenceMatrix(manufacturer_id="m", families=[_family({"mep_support_spacing": nd}, "X"), _family({"connection_capacity": nd}, "Y")],
                                             documents_searched=[]))
    assert gate.classification == Readiness.READY_WITH_EXTERNAL_SPACING_RULE and gate.best_family == "X"
    assert set(REQUIRED_FOR_ASSEMBLY) <= {f for f, _ in FIELDS}


def test_real_catalogue_is_not_ready(matrix):
    gate = classify_readiness(matrix)
    assert gate.classification == Readiness.NOT_READY
    assert all(f.missing_spacing for f in gate.families)
    assert "threaded_rod_load_capacity" in gate.families[0].missing_assembly_fields


# ------------------------------------------------------------------ assembly BOM
def test_bom_lines_are_cited_articles_or_explicit_placeholders(repo, matrix):
    for fid, placeholder in (("A", "pop rivets"), ("B", "duct attachment to the channel")):
        bom = build_bom(repo, matrix, fid, "m:g")
        assert bom.complete is False and any(placeholder in r for r in bom.unresolved_roles)
        for ln in bom.lines:
            assert ln.quantity is None  # no quantity is documented, none is invented
            if ln.status == LineStatus.ARTICLE_CANDIDATES:
                assert ln.article_candidates and set(ln.engineering_sources) == set(ln.article_candidates)
                assert all(isinstance(s, EngineeringSource) for s in ln.engineering_sources.values())
            if ln.status == LineStatus.UNRESOLVED_PLACEHOLDER:
                assert ln.why_unresolved and not ln.article_candidates
        assert any(ln.status == LineStatus.OUT_OF_SCOPE and "anchor" in ln.role for ln in bom.lines)
    b = build_bom(repo, matrix, "B")
    nut = next(ln for ln in b.lines if "slide nut" in ln.role)
    assert all(v is None for v in nut.geometry_source.values())  # no dimensions -> no geometry, honestly
    ch = next(ln for ln in b.lines if "channel" in ln.role)
    assert set(ch.geometry_source.values()) == {"SIMPLIFIED_PROXY"}


# ------------------------------------------------------------------ geometric host vs engineered fixing host
def _cand():
    return GeometricHostCandidate(host_guid="g", host_model="arch", ifc_class="IfcSlab", distance_m=0.9)


def _cited(v, status):
    return Cited(value=v, source=EngineeringSource(manufacturer_id="m", document_id="d", extraction_method=ExtractionMethod.MANUAL_ENTRY,
                                                   verification_status=status))


def _evidence(status):
    return FixingEvidence(anchor_article="x", host_material=_cited("C20/25", status), host_thickness_mm=_cited(200.0, status),
                          host_condition=_cited("non-cracked", status), edge_and_axis_distances_ok=_cited(True, status),
                          anchor_allowed_load_n=_cited(1000.0, status), anchor_rod_compatibility=_cited("M10", status))


def test_a_geometric_candidate_is_never_an_engineered_host():
    c = _cand()
    a = assess_host(c)
    assert c.kind == FixingHostClass.GEOMETRIC_HOST_CANDIDATE and a.classification == FixingHostClass.GEOMETRIC_HOST_CANDIDATE
    assert a.can_be_engineered_fixing_host is False and any("anchor" in m for m in a.missing_evidence)
    with pytest.raises(HostPromotionError):
        promote_to_engineered(c, None)
    with pytest.raises(HostPromotionError):
        promote_to_engineered(c, _evidence(VerificationStatus.MACHINE_EXTRACTED))  # not human-verified
    ok = promote_to_engineered(c, _evidence(VerificationStatus.MANUAL_VERIFIED))
    assert ok.kind == FixingHostClass.ENGINEERED_FIXING_HOST and ok.candidate == c


def test_standard_evidence_cannot_promote_a_host():
    ev = _evidence(VerificationStatus.MANUAL_VERIFIED)
    ev.anchor_allowed_load_n.source.type = EngineeringSourceType.ENGINEERING_STANDARD
    with pytest.raises(HostPromotionError):
        promote_to_engineered(_cand(), ev)


def test_feasibility_report_yields_only_candidates():
    rep = {"samples": [{"hosts": {"slab_above": {"status": "OK", "host_guid": "a", "host_model": "arch", "host_class": "IfcSlab", "distance_m": 1.0},
                                  "beam": {"status": "NONE_WITHIN_RANGE"}}}]}
    cs = candidates_from_feasibility(rep)
    assert len(cs) == 1 and cs[0].kind == FixingHostClass.GEOMETRIC_HOST_CANDIDATE and "not evidence" in cs[0].statement


# ------------------------------------------------------------------ manual verification
def test_verification_queue_lists_the_critical_values(repo):
    q = build_queue(repo)
    subj = {i.subject for i in q}
    assert {"4125001.max_allowed_load_fa_z", "4125003.max_allowed_load_fa_z", "rule:walraven.duct_mass.non_insulated"} <= subj
    fa = next(i for i in q if i.subject == "4125001.max_allowed_load_fa_z")
    assert (fa.manufacturer, fa.document_id, fa.page, fa.extracted_value, fa.unit) == ("walraven", "walraven-f0515-bracket-rect-ductwork-en-uk", 1, "490.0", "N")
    assert fa.current_status == VerificationStatus.MACHINE_EXTRACTED and fa.table
    assert len({i.item_id for i in q}) == len(q)


def _fa_item(repo):
    return next(i for i in build_queue(repo) if i.subject == "4125001.max_allowed_load_fa_z")


def test_verified_decision_upgrades_status_without_touching_the_base_data(repo, tmp_path):
    log = VerificationLog(tmp_path / "v.json")
    log.record(_fa_item(repo).item_id, Decision.VERIFIED, "R. Researcher", "matches p.1")
    v = apply_verification(repo, log)
    assert v.products["4125001"].max_allowed_load_n.source.verification_status == VerificationStatus.MANUAL_VERIFIED
    assert v.products["4125001"].max_allowed_load_n.source.verification_ref
    assert repo.products["4125001"].max_allowed_load_n.source.verification_status == VerificationStatus.MACHINE_EXTRACTED  # original untouched
    assert next(r for r in v.rules if r.rule_id == "walraven.max_allowed_load.4125001").engineering_source.verification_status == VerificationStatus.MANUAL_VERIFIED
    # a field is only as good as its weakest required citation: Type Z is still machine-extracted
    assert build_evidence_matrix(v).families[0].get("support_member_capacity").status == EvidenceStatus.DOCUMENTED_MACHINE_EXTRACTED
    log.record(next(i for i in build_queue(repo) if i.subject == "4125003.max_allowed_load_fa_z").item_id, Decision.VERIFIED, "R. Researcher")
    assert build_evidence_matrix(apply_verification(repo, log)).families[0].get("support_member_capacity").status == EvidenceStatus.DOCUMENTED_VERIFIED


def test_corrected_values_keep_the_original_and_flow_into_calculations(repo, tmp_path):
    log = VerificationLog(tmp_path / "v.json")
    log.record(_fa_item(repo).item_id, Decision.CORRECTED, "R. Researcher", "datasheet says 480 N", corrected_value="480")
    v = apply_verification(repo, log)
    fa = v.products["4125001"].max_allowed_load_n
    assert fa.value == 480.0 and fa.source.original_value == "490.0" and fa.source.verification_note == "datasheet says 480 N"
    assert fa.source.verification_status == VerificationStatus.MANUAL_VERIFIED
    c = check_bracket(v, "4125001", 480.0, 1)
    assert c.result.utilisation == pytest.approx(1.0)  # uses the corrected capacity
    assert check_bracket(repo, "4125001", 480.0, 1).result.utilisation == pytest.approx(480 / 490)  # base still 490


def test_corrected_table_cells_are_recorded_with_their_originals(repo, tmp_path):
    item = next(i for i in build_queue(repo) if i.subject == "rule:walraven.duct_mass.non_insulated")
    log = VerificationLog(tmp_path / "v.json")
    log.record(item.item_id, Decision.CORRECTED, "R. Researcher", "cell misread", corrected_cells={"500,500": 18.5})
    v = apply_verification(repo, log)
    rule = next(r for r in v.rules if r.rule_id == "walraven.duct_mass.non_insulated")
    assert next(c for c in rule.table["cells"] if (c["B_mm"], c["H_mm"]) == (500, 500))["kg_per_m"] == 18.5
    assert rule.table["corrected_cells"] == [{"key": "500,500", "original": 18.0, "corrected": 18.5}]
    assert rule.engineering_source.original_value.startswith("table digest")


def test_rejected_values_become_not_documented(repo, tmp_path):
    log = VerificationLog(tmp_path / "v.json")
    log.record(_fa_item(repo).item_id, Decision.REJECTED, "R. Researcher", "not on the page")
    v = apply_verification(repo, log)
    assert v.products["4125001"].max_allowed_load_n.source.verification_status == VerificationStatus.REJECTED
    assert build_evidence_matrix(v).families[0].get("support_member_capacity").status == EvidenceStatus.NOT_DOCUMENTED  # weakest citation rules


def test_verification_history_is_append_only_and_tamper_evident(repo, tmp_path):
    p = tmp_path / "v.json"
    log = VerificationLog(p)
    iid = _fa_item(repo).item_id
    log.record(iid, Decision.REJECTED, "A", "first look")
    log.record(iid, Decision.CORRECTED, "B", "second look", corrected_value="480")
    log.record(iid, Decision.VERIFIED, "C", "third look")
    h = log.history(iid)
    assert [e.decision for e in h] == [Decision.REJECTED, Decision.CORRECTED, Decision.VERIFIED]  # nothing overwritten
    assert log.latest()[iid].decision == Decision.VERIFIED
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["entries"][0]["note"] = "edited afterwards"
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="altered"):
        VerificationLog(p).entries()
    raw = json.loads(json.dumps(raw))
    raw["entries"][0]["note"] = "first look"
    del raw["entries"][1]  # deleting history is detected too
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError):
        VerificationLog(p).entries()


def test_decision_input_rules(repo, tmp_path):
    log = VerificationLog(tmp_path / "v.json")
    iid = _fa_item(repo).item_id
    with pytest.raises(ValueError):
        log.record(iid, Decision.CORRECTED, "A")  # no corrected value
    with pytest.raises(ValueError):
        log.record(iid, Decision.VERIFIED, "A", corrected_value="1")  # only CORRECTED may carry a value
    with pytest.raises(ValueError):
        log.record(iid, Decision.VERIFIED, "")  # verifier required


# ------------------------------------------------------------------ ingestion
def test_load_table_parser_handles_spaced_digits_and_hyphens():
    page = ("L (mm) 21 | L\n"
            "2 0 0    2 , 9 8 1    3 , 5 7 6    4 , 0 0 9    8 , 0 3 2    1 0 , 1 7 0    1 1 , 7 4 8    1 3 , 7 0 6    2 2 , 5 3 3    3 5 , 2 9 2    3 , 8 2 0    7 , 0 0 0    1 1 , 5 0 2\n"
            "3,800   -   -   -   128   158   181   289   602   1,308   129   1,018   3,464\n")
    rows = s35._parse_load_page(page)
    assert rows[200][0] == 2981 and rows[200][-1] == 11502 and rows[3800][:3] == [None, None, None] and rows[3800][-1] == 3464


def test_edition_conflict_is_recorded_not_resolved(repo):
    r = next(x for x in repo.rules if x.rule_id.endswith("edition_conflict"))
    diffs = [c["difference_pct"] for c in r.table["comparison"]]
    assert diffs and all(18 < d < 28 for d in diffs)
    assert "NOT decided here" in r.table["note"]


@pytest.mark.skipif(not (ROOT / "data/manufacturers/walraven/documents" / s35.FILES35[s35.DOC_STRUT_INT]).exists(),
                    reason="manufacturer PDFs are not redistributed; fetch them per the manifest")
def test_channel_tables_from_the_real_pdf_are_complete():
    t = s35.extract_channel_tables(ROOT / "data/manufacturers/walraven/documents" / s35.FILES35[s35.DOC_STRUT_INT])
    assert {k: v["n_cells"] for k, v in t["tables"].items()} == {k: 360 for k in ("CENTRAL_POINT_LOAD", "TWO_EQUAL_LOADS", "THREE_EQUAL_LOADS", "UNIFORMLY_DISTRIBUTED_LOAD")}
    assert t["section_properties"]["41|H"]["weight_kg_per_m"] == 2.526 and t["calculation_basis"]["kg_to_n"] == 9.8
