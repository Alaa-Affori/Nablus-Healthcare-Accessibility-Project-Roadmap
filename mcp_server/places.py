"""
Offline, deterministic location resolution (2026-12-15).

Resolves place names written in Arabic (MSA or Palestinian colloquial) or English to VERIFIED points of the project's place
index (data/processed/places/place_index.gpkg, built by analysis/13b_build_place_index.py from OSM + PCBS data already in
the project). No language model and no online geocoder is used; coordinates always come from the index.

Two entry points:
  resolve_name(text)      -> resolution of one place name
  parse_question(text)    -> origin / destination / "where is" target found in a whole question, each resolved, plus the
                             question with the location clauses removed (for the existing intent planner)

A resolution has a status:
  resolved          one place; `approximate` says whether its point is a representative point of a larger feature
  ambiguous         several places match equally well -> `options` (the app asks the user to choose)
  needs_detail      the place is too large to stand for an origin (a long street, a city) -> `options` (nearby landmarks,
                    crossing streets) and a question for a landmark or intersection
  outside_coverage  the place exists but lies outside the modeled walking network (or is a known city outside the area)
  unknown           nothing in the index matches (with `suggestions` from controlled fuzzy matching, if any)
"""
from __future__ import annotations

import difflib
import json
import re
import threading
import unicodedata
from pathlib import Path

import numpy as np
import pyogrio
import shapely

from .engine import to4326

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data/processed/places/place_index.gpkg"
ALIASES = ROOT / "data/processed/places/place_aliases.csv"

LONG_STREET_M = 400.0        # a street longer than this (largest dimension) cannot stand for a precise origin
LARGE_AREA_M = 1500.0        # a locality/settlement larger than this needs a landmark or neighbourhood
PARTIAL_ACCEPT = 0.78       # below this a (partial-name) match is only offered as a suggestion, never used as a point
FUZZY_ACCEPT = 0.80          # token similarity needed to accept a single fuzzy match (typos)
FUZZY_SUGGEST = 0.75         # ... to offer it as a suggestion only
NEAR_STREET_M = 80.0         # landmarks this close to a street are offered as "where on the street?" options

# Known cities/towns outside the study area and outside the downloaded data: recognised only to give a clear message.
# No coordinates are attached to them.
OUTSIDE_NAMES = ["جنين", "رام الله", "رام اللة", "طولكرم", "قلقيليه", "قلقيلية", "الخليل", "بيت لحم", "اريحا", "أريحا", "طوباس",
                 "سلفيت", "القدس الشريف", "مدينة القدس", "غزة", "غزه", "حيفا", "يافا", "عكا", "الناصره", "الناصرة", "عمان الاردن",
                 "jenin", "ramallah", "tulkarm", "tulkarem", "qalqilya", "qalqilia", "hebron", "bethlehem", "jericho", "tubas",
                 "salfit", "jerusalem", "gaza", "haifa city", "nazareth", "amman"]

_BIDI = re.compile("[​-‏‪-‮⁦-⁩﻿]")
_DIAC = re.compile("[ً-ْٰـ]")
_PUNCT = re.compile(r"[\s\-_'’‘`().,/\\،؛:!?؟\"«»\[\]{}|+*#&;]+")


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFC", str(s or ""))
    s = _BIDI.sub("", s)
    s = _DIAC.sub("", s)
    s = re.sub("[أإآٱ]", "ا", s).replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").replace("ـ", "")
    s = s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    return _PUNCT.sub(" ", s.lower()).strip()


_LATIN_STOP = {"al", "el", "the", "an", "a", "of", "ad", "ar", "as", "at", "ash", "az", "ul"}


def core(t: str) -> str:
    """Canonical token: Arabic article removed ('المستشفى' -> 'مستشفي'), Latin articles dropped ('' = ignore)."""
    if t in _LATIN_STOP:
        return ""
    if t.startswith("ال") and len(t) > 3:
        t = t[2:]
    if len(t) > 3 and t.endswith("يه"):              # رفيدية / رفيديا, صيدليه / صيدليا: common spelling variants
        t = t[:-2] + "يا"
    return t


def variants(t: str) -> set:
    """Canonical forms of a QUERY token, allowing attached proclitics: و/ف + ب/ل/ك (+ ال): 'بشارع' -> {'بشارع','شارع'}."""
    out = {core(t)}
    s = t
    if len(s) > 3 and s[0] in "وف":
        s = s[1:]
        out.add(core(s))
    if len(s) > 3 and s[0] in "بلك":
        out.add(core(s[1:]))
        if s.startswith("لل") and len(s) > 4:
            out.add(core("ال" + s[2:]))
    out.discard("")
    return out


# type words (canonical) -> place type; a type word in the query must agree with the type of the matched place
TYPE_WORDS = {
    "street": {"شارع", "شوارع", "طريق", "street", "st", "road", "rd", "sharia", "avenue", "ave"},
    "hospital": {"مستشفي", "مشفي", "مستشفا", "hospital"},
    "pharmacy": {"صيدليه", "صيدلية", "pharmacy"},
    "primary_care": {"عياده", "مستوصف", "clinic", "مجمع"},
    "square": {"دوار", "ميدان", "ساحه", "roundabout", "circle", "square", "مفرق", "junction"},
    "university": {"جامعه", "حرم", "university", "campus", "كليه", "college"},
    "mosque": {"مسجد", "جامع", "mosque"},
    "school": {"مدرسه", "school"},
    "neighbourhood": {"حي", "حاره", "منطقه", "neighbourhood", "neighborhood", "district", "quarter"},
}
TYPE_WORDS = {t: {core(w) or w for w in ws} for t, ws in TYPE_WORDS.items()}
WORD_TYPE = {w: t for t, ws in TYPE_WORDS.items() for w in ws}
# words that never identify a place by themselves
STOP = {"انا", "عند", "في", "قرب", "جنب", "حد", "بجانب", "بالقرب", "قريب", "من", "علي", "الي", "الى", "لعند", "و", "مع", "هون",
        "هنا", "موجود", "موجوده", "هلا", "هلق", "حاليا", "الان", "هسا", "واقف", "واقفه", "ساكن", "ساكنه", "قاعد", "قاعده", "اللي",
        "بين", "near", "at", "in", "on", "by", "from", "to", "and", "i", "am", "im", "is", "my", "location", "currently", "now",
        "next", "close", "around", "beside", "behind", "opposite", "مقابل", "خلف", "ورا", "امام", "قدام", "مشي", "مشيا", "walk",
        "walking", "بدي", "اروح", "بروح", "كيف", "وين", "قديش", "شو", "where", "how", "what", "long", "does", "it", "take", "go",
        "get", "reach", "nearest", "اقرب", "is", "the", "a", "an", "of", "please", "لو", "سمحت", "ممكن", "the", "mean", "يعني",
        "الحرم",  # 'الحرم' alone is too vague; it is a type word in combination ("الحرم الجديد")
        # common words of questions that also occur inside shop names ("مني ماركت", "شركة الطيب", "شارع 6 متر")
        "طيب", "مني", "منا", "متر", "مترا", "امتار", "كيلو", "كيلومتر", "وقت", "دقيقه", "دقايق", "دقائق", "ساعه", "ربع", "نص", "نصف",
        "صيدليات", "عيادات", "مستشفيات", "مرافق", "مراكز", "قريبه", "قريبين", "بعيد", "بعيده", "مشيا", "ماشي", "ماشيه", "حدا", "فيه",
        "كمان", "هيك", "بس", "كل", "اي", "ايش", "انو", "هاد", "هاي", "هذا", "هذه", "عشان", "لاني", "شوي", "كثير", "المسافه", "مسافه",
        "زمن", "الزمن", "دقيقة", "minutes", "minute", "meters", "metres", "time", "far", "there", "here", "me", "us", "some", "any",
        "much", "many", "are", "there", "near", "nearby", "pharmacies", "clinics", "hospitals"}
