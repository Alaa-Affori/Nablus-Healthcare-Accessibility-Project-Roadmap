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
AREA_AR = {"all 7 study localities": "التجمعات السبعة في منطقة الدراسة"}


def area_ar(a):
    """Arabic label for an area echoed by the tools (e.g. 'user polygon (1,409.7 dunam)' -> 'المضلع المرسوم (1,409.7 دونم)')."""
    import re
    a = a or ""
    m = re.match(r"user polygon \(([\d,.]+) dunam\)", a)
    if m:
        return f"المضلع المرسوم ({m.group(1)} دونم)"
    return AREA_AR.get(a, a)
STATUS_AR = {"ok": "نجاح", "no_results": "لا نتائج", "outside_coverage": "خارج نطاق التغطية",
             "unsnapped_location": "الموقع بعيد عن شبكة المشي", "no_reachable_facility": "غير متصل في الشبكة المنمذجة",
             "year_not_available": "السنة غير متوفرة", "document_index_missing": "الوثائق غير جاهزة بعد", "unsupported_indicator": "مؤشر غير متوفر",
             "unsupported_category": "فئة غير منمذجة", "unknown_locality": "تجمع غير معروف", "invalid_geometry": "مضلع غير صالح",
             "invalid_parameters": "مدخلات غير صالحة", "needs_input": "مطلوب مدخل إضافي", "mcp_unavailable": "خادم MCP غير متاح",
             "internal_error": "خطأ داخلي في الأداة", "unknown_facility": "مرفق غير معروف",
             "ambiguous_facility": "اسم المرفق يطابق أكثر من مرفق", "no_segment_near_click": "لا يوجد طريق قرب النقطة المنقورة",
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
    "unknown_facility": "الاسم المذكور لا يطابق أي مرفق مرسوم من هذه الفئة (OSM 13/12/2026).",
    "ambiguous_facility": "الاسم يطابق أكثر من مرفق؛ اكتب الاسم كاملاً.",
    "document_index_missing": "يجري تجهيز وثائق نابلس الآن. أعد السؤال بعد دقيقة أو دقيقتين. أسئلة الخريطة والسكان تعمل أثناء ذلك.",
    "year_not_available": "أرقام الجهاز المركزي المتوفرة لدينا للأعوام 2017–2021 فقط، ولا نقدّر أرقاماً لسنوات أخرى.",
    "rejected_ungrounded_locality": "لم يُذكر اسم المكان بوضوح في السؤال. اكتب اسم التجمع، مثل: نابلس أو مخيم بلاطة أو زواتا.",
    "no_segment_near_click": "انقر مباشرة على طريق أو ممر مشي في الخريطة (ضمن 30 م).",
}
SCEN_AR = {"rerouted": "يوجد مسار بديل", "unaffected": "الإغلاق لا يؤثر على المسار الأصلي",
           "no_alternative": "لا يوجد مسار بديل في الشبكة المنمذجة", "origin_cannot_connect": "الموقع لا يتصل بالشبكة في هذا السيناريو",
           "destination_cannot_connect": "المستشفى لا يتصل بالشبكة في هذا السيناريو"}
COL_AR = {
    "rank": "الترتيب", "name_ar": "الاسم", "name_en": "الاسم بالإنجليزية", "category": "الفئة",
    "straight_distance_m": "مسافة مستقيمة (م)", "network_distance_m": "مسافة الشبكة (م)",
    "walk_constant_min": "مشي بسرعة ثابتة (د)", "walk_terrain_min": "مشي مع الانحدار (د)",
    "network_status": "الاتصال", "operator": "الجهة المشغلة", "locality": "التجمع", "locality_ar": "التجمع",
    "loccode": "رمز التجمع", "pcbs_population_2020": "السكان 2020 (PCBS)", "population": "السكان 2020 (PCBS)",
    "facility_count": "عدد المرافق", "facilities_per_10k": "مرافق لكل 10,000 نسمة",
    "pct_population_within": "% من السكان ضمن الحد", "gap_population": "السكان خارج الحد (نسمة)", "gap_pct": "% خارج الحد",
    "median_value": "الوسيط", "gap_populated_cell_area_dunam": "مساحة خلايا السكان خارج الحد (دونم)",
    "route_length_m": "طول المسار المرسوم (م)", "route_distance_m": "مسافة المسار (م)", "is_new": "جديد؟",
    "difference_m": "الفرق: مشي − مستقيم (م)", "detour_ratio": "نسبة الالتفاف",
}
VAL_AR = {"network_status": {"reachable": "متصل", "unreachable_in_modeled_network": "غير متصل في الشبكة المنمذجة",
                             "facility_not_snapped": "المرفق بعيد عن الشبكة", "location_unsnapped": "الموقع بعيد عن الشبكة"},
          "category": CAT_AR, "is_new": {True: "🆕 أُضيفت", False: ""},
          "operator": {"unknown (not tagged in OSM)": "غير معروفة (غير مسجّلة في OSM)"},
          "name_ar": {"(no Arabic name in OSM)": "(لا يوجد اسم عربي في OSM)"}}
