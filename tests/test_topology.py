import json

import networkx as nx
import pytest

from mep_support.ifc.extract import extract_from_file
from mep_support.topology import io as topo_io
from mep_support.topology.builder import SRC_IFC_ELEMENTS, SRC_IFC_PORT, SRC_INFERRED, build_topology
from mep_support.topology.config import TopologyConfig


@pytest.fixture
def topo(extract):
    def _topo(model, **cfg):
        return build_topology(extract(model), TopologyConfig(**cfg) if cfg else None)

    return _topo


def _uid(result_graph, name):
    (uid,) = [n for n, d in result_graph.nodes(data=True) if d["name"] == name]
    return uid


def _edges(g, source=None):
    return [(u, v, d) for u, v, d in g.edges(data=True) if source is None or d["source"] == source]


# --- IFC-known connectivity -------------------------------------------------
def test_ifc_known_connection_via_ports(make_model, topo):
    m = make_model()
    _, _, b1 = m.pipe("P1", (0, 0, 3), (2, 0, 3), ports=True)
    _, a2, _ = m.pipe("P2", (2, 0, 3), (2, 3, 3), ports=True)
    m.connect(b1, a2)
    t = topo(m)
    edges = _edges(t.graph)
    assert len(edges) == 1
    u, v, d = edges[0]
    assert d["source"] == SRC_IFC_PORT and d["provenance"] == "IFC"
    assert "distance_m" not in d  # nothing geometric is claimed for a known connection
    assert t.diagnostics.edge_counts == {SRC_IFC_PORT: 1}
    assert len(t.diagnostics.components) == 1


def test_ifc_connection_is_never_second_guessed_by_geometry(make_model, topo):
    """Ends are 1 m apart but IFC says connected: edge stays IFC, no inference added."""
    m = make_model()
    _, _, b1 = m.pipe("P1", (0, 0, 3), (2, 0, 3), ports=True)
    _, a2, _ = m.pipe("P2", (3, 0, 3), (5, 0, 3), ports=True)
    m.connect(b1, a2)
    t = topo(m)
    assert [d["source"] for _, _, d in t.graph.edges(data=True)] == [SRC_IFC_PORT]


def test_ifc_connects_elements_without_ports_and_inference_is_not_guessed(make_model, topo):
    m = make_model()
    p1 = m.pipe("P1", (0, 0, 3), (2, 0, 3))
    p2 = m.pipe("P2", (2, 0, 3), (4, 0, 3))
    p3 = m.pipe("P3", (4.01, 0, 3), (6, 0, 3))
    m.relate_elements(p1, p2)
    t = topo(m)
    sources = sorted(d["source"] for _, _, d in t.graph.edges(data=True))
    # P1-P2 known from IFC. P2 has one end satisfied somewhere unknown, so its other end is NOT
    # matched to P3 (we cannot tell which end the IFC link occupies) -> noted, not guessed.
    assert SRC_IFC_ELEMENTS in sources
    assert SRC_INFERRED not in sources
    assert _uid(t.graph, "P2") in t.diagnostics.inference_skipped_unlocated


def test_partial_ifc_connectivity_infers_only_the_open_end(make_model, topo):
    m = make_model()
    _, a1, b1 = m.pipe("A", (0, 0, 3), (2, 0, 3), ports=True)
    fit, fp1 = m.block("IfcPipeFitting", "F", (2.05, 0, 3), size=0.1, port_offsets=[(-0.05, 0, 0)])
    m.connect(b1, fp1)  # END of A is IFC-connected to the fitting
    m.pipe("C", (-0.01, 0, 3), (-2, 0, 3))  # touches START of A, no IFC info
    t = topo(m)
    ifc = _edges(t.graph, SRC_IFC_PORT)
    geo = _edges(t.graph, SRC_INFERRED)
    assert len(ifc) == 1 and len(geo) == 1
    assert {geo[0][0], geo[0][1]} == {_uid(t.graph, "A"), _uid(t.graph, "C")}
    assert geo[0][2]["slot_a"] in ("START", "END")


# --- geometric inference ----------------------------------------------------
def test_geometrically_inferred_connection_carries_required_metadata(make_model, topo):
    m = make_model()
    m.pipe("P1", (0, 0, 3), (2, 0, 3))
    m.pipe("P2", (2.01, 0, 3), (4, 0, 3))
    t = topo(m)
    (u, v, d), = _edges(t.graph)
    assert d["source"] == "GEOMETRIC_INFERENCE"
    assert d["provenance"] == "DERIVED"
    assert d["distance_m"] == pytest.approx(0.01, abs=1e-6)
    assert d["tolerance_m"] == pytest.approx(0.025)
    assert d["confidence"] in {"HIGH", "MEDIUM", "LOW"}
    assert d["reason"] and "no IFC connection" in d["reason"]
    assert d["kind"] == "POINT_TO_POINT"
    assert d["ambiguous"] is False
    assert d["angle_deg"] == pytest.approx(0.0, abs=1e-3)
    assert t.diagnostics.edge_counts == {SRC_INFERRED: 1}


