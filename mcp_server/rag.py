"""
Phase 4.2 - lightweight multilingual document retrieval (shared by the index builder and the MCP tool).

Index (data/processed/rag_index/): chunks.jsonl (verbatim text + page provenance), embeddings.npy (BGE-M3 via Ollama,
L2-normalised float32), index_manifest.json. Retrieval = hybrid: cosine similarity (semantic) + BM25 on an
artifact-tolerant Arabic/English normalisation (lexical), fused with Reciprocal Rank Fusion. A result is returned only if
its semantic score passes a calibrated evidence threshold -> otherwise status "no_results" (never an invented citation).
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data/processed/rag_index"
OLLAMA_URL = os.environ.get("NABLUS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.environ.get("NABLUS_EMBED_MODEL", "bge-m3")
RRF_K = 60

_AR_DIAC = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_STOP = set("""في من على الى إلى عن مع هذا هذه ذلك التي الذي the of and to in for on with by a an is are was were be as at or from
that this these those it its than per ما هل كم كيف أين اين ماذا لماذا متى هو هي او أو و""".split())


def norm(text: str) -> str:
    """Artifact-tolerant normalisation used ONLY for lexical matching (citations keep the verbatim text).
    Removes diacritics/tatweel, removes all alef forms (neutralises the reversed lam-alef ligature artifact
    'خالل' vs 'خلال'), unifies ya/ta-marbuta, collapses repeated letters (justification artifacts 'مستتتشتتفيات')."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = _AR_DIAC.sub("", t)
    t = re.sub("[اأإآٱ]", "", t)
    t = t.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub(r"(.)\1+", r"\1", t)
    t = re.sub("[٠-٩]", lambda m: str(ord(m.group()) - 0x660), t)
    return t


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[\w؀-ۿ]+", norm(text)):
        if w in _STOP or len(w) < 2:
            continue
        if re.match("^(ل|و|ب|ف|ك)?ل", w) and len(w) > 4 and re.match("^[؀-ۿ]", w):
            w = re.sub("^(و|ب|ف|ك)?ل", "", w)         # strip the (alef-less) definite article "ال" -> "ل"
        out.append(w)
    return out


def embed(texts: list[str], timeout=600, keep_alive=0) -> np.ndarray:
    """BGE-M3 embeddings from the local Ollama API. keep_alive=0 unloads the model right after, so the chat model and
    the embedding model are never resident together (8 GB RAM machine)."""
    r = requests.post(f"{OLLAMA_URL}/api/embed", json={"model": EMBED_MODEL, "input": texts, "keep_alive": keep_alive},
                      timeout=timeout)
    r.raise_for_status()
    v = np.asarray(r.json()["embeddings"], dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


class BM25:
    def __init__(self, docs: list[list[str]], k1=1.4, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = np.array([len(d) for d in docs], dtype=float)
        self.avg = float(self.len.mean()) if len(docs) else 1.0
        df = Counter(w for d in docs for w in set(d))
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def scores(self, q: list[str]) -> np.ndarray:
        s = np.zeros(len(self.tf))
        for w in set(q):
            if w not in self.idf:
                continue
            f = np.array([t.get(w, 0) for t in self.tf], dtype=float)
            s += self.idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len / self.avg))
        return s


@lru_cache(maxsize=1)
def load_index():
    man = json.loads((INDEX / "index_manifest.json").read_text(encoding="utf-8"))
    chunks = [json.loads(l) for l in (INDEX / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    E = np.load(INDEX / "embeddings.npy")
    if len(chunks) != len(E):
        raise RuntimeError("index corrupt: chunk/embedding count mismatch")
    return man, chunks, E, BM25([c["tokens"] for c in chunks])


def search(query: str, k: int = 5, doc_ids: list[str] | None = None):
    man, chunks, E, bm = load_index()
    qv = embed([query])[0]
    cos = E @ qv
    lex = bm.scores(tokens(query))
    mask = np.ones(len(chunks), bool) if not doc_ids else np.array([c["doc_id"] in doc_ids for c in chunks])
    order_s = np.argsort(-np.where(mask, cos, -9))
    order_l = np.argsort(-np.where(mask, lex, -9))
    rrf = np.zeros(len(chunks))
    rrf[order_s] += 1 / (RRF_K + np.arange(1, len(chunks) + 1))
    has_lex = lex > 0
    rl = np.zeros(len(chunks))
    rl[order_l] = 1 / (RRF_K + np.arange(1, len(chunks) + 1))
    rrf += np.where(has_lex, rl, 0)
    gate, floor = man["retrieval"]["evidence_gate"], man["retrieval"]["passage_floor"]
    best = float(cos[mask].max()) if mask.any() else None
    if best is None or best < gate:            # insufficient evidence for the question -> no passages at all
        return man, [], best
    top = [i for i in np.argsort(-rrf) if mask[i]][: max(k * 4, 12)]
    hits = []
    for i in top:
        if cos[i] < floor:
            continue
        c = chunks[i]
        d = man["documents"][c["doc_id"]]
        hits.append({"rank": len(hits) + 1, "doc_id": c["doc_id"], "title_ar": d["title_ar"], "title_en": d["title_en"],
                     "publisher": d["publisher"], "reference_year": d["reference_year"], "source_url": d["url"],
                     "pdf_page": c["pdf_page"], "printed_page": c.get("printed_page"),
                     "page_reference": f"PDF p. {c['pdf_page']}" + (f" (printed p. {c['printed_page']})" if c.get("printed_page") else ""),
                     "semantic_score": round(float(cos[i]), 4), "lexical_score": round(float(lex[i]), 3),
                     "hybrid_rrf_score": round(float(rrf[i]), 5), "text": c["text"], "chunk_id": c["chunk_id"],
                     "extraction_flags": c.get("flags", [])})
        if len(hits) >= k:
            break
    return man, hits, best
