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
                    "ومرافق الرعاية الأولية/العيادات، والصيدليات، مع وثائق ودراسات عن الوصول إلى الرعاية الصحية في نابلس. "
                    "لا تتوفر فيه بيانات خرائط عن خدمات أخرى (مثل الأسنان أو غسيل الكلى). جرّب مثلاً: «ما أقرب مستشفى إلى النقطة التي اخترتها؟»")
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
MIN_WORDS = {"دقيقه", "دقائق", "دقايق", "دقيقتين", "د", "min", "mins", "minutes"}

# Palestinian / colloquial number expressions -> explicit numbers (applied to normalised text before parsing).
# Order matters: longer expressions first ("ساعه الا ربع" before "ربع ساعه").
_UNIT_KM = r"(?:كيلو\s*متر|كيلومتر|كيلو|كم)"
COLLOQUIAL_NUMBERS = [
    (r"ساعه\s*(?:الا|غير)\s*ربع", "45 دقيقه"), (r"ساعه\s*(?:الا|غير)\s*ثلث", "40 دقيقه"),
    (r"ساعه\s*و\s*نص(?:ف)?", "90 دقيقه"), (r"ساعه\s*و\s*ربع", "75 دقيقه"), (r"ساعه\s*و\s*ثلث", "80 دقيقه"),
    (r"ثلث\s*ساعه", "20 دقيقه"), (r"ربع\s*ساعه", "15 دقيقه"), (r"نص(?:ف)?\s*ساعه", "30 دقيقه"),
    (r"(?<![\w])ساعتين", "120 دقيقه"), (r"(?<![\w])دقيقتين", "2 دقيقه"),
    (rf"{_UNIT_KM}\s*و\s*نص(?:ف)?", "1500 متر"), (rf"{_UNIT_KM}\s*و\s*ربع", "1250 متر"),
    (rf"نص(?:ف)?\s*{_UNIT_KM}", "500 متر"), (rf"ربع\s*{_UNIT_KM}", "250 متر"), (rf"ثلث\s*{_UNIT_KM}", "333 متر"),
    (rf"(?:{_UNIT_KM})\s*واحد", "1000 متر"), (r"(?<![\w\d])(?:الف|ألف)\s*متر", "1000 متر"),
    (r"(?<![\w\d])(?:ميتين|مئتين|مئتي|ميتين)\s*متر", "200 متر"),
    (r"(?<![\w\d])(?:ثلاثمئه|ثلاثمائه|ثلاثميه|تلتميه|تلاتميه|ثلثميه)\s*متر", "300 متر"),
    (r"(?<![\w\d])(?:اربعمئه|اربعمائه|اربعميه|ربعميه)\s*متر", "400 متر"),
    (r"(?<![\w\d])(?:خمسمئه|خمسمائه|خمسميه|خمسمية)\s*متر", "500 متر"),
    (r"(?<![\w\d])(?:ستمئه|ستمائه|ستميه)\s*متر", "600 متر"), (r"(?<![\w\d])(?:ثمانمئه|ثمانمائه|تمنميه|ثمنميه)\s*متر", "800 متر"),
    (r"(?<![\w\d])(?:ميه|مئه|مائه|ميت)\s*متر", "100 متر"),
]
_NUM_WORD_UNITS = {"واحده": 1, "ثلاث": 3, "ثلاثه": 3, "تلات": 3, "تلاته": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
                   "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثمانيه": 8, "تمن": 8, "تسع": 9, "تسعه": 9, "عشر": 10,
                   "عشره": 10, "عشرين": 20, "ثلاثين": 30, "تلاتين": 30, "اربعين": 40, "خمسين": 50}


