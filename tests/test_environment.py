"""
Environment check for the project .venv (Step 5 setup). READ-ONLY: opens the GeoPackage for reading only.

Run:  .venv\\Scripts\\python.exe tests\\test_environment.py
"""
import importlib.metadata as md
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
GPKG = PROJECT / "data" / "processed" / "nablus_health.gpkg"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))


# 1. interpreter + location
print("python:", sys.version.split()[0], "|", sys.executable)
check("running inside project .venv", Path(sys.prefix).resolve() == (PROJECT / ".venv").resolve(), sys.prefix)
check("python 3.12", sys.version_info[:2] == (3, 12))

# 2. imports + versions
expected = {"osmnx": "2.2.0", "geopandas": "1.2.1", "shapely": "2.2.0", "pyproj": "3.8.0", "pyogrio": "0.13.0",
            "networkx": "3.7", "pandas": "3.1.2", "numpy": "2.5.5", "scipy": "1.18.1", "requests": "2.34.2"}
for pkg, ver in expected.items():
    try:
        __import__(pkg)
        check(f"import {pkg}", md.version(pkg) == ver, f"installed {md.version(pkg)} (expected {ver})")
    except Exception as e:  # noqa: BLE001
        check(f"import {pkg}", False, repr(e))

import geopandas as gpd  # noqa: E402
import osmnx as ox  # noqa: E402
import pyogrio  # noqa: E402
import pyproj  # noqa: E402
from pyproj.transformer import TransformerGroup  # noqa: E402

print("PROJ:", pyproj.proj_version_str, "| GDAL (pyogrio):", pyogrio.__gdal_version_string__, "| OSMnx:", ox.__version__)

# 3. CRS EPSG:28191 + datum transformation
crs = pyproj.CRS.from_epsg(28191)
check("EPSG:28191 recognised", crs.name == "Palestine 1923 / Palestine Grid", crs.name)
ops = [t for t in TransformerGroup("EPSG:4326", "EPSG:28191", always_xy=True).transformers
       if "Palestine 1923 to WGS 84 (1)" in t.description and "Ballpark" not in t.description]
check("transformation 'Palestine 1923 to WGS 84 (1)' available", bool(ops), ops[0].description if ops else "missing")
if ops:
    # Nablus city node (OSM node 293546203) as a fixed test point; compare with QGIS-Python result recorded at setup
    x, y = ops[0].transform(35.2568166, 32.2205323)
    print(f"   test point 35.2568166E 32.2205323N -> E {x:.3f}  N {y:.3f}  (accuracy {ops[0].accuracy} m)")

# 4. read the GeoPackage (read-only)
layers = {name: geom for name, geom in pyogrio.list_layers(GPKG)}
print("GeoPackage layers:", layers)
need = ["localities", "study_area", "study_area_buffer_3km", "health_facilities", "health_facility_footprints",
        "context_health_buildings", "emergency_ambulance_stations", "health_excluded", "context_settlements", "health_dedup_log"]
check("all Step 3 + Step 4 layers present", all(n in layers for n in need), f"{len(layers)} layers")
counts = {}
for n in ["localities", "study_area", "study_area_buffer_3km", "health_facilities", "context_settlements"]:
    df = gpd.read_file(GPKG, layer=n, engine="pyogrio")
    counts[n] = len(df)
    check(f"read {n} with CRS EPSG:28191", df.crs is not None and df.crs.to_epsg() == 28191, f"{len(df)} features, CRS {df.crs}")
sa = gpd.read_file(GPKG, layer="study_area", engine="pyogrio")
check("study area = 46.1104 km2", round(sa.geometry.area.iloc[0] / 1e6, 4) == 46.1104, f"{sa.geometry.area.iloc[0] / 1e6:.4f} km2")
check("171 health facilities", counts["health_facilities"] == 171)

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
