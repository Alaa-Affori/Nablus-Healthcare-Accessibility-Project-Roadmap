"""
Natural-language locations in the chat (2026-12-15).

Runs BEFORE the intent planner / language model, in every mode. It sends the question to the MCP tool `resolve_location`
(deterministic, offline place index) and then:
  * origin ("أنا عند ...", "I am near ...")  -> becomes the current origin (map marker, follow-ups); old results invalidated
  * trip origin ("من X لـ Y", "بين X و Y")     -> used for this question only
  * destination facility                      -> route_to_facility from the origin (existing routing engine)
  * "وين X؟" / "where is X?"                   -> the location only (no route)
  * ambiguous / long street / unknown / outside -> Arabic clarification with choices; nothing is computed and an old
                                                   origin is never used silently
Coordinates always come from the place index (never from the language model).
"""
from __future__ import annotations

import re
import time

import presenters as P
from intents import CAT_AR, norm

REACH_IT = ("اوصله", "اوصلها", "اوصل له", "اوصل لها", "اوصل لعنده", "الوصول اليه", "الوصول له", "الوصول لها", "لعنده", "لهناك",
            "اروح عليه", "اروح عليها", "بروح عليه", "اروحله", "اروحلها", "reach it", "get there", "walk there", "go there")
TIME_DIST = ("قديش", "كم", "وقت", "زمن", "دقيقه", "دقائق", "مسافه", "بعيد", "how long", "how far", "time", "distance", "طريق",
             "مسار", "كيف")
REPLY_MAX_TOKENS = 7
CITY_AR = {"jenin": "جنين", "ramallah": "رام الله", "tulkarm": "طولكرم", "tulkarem": "طولكرم", "qalqilya": "قلقيلية",
           "qalqilia": "قلقيلية", "hebron": "الخليل", "bethlehem": "بيت لحم", "jericho": "أريحا", "tubas": "طوباس", "salfit": "سلفيت",
           "jerusalem": "القدس", "gaza": "غزة", "haifa city": "حيفا", "nazareth": "الناصرة", "amman": "عمّان"}


# ------------------------------------------------------------------ text helpers (Arabic)
def place_label(p: dict) -> str:
    return p.get("name_ar") or p.get("name_en") or p.get("matched_name") or "—"


def approx_note(p: dict) -> str:
    """How the point of an extended feature was chosen (shown BEFORE results are used)."""
    k = p.get("kind")
    if not p.get("approximate"):
        return ""
    if k == "street":
        return f"نقطة تقريبية: منتصف {place_label(p)} (طوله نحو {P.fmt(p.get('extent_m'), 0)} م)"
    if k == "neighbourhood":
        return "نقطة تقريبية: نقطة الحي كما وضعها مساهمو OSM (ليست عنواناً محدداً)"
    if k in ("university", "landmark"):
        return f"نقطة تقريبية: مركز {place_label(p)} (يمتد نحو {P.fmt(p.get('extent_m'), 0)} م)"
    if k in ("locality", "settlement"):
        return "نقطة تقريبية: نقطة تمثيلية داخل حدود التجمع"
    return "نقطة تقريبية"


def origin_line(p: dict, trip=False) -> str:
    who = "نقطة البداية لهذا السؤال" if trip else "موقع الانطلاق"
    kind = p.get("kind_ar") or ""
    if p.get("kind") == "facility":
        kind = CAT_AR.get(p.get("category"), kind)
    note = approx_note(p)
    meth = {"exact": "تطابق تام", "exact_alias": "اسم بديل موثّق", "fuzzy": "تطابق تقريبي (تصحيح إملائي)",
            "fuzzy_alias": "تطابق تقريبي", "intersection": "تقاطع شارعين محسوب", "near_street": "معلم على الشارع",
            "chosen": "اختيارك"}.get(p.get("match_method") or "", p.get("match_method") or "")
    if (p.get("match_method") or "").startswith("exact") and (p.get("confidence") or 1) < 0.95:
        meth = "تطابق جزئي للاسم"
    return (f"📍 {who}: **{place_label(p)}** ({kind}" + (f"؛ {note}" if note else "") + f") – {meth}"
            + (f"، ثقة {P.fmt(p.get('confidence'), 2)}" if p.get("confidence") is not None and p.get("match_method") != "chosen" else "")
            + f". الإحداثيات: {p['lat']:.5f}، {p['lon']:.5f}.")


