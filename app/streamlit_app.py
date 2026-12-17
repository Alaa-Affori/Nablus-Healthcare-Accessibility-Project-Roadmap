"""








Nablus healthcare accessibility - Arabic chat & map (Phase 4.3, revised 2026-12-15).








Run: .venv\\Scripts\\python.exe -m streamlit run app\\streamlit_app.py    (or run_app.bat)

















All numbers come from the project MCP server (official MCP client). Clear, complete questions use a deterministic








tool path with grounded template answers; other questions go to Qwen3 (local Ollama), which selects the tools.








Optional test log: set NABLUS_UI_LOG=<path.jsonl> to record every turn (tool arguments, statuses, map layers).








"""








from __future__ import annotations

















import html
import json








import os








import re
import sys








import time








from pathlib import Path

















import folium








import pandas as pd








import pyogrio








import streamlit as st








import streamlit.components.v1 as components








from folium.plugins import Draw, Fullscreen








from pyproj.transformer import TransformerGroup








from streamlit_folium import st_folium

















APP = Path(__file__).resolve().parent








ROOT = APP.parent








sys.path.insert(0, str(APP))








import intents  # noqa: E402








import presenters as P  # noqa: E402








from agent import (CHAT_MODEL, NUM_CTX, OLLAMA_URL, Agent, MapState, MCPBridge, TurnResult, fallback,  # noqa: E402








                   run_plan)

















st.set_page_config(page_title="الوصول إلى الرعاية الصحية – نابلس", page_icon="🏥", layout="wide")








UI_LOG = os.environ.get("NABLUS_UI_LOG")

















CAT_AR = intents.CAT_AR








CAT_COL = {"hospital": "#d1495b", "primary_care": "#00a37a", "pharmacy": "#257de0"}      # site scope: 3 facility types








SITE_CATS = intents.SITE_CATS








TOOL_AR = {"find_facilities": "البحث عن المرافق", "nearest_facility": "أقرب مرفق", "service_area": "منطقة الخدمة",








           "coverage_gaps": "فجوات التغطية", "pcbs_indicator": "مؤشر الإحصاء الفلسطيني", "summarize_by": "ترتيب التجمعات",








           "list_layers": "قائمة الطبقات", "reachable_facilities": "المرافق ضمن زمن مشي", "compare_routes": "أقصر مقابل أسرع مسار",








           "closure_reroute": "محاكاة إغلاق مقطع", "compare_straight_network": "مستقيم مقابل مشي", "network_segment": "مقطع طريق",








           "resolve_location": "تحديد المكان من النص", "route_to_facility": "مسار مشي إلى مرفق محدد", "search_documents": "البحث في وثائق نابلس"}








ROUTE_STYLE = {"route_shortest": ("#257de0", 6, "أقصر مسار (حسب المسافة)"), "route_fastest": ("#f47230", 4, "أسرع مسار (زمن مع الانحدار)"),








               "route_original": ("#5b6b7c", 7, "المسار الأصلي"), "route_alternative": ("#00a37a", 4, "المسار البديل (إغلاق افتراضي)"),








               "closed_segment": ("#d1495b", 9, "🚧 مقطع مغلق افتراضياً"), "straight_line": ("#1d2b3a", 2, "خط مستقيم (مسافة جوية)")}

















EXAMPLES = [








    ("الأسئلة الأساسية", [








        ("ما أقرب مستشفى من النقطة اللي حددتها؟ اعرض المسار ومسافة المشي والزمن التقديري.", ["📍"]),








        ("اعرض أقرب ثلاث عيادات مرتّبة حسب زمن المشي.", ["📍"]),








        ("كم صيدلية ضمن 500 متر عبر طرق المشي؟ اعرض أسماءها والمسافة لكل صيدلية.", ["📍"]),








        ("غيّر نطاق البحث إلى 800 متر. شو الصيدليات اللي انضافت؟", ["🔁"]),








        ("كم مستشفى وعيادة وصيدلية داخل المنطقة اللي رسمتها؟ اعرضهم على الخريطة.", ["⬠"]),








        ("من أي أجزاء شبكة الطرق بقدر أوصل لأقرب عيادة خلال 15 دقيقة؟", []),








    ]),








    ("📄 من الوثائق والدراسات", [
        ("أين تخطط البلدية لإنشاء مستشفى جديد، وهل تدعم الخريطة هذا الاختيار؟", []),
        ("ما أسباب صعوبة الوصول إلى الخدمات العامة في مدينة نابلس؟", []),
        ("العيادات قريبة من مخيم بلاطة، فما الذي لا يزال يعيق الحصول على الرعاية؟", []),
        ("هل زواتا بعيدة عن المستشفيات، وهل تتفق الدراسات مع الخريطة؟", []),
        ("كيف أثّر إغلاق نابلس عام 2022 على الخدمات الصحية؟", []),
        ("هل تغيّر توفر الصيدليات في بيت وزن منذ عام 2013؟", []),
    ]),
    ("مقارنات", [








        ("هل أقرب مستشفى بالمسافة الجوية هو نفسه الأقرب عبر الطرق؟ وكم الفرق بين المسافة الجوية ومسافة المشي؟", ["📍"]),








        ("هل بتغيّر أقرب مستشفى إذا استخدمت Strict بدل Inclusive؟ قارن المسافة والزمن واعرض النتيجتين على الخريطة.", ["📍"]),








        ("إذا مشيت بسرعة أبطأ، قديش بصير زمن الوصول لأقرب عيادة؟ قارن بالسرعة العادية.", ["📍"]),








        ("إذا ما في طريق مشي متصل لأقرب مستشفى جغرافيًا، شو أقرب مستشفى بقدر أوصل له؟", ["📍"]),








        ("قارن بين الشبكة الصارمة والشاملة لمنطقة خدمة 15 دقيقة من مستشفى", []),








    ]),








    ("📝 حدّد موقعك بالكلام (بدون خريطة)", [








        ("أنا عند دوار التعاون، وين أقرب صيدلية؟", []),








        ("أنا عند جامعة النجاح الحرم الجديد، قديش بدي وقت لأوصل لمستشفى رفيديا؟", []),








        ("أنا بوسط البلد، شو في عيادات بقدر أوصلها بربع ساعة؟", []),








        ("وين مستشفى النجاح؟", []),








        ("قديش المسافة بين مستشفى النجاح ومستشفى رفيديا مشي؟", []),








        ("أنا بشارع الجامعة، كيف بروح لمستشفى النجاح مشي؟", []),








    ]),








    ("مسارات وسيناريوهات", [








        ("من موقعي، أي عيادات وصيدليات بقدر أوصلها خلال 15 دقيقة مشيًا؟ اعرض المسارات.", ["📍"]),








        ("لنفس المستشفى، قارن أقصر طريق بأسرع طريق مع الانحدار. اعرض المسارين والمسافة والزمن لكل واحد.", ["📍"]),








        ("إذا افترضنا إن هالمقطع من الطريق مغلق، شو المسار البديل لنفس المستشفى وكم دقيقة بزيد؟", ["📍", "🚧"]),








    ]),








    ("السكان والتجمعات", [








        ("ما عدد السكان الذين يبعدون أكثر من 1 كم عبر شبكة المشي عن أقرب صيدلية؟", []),








        ("رتّب التجمعات حسب نسبة السكان ضمن 15 دقيقة من مستشفى", []),








        ("أي التجمعات لديها أقل عدد من الصيدليات لكل 10,000 نسمة؟", []),








    ]),








]








GEO_ERR = {"denied": "رُفض إذن الوصول إلى الموقع في المتصفح.",








           "unavailable": "تعذّر تحديد موقعك حالياً (الخدمة غير متاحة على هذا الجهاز).",








           "timeout": "انتهت مهلة تحديد الموقع.", "unsupported": "هذا المتصفح لا يدعم تحديد الموقع.",








           "unknown": "تعذّر تحديد الموقع."}

















from ui.theme import CSS  # noqa: E402

















st.markdown(CSS, unsafe_allow_html=True)


























# ============================================================================= resources (cached)








@st.cache_resource(show_spinner="تشغيل خادم MCP وتحميل الشبكات…")








def get_bridge():








    b = MCPBridge()








    if b.ok:








        b.call("nearest_facility", {"point": {"lon": 35.2568, "lat": 32.2205}, "category": "hospital", "k": 1,








                                    "include_routes": False})        # warm-up: load the Inclusive network once








    return b


























@st.cache_resource(show_spinner=False)








def start_warmup(_bridge):








    """Background warm-up so the first questions are fast: routing matrices for the 3 categories on both networks (both








    weights), and the chat model + constant prompt prefix. Results are identical to cold calls (same code, same inputs)."""








    import threading








    info = {"gis_s": None, "llm": None}

















    def run():








        t = time.perf_counter()








        for nv in ("inclusive", "strict"):








            for cat in SITE_CATS:








                _bridge.call("nearest_facility", {"point": {"lon": 35.2568, "lat": 32.2205}, "category": cat, "k": 1,








                                                  "network_version": nv, "include_routes": False})








        _bridge.call("resolve_location", {"name": "دوار التعاون"})      # loads the place index once (cached in the server)








        info["gis_s"] = round(time.perf_counter() - t, 1)








        log_turn("warmup", {"gis_s": info["gis_s"]})








        a = Agent(_bridge)








        if a.ollama_ok()[0]:








            info["llm"] = a.warm()








            log_turn("warmup", {"llm": info["llm"]})








    threading.Thread(target=run, daemon=True).start()








    return info


























@st.cache_data(show_spinner=False)








