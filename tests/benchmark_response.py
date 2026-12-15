"""
Response-time benchmark of the Arabic app pipeline (Part D, 2026-12-15).

Measures, separately:
  * MCP server startup (process + engine data load)            -> "server_start_s"
  * per question: query routing (rule-based or LLM tool selection), GIS calculation (MCP tool time) and answer
    generation (template or LLM), for the FIRST request after startup (cold network/matrix caches) and for REPEATS.
  * optional (--llm): language-model cold load (Ollama load_duration after unloading) and the same questions through
    the LLM tool-selection path (fast path off).

Scenarios (reference point = Nablus centre, QGIS-checked):
  nearest_hospital   «ما أقرب مستشفى من النقطة التي اخترتها؟»
  pharmacy_500_800   «كم صيدلية ضمن 500 متر عبر طرق المشي من هذا الموقع؟» then «غيّرها لـ800 متر»
  clinic_sa_15       «أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة»

A fingerprint of each GIS result (facility ids + key numbers) is stored so that the before/after runs can be checked
for identical results.

Run: .venv\\Scripts\\python.exe -I tests\\benchmark_response.py <label> [--llm] [--repeats 3]
     -> tests/results/benchmark/benchmark_<label>.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import agent as A  # noqa: E402

PT = {"lon": 35.2568166, "lat": 32.2205323}
SCENARIOS = {
    "nearest_hospital": ["ما أقرب مستشفى من النقطة التي اخترتها؟"],
    "pharmacy_500_800": ["كم صيدلية ضمن 500 متر عبر طرق المشي من هذا الموقع؟", "غيّرها لـ800 متر"],
    "clinic_sa_15": ["أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة"],
}


def fingerprint(tr) -> str:
    """Stable digest of the GIS outputs of a turn (ids, distances, times, coverage) - not of timings."""
    parts = []
    for c in tr.tool_calls:
        s = c.get("structured") or {}
        r = s.get("results") or {}
        keep = {"status": s.get("status"), "net": (s.get("network_version") or {}).get("version")}
        if r.get("facilities"):
            keep["fac"] = [(f.get("fac_id"), f.get("network_distance_m"), f.get("walk_terrain_min"), f.get("route_length_m"))
                           for f in r["facilities"]]
        for k in ("count_total", "population_covered_pct", "population_covered", "network_length_km"):
            if k in r:
                keep[k] = r[k]
        parts.append(keep)
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def turn_row(tr):
    return {"question": tr.question, "mode": tr.mode.split(" ")[0], "intent": tr.intent, "routing_s": tr.selection_seconds,
            "gis_s": tr.gis_seconds, "answer_s": tr.answer_seconds, "total_s": tr.total_seconds,
            "tools": [(c["name"], c.get("status")) for c in tr.tool_calls], "fingerprint": fingerprint(tr)}


def run_scenario(bridge, qs, fast, network="inclusive"):
    ag = A.Agent(bridge, fast_path=fast)
    st = A.MapState(point=dict(PT), network_version=network)
    return [turn_row(ag.ask(q, st)) for q in qs]


def run_deferred(bridge, qs):
    """App behaviour after the change: the map + key numbers appear after the tool round (result_s); the language model
    then writes the answer in a second phase (full_s)."""
    ag = A.Agent(bridge, fast_path=False)
    st = A.MapState(point=dict(PT))
    rows = []
    for q in qs:
        t = time.perf_counter()
        tr = ag.ask(q, st, defer_answer=True)
        result_s = round(time.perf_counter() - t, 2)
        ag.write_answer(tr)
        row = turn_row(tr)
        row.update({"result_s": result_s, "full_s": round(time.perf_counter() - t, 2)})
        rows.append(row)
    return rows


def model_cold_load():
    """Unload the chat model, then time a one-token request; Ollama reports load_duration (ns)."""
    u = A.OLLAMA_URL
    try:
        requests.post(f"{u}/api/generate", json={"model": A.CHAT_MODEL, "keep_alive": 0}, timeout=60)
        time.sleep(2)
        t = time.perf_counter()
        r = requests.post(f"{u}/api/generate", json={"model": A.CHAT_MODEL, "prompt": "مرحبا", "stream": False,
                                                     "options": {"num_predict": 1, "num_ctx": A.NUM_CTX}, "keep_alive": "30m"},
                          timeout=600).json()
        return {"wall_s": round(time.perf_counter() - t, 2), "load_s": round(r.get("load_duration", 0) / 1e9, 2)}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--repeats", type=int, default=3)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out = {"label": a.label, "date": time.strftime("%Y-%m-%d %H:%M"), "point": PT}
    t = time.perf_counter()
    bridge = A.MCPBridge()
    out["server_start_s"] = round(time.perf_counter() - t, 2)
    print("server start", out["server_start_s"], "s")
    res = {}
    for name, qs in SCENARIOS.items():                       # first request after startup = cold caches for this network
        first = run_scenario(bridge, qs, True)
        reps = [run_scenario(bridge, qs, True) for _ in range(a.repeats)]
        res[name] = {"first": first, "repeats": reps,
                     "repeat_median_total_s": [statistics.median(r[i]["total_s"] for r in reps) for i in range(len(qs))],
                     "repeat_median_gis_s": [statistics.median(r[i]["gis_s"] for r in reps) for i in range(len(qs))],
                     "same_result_first_vs_repeats": all(r[i]["fingerprint"] == first[i]["fingerprint"] for r in reps for i in range(len(qs)))}
        print(name, "first", [x["total_s"] for x in first], "repeat median", res[name]["repeat_median_total_s"],
              [x["fingerprint"] for x in first])
    # Strict network: first request after the Inclusive caches are warm (Strict network loads on first use)
    res["nearest_hospital_strict"] = {"first": run_scenario(bridge, SCENARIOS["nearest_hospital"], True, "strict"),
                                      "repeats": [run_scenario(bridge, SCENARIOS["nearest_hospital"], True, "strict")]}
    print("strict first", res["nearest_hospital_strict"]["first"][0]["total_s"], "repeat", res["nearest_hospital_strict"]["repeats"][0][0]["total_s"])
    out["fast_path"] = res
    if a.llm:
        out["model_cold_load"] = model_cold_load()
        print("model cold load", out["model_cold_load"])
        llm = {}
        for name in ("nearest_hospital", "clinic_sa_15"):
            llm[name] = [run_scenario(bridge, SCENARIOS[name], False) for _ in range(2)]   # 1st = first LLM request after load
            print("llm", name, [[x["routing_s"], x["gis_s"], x["answer_s"], x["total_s"]] for r in llm[name] for x in r])
        out["llm_path"] = llm
        out["model_warm"] = A.Agent(bridge).warm()                  # what the app does in the background at startup
        print("model warm-up (app startup)", out["model_warm"])
        dfr = {}
        for name in ("nearest_hospital", "clinic_sa_15"):
            dfr[name] = [run_deferred(bridge, SCENARIOS[name]) for _ in range(2)]
            print("deferred", name, [[x["routing_s"], x["gis_s"], x["result_s"], x["full_s"]] for r in dfr[name] for x in r])
        out["llm_deferred"] = dfr
    bridge.close()
    d = ROOT / "tests/results/benchmark"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"benchmark_{a.label}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", d / f"benchmark_{a.label}.json")


if __name__ == "__main__":
    main()
