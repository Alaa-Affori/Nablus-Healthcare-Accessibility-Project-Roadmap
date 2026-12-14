"""
Step 5 - DRAFT pedestrian filter rules (Strict / Inclusive) and PRELIMINARY tag-based impact assessment.
Rule version: draft-3 (see RULE_VERSION). Design/assessment only - no routing network is built.

READ-ONLY with respect to:
  * raw OSM data (data/raw/...)            - read and checksum-verified only
  * the GeoPackage (nablus_health.gpkg)    - two polygon layers are read; SHA-256 checked before/after
  * the QGIS project                       - never opened
Writes ONLY these two draft QA files:
  data/processed/qa/step5_rule_assessment_DRAFT.json
  data/processed/qa/step5_rule_assessment_DRAFT_ways.csv

IMPORTANT: neither version proves legal or actual pedestrian access. A missing OSM access tag means
UNCERTAINTY. "inferred" access is an adopted road-class assumption that needs local verification.

Geometry: road geometries are NOT reprojected; the zone polygons (EPSG:28191) are converted to WGS84 with the
explicit 'Palestine 1923 to WGS 84 (1)' transformation and lengths are geodesic (WGS84 ellipsoid).
Zones are nested and reported separately (never summed):
  study_area  ⊂  buffer3km (= study_area_buffer_3km, incl. the study area)  ⊂  extent (= buffer3km + 1000 m)

Connectivity: TOPOLOGY-ONLY. For each zone separately, every segment is clipped exactly to the zone polygon;
boundary intersection points become way-specific endpoints, and pieces join only at shared original OSM node
IDs. Road sections outside the zone can never connect pieces inside it. Not proof of real-world walkability.

Run (only when approved):  .venv\\Scripts\\python.exe analysis\\05c_pedestrian_rules_assessment.py 2026-12-13
Tests (classification only, no data access):  .venv\\Scripts\\python.exe tests\\test_pedestrian_rules.py
"""
import csv
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

RULE_VERSION = "draft-3.1 (2026-12-13; exact zone clipping)"

# ---------------------------------------------------------------------------------------------------
# Tag vocabularies (only values that the rules below actually use)
# ---------------------------------------------------------------------------------------------------
FOOT_PERMITTED = {"yes", "designated", "permissive"}
FOOT_PROHIBITED = {"no", "use_sidepath"}
ACCESS_PROHIBITED = {"no", "private"}
ACCESS_UNVERIFIED = {"permit"}                      # in our data: only way/37164812 (steps)
LIFECYCLE = {"construction", "proposed", "planned", "abandoned", "disused", "razed", "demolished"}
NON_LINEAR = {"services", "rest_area", "platform", "elevator"}
MOTORWAY = {"motorway", "motorway_link"}
PED_CLASS = {"footway", "path", "pedestrian", "steps"}
LOCAL = {"residential", "living_street", "unclassified"}
COLLECTOR = {"secondary", "secondary_link", "tertiary", "tertiary_link"}
MAJOR = {"trunk", "trunk_link", "primary", "primary_link"}
SERVICE_PRIVATE_TYPES = {"driveway", "parking_aisle", "drive-through"}
ROUGH_SURFACE = {"unpaved", "ground", "dirt", "gravel", "compacted", "grass", "sand", "mud", "fine_gravel", "earth"}
SIDEWALK_PRESENT = {"both", "left", "right", "yes", "separate"}
SIDEWALK_KEYS = ("sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right")
PLAN_NOTE = "according to plan no. 901/8/1"        # exact note on the 9 trunk ways (case-insensitive)

# access_status values (one per way)
EXPLICIT_PERMITTED = "explicit_permitted"   # foot=yes/designated/permissive, or a sidewalk mapped as present
INFERRED = "inferred"                       # no access tags; access assumed from the road class (see inference_basis)
UNCERTAIN = "uncertain"                     # pedestrian access genuinely unknown or ambiguous
EXPLICIT_PROHIBITED = "explicit_prohibited" # foot=no/use_sidepath, or access=no/private without a foot override
NOT_APPLICABLE = "not_applicable"           # not a walking route / existence unverified: access is not assessed


def explicit_permission(t):
    """True only for tags that positively state pedestrian access."""
    if t.get("foot") in FOOT_PERMITTED:
        return True
    return any(t.get(k) in SIDEWALK_PRESENT for k in SIDEWALK_KEYS)


