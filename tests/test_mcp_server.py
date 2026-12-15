"""
Phase 4.1 tests for the project MCP server.
  Part A - through a REAL MCP client (stdio subprocess, official SDK): tool list, schemas, Arabic question bank, follow-up,
           robustness cases.
  Part B - numerical reproduction against the validated Phase 2 outputs (direct engine calls; same code path as the tools).
Run:  .venv\\Scripts\\python.exe -m pytest tests\\test_mcp_server.py -v
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import mcp_client_session as mcs  # noqa: E402

WT = ROOT / "data/processed/phase2/nablus_walking_time.gpkg"
ACC = ROOT / "data/processed/phase2/nablus_accessibility.gpkg"
TIME_SUMMARY = ROOT / "data/processed/qa/step2g_time_summary.csv"


# ============================================================================== Part A: real MCP client
@pytest.fixture(scope="module")
def S():
    out = mcs.run()
    mcs.OUT.parent.mkdir(parents=True, exist_ok=True)
    mcs.OUT.write_text(json.dumps(mcs.abridged(out), ensure_ascii=False, indent=1), encoding="utf-8")
    out["by_id"] = {c["id"]: c for c in out["calls"]}
    return out


def st(S, i):
    return S["by_id"][i]["structured"]


def test_tool_inventory_read_only_and_typed(S):
    names = {t["name"] for t in S["tools"]}
    assert {"find_facilities", "nearest_facility", "service_area", "coverage_gaps", "pcbs_indicator", "list_layers",
            "summarize_by", "reachable_facilities", "compare_routes", "closure_reroute", "compare_straight_network",
            "network_segment", "resolve_location", "route_to_facility"} == names   # 5 route tools + 2 location tools added 2026-12-15
    assert "search_documents" not in names
    assert all(t["read_only"] and t["has_output_schema"] for t in S["tools"])
    assert S["server"]["name"] == "nablus-health-access"


def test_every_response_has_envelope_and_valid_geojson(S):
    from shapely.geometry import shape
    for c in S["calls"]:
        if c["id"].startswith("S"):
            continue
        s = c["structured"]
        for k in ("units", "data_sources", "reference_dates", "limitations", "assumptions", "status"):
            assert k in s, (c["id"], k)
        assert s["reference_dates"]["population"].startswith("2020") and s["reference_dates"]["network"].startswith("2026-12-13")
        g = s.get("geojson")
        if g:
            assert g["type"] == "FeatureCollection"
            for f in g["features"]:
                geom = shape(f["geometry"])
                assert geom.is_valid or geom.geom_type.endswith("LineString")
                x0, y0, x1, y1 = geom.bounds
                assert 35.0 < x0 <= x1 < 35.5 and 32.0 < y0 <= y1 < 32.5    # lon/lat order, EPSG:4326


def test_q1_nearest_hospital_ranked_with_routes(S):
    s = st(S, "Q1")
    assert s["status"] == "ok" and s["network_version"]["version"] == "inclusive"
    f = s["results"]["facilities"]
    assert [x["rank"] for x in f] == [1, 2, 3]
    t = [x["walk_terrain_min"] for x in f]
    assert t == sorted(t)
    for x in f:                               # route geometry length == network distance (connectors included)
        assert abs(x["route_length_m"] - x["network_distance_m"]) < 0.2
        assert x["straight_distance_m"] <= x["network_distance_m"] + 1e-6
        assert x["operator"].startswith("unknown")
    routes = [g for g in s["geojson"]["features"] if g["properties"].get("role") == "route"]
    assert {r["properties"]["segment"] for r in routes} >= {"origin_connector", "network", "facility_connector"}


def test_q2_q15_follow_up_500_to_800(S):
    a, b = st(S, "Q2")["results"], st(S, "Q15")["results"]
    assert b["count_total"] >= a["count_total"]
    ida = {f["fac_id"] for f in a["facilities"]}
    assert ida <= {f["fac_id"] for f in b["facilities"]}
    assert all(f["straight_distance_m"] <= 500 for f in a["facilities"])
    assert all(f["straight_distance_m"] <= 800 for f in b["facilities"])
    an, bn = st(S, "Q2n")["results"], st(S, "Q15n")["results"]
    assert an["count_total"] <= a["count_total"] and bn["count_total"] <= b["count_total"]     # network >= straight
    assert all(f["network_distance_m"] <= 500 for f in an["facilities"])


def test_q2_counts_match_independent_computation(S):
    from mcp_server.engine import Engine, to28
    import shapely
    e = Engine.get()
    p = to28(shapely.Point(mcs.NABLUS_CENTRE["lon"], mcs.NABLUS_CENTRE["lat"]))
    F = e.F[(e.F.eligible_baseline == 1) & (e.F.category == "pharmacy")]
    for r, sid in ((500, "Q2"), (800, "Q15")):
        assert st(S, sid)["results"]["count_total"] == int((F.geometry.distance(p) <= r).sum())


def test_q3_polygon_counts(S):
    s = st(S, "Q3")["results"]
    assert s["count_total"] == sum(s["count_by_category"].values())


def test_q4_service_area_is_network_lines_matching_validated_layer(S):
    s = st(S, "Q4")
    assert s["geojson"]["features"][0]["geometry"]["type"] == "MultiLineString"
    ref = pyogrio.read_dataframe(WT, layer="service_areas_network", read_geometry=False)
    ref = ref[(ref.version == "inclusive") & (ref.category == "primary_care") & (ref.threshold_min == 15)].network_length_km.iloc[0]
    assert abs(s["results"]["network_length_km"] - ref) < 0.001
    ts = _ts("M3_tobler_FABDEM_1.35 (primary)", "inclusive", "primary_care", "ALL")
    assert s["results"]["population_covered_pct"] == pytest.approx(ts.cov_15min_pct, abs=0.01)


def _ts(model, ver, cat, code):
    ts = pd.read_csv(TIME_SUMMARY, encoding="utf-8-sig", dtype={"loccode": str})
    return ts[(ts.model == model) & (ts.version == ver) & (ts.category == cat) & (ts.loccode == code)].iloc[0]


def test_q6_gap_classes_partition_population(S):
    r = st(S, "Q6")["results"]
    assert abs(sum(r["population_by_class"].values()) - r["population_total"]) < 0.5
    assert abs(r["population_total"] - 199805) < 0.5
    assert r["residential_area_dunam"] is None and "GeoMOLG" in r["residential_area_note"]


@pytest.mark.parametrize("sid,code", [("Q10", "year_not_available"), ("Q12", "unsupported_indicator"),
                                      ("Q13", "year_not_available"), ("Q16", "outside_coverage"),
                                      ("Q17", "unsupported_category"), ("Q18", "unknown_locality"),
                                      ("E1", "unsnapped_location"), ("E2", "no_reachable_facility"),
                                      ("E3", "invalid_geometry"), ("E4", "invalid_parameters"), ("E5", "invalid_parameters")])
def test_robustness_no_invented_answers(S, sid, code):
    s = st(S, sid)
    assert s["status"] == code
    if code not in ("unsnapped_location", "no_reachable_facility"):
        assert s["results"] == {} and s["error"]["code"] == code
    if sid == "Q17":
        assert s["error"]["mapped_search"]["osm_objects_matching"] == []
    if sid == "E2":
        assert all(f["network_distance_m"] is None for f in s["results"]["facilities"])


def test_schema_validation_rejects_bad_input(S):
    assert S["by_id"]["S1"]["is_error"] and "greater than 0" in S["by_id"]["S1"]["text"]
    assert S["by_id"]["S2"]["is_error"]


def test_pcbs_values(S):
    r = st(S, "Q10b")["results"]
    assert r["value"] == 164758 and r["year"] == 2020 and "projection" in r["value_type"]
    assert st(S, "Q10b")["data_sources"][0]["url"].endswith("Nablus.xlsx")
    g = st(S, "Q13b")["results"]
    assert g["from_value"] == 4726 and g["value"] == pytest.approx(100 * (g["to_value"] - 4726) / 4726, abs=0.01)


def test_q11_per_10k_ranking(S):
    rk = st(S, "Q11")["results"]["ranked"]
    v = [x["facilities_per_10k"] for x in rk]
    assert v == sorted(v) and len(rk) == 7
    assert sum(x["pcbs_population_2020"] for x in rk) == 199805
    for x in rk:
        assert x["facilities_per_10k"] == pytest.approx(x["facility_count"] / x["pcbs_population_2020"] * 1e4, abs=1e-3)


def test_a4_matches_validated_coverage(S):
    r = st(S, "A4")["results"]
    m = "M3_tobler_FABDEM_1.35 (primary)"
    a = _ts(m, "inclusive", "hospital", "ALL")
    assert r["gap_pct"] == pytest.approx(100 - a.cov_30min_pct - a.unsnapped_pct, abs=0.01)
    for loc in r["by_locality"]:
        t = _ts(m, "inclusive", "hospital", loc["loccode"])
        assert loc["gap_pct"] == pytest.approx(100 - t.cov_30min_pct - t.unsnapped_pct, abs=0.01)


def test_a5_pct_within_matches_validated(S):
    for x in st(S, "A5r")["results"]["ranked"]:
        t = _ts("M3_tobler_FABDEM_1.35 (primary)", "inclusive", "primary_care", x["loccode"])
        assert x["pct_population_within"] == pytest.approx(t.cov_15min_pct, abs=0.01)


# ============================================================================== Part B: reproduction of validated results
@pytest.fixture(scope="module")
def eng():
    from mcp_server.engine import Engine
    return Engine.get()


@pytest.mark.parametrize("ver,vk", [("strict", "s"), ("inclusive", "i")])
@pytest.mark.parametrize("cat", ["hospital", "primary_care", "pharmacy", "dentist"])
def test_dynamic_engine_reproduces_validated_m1_m3(eng, ver, vk, cat):
    from mcp_server import service
    oc = service.origin_costs(eng, ver, cat, "baseline", "w")
    ref = eng.O[f"m1{vk}_{cat}_m"].values
    ok = np.isfinite(ref)
    assert (np.isfinite(oc["cost"]) == ok).all()
    assert np.nanmax(np.abs(oc["cost"][ok] - ref[ok])) < 1e-5
    assert (oc["fac"][ok] == eng.O[f"m1{vk}_{cat}_fac"].values[ok]).all()
    oq = service.origin_costs(eng, ver, cat, "baseline", "eq")
    r3 = eng.O[f"m3{vk}_{cat}_min"].values
    assert np.nanmax(np.abs(oq["cost"] / 1.35 / 60 - r3)) < 1e-6
    assert (oq["fac"][ok] == eng.O[f"m3{vk}_{cat}_fac"].values[ok]).all()


def test_arbitrary_point_equals_validated_origin(eng):
    """A user location placed at an origin's coordinates is snapped and routed afresh: it must reproduce the stored M1/M3."""
    from mcp_server import service
    from mcp_server.engine import to4326
    rng = np.random.default_rng(7)
    O = eng.O[eng.O.snap_i_snap_status == "snapped"]
    for i in rng.choice(len(O), 15, replace=False):
        r = O.iloc[i]
        p = to4326(r.geometry)
        res = service.nearest_facility({"lon": p.x, "lat": p.y}, "pharmacy", method="walk_terrain", k=1, include_routes=False)
        f = res["results"]["facilities"][0]
        if not np.isfinite(r.m3i_pharmacy_min):
            continue
        assert f["fac_id"] == r.m3i_pharmacy_fac
        assert f["walk_terrain_min"] == pytest.approx(r.m3i_pharmacy_min, abs=0.006)