def test_tolerance_is_configurable_and_gap_is_diagnosed(make_model, topo):
    def model():
        m = make_model()
        m.pipe("P1", (0, 0, 3), (2, 0, 3))
        m.pipe("P2", (2.1, 0, 3), (4, 0, 3))
        return m

    tight = topo(model())  # 25 mm default < 100 mm gap
    assert not _edges(tight.graph)
    gaps = tight.diagnostics.potential_discontinuities
    assert len(gaps) == 1
    assert gaps[0].distance_m == pytest.approx(0.1, abs=1e-6) and gaps[0].aligned is True
    loose = topo(model(), tolerance_m=0.15)
    assert len(_edges(loose.graph, SRC_INFERRED)) == 1
    assert loose.diagnostics.potential_discontinuities == []
    assert len(loose.diagnostics.components) == 1


def test_isolated_segment_and_dead_ends(make_model, topo):
    m = make_model()
    m.pipe("P1", (0, 0, 3), (2, 0, 3))
    m.pipe("P2", (2.0, 0, 3), (4, 0, 3))
    m.pipe("Lonely", (10, 10, 3), (12, 10, 3))
    t = topo(m)
    d = t.diagnostics
    assert [n.uid for n in d.isolated_segments] == [_uid(t.graph, "Lonely")]
    assert len(d.components) == 2
    assert d.components[0].size == 2 and d.components[1].size == 1
    assert {x.uid for x in d.dead_ends} >= {_uid(t.graph, "Lonely")}
    assert len(d.leaf_nodes) == 2  # the two outer pipes of the connected pair


def test_ambiguous_connection_is_flagged_not_hidden(make_model, topo):
    m = make_model()
    m.pipe("Main", (0, 0, 3), (2, 0, 3), system="S")
    m.pipe("B1", (2, 0, 3), (4, 0, 3), system="S")
    m.pipe("B2", (2, 0.005, 3), (2, 3, 3), system="S")  # second plausible partner for Main's end
    t = topo(m)
    d = t.diagnostics
    amb = [a for a in d.ambiguous_connections if a.uid == _uid(t.graph, "Main")]
    assert len(amb) == 1 and len(amb[0].candidates) == 2
    main_edges = [e for e in _edges(t.graph, SRC_INFERRED) if _uid(t.graph, "Main") in e[:2]]
    assert len(main_edges) == 2
    assert all(e[2]["ambiguous"] and e[2]["confidence"] == "LOW" for e in main_edges)
    assert "ambiguous" in summary(t).lower()


def test_t_branch_inference(make_model, topo):
    m = make_model()
    m.pipe("Main", (0, 0, 3), (4, 0, 3))
    m.pipe("Branch", (2, 2, 3), (2, 0.005, 3))
    t = topo(m)
    (u, v, d), = _edges(t.graph, SRC_INFERRED)
    assert d["kind"] == "T_BRANCH" and d["confidence"] == "MEDIUM"
    assert t.diagnostics.edge_counts == {SRC_INFERRED: 1}
    assert t.diagnostics.leaf_nodes  # both are degree-1


def test_candidates_across_domains_or_systems_are_rejected(make_model, topo):
    m = make_model()
    m.pipe("Pipe", (0, 0, 3), (2, 0, 3))
    m.duct("Duct", (2, 0, 3), (4, 0, 3))
    m.pipe("PA", (10, 0, 3), (12, 0, 3), system="A")
    m.pipe("PB", (12, 0, 3), (14, 0, 3), system="B")
    t = topo(m)
    assert not _edges(t.graph)
    reasons = " ".join(r.reason for r in t.diagnostics.rejected_candidates)
    assert "domain mismatch" in reasons and "system mismatch" in reasons


