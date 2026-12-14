"""
Phase 4.1 - roadmap indicators A1, A4, A5 written as tables (computed with the same code the MCP tools use).
Outputs (data/processed/phase4/):
  a1_facility_inventory.csv          category x locality x operator (unknown operators explicit)
  a1_facility_inventory_long.csv     one row per baseline facility (name, category, locality, operator, status)
  a5_facilities_per_10k.csv          per locality and category, PCBS 2020 denominator, ranked
  a4_coverage_gaps.csv               underserved population by locality for the approved thresholds (no dunams of residential land)
  phase4_indicators_report.json
Run: .venv\\Scripts\\python.exe analysis\\12_phase4_indicators.py
"""
import json
import sys
from pathlib import Path

import pandas as pd

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
from mcp_server import service  # noqa: E402
from mcp_server.engine import CATEGORIES, Engine  # noqa: E402

OUT = P / "data/processed/phase4"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    e = Engine.get()
    F = e.F[e.F.eligible_baseline == 1].copy()
    F["operator_reported"] = F.operator.where(F.operator.notna() & (F.operator.astype(str) != ""), "UNKNOWN (no operator tag in OSM)")
    F["locality"] = F.locality.where(F.loccode.notna(), "outside the 7 study localities (3 km ring)")
    F["operational_status"] = "unknown"
    cols = ["fac_id", "name_ar", "name_en", "category", "locality", "loccode", "operator_reported", "operational_status",
            "zone", "settlement_flag", "osm_date", "source"]
    F[cols].sort_values(["category", "locality", "fac_id"]).to_csv(OUT / "a1_facility_inventory_long.csv", index=False, encoding="utf-8-sig")
    inv = F.groupby(["category", "locality", "operator_reported"]).size().rename("n_facilities").reset_index()
    inv.to_csv(OUT / "a1_facility_inventory.csv", index=False, encoding="utf-8-sig")

    a5 = []
    for cat in (None,) + CATEGORIES:
        r = service.summarize_by("facilities_per_10k", category=cat)["results"]["ranked"]
        for x in r:
            a5.append({"category": cat or "all_four", **{k: x[k] for k in ("rank", "loccode", "locality", "locality_ar",
                                                                        "pcbs_population_2020", "facility_count", "facilities_per_10k")}})
    a5 = pd.DataFrame(a5)
    a5["population_reference"] = "PCBS 2020 projection"
    a5["facility_reference"] = "OSM 2026-12-13 (baseline classes)"
    a5.to_csv(OUT / "a5_facilities_per_10k.csv", index=False, encoding="utf-8-sig")

    a4 = []
    specs = [("pharmacy", 1000, "m", "network_distance"), ("primary_care", 1000, "m", "network_distance"),
             ("hospital", 15, "min", "walk_terrain"), ("hospital", 30, "min", "walk_terrain"),
             ("primary_care", 15, "min", "walk_terrain"), ("pharmacy", 10, "min", "walk_terrain"), ("dentist", 15, "min", "walk_terrain")]
    for cat, thr, unit, method in specs:
        r = service.coverage_gaps(cat, thr, unit, method, include_geometry=False)["results"]
        a4.append({"category": cat, "threshold": thr, "unit": unit, "method": method, "loccode": "ALL", "locality": "Study area",
                   "population": r["population_total"], "gap_population": r["gap_population"], "gap_pct": r["gap_pct"],
                   "no_network_path_population": r["population_by_class"]["gap_no_network_path"],
                   "unsnapped_population": r["population_by_class"]["unknown_unsnapped"], "gap_origins": r["gap_origins"],
                   "gap_populated_cell_area_dunam": r["gap_populated_cell_area_dunam"]})
        for x in r["by_locality"]:
            a4.append({"category": cat, "threshold": thr, "unit": unit, "method": method, **{k: x[k] for k in (
                "loccode", "locality", "population", "gap_population", "gap_pct", "gap_populated_cell_area_dunam")}})
    a4 = pd.DataFrame(a4)
    a4["residential_area_dunam"] = "not computed - no residential/planning polygons"
    a4.to_csv(OUT / "a4_coverage_gaps.csv", index=False, encoding="utf-8-sig")
    rep = {"baseline_facilities": int(len(F)), "by_category": F.category.value_counts().to_dict(),
           "operator_known": int((~F.operator_reported.str.startswith("UNKNOWN")).sum()),
           "operator_unknown": int(F.operator_reported.str.startswith("UNKNOWN").sum()),
           "facilities_outside_study_localities": int(F.loccode.isna().sum()),
           "a5_all_four_ranked": a5[a5.category == "all_four"][["rank", "locality", "facility_count", "facilities_per_10k"]].to_dict("records")}
    (OUT / "phase4_indicators_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    print(inv.to_string())
    print(a4[a4.loccode == "ALL"].to_string())


if __name__ == "__main__":
    main()
