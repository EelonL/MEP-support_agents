"""Sprint 4: automated HVAC support design workflow (synthetic hosts; no IFC file or network needed)."""

import json
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from mep_support.catalog.models import VerificationStatus
from mep_support.catalog.s36_logic import load_bundle
from mep_support.design.tagged import Evidence, Tagged, assumption, derived, from_source
from mep_support.design.workflow import DesignParams, _span_mm, first_hit_up, layout_positions, tributary_lengths
from mep_support.research.host_feasibility import _Hosts
from mep_support.research.hostgeom import HostMesh

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def b():
    return load_bundle(ROOT)


def slab(z, x=(-5, 5), y=(-5, 5), cls="IfcSlab"):
    v = np.array([[x[0], y[0], z], [x[1], y[0], z], [x[1], y[1], z], [x[0], y[1], z]], float)
    return HostMesh("m", "g" + cls, cls, cls, "n", "st", v, np.array([[0, 1, 2], [0, 2, 3]]), v.min(0), v.max(0))


def test_an_assumption_can_never_cite_a_source_and_source_data_must(b):
    with pytest.raises(ValidationError):
        Tagged(name="x", value=1, evidence=Evidence.EXPERIMENTAL_ASSUMPTION, source_document="fischer-vku-channel-fus-2025")
    with pytest.raises(ValidationError):
        Tagged(name="x", value=1, evidence=Evidence.UNVERIFIED_SOURCE_DATA)
    with pytest.raises(ValidationError):
        Tagged(name="x", value=1, evidence=Evidence.DERIVED_VALUE)
    assert assumption("a", 2.0, "m", "why").evidence == Evidence.EXPERIMENTAL_ASSUMPTION
    assert derived("d", 1, "m", ["a"]).derived_from == ["a"]


def test_source_data_is_unverified_until_a_human_verifies_it(b):
    src = b.fischer.components["77347"].properties["mass_per_length"].source
    assert from_source("m", 2.45, "kg/m", src).evidence == Evidence.UNVERIFIED_SOURCE_DATA
    ok = src.model_copy(update={"verification_status": VerificationStatus.MANUAL_VERIFIED})
    assert from_source("m", 2.45, "kg/m", ok).evidence == Evidence.VERIFIED_SOURCE_DATA
    assert from_source("g", [2, 2.5], "m", src, guidance=True).evidence == Evidence.ENGINEERING_GUIDANCE


def test_layout_never_exceeds_the_assumed_spacing_and_covers_the_segment():
    for L in (1.0, 3.3, 10.55, 25.0):
        pos = layout_positions(L, 2.0, 0.3)
        assert all(0 <= x <= L for x in pos)
        assert all(b2 - a <= 2.0 + 1e-9 for a, b2 in zip(pos, pos[1:]))
        tr = tributary_lengths(pos, L)
        assert sum(tr) == pytest.approx(L)  # every metre of duct is carried by exactly one support
    assert layout_positions(0.4, 2.0, 0.3) == [0.2]


def test_channel_span_is_rounded_up_to_the_chart_grid():
    p = DesignParams()
    assert _span_mm(0.5, p) == 600 and _span_mm(0.45, p) == 600 and _span_mm(0.52, p) == 700


def test_host_ray_finds_the_nearest_structural_host_above_only():
    h = _Hosts([slab(3.0), slab(2.0, cls="IfcBeam"), slab(1.0, cls="IfcWall")])
    r = first_hit_up(h, np.array([0.0, 0.0, 0.5]))
    assert r["mesh"].host_class == "IfcBeam" and r["up_m"] == pytest.approx(1.5)  # the wall is not a hanger host; the beam is closer than the slab
    assert first_hit_up(h, np.array([9.0, 0.0, 0.5])) is None  # outside every host
    assert first_hit_up(h, np.array([0.0, 0.0, 3.5])) is None  # nothing above
    assert first_hit_up(h, np.array([0.0, 0.0, 0.5]), max_up=1.0) is None


def test_real_design_output_if_present():
    f = ROOT / "outputs/design_sprint4/design.json"
    if not f.exists():
        pytest.skip("design output not generated")
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["design_status"] in ("DESIGN_GENERATED_UNVERIFIED", "DESIGN_GENERATED_WITH_OPEN_ISSUES")
    assert d["sprint36_evidence_gate"]["classification"] == "NOT_READY"  # blockers replaced by assumptions, not resolved
    tags = {t["name"]: t for t in d["tagged_inputs"]}
    for name in ("max_support_spacing", "rods_per_support", "load_case_mapping", "rod_offset_from_duct_side", "end_offset", "duct_insulation"):
        assert tags[name]["evidence"] == "EXPERIMENTAL_ASSUMPTION" and tags[name]["source_document"] is None
    assert tags["rod_tension_capacity"]["value"] is None  # undocumented capacity is not invented
    assert tags["guidance_context_rectangular_duct_spacing_2.0-2.5m"]["evidence"] == "ENGINEERING_GUIDANCE"
    assert not any(t["evidence"] == "VERIFIED_SOURCE_DATA" for t in d["tagged_inputs"])  # nothing was human-verified
    for sp in d["supports"]:
        assert sp["rod_check"]["status"] == "NOT_CHECKED"
        for r in sp["rods"]:
            assert r["host"] is None or (r["host"]["classification"] == "GEOMETRIC_HOST_CANDIDATE" and r["host"]["anchor_design"] == "NOT_PERFORMED")
    assert d["max_gap_between_supports_m"] <= d["parameters"]["max_spacing_m"] + 1e-6
    assert "code compliance" in d["not_claimed"]
    assert all(i["evidence"] != "VERIFIED_SOURCE_DATA" for i in d["bill_of_materials"])