def clarify_text(res: dict, role: str, st) -> str:
    s = res.get("status")
    what = {"origin": "موقعك", "destination": "المقصد", "target": "المكان"}.get(role, "المكان")
    keep = (" لم أغيّر موقع الانطلاق ولم أستخدم الموقع السابق في هذا السؤال." if role == "origin" and getattr(st, "point", None) else "")
    if s == "ambiguous":
        return (f"❓ وجدت أكثر من مكان يطابق «{res.get('mention') or res.get('query_text')}». أيّها تقصد؟ اختر من الخيارات تحت "
                f"الرسالة، أو اكتب اسماً أدق، أو حدّد {what} على الخريطة.{keep}")
    if s == "needs_confirmation":
        p = res.get("place") or {}
        return (f"❓ لا تتوفر في البيانات نقطة لـ«{res.get('part')}» تحديداً. أقرب ما يتوفر هو **{place_label(p)}** "
                f"({p.get('kind_ar') or ''}؛ {approx_note(p) or 'نقطة المكان في البيانات'}). هل أستخدم هذه النقطة كموقع تقريبي؟ "
                f"اختر الخيار تحت الرسالة للتأكيد، أو انقر على موقع {res.get('part')} على الخريطة لتحديد نقطة أدق.{keep}")
    if s == "needs_detail":
        p = res.get("place") or {}
        if res.get("reason") == "long_street":
            return (f"❓ {place_label(p)} ممتد على مسافة طويلة (نحو {P.fmt(p.get('extent_m'), 0)} م)، فلا يمكن تحديد نقطة دقيقة منه. "
                    "هل أنت بالقرب من أحد هذه المعالم أو التقاطعات؟ اختر من الخيارات، أو اكتب معلماً أو تقاطعاً قريباً "
                    f"(مثل «عند تقاطع ... مع ...»)، أو حدّد موقعك على الخريطة.{keep}")
        return (f"❓ {place_label(p)} منطقة واسعة. اكتب معلماً أو حياً أو شارعاً قريباً، أو حدّد {what} على الخريطة.{keep}")
    if s == "outside_coverage":
        if res.get("known_outside_city"):
            res = {**res, "known_outside_city": CITY_AR.get(res["known_outside_city"].lower(), res["known_outside_city"])}
            return (f"⚠️ {res['known_outside_city']} خارج منطقة الدراسة (التجمعات السبعة في نابلس وشبكة المشي المنمذجة حولها)، "
                    f"ولا توجد بيانات أماكن أو طرق لها في هذا النظام، لذلك لا يُحسب أي مسار.{keep}")
        p = res.get("place") or {}
        return (f"⚠️ «{place_label(p)}» موجود في بيانات OSM لكنه خارج نطاق شبكة المشي المنمذجة (التجمعات السبعة + 3 كم)، "
                f"لذلك لا يُحسب مسار منه أو إليه.{keep}")
    sugg = res.get("suggestions") or []
    txt = f"❓ لم أجد «{res.get('query_text') or ''}» في بيانات الأماكن المتوفرة (OSM والجهاز المركزي للإحصاء)."
    if sugg:
        txt += " هل تقصد: " + "، ".join(f"«{place_label(o)}»" for o in sugg[:4]) + "؟ اختر من الخيارات تحت الرسالة."
    txt += f" يمكنك كتابة معلم أو شارع قريب، أو تحديد {what} على الخريطة."
    return txt + keep


def options_of(res: dict) -> list:
    s = res.get("status")
    if s in ("ambiguous", "needs_detail", "needs_confirmation"):
        return [o for o in res.get("options") or [] if o.get("lon") is not None and o.get("in_coverage", True)]
    if s == "unknown":
        return [o for o in res.get("suggestions") or [] if o.get("lon") is not None and o.get("in_coverage")]
    return []