def base_layers():








    t = [x for x in TransformerGroup("EPSG:28191", "EPSG:4326", always_xy=True).transformers








         if "Palestine 1923 to WGS 84 (1)" in x.description][0]








    loc = pyogrio.read_dataframe(ROOT / "data/processed/nablus_health.gpkg", layer="localities")








    import shapely








    loc["geometry"] = [shapely.transform(g, lambda x, y: t.transform(x, y), interleaved=False) for g in loc.geometry]








    locs = json.loads(loc[["LOCCODE", "NAMEEN", "NAMEAR", "geometry"]].set_crs(4326, allow_override=True).to_json())








    F = pyogrio.read_dataframe(ROOT / "data/processed/phase2/nablus_accessibility.gpkg", layer="facilities_phase2")








    F = F[(F.eligible_baseline == 1) & F.category.isin(SITE_CATS)]








    lon, lat = t.transform(F.geometry.x.values, F.geometry.y.values)








    fac = pd.DataFrame({"fac_id": F.fac_id, "name_ar": F.name_ar.fillna(""), "name_en": F.name_en.fillna(""),








                        "category": F.category, "lon": lon, "lat": lat})








    return locs, fac


























@st.cache_data(show_spinner="حساب مؤشرات التغطية للإعدادات المختارة…", ttl=3600)








def kpis(network_version: str, speed: float):








    """Coverage cards for the CURRENT sidebar settings (each call is an MCP tool call; cached per settings)."""








    b = get_bridge()








    out = {}








    out["fac_in"] = 0








    for cat in SITE_CATS:                       # facilities inside the 7 localities, the site's 3 categories only








        r = b.call("summarize_by", {"metric": "facility_count", "category": cat})








        rows = (r.get("results") or {}).get("ranked", [])








        out["pop"] = sum(x["pcbs_population_2020"] for x in rows)








        out["fac_in"] += sum(x["facility_count"] for x in rows)








    for cat in ("hospital", "primary_care"):








        r = b.call("service_area", {"category": cat, "threshold": 15, "unit": "min", "method": "walk_terrain",








                                    "network_version": network_version, "speed_m_s": speed, "include_geometry": False})








        res = r.get("results") or {}








        out[cat] = res.get("population_covered_pct")








        out[cat + "_used"] = ((r.get("network_version") or {}).get("version"), (r.get("query") or {}).get("speed_m_s"))








    return out


























_geo_component = components.declare_component("geolocate", path=str(APP / "components" / "geolocate"))


























def log_turn(kind: str, payload: dict):








    if not UI_LOG:








        return








    with open(UI_LOG, "a", encoding="utf-8") as f:








        f.write(json.dumps({"t": round(time.time(), 2), "kind": kind, **payload}, ensure_ascii=False, default=str) + "\n")


























def area_note_ar(note) -> str:








    """Arabic text for the search-area note returned by find_facilities (the MCP server answers in English)."""








    n = str(note or "")








    if "straight-line radius" in n:








        return "دائرة بنصف قطر بخط مستقيم – للعرض فقط، وليست منطقة خدمة مشي"








    from agent import GAZETTEER                      # locality names (Arabic) already used by the app








    return (GAZETTEER.get(n) or (n,))[0]


























def turn_record(tr: TurnResult, layers: list) -> dict:








    calls = []








    for c in tr.tool_calls:








        s = c.get("structured") or {}








        res = s.get("results") or {}








        calls.append({"name": c["name"], "selected_by": c.get("selected_by"), "status": c.get("status"),








                      "mcp_args": {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "polygon"},








                      "used": P.settings_used(c), "count_total": res.get("count_total"),








                      "population_covered_pct": res.get("population_covered_pct"), "count_by_category": res.get("count_by_category"),








                      "fac_ids": [f.get("fac_id") for f in res.get("facilities") or []][:60],








                      "routes_drawn": res.get("routes_drawn"), "same_path": res.get("same_path"),








                      "scenario_status": res.get("scenario_status"), "change": res.get("change"),








                      "first": ((res.get("facilities") or [{}])[0].get("name_en") if res.get("facilities") else None)})








    return {"question": tr.question, "mode": tr.mode, "intent": tr.intent, "answer": tr.answer[:400], "calls": calls,








            "documents": {k: v for k, v in ((tr.extra or {}).get("documents") or {}).items() if k in ("state", "reason")},
            "added": [f.get("fac_id") for f in (tr.extra or {}).get("added", [])], "deferred": bool(tr.pending),








            "location": location_record(tr), "origin": {k: (mstate.origin or {}).get(k) for k in ("source", "name_ar", "name_en", "kind",








                                                                                                 "lon", "lat", "approximate", "match_method", "confidence", "place_id")} if mstate.origin else None,








            "options": [{"name_ar": o.get("name_ar"), "kind": o.get("kind"), "place_id": o.get("place_id")} for o in (tr.extra or {}).get("options", [])],








            "point": mstate.point, "polygon": bool(mstate.polygon), "polygon_geom": mstate.polygon,








            "network": mstate.network_version, "speed": mstate.speed_m_s,








            "layers": [L["label"] for L in layers], "timing": {"selection": tr.selection_seconds, "gis": tr.gis_seconds,








                                                                "answer": tr.answer_seconds, "total": tr.total_seconds,








                                                                "result": tr.result_seconds, "location": getattr(tr, "location_seconds", 0.0)}}


























def location_record(tr: TurnResult) -> dict | None:








    c = next((c for c in tr.tool_calls if c["name"] == "resolve_location"), None)








    if not c:








        return None








    r = (c.get("structured") or {}).get("results") or {}








    out = {}








    for role in ("origin", "destination", "target", "resolution"):








        x = r.get(role)








        if x:








            p = x.get("place") or {}








            out[role] = {"status": x.get("status"), "place_id": p.get("place_id"), "name_ar": p.get("name_ar"), "kind": p.get("kind"),








                         "lon": p.get("lon"), "lat": p.get("lat"), "source": p.get("source"), "match_method": p.get("match_method"),








                         "confidence": p.get("confidence"), "approximate": p.get("approximate"), "fac_id": p.get("fac_id"),








                         "reason": x.get("reason"), "known_outside_city": x.get("known_outside_city")}








    out["origin_kind"] = r.get("origin_kind")








    out["residual"] = r.get("residual")








    return out


























# ============================================================================= session








ss = st.session_state








bridge = get_bridge()








warm = start_warmup(bridge) if bridge.ok else {}








if "agent" not in ss:








    ss.agent = Agent(bridge)








    ss.state = MapState()








    ss.turns = []








    ss.layers = []








    ss.last_click = None








    ss.last_draw = None








    ss.geo_ts = None








    ss.geo_msg = None








    ss.seg_msg = None








    ss.map_center = None








    ss.map_zoom = None








    ss.auto_fit = True








    ss.selected_facility = None








ag: Agent = ss.agent








mstate: MapState = ss.state

















# ============================================================================= top bar: brand, place search, settings, stats








okL, msgL = ag.ollama_ok()








locs, fac = base_layers()








_FAC_LOOKUP = {r.fac_id: (float(r.lat), float(r.lon)) for r in fac.itertuples()}








map_modes = {"browse": "🧭 استعراض الخريطة", "point": "📍 تحديد موقع الانطلاق",








             "polygon": "⬠ رسم مضلع", "segment": "🚧 اختيار مقطع طريق مغلق"}


























def _clear_selection():








    mstate.point = mstate.polygon = mstate.closed_segment = None








    mstate.origin = mstate.pending_location = None








    ss.last_click = ss.last_draw = "cleared"








    st.rerun()


























