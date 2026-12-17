"""
Document search over the Nablus collection (data/raw/documents/2026-12-17). Keyword based: no AI model, no network, no GPU.

How it works (beginner summary)
  1. The question is cut into words. Each word becomes a "concept": the word itself plus its synonyms and its English/Arabic
     translation from GLOSSARY, because the questions are Arabic and several documents are English.
  2. Every passage gets a BM25 score: rare concepts count more than common ones, long passages are not favoured.
  3. Coverage = the share of the question (weighted by rarity) that the passage really contains. If even the best passage
     covers too little, the answer is "no_results": nothing is guessed.
  4. "How many X" questions also need a number close to X in the passage, and "what is the X of ..." questions need X itself
     (a page about the National Hospital does not answer "what is a nurse's salary at the National Hospital?").
Known limit: keyword matching cannot always tell that a passage is on the topic but does not contain the answer (a phone number,
a price). "ok" therefore means "relevant passages found", NOT "the answer is here": the answering step must check that.
Passages always carry their document, year and PDF page. Index builder: analysis/14b_build_document_index.py
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data/processed/rag_index"
MIN_COVERAGE = 0.5          # share of the question the best passage must contain
MAX_PER_DOC = 3
K1, B = 1.4, 0.75
NUMBER_WINDOW = 60          # characters between a number and the counted thing

_DIAC = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
# Question words, fillers, and words about the app itself ("does the map agree with the studies?")
_STOP_RAW = """في من على الى إلى عن مع هذا هذه ذلك التي الذي ما هل كم كيف اين أين وين ماذا لماذا ليش متى هو هي او أو و ثم قد لا لم لن كان كانت
يكون توجد يوجد هناك اي أي كل بين بعد قبل عند حول خلال منذ حسب بحسب بشكل شو يلي اللي الي يزال تزال زال فما وما الناس وضع الآن حاليا حالي جدا أبرز
ابرز أهم سنة عام نسبة عدد ناحية لديها لديه فيها فيه كانوا بدي ممكن لو سمحت منطقة مدينة عامة أخرى غير
ناوي ناوية ناوين بدها بدهم رح راح عشان مش مو إذا هيك بس قديش تعمل تعملها يعمل تواجه بتواجه يواجه تجد يجد جيد جيدة الناس أهل
بخلي بيخلي مناسب مناسبة الخريطة خريطة دراسة دراسات وثيقة وثائق ملف تقرير تتفق تدعم الاختيار يظهر تظهر واقعي مسار تخص
the of and to in for on with by a an is are was were be as at or from that this these those it its than what which who where how many much does do did
there any has have had can could getting get map study studies document documents city area now currently"""

# One meaning per line, terms separated by commas; a term may have several words. Place names follow the documents' spellings.
GLOSSARY = """
مستشفى, مستشفيات, مشفى, مشافي, hospital
عيادة, عيادات, مركز رعاية أولية, مراكز رعاية أولية, primary health care centre, مركز صحي, مراكز صحية, clinic, health centre, health center
رعاية أولية, رعاية صحية أولية, primary health care, primary healthcare, primary care, phc
رعاية, care
صيدلية, صيدليات, pharmacy, pharmacies
طبيب, أطباء, طبيبا, دكتور, دكاترة, doctor, physician
ممرض, ممرضة, ممرضين, تمريض, nurse
دواء, أدوية, medication, medicine
طوارئ, emergency
إسعاف, ambulance
صحة, صحي, صحية, health, healthcare
خدمة, خدمات, service
مرفق, مرافق, facility, facilities
مشروع, مشاريع, project
مشكلة, مشكلات, مشاكل, problem, obstacles and problems
مخيم, مخيمات, camp
لاجئ, لاجئين, refugee
طفل, أطفال, أولاد, أولادهم, ولادهم, child, children
بلاطة, balata
عسكر, askar
زواتا, zawata
بيت وزن, beit wazan
رفيديا, rafidia, rafidiya
نابلس, nablus
الأونروا, وكالة الغوث, unrwa
بلدية, municipality
قرية, village
خطة, تخطط, تخطيط, مخطط, مخططة, مقترح, plan, planned
إنشاء, إنشائها, بناء, تأسيس, إقامة, build, construct
جديد, جديدة, new
شرق, شرقي, شرقية, east, eastern
غرب, غربي, غربية, west, western
البلدة القديمة, old city
ضاحية, ضواحي, suburb
حي, أحياء, neighbourhood, neighborhood, district
إغلاق, حصار, closure
حاجز, حواجز, checkpoint
عائق, عوائق, معيقات, إعاقات, يعيق, barrier, obstacle, obstruction, stops
رصيف, أرصفة, sidewalk
مشي, مشاة, walk, walking, walkability, pedestrian
شارع, شوارع, street
صعوبة, صعب, difficulty, difficult
وصول, حصول, توصل, يصل, يوصلوا, إيصالية, access, accessibility, reach
مسافة, مسافات, قريب, قريبة, بعيد, بعيدة, distance, proximity
نقص, ضعف, غياب, عدم توفر, عدم كفاية, shortage, lack
توفر, متوفر, available, availability
مواصلات, transportation, transport
سلامة, safety
سبب, أسباب, عوامل, factor, reason
توزيع, موزعة, distribution
تجمع, تجمعات, locality, localities, communities
حكومي, حكومية, government, governmental
أسرة, عائلات, أمهات, أهالي, family, families, caregiver, mother
اقتحام, اقتحامات, incursion
تكلفة, كلفة, cost, budget
تأثير, أثر, تأثر, تضرر, affected, impacted, impact
"""


def norm(text: str) -> str:
    """Normalisation for matching only. Dropping alef also cancels the reversed lam-alef of Arabic PDFs (األ = الأ)."""
    t = _DIAC.sub("", unicodedata.normalize("NFKC", text).lower())
    t = re.sub("[اأإآٱ]", "", t)
    t = t.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub("[٠-٩]", lambda m: str(ord(m.group()) - 0x660), t)
    return re.sub(r"([\u0621-\u064a])\1+", r"\1", t)


_WORD = re.compile(r"[a-z]+|[\u0621-\u064a]+|\d+")


def stem(w: str) -> str:
    """Light stemming of one lower-case word: the article (with any attached preposition), then common endings.
    A bare preposition (لإنشاء) is handled in concepts() and Passage.tf(), because cutting it blindly would turn
    بعيدة (far) into عيادة (clinic)."""
    if not re.match("[\u0621-\u064a]", w):
        return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w
    w = re.sub("^[وف]?(?:[بك]?اال|[بك]?ال|لل)(?=..)", "", w)          # "اال" = article + hamza letter in some PDFs
    w = norm(w)
    if len(w) > 3:
        w = re.sub("(?:يه|ته|ه|ي|ت|ين|ون)$", "", w)
    return w


def words(text: str) -> list[str]:
    t = _DIAC.sub("", unicodedata.normalize("NFKC", text).lower())
    return [stem(w) for w in _WORD.findall(t)]


_STOP = {s for w in _STOP_RAW.split() for s in words(w)}
_STOP |= {"و" + s for s in _STOP}


@lru_cache(maxsize=1)
def _glossary():
    """-> {term tuple: set of all equivalent term tuples}"""
    table = {}
    for line in filter(None, (x.strip() for x in GLOSSARY.splitlines())):
        terms = {t for part in line.split(",") if (t := tuple(words(part)))}
        for t in terms:
            table.setdefault(t, set()).update(terms)
    return table


def concepts(question: str) -> list[frozenset]:
    """Question -> list of concepts; each concept is a set of equivalent terms. Longest glossary phrases win."""
    g, ws, out, i = _glossary(), words(question), [], 0
    while i < len(ws):
        for n in (4, 3, 2, 1):
            t = tuple(ws[i:i + n])
            if len(t) == n and t in g:
                out.append(frozenset(g[t]))
                i += n
                break
        else:
            bare = (ws[i][1:],)
            if re.match("[وبلفك]", ws[i]) and len(ws[i]) > 2 and bare in g:
                out.append(frozenset(g[bare]))
            elif ws[i] not in _STOP and (len(ws[i]) > 1 or ws[i].isdigit()):
                out.append(frozenset({(ws[i],)}))
            i += 1
    return list(dict.fromkeys(out))


class Passage:
    def __init__(self, rec: dict, doc: dict):
        self.rec = rec
        ws = words(rec["text"] + " " + rec.get("original", ""))
        # The document's title and publisher also count: a page of the municipality's plan rarely repeats "municipality".
        self.head = " " + " ".join(words(f"{doc['title']} {doc['publisher']} {doc['year']} {doc.get('data_year', '')}")) + " "
        self.n = len(ws)
        self.line = " " + " ".join(ws) + " "
        self.squeezed = re.sub(r"\s+", "", norm(rec["text"] + " " + rec.get("original", "")))     # finds words the PDF broke apart ("الخد م ات")

    def tf(self, concept: frozenset) -> int:
        hits = 0
        for term in concept:
            key = " " + " ".join(term) + " "
            c = self.line.count(key)
            if not c and re.match("[\u0621-\u064a]", term[0]) and len(term[0]) > 2:
                c = sum(self.line.count(" " + pre + key[1:]) for pre in "وبلفك")
            joined = "".join(term)
            if not c and len(joined) >= 5 and re.match("[\u0621-\u064a]", joined):
                c = min(1, self.squeezed.count(joined))
            hits += c
        return hits or int(any(" " + " ".join(t) + " " in self.head for t in concept))


@lru_cache(maxsize=1)
def load_index():
    man = json.loads((INDEX / "index_manifest.json").read_text(encoding="utf-8"))
    ps = [Passage(r, man["documents"][r["doc_id"]]) for r in (json.loads(x) for x in (INDEX / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())]
    return man, ps, sum(p.n for p in ps) / len(ps)


def available() -> bool:
    return all((INDEX / f).exists() for f in ("index_manifest.json", "chunks.jsonl"))


def _number_near(text: str, concept: frozenset) -> bool:
    t = text.lower()
    toks = [(m.start(), stem(m.group())) for m in _WORD.finditer(t)]
    nums = [m.start() for m in re.finditer(r"\d+", t)]
    firsts = {term[0] for term in concept}
    return any(w in firsts and any(abs(pos - n) <= NUMBER_WINDOW for n in nums) for pos, w in toks)


def _page_excerpt(best, scored) -> str:
    """The best passage of a page plus the next-best passage of the same page, in reading order: the sentence with the answer is
    often in the part beside the one that matches the question's words."""
    key = lambda p: (p.rec["doc_id"], p.rec["pdf_page"])                                                  # noqa: E731
    other = next((p for _, _, p in scored if p is not best and key(p) == key(best)), None)
    parts = sorted([best] + ([other] if other else []), key=lambda p: int(p.rec["id"].rsplit(":", 1)[1]))
    if len(parts) == 1:
        return best.rec["text"]
    a, b = parts[0].rec["text"], parts[1].rec["text"]
    for n in range(min(len(a), len(b), 250), 20, -1):                                                     # drop the overlap
        if a.endswith(b[:n]):
            return a + b[n:]
    return a + " […] " + b