STOP = {core(w) or w for w in STOP} | STOP
KIND_PRIORITY = {"facility": 0, "square": 1, "university": 2, "neighbourhood": 3, "landmark": 4, "street": 5, "locality": 6,
                 "settlement": 7}
KIND_AR = {"facility": "مرفق صحي", "street": "شارع", "square": "دوار/ميدان", "university": "جامعة/كلية", "neighbourhood": "حي",
           "landmark": "معلم", "locality": "تجمع سكاني (PCBS)", "settlement": "بلدة/قرية", "intersection": "تقاطع شارعين"}


def place_type(r) -> str | None:
    """Type of an index row in TYPE_WORDS terms (used to check a type word in the query)."""
    if r["kind"] == "facility":
        return r["category"]
    if r["kind"] in ("street", "square", "university", "neighbourhood"):
        return r["kind"]
    sub = str(r["subtype"] or "")
    if "place_of_worship" in sub:
        return "mosque"
    if "school" in sub:
        return "school"
    if r["kind"] in ("locality", "settlement"):
        return "neighbourhood"
    return None


class PlaceIndex:
    _inst = None
    _lock = threading.Lock()

    @classmethod
    def get(cls) -> "PlaceIndex":
        with cls._lock:
            if cls._inst is None:
                cls._inst = PlaceIndex()
            return cls._inst

    def __init__(self):
        P = pyogrio.read_dataframe(INDEX, layer="places")
        S = pyogrio.read_dataframe(INDEX, layer="street_lines")
        self.P = P
        self.rows = [{k: (None if isinstance(v, float) and v != v else v) for k, v in r.items()}
                     for r in P.drop(columns="geometry").to_dict("records")]
        self.geom = P.geometry.values
        self.lines = dict(zip(S.place_id, S.geometry.values))
        self.by_id = {r["place_id"]: i for i, r in enumerate(self.rows)}
        self.names = []                  # (row index, name, canonical token tuple, is_alias)
        self.post = {}                   # canonical token -> set(row index)
        extra = self._runtime_aliases()
        for i, r in enumerate(self.rows):
            for nm, al in [(n, False) for n in json.loads(r["names_json"])] + [(n, True) for n in json.loads(r["aliases_json"])] + \
                    [(n, True) for n in extra.get(i, [])]:
                toks = tuple(x for x in (core(t) for t in normalize(nm).split()) if x)
                if not toks:
                    continue
                self.names.append((i, nm, toks, al))
                for t in toks:
                    self.post.setdefault(t, set()).add(len(self.names) - 1)
        self.exact = {}
        for k, (i, nm, toks, al) in enumerate(self.names):
            self.exact.setdefault(toks, []).append(k)
        self.vocab = sorted(self.post)
        self.df = {t: len({self.names[k][0] for k in ks}) for t, ks in self.post.items()}
        pts = np.array([[g.x, g.y] for g in self.geom])
        self.tree = shapely.STRtree(self.geom)
        self.pts = pts
        self.outside = [(normalize(n), n) for n in OUTSIDE_NAMES]

    def _runtime_aliases(self) -> dict:
        """Aliases added to place_aliases.csv after the index was built (no rebuild needed). A target is a place_id or
        'osmref:<type>/<id>' = the index row built from that OSM object (e.g. a named road way). Never coordinates."""
        import csv
        out = {}
        if not ALIASES.exists():
            return out
        by_ref = {}
        for i, r in enumerate(self.rows):
            if r.get("osm_ref"):
                by_ref.setdefault(r["osm_ref"], i)
        for a in csv.DictReader(open(ALIASES, encoding="utf-8")):
            t = (a.get("target") or "").strip()
            i = by_ref.get(t[7:]) if t.startswith("osmref:") else self.by_id.get(t)
            if i is None:
                continue
            known = set(json.loads(self.rows[i]["names_json"])) | set(json.loads(self.rows[i]["aliases_json"]))
            if a["alias"] not in known:
                out.setdefault(i, []).append(a["alias"])
        return out

    # ------------------------------------------------------------------ matching
    def _distinct(self, t):
        return t not in WORD_TYPE and t not in STOP and not t.isdigit() and len(t) > 1

    def match_tokens(self, qtoks: list[set], method="exact"):
        """Best place matches for one contiguous token sequence (each token = set of canonical variants).
        Returns list of (score, name_idx, used_variant_tokens)."""
        qtoks = [v for v in qtoks if v]                                   # "al" in "Omar Al-Mukhtar" (article, no variant)
        if not qtoks:
            return []
        dist = [v for v in qtoks if all(self._distinct(x) for x in v)]   # 'بشارع' (= ب + شارع) is a type word, not a name
        if not dist:
            # a name made only of type words ("شارع الجامعة"): exact name match only
            import itertools
            ks = set()
            if len(qtoks) <= 4:
                for combo in itertools.product(*[sorted(v) for v in qtoks]):
                    ks |= set(self.exact.get(tuple(combo), []))
            return [(0.97 if self.names[k][3] else 1.0, k, set(self.names[k][2])) for k in ks]
        cand = None
        for v in dist:
            s = set().union(*[self.post.get(x, set()) for x in v])
            cand = s if cand is None else cand & s
            if not cand:
                return []
        qtypes = {WORD_TYPE[x] for v in qtoks for x in v if x in WORD_TYPE}
        out = []
        for k in cand:
            i, nm, ntoks, al = self.names[k]
            r = self.rows[i]
            nset = set(ntoks)
            used = set()
            ok = True
            for v in qtoks:
                hit = v & nset
                if hit:
                    used |= hit
                    continue
                types = {WORD_TYPE[x] for x in v if x in WORD_TYPE}
                if types and (place_type(r) in types):
                    continue                       # a type word that agrees with the place type ('دوار' for a roundabout)
                if any(x in STOP for x in v):
                    continue
                ok = False
                break
            if not ok:
                continue
            ptype = place_type(r)
            if qtypes and ptype not in qtypes and not (qtypes & {WORD_TYPE[t] for t in ntoks if t in WORD_TYPE}):
                continue                           # e.g. 'دوار الشهداء' must not match 'قاعة الشهداء' (a hall)
            ncore = [t for t in ntoks if t not in STOP]
            cov = len(used) / max(len(set(ncore)), 1)
            if cov >= 0.999 and len(used) == len(set(ncore)):
                score = 0.97 if al else 1.0
            else:
                score = 0.55 + 0.35 * cov
            if qtypes and ptype in qtypes:
                score += 0.03
            if qtypes and ptype not in qtypes and not (ntoks and WORD_TYPE.get(ntoks[0]) in qtypes):
                score -= 0.15                      # (no penalty when the name itself starts with the type word: 'دوار الشهداء')
            out.append((round(score, 4), k, used))
        return out

    def find_mention(self, toks: list[str], method="exact"):
        """Longest/best place mention inside a token list. Returns dict or None."""
        var = [variants(t) for t in toks]
        is_type = [any(x in WORD_TYPE for x in v) for v in var]
        best = None
        n = len(toks)
        for i in range(n):
            if i > 0 and is_type[i - 1]:
                continue                         # an adjacent type word belongs to the mention ("دوار الشهداء")
            for j in range(min(n, i + 9), i, -1):
                if j < n and is_type[j] and not all(is_type[i:j]):
                    continue                     # ... also when it follows the name ("Martyrs Square", "Rafidia Hospital")
                seg = var[i:j]
                if not any(all(self._distinct(x) for x in v) for v in seg) and not all(is_type[i:j]):
                    continue
                m = self.match_tokens(seg)
                if not m:
                    continue
                nd = sum(1 for v in seg if all(self._distinct(x) for x in v))
                top = max(s for s, _, _ in m)
                key = (nd, top, j - i)
                if best is None or key > best["key"]:
                    best = {"key": key, "i": i, "j": j, "matches": m}
        return best

    def fuzzy_tokens(self, toks: list[str]):
        """Replace unknown distinctive tokens by close vocabulary tokens (typos). Returns (new tokens, min ratio, changes)."""
        out, ratios, changes = [], [], []
        for t in toks:
            v = variants(t)
            if any(x in self.post or not self._distinct(x) for x in v):
                out.append(t)
                continue
            best = (0.0, None)
            for x in v:
                if len(x) < 3:
                    continue
                for c in difflib.get_close_matches(x, self.vocab, n=3, cutoff=FUZZY_SUGGEST):
                    r = difflib.SequenceMatcher(None, x, c).ratio()
                    if r > best[0]:
                        best = (r, c)
            if best[1]:
                out.append(best[1])
                ratios.append(best[0])
                changes.append((t, best[1], round(best[0], 3)))
            else:
                out.append(t)
        return out, (min(ratios) if ratios else 1.0), changes

    # ------------------------------------------------------------------ records
    def rec(self, i, score=None, method=None, matched_name=None):
        r = self.rows[i]
        return {"place_id": r["place_id"], "name_ar": r["name_ar"], "name_en": r["name_en"], "matched_name": matched_name,
                "kind": r["kind"], "kind_ar": KIND_AR.get(r["kind"]), "subtype": r["subtype"], "category": r["category"],
                "fac_id": r["fac_id"], "lon": r["lon"], "lat": r["lat"], "approximate": bool(r["approximate"]),
                "extent_m": r["extent_m"], "length_m": r["length_m"], "in_study_area": bool(r["in_study_area"]),
                "in_coverage": bool(r["in_coverage"]), "source": r["source"], "osm_ref": r["osm_ref"],
                "confidence": None if score is None else round(min(score, 1.0), 3), "match_method": method}

    def label(self, rec):
        return rec.get("name_ar") or rec.get("name_en") or rec.get("matched_name")

    def _dedupe(self, ms):
        """Same place in two sources (e.g. PCBS locality + OSM village node, or two OSM nodes of one name close together)."""
        keep = []
        for s, k, u in sorted(ms, key=lambda x: (-x[0], KIND_PRIORITY.get(self.rows[self.names[x[1]][0]]["kind"], 9))):
            i = self.names[k][0]
            if any(self.names[k2][0] == i for _, k2, _ in keep):
                continue
            dup = False
            for _, k2, _ in keep:
                j = self.names[k2][0]
                same_name = normalize(self.names[k][1]) == normalize(self.names[k2][1]) or \
                    {normalize(self.label(self.rec(i)) or "")} & {normalize(self.label(self.rec(j)) or "")}
                d = float(np.hypot(*(self.pts[i] - self.pts[j])))
                ki, kj = self.rows[i]["kind"], self.rows[j]["kind"]
                areas = {"locality", "settlement", "neighbourhood"}
                if ki != kj and not (ki in areas and kj in areas):
                    continue                     # a pharmacy called "الضاحية" is not the neighbourhood الضاحية
                lim = 1500 if {ki, kj} & areas else 150
                if same_name and d <= lim:
                    dup = True
                    break
            if not dup:
                keep.append((s, k, u))
        return keep

    def resolve_tokens(self, toks: list[str], allow_fuzzy=True, near_street=None):
        """Resolve a span of tokens (one place reference). Returns a resolution dict."""
        text = " ".join(toks)
        nt = normalize(text)
        for on, orig in self.outside:
            if re.search(rf"(^| )[وفبل]?{re.escape(on)}( |$)", nt) or any(re.fullmatch(rf"[وفبل]?{re.escape(on)}", t) for t in nt.split()):
                return {"status": "outside_coverage", "query_text": text, "known_outside_city": orig,
                        "message": "known city outside the study area (not in the downloaded data; no coordinates used)"}
        method = "exact"
        m = self.find_mention(toks)
        fuzzy_info = None
        if m is None and allow_fuzzy:
            ft, ratio, changes = self.fuzzy_tokens(toks)
            if changes:
                m = self.find_mention(ft)
                if m is not None:
                    method, fuzzy_info = "fuzzy", {"ratio": ratio, "changes": changes}
                    m["matches"] = [(s * ratio, k, u) for s, k, u in m["matches"]]
        if m is None:
            return {"status": "unknown", "query_text": text, "suggestions": self.suggest(toks)}
        ms = m["matches"]
        top = max(s for s, _, _ in ms)
        ms = [x for x in ms if x[0] >= top - 0.04]
        # a second street in the span -> intersection request ("تقاطع شارع فيصل مع شارع حيفا")
        ms = self._dedupe(ms)
        if near_street is not None:
            line = self.lines.get(near_street)
            if line is not None:
                close = [x for x in ms if self.geom[self.names[x[1]][0]].distance(line) <= 250]
                ms = close or ms
        mention = " ".join(toks[m["i"]:m["j"]])
        has_type = any(x in WORD_TYPE for t in toks[m["i"]:m["j"]] for x in variants(t))
        kinds = {self.rows[self.names[k][0]]["kind"] for _, k, _ in ms}
        if not has_type and kinds & {"locality", "settlement", "neighbourhood"} and "facility" in kinds:
            ms = [x for x in ms if self.rows[self.names[x[1]][0]]["kind"] != "facility"]   # "ساكن بالضاحية" = the area
        recs = [self.rec(self.names[k][0], s, method + ("_alias" if self.names[k][3] else ""), self.names[k][1]) for s, k, _ in ms]
        base = {"query_text": text, "mention": mention, "span": [m["i"], m["j"]], "fuzzy": fuzzy_info}
        if len(recs) > 1:
            return {**base, "status": "ambiguous", "options": recs[:8], "n_matches": len(recs)}
        r = recs[0]
        if method == "fuzzy" and (fuzzy_info["ratio"] < FUZZY_ACCEPT):
            return {**base, "status": "unknown", "suggestions": [r]}
        if (r["confidence"] or 0) < PARTIAL_ACCEPT:
            return {**base, "status": "unknown", "suggestions": recs[:4], "reason": "partial_match_only"}
        return {**base, **self.finalize(r)}

    def finalize(self, r):
        """Decide whether a single matched place can stand for a point (origin/destination)."""
        if not r["in_coverage"]:
            return {"status": "outside_coverage", "place": r}
        if r["kind"] == "street" and (r["extent_m"] or 0) > LONG_STREET_M:
            return {"status": "needs_detail", "place": r, "reason": "long_street", "options": self.along_street(r["place_id"])}
        if r["kind"] in ("locality", "settlement") and ((r["extent_m"] or 0) > LARGE_AREA_M or
                                                        (r["kind"] == "settlement" and str(r["subtype"]) in ("city", "town"))):
            return {"status": "needs_detail", "place": r, "reason": "large_area", "options": []}
        return {"status": "resolved", "place": r}

    def along_street(self, pid, k=6):
        """Landmarks close to a street (ordered along it) + named crossing streets: choices for 'where on this street?'."""
        line = self.lines.get(pid)
        if line is None:
            return []
        imp = {"university": 0, "facility": 1, "square": 2, "neighbourhood": 3, "landmark": 5}
        idx = self.tree.query(line.buffer(NEAR_STREET_M + 300), predicate="intersects")
        cand = []
        for i in idx:
            r = self.rows[i]
            if r["kind"] not in imp or not r["in_coverage"]:
                continue
            if self.geom[i].distance(line) > NEAR_STREET_M + (r["extent_m"] or 0) / 2:
                continue                       # campuses: their point is the campus centre, so allow half their size
            sub = str(r["subtype"] or "")
            w = imp[r["kind"]] + (0 if any(s in sub for s in ("university", "hospital", "place_of_worship", "townhall", "school",
                                                               "mini_roundabout", "roundabout", "public_building")) else 2)
            if r["kind"] == "facility" and r["category"] != "hospital":
                w += 2
            cand.append((w, line.project(self.geom[i]), i))
        cand.sort()
        chosen, pos = [], []
        for w, d, i in cand:
            if all(abs(d - p) > 120 for p in pos):
                chosen.append((d, i))
                pos.append(d)
            if len(chosen) >= k - 2:
                break
        out = [self.rec(i, None, "near_street") for d, i in sorted(chosen)]
        # crossing named streets -> intersections
        crosses = []
        for pid2, g2 in self.lines.items():
            if pid2 == pid or not g2.intersects(line):
                continue
            x = g2.intersection(line)
            if x.is_empty:
                continue
            r2 = self.rows[self.by_id[pid2]]
            crosses.append((-(r2["length_m"] or 0), pid2, x))
        for _, pid2, x in sorted(crosses)[:2]:
            pt = x if x.geom_type == "Point" else shapely.centroid(x)
            ll = to4326(pt)
            r2 = self.rec(self.by_id[pid2])
            out.append({**self.intersection_rec(pid, pid2, pt), "lon": round(ll.x, 7), "lat": round(ll.y, 7)})
        return out

    def intersection_rec(self, a, b, pt):
        ra, rb = self.rec(self.by_id[a]), self.rec(self.by_id[b])
        ll = to4326(pt)
        return {"place_id": f"intersection:{a}|{b}", "name_ar": f"تقاطع {self.label(ra)} مع {self.label(rb)}",
                "name_en": f"{ra.get('name_en') or self.label(ra)} / {rb.get('name_en') or self.label(rb)}", "matched_name": None,
                "kind": "intersection", "kind_ar": KIND_AR["intersection"], "subtype": "street_intersection", "category": None,
                "fac_id": None, "lon": round(ll.x, 7), "lat": round(ll.y, 7), "approximate": False, "extent_m": 0.0,
                "length_m": None, "in_study_area": None, "in_coverage": True, "source": "computed: intersection of the two OSM "
                "street geometries (Phase 1 Inclusive network, EPSG:28191)", "osm_ref": None, "confidence": 1.0,
                "match_method": "intersection"}

    def intersection(self, pa, pb):
        la, lb = self.lines.get(pa), self.lines.get(pb)
        if la is None or lb is None:
            return None
        x = la.intersection(lb)
        if x.is_empty:
            x = la.buffer(15).intersection(lb)
            if x.is_empty:
                return {"status": "unknown", "reason": "streets_do_not_meet"}
        pts = [g for g in getattr(x, "geoms", [x])]
        cents = [shapely.centroid(g) for g in pts]
        clusters = []
        for c in cents:
            for cl in clusters:
                if c.distance(cl[0]) < 100:
                    cl.append(c)
                    break
            else:
                clusters.append([c])
        if len(clusters) > 1:
            return {"status": "ambiguous", "reason": "streets_meet_several_times",
                    "options": [self.intersection_rec(pa, pb, cl[0]) for cl in clusters[:5]]}
        return {"status": "resolved", "place": self.intersection_rec(pa, pb, clusters[0][0])}

    def suggest(self, toks, k=4):
        ft, ratio, changes = self.fuzzy_tokens(toks)
        if not changes:
            return []
        m = self.find_mention(ft)
        if m is None:
            return []
        ms = self._dedupe([(s * ratio, kk, u) for s, kk, u in m["matches"]])
        return [self.rec(self.names[kk][0], s, "fuzzy_suggestion", self.names[kk][1]) for s, kk, _ in sorted(ms, key=lambda x: -x[0])[:k]]

    def near(self, rec, k=1):
        return rec


