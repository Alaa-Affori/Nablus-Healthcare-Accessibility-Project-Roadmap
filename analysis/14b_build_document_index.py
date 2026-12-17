"""
RAG step 2 - cut the Nablus documents into searchable passages (read-only on data/raw).

  * text is read page by page, so every passage keeps its exact PDF page
  * only pages about health, access or walking are indexed (a municipal plan also covers waste, markets, ...)
  * contents lists and reference lists are skipped
  * WHO factsheet: only the "Nablus Closure" section; UNRWA pages: only the camp text, not the site menus
Output: data/processed/rag_index/{chunks.jsonl, index_manifest.json}. Safe to re-run: the index is derived data.
Run: .venv\\Scripts\\python.exe analysis\\14b_build_document_index.py
"""
import datetime as dt
import hashlib
import html
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf

P = Path(__file__).resolve().parents[1]
RAW = P / "data/raw/documents/2026-12-17"
OUT = P / "data/processed/rag_index"
# Checked by eye on the page images, 2026-12-17.
NOTES = {("nablus_municipality_plan_2023_2026", p): "مبلغ 20,500 ألف دولار يخص برنامج المرافق الصحية الجديدة كله، وتقدير المستشفى وحده "
         "20,000 ألف دولار (ص 78)." for p in (57, 58)}
NOTES.update({("camps_phc_access_study_2026", p): "المخيمات الثلاثة (عسكر وبلاطة ومخيم رقم 1) تقع في مدينة نابلس (ص 3)." for p in (1, 5, 8)})
DIGITS_UNRELIABLE = {"nablus_urban_area_jssip_annex_2022"}      # the PDF text layer scrambles digits (p. 140 prints 632 beds, reads 621)
CHUNK, OVERLAP, MIN_TOPIC_HITS = 900, 150, 2
TOPIC = re.compile(r"hospital|clinic|health|pharmac|ambulance|sidewalk|pedestrian|walkab|accessib|"
                   r"مستشف|مشف|عياد|صحي|صحة|صيدل|إسعاف|اسعاف|مشاة|المشاه|رصفة|سهولة الوصول|سهولة في الوصول|صعوبة", re.I)


def clean(t):
    t = unicodedata.normalize("NFKC", t).replace("\u0640", "").replace("\u00ad", "")
    t = t.replace("األ", "الأ").replace("اإل", "الإ").replace("اآل", "الآ")       # reversed lam-alef in Arabic PDFs
    return re.sub(r"\s+", " ", re.sub("[\u200b-\u200f\u202a-\u202e\ue000-\uf8ff]", " ", t)).strip()


def is_list_page(t):
    refs = len(re.findall(r"doi|https?://|\bet al\b|Available from", t))
    return bool(re.search(r"(\. ?){12,}", t)) or refs >= 8 or bool(re.search(r"قائمة (الجداول|الأشكال|المحتويات)|فهرس", t[:300]))


def pages(f):
    path = RAW / f["file"]
    if path.suffix == ".html":
        t = re.sub(r"(?s)<(script|style).*?</\1>", " ", path.read_text(encoding="utf-8"))
        t = clean(html.unescape(re.sub(r"<[^>]+>", " ", t)))
        end = t.find("REFUGEE CAMPS IN")
        start = t.rfind("Quick facts", 0, end)
        if min(start, end) < 0:
            sys.exit(f"STOP: {f['file']}: page layout changed")
        return [(1, f["title"] + ". " + t[start:end])]
    out = [(i, clean(p.get_text())) for i, p in enumerate(pymupdf.open(path), 1)]
    if f["doc_id"] == "who_west_bank_access_2022":
        m = re.search(r"Nablus Closure.*?Heavily Impacted", out[0][1])
        if not m:
            sys.exit("STOP: WHO factsheet: Nablus section not found")
        return [(1, "Nablus Closure 2022. " + m.group())]
    return out


