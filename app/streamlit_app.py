"""
Nablus healthcare accessibility - Arabic chat & map (Phase 4.3).
Run: .venv\\Scripts\\python.exe -m streamlit run app\\streamlit_app.py    (or run_app.bat)
All numbers come from the project MCP server (official MCP client); the LLM (Qwen3 4B via local Ollama) selects tools.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import folium
import pandas as pd
import pyogrio
import streamlit as st
from folium.plugins import Draw
from pyproj.transformer import TransformerGroup
from streamlit_folium import st_folium

APP = Path(__file__).resolve().parent
ROOT = APP.parent
sys.path.insert(0, str(APP))
from agent import CHAT_MODEL, NUM_CTX, OLLAMA_URL, Agent, MapState, MCPBridge, fallback  # noqa: E402

st.set_page_config(page_title="الوصول إلى الرعاية الصحية – نابلس", page_icon="🏥", layout="wide")

CAT_AR = {"hospital": "مستشفى", "primary_care": "رعاية أولية/عيادة", "pharmacy": "صيدلية", "dentist": "طبيب أسنان"}
CAT_COL = {"hospital": "#d1495b", "primary_care": "#00a37a", "pharmacy": "#257de0", "dentist": "#8e5bd0"}
TOOL_AR = {"find_facilities": "البحث عن المرافق", "nearest_facility": "أقرب مرفق", "service_area": "منطقة الخدمة",
           "coverage_gaps": "فجوات التغطية", "pcbs_indicator": "مؤشر الإحصاء الفلسطيني", "summarize_by": "ترتيب التجمعات",
           "search_documents": "البحث في الوثائق", "list_layers": "قائمة الطبقات"}
STATUS_AR = {"ok": "نجاح", "no_results": "لا نتائج", "outside_coverage": "خارج نطاق التغطية", "unsnapped_location": "الموقع بعيد عن الشبكة",
             "no_reachable_facility": "غير متصل بالشبكة المنمذجة", "year_not_available": "السنة غير متوفرة",
             "unsupported_indicator": "مؤشر غير متوفر", "unsupported_category": "فئة غير منمذجة", "unknown_locality": "تجمع غير معروف",
             "invalid_geometry": "مضلع غير صالح", "invalid_parameters": "مدخلات غير صالحة", "needs_input": "مطلوب تحديد على الخريطة",
             "mcp_unavailable": "خادم MCP غير متاح", "embedding_service_unavailable": "خدمة التضمين غير متاحة"}

st.markdown("""
<style>
[data-testid="stMarkdownContainer"], [data-testid="stChatMessageContent"], [data-testid="stCaptionContainer"],
[data-testid="stWidgetLabel"], [data-testid="stHeading"], h1, h2, h3, label, textarea, [data-testid="stAlert"],
[data-testid="stExpander"] summary, [data-testid="stStatusWidget"], [data-testid="stRadio"], .stButton button {
  direction: rtl; text-align: right; font-family: "Segoe UI", Tahoma, "Noto Naskh Arabic", Arial, sans-serif; }
