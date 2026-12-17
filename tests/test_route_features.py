"""
Regression tests for the route features and core questions added on 2026-12-15 (Parts A and B).

A. Arabic routing of the 13 questions (pure logic, no server).
B. GIS tools called in-process (mcp_server.service; same code the MCP server runs):
   reachable_facilities (all before the display limit, just inside / just outside the limit, settings),
   compare_routes (same path / different paths, costs along each route's own geometry, named hospital),
   closure_reroute (rerouted, unaffected, no alternative, origin / destination cannot connect; shared network intact),
   compare_straight_network (same destination differences; different nearest), result cache.
C. Through the real MCP server + agent (fast path): walking-network 500 -> 800 m follow-up with facility-id comparison,
   one-factor comparisons (network, speed), missing inputs.

Reference locations were found by searching the network (see docs/phase4_rag_and_app.md, section 7).
Run: .venv\\Scripts\\python.exe -m pytest tests/test_route_features.py -q
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))
import agent as A                      # noqa: E402
import intents as I                    # noqa: E402
import presenters as P                 # noqa: E402
from mcp_server import service as S    # noqa: E402
from mcp_server.engine import Engine   # noqa: E402

PT = {"lon": 35.2568166, "lat": 32.2205323}          # Nablus centre (QGIS-checked E01/E02 point)
PT_DIFF = {"lon": 35.245, "lat": 32.225}             # shortest != fastest route to Rafidia Hospital
PT_SVN = {"lon": 35.221, "lat": 32.212}              # nearest hospital by straight line != by walking network
UID_REROUTE = "inclusive:37164466:37164466:52..37164466:54"          # on the PT -> St Luke's route (+35 m, +0.9 min)
UID_DEST = "inclusive:627704291:627704291:0..627704291:1"            # St Luke's joins the network on this segment
PT_ORIGIN_ONLY = {"lon": 35.221, "lat": 32.2519}
UID_ORIGIN_ONLY = "inclusive:414420686:414420686:173..414420686:215"
UID_FAR = "inclusive:1029228010:1029228010:0..1029228010:4"           # trunk link far from the PT -> St Luke's route
PT_DEADEND = {"lon": 35.26243100123047, "lat": 32.21158549710071}
UID_NO_ALT = "inclusive:37153063:37153063:0..37153063:5"
DRAWN = {"type": "Polygon", "coordinates": [[[35.2500, 32.2160], [35.2650, 32.2160], [35.2650, 32.2250], [35.2500, 32.2250], [35.2500, 32.2160]]]}

QUESTIONS = {
    1: "ما أقرب مستشفى من النقطة اللي حددتها؟ اعرض المسار ومسافة المشي والزمن التقديري.",
    2: "اعرض أقرب ثلاث عيادات مرتّبة حسب زمن المشي.",
    3: "كم صيدلية ضمن 500 متر عبر طرق المشي؟ اعرض أسماءها والمسافة لكل صيدلية.",
    4: "غيّر نطاق البحث إلى 800 متر. شو الصيدليات اللي انضافت؟",
    5: "كم مستشفى وعيادة وصيدلية داخل المنطقة اللي رسمتها؟ اعرضهم على الخريطة.",
    6: "هل أقرب مستشفى بالمسافة الجوية هو نفسه الأقرب عبر الطرق؟ وكم الفرق بين المسافة الجوية ومسافة المشي؟",
    7: "هل بتغيّر أقرب مستشفى إذا استخدمت Strict بدل Inclusive؟ قارن المسافة والزمن واعرض النتيجتين على الخريطة.",
    8: "إذا مشيت بسرعة أبطأ، قديش بصير زمن الوصول لأقرب عيادة؟ قارن بالسرعة العادية.",
    9: "من أي أجزاء شبكة الطرق بقدر أوصل لأقرب عيادة خلال 15 دقيقة؟",
    10: "إذا ما في طريق مشي متصل لأقرب مستشفى جغرافيًا، شو أقرب مستشفى بقدر أوصل له؟",
    11: "من موقعي، أي عيادات وصيدليات بقدر أوصلها خلال 15 دقيقة مشيًا؟ اعرض المسارات.",
    12: "لنفس المستشفى، قارن أقصر طريق بأسرع طريق مع الانحدار. اعرض المسارين والمسافة والزمن لكل واحد.",
    13: "إذا افترضنا إن هالمقطع من الطريق مغلق، شو المسار البديل لنفس المستشفى وكم دقيقة بزيد؟",
}


def full_state(**kw):
    s = A.MapState(point=dict(PT), polygon=DRAWN)
    s.last_radius_search = {"mcp_args": {"categories": ["pharmacy"], "distance_method": "network_distance", "network_version": "inclusive",
                                         "point": dict(PT), "radius_m": 500.0}, "status": "ok", "facilities": []}
    s.last_facility = {"fac_id": "N4755252221", "name": "المستشفى الانجيلي العربي", "category": "hospital"}
    s.closed_segment = {"edge_uid": UID_REROUTE, "network": "inclusive", "click": dict(PT)}
    for k, v in kw.items():
        setattr(s, k, v)
    return s


# ============================================================================== A. routing of the questions
EXPECTED = {1: ("nearest", "nearest_facility"), 2: ("nearest", "nearest_facility"), 3: ("count_radius", "find_facilities"),
            4: ("followup_radius", "find_facilities"), 5: ("count_area", "find_facilities"),
            6: ("straight_vs_network", "compare_straight_network"), 7: ("compare_nearest_networks", "nearest_facility"),
            8: ("compare_speed", "nearest_facility"), 9: ("service_area", "service_area"),
            10: ("nearest_connected", "compare_straight_network"), 11: ("reachable", "reachable_facilities"),
            12: ("compare_routes", "compare_routes"), 13: ("closure", "closure_reroute")}


@pytest.mark.parametrize("n", sorted(QUESTIONS))
def test_each_question_routes_to_its_tool(n):
    pl = I.plan(QUESTIONS[n], full_state())
    assert (pl.intent, pl.calls[0][0]) == EXPECTED[n]


def test_question_arguments():
    st = full_state()
    assert I.plan(QUESTIONS[1], st).calls[0][1]["method"] == "walk_terrain"
    a2 = I.plan(QUESTIONS[2], st).calls[0][1]
    assert a2["k"] == 3 and a2["category"] == "primary_care" and a2["method"] == "walk_terrain"
    a3 = I.plan(QUESTIONS[3], st).calls[0][1]
    assert a3["distance_method"] == "network_distance" and a3["radius_m"] == 500 and a3["categories"] == ["pharmacy"]
    assert I.plan(QUESTIONS[5], st).calls[0][1]["categories"] == ["hospital", "primary_care", "pharmacy"]
    c7 = I.plan(QUESTIONS[7], st).calls
    assert [c[1]["network"] for c in c7] == ["strict", "inclusive"]
    assert {k: v for k, v in c7[0][1].items() if k != "network"} == {k: v for k, v in c7[1][1].items() if k != "network"}
    c8 = I.plan(QUESTIONS[8], st).calls
    assert [c[1]["speed_m_s"] for c in c8] == [1.35, 0.94] and c8[0][1]["category"] == "primary_care"
    assert {k: v for k, v in c8[0][1].items() if k != "speed_m_s"} == {k: v for k, v in c8[1][1].items() if k != "speed_m_s"}
    a11 = I.plan(QUESTIONS[11], st).calls[0][1]
    assert a11["categories"] == ["primary_care", "pharmacy"] and a11["minutes"] == 15
    assert I.plan(QUESTIONS[12], st).calls[0][1]["facility"] == "N4755252221"           # "the same hospital" = previous result
    assert I.plan(QUESTIONS[13], st).calls[0][1]["facility"] == "N4755252221"


def test_named_hospital_and_changed_time_limit():
    st = full_state()
    pl = I.plan("قارن أقصر طريق بأسرع طريق إلى مستشفى رفيديا", st)
    assert pl.calls[0][1]["facility"] == "N431920698"
    assert I.plan("من موقعي، أي صيدليات بقدر أوصلها خلال 10 دقائق؟", st).calls[0][1]["minutes"] == 10


@pytest.mark.parametrize("n,state,needle", [
    (1, {"point": None}, "لم يتم تحديد موقع"), (5, {"polygon": None}, "مضلع"), (4, {"last_radius_search": None}, "بحث سابق"),
    (13, {"closed_segment": None}, "مقطع الطريق المغلق"), (11, {"point": None}, "لم يتم تحديد موقع"),
    (12, {"last_facility": None}, "اذكر اسم المستشفى")])
def test_missing_inputs_ask_in_arabic(n, state, needle):
    pl = I.plan(QUESTIONS[n], full_state(**state))
    assert pl.kind == "clarify" and needle in pl.message and not pl.calls


def test_invalid_coordinates_feedback():
    pl = I.plan("ما أقرب مستشفى من خط الطول 200.5 ودائرة العرض 32.2؟", full_state())
    assert pl.kind == "clarify" and "الإحداثيات غير صالحة" in pl.message


# ============================================================================== B. GIS tools (in-process)
def test_reachable_lists_all_before_display_limit_sorted():
    a = S.reachable_facilities(PT, max_routes=0)["results"]
    b = S.reachable_facilities(PT, max_routes=30)["results"]
    assert a["count_total"] == b["count_total"] == len(b["facilities"]) > 30          # display limit does not cut the list
    assert [f["fac_id"] for f in a["facilities"]] == [f["fac_id"] for f in b["facilities"]]
    assert a["routes_drawn"] == [] and len(b["routes_drawn"]) == 30
    v = [f["value"] for f in b["facilities"]]
    assert v == sorted(v) and max(v) <= 15
    assert all(f["route_distance_m"] >= f["network_distance_m"] - 0.15 for f in b["facilities"])  # terrain route never shorter


def test_reachable_just_inside_and_just_outside_the_limit():
    rows = S.reachable_facilities(PT, max_routes=0)["results"]["facilities"]
    f = rows[10]
    t = f["value"]
    inside = S.reachable_facilities(PT, threshold=t + 0.004, max_routes=0)["results"]["facilities"]
    outside = S.reachable_facilities(PT, threshold=t - 0.006, max_routes=0)["results"]["facilities"]
    assert f["fac_id"] in {x["fac_id"] for x in inside}
    assert f["fac_id"] not in {x["fac_id"] for x in outside}
    assert all(x["value"] <= t + 0.004 for x in inside) and all(x["value"] <= t - 0.006 for x in outside)


def test_reachable_matches_nearest_facility_and_follows_settings():
    r = S.reachable_facilities(PT, categories=["pharmacy"], max_routes=1)["results"]["facilities"][0]
    n = S.nearest_facility(PT, "pharmacy", "walk_terrain", k=1)["results"]["facilities"][0]
    assert r["fac_id"] == n["fac_id"] and r["walk_terrain_min"] == pytest.approx(n["walk_terrain_min"], abs=0.01)
    base = S.reachable_facilities(PT, max_routes=0)["results"]["count_total"]
    slow = S.reachable_facilities(PT, speed_m_s=0.94, max_routes=0)
    assert slow["query"]["speed_m_s"] == 0.94 and slow["results"]["count_total"] < base
    strict = S.reachable_facilities(PT, network_version="strict", max_routes=0)
    assert strict["network_version"]["version"] == "strict"
    one = S.reachable_facilities(PT, route_fac_id=r["fac_id"])["results"]
    assert one["routes_drawn"] == [r["fac_id"]]


def test_compare_routes_same_path():
    r = S.compare_routes(PT)["results"]
    s, f = r["routes"]
    assert r["same_path"] is True and s["distance_m"] == f["distance_m"] and s["walk_terrain_min"] == f["walk_terrain_min"]
    assert "المعياران يختاران المسار نفسه" in P.answer_for("compare_routes", S.compare_routes(PT), {})


def test_compare_routes_different_paths_common_model():
    out = S.compare_routes(PT_DIFF)
    r = out["results"]
    s, f = {x["criterion"]: x for x in r["routes"]}["shortest_distance"], {x["criterion"]: x for x in r["routes"]}["fastest_terrain"]
    assert r["same_path"] is False and r["destination"]["fac_id"] == "N431920698"
    assert s["distance_m"] < f["distance_m"] and f["walk_terrain_min"] < s["walk_terrain_min"]
    n = {x["fac_id"]: x for x in S.nearest_facility(PT_DIFF, "hospital", "walk_terrain", k=7)["results"]["facilities"]}["N431920698"]
    assert s["distance_m"] == pytest.approx(n["network_distance_m"], abs=0.15)          # shortest = matrix network distance
    assert f["walk_terrain_min"] == pytest.approx(n["walk_terrain_min"], abs=0.01)       # fastest = matrix terrain time
    roles = {ft["properties"]["role"] for ft in out["geojson"]["features"]}
    assert {"route_shortest", "route_fastest", "facility", "query_location"} <= roles


def test_compare_routes_named_and_unknown_hospital():
    assert S.compare_routes(PT, facility="مستشفى رفيديا")["query"]["facility"] == "N431920698"
    with pytest.raises(Exception) as e:
        S.compare_routes(PT, facility="مستشفى غير موجود")
    assert getattr(e.value, "code", "") == "unknown_facility"


def _net_fingerprint():
    net = Engine.get().net("inclusive")
    return (len(net.A), hashlib.sha256(net.A["w"].values.tobytes() + net.A["eq"].values.tobytes()).hexdigest(),
            len(net.mats.get(("bestk", "eq"), {}).get("rows", [])))


def test_closure_rerouted_and_shared_network_intact():
    before_route = S.compare_routes(PT)["results"]
    before_near = S.nearest_facility(PT, "hospital", "walk_terrain", k=3)["results"]["facilities"]
    fp = _net_fingerprint()
    r = S.closure_reroute(PT, closed_edge_uid=UID_REROUTE)["results"]
    assert r["scenario_status"] == "rerouted" and r["original_uses_closed_segment"] is True
    assert r["change"]["distance_m"] == pytest.approx(34.9, abs=0.2) and r["change"]["walk_terrain_min"] == pytest.approx(0.9, abs=0.02)
    assert r["closed_segment"]["hypothetical"] is True
    assert _net_fingerprint() == fp                                                      # shared arrays untouched
    assert S.compare_routes(PT)["results"] == before_route                               # normal route identical afterwards
    assert S.nearest_facility(PT, "hospital", "walk_terrain", k=3)["results"]["facilities"] == before_near


def test_closure_unaffected_when_route_avoids_segment():
    out = S.closure_reroute(PT, closed_edge_uid=UID_FAR)
    r = out["results"]
    assert r["original_uses_closed_segment"] is False
    assert r["alternative"] == {**r["original"], "criterion": "alternative"}
    assert r["scenario_status"] == "unaffected" and r["change"] == {"distance_m": 0.0, "walk_terrain_min": 0.0, "walk_constant_min": 0.0}


@pytest.mark.parametrize("pt,uid,status", [(PT_DEADEND, UID_NO_ALT, "no_alternative"), (PT_ORIGIN_ONLY, UID_ORIGIN_ONLY, "origin_cannot_connect"),
                                           (PT, UID_DEST, "destination_cannot_connect")])
def test_closure_without_feasible_detour(pt, uid, status):
    out = S.closure_reroute(pt, closed_edge_uid=uid)
    r = out["results"]
    assert out["status"] == "ok" and r["scenario_status"] == status and r["alternative"] is None and r["change"] is None
    assert r["original"]["distance_m"] > 0                                               # original route still shown
    assert P.SCEN_AR[status] in P.answer_for("closure_reroute", out, {})


def test_od_path_equals_matrix_costs():
    eng = Engine.get()
    net = eng.net("inclusive")
    snap = net.snap(eng.point(PT_DIFF["lon"], PT_DIFF["lat"])[0])
    for w in ("w", "eq"):
        tot, info = net.point_costs(snap, "hospital", "baseline", w)
        ids = [f[0] for f in info["m"]["facs"]]
        fi = ids.index("N431920698")
        od = net.od_path(snap, "N431920698", w)
        mp = net.matrix_path(snap, info, fi, w)
        assert od[w + "_m"] == pytest.approx(float(tot[fi]), abs=0.05) == pytest.approx(mp[w + "_m"], abs=0.05)


def test_straight_vs_network_same_destination_differences():
    r = S.compare_straight_network(PT)["results"]
    assert r["same_facility"] is True
    for f in r["facilities"]:
        if f["network_distance_m"] is not None:
            assert f["difference_m"] == pytest.approx(f["network_distance_m"] - f["straight_distance_m"], abs=0.11)
    d = S.compare_straight_network(PT_SVN)["results"]
    assert d["same_facility"] is False
    assert d["nearest_by_straight"]["straight_distance_m"] <= d["nearest_by_network"]["straight_distance_m"]
    assert d["nearest_by_network"]["network_distance_m"] <= d["nearest_by_straight"]["network_distance_m"]


def test_nearest_connected_presenter_reports_disconnection():
    fake = {"status": "ok", "query": {"category": "hospital"},
            "results": {"nearest_by_straight": {"name_ar": "أ", "straight_distance_m": 100.0, "network_distance_m": None},
                        "nearest_by_network": {"name_ar": "ب", "network_distance_m": 900.0, "walk_terrain_min": 12.0},
                        "same_facility": False, "straight_nearest_connected": False}}
    txt = P.answer_for("compare_straight_network", fake, {}, intent="nearest_connected")
    assert "غير متصل" in txt and "ب" in txt and "900" in txt


def test_result_cache_reuses_identical_inputs_only():
    kw = dict(category="primary_care", threshold=15, unit="min", method="walk_terrain", network_version="inclusive", speed_m_s=1.35)
    a = S.cached("service_area", S.service_area, **kw)
    assert S.cached("service_area", S.service_area, **kw) is a
    b = S.cached("service_area", S.service_area, **{**kw, "speed_m_s": 0.94})
    assert b is not a and b["results"]["population_covered_pct"] < a["results"]["population_covered_pct"]
    assert a["results"]["population_covered_pct"] == pytest.approx(80.58, abs=0.01)


# ============================================================================== C. real MCP server + agent
@pytest.fixture(scope="module")
def bridge():
    b = A.MCPBridge()
    assert b.ok, b.error
    yield b
    b.close()


def test_server_lists_the_new_tools(bridge):
    names = {t.name for t in bridge.tools}
    assert {"reachable_facilities", "compare_routes", "closure_reroute", "compare_straight_network", "network_segment"} <= names
    assert "search_documents" in names and len(names) == 15       # + documents, resolve_location, route_to_facility


def test_walking_network_500_to_800_followup_lists_added(bridge):
    st = A.MapState(point=dict(PT))
    ag = A.Agent(bridge)
    t1 = ag.ask(QUESTIONS[3], st)
    c1 = t1.tool_calls[0]
    assert c1["mcp_args"]["distance_method"] == "network_distance" and c1["mcp_args"]["radius_m"] == 500
    ids1 = {f["fac_id"] for f in c1["structured"]["results"]["facilities"]}
    st.network_version = "strict"                         # sidebar changed in between: the follow-up keeps the SAME network
    t2 = ag.ask(QUESTIONS[4], st)
    c2 = t2.tool_calls[0]
    assert {k: v for k, v in c2["mcp_args"].items() if k != "radius_m"} == {k: v for k, v in c1["mcp_args"].items() if k != "radius_m"}
    assert c2["mcp_args"]["radius_m"] == 800 and c2["mcp_args"]["network_version"] == "inclusive"
    ids2 = {f["fac_id"] for f in c2["structured"]["results"]["facilities"]}
    added = {f["fac_id"] for f in t2.extra["added"]}
    assert ids1 <= ids2 and added == ids2 - ids1 and len(added) > 0
    assert all(f["network_distance_m"] > 500 for f in t2.extra["added"])
    assert all(P._nm(f) in t2.answer for f in t2.extra["added"])
    assert "أُضيفت" in t2.answer and "ملاحظة: بقيت" in t2.answer
    flagged = {f["properties"]["fac_id"] for f in c2["structured"]["geojson"]["features"] if f["properties"].get("is_new")}
    assert flagged == added


def test_one_factor_comparisons_through_agent(bridge):
    st = A.MapState(point=dict(PT))
    ag = A.Agent(bridge)
    t7 = ag.ask(QUESTIONS[7], st)
    a, b = (c["mcp_args"] for c in t7.tool_calls)
    assert [a["network_version"], b["network_version"]] == ["strict", "inclusive"]
    assert {k: v for k, v in a.items() if k != "network_version"} == {k: v for k, v in b.items() if k != "network_version"}
    assert len(P.turn_layers(t7.tool_calls)) == 2
    t8 = ag.ask(QUESTIONS[8], st)
    a, b = (c["mcp_args"] for c in t8.tool_calls)
    assert [a["speed_m_s"], b["speed_m_s"]] == [1.35, 0.94]
    assert {k: v for k, v in a.items() if k != "speed_m_s"} == {k: v for k, v in b.items() if k != "speed_m_s"}
    f1, f2 = (c["structured"]["results"]["facilities"][0] for c in t8.tool_calls)
    assert f1["fac_id"] == f2["fac_id"] and f2["walk_terrain_min"] == pytest.approx(f1["walk_terrain_min"] * 1.35 / 0.94, abs=0.02)


def test_closure_and_compare_layers_through_agent(bridge):
    st = full_state(polygon=None)
    ag = A.Agent(bridge)
    t = ag.ask(QUESTIONS[13], st)
    assert t.tool_calls[0]["status"] == "ok" and t.tool_calls[0]["mcp_args"]["closed_edge_uid"] == UID_REROUTE
    labels = [L["label"] for L in P.turn_layers(t.tool_calls)]
    assert len(labels) == 3 and any("المقطع المغلق" in x for x in labels)
    assert "افتراضي" in t.answer and "+0.9 دقيقة" in t.answer
    t12 = ag.ask(QUESTIONS[12], st)
    assert [L["layer"] for L in P.turn_layers(t12.tool_calls)] == ["shortest", "fastest"]
