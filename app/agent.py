"""
Phase 4.3 - Arabic agent: Qwen3 (Ollama, local) selects MCP tools; the official MCP Python client executes them on the
project MCP server; compact results go back to the model; full GeoJSON goes only to the map.

No GIS calculation is done here: every number comes from an MCP tool. The only local data are a small gazetteer of
locality representative points (to turn a place name into a query point) - documented and labelled.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import intents
import presenters

ROOT = Path(__file__).resolve().parents[1]
OLLAMA_URL = os.environ.get("NABLUS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
# qwen3:4b (Ollama tag) is the thinking-only 2507 model: its template always thinks (250-1300 tokens/turn on this CPU),
# think=false and /no_think are ignored -> the same-size non-thinking sibling is the chat default (measured 2026-12-14).
CHAT_MODEL = os.environ.get("NABLUS_CHAT_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
NUM_CTX = int(os.environ.get("NABLUS_NUM_CTX", "4096"))
MAX_ROUNDS = 4

# Representative points (shapely representative_point of each PCBS locality polygon, EPSG:28191 -> EPSG:4326 with
# "Palestine 1923 to WGS 84 (1)"); used only to turn a locality name into a query location.
GAZETTEER = {
    "Nablus": ("نابلس", 35.255205, 32.216673), "Balata Camp": ("مخيم بلاطة", 35.286632, 32.206418),
    "'Askar Camp (al Qadeem)": ("مخيم عسكر القديم", 35.297951, 32.220365),
    "'Askar Camp (al Jadeed)": ("مخيم عسكر الجديد", 35.304247, 32.214701),
    "'Ein Beit el Ma Camp": ("مخيم عين بيت الماء", 35.250142, 32.230143), "Zawata": ("زواتا", 35.220983, 32.251919),
    "Beit Wazan": ("بيت وزن", 35.216563, 32.230703),
}


def _n(s: str) -> str:
    s = re.sub("[ً-ْـ'’()]", "", str(s)).lower()
    return re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي").strip()


def gazetteer_point(name: str):
    q = _n(name)
    for en, (ar, lon, lat) in GAZETTEER.items():
        if q and (q in _n(en) or q in _n(ar) or _n(ar) in q or (_n(en) in q)):
            return {"lon": lon, "lat": lat, "name_en": en, "name_ar": ar}
    return None


# =========================================================================================== MCP client bridge
class MCPBridge:
    """One persistent stdio MCP session (official SDK) on a background event loop, callable from any thread."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.session: ClientSession | None = None
        self.tools: list = []
        self.error: str | None = None
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        if not self._ready.wait(180):
            self.error = self.error or "MCP server did not start within 180 s"

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._main())

    async def _main(self):
        params = StdioServerParameters(command=str(ROOT / ".venv/Scripts/python.exe"), args=["-m", "mcp_server.server"],
                                       cwd=str(ROOT), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        try:
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    self.tools = (await s.list_tools()).tools
                    self.session = s
                    self._stop = asyncio.Event()
                    self._ready.set()
                    await self._stop.wait()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self._ready.set()

    @property
    def ok(self):
        return self.session is not None and self.error is None and self.thread.is_alive()

    def call(self, name: str, args: dict, timeout=300) -> dict:
        if not self.ok:
            return {"status": "mcp_unavailable", "error": {"message": f"MCP server not available: {self.error}"}, "results": {}}
        fut = asyncio.run_coroutine_threadsafe(self.session.call_tool(name, args), self.loop)
        try:
            res = fut.result(timeout)
        except Exception as e:
            return {"status": "mcp_unavailable", "error": {"message": f"MCP call failed: {type(e).__name__}: {e}"}, "results": {}}
        if res.isError or res.structuredContent is None:
            txt = " ".join(getattr(c, "text", "") for c in res.content)
            return {"status": "invalid_parameters", "error": {"message": txt[:400]}, "results": {}}
        return res.structuredContent

    def close(self):
        if self._stop is not None:
            self.loop.call_soon_threadsafe(self._stop.set)


# =========================================================================================== compact model-facing tools
CATS = ["hospital", "primary_care", "pharmacy"]          # website scope: walking access to these three facility types
METHODS = ["straight", "network_distance", "walk_constant", "walk_terrain"]


def _t(name, desc, props, req=()):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": props, "required": list(req)}}}


S = lambda d, **k: {"type": "string", "description": d, **k}   # noqa: E731
N = lambda d: {"type": "number", "description": d}             # noqa: E731
LOC = S("ONLY if the user explicitly names ONE locality; omit for the whole study area. Locality name (Nablus, Balata Camp, 'Askar Camp (al Qadeem), 'Askar Camp (al Jadeed), 'Ein Beit el Ma Camp, Zawata, Beit Wazan) or Arabic name")
COMPACT_TOOLS = [
    _t("find_facilities", "COUNT or list facilities in an area: 'how many X within N metres' (selected point + radius_m), in the drawn polygon, or in a named locality.",
       {"categories": {"type": "array", "items": {"type": "string", "enum": CATS}},
        "radius_m": N("Radius in metres around the selected point or place"),
        "area": S("Which area", enum=["selected_point", "drawn_polygon", "place", "locality"]),
        "place": LOC, "distance_method": S("straight (default) or network_distance", enum=["straight", "network_distance"])},
       ["area"]),
    _t("nearest_facility", "Only for 'nearest/closest/how long to reach' questions: ranked nearest facilities of one category with walking distance/time and routes. Not for counting within a distance.",
       {"category": S("Category", enum=CATS), "from": S("Location", enum=["selected_point", "place", "coordinates"]),
        "place": LOC, "lon": N("Longitude if from=coordinates"), "lat": N("Latitude if from=coordinates"),
        "method": S("Ranking measure (default walk_terrain)", enum=METHODS), "k": {"type": "integer", "description": "How many (default 3)"}},
       ["category", "from"]),
    _t("service_area", "Walking service area (network lines) within a time or distance of the nearest facility of a category, with population covered.",
       {"category": S("Category", enum=CATS), "minutes": N("Time threshold in minutes"), "metres": N("Distance threshold in metres"),
        "terrain": {"type": "boolean", "description": "true = slope-adjusted walking time (default), false = constant speed"}, "locality": LOC},
       ["category"]),
    _t("coverage_gaps", "Underserved population beyond a time/distance threshold from a category, by locality.",
       {"category": S("Category", enum=CATS), "minutes": N("Threshold minutes"), "metres": N("Threshold metres (network distance)"), "locality": LOC},
       ["category"]),
    _t("pcbs_indicator", "Official PCBS population figures per locality (years 2017-2021 only) or growth between years.",
       {"indicator": S("Indicator", enum=["population", "population_change", "population_growth_pct", "other"]),
        "locality": LOC, "year": {"type": "integer"}, "year_from": {"type": "integer"}, "year_to": {"type": "integer"},
        "other_name": S("If indicator=other: what was asked (e.g. age 65+)")}, ["indicator"]),
    _t("summarize_by", "Only when the user asks to COMPARE or RANK localities (e.g. facilities per 10,000 residents per locality). For one study-area percentage use service_area.",
       {"metric": S("Metric", enum=["facilities_per_10k", "facility_count", "population_2020", "pct_population_within", "median_value", "gap_population"]),
        "category": S("Category (optional for counts)", enum=CATS), "minutes": N("Threshold minutes for pct/gap metrics")}, ["metric"]),
    _t("list_layers", "List the datasets and their dates/sources.", {}),
]

SYSTEM = """You are the assistant of a GIS healthcare-accessibility study of Nablus (Palestine). Answer in Modern Standard Arabic.
Rules:
- Scope: walking access and walking routes to hospitals, primary care clinics and pharmacies in the 7 Nablus study localities.
- For ANY factual question call a tool; never answer numbers, facilities, populations or routes from memory.
- Do NOT add a locality unless the user names one; questions without a place refer to the whole study area (7 localities).
- Follow-up questions ("change the distance to 800 m") must call the tool again with the changed value.
- Driving/car questions: there is no driving model; call nearest_facility (walking) and say driving time is not modelled.
- Use the map selection when the user says "this location/the point I chose/the area I drew" (selected_point / drawn_polygon).
- Categories: مستشفى=hospital, عيادة/مركز صحي/رعاية أولية=primary_care, صيدلية=pharmacy. Other services (dentists, dialysis, emergency, documents, policies) are outside this site's scope: say so briefly; do not guess.
- Walking only (no driving model). Population = PCBS 2020 projections; roads/facilities = OpenStreetMap Dec 2026.
- After the tool result: report the exact numbers with units, mention the reference years, and state one key limitation briefly. If status is not ok, explain the reason politely; never invent a value, year or route.
- Be concise (max ~120 words)."""


# =========================================================================================== result compaction (LLM view)
def _round(x):
    return round(x, 1) if isinstance(x, float) else x


def compact(tool: str, r: dict) -> dict:
    out = {"status": r.get("status")}
    if r.get("error"):
        out["error"] = r["error"].get("message", "")[:300]
    res = r.get("results") or {}
    if tool == "find_facilities" and res:
        out.update(count_total=res.get("count_total"), count_by_category=res.get("count_by_category"),
                   operators_unknown=res.get("operators_unknown"),
                   facilities=[{k: _round(f.get(k)) for k in ("name_ar", "name_en", "category", "straight_distance_m", "network_distance_m")}
                               for f in res.get("facilities", [])[:6]])
    elif tool == "nearest_facility" and res:
        fs = res.get("facilities", [])
        if fs and fs[0].get(res.get("ranked_by")) is not None:
            out["NEAREST"] = {k: _round(fs[0].get(k)) for k in ("name_ar", "name_en", "network_distance_m", "walk_terrain_min", "walk_constant_min")}
        out.update(ranked_by=res.get("ranked_by"), snap=res.get("snap"),
                   facilities=[{k: _round(f.get(k)) for k in ("rank", "name_ar", "name_en", "straight_distance_m", "network_distance_m",
                                                               "walk_constant_min", "walk_terrain_min", "network_status")}
                               for f in res.get("facilities", [])])
    elif tool == "service_area" and res:
        out.update({k: res.get(k) for k in ("threshold", "unit", "network_length_km", "population_total", "population_covered",
                                            "population_covered_pct", "population_unreachable", "population_area")})
    elif tool == "coverage_gaps" and res:
        out.update({k: res.get(k) for k in ("threshold", "unit", "population_total", "gap_population", "gap_pct", "gap_origins",
                                            "residential_area_dunam")})
        out["by_locality"] = [{k: x[k] for k in ("locality", "gap_population", "gap_pct")} for x in res.get("by_locality", [])]
        out["note"] = "Population, not residential land area (no residential polygons)."
    elif tool == "pcbs_indicator" and res:
        out.update({k: v for k, v in res.items() if k != "method"})
    elif tool == "summarize_by" and res:
        key = res.get("ranked_by")
        out["ranked_by"] = key
        out["ranked"] = [{k: x.get(k) for k in ("rank", "locality", "locality_ar", "pcbs_population_2020", "facility_count", key)}
                         for x in res.get("ranked", [])]
    elif tool == "list_layers" and res:
        out["layers"] = [l["name"] for l in res.get("layers", [])]
    if r.get("reference_dates"):
        out["reference_dates"] = r["reference_dates"]
    if r.get("network_version"):
        out["network"] = r["network_version"].get("version")
    lim = (r.get("limitations") or [])[:1] + (r.get("warnings") or [])[:2]
    if lim:
        out["notes"] = lim
    return out


# =========================================================================================== agent
@dataclass
class MapState:
    point: dict | None = None        # {"lon","lat"}
    polygon: dict | None = None      # GeoJSON geometry
    network_version: str = "inclusive"
    speed_m_s: float | None = 1.35   # flat walking speed sent to every time-based tool (None -> 1.35)
    last_call: dict | None = None    # last SUCCESSFUL tool name + compact args (LLM follow-up context)
    last_radius_search: dict | None = None   # last SUCCESSFUL point + radius find_facilities: {"mcp_args", "status"}
    last_threshold_call: dict | None = None  # last SUCCESSFUL service_area / coverage_gaps: {"tool", "mcp_args"}


@dataclass
class TurnResult:
    question: str
    answer: str
    mode: str                                   # "llm" or "fallback (rule-based, NOT an LLM)"
    tool_calls: list = field(default_factory=list)   # {"name","model_args","mcp_args","status","seconds","structured"}
    llm_seconds: float = 0.0
    total_seconds: float = 0.0
    llm_rounds: int = 0
    error: str | None = None
    unverified: bool = False                    # True if the final answer used no tool result
    selection_seconds: float = 0.0              # tool selection (LLM round 1, or ~0 for the deterministic path)
    gis_seconds: float = 0.0                    # MCP/GIS execution
    answer_seconds: float = 0.0                 # answer generation (LLM) or template formatting
    intent: str | None = None                   # deterministic intent, if the fast path was used


def to_mcp_args(name: str, a: dict, st: MapState) -> tuple[dict | None, str | None]:
    """Translate compact model arguments into full MCP arguments (no computation)."""
    a = {k: v for k, v in (a or {}).items() if v not in (None, "", [])}
    nv = {"network_version": a.get("network") or st.network_version}
    sp = {"speed_m_s": float(st.speed_m_s or 1.35)}

    def where(kind, place):
        if kind == "selected_point":
            return (st.point, None) if st.point else (None, "No point is selected on the map. Ask the user to click a location on the map.")
        if kind == "coordinates":
            if "lon" in a and "lat" in a:
                return intents.validate_lonlat(a["lon"], a["lat"])
            return None, "الإحداثيات ناقصة: أدخل خط الطول ودائرة العرض."
        g = gazetteer_point(place or "")
        if g:
            return {"lon": g["lon"], "lat": g["lat"]}, None
        return None, f"Place '{place}' is not one of the 7 study localities; give coordinates or select a point on the map."

    if name == "find_facilities":
        out = {"categories": a.get("categories") or CATS, "distance_method": a.get("distance_method", "straight"), **nv}
        area = a.get("area") or ("drawn_polygon" if st.polygon and "radius_m" not in a else "selected_point")
        if area == "coordinates":
            p, err = where("coordinates", None)
            if err:
                return None, err
            out["point"], out["radius_m"] = p, float(a.get("radius_m") or 500)
            return out, None
        if area == "drawn_polygon":
            if not st.polygon:
                return None, "No polygon is drawn on the map. Ask the user to draw one."
            out["polygon"] = st.polygon
            out.pop("distance_method")
        elif area == "locality" or (area == "place" and not a.get("radius_m")):
            out["locality"] = a.get("place") or a.get("locality")      # a named place without a radius = the locality polygon
            out.pop("distance_method")
        else:
            p, err = where("selected_point" if area == "selected_point" else "place", a.get("place"))
            if err:
                return None, err
            out["point"], out["radius_m"] = p, float(a.get("radius_m") or 500)
        return out, None
    if name == "nearest_facility":
        p, err = where(a.get("from", "selected_point"), a.get("place"))
        if err:
            return None, err
        return {"point": p, "category": a.get("category", "hospital"), "method": a.get("method", "walk_terrain"),
                "k": int(a.get("k", 3)), **nv, **sp}, None
    if name in ("service_area", "coverage_gaps"):
        out = {"category": a.get("category", "primary_care"), **nv, **sp}
        if "metres" in a:
            out.update(threshold=float(a["metres"]), unit="m", method="network_distance")
        else:
            out.update(threshold=float(a.get("minutes", 15)), unit="min",
                       method="walk_terrain" if a.get("terrain", True) else "walk_constant")
        if a.get("locality"):
            out["locality"] = a["locality"]
        if name == "service_area":
            out["simplify_m"] = 2.0
        else:
            out["max_features"] = 2000
        return out, None
    if name == "pcbs_indicator":
        ind = a.get("indicator", "population")
        if ind == "other":
            ind = a.get("other_name") or "other"
        return {"indicator": ind, **{k: a[k] for k in ("locality", "year", "year_from", "year_to") if k in a}}, None
    if name == "summarize_by":
        out = {"metric": a.get("metric", "facilities_per_10k"), **nv, **sp}    # settings reach coverage/time rankings
        if out["metric"] in ("facility_count", "facilities_per_10k") and not a.get("category"):
            return None, "حدّد نوع المرفق (مستشفى، رعاية أولية/عيادة، صيدلية) لترتيب التجمعات."
        if a.get("category"):
            out["category"] = a["category"]
        if a.get("minutes"):
            out.update(threshold=float(a["minutes"]), unit="min", method="walk_terrain")
        elif a.get("metres"):
            out.update(threshold=float(a["metres"]), unit="m", method="network_distance")
        elif out["metric"] == "median_value":
            out.update(unit="min", method="walk_terrain")
        return out, None
    if name == "list_layers":
        return {}, None
    return None, f"Unknown tool {name}"



# =========================================================================================== deterministic safeguards
_LOC_KEYS = {"Nablus": ["نابلس", "nablus"], "Balata Camp": ["بلاطه", "بلاطة", "balata"],
             "'Askar Camp (al Qadeem)": ["عسكر", "askar"], "'Askar Camp (al Jadeed)": ["عسكر", "askar"],
             "'Ein Beit el Ma Camp": ["عين بيت الماء", "عين بيت الما", "ein beit"], "Zawata": ["زواتا", "zawata"],
             "Beit Wazan": ["بيت وزن", "beit wazan"]}


def locality_mentioned(loc: str, question: str, st: "MapState") -> bool:
    """Was this locality actually named by the user (in this question or the previous tool call being followed up)?"""
    text = _n(question) + " " + _n(json.dumps(st.last_call or {}, ensure_ascii=False))
    g = gazetteer_point(loc)
    if g:
        return any(_n(k) in text for k in _LOC_KEYS.get(g["name_en"], [g["name_en"], g["name_ar"]]))
    return _n(loc) in text


def ground_args(name: str, margs: dict, question: str, st: "MapState"):
    """Reject or drop a locality the user never mentioned (prevents silent scope changes and place substitution);
    years written by the user override/fill the model's year arguments (prevents presenting 2020 data as another year)."""
    note = None
    if name == "pcbs_indicator":
        yrs = [int(y) for y in re.findall(r"(?<!\d)(20\d\d|19\d\d)(?!\d)", question.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")))]
        margs = dict(margs)
        if len(yrs) == 1 and margs.get("indicator") in (None, "population", "other"):
            if margs.get("year") != yrs[0]:
                note = f"year set to {yrs[0]} as written by the user"
            margs["year"] = yrs[0]
        elif len(yrs) >= 2 and margs.get("indicator") in ("population_change", "population_growth_pct"):
            margs["year_from"], margs["year_to"] = min(yrs), max(yrs)
    for key in ("locality", "place"):
        loc = margs.get(key)
        if not loc or locality_mentioned(str(loc), question, st):
            continue
        if name == "pcbs_indicator" or (name in ("nearest_facility", "find_facilities") and margs.get("from", margs.get("area")) in ("place", "locality")):
            return None, (f"The place '{loc}' was not mentioned by the user. Call the tool again using exactly the place name the user "
                          f"wrote (even if it is not one of the 7 localities; the tool will report it), or omit it.")
        margs = {k: v for k, v in margs.items() if k != key}
        note = f"locality '{loc}' dropped (not named by the user) -> whole study area"
    return margs, note





OK_STATUSES = ("ok", "no_results")


def remember(st: MapState, name: str, compact_args: dict | None, mcp_args: dict | None, res: dict):
    """Update follow-up state ONLY after a successful call; failed or unrelated calls never overwrite it."""
    if res.get("status") not in OK_STATUSES or mcp_args is None:
        return
    st.last_call = {"tool": name, "args": compact_args or {}}
    if name == "find_facilities" and "radius_m" in mcp_args and "point" in mcp_args:
        st.last_radius_search = {"mcp_args": dict(mcp_args), "status": res.get("status")}
    elif name in ("service_area", "coverage_gaps"):
        st.last_threshold_call = {"tool": name, "mcp_args": dict(mcp_args)}


def apply_settings(name: str, full: dict, st: MapState) -> dict:
    """Follow-ups reuse stored arguments but always use the CURRENT sidebar network/speed where applicable."""
    full = dict(full)
    if name in ("service_area", "coverage_gaps", "nearest_facility", "summarize_by"):
        full["network_version"] = st.network_version
        full["speed_m_s"] = float(st.speed_m_s or 1.35)
    elif name == "find_facilities":
        full["network_version"] = st.network_version
    return full


def run_plan(pl, st: MapState, bridge: MCPBridge, question: str, mode: str, step=None) -> TurnResult:
    """Execute a deterministic plan (no language model): tool call(s) + grounded Arabic template answer."""
    t0 = time.perf_counter()
    step = step or (lambda *_: None)
    tr = TurnResult(question=question, answer="", mode=mode, intent=pl.intent)
    tr.selection_seconds = round(time.perf_counter() - t0, 3)
    if pl.kind == "clarify":
        tr.answer = "❓ " + pl.message
        tr.total_seconds = round(time.perf_counter() - t0, 2)
        return tr
    for name, a, _lab in pl.calls:
        step("tool", name)
        if a.get("_full"):
            mcp_args, err = apply_settings(name, pl.full_args, st), None
        else:
            mcp_args, err = to_mcp_args(name, a, st)
        t2 = time.perf_counter()
        res = {"status": "needs_input", "error": {"message": err}, "results": {}} if err else bridge.call(name, mcp_args)
        sec = round(time.perf_counter() - t2, 2)
        tr.gis_seconds += sec
        call = {"name": name, "model_args": None if a.get("_full") else a, "mcp_args": mcp_args, "status": res.get("status"),
                "seconds": sec, "structured": res, "selected_by": f"deterministic ({pl.intent})"}
        tr.tool_calls.append(call)
        remember(st, name, None if a.get("_full") else a, mcp_args, res)
        step("result", call)
    t3 = time.perf_counter()
    if pl.intent == "compare_networks":
        tr.answer = presenters.compare_answer(tr.tool_calls)
    else:
        c = tr.tool_calls[-1]
        tr.answer = presenters.answer_for(c["name"], c["structured"], c["mcp_args"] or {})
        if pl.intent == "followup_radius" and c["status"] in OK_STATUSES:
            tr.answer = "🔁 أُعيد البحث نفسه (الموقع والفئة وطريقة المسافة نفسها) بعد تغيير نصف القطر فقط.\n\n" + tr.answer
    tr.answer_seconds = round(time.perf_counter() - t3, 3)
    tr.gis_seconds = round(tr.gis_seconds, 2)
    tr.total_seconds = round(time.perf_counter() - t0, 2)
    return tr


class Agent:
    def __init__(self, bridge: MCPBridge, model: str = CHAT_MODEL, num_ctx: int = NUM_CTX, fast_path: bool = True):
        self.bridge, self.model, self.num_ctx, self.fast_path = bridge, model, num_ctx, fast_path
        self.history: list[dict] = []        # compact past turns: user + assistant text only

    # ---------------------------------------------------------------- Ollama
    def ollama_ok(self) -> tuple[bool, str]:
        try:
            tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5).json()
            names = [m["name"] for m in tags.get("models", [])]
            return (self.model in names), ("ok" if self.model in names else f"model {self.model} not installed")
        except Exception as e:
            return False, f"Ollama not reachable at {OLLAMA_URL}: {type(e).__name__}"

    def _chat(self, messages, tools=True):
        body = {"model": self.model, "messages": messages, "stream": False, "think": False, "keep_alive": "30m",
                "options": {"num_ctx": self.num_ctx, "temperature": 0.1, "top_p": 0.9,
                            "num_predict": 400 if not tools else 320}}
        if tools:
            body["tools"] = COMPACT_TOOLS
        r = requests.post(f"{OLLAMA_URL}/api/chat", json=body, timeout=900)
        r.raise_for_status()
        return r.json()

    def _context_msg(self, st: MapState) -> str:
        parts = [f"Map selection: point={'yes (lon %.5f, lat %.5f)' % (st.point['lon'], st.point['lat']) if st.point else 'none'}; "
                 f"polygon={'yes' if st.polygon else 'none'}; network={st.network_version}."]
        if st.last_call:
            parts.append("Previous tool call (reuse its arguments for follow-up questions): "
                         + json.dumps(st.last_call, ensure_ascii=False))
        return " ".join(parts)

    # ---------------------------------------------------------------- main turn
    def ask(self, question: str, st: MapState, on_step=None) -> TurnResult:
        t0 = time.perf_counter()
        step = on_step or (lambda *_: None)
        pl = intents.plan(question, st)
        if pl is not None and (self.fast_path or pl.intent == "out_of_scope"):   # the scope gate applies in every mode
            tr = run_plan(pl, st, self.bridge, question, "deterministic (rule-based tool selection, template answer; NOT an LLM)", step)
            self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": tr.answer[:600]}]
            return tr
        tr = TurnResult(question=question, answer="", mode="llm")
        msgs = [{"role": "system", "content": SYSTEM}] + self.history[-4:] + [
            {"role": "system", "content": self._context_msg(st)}, {"role": "user", "content": question}]
        try:
            for rnd in range(MAX_ROUNDS):
                step("llm", rnd)
                t1 = time.perf_counter()
                resp = self._chat(msgs, tools=True)
                dt = time.perf_counter() - t1
                tr.llm_seconds += dt
                if tr.tool_calls:
                    tr.answer_seconds += dt        # rounds after a tool result are answer generation
                else:
                    tr.selection_seconds += dt
                tr.llm_rounds += 1
                m = resp["message"]
                calls = m.get("tool_calls") or []
                if not calls and not tr.tool_calls and not getattr(tr, "_reminded", False):
                    # integrity guard: a factual answer must come from a tool -> one forced retry
                    tr._reminded = True
                    msgs.append({"role": "assistant", "content": m.get("content", "")})
                    msgs.append({"role": "system", "content": "You answered without calling a tool. Call the appropriate tool now "
                                 "(nearest_facility for travel questions - walking only; find_facilities for counts; service_area or "
                                 "coverage_gaps for population access; repeat the previous tool with the changed "
                                 "value for follow-ups). Do not answer from memory."})
                    continue
                if not calls and not tr.tool_calls:
                    rr = route_rule(question, st)
                    if rr:
                        name, a = rr
                        step("tool", name)
                        mcp_args, err = to_mcp_args(name, a, st)
                        t2 = time.perf_counter()
                        res = {"status": "needs_input", "error": {"message": err}, "results": {}} if err else self.bridge.call(name, mcp_args)
                        sec = round(time.perf_counter() - t2, 2)
                        tr.gis_seconds += sec
                        tr.tool_calls.append({"name": name, "model_args": a, "mcp_args": mcp_args, "status": res.get("status"), "seconds": sec,
                                              "structured": res, "selected_by": "rule_router (LLM selected no tool)"})
                        remember(st, name, a, mcp_args, res)
                        step("result", tr.tool_calls[-1])
                        msgs.append({"role": "system", "content": "Tool result (selected by the rule router): "
                                     + json.dumps(compact(name, res), ensure_ascii=False) + " Answer using only this result."})
                        continue
                if not calls:
                    tr.answer = _clean(m.get("content", ""))
                    tr.unverified = not tr.tool_calls
                    break
                msgs.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": calls})
                for c in calls[:2]:
                    name = c["function"]["name"]
                    margs = c["function"].get("arguments") or {}
                    if isinstance(margs, str):
                        try:
                            margs = json.loads(margs)
                        except json.JSONDecodeError:
                            margs = {}
                    step("tool", name)
                    margs, gnote = ground_args(name, margs, question, st)
                    if margs is None:
                        tr.tool_calls.append({"name": name, "model_args": c["function"].get("arguments"), "mcp_args": None,
                                              "status": "rejected_ungrounded_locality", "seconds": 0, "selected_by": "llm",
                                              "structured": {"status": "rejected_ungrounded_locality", "error": {"message": gnote}}})
                        msgs.append({"role": "tool", "content": json.dumps({"status": "rejected", "error": gnote}, ensure_ascii=False)})
                        continue
                    mcp_args, err = to_mcp_args(name, margs, st)
                    t2 = time.perf_counter()
                    if err:
                        res = {"status": "needs_input", "error": {"message": err}, "results": {}}
                    else:
                        res = self.bridge.call(name, mcp_args)
                    sec = round(time.perf_counter() - t2, 2)
                    tr.gis_seconds += sec
                    tr.tool_calls.append({"name": name, "model_args": margs, "mcp_args": mcp_args, "status": res.get("status"),
                                          "seconds": sec, "structured": res, "selected_by": "llm",
                                          "grounding_note": gnote})
                    remember(st, name, margs, mcp_args, res)
                    step("result", tr.tool_calls[-1])
                    cres = compact(name, res)
                    if gnote:
                        cres["scope_note"] = gnote
                    msgs.append({"role": "tool", "content": json.dumps(cres, ensure_ascii=False)})
            else:
                step("llm", "final")
                t1 = time.perf_counter()
                resp = self._chat(msgs, tools=False)
                tr.llm_seconds += time.perf_counter() - t1
                tr.answer_seconds += time.perf_counter() - t1
                tr.llm_rounds += 1
                tr.answer = _clean(resp["message"].get("content", ""))
        except requests.RequestException as e:
            tr.error = f"Ollama error: {type(e).__name__}: {e}"
            fb = fallback(question, st, self.bridge)
            fb.error = tr.error
            fb.total_seconds = round(time.perf_counter() - t0, 2)
            return fb
        tr.selection_seconds, tr.answer_seconds = round(tr.selection_seconds, 2), round(tr.answer_seconds, 2)
        tr.gis_seconds = round(tr.gis_seconds, 2)
        tr.total_seconds = round(time.perf_counter() - t0, 2)
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": tr.answer[:600]}]
        return tr


def _clean(t: str) -> str:
    return re.sub(r"<think>.*?</think>", "", t or "", flags=re.S).strip()


# =========================================================================================== deterministic fallback
def route_rule(question: str, st: MapState):
    """Deterministic keyword router (no language model). Returns (tool, compact args) or None."""
    q = _n(question)
    cat = ("hospital" if "مستشف" in q else "pharmacy" if "صيدل" in q
           else "primary_care" if any(w in q for w in ("عياد", "مركز صحي", "رعايه")) else None)
    num = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", question.replace(",", ""))]
    place = next((en for en, (ar, *_r) in GAZETTEER.items() if _n(ar) in q or _n(en) in q), None)
    coords = re.findall(r"3[45]\.\d+", question)
    lat = re.findall(r"3[12]\.\d+", question)
    if cat and coords and lat:
        return "nearest_facility", {"category": cat, "from": "coordinates", "lon": float(coords[0]), "lat": float(lat[0])}
    if any(w in q for w in ("عدد السكان", "سكان")) and not cat:
        if not place and "نابلس" not in q:
            return None
        years = [int(x) for x in num if 1900 < x < 2100]
        name, a = "pcbs_indicator", {"indicator": "population", "locality": place or "Nablus", **({"year": years[0]} if years else {})}
    elif "لكل" in q and "10" in q.replace(",", ""):
        name, a = "summarize_by", {"metric": "facilities_per_10k"}
    elif "اقرب" in q and cat:
        name, a = "nearest_facility", {"category": cat, "from": "place" if place else "selected_point", "place": place}
    elif "دقيق" in q and cat:
        name, a = "service_area", {"category": cat, "minutes": num[0] if num else 15}
    elif cat and ("متر" in q or "كم" in q):
        name, a = "find_facilities", {"categories": [cat], "radius_m": num[0] if num else 500, "area": "selected_point"}
    else:
        return None
    return name, a


def fallback(question: str, st: MapState, bridge: MCPBridge) -> TurnResult:
    """Rule-based keyword router used ONLY when the LLM is unavailable. It is NOT a language model: it fills an answer
    template with the MCP result. Clearly labelled in the UI and tests."""
    t0 = time.perf_counter()
    mode = "fallback (rule-based, NOT an LLM)"
    pl = intents.plan(question, st)
    if pl is not None:
        tr = run_plan(pl, st, bridge, question, mode)
        tr.answer = "[وضع احتياطي – ليس نموذج لغة]\n\n" + tr.answer
        return tr
    rr = route_rule(question, st)
    if not rr:
        return TurnResult(question, "الوضع الاحتياطي (غير ذكي) لم يتعرّف على السؤال. يرجى تشغيل نموذج اللغة أو إعادة الصياغة.",
                          "fallback (rule-based, NOT an LLM)", total_seconds=round(time.perf_counter() - t0, 2))
    name, a = rr
    mcp_args, err = to_mcp_args(name, a, st)
    t2 = time.perf_counter()
    res = {"status": "needs_input", "error": {"message": err}, "results": {}} if err else bridge.call(name, mcp_args)
    sec = round(time.perf_counter() - t2, 2)
    remember(st, name, a, mcp_args, res)
    ans = "[وضع احتياطي – ليس نموذج لغة]\n\n" + presenters.answer_for(name, res, mcp_args or {})
    return TurnResult(question, ans, mode, gis_seconds=sec,
                      tool_calls=[{"name": name, "model_args": a, "mcp_args": mcp_args, "status": res.get("status"), "seconds": sec,
                                   "structured": res, "selected_by": "fallback rule router"}], total_seconds=round(time.perf_counter() - t0, 2))