COLUMNS = {
    "nearest_facility": ["rank", "name_ar", "network_distance_m", "walk_terrain_min", "walk_constant_min", "straight_distance_m", "network_status"],
    "find_facilities": ["is_new", "name_ar", "category", "network_distance_m", "straight_distance_m", "operator"],
    "reachable_facilities": ["rank", "name_ar", "category", "walk_terrain_min", "walk_constant_min", "route_distance_m", "network_distance_m"],
    "compare_straight_network": ["name_ar", "straight_distance_m", "network_distance_m", "difference_m", "detour_ratio", "walk_terrain_min", "network_status"],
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
        rows = [{**r, "name_ar": _nm(r)} for r in rows]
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
    if name in ("compare_routes", "closure_reroute", "compare_straight_network"):
        u = settings_used(call)
        q = (call.get("structured") or {}).get("query") or {}
        lab = {"compare_routes": "أقصر مسار (مسافة) مقابل أسرع مسار (زمن مع الانحدار)",
               "closure_reroute": f"المسار حسب {METHOD_AR.get(q.get('method'), '')} – إغلاق افتراضي",
               "compare_straight_network": "مسافة بخط مستقيم مقابل مسافة على شبكة المشي"}[name]
        return f"⚙️ الطريقة: **{lab}** · الشبكة: **{NET_AR.get(u['network'], u['network'])}** · سرعة المشي: **{q.get('speed_m_s')} م/ث**"
    if name not in ("find_facilities", "nearest_facility", "service_area", "coverage_gaps", "summarize_by", "reachable_facilities"):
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
    return head + (f" – {msg}" if msg else "") + (f"\n\nتفاصيل الأداة: {err}" if err and st not in ("needs_input", "year_not_available", "rejected_ungrounded_locality", "document_index_missing") else
                                                  (f" {err}" if err and st == "needs_input" else ""))


def _where(a: dict) -> str:
    if a.get("polygon"):
        return "داخل المضلع المرسوم"
    if a.get("locality"):
        return f"داخل {a['locality']}"
    return "من الموقع المحدد"


def _nm(f: dict) -> str:
    n = f.get("name_ar") or ""
    if (not n or n.startswith("(")) and f.get("name_en") and not str(f.get("name_en")).startswith("("):
        return f.get("name_en")
    return "(لا يوجد اسم في OSM)" if (not n or n.startswith("(")) else n


def answer_for(name: str, s: dict, a: dict, intent: str | None = None) -> str:
    """Arabic answer built only from the tool result `s` and the arguments `a` that were sent."""
    st = s.get("status")
    res = s.get("results") or {}
    q = s.get("query") or {}
    if st not in ("ok",) and not (name in ("find_facilities", "reachable_facilities") and st == "no_results"):
        return status_message(name, s)
    if name == "reachable_facilities":
        cats = res.get("count_by_category") or {}
        unit = UNIT_AR.get(q.get("unit"), "")
        txt = (f"من الموقع المحدد يمكن الوصول مشياً خلال **{fmt(q.get('threshold'))} {unit}** إلى **{res.get('count_total', 0)}** مرفقاً"
               + (" (" + "، ".join(f"{CAT_AR_PL[c]}: {v}" for c, v in cats.items()) + ")" if cats else "") + ".")
        fs = res.get("facilities") or []
        if fs:
            txt += "\n\n" + "\n".join(f"{f['rank']}. {_nm(f)} ({CAT_AR.get(f['category'], '')}) – {fmt(f.get('walk_terrain_min'))} د مع الانحدار، "
                                       f"{fmt(f.get('route_distance_m'), 0)} م على المسار" for f in fs[:12])
            if len(fs) > 12:
                txt += f"\n… و{len(fs) - 12} مرفقاً آخر في الجدول."
            n_r = len(res.get("routes_drawn") or [])
            txt += (f"\n\nرُسمت مسارات {n_r} من {len(fs)} مرفقاً على الخريطة لتجنّب الازدحام؛ اختر أي مرفق من القائمة تحت النتيجة لعرض مساره.")
        txt += "\n\nالمرافق من OSM (13/12/2026)؛ حالة التشغيل غير معروفة. وصول منمذج بالمشي فقط."
        return txt
    if name == "route_to_facility":
        d, r = res.get("destination") or {}, res.get("route") or {}
        txt = (f"🚶 إلى **{_nm(d)}** ({CAT_AR.get(d.get('category'), '')}): مسافة المشي على الشبكة **{fmt(r.get('distance_m'), 0)} م**، "
               f"والزمن التقديري **{fmt(r.get('walk_terrain_min'))} دقيقة** مع الانحدار "
               f"({fmt(r.get('walk_constant_min'))} دقيقة بسرعة ثابتة {fmt(q.get('speed_m_s'), 2)} م/ث). "
               f"المسافة المستقيمة {fmt(d.get('straight_distance_m'), 0)} م.")
        txt += ("\n\nالمسار المرسوم هو أسرع مسار مشي مع الانحدار" if r.get("criterion") == "fastest_terrain" else "\n\nالمسار المرسوم هو أقصر مسار حسب المسافة")
        txt += "؛ الخطوط المتقطعة وصلات مفترضة بين الموقع/المرفق وأقرب طريق. وصول منمذج بالمشي فقط؛ حالة تشغيل المرفق غير معروفة (OSM 13/12/2026)."
        return txt
    if name == "compare_routes":
        d = res.get("destination") or {}
        rs = {r["criterion"]: r for r in res.get("routes") or []}
        sh, fa = rs.get("shortest_distance", {}), rs.get("fastest_terrain", {})
        txt = f"المقصد: **{_nm(d)}**" + (" (أقرب مستشفى بزمن المشي مع الانحدار، لأنه لم يُذكر مستشفى)" if "nearest" in str(res.get("destination_rule")) else "") + ".\n\n"
        txt += (f"- **أقصر مسار (حسب المسافة):** {fmt(sh.get('distance_m'), 0)} م – {fmt(sh.get('walk_terrain_min'))} د مع الانحدار "
                f"({fmt(sh.get('walk_constant_min'))} د بسرعة ثابتة)\n"
                f"- **أسرع مسار (زمن مع الانحدار):** {fmt(fa.get('distance_m'), 0)} م – {fmt(fa.get('walk_terrain_min'))} د مع الانحدار "
                f"({fmt(fa.get('walk_constant_min'))} د بسرعة ثابتة)")
        if res.get("same_path"):
            txt += "\n\n✅ **المعياران يختاران المسار نفسه** من هذا الموقع إلى هذا المستشفى."
        else:
            dif = res.get("difference") or {}
            txt += (f"\n\nالمساران مختلفان: الأسرع أطول بـ {fmt(dif.get('distance_m_fastest_minus_shortest'), 0)} م لكنه يوفّر "
                    f"{fmt(dif.get('terrain_min_shortest_minus_fastest'), 2)} دقيقة بتجنّب الانحدار.")
        txt += "\n\nالزمنان محسوبان بنموذج واحد على مسار كل طريق نفسه. وصول منمذج بالمشي فقط."
        return txt
    if name == "closure_reroute":
        d, o, al, ch = res.get("destination") or {}, res.get("original") or {}, res.get("alternative"), res.get("change")
        cs = res.get("closed_segment") or {}
        txt = (f"🚧 **إغلاق افتراضي** لمقطع ({fmt(cs.get('length_m'), 0)} م، نوع OSM: {cs.get('highway')}) – محاكاة فقط، لا يغيّر الشبكة.\n\n"
               f"المسار الأصلي إلى **{_nm(d)}**: {fmt(o.get('distance_m'), 0)} م – {fmt(o.get('walk_terrain_min'))} د مع الانحدار.")
        sc = res.get("scenario_status")
        if sc == "rerouted" and al:
            txt += (f"\n\nالمسار البديل: {fmt(al.get('distance_m'), 0)} م – {fmt(al.get('walk_terrain_min'))} د.\n"
                    f"**التغيير: {'+' if ch['walk_terrain_min'] >= 0 else ''}{fmt(ch['walk_terrain_min'], 2)} دقيقة، "
                    f"{'+' if ch['distance_m'] >= 0 else ''}{fmt(ch['distance_m'], 0)} م.**")
        elif sc == "unaffected":
            txt += "\n\nالمسار الأصلي **لا يمر بالمقطع المغلق**، لذا لا يتغير المسار ولا الزمن (التغيير 0 دقيقة)."
        else:
            txt += f"\n\n⚠️ **{SCEN_AR.get(sc, sc)}.** " + {"no_alternative": "لا يوجد في الشبكة المنمذجة طريق مشي آخر إلى المستشفى نفسه يتجنب هذا المقطع.",
                                                          "origin_cannot_connect": "الموقع يتصل بالشبكة عبر المقطع المغلق فقط، ولا يوجد طريق آخر قريب بما يكفي.",
                                                          "destination_cannot_connect": "المستشفى يتصل بالشبكة عبر المقطع المغلق نفسه."}.get(sc, "")
        return txt + "\n\nالشبكة: OSM 13/12/2026. الإغلاق افتراضي وليس إغلاقاً حقيقياً مُبلغاً عنه."
    if name == "compare_straight_network":
        bs, bn = res.get("nearest_by_straight") or {}, res.get("nearest_by_network") or {}
        cat = CAT_AR.get(q.get("category"), "مرفق")
        if intent == "nearest_connected":
            txt = (f"أقرب {cat} جغرافياً (خط مستقيم): **{_nm(bs)}** – {fmt(bs.get('straight_distance_m'), 0)} م؛ "
                   + ("**متصل** بالموقع في شبكة المشي المنمذجة." if res.get("straight_nearest_connected") else
                      "**غير متصل** بهذا الموقع في شبكة المشي المنمذجة."))
            txt += (f"\n\nأقرب {cat} يمكن الوصول إليه عبر الشبكة: **{_nm(bn)}** – {fmt(bn.get('network_distance_m'), 0)} م مشياً "
                    f"(نحو {fmt(bn.get('walk_terrain_min'))} د مع الانحدار).")
            if res.get("same_facility"):
                txt += " وهو نفسه الأقرب جغرافياً."
        else:
            txt = (f"الأقرب بخط مستقيم: **{_nm(bs)}** ({fmt(bs.get('straight_distance_m'), 0)} م مستقيم / "
                   f"{fmt(bs.get('network_distance_m'), 0)} م مشياً).\n"
                   f"الأقرب عبر شبكة المشي: **{_nm(bn)}** ({fmt(bn.get('straight_distance_m'), 0)} م مستقيم / "
                   f"{fmt(bn.get('network_distance_m'), 0)} م مشياً).")
            txt += ("\n\n✅ **نعم، هو المستشفى نفسه.**" if res.get("same_facility") else "\n\n❌ **لا، الأقرب جغرافياً ليس الأقرب مشياً.**")
            ref = bn or bs
            if ref.get("difference_m") is not None:
                txt += (f" الفرق للمقصد نفسه ({_nm(ref)}): {fmt(ref['network_distance_m'], 0)} − {fmt(ref['straight_distance_m'], 0)} = "
                        f"**{fmt(ref['difference_m'], 0)} م** (نسبة الالتفاف {fmt(ref.get('detour_ratio'), 2)}).")
            txt += "\n\nالجدول يعرض المسافتين لكل مستشفى على حدة."
        return txt + "\n\nالمسافة المستقيمة لا تتبع الطرق؛ مسافة المشي على شبكة OSM (13/12/2026)."
    if name == "find_facilities":
        cats = res.get("count_by_category") or {}
        n = res.get("count_total", 0)
        label = CAT_AR_PL[next(iter(cats))] if len(cats) == 1 else "المرافق الصحية"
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
            unit = "م مشياً" if key == "network_distance_m" else "م مستقيم"
            txt += "\n\n" + "\n".join(f"{i}. {_nm(f)} – {fmt(f.get(key), 0)} {unit}" + (" 🆕" if f.get("is_new") else "")
                                       for i, f in enumerate(fs[:25], 1))
            if len(fs) > 25:
                txt += f"\n… و{len(fs) - 25} أخرى في الجدول."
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
        txt = (f"أقرب {cat}: **{_nm(f)}** – "
               f"**{fmt(f.get('walk_terrain_min'))} دقيقة** مشياً مع الانحدار، و**{fmt(f.get('network_distance_m'), 0)} م** على شبكة المشي "
               f"(المسافة المستقيمة {fmt(f.get('straight_distance_m'), 0)} م).")
        if f.get("route_length_m") is not None:
            txt += f" طول المسار المرسوم: {fmt(f['route_length_m'], 0)} م."
        if len(fs) > 1:
            txt += "\n\nالترتيب:\n" + "\n".join(f"{x['rank']}. {_nm(x)} – {fmt(x.get('walk_terrain_min'))} د مع الانحدار، "
                                                 f"{fmt(x.get('network_distance_m'), 0)} م مشياً" for x in fs)
        txt += f"\n\nالترتيب حسب: {METHOD_AR.get((s.get('query') or {}).get('method'), '')}. وصول منمذج بالمشي فقط، وليس وصولاً فعلياً."
        return txt
    if name == "service_area":
        q = s.get("query") or {}
        cat = CAT_AR.get(q.get("category"), "")
        txt = (f"أجزاء شبكة المشي التي يمكن منها الوصول إلى أقرب {cat} خلال {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')}: "
               f"**{fmt(res.get('network_length_km'), 1)} كم** من الطرق (مرسومة على الخريطة).\n\n"
               f"**{fmt(res.get('population_covered_pct'), 2)}%** من السكان ({fmt(res.get('population_covered'), 0)} من "
               f"{fmt(res.get('population_total'), 0)} نسمة، {area_ar(res.get('population_area'))}) يقعون ضمن "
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
            vt = {"projection (PCBS mid-year, based on 2017 census)": "إسقاط منتصف العام من الجهاز المركزي، مبني على تعداد 2017",
                  "ESTIMATE (not published by PCBS)": "تقدير (غير منشور من الجهاز المركزي)",
                  "derived from PCBS projections": "محسوب من إسقاطات الجهاز المركزي"}.get(res.get("value_type"), res.get("value_type", ""))
            ar = {"Nablus": "نابلس", "Balata Camp": "مخيم بلاطة", "A’skar Camp (al Qadeem)": "مخيم عسكر (القديم)",
                  "A’skar Camp (al Jadeed)": "مخيم عسكر (الجديد)", "'Ein Beit el Ma Camp": "مخيم عين بيت الماء", "Zawata": "زواتا",
                  "Beit Wazan": "بيت وزن"}.get(str(res.get("locality")))
            place = res.get("locality_ar") or ar or res.get("locality")
            if a.get("indicator") == "population_growth_pct":
                return (f"{place} – النمو السكاني بين {a.get('year_from')} و{a.get('year_to')}: **{fmt(res['value'], 2)}%** "
                        f"({vt}؛ المصدر: الجهاز المركزي للإحصاء الفلسطيني).")
            return (f"{place} – {res.get('year')}: **{fmt(res['value'])}** نسمة "
                    f"({vt}؛ المصدر: الجهاز المركزي للإحصاء الفلسطيني).")
        return "نتيجة المؤشر: " + ", ".join(f"{k}: {v}" for k, v in res.items() if k != "method")
    return "اكتمل الاستدعاء."


def followup_answer(prev: dict, call: dict, diff: dict, sidebar_network: str | None = None) -> str:
    a = call.get("mcp_args") or {}
    meth = "على شبكة المشي" if a.get("distance_method") == "network_distance" else "بخط مستقيم"
    txt = (f"🔁 أُعيد البحث نفسه (الموقع نفسه، الفئة نفسها، {meth}، {NET_AR.get(a.get('network_version'), '')}) بعد تغيير نصف القطر فقط: "
           f"{fmt(float(diff['previous_radius_m']), 0)} م ← **{fmt(float(a['radius_m']), 0)} م** "
           f"({diff['previous_count']} ← **{diff['count']}**).")
    if diff["added"]:
        key = "network_distance_m" if a.get("distance_method") == "network_distance" else "straight_distance_m"
        txt += f"\n\n🆕 **أُضيفت {len(diff['added'])}:** " + "، ".join(f"{_nm(f)} ({fmt(f.get(key), 0)} م)" for f in diff["added"]) + "."
    else:
        txt += "\n\nلم تُضف مرافق جديدة."
    if diff["removed"]:
        txt += f"\n\nخرجت {len(diff['removed'])}: " + "، ".join(_nm(f) for f in diff["removed"]) + "."
    if sidebar_network and a.get("distance_method") == "network_distance" and sidebar_network != a.get("network_version"):
        txt += f"\n\nملاحظة: بقيت {NET_AR.get(a.get('network_version'))} كما في البحث السابق للمقارنة، رغم أن الشريط الجانبي على {NET_AR.get(sidebar_network)}."
    return txt


def compare_nearest_answer(calls: list, intent: str) -> str:
    """Two nearest_facility results that differ in ONE factor (network or speed); origin and other settings fixed."""
    rows = []
    for c in calls:
        s = c.get("structured") or {}
        q = s.get("query") or {}
        u = settings_used(c)
        lab = NET_AR.get(u["network"], u["network"]) if intent == "compare_nearest_networks" else f"{q.get('speed_m_s')} م/ث"
        fs = [f for f in (s.get("results") or {}).get("facilities") or [] if f.get("walk_terrain_min") is not None]
        rows.append((lab, s.get("status"), fs[0] if fs else None, u, q))
    cat = CAT_AR.get(rows[0][4].get("category"), "مرفق")
    head = (f"أقرب {cat} من الموقع نفسه – " + ("مقارنة الشبكتين (السرعة {} م/ث، زمن مع الانحدار):".format(rows[0][4].get("speed_m_s"))
                                               if intent == "compare_nearest_networks" else
                                               f"مقارنة سرعتي المشي ({NET_AR.get(rows[0][3]['network'], '')}، زمن مع الانحدار):"))
    lines = []
    for lab, stt, f, u, q in rows:
        if f is None:
            lines.append(f"- **{lab}:** {STATUS_AR.get(stt, stt) if stt != 'ok' else 'غير متصل في الشبكة المنمذجة'}")
        else:
            lines.append(f"- **{lab}:** {_nm(f)} – {fmt(f.get('network_distance_m'), 0)} م – **{fmt(f.get('walk_terrain_min'))} د**")
    txt = head + "\n" + "\n".join(lines)
    f1, f2 = rows[0][2], rows[1][2]
    if f1 and f2:
        same = f1["fac_id"] == f2["fac_id"]
        dt = f2["walk_terrain_min"] - f1["walk_terrain_min"]
        if intent == "compare_nearest_networks":
            txt += ("\n\n✅ **المرفق الأقرب لا يتغير** بين الشبكتين." if same else "\n\n❗ **المرفق الأقرب يتغير** بين الشبكتين.")
            txt += f" الفرق: {fmt(f2['network_distance_m'] - f1['network_distance_m'], 0)} م، {fmt(dt, 2)} دقيقة (الشاملة − الصارمة)."
        else:
            txt += (f"\n\nبالسرعة الأبطأ يزيد الزمن بـ **{fmt(dt, 2)} دقيقة** ({fmt(100 * dt / f1['walk_terrain_min'], 0)}%). "
                    + ("المرفق والمسار نفسهما لأن الزمن يتناسب عكسياً مع السرعة." if same else "تغيّر المرفق الأقرب."))
    return txt + "\n\nكل طبقة على الخريطة يمكن إظهارها/إخفاؤها من زر الطبقات."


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
                label = f"{what} – {area_ar(q.get('area', ''))}"
            route_kind = None
        elif name == "service_area":
            label = (f"منطقة خدمة {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} – {CAT_AR.get(q.get('category'), '')} – {net}"
                     + (f" – {q.get('speed_m_s')} م/ث" if q.get("unit") == "min" else ""))
            route_kind = None
        elif name == "coverage_gaps":
            label = f"سكان خارج {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} من {CAT_AR.get(q.get('category'), '')}" + (f" – {net}" if net else "")
            route_kind = None
        elif name in SPLIT_LABELS:
            groups = {}
            for f in gj["features"]:
                groups.setdefault(f["properties"].get("layer") or "_base", []).append(f)
            base = groups.pop("_base", [])
            for key, feats in groups.items():
                lab = SPLIT_LABELS[name].get(key, key)
                if name == "closure_reroute" and key != "closed_segment":
                    lab += f" – {net}"
                layers.append({"label": lab, "tool": name, "layer": key, "color": SPLIT_COLORS.get(key, "#5b6b7c"), "route_kind": key,
                               "geojson": {"type": "FeatureCollection", "features": (base if not layers or layers[-1]["tool"] != name else []) + feats},
                               "status": s.get("status")})
            continue
        elif name == "route_to_facility":
            d = (s.get("results") or {}).get("destination") or {}
            label = f"مسار المشي إلى {_nm(d)} – {net}"
            route_kind = "fastest_terrain" if q.get("method") == "walk_terrain" else "shortest_distance"
        elif name == "resolve_location":
            r = s.get("results") or {}
            pl = next(((x or {}).get("place") for x in (r.get("target"), r.get("destination"), r.get("origin"), r.get("resolution"))
                       if (x or {}).get("status") == "resolved"), None)
            label = "📍 " + ((pl or {}).get("name_ar") or (pl or {}).get("name_en") or "الموقع المحدد بالاسم")
            route_kind = None
        elif name == "reachable_facilities":
            label = (f"مرافق يمكن الوصول إليها خلال {fmt(q.get('threshold'))} {UNIT_AR.get(q.get('unit'), '')} – {net} – {q.get('speed_m_s')} م/ث")
            route_kind = "fastest_terrain" if q.get("method") == "walk_terrain" else "shortest_distance"
        else:
            label, route_kind = c["name"], None
        if name == "nearest_facility" and len(tool_calls) > 1:
            label += f" – {q.get('speed_m_s')} م/ث"
        layers.append({"label": label, "tool": name, "color": LAYER_COLORS[len(layers) % len(LAYER_COLORS)],
                       "route_kind": route_kind, "geojson": gj, "status": s.get("status")})
    return layers


SPLIT_LABELS = {"compare_routes": {"shortest": "أقصر مسار (حسب المسافة)", "fastest": "أسرع مسار (زمن مع الانحدار)"},
                "closure_reroute": {"closed_segment": "🚧 المقطع المغلق (افتراضي)", "original": "المسار الأصلي", "alternative": "المسار البديل"},
                "compare_straight_network": {"network": "المسار على شبكة المشي", "straight": "الخط المستقيم (مسافة جوية)"}}
SPLIT_COLORS = {"shortest": "#257de0", "fastest": "#f47230", "closed_segment": "#d1495b", "original": "#5b6b7c",
                "alternative": "#00a37a", "network": "#f47230", "straight": "#1d2b3a"}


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
        elif L["tool"] in SPLIT_LABELS:
            sym = {"closed_segment": "✖━✖", "straight": "┈┈"}.get(L.get("layer"), "━")
            out.append((f"<span style='color:{L['color']};font-weight:bold'>{sym}</span>", L["label"]))
        elif L["tool"] == "reachable_facilities":
            out.append(("<span style='color:#f47230;font-weight:bold'>━</span>", "مسارات المشي إلى المرافق المعروضة"))
        elif L["tool"] == "find_facilities":
            out.append(("<span style='color:#257de0'>┅</span>", "حدود منطقة البحث (" + L["label"] + ")"))
    return out
