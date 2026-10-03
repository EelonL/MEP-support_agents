from mep_support.research.alignment import ModelProfile, compare


def _profile(mid, bbox, storeys=(0.0, 4.57), placements=None, maps=None):
    p = ModelProfile(mid, mid + ".ifc", "IFC2X3", "METRE", 1.0)
    p.storeys = [{"name": f"L{i}", "elevation_m": z} for i, z in enumerate(storeys)]
    p.placements = placements if placements is not None else [
        {"class": "IfcSite", "name": "s", "origin_m": [0, 0, 0], "rotation_z_deg": 0.0}]
    p.map_conversions = maps or []
    if bbox:
        p.bbox_min, p.bbox_max, p.bbox_source = bbox[0], bbox[1], "test"
    return p


BOX = ([0, 0, 0], [100, 60, 10])


def test_consistent_models_without_explicit_georef_are_only_likely_aligned():
    r = compare(_profile("a", BOX), _profile("b", ([2, 2, -1], [98, 58, 9])))
    assert r["verdict"] == "LIKELY_ALIGNED"
    assert any(c["check"] == "map_conversion" and c["result"] == "ABSENT" for c in r["checks"])


def test_explicit_shared_map_conversion_gives_aligned():
    mc = [{"eastings": 1.0, "northings": 2.0, "orthogonal_height": 0.0, "x_axis_abscissa": 1.0,
           "x_axis_ordinate": 0.0, "scale": 1.0}]
    r = compare(_profile("a", BOX, maps=mc), _profile("b", BOX, maps=mc))
    assert r["verdict"] == "ALIGNED"


def test_shifted_models_are_not_aligned():
    r = compare(_profile("a", BOX), _profile("b", ([5000, 5000, 0], [5100, 5060, 10])))
    assert r["verdict"] == "NOT_ALIGNED"


def test_contradicting_storeys_are_not_aligned():
    r = compare(_profile("a", BOX, storeys=(0.0, 4.57)), _profile("b", BOX, storeys=(1.0, 5.2)))
    assert r["verdict"] == "NOT_ALIGNED"


def test_missing_geometry_is_unknown():
    assert compare(_profile("a", None), _profile("b", BOX))["verdict"] == "UNKNOWN"


def test_nothing_is_transformed_or_claimed():
    r = compare(_profile("a", BOX), _profile("b", BOX))
    assert "No transformation" in r["note"]


def test_equal_site_lat_long_alone_never_proves_alignment():
    geo = [{"ref_latitude": [42, 21, 30, 0], "ref_longitude": [-71, -3, -35, 0], "ref_elevation_m": 0.0}]
    a, b = _profile("a", BOX), _profile("b", BOX)
    a.site_georef, b.site_georef = geo, geo
    r = compare(a, b)
    assert r["verdict"] == "LIKELY_ALIGNED"
    assert any(c["check"] == "site_geographic_reference" and c["result"] == "MATCH" for c in r["checks"])
