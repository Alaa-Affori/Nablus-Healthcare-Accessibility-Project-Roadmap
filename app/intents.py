"""
Deterministic Arabic intent parser (no language model, no GIS computation).

It reads an Arabic question and the current map/session state and returns either
  - a complete tool plan (tool name + compact arguments) for common, unambiguous questions,
  - a clarification request when a required input (location, facility type, distance...) is missing, or
  - None, when the question should go to the language model.

Used by the fast path of the chat (clear questions skip LLM tool selection), by the rule-based fallback when
Ollama is unavailable, and by the regression tests.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
# Website scope: walking access to three facility types (the MCP engine also holds dentists, not offered by the site).
SITE_CATS = ["hospital", "primary_care", "pharmacy"]
CAT_AR = {"hospital": "مستشفى", "primary_care": "رعاية أولية/عيادة", "pharmacy": "صيدلية"}
CAT_AR_PL = {"hospital": "المستشفيات", "primary_care": "مرافق الرعاية الأولية", "pharmacy": "الصيدليات"}
OUT_OF_SCOPE_MSG = ("هذا الموقع مخصص لمسارات المشي والوصول مشياً إلى ثلاثة أنواع من المرافق في نابلس فقط: المستشفيات، "
                    "ومرافق الرعاية الأولية/العيادات، والصيدليات. لا تتوفر فيه وثائق أو تقارير أو بيانات عن خدمات أخرى "
                    "(مثل الأسنان أو غسيل الكلى أو عدد الأسرّة). جرّب مثلاً: «ما أقرب مستشفى إلى النقطة التي اخترتها؟»")
OUT_OF_SCOPE_WORDS = ("وثيق", "تقرير", "التقرير", "استراتيج", "وزاره الصحه", "سياسه", "الخطه الوطنيه", "اسنان", "غسيل",
                      "كلي", "الاسره", "اسره", "سرير", "طوارئ", "اسعاف", "مختبر", "اشعه")

# Places usable as a query POINT (Nablus city is excluded on purpose: it is a whole city, not a location).
PLACES = {
    "Balata Camp": ["مخيم بلاطه", "بلاطه", "balata"],
    "'Askar Camp (al Jadeed)": ["عسكر الجديد", "askar al jadeed", "askar jadeed"],
    "'Askar Camp (al Qadeem)": ["عسكر القديم", "askar al qadeem", "askar qadeem"],
    "'Ein Beit el Ma Camp": ["عين بيت الماء", "عين بيت الما", "ein beit el ma"],
    "Zawata": ["زواتا", "zawata"],
    "Beit Wazan": ["بيت وزن", "beit wazan"],
}
LOCALITIES = {"Nablus": ["مدينه نابلس", "نابلس", "nablus"], **PLACES}

M_WORDS = {"متر", "مترا", "امتار", "م", "m", "meter", "meters", "metres"}
KM_WORDS = {"كم", "كيلومتر", "كيلومترات", "كيلو", "km"}
MIN_WORDS = {"دقيقه", "دقائق", "دقيقتين", "د", "min", "mins", "minutes"}


def norm(s: str) -> str:
    """Arabic normalisation: digits, diacritics, tatweel, alef/ta-marbuta/ya forms, lower case."""
    s = str(s or "").translate(AR_DIGITS)
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)          # 1,000 -> 1000
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)                   # 1,5 -> 1.5
    s = re.sub("[ً-ْـ]", "", s)              # tashkeel + tatweel
    s = re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")
    return s.lower()


def tokens(q: str) -> list[str]:
    """Numbers and words as separate tokens ('لـ800' -> ['ل', '800'])."""
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", q)


def _isnum(t: str) -> bool:
    return bool(re.fullmatch(r"\d+(?:\.\d+)?", t))


def parse_distance_m(q: str) -> float | None:
    """First distance in the question, in metres ('500 متر', '1.5 كم', '2 كيلو متر', 'نصف كيلومتر')."""
    t = tokens(q)
    for i, w in enumerate(t[:-1]):
        if _isnum(w):
            u = t[i + 1]
            if u in KM_WORDS:
                return float(w) * 1000
            if u in M_WORDS:
                return float(w)
    if re.search(r"نصف\s*(كيلو|كم)", q):
        return 500.0
    if re.search(r"(كيلومتر|كيلو)\s*واحد", q):
        return 1000.0
    return None


def parse_minutes(q: str) -> float | None:
    t = tokens(q)
    for i, w in enumerate(t[:-1]):
        if _isnum(w) and t[i + 1] in MIN_WORDS:
            return float(w)
    if "ربع ساعه" in q:
        return 15.0
    if "نصف ساعه" in q:
        return 30.0
    if re.search(r"(^|\s)ساعه(\s|$|؟)", q):
        return 60.0
    return None


def is_how_many(q: str) -> bool:
    """'كم' meaning 'how many' (not the unit 'km' after a number), or 'عدد'."""
    if re.search(r"(^|\s)(عدد|اعداد)\s", q) and "عدد السكان" not in q and "سكان" not in q:
        return True
    t = tokens(q)
    return any(w == "كم" and (i == 0 or not _isnum(t[i - 1])) and i + 1 < len(t) and not _isnum(t[i + 1])
               for i, w in enumerate(t))


def parse_category(q: str):
    """Returns (category, all_categories_flag)."""
    if "مستشف" in q:
        return "hospital", False
    if "صيدل" in q:
        return "pharmacy", False
    if any(w in q for w in ("عياد", "مركز صحي", "مراكز صحيه", "رعايه اوليه", "رعايه صحيه اوليه", "الرعايه الاوليه")):
        return "primary_care", False
    if any(w in q for w in ("مرفق", "مرافق", "منشا", "خدمات صحيه")):
        return None, True
    return None, False


def parse_distance_method(q: str) -> str | None:
    if any(w in q for w in ("خط مستقيم", "هوائي", "خط النظر", "مباشره بخط")):
        return "straight"
    if any(w in q for w in ("شبكه", "عبر الطرق", "عبر الطريق", "مشيا", "سيرا", "بالمشي", "على الطرق", "طرق المشي")):
        return "network_distance"
    return None


def parse_coordinates(q: str):
    """Returns ({'lon','lat'}, None), (None, 'invalid message') or (None, None) when no coordinates are given."""
    nums = [float(x) for x in re.findall(r"-?\d+\.\d+", q)]
    if len(nums) < 2:
        return None, None
    a, b = nums[0], nums[1]
    lon = lat = None
    m_lon = re.search(r"(خط الطول|طول|lon|longitude)\s*[:=]?\s*(-?\d+\.\d+)", q)
    m_lat = re.search(r"(دائره العرض|خط العرض|عرض|lat|latitude)\s*[:=]?\s*(-?\d+\.\d+)", q)
    if m_lon and m_lat:
        lon, lat = float(m_lon.group(2)), float(m_lat.group(2))
    elif 34 <= a <= 36.5 and 31 <= b <= 33.5:
        lon, lat = a, b
    elif 34 <= b <= 36.5 and 31 <= a <= 33.5:
        lon, lat = b, a
    else:
        lon, lat = a, b
    return validate_lonlat(lon, lat)


def validate_lonlat(lon, lat):
    try:
        lon, lat = float(lon), float(lat)
    except (TypeError, ValueError):
        return None, "الإحداثيات غير صالحة: يجب إدخال أرقام عشرية (مثال: خط الطول 35.2568، دائرة العرض 32.2205)."
    if not (-180 <= lon <= 180) or not (-90 <= lat <= 90):
        return None, (f"الإحداثيات غير صالحة: خط الطول يجب أن يكون بين ‎-180‎ و180 ودائرة العرض بين ‎-90‎ و90 "
                      f"(أُدخل: {lon}، {lat}).")
    return {"lon": round(lon, 6), "lat": round(lat, 6)}, None


def find_place(q: str, places=PLACES) -> str | None:
    for en, keys in places.items():
        if any(k in q for k in keys):
            return en
    return None


SELECTED_WORDS = ("هذا الموقع", "هذه النقطه", "النقطه", "الموقع المحدد", "الموقع المختار", "موقعي", "هنا", "المكان المحدد",
                  "هذا المكان", "المختاره", "اخترتها", "حددتها")
POLYGON_WORDS = ("المضلع", "المنطقه المرسومه", "المنطقه التي رسمتها", "رسمتها", "المساحه المرسومه", "داخل المنطقه المحدده")
CHANGE_WORDS = ("غير", "غيرها", "غيره", "اجعل", "اجعلها", "بدل", "عدل", "عدلها", "ماذا عن", "وماذا عن", "جرب", "خليها",
                "زد", "زدها", "قلل", "وسع", "كبر", "صغر", "بدلا", "بدلها", "بدله")
RANK_WORDS = ("رتب", "ترتيب", "اي التجمعات", "اي تجمع", "ايها", "قارن بين التجمعات", "حسب التجمع", "لكل تجمع", "التجمعات الاقل",
              "التجمعات الاكثر", "اسوا تجمع", "افضل تجمع")
GAP_WORDS = ("يبعدون اكثر", "اكثر من", "خارج", "فجوه", "فجوات", "غير مخدوم", "محروم", "لا يصلون", "يحتاجون اكثر")
SA_WORDS = ("منطقه الخدمه", "مناطق الخدمه", "منطقه خدمه", "تبعد اقل", "خلال", "ضمن", "نسبه السكان", "يمكنهم الوصول", "تغطيه",
            "اظهر المناطق", "المناطق التي")


@dataclass
class Plan:
    kind: str                         # "tool", "tools", "clarify"
    intent: str
    calls: list = field(default_factory=list)   # [(tool, compact_args, layer_label)]
    message: str = ""                 # clarification text (Arabic)
    full_args: dict | None = None     # follow-ups: complete MCP args reused from the stored search


def _location(q: str, st, allow_polygon=False):
    """Resolve the location of a point-based question. Returns (compact_location_args, clarify_message|None)."""
    coords, bad = parse_coordinates(q)
    if bad:
        return None, bad
    if coords:
        return {"from": "coordinates", "lon": coords["lon"], "lat": coords["lat"]}, None
    if allow_polygon and any(w in q for w in POLYGON_WORDS):
        if not getattr(st, "polygon", None):
            return None, "لا يوجد مضلع مرسوم على الخريطة. ارسم مضلعاً بأداة الرسم (يسار الخريطة) ثم أعد السؤال."
        return {"from": "drawn_polygon"}, None
    place = find_place(q)
    if place:
        return {"from": "place", "place": place}, None
    if getattr(st, "point", None):
        return {"from": "selected_point"}, None
    return None, ("لم يتم تحديد موقع. انقر على الخريطة لاختيار نقطة، أو اضغط «استخدم موقعي»، أو أدخل الإحداثيات يدوياً "
                  "(خط الطول ودائرة العرض)، ثم أعد السؤال.")


def plan(question: str, st) -> Plan | None:
    """Deterministic plan for a clear question, a clarification, or None (-> language model)."""
    q = norm(question)
    cat, all_cats = parse_category(q)
    dist = parse_distance_m(q)
    mins = parse_minutes(q)
    dmethod = parse_distance_method(q)
    has_change = any(re.search(rf"(^|\s|و){w}", q) for w in CHANGE_WORDS)
    how_many = is_how_many(q)
    nearest = "اقرب" in q
    ranking = any(w in q for w in RANK_WORDS) or ("لكل" in q and "10" in q)
    gaps = any(w in q for w in GAP_WORDS) and ("سكان" in q or "نسمه" in q or "اشخاص" in q)
    comparison = ("صارم" in q and "شامل" in q) or ("قارن" in q and "شبك" in q)
    toks = set(tokens(q))
    if any((w in q) if " " in w else any(t == w or t.endswith(w) and len(w) > 3 for t in toks) for w in OUT_OF_SCOPE_WORDS):
        return Plan("clarify", "out_of_scope", message=OUT_OF_SCOPE_MSG)
    if any(w in q for w in ("سياره", "قياده", "بالسياره", "مواصلات", "باص")):
        return None                                         # driving/transport -> LLM explains it is not modelled

    # ---------------------------------------------------------------- follow-up: change the radius only
    if dist is not None and has_change and not nearest and not mins and not gaps and "سكان" not in q and (cat is None or not how_many):
        last = getattr(st, "last_radius_search", None)
        if not last:
            return Plan("clarify", "followup_radius", message="لا يوجد بحث سابق ضمن نصف قطر لتعديله. اسأل أولاً مثلاً: "
                        "«كم صيدلية ضمن 500 متر من هذا الموقع؟»")
        full = dict(last["mcp_args"])
        full["radius_m"] = float(dist)
        if dmethod:                                         # only if the user explicitly asks for another method
            full["distance_method"] = dmethod
        return Plan("tool", "followup_radius", calls=[("find_facilities", {"_full": True}, None)], full_args=full)
    # ---------------------------------------------------------------- follow-up: change a time threshold only
    if mins is not None and has_change and not nearest and cat is None and not ranking:
        last = getattr(st, "last_threshold_call", None)
        if not last:
            return Plan("clarify", "followup_threshold", message="لا يوجد تحليل سابق بزمن مشي لتعديله.")
        full = dict(last["mcp_args"])
        full.update(threshold=float(mins), unit="min")
        if full.get("method") in (None, "network_distance", "straight"):
            full["method"] = "walk_terrain"
        return Plan("tool", "followup_threshold", calls=[(last["tool"], {"_full": True}, None)], full_args=full)

    # ---------------------------------------------------------------- count facilities within a distance / area
    if how_many and (cat or all_cats) and "سكان" not in q and not nearest and not ranking:
        cats = [cat] if cat else list(SITE_CATS)
        if dist is not None:
            loc, msg = _location(q, st)
            if msg:
                return Plan("clarify", "count_radius", message=msg)
            if loc["from"] == "drawn_polygon":
                return Plan("tool", "count_area", calls=[("find_facilities", {"categories": cats, "area": "drawn_polygon"}, None)])
            a = {"categories": cats, "radius_m": dist, "distance_method": dmethod or "straight"}
            a.update({"area": "coordinates", "lon": loc["lon"], "lat": loc["lat"]} if loc["from"] == "coordinates" else
                     {"area": loc["from"], **({"place": loc["place"]} if loc.get("place") else {})})
            return Plan("tool", "count_radius", calls=[("find_facilities", a, None)])
        if any(w in q for w in POLYGON_WORDS):
            if not getattr(st, "polygon", None):
                return Plan("clarify", "count_area", message="لا يوجد مضلع مرسوم على الخريطة. ارسم مضلعاً ثم أعد السؤال.")
            return Plan("tool", "count_area", calls=[("find_facilities", {"categories": cats, "area": "drawn_polygon"}, None)])
        loc_name = find_place(q, LOCALITIES)
        if loc_name:
            return Plan("tool", "count_area", calls=[("find_facilities", {"categories": cats, "area": "locality", "place": loc_name}, None)])
        if getattr(st, "point", None) and any(w in q for w in SELECTED_WORDS):
            return Plan("clarify", "count_radius", message="حدّد المسافة المطلوبة، مثلاً: «كم صيدلية ضمن 500 متر من هذا الموقع؟»")
        return None
    # ---------------------------------------------------------------- nearest facility
    if nearest and not ranking:
        if not cat:
            return Plan("clarify", "nearest", message="ما نوع المرفق المطلوب؟ (مستشفى، رعاية أولية/عيادة، صيدلية)")
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "nearest", message=msg)
        method = ("straight" if dmethod == "straight" else "walk_constant" if "ثابت" in q else
                  "network_distance" if ("مسافه" in q and not any(w in q for w in ("زمن", "وقت", "دقيق", "كم يستغرق"))) else
                  "walk_terrain")
        a = {"category": cat, "method": method, "k": 3, **loc}
        return Plan("tool", "nearest", calls=[("nearest_facility", a, None)])
    # ---------------------------------------------------------------- ranking of localities
    if ranking:
        if "لكل" in q and "10" in q:
            if not cat:
                return Plan("clarify", "ranking", message="حدّد نوع المرفق للترتيب: مستشفيات، أو مرافق رعاية أولية، أو صيدليات.")
            a = {"metric": "facilities_per_10k", "category": cat}
            return Plan("tool", "ranking", calls=[("summarize_by", a, None)])
        if cat and (mins or dist):
            metric = "gap_population" if gaps else "pct_population_within"
            a = {"metric": metric, "category": cat, **({"minutes": mins} if mins else {"metres": dist})}
            return Plan("tool", "ranking", calls=[("summarize_by", a, None)])
        if cat and any(w in q for w in ("وسيط", "متوسط", "زمن المشي", "وقت المشي")):
            return Plan("tool", "ranking", calls=[("summarize_by", {"metric": "median_value", "category": cat}, None)])
        if cat and how_many is False and "عدد" in q:
            return Plan("tool", "ranking", calls=[("summarize_by", {"metric": "facility_count", "category": cat}, None)])
        return None
    # ---------------------------------------------------------------- coverage gaps (underserved population)
    if gaps and cat and (mins or dist):
        a = {"category": cat, **({"minutes": mins} if mins else {"metres": dist})}
        loc_name = find_place(q, LOCALITIES)
        if loc_name:
            a["locality"] = loc_name
        return Plan("tool", "coverage_gaps", calls=[("coverage_gaps", a, None)])
    # ---------------------------------------------------------------- service area (+ Strict vs Inclusive comparison)
    if cat and (mins or (dist and any(w in q for w in SA_WORDS))) and (any(w in q for w in SA_WORDS) or comparison):
        a = {"category": cat, **({"minutes": mins} if mins else {"metres": dist})}
        if "ثابت" in q:
            a["terrain"] = False
        loc_name = find_place(q, LOCALITIES)
        if loc_name:
            a["locality"] = loc_name
        if comparison:
            return Plan("tools", "compare_networks", calls=[("service_area", {**a, "network": "strict"}, "strict"),
                                                            ("service_area", {**a, "network": "inclusive"}, "inclusive")])
        return Plan("tool", "service_area", calls=[("service_area", a, None)])
    return None
