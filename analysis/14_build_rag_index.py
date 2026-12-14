"""
Phase 4.2 - build the persistent RAG index from the raw MoH PDFs (read-only on data/raw).
  * page-level text extraction (PyMuPDF), printed page label detection, scanned/empty-page and Arabic-artifact flags
  * ~900-character chunks with 150-character overlap, never crossing a page (exact page provenance)
  * BGE-M3 embeddings through the local Ollama API (chat model unloaded first; embedding model unloaded afterwards)
Output: data/processed/rag_index/{chunks.jsonl, embeddings.npy, index_manifest.json, extraction_report.csv}
Run: .venv\\Scripts\\python.exe analysis\\14_build_rag_index.py   (refuses to overwrite an existing index)
"""
import csv
import datetime as dt
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import pymupdf
import requests

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
from mcp_server import rag  # noqa: E402

RAW = P / "data/raw/documents/2026-12-14"
OUT = rag.INDEX
CHUNK, OVERLAP, BATCH = 900, 150, 8
EVIDENCE_GATE, PASSAGE_FLOOR = 0.52, 0.42   # calibrated in tests/test_rag.py (docs/phase4_rag_and_app.md)


def printed_label(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for l in lines[:3] + lines[-3:]:
        if re.fullmatch(r"\d{1,3}|[ivxlcdmIVXLCDM]{1,6}", l):
            return l
    return None


COMMON_AR = set("وزارة الصحة في من على عام خلال الرعاية المستشفيات الخدمات العيادات الأولية الصحية عدد نسبة إلى التي".split())
GARBLED_MAX_RATIO = 0.02     # share of very common Arabic words; readable pages 0.04-0.10, garbled pages 0.00-0.019


def arabic_dictionary_ratio(text):
    ws = re.findall("[؀-ۿ]{2,}", text)
    return (sum(w in COMMON_AR for w in ws) / len(ws), len(ws)) if ws else (None, 0)


def page_flags(text, n_img):
    f = []
    ar = len(re.findall("[؀-ۿ]", text))
    ratio, nw = arabic_dictionary_ratio(text)
    if nw >= 30 and ratio < GARBLED_MAX_RATIO:
        f.append("arabic_text_garbled_EXCLUDED")
    if len(text.strip()) < 50:
        f.append("no_text_layer_or_blank" + ("_with_images" if n_img else ""))
    if re.search("[ﭐ-﷿ﹰ-﻿]", text):
        f.append("arabic_presentation_forms")
    if ar and re.search(r"(خالل|األ|إلى ال|اإل|ال\b)", text):
        f.append("arabic_lam_alef_order_artifact")
    if ar and re.search("([؀-ۿ])\\1\\1", text):
        f.append("arabic_repeated_letter_artifact")
    if n_img and len(text.strip()) >= 50:
        f.append("contains_images_text_in_images_not_indexed")
    return f


def chunks_of(text):
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + CHUNK)
        if j < len(text):
            k = text.rfind("\n", i + CHUNK // 2, j)
            j = k if k > 0 else j
        out.append((i, text[i:j].strip()))
        if j >= len(text):
            break
        i = max(j - OVERLAP, i + 1)
    return [(s, t) for s, t in out if len(t) >= 40]


def main():
    if OUT.exists():
        sys.exit(f"STOP: {OUT} exists - delete it deliberately to rebuild")
    man = json.loads((RAW / "download_manifest.json").read_text(encoding="utf-8"))
    for f in man["files"]:
        if hashlib.sha256((RAW / f["file"]).read_bytes()).hexdigest() != f["sha256"]:
            sys.exit(f"STOP: {f['file']} differs from its manifest")
    # unload any resident chat model so the embedding model has the RAM
    ps = requests.get(f"{rag.OLLAMA_URL}/api/ps", timeout=10).json().get("models", [])
    for m in ps:
        requests.post(f"{rag.OLLAMA_URL}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=60)
    chunks, rep = [], []
    for f in man["files"]:
        doc = pymupdf.open(RAW / f["file"])
        for pno, page in enumerate(doc, 1):
            t = page.get_text("text", sort=False)
            fl = page_flags(t, len(page.get_images()))
            lab = printed_label(t)
            pcs = [] if "arabic_text_garbled_EXCLUDED" in fl else chunks_of(t)
            ratio, nw = arabic_dictionary_ratio(t)
            rep.append({"doc_id": f["doc_id"], "pdf_page": pno, "printed_page": lab, "chars": len(t),
                        "arabic_dictionary_ratio": None if ratio is None else round(ratio, 4),
                        "arabic_chars": len(re.findall("[؀-ۿ]", t)), "chunks": len(pcs), "flags": ";".join(fl)})
            for j, (s, c) in enumerate(pcs):
                chunks.append({"chunk_id": f"{f['doc_id']}:p{pno}:c{j}", "doc_id": f["doc_id"], "pdf_page": pno,
                               "printed_page": lab, "char_start": s, "text": c, "tokens": rag.tokens(c), "flags": fl})
    print(len(chunks), "chunks; embedding ...", flush=True)
    t0 = time.time()
    vecs = []
    for i in range(0, len(chunks), BATCH):
        vecs.append(rag.embed([c["text"] for c in chunks[i:i + BATCH]], keep_alive="2m"))
        if i // BATCH % 10 == 0:
            print(f"  {i + BATCH}/{len(chunks)}  {time.time() - t0:.0f}s", flush=True)
    E = np.vstack(vecs).astype(np.float32)
    requests.post(f"{rag.OLLAMA_URL}/api/embed", json={"model": rag.EMBED_MODEL, "input": [], "keep_alive": 0}, timeout=60)
    tags = {m["name"]: m for m in requests.get(f"{rag.OLLAMA_URL}/api/tags", timeout=10).json()["models"]}
    em = tags.get(rag.EMBED_MODEL) or tags.get(rag.EMBED_MODEL + ":latest")
    OUT.mkdir(parents=True)
    with open(OUT / "chunks.jsonl", "w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    np.save(OUT / "embeddings.npy", E)
    with open(OUT / "extraction_report.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rep[0]))
        w.writeheader()
        w.writerows(rep)
    flags = {}
    for r in rep:
        for x in filter(None, r["flags"].split(";")):
            flags.setdefault(f"{r['doc_id']}:{x}", []).append(r["pdf_page"])
    out = {"created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "embedding": {"model": em["name"] if em else rag.EMBED_MODEL, "digest": em["digest"] if em else None,
                         "dims": int(E.shape[1]), "normalised": True, "via": "Ollama /api/embed (local)"},
           "chunking": {"chars": CHUNK, "overlap": OVERLAP, "page_bounded": True},
           "retrieval": {"method": "hybrid: BGE-M3 cosine + BM25 (artifact-tolerant normalisation), RRF k=60",
                         "evidence_gate": EVIDENCE_GATE, "passage_floor": PASSAGE_FLOOR},
           "documents": {f["doc_id"]: {k: f[k] for k in ("title_ar", "title_en", "publisher", "language", "reference_year",
                                                          "url", "sha256", "http_last_modified", "retrieved_utc", "file",
                                                          "publication_note")} for f in man["files"]},
           "excluded_pages_garbled_arabic": [(r["doc_id"], r["pdf_page"]) for r in rep if "EXCLUDED" in r["flags"]],
           "n_chunks": len(chunks), "n_pages": len(rep), "embedding_seconds": round(time.time() - t0, 1),
           "page_flags": {k: v if len(v) <= 40 else v[:40] + ["..."] for k, v in flags.items()},
           "script": "analysis/14_build_rag_index.py"}
    (OUT / "index_manifest.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("n_chunks", "n_pages", "embedding_seconds", "embedding")}, ensure_ascii=False))
    print({k: len(v) for k, v in flags.items()})


if __name__ == "__main__":
    main()