def classify(t, closed=False):
    """Draft-3 decision for ONE raw OSM way.

    t      : dict of the way's original OSM tags (not modified)
    closed : True if the way's first and last node are the same

    Rules are evaluated top-down; the first exclusion that matches decides. Exclusions (G, P, E) apply to
    BOTH versions. Class rules (S) decide Strict / Inclusive membership.
    """
    hw = t.get("highway")
    note = (t.get("note") or "").strip().lower()
    explicit = explicit_permission(t)
    review = []

    d = {"walk_class": "", "access_status": "", "inference_basis": "", "exclusion_type": "",
         "is_steps": int(hw == "steps"), "ped_caution": 0, "access_uncertain": 0,
         "surface_caution": int(hw == "track" or t.get("surface") in ROUGH_SURFACE),
         "topology_review": 0, "in_strict": 0, "in_inclusive": 0, "filter_reason": "",
         "review_flag": 0, "review_reason": ""}

    def result(walk_class, status, reason, strict, inclusive, basis="", exclusion=""):
        d.update(walk_class=walk_class, access_status=status, inference_basis=basis, exclusion_type=exclusion,
                 filter_reason=reason, in_strict=strict, in_inclusive=inclusive,
                 review_flag=int(bool(review)), review_reason="; ".join(review))
        return d

    # ---- review notes that never change a decision ---------------------------------------------
    if t.get("fixme") or "ihm algorithm" in note:
        review.append("R10 fixme or machine-added note")
    if t.get("sidewalk") in ("no", "none"):
        review.append("R9 sidewalk=no (not a pedestrian prohibition)")

    # ---- G: not a walking route -> excluded from BOTH ----------------------------------------------
    if hw in LIFECYCLE or t.get("construction"):
        return result("not_a_route", NOT_APPLICABLE, "G1_lifecycle", 0, 0, exclusion="not_a_route")
    if hw in MOTORWAY:
        return result("not_a_route", NOT_APPLICABLE, "G2_motorway", 0, 0, exclusion="not_a_route")
    if t.get("area") == "yes" or hw in NON_LINEAR:
        return result("not_a_route", NOT_APPLICABLE, "G3_area_or_non_linear", 0, 0, exclusion="not_a_route")

    # ---- P: explicit pedestrian prohibition -> excluded from BOTH (always wins over class rules) ----
    if t.get("foot") in FOOT_PROHIBITED:
        return result("prohibited", EXPLICIT_PROHIBITED, f"P1_foot_{t['foot']}", 0, 0,
                      exclusion="explicit_prohibition")
    if t.get("access") in ACCESS_PROHIBITED and t.get("foot") not in FOOT_PERMITTED:
        if hw in PED_CLASS:
            review.append(f"R3 {hw} with access={t['access']} and no foot override - verify on the ground")
        return result("prohibited", EXPLICIT_PROHIBITED, f"P2_access_{t['access']}_no_foot_override", 0, 0,
                      exclusion="explicit_prohibition")

    # ---- E: excluded from BOTH until verified ----------------------------------------------------------
    if note == PLAN_NOTE:
        review.append("R8 note 'According to plan no. 901/8/1' - existence on the ground unverified, raw record kept")
        return result("existence_unverified", NOT_APPLICABLE, "E3_existence_unverified_plan_note", 0, 0,
                      exclusion="existence_unverified")
    if t.get("access") in ACCESS_UNVERIFIED and t.get("foot") not in FOOT_PERMITTED:
        review.append(f"R2 access={t['access']} - pedestrian permission not verified")
        d["access_uncertain"] = 1
        return result("access_unverified", UNCERTAIN, f"E1_access_{t['access']}_unverified", 0, 0,
                      exclusion="access_unverified")
    if (hw == "service" and t.get("tunnel") == "yes" and t.get("motor_vehicle") == "permit"
            and t.get("psv") == "yes" and t.get("foot") not in FOOT_PERMITTED):
        review.append("R4 service tunnel motor_vehicle=permit + psv=yes - pedestrian access not verified")
        d["access_uncertain"] = 1
        return result("access_unverified", UNCERTAIN, "E2_service_tunnel_permit_psv", 0, 0,
                      exclusion="access_unverified")

    # ---- review notes for ways that stay in at least one version ---------------------------------------
    if t.get("access") in ACCESS_PROHIBITED and t.get("foot") in FOOT_PERMITTED:
        review.append(f"R1 access={t['access']} overridden by foot={t['foot']} (included)")
    if closed and t.get("junction") not in ("roundabout", "circular"):
        d["topology_review"] = 1
        review.append("R7 closed way without area=yes - topology review at network build")
    if t.get("informal") == "yes":
        review.append("R6 informal=yes")
    if hw != "service" and t.get("service") in SERVICE_PRIVATE_TYPES:
        review.append(f"R11 highway={hw} with service={t['service']} - inconsistent tagging, classified by highway")

    def status(basis):
        return (EXPLICIT_PERMITTED, "") if explicit else (INFERRED, basis)

    # ---- S: class rules ---------------------------------------------------------------------------------
    if hw in PED_CLASS:                                                      # S1  Strict + Inclusive
        st, b = status("pedestrian_class")
        return result("steps" if hw == "steps" else "pedestrian_way", st, f"S1_{hw}", 1, 1, basis=b)
    if hw in LOCAL:                                                          # S2  Strict + Inclusive
        st, b = status("road_class_default")
        return result("local_street", st, "S2_local_street", 1, 1, basis=b)
    if hw == "service":
        stype = t.get("service")
        if stype in SERVICE_PRIVATE_TYPES:                                   # S3b Inclusive only
            if not explicit:
                d["access_uncertain"] = 1
            return result("service_private_type", EXPLICIT_PERMITTED if explicit else UNCERTAIN,
                          f"S3b_service_{stype}_inclusive_only", 0, 1)
        st, b = status("road_class_default")                                 # S3a Strict + Inclusive
        return result("service_alley" if stype == "alley" else "service_general", st,
                      f"S3a_service_{stype or 'untyped'}", 1, 1, basis=b)
    if hw in COLLECTOR:                                                      # S4  Strict + Inclusive
        st, b = status("road_class_default")
        return result("collector_road", st, "S4_collector", 1, 1, basis=b)
    if hw in MAJOR:
        if explicit:                                                         # S5a Strict + Inclusive
            return result("major_road", EXPLICIT_PERMITTED, "S5a_major_explicit_permission", 1, 1)
        d["ped_caution"] = 1                                                 # S5b Inclusive only
        return result("major_road", UNCERTAIN, "S5b_major_no_pedestrian_info_inclusive_only", 0, 1)
    if hw == "track":
        if explicit:                                                         # S6a Strict + Inclusive
            return result("track", EXPLICIT_PERMITTED, "S6a_track_explicit_permission", 1, 1)
        return result("track", INFERRED, "S6b_track_inclusive_only", 0, 1,  # S6b Inclusive only
                      basis="road_class_default")
    if hw == "road":                                                         # S7  Inclusive only
        d["access_uncertain"] = 1
        return result("unknown_road", UNCERTAIN, "S7_highway_road_inclusive_only", 0, 1)
    review.append(f"X highway={hw} not covered by the rules")                # X   excluded, flagged
    return result("unhandled", NOT_APPLICABLE, f"X_unhandled_{hw}", 0, 0, exclusion="unhandled")


