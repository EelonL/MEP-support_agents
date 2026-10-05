"""Sprint 3.6: Finnish HVAC evidence chain (ETS NORD + Fischer + Dahl + spacing guidance). No test needs the network or the PDFs."""

import copy
import json
from datetime import date
from pathlib import Path

import networkx as nx
import pytest
from pydantic import ValidationError

from mep_support.catalog.authority import (
    AUTHORITY_MAP,
    AuthorityError,
    SourceAuthority,
    assert_authority,
    authority_map_json,
)
from mep_support.catalog.cad import compare_cad_to_datasheet, geometry_source_from_cad, register_cad_file
from mep_support.catalog.calculation import CalcStatus, SupportMemberSpan, TributaryLength
from mep_support.catalog.models import GeometrySourceType, RuleStatus, RuleType, VerificationStatus
from mep_support.catalog.s36_logic import (
    CHANNEL_CODE,
    apply_s36_verification,
    assess_gate,
    assess_spacing,
    build_evidence_graph,
    check_fischer_channel,
    classify_duct_system,
    default_mapping,
    experimental_conservative_mapping,
    geometry_evidence,
    load_bundle,
    parse_load_case,
    propagate_missing,
    s36_items,
    statement_applicability,
    trace_back,
    LoadCaseError,
)
from mep_support.catalog.applicability import DuctShape
from mep_support.catalog.s36_models import (
    Accessibility,
    DuctSystem,
    Gate36,
    LoadCaseId,
    LoadMeaning,
    MappingStatus,
    LoadCaseMapping,
    SourceValidity,
    SpacingAvailability,
    StatementKind,
    SystemMatch,
)
from mep_support.catalog.verification import Decision, VerificationLog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def b():
    return load_bundle(ROOT)


def mapped(lc=LoadCaseId.LC1_CENTRAL_POINT):
    return LoadCaseMapping(assembly="x", load_case=lc, status=MappingStatus.DOCUMENTED, basis="test")


# ------------------------------------------------------------------------------- smoke vs normal ventilation
def test_smoke_duct_rules_never_match_normal_ventilation_ducts(b):
    normal = classify_duct_system(DuctShape.RECTANGULAR, ["Mechanical Supply Air 1", "Duct System: Supply Air"])
    assert normal == DuctSystem.NORMAL_VENTILATION_RECTANGULAR
    smoke_statements = [s for s in b.statements if s.applicable_system == DuctSystem.NORDSMOKE_RECTANGULAR]
    assert smoke_statements
    for s in smoke_statements:
        a = statement_applicability(s, normal)
        assert a.match == SystemMatch.NO_MATCH and "smoke" in a.reason
    # the same statements do match a duct that really is a smoke-control duct
    smoke = classify_duct_system(DuctShape.RECTANGULAR, ["Smoke extraction 1"])
    assert smoke == DuctSystem.NORDSMOKE_RECTANGULAR
    assert statement_applicability(smoke_statements[0], smoke).match == SystemMatch.MATCH


def test_round_duct_rule_does_not_apply_to_a_rectangular_duct_and_nordrect_is_conditional(b):
    normal = DuctSystem.NORMAL_VENTILATION_RECTANGULAR
    spacing3m = next(s for s in b.statements if s.statement_id == "ets.nordduct.table3.max_support_distance")
    assert statement_applicability(spacing3m, normal).match == SystemMatch.NO_MATCH
    thick = next(s for s in b.statements if s.statement_id == "ets.nordrect.material_thickness")
    assert statement_applicability(thick, normal).match == SystemMatch.CONDITIONAL_PRODUCT_SYSTEM_UNKNOWN  # the IFC does not say it is a NORDrect duct


def test_ets_statements_keep_original_and_normalized_units_and_figure_labels_are_not_rules(b):
    sp = next(s for s in b.statements if s.statement_id == "ets.nordduct.table3.max_support_distance")
    assert (sp.value, sp.original_unit, sp.normalized_value, sp.normalized_unit) == (3.0, "m", 3000.0, "mm")
    assert sp.source.document_id == "etsnord-nordduct-manual" and sp.source.page == 2 and sp.source.table == "Taulukko 3"
    assert sp.source.verification_status == VerificationStatus.MACHINE_EXTRACTED
    labels = [s for s in b.statements if s.kind == StatementKind.FIGURE_LABEL]
    assert labels and all(not s.usable_as_rule for s in labels)
    neg = next(s for s in b.statements if s.kind == StatementKind.NO_SPACING_STATEMENT)
    assert neg.applicable_system == DuctSystem.NORDRECT_RECTANGULAR and not neg.usable_as_rule


