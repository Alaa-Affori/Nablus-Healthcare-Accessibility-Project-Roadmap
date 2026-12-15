"""
Arabic presentation helpers (no Streamlit, no GIS computation): grounded template answers built only from MCP tool
results, Arabic table labels, the "settings actually used" line, and map-layer metadata (labels, colours, legend).
"""
from __future__ import annotations

from intents import CAT_AR, CAT_AR_PL

NET_AR = {"strict": "الشبكة الصارمة (Strict)", "inclusive": "الشبكة الشاملة (Inclusive)"}
METHOD_AR = {"straight": "مسافة بخط مستقيم (لا تتبع الطرق)", "network_distance": "مسافة على شبكة المشي",
             "walk_constant": "زمن مشي بسرعة ثابتة", "walk_terrain": "زمن مشي مع الانحدار (Tobler)"}
UNIT_AR = {"min": "دقيقة", "m": "م"}
STATUS_AR = {"ok": "نجاح", "no_results": "لا نتائج", "outside_coverage": "خارج نطاق التغطية",
             "unsnapped_location": "الموقع بعيد عن شبكة المشي", "no_reachable_facility": "غير متصل في الشبكة المنمذجة",
             "year_not_available": "السنة غير متوفرة", "unsupported_indicator": "مؤشر غير متوفر",
             "unsupported_category": "فئة غير منمذجة", "unknown_locality": "تجمع غير معروف", "invalid_geometry": "مضلع غير صالح",
             "invalid_parameters": "مدخلات غير صالحة", "needs_input": "مطلوب مدخل إضافي", "mcp_unavailable": "خادم MCP غير متاح",
"internal_error": "خطأ داخلي في الأداة",
             "rejected_ungrounded_locality": "رُفض: مكان لم يذكره المستخدم"}
STATUS_EXPLAIN = {
    "outside_coverage": "الموقع خارج نطاق النموذج (التجمعات السبعة + 3 كم). لا تُحسب أي قيمة.",
    "unsnapped_location": "الموقع بعيد عن أقرب طريق مشي في الشبكة، لذا لا تُحسب مسافة أو زمن عبر الشبكة.",
    "no_reachable_facility": "لا يوجد مرفق من هذه الفئة متصل بهذا الموقع في الشبكة المنمذجة (قيد في البيانات/النموذج، "
                             "وليس دليلاً على استحالة الوصول).",
    "no_results": "لا توجد مرافق مرسومة من الفئة المطلوبة في هذه المنطقة (OSM 13/12/2026).",
    "mcp_unavailable": "تعذّر الاتصال بخادم أدوات GIS؛ لم تُحسب أي قيمة.",
    "invalid_parameters": "رفضت الأداة المدخلات.",
    "internal_error": "حدث خطأ داخلي أثناء الحساب؛ لم تُعرض أي قيمة.",
}
COL_AR = {
    "rank": "الترتيب", "name_ar": "الاسم", "name_en": "الاسم بالإنجليزية", "category": "الفئة",
    "straight_distance_m": "مسافة مستقيمة (م)", "network_distance_m": "مسافة الشبكة (م)",
    "walk_constant_min": "مشي بسرعة ثابتة (د)", "walk_terrain_min": "مشي مع الانحدار (د)",
    "network_status": "الاتصال", "operator": "الجهة المشغلة", "locality": "التجمع", "locality_ar": "التجمع",
    "loccode": "رمز التجمع", "pcbs_population_2020": "السكان 2020 (PCBS)", "population": "السكان 2020 (PCBS)",
    "facility_count": "عدد المرافق", "facilities_per_10k": "مرافق لكل 10,000 نسمة",
    "pct_population_within": "% من السكان ضمن الحد", "gap_population": "السكان خارج الحد (نسمة)", "gap_pct": "% خارج الحد",
    "median_value": "الوسيط", "gap_populated_cell_area_dunam": "مساحة خلايا السكان خارج الحد (دونم)",
    "route_length_m": "طول المسار المرسوم (م)",
}
VAL_AR = {"network_status": {"reachable": "متصل", "unreachable_in_modeled_network": "غير متصل في الشبكة المنمذجة",
                             "facility_not_snapped": "المرفق بعيد عن الشبكة", "location_unsnapped": "الموقع بعيد عن الشبكة"},
          "category": CAT_AR}