# ====================================================================== question parsing (roles)
SELF_CUES = [r"انا", r"احنا", r"نحن", r"موقعي", r"مكاني", r"i am", r"i m", r"im", r"we are", r"my location is", r"i'm",
             # verbs that state where the speaker is, without "انا" ("لا، هلق صرت عند دوار عصيرة"); a preposition must follow
             r"صرت", r"صرنا", r"وصلت", r"وصلنا", r"موجود", r"موجوده", r"قاعد", r"قاعده", r"واقف", r"واقفه", r"ساكن", r"ساكنه"]
SELF_FILL = {"موجود", "موجوده", "هلا", "هلق", "هلاء", "هلأ", "حاليا", "الان", "هسا", "هسه", "واقف", "واقفه", "ساكن", "ساكنه",
             "قاعد", "قاعده", "هون", "هنا", "هو", "ماشي", "ماشيه", "صرت", "صار", "صرنا", "بعدني", "لسا", "لسه", "currently", "now", "right", "standing", "staying", "located", "is"}
SELF_PREP = {"في", "ب", "عند", "جنب", "قرب", "حد", "بجانب", "بالقرب", "قريب", "علي", "على", "near", "at", "in", "on", "by",
             "next", "close", "around", "beside", "behind", "opposite", "مقابل", "خلف", "ورا", "امام", "قدام", "منطقه",
             "قريبه", "قريبين", "قريبات", "جمب", "بجنب", "حدا", "مقابيل", "بوجه", "قبال"}