# ---------------------------------------------------------------------------------------------------
# Special-case tests: real tag combinations copied from the raw download (OSM way IDs in comments).
# Each expectation: (in_strict, in_inclusive, access_status, filter_reason prefix, extra field checks)
# ---------------------------------------------------------------------------------------------------
SPECIAL_CASES = [
    ("collector secondary, no tags (way/37164188)",
     {"highway": "secondary", "lanes": "2", "maxspeed": "40", "name": "شارع الساقية", "oneway": "yes", "railway": "dismantled"},
     False, (1, 1, INFERRED, "S4_collector", {"inference_basis": "road_class_default"})),
    ("collector tertiary_link (minimal tags)", {"highway": "tertiary_link"}, False, (1, 1, INFERRED, "S4_collector", {})),
    ("collector secondary_link (minimal tags)", {"highway": "secondary_link"}, False, (1, 1, INFERRED, "S4_collector", {})),
    ("tertiary with sidewalk=no (way/37164835, minimal tags)", {"highway": "tertiary", "sidewalk": "no"}, False,
     (1, 1, INFERRED, "S4_collector", {"review_flag": 1})),
    ("collector with foot=no (way/406958494)",
     {"access": "no", "bicycle": "no", "foot": "no", "highway": "secondary", "horse": "no", "motor_vehicle": "no", "oneway": "yes"},
     False, (0, 0, EXPLICIT_PROHIBITED, "P1_foot_no", {"exclusion_type": "explicit_prohibition"})),
    ("primary, no pedestrian info", {"highway": "primary", "maxspeed": "60"}, False,
     (0, 1, UNCERTAIN, "S5b", {"ped_caution": 1})),
    ("trunk_link, no pedestrian info", {"highway": "trunk_link"}, False, (0, 1, UNCERTAIN, "S5b", {"ped_caution": 1})),
    ("service tunnel permit/psv (way/895999790)",
     {"highway": "service", "layer": "-1", "maxspeed": "20", "motor_vehicle": "permit", "oneway": "yes", "psv": "yes",
      "surface": "paved", "tunnel": "yes", "width": "3"},
     False, (0, 0, UNCERTAIN, "E2", {"exclusion_type": "access_unverified", "review_flag": 1})),
    ("service tunnel permit/psv (way/895999793..796)",
     {"highway": "service", "motor_vehicle": "permit", "oneway": "yes", "psv": "yes", "tunnel": "yes"},
     False, (0, 0, UNCERTAIN, "E2", {"review_flag": 1})),
    ("steps access=permit (way/37164812)",
     {"access": "permit", "highway": "steps", "name": "فتحي الكيلاني، شارع الرازي،شارع 15", "step_count": "50",
      "surface": "concrete", "tactile_paving": "no", "width": "1"},
     False, (0, 0, UNCERTAIN, "E1_access_permit", {"is_steps": 1, "review_flag": 1})),
    ("steps access=no, no foot (way/882148956)", {"access": "no", "highway": "steps"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P2_access_no", {"is_steps": 1, "review_flag": 1})),
    ("trunk with plan note (9 ways, e.g. way/682409754; other tags omitted)",
     {"highway": "trunk", "note": "According to plan no. 901/8/1"}, False,
     (0, 0, NOT_APPLICABLE, "E3", {"exclusion_type": "existence_unverified", "review_flag": 1, "ped_caution": 0})),
    ("access=no + foot=yes residential (way/605294874)",
     {"access": "no", "foot": "yes", "highway": "residential", "lanes": "1", "maxspeed": "40", "motor_vehicle": "yes", "oneway": "no"},
     False, (1, 1, EXPLICIT_PERMITTED, "S2", {"review_flag": 1})),
    ("access=no + foot=yes footway (way/882148949)", {"access": "no", "foot": "yes", "highway": "footway"}, False,
     (1, 1, EXPLICIT_PERMITTED, "S1_footway", {})),
    ("access=no + foot=yes footway (way/882148960)", {"access": "no", "foot": "yes", "highway": "footway", "name": "ممر مشاة"},
     False, (1, 1, EXPLICIT_PERMITTED, "S1_footway", {})),
    ("track (typical)", {"highway": "track", "surface": "unpaved"}, False,
     (0, 1, INFERRED, "S6b", {"surface_caution": 1})),
    ("track foot=yes -> both versions (rule S6a; real way checked in main)", {"highway": "track", "foot": "yes"}, False,
     (1, 1, EXPLICIT_PERMITTED, "S6a_track_explicit_permission", {"surface_caution": 1, "inference_basis": ""})),
    ("track access=private (way/37146330)", {"access": "private", "highway": "track", "surface": "unpaved"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P2_access_private", {})),
    ("driveway", {"highway": "service", "service": "driveway"}, False, (0, 1, UNCERTAIN, "S3b", {"access_uncertain": 1})),
    ("parking_aisle", {"highway": "service", "service": "parking_aisle"}, False, (0, 1, UNCERTAIN, "S3b", {"access_uncertain": 1})),
    ("drive-through", {"highway": "service", "service": "drive-through"}, False, (0, 1, UNCERTAIN, "S3b", {"access_uncertain": 1})),
    ("SYNTHETIC driveway + foot=yes stays out of Strict", {"highway": "service", "service": "driveway", "foot": "yes"}, False,
     (0, 1, EXPLICIT_PERMITTED, "S3b", {"access_uncertain": 0})),
    ("foot=no service (way/37152547)", {"foot": "no", "highway": "service", "surface": "paved", "width": "3"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P1_foot_no", {})),
    ("foot=no + access=no residential (way/37164851)",
     {"access": "no", "bicycle": "no", "foot": "no", "highway": "residential", "horse": "no", "maxspeed": "20",
      "motor_vehicle": "no", "oneway": "no"}, False, (0, 0, EXPLICIT_PROHIBITED, "P1_foot_no", {})),
    ("foot=no + access=no + motor_vehicle=yes service (way/882596917)",
     {"access": "no", "foot": "no", "highway": "service", "motor_vehicle": "yes"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P1_foot_no", {})),
    ("SYNTHETIC foot=no beats foot-type class", {"highway": "footway", "foot": "no"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P1_foot_no", {})),
    ("SYNTHETIC foot=use_sidepath on primary", {"highway": "primary", "foot": "use_sidepath"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P1_foot_use_sidepath", {})),
    ("access=no service, no foot (way/554560779)", {"access": "no", "highway": "service"}, False,
     (0, 0, EXPLICIT_PROHIBITED, "P2_access_no", {})),
    ("informal path (way/1550609354)", {"highway": "path", "informal": "yes"}, False,
     (1, 1, INFERRED, "S1_path", {"review_flag": 1, "inference_basis": "pedestrian_class"})),
    ("fixme residential (way/37152709)",
     {"highway": "residential", "fixme": "name, name:ar mismatch. Flagged by SafwatHalaby_bot-nameCopy"}, False,
     (1, 1, INFERRED, "S2", {"review_flag": 1})),
    ("IHM machine-added track (way/477198830)", {"highway": "track", "note": "Added by IHM algorithm - fixing maybe needed"},
     False, (0, 1, INFERRED, "S6", {"review_flag": 1})),
    ("closed footway loop without area tag", {"highway": "footway"}, True,
     (1, 1, INFERRED, "S1_footway", {"topology_review": 1, "review_flag": 1})),
    ("closed roundabout is not flagged", {"highway": "tertiary", "junction": "roundabout"}, True,
     (1, 1, INFERRED, "S4", {"topology_review": 0})),
    ("construction (way/1557830505)",
     {"construction": "trunk", "highway": "construction", "name": "עוקף שבי שומרון", "proposed:ref": "60"}, False,
     (0, 0, NOT_APPLICABLE, "G1", {"exclusion_type": "not_a_route"})),
    ("proposed (way/1562069372)", {"highway": "proposed", "name": "עוקף שבי שומרון", "proposed:ref": "60"}, False,
     (0, 0, NOT_APPLICABLE, "G1", {})),
    ("services area (way/882593327)", {"area": "yes", "highway": "services", "name": "موقف سيارات"}, False,
     (0, 0, NOT_APPLICABLE, "G3", {"exclusion_type": "not_a_route"})),
    ("SYNTHETIC motorway", {"highway": "motorway"}, False, (0, 0, NOT_APPLICABLE, "G2", {})),
    ("highway=road (way/1307089962)", {"highway": "road"}, False, (0, 1, UNCERTAIN, "S7", {"access_uncertain": 1})),
    ("living_street foot=yes (way/37152802)",
     {"bicycle": "yes", "foot": "yes", "highway": "living_street", "horse": "yes", "motor_vehicle": "yes", "oneway": "yes"},
     False, (1, 1, EXPLICIT_PERMITTED, "S2", {})),
    ("service alley", {"highway": "service", "service": "alley"}, False, (1, 1, INFERRED, "S3a_service_alley", {})),
    ("service untyped", {"highway": "service"}, False, (1, 1, INFERRED, "S3a_service_untyped", {})),
    ("steps access=yes (way/1573826592)", {"access": "yes", "highway": "steps", "width": "10"}, False,
     (1, 1, INFERRED, "S1_steps", {"is_steps": 1})),
    ("unclassified", {"highway": "unclassified"}, False, (1, 1, INFERRED, "S2", {})),
    ("residential + service=driveway (way/37151237)",
     {"highway": "residential", "service": "driveway", "surface": "paved", "width": "3"}, False,
     (1, 1, INFERRED, "S2_local_street", {"review_flag": 1})),
]

# Data-level expectations checked against the REAL download at run time (main), by OSM way ID.
EXPECT_EXCLUDED_BOTH = {
    "37164812": "E1", "882148956": "P2",
    **{i: "E2" for i in ("895999790", "895999793", "895999794", "895999795", "895999796")},
    **{i: "E3" for i in ("682409754", "691490602", "863741479", "1223726562", "1223726563", "1223726564",
                         "1249242932", "1249242942", "1558544815")},
}
EXPECT_INCLUDED_BOTH = {"605294874", "882148949", "882148960"}
EXPECT_REASON_COUNTS = {"E1": 1, "E2": 5, "E3": 9}


def self_test(verbose=False):
    """Run SPECIAL_CASES through classify(); return list of (name, ok, message)."""
    results = []
    for name, tags, closed, (s, i, status, reason, extra) in SPECIAL_CASES:
        before = dict(tags)
        d = classify(tags, closed)
        errs = []
        if (d["in_strict"], d["in_inclusive"]) != (s, i):
            errs.append(f"strict/inclusive {d['in_strict']}/{d['in_inclusive']} != {s}/{i}")
        if d["access_status"] != status:
            errs.append(f"access_status {d['access_status']} != {status}")
        if not d["filter_reason"].startswith(reason):
            errs.append(f"filter_reason {d['filter_reason']} !~ {reason}")
        for k, v in extra.items():
            if d[k] != v:
                errs.append(f"{k} {d[k]} != {v}")
        if tags != before:
            errs.append("input tags were modified")
        # invariants for every case
        if d["in_strict"] and not d["in_inclusive"]:
            errs.append("Strict must be a subset of Inclusive")
        if d["access_status"] == EXPLICIT_PROHIBITED and (d["in_strict"] or d["in_inclusive"]):
            errs.append("prohibited way included")
        if d["exclusion_type"] and (d["in_strict"] or d["in_inclusive"]):
            errs.append("excluded way included")
        if d["inference_basis"] and d["access_status"] != INFERRED:
            errs.append("inference_basis set on a non-inferred way")
        results.append((name, not errs, "; ".join(errs) or f"{d['filter_reason']} | {d['access_status']}"))
    return results


# ---------------------------------------------------------------------------------------------------
# Topology-only connectivity inside ONE zone
# ---------------------------------------------------------------------------------------------------
def clip_way_pieces(ways, zone, coords, geod):
    """EXACT segment clipping of ways to ONE zone polygon (WGS84). Returns {way_id: [(way_id, [u, v], km), ...]}.

    * segment fully inside (or touching the edge from inside) -> one piece between its two OSM node IDs
    * segment crossing the edge -> only the inside part is kept; the boundary intersection point becomes an
      endpoint with a synthetic ID "BND:<way>:<segment>:<part>:<end>" that belongs to THIS way only
      (OSM ways connect only at shared node IDs, so two ways crossing the edge at the same spot are NOT joined)
    * segment that leaves and re-enters a concave zone -> separate parts, not joined through the outside
    * segment with both nodes outside that cuts through the zone -> one piece with two boundary endpoints
    No connection is ever created between different ways except at a shared original OSM node.
    """
    import numpy as np
    import shapely

    seg_wid, seg_k, seg_a, seg_b = [], [], [], []
    for w in ways:
        for k, (a, b) in enumerate(zip(w["refs"][:-1], w["refs"][1:])):
            seg_wid.append(w["id"]); seg_k.append(k); seg_a.append(a); seg_b.append(b)
    out = defaultdict(list)
    if not seg_a:
        return out
    segs = shapely.linestrings([[coords[a], coords[b]] for a, b in zip(seg_a, seg_b)])
    hits = shapely.intersects(segs, zone)
    within = shapely.within(segs, zone)
    for i in np.nonzero(hits)[0]:
        wid, k, a, b = seg_wid[i], seg_k[i], seg_a[i], seg_b[i]
        if within[i]:
            out[wid].append((wid, [a, b], geod.geometry_length(segs[i]) / 1000))
            continue
        parts = [g for g in shapely.get_parts(shapely.intersection(segs[i], zone))
                 if g.geom_type == "LineString" and g.length > 0]
        for j, g in enumerate(parts):
            ends = []
            for e, c in enumerate((g.coords[0], g.coords[-1])):
                if abs(c[0] - coords[a][0]) < 1e-12 and abs(c[1] - coords[a][1]) < 1e-12:
                    ends.append(a)
                elif abs(c[0] - coords[b][0]) < 1e-12 and abs(c[1] - coords[b][1]) < 1e-12:
                    ends.append(b)
                else:
                    ends.append(f"BND:{wid}:{k}:{j}:{e}")
            out[wid].append((wid, ends, geod.geometry_length(g) / 1000))
    return out


def is_boundary_id(n):
    return isinstance(n, str) and n.startswith("BND:")


def component_breakdown(pieces, node_root, big):
    """Split components other than the largest into boundary-truncated (touch the zone edge) and interior ones."""
    km = defaultdict(float)
    touches = set()
    for _, ends, length in pieces:
        r = node_root[ends[0]]
        km[r] += length
        if any(is_boundary_id(n) for n in ends):
            touches.add(r)
    others = [r for r in km if r != big]
    bt = [r for r in others if r in touches]
    it = [r for r in others if r not in touches]
    return {"largest_touches_boundary": big in touches,
            "boundary_truncated_components": len(bt), "boundary_truncated_km": round(sum(km[r] for r in bt), 2),
            "interior_disconnected_components": len(it), "interior_disconnected_km": round(sum(km[r] for r in it), 2)}


def boundary_self_test():
    """Synthetic geometry tests for clip_way_pieces() on a 0.01-degree square / U-shaped zone near Nablus."""
    import shapely
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    x0, y0, s_ = 35.25, 32.22, 0.01
    P = lambda x, y: (x0 + x * s_, y0 + y * s_)  # noqa: E731
    square = shapely.Polygon([P(0, 0), P(1, 0), P(1, 1), P(0, 1)])
    u_shape = shapely.Polygon([P(0, 0), P(3, 0), P(3, 2), P(2, 2), P(2, 1), P(1, 1), P(1, 2), P(0, 2)])
    results = []

    def run(name, zone, coords, ways, check):
        shapely.prepare(zone)
        per_way = clip_way_pieces(ways, zone, coords, geod)
        pieces = [p for v in per_way.values() for p in v]
        stats, roots, big = components(pieces)
        clipped = sum(geod.geometry_length(shapely.intersection(shapely.LineString([coords[r] for r in w["refs"]]), zone))
                      for w in ways) / 1000
        msg = check(pieces, stats, roots)
        if abs(sum(p[2] for p in pieces) - clipped) > 1e-9:
            msg = (msg + "; " if msg else "") + "piece length != clipped length"
        results.append((name, not msg, msg or f"{stats.get('components')} component(s), {len(pieces)} piece(s), "
                                               f"{sum(p[2] for p in pieces) * 1000:.1f} m = clipped length"))

    c = {"a": P(0.5, 0.5), "b": P(1.5, 0.5)}
    run("B1 crossing segment ends at a boundary endpoint", square, c, [{"id": "A", "refs": ["a", "b"]}],
        lambda pc, st, r: "" if len(pc) == 1 and pc[0][1][0] == "a" and is_boundary_id(pc[0][1][1]) else f"pieces {pc}")
    c = {"a1": P(0.5, 0.5), "a2": P(1.5, 0.5), "b1": P(0.5, 0.4), "b2": P(1.5, 0.6)}
    run("B2 two ways crossing the edge at the same point stay separate", square, c,
        [{"id": "A", "refs": ["a1", "a2"]}, {"id": "B", "refs": ["b1", "b2"]}],
        lambda pc, st, r: "" if st["components"] == 2 else f"components {st['components']}")
    c = {"l": P(0.5, 1.5), "r": P(2.5, 1.5)}
    run("B3 segment leaving a concave zone is split, not joined", u_shape, c, [{"id": "A", "refs": ["l", "r"]}],
        lambda pc, st, r: "" if len(pc) == 2 and st["components"] == 2 and r["l"] != r["r"] else f"{st}")
    c = {"o1": P(-0.5, 0.5), "o2": P(1.5, 0.5)}
    run("B4 pass-through segment (both nodes outside) gives one piece", square, c, [{"id": "A", "refs": ["o1", "o2"]}],
        lambda pc, st, r: "" if len(pc) == 1 and all(is_boundary_id(n) for n in pc[0][1]) else f"pieces {pc}")
    c = {"a": P(0.2, 0.5), "j": P(0.5, 0.5), "b": P(1.5, 0.5), "d": P(0.5, 0.2)}
    run("B5 ways sharing an inside OSM node are joined", square, c,
        [{"id": "A", "refs": ["a", "j", "b"]}, {"id": "B", "refs": ["j", "d"]}],
        lambda pc, st, r: "" if st["components"] == 1 and len(pc) == 3 else f"{st}")
    c = {"a": P(0.5, 0.5), "n": P(1.0, 0.5), "o": P(1.5, 0.5)}
    run("B6 node exactly on the edge keeps its OSM ID", square, c, [{"id": "A", "refs": ["a", "n", "o"]}],
        lambda pc, st, r: "" if len(pc) == 1 and pc[0][1] == ["a", "n"] else f"pieces {pc}")
    return results


def components(pieces):
    """Union-find over shared OSM node IDs. Returns (stats, node -> root, largest root)."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for _, run, _ in pieces:
        a = find(run[0])
        for n in run[1:]:
            b = find(n)
            if a != b:
                parent[b] = a
    comp_km = defaultdict(float)
    for _, run, km in pieces:
        comp_km[find(run[0])] += km
    if not comp_km:
        return {"components": 0}, {}, None
    big = max(comp_km, key=comp_km.get)
    total = sum(comp_km.values())
    stats = {"pieces": len(pieces), "components": len(comp_km), "total_km": round(total, 2),
             "largest_component_km": round(comp_km[big], 2), "largest_share_pct": round(100 * comp_km[big] / total, 1),
             "components_under_1km": sum(1 for v in comp_km.values() if v < 1),
             "km_outside_largest": round(total - comp_km[big], 2)}
    return stats, {n: find(n) for _, run, _ in pieces for n in run}, big


# ---------------------------------------------------------------------------------------------------
def explicit_transformer():
    from pyproj.transformer import TransformerGroup
    for tr in TransformerGroup("EPSG:28191", "EPSG:4326", always_xy=True).transformers:
        if "Palestine 1923 to WGS 84 (1)" in tr.description:
            return tr
    sys.exit("STOP: transformation 'Palestine 1923 to WGS 84 (1)' not available")


def main(day):
    import geopandas as gpd
    import shapely
    from pyproj import Geod
    from shapely.geometry import LineString

    project = Path(__file__).resolve().parents[1]
    raw_dir = project / "data/raw/osm" / day / "roads"
    gpkg = project / "data/processed/nablus_health.gpkg"
    qa = project / "data/processed/qa"
    geod = Geod(ellps="WGS84")

    failed = [r for r in self_test() + boundary_self_test() if not r[1]]
    if failed:
        sys.exit("STOP: special-case tests failed: " + str(failed))

    gpkg_hash0 = hashlib.sha256(gpkg.read_bytes()).hexdigest()
    man = json.loads((raw_dir / "download_manifest.json").read_text(encoding="utf-8"))
    raw = (raw_dir / "highways_raw.osm").read_bytes()
    if hashlib.sha256(raw).hexdigest() != man["sha256"]["highways_raw.osm"]:
        sys.exit("STOP: raw checksum mismatch")

    # nested zones, EPSG:28191 -> WGS84 with the explicit transformation (road geometries are not reprojected)
    tr = explicit_transformer()
    to_wgs = lambda g: shapely.transform(g, lambda x, y: tr.transform(x, y), interleaved=False)  # noqa: E731
    buf28 = gpd.read_file(gpkg, layer="study_area_buffer_3km").geometry.union_all()
    sa28 = gpd.read_file(gpkg, layer="study_area").geometry.union_all()
    zones = {"study_area": to_wgs(sa28), "buffer3km": to_wgs(buf28), "extent": to_wgs(buf28.buffer(1000))}
    for z in zones.values():
        shapely.prepare(z)

    root = ET.fromstring(raw)
    coords = {n.get("id"): (float(n.get("lon")), float(n.get("lat"))) for n in root.iter("node")}

    ways = []
    for w in root.iter("way"):
        t = {g.get("k"): g.get("v") for g in w.iter("tag")}
        refs = [nd.get("ref") for nd in w.iter("nd")]
        line = LineString([coords[r] for r in refs])
        rec = {"id": w.get("id"), "t": t, "refs": refs, "km_total": geod.geometry_length(line) / 1000}
        for z, poly in zones.items():   # exact clipped length per zone (each zone separately)
            rec[f"km_{z}"] = geod.geometry_length(shapely.intersection(line, poly)) / 1000 \
                if shapely.intersects(line, poly) else 0.0
        rec.update(classify(t, len(refs) > 2 and refs[0] == refs[-1]))
        ways.append(rec)
    by_id = {w["id"]: w for w in ways}

    # ---- data-level assertions on real OSM IDs --------------------------------------------------------
    for wid, code in EXPECT_EXCLUDED_BOTH.items():
        w = by_id[wid]
        assert (w["in_strict"], w["in_inclusive"]) == (0, 0) and w["filter_reason"].startswith(code) and w["review_flag"], \
            f"way/{wid} expected excluded ({code}), got {w['filter_reason']}"
    for wid in EXPECT_INCLUDED_BOTH:
        assert (by_id[wid]["in_strict"], by_id[wid]["in_inclusive"]) == (1, 1), f"way/{wid} expected included"
    for code, n in EXPECT_REASON_COUNTS.items():
        got = sum(1 for w in ways if w["filter_reason"].startswith(code))
        assert got == n, f"{code}: expected {n} ways, got {got}"
    for w in ways:
        assert not (w["in_strict"] and not w["in_inclusive"]), "Strict must be a subset of Inclusive"
        assert w["t"].get("foot") not in FOOT_PROHIBITED or not w["in_inclusive"], "foot prohibition ignored"
        if w["t"].get("highway") in COLLECTOR and w["access_status"] != EXPLICIT_PROHIBITED:
            assert w["in_strict"] and w["in_inclusive"], f"collector way/{w['id']} not in both"
        if w["t"].get("highway") in MAJOR | {"track", "road"} or (
                w["t"].get("highway") == "service" and w["t"].get("service") in SERVICE_PRIVATE_TYPES):
            assert not w["in_strict"] or (w["access_status"] == EXPLICIT_PERMITTED
                                          and w["t"]["highway"] in MAJOR | {"track"}), \
                f"way/{w['id']} must be Inclusive-only"

    # ---- tag-based totals (lengths per zone, never summed across zones) --------------------------------
    def agg(sel):
        return {"ways": len(sel), "km_total_way_length": round(sum(w["km_total"] for w in sel), 2),
                **{f"km_in_{z}": round(sum(w[f"km_{z}"] for w in sel), 2) for z in zones}}

    S = [w for w in ways if w["in_strict"]]
    I = [w for w in ways if w["in_inclusive"]]
    totals = {
        "all_raw": agg(ways), "strict": agg(S), "inclusive": agg(I),
        "inclusive_only": agg([w for w in I if not w["in_strict"]]),
        "draft1_strict_equivalent": agg([w for w in S if w["walk_class"] != "collector_road"]),
        "excluded_both": agg([w for w in ways if not w["in_inclusive"]]),
        **{f"excluded_{e}": agg([w for w in ways if w["exclusion_type"] == e])
           for e in ("not_a_route", "explicit_prohibition", "access_unverified", "existence_unverified", "unhandled")},
        "review_flag": agg([w for w in ways if w["review_flag"]]),
        "topology_review": agg([w for w in ways if w["topology_review"]]),
        "inclusive_ped_caution": agg([w for w in I if w["ped_caution"]]),
        "inclusive_access_uncertain": agg([w for w in I if w["access_uncertain"]]),
        "strict_surface_caution": agg([w for w in S if w["surface_caution"]]),
        "inclusive_surface_caution": agg([w for w in I if w["surface_caution"]]),
        "strict_steps": agg([w for w in S if w["is_steps"]]),
    }
    access_status = {v: {"all": agg([w for w in ways if w["access_status"] == v]),
                         "strict": agg([w for w in S if w["access_status"] == v]),
                         "inclusive": agg([w for w in I if w["access_status"] == v])}
                     for v in (EXPLICIT_PERMITTED, INFERRED, UNCERTAIN, EXPLICIT_PROHIBITED, NOT_APPLICABLE)}
    by_highway = {}
    for h in sorted({w["t"]["highway"] for w in ways}, key=lambda h: -sum(w["km_total"] for w in ways if w["t"]["highway"] == h)):
        sel = [w for w in ways if w["t"]["highway"] == h]
        by_highway[h] = {"all": agg(sel), "strict": agg([w for w in sel if w["in_strict"]]),
                         "inclusive": agg([w for w in sel if w["in_inclusive"]]),
                         "excluded_both": agg([w for w in sel if not w["in_inclusive"]]),
                         "flagged": agg([w for w in sel if w["review_flag"] or w["ped_caution"] or w["access_uncertain"]]),
                         "filter_reasons": dict(Counter(w["filter_reason"] for w in sel)),
                         "access_status": dict(Counter(w["access_status"] for w in sel))}
    review_counts = Counter(r.split(" ")[0] for w in ways for r in w["review_reason"].split("; ") if r)

    # ---- topology-only connectivity, computed separately inside each zone -------------------------------
    scenarios = {
        "strict": lambda w: w["in_strict"],
        "inclusive": lambda w: w["in_inclusive"],
        "draft1_strict_equivalent": lambda w: w["in_strict"] and w["walk_class"] != "collector_road",
        "inclusive_without_tracks": lambda w: w["in_inclusive"] and w["walk_class"] != "track",
        "inclusive_without_ped_caution": lambda w: w["in_inclusive"] and not w["ped_caution"],
    }
    connectivity = {"method": "exact segment clipping per zone (clip_way_pieces); boundary points are way-specific endpoints",
                    "note": "TOPOLOGY-ONLY, PRELIMINARY. Per zone, every segment is clipped exactly to that zone; pieces "
                            "join only at shared original OSM node IDs, so roads outside the zone cannot connect pieces "
                            "inside it. Not the final network; not proof of real-world walkability. Pieces outside the "
                            "largest component are 'disconnected in the modeled network' - this does NOT show real-world "
                            "inaccessibility. 'boundary_truncated' components touch the zone edge (roads continuing "
                            "outside the zone); 'interior_disconnected' components do not."}
    for z, poly in zones.items():
        clipped = clip_way_pieces(ways, poly, coords, geod)       # once per zone; scenarios select by way
        exact_total = sum(p[2] for v in clipped.values() for p in v)
        assert abs(exact_total - sum(w[f"km_{z}"] for w in ways)) < 0.01, f"{z}: clipped piece length mismatch"
        connectivity[z] = {}
        roots = {}
        for name, pred in scenarios.items():
            pieces = [p for w in ways if pred(w) for p in clipped.get(w["id"], [])]
            connectivity[z][name], node_root, big = components(pieces)
            connectivity[z][name].update(component_breakdown(pieces, node_root, big))
            roots[name] = (pieces, node_root, big)
        sp, sroot, sbig = roots["strict"]
        _, iroot, ibig = roots["inclusive"]
        cut = [p for p in sp if sroot[p[1][0]] != sbig and iroot.get(p[1][0]) == ibig]
        connectivity[z]["strict_pieces_disconnected_in_strict_but_in_inclusive_main"] = {
            "pieces": len(cut), "km": round(sum(p[2] for p in cut), 2),
            "by_walk_class": dict(Counter(by_id[p[0]]["walk_class"] for p in cut))}

    review = [{"osm": f"way/{w['id']}", "highway": w["t"]["highway"], "reason": w["review_reason"],
               "in_strict": w["in_strict"], "in_inclusive": w["in_inclusive"]} for w in ways if w["review_flag"]]
    out = {"rule_version": RULE_VERSION, "source_sha256": man["sha256"]["highways_raw.osm"],
           "osm_snapshot": man["osm_snapshot_timestamp"],
           "disclaimer": "Neither version proves legal or actual pedestrian access. Missing OSM access tags = uncertainty; "
                         "inferred access is a road-class assumption that needs local verification.",
           "zones": "study_area ⊂ buffer3km (study_area_buffer_3km, incl. study area) ⊂ extent (buffer3km + 1000 m); "
                    "converted to WGS84 via 'Palestine 1923 to WGS 84 (1)'; km_total_way_length = full way length, may "
                    "extend beyond the extent",
           "special_case_tests": [{"case": n, "ok": ok, "detail": m} for n, ok, m in self_test() + boundary_self_test()],
           "totals": totals, "access_status": access_status, "by_highway": by_highway,
           "review_reason_counts": dict(review_counts), "connectivity_topology_only": connectivity,
           "review_list": review}
    qa.mkdir(parents=True, exist_ok=True)
    (qa / "step5_rule_assessment_DRAFT.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    keep = ["highway", "service", "foot", "access", "motor_vehicle", "psv", "sidewalk", "surface", "tracktype",
            "informal", "tunnel", "junction", "note", "fixme", "ref", "name"]
    dec = ["walk_class", "access_status", "inference_basis", "exclusion_type", "is_steps", "ped_caution",
           "access_uncertain", "surface_caution", "topology_review", "in_strict", "in_inclusive", "filter_reason",
           "review_flag", "review_reason"]
    with open(qa / "step5_rule_assessment_DRAFT_ways.csv", "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["osmid", *keep, "km_total_way_length", *[f"km_in_{z}" for z in zones], *dec, "rule_version"])
        for w in ways:
            wr.writerow([w["id"], *[w["t"].get(k, "") for k in keep], round(w["km_total"], 4),
                         *[round(w[f"km_{z}"], 4) for z in zones], *[w[c] for c in dec], RULE_VERSION])
    assert hashlib.sha256(gpkg.read_bytes()).hexdigest() == gpkg_hash0, "GeoPackage changed!"
    print("Done. GeoPackage unchanged:", gpkg_hash0[:16])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "2026-12-13")
