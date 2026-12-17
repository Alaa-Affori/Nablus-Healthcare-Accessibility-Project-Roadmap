"""
Document search evaluation. Usage: .venv\\Scripts\\python.exe tests\\eval_rag.py [questions|paraphrases|paraphrases_2] [-v]
  hit@k = a passage from a page listed in tests/rag_questions.json is among the first k results.
  Refusal questions (N..) pass when the search returns no passages.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_server import rag  # noqa: E402

DATA = json.loads((ROOT / "tests/rag_questions.json").read_text(encoding="utf-8"))


def evaluate(which="questions", k=5):
    main = {q["id"]: q for q in DATA["questions"]}
    rows = []
    for q in DATA[which]:
        src = q if which == "questions" else main[q.get("same_answer_as") or q["refuse_like"]]
        r = rag.search(q["question"], k=k)
        pages = [(p["doc_id"], p["pdf_page"]) for p in r["passages"]]
        strict = {(s["doc_id"], s["pdf_page"]) for s in src["sources"]}
        want = strict | {(s["doc_id"], s["pdf_page"]) for s in src.get("also_acceptable", []) + (q.get("also_acceptable", []) if q is not src else [])}
        rank = next((i for i, p in enumerate(pages, 1) if p in want), None)
        rows.append({"id": q["id"], "refuse": not want, "rank": rank, "strict": any(p in strict for p in pages), "ok": (not pages) if not want else rank is not None,
                     "coverage": r["coverage"], "reason": r["reason"], "pages": pages, "question": q["question"]})
    return rows


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    which = next((a for a in sys.argv[1:] if not a.startswith("-")), "questions")
    rows = evaluate(which)
    for r in rows:
        print(f"{'PASS' if r['ok'] else 'FAIL'} {r['id']} rank={r['rank']} coverage={r['coverage']} {r['reason'] or ''} {r['question']}")
        if "-v" in sys.argv or not r["ok"]:
            print("      ", [f"{d[:22]}:{p}" for d, p in r["pages"]])
    a = [r for r in rows if not r["refuse"]]
    n = [r for r in rows if r["refuse"]]
    print(f"{which}: right page first {sum(r['rank'] == 1 for r in a)}/{len(a)}, in top 3 {sum(bool(r['rank']) and r['rank'] <= 3 for r in a)}/{len(a)}, "
          f"in top 5 {sum(r['ok'] for r in a)}/{len(a)} "
          f"(strict top 5 {sum(r['strict'] for r in a)}/{len(a)}); refused {sum(r['ok'] for r in n)}/{len(n)}")