PROX_LINK = {"من", "to", "of", "ل"}          # "قريبة من", "close to", "next to"
PROXIMITY = {"قريب", "قريبه", "قريبين", "قريبات", "بالقرب", "قرب", "جنب", "جمب", "بجنب", "بجانب", "حد", "حدا", "مقابل",
             "near", "close", "next", "beside"}
# a part of a place ("المدخل الرئيسي لجامعة ...", "main gate of ...") - the index has points for places, not their gates
PART_WORDS = {"مدخل", "بوابه", "باب", "مخرج", "بوابات", "مداخل", "entrance", "gate", "door", "exit"}
PART_ADJ = {"رئيسي", "رئيسيه", "خلفي", "خلفيه", "امامي", "اماميه", "شمالي", "جنوبي", "شرقي", "غربي", "جانبي", "ثاني", "اول",
            "main", "back", "front", "north", "south", "east", "west", "side"}
CITY_WORDS = {"مدينه", "city", "town"}
PART_WORDS = {core(normalize(w)) for w in PART_WORDS}
PART_ADJ = {core(normalize(w)) for w in PART_ADJ}
CTX_PREP = {"في", "داخل", "in", "within", "بمدينه", "بمدينة"}
END_WORDS = {"كيف", "وين", "اين", "قديش", "قداش", "شو", "ايش", "كم", "هل", "بدي", "بدنا", "بقدر", "ممكن", "اقرب", "ما", "ماذا",
             "where", "how", "what", "which", "can", "could", "is", "are", "show", "find", "nearest", "closest", "and", "طيب",
             "فيه", "في", "بدك", "لاوصل", "اوصل", "بوصل", "اروح", "بروح", "مشي", "walk", "walking", "to", "يعني", "لما", "اذا"}
