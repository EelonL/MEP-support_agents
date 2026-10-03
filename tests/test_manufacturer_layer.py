"""Sprint 3 manufacturer layer. No test touches the network; catalogue tests use the committed normalized data."""

import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from mep_support.catalog import ingest_walraven as wal
from mep_support.catalog.applicability import (
    ApplicabilityStatus,
    CheckOutcome,
    DuctDescriptor,
    DuctShape,
    MassLookupStatus,
    duct_from_element,
    lookup_duct_mass,
)
from mep_support.catalog.geometry import CallerParameter, GeometryResolver, cadquery_available
from mep_support.catalog.models import (
    Cited,
    EngineeringSource,
    EngineeringSourceType,
    ExtractionMethod,
    GeometryParameter,
    GeometrySourceType,
    LicenceStatus,
    ManufacturerRule,
    RuleStatus,
    RuleType,
    VerificationStatus,
)
from mep_support.catalog.repository import CatalogRepository
from mep_support.catalog.tools import (
    build_duct_report,
    explain_product_provenance,
    find_applicable_products,
    get_manufacturer_rules,
    get_product_components,
    get_product_geometry,
    validate_product_applicability,
)

ROOT = Path(__file__).resolve().parents[1]
BRACKET_L, BRACKET_Z = "4125001", "4125003"
needs_cadquery = pytest.mark.skipif(not cadquery_available()[0], reason="CadQuery not importable")


@pytest.fixture(scope="module")
def repo():
    return CatalogRepository(ROOT, "walraven")


def duct(shape=DuctShape.RECTANGULAR, domain="DUCT", w=400.0, h=250.0, horizontal=True):
    from mep_support.catalog.applicability import MepValue
    from mep_support.provenance import Provenance

    mv = lambda v: None if v is None else MepValue(value=v, unit="mm", provenance=Provenance.IFC, origin="test")  # noqa: E731
    return DuctDescriptor(element_uid="m:g", ifc_class="IfcFlowSegment", domain=domain, shape=shape,
                          width_mm=mv(w) if shape == DuctShape.RECTANGULAR else None,
                          height_mm=mv(h) if shape == DuctShape.RECTANGULAR else None,
                          diameter_mm=mv(w) if shape == DuctShape.ROUND else None, horizontal=horizontal)


# ----------------------------------------------------------------------------------- document provenance
def test_every_source_points_to_a_manifest_document_and_checksums_match(repo):
    assert repo.check_integrity() == []


def test_manifest_records_licence_status_and_blocked_sources(repo):
    docs = repo.documents
    assert docs[wal.DOC_BRACKET].licence_status == LicenceStatus.NOT_REDISTRIBUTABLE
    assert docs[wal.DOC_BRACKET].sha256 and len(docs[wal.DOC_BRACKET].sha256) == 64
    assert docs[wal.DOC_WEB_BRACKET].acquisition_status == "BLOCKED" and docs[wal.DOC_WEB_BRACKET].local_filename is None
    assert docs[wal.DOC_BIM].acquisition_status == "BLOCKED"
    for d in docs.values():
        assert d.source_url and d.retrieval_date