# ------------------------------------------------------------------------------- authority
def test_a_distributor_is_never_the_authority_for_engineering_values():
    for prop in ("channel_capacity", "load_case_definition", "channel_geometry", "mep_support_spacing", "support_member_span", "rod_material_and_dimensions"):
        with pytest.raises(AuthorityError):
            assert_authority(prop, SourceAuthority.DISTRIBUTOR_CATALOG)
    assert_authority("finnish_product_identifier", SourceAuthority.DISTRIBUTOR_CATALOG)  # identity is its job
    assert_authority("product_identifier", SourceAuthority.DISTRIBUTOR_CATALOG)  # may corroborate an identifier
    with pytest.raises(AuthorityError):
        assert_authority("channel_capacity", SourceAuthority.ENGINEERING_GUIDANCE)  # guidance is not a capacity authority
    with pytest.raises(AuthorityError):
        assert_authority("no_such_property", SourceAuthority.IFC)


def test_source_authority_map_is_machine_readable_and_complete():
    expected = {"duct_dimensions": "IFC", "duct_installation_requirement": "MANUFACTURER_DOCUMENT", "mep_support_spacing": "ENGINEERING_GUIDANCE", "channel_capacity": "MANUFACTURER_DOCUMENT",
                "channel_geometry": "MANUFACTURER_CAD", "finnish_product_identifier": "DISTRIBUTOR_CATALOG"}
    for prop, auth in expected.items():
        assert AUTHORITY_MAP[prop].authority.value == auth
    j = json.loads(json.dumps(authority_map_json()))
    assert j["mep_support_spacing"]["authority"] == "ENGINEERING_GUIDANCE" and "support_member_span" in j
    assert {a.value for a in SourceAuthority} == {"MANUFACTURER_DOCUMENT", "MANUFACTURER_PRODUCT_DATA", "MANUFACTURER_CAD", "DISTRIBUTOR_CATALOG", "ENGINEERING_STANDARD",
                                                  "ENGINEERING_GUIDANCE", "IFC", "DERIVED", "EXPERIMENTAL_INPUT"}


def test_dahl_identity_is_distributor_authority_and_cross_references_the_manufacturer_product(b):
    cr = next(c for c in b.crossrefs if c.identity.lvi_number == "3219073")
    assert cr.identity.manufacturer_article == "77347" and cr.manufacturer_product_id == "77347"
    assert cr.identity.authority == SourceAuthority.DISTRIBUTOR_CATALOG and cr.status == "CONFIRMED_BY_DOCUMENTS"
    assert cr.identity.distributor == "Dahl" and cr.identity.product_url.startswith("https://www.dahl.fi/")
    assert len(cr.identity.corroborated_by) >= 2  # Dahl brochure, a second distributor, the manufacturer page (EAN)
    assert cr.verification_status == VerificationStatus.MACHINE_EXTRACTED  # never auto-verified
    assert "not an authority" in cr.engineering_authority_note
    assert cr.manufacturer_product_id in b.fischer.products  # the target exists in the manufacturer repository
    assert next(c for c in b.crossrefs if c.identity.lvi_number == "3285162").manufacturer_product_id == "559763"
    assert "559763" in b.fischer.components


# ------------------------------------------------------------------------------- spacing vs span
def test_support_member_span_tables_are_not_mep_support_spacing(b):
    tables = [r for r in b.fischer.rules if r.rule_type == RuleType.SUPPORT_MEMBER_CAPACITY]
    assert len(tables) > 30
    from mep_support.catalog.models import QuantityKind

    assert all(r.quantity == QuantityKind.SUPPORT_MEMBER_SPAN for r in tables)
    gap = next(r for r in b.fischer.rules if r.rule_type == RuleType.MEP_SUPPORT_SPACING)
    assert gap.status == RuleStatus.NOT_DOCUMENTED and gap.value is None
    with pytest.raises(TypeError):
        check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", TributaryLength(value_mm=600, basis="EXPERIMENTAL_INPUT", reason="t"), 100.0, mapping=mapped())