LOCATE_CUES = {"وين", "اين", "مكان", "موقع", "where", "location", "عنوان", "address", "locate"}
ROUTE_WORDS = ("كيف بروح", "كيف اروح", "كيف اوصل", "كيف بوصل", "طريق", "مسار", "اوصل", "بوصل", "اصل", "لاوصل", "الوصول", "امشي",
               "بمشي", "مشي", "قديش", "كم دقيقه", "كم يستغرق", "المسافه", "مسافه", "بعيد", "how long", "how far", "route", "walk",
               "get to", "go to", "reach", "distance", "directions", "way to")
NEAREST_WORDS = ("اقرب", "nearest", "closest", "اقرب واحد")


def _tok_spans(text: str):
    """Normalized tokens with their character span in the ORIGINAL text."""
    out = []
    for m in re.finditer(r"[^\s\-_'’‘`().,/\\،؛:!?؟\"«»\[\]{}|+*#&;]+", text):
        n = normalize(m.group())
        if n:
            for k, part in enumerate(n.split()):
                out.append((part, m.start(), m.end()))
    return out


def _clauses(ts):
    """Split token list into clauses at punctuation in the original text: returns list of (start, end) token indexes."""
    return None


def parse_question(text: str, forced: dict | None = None) -> dict:
    """Find and resolve origin / destination / 'where is' target in a question. Deterministic."""
    ix = PlaceIndex.get()
    ts = _tok_spans(text)
    toks = [t for t, _, _ in ts]
    n = len(toks)
    nq = " " + normalize(text) + " "
    # clause boundaries: punctuation between tokens
    bounds = set()
    for k in range(1, n):
        gap = text[ts[k - 1][2]:ts[k][1]]
        if re.search(r"[،,؟?.!;:\n]", gap):
            bounds.add(k)
    out = {"origin": None, "destination": None, "target": None, "origin_kind": None, "remove": [], "cues": []}

    def span_after(k, stop_on_dest=True):
        j = k
        part = k < n and core(normalize(toks[k])) in PART_WORDS
        while j < n and (j == k or j not in bounds):
            t = toks[j]
            if j > k and (t in END_WORDS or (stop_on_dest and not part and _dest_cue(t) and j > k + 1)):
                break
            j += 1
        return k, j

    def with_qualifier(s, e, r):
        """'جامعة النجاح الوطنية، الحرم القديم' : an ambiguous place followed by a short clause that names which one."""
        if r.get("status") not in ("ambiguous",) or e >= n or e not in bounds:
            return s, e, r
        _, e2 = span_after(e, stop_on_dest=False)
        e3 = e2
        while e3 < n and e3 not in bounds and toks[e3] not in END_WORDS - CTX_PREP:
            e3 += 1                            # '... الحرم القديم في نابلس' : include a trailing 'في <city>' context
        if e3 > e2 and strip_city_context(toks[e:e3])[1]:
            e2 = e3
        q_toks, _ctx = strip_city_context(toks[e:e2])
        if not (0 < len(q_toks) <= 4):
            return s, e, r
        r2 = resolve_span(toks[s:e] + q_toks)
        if r2.get("status") in ("resolved", "needs_confirmation", "needs_detail"):
            return s, e2, r2                   # e2 covers the whole clause, incl. a trailing 'في نابلس' context
        return s, e, r

    def refine_near(e, r):
        """'أنا في رفيديا، قريب من مستشفى رفيديا' : an area followed by 'near <landmark>' -> the landmark is more precise."""
        if e >= n or e not in bounds:
            return e, r
        j = e
        if j < n and (toks[j] in PROXIMITY or (toks[j][:1] == "و" and toks[j][1:] in PROXIMITY)):
            j += 1
            while j < n and toks[j] in PROX_LINK | PROXIMITY:
                j += 1
            s2, e2 = span_after(j)
            if e2 > s2:
                r2 = resolve_span(toks[s2:e2])
                if r2.get("status") in ("resolved", "needs_confirmation") and \
                        (r2.get("place") or {}).get("kind") not in ("locality", "settlement", "neighbourhood"):
                    return e2, r2
        return e, r

    # ---- 1. "between A and B"
    for k, t in enumerate(toks):
        if t in ("بين", "between"):
            s = k + 1
            while s < n and toks[s] in ("is", "are", "the", "هو", "هي", "بالضبط"):
                s += 1                         # "where is X" / "وين هو X"
            e = s
            while e < n and e not in bounds and toks[e] not in END_WORDS - {"and"}:
                e += 1
            seg = toks[s:e]
            for c in range(1, len(seg)):
                a_t, b_t = seg[:c], seg[c:]
                if b_t and (b_t[0] in ("و", "and") or (b_t[0].startswith("و") and len(b_t[0]) > 2)):
                    b2 = b_t[1:] if b_t[0] in ("و", "and") else [b_t[0][1:]] + b_t[1:]
                    ra, rb = ix.resolve_tokens(a_t), ix.resolve_tokens(b2)
                    if ra["status"] != "unknown" and rb["status"] != "unknown":
                        out.update(origin=ra, destination=rb, origin_kind="trip")
                        out["remove"].append((ts[k][1], ts[e - 1][2]))
                        out["cues"].append("between")
                        break
            if out["origin"]:
                break
    # ---- 2. "from X to Y" / "من X لـ Y"
    if out["origin"] is None:
        for k, t in enumerate(toks):
            if t in ("من", "from") and k + 1 < n and toks[k + 1] not in ("موقعي", "هنا", "هون", "here", "my", "مكاني") \
                    and not (k > 0 and toks[k - 1] in PROXIMITY):
                s = k + 1
                e = s
                while e < n and e not in bounds and not (_dest_cue(toks[e]) and e > s) and toks[e] not in (END_WORDS - {"to"}):
                    e += 1
                if e < n and (_dest_cue(toks[e]) or toks[e] == "to"):
                    r = resolve_span(toks[s:e])
                    if r["status"] != "unknown" or (e - s) <= 4:
                        if r["status"] == "unknown" and not _looks_like_place(toks[s:e]):
                            continue
                        out.update(origin=r, origin_kind="trip")
                        out["remove"].append((ts[k][1], ts[e - 1][2]))
                        out["cues"].append("from")
                        break
    # ---- 3. self location: "انا عند X" / "I am near X"
    if out["origin"] is None:
        for k, t in enumerate(toks):
            hit = None
            for cue in SELF_CUES:
                cw = cue.split()
                if toks[k:k + len(cw)] == cw:
                    hit = len(cw)
                    break
            if not hit:
                continue
            if toks[k] in ("موقعي", "مكاني") and k > 0 and toks[k - 1] in ("من", "حول", "حوالين", "قرب", "عند", "ل", "الى"):
                continue                           # "من موقعي" = the current point, not a new place description
            j = k + hit
            saw_is = False
            while j < n and toks[j] in SELF_FILL:
                saw_is |= toks[j] in ("هو", "is")
                j += 1
            if j >= n:
                continue
            first = toks[j]
            if first in SELF_PREP:
                j += 1
                while j < n and toks[j] in SELF_PREP | SELF_FILL | PROX_LINK:
                    j += 1
            elif not (first[0] in "بف" and len(first) > 3) and not (toks[k] in ("موقعي", "مكاني") and saw_is):
                continue
            s, e = span_after(j)
            if e <= s:
                continue
            r = resolve_span(toks[s:e])
            s, e, r = with_qualifier(s, e, r)
            if r.get("status") == "resolved" and (r.get("place") or {}).get("kind") in ("locality", "settlement", "neighbourhood") \
                    or r.get("status") in ("needs_detail",):
                e, r = refine_near(e, r)
            out.update(origin=r, origin_kind="self")
            out["remove"].append((ts[k][1], ts[e - 1][2]))
            out["cues"].append("self")
            break
    # ---- 4. destination (named facility / place) in the rest of the question
    removed = set()
    for a, b in out["remove"]:
        removed |= {i for i, (_, s0, e0) in enumerate(ts) if s0 >= a and e0 <= b}
    rest_idx = [i for i in range(n) if i not in removed]
    is_locate = any(toks[i] in LOCATE_CUES for i in rest_idx) and not any(w in nq for w in NEAREST_WORDS)
    if out["destination"] is None and rest_idx:
        # contiguous runs of remaining tokens, split at clause bounds
        runs, cur = [], []
        for i in rest_idx:
            if cur and (i != cur[-1] + 1 or i in bounds):
                runs.append(cur)
                cur = []
            cur.append(i)
        if cur:
            runs.append(cur)
        best = None
        for run in runs:
            rt = [toks[i] for i in run]
            bare = [w for w in rt if normalize(w) not in CTX_PREP and core(normalize(w)) not in CITY_WORDS]
            if bare and tuple(core(normalize(w)) for w in bare) in _ctx_names() and \
                    (out["origin"] is not None or len(bare) < len(rt)):
                continue                       # 'في مدينة نابلس' after a place: city context, not a destination
            rt2, _ctx = strip_city_context(rt)
            if len(rt2) < len(rt):
                run, rt = run[:len(rt2)], rt2
            m = ix.find_mention(rt)
            if m is None:
                continue
            seg_idx = run[m["i"]:m["j"]]
            if not seg_idx:
                continue
            first, prev = toks[seg_idx[0]], (toks[seg_idx[0] - 1] if seg_idx[0] > 0 else "")
            cued = prev in ("الي", "الى", "لعند", "to", "towards", "عند", "مكان", "موقع", "وين", "اين", "where", "is") or \
                (first[:1] == "ل" and core(first[1:]) in WORD_TYPE)
            if m["key"][1] < (0.7 if cued else 0.8):
                continue                       # a partial match without a cue word is not taken as a destination
            # skip mentions that are only a facility type word + generic adjective ("اقرب مستشفى")
            r = ix.resolve_tokens([toks[i] for i in seg_idx], allow_fuzzy=False)
            if r["status"] == "unknown":
                continue
            key = (m["key"][0], m["key"][1])
            if best is None or key > best[0]:
                best = (key, r, seg_idx)
        if best is not None:
            _, r, seg_idx = best
            if is_locate and out["origin"] is None:
                out["target"] = r
            else:
                out["destination"] = r
            out["remove"].append((ts[seg_idx[0]][1], ts[seg_idx[-1]][2]))
        elif is_locate and out["origin"] is None:
            # "وين X؟" with an unknown X: report it as unknown instead of answering something else
            k = next(i for i in rest_idx if toks[i] in LOCATE_CUES)
            s = k + 1
            while s < n and toks[s] in ("is", "are", "the", "هو", "هي", "بالضبط"):
                s += 1                         # "where is X" / "وين هو X"
            e = s
            while e < n and e not in bounds and toks[e] not in END_WORDS:
                e += 1
            if e > s and _looks_like_place(toks[s:e]):
                out["target"] = ix.resolve_tokens(toks[s:e])
    if forced:
        for role, rec in forced.items():
            if rec:
                out[role] = {"status": "resolved", "place": rec, "query_text": rec.get("name_ar"), "forced": True}
                if role == "origin" and out["origin_kind"] is None:
                    out["origin_kind"] = "self"
    # residual question (location clauses removed) for the intent planner
    res = text
    for a, b in sorted(out["remove"], reverse=True):
        res = res[:a] + " " + res[b:]
    out["residual"] = re.sub(r"\s+", " ", re.sub(r"^[\s،,.]+", "", res)).strip()
    out["wants_route"] = any(w in nq for w in ROUTE_WORDS)
    out["wants_nearest"] = any(w in nq for w in NEAREST_WORDS)
    return out


