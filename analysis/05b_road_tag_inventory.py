"""
Step 5a - Tag inventory of the RAW road download (read-only; nothing is filtered or modified).

Inputs : data/raw/osm/<date>/roads/highways_raw.osm, data/raw/osm/<date>/road_context/response_raw.json
Outputs: data/processed/qa/step5_tag_inventory.json   (full structured inventory)
         data/processed/qa/step5_tag_inventory.csv    (long table: section, key, value, highway, ways, length_km)

Lengths are geodesic (WGS84 ellipsoid) sums over each way's node sequence - descriptive statistics only;
no geometry is created, reprojected or stored.

Run: .venv\\Scripts\\python.exe analysis\\05b_road_tag_inventory.py 2026-12-13
"""
import csv
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

from pyproj import Geod

PROJECT = Path(__file__).resolve().parents[1]
DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-12-13"
RAW = PROJECT / "data/raw/osm" / DAY / "roads"
CTX = PROJECT / "data/raw/osm" / DAY / "road_context"
QA = PROJECT / "data/processed/qa"
GEOD = Geod(ellps="WGS84")

STANDARD_HIGHWAY = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "unclassified", "residential", "living_street", "service", "pedestrian", "track",
    "bus_guideway", "escape", "raceway", "road", "busway", "footway", "bridleway", "steps", "corridor", "path",
    "via_ferrata", "cycleway", "construction", "proposed", "platform", "elevator", "rest_area", "services"}
LIFECYCLE = {"construction", "proposed", "planned", "abandoned", "disused", "razed", "demolished"}
PED_HW = {"footway", "path", "pedestrian", "steps", "corridor", "track", "cycleway", "bridleway", "living_street"}
MAJOR = {"trunk", "trunk_link", "primary", "primary_link"}
FOOT_OK = {"yes", "designated", "permissive", "official"}
INVENTORY_KEYS = ["foot", "access", "service", "motor_vehicle", "motorcar", "vehicle", "sidewalk", "sidewalk:both",
                  "sidewalk:left", "sidewalk:right", "surface", "smoothness", "tracktype", "footway", "crossing",
                  "step_count", "handrail", "ramp", "incline", "wheelchair", "lit", "area", "oneway", "foot:backward",
                  "bicycle", "width", "layer", "bridge", "tunnel", "junction", "lanes", "maxspeed"]
