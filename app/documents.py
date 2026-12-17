"""
Document answers (RAG) for the chat: decides when a question needs the documents, adds a map fact when it needs both,
asks the local model for a short summary of the passages, and checks that summary before it is shown.

Who writes what
  * quotes, titles, years, pages : copied by code from the search_documents tool
  * map numbers                  : written by code from the GIS tools, never by the language model
  * the short summary            : written by the language model from the passages only; rejected by check_summary() when it
                                   cites nothing, cites a passage that does not exist, or contains a number not in its passages
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import intents

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcp_server import rag  # noqa: E402

NOT_FOUND = "غير موجود"
NOT_FOUND_MSG = "📄 **لم أجد هذه المعلومة في الوثائق المتوفرة عن نابلس.**"
MAX_CHARS = 1700
_STAFF = re.compile(r"كم\s+(طبيب|ممرض|سرير|موظف)|عدد (الاطباء|الممرضين|الاسره|الموظفين)|how many (doctors|nurses|beds)")

_STRONG = re.compile(r"دراسه|دراسات|وثيق|وثايق|وثائق|تقرير|ملف القريه|خطه|خطط|مشروع|مشاريع|لماذا|(^|\s)ليش|سبب|اسباب|عوائق|عائق|يعيق|"
                     r"معيقات|مشكلات|مشاكل|مشكله|رصيف|ارصفه|اونروا|حصار|اقتحام|بخلي|يمنع|بمنع|علاج|بتعالج|يتعالج|صعوبه|اكتمل|انشاء|وزاره الصحه|استراتيجي|بلديه|ادويه|"
                     r"\b(why|study|studies|plan|plans|planned|sidewalks?|barriers?|municipality|closure|unrwa)\b")
_WEAK = re.compile(r"اسعاف|طوارئ|سرير|اسره|وضع الخدمات|راتب|سعر|هاتف|تكلفه|مواعيد|\b(19|20)\d\d\b")
_ROAD = re.compile(r"طريق|شارع|مقطع|مسكر")
_FROM_ME = re.compile(r"(^|\s)(انا|موقعي|هنا|هون|النقطه|مني)(\s|$)")
_MAP_LINK = re.compile(r"خريطه|قريب|بعيد|مسافه|مسار|منذ|يظهر|\bmap\b")


def needs_documents(question: str, plan=None) -> bool:
    """True when the question asks why / what is planned / what a study says. Clear map questions stay with the GIS tools."""
    q = intents.norm(question)
    if getattr(plan, "intent", None) == "closure":
        return False
    if _STAFF.search(q):                    # staff and beds are not map data: never answer with a route or a facility count
        return True
    strong = bool(_STRONG.search(q)) or ("اغلاق" in q and not _ROAD.search(q))
    if "اقرب" in q and not re.search(r"رصيف|ارصفه|دراس|خطه|(^|\s)ليش|لماذا", q):
        return False
    if strong:
        return not (_FROM_ME.search(q) and (intents.parse_minutes(q) or intents.parse_distance_m(q)))
    if plan is not None and plan.kind in ("tool", "tools"):
        return False
    return bool(_WEAK.search(q)) and not re.search(r"سكان|نسمه|population|اسنان|غسيل", q)


def worth_trying(question: str) -> bool:
    """For questions no map rule understood: worth a document search before the language model? Not for short follow-ups,
    population or driving questions."""
    q = intents.norm(question)
    if re.search(r"سكان|نسمه|سياره|قياده|باص|اسنان|غسيل", q) or any(re.search(rf"(^|\s|و){w}(\s|$)", q) for w in intents.CHANGE_WORDS):
        return False
    return len(q.split()) >= 5


# ------------------------------------------------------------------------------------------------ map side of a mixed question
def map_request(question: str, st):
    """-> (tool, compact args, localities wanted) | ("need_point", ...) | None when the question does not involve the map."""
    q = intents.norm(question)
    if not _MAP_LINK.search(q):
        return None
    cat = intents.parse_category(q)[0] or ("primary_care" if re.search(r"مركزا? صحيا?|مراكز صحيه", q) else None)
    if cat not in intents.SITE_CATS:
        return None
    if "مسار" in q:
        if not getattr(st, "point", None):
            return "need_point", {}, []
        return "nearest_facility", {"category": cat, "from": "selected_point", "k": 1}, []
    places = [en for en, keys in intents.PLACES.items() if any(k in q for k in keys)]
    if "عسكر" in q and not any("Askar" in p for p in places):
        places += ["'Askar Camp (al Qadeem)", "'Askar Camp (al Jadeed)"]
    count = bool(re.search(r"(^|\s|و)كم\s|عدد|توفر|منذ", q))
    return "summarize_by", {"metric": "facility_count" if count else "median_value", "category": cat}, places


def map_text(tool: str, res: dict, args: dict, places: list[str]) -> str:
    """Arabic map sentence built by code from the GIS result."""
    r = res.get("results") or {}
    if res.get("status") != "ok":
        return ""
    if tool == "nearest_facility":
        f = (r.get("facilities") or [{}])[0]
        if f.get("walk_terrain_min") is None:
            return ""
        name = f.get("name_ar") if not str(f.get("name_ar") or "(").startswith("(") else f.get("name_en")
        return (f"🗺️ **من الخريطة:** أقرب {intents.CAT_AR[args['category']]}: **{name}**، على بعد {f['network_distance_m']:,.0f} م "
                f"و{f['walk_terrain_min']:.1f} دقيقة مشياً. لا تحتوي بيانات المسار على حالة الأرصفة.")
    rows = r.get("ranked") or []
    norm = lambda s: re.sub(r"[^a-z]", "", str(s).lower())                                     # noqa: E731
    want = [x for x in rows if any(norm(p.replace(" Camp", "")) in norm(str(x.get("locality")).replace("Camp", "")) for p in places)]
    if args["metric"] == "facility_count":
        show = want or rows
        body = "، ".join(f"{_place(x)}: **{x['facility_count']}**" for x in show)
        return (f"🗺️ **من الخريطة (OpenStreetMap، 13-12-2026):** عدد {intents.CAT_AR_PL[args['category']]} داخل الحدود: {body}. "
                "قد تكون بيانات OpenStreetMap ناقصة.")
    rows = [x for x in rows if x.get("median_value") is not None]
    if want:
        want += [x for x in rows if x.get("locality") == "Nablus" and x not in want]
    show = sorted(want or rows, key=lambda x: -x["median_value"])
    body = "، ".join(f"{_place(x)}: **{_dur(x['median_value'])}**" for x in show)
    return f"🗺️ **من الخريطة:** زمن المشي الوسيط إلى أقرب {intents.CAT_AR[args['category']]}: {body}."


def _dur(m: float) -> str:
    n = round(m)
    return f"{n} دقائق" if 3 <= n <= 10 else f"{n} دقيقة"


def _place(x: dict) -> str:
    return re.sub(r"\)\s*([^()]+?)\s*\(", r" (\1)", str(x.get("locality_ar") or x.get("locality"))).replace("  ", " ")      # reversed brackets in the data


def document_question(question: str) -> str:
    """The half of a mixed question that documents can answer. The map half is answered by the GIS tools, and the language model
    says 'not found' for everything when it is asked about a map it cannot see."""
    q = intents.norm(question)
    if re.search(r"رصيف|ارصفه", q) and "مسار" in q:
        return "كم نسبة شوارع نابلس التي بلا أرصفة أو فيها عوائق؟"
    m = re.search(r"منذ\s+(?:عام|سنه)?\s*((?:19|20)\d\d)", q)
    if m:
        rest = re.sub(r"[؟?]|هل\s+(تغيّر|تغير|تغيّرت|تغيرت)\s*|منذ\s+(عام|سنة)?\s*[\d٠-٩]{4}", " ", question)
        return f"ما وضع {' '.join(rest.split())} في عام {m.group(1)}؟"
    parts = [x.strip(" ؟?") for x in re.split(r"[،,؛]\s*(?=و)", question)]
    kept = [x for x in parts if not re.search(r"خريط|\bmap\b", x, re.I)]
    return ("، ".join(kept) + "؟") if kept and len(kept) < len(parts) else question


# ------------------------------------------------------------------------------------------------ summary by the local model
SYSTEM = """أنت تلخّص وثائق عن الوصول إلى الرعاية الصحية في نابلس اعتماداً على المقاطع المعطاة فقط.
- إذا كانت المعلومة المطلوبة بالتحديد غير مكتوبة في المقاطع فاكتب فقط: غير موجود
- مقطع عن الموضوع نفسه لا يكفي إذا لم يذكر المعلومة المطلوبة.
- لا تستخدم معرفتك العامة، ولا تذكر رقماً غير موجود في المقاطع.
- الخطط تصف مشاريع مقترحة: قل «تخطط»، ولا تقل إنها أُنجزت.
- المصادر القديمة تصف وضعاً سابقاً: استخدم صيغة الماضي واذكر السنة.
- لا تتحدث عن الخريطة؛ نتيجتها تُعرض منفصلة.
- اكتب بالعربية الفصحى من جملة إلى ثلاث جمل، وبعد كل معلومة رقم المقطع بين قوسين مربعين مثل [1].
ترجمة الأسماء: National Hospital = المستشفى الوطني، suburbs = الضواحي، health centre = مركز صحي، closure = إغلاق، sidewalk = رصيف،
heavily impacted = تأثّرت بشدة (ولا تعني أنها أُغلقت)، people affected = أشخاص تأثروا، lack of = عدم وجود.
المقاطع منسوخة آلياً من ملفات PDF: صحّح الأخطاء الإملائية في كتابتك. وإذا كان المقطع بالإنجليزية فترجم معناه."""


def same_year(question: str, passages: list[dict]) -> list[dict]:
    """A question about a year uses sources from (or about) that year when there are any."""
    years = set(re.findall(r"\b(?:19|20)\d\d\b", question.translate(intents.AR_DIGITS)))

    def covers(p):
        ys = [int(y) for y in re.findall(r"(?:19|20)\d\d", f"{p['year']} {p.get('data_year') or ''}")]
        return any(int(y) in ys or (len(ys) > 1 and min(ys) <= int(y) <= max(ys)) for y in years)
    keep = [p for p in passages if covers(p)] if years else []
    return [{**p, "rank": i} for i, p in enumerate(keep, 1)] if keep else passages


def messages(question: str, passages: list[dict]) -> list[dict]:
    ctx = "\n\n".join(f"[{p['rank']}] {p['title']} ({p['year']})، ص {p['pdf_page']}:\n{p['excerpt'][:MAX_CHARS]}"
                      + (f"\nملاحظة: {p['note']}" if p.get("note") else "") for p in passages)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"المقاطع:\n{ctx}\n\nالسؤال: {question}"}]


def _numbers(text: str) -> set[str]:
    t = text.translate(intents.AR_DIGITS).replace("٪", "%")
    out = set()
    for n, thousand in re.findall(r"(\d[\d,٬.]*)(\s*ألف)?", t):
        n = re.sub(r"[,٬]", "", n).rstrip(".")
        out.add(n)
        if thousand and n.isdigit():
            out.add(str(int(n) * 1000))
    return out


def check_summary(text: str, passages: list[dict]) -> tuple[str, str]:
    """-> ('ok', clean text) | ('not_found', '') | ('rejected', reason)"""
    t = (text or "").strip()
    if not t or (NOT_FOUND in t[:40] and "[" not in t[:t.find(NOT_FOUND)]):
        return "not_found", ""
    # a cited answer followed by a lone "not present" line: the model's remark on the map half, which code answers
    t = re.sub(rf"\n\s*{NOT_FOUND}\s*\.?\s*$", "", t).strip()
    t = re.sub(r"(?m)^\s*(\[[\d،,\s]+\]\s*)+$", "", t).strip() if re.search(r"\S.*\[\d", t.split("\n")[0]) else t      # lone "[4]" lines
    by_rank = {p["rank"]: p for p in passages}
    cited = {int(n) for group in re.findall(r"\[([\d،,\s]+)\]", t) for n in re.findall(r"\d+", group)}
    if not cited:
        return "rejected", "no citation"
    if cited - set(by_rank):
        return "rejected", f"unknown citation {sorted(cited - set(by_rank))}"
    body = re.sub(r"\[[\d،,\s]+\]", " ", t)
    allowed = set()
    for n in cited:
        p = by_rank[n]
        allowed |= _numbers(f"{p['title']} {p['year']} {p.get('data_year') or ''} {p.get('note') or ''}")
        if not p.get("digits_unreliable"):
            allowed |= _numbers(p["excerpt"])
    thousands = {n for n in re.findall(r"(\d+)\s*ألف", body.translate(intents.AR_DIGITS)) if str(int(n) * 1000) in allowed}   # 200 ألف = 200,000
    extra = {n for n in _numbers(body) - allowed - thousands if not (n.endswith("000") and n[:-3] in allowed)}
    if extra:
        return "rejected", f"number not in the cited passages: {sorted(extra)}"
    for sentence in re.findall(r"[^\[\]]{15,}(?:\[[\d،,\s]+\]\s*)+", t):             # does the cited passage support its sentence?
        here = {int(n) for n in re.findall(r"\d+", " ".join(re.findall(r"\[([\d،,\s]+)\]", sentence)))}
        claim = re.sub(r"\[[\d،,\s]+\]", " ", sentence)
        score = {n: rag.support(claim, p["excerpt"]) for n, p in by_rank.items()}
        best = max(score, key=score.get)
        if score[best] >= 0.6 and score[best] >= max(score[n] for n in here) + 0.25:      # clearly another passage: wrong source number
            return "rejected", f"another passage supports this sentence better: {sorted(here)} vs {best}"
    return "ok", t


def compose(state: str, summary: str, map_line: str) -> str:
    """Final Arabic answer. state: pending | ok | not_found | rejected | quotes_only | no_results"""
    doc = {"pending": "📄 وجدتُ مقاطع ذات صلة في وثائق نابلس (أدناه). يجري تلخيصها الآن…",
           "ok": "📄 **من الوثائق:** " + summary,
           "not_found": "📄 **لم أجد إجابة صريحة عن سؤالك في الوثائق المتوفرة عن نابلس.** هذه أقرب المقاطع، وقد يفيدك الاطلاع عليها.",
           "rejected": "📄 لم يجتز الملخص الآلي فحص الدقة، لذلك لا أعرضه. اقرأ النص الأصلي في المقاطع أدناه.",
           "quotes_only": "📄 هذه أقرب المقاطع في وثائق نابلس. تحقّق منها: قد لا تجيب عن سؤالك مباشرة.",
           "no_results": NOT_FOUND_MSG}[state]
    return doc + ("\n\n" + map_line if map_line else "")
