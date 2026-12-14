"""
Phase 2 / Step 2I charts (run with QGIS/OSGeo4W Python - has matplotlib). Read-only on results.
Writes outputs/charts/phase2_coverage_curves.png and outputs/charts/phase2_sensitivity.png (refuses to overwrite).
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import geopandas as gpd

P = Path(__file__).resolve().parents[1]
OUT = P / "outputs/charts"
OUT.mkdir(parents=True, exist_ok=True)
for f in ("phase2_coverage_curves.png", "phase2_sensitivity.png"):
    if (OUT / f).exists():
        sys.exit(f"{f} exists")
TXT, TXT2, GRID = "#191919", "#666666", "#e6e6e6"
S1, S2, S3 = "#257de0", "#f47230", "#00b894"      # validated categorical slots 1-3 (dataviz reference palette)
plt.rcParams.update({"font.family": "Arial", "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": TXT2,
                     "xtick.color": TXT2, "ytick.color": TXT2, "axes.spines.top": False, "axes.spines.right": False})

o = gpd.read_file(P / "data/processed/phase2/nablus_walking_time.gpkg", layer="origins_walking_time", ignore_geometry=True)
w = o["pop"].values
tot = w.sum()
V, VS = 1.35, 0.94
CATS = [("hospital", "Hospital"), ("primary_care", "Primary care"), ("pharmacy", "Pharmacy"), ("dentist", "Dentist")]

# ---- Chart 1: cumulative population coverage curves (Inclusive), full population denominator
fig, axes = plt.subplots(1, 4, figsize=(13, 3.6), sharey=True)
x = np.arange(0, 61)
for ax, (cat, lab) in zip(axes, CATS):
    m2 = o[f"m2i_{cat}_min"].values
    m3 = o[f"m3i_{cat}_min"].values
    series = [("M2 constant 1.35 m/s", m2, S1), ("M3 terrain 1.35 m/s", m3, S2), ("M3 terrain 0.94 m/s", m3 * V / VS, S3)]
    for name, t, col in series:
        y = [100 * w[np.isfinite(t) & (t <= xx)].sum() / tot for xx in x]
        ax.plot(x, y, color=col, lw=2)
        ax.text(61, y[-1], "", fontsize=7)
    ax.set_title(lab, color=TXT, fontsize=10, loc="left")
    ax.set_xticks([0, 5, 10, 15, 30, 60])
    ax.grid(axis="both", color=GRID, lw=0.6)
    ax.set_xlim(0, 60)
    ax.set_ylim(0, 100)
    ax.set_xlabel("walking time to nearest facility (min)")
axes[0].set_ylabel("% of population (all 199,805)")
# direct labels on the hospital panel where curves are well apart (at 30 min)
for name, col, f in (("M2 constant 1.35 m/s", S1, 1), ("M3 terrain 1.35 m/s", S2, 1), ("M3 terrain 0.94 m/s", S3, V / VS)):
    t = o["m2i_hospital_min"].values if name.startswith("M2") else o["m3i_hospital_min"].values * f
    y30 = 100 * w[np.isfinite(t) & (t <= 30)].sum() / tot
    axes[0].annotate(name, (30, y30), xytext=(33, y30 - 4 if "0.94" in name else y30 + (3 if name.startswith("M2") else -1)),
                     fontsize=7, color=TXT, arrowprops=dict(arrowstyle="-", color=col, lw=1))
fig.suptitle("Population coverage by walking time – Inclusive network, home → facility (analytical thresholds, not adequacy standards)",
             x=0.01, ha="left", color=TXT, fontsize=11)
fig.legend(handles=[plt.Line2D([], [], color=c, lw=2, label=l) for l, c in
                    (("M2 constant speed 1.35 m/s", S1), ("M3 Tobler terrain-adjusted 1.35 m/s", S2), ("M3 Tobler, slower 0.94 m/s", S3))],
           loc="lower center", ncol=3, frameon=False, bbox_to_anchor=(0.5, -0.02))
fig.text(0.01, -0.06, "Source: OSM 2026-12-13 networks/facilities; GHS-POP 2020 scaled to PCBS 2020; FABDEM V1-2; speeds from Bohannon & Andrews (2011); Tobler (1993).",
         fontsize=7, color=TXT2)
fig.tight_layout(rect=(0, 0.06, 1, 0.95))
fig.savefig(OUT / "phase2_coverage_curves.png", dpi=200, bbox_inches="tight", facecolor="white")

# ---- Chart 2: sensitivity dot plot (one series), median time and 30-min coverage as separate rows (no dual axis)
S = pd.read_csv(P / "data/processed/qa/step2h_scenario_summary.csv")
S = S[S.version == "inclusive"]
order = list(dict.fromkeys(S.scenario))
labels = {"M2_constant_1.35": "M2 constant speed", "M3_tobler_FABDEM_1.35 (primary)": "M3 primary (FABDEM, 1.35 m/s)",
          "M2_slow_0.94": "M2 slower speed 0.94", "M3_slow_0.94": "M3 slower speed 0.94", "M3_return_direction": "M3 return direction",
          "M3_GLO30_terrain": "M3 Copernicus GLO-30", "M3_WorldPop_origins": "M3 WorldPop population",
          "M3_snap_tight_(Q3+1.5IQR)": "M3 tighter snapping", "M3_snap_no_threshold": "M3 no snapping threshold",
          "M3_eligibility_all_tagged": "M3 all tagged facilities"}
fig, axes = plt.subplots(2, 4, figsize=(13, 6.4), sharey=True)
ypos = np.arange(len(order))[::-1]
for j, (cat, lab) in enumerate(CATS):
    d = S[S.category == cat].set_index("scenario").loc[order]
    base = d.loc["M3_tobler_FABDEM_1.35 (primary)"]
    for i, (col, xl) in enumerate((("median_min_reachable", "median time, reachable pop. (min)"), ("cov_30min_pct", "population within 30 min (%)"))):
        ax = axes[i, j]
        ax.axvline(base[col], color=TXT2, lw=1, ls=(0, (3, 3)))
        ax.scatter(d[col], ypos, s=36, color=S1, edgecolor="white", linewidth=1.5, zorder=3)
        ax.set_yticks(ypos, [labels[s] for s in order])
        ax.grid(axis="x", color=GRID, lw=0.6)
        ax.set_xlabel(xl)
        if i == 0:
            ax.set_title(lab, color=TXT, fontsize=10, loc="left")
fig.suptitle("Sensitivity of M3 accessibility (Inclusive network) – dashed line = primary scenario; scenario effects, not confidence intervals",
             x=0.01, ha="left", color=TXT, fontsize=11)
fig.tight_layout(rect=(0, 0, 1, 0.95))
fig.savefig(OUT / "phase2_sensitivity.png", dpi=200, bbox_inches="tight", facecolor="white")
print("charts OK")
