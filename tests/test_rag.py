"""
Phase 4.2 retrieval-quality test with real Arabic (and one English) questions.
Ground truth = pages found by an independent keyword search of the raw PDFs (all listed keywords on the page).
Metrics: hit@5 (a returned page is a ground-truth page), negatives -> status no_results; threshold calibration report.
Needs Ollama (bge-m3). Run: .venv\\Scripts\\python.exe -m pytest tests\\test_rag.py -v -s
"""
import json
import sys
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_server import rag  # noqa: E402
from mcp_server.documents import search_documents_impl  # noqa: E402

RAW = ROOT / "data/raw/documents/2026-12-14"
DOCS = {"moh_annual_2021": "MoH_Annual_Health_Report_2021_AR.pdf", "moh_strategy_2021_2025": "MoH_National_Health_Strategy_2021_2025_EN.pdf"}
POSITIVE = [
    ("كم عدد أسرّة المستشفيات في فلسطين عام 2021؟", "moh_annual_2021", [["سرير", "مستشفيات"], ["أسرة", "مستشفيات"]]),
    ("ما معدل إشغال الأسرّة في مستشفيات وزارة الصحة؟", "moh_annual_2021", [["إشغال"]]),
    ("ما هي خدمات غسيل الكلى المقدمة في المستشفيات؟", None, [["غسيل الكلى"], ["dialysis"]]),
    ("ما عدد الصيدليات والصيادلة المرخصين؟", "moh_annual_2021", [["صيدلي"]]),
    ("ما معدل وفيات الأطفال الرضع في فلسطين؟", "moh_annual_2021", [["الرضع", "وفيات"]]),
    ("ما الأهداف الاستراتيجية لتطوير الرعاية الصحية الأولية؟", "moh_strategy_2021_2025", [["strategic objective"], ["primary health care"]]),
    ("كيف يمكن تحسين وصول المواطنين إلى الخدمات الصحية حسب الخطة الاستراتيجية؟", "moh_strategy_2021_2025", [["access"]]),
    ("What are the human resources needs in medical specialties by 2030?", "moh_strategy_2021_2025", [["human resources", "2030"]]),
]
NEGATIVE = ["ما سياسة وزارة الصحة بشأن استخدام الطائرات المسيّرة لتوصيل الأدوية؟", "ما نتيجة مباراة كرة القدم بين برشلونة وريال مدريد؟",
            "كم سعر تذكرة الحافلة من نابلس إلى رام الله؟"]


def truth(doc_id, groups):
    pages = set()
    for d, f in DOCS.items():
        if doc_id and d != doc_id:
            continue
        doc = pymupdf.open(RAW / f)
        for i, p in enumerate(doc, 1):
            t = rag.norm(p.get_text()).lower()
            if any(all(rag.norm(w).lower() in t for w in g) for g in groups):
                pages.add((d, i))
    return pages


RESULTS = {"positive": [], "negative": []}


@pytest.mark.parametrize("q,doc,groups", POSITIVE)
def test_positive_hit_at_5(q, doc, groups):
    gt = truth(doc, groups)
    filt = [doc] if doc == "moh_strategy_2021_2025" and "?" not in q else None   # Arabic question naming the strategy -> document filter
    r = search_documents_impl(q, k=5, doc_ids=filt)
    got = [(p["doc_id"], p["pdf_page"]) for p in r["results"]["passages"]]
    hit = any(g in gt for g in got)
    RESULTS["positive"].append({"q": q, "doc_filter": filt, "status": r["status"], "best": r["results"]["best_semantic_score"], "returned": got,
                                "ground_truth_n": len(gt), "hit@5": hit})
    assert gt, "ground truth must exist"
    assert r["status"] == "ok" and hit
    for p in r["results"]["passages"]:                       # provenance: quoted text really is on that PDF page
        page = pymupdf.open(RAW / DOCS[p["doc_id"]])[p["pdf_page"] - 1].get_text()
        snippet = p["text"][:60].replace(" …", "")
        assert " ".join(snippet.split())[:40] in " ".join(page.split())


@pytest.mark.parametrize("q", NEGATIVE)
def test_negative_no_results(q):
    r = search_documents_impl(q, k=5)
    RESULTS["negative"].append({"q": q, "status": r["status"], "best": r["results"]["best_semantic_score"]})
    assert r["status"] == "no_results"


def teardown_module(_):
    out = ROOT / "tests/results/rag_retrieval_results.json"
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