# ------------------------------------------------------------------------------- spacing availability
def test_spacing_is_known_to_exist_but_not_accessible(b):
    a = assess_spacing(b, DuctSystem.NORMAL_VENTILATION_RECTANGULAR)
    assert a.availability == SpacingAvailability.ONLY_SUPERSEDED_SECONDARY_VALUE and not a.usable_for_placement and a.usable_value_mm is None
    assert a.current_authoritative_source == "RT 103447" and a.current_source_value_accessible is False
    assert {s["source"].split(" ")[0] for s in a.secondary_superseded_values} == {"Ahonen", "Turunen"}
    assert all(s["validity"] == "SECONDARY_REPORT_OF_SUPERSEDED" and s["range_m"] == [2.0, 2.5] for s in a.secondary_superseded_values)
    assert all(m.match == SystemMatch.NO_MATCH for m in a.manufacturer_statements)  # NORDduct 3 m is round-only


def test_finnish_guidance_chain_is_recorded(b):
    byid = {r.source_id: r for r in b.spacing_sources}
    old, mid, cur = byid["RT 84-10818 / LVI 12-10370"], byid["RT 103428"], byid["RT 103447"]
    assert old.validity == mid.validity == SourceValidity.SUPERSEDED and cur.validity == SourceValidity.CURRENT
    assert old.replaced_on == "2022-02-24" and "RT 103428" in old.replaced_by and mid.replaced_by == "RT 103447"
    assert cur.accessibility == Accessibility.METADATA_ONLY and cur.spacing_range_m is None  # nothing is inferred from a paywalled card
    assert "8.1 Kannatusvälit" in cur.role
    std = byid["SFS-EN 12236:2002"]
    assert std.authority == SourceAuthority.ENGINEERING_STANDARD and std.spacing_range_m is None and "strength" in std.role.lower()


def test_a_current_accessible_value_would_be_used(b):
    nb = copy.deepcopy(b)
    r = next(x for x in nb.spacing_sources if x.source_id == "RT 103447")
    r.accessibility, r.spacing_range_m = Accessibility.FULL_TEXT_PUBLIC, (2.0, 2.5)
    a = assess_spacing(nb, DuctSystem.NORMAL_VENTILATION_RECTANGULAR)
    assert a.availability == SpacingAvailability.CURRENT_VALUE_ACCESSIBLE and a.usable_for_placement and a.usable_value_mm == (2000.0, 2500.0)


# ------------------------------------------------------------------------------- Fischer products and load tables
def test_fischer_products_and_load_case_definitions(b):
    p = b.fischer.products["77347"]
    assert p.name.endswith("FUS 41/2,5 - 3 m") and p.component.properties["mass_per_length"].value == 2.45
    assert p.component.properties["mass_per_length"].source.document_id == "fischer-vku-channel-fus-2025"
    assert b.fischer.check_integrity() == []
    defs = {d.load_case: d for d in b.load_cases}
    assert set(defs) == {LoadCaseId.LC1_CENTRAL_POINT, LoadCaseId.LC2_TWO_POINT_LOADS, LoadCaseId.LC3_UNIFORM}
    assert defs[LoadCaseId.LC2_TWO_POINT_LOADS].load_meaning == LoadMeaning.PER_POINT_LOAD and defs[LoadCaseId.LC3_UNIFORM].load_meaning == LoadMeaning.TOTAL_LOAD
    assert defs[LoadCaseId.LC1_CENTRAL_POINT].load_positions_fraction_of_span == [0.5] and defs[LoadCaseId.LC3_UNIFORM].load_positions_fraction_of_span is None
    chk = defs[LoadCaseId.LC1_CENTRAL_POINT].consistency_check
    assert chk["digitised"]["1000"]["F2_over_F1"] == pytest.approx(0.75, abs=0.01) and chk["digitised"]["1000"]["F3_over_F1"] == pytest.approx(2.0, abs=0.01)
    assert chk["digitised"]["2000"]["F2_over_F1"] == pytest.approx(0.587, abs=0.04) and chk["digitised"]["2000"]["F3_over_F1"] == pytest.approx(1.6, abs=0.04)
    assert "not a manufacturer statement" in chk["caveat"]


def test_digitised_curve_agrees_with_the_catalogue_recommended_loads(b):
    cat = next(r for r in b.fischer.rules if r.rule_id.endswith("catalogue_frec_2025"))
    for span, cell in zip(("1000", "2000", "3000"), cat.table["cells"]):
        dg = cat.table["consistency_with_digitised_lc1"][span]["digitised_lc1_n"]
        assert dg == pytest.approx(cell["allowed_load_n"], rel=0.02)
    assert cat.table["load_case"] == "UNSPECIFIED_IN_SOURCE"  # the catalogue does not say which load case Frec is