def test_inference_to_ports_and_to_portless_elements(make_model, topo):
    m = make_model()
    m.pipe("P1", (0, 0, 3), (2, 0, 3))
    m.block("IfcPipeFitting", "Elbow", (2.05, 0, 3), size=0.1, port_offsets=[(-0.05, 0, 0), (0, 0.05, 0)])
    m.pipe("P2", (6, 0, 3), (8, 0, 3))
    m.block("IfcFlowTerminal", "Terminal", (8.05, 0, 3), size=0.1)  # no ports: bounding box only
    t = topo(m)
    kinds = {frozenset((t.graph.nodes[u]["name"], t.graph.nodes[v]["name"])): d["kind"] for u, v, d in t.graph.edges(data=True)}
    assert kinds[frozenset(("P1", "Elbow"))] == "POINT_TO_POINT"
    assert kinds[frozenset(("P2", "Terminal"))] == "AABB_PROXIMITY"
    aabb = _edges(t.graph, SRC_INFERRED)
    assert any(d["confidence"] == "LOW" for _, _, d in aabb if d["kind"] == "AABB_PROXIMITY")
    assert [n.uid for n in t.diagnostics.flow_terminals] == [_uid(t.graph, "Terminal")]


def test_branch_point_detection(make_model, topo):
    m = make_model()
    m.block(
        "IfcPipeFitting", "Tee", (2, 0, 3), size=0.1, port_offsets=[(-0.05, 0, 0), (0.05, 0, 0), (0, 0.05, 0)]
    )
    m.pipe("L", (0, 0, 3), (1.95, 0, 3))
    m.pipe("R", (2.05, 0, 3), (4, 0, 3))
    m.pipe("U", (2, 0.05, 3), (2, 3, 3))
    t = topo(m)  # no IFC links -> everything inferred
    assert [n.uid for n in t.diagnostics.branch_points] == [_uid(t.graph, "Tee")]
    assert len(t.diagnostics.components) == 1


# --- provenance / serialisation ---------------------------------------------
def test_inferred_edges_stay_distinguishable_in_every_export(make_model, topo, tmp_path):
    m = make_model()
    _, _, b1 = m.pipe("K1", (0, 0, 3), (2, 0, 3), ports=True)
    _, a2, _ = m.pipe("K2", (2, 0, 3), (4, 0, 3), ports=True)
    m.connect(b1, a2)
    m.pipe("G1", (0, 5, 3), (2, 5, 3))
    m.pipe("G2", (2.01, 5, 3), (4, 5, 3))
    t = topo(m)
    assert t.diagnostics.edge_counts == {SRC_IFC_PORT: 1, SRC_INFERRED: 1}

    topo_io.write_json(t, tmp_path / "t.json")
    data = json.loads((tmp_path / "t.json").read_text(encoding="utf-8"))
    by_src = {e["source"]: e for e in data["edges"]}
    assert by_src[SRC_INFERRED]["provenance"] == "DERIVED" and "distance_m" in by_src[SRC_INFERRED]
    assert by_src[SRC_IFC_PORT]["provenance"] == "IFC" and "distance_m" not in by_src[SRC_IFC_PORT]
    assert data["diagnostics"]["edge_counts"] == {SRC_IFC_PORT: 1, SRC_INFERRED: 1}

    topo_io.write_graphml(t, tmp_path / "t.graphml")
    back = nx.read_graphml(tmp_path / "t.graphml", force_multigraph=True)
    srcs = sorted(d["source"] for _, _, d in back.edges(data=True))
    assert srcs == sorted([SRC_IFC_PORT, SRC_INFERRED])
    inferred = next(d for _, _, d in back.edges(data=True) if d["source"] == SRC_INFERRED)
    assert inferred["provenance"] == "DERIVED" and float(inferred["distance_m"]) == pytest.approx(0.01, abs=1e-6)
    assert float(inferred["tolerance_m"]) > 0 and inferred["confidence"] and inferred["reason"]


def test_node_provenance_and_missing_geometry(make_model, extract):
    m = make_model()
    m.pipe("P", (0, 0, 0), (1, 0, 0))
    m.f.create_entity("IfcPipeSegment", GlobalId="2" * 22, Name="NoGeom")
    t = build_topology(extract(m))
    assert len(t.diagnostics.elements_without_geometry) == 1
    nogeom = t.graph.nodes[_uid(t.graph, "NoGeom")]
    assert nogeom["ref_xyz"] is None and nogeom["has_geometry"] is False
    assert nogeom["provenance"] == "IFC"
    assert len(t.diagnostics.isolated) == 2


def test_multiple_models_do_not_collide(make_model):
    a, b = make_model(), make_model()
    a.pipe("P", (0, 0, 0), (1, 0, 0))
    b.pipe("P", (0, 0, 0), (1, 0, 0))
    ra, rb = extract_from_file(a.f, "arch"), extract_from_file(b.f, "mep")
    t = build_topology([ra, rb])
    assert t.graph.number_of_nodes() == 2
    assert {d["model_id"] for _, d in t.graph.nodes(data=True)} == {"arch", "mep"}


def summary(t):
    from mep_support.topology.summary import summary_text

    return summary_text(t)