def support(sentence: str, text: str) -> float:
    """Share of a sentence's concepts (words, synonyms, translations) that a text contains. Used to check citations."""
    cs = concepts(sentence)
    p = Passage({"text": text}, {"title": "", "publisher": "", "year": ""})
    return sum(1 for c in cs if p.tf(c)) / len(cs) if cs else 0.0


def search(question: str, k: int = 5, doc_ids: list[str] | None = None, max_per_doc: int = MAX_PER_DOC) -> dict:
    """-> {'status': 'ok'|'no_results', 'reason', 'coverage', 'passages': [...]}"""
    man, ps, avg = load_index()
    cs = concepts(question)
    if not cs:
        return {"status": "no_results", "reason": "no searchable words", "coverage": 0.0, "passages": []}
    tf = [[p.tf(c) for c in cs] for p in ps]
    n = len(ps)
    df = [sum(1 for row in tf if row[j]) for j in range(len(cs))]
    # A word found nowhere gets the weight of a word found in 5 passages, so one odd word cannot decide the result alone
    idf = [math.log(1 + (n - (d or 5) + 0.5) / ((d or 5) + 0.5)) for d in df]
    total = sum(idf)
    scored = []
    for p, row in zip(ps, tf):
        if doc_ids and p.rec["doc_id"] not in doc_ids:
            continue
        cov = sum(w for w, f in zip(idf, row) if f) / total
        bm = sum(w * f * (K1 + 1) / (f + K1 * (1 - B + B * p.n / avg)) for w, f in zip(idf, row))
        scored.append((bm * cov, cov, p))             # coverage rewards passages that match the WHOLE question
    scored.sort(key=lambda x: -x[0])
    all_scored = scored
    best = max((c for _, c, _ in scored[:k]), default=0.0)
    if best < MIN_COVERAGE:
        return {"status": "no_results", "reason": "the documents do not cover enough of the question", "coverage": round(best, 3),
                "passages": []}
    if re.match(r"\s*(كم|how many)\b", question.lower()):
        counted = cs[0]
        scored = [s for s in scored if _number_near(s[2].rec["text"], counted)]
        if not scored or scored[0][1] < MIN_COVERAGE:
            return {"status": "no_results", "reason": "no passage gives a number for what was asked", "coverage": round(best, 3),
                    "passages": []}
    elif re.match(r"\s*(ما|ماهي|ماهو|what is|what are)\s", question.lower()):
        scored = [x for x in scored if x[2].tf(cs[0])]
        if not scored or scored[0][1] < MIN_COVERAGE:
            return {"status": "no_results", "reason": "the documents do not mention what was asked for", "coverage": round(best, 3),
                    "passages": []}
    out, seen = [], set()
    for score, cov, p in scored:
        page = (p.rec["doc_id"], p.rec["pdf_page"])
        if cov < MIN_COVERAGE * 0.7 or page in seen:      # one passage per page, so the results stay varied
            continue
        if len(out) == k:
            break
        if sum(h["doc_id"] == page[0] for h in out) >= max_per_doc and not doc_ids:     # leave room for other documents
            continue
        seen.add(page)
        d = man["documents"][p.rec["doc_id"]]
        out.append({"rank": len(out) + 1, "doc_id": p.rec["doc_id"], "title": d["title"], "publisher": d["publisher"], "year": d["year"],
                    "data_year": d.get("data_year"), "url": d["url"], "pdf_page": p.rec["pdf_page"], "coverage": round(cov, 3),
                    "score": round(score, 3), "text": p.rec["text"],
                    "excerpt": _page_excerpt(p, all_scored) if len(out) < 2 else p.rec["text"], "note": p.rec.get("note"), "original": p.rec.get("original"), "language": d.get("language"),
                    "digits_unreliable": bool(d.get("digits_unreliable"))})
    return {"status": "ok" if out else "no_results", "reason": None, "coverage": round(best, 3), "passages": out}