def colloquial(q: str) -> str:
    """'ربع ساعه' -> '15 دقيقه', 'نص كيلو' -> '500 متر', 'عشر دقايق' -> '10 دقيقه' (normalised text in, normalised text out)."""
    for pat, rep in COLLOQUIAL_NUMBERS:
        q = re.sub(pat, " " + rep + " ", q)
    q = re.sub(r"(?<![\w])(" + "|".join(sorted(_NUM_WORD_UNITS, key=len, reverse=True)) + r")\s+(دقيقه|دقائق|دقايق)",
               lambda m: f"{_NUM_WORD_UNITS[m.group(1)]} دقيقه", q)
    return re.sub(r"\s+", " ", q).strip()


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
    if re.search(r"(^|\s)(قديش|قديه|قداش|قدي|كم)\s+(في|فيه|بفي|عدد)\s", q) and "سكان" not in q:
        return True                                   # 'قديش في صيدليات ...' = how many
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


def parse_categories(q: str) -> list[str]:
    """Every site category named in the question, in a fixed order ('مستشفى وعيادة وصيدلية' -> all three)."""
    out = []
    if "مستشف" in q or "مشفي" in q:
        out.append("hospital")
    if any(w in q for w in ("عياد", "مركز صحي", "مراكز صحيه", "رعايه اوليه", "رعايه صحيه اوليه", "الرعايه الاوليه")):
        out.append("primary_care")
    if "صيدل" in q:
        out.append("pharmacy")
    return out