@pytest.mark.parametrize("ver", ["strict", "inclusive"])
def test_service_area_lengths_all_thresholds(eng, ver):
    from mcp_server import service
    ref = pyogrio.read_dataframe(WT, layer="service_areas_network", read_geometry=False)
    ref = ref[ref.version == ver]
    for r in ref.itertuples():
        x = service.service_area(r.category, float(r.threshold_min), "min", "walk_terrain", ver, include_geometry=False)
        assert abs(x["results"]["network_length_km"] - r.network_length_km) < 0.001, (r.category, r.threshold_min)


def test_speed_parameter_scales_constant_time(eng):
    from mcp_server import service
    a = service.nearest_facility(mcs.NABLUS_CENTRE, "hospital", method="walk_constant", k=1, include_routes=False)
    b = service.nearest_facility(mcs.NABLUS_CENTRE, "hospital", method="walk_constant", k=1, speed_m_s=0.94, include_routes=False)
    fa, fb = a["results"]["facilities"][0], b["results"]["facilities"][0]
    assert fb["walk_constant_min"] == pytest.approx(fa["network_distance_m"] / 0.94 / 60, abs=0.006)


def test_pcbs_import_outputs():
    t = pd.read_csv(ROOT / "data/processed/pcbs/pcbs_nablus_locality_population_2017_2021.csv", dtype={"pcbs_code": str})
    cw = pd.read_csv(ROOT / "data/processed/pcbs/locality_crosswalk.csv", dtype={"loccode": str, "pcbs_code": str})
    assert len(t) == 62 and len(cw) == 7 and cw.matched.all()
    assert (cw.loccode == "11" + cw.pcbs_code).all()
    s = t.set_index("pcbs_code").loc[cw.pcbs_code, "pop_2020_published"]
    assert int(s.sum()) == 199805
    rep = json.loads((ROOT / "data/processed/pcbs/pcbs_import_report.json").read_text(encoding="utf-8"))
    assert rep["html_mismatches"] == [] and rep["html_rows_found"] == 62
    assert all(abs(v) < 1e-6 for v in rep["check_localities_plus_other_equals_governorate"].values())
