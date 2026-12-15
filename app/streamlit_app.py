"""
Nablus healthcare accessibility - Arabic chat & map (Phase 4.3, revised 2026-12-15).
Run: .venv\\Scripts\\python.exe -m streamlit run app\\streamlit_app.py    (or run_app.bat)

All numbers come from the project MCP server (official MCP client). Clear, complete questions use a deterministic
tool path with grounded template answers; other questions go to Qwen3 (local Ollama), which selects the tools.
Optional test log: set NABLUS_UI_LOG=<path.jsonl> to record every turn (tool arguments, statuses, map layers).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import folium
import pandas as pd
import pyogrio
import streamlit as st
import streamlit.components.v1 as components
from folium.plugins import Draw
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
           "list_layers": "قائمة الطبقات"}
GEO_ERR = {"denied": "رُفض إذن الوصول إلى الموقع في المتصفح.",
           "unavailable": "تعذّر تحديد موقعك حالياً (الخدمة غير متاحة على هذا الجهاز).",
           "timeout": "انتهت مهلة تحديد الموقع.", "unsupported": "هذا المتصفح لا يدعم تحديد الموقع.",
           "unknown": "تعذّر تحديد الموقع."}

st.markdown("""
<style>
[data-testid="stMarkdownContainer"], [data-testid="stChatMessageContent"], [data-testid="stCaptionContainer"],
[data-testid="stWidgetLabel"], [data-testid="stHeading"], h1, h2, h3, label, textarea, input, [data-testid="stAlert"],
[data-testid="stExpander"] summary, [data-testid="stStatusWidget"], [data-testid="stRadio"], [data-testid="stCheckbox"],
[data-testid="stSelectbox"], .stButton button, [data-testid="stNumberInput"], [data-testid="stTextInput"] {
  direction: rtl; text-align: right; font-family: "Segoe UI", Tahoma, "Noto Naskh Arabic", Arial, sans-serif; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p, [data-testid="stSidebar"] label { white-space: normal; overflow-wrap: anywhere; }
[data-testid="stSidebar"] code { white-space: normal; word-break: break-all; font-size: .75rem; }
[data-testid="stChatMessage"] { flex-direction: row-reverse; }
[data-testid="stDataFrame"] { direction: rtl; }
code, pre, .leaflet-container { direction: ltr; text-align: left; }
.block-container { padding-top: 1.2rem; padding-left: 1.2rem; padding-right: 1.2rem; }
.kpi { background:#f6f8fb; border:1px solid #e3e8ef; border-radius:10px; padding:10px 14px; direction: rtl; text-align: right; margin-bottom: 6px; }
.kpi .v { font-size:1.45rem; font-weight:700; color:#1d2b3a; } .kpi .l { font-size:.85rem; color:#41505f; }
.kpi .s { font-size:.72rem; color:#6b7785; }
.badge { display:inline-block; padding:1px 8px; border-radius:9px; font-size:.75rem; margin-inline-start:6px; }
.ok { background:#e3f6ee; color:#0b6b47; } .warn { background:#fff3dc; color:#8a5a00; } .err { background:#fde7e9; color:#9b1c2c; }
.note { font-size:.78rem; color:#5b6b7c; direction: rtl; text-align: right; }
.settings { font-size:.82rem; color:#1d4f7a; background:#eef5fc; border-radius:6px; padding:3px 8px; margin:4px 0; direction: rtl; }
@media (max-width: 640px) { .kpi .v { font-size: 1.15rem; } h1 { font-size: 1.4rem !important; } }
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


def turn_record(tr: TurnResult, layers: list) -> dict:
    calls = []
    for c in tr.tool_calls:
        s = c.get("structured") or {}
        res = s.get("results") or {}
        calls.append({"name": c["name"], "selected_by": c.get("selected_by"), "status": c.get("status"),
                      "mcp_args": {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "polygon"},
                      "used": P.settings_used(c), "count_total": res.get("count_total"),
                      "population_covered_pct": res.get("population_covered_pct"),
                      "first": ((res.get("facilities") or [{}])[0].get("name_en") if res.get("facilities") else None)})
    return {"question": tr.question, "mode": tr.mode, "intent": tr.intent, "answer": tr.answer[:400], "calls": calls,
            "layers": [L["label"] for L in layers], "timing": {"selection": tr.selection_seconds, "gis": tr.gis_seconds,
                                                                "answer": tr.answer_seconds, "total": tr.total_seconds}}


# ============================================================================= session
ss = st.session_state
bridge = get_bridge()
if "agent" not in ss:
    ss.agent = Agent(bridge)
    ss.state = MapState()
    ss.turns = []
    ss.layers = []
    ss.last_click = None
    ss.last_draw = None
    ss.geo_ts = None
    ss.geo_msg = None
ag: Agent = ss.agent
mstate: MapState = ss.state

# ============================================================================= sidebar
with st.sidebar:
    st.header("⚙️ الإعدادات")
    okL, msgL = ag.ollama_ok()
    st.markdown(f"**نموذج اللغة:** <span class='badge {'ok' if okL else 'err'}'>{'متصل' if okL else 'غير متاح'}</span>"
                f"<br><code>{CHAT_MODEL}</code>", unsafe_allow_html=True)
    if not okL:
        st.caption(msgL)
    st.markdown(f"**خادم أدوات GIS (MCP):** <span class='badge {'ok' if bridge.ok else 'err'}'>"
                f"{'متصل – ' + str(len(bridge.tools)) + ' أدوات' if bridge.ok else 'غير متاح'}</span>", unsafe_allow_html=True)
    if not bridge.ok:
        st.error(f"تعذّر تشغيل خادم MCP: {bridge.error}")
    mode = st.radio("وضع المحادثة", ["llm", "fallback"], index=0 if okL else 1,
                    format_func=lambda v: "نموذج اللغة (Qwen3)" if v == "llm" else "وضع احتياطي بالقواعد (ليس ذكاءً اصطناعياً)")
    ag.fast_path = st.checkbox("مسار سريع للأسئلة الواضحة (بدون نموذج لغة)", value=True,
                               help="عدّ المرافق، أقرب مرفق، مناطق الخدمة، الفجوات، الترتيب، وتعديل المسافة: تُختار الأداة بالقواعد "
                                    "وتُصاغ الإجابة من نتيجة الأداة مباشرة.")
    st.divider()
    mstate.network_version = st.radio("شبكة المشي", ["inclusive", "strict"], format_func=lambda v: P.NET_AR[v])
    mstate.speed_m_s = st.radio("سرعة المشي على أرض مستوية", [1.35, 0.94],
                                format_func=lambda v: f"{v} م/ث" + (" (افتراضي)" if v == 1.35 else " (بطيئة)"))
    st.caption("تُرسل الشبكة والسرعة إلى كل أداة تعتمد عليهما، وتظهر الإعدادات الفعلية تحت كل نتيجة.")
    st.divider()
    st.markdown("**📍 الموقع المختار**")
    st.write(f"نقطة: {mstate.point['lat']:.5f}، {mstate.point['lon']:.5f}" if mstate.point else "نقطة: لا يوجد")
    st.write("مضلع: " + ("مرسوم" if mstate.polygon else "لا يوجد"))
    geo = _geo_component(key="geo", default=None)
    if geo and geo.get("ts") != ss.geo_ts:
        ss.geo_ts = geo.get("ts")
        if geo.get("error"):
            ss.geo_msg = ("err", GEO_ERR.get(geo["error"], GEO_ERR["unknown"]) +
                          " يمكنك بدلاً من ذلك النقر على الخريطة لاختيار نقطة، أو إدخال الإحداثيات يدوياً أدناه.")
            log_turn("geolocation", {"error": geo["error"]})
        else:
            p, bad = intents.validate_lonlat(geo.get("lon"), geo.get("lat"))
            if p:
                mstate.point = p
                ss.geo_msg = ("ok", f"تم تحديد موقعك (الدقة نحو {geo.get('accuracy_m', 0):.0f} م). إذا كان خارج منطقة "
                                    "الدراسة ستُبلغك الأدوات بذلك.")
                log_turn("geolocation", {"point": p})
                st.rerun()
            else:
                ss.geo_msg = ("err", bad)
    if ss.geo_msg:
        (st.success if ss.geo_msg[0] == "ok" else st.warning)(ss.geo_msg[1])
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
                ss.geo_msg = None
                log_turn("manual_coordinates", {"point": p})
                st.rerun()
    c1, c2 = st.columns(2)
    if c1.button("مسح التحديد", use_container_width=True):
        mstate.point = mstate.polygon = None
        ss.last_click = ss.last_draw = "cleared"
        st.rerun()
    if c2.button("محادثة جديدة", use_container_width=True):
        ss.agent = Agent(bridge, fast_path=ag.fast_path)
        ss.state = MapState(point=mstate.point, polygon=mstate.polygon, network_version=mstate.network_version,
                            speed_m_s=mstate.speed_m_s)
        ss.turns, ss.layers = [], []
        st.rerun()
    st.divider()
    st.markdown("**أسئلة مقترحة**")
    examples = ["ما أقرب مستشفى إلى النقطة التي اخترتها؟", "كم صيدلية تقع ضمن 500 متر من هذا الموقع؟", "غيّرها لـ800 متر",
                "أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة",
                "رتّب التجمعات حسب نسبة السكان ضمن 15 دقيقة من مستشفى",
                "قارن بين الشبكة الصارمة والشاملة لمنطقة خدمة 15 دقيقة من مستشفى",
                "ما عدد السكان الذين يبعدون أكثر من 1 كم عبر شبكة المشي عن أقرب صيدلية؟",
                "أي التجمعات لديها أقل عدد من الصيدليات لكل 10,000 نسمة؟",
                "ما أقرب صيدلية إلى النقطة التي اخترتها؟", "كم عيادة رعاية أولية ضمن 1 كم عبر شبكة المشي من هذا الموقع؟"]
    for i, ex in enumerate(examples):
        if st.button(ex, key=f"ex_{i}", use_container_width=True):
            ss.pending = ex
    st.divider()
    with st.expander("مصادر البيانات وحدودها"):
        st.markdown("""
- **السكان:** إسقاطات الجهاز المركزي للإحصاء الفلسطيني لعام **2020** موزعة على شبكة GHS-POP 2020.
- **الطرق والمرافق:** لقطة OpenStreetMap بتاريخ **13‏/12‏/2026**؛ حالة تشغيل المرافق **غير معروفة**.
- **الوصول المنمذج** (مشي فقط) لا يعني الوصول الفعلي (الأمان، القيود، توفر الخدمة).
- **التغطية السكانية** ليست مساحة سكنية (لا تتوفر مضلعات سكنية).
- **النطاق:** المستشفيات، ومرافق الرعاية الأولية/العيادات، والصيدليات فقط (مرافق OSM المؤهلة في خط الأساس).
- **الارتفاعات:** FABDEM لحساب زمن المشي مع الانحدار (Tobler)؛ سرعة المشي 1.35 م/ث افتراضياً.
""")
    st.caption(f"Ollama: {OLLAMA_URL} · num_ctx {NUM_CTX}")

# ============================================================================= header + KPIs
st.title("🏥 الوصول مشياً إلى الرعاية الصحية – نابلس")
st.caption("مسارات المشي والوصول مشياً إلى المستشفيات ومرافق الرعاية الأولية والصيدليات في نابلس – أدوات GIS الخاصة "
           "بالمشروع (MCP) مع نموذج Qwen3 المحلي")
if bridge.ok:
    k = kpis(mstate.network_version, float(mstate.speed_m_s or 1.35))
    nv_used, sp_used = k["hospital_used"]
    cols = st.columns(4)
    setting = f"مشي مع الانحدار · {P.NET_AR.get(nv_used, nv_used)} · {sp_used} م/ث"
    tiles = [(f"{k['pop']:,}", "سكان منطقة الدراسة", "PCBS – إسقاط 2020 (لا يتأثر بالإعدادات)"),
             (f"{k['fac_in']}", "مستشفيات وعيادات وصيدليات داخل التجمعات السبعة", "OSM 13/12/2026 (لا يتأثر بالإعدادات)"),
             (f"{k['hospital']:.1f}%", "السكان ضمن 15 دقيقة من مستشفى", setting),
             (f"{k['primary_care']:.1f}%", "السكان ضمن 15 دقيقة من رعاية أولية", setting)]
    for c, (v, l, s_) in zip(cols, tiles):
        c.markdown(f"<div class='kpi'><div class='v'>{v}</div><div class='l'>{l}</div><div class='s'>{s_}</div></div>", unsafe_allow_html=True)
    st.markdown("<div class='note'>بطاقتا التغطية تُحسبان بإعدادات الشبكة والسرعة المختارة في الشريط الجانبي.</div>",
                unsafe_allow_html=True)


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
question = st.chat_input("اكتب سؤالك بالعربية… (اختر نقطة أو ارسم مضلعاً على الخريطة عند الحاجة)")
question = question or ss.pop("pending", None)
if question:
    with st.status("جارٍ المعالجة…", expanded=True) as stat:
        if mode == "llm" and okL:
            tr = ag.ask(question, mstate, on_step=on_step_factory(stat))
        else:
            tr = fallback(question, mstate, bridge)
        stat.update(label=f"اكتمل خلال {tr.total_seconds:.1f} ث", state="complete" if not tr.error else "error", expanded=False)
    finish_turn(tr)

# ============================================================================= layout: map | chat
locs, fac = base_layers()
left, right = st.columns([11, 9], gap="medium")
with left:
    m = folium.Map(location=[32.2205, 35.262], zoom_start=13, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", attr="© OpenStreetMap contributors").add_to(m)
    folium.GeoJson(locs, name="التجمعات (PCBS)", style_function=lambda f: {"color": "#7a1f2b", "weight": 2, "fill": False},
                   tooltip=folium.GeoJsonTooltip(["NAMEAR", "NAMEEN", "LOCCODE"], aliases=["التجمع", "", "الرمز"])).add_to(m)
    for cat in SITE_CATS:
        fg = folium.FeatureGroup(name=f"{CAT_AR[cat]} ({(fac.category == cat).sum()})", show=cat in ("hospital", "primary_care"))
        for r in fac[fac.category == cat].itertuples():
            folium.CircleMarker([r.lat, r.lon], radius=5 if cat != "hospital" else 7, color="white", weight=1, fill=True,
                                fill_color=CAT_COL[cat], fill_opacity=0.95,
                                tooltip=f"{r.name_ar or r.name_en} – {CAT_AR[cat]}").add_to(fg)
        fg.add_to(m)
    bounds = []
    for L in ss.layers:
        grp = folium.FeatureGroup(name="📊 " + L["label"], show=True)
        for f in L["geojson"]["features"]:
            p, g = f["properties"], f["geometry"]
            role = p.get("role")
            if role == "route":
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
                               tooltip="حدود البحث: " + str(p.get("note"))).add_to(grp)
            elif role == "facility" or ("fac_id" in p and g["type"] == "Point"):
                lat_, lon_ = g["coordinates"][1], g["coordinates"][0]
                bounds.append([lat_, lon_])
                if L["tool"] == "nearest_facility":
                    icon = folium.Icon(color="red" if p.get("rank") == 1 else "blue", icon="plus-sign")
                    tip = f"#{p.get('rank')} {p.get('name_ar') or p.get('name_en')} – {p.get('network_distance_m')} م / {p.get('walk_terrain_min')} د"
                    folium.Marker([lat_, lon_], icon=icon, tooltip=tip).add_to(grp)
                else:
                    folium.CircleMarker([lat_, lon_], radius=8, color="#1d2b3a", weight=2, fill=True,
                                        fill_color=CAT_COL.get(p.get("category"), "#257de0"), fill_opacity=1,
                                        tooltip=f"{p.get('name_ar') or p.get('name_en')} – {p.get('straight_distance_m')} م").add_to(grp)
            elif "origin_id" in p and g["type"] == "Point":
                c = "#d1495b" if p.get("class") == "gap_beyond_threshold" else "#6c3483"
                folium.CircleMarker([g["coordinates"][1], g["coordinates"][0]], radius=2 + min(6, (p.get("population") or 0) ** 0.5 / 3),
                                    color=c, weight=0, fill=True, fill_opacity=0.65,
                                    tooltip=f"سكان: {p.get('population')} – {p.get('value')} {p.get('unit')}").add_to(grp)
            elif role == "query_location":
                folium.Marker([g["coordinates"][1], g["coordinates"][0]], icon=folium.Icon(color="black", icon="user"),
                              tooltip="موقع الاستعلام").add_to(grp)
                bounds.append([g["coordinates"][1], g["coordinates"][0]])
        grp.add_to(m)
    if mstate.point:
        folium.Marker([mstate.point["lat"], mstate.point["lon"]], icon=folium.Icon(color="green", icon="screenshot"),
                      tooltip="النقطة المختارة").add_to(m)
        bounds.append([mstate.point["lat"], mstate.point["lon"]])
    if mstate.polygon:
        folium.GeoJson(mstate.polygon, name="المضلع المرسوم", style_function=lambda _f: {"color": "#257de0", "weight": 2, "fillOpacity": 0.1},
                       tooltip="المضلع المرسوم").add_to(m)
    if ss.layers and len(bounds) >= 2 and all(L["tool"] in ("nearest_facility", "find_facilities") for L in ss.layers):
        m.fit_bounds(bounds, padding=(40, 40), max_zoom=16)
    Draw(export=False, draw_options={"polyline": False, "rectangle": True, "circle": False, "circlemarker": False,
                                     "marker": True, "polygon": True}, edit_options={"edit": False}).add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    entries = [(f"<span style='color:{CAT_COL[c]};font-size:15px'>●</span>", CAT_AR[c]) for c in CAT_COL]
    entries += P.legend_entries(ss.layers)
    legend = ("<div style='position:fixed;bottom:18px;left:18px;z-index:9999;background:white;padding:6px 10px;border-radius:6px;"
              "font-size:12px;direction:rtl;text-align:right;color:#1d2b3a;line-height:1.55;max-width:280px;box-shadow:0 1px 4px #0003'>"
              + "".join(f"<div>{sym} {txt}</div>" for sym, txt in entries) + "</div>")
    m.get_root().html.add_child(folium.Element(legend))
    out = st_folium(m, key="map", height=600, use_container_width=True, returned_objects=["last_clicked", "last_active_drawing"])
    st.markdown("<div class='note'>انقر على الخريطة لاختيار نقطة، أو استخدم أدوات الرسم لرسم مضلع. زر الطبقات (أعلى اليمين) "
                "يُظهر/يُخفي كل نتيجة. الخلفية © مساهمو OpenStreetMap.</div>", unsafe_allow_html=True)
    if out:
        click = out.get("last_clicked")
        if click and click != ss.last_click:
            ss.last_click = click
            mstate.point = {"lon": round(click["lng"], 6), "lat": round(click["lat"], 6)}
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
            st.rerun()


# ============================================================================= results rendering
def render_call(c: dict):
    s = c.get("structured") or {}
    res = s.get("results") or {}
    stt = s.get("status")
    cls = "ok" if stt == "ok" else ("warn" if stt in ("no_results", "needs_input", "unsnapped_location", "no_reachable_facility") else "err")
    st.markdown(f"🛠️ **{TOOL_AR.get(c['name'], c['name'])}** <span class='badge {cls}'>{P.STATUS_AR.get(stt, stt)}</span> "
                f"<span class='note'>(تنفيذ GIS {c.get('seconds', 0)} ث · {c.get('selected_by', '')})</span>", unsafe_allow_html=True)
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
        if res.get("population_unreachable"):
            st.caption(f"غير متصلين في الشبكة المنمذجة: {P.fmt(res['population_unreachable'], 0)} نسمة")
    elif name == "pcbs_indicator" and res.get("value") is not None:
        st.metric(f"{res.get('locality')} – {res.get('year')}", P.fmt(res["value"]), help=res.get("value_type"))
    if rows:
        cols, data = P.table_rows(name, rows)
        st.dataframe(pd.DataFrame(data, columns=cols), hide_index=True, use_container_width=True,
                     height=min(38 + 35 * len(data), 300))
    if s.get("reference_dates"):
        st.caption("المراجع الزمنية: السكان " + str(s["reference_dates"].get("population")) + " · الشبكة والمرافق "
                   + str(s["reference_dates"].get("network")))
    with st.expander("تفاصيل الاستدعاء (المدخلات والحدود)"):
        st.json({"model_args": c.get("model_args"), "mcp_args": {k: v for k, v in (c.get("mcp_args") or {}).items() if k != "polygon"},
                 "settings_used": P.settings_used(c), "limitations": s.get("limitations"), "warnings": s.get("warnings"),
                 "model": s.get("model")}, expanded=False)


with right:
    with st.expander("🎛️ تحليل مباشر (بدون محادثة)", expanded=False):
        kind = st.selectbox("نوع التحليل", ["count", "nearest", "service_area", "gaps"],
                            format_func={"count": "عدد المرافق ضمن مسافة من النقطة", "nearest": "أقرب مرفق من النقطة",
                                         "service_area": "منطقة الخدمة (السكان ضمن حد)", "gaps": "السكان خارج حد (فجوات)"}.get)
        cats = list(SITE_CATS) + (["all"] if kind == "count" else [])
        dcat = st.selectbox("نوع المرفق", cats, format_func=lambda c: "الأنواع الثلاثة" if c == "all" else CAT_AR[c])
        if kind == "count":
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
            else:
                a = {"category": dcat, **({"metres": float(dthr)} if dmeth == "network_distance" else
                                          {"minutes": float(dthr), "terrain": dmeth == "walk_terrain"})}
                tool = "service_area" if kind == "service_area" else "coverage_gaps"
                calls, intent = [(tool, a, None)], "direct_" + kind
                title = f"{'منطقة خدمة' if kind == 'service_area' else 'فجوات'} {CAT_AR[dcat]} – {dthr} {'م' if dmeth == 'network_distance' else 'دقيقة'}"
            pl = intents.Plan("tool", intent, calls=calls)
            needs_point = kind in ("count", "nearest")
            if needs_point and not mstate.point:
                pl = intents.Plan("clarify", intent, message="لم يتم تحديد موقع. انقر على الخريطة لاختيار نقطة، أو اضغط «استخدم موقعي»، "
                                                             "أو أدخل الإحداثيات يدوياً من الشريط الجانبي.")
            tr = run_plan(pl, mstate, bridge, "🎛️ " + title, "direct control (same MCP tools, no LLM)")
            finish_turn(tr)
            st.rerun()

    st.subheader("💬 المحادثة")
    if not ss.turns:
        st.info("اسأل عن أقرب مستشفى أو عيادة أو صيدلية ومسار المشي إليها، أو عدد الصيدليات ضمن مسافة معينة، أو مناطق الخدمة "
                "والفجوات السكانية. أو استخدم «تحليل مباشر» أعلاه.")
    for idx, tr in enumerate(ss.turns[::-1]):
        with st.chat_message("user"):
            st.write(tr.question)
        with st.chat_message("assistant"):
            if tr.mode.startswith("fallback"):
                st.warning("وضع احتياطي قائم على القواعد – ليس نموذج لغة" + (f" (السبب: {tr.error})" if tr.error else ""))
            elif tr.mode.startswith("deterministic") or tr.mode.startswith("direct"):
                st.caption("🧭 مسار محدد: اختيرت الأداة بالقواعد وصيغت الإجابة من نتيجة الأداة مباشرة (بدون نموذج لغة).")
            if getattr(tr, "unverified", False):
                st.warning("لم تُستدعَ أي أداة: هذه الإجابة غير مُتحقق منها بالبيانات.")
            st.markdown(tr.answer or "_(لا توجد إجابة)_")
            st.caption(f"⏱️ المجموع {tr.total_seconds:.1f} ث · اختيار الأداة {tr.selection_seconds:.1f} ث · تنفيذ GIS "
                       f"{tr.gis_seconds:.1f} ث · صياغة الإجابة {tr.answer_seconds:.1f} ث")
            if idx == 0:
                for c in tr.tool_calls:
                    render_call(c)
            elif tr.tool_calls:
                st.caption("الأدوات: " + " · ".join(f"{TOOL_AR.get(c['name'], c['name'])} ({P.STATUS_AR.get(c.get('status'), c.get('status'))})"
                                                    for c in tr.tool_calls))