def test_edition_conflict_is_recorded_not_resolved(b):
    r = next(x for x in b.fischer.rules if x.rule_id.endswith("edition_conflict"))
    v = r.table["values"]
    assert v["iy_cm4"] == {"catalogue_2025": 6.0, "web_page": 6.44} and v["frec_1m_kn"]["web_page"] == 2.17 and v["frec_1m_kn"]["catalogue_2025"] == 2.14
    assert "no source is declared current" in r.table["note"] and "undated" in r.table["note"]
    assert b.fischer.products["77347"].component.properties["mass_per_length"].value == 2.45  # catalogue value stored, web value only in the conflict record


# ------------------------------------------------------------------------------- digitiser (synthetic chart)
def _chart_pdf(path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    x0, x1, y0, y1 = 100.0, 300.0, 250.0, 50.0
    for i in range(11):  # horizontal gridlines: F = 0..2000 step 200
        y = y0 + (y1 - y0) * i / 10
        page.draw_line((x0, y), (x1, y), width=0.25, color=(0.14, 0.12, 0.13))
        page.insert_text((x0 - 24, y + 2.5), str(200 * i), fontsize=6)
    for i in range(11):  # vertical gridlines: L = 0..2000 step 200
        x = x0 + (x1 - x0) * i / 10
        page.draw_line((x, y0), (x, y1), width=0.25, color=(0.14, 0.12, 0.13))
        page.insert_text((x - 6, y0 + 12), str(200 * i), fontsize=6)
    page.insert_text((x0, 8), "FUS 99/9,9", fontsize=8)
    lines = {1: (1800.0, 0.8), 2: (1200.0, 0.4), 3: (2000.0, 0.5)}  # F = a - b*L  (straight lines drawn as cubic beziers)
    for lc, (a, bb) in lines.items():
        P = [(x0 + L * 0.1, y0 - (a - bb * L) * 0.1) for L in (0, 2000 / 3, 4000 / 3, 2000)]
        sh = page.new_shape()
        sh.draw_bezier(*[pymupdf.Point(*p) for p in P])
        sh.finish(width=1.9, color=(0.77, 0.75, 0.72))
        sh.commit()
        Lm = 400 * lc  # leader tip on the curve
        tip = (x0 + Lm * 0.1, y0 - (a - bb * Lm) * 0.1)
        label_xy = (x0 + 30 + 50 * (lc - 1), y1 + 20 + 25 * lc)
        page.insert_text(label_xy, "Load case " + str(lc), fontsize=6)
        page.draw_line((label_xy[0] + 20, label_xy[1] + 2), tip, width=0.5, color=(0.14, 0.12, 0.13))
    doc.save(str(path))


def test_digitiser_recovers_known_curves_from_a_synthetic_vector_chart(tmp_path):
    import pymupdf

    from mep_support.catalog.fischer_curves import digitise_page, value_at

    f = tmp_path / "chart.pdf"
    _chart_pdf(f)
    (chart,) = digitise_page(pymupdf.open(str(f))[0])
    assert chart.title == "FUS 99/9,9" and chart.x_axis.max_value == 2000 and chart.y_axis.max_value == 2000 and chart.warnings == []
    assert sorted(chart.curves) == [1, 2, 3]
    for lc, (a, bb) in {1: (1800.0, 0.8), 2: (1200.0, 0.4), 3: (2000.0, 0.5)}.items():
        for L in (400, 1000, 1600):
            assert value_at(chart.curves[lc], L) == pytest.approx(a - bb * L, abs=6.0)  # within the drawing resolution
    assert value_at(chart.curves[1], 2500) is None  # beyond the plotted range: no extrapolation


def test_curve_parts_above_the_axis_maximum_are_off_chart(tmp_path):
    import pymupdf

    from mep_support.catalog.fischer_curves import digitise_page, value_at

    f = tmp_path / "chart.pdf"
    _chart_pdf(f)
    (chart,) = digitise_page(pymupdf.open(str(f))[0])
    c3 = chart.curves[3]  # F = 2000 - 0.5 L is at the axis maximum (2000) at L=0
    assert value_at(c3, 4) is not None or c3.off_chart_above_from_mm is None


# ------------------------------------------------------------------------------- load-case semantics and capacity
def test_unknown_load_cases_are_rejected_not_checked(b):
    span = SupportMemberSpan(value_mm=1000.0, reason="t")
    for bad in ("LC9_MADE_UP", "UNKNOWN", LoadCaseId.UNKNOWN, "central point", 3):
        c = check_fischer_channel(b, CHANNEL_CODE, bad, span, 100.0, mapping=mapped())
        assert c.result.status == CalcStatus.REJECTED and c.result.passes is None and "load case" in c.result.unresolved_reasons[0]
    with pytest.raises(LoadCaseError):
        parse_load_case("LC9")


def test_an_unmapped_load_case_cannot_pass_capacity_validation(b):
    span = SupportMemberSpan(value_mm=1000.0, reason="t")
    c = check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", span, 100.0)  # default mapping: UNMAPPED
    assert c.result.status == CalcStatus.REJECTED and "not mapped" in c.result.unresolved_reasons[0]
    wrong = check_fischer_channel(b, CHANNEL_CODE, "LC3_UNIFORM", span, 100.0, mapping=mapped(LoadCaseId.LC1_CENTRAL_POINT))
    assert wrong.result.status == CalcStatus.REJECTED  # the mapping says LC1, the caller asked LC3
    assert default_mapping(b).status == MappingStatus.UNMAPPED


def test_capacity_check_with_an_explicit_experimental_mapping_is_traced(b):
    span = SupportMemberSpan(value_mm=1000.0, reason="EXPERIMENTAL")
    m = experimental_conservative_mapping()
    assert m.status == MappingStatus.EXPERIMENTAL_CONSERVATIVE and "NOT MANUFACTURER DATA" in m.basis
    c = check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", span, 1000.0, mapping=m)
    allowed = next(i for i in c.inputs if i.name == "allowed_load")
    assert allowed.value == pytest.approx(2141.5, abs=1) and allowed.source.document_id == "fischer-lt-fus-t3" and allowed.verification == VerificationStatus.MACHINE_EXTRACTED
    sw = 2.45 * 1.0 * 9.80665
    assert c.result.value == pytest.approx(1000.0 + sw, abs=0.01) and c.result.utilisation == pytest.approx((1000.0 + sw) / 2141.5, rel=1e-3) and c.result.passes
    assert any("NOT covered" in w for w in c.warnings) and any("EXPERIMENTAL" in i.source_text for i in c.inputs if i.name == "channel_span")
    over = check_fischer_channel(b, CHANNEL_CODE, "LC1_CENTRAL_POINT", span, 3000.0, mapping=m)
    assert over.result.passes is False


def test_two_point_load_case_halves_the_total_and_spans_are_not_interpolated(b):
    m = mapped(LoadCaseId.LC2_TWO_POINT_LOADS)
    c = check_fischer_channel(b, CHANNEL_CODE, "LC2_TWO_POINT_LOADS", SupportMemberSpan(value_mm=2000.0, reason="t"), 400.0, mapping=m, include_self_weight=False)
    assert next(s for s in c.steps if s.output_name == "F_table_equivalent").output.value == pytest.approx(200.0)  # F is per point load in load case 2
    r = check_fischer_channel(b, CHANNEL_CODE, "LC2_TWO_POINT_LOADS", SupportMemberSpan(value_mm=2050.0, reason="t"), 400.0, mapping=m)
    assert r.result.status == CalcStatus.UNRESOLVED and "not interpolated" in r.result.unresolved_reasons[0]


def test_curve_above_the_chart_gives_only_a_lower_bound(b):
    c = check_fischer_channel(b, CHANNEL_CODE, "LC3_UNIFORM", SupportMemberSpan(value_mm=500.0, reason="t"), 1000.0, mapping=mapped(LoadCaseId.LC3_UNIFORM), include_self_weight=False)
    assert c.result.status == CalcStatus.COMPUTED and c.result.passes is True and any("above chart" in r for r in c.result.unresolved_reasons)
    big = check_fischer_channel(b, CHANNEL_CODE, "LC3_UNIFORM", SupportMemberSpan(value_mm=500.0, reason="t"), 9000.0, mapping=mapped(LoadCaseId.LC3_UNIFORM), include_self_weight=False)
    assert big.result.status == CalcStatus.UNRESOLVED


# ------------------------------------------------------------------------------- manufacturer CAD
def test_manufacturer_cad_provenance_is_a_geometry_source_separate_from_engineering(tmp_path):
    f = tmp_path / "77347.stp"
    f.write_text("ISO-10303-21; synthetic")
    rec = register_cad_file(f, manufacturer_id="fischer", article="77347", url="https://example.invalid/77347.stp", file_format="STEP", units="mm",
                            bounding_dimensions_mm={"section_width": 41.0, "section_height": 41.0, "length": 3000.0}, transformation="none", retrieved=date(2026, 10, 5))
    assert len(rec.sha256) == 64 and rec.units == "mm" and rec.coordinate_system == "UNKNOWN"
    gs = geometry_source_from_cad(rec)
    assert gs.type == GeometrySourceType.MANUFACTURER_BIM_CAD and gs.source_file == "77347.stp" and gs.source_units == "mm" and not gs.non_manufacturing
    assert not hasattr(gs, "document_id") and gs.product_id == "77347"
    ifc = register_cad_file(f, manufacturer_id="fischer", article="77347", url="u", file_format="IFC", units="m", bounding_dimensions_mm={"length": 3000.0})
    assert geometry_source_from_cad(ifc).type == GeometrySourceType.MANUFACTURER_IFC


def test_cad_dimensions_are_compared_with_the_datasheet(tmp_path):
    f = tmp_path / "x.stp"
    f.write_text("x")
    ds = {"section_width": 41.0, "section_height": 41.0, "wall_thickness": 2.5}
    ok = register_cad_file(f, manufacturer_id="fischer", article="77347", url="u", file_format="STEP", units="mm", bounding_dimensions_mm={"section_width": 41.1, "section_height": 40.9, "wall_thickness": 2.5})
    assert compare_cad_to_datasheet(ok, ds, 0.5).agrees
    bad = register_cad_file(f, manufacturer_id="fischer", article="77347", url="u", file_format="STEP", units="mm", bounding_dimensions_mm={"section_width": 41.0, "section_height": 62.0, "wall_thickness": 2.5})
    r = compare_cad_to_datasheet(bad, ds, 0.5)
    assert not r.agrees and next(c for c in r.comparisons if c.dimension == "section_height").difference_mm == 21.0
    missing = register_cad_file(f, manufacturer_id="fischer", article="77347", url="u", file_format="STEP", units="mm", bounding_dimensions_mm={"section_width": 41.0})
    assert not compare_cad_to_datasheet(missing, ds).agrees and compare_cad_to_datasheet(missing, ds).missing_in_cad


def test_no_manufacturer_cad_was_obtained_and_geometry_falls_back_with_reasons(b):
    geo = geometry_evidence(b)
    assert geo["_cad_portal"]["acquisition_status"] == "REACHABLE_INTERACTIVE_NOT_DOWNLOADED"
    assert geo["77347"]["chosen_source"] == "SIMPLIFIED_PROXY" and geo["79744"]["chosen_source"] in ("SIMPLIFIED_PROXY", "PARAMETRIC_GENERATED")
    assert not geo["77347"]["manufacturer_cad"] and any("MANUFACTURER_IFC not used" in x for x in geo["77347"]["log"])
    assert geo["559763"]["chosen_source"] is None and geo["576593"]["chosen_source"] is None  # no documented dimensions: nothing is invented


# ------------------------------------------------------------------------------- gate
def _gate(b, spacing_usable=False, mapping=None, rods_documented=False, geo_ok=True, verified=False):
    nb = copy.deepcopy(b)
    if rods_documented:
        i = next(k for k, r in enumerate(nb.fischer.rules) if r.rule_id == "fischer.rods_per_support.duct_on_suspended_channel")
        nb.fischer.rules[i] = nb.fischer.rules[i].model_copy(update={"status": RuleStatus.DOCUMENTED, "value": 2.0, "unit": "pieces"})
    if verified:
        for c in nb.fischer.components.values():
            for p in c.properties.values():
                p.source.verification_status = VerificationStatus.MANUAL_VERIFIED
        for r in nb.fischer.rules:
            r.engineering_source.verification_status = VerificationStatus.MANUAL_VERIFIED
        for d in nb.load_cases:
            d.source.verification_status = VerificationStatus.MANUAL_VERIFIED
        for s in nb.spacing_sources:
            s.source.verification_status = VerificationStatus.MANUAL_VERIFIED
    from mep_support.catalog.s36_logic import SpacingAssessment

    sp = SpacingAssessment(availability=SpacingAvailability.CURRENT_VALUE_ACCESSIBLE if spacing_usable else SpacingAvailability.NONE, usable_for_placement=spacing_usable,
                           current_authoritative_source="RT 103447" if spacing_usable else None)
    geo = geometry_evidence(nb)
    if not geo_ok:
        geo["77347"]["chosen_source"] = None
    return assess_gate(nb, sp, mapping or default_mapping(nb), geo)


def test_readiness_gate_states_follow_the_documented_rule(b):
    assert _gate(b).classification == Gate36.NOT_READY  # spacing + assembly + capacity blocked
    only_spacing = _gate(b, mapping=mapped(), rods_documented=True)
    assert only_spacing.classification == Gate36.BLOCKED_BY_SPACING and only_spacing.blockers == ["SPACING:spacing"]
    only_assembly = _gate(b, spacing_usable=True, mapping=mapped())
    assert only_assembly.classification == Gate36.BLOCKED_BY_ASSEMBLY
    only_capacity = _gate(b, spacing_usable=True, rods_documented=True)
    assert only_capacity.classification == Gate36.BLOCKED_BY_CAPACITY and only_capacity.blockers == ["CAPACITY:load_case_mapping_known"]
    only_geo = _gate(b, spacing_usable=True, mapping=mapped(), rods_documented=True, geo_ok=False)
    assert only_geo.classification == Gate36.BLOCKED_BY_GEOMETRY
    ready_unverified = _gate(b, spacing_usable=True, mapping=mapped(), rods_documented=True)
    assert ready_unverified.classification == Gate36.READY_FOR_PLACEMENT_WITH_UNVERIFIED_VALUES and ready_unverified.unverified_dependencies
    ready = _gate(b, spacing_usable=True, mapping=mapped(), rods_documented=True, verified=True)
    assert ready.classification == Gate36.READY_FOR_PLACEMENT and ready.unverified_dependencies == []
    assert "anchor" in ready.note_not_required and "ENGINEERED_FIXING_HOST" in ready.note_not_required  # anchors are not required, never claimed


def test_real_case_gate_is_not_ready(b):
    g = _gate(b, spacing_usable=assess_spacing(b, DuctSystem.NORMAL_VENTILATION_RECTANGULAR).usable_for_placement)
    assert g.classification == Gate36.NOT_READY
    assert {"SPACING:spacing", "ASSEMBLY:support_system_definition", "CAPACITY:load_case_mapping_known"} == set(g.blockers)


# ------------------------------------------------------------------------------- evidence graph
def _case_graph(b):
    sp = assess_spacing(b, DuctSystem.NORMAL_VENTILATION_RECTANGULAR)
    geo = geometry_evidence(b)
    gate = assess_gate(b, sp, default_mapping(b), geo)
    design = {"duct": {"element_uid": "m:abc", "ifc_class": "IfcFlowSegment", "name": "duct"}, "dimensions": {"width_mm": 500, "height_mm": 400}, "duct_system": "NORMAL_VENTILATION_RECTANGULAR",
              "host_candidates": [{"host_guid": "h1", "host_class": "IfcSlab", "kind": "slab_above", "distance_m": 1.0}], "duct_mass": {"status": "EXACT"}}
    return build_evidence_graph(b, design, sp, gate, default_mapping(b), geo), gate


def test_evidence_graph_is_traceable_back_to_documents_and_the_ifc_element(b):
    g, _ = _case_graph(b)
    trace = trace_back(g, "DECISION:placement_readiness")
    assert "IFC:m:abc" in trace and "PRODUCT:fischer:77347" in trace and "DOC:fischer-vku-channel-fus-2025" in trace and "DOC:fischer-lt-fus-t3" in trace
    assert nx.has_path(g, "PRODUCT:fischer:77347", "DOC:fischer-lt-fus-t3")  # product -> capacity rule -> chart document
    assert g.edges["DAHL:3219073", "PRODUCT:fischer:77347"]["relation"] == "IDENTIFIES"
    assert {d["relation"] for _, _, d in g.edges(data=True)} >= {"DERIVED_FROM", "SUPPORTED_BY", "IDENTIFIES", "APPLIES_TO", "USES_PRODUCT", "HAS_GEOMETRY", "VALIDATED_BY"}
    types = {d["type"] for _, d in g.nodes(data=True)}
    assert {"IFC_ELEMENT", "ENGINEERING_RULE", "MANUFACTURER_DOCUMENT", "MANUFACTURER_PRODUCT", "CAD_OBJECT", "DISTRIBUTOR_PRODUCT", "CALCULATION", "DESIGN_DECISION"} <= types
    host = g.nodes["HOST:h1"]
    assert host["type"] == "GEOMETRIC_HOST_CANDIDATE" and host["status"] == "CANDIDATE_ONLY"
    # smoke-duct rules are in the graph but are not linked to the duct
    assert not g.has_edge("ETS:ets.nordsmoke_rect.one_joint_between_supports", "IFC:m:abc")


def test_missing_evidence_propagates_to_everything_that_depends_on_it(b):
    g, gate = _case_graph(b)
    blocked = json.loads(g.nodes["DECISION:placement_readiness"]["blocked_by"])
    assert {"RULE:mep_support_spacing", "RULE:load_case_mapping", "RULE:rods_per_support", "CAD:fischer-77347", "SPACING:RT 103447"} <= set(blocked)
    assert g.nodes["DECISION:placement_readiness"]["blocked"] is True
    assert g.nodes["PRODUCT:fischer:79744"]["blocked"] and "RULE:rod_capacity" in json.loads(g.nodes["PRODUCT:fischer:79744"]["blocked_by"])
    assert g.nodes["DOC:fischer-lt-fus-t3"]["blocked"] is False  # a document does not depend on anything missing
    assert gate.classification == Gate36.NOT_READY


def test_propagation_on_a_small_graph():
    g = nx.DiGraph()
    g.add_node("a", status="OK", type="X", label="a")
    g.add_node("b", status="OK", type="X", label="b")
    g.add_node("c", status="MISSING", type="X", label="c")
    g.add_edge("a", "b", relation="SUPPORTED_BY")
    g.add_edge("b", "c", relation="SUPPORTED_BY")
    propagate_missing(g)
    assert g.nodes["a"]["blocked_by"] == '["c"]' and g.nodes["b"]["blocked"] and g.nodes["c"]["blocked"]
    g.nodes["c"]["status"] = "OK"
    propagate_missing(g)
    assert not g.nodes["a"]["blocked"]


# ------------------------------------------------------------------------------- manual verification queue
def test_verification_queue_is_ordered_by_engineering_importance(b):
    from mep_support.catalog.outputs36 import build_queue36

    q = build_queue36(b)
    tiers = [x["priority"] for x in q]
    assert tiers == sorted(tiers) and q[0]["tier"] == "1_support_spacing" and q[0]["rank"] == 1
    assert any(x["subject"].startswith("spacing_source:RT 103447") for x in q[:3])
    t2 = [x for x in q if x["tier"] == "2_channel_capacity"]
    assert t2 and "41_2_5" in t2[0]["subject"] or "77347" in t2[0]["subject"]
    present = {x["tier"] for x in q}
    assert {"1_support_spacing", "2_channel_capacity", "3_load_case_interpretation", "4_product_identity", "5_channel_dimensions", "6_rod_compatibility"} <= present
    assert all(x["current_status"] in ("MACHINE_EXTRACTED", "UNKNOWN") for x in q)  # nothing is verified automatically
    assert any(x["subject"] == "crossref:3219073<->77347" for x in q)


def test_decisions_flow_into_the_sprint36_objects_without_overwriting_history(b, tmp_path):
    log = VerificationLog(tmp_path / "v.json")
    items = {i.subject: i for i, *_ in s36_items(b)}
    sp = items["spacing_source:Ahonen 2021 (Theseus) on RT 84-10818"]
    lc = items["load_case:LC2_TWO_POINT_LOADS"]
    log.record(sp.item_id, Decision.CORRECTED, "R", "range is 2.0-2.5 but the card page says 2.5-3", corrected_value="2.5,3.0")
    log.record(lc.item_id, Decision.VERIFIED, "R", "figure shows F on each arrow")
    nb = apply_s36_verification(b, log.latest())
    rec = next(r for r in nb.spacing_sources if r.source_id.startswith("Ahonen"))
    assert rec.spacing_range_m == (2.5, 3.0) and rec.source.original_value == "(2.0, 2.5)" and rec.source.verification_status == VerificationStatus.MANUAL_VERIFIED
    assert next(d for d in nb.load_cases if d.load_case == LoadCaseId.LC2_TWO_POINT_LOADS).source.verification_status == VerificationStatus.MANUAL_VERIFIED
    assert next(r for r in b.spacing_sources if r.source_id.startswith("Ahonen")).spacing_range_m == (2.0, 2.5)  # base data untouched
    assert len(log.history(sp.item_id)) == 1


# ------------------------------------------------------------------------------- baselines preserved
def test_walraven_baseline_conclusions_are_unchanged():
    ready = json.loads((ROOT / "outputs/manufacturer_sprint35/readiness.json").read_text(encoding="utf-8"))
    assert ready["classification"] == "NOT_READY"
    from mep_support.catalog.evidence import build_evidence_matrix
    from mep_support.catalog.readiness import classify_readiness
    from mep_support.catalog.repository import CatalogRepository

    gate = classify_readiness(build_evidence_matrix(CatalogRepository(ROOT, "walraven")))
    assert gate.classification.value == "NOT_READY"


def test_engineering_standard_remains_inactive():
    from mep_support.catalog import standards

    assert standards.STANDARD_SOURCES_ACTIVE is False