COLUMNS = {
    "nearest_facility": ["rank", "name_ar", "network_distance_m", "walk_terrain_min", "walk_constant_min", "straight_distance_m", "network_status"],
    "find_facilities": ["name_ar", "category", "straight_distance_m", "network_distance_m", "operator"],
    "summarize_by": ["rank", "locality_ar", "pcbs_population_2020", "facility_count", "facilities_per_10k", "pct_population_within",
                     "gap_population", "median_value"],
    "coverage_gaps": ["locality", "population", "gap_population", "gap_pct"],
}
LAYER_COLORS = ["#00a37a", "#8e5bd0", "#f47230", "#257de0"]


def fmt(x, d=1):
    if x is None:
        return "غير متوفر"
    if isinstance(x, float):
        return (f"{x:,.{d}f}".rstrip("0").rstrip(".") or "0") if d else f"{x:,.0f}"
    if isinstance(x, int):
        return f"{x:,}"
    return str(x)


def table_rows(tool: str, rows: list[dict]) -> tuple[list[str], list[dict]]:
    """Arabic-labelled rows for display: selected columns (that exist and are not all empty), values translated."""
    if not rows:
        return [], []
    cols = [c for c in COLUMNS.get(tool, list(rows[0].keys())) if any(r.get(c) is not None for r in rows)]
    if tool == "nearest_facility" or tool == "find_facilities":
        # fill missing Arabic names from the English name
        rows = [{**r, "name_ar": r.get("name_ar") or r.get("name_en") or "—"} for r in rows]
    out = []
    for r in rows:
        rec = {}
        for c in cols:
            v = r.get(c)
            if c in VAL_AR:
                v = VAL_AR[c].get(v, v)
            if c == "locality" and r.get("locality_ar"):
                v = r["locality_ar"]
            rec[COL_AR.get(c, c)] = v
        out.append(rec)
    return [COL_AR.get(c, c) for c in cols], out


# ============================================================================================ settings actually used
def settings_used(call: dict) -> dict:
    """Network / speed / method that the GIS tool actually evaluated (from the tool's echoed query, else the sent args)."""
    s = call.get("structured") or {}
    q = s.get("query") or {}
    a = call.get("mcp_args") or {}
    method = q.get("method") or q.get("distance_method") or a.get("method") or a.get("distance_method")
    nv = (s.get("network_version") or {}).get("version")
    out = {"tool": call.get("name"), "method": method, "network": nv, "speed_m_s": q.get("speed_m_s"),
           "sent_network": a.get("network_version"), "sent_speed": a.get("speed_m_s")}
    return out


def settings_line(call: dict) -> str | None:
    name = call.get("name")
    if name not in ("find_facilities", "nearest_facility", "service_area", "coverage_gaps", "summarize_by"):
        return None
    u = settings_used(call)
    m = u["method"]
    parts = []
    if name == "find_facilities" and m in (None, "straight"):
        a = call.get("mcp_args") or {}
        if "radius_m" in a:
            return "⚙️ طريقة المسافة: **خط مستقيم** (لا تعتمد على شبكة المشي أو سرعة المشي)"
        return "⚙️ عدّ المرافق داخل المنطقة (لا يعتمد على الشبكة أو السرعة)"
    if name == "summarize_by" and not m:
        return "⚙️ عدّ المرافق داخل حدود كل تجمع (لا يعتمد على الشبكة أو السرعة)"
    if m:
        parts.append(f"الطريقة: **{METHOD_AR.get(m, m)}**")
    if u["network"]:
        parts.append(f"الشبكة: **{NET_AR.get(u['network'], u['network'])}**")
    if m in ("walk_constant", "walk_terrain") and u["speed_m_s"]:
        parts.append(f"سرعة المشي: **{u['speed_m_s']} م/ث**")
    return "⚙️ " + " · ".join(parts) if parts else None


