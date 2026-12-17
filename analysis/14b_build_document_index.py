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


def main():
    man = json.loads((RAW / "download_manifest.json").read_text(encoding="utf-8"))
    chunks, stats = [], {}
    for f in man["files"]:
        if not (RAW / f["file"]).exists():
            sys.exit(f"STOP: {f['file']} is missing. Run analysis/14a_download_nablus_documents.py first")
        if hashlib.sha256((RAW / f["file"]).read_bytes()).hexdigest() != f["sha256"]:
            print(f"WARNING {f['file']} differs from the manifest")
        ps = pages(f)
        small = len(ps) == 1
        kept = [(n, t) for n, t in ps if small or (len(TOPIC.findall(t)) >= MIN_TOPIC_HITS and not is_list_page(t))]
        for n, t in kept:
            chunks += [{"id": f"{f['doc_id']}:p{n}:{j}", "doc_id": f["doc_id"], "pdf_page": n, "text": c}
                       for j, c in enumerate(split(t)) if len(c) >= 40]
        stats[f["doc_id"]] = {"pages": len(ps), "pages_indexed": len(kept)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chunks.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8")
    keep = ("title", "publisher", "language", "year", "data_year", "url", "landing_page", "kind", "licence", "citation", "warning")
    (OUT / "index_manifest.json").write_text(json.dumps({
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "script": "analysis/14b_build_document_index.py",
        "chunk_chars": CHUNK, "overlap": OVERLAP, "n_chunks": len(chunks), "coverage": stats,
        "documents": {f["doc_id"]: {k: f[k] for k in keep if k in f} for f in man["files"]}}, ensure_ascii=False, indent=1), encoding="utf-8")
    per = Counter(c["doc_id"] for c in chunks)
    for d, s in stats.items():
        print(f"{d:40s} pages {s['pages_indexed']:3d}/{s['pages']:3d}  passages {per[d]}")
    print("total passages", len(chunks))


if __name__ == "__main__":
    main()