EX = 15   # example OSM ids per unusual case


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    man = json.loads((RAW / "download_manifest.json").read_text(encoding="utf-8"))
    if sha(RAW / "highways_raw.osm") != man["sha256"]["highways_raw.osm"]:
        sys.exit("STOP: raw checksum mismatch")
    root = ET.parse(RAW / "highways_raw.osm").getroot()
    nodes, node_tags = {}, {}
    for n in root.iter("node"):
        nodes[n.get("id")] = (float(n.get("lon")), float(n.get("lat")))
        t = {tg.get("k"): tg.get("v") for tg in n.iter("tag")}
        if t:
            node_tags[n.get("id")] = t
    ways = []
    for w in root.iter("way"):
        t = {tg.get("k"): tg.get("v") for tg in w.iter("tag")}
        refs = [nd.get("ref") for nd in w.iter("nd")]
        coords = [nodes[r] for r in refs if r in nodes]
        length = GEOD.line_length([c[0] for c in coords], [c[1] for c in coords]) / 1000 if len(coords) > 1 else 0.0
        ways.append({"id": w.get("id"), "t": t, "refs": refs, "missing": len(refs) - len(coords),
                     "km": length, "ts": w.get("timestamp"), "closed": len(refs) > 2 and refs[0] == refs[-1]})

    inv = {"source": {"raw_file": str((RAW / "highways_raw.osm").relative_to(PROJECT)), "sha256": man["sha256"]["highways_raw.osm"],
                      "osm_snapshot": man["osm_snapshot_timestamp"], "bbox_S_W_N_E": man["bbox_S_W_N_E"]}}
    rows = []

    def add(section, key, value, hw, n, km):
        rows.append([section, key, value, hw, n, round(km, 3)])

    # ---------- totals -------------------------------------------------------
    hw = Counter(); hw_km = defaultdict(float)
    for w in ways:
        h = w["t"].get("highway"); hw[h] += 1; hw_km[h] += w["km"]
    inv["totals"] = {"ways": len(ways), "nodes": len(nodes), "tagged_nodes": len(node_tags),
                     "relations": sum(1 for _ in root.iter("relation")), "total_length_km": round(sum(w["km"] for w in ways), 2),
                     "way_node_refs_missing": sum(w["missing"] for w in ways)}
    inv["highway"] = {h: {"ways": hw[h], "km": round(hw_km[h], 2)} for h, _ in hw.most_common()}
    for h, _ in hw.most_common():
        add("highway", "highway", h, "", hw[h], hw_km[h])

    # ---------- key inventories (overall + by highway) -----------------------
    inv["keys"] = {}
    for k in INVENTORY_KEYS:
        c = Counter(); km = defaultdict(float); by = defaultdict(Counter)
        for w in ways:
            v = w["t"].get(k, "(missing)"); c[v] += 1; km[v] += w["km"]; by[v][w["t"].get("highway")] += 1
        inv["keys"][k] = {v: {"ways": c[v], "km": round(km[v], 2), "by_highway": dict(by[v].most_common())}
                          for v, _ in c.most_common()}
        for v, _ in c.most_common():
            add("key", k, v, "(all)", c[v], km[v])
            for h, n in by[v].most_common():
                add("key_by_highway", k, v, h, n, sum(w["km"] for w in ways if w["t"].get(k, "(missing)") == v and w["t"].get("highway") == h))

    # ---------- all tag keys used on ways ------------------------------------
    keyc = Counter(k for w in ways for k in w["t"])
    inv["all_way_keys"] = dict(keyc.most_common())

    # ---------- pedestrian focus ---------------------------------------------
    steps = [w for w in ways if w["t"].get("highway") == "steps"]
    inv["pedestrian"] = {
        "pedestrian_highways": {h: {"ways": hw[h], "km": round(hw_km[h], 2)} for h in sorted(PED_HW) if hw[h]},
        "footway_subtypes": dict(Counter(w["t"].get("footway", "(none)") for w in ways if w["t"].get("highway") == "footway")),
        "steps": {"ways": len(steps), "km": round(sum(w["km"] for w in steps), 3),
                  "with_step_count": sum(1 for w in steps if "step_count" in w["t"]),
                  "with_handrail": sum(1 for w in steps if "handrail" in w["t"]),
                  "with_ramp": sum(1 for w in steps if "ramp" in w["t"] or "ramp:wheelchair" in w["t"]),
                  "with_incline": sum(1 for w in steps if "incline" in w["t"])},
        "highway_pedestrian_area_yes": sum(1 for w in ways if w["t"].get("highway") == "pedestrian" and w["t"].get("area") == "yes"),
        "sidewalk_tag_on_roads": dict(Counter(w["t"]["sidewalk"] for w in ways if "sidewalk" in w["t"])),
        "ways_with_any_sidewalk_key": sum(1 for w in ways if any(k.startswith("sidewalk") for k in w["t"])),
    }

    # ---------- trunk / primary (approved decision 4) --------------------------
    def major_class(t):
        foot = t.get("foot"); sw = {t.get(k) for k in ("sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right")} - {None}
        if foot in ("no", "use_sidepath"):
            return "foot_prohibited_or_sidepath"
        if foot in FOOT_OK:
            return "explicit_foot_access"
        if sw & {"both", "left", "right", "yes", "separate"}:
            return "sidewalk_mapped"
        if sw & {"no", "none"}:
            return "sidewalk_explicitly_absent"
        return "no_pedestrian_information"
    mc = defaultdict(lambda: {"ways": 0, "km": 0.0, "refs": Counter()})
    for w in ways:
        if w["t"].get("highway") in MAJOR:
            c = major_class(w["t"]); mc[c]["ways"] += 1; mc[c]["km"] += w["km"]; mc[c]["refs"][w["t"].get("ref", "(no ref)")] += 1
    inv["trunk_primary_pedestrian_information"] = {k: {"ways": v["ways"], "km": round(v["km"], 2), "refs": dict(v["refs"].most_common())}
                                                   for k, v in mc.items()}
    for k, v in mc.items():
        add("trunk_primary", "pedestrian_info", k, "trunk/primary(+link)", v["ways"], v["km"])

    # ---------- unusual / noteworthy combinations ------------------------------
    def case(name, pred, note):
        sel = [w for w in ways if pred(w)]
        inv["unusual"][name] = {"ways": len(sel), "km": round(sum(w["km"] for w in sel), 3), "note": note,
                                "by_highway": dict(Counter(w["t"].get("highway") for w in sel).most_common()),
                                "examples": [f"way/{w['id']}" for w in sel[:EX]]}
        add("unusual", name, "", "", len(sel), sum(w["km"] for w in sel))
    inv["unusual"] = {}
    T = lambda w, k: w["t"].get(k)  # noqa: E731
    case("non_standard_highway_value", lambda w: T(w, "highway") not in STANDARD_HIGHWAY and T(w, "highway") not in LIFECYCLE, "value not in OSM-wiki highway list")
    case("lifecycle_highway", lambda w: T(w, "highway") in LIFECYCLE or any(k in w["t"] for k in ("construction", "proposed")), "construction/proposed/abandoned etc.")
    case("highway_road_unknown_type", lambda w: T(w, "highway") == "road", "type unknown to mapper")
    case("motorway_present", lambda w: T(w, "highway") in ("motorway", "motorway_link"), "pedestrians normally prohibited")
    case("area_yes", lambda w: T(w, "area") == "yes", "area features (not linear routes)")
    case("closed_way_without_area_tag", lambda w: w["closed"] and "area" not in w["t"] and T(w, "highway") in ("pedestrian", "footway", "service", "path"), "closed loops - could be areas or real loops")
    case("foot_no_or_use_sidepath", lambda w: T(w, "foot") in ("no", "use_sidepath"), "explicit pedestrian prohibition")
    case("access_no_private_without_foot_override", lambda w: T(w, "access") in ("no", "private") and T(w, "foot") not in FOOT_OK, "general access restricted, foot not explicitly allowed")
    case("access_restricted_with_foot_allowed", lambda w: T(w, "access") in ("no", "private") and T(w, "foot") in FOOT_OK, "access restricted but foot explicitly allowed")
    case("service_private", lambda w: T(w, "service") == "private" or (T(w, "highway") == "service" and T(w, "access") == "private"), "")
    case("ped_way_with_motor_vehicle_allowed", lambda w: T(w, "highway") in ("footway", "path", "pedestrian", "steps") and T(w, "motor_vehicle") in ("yes", "designated", "permissive"), "pedestrian way tagged as open to motor vehicles")
    case("sidewalk_key_on_pedestrian_way", lambda w: T(w, "highway") in ("footway", "path", "steps", "pedestrian") and any(k.startswith("sidewalk") for k in w["t"]), "sidewalk tag belongs on roads")
    case("oneway_on_pedestrian_way", lambda w: T(w, "highway") in ("footway", "path", "steps", "pedestrian") and T(w, "oneway") in ("yes", "-1"), "oneway on foot ways (usually cycling/vehicle meaning)")
    case("sidewalk_conflict", lambda w: T(w, "sidewalk") in ("both", "yes") and (T(w, "sidewalk:left") == "no" or T(w, "sidewalk:right") == "no"), "sidewalk=both/yes contradicts sidewalk:left/right=no")
    case("trunk_primary_no_pedestrian_info", lambda w: T(w, "highway") in MAJOR and major_class(w["t"]) == "no_pedestrian_information", "pedestrian access uncertain (decision 4)")
    case("pedestrian_way_without_surface", lambda w: T(w, "highway") in ("footway", "path", "steps", "pedestrian", "track") and "surface" not in w["t"], "info")
    case("way_with_missing_node_refs", lambda w: w["missing"] > 0, "incomplete geometry in download")
    case("way_with_fewer_than_2_nodes", lambda w: len(w["refs"]) < 2, "degenerate")
    case("highway_with_layer_or_tunnel_or_bridge", lambda w: any(k in w["t"] for k in ("layer", "tunnel", "bridge")), "grade separation - crossings at nodes may not exist")
    seqs = Counter(tuple(w["refs"]) for w in ways)
    dup = [w for w in ways if seqs[tuple(w["refs"])] > 1]
    inv["unusual"]["duplicate_node_sequence"] = {"ways": len(dup), "examples": [f"way/{w['id']}" for w in dup[:EX]],
                                                 "note": "identical node sequences (possible duplicate ways)"}
    add("unusual", "duplicate_node_sequence", "", "", len(dup), sum(w["km"] for w in dup))

    # ---------- edit dates -------------------------------------------------------
    inv["way_last_edit_year"] = dict(sorted(Counter(w["ts"][:4] for w in ways if w["ts"]).items()))

    # ---------- tagged nodes on the road network ---------------------------------
    nt = lambda k: dict(Counter(t[k] for t in node_tags.values() if k in t).most_common())  # noqa: E731
    inv["network_nodes"] = {"highway": nt("highway"), "barrier": nt("barrier"), "crossing": nt("crossing"),
                            "kerb": nt("kerb"), "access": nt("access"), "foot": nt("foot"),
                            "military": nt("military"), "entrance": nt("entrance")}
    for k, d in inv["network_nodes"].items():
        for v, n in d.items():
            add("network_node_tags", k, v, "", n, 0)

    # ---------- context download ------------------------------------------------
    cman = json.loads((CTX / "download_manifest.json").read_text(encoding="utf-8"))
    if sha(CTX / "response_raw.json") != cman["sha256"]["response_raw.json"]:
        sys.exit("STOP: context checksum mismatch")
    ctx = json.loads((CTX / "response_raw.json").read_bytes())["elements"]
    on_network = set(nodes)
    inv["context"] = {
        "osm_snapshot": cman["osm_snapshot_timestamp"],
        "elements": dict(Counter(e["type"] for e in ctx)),
        "barrier_values": dict(Counter(e["tags"].get("barrier") for e in ctx if "barrier" in e.get("tags", {})).most_common()),
        "barrier_nodes_on_road_network": sum(1 for e in ctx if e["type"] == "node" and str(e["id"]) in on_network),
        "barrier_nodes_not_on_road_network": sum(1 for e in ctx if e["type"] == "node" and str(e["id"]) not in on_network),
        "checkpoint_features": [{"osm": f"{e['type']}/{e['id']}", "tags": e.get("tags", {})} for e in ctx
                                if e.get("tags", {}).get("military") == "checkpoint" or e.get("tags", {}).get("barrier") == "checkpoint"
                                or "checkpoint" in e.get("tags", {})],
    }
    for v, n in inv["context"]["barrier_values"].items():
        add("context", "barrier", v, "", n, 0)

    QA.mkdir(parents=True, exist_ok=True)
    (QA / "step5_tag_inventory.json").write_text(json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(QA / "step5_tag_inventory.csv", "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f); wr.writerow(["section", "key", "value", "highway", "ways_or_nodes", "length_km"]); wr.writerows(rows)
    print(json.dumps({k: inv[k] for k in ("source", "totals")}, indent=1))
    print("written:", QA / "step5_tag_inventory.json", QA / "step5_tag_inventory.csv")


if __name__ == "__main__":
    main()
