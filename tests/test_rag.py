"""Document search regression tests. Run: .venv\\Scripts\\python.exe -m pytest tests/test_rag.py -q
Needs the local index (analysis/14a, then 14b); skipped when it has not been built."""
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from mcp_server import rag  # noqa: E402

pytestmark = pytest.mark.skipif(not rag.available(), reason="document index not built")


def test_approved_questions_find_their_page_or_are_refused():
    from eval_rag import evaluate
    assert [r["id"] for r in evaluate("questions") if not r["ok"]] == []


def test_every_passage_has_a_full_citation():
    for p in rag.search("ما أسباب صعوبة الوصول إلى الخدمات العامة في مدينة نابلس؟")["passages"]:
        assert all(p[k] for k in ("title", "publisher", "year", "pdf_page", "url", "text"))


def test_far_is_not_clinic():
    assert rag.stem("بعيدة") != rag.stem("عيادة")


def test_unrelated_and_empty_questions_return_nothing():
    for q in ("من فاز في مباراة كرة القدم أمس؟", "", "؟؟"):
        assert rag.search(q)["passages"] == []
