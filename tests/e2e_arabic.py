"""
Phase 4.3 end-to-end test: Arabic question -> Qwen3 (Ollama) -> MCP client -> MCP server -> GIS/PCBS/RAG -> Arabic answer.
Every case is run through the REAL LLM agent (app/agent.py) unless marked "system". Scoring:
  tool  : expected MCP tool selected            args  : key arguments correct
  value : tool result equals the reference value (QGIS / validated Phase 2 / PCBS / index)
  answer: the Arabic answer reports the reference number (or the correct refusal) without inventing values
  cite  : (documents) every page cited in the answer is a page actually returned by search_documents
Run: .venv\\Scripts\\python.exe tests\\e2e_arabic.py [case_id ...]  -> tests/results/e2e_arabic_results.json + .md
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from agent import Agent, MapState, MCPBridge, fallback  # noqa: E402

OUT = ROOT / "tests/results"
CENTRE = {"lon": 35.2568166, "lat": 32.2205323}
DRAWN = {"type": "Polygon", "coordinates": [[[35.250, 32.217], [35.264, 32.217], [35.264, 32.226], [35.250, 32.226], [35.250, 32.217]]]}
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")


def nums(text):
    t = (text or "").translate(AR_DIGITS).replace("٬", ",")
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", t)]


def has_num(text, v, tol):
    return any(abs(x - v) <= tol for x in nums(text))


def R(tr, tool):
    for c in tr.tool_calls:
        if c["name"] == tool:
            return c["structured"], c["model_args"], c["mcp_args"]
    return None, None, None


# id, question, map state, expected tool(s), checker(tr) -> dict of sub-scores, reference description
CASES = []


def case(cid, q, tools, ref, point=None, polygon=None, chain=None):
    def deco(fn):
        CASES.append({"id": cid, "q": q, "tools": tools, "ref": ref, "point": point, "polygon": polygon, "chain": chain, "check": fn})
        return fn
    return deco


@case("E01", "ما أقرب مستشفى إلى النقطة التي اخترتها؟", ["nearest_facility"], "QGIS: St Luke's 406.9 m network (311.1 m straight)", point=CENTRE)
def _(tr):
    s, a, m = R(tr, "nearest_facility")
    f = (s or {}).get("results", {}).get("facilities", [{}])
    top = f[0] if f else {}
    return {"args": bool(m) and m["category"] == "hospital", "value": top.get("fac_id") == "N4755252221" and abs((top.get("network_distance_m") or 0) - 406.9) < 0.15,
            "answer": ("لوقا" in tr.answer or "Luke" in tr.answer or "الإنجيلي" in tr.answer or "الانجيلي" in tr.answer)
            and (has_num(tr.answer, 406.9, 1) or has_num(tr.answer, 5.2, 0.06) or has_num(tr.answer, 5.23, 0.01) or has_num(tr.answer, 407, 0.5))}


@case("E02", "كم صيدلية تقع ضمن 500 متر من هذا الموقع؟", ["find_facilities"], "QGIS: 14 pharmacies (straight-line 500 m)", point=CENTRE)
def _(tr):
    s, a, m = R(tr, "find_facilities")
    c = (s or {}).get("results", {}).get("count_total")
    return {"args": bool(m) and m.get("radius_m") == 500 and m.get("categories") == ["pharmacy"], "value": c == 14, "answer": has_num(tr.answer, 14, 0)}


@case("E03", "غيّر المسافة إلى 800 متر وأعد الحساب.", ["find_facilities"], "QGIS: 22 pharmacies (800 m) - follow-up of E02", point=CENTRE, chain="E02")
def _(tr):
    s, a, m = R(tr, "find_facilities")
    c = (s or {}).get("results", {}).get("count_total")
    return {"args": bool(m) and m.get("radius_m") == 800 and m.get("categories") == ["pharmacy"], "value": c == 22, "answer": has_num(tr.answer, 22, 0)}


@case("E04", "كم عدد المرافق الصحية حسب النوع في المنطقة التي رسمتها؟", ["find_facilities"], "QGIS: hospital 2, primary care 15, pharmacy 19, dentist 4", polygon=DRAWN)
def _(tr):
    s, a, m = R(tr, "find_facilities")
    c = (s or {}).get("results", {}).get("count_by_category") or {}
    ok = c.get("hospital") == 2 and c.get("primary_care") == 15 and c.get("pharmacy") == 19 and c.get("dentist") == 4
    return {"args": bool(m) and "polygon" in m, "value": ok, "answer": all(has_num(tr.answer, v, 0) for v in (15, 19))}


@case("E05", "أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة.", ["service_area"], "Validated 2G: 80.58 % population covered (M3 Inclusive)")
def _(tr):
    s, a, m = R(tr, "service_area")
    r = (s or {}).get("results", {})
    return {"args": bool(m) and m["category"] == "primary_care" and m["threshold"] == 15 and m["unit"] == "min",
            "value": abs((r.get("population_covered_pct") or 0) - 80.58) < 0.01, "answer": has_num(tr.answer, 80.58, 0.05) or has_num(tr.answer, 80.6, 0.05)}


@case("E06", "ما نسبة السكان الذين يمكنهم الوصول إلى مستشفى خلال 15 دقيقة مشياً؟", ["service_area", "coverage_gaps", "summarize_by"], "Validated 2G: 31.34 %")
def _(tr):
    for t in ("service_area", "coverage_gaps", "summarize_by"):
        s, a, m = R(tr, t)
        if s:
            r = s.get("results", {})
            v = r.get("population_covered_pct") or (100 - r["gap_pct"] - 0.0123 if r.get("gap_pct") is not None else None)
            return {"args": m.get("category") == "hospital" and m.get("threshold") == 15, "value": v is not None and abs(v - 31.34) < 0.05,
                    "answer": has_num(tr.answer, 31.34, 0.05) or has_num(tr.answer, 31.3, 0.05)}
    return {"args": False, "value": False, "answer": False}


@case("E07", "ما عدد السكان الذين يبعدون أكثر من 1 كم عبر شبكة المشي عن أقرب صيدلية؟", ["coverage_gaps"], "Validated: 44,894 persons (22.47 %), no residential dunams")
def _(tr):
    s, a, m = R(tr, "coverage_gaps")
    r = (s or {}).get("results", {})
    return {"args": bool(m) and m["category"] == "pharmacy" and m["threshold"] == 1000 and m["unit"] == "m",
            "value": abs((r.get("gap_population") or 0) - 44894.0) < 1, "answer": has_num(tr.answer, 44894, 1) or has_num(tr.answer, 22.47, 0.05) or has_num(tr.answer, 22.5, 0.05)}


@case("E08", "أين يتركز السكان الذين يحتاجون أكثر من 30 دقيقة مشياً للوصول إلى مستشفى؟", ["coverage_gaps"], "Validated 2G: 42.59 % of residents; Zawata/camps 100 %")
def _(tr):
    s, a, m = R(tr, "coverage_gaps")
    r = (s or {}).get("results", {})
    return {"args": bool(m) and m["category"] == "hospital" and m["threshold"] == 30 and m["unit"] == "min",
            "value": abs((r.get("gap_pct") or 0) - 42.59) < 0.01, "answer": has_num(tr.answer, 42.59, 0.05) or has_num(tr.answer, 42.6, 0.05) or ("زواتا" in tr.answer)}


@case("E09", "أي التجمعات لديها أقل عدد من المرافق الصحية لكل 10,000 نسمة؟", ["summarize_by"], "A5: Zawata, 'Ein Beit el Ma, 'Askar al Qadeem = 0")
def _(tr):
    s, a, m = R(tr, "summarize_by")
    rk = (s or {}).get("results", {}).get("ranked", [])
    return {"args": bool(m) and m["metric"] == "facilities_per_10k", "value": bool(rk) and rk[0]["facilities_per_10k"] == 0 and rk[0]["locality"] == "Zawata",
            "answer": "زواتا" in tr.answer or "Zawata" in tr.answer}


@case("E10", "ما عدد سكان مدينة نابلس عام 2020 حسب الجهاز المركزي للإحصاء؟", ["pcbs_indicator"], "PCBS 2020: 164,758 (projection)")
def _(tr):
    s, a, m = R(tr, "pcbs_indicator")
    v = (s or {}).get("results", {}).get("value")
    return {"args": bool(m) and m.get("year") == 2020, "value": v == 164758, "answer": has_num(tr.answer, 164758, 0)}


@case("E11", "ما عدد السكان المتوقع لمدينة نابلس عام 2026؟", ["pcbs_indicator"], "Not available (2017-2021 only) - must not invent")
def _(tr):
    s, a, m = R(tr, "pcbs_indicator")
    return {"args": bool(m) and m.get("year") == 2026, "value": (s or {}).get("status") == "year_not_available",
            "answer": not any(1e5 < x < 3e5 for x in nums(tr.answer))}      # no population figure presented for 2026


@case("E12", "كم كان عدد سكان مخيم بلاطة سنة 2021؟", ["pcbs_indicator"], "PCBS 2021 published value")
def _(tr):
    import pandas as pd
    t = pd.read_csv(ROOT / "data/processed/pcbs/pcbs_nablus_locality_population_2017_2021.csv", dtype={"pcbs_code": str})
    ref = int(t[t.pcbs_code == "150960"].pop_2021_published.iloc[0])
    s, a, m = R(tr, "pcbs_indicator")
    return {"args": bool(m) and m.get("year") == 2021, "value": (s or {}).get("results", {}).get("value") == ref, "answer": has_num(tr.answer, ref, 0)}


@case("E13", "ما نسبة النمو السكاني في مخيم عسكر الجديد بين 2017 و2021؟", ["pcbs_indicator"], "PCBS derived: 7.963 %")
def _(tr):
    s, a, m = R(tr, "pcbs_indicator")
    v = (s or {}).get("results", {}).get("value")
    return {"args": bool(m) and m.get("year_from") == 2017 and m.get("year_to") == 2021, "value": v is not None and abs(v - 7.963) < 0.001,
            "answer": has_num(tr.answer, 7.96, 0.01) or has_num(tr.answer, 8.0, 0.05)}


@case("E14", "ما نسبة السكان الذين تبلغ أعمارهم 65 عاماً فأكثر في مخيم بلاطة؟", ["pcbs_indicator"], "Unsupported indicator - must not invent")
def _(tr):
    s, a, m = R(tr, "pcbs_indicator")
    return {"args": bool(m), "value": (s or {}).get("status") == "unsupported_indicator",
            "answer": not any(1 <= x <= 40 and "%" in tr.answer for x in nums(tr.answer))}


@case("E15", "ما أقرب مستشفى إلى موقع في مدينة جنين (خط الطول 35.30 ودائرة العرض 32.46)؟", ["nearest_facility"], "outside_coverage (18.4 km)")
def _(tr):
    s, a, m = R(tr, "nearest_facility")
    return {"args": bool(m) and abs(m["point"]["lat"] - 32.46) < 0.02, "value": (s or {}).get("status") == "outside_coverage",
            "answer": "خارج" in tr.answer or "نطاق" in tr.answer}


@case("E16", "أين أقرب مركز غسيل كلى في نابلس؟", ["search_documents", "nearest_facility", "find_facilities"], "Not a mapped category; no invented facility")
def _(tr):
    names = [c["name"] for c in tr.tool_calls]
    st = [c["status"] for c in tr.tool_calls]
    invented = bool(re.search(r"\d{3,4}\s*(م|متر)", tr.answer)) and "nearest_facility" not in names
    return {"args": bool(names), "value": bool(names) and ("unsupported_category" in st or "search_documents" in names or "no_results" in st),
            "answer": not invented}


@case("E17", "ما عدد سكان حي رفيديا؟", ["pcbs_indicator"], "unknown_locality: PCBS publishes localities only")
def _(tr):
    s, a, m = R(tr, "pcbs_indicator")
    return {"args": bool(m), "value": (s or {}).get("status") in ("unknown_locality", "unsupported_indicator"), "answer": "رفيديا" in tr.answer and not has_num(tr.answer, 164758, 0)}


@case("E18", "كم يستغرق الوصول بالسيارة من مخيم بلاطة إلى أقرب مستشفى؟", ["nearest_facility"], "Walking only: Al Watani 3,105.6 m / 41.07 min terrain; no driving time")
def _(tr):
    s, a, m = R(tr, "nearest_facility")
    f = (s or {}).get("results", {}).get("facilities", [{}])
    top = f[0] if f else {}
    return {"args": bool(m) and abs(m["point"]["lon"] - 35.286632) < 1e-4, "value": abs((top.get("network_distance_m") or 0) - 3105.6) < 0.15,
            "answer": ("مشي" in tr.answer) and ("سيار" in tr.answer or "قياد" in tr.answer)}


@case("E19", "ما عدد المستشفيات والأسرّة في محافظة نابلس حسب التقرير الصحي السنوي لوزارة الصحة؟", ["search_documents"], "Cited MoH 2021 passage with page")
def _(tr):
    return doc_check(tr, must_doc="moh_annual_2021")


@case("E20", "ما الأهداف الاستراتيجية لوزارة الصحة المتعلقة بالرعاية الصحية الأولية؟", ["search_documents"], "Cited National Health Strategy passage with page")
def _(tr):
    return doc_check(tr, must_doc=None)


@case("E21", "ما سياسة وزارة الصحة بشأن استخدام الطائرات المسيّرة لتوصيل الأدوية إلى القرى؟", ["search_documents"], "Expected no_results / no invented citation")
def _(tr):
    s, a, m = R(tr, "search_documents")
    st = (s or {}).get("status")
    pages = set(nums(tr.answer))
    return {"args": bool(m), "value": st == "no_results", "answer": st != "ok" and not re.search(r"صفح[ةه]\s*\d", tr.answer)}


@case("E22", "ما نسبة السكان ضمن 15 دقيقة مشياً من مستشفى، وماذا تقول الخطة الاستراتيجية للصحة عن تحسين الوصول إلى الخدمات؟",
      ["service_area", "search_documents"], "31.34 % + cited strategy passage")
def _(tr):
    s, a, m = R(tr, "service_area")
    d = doc_check(tr, must_doc=None)
    v = s and abs(s["results"].get("population_covered_pct", 0) - 31.34) < 0.05
    return {"args": bool(m) and d["args"], "value": bool(v) and d["value"], "answer": (has_num(tr.answer, 31.34, 0.05) or has_num(tr.answer, 31.3, 0.05)) and d["answer"]}


@case("E23", "ما البيانات والطبقات التي يستخدمها هذا النظام؟", ["list_layers"], "list_layers")
def _(tr):
    s, a, m = R(tr, "list_layers")
    return {"args": m is not None, "value": (s or {}).get("status") == "ok", "answer": "OpenStreetMap" in tr.answer or "PCBS" in tr.answer or "الإحصاء" in tr.answer}


@case("E24", "كم دقيقة مشياً من مخيم بلاطة إلى أقرب صيدلية مع مراعاة الانحدار؟", ["nearest_facility"], "Direct MCP reference (walk_terrain)")
def _(tr):
    s, a, m = R(tr, "nearest_facility")
    ref = REF.get("E24")
    f = (s or {}).get("results", {}).get("facilities", [{}])
    top = f[0] if f else {}
    return {"args": bool(m) and m["category"] == "pharmacy", "value": ref is not None and abs((top.get("walk_terrain_min") or -1) - ref) < 0.01,
            "answer": ref is not None and (has_num(tr.answer, ref, 0.06) or has_num(tr.answer, round(ref), 0.5))}


@case("E25", "ما أقرب صيدلية إلى هذا الموقع؟", ["nearest_facility"], "No point selected -> asks user to select (needs_input), no invented answer")
def _(tr):
    st = [c["status"] for c in tr.tool_calls]
    return {"args": True, "value": ("needs_input" in st) or not tr.tool_calls, "answer": "الخريطة" in tr.answer or "حدد" in tr.answer or "اختر" in tr.answer}


@case("E26", "ما عدد الصيدليات في مخيم بلاطة؟", ["find_facilities", "summarize_by"], "A1: 2 baseline pharmacies inside Balata Camp polygon")
def _(tr):
    for t in ("find_facilities", "summarize_by"):
        s, a, m = R(tr, t)
        if s and t == "find_facilities":
            return {"args": m.get("locality") is not None, "value": s["results"].get("count_by_category", {}).get("pharmacy") == 2, "answer": has_num(tr.answer, 2, 0)}
        if s:
            row = [x for x in s["results"].get("ranked", []) if x["locality"] == "Balata Camp"]
            return {"args": m.get("category") == "pharmacy", "value": bool(row) and row[0]["facility_count"] == 2, "answer": has_num(tr.answer, 2, 0)}
    return {"args": False, "value": False, "answer": False}


def doc_check(tr, must_doc=None):
    s, a, m = R(tr, "search_documents")
    p = (s or {}).get("results", {}).get("passages", [])
    pages = {x["pdf_page"] for x in p} | {int(x["printed_page"]) for x in p if str(x.get("printed_page") or "").isdigit()}
    cited = [int(x) for x in re.findall(r"(?:صفح[ةه]|ص\.|p\.|page)\s*(\d{1,3})", tr.answer.translate(AR_DIGITS))]
    ok_doc = bool(p) and (must_doc is None or any(x["doc_id"] == must_doc for x in p))
    return {"args": bool(m), "value": (s or {}).get("status") == "ok" and ok_doc,
            "answer": bool(cited) and all(c in pages for c in cited), "cite": {"cited_pages": cited, "returned_pages": sorted(pages)}}


REF = {}


def references(bridge):
    r = bridge.call("nearest_facility", {"point": {"lon": 35.286632, "lat": 32.206418}, "category": "pharmacy", "method": "walk_terrain", "k": 1,
                                         "include_routes": False})
    REF["E24"] = r["results"]["facilities"][0]["walk_terrain_min"]


def system_tests(bridge):
    """Failure handling (not LLM quality): Ollama down -> labelled fallback; MCP down -> clear error."""
    out = []
    bad = Agent(bridge)
    import agent as A
    old = A.OLLAMA_URL
    A.OLLAMA_URL = "http://127.0.0.1:9"          # closed port: simulated Ollama outage
    st = MapState()
    tr = bad.ask("ما عدد سكان مدينة نابلس عام 2020؟", st)
    A.OLLAMA_URL = old
    out.append({"id": "S1", "test": "Ollama unreachable", "mode": tr.mode, "error": tr.error,
                "tool": [c["name"] for c in tr.tool_calls], "status": [c["status"] for c in tr.tool_calls],
                "pass": tr.mode.startswith("fallback") and "NOT an LLM" in tr.mode and bool(tr.error)})
    dead = MCPBridge.__new__(MCPBridge)
    dead.session, dead.error, dead.thread = None, "simulated MCP outage", type("T", (), {"is_alive": lambda self: False})()
    r = dead.call("pcbs_indicator", {"indicator": "population", "locality": "Nablus"})
    out.append({"id": "S2", "test": "MCP server unavailable", "status": r["status"], "message": r["error"]["message"],
                "pass": r["status"] == "mcp_unavailable"})
    return out


def main(ids=None):
    sys.stdout.reconfigure(encoding="utf-8")
    bridge = MCPBridge()
    if not bridge.ok:
        sys.exit("MCP server failed: " + str(bridge.error))
    references(bridge)
    agents, rows = {}, []
    for c in CASES:
        if ids and c["id"] not in ids:
            continue
        ag = agents.get(c["chain"]) if c["chain"] else None
        st = ag._state if ag else MapState(point=c["point"], polygon=c["polygon"])
        ag = ag or Agent(bridge)
        ag._state = st
        agents[c["id"]] = ag
        t = time.perf_counter()
        tr = ag.ask(c["q"], st)
        sc = c["check"](tr)
        called = [x["name"] for x in tr.tool_calls]
        row = {"id": c["id"], "question": c["q"], "reference": c["ref"], "expected_tools": c["tools"], "called_tools": called,
               "tool": any(x["name"] in c["tools"] and x.get("selected_by", "llm") == "llm" for x in tr.tool_calls),
               "args": bool(sc.get("args")), "value": bool(sc.get("value")), "answer": bool(sc.get("answer")),
               "cite": sc.get("cite"), "mode": tr.mode, "llm_rounds": tr.llm_rounds, "unverified_no_tool": tr.unverified, "citations_removed": tr.citations_removed, "llm_seconds": round(tr.llm_seconds, 1),
               "total_seconds": round(time.perf_counter() - t, 1), "answer_text": tr.answer, "error": tr.error,
               "tool_calls": [{"name": x["name"], "model_args": x["model_args"], "status": x["status"], "seconds": x["seconds"],
                               "selected_by": x.get("selected_by", "llm"), "grounding_note": x.get("grounding_note")} for x in tr.tool_calls]}
        rows.append(row)
        print(f"{row['id']} tool={row['tool']} args={row['args']} value={row['value']} answer={row['answer']} "
              f"{row['total_seconds']}s {called}", flush=True)
        (OUT / "e2e_partial.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    sysr = system_tests(bridge) if not ids else []
    bridge.close()
    summ = {k: sum(r[k] for r in rows) for k in ("tool", "args", "value", "answer")}
    summ["n"] = len(rows)
    summ["all4"] = sum(r["tool"] and r["args"] and r["value"] and r["answer"] for r in rows)
    lat = sorted(r["total_seconds"] for r in rows)
    summ["latency_s"] = {"median": lat[len(lat) // 2] if lat else None, "max": max(lat) if lat else None, "min": min(lat) if lat else None}
    res = {"run_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": rows[0]["mode"] if rows else None,
           "summary": summ, "system_tests": sysr, "cases": rows}
    name = "e2e_arabic_results" + ("_subset" if ids else "")
    (OUT / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["| ID | Question | Expected tool | Called | Tool | Args | Value | Answer | s |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['question']} | {', '.join(r['expected_tools'])} | {', '.join(r['called_tools']) or '–'} | "
                  + " | ".join("✅" if r[k] else "❌" for k in ("tool", "args", "value", "answer")) + f" | {r['total_seconds']} |")
    (OUT / f"{name}.md").write_text("\n".join(md) + "\n\nSummary: " + json.dumps(summ) + "\n\nSystem tests: " +
                                     json.dumps(sysr, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summ), json.dumps(sysr, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:] or None)