def split(t):
    i = 0
    while i < len(t):
        j = min(len(t), i + CHUNK)
        if j < len(t):
            j = max(t.rfind(" ", i, j), i + 1)
        yield t[i:j].strip()
        if j >= len(t):
            return
        i = t.find(" ", max(j - OVERLAP, i + 1))


def load_translations():
    """docs/document_translations_ar.json -> {(doc_id, page): (arabic, original)}. A translated page is indexed as that passage."""
    data = json.loads((P / "docs/document_translations_ar.json").read_text(encoding="utf-8"))
    return {(t["doc_id"], t["pdf_page"]): (t["ar"], t["original"]) for t in data["passages"]}


def check_translation(key, ar, original, page_text, year):
    squeeze = lambda s: re.sub(r"\s+", "", s)                                                              # noqa: E731
    for o in original:
        if squeeze(o) not in squeeze(page_text):
            sys.exit(f"STOP: {key}: this original text is not on the page: {o[:80]}")
    nums = lambda s: {n.replace(",", "") for n in re.findall(r"\d[\d,]*", s)}                              # noqa: E731
    if extra := nums(ar) - nums(page_text) - nums(year):
        sys.exit(f"STOP: {key}: the translation adds numbers {sorted(extra)}")


def main():
    man = json.loads((RAW / "download_manifest.json").read_text(encoding="utf-8"))
    chunks, stats, translations = [], {}, load_translations()
    for f in man["files"]:
        if not (RAW / f["file"]).exists():
            sys.exit(f"STOP: {f['file']} is missing. Run analysis/14a_download_nablus_documents.py first")
        if hashlib.sha256((RAW / f["file"]).read_bytes()).hexdigest() != f["sha256"]:
            print(f"WARNING {f['file']} differs from the manifest")
        ps = pages(f)
        small = len(ps) == 1
        kept = [(n, t) for n, t in ps if small or (len(TOPIC.findall(t)) >= MIN_TOPIC_HITS and not is_list_page(t))]
        for n, t in ps:
            if (key := (f["doc_id"], n)) in translations:
                ar, original = translations.pop(key)
                check_translation(key, ar, original, t, f"{f['year']} {f.get('data_year', '')} {f['title']}")
                kept = [x for x in kept if x[0] != n]
                chunks.append({"id": f"{f['doc_id']}:p{n}:0", "doc_id": f["doc_id"], "pdf_page": n, "text": ar,
                               "original": " […] ".join(original),
                               **({"note": NOTES[key]} if key in NOTES else {})})
        for n, t in kept:
            chunks += [{"id": f"{f['doc_id']}:p{n}:{j}", "doc_id": f["doc_id"], "pdf_page": n, "text": c,
                        **({"note": NOTES[f["doc_id"], n]} if (f["doc_id"], n) in NOTES else {})}
                       for j, c in enumerate(split(t)) if len(c) >= 40]
        stats[f["doc_id"]] = {"pages": len(ps), "pages_indexed": len(kept)}
    if translations:
        sys.exit(f"STOP: translations for unknown pages: {list(translations)}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chunks.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8")
    keep = ("title", "publisher", "language", "year", "data_year", "url", "landing_page", "kind", "licence", "citation", "warning")
    (OUT / "index_manifest.json").write_text(json.dumps({
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "script": "analysis/14b_build_document_index.py",
        "chunk_chars": CHUNK, "overlap": OVERLAP, "n_chunks": len(chunks), "coverage": stats,
        "documents": {f["doc_id"]: {**{k: f[k] for k in keep if k in f}, "digits_unreliable": f["doc_id"] in DIGITS_UNRELIABLE} for f in man["files"]}}, ensure_ascii=False, indent=1), encoding="utf-8")
    per = Counter(c["doc_id"] for c in chunks)
    for d, s in stats.items():
        print(f"{d:40s} pages {s['pages_indexed']:3d}/{s['pages']:3d}  passages {per[d]}")
    print("total passages", len(chunks))


if __name__ == "__main__":
    main()
