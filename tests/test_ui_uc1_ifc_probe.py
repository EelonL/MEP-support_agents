"""The fast entity probe must not miss valid overhead host declarations."""

from ui_uc1.ifc_probe import has_overhead_host_entities, has_study_system_properties


def test_probe_finds_slab_and_beam_entities_across_chunks(tmp_path, monkeypatch):
    from ui_uc1 import ifc_probe

    monkeypatch.setattr(ifc_probe, "_CHUNK_BYTES", 16)
    path = tmp_path / "hosts.ifc"
    path.write_bytes(b"ISO-10303-21;\n" + b"x" * 15 + b"#12 = IfcSlabStandardCase (#3);\n")
    assert has_overhead_host_entities(path)
    path.write_bytes(b"#13=IFCBEAM(\n")
    assert has_overhead_host_entities(path)


def test_probe_reports_no_hosts_when_ifc_has_only_ducts(tmp_path):
    path = tmp_path / "duct.ifc"
    path.write_bytes(b"ISO-10303-21;\n#1=IFCDUCTSEGMENT('a',$,$,$,$,$,$,$);\nENDSEC;")
    assert not has_overhead_host_entities(path)


def test_system_property_probe_handles_literal_and_ifc_encoded_names(tmp_path):
    path = tmp_path / "systems.ifc"
    path.write_bytes(b"#1=IFCPROPERTYSINGLEVALUE('System Name',$,IFCTEXT('Supply'),$);\n")
    assert has_study_system_properties(path)
    path.write_bytes(b"#1=IFCPROPERTYSINGLEVALUE('\\X2\\00530079007300740065006D00200054007900700065\\X0\\',$,IFCTEXT('Supply'),$);\n")
    assert has_study_system_properties(path)
    path.write_bytes(b"#1=IFCPROPERTYSINGLEVALUE('lviJ\\X\\E4rjestelm\\X\\E4URI',$,IFCTEXT('x'),$);\n")
    assert not has_study_system_properties(path)