def locate_answer(p: dict) -> str:
    kind = CAT_AR.get(p.get("category")) if p.get("kind") == "facility" else p.get("kind_ar")
    txt = f"📍 **{place_label(p)}** ({kind})"
    if p.get("name_en") and p.get("name_ar"):
        txt += f" – {p['name_en']}"
    txt += "."
    if p.get("nearest_street_ar"):
        txt += f" يقع قرب **{p['nearest_street_ar']}** (نحو {P.fmt(p.get('nearest_street_m'), 0)} م)"
        txt += f"، في {p['locality_ar']}." if p.get("locality_ar") else "."
    elif p.get("locality_ar"):
        txt += f" يقع في {p['locality_ar']}."
    txt += f"\n\nالإحداثيات: {p['lat']:.5f}، {p['lon']:.5f} (WGS84). المصدر: {p.get('source')}."
    if (p.get("match_method") or "").startswith("fuzzy"):
        txt += f"\n\n🔤 تم التعرّف على الاسم بتطابق تقريبي (تصحيح إملائي، ثقة {P.fmt(p.get('confidence'), 2)}): تأكد أنه المكان المقصود."
    if p.get("approximate"):
        txt += f"\n\n{approx_note(p)}."
    txt += "\n\nهذا سؤال عن الموقع فقط، لذلك لم يُحسب مسار. لمعرفة طريق المشي إليه اكتب موقعك (مثل «أنا عند ...») أو حدّده على الخريطة ثم اسأل «كيف بروح له؟»."
    return txt


