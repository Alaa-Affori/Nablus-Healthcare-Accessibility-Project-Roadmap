"""
Post-commit checks of the COMMITTED walking networks (read-only).
Reloads the GraphML files and GeoPackage layers independently and checks them against the build manifest.

Run: .venv\\Scripts\\python.exe tests\\test_walk_network.py
"""
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

import networkx as nx
import pyogrio

sys.stdout.reconfigure(encoding="utf-8")
P = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("b06", P / "analysis/06_build_walk_networks.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)                     # definitions only; main() is not called
man = json.loads((P / "data/processed/qa/step5_build_manifest.json").read_text(encoding="utf-8"))
qa = json.loads((P / "data/processed/qa/step5_network_qa.json").read_text(encoding="utf-8"))
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


for f, h in man["outputs_sha256"].items():
    check(f"checksum {f}", hashlib.sha256((P / f).read_bytes()).hexdigest() == h)
check("frozen rule file unchanged", hashlib.sha256((P / "analysis/05c_pedestrian_rules_assessment.py").read_bytes()).hexdigest()
      == B.FROZEN_RULES_SHA256)
gp = P / "data/processed/nablus_health.gpkg"
for lyr, info in man["new_main_gpkg_layers"].items():
    df = pyogrio.read_dataframe(gp, layer=lyr)
    check(f"layer {lyr}: {info['features']} features", len(df) == info["features"])
check("existing Step 3/4 layers unchanged", B.fingerprint_existing() == man["existing_layer_fingerprints_before_and_after"])

seg = pyogrio.read_dataframe(P / "data/processed/networks/walk_network_audit.gpkg", layer="walk_segments")
strict_segs = set(seg.loc[seg.in_strict == 1, "seg_uid"])
for ver in B.VERSIONS:
    G = B.load_walk_graph(P / "data/processed/networks" / B.GRAPHML[ver])
    E = pyogrio.read_dataframe(gp, layer=f"walk_{ver}_edges")
    st = qa["network_stats"][ver]
    uids = [d["edge_uid"] for _, _, d in G.edges(data=True)]
    check(f"{ver}: directed edge_uid unique", len(uids) == len(set(uids)), f"{len(uids)}")
    check(f"{ver}: 2 directed edges per GPKG physical edge", len(uids) == 2 * len(E))
    phys = sum(d["length"] for _, _, d in G.edges(data=True)) / 2 / 1000
    check(f"{ver}: physical length graph = GPKG = QA", abs(phys - E.length_m.sum() / 1000) < 1e-6
          and abs(phys - st["physical_length_km"]) < 1e-6, f"{phys:.3f} km")
    check(f"{ver}: components retained", nx.number_connected_components(nx.Graph(G.to_undirected())) == st["components"]
          == E.component_id.nunique(), f"{st['components']}")
    segs = Counter(s for v in E.seg_uids for s in v.split("|"))
    check(f"{ver}: each segment exactly once", max(segs.values()) == 1 and len(segs) == st["physical_segments"])
    if ver == "strict":
        check("strict segments subset of inclusive (audit)", set(segs) == strict_segs)
    check(f"{ver}: no foot=no / excluded ways", not set(E.filter_reason.str[:2]) & {"P1", "P2", "E1", "E2", "E3", "G1", "G2", "G3"})
    check(f"{ver}: CRS EPSG:28191", G.graph["crs"] == "EPSG:28191" and pyogrio.read_info(gp, layer=f"walk_{ver}_edges")["crs"] == "EPSG:28191")
print(f"\n{sum(results)}/{len(results)} post-commit checks passed")
sys.exit(0 if all(results) else 1)