with st.container(key="topbar"):








    tb_a, tb_s, tb_b = st.columns([0.62, 1.0, 0.72], gap="small", vertical_alignment="center")








    with tb_b:








        st.markdown(








            "<div class='brand'><div class='logo'><svg viewBox='0 0 24 24' fill='none' stroke='currentColor' "








            "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'>"








            "<path d='M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10z'/><path d='M9.5 11h5M12 8.5v5'/></svg></div>"








            "<div><b>وصول · نابلس</b><span>الوصول مشياً إلى الرعاية الصحية</span></div></div>",








            unsafe_allow_html=True)








    with tb_s:








        with st.container(key="searchbox"):








            with st.form(key="place_search_form", border=False, clear_on_submit=True):








                sc_in, sc_go = st.columns([1, 0.14], gap="small", vertical_alignment="center")








                place_q = sc_in.text_input("ابحث عن مكان", placeholder="ابحث عن مكان… مثل «دوار التعاون»",








                                           label_visibility="collapsed", key="place_query", help="")
                search_go = sc_go.form_submit_button("Search", use_container_width=True)








    with tb_a:








        a_set, a_stat, a_geo, a_dot = st.columns([0.4, 0.95, 1.0, 0.24], gap="small", vertical_alignment="center")








        with a_set:








            with st.popover("⚙️", use_container_width=True, help="الإعدادات والأدوات"):








                st.markdown("**إعدادات المحادثة والمشي**")








                mode = st.radio("وضع المحادثة", ["llm", "fallback"], index=0 if okL else 1, key="chat_mode",








                                format_func=lambda v: "نموذج اللغة (Qwen3)" if v == "llm" else "وضع احتياطي بالقواعد (ليس ذكاءً اصطناعياً)")








                ag.fast_path = st.checkbox("مسار سريع للأسئلة الواضحة (بدون نموذج لغة)", value=True, key="fast_path",








                                           help="عدّ المرافق، أقرب مرفق، مناطق الخدمة، الفجوات، الترتيب، وتعديل المسافة: تُختار الأداة بالقواعد "








                                                "وتُصاغ الإجابة من نتيجة الأداة مباشرة.")








                mstate.network_version = st.radio("شبكة المشي", ["inclusive", "strict"], index=0, key="network_version",








                                                  format_func=lambda v: P.NET_AR[v])








                mstate.speed_m_s = st.radio("سرعة المشي على أرض مستوية", [1.35, 0.94], index=0, key="speed_m_s",








                                            format_func=lambda v: f"{v} م/ث" + (" (افتراضي)" if v == 1.35 else " (بطيئة)"))








                st.caption("تُرسل الشبكة والسرعة إلى كل أداة تعتمد عليهما، وتظهر الإعدادات الفعلية تحت كل نتيجة.")








                if not okL:








                    st.caption(msgL)








                st.divider()








                map_mode = st.radio("وضع النقر على الخريطة", ["browse", "point", "polygon", "segment"], index=0, key="map_mode",








                                    format_func=map_modes.get,








                                    help="وضع الاستعراض الافتراضي لا يغيّر موقع الانطلاق عند النقر. اختر وضعاً آخر لتحديد موقع أو مقطع طريق مغلق.")








                st.markdown("**📍 موقع الانطلاق الحالي**")








                st.write(f"نقطة: {mstate.point['lat']:.5f}، {mstate.point['lon']:.5f}" if mstate.point else "نقطة: لا يوجد")








                og = mstate.origin or {}








                if mstate.point:








                    src = {"text": "من وصفك في المحادثة", "map": "من النقر على الخريطة", "gps": "من موقع المتصفح (GPS)",








                           "manual": "من الإحداثيات اليدوية", "option": "من اختيارك"}.get(og.get("source"), "من الخريطة")








                    st.markdown(f"<div class='origin-box'>📍 <b>موقع الانطلاق الحالي:</b> {og.get('name_ar') or og.get('name_en') or 'نقطة على الخريطة'}"








                                f"<br><span style='font-size:12px'>{src}" + (" · نقطة تقريبية" if og.get("approximate") else "") + "</span></div>",








                                unsafe_allow_html=True)








                st.caption("💬 يمكنك أيضاً وصف موقعك في المحادثة، مثل: «أنا عند دوار التعاون» أو «I am near Rafidia Hospital».")








                st.write("مضلع: " + ("مرسوم" if mstate.polygon else "لا يوجد"))








                seg = mstate.closed_segment








                st.write("مقطع مغلق (افتراضي): " + (f"{seg['length_m']:.0f} م – {seg.get('highway')} – {P.NET_AR.get(seg['network'])}" if seg else "لا يوجد"))








                if seg and st.button("إلغاء المقطع المغلق", use_container_width=True, key="cancel_seg"):








                    mstate.closed_segment = None








                    st.rerun()








                with st.expander("إدخال الإحداثيات يدوياً"):








                    lon_in = st.text_input("خط الطول (Longitude)", value=f"{mstate.point['lon']:.6f}" if mstate.point else "", placeholder="35.2568")








                    lat_in = st.text_input("دائرة العرض (Latitude)", value=f"{mstate.point['lat']:.6f}" if mstate.point else "", placeholder="32.2205")








                    if st.button("تعيين كنقطة مختارة", use_container_width=True):








                        p, bad = intents.validate_lonlat(lon_in, lat_in)








                        if bad:








                            st.error(bad)








                            log_turn("manual_coordinates", {"error": bad, "input": [lon_in, lat_in]})








                        else:








                            mstate.point = p








                            mstate.origin, mstate.pending_location = {"source": "manual"}, None








                            ss.geo_msg = None








                            log_turn("manual_coordinates", {"point": p})








                            st.rerun()








                if st.button("مسح التحديد", use_container_width=True, key="clear_sel"):








                    _clear_selection()








        with a_stat:








            with st.popover("إحصائيات", use_container_width=True):








                st.markdown("**مؤشرات التغطية**")








                if not bridge.ok:








                    st.error(f"تعذّر تشغيل خادم MCP: {bridge.error}")








                else:








                    k = kpis(mstate.network_version, float(mstate.speed_m_s or 1.35))








                    nv_used, sp_used = k["hospital_used"]








                    setting = f"مشي مع الانحدار · {P.NET_AR.get(nv_used, nv_used)} · {sp_used} م/ث"








                    st.caption("بطاقتا التغطية تُحسبان بإعدادات الشبكة والسرعة الحالية.")








                    tiles = [(f"{k['pop']:,}", "سكان منطقة الدراسة", "PCBS – إسقاط 2020 (لا يتأثر بالإعدادات)"),








                             (f"{k['fac_in']}", "مستشفيات وعيادات وصيدليات داخل التجمعات السبعة", "OSM 13/12/2026 (لا يتأثر بالإعدادات)"),








                             (f"{k['hospital']:.1f}%", "السكان ضمن 15 دقيقة من مستشفى", setting),








                             (f"{k['primary_care']:.1f}%", "السكان ضمن 15 دقيقة من رعاية أولية", setting)]








                    tc1, tc2 = st.columns(2, gap="small")








                    for i, (v, l, s_) in enumerate(tiles):








                        (tc1 if i % 2 == 0 else tc2).markdown(








                            f"<div class='kpi'><div class='v'>{v}</div><div class='l'>{l}</div><div class='s'>{s_}</div></div>",








                            unsafe_allow_html=True)








                st.markdown(








                    "<div class='chips'>"








                    + ("<span class='chip ok'><span class='dot'></span>نموذج اللغة Qwen3: متصل</span>" if okL else








                       "<span class='chip off'><span class='dot'></span>نموذج اللغة Qwen3: غير متاح</span>")








                    + (f"<span class='chip ok'><span class='dot'></span>أدوات GIS (MCP): متصل – {len(bridge.tools)} أدوات</span>" if bridge.ok else








                       "<span class='chip err'><span class='dot'></span>أدوات GIS (MCP): غير متاح</span>")








                    + f"<span class='chip'>شبكة {P.NET_AR[mstate.network_version]} · {mstate.speed_m_s} م/ث</span>"








                    + f"<span class='chip'>{'Qwen3' if mode == 'llm' else 'الوضع الاحتياطي'}</span></div>", unsafe_allow_html=True)








                st.divider()








                st.markdown("**مصادر البيانات وحدودها**")








                st.markdown("""








- **السكان:** إسقاطات الجهاز المركزي للإحصاء الفلسطيني لعام **2020** موزعة على شبكة GHS-POP 2020.








- **الطرق والمرافق:** لقطة OpenStreetMap بتاريخ **13‏/12‏/2026**؛ حالة تشغيل المرافق **غير معروفة**.








- **الوصول المنمذج** (مشي فقط) لا يعني الوصول الفعلي (الأمان، القيود، توفر الخدمة).








- **التغطية السكانية** ليست مساحة سكنية (لا تتوفر مضلعات سكنية).








- **النطاق:** المستشفيات، ومرافق الرعاية الأولية/العيادات، والصيدليات فقط (مرافق OSM المؤهلة في خط الأساس).








- **الارتفاعات:** FABDEM لحساب زمن المشي مع الانحدار (Tobler)؛ سرعة المشي 1.35 م/ث افتراضياً.








""")








                st.caption(f"Ollama: {OLLAMA_URL} · num_ctx {NUM_CTX}")








        with a_geo:








            with st.container(key="geobtn"):








                geo = _geo_component(key="geo", default=None)








        with a_dot:








            st.markdown("<span class='status-dot' title='الخدمة متصلة'></span>" if bridge.ok else








                        "<span class='status-dot' style='background:#d1495b;box-shadow:0 0 0 3px #f7d7db' title='الخدمة غير متاحة'></span>",








                        unsafe_allow_html=True)

















if search_go and place_q.strip():








    ss.pending = f"أنا عند {place_q.strip()}"

















if geo and geo.get("ts") != ss.geo_ts:








    ss.geo_ts = geo.get("ts")








    if geo.get("error"):








        ss.geo_msg = ("err", GEO_ERR.get(geo["error"], GEO_ERR["unknown"]) +








                      " يمكنك بدلاً من ذلك النقر على الخريطة بعد اختيار وضع تحديد موقع الانطلاق، أو إدخال الإحداثيات يدوياً من الإعدادات.")








        log_turn("geolocation", {"error": geo["error"]})








    else:








        p, bad = intents.validate_lonlat(geo.get("lon"), geo.get("lat"))








        if p:








            mstate.point = p








            mstate.origin, mstate.pending_location = {"source": "gps"}, None








            ss.geo_msg = ("ok", f"تم تحديد موقعك (الدقة نحو {geo.get('accuracy_m', 0):.0f} م). إذا كان خارج منطقة "








                                "الدراسة ستُبلغك الأدوات بذلك.")








            log_turn("geolocation", {"point": p})








            st.rerun()








        else:








            ss.geo_msg = ("err", bad)

















ss.setdefault("mobile_view", "map")








ss.setdefault("map_center", None)








ss.setdefault("map_zoom", None)








ss.setdefault("auto_fit", True)








ss.setdefault("selected_facility", None)








with st.container(key="mobile-switch"):








    st.segmented_control("عرض الهاتف", ["map", "chat"], key="mobile_view",








                         format_func=lambda v: "🗺️ الخريطة" if v == "map" else "💬 المحادثة", label_visibility="collapsed")


























# ============================================================================= run a question / a direct analysis








def finish_turn(tr: TurnResult):








    ss.turns.append(tr)








    ss.layers = P.turn_layers(tr.tool_calls)      # [] -> previous analytical layers are cleared (base + selection stay)








    log_turn("turn", turn_record(tr, ss.layers))


























def on_step_factory(stat):








    def on_step(kind, x):








        if kind == "llm":








            stat.write("🤖 نموذج اللغة يحلل السؤال ويختار الأداة…" if x == 0 else "🤖 نموذج اللغة يصوغ الإجابة من نتائج الأداة…")








        elif kind == "tool":








            stat.write(f"🛠️ تشغيل أداة GIS: **{TOOL_AR.get(x, x)}**")








        elif kind == "result":








            s = x.get("structured") or {}








            stat.write(f"📊 نتيجة الأداة ({x.get('seconds', 0)} ث): " +








                       P.answer_for(x["name"], s, x.get("mcp_args") or {}).split("\n")[0])








    return on_step


