# ============================================================================================ grounded template answers
def status_message(name: str, s: dict) -> str:
    st = s.get("status")
    msg = STATUS_EXPLAIN.get(st, "")
    err = (s.get("error") or {}).get("message")
    head = f"⚠️ **{STATUS_AR.get(st, st)}**"
    return head + (f" – {msg}" if msg else "") + (f"\n\nتفاصيل الأداة: {err}" if err and st != "needs_input" else
                                                  (f" {err}" if err else ""))


def _where(a: dict) -> str:
    if a.get("polygon"):
        return "داخل المضلع المرسوم"
    if a.get("locality"):
        return f"داخل {a['locality']}"
    return "من الموقع المحدد"


def answer_for(name: str, s: dict, a: dict) -> str:
    """Arabic answer built only from the tool result `s` and the arguments `a` that were sent."""
    st = s.get("status")
    res = s.get("results") or {}
    if st not in ("ok",) and not (name == "find_facilities" and st == "no_results"):
        return status_message(name, s)
    if name == "find_facilities":
        cats = res.get("count_by_category") or {}
        n = res.get("count_total", 0)
        label = CAT_AR_PL[next(iter(cats))] if len(cats) == 1 else "المرافق الصحية (الفئات الأربع)"
        if "radius_m" in a:
            meth = "بخط مستقيم" if a.get("distance_method", "straight") == "straight" else \
                f"على شبكة المشي ({NET_AR.get(a.get('network_version'), '')})"
            txt = f"عدد {label} ضمن **{fmt(float(a['radius_m']), 0)} م** ({meth}) {_where(a)}: **{n}**."
        else:
            txt = f"عدد {label} {_where(a)}: **{n}**."
        if len(cats) > 1:
            txt += " (" + "، ".join(f"{CAT_AR[c]}: {v}" for c, v in cats.items()) + ")"
        fs = res.get("facilities") or []
        if fs and "radius_m" in a:
            key = "network_distance_m" if a.get("distance_method") == "network_distance" else "straight_distance_m"
            txt += "\n\nالأقرب: " + "، ".join(f"{f.get('name_ar') or f.get('name_en')} ({fmt(f.get(key), 0)} م)" for f in fs[:3]) + "."
        if a.get("distance_method", "straight") == "straight" and "radius_m" in a:
            txt += "\n\nملاحظة: هذه مسافة هوائية وليست مسافة مشي؛ اطلب «عبر شبكة المشي» للمسافة على الطرق."
        txt += "\n\nالمرافق من OpenStreetMap (13/12/2026)؛ حالة التشغيل غير معروفة."
        return txt
    if name == "nearest_facility":
        fs = [f for f in res.get("facilities") or [] if f.get(res.get("ranked_by")) is not None]
        if not fs:
            return status_message(name, {**s, "status": "no_reachable_facility"})
        f = fs[0]
        cat = CAT_AR.get((s.get("query") or {}).get("category"), "مرفق")
        txt = (f"أقرب {cat}: **{f.get('name_ar') or f.get('name_en')}** – "
               f"**{fmt(f.get('walk_terrain_min'))} دقيقة** مشياً مع الانحدار، و**{fmt(f.get('network_distance_m'), 0)} م** على شبكة المشي "
               f"(المسافة المستقيمة {fmt(f.get('straight_distance_m'), 0)} م).")
        if len(fs) > 1:
            txt += "\n\nيليه: " + "، ".join(f"{x.get('name_ar') or x.get('name_en')} ({fmt(x.get('walk_terrain_min'))} د)" for x in fs[1:3]) + "."
        txt += f"\n\nالترتيب حسب: {METHOD_AR.get((s.get('query') or {}).get('method'), '')}. وصول منمذج بالمشي فقط، وليس وصولاً فعلياً."
        return txt
    if name == "service_area":
        q = s.get("query") or {}
        cat = CAT_AR.get(q.get("category"), "")
        txt = (f"**{fmt(res.get('population_covered_pct'), 2)}%** من السكان ({fmt(res.get('population_covered'), 0)} من "
               f"{fmt(res.get('population_total'), 0)} نسمة، {res.get('population_area')}) يقعون ضمن "
               f"**{fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')}** من أقرب {cat}.")
        if res.get("population_unreachable"):
            txt += f" {fmt(res['population_unreachable'], 0)} نسمة غير متصلين في الشبكة المنمذجة."
        txt += "\n\nالسكان: إسقاطات PCBS 2020؛ الشبكة والمرافق: OSM 13/12/2026. التغطية السكانية ليست مساحة سكنية."
        return txt
    if name == "coverage_gaps":
        q = s.get("query") or {}
        cat = CAT_AR.get(q.get("category"), "")
        txt = (f"**{fmt(res.get('gap_population'), 0)} نسمة** (**{fmt(res.get('gap_pct'), 2)}%** من {fmt(res.get('population_total'), 0)}) "
               f"يبعدون أكثر من **{fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')}** عن أقرب {cat}، "
               f"أو لا يتصلون به في الشبكة المنمذجة.")
        top = sorted(res.get("by_locality") or [], key=lambda x: -(x.get("gap_population") or 0))[:3]
        if top:
            txt += "\n\nأكبر الفجوات: " + "، ".join(f"{x['locality']} ({fmt(x['gap_population'], 0)} نسمة، {fmt(x['gap_pct'], 1)}%)" for x in top) + "."
        txt += "\n\nهذه أعداد سكان (PCBS 2020) وليست مساحة سكنية."
        return txt
    if name == "summarize_by":
        key = res.get("ranked_by")
        rows = res.get("ranked") or []
        lab = COL_AR.get(key, key)
        txt = f"ترتيب التجمعات السبعة حسب **{lab}**:\n" + "\n".join(
            f"{r['rank']}. {r.get('locality_ar') or r['locality']}: {fmt(r.get(key), 2)}" for r in rows)
        return txt + "\n\nالسكان: PCBS 2020. عدد المرافق ليس مقياساً للطاقة الاستيعابية."
    if name == "pcbs_indicator":
        if "value" in res:
            return (f"{res.get('locality')} – {res.get('year')}: **{fmt(res['value'])}** نسمة "
                    f"({res.get('value_type', '')}؛ المصدر: الجهاز المركزي للإحصاء الفلسطيني).")
        return "نتيجة المؤشر: " + ", ".join(f"{k}: {v}" for k, v in res.items() if k != "method")
    return "اكتمل الاستدعاء."


