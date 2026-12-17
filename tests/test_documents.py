"""Document answers in the chat (app/documents.py): routing, the accuracy check, and mixed map + document questions.
No language model needed. Run: .venv\\Scripts\\python.exe -m pytest tests/test_documents.py -q"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
import agent as A          # noqa: E402
import documents as D      # noqa: E402
import intents as I        # noqa: E402
from mcp_server import rag  # noqa: E402

PT = {"lon": 35.2568166, "lat": 32.2205323}
PASS = [{"rank": 1, "title": "خطة نابلس", "year": "2023-2026", "excerpt": "بناء المستشفى في المنطقة الشرقية 20,000"},
        {"rank": 2, "title": "ملحق", "year": "2022", "excerpt": "621 سريرا", "digits_unreliable": True}]


@pytest.mark.parametrize("q,want", [
    ("أين تخطط البلدية لإنشاء مستشفى جديد؟", True), ("ليش الناس بتواجه صعوبة توصل للخدمات بنابلس؟", True),
    ("ما رقم هاتف الإسعاف في نابلس؟", True), ("Is a new hospital planned in the east of Nablus?", True),
    ("ما أقرب مستشفى إلى النقطة التي اخترتها؟", False), ("كم صيدلية ضمن 500 متر من هذا الموقع؟", False),
    ("إذا افترضنا إن هالمقطع من الطريق مغلق، شو المسار البديل لنفس المستشفى؟", False),
    ("كم كان عدد سكان مخيم بلاطة سنة 2021؟", False), ("ما أقرب طبيب أسنان؟", False)])
def test_routing(q, want):
    assert D.needs_documents(q, I.plan(q, A.MapState(point=PT))) is want


@pytest.mark.parametrize("text,state", [
    ("تخطط البلدية لبناء مستشفى بكلفة 20,000 ألف دولار [1].", "ok"), ("تخطط البلدية لبناء مستشفى بكلفة ٢٠٬٠٠٠ ألف دولار [1].", "ok"),
    ("تخطط البلدية لبناء مستشفى [1].\nغير موجود", "ok"), ("غير موجود", "not_found"), ("", "not_found"),
    ("تخطط البلدية لبناء مستشفى.", "rejected"),                  # no citation
    ("تخطط البلدية لبناء مستشفى [7].", "rejected"),              # citation that does not exist
    ("تخطط البلدية لبناء 3 مستشفيات [1].", "rejected"),          # invented number
    ("يوجد 621 سريراً [2].", "rejected")])                       # number from a document with scrambled digits
def test_summary_check(text, state):
    assert D.check_summary(text, PASS)[0] == state


@pytest.fixture(scope="module")
def bridge():
    if not rag.available():
        pytest.skip("document index not built")
    b = A.MCPBridge()
    assert b.ok, b.error
    yield b
    b.close()


def test_mixed_question_uses_map_numbers_from_the_gis_tool(bridge):
    t = A.fallback("هل زواتا بعيدة عن المستشفيات، وهل تتفق الدراسات مع الخريطة؟", A.MapState(), bridge)
    assert [c["name"] for c in t.tool_calls] == ["search_documents", "summarize_by"]
    row = next(x for x in t.tool_calls[1]["structured"]["results"]["ranked"] if x["locality"] == "Zawata")
    assert f"{row['median_value']:.0f} دقيقة" in t.answer and t.extra["documents"]["passages"] and t.pending is None


def test_model_failure_or_invention_never_reaches_the_user(bridge, monkeypatch):
    q = "ما أسباب صعوبة الوصول إلى الخدمات العامة في مدينة نابلس؟"
    ag = A.Agent(bridge)
    monkeypatch.setattr(ag, "_chat", lambda *a, **k: {"message": {"content": "السبب أن 97% من السكان بلا سيارات [1]."}})
    t = ag.ask(q, A.MapState())
    assert t.extra["documents"]["state"] == "rejected" and "97" not in t.answer

    def down(*a, **k):
        raise A.requests.ConnectionError()
    monkeypatch.setattr(ag, "_chat", down)
    t = ag.ask(q, A.MapState())
    assert t.extra["documents"]["state"] == "quotes_only" and t.extra["documents"]["passages"]


def test_missing_point_is_requested_for_a_route_question(bridge):
    t = A.fallback("هل مسار المشي إلى المستشفى واقعي من ناحية الأرصفة؟", A.MapState(), bridge)
    assert "حدّد نقطة" in t.answer


def test_wrong_source_number_is_rejected():
    ps = [{"rank": 1, "title": "أ", "year": "2007", "excerpt": "توجد في المدينة عيادات خاصة ومراكز إسعاف"},
          {"rank": 2, "title": "ب", "year": "2026", "excerpt": "العوائق نقص الأدوية والاقتحامات العسكرية وضعف المعلومات"}]
    assert D.check_summary("العوائق هي نقص الأدوية والاقتحامات العسكرية [1].", ps)[0] == "rejected"
    assert D.check_summary("العوائق هي نقص الأدوية والاقتحامات العسكرية [2].", ps)[0] == "ok"


def test_mixed_question_sends_only_the_document_half():
    assert "خريطة" not in D.document_question("أين تخطط البلدية لإنشاء مستشفى جديد، وهل تدعم الخريطة هذا الاختيار؟")
    q = "ما أسباب صعوبة الوصول إلى الخدمات؟"
    assert D.document_question(q) == q


def test_year_in_the_question_selects_sources_of_that_year():
    ps = [{"rank": 1, "year": "2007"}, {"rank": 2, "year": "2014", "data_year": "2013"}, {"rank": 3, "year": "2023-2026"}]
    assert [p["year"] for p in D.same_year("في عام 2013", ps)] == ["2014"]
    assert [p["year"] for p in D.same_year("في عام 2024", ps)] == ["2023-2026"]
    assert D.same_year("في عام 1999", ps) == ps == D.same_year("بدون سنة", ps)


def test_document_answers_do_not_enter_the_map_model_history(bridge, monkeypatch):
    ag = A.Agent(bridge)
    monkeypatch.setattr(ag, "_chat", lambda *a, **k: {"message": {"content": "غير موجود"}})
    ag.ask("ما أسباب صعوبة الوصول إلى الخدمات العامة في مدينة نابلس؟", A.MapState())
    assert ag.history == []