# ------------------------------------------------------------------ main entry
def handle(agent, question: str, st, step, forced: dict | None = None):
    """Returns (TurnResult or None, residual_question or None, info). When a TurnResult is returned the turn is complete."""
    from agent import TurnResult, remember          # late import (agent imports this module)
    t0 = time.perf_counter()
    forced = forced or {}
    pending = getattr(st, "pending_location", None)
    # ---- a short reply to a pending clarification ("الحرم القديم", "قرب المستشفى الوطني")
    if pending and not forced and _is_reply(question):
        step("tool", "resolve_location")
        args = {"name": question, **({"near_street": pending["street"]} if pending.get("street") else {})}
        res = agent.bridge.call("resolve_location", args)
        r = (res.get("results") or {}).get("resolution") or {}
        if r.get("status") == "resolved" or (r.get("status") == "ambiguous" and pending.get("street") and r.get("options")):
            rec = r.get("place") or r["options"][0]
            st.pending_location = None
            tr = agent.ask(pending["question"], st, on_step=step, forced={pending["role"]: rec})
            tr.extra.setdefault("location", {})["reply_to_clarification"] = question
            return tr, None, {}
    # ---- resolve the question
    step("tool", "resolve_location")
    t1 = time.perf_counter()
    res = agent.bridge.call("resolve_location", {"question": question})
    loc_sec = round(time.perf_counter() - t1, 3)
    R = res.get("results") or {}
    if res.get("status") != "ok":
        return None, None, {"location_seconds": loc_sec}
    origin, dest, target = R.get("origin"), R.get("destination"), R.get("target")
    okind = R.get("origin_kind")
    for role, rec in forced.items():
        if rec:
            rec = {**rec, "match_method": rec.get("match_method") or "chosen"}
            if role == "origin":
                origin, okind = {"status": "resolved", "place": rec}, okind or "self"
            elif role == "destination":
                dest = {"status": "resolved", "place": rec}
            elif role == "target":
                target = {"status": "resolved", "place": rec}
    if forced:
        # record what is actually used: the chosen option replaces the unconfirmed candidate (e.g. a long street's midpoint)
        res = {**res, "results": {**R, "origin": origin, "destination": dest, "target": target, "origin_kind": okind,
                                  "forced_roles": sorted(r for r, v in forced.items() if v)}}
    call = {"name": "resolve_location", "model_args": None, "mcp_args": {"question": question}, "status": res.get("status"),
            "seconds": loc_sec, "structured": res, "selected_by": "deterministic (location resolution)"}
    info = {"location_seconds": loc_sec, "call": call}
    nq = norm(question)
    # ---- follow-up about the last facility ("طيب قديش بدي وقت لأوصله؟")
    if not (origin or dest or target) and getattr(st, "last_facility", None) and any(w in nq for w in REACH_IT) \
            and not any(w in nq for w in ("اقرب", "nearest", "closest", "اذا", "لو", "if")) \
            and any(w in nq for w in TIME_DIST) and not re.search(r"(عيادات|صيدليات|مستشفيات|مرافق|\d)", nq):
        if not st.point:
            return _clarify(question, st, "❓ حدّد موقعك أولاً: اكتب «أنا عند ...» أو انقر على الخريطة.", [], "origin", info, t0), None, info
        return _route(agent, question, st, st.point, getattr(st, "origin", None), st.last_facility["fac_id"], info, t0, step,
                      intent="route_followup", dest_label=st.last_facility.get("name")), None, info
    if dest and origin and R.get("wants_nearest") and \
            (dest.get("place") or (dest.get("options") or [{}])[0]).get("kind") != "facility":
        dest = None                                   # "أنا في رفيديا … وين أقرب صيدلية": the area is context, not a destination
    if dest and not origin and not R.get("wants_route"):
        dk = (dest.get("place") or (dest.get("options") or [{}])[0]).get("kind")
        if dk != "facility":
            dest = None                               # e.g. "عدد سكان مخيم بلاطة": a locality named in a statistics question
    if target and not R.get("wants_route") and (target.get("place") or {}).get("kind") in ("locality",) and \
            any(w in nq for w in ("سكان", "نسمه", "صيدليات", "عيادات", "مستشفيات", "مرافق")):
        target = None                                 # "وين ... في بلاطة" style statistics -> existing planner
    if not (origin or dest or target):
        return None, None, info                       # nothing location-related: the normal planner handles it
    # ---- origin
    trip_point, trip_rec = None, None
    if origin:
        if origin.get("status") != "resolved":
            return _clarify(question, st, clarify_text(origin, "origin", st), options_of(origin), "origin", info, t0,
                            street=(origin.get("place") or {}).get("place_id") if origin.get("reason") == "long_street" else None), None, info
        p = origin["place"]
        if okind == "self":
            changed = st.point != {"lon": p["lon"], "lat": p["lat"]}
            st.point = {"lon": p["lon"], "lat": p["lat"]}
            st.origin = {**p, "source": "text"}
            st.pending_location = None
            if changed:                               # results computed for the old origin are no longer valid
                st.last_radius_search = None
                st.last_call = None
                info["origin_changed"] = True
        else:
            trip_point, trip_rec = {"lon": p["lon"], "lat": p["lat"]}, p
    # ---- "where is X?"
    if target and not dest:
        if target.get("status") != "resolved":
            return _clarify(question, st, clarify_text(target, "target", st), options_of(target), "target", info, t0), None, info
        p = target["place"]
        tr = TurnResult(question=question, answer=locate_answer(p), mode="deterministic (location resolution; NOT an LLM)",
                        intent="locate_place", tool_calls=[call])
        if p.get("fac_id"):
            st.last_facility = {"fac_id": p["fac_id"], "name": place_label(p), "category": p.get("category")}
            st.last_by_category = {**(st.last_by_category or {}), p.get("category"): st.last_facility}
        return _finish(tr, info, t0), None, info
    # ---- destination
    if dest:
        if dest.get("status") != "resolved":
            return _clarify(question, st, clarify_text(dest, "destination", st), options_of(dest), "destination", info, t0), None, info
        p = dest["place"]
        start = trip_point or st.point
        start_rec = trip_rec or getattr(st, "origin", None)
        if R.get("wants_nearest") and not R.get("wants_route") and okind is None:
            # "أقرب صيدلية لمستشفى رفيديا" = nearest pharmacy NEAR the hospital: the named place is the starting point
            trip_point, trip_rec = {"lon": p["lon"], "lat": p["lat"]}, p
            return None, R.get("residual") or question, {**info, "trip_point": trip_point, "trip_rec": trip_rec}
        if not p.get("fac_id"):
            tr = TurnResult(question=question, answer=locate_answer(p) + "\n\n⚠️ حساب مسار المشي متاح حالياً إلى المرافق الصحية "
                            "(مستشفيات، رعاية أولية، صيدليات) فقط؛ هذا المكان معروض على الخريطة.",
                            mode="deterministic (location resolution; NOT an LLM)", intent="locate_place", tool_calls=[call])
            return _finish(tr, info, t0), None, info
        if not start:
            st.pending_location = {"question": question, "role": "origin", "options": [], "street": None}
            return _clarify(question, st, f"❓ إلى **{place_label(p)}** من أين؟ اكتب موقعك (مثل «أنا عند دوار التعاون») "
                            "أو انقر على الخريطة أو استخدم «استخدم موقعي»، ثم أعد السؤال.", [], "origin", info, t0), None, info
        return _route(agent, question, st, start, start_rec, p["fac_id"], info, t0, step, intent="route_named",
                      trip=bool(trip_point), dest_label=place_label(p)), None, info
    # ---- origin only (+ the rest of the question for the planner)
    residual = (R.get("residual") or "").strip(" ؟?.،,")
    if trip_point:
        return None, R.get("residual") or question, {**info, "trip_point": trip_point, "trip_rec": trip_rec}
    if not [w for w in re.findall(r"[^\W\d_]{2,}", norm(residual)) if w not in FILLERS]:
        p = origin["place"]
        tr = TurnResult(question=question, answer=origin_line(p) + ("\n\n" + "تم تحديثه على الخريطة. اسأل الآن مثلاً: «وين أقرب مستشفى؟» "
                        "أو «شو في صيدليات قريبة مني؟»."), mode="deterministic (location resolution; NOT an LLM)",
                        intent="origin_set", tool_calls=[call])
        return _finish(tr, info, t0), None, info
    return None, R.get("residual") or question, info