def compare_answer(calls: list) -> str:
    lines = []
    for c in calls:
        s = c.get("structured") or {}
        u = settings_used(c)
        if s.get("status") != "ok":
            lines.append(f"- {NET_AR.get(u['network'] or (c.get('mcp_args') or {}).get('network_version'), '')}: {STATUS_AR.get(s.get('status'))}")
            continue
        r = s["results"]
        lines.append(f"- {NET_AR.get(u['network'], u['network'])}: **{fmt(r.get('population_covered_pct'), 2)}%** "
                     f"({fmt(r.get('population_covered'), 0)} نسمة) – طول الشبكة المغطاة {fmt(r.get('network_length_km'), 1)} كم")
    q = (calls[0].get("structured") or {}).get("query") or {}
    head = (f"مقارنة منطقة الخدمة ({fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} من أقرب "
            f"{CAT_AR.get(q.get('category'), '')}) بين الشبكتين:\n")
    return head + "\n".join(lines) + "\n\nيمكنك إظهار/إخفاء كل طبقة من زر الطبقات أعلى يمين الخريطة."


# ============================================================================================ map layers
def turn_layers(tool_calls: list) -> list[dict]:
    """One labelled map layer per tool call that returned GeoJSON (empty list = clear the analytical layers)."""
    layers = []
    for i, c in enumerate(tool_calls):
        s = c.get("structured") or {}
        gj = s.get("geojson")
        if not gj or not gj.get("features") or s.get("status") not in ("ok", "no_results"):
            continue
        q, u, a = s.get("query") or {}, settings_used(c), c.get("mcp_args") or {}
        net = NET_AR.get(u["network"], "")
        name = c["name"]
        if name == "nearest_facility":
            m = q.get("method")
            label = f"أقرب {CAT_AR.get(q.get('category'), '')} – {('أسرع مسار مشي مع الانحدار' if m == 'walk_terrain' else 'أقصر مسار حسب المسافة')} – {net}"
            route_kind = "fastest_terrain" if m == "walk_terrain" else "shortest_distance"
        elif name == "find_facilities":
            cats = q.get("categories") or []
            what = CAT_AR_PL[cats[0]] if len(cats) == 1 else "المرافق"
            if "radius_m" in a:
                label = (f"{what} ضمن {fmt(float(a['radius_m']), 0)} م – " +
                         ("خط مستقيم" if a.get("distance_method", "straight") == "straight" else f"شبكة المشي ({net})"))
            else:
                label = f"{what} – {q.get('area', '')}"
            route_kind = None
        elif name == "service_area":
            label = (f"منطقة خدمة {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} – {CAT_AR.get(q.get('category'), '')} – {net}"
                     + (f" – {q.get('speed_m_s')} م/ث" if q.get("unit") == "min" else ""))
            route_kind = None
        elif name == "coverage_gaps":
            label = f"سكان خارج {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} من {CAT_AR.get(q.get('category'), '')}" + (f" – {net}" if net else "")
            route_kind = None
        else:
            label, route_kind = c["name"], None
        layers.append({"label": label, "tool": name, "color": LAYER_COLORS[len(layers) % len(LAYER_COLORS)],
                       "route_kind": route_kind, "geojson": gj, "status": s.get("status")})
    return layers