def _ctx_names() -> set:
    """Canonical token tuples of the study localities (and 'نابلس'): when written after a place they are context
    ("دوار الشهداء بنابلس" = the roundabout, in Nablus), not the place itself."""
    ix = PlaceIndex.get()
    if getattr(ix, "_ctx", None) is None:
        out = {("نابلس",), ("nablus",)}
        for r in ix.rows:
            if r["kind"] == "locality":
                for nm in json.loads(r["names_json"]) + json.loads(r["aliases_json"]):
                    t = tuple(x for x in (core(w) for w in normalize(nm).split()) if x)
                    if t:
                        out.add(t)
        ix._ctx = out
    return ix._ctx


def strip_city_context(toks: list[str]) -> tuple[list[str], str | None]:
    """Remove a trailing locality / city name ('بنابلس', 'في نابلس', 'in Nablus', 'بمخيم بلاطة') when something else
    remains to be resolved. Returns (tokens without the context, context text)."""
    ix = PlaceIndex.get()
    ctx = _ctx_names()
    nt = [normalize(w) for w in toks]
    fm = ix.find_mention(nt)
    if fm and fm["i"] == 0 and fm["j"] == len(nt) and max(sc for sc, _, _ in fm["matches"]) >= 0.97:
        return toks, None                        # the whole phrase is a place name ('مخيم بلاطة', 'شارع نابلس ...')
    for L in (3, 2, 1):
        if len(toks) <= L:
            continue
        cand = toks[-L:]
        keys = {tuple(core(normalize(w)) for w in cand)}
        first = normalize(cand[0])
        for pre in ("ب", "ف", "و", "ل"):
            if first.startswith(pre) and len(first) > 3:
                keys.add(tuple([core(first[1:])] + [core(normalize(w)) for w in cand[1:]]))
        if not keys & ctx:
            continue
        if any(tuple(core(normalize(w)) for w in toks[-k:]) in ctx for k in range(L + 1, min(len(toks), 4) + 1)):
            continue                             # 'بلاطة' inside 'مخيم بلاطة': part of a longer locality name
        rest = toks[:-L]
        while rest and (normalize(rest[-1]) in CTX_PREP or core(normalize(rest[-1])) in CITY_WORDS):
            rest = rest[:-1]
        if rest and all(core(normalize(w)) in PART_WORDS | PART_ADJ | {""} for w in rest):
            continue                             # 'مدخل مخيم بلاطة': the locality is the place itself, not context
        if rest and any(ix._distinct(core(normalize(w))) or core(normalize(w)) in WORD_TYPE for w in rest) and \
                any(ix._distinct(core(normalize(w))) for w in rest):
            return rest, " ".join(cand)
    return toks, None