FILLERS = {"هلا", "هلق", "هلاء", "هسا", "هسه", "طيب", "الان", "حاليا", "يعني", "اوكي", "ok", "now", "so", "well", "اه", "نعم", "لا"}
NEW_STATEMENT = {"انا", "احنا", "نحن", "موقعي", "مكاني", "i", "im", "i'm", "we", "من", "بين", "from", "between"}


def _is_reply(q: str) -> bool:
    t = re.findall(r"[^\W_]+", norm(q))
    return 0 < len(t) <= REPLY_MAX_TOKENS and not any(w in t for w in ("كيف", "وين", "قديش", "شو", "كم", "اقرب", "where", "how")) \
        and not any(w in t for w in NEW_STATEMENT)


def _finish(tr, info, t0):
    tr.location_seconds = info.get("location_seconds", 0.0)
    tr.gis_seconds = round(tr.gis_seconds, 3)
    tr.total_seconds = round(time.perf_counter() - t0, 3)
    tr.result_seconds = tr.result_seconds or tr.total_seconds
    tr.extra.setdefault("location", {}).update({k: v for k, v in info.items() if k not in ("call",)})
    return tr


def _clarify(question, st, text, options, role, info, t0, street=None):
    from agent import TurnResult
    if role in ("origin", "destination", "target"):
        st.pending_location = {"question": question, "role": role, "options": options, "street": street}
    tr = TurnResult(question=question, answer=text, mode="deterministic (location resolution; NOT an LLM)",
                    intent="location_clarify", tool_calls=[info["call"]] if info.get("call") else [])
    tr.extra["options"] = options
    tr.extra["pending_role"] = role
    return _finish(tr, info, t0)


def _route(agent, question, st, start, start_rec, fac_id, info, t0, step, intent, trip=False, dest_label=None):
    from agent import TurnResult, remember
    args = {"point": start, "facility": fac_id, "method": "walk_terrain", "network_version": st.network_version,
            "speed_m_s": float(st.speed_m_s or 1.35)}
    if start_rec:
        args["origin_label"] = place_label(start_rec)
    step("tool", "route_to_facility")
    t2 = time.perf_counter()
    res = agent.bridge.call("route_to_facility", args)
    sec = round(time.perf_counter() - t2, 3)
    rc = {"name": "route_to_facility", "model_args": None, "mcp_args": args, "status": res.get("status"), "seconds": sec,
          "structured": res, "selected_by": f"deterministic ({intent})"}
    calls = ([info["call"]] if info.get("call") else []) + [rc]
    tr = TurnResult(question=question, answer="", mode="deterministic (location resolution + GIS; NOT an LLM)", intent=intent,
                    tool_calls=calls)
    tr.gis_seconds = sec
    tr.result_seconds = round(time.perf_counter() - t0, 3)
    head = origin_line(start_rec, trip=trip) + "\n\n" if start_rec and start_rec.get("lon") is not None else ""
    tr.answer = head + P.answer_for("route_to_facility", res, args)
    if res.get("status") == "ok":
        d = res["results"]["destination"]
        st.last_facility = {"fac_id": d["fac_id"], "name": P._nm(d), "category": d.get("category")}
        st.last_by_category = {**(st.last_by_category or {}), d.get("category"): st.last_facility}
        st.last_call = {"tool": "route_to_facility", "args": {"facility": d["fac_id"]}}
    return _finish(tr, info, t0)