def legend_entries(layers: list[dict]) -> list[tuple[str, str]]:
    """(symbol html, Arabic text) for what is actually drawn."""
    out = []
    for L in layers:
        roles = {f["properties"].get("role") for f in L["geojson"]["features"]}
        if L["tool"] == "nearest_facility" and "route" in roles:
            txt = ("أسرع مسار مشي منمذج مع الانحدار (Tobler)" if L["route_kind"] == "fastest_terrain"
                   else "أقصر مسار حسب المسافة على الشبكة")
            out.append(("<span style='color:#f47230;font-weight:bold'>━</span>", txt + " – للمرفق الأول"))
            out.append(("<span style='color:#9aa5b1;font-weight:bold'>━</span>", "مسارات المرافق التالية"))
            if any(f["properties"].get("assumed_connection") for f in L["geojson"]["features"] if f["properties"].get("role") == "route"):
                out.append(("<span style='color:#f47230'>┅</span>", "وصلة مفترضة (خط مستقيم بين الموقع/المرفق وأقرب طريق)"))
        elif L["tool"] == "service_area":
            out.append((f"<span style='color:{L['color']};font-weight:bold'>━</span>", L["label"]))
        elif L["tool"] == "coverage_gaps":
            out.append(("<span style='color:#d1495b'>●</span>", L["label"]))
        elif L["tool"] == "find_facilities":
            out.append(("<span style='color:#257de0'>┅</span>", "حدود منطقة البحث (" + L["label"] + ")"))
    return out