[data-testid="stChatMessage"] { flex-direction: row-reverse; }
[data-testid="stSidebarContent"] { direction: rtl; overflow-x: hidden; }
[data-testid="stSidebarContent"] code { white-space: normal; word-break: break-all; }
[data-testid="stDataFrame"], code, pre, .leaflet-container { direction: ltr; text-align: left; }
.block-container { padding-top: 1.2rem; }
.kpi { background:#f6f8fb; border:1px solid #e3e8ef; border-radius:10px; padding:10px 14px; }
.kpi .v { font-size:1.55rem; font-weight:700; color:#1d2b3a; } .kpi .l { font-size:.85rem; color:#5b6b7c; }
.kpi .s { font-size:.72rem; color:#8794a3; }
.badge { display:inline-block; padding:1px 8px; border-radius:9px; font-size:.75rem; margin-inline-start:6px; }
.ok { background:#e3f6ee; color:#0b6b47; } .warn { background:#fff3dc; color:#8a5a00; } .err { background:#fde7e9; color:#9b1c2c; }
.cite { border-inline-start:3px solid #257de0; padding:4px 10px; margin:6px 0; background:#f4f8fe; font-size:.88rem; }
.note { font-size:.78rem; color:#6b7785; }
</style>""", unsafe_allow_html=True)


# ============================================================================= resources (cached)
@st.cache_resource(show_spinner="تشغيل خادم MCP وتحميل الشبكات…")
def get_bridge():
    b = MCPBridge()
    if b.ok:
        b.call("nearest_facility", {"point": {"lon": 35.2568, "lat": 32.2205}, "category": "hospital", "k": 1,
                                    "include_routes": False})        # warm-up: load the Inclusive network once
    return b


@st.cache_data(show_spinner=False)
def base_layers():
    t = [x for x in TransformerGroup("EPSG:28191", "EPSG:4326", always_xy=True).transformers
         if "Palestine 1923 to WGS 84 (1)" in x.description][0]
    loc = pyogrio.read_dataframe(ROOT / "data/processed/nablus_health.gpkg", layer="localities")
    import shapely
    loc["geometry"] = [shapely.transform(g, lambda x, y: t.transform(x, y), interleaved=False) for g in loc.geometry]
    locs = json.loads(loc[["LOCCODE", "NAMEEN", "NAMEAR", "geometry"]].set_crs(4326, allow_override=True).to_json())
    F = pyogrio.read_dataframe(ROOT / "data/processed/phase2/nablus_accessibility.gpkg", layer="facilities_phase2")
    F = F[F.eligible_baseline == 1]
    lon, lat = t.transform(F.geometry.x.values, F.geometry.y.values)
    fac = pd.DataFrame({"fac_id": F.fac_id, "name_ar": F.name_ar.fillna(""), "name_en": F.name_en.fillna(""),
                        "category": F.category, "lon": lon, "lat": lat})
    return locs, fac


@st.cache_data(show_spinner=False, ttl=3600)
def kpis(_bridge_ok: bool):
    b = get_bridge()
    out = {}
    r = b.call("summarize_by", {"metric": "facility_count"})
    rows = (r.get("results") or {}).get("ranked", [])
    out["pop"] = sum(x["pcbs_population_2020"] for x in rows)
    out["fac_in"] = sum(x["facility_count"] for x in rows)
    for cat in ("hospital", "primary_care"):
        r = b.call("service_area", {"category": cat, "threshold": 15, "unit": "min", "include_geometry": False})
        out[cat] = (r.get("results") or {}).get("population_covered_pct")
    return out


def ollama_status(agent: Agent):
    ok, msg = agent.ollama_ok()
    return ok, msg


# ============================================================================= session
ss = st.session_state
bridge = get_bridge()
if "agent" not in ss:
    ss.agent = Agent(bridge)
    ss.state = MapState()
    ss.turns = []
    ss.layers = None
    ss.last_click = None
    ss.last_draw = None
ag: Agent = ss.agent
mstate: MapState = ss.state

# ============================================================================= sidebar
with st.sidebar:
    st.header("⚙️ الإعدادات")
    okL, msgL = ollama_status(ag)
    st.markdown(f"**نموذج اللغة:** `{CHAT_MODEL}` <span class='badge {'ok' if okL else 'err'}'>{'متصل' if okL else 'غير متاح'}</span>",
                unsafe_allow_html=True)
    if not okL:
        st.caption(msgL)
    st.markdown(f"**خادم MCP:** <span class='badge {'ok' if bridge.ok else 'err'}'>{'متصل – ' + str(len(bridge.tools)) + ' أدوات' if bridge.ok else 'غير متاح'}</span>",
                unsafe_allow_html=True)
    if not bridge.ok:
        st.error(f"تعذّر تشغيل خادم MCP: {bridge.error}")
    mode = st.radio("وضع المحادثة", ["نموذج اللغة (Qwen3)", "وضع احتياطي قائم على القواعد (ليس ذكاءً اصطناعياً)"],
                    index=0 if okL else 1)
    mstate.network_version = st.radio("شبكة المشي", ["inclusive", "strict"],
                                      format_func=lambda v: "الشاملة (Inclusive)" if v == "inclusive" else "الصارمة (Strict)")
    spd = st.radio("سرعة المشي", [1.35, 0.94], format_func=lambda v: f"{v} م/ث" + (" (افتراضي)" if v == 1.35 else " (بطيئة)"))
    mstate.speed_m_s = None if spd == 1.35 else spd
    st.divider()
    st.markdown("**التحديد على الخريطة**")
    st.write("📍 نقطة: " + (f"{mstate.point['lat']:.5f}, {mstate.point['lon']:.5f}" if mstate.point else "لا يوجد"))
    st.write("⬠ مضلع: " + ("مرسوم" if mstate.polygon else "لا يوجد"))
    c1, c2 = st.columns(2)
    if c1.button("مسح التحديد"):
        mstate.point = mstate.polygon = None
        ss.last_click = ss.last_draw = "cleared"
        st.rerun()
    if c2.button("محادثة جديدة"):
        ss.agent = Agent(bridge)
        ss.state = MapState(network_version=mstate.network_version, speed_m_s=mstate.speed_m_s)
        ss.turns, ss.layers = [], None
        st.rerun()
    st.divider()
    st.markdown("**أسئلة مقترحة**")
    examples = ["ما أقرب مستشفى إلى النقطة التي اخترتها؟", "كم صيدلية تقع ضمن 500 متر من هذا الموقع؟", "غيّر المسافة إلى 800 متر",
                "أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة", "أي التجمعات لديها أقل عدد من المرافق الصحية لكل 10,000 نسمة؟",
                "ما عدد سكان مخيم بلاطة عام 2020؟", "ماذا تقول وزارة الصحة عن عدد المستشفيات والأسرّة في محافظة نابلس؟"]
    for ex in examples:
        if st.button(ex, key="ex_" + ex, use_container_width=True):
            ss.pending = ex
    st.divider()
    with st.expander("مصادر البيانات وحدودها"):
        st.markdown("""
- **السكان:** إسقاطات الجهاز المركزي للإحصاء الفلسطيني لعام **2020** موزعة على شبكة GHS-POP 2020.
- **الطرق والمرافق:** لقطة OpenStreetMap بتاريخ **13‏/12‏/2026**؛ حالة تشغيل المرافق **غير معروفة**.
- **الوصول المنمذج** (مشي فقط) لا يعني الوصول الفعلي (الأمان، القيود، توفر الخدمة).
- **التغطية السكانية** ليست مساحة سكنية (لا تتوفر مضلعات سكنية).
- **الوثائق:** التقرير الصحي السنوي 2021 والخطة الاستراتيجية الوطنية للصحة 2021–2025 (وزارة الصحة).
""")
    st.caption(f"Ollama: {OLLAMA_URL} · num_ctx {NUM_CTX} · التفكير معطّل لاختيار الأدوات")

# ============================================================================= header + KPIs
st.title("🏥 الوصول المشياً إلى الرعاية الصحية – نابلس")
st.caption("مساعد عربي يربط نموذج Qwen3 المحلي بأدوات MCP الخاصة بالمشروع (نظم المعلومات الجغرافية + الإحصاء الفلسطيني + وثائق وزارة الصحة)")
if bridge.ok:
    k = kpis(True)
    cols = st.columns(4)
    tiles = [(f"{k['pop']:,}", "سكان منطقة الدراسة", "PCBS – إسقاط 2020"),
             (f"{k['fac_in']}", "مرافق داخل التجمعات السبعة", "OSM 12/2026 – 4 فئات"),
             (f"{k['hospital']:.1f}%", "السكان ضمن 15 دقيقة من مستشفى", "مشي مع الانحدار، الشبكة الشاملة"),
             (f"{k['primary_care']:.1f}%", "السكان ضمن 15 دقيقة من رعاية أولية", "مشي مع الانحدار، الشبكة الشاملة")]
    for c, (v, l, s) in zip(cols, tiles):
        c.markdown(f"<div class='kpi'><div class='v'>{v}</div><div class='l'>{l}</div><div class='s'>{s}</div></div>", unsafe_allow_html=True)

# ============================================================================= run a question
q_param = st.query_params.get("q")
if q_param and not ss.get("q_done"):
    ss.q_done = True
    if st.query_params.get("lon") and st.query_params.get("lat"):
        mstate.point = {"lon": float(st.query_params["lon"]), "lat": float(st.query_params["lat"])}
    ss.pending = q_param
question = st.chat_input("اكتب سؤالك بالعربية… (اختر نقطة أو ارسم مضلعاً على الخريطة عند الحاجة)")
question = question or ss.pop("pending", None)
if question:
    with st.status("جارٍ المعالجة…", expanded=True) as stat:
        def on_step(kind, x):
            if kind == "llm":
                stat.write("🤖 نموذج اللغة يحلل السؤال ويختار الأداة…" if x == 0 else "🤖 نموذج اللغة يصوغ الإجابة من نتائج الأداة…")
            else:
                stat.write(f"🛠️ تشغيل أداة MCP: **{TOOL_AR.get(x, x)}** (`{x}`)")
        if mode.startswith("نموذج") and okL:
            tr = ag.ask(question, mstate, on_step=on_step)
        else:
            tr = fallback(question, mstate, bridge)
        stat.update(label=f"اكتمل خلال {tr.total_seconds:.0f} ث", state="complete" if not tr.error else "error", expanded=False)
    ss.turns.append(tr)
    gj = [c for c in tr.tool_calls if (c.get("structured") or {}).get("geojson")]
    if gj:
        ss.layers = {"tool": gj[-1]["name"], "geojson": gj[-1]["structured"]["geojson"]}

# ============================================================================= map
locs, fac = base_layers()
left, right = st.columns([3, 2], gap="medium")
with left:
    m = folium.Map(location=[32.2205, 35.262], zoom_start=13, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", attr="© OpenStreetMap contributors").add_to(m)
    folium.GeoJson(locs, name="التجمعات (PCBS)", style_function=lambda f: {"color": "#7a1f2b", "weight": 2, "fill": False},
                   tooltip=folium.GeoJsonTooltip(["NAMEAR", "NAMEEN", "LOCCODE"], aliases=["التجمع", "", "الرمز"])).add_to(m)
    for cat in ("hospital", "primary_care", "pharmacy", "dentist"):
        fg = folium.FeatureGroup(name=f"{CAT_AR[cat]} ({(fac.category == cat).sum()})", show=cat in ("hospital", "primary_care"))
        for r in fac[fac.category == cat].itertuples():
            folium.CircleMarker([r.lat, r.lon], radius=5 if cat != "hospital" else 7, color="white", weight=1, fill=True,
                                fill_color=CAT_COL[cat], fill_opacity=0.95,
                                tooltip=f"{r.name_ar or r.name_en} – {CAT_AR[cat]}").add_to(fg)
        fg.add_to(m)
    if ss.layers:
        res = folium.FeatureGroup(name="نتيجة آخر استعلام", show=True)
        for f in ss.layers["geojson"]["features"]:
            p, g = f["properties"], f["geometry"]
            role = p.get("role")
            if role == "route":
                col = "#f47230" if p.get("rank") == 1 else "#9aa5b1"
                dash = "6 6" if p.get("assumed_connection") else None
                folium.GeoJson(g, style_function=lambda _f, c=col, d=dash: {"color": c, "weight": 5 if c == "#f47230" else 3, "dashArray": d},
                               tooltip=f"المسار #{p.get('rank')} – {p.get('segment')} – {p.get('length_m')} م").add_to(res)
            elif role == "service_area_network_lines":
                folium.GeoJson(g, style_function=lambda _f: {"color": "#00a37a", "weight": 2.5, "opacity": 0.9},
                               tooltip=f"منطقة خدمة {p.get('threshold')} {p.get('unit')}").add_to(res)
            elif role == "query_area":
                folium.GeoJson(g, style_function=lambda _f: {"color": "#257de0", "weight": 2, "fillOpacity": 0.06, "dashArray": "4 4"},
                               tooltip=p.get("note")).add_to(res)
            elif role == "facility" or ("fac_id" in p and g["type"] == "Point"):
                folium.Marker([g["coordinates"][1], g["coordinates"][0]],
                              icon=folium.Icon(color="red" if p.get("rank") == 1 else "blue", icon="plus-sign"),
                              tooltip=f"{p.get('rank', '')} {p.get('name_ar')} – {p.get('network_distance_m') or p.get('straight_distance_m')} م").add_to(res)
            elif "origin_id" in p and g["type"] == "Point":
                c = "#d1495b" if p.get("class") == "gap_beyond_threshold" else "#6c3483"
                folium.CircleMarker([g["coordinates"][1], g["coordinates"][0]], radius=2 + min(6, (p.get("population") or 0) ** 0.5 / 3),
                                    color=c, weight=0, fill=True, fill_opacity=0.65,
                                    tooltip=f"سكان: {p.get('population')} – {p.get('value')} {p.get('unit')}").add_to(res)
            elif role == "query_location":
                folium.Marker([g["coordinates"][1], g["coordinates"][0]], icon=folium.Icon(color="black", icon="user"),
                              tooltip="موقع الاستعلام").add_to(res)
        res.add_to(m)
    if mstate.point:
        folium.Marker([mstate.point["lat"], mstate.point["lon"]], icon=folium.Icon(color="green", icon="screenshot"),
                      tooltip="النقطة المختارة").add_to(m)
    if mstate.polygon:
        folium.GeoJson(mstate.polygon, style_function=lambda _f: {"color": "#257de0", "weight": 2, "fillOpacity": 0.1},
                       tooltip="المضلع المرسوم").add_to(m)
    Draw(export=False, draw_options={"polyline": False, "rectangle": True, "circle": False, "circlemarker": False,
                                     "marker": True, "polygon": True}, edit_options={"edit": False}).add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    legend = ("<div style='position:fixed;bottom:18px;left:18px;z-index:9999;background:white;padding:6px 10px;border-radius:6px;"
              "font-size:12px;direction:rtl;color:#1d2b3a;line-height:1.5;box-shadow:0 1px 4px #0003'>" +
              "".join(f"<div><span style='color:{CAT_COL[c]};font-size:16px'>●</span> {CAT_AR[c]}</div>" for c in CAT_COL) +
              "<div><span style='color:#f47230'>━</span> أقصر مسار (المتقطع = وصلة مفترضة)</div>"
              "<div><span style='color:#00a37a'>━</span> منطقة خدمة شبكية</div>"
              "<div><span style='color:#d1495b'>●</span> سكان خارج الحد</div></div>")
    m.get_root().html.add_child(folium.Element(legend))
    out = st_folium(m, key="map", height=620, use_container_width=True, returned_objects=["last_clicked", "last_active_drawing"])
    st.markdown("<div class='note'>انقر على الخريطة لاختيار نقطة، أو استخدم أدوات الرسم (يسار الخريطة) لرسم مضلع. "
                "الخلفية © مساهمو OpenStreetMap.</div>", unsafe_allow_html=True)
    if out:
        click = out.get("last_clicked")
        if click and click != ss.last_click:
            ss.last_click = click
            mstate.point = {"lon": round(click["lng"], 6), "lat": round(click["lat"], 6)}
            st.rerun()
        drw = out.get("last_active_drawing")
        if drw and drw != ss.last_draw:
            ss.last_draw = drw
            g = drw.get("geometry", {})
            if g.get("type") == "Polygon":
                mstate.polygon = g
            elif g.get("type") == "Point":
                mstate.point = {"lon": g["coordinates"][0], "lat": g["coordinates"][1]}
            st.rerun()

# ============================================================================= chat + results
def render_tables(tr):
    for c in tr.tool_calls:
        s = c.get("structured") or {}
        res = s.get("results") or {}
        stt = s.get("status")
        cls = "ok" if stt == "ok" else ("warn" if stt in ("no_results", "needs_input", "unsnapped_location", "no_reachable_facility") else "err")
        st.markdown(f"🛠️ **{TOOL_AR.get(c['name'], c['name'])}** `{c['name']}` <span class='badge {cls}'>{STATUS_AR.get(stt, stt)}</span> "
                    f"<span class='note'>({c.get('seconds', 0)} ث)</span>", unsafe_allow_html=True)
        if s.get("error"):
            st.caption(s["error"].get("message", ""))
        if c["name"] == "nearest_facility" and res.get("facilities"):
            st.dataframe(pd.DataFrame(res["facilities"])[["rank", "name_ar", "name_en", "straight_distance_m", "network_distance_m",
                                                          "walk_constant_min", "walk_terrain_min", "network_status"]], hide_index=True)
        elif c["name"] == "find_facilities" and res.get("facilities") is not None:
            st.write({CAT_AR.get(k, k): v for k, v in (res.get("count_by_category") or {}).items()})
            if res["facilities"]:
                st.dataframe(pd.DataFrame(res["facilities"])[["name_ar", "name_en", "category", "straight_distance_m", "network_distance_m",
                                                              "operator"]], hide_index=True)
        elif c["name"] == "summarize_by" and res.get("ranked"):
            st.dataframe(pd.DataFrame(res["ranked"]), hide_index=True)
        elif c["name"] == "coverage_gaps" and res.get("by_locality"):
            st.dataframe(pd.DataFrame(res["by_locality"]), hide_index=True)
            st.caption(res.get("residential_area_note", ""))
        elif c["name"] == "service_area" and res:
            st.write({"طول الشبكة (كم)": res.get("network_length_km"), "السكان المغطون %": res.get("population_covered_pct"),
                      "السكان المغطون": res.get("population_covered"), "غير متصل": res.get("population_unreachable")})
        elif c["name"] == "pcbs_indicator" and res:
            st.write(res)
        elif c["name"] == "search_documents":
            for p in res.get("passages", []):
                st.markdown(f"<div class='cite'><b>{p['title_ar']}</b> – {p['page_reference']} – درجة الصلة {p['semantic_score']:.2f}"
                            f"<br>{p['text'][:450]}…<br><a href='{p['source_url']}' target='_blank'>المصدر الأصلي (PDF)</a></div>",
                            unsafe_allow_html=True)
        if s.get("reference_dates"):
            st.caption("المراجع الزمنية: السكان " + s["reference_dates"]["population"] + " · الشبكة والمرافق " + s["reference_dates"]["network"]
                       + ((" · الشبكة: " + s["network_version"]["version"]) if s.get("network_version") else ""))
        with st.expander("تفاصيل الاستدعاء (المدخلات والحدود)"):
            st.json({"model_args": c.get("model_args"), "mcp_args": {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "polygon"},
                     "limitations": s.get("limitations"), "warnings": s.get("warnings"), "model": s.get("model")}, expanded=False)


with right:
    st.subheader("💬 المحادثة")
    if not ss.turns:
        st.info("اسأل عن أقرب مستشفى، الصيدليات ضمن مسافة معينة، مناطق الخدمة، الفجوات السكانية، مؤشرات السكان، أو ما تقوله وثائق وزارة الصحة.")
    for tr in ss.turns[::-1]:
        with st.chat_message("user"):
            st.write(tr.question)
        with st.chat_message("assistant"):
            if tr.mode != "llm":
                st.warning("وضع احتياطي قائم على القواعد – ليس نموذج لغة" + (f" (السبب: {tr.error})" if tr.error else ""))
            if getattr(tr, "unverified", False):
                st.warning("لم تُستدعَ أي أداة: هذه الإجابة غير مُتحقق منها بالبيانات.")
            st.markdown(tr.answer or "_(لا توجد إجابة)_")
            st.caption(f"⏱️ {tr.total_seconds:.0f} ث · نموذج اللغة {tr.llm_seconds:.0f} ث · جولات {tr.llm_rounds} · {tr.mode}")
            render_tables(tr)