def _part_of_place(toks: list[str]) -> dict | None:
    """'المدخل الرئيسي لجامعة النجاح ...' / 'main gate of X': resolve X; the exact entrance is not in the data,
    so the answer asks the user to confirm X's point as an approximate location (never invents an entrance point)."""
    c = [core(normalize(w)) for w in toks]
    p0 = 0
    while p0 < len(toks) and (c[p0] == "" or c[p0] in PART_ADJ) and p0 < 3:
        p0 += 1                                  # English order: 'the main gate of ...'
    if p0 >= len(toks) or c[p0] not in PART_WORDS:
        return None
    ix = PlaceIndex.get()
    m, target, construct = None, None, False
    for i in range(p0 + 1, len(toks)):
        t = normalize(toks[i])
        if t in ("of", "تبع", "تاع", "تبعت", "تبعه", "تبعها"):
            m, target = i, toks[i + 1:]
            break
        if t.startswith("لل") and len(t) > 3:
            m, target = i, ["ال" + t[2:]] + toks[i + 1:]
            break
        if t.startswith("ل") and len(t) > 3:
            m, target = i, [t[1:]] + toks[i + 1:]
            break
        if core(t) not in PART_ADJ:
            # construct form 'مدخل الحرم الجديد' (= entrance of ...), unless the whole phrase is itself a mapped name
            # ('باب الساحة', a street called 'المدخل الرئيسي')
            fm = ix.find_mention(toks)
            if fm and fm["i"] == 0 and max(sc for sc, _, _ in fm["matches"]) >= 0.97:
                return None
            m, target, construct = i, toks[i:], True
            break
    if not target:
        return None
    inner = resolve_span(target)
    part = " ".join(toks[:m])
    if construct and inner.get("status") not in ("resolved", "ambiguous"):
        return None                              # not clearly '<part> of <place>': resolve the phrase as written
    if inner.get("status") != "resolved":
        return {**inner, "part": part}
    rec = inner["place"]
    # a mapped place carrying the part's name close to X (e.g. a road named "المدخل الرئيسي") is offered as well
    near = []
    pw = {core(normalize(w)) for w in toks[:m]} & PART_WORDS
    lim = float(rec.get("extent_m") or 0) / 2 + 200
    x0 = ix.pts[ix.by_id[rec["place_id"]]]
    for i, r in enumerate(ix.rows):
        if r["kind"] in ("street", "landmark") and r.get("in_coverage"):
            nt = {core(w) for w in normalize(r.get("name_ar") or r.get("name_en") or "").split()}
            if pw & nt and float(np.hypot(*(ix.pts[i] - x0))) <= lim:
                near.append(ix.rec(i, 1.0, "part_name_near_place", r.get("name_ar") or r.get("name_en")))
    return {"status": "needs_confirmation", "reason": "part_of_place", "part": part, "place": rec,
            "options": [rec] + near[:3], "query_text": " ".join(toks), "mention": " ".join(toks)}