def test_copyrighted_documents_are_not_tracked_by_git():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/manufacturers/*/documents/" in ignore


# ----------------------------------------------------------------------------------- rule provenance
def test_bracket_loads_are_cited_to_the_datasheet_page(repo):
    for pid, n in ((BRACKET_L, 490.0), (BRACKET_Z, 230.0)):
        fa = repo.products[pid].max_allowed_load_n
        assert fa.value == n and fa.unit == "N"
        assert fa.source.document_id == wal.DOC_BRACKET and fa.source.page == 1
        assert fa.source.extraction_method == ExtractionMethod.PDF_TEXT_PARSE


def test_machine_extracted_values_are_never_promoted_to_verified(repo):
    ok = {VerificationStatus.MANUAL_VERIFIED, VerificationStatus.MACHINE_EXTRACTED_VERIFIED}
    assert all(s.verification_status not in ok for _, s in repo.iter_sources())


def test_secondary_web_values_are_marked_unknown(repo):
    for k, g in repo.components[BRACKET_L].geometry_dimensions.items():
        assert g.source.extraction_method == ExtractionMethod.SECONDARY_WEB_SUMMARY
        assert g.source.verification_status == VerificationStatus.UNKNOWN


# ----------------------------------------------------------------------------------- separation of provenance
def test_engineering_and_geometry_provenance_are_distinct_types(repo):
    res = get_product_geometry(repo, BRACKET_L)
    geom = res.chosen
    assert geom.geometry_source.type in set(GeometrySourceType)
    assert not hasattr(geom.geometry_source, "document_id")  # no engineering fields leak into geometry provenance
    assert all(isinstance(s, EngineeringSource) for s in geom.geometry_source.parameter_sources.values())
    assert "geometry_source" not in ManufacturerRule.model_fields
    with pytest.raises(ValidationError):
        GeometryParameter(name="x", value=1.0, source=geom.geometry_source)  # a GeometrySource is not an EngineeringSource


def test_provenance_report_keeps_the_two_axes_apart(repo):
    rep = explain_product_provenance(repo, BRACKET_L)
    assert rep.found and rep.engineering and rep.geometry is not None
    assert rep.geometry.type == GeometrySourceType.SIMPLIFIED_PROXY and rep.geometry.non_manufacturing
    assert all(i.source.type in set(EngineeringSourceType) for i in rep.engineering)
    assert f"{BRACKET_L}.max_allowed_load_fa_z" in {i.subject for i in rep.engineering}
    assert f"{BRACKET_L}.geometry.height" in rep.engineering_unverified  # secondary source is flagged


# ----------------------------------------------------------------------------------- missing values
def test_max_support_spacing_is_a_recorded_gap_without_a_value(repo):
    r = get_manufacturer_rules(repo, RuleType.MAX_SUPPORT_SPACING)
    assert r.documented == [] and len(r.gaps) == 1
    rule = r.rules[0]
    assert rule.status == RuleStatus.NOT_DOCUMENTED and rule.value is None and rule.table is None
    assert rule.engineering_source.extraction_method == ExtractionMethod.NOT_DOCUMENTED


def test_rule_validation_refuses_invented_values():
    src = EngineeringSource(manufacturer_id="m", document_id="d", extraction_method=ExtractionMethod.NOT_DOCUMENTED)
    with pytest.raises(ValidationError):
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.MAX_SUPPORT_SPACING,
                         status=RuleStatus.NOT_DOCUMENTED, value=1.5, unit="m", engineering_source=src)
    with pytest.raises(ValidationError):
        ManufacturerRule(rule_id="x", manufacturer_id="m", rule_type=RuleType.MAX_SUPPORT_SPACING,
                         status=RuleStatus.DOCUMENTED, engineering_source=src)


def test_undocumented_size_range_and_orientation_stay_none(repo):
    app = repo.products[BRACKET_L].applicability
    assert app.width_range_mm is None and app.height_range_mm is None and app.orientation is None


# ----------------------------------------------------------------------------------- applicability
def test_rectangular_duct_is_only_a_candidate_with_the_gaps_listed(repo):
    r = validate_product_applicability(repo, BRACKET_L, duct())
    assert r.status == ApplicabilityStatus.CANDIDATE_CONDITIONS_UNDOCUMENTED
    assert {c.name: c.outcome for c in r.checks}["duct_shape"] == CheckOutcome.PASS
    assert "orientation limits" in r.missing_manufacturer_data
    assert {"width_range_mm", "height_range_mm"} <= set(r.missing_manufacturer_data)
    for c in r.checks:
        if c.outcome == CheckOutcome.PASS:
            assert c.manufacturer_source is not None  # a pass is always backed by a citation


def test_round_duct_and_pipe_are_rejected(repo):
    assert validate_product_applicability(repo, BRACKET_L, duct(shape=DuctShape.ROUND)).status == ApplicabilityStatus.NOT_APPLICABLE
    assert validate_product_applicability(repo, BRACKET_L, duct(domain="PIPE")).status == ApplicabilityStatus.NOT_APPLICABLE


def test_unknown_duct_data_is_unresolved_not_assumed(repo):
    r = validate_product_applicability(repo, BRACKET_L, duct(shape=DuctShape.UNKNOWN))
    assert r.status == ApplicabilityStatus.UNRESOLVED_INPUT and r.missing_mep_data
    r2 = validate_product_applicability(repo, BRACKET_L, duct(domain=None))
    assert r2.status == ApplicabilityStatus.UNRESOLVED_INPUT


def test_unsupported_product_is_rejected_with_a_typed_result(repo):
    r = validate_product_applicability(repo, "9999999", duct())
    assert r.status == ApplicabilityStatus.PRODUCT_NOT_FOUND and r.checks == []
    # a rod is not a duct-support product: it has no applicability entry, so it is not offered
    assert "6303010" not in {x.product_id for x in find_applicable_products(repo, duct()).results}


def test_find_applicable_products_names_the_family(repo):
    res = find_applicable_products(repo, duct())
    assert res.candidate_families == ["BIS Support Bracket Rectangular Ductwork"]
    assert {r.product_id for r in res.results} == {BRACKET_L, BRACKET_Z}


def test_descriptor_from_extracted_element(make_model, extract):
    m = make_model()
    m.duct("D", (0, 0, 3), (3, 0, 3), width=0.4, height=0.25)
    m.pipe("P", (0, 1, 3), (3, 1, 3), diameter=0.1)
    m.pipe("V", (5, 5, 0), (5, 5, 3), diameter=0.1)
    els = {e.source.name: e for e in extract(m).elements}
    d = duct_from_element(els["D"])
    assert d.shape == DuctShape.RECTANGULAR and d.width_mm.value == pytest.approx(400) and d.height_mm.value == pytest.approx(250)
    assert d.horizontal is True and d.width_mm.provenance.value == "IFC"
    assert duct_from_element(els["V"]).horizontal is False
    assert duct_from_element(els["P"]).shape == DuctShape.ROUND


# ----------------------------------------------------------------------------------- documented duct mass
def test_mass_lookup_is_exact_symmetric_and_never_interpolated(repo):
    rules = repo.rules_for(RuleType.DUCT_MASS_PER_LENGTH)
    a = lookup_duct_mass(rules, 500, 500)
    assert a.status == MassLookupStatus.EXACT
    by = {v.variant: v.kg_per_m for v in a.values}
    assert by == {"non-insulated": 18.0, "insulated": 24.9}
    assert all(v.source.page in (2, 3) for v in a.values)
    b = lookup_duct_mass(rules, 560, 200)
    assert {v.kg_per_m for v in b.values} == {15.5, 20.9}
    c = lookup_duct_mass(rules, 300, 300)  # 300 is not a tabulated size
    assert c.status == MassLookupStatus.SIZE_NOT_TABULATED and c.values == [] and c.documented_neighbours_mm
    assert lookup_duct_mass(rules, 4000, 4000).status == MassLookupStatus.OUT_OF_TABLE_RANGE
    assert lookup_duct_mass(rules, None, 300).status == MassLookupStatus.UNKNOWN_SIZE


# ----------------------------------------------------------------------------------- geometry priority
def test_geometry_priority_order_and_reasons_are_recorded(repo):
    res = get_product_geometry(repo, BRACKET_L)
    assert [a.source_type for a in res.assessments] == list(GeometrySourceType)  # priority order
    assert res.chosen_source == GeometrySourceType.SIMPLIFIED_PROXY
    log = " | ".join(res.decision_log)
    assert "MANUFACTURER_IFC not used" in log and "MANUFACTURER_BIM_CAD not used" in log
    assert "PARAMETRIC_GENERATED not used" in log and "SIMPLIFIED_PROXY used" in log
    assert res.chosen.label.startswith("SIMPLIFIED PROXY - NOT MANUFACTURING")


def test_manufacturer_files_without_importer_are_reported_not_ignored(repo, tmp_path):
    (tmp_path / f"{BRACKET_L}.ifc").write_text("ISO-10303-21;")
    (tmp_path / f"{BRACKET_L}.stp").write_text("ISO-10303-21;")
    res = GeometryResolver(tmp_path).resolve(repo.components[BRACKET_L])
    ifc, cad = res.assessments[0], res.assessments[1]
    assert not ifc.available and "no importer" in ifc.reason and f"{BRACKET_L}.ifc" in ifc.reason
    assert not cad.available and "no importer" in cad.reason
    assert res.chosen_source == GeometrySourceType.SIMPLIFIED_PROXY  # lower tier used, and the log says why


def test_proxy_envelope_matches_the_cited_dimensions(repo):
    g = get_product_geometry(repo, BRACKET_L).chosen
    assert g.key_dimensions_mm == {"height": 100.0, "width": 30.0, "depth": 40.0}
    import numpy as np

    v = np.array(g.vertices_mm)
    assert sorted((v.max(0) - v.min(0)).tolist()) == [30.0, 40.0, 100.0]
    assert all(p.source.verification_status == VerificationStatus.UNKNOWN for p in g.parameters.values())


# ----------------------------------------------------------------------------------- parametric geometry
@needs_cadquery
def test_parametric_rod_is_generated_from_cited_parameters(repo):
    import numpy as np

    res = get_product_geometry(repo, "6303010", [CallerParameter(name="length", value=500.0, reason="test cut length")])
    assert res.chosen_source == GeometrySourceType.PARAMETRIC_GENERATED
    g = res.chosen
    v = np.array(g.vertices_mm)
    ext = v.max(0) - v.min(0)
    assert ext[2] == pytest.approx(500.0) and ext[0] == pytest.approx(10.0, abs=0.05)
    assert g.key_dimensions_mm == {"diameter": 10.0, "length": 500.0}
    assert g.parameters["rod_diameter"].source.extraction_method == ExtractionMethod.DESIGNATION
    assert g.parameters["length"].source.type == EngineeringSourceType.ASSUMPTION  # a design choice, not manufacturer data
    assert not g.geometry_source.non_manufacturing and "thread form is not modelled" in g.geometry_source.notes


@needs_cadquery
def test_rod_without_a_length_is_not_reconstructed(repo):
    res = get_product_geometry(repo, "6303010")
    assert res.chosen is None
    par = next(a for a in res.assessments if a.source_type == GeometrySourceType.PARAMETRIC_GENERATED)
    assert not par.available and any("length" in m for m in par.missing_parameters)


def test_insufficient_dimensions_prevent_reconstruction(repo):
    for cid in (BRACKET_L, "6502210"):
        res = get_product_geometry(repo, cid, [CallerParameter(name="length", value=1000.0, reason="test")])
        par = next(a for a in res.assessments if a.source_type == GeometrySourceType.PARAMETRIC_GENERATED)
        assert not par.available and "no parametric recipe" in par.reason
        assert res.chosen_source == GeometrySourceType.SIMPLIFIED_PROXY and res.chosen.geometry_source.non_manufacturing


def test_unverified_parameters_cannot_drive_parametric_geometry(repo):
    comp = repo.components["6303010"].model_copy(deep=True)
    src = comp.geometry_dimensions["rod_diameter"].source.model_copy(update={"verification_status": VerificationStatus.UNKNOWN})
    comp.geometry_dimensions["rod_diameter"] = comp.geometry_dimensions["rod_diameter"].model_copy(update={"source": src})
    res = GeometryResolver(None).resolve(comp, [CallerParameter(name="length", value=300.0, reason="t")])
    par = next(a for a in res.assessments if a.source_type == GeometrySourceType.PARAMETRIC_GENERATED)
    assert not par.available and "rod_diameter" in par.missing_parameters
    assert res.chosen_source == GeometrySourceType.SIMPLIFIED_PROXY


# ----------------------------------------------------------------------------------- assembly
def test_assembly_relations_and_undocumented_parts(repo):
    c = get_product_components(repo, BRACKET_L)
    assert c.found and c.assembly is not None
    assert {r.child_id for r in c.relations} == {"6303010", "6303210"}  # M10 rods only (thread match), not the M8 rods
    assert all(r.parent_id == BRACKET_L and r.quantity is None for r in c.relations)  # quantities are NOT invented
    assert all(r.relation_source.extraction_method == ExtractionMethod.DESIGNATION for r in c.relations)
    assert "number of brackets per duct / per support" in c.undocumented
    assert not get_product_components(repo, "0000000").found


# ----------------------------------------------------------------------------------- typed interfaces
def test_all_tool_results_are_typed_and_serialisable(repo):
    d = duct()
    outs = [find_applicable_products(repo, d), get_manufacturer_rules(repo), get_product_components(repo, BRACKET_L),
            get_product_geometry(repo, BRACKET_L), validate_product_applicability(repo, BRACKET_L, d),
            explain_product_provenance(repo, BRACKET_L), build_duct_report(repo, d)]
    for o in outs:
        assert isinstance(o, BaseModel)
        json.loads(o.model_dump_json())  # round-trips to plain JSON


def test_duct_report_answers_the_acceptance_question(repo):
    rep = build_duct_report(repo, duct())
    assert rep.search.candidate_families == ["BIS Support Bracket Rectangular Ductwork"]
    assert rep.rules.gaps == ["walraven.max_support_spacing.bracket_rectangular"]
    assert rep.components and rep.components[0].undocumented


# ----------------------------------------------------------------------------------- ingestion (skipped without PDFs)
def test_triangle_parser_assigns_values_to_columns_not_below_the_diagonal():
    cells = wal._parse_triangle(["200 1.0 2.0 3.0", "224 - 4.0 5.0", "250 - - 6.0"], [200, 224, 250])
    assert cells == {(200, 200): 1.0, (200, 224): 2.0, (200, 250): 3.0, (224, 224): 4.0, (224, 250): 5.0, (250, 250): 6.0}
    with pytest.raises(ValueError):
        wal._parse_triangle(["200 1.0 2.0"], [200, 224, 250])


@pytest.mark.skipif(not (ROOT / "data/manufacturers/walraven/documents" / wal.FILES[wal.DOC_BRACKET]).exists(),
                    reason="manufacturer PDFs are not redistributed; fetch them per the manifest")
def test_extraction_from_the_real_pdfs_matches_the_committed_normalized_data():
    d = ROOT / "data/manufacturers/walraven/documents"
    rows = wal.extract_bracket(d / wal.FILES[wal.DOC_BRACKET])["rows"]
    assert [(r["part_no"], r["fa_z_n"]) for r in rows] == [(BRACKET_L, 490), (BRACKET_Z, 230)]
    w = wal.extract_weights(d / wal.FILES[wal.DOC_WEIGHTS])
    assert len(w["tables"]["NON_INSULATED"]["cells"]) == 325