q_param = st.query_params.get("q")








if q_param and not ss.get("q_done"):








    ss.q_done = True








    if st.query_params.get("lon") and st.query_params.get("lat"):








        p, _bad = intents.validate_lonlat(st.query_params["lon"], st.query_params["lat"])








        mstate.point = p or mstate.point








    if st.query_params.get("net") in ("strict", "inclusive"):








        mstate.network_version = st.query_params["net"]








    ss.pending = q_param








ws = st.container(key=f"ws-{ss.get('mobile_view', 'map')}")








map_col, chat_col = ws.columns([1, 1], gap=None)








with map_col:








    map_slot = st.container(key="mapcol")








with chat_col:








    chat_slot = st.container(key="chatcol")








    with chat_slot:








        with st.container(key="chathead"):








            hc_direct, hc_ex, hc_new, hc_title = st.columns([0.42, 0.42, 0.42, 1.6], gap="small", vertical_alignment="center")








            with hc_direct:








                direct_pop = st.popover("🎛️", use_container_width=True, help="تحليل مباشر (بدون محادثة)")








            with hc_ex:








                examples_pop = st.popover("💡", use_container_width=True, help="أسئلة مقترحة")








            with hc_new:








                if st.button("＋", key="new_chat_top", help="محادثة جديدة", use_container_width=True):








                    ss.agent = Agent(bridge, fast_path=ag.fast_path)








                    ss.state = MapState(point=mstate.point, polygon=mstate.polygon, network_version=mstate.network_version,








                                        speed_m_s=mstate.speed_m_s, closed_segment=mstate.closed_segment)








                    ss.turns, ss.layers = [], []








                    st.rerun()








            with hc_title:








                st.markdown(








                    "<div class='chat-title'><div class='ai-avatar'><svg viewBox='0 0 24 24' fill='none' stroke='currentColor' "








                    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'><path d='M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z'/>"








                    "<path d='M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z'/></svg></div>"








                    "<div><b>المساعد الصحي</b><span><i></i> جاهز · المحادثة من بيانات GIS</span></div></div>", unsafe_allow_html=True)








        notice_slot = st.container(key="notice")








        msgs_slot = st.container(key="msgs")








        with st.container(key="chatinput"):








            chip_cols = st.columns(4, gap="small")








            _chips = [








                ("أقرب مستشفى", "ما أقرب مستشفى من النقطة التي اخترتها؟"),








                ("عيادات 15 د", "اعرض أقرب ثلاث عيادات مرتّبة حسب زمن المشي."),








                ("صيدليات 500م", "كم صيدلية ضمن 500 متر عبر طرق المشي؟"),








                ("منطقة خدمة", "ما نسبة السكان ضمن 15 دقيقة من مستشفى؟"),








            ]








            for ci, (lab, qtxt) in enumerate(_chips):








                with chip_cols[ci]:








                    if st.button(lab, key=f"chip_{ci}", use_container_width=True):








                        ss.pending = qtxt








            question = st.chat_input("اسأل عن مرفق صحي أو صف موقعك…")








forced = None








if question:








    ss.pop("forced", None)








else:








    question = ss.pop("pending", None)








    forced = ss.pop("forced", None)








if question:








    origin_before = (dict(mstate.point) if mstate.point else None, (mstate.origin or {}).get("place_id"))








    with msgs_slot, st.status("جارٍ المعالجة…", expanded=True) as stat:








        if mode == "llm" and okL:








            tr = ag.ask(question, mstate, on_step=on_step_factory(stat), defer_answer=True, forced=forced)








        else:








            tr = fallback(question, mstate, bridge, forced=forced)








        stat.update(label=(f"النتيجة جاهزة خلال {tr.total_seconds:.1f} ث – نموذج اللغة يكتب الشرح…" if tr.pending else








                           f"اكتمل خلال {tr.total_seconds:.1f} ث"), state="complete" if not tr.error else "error", expanded=False)








    finish_turn(tr)








    if (dict(mstate.point) if mstate.point else None, (mstate.origin or {}).get("place_id")) != origin_before:








        st.rerun()                     # the sidebar (drawn above) and the green marker must show the origin set from the text

















with notice_slot:








    if ss.geo_msg:








        (st.success if ss.geo_msg[0] == "ok" else st.warning)(ss.geo_msg[1])








    if ss.seg_msg:








        st.warning(ss.seg_msg)








    if mstate.point:








        og = mstate.origin or {}








        st.caption(f"📍 موقع الانطلاق: {og.get('name_ar') or og.get('name_en') or 'نقطة على الخريطة'}"








                   + (" · نقطة تقريبية" if og.get("approximate") else ""))

