def resolve_span(toks: list[str]) -> dict:
    """One place reference written in a clause: intersection, street + landmark on it, or a single place."""
    ix = PlaceIndex.get()
    toks, ctx = strip_city_context(toks)
    pp = _part_of_place(toks)
    if pp is not None:
        return {**pp, **({"context": ctx} if ctx else {})}
    r = _intersection_request(toks)
    if r is not None:
        return r
    res = ix.resolve_tokens(toks)
    if res.get("status") in ("needs_detail", "ambiguous") and res.get("span"):
        i, j = res["span"]
        rest = toks[:i] + toks[j:]
        streets = [o for o in ([res.get("place")] + (res.get("options") or [])) if o and o.get("kind") == "street"]
        if rest and streets and _looks_like_place(rest):
            r2 = ix.resolve_tokens(rest, allow_fuzzy=False, near_street=streets[0]["place_id"])
            if r2.get("status") in ("resolved", "ambiguous"):
                r2["on_street"] = streets[0]
                return r2
    return res


def _dest_cue(t: str) -> bool:
    return t in ("الي", "الى", "لعند", "to", "towards", "toward", "لل") or (t.startswith("لل") and len(t) > 3) or \
        (t.startswith("ل") and len(t) > 3 and not t.startswith("لا") and t not in ("لكن", "لسه", "لما", "ليش"))


def _looks_like_place(toks):
    ix = PlaceIndex.get()
    d = [t for t in toks if ix._distinct(core(t))]
    return 0 < len(d) <= 5


def resolve_name(text: str, near_street: str | None = None) -> dict:
    ix = PlaceIndex.get()
    toks = [t for t, _, _ in _tok_spans(text)]
    # "تقاطع A مع B" / "corner of A and B"
    r = _intersection_request(toks)
    if r is not None:
        return r
    if near_street:
        return ix.resolve_tokens(toks, near_street=near_street)
    return resolve_span(toks)


def _intersection_request(toks):
    ix = PlaceIndex.get()
    cues = {"تقاطع", "مفرق", "زاويه", "التقاء", "intersection", "corner", "junction", "crossing"}
    if not any(core(t) in cues or t in cues for t in toks):
        return None
    for c in range(1, len(toks)):
        if toks[c] in ("مع", "و", "and", "with", "&") or (toks[c].startswith("و") and len(toks[c]) > 2 and c > 1):
            a = [t for t in toks[:c] if core(t) not in cues and t not in cues]
            b = toks[c + 1:] if toks[c] in ("مع", "و", "and", "with", "&") else [toks[c][1:]] + toks[c + 1:]
            ma, mb = ix.find_mention(a), ix.find_mention(b)
            if not ma or not mb:
                continue
            sa = [ix.names[k][0] for s, k, _ in sorted(ma["matches"], key=lambda x: -x[0]) if ix.rows[ix.names[k][0]]["kind"] == "street"]
            sb = [ix.names[k][0] for s, k, _ in sorted(mb["matches"], key=lambda x: -x[0]) if ix.rows[ix.names[k][0]]["kind"] == "street"]
            sa, sb = list(dict.fromkeys(sa))[:3], list(dict.fromkeys(sb))[:3]
            first = None
            for ia in sa:
                for ib in sb:
                    r = ix.intersection(ix.rows[ia]["place_id"], ix.rows[ib]["place_id"])
                    if r and r["status"] != "unknown":
                        r["query_text"] = " ".join(toks)
                        return r
                    first = first or r
            if first:
                first["query_text"] = " ".join(toks)
                first["streets"] = [ix.rec(sa[0]), ix.rec(sb[0])] if sa and sb else []
                return first
    return None
