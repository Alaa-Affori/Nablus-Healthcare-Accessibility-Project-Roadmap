"""
Real MCP client harness: starts the project server as a subprocess over stdio (official `mcp` SDK client), lists its tools
and runs a list of tool calls. Used by tests/test_mcp_server.py and runnable on its own:

    .venv\\Scripts\\python.exe tests\\mcp_client_session.py      -> writes tests/results/mcp_client_transcript.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
OUT = ROOT / "tests" / "results" / "mcp_client_transcript.json"

NABLUS_CENTRE = {"lon": 35.2568166, "lat": 32.2205323}        # old-city area (same point as tests/test_environment.py)
BALATA = {"lon": 35.286632, "lat": 32.206418}                 # representative point of the Balata Camp polygon
JENIN = {"lon": 35.30, "lat": 32.46}                          # Jenin city, outside the modeled coverage
UNSNAPPED = {"lon": 35.29999986257833, "lat": 32.24416663185083}   # origin P04640 (658 m from the Inclusive network)
DISCONNECTED = {"lon": 35.24749986271616, "lat": 32.218333298500255}  # origin P01705 (disconnected component)
DRAWN = {"type": "Polygon", "coordinates": [[[35.250, 32.217], [35.264, 32.217], [35.264, 32.226], [35.250, 32.226], [35.250, 32.217]]]}
BOWTIE = {"type": "Polygon", "coordinates": [[[35.25, 32.21], [35.26, 32.22], [35.26, 32.21], [35.25, 32.22], [35.25, 32.21]]]}

# (id, Arabic/English question, tool, arguments)
SCENARIOS = [
    ("Q1", "ما أقرب مستشفى إلى النقطة التي اخترتها؟", "nearest_facility",
     {"point": NABLUS_CENTRE, "category": "مستشفى", "method": "walk_terrain", "k": 3}),
    ("Q2", "كم صيدلية تقع ضمن 500 متر من هذا الموقع؟", "find_facilities",
     {"categories": ["صيدلية"], "point": NABLUS_CENTRE, "radius_m": 500}),
    ("Q15", "غيّر المسافة إلى 800 متر وأعد الحساب.", "find_facilities",
     {"categories": ["صيدلية"], "point": NABLUS_CENTRE, "radius_m": 800}),
    ("Q2n", "(network variant) pharmacies within 500 m walking-network distance", "find_facilities",
     {"categories": ["pharmacy"], "point": NABLUS_CENTRE, "radius_m": 500, "distance_method": "network_distance"}),
    ("Q15n", "(network variant) follow-up 800 m", "find_facilities",
     {"categories": ["pharmacy"], "point": NABLUS_CENTRE, "radius_m": 800, "distance_method": "network_distance"}),
    ("Q3", "كم عدد المرافق الصحية حسب النوع في المنطقة التي رسمتها؟", "find_facilities", {"polygon": DRAWN}),
    ("Q4", "أظهر المناطق التي تبعد أقل من 15 دقيقة مشياً عن عيادة.", "service_area",
     {"category": "عيادة", "threshold": 15, "unit": "min", "method": "walk_terrain", "simplify_m": 2}),
    ("Q5", "Walking (not driving) from Balata Camp to the nearest hospital", "nearest_facility",
     {"point": BALATA, "category": "hospital", "method": "walk_terrain", "k": 1}),
    ("Q6", "Which populated areas are more than 1 km (network) from a pharmacy?", "coverage_gaps",
     {"category": "pharmacy", "threshold": 1000, "unit": "m", "method": "network_distance", "max_features": 50}),
    ("Q10", "ما عدد السكان المتوقع لمدينة نابلس عام 2026؟", "pcbs_indicator",
     {"indicator": "population", "locality": "نابلس", "year": 2026}),
    ("Q10b", "Nablus population 2020 (available year)", "pcbs_indicator",
     {"indicator": "population", "locality": "نابلس", "year": 2020}),
    ("Q11", "أي التجمعات لديها أقل عدد من المرافق الصحية لكل 10,000 نسمة؟", "summarize_by", {"metric": "facilities_per_10k"}),
    ("Q12", "Share of residents aged 65+ in Balata Camp", "pcbs_indicator",
     {"indicator": "age_65_plus", "locality": "Balata Camp"}),
    ("Q13", "Population growth 2020-2026 in 'Askar Camp (al Jadeed)", "pcbs_indicator",
     {"indicator": "population_growth_pct", "locality": "150931", "year_from": 2020, "year_to": 2026}),
    ("Q13b", "Population growth 2017-2021 in 'Askar Camp (al Jadeed)", "pcbs_indicator",
     {"indicator": "population_growth_pct", "locality": "150931", "year_from": 2017, "year_to": 2021}),
    ("Q16", "ما أقرب مستشفى إلى موقع في جنين؟", "nearest_facility", {"point": JENIN, "category": "مستشفى"}),
    ("Q17", "أين أقرب مركز غسيل كلى؟", "nearest_facility", {"point": NABLUS_CENTRE, "category": "مركز غسيل كلى"}),
    ("Q18", "ما عدد سكان حي رفيديا؟", "pcbs_indicator", {"indicator": "population", "locality": "رفيديا"}),
    ("E1", "unsnapped location", "nearest_facility", {"point": UNSNAPPED, "category": "pharmacy", "method": "walk_constant"}),
    ("E2", "location disconnected in the modeled network", "nearest_facility",
     {"point": DISCONNECTED, "category": "hospital", "method": "network_distance"}),
    ("E3", "invalid (self-intersecting) polygon", "find_facilities", {"polygon": BOWTIE}),
    ("E4", "minute threshold with a distance method", "coverage_gaps",
     {"category": "pharmacy", "threshold": 10, "unit": "min", "method": "straight"}),
    ("E5", "threshold missing for a threshold metric", "summarize_by", {"metric": "pct_population_within", "category": "hospital"}),
    ("L1", "list layers", "list_layers", {}),
    ("A4", "coverage gaps: hospital > 30 min terrain walk, by locality", "coverage_gaps",
     {"category": "hospital", "threshold": 30, "unit": "min", "method": "walk_terrain", "include_geometry": False}),
    ("A5r", "% population within 15 min of primary care, ranked", "summarize_by",
     {"metric": "pct_population_within", "category": "primary_care", "threshold": 15, "unit": "min"}),
]
INVALID_SCHEMA_CALLS = [("S1", "find_facilities", {"point": NABLUS_CENTRE, "radius_m": -5}),
                        ("S2", "nearest_facility", {"point": {"lon": 999, "lat": 32.2}, "category": "hospital"})]


async def _session(scenarios, invalid):
    params = StdioServerParameters(command=str(PY), args=["-m", "mcp_server.server"], cwd=str(ROOT))
    out = {"server": None, "tools": [], "calls": []}
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            out["server"] = {"name": init.serverInfo.name, "protocol": init.protocolVersion}
            tl = await s.list_tools()
            out["tools"] = [{"name": t.name, "read_only": bool(t.annotations and t.annotations.readOnlyHint),
                             "input_schema": t.inputSchema, "has_output_schema": t.outputSchema is not None} for t in tl.tools]
            for sid, q, tool, args in scenarios:
                t0 = time.perf_counter()
                res = await s.call_tool(tool, args)
                out["calls"].append({"id": sid, "question": q, "tool": tool, "arguments": args, "is_error": res.isError,
                                     "seconds": round(time.perf_counter() - t0, 2), "structured": res.structuredContent,
                                     "text_bytes": sum(len(c.text) for c in res.content if hasattr(c, "text"))})
            for sid, tool, args in invalid:
                res = await s.call_tool(tool, args)
                out["calls"].append({"id": sid, "question": "schema validation", "tool": tool, "arguments": args,
                                     "is_error": res.isError, "structured": res.structuredContent,
                                     "text": " ".join(c.text for c in res.content if hasattr(c, "text"))[:400]})
    return out


def run(scenarios=SCENARIOS, invalid=INVALID_SCHEMA_CALLS):
    return anyio.run(_session, scenarios, invalid)


def abridged(out, max_features=3):
    """Transcript copy with GeoJSON trimmed (feature counts kept)."""
    import copy
    o = copy.deepcopy(out)
    for c in o["calls"]:
        g = (c.get("structured") or {}).get("geojson")
        if g:
            n = len(g["features"])
            for f in g["features"][:max_features]:
                geom = f.get("geometry") or {}
                if geom.get("type") in ("MultiLineString", "LineString", "Polygon", "MultiPolygon"):
                    f["geometry"] = {"type": geom["type"], "coordinates": "...trimmed..."}
            g["features"] = g["features"][:max_features]
            g["n_features_total"] = n
    return o


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.perf_counter()
    o = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(abridged(o), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(o['tools'])} tools, {len(o['calls'])} calls in {time.perf_counter() - t:.1f} s -> {OUT}")
    for c in o["calls"]:
        st = (c.get("structured") or {}).get("status")
        print(c["id"], c["tool"], "isError" if c["is_error"] else st, c.get("seconds"))
