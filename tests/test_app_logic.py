"""
Regression tests for the Arabic app logic (Phase 4.3 fixes, 2026-12-15).

Part A - pure logic (no server): Arabic intent routing, km parsing, follow-up state, settings pass-through, coordinate
validation, Arabic table labels, map-layer labels/legend.
Part B - integration with the REAL project MCP server (official MCP client via app/agent.py MCPBridge): actual tool
arguments and results for the cases listed in the task. No language model is needed (deterministic path / fallback).

Run:  .venv\\Scripts\\python.exe -m pytest tests/test_app_logic.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import agent as A          # noqa: E402
import intents as I        # noqa: E402
import presenters as P     # noqa: E402

PT = {"lon": 35.2568166, "lat": 32.2205323}          # E01/E02 reference point (Nablus centre, QGIS-checked)


def st_with(point=PT, **kw):
    s = A.MapState(point=point)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


# ============================================================================== A. pure logic
@pytest.mark.parametrize("q,dist", [("كم صيدلية ضمن 500 متر", 500), ("ضمن 1 كم", 1000), ("ضمن ١٫٥ كم", 1500), ("ضمن 2 كيلو متر", 2000),
                                    ("ضمن 1,000 متر", 1000), ("لـ800 متر", 800), ("ضمن نصف كيلومتر", 500), ("ضمن 750م", 750)])
def test_distance_parsing_arabic_units(q, dist):
    assert I.parse_distance_m(I.norm(q)) == dist


def test_how_many_vs_km_unit():
    assert I.is_how_many(I.norm("كم صيدلية ضمن 1 كم؟"))
    assert not I.is_how_many(I.norm("أظهر الصيدليات ضمن 1 كم"))


def test_count_routes_to_find_facilities_and_nearest_to_nearest():
    pl = I.plan("كم صيدلية ضمن 500 متر من هذا الموقع؟", st_with())
    assert pl.kind == "tool" and pl.calls[0][0] == "find_facilities"
    assert pl.calls[0][1] == {"categories": ["pharmacy"], "radius_m": 500.0, "distance_method": "straight", "area": "selected_point"}
    pl = I.plan("ما أقرب صيدلية؟", st_with())
    assert pl.calls[0][0] == "nearest_facility" and pl.calls[0][1]["category"] == "pharmacy"


def test_network_distance_requested_explicitly():
    pl = I.plan("كم صيدلية ضمن 1 كم عبر شبكة المشي من هنا؟", st_with())
    assert pl.calls[0][1]["distance_method"] == "network_distance" and pl.calls[0][1]["radius_m"] == 1000


@pytest.mark.parametrize("q", ["ما أقرب صيدلية؟", "كم صيدلية ضمن 500 متر من هذا الموقع؟"])
def test_missing_point_asks_for_clarification(q):
    pl = I.plan(q, st_with(point=None))
    assert pl.kind == "clarify" and "الخريطة" in pl.message


def test_missing_category_asks_for_clarification():
    assert I.plan("ما أقرب مرفق؟", st_with()).kind == "clarify"


@pytest.mark.parametrize("q", ["ما أقرب مستشفى إلى 35.9, 95.2؟", "ما أقرب مستشفى إلى خط الطول 200.5 ودائرة العرض 32.2؟"])
def test_invalid_coordinates_rejected_before_any_tool(q):
    pl = I.plan(q, st_with(point=None))
    assert pl.kind == "clarify" and "غير صالحة" in pl.message


def test_followup_without_previous_search_asks():
    pl = I.plan("غيّرها لـ800 متر", st_with())
    assert pl.kind == "clarify"


def test_followup_changes_only_radius():
    st = st_with()
    stored = {"categories": ["pharmacy"], "distance_method": "network_distance", "network_version": "inclusive",
              "point": {"lon": 35.1, "lat": 32.1}, "radius_m": 500.0}
    st.last_radius_search = {"mcp_args": stored, "status": "ok"}
    for q in ("غيّرها لـ800 متر", "غير المسافة إلى 800 متر", "ماذا عن 0.8 كم؟"):
        pl = I.plan(q, st)
        assert pl.intent == "followup_radius"
        assert pl.full_args == {**stored, "radius_m": 800.0}
    assert stored["radius_m"] == 500.0                     # stored state not mutated


def test_failed_or_unrelated_calls_do_not_overwrite_radius_state():
    st = st_with()
    good = {"categories": ["pharmacy"], "distance_method": "straight", "network_version": "inclusive", "point": PT, "radius_m": 500.0}
    A.remember(st, "find_facilities", {}, good, {"status": "ok"})
    A.remember(st, "find_facilities", {}, {**good, "radius_m": 900.0}, {"status": "invalid_parameters"})
    A.remember(st, "nearest_facility", {}, {"point": PT, "category": "hospital"}, {"status": "ok"})
    A.remember(st, "find_facilities", {}, {"categories": ["pharmacy"], "polygon": {}}, {"status": "ok"})   # not a radius search
    assert st.last_radius_search["mcp_args"] == good


@pytest.mark.parametrize("tool,args", [("summarize_by", {"metric": "pct_population_within", "category": "hospital", "minutes": 15}),
                                       ("service_area", {"category": "hospital", "minutes": 15}),
                                       ("coverage_gaps", {"category": "pharmacy", "metres": 1000}),
                                       ("nearest_facility", {"category": "hospital", "from": "selected_point"})])
def test_sidebar_settings_reach_every_applicable_tool(tool, args):
    out, err = A.to_mcp_args(tool, args, st_with(network_version="strict", speed_m_s=0.94))
    assert err is None and out["network_version"] == "strict" and out["speed_m_s"] == 0.94


def test_table_headers_are_arabic_with_units():
    cols, rows = P.table_rows("nearest_facility", [{"rank": 1, "name_ar": "", "name_en": "X", "network_distance_m": 10.0,
                                                    "walk_terrain_min": 1.0, "network_status": "reachable"}])
    assert "مسافة الشبكة (م)" in cols and "مشي مع الانحدار (د)" in cols
    assert rows[0]["الاسم"] == "X" and rows[0]["الاتصال"] == "متصل"
    assert not any(c.isascii() and c.replace("_", "").isalpha() for c in cols)


def _fake_call(name, method, version, roles=("route",), assumed=True):
    feats = [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
              "properties": {"role": r, "assumed_connection": assumed}} for r in roles]
    return {"name": name, "mcp_args": {}, "structured": {"status": "ok", "query": {"method": method, "category": "hospital",
            "threshold": 15, "unit": "min", "speed_m_s": 1.35}, "network_version": {"version": version},
            "geojson": {"type": "FeatureCollection", "features": feats}}}


def test_route_legend_distinguishes_fastest_and_shortest():
    fast = P.legend_entries(P.turn_layers([_fake_call("nearest_facility", "walk_terrain", "inclusive")]))
    short = P.legend_entries(P.turn_layers([_fake_call("nearest_facility", "network_distance", "inclusive")]))
    assert any("أسرع مسار مشي منمذج مع الانحدار" in t for _, t in fast)
    assert any("أقصر مسار حسب المسافة" in t for _, t in short)
    assert any("وصلة مفترضة" in t for _, t in fast)


@pytest.mark.parametrize("q", ["أين أقرب مركز غسيل كلى؟", "ما أقرب طبيب أسنان؟"])
def test_out_of_scope_questions_get_scope_message_no_tool(q):
    pl = I.plan(q, st_with())
    assert pl.kind == "clarify" and pl.intent == "out_of_scope" and "ثلاثة أنواع" in pl.message


def test_language_model_tool_list_has_no_documents_or_dentists():      # documents are routed by rules (app/documents.py)
    names = [t["function"]["name"] for t in A.COMPACT_TOOLS]
    assert "search_documents" not in names and len(names) == 11          # 7 GIS + 4 route tools (2026-12-15)
    assert "dentist" not in str(A.COMPACT_TOOLS) and "search_documents" not in A.SYSTEM
    assert A.CATS == ["hospital", "primary_care", "pharmacy"] == I.SITE_CATS
    assert I.plan("كم مرفق صحي ضمن 500 متر من هنا؟", st_with()).calls[0][1]["categories"] == ["hospital", "primary_care", "pharmacy"]


def test_no_geojson_turn_clears_layers_and_two_layers_have_distinct_labels():
    assert P.turn_layers([{"name": "pcbs_indicator", "structured": {"status": "ok", "results": {}}}]) == []
    L = P.turn_layers([_fake_call("service_area", "walk_terrain", "strict", ("service_area_network_lines",)),
                       _fake_call("service_area", "walk_terrain", "inclusive", ("service_area_network_lines",))])
    assert len(L) == 2 and L[0]["label"] != L[1]["label"] and "الصارمة" in L[0]["label"] and "الشاملة" in L[1]["label"]


# ============================================================================== B. integration with the real MCP server
@pytest.fixture(scope="module")
def bridge():
    b = A.MCPBridge()
    if not b.ok:
        pytest.skip(f"MCP server unavailable: {b.error}")
    yield b
    b.close()


def test_count_500_then_followup_800_real_tools(bridge):
    st = st_with()
    ag = A.Agent(bridge)                                    # fast path: no LLM call for these clear questions
    t1 = ag.ask("كم صيدلية ضمن 500 متر من هذا الموقع؟", st)
    c1 = t1.tool_calls[0]
    assert c1["name"] == "find_facilities" and c1["mcp_args"]["radius_m"] == 500.0
    assert c1["structured"]["results"]["count_total"] == 14 and "**14**" in t1.answer
    t2 = ag.ask("غيّرها لـ800 متر", st)
    c2 = t2.tool_calls[0]
    assert c2["name"] == "find_facilities"
    assert {k: v for k, v in c2["mcp_args"].items() if k != "radius_m"} == {k: v for k, v in c1["mcp_args"].items() if k != "radius_m"}
    assert c2["mcp_args"]["radius_m"] == 800.0
    assert c2["structured"]["results"]["count_total"] == 22 and "**22**" in t2.answer
    assert "خط مستقيم" in t2.answer


def test_failed_call_between_does_not_break_followup(bridge):
    st = st_with()
    ag = A.Agent(bridge)
    ag.ask("كم صيدلية ضمن 500 متر من هذا الموقع؟", st)
    bad = ag.ask("ما أقرب مستشفى إلى خط الطول 35.9 ودائرة العرض 33.5؟", st)   # outside coverage
    assert bad.tool_calls[0]["status"] == "outside_coverage"
    t = ag.ask("غيّرها لـ800 متر", st)
    assert t.tool_calls[0]["mcp_args"]["point"] == PT and t.tool_calls[0]["structured"]["results"]["count_total"] == 22


def test_nearest_hospital_route_reaches_map(bridge):
    t = A.Agent(bridge).ask("ما أقرب مستشفى إلى النقطة التي اخترتها؟", st_with())
    c = t.tool_calls[0]
    assert c["structured"]["results"]["facilities"][0]["fac_id"] == "N4755252221"          # St Luke's (QGIS reference)
    L = P.turn_layers(t.tool_calls)
    roles = [f["properties"]["role"] for f in L[0]["geojson"]["features"]]
    assert roles.count("route") >= 1 and L[0]["route_kind"] == "fastest_terrain"


def test_settings_reach_summarize_by_and_service_area(bridge):
    q_rank = "رتّب التجمعات حسب نسبة السكان ضمن 15 دقيقة من مستشفى"
    q_sa = "ما نسبة السكان ضمن 15 دقيقة من مستشفى؟"
    out = {}
    for nv, sp in (("inclusive", 1.35), ("strict", 0.94)):
        st = st_with(network_version=nv, speed_m_s=sp)
        for q in (q_rank, q_sa):
            c = A.Agent(bridge).ask(q, st).tool_calls[0]
            s = c["structured"]
            assert c["mcp_args"]["network_version"] == nv and c["mcp_args"]["speed_m_s"] == sp
            assert s["network_version"]["version"] == nv and s["query"]["speed_m_s"] == sp      # echoed by the GIS tool
            out[(nv, q)] = s["results"]
    assert out[("inclusive", q_sa)]["population_covered_pct"] == pytest.approx(31.34, abs=0.01)      # baseline reference
    assert out[("strict", q_sa)]["population_covered_pct"] < out[("inclusive", q_sa)]["population_covered_pct"]
    assert out[("strict", q_rank)]["ranked"] != out[("inclusive", q_rank)]["ranked"]


def test_compare_networks_two_layers_then_no_map_turn_clears(bridge):
    st = st_with()
    ag = A.Agent(bridge)
    t = ag.ask("قارن بين الشبكة الصارمة والشاملة لمنطقة خدمة 15 دقيقة من مستشفى", st)
    assert [c["mcp_args"]["network_version"] for c in t.tool_calls] == ["strict", "inclusive"]
    L = P.turn_layers(t.tool_calls)
    assert len(L) == 2 and len({x["label"] for x in L}) == 2
    t2 = A.fallback("كم كان عدد سكان مخيم بلاطة سنة 2021؟", st, bridge)
    assert t2.tool_calls[0]["name"] == "pcbs_indicator" and P.turn_layers(t2.tool_calls) == []


def test_fallback_km_and_labelled(bridge):
    t = A.fallback("كم صيدلية ضمن 1 كم من هذا الموقع؟", st_with(), bridge)
    assert t.mode.startswith("fallback") and "ليس نموذج لغة" in t.answer
    assert t.tool_calls[0]["mcp_args"]["radius_m"] == 1000.0 and t.tool_calls[0]["status"] == "ok"


def test_missing_point_makes_no_tool_call(bridge):
    t = A.Agent(bridge).ask("ما أقرب صيدلية؟", st_with(point=None))
    assert t.tool_calls == [] and "الخريطة" in t.answer


def test_server_tool_count(bridge):
    names = [t.name for t in bridge.tools]
    assert "search_documents" in names and len(names) == 15          # 7 GIS + 5 route + 2 location + documents (2026-12-17)


@pytest.mark.parametrize("nv", ["strict", "inclusive"])
def test_nearest_hospital_route_on_both_networks(bridge, nv):
    t = A.Agent(bridge).ask("ما أقرب مستشفى إلى النقطة التي اخترتها؟", st_with(network_version=nv))
    c = t.tool_calls[0]
    assert c["status"] == "ok" and c["structured"]["network_version"]["version"] == nv
    routes = [f for f in c["structured"]["geojson"]["features"] if f["properties"].get("role") == "route"]
    assert routes and c["structured"]["results"]["facilities"][0]["network_distance_m"] > 0


@pytest.mark.parametrize("nv", ["strict", "inclusive"])
def test_clinic_service_area_on_both_networks(bridge, nv):
    t = A.Agent(bridge).ask("أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة", st_with(network_version=nv))
    c = t.tool_calls[0]
    s = c["structured"]
    assert c["name"] == "service_area" and s["status"] == "ok" and s["network_version"]["version"] == nv
    assert s["query"]["category"] == "primary_care" and s["geojson"]["features"]
    if nv == "inclusive":
        assert s["results"]["population_covered_pct"] == pytest.approx(80.58, abs=0.01)     # validated Phase 2 reference


def test_ministry_question_uses_only_the_document_search(bridge):
    t = A.fallback("ماذا تقول وزارة الصحة عن عدد المستشفيات والأسرّة؟", st_with(), bridge)
    assert [c["name"] for c in t.tool_calls] == ["search_documents"]


# ------------------------------------------------------------------ population questions read the PCBS table without the language model
@pytest.mark.parametrize("q,locality,year", [
    ("ما عدد سكان مدينة نابلس عام 2020 حسب الجهاز المركزي للإحصاء؟", "نابلس", 2020), ("كم عدد سكان نابلس؟", "نابلس", None),
    ("ما عدد سكان المدينة؟", "نابلس", None), ("كم كان عدد سكان مخيم بلاطة سنة 2021؟", "مخيم بلاطة", 2021),
    ("ما عدد سكان مخيم عسكر الجديد؟", "مخيم عسكر الجديد", None), ("ما عدد سكان زواتا؟", "زواتا", None)])
def test_population_plan(q, locality, year):
    a = A.population_plan(q).calls[0][1]
    assert a["locality"] == locality and a.get("year") == year


@pytest.mark.parametrize("q", ["كم عدد السكان؟", "كم نسبة السكان ضمن 15 دقيقة؟", "ما عدد سكان مخيم عسكر؟"])
def test_population_plan_asks_when_incomplete(q):
    assert A.population_plan(q).kind == "clarify"


@pytest.mark.parametrize("q", ["ما عدد سكان حي رفيديا؟", "كم زاد عدد سكان نابلس بين 2017 و2021؟",
                               "ما نسبة السكان ضمن 15 دقيقة من مستشفى؟", "ما عدد السكان الذين يبعدون أكثر من 1 كم عن أقرب صيدلية؟",
                               "ما نسبة السكان الذين تبلغ أعمارهم 65 عاماً فأكثر في مخيم بلاطة؟", "ما أقرب مستشفى؟"])
def test_population_plan_leaves_other_questions(q):
    assert A.population_plan(q) is None


def test_population_growth_plan():
    a = A.population_plan("ما نسبة النمو السكاني في مخيم عسكر الجديد بين 2017 و2021؟").calls[0][1]
    assert a == {"indicator": "population_growth_pct", "locality": "مخيم عسكر الجديد", "year_from": 2017, "year_to": 2021}


@pytest.mark.parametrize("q", ["ما نسبة السكان الذين تبلغ أعمارهم 65 عاماً فأكثر في مخيم بلاطة؟", "ما عدد سكان حي رفيديا في نابلس؟"])
def test_fallback_never_gives_total_population_for_a_subgroup(q):
    assert A.route_rule(q, A.MapState()) is None