NUM_WORDS = {"واحد": 1, "اثنين": 2, "اثنتين": 2, "ثنتين": 2, "ثلاث": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
             "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "عشر": 10, "عشره": 10}


def parse_k(q: str) -> int | None:
    """'أقرب ثلاث عيادات' / 'أقرب 5 صيدليات' -> k."""
    m = re.search(r"اقرب\s+(\d{1,2})\s", q + " ")
    if m:
        return max(1, min(20, int(m.group(1))))
    m = re.search(r"اقرب\s+(" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")(\s|$)", q)
    return NUM_WORDS[m.group(1)] if m else None


def parse_speed(q: str) -> float | None:
    """An explicit walking speed in m/s ('0.8 م/ث', '1 متر في الثانيه')."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(م/ث|م ث|متر\s*(في|بال)\s*الثانيه|m/s)", q)
    return float(m.group(1)) if m else None


# ---------------------------------------------------------------------------- facility names (from the project data)
_FAC_NAMES: list | None = None
_GENERIC = {"مستشفي", "المستشفي", "مشفي", "مستشفى", "hospital", "صيدليه", "الصيدليه", "pharmacy", "عياده", "العياده", "مركز",
            "clinic", "دكتور", "د"}


def facility_names() -> list:
    """[(fac_id, category, name_ar, name_en, [normalised name cores])] of the site's facilities (read-only, cached)."""
    global _FAC_NAMES
    if _FAC_NAMES is None:
        import pyogrio
        from pathlib import Path
        F = pyogrio.read_dataframe(Path(__file__).resolve().parents[1] / "data/processed/phase2/nablus_accessibility.gpkg",
                                   layer="facilities_phase2", read_geometry=False)
        F = F[(F.eligible_baseline == 1) & F.category.isin(SITE_CATS)]
        out = []
        for r in F.itertuples():
            cores = []
            for nm in (r.name_ar, r.name_en):
                if isinstance(nm, str) and nm.strip():
                    core = " ".join(t for t in norm(nm).replace("'", "").split() if t not in _GENERIC)
                    if len(core) >= 4:
                        cores.append(core)
            out.append((r.fac_id, r.category, r.name_ar if isinstance(r.name_ar, str) else "", r.name_en if isinstance(r.name_en, str) else "", cores))
        _FAC_NAMES = out
    return _FAC_NAMES


def find_named_facility(q: str, cat: str | None = None):
    """A facility of the site whose distinctive name appears in the question -> (fac_id, display name) or None."""
    qq = q.replace("'", "")
    best = None
    for fid, c, ar, en, cores in facility_names():
        if cat and c != cat:
            continue
        for core in cores:
            if core in qq and (best is None or len(core) > best[2]):
                best = (fid, ar or en, len(core))
    return (best[0], best[1]) if best else None


def hospital_options() -> str:
    return "، ".join(ar or en for _f, c, ar, en, _x in facility_names() if c == "hospital")


def parse_distance_method(q: str) -> str | None:
    if any(w in q for w in ("خط مستقيم", "هوائي", "خط النظر", "مباشره بخط")):
        return "straight"
    if any(w in q for w in ("شبكه", "عبر الطرق", "عبر الطريق", "مشيا", "سيرا", "بالمشي", "على الطرق", "طرق المشي",
                            "على الاقدام", "على رجلي", "على اجري")):
        return "network_distance"
    if set(tokens(q)) & {"مشي", "ماشي", "ماشيه", "ماشيين", "بمشي", "امشي", "walk", "walking", "foot"}:
        return "network_distance"                     # a distance 'مشي' (on foot) is a walking-network distance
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
CLOSURE_WORDS = ("مغلق", "مسكر", "اغلاق", "اغلق", "مقطوع", "سكرنا", "انسكر", "تسكير")
REACH_WORDS = ("اوصلها", "اوصل لها", "اصل اليها", "اصلها", "الوصول اليها", "اقدر اوصل", "بقدر اوصل", "يمكنني الوصول", "استطيع الوصول",
               "يمكن الوصول اليها", "بوصل", "اوصل", "بلحق", "الحق اوصل", "اقدر اروح", "بقدر اروح", "اروح عليها", "اروحلها",
               "بقدر امشي", "اقدر امشي", "امشي لها", "قادر اوصل", "can i reach", "can reach")
# words of regional / population questions (service_area, coverage) - never an origin-based list of facilities
REGIONAL_WORDS = ("سكان", "نسمه", "نسبه", "اجزاء", "مقاطع", "مناطق", "منطقه الخدمه", "منطقه خدمه", "تغطيه", "التجمعات", "يمكنهم",
                  "الناس", "شبكه الطرق")
FIRST_PERSON_REACH = ("بقدر", "اقدر", "بوصل", "اوصل", "بلحق", "قادر", "معي", "عندي", "بمشي", "امشي")
POINT_CONTEXT = ("موقعي", "من هنا", "هذا الموقع", "النقطه", "اخترتها", "حددتها", "مكاني", "من الموقع")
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


def _facility_args(st, named, same, cat):
    """Destination facility: a name in the question, else 'the same' facility from the previous result."""
    if named:
        return {"facility": named[0], "facility_name": named[1]}
    last = (getattr(st, "last_by_category", None) or {}).get(cat) or getattr(st, "last_facility", None)
    if same and last and last.get("category") == cat:
        return {"facility": last["fac_id"], "facility_name": last.get("name")}
    return {}


EN_AR = [(r"\bhow many\b", " كم "), (r"\b(nearest|closest)\b", " اقرب "), (r"\bhospitals?\b", " مستشفى "),
         (r"\b(clinics?|health cent(er|re)s?)\b", " عيادة "), (r"\b(pharmacy|pharmacies|drugstores?)\b", " صيدلية "),
         (r"\bwithin\b", " ضمن "), (r"\b(minutes?|mins?)\b", " دقيقة "), (r"\b(meters?|metres?)\b", " متر "),
         (r"\b(walk(ing)?|on foot)\b", " مشي "), (r"\b(reach|get to)\b", " اوصل "), (r"\b(near me|nearby|around me)\b", " قريبه مني "),
         (r"\b(here|my location|from me)\b", " موقعي ")]
NEAR_ME = ("قريبه مني", "قريب مني", "قريبين مني", "قريبه علي", "قريبه منا", "جنبي", "قريبه من هون", "قريبه من هنا",
           "حواليي", "حولي", "حوالينا", "حوليي", "جنبنا", "حواليني")


def plan_scope_ok(question: str) -> bool:
    """False for questions outside the site's scope (documents, dentists, ...): they get the scope message, not a location step."""
    q = norm(question)
    toks = set(tokens(q))
    return not any((w in q) if " " in w else any(t == w or t.endswith(w) and len(w) > 3 for t in toks) for w in OUT_OF_SCOPE_WORDS)


def english_to_arabic(q: str) -> str:
    """Minimal English -> Arabic keyword mapping so clear English questions use the same deterministic plans."""
    if not re.search(r"[a-zA-Z]{3,}", q):
        return q
    s = q.lower()
    for pat, rep in EN_AR:
        s = re.sub(pat, rep, s)
    return s


def plan(question: str, st) -> Plan | None:
    """Deterministic plan for a clear question, a clarification, or None (-> language model)."""
    q = colloquial(norm(english_to_arabic(question)))
    cat, all_cats = parse_category(q)
    dist = parse_distance_m(q)
    mins = parse_minutes(q)
    dmethod = parse_distance_method(q)
    has_change = any(re.search(rf"(^|\s|و){w}", q) for w in CHANGE_WORDS)
    how_many = is_how_many(q)
    if not how_many and dist is not None and not mins and (cat or all_cats) and not any(w in q for w in REGIONAL_WORDS) \
            and re.search(r"(^|\s)(شو|ايش|وش|اي|ما|ماذا|وين|اين)\s+(في|فيه|بفي|هي|يوجد|توجد)?\s*", q) \
            and (any(w in q for w in POINT_CONTEXT + NEAR_ME) or re.search(r"(^|\s)(من|حول|حوالين)\s+(هون|هنا|عندي)", q)):
        how_many = True                     # 'شو في صيدليات ضمن 500 متر من هون؟' = list within a distance of my point
    nearest = "اقرب" in q or any(w in q for w in NEAR_ME)
    ranking = (any(w in q for w in RANK_WORDS) or ("لكل" in q and "10" in q)) and not (nearest and "تجمع" not in q)
    gaps = any(w in q for w in GAP_WORDS) and ("سكان" in q or "نسمه" in q or "اشخاص" in q)
    comparison = ("صارم" in q and "شامل" in q) or ("قارن" in q and "شبك" in q)
    toks = set(tokens(q))
    if any((w in q) if " " in w else any(t == w or t.endswith(w) and len(w) > 3 for t in toks) for w in OUT_OF_SCOPE_WORDS):
        return Plan("clarify", "out_of_scope", message=OUT_OF_SCOPE_MSG)
    if any(w in q for w in ("سياره", "قياده", "بالسياره", "مواصلات", "باص")):
        return None                                         # driving/transport -> LLM explains it is not modelled

    cats_all = parse_categories(q)
    hosp_named = find_named_facility(q, "hospital") if (cat == "hospital" or "مستشف" in q) else None
    same_fac = any(w in q for w in ("لنفس", "نفس المستشفي", "نفس المرفق", "ذات المستشفي", "نفسه"))

    # ---------------------------------------------------------------- hypothetical closure of a selected segment
    if any(w in q for w in CLOSURE_WORDS) and any(w in q for w in ("طريق", "مقطع", "شارع", "الشارع", "الطريق", "ممر")):
        if not getattr(st, "closed_segment", None):
            return Plan("clarify", "closure", message="اختر أولاً مقطع الطريق المغلق افتراضياً: فعّل «🚧 اختيار مقطع طريق مغلق» في "
                        "الشريط الجانبي (وضع النقر على الخريطة) ثم انقر على الطريق في الخريطة، وأعد السؤال.")
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "closure", message=msg)
        a = {"category": cat or "hospital", **loc, **_facility_args(st, hosp_named, same_fac, cat or "hospital")}
        return Plan("tool", "closure", calls=[("closure_reroute", a, None)])
    # ---------------------------------------------------------------- shortest vs fastest (slope) route to the same facility
    if ("اقصر" in q and "اسرع" in q) or ("انحدار" in q and "اقصر" in q and any(w in q for w in ("قارن", "مقارنه"))):
        c = cat or "hospital"
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "compare_routes", message=msg)
        fa = _facility_args(st, hosp_named, same_fac, c)
        if not fa and same_fac:
            return Plan("clarify", "compare_routes", message="لا يوجد مستشفى من نتيجة سابقة. اذكر اسم المستشفى ("
                        + hospital_options() + ")، أو اسأل أولاً «ما أقرب مستشفى من النقطة التي حددتها؟».")
        return Plan("tool", "compare_routes", calls=[("compare_routes", {"category": c, **loc, **fa}, None)])
    # ---------------------------------------------------------------- straight-line vs walking nearest / nearest connected
    straight_words = any(w in q for w in ("الجويه", "جويه", "هوائي", "خط مستقيم", "جغرافي"))
    if cat and straight_words and ("اقرب" in q) and (any(w in q for w in ("نفسه", "نفس", "الفرق", "مقارنه", "قارن")) or
                                                    any(w in q for w in ("متصل", "بقدر اوصل", "اقدر اوصل", "يمكن الوصول", "ما في طريق"))):
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "straight_vs_network", message=msg)
        intent = "nearest_connected" if any(w in q for w in ("متصل", "ما في طريق", "لا يوجد طريق")) else "straight_vs_network"
        return Plan("tool", intent, calls=[("compare_straight_network", {"category": cat, **loc}, None)])
    # ---------------------------------------------------------------- nearest: Strict vs Inclusive / normal vs slower speed
    if "اقرب" in q and cat and (("strict" in q and "inclusive" in q) or ("صارم" in q and "شامل" in q)):
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "compare_nearest_networks", message=msg)
        base = {"category": cat, "method": "walk_terrain", "k": 1, **loc}
        return Plan("tools", "compare_nearest_networks", calls=[("nearest_facility", {**base, "network": "strict"}, "strict"),
                                                                ("nearest_facility", {**base, "network": "inclusive"}, "inclusive")])
    if "اقرب" in q and cat and any(w in q for w in ("ابطا", "بطيئ", "بطيء", "سرعه اقل", "سرعه ابطا")):
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "compare_speed", message=msg)
        slow = parse_speed(q) or 0.94
        base = {"category": cat, "method": "walk_terrain", "k": 1, **loc}
        return Plan("tools", "compare_speed", calls=[("nearest_facility", {**base, "speed_m_s": 1.35}, "1.35"),
                                                     ("nearest_facility", {**base, "speed_m_s": slow}, str(slow))])
    # ---------------------------------------------------------------- network parts within a time of the nearest facility
    if cat and (mins or dist) and any(w in q for w in ("اجزاء", "مقاطع", "شبكه الطرق", "من اي الطرق", "اي الطرق")):
        a = {"category": cat, **({"minutes": mins} if mins else {"metres": dist})}
        return Plan("tool", "service_area", calls=[("service_area", a, None)])
    # ---------------------------------------------------------------- all facilities reachable from my location within a time
    first_person = any(w in q for w in REACH_WORDS) and any(w in q for w in FIRST_PERSON_REACH)
    if (mins or (dist and dmethod == "network_distance")) and cats_all and not nearest and not ranking \
            and not any(w in q for w in REGIONAL_WORDS) \
            and (any(w in q for w in REACH_WORDS) and (first_person or any(w in q for w in POINT_CONTEXT) or parse_coordinates(q)[0]
                                                       or getattr(st, "origin_in_question", False))):
        loc, msg = _location(q, st)
        if msg:
            return Plan("clarify", "reachable", message=msg)
        a = {"categories": [c for c in cats_all if c != "hospital"] or cats_all, **loc,
             **({"minutes": mins} if mins else {"metres": dist})}
        if "مستشف" in q:
            a["categories"] = cats_all
        if "ثابت" in q:
            a["terrain"] = False
        return Plan("tool", "reachable", calls=[("reachable_facilities", a, None)])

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
    if how_many and (cat or all_cats) and "سكان" not in q and not ranking and (not nearest or (dist is not None and "اقرب" not in q)):
        cats = (cats_all if len(cats_all) > 1 else [cat]) if cat else list(SITE_CATS)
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
        if any(w in q for w in ("زمن", "وقت", "دقيق")) and method == "network_distance":
            method = "walk_terrain"
        a = {"category": cat, "method": method, "k": parse_k(q) or 3, **loc}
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