with map_slot:








    m = folium.Map(location=[32.2205, 35.262], zoom_start=14, tiles=None, control_scale=True)







    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", attr="© OpenStreetMap contributors").add_to(m)







    m.get_root().html.add_child(folium.Element("<script>window.__nablus_point=" + json.dumps(mstate.point) + ";</script>"))








    folium.GeoJson(locs, name="التجمعات (PCBS)", style_function=lambda f: {"color": "#7a1f2b", "weight": 2, "fill": False},








                   tooltip=folium.GeoJsonTooltip(["NAMEAR", "NAMEEN", "LOCCODE"], aliases=["التجمع", "", "الرمز"])).add_to(m)








    for cat in SITE_CATS:








        fg = folium.FeatureGroup(name=f"{CAT_AR[cat]} ({(fac.category == cat).sum()})", show=cat in ("hospital", "primary_care"))








        for r in fac[fac.category == cat].itertuples():








            folium.CircleMarker([r.lat, r.lon], radius=5 if cat != "hospital" else 7, color="white", weight=1, fill=True,








                                fill_color=CAT_COL[cat], fill_opacity=0.95,








                                tooltip=f"{r.name_ar or r.name_en} – {CAT_AR[cat]}",








                                popup=folium.Popup(f"<b>{r.name_ar or r.name_en}</b><br>{CAT_AR[cat]}", max_width=220)).add_to(fg)








        fg.add_to(m)








    bounds = []








    for L in ss.layers:








        grp = folium.FeatureGroup(name="📊 " + L["label"], show=True)








        for f in L["geojson"]["features"]:








            p, g = f["properties"], f["geometry"]








            role = p.get("role")








            if role in ROUTE_STYLE:








                col, w_, lab = ROUTE_STYLE[role]








                dash = "7 7" if p.get("assumed_connection") else ("10 6" if role == "closed_segment" else None)








                if role == "straight_line":








                    dash = "2 6"








                tip = f"{lab} – {p.get('length_m')} م" + (" – وصلة مفترضة" if p.get("assumed_connection") else "")








                folium.GeoJson(g, style_function=lambda _f, c=col, d=dash, w=w_: {"color": c, "weight": w, "dashArray": d, "opacity": .95},








                               tooltip=tip).add_to(grp)








                if g["type"] == "LineString":








                    bounds += [[y, x] for x, y in g["coordinates"][::max(1, len(g["coordinates"]) // 3)]]








                    if p.get("length_m"):








                        mid = g["coordinates"][len(g["coordinates"]) // 2]








                        folium.Marker([mid[1], mid[0]], icon=folium.DivIcon(








                            html=f"<div style='background:#fff;border:1px solid #e4ece9;border-radius:999px;padding:2px 6px;font-size:10px;"








                                 f"font-weight:600;color:#1d2b3a;box-shadow:0 1px 3px #0002;white-space:nowrap'>{p.get('length_m')} م</div>"),








                            ).add_to(grp)








            elif role == "route":








                first = p.get("rank") == 1








                col = "#f47230" if first else "#9aa5b1"








                dash = "7 7" if p.get("assumed_connection") else None








                kind = "أسرع مسار مشي مع الانحدار" if L["route_kind"] == "fastest_terrain" else "أقصر مسار حسب المسافة"








                tip = f"{kind} – المرفق #{p.get('rank')} – {p.get('length_m')} م" + (" – وصلة مفترضة" if p.get("assumed_connection") else "")








                folium.GeoJson(g, style_function=lambda _f, c=col, d=dash, w=(6 if first else 3): {"color": c, "weight": w, "dashArray": d, "opacity": .95},








                               tooltip=tip).add_to(grp)








            elif role == "service_area_network_lines":








                folium.GeoJson(g, style_function=lambda _f, c=L["color"]: {"color": c, "weight": 2.5, "opacity": 0.85},








                               tooltip=L["label"]).add_to(grp)








            elif role == "query_area":








                folium.GeoJson(g, style_function=lambda _f: {"color": "#257de0", "weight": 2, "fillOpacity": 0.05, "dashArray": "4 4"},








                               tooltip="حدود البحث: " + area_note_ar(p.get("note"))).add_to(grp)








            elif role == "facility" or ("fac_id" in p and g["type"] == "Point"):








                lat_, lon_ = g["coordinates"][1], g["coordinates"][0]








                bounds.append([lat_, lon_])








                if L["tool"] in ("nearest_facility", "compare_routes", "closure_reroute", "compare_straight_network", "route_to_facility"):








                    icon = folium.Icon(color="red" if p.get("rank") == 1 else "blue", icon="plus-sign")








                    tip = (f"#{p.get('rank')} {P._nm(p)} – مشي {p.get('network_distance_m')} م / مستقيم {p.get('straight_distance_m')} م"








                           + (f" / {p.get('walk_terrain_min')} د" if p.get("walk_terrain_min") is not None else ""))








                    popup_html = (f"<b>#{p.get('rank')} {P._nm(p)}</b><br>{CAT_AR.get(p.get('category'), '')}<br>"








                                  f"مشي: {p.get('network_distance_m')} م · {p.get('walk_terrain_min')} د<br>مستقيم: {p.get('straight_distance_m')} م")








                    folium.Marker([lat_, lon_], icon=icon, tooltip=tip,








                                  popup=folium.Popup(popup_html, max_width=240)).add_to(grp)








                elif L["tool"] == "reachable_facilities":








                    folium.CircleMarker([lat_, lon_], radius=8 if p.get("route_drawn") else 6, color="#f47230" if p.get("route_drawn") else "#1d2b3a",








                                        weight=3 if p.get("route_drawn") else 1.5, fill=True, fill_color=CAT_COL.get(p.get("category"), "#257de0"),








                                        fill_opacity=1, tooltip=f"#{p.get('rank')} {P._nm(p)} – {CAT_AR.get(p.get('category'), '')} – "








                                                                f"{p.get('walk_terrain_min')} د – {p.get('route_distance_m')} م").add_to(grp)








                else:








                    new = p.get("is_new")








                    dist_txt = (f"{p.get('network_distance_m')} م مشياً" if p.get("network_distance_m") is not None else








                                (f"{p.get('straight_distance_m')} م مستقيم" if p.get("straight_distance_m") is not None else ""))








                    folium.CircleMarker([lat_, lon_], radius=10 if new else 8, color="#f4a100" if new else "#1d2b3a", weight=4 if new else 2,








                                        fill=True, fill_color=CAT_COL.get(p.get("category"), "#257de0"), fill_opacity=1,








                                        tooltip=("🆕 " if new else "") + f"{P._nm(p)} – {CAT_AR.get(p.get('category'), '')} {dist_txt}").add_to(grp)








            elif "origin_id" in p and g["type"] == "Point":








                c = "#d1495b" if p.get("class") == "gap_beyond_threshold" else "#6c3483"








                folium.CircleMarker([g["coordinates"][1], g["coordinates"][0]], radius=2 + min(6, (p.get("population") or 0) ** 0.5 / 3),








                                    color=c, weight=0, fill=True, fill_opacity=0.65,








                                    tooltip=f"سكان: {p.get('population')} – {p.get('value')} {p.get('unit')}").add_to(grp)








            elif str(role).startswith("resolved_"):








                lat_, lon_ = g["coordinates"][1], g["coordinates"][0]








                kind = {"resolved_target": ("purple", "map-marker", "المكان المطلوب"), "resolved_destination": ("red", "flag", "المقصد"),








                        "resolved_origin": ("green", "home", "موقع الانطلاق"), "resolved_place": ("purple", "map-marker", "المكان")}[role]








                folium.Marker([lat_, lon_], icon=folium.Icon(color=kind[0], icon=kind[1]),








                              tooltip=f"{kind[2]}: {p.get('name_ar') or p.get('name_en')}" + (" (نقطة تقريبية)" if p.get("approximate") else "")).add_to(grp)








                bounds += [[lat_, lon_], [lat_ + 0.002, lon_ + 0.002], [lat_ - 0.002, lon_ - 0.002]]








            elif role == "query_location":








                folium.Marker([g["coordinates"][1], g["coordinates"][0]], icon=folium.Icon(color="black", icon="user"),








                              tooltip="موقع الاستعلام" + (f": {p.get('label')}" if p.get("label") else "")).add_to(grp)








                bounds.append([g["coordinates"][1], g["coordinates"][0]])








        grp.add_to(m)








    if mstate.point:








        og = mstate.origin or {}








        folium.Marker([mstate.point["lat"], mstate.point["lon"]], icon=folium.Icon(color="green", icon="home"),








                      tooltip="📍 موقع الانطلاق: " + (og.get("name_ar") or og.get("name_en") or "النقطة المختارة")








                              + (" (تقريبي)" if og.get("approximate") else ""),








                      popup=folium.Popup("<b>📍 موقع الانطلاق</b><br>" + (og.get("name_ar") or og.get("name_en") or "النقطة المختارة"), max_width=220)).add_to(m)








        bounds.append([mstate.point["lat"], mstate.point["lon"]])








    if mstate.closed_segment and mstate.closed_segment.get("geojson"):








        folium.GeoJson(mstate.closed_segment["geojson"], name="🚧 المقطع المغلق المختار",








                       style_function=lambda _f: {"color": "#d1495b", "weight": 8, "opacity": .6, "dashArray": "10 6"},








                       tooltip="🚧 مقطع مغلق افتراضياً (اختيارك)").add_to(m)








    if mstate.polygon:








        folium.GeoJson(mstate.polygon, name="المضلع المرسوم", style_function=lambda _f: {"color": "#257de0", "weight": 2, "fillOpacity": 0.1},








                       tooltip="المضلع المرسوم").add_to(m)








    if ss.get("auto_fit", True) and ss.layers and len(bounds) >= 2 and all(L["tool"] not in ("service_area", "coverage_gaps") for L in ss.layers):








        m.fit_bounds(bounds, padding=(40, 40), max_zoom=16)








    Fullscreen(position="topleft", title="ملء الشاشة", title_cancel="إغلاق", force_separate_button=True).add_to(m)








    if map_mode == "polygon":








        Draw(export=False, draw_options={"polyline": False, "rectangle": True, "circle": False, "circlemarker": False,








                                         "marker": True, "polygon": True}, edit_options={"edit": False}).add_to(m)








    folium.LayerControl(collapsed=True).add_to(m)








    entries = [(f"<span style='color:{CAT_COL[c]};font-size:15px'>●</span>", CAT_AR[c]) for c in CAT_COL]








    entries += P.legend_entries(ss.layers)








    legend = ("<details style='position:fixed;bottom:18px;left:18px;z-index:9999;background:white;padding:4px 8px;"








              "border-radius:8px;font-size:12px;direction:rtl;text-align:right;color:#1d2b3a;line-height:1.55;"








              "max-width:280px;box-shadow:0 1px 4px #0003;font-family:IBM Plex Sans Arabic,Tahoma,sans-serif'>"








              "<summary style='cursor:pointer;font-weight:600;padding:2px 0'>دليل الرموز ▾</summary>"








              + "".join(f"<div style='margin:2px 0'>{sym} {txt}</div>" for sym, txt in entries) + "</details>")








    m.get_root().html.add_child(folium.Element(legend))








    og_ = mstate.origin or {}








    origin_lab = (og_.get("name_ar") or og_.get("name_en") or "نقطة على الخريطة") if mstate.point else ""








    src_lab = {"text": "من وصفك في المحادثة", "map": "من الخريطة", "gps": "من موقع المتصفح", "manual": "إحداثيات يدوية",








               "option": "اختيارك"}.get(og_.get("source"), "")








    chips = ("<div style='position:fixed;top:12px;right:64px;z-index:9998;direction:rtl;display:flex;flex-direction:column;"








             "gap:6px;align-items:flex-end;font-family:'IBM Plex Sans Arabic','Segoe UI',Tahoma,sans-serif'>"








             f"<div style='background:#fff;border:1px solid #e4ece9;border-radius:999px;padding:6px 12px;font-size:12px;"








             f"font-weight:600;color:#20352f;box-shadow:0 2px 8px #0002'>{map_modes[map_mode]}</div>"








             + (f"<div style='background:#fff;border:1px solid #e4ece9;border-radius:999px;padding:5px 11px;font-size:11.5px;"








                f"color:#0d3f36;box-shadow:0 2px 8px #0002'>📍 <b>{origin_lab}</b>"








                + (f" <span style='color:#64766f'>· {src_lab}</span>" if src_lab else "") + "</div>" if mstate.point else "")








             + "</div>")








    m.get_root().html.add_child(folium.Element(chips))








    m.get_root().html.add_child(folium.Element(








        "<style>html,body{margin:0!important;height:100%!important;overflow:hidden!important}"








        ".folium-map{height:100vh!important;width:100vw!important;}"








        ".leaflet-control-layers{font-family:'IBM Plex Sans Arabic',Tahoma,sans-serif;}</style>"))








    # floating map-control buttons (top-left), compact and icon-based, built once in JS








    m.get_root().html.add_child(folium.Element("""








      <div id='nablus-map-controls' style='position:fixed;top:14px;left:14px;z-index:9997;display:flex;gap:8px;direction:rtl'








           aria-label='تحكم الخريطة'>








        <button type='button' data-cmd='fit' style='background:#fff;border:1px solid #e4ece9;border-radius:8px;padding:7px 8px;cursor:pointer;color:#1d2b3a;box-shadow:0 1px 4px #0003;min-width:36px;height:36px;display:inline-flex;align-items:center;justify-content:center;transition:transform .08s, border-color .12s, box-shadow .12s; font-family:IBM Plex Sans Arabic,Tahoma,sans-serif;'








                title='قرب على النتائج' aria-label='قرب على النتائج'>








          <svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><path d='M15 3h6v6M9 21H3v-6M21 3l-7 7M17 21l-7-7'/></svg>








        </button>








        <button type='button' data-cmd='origin' style='background:#fff;border:1px solid #e4ece9;border-radius:8px;padding:7px 8px;cursor:pointer;color:#1d2b3a;box-shadow:0 1px 4px #0003;min-width:36px;height:36px;display:inline-flex;align-items:center;justify-content:center;transition:transform .08s, border-color .12s, box-shadow .12s; font-family:IBM Plex Sans Arabic,Tahoma,sans-serif;'








                title='العودة إلى موقع الانطلاق' aria-label='العودة إلى موقع الانطلاق'>








          <svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><path d='M12 2a7 7 0 1 0 0 14 7 7 0 0 0 0-14z'/><path d='M12 9v4M12 17h.01'/><circle cx='12' cy='16' r='1' fill='currentColor' stroke='none'/></svg>








        </button>








        <button type='button' data-cmd='reset' style='background:#fff;border:1px solid #e4ece9;border-radius:8px;padding:7px 8px;cursor:pointer;color:#1d2b3a;box-shadow:0 1px 4px #0003;min-width:36px;height:36px;display:inline-flex;align-items:center;justify-content:center;transition:transform .08s, border-color .12s, box-shadow .12s; font-family:IBM Plex Sans Arabic,Tahoma,sans-serif;'








                title='إعادة تعيين العرض' aria-label='إعادة تعيين العرض'>








          <svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><path d='M3 12a9 9 0 1 0 9-9 9.5 9.5 0 0 0-6.5 3.5M3 3v6h6'/></svg>








        </button>








        <button type='button' data-cmd='clear' style='background:#fff;border:1px solid var(--line);border-radius:8px;padding:7px 8px;cursor:pointer;color:#d1495b;box-shadow:0 1px 4px #0003;min-width:36px;height:36px;display:inline-flex;align-items:center;justify-content:center;transition:transform .08s, border-color .12s, box-shadow .12s; font-family:IBM Plex Sans Arabic,Tahoma,sans-serif;'








                title='مسح التحليل' aria-label='مسح التحليل'>








          <svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><path d='M3 10h14a2 2 0 0 0 0-4H7l-3 3z'/><path d='M8 14l2 2 4-4'/></svg>








        </button>








      </div>








      <script>








        (function(){








          var tp = window.parent || window;








          var cmd = function(c){








            var data = {isStreamlitMessage: true};








            if(c === 'fit') data.payload = {auto_fit: true, map_center: null, map_zoom: null, rerun: true};








            else if(c === 'origin'){








              var o = tp.parentFrame ? tp.parentFrame.__nablus_point : null;








              data.payload = {auto_fit: false, map_center: o ? [o.lat, o.lon] : [32.2205, 35.262], map_zoom: o ? 15 : 13, rerun: true};








            }








            else if(c === 'reset') data.payload = {auto_fit: false, map_center: [32.2205, 35.262], map_zoom: 13, rerun: true};








            else if(c === 'clear') data.payload = {layers: [], rerun: true};








            if(data.payload && data.payload.rerun){








              tp.postMessage(Object.assign({type: 'streamlit:setComponentValue', name: 'map_cmd'}, data.payload), '*');








            }








          };








          var btns = document.getElementById('nablus-map-controls');








          if(btns){








            btns.querySelectorAll('button').forEach(function(b){








              b.addEventListener('mouseenter', function(){ b.style.transform = 'scale(1.05)'; b.style.borderColor = '#0f8a70'; });








              b.addEventListener('mouseleave', function(){ b.style.transform = 'scale(1)'; b.style.borderColor = ''; });








              b.addEventListener('click', function(){ cmd(b.getAttribute('data-cmd')); });








            });








          }








        })();








      </script>








    """))








    out = st_folium(m, key="map", height=600, use_container_width=True,








                    center=ss.get("map_center"), zoom=ss.get("map_zoom"),








                    returned_objects=["last_clicked", "last_active_drawing", "last_object_clicked", "last_object_clicked_tooltip"])








    if out:








        click = out.get("last_clicked")








        if click and click != ss.last_click:








            ss.last_click = click








            if map_mode in ("point", "segment"):








                cp = {"lon": round(click["lng"], 6), "lat": round(click["lat"], 6)}








                if map_mode == "segment":








                    r = bridge.call("network_segment", {"point": cp, "network_version": mstate.network_version})








                    if r.get("status") == "ok":








                        res = r["results"]








                        mstate.closed_segment = {"edge_uid": res["edge_uid"], "network": mstate.network_version, "click": cp,








                                                 "length_m": res["length_m"], "highway": res["highway"],








                                                 "geojson": r["geojson"]["features"][0]["geometry"]}








                        ss.seg_msg = None








                        log_turn("segment", {"click": cp, "edge_uid": res["edge_uid"], "length_m": res["length_m"]})








                    else:








                        ss.seg_msg = P.status_message("network_segment", r).replace("**", "")








                        log_turn("segment", {"click": cp, "status": r.get("status")})








                else:








                    mstate.point = cp








                    mstate.origin, mstate.pending_location = {"source": "map"}, None








                    ss.geo_msg = None








                st.rerun()








        drw = out.get("last_active_drawing")








        if drw and drw != ss.last_draw:








            ss.last_draw = drw








            g = drw.get("geometry", {})








            if g.get("type") == "Polygon":








                mstate.polygon = g








            elif g.get("type") == "Point":








                mstate.point = {"lon": g["coordinates"][0], "lat": g["coordinates"][1]}








                mstate.origin, mstate.pending_location = {"source": "map"}, None








            st.rerun()


























# ============================================================================= results rendering








def _fac_coords(f: dict):








    fid = f.get("fac_id")








    if fid and fid in _FAC_LOOKUP:








        return _FAC_LOOKUP[fid]








    return None


























def _render_facility_cards(name: str, rows: list, turn_idx: int):








    if not rows:








        return








    st.markdown(f"**{len(rows)} مرفقاً**", help=None)








    for i, f in enumerate(rows[:12]):








        nm = P._nm(f)








        cat = CAT_AR.get(f.get("category"), "") if f.get("category") else ""








        dist = f.get("network_distance_m")








        if dist is None:








            dist = f.get("straight_distance_m")








        if dist is None:








            dist = f.get("route_distance_m")








        tmin = f.get("walk_terrain_min")








        if tmin is None:








            tmin = f.get("walk_constant_min")








        rank = f.get("rank")








        new = f.get("is_new")








        card_html = (








            f"<div class='facility-card'>"








            f"<div class='fc-head'><span class='fc-rank'>#{rank if rank is not None else i + 1}</span>"








            f"<span class='fc-name'>{nm}</span>"








            + (" <span class='fc-new'>🆕</span>" if new else "")








            + f"</div>"








            + (f"<div class='fc-cat'>{cat}</div>" if cat else "")








            + f"<div class='fc-metrics'>"








            + (f"<span>📏 {P.fmt(dist, 0)} م</span>" if dist is not None else "")








            + (f"<span>⏱ {P.fmt(tmin)} د</span>" if tmin is not None else "")








            + f"</div></div>"








        )








        st.markdown(card_html, unsafe_allow_html=True)








        b1, b2, b3 = st.columns(3)








        coord = _fac_coords(f)








        if b1.button("اعرض المسار", key=f"card_route_{name}_{turn_idx}_{i}", use_container_width=True):








            st.caption("المسار معروض على الخريطة (طبقات التحليل).")








        if b2.button("قرّب على الخريطة", key=f"card_zoom_{name}_{turn_idx}_{i}", use_container_width=True):








            if coord:








                ss.auto_fit = False








                ss.map_center = coord








                ss.map_zoom = 16








                st.rerun()








        if b3.button("عرض التفاصيل", key=f"card_details_{name}_{turn_idx}_{i}", use_container_width=True):








            st.json({k: f.get(k) for k in ("fac_id", "name_ar", "name_en", "category", "network_distance_m",








                                           "straight_distance_m", "walk_terrain_min", "walk_constant_min") if f.get(k) is not None})








    if len(rows) > 12:








        st.caption(f"… و{len(rows) - 12} مرفقاً آخر في الجدول الكامل.")


























def render_sources(docs: dict):
    """Source cards under a document answer: title, publisher, year, PDF page, link and the original quote (copied by code)."""
    esc = lambda t: html.escape(str(t or "")).replace("$", "&#36;").replace("\n", " ")      # noqa: E731
    cited = {int(n) for n in re.findall(r"\d+", " ".join(re.findall(r"\[[\d،,\s]+\]", docs.get("model_text") or "")))} if docs["state"] == "ok" else set()
    for p in docs["passages"]:
        used = p["rank"] in cited
        ltr = p.get("language") == "en" and not p.get("original")
        note = ("<div style='font-size:.8rem;margin-top:6px'>⚠️ " + esc(p["note"]) + "</div>") if p.get("note") else ""
        if p.get("digits_unreliable"):
            note += "<div style='font-size:.8rem;margin-top:6px'>⚠️ قد تظهر الأرقام مبدّلة في النص المنسوخ من هذه الوثيقة. راجع الصفحة الأصلية.</div>"
        st.markdown(
            f"<details {'open' if used else ''} style='border:1px solid rgba(15,118,110,.35);border-inline-start:4px solid "
            f"{'#0f766e' if used else 'rgba(120,130,140,.5)'};border-radius:10px;padding:8px 12px;margin:6px 0'>"
            f"<summary style='cursor:pointer'><b>[{p['rank']}]</b> <bdi>{esc(p['title'])}</bdi>{'' if str(p['year']).replace('-', ' - ') in p['title'] else ' · ' + esc(p['year'])} · صفحة {p['pdf_page']}"
            f"{' · <b>استُخدم في الإجابة</b>' if used else ''}</summary>"
            f"<blockquote dir='{'ltr' if ltr else 'rtl'}' style='margin:8px 0;font-size:.88rem;text-align:start'>…{esc(p['excerpt'])}…</blockquote>"
            + (f"<div style='font-size:.8rem'>ترجمة غير رسمية. النص الأصلي:</div><blockquote dir='ltr' style='margin:6px 0;font-size:.82rem;"
               f"text-align:left'>{esc(p['original'])}</blockquote>" if p.get("original") else "") +
            f""            f"<div style='font-size:.8rem'><bdi>{esc(p['publisher'])}</bdi> · <a href='{html.escape(p['url'], quote=True)}' target='_blank' "
            f"rel='noopener noreferrer'>فتح المصدر</a></div>{note}</details>", unsafe_allow_html=True)


def render_call(c: dict, turn_idx: int = 0):








    s = c.get("structured") or {}








    res = s.get("results") or {}








    stt = s.get("status")








    cls = "ok" if stt == "ok" else ("warn" if stt in ("no_results", "needs_input", "unsnapped_location", "no_reachable_facility") else "err")








    st.markdown(f"**{TOOL_AR.get(c['name'], c['name'])}** <span class='badge {cls}'>{P.STATUS_AR.get(stt, stt)}</span>", unsafe_allow_html=True)








    line = P.settings_line(c)








    if line and stt in ("ok", "no_results"):








        st.markdown(f"<div class='settings'>{line.replace('**', '')}</div>", unsafe_allow_html=True)








    if stt not in ("ok", "no_results"):








        st.warning(P.status_message(c["name"], s))








    name = c["name"]








    rows = None








    if name == "nearest_facility":








        rows = res.get("facilities")








    elif name == "find_facilities":








        rows = res.get("facilities")








        if res.get("count_by_category"):








            st.markdown(" · ".join(f"**{CAT_AR.get(k, k)}:** {v}" for k, v in res["count_by_category"].items()))








    elif name == "summarize_by":








        rows = res.get("ranked")








    elif name == "coverage_gaps":








        rows = res.get("by_locality")








        if res.get("residential_area_note"):








            st.caption("المساحة السكنية غير محسوبة: لا تتوفر مضلعات سكنية موثوقة.")








    elif name == "service_area" and res:








        a, b, cc = st.columns(3)








        a.metric("السكان المغطون", f"{P.fmt(res.get('population_covered_pct'), 2)}%")








        b.metric("عدد السكان المغطين", P.fmt(res.get("population_covered"), 0))








        cc.metric("طول الشبكة المغطاة", f"{P.fmt(res.get('network_length_km'), 1)} كم")








        try:








            st.progress(min(100, max(0, int(round(res.get('population_covered_pct') or 0)))) / 100.0)








        except Exception:








            pass








        if res.get("population_unreachable"):








            st.caption(f"غير متصلين في الشبكة المنمذجة: {P.fmt(res['population_unreachable'], 0)} نسمة")








    elif name == "reachable_facilities":








        rows = res.get("facilities")








        if res.get("count_by_category"):








            st.markdown(f"**المجموع: {res.get('count_total', 0)}** · " + " · ".join(f"**{CAT_AR.get(k, k)}:** {v}" for k, v in res["count_by_category"].items()))








    elif name in ("compare_routes", "closure_reroute") and res:








        recs = res.get("routes") or [x for x in (res.get("original"), res.get("alternative")) if x]








        lab = {"shortest_distance": "أقصر مسار", "fastest_terrain": "أسرع مسار", "original": "المسار الأصلي", "alternative": "المسار البديل"}








        cols_ = st.columns(len(recs) + (1 if res.get("change") else 0))








        for col_, r in zip(cols_, recs):








            col_.metric(lab.get(r["criterion"], r["criterion"]), f"{P.fmt(r['walk_terrain_min'])} د", f"{P.fmt(r['distance_m'], 0)} م", delta_color="off")








        if res.get("change"):








            cols_[-1].metric("التغيير", f"{res['change']['walk_terrain_min']:+.2f} د", f"{res['change']['distance_m']:+.0f} م", delta_color="inverse")








        if name == "closure_reroute":








            st.caption("🚧 " + P.SCEN_AR.get(res.get("scenario_status"), "") + " – إغلاق افتراضي (محاكاة فقط، الشبكة المشتركة لم تتغير).")








        elif res.get("same_path"):








            st.caption("✅ المعياران اختارا المسار نفسه.")








    elif name == "compare_straight_network":








        rows = res.get("facilities")








    elif name == "pcbs_indicator" and res.get("value") is not None:








        st.metric(f"{res.get('locality')} – {res.get('year')}", P.fmt(res["value"]), help=res.get("value_type"))








    if rows and name in ("nearest_facility", "find_facilities", "reachable_facilities", "compare_straight_network"):








        _render_facility_cards(name, rows, turn_idx)








        with st.expander("عرض الجدول الكامل"):








            cols, data = P.table_rows(name, rows)








            st.dataframe(pd.DataFrame(data, columns=cols), hide_index=True, use_container_width=True,








                         height=min(38 + 35 * len(data), 300))








    elif rows:








        cols, data = P.table_rows(name, rows)








        st.dataframe(pd.DataFrame(data, columns=cols), hide_index=True, use_container_width=True,








                     height=min(38 + 35 * len(data), 300))








    if name == "reachable_facilities" and rows:








        opts = {r["fac_id"]: f"{r['rank']}. {P._nm(r)} – {P.fmt(r['walk_terrain_min'])} د" for r in rows}








        cur = res.get("routes_drawn") or []








        pick = st.selectbox("اعرض مسار مرفق محدد", ["__top"] + list(opts), key=f"reach_pick_{len(ss.turns)}",








                            format_func=lambda k: f"أقرب {len(cur) if len(cur) > 1 else 5} مرافق (افتراضي)" if k == "__top" else opts[k])








        want = None if pick == "__top" else pick








        if want != (c.get("mcp_args") or {}).get("route_fac_id"):








            args = {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "route_fac_id"}








            if want:








                args["route_fac_id"] = want








            r2 = bridge.call("reachable_facilities", args)








            if r2.get("status") in ("ok", "no_results"):








                c["structured"], c["mcp_args"] = r2, args








                ss.layers = P.turn_layers(ss.turns[-1].tool_calls)








                log_turn("route_pick", {"route_fac_id": want, "routes_drawn": (r2.get("results") or {}).get("routes_drawn"),








                                        "count_total": (r2.get("results") or {}).get("count_total")})








                st.rerun()








    if s.get("reference_dates"):








        st.caption("المراجع الزمنية: السكان " + str(s["reference_dates"].get("population")) + " · الشبكة والمرافق "








                   + str(s["reference_dates"].get("network")))








    with st.expander("تفاصيل تقنية"):








        st.json({"model_args": c.get("model_args"), "mcp_args": {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "polygon"},








                 "settings_used": P.settings_used(c), "limitations": s.get("limitations"), "warnings": s.get("warnings"),








                 "model": s.get("model")}, expanded=False)


























with direct_pop:








    with st.container(key="direct_box"):








        kind = st.selectbox("نوع التحليل", ["count", "nearest", "reachable", "compare_routes", "closure", "straight", "service_area", "gaps"],








                            format_func={"count": "عدد المرافق ضمن مسافة من النقطة", "nearest": "أقرب مرفق من النقطة",








                                         "reachable": "كل المرافق ضمن زمن مشي من النقطة (مع المسارات)",








                                         "compare_routes": "أقصر مسار مقابل أسرع مسار مع الانحدار",








                                         "closure": "🚧 مسار بديل عند إغلاق مقطع (افتراضي)",








                                         "straight": "الأقرب بخط مستقيم مقابل الأقرب مشياً",








                                         "service_area": "منطقة الخدمة (السكان ضمن حد)", "gaps": "السكان خارج حد (فجوات)"}.get)








        hosp = None








        if kind == "reachable":








            dcats = st.multiselect("أنواع المرافق", list(SITE_CATS), default=["primary_care", "pharmacy"], format_func=lambda c: CAT_AR[c])








            dcat = None








        elif kind in ("compare_routes", "closure"):








            dcat = "hospital"








            hopts = {"": "أقرب مستشفى (بزمن المشي)"}








            hopts.update({r.fac_id: (r.name_ar or r.name_en) for r in fac[fac.category == "hospital"].itertuples()})








            hosp = st.selectbox("المستشفى", list(hopts), format_func=hopts.get) or None








        else:








            cats = list(SITE_CATS) + (["all"] if kind == "count" else [])








            dcat = st.selectbox("نوع المرفق", cats, format_func=lambda c: "الأنواع الثلاثة" if c == "all" else CAT_AR[c])








        if kind == "reachable":








            dthr = st.number_input("الحد الزمني (دقيقة)", min_value=1, max_value=120, value=15, step=1)








            dmeth = st.selectbox("طريقة الحساب", ["walk_terrain", "walk_constant"], format_func=lambda v: P.METHOD_AR[v])








        elif kind in ("compare_routes", "closure", "straight"):








            dthr = dmeth = None








            if kind == "closure" and not mstate.closed_segment:








                st.caption("🚧 اختر المقطع أولاً: «وضع النقر على الخريطة» ← «اختيار مقطع طريق مغلق»، ثم انقر على الطريق.")








        elif kind == "count":








            dthr = st.number_input("نصف القطر (متر)", min_value=50, max_value=20000, value=500, step=50)








            dmeth = st.selectbox("طريقة قياس المسافة", ["straight", "network_distance"], format_func=lambda v: P.METHOD_AR[v])








        elif kind == "nearest":








            dthr = None








            dmeth = st.selectbox("الترتيب حسب", ["walk_terrain", "walk_constant", "network_distance", "straight"],








                                 format_func=lambda v: P.METHOD_AR[v])








        else:








            dmeth = st.selectbox("طريقة الحساب", ["walk_terrain", "walk_constant", "network_distance"], format_func=lambda v: P.METHOD_AR[v])








            unit_lab = "متر" if dmeth == "network_distance" else "دقيقة"








            dthr = st.number_input(f"الحد ({unit_lab})", min_value=1, max_value=20000,








                                   value=1000 if dmeth == "network_distance" else 15, step=1)








        st.caption("النقطة: " + (f"{mstate.point['lat']:.5f}، {mstate.point['lon']:.5f}" if mstate.point else








                                 "غير محددة (انقر على الخريطة أو استخدم موقعك أو أدخل الإحداثيات من الشريط الجانبي)")








                   + f" · {P.NET_AR[mstate.network_version]} · {mstate.speed_m_s} م/ث")








        if st.button("▶️ تشغيل التحليل", use_container_width=True, type="primary"):








            if kind == "count":








                a = {"categories": list(SITE_CATS) if dcat == "all" else [dcat],








                     "radius_m": float(dthr), "distance_method": dmeth, "area": "selected_point"}








                calls, intent, title = [("find_facilities", a, None)], "direct_count", f"عدد المرافق ضمن {dthr} م"








            elif kind == "nearest":








                calls = [("nearest_facility", {"category": dcat, "from": "selected_point", "method": dmeth, "k": 3}, None)]








                intent, title = "direct_nearest", f"أقرب {CAT_AR[dcat]}"








            elif kind == "reachable":








                a = {"categories": dcats or ["primary_care", "pharmacy"], "from": "selected_point", "minutes": float(dthr),








                     "terrain": dmeth == "walk_terrain"}








                calls, intent = [("reachable_facilities", a, None)], "direct_reachable"








                title = f"المرافق ضمن {dthr} دقيقة مشياً"








            elif kind in ("compare_routes", "closure"):








                a = {"category": "hospital", "from": "selected_point", **({"facility": hosp} if hosp else {})}








                tool = "compare_routes" if kind == "compare_routes" else "closure_reroute"








                calls, intent = [(tool, a, None)], "direct_" + kind







                title = (
                    ("أقصر مقابل أسرع مسار" if kind == "compare_routes"
                     else "مسار بديل عند إغلاق افتراضي")
                    + " – "
                    + (next((r.name_ar or r.name_en) for r in fac.itertuples()
                            if r.fac_id == hosp) if hosp else "أقرب مستشفى")
                )








            elif kind == "straight":








                calls, intent = [("compare_straight_network", {"category": dcat, "from": "selected_point"}, None)], "straight_vs_network"








                title = f"أقرب {CAT_AR[dcat]}: مستقيم مقابل مشي"








            else:








                a = {"category": dcat, **({"metres": float(dthr)} if dmeth == "network_distance" else








                                          {"minutes": float(dthr), "terrain": dmeth == "walk_terrain"})}








                tool = "service_area" if kind == "service_area" else "coverage_gaps"








                calls, intent = [(tool, a, None)], "direct_" + kind








                title = f"{'منطقة خدمة' if kind == 'service_area' else 'فجوات'} {CAT_AR[dcat]} – {dthr} {'م' if dmeth == 'network_distance' else 'دقيقة'}"








            pl = intents.Plan("tool", intent, calls=calls)








            needs_point = kind in ("count", "nearest", "reachable", "compare_routes", "closure", "straight")








            if needs_point and not mstate.point:








                pl = intents.Plan("clarify", intent, message="لم يتم تحديد موقع. انقر على الخريطة لاختيار نقطة (بعد اختيار وضع تحديد موقع الانطلاق)، أو اضغط «موقعي»، "








                                                             "أو أدخل الإحداثيات يدوياً من الإعدادات.")








            elif kind == "closure" and not mstate.closed_segment:








                pl = intents.Plan("clarify", intent, message="لم يُحدَّد مقطع طريق مغلق. اختر «🚧 اختيار مقطع طريق مغلق» من الإعدادات ثم انقر على الطريق في الخريطة.")








            tr = run_plan(pl, mstate, bridge, "🎛️ " + title, "direct control (same MCP tools, no LLM)")








            finish_turn(tr)








            st.rerun()

















with examples_pop:








    st.markdown("**أسئلة مقترحة**")








    st.caption("المتطلبات: 📍 نقطة على الخريطة · ⬠ مضلع مرسوم · 🔁 بحث سابق · 🚧 مقطع مغلق مختار. إن نقص شيء سيطلبه المساعد.")








    for gi, (group, items) in enumerate(EXAMPLES):








        with st.expander(group, expanded=gi == 0):








            for i, (ex, req) in enumerate(items):








                missing = [r for r in req if not {"📍": mstate.point, "⬠": mstate.polygon, "🚧": mstate.closed_segment,








                                                  "🔁": mstate.last_radius_search}.get(r)]








                lab = (" ".join(req) + " " if req else "") + ex








                if st.button(lab, key=f"ex_{gi}_{i}", use_container_width=True,








                             help=("ينقص: " + " ".join(missing) + " – سيطلب المساعد ذلك.") if missing else None):








                    ss.pending = ex


























with msgs_slot:








    if not ss.turns:








        st.markdown("<div class='chat-empty'><div class='ai-avatar'><svg viewBox='0 0 24 24' fill='none' stroke='currentColor' "








                    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'><path d='M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z'/>"








                    "<path d='M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z'/></svg></div>"








                    "<b>كيف أقدر أساعدك؟</b><p>ابحث عن مكان من الأعلى (شريط البحث)، أو صف موقعك في المحادثة، ثم اسأل عن أقرب مستشفى أو عيادة أو صيدلية "








                    "التي تريدها، وسيُعطيك المساعد المسافة وطريق المشي.</p>"








                    "<div class='chips' style='margin-top:14px'>"








                    "<span class='chip'>🔍 <b>ابحث عن مكان</b></span>"








                    "<span class='chip'>📍 <b>أقرب مستشفى</b></span>"








                    "<span class='chip'>🧭 <b>عيادات 15 دقيقة</b></span>"








                    "<span class='chip'>🗺️ <b>صيدليات ضمن 500 م</b></span>"








                    "</div></div>", unsafe_allow_html=True)








    for idx, tr in enumerate(ss.turns):








        with st.chat_message("user"):








            st.write(tr.question)








        with st.chat_message("assistant"):








            if tr.mode.startswith("fallback"):








                st.warning("وضع احتياطي قائم على القواعد – ليس نموذج لغة" + (f" (السبب: {tr.error})" if tr.error else ""))








            elif tr.mode.startswith("deterministic") or tr.mode.startswith("direct"):








                st.caption("🧭 مسار محدد: اختيرت الأداة بالقواعد وصيغت الإجابة من نتيجة الأداة مباشرة (بدون نموذج لغة).")








            docs = (tr.extra or {}).get("documents")
            if docs and docs["state"] == "ok":
                st.caption("🤖 لخّص نموذج لغة المقاطع المرقّمة، وفحص الموقع أرقام الملخص ومراجعه. النص الأصلي أدناه هو المرجع.")
            if getattr(tr, "unverified", False):








                st.warning("لم تُستدعَ أي أداة: هذه الإجابة غير مُتحقق منها بالبيانات.")








            st.markdown((tr.answer or "_(لا توجد إجابة)_").replace("$", "\\$") if docs else (tr.answer or "_(لا توجد إجابة)_"))
            if docs and docs["passages"]:
                if idx == len(ss.turns) - 1:
                    render_sources(docs)
                else:
                    with st.expander("المصادر"):
                        render_sources(docs)








            if idx == len(ss.turns) - 1 and (tr.extra or {}).get("options"):








                st.markdown("**اختر المكان المقصود:**")








                for oi, o in enumerate(tr.extra["options"][:8]):








                    kind = CAT_AR.get(o.get("category")) if o.get("kind") == "facility" else o.get("kind_ar")








                    if st.button(f"📍 {o.get('name_ar') or o.get('name_en')} ({kind})", key=f"opt_{len(ss.turns)}_{oi}", use_container_width=True):








                        ss.pending = tr.question








                        ss.forced = {(tr.extra.get("pending_role") or "origin"): {**o, "match_method": "chosen"}}








                        log_turn("location_option", {"question": tr.question, "role": tr.extra.get("pending_role"), "place_id": o.get("place_id"),








                                                     "name_ar": o.get("name_ar"), "lon": o.get("lon"), "lat": o.get("lat")})








                        st.rerun()








            if getattr(tr, "location_seconds", 0):








                st.caption(f"📍 تحديد المكان من النص: {tr.location_seconds * 1000:.0f} مللي ثانية (بدون نموذج لغة)")








            st.caption(f"⏱️ المجموع {tr.total_seconds:.1f} ث · النتيجة على الخريطة بعد {tr.result_seconds:.1f} ث · اختيار الأداة "








                       f"{tr.selection_seconds:.1f} ث · تنفيذ GIS {tr.gis_seconds:.1f} ث · صياغة الإجابة {tr.answer_seconds:.1f} ث"








                       + (" (جارٍ…)" if tr.pending else ""))








            if idx == len(ss.turns) - 1:








                for c in tr.tool_calls:
                    if docs and c["name"] == "search_documents":
                        continue








                    render_call(c, idx)








            elif tr.tool_calls:








                st.caption("الأدوات: " + " · ".join(f"{TOOL_AR.get(c['name'], c['name'])} ({P.STATUS_AR.get(c.get('status'), c.get('status'))})"








                                                    for c in tr.tool_calls))

















st.markdown("<script>const m=document.querySelector('.st-key-msgs'); if(m){m.scrollTop=m.scrollHeight;}</script>", unsafe_allow_html=True)

















# ============================================================================= deferred answer (LLM writes after the map is shown)








if ss.turns and ss.turns[-1].pending:








    with msgs_slot:








        with st.spinner("✍️ نموذج اللغة يكتب الشرح بالعربية من نتائج الأداة المعروضة…"):








            ag.write_answer(ss.turns[-1])








    log_turn("turn_answer", {"question": ss.turns[-1].question, "answer": ss.turns[-1].answer[:400],








                             "timing": {"result": ss.turns[-1].result_seconds, "answer": ss.turns[-1].answer_seconds,








                                        "total": ss.turns[-1].total_seconds}})








    st.rerun()








