"""
Live UI verification of the running Streamlit app (headless Chrome via the DevTools protocol).

Prerequisite: the app runs on http://127.0.0.1:8501 with NABLUS_UI_LOG=<log.jsonl> (the app appends one JSON line per
turn: question, mode, tool calls with the exact MCP arguments, statuses, settings echoed by the tools, map layers).
This script types questions, clicks example buttons, map, radios and the geolocation button, emulates granted / denied /
unavailable browser location, reads the map's layer control inside the map iframe, checks the turn log, and saves
screenshots at wide and narrow viewport widths.

Usage: .venv\\Scripts\\python.exe tests\\ui_check.py <ui_log.jsonl> <out_dir>
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

import websockets

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9334
URL = "http://127.0.0.1:8501/"
PT = (35.2568166, 32.2205323)
LOG, OUT = sys.argv[1], sys.argv[2]
results = []
sys.stdout.reconfigure(encoding="utf-8")


def check(name, ok, detail=""):
    results.append({"check": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (" – " + str(detail)[:300] if detail else ""), flush=True)


def log_entries():
    if not os.path.exists(LOG):
        return []
    return [json.loads(x) for x in open(LOG, encoding="utf-8") if x.strip()]


class Page:
    def __init__(self, ws, bws):
        self.ws, self.bws, self.n = ws, bws, 0

    async def cmd(self, method, _ws=None, **params):
        ws = _ws or self.ws
        self.n += 1
        mid = self.n
        await ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            m = json.loads(await ws.recv())
            if m.get("id") == mid:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})

    async def js(self, expr):
        r = await self.cmd("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    async def text(self):
        return await self.js("document.body.innerText") or ""

    async def wait(self, cond_js, timeout=120, step=1.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if await self.js(cond_js):
                    return True
            except Exception:
                pass
            await asyncio.sleep(step)
        return False

    async def idle(self, extra=1.5, timeout=300):
        """Wait until Streamlit is not running (no running indicator) and the page settled."""
        await asyncio.sleep(1.0)
        await self.wait("!document.querySelector('[data-testid=stStatusWidget]') || "
                        "!document.querySelector('[data-testid=stStatusWidget]').innerText.match(/Running|Stop|تشغيل/)", timeout)
        await asyncio.sleep(extra)

    async def open(self, url=URL, width=1680, height=1250):
        await self.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 700)
        await self.cmd("Page.navigate", url=url)
        await self.wait("document.body.innerText.includes('المحادثة')", 240)
        await self.idle(4)

    async def turn(self, action, timeout=400):
        """Run an action that should produce exactly one new logged turn; return that turn."""
        n0 = len([e for e in log_entries() if e["kind"] == "turn"])
        await action()
        t0 = time.time()
        while time.time() - t0 < timeout:
            turns = [e for e in log_entries() if e["kind"] == "turn"]
            if len(turns) > n0:
                await self.idle(3)
                return turns[-1]
            await asyncio.sleep(1)
        return None

    async def ask(self, q):
        async def act():
            await self.js("document.querySelector('[data-testid=stChatInputTextArea]').focus()")
            await self.cmd("Input.insertText", text=q)
            await asyncio.sleep(0.4)
            for t in ("keyDown", "keyUp"):
                await self.cmd("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13,
                               nativeVirtualKeyCode=13)
        return await self.turn(act)

    async def click_text(self, txt, sel="button"):
        ok = await self.js(f"""(() => {{ const els=[...document.querySelectorAll({json.dumps(sel)})];
            const e=els.find(x => x.innerText.trim()==={json.dumps(txt)}) || els.find(x => x.innerText.includes({json.dumps(txt)}));
            if(!e) return false; e.scrollIntoView({{block:'center'}}); e.click(); return true; }})()""")
        return ok

    async def click_button_turn(self, txt):
        async def act():
            assert await self.click_text(txt), txt
        return await self.turn(act)

    async def set_text_input(self, label, value):
        """Type into a Streamlit text_input identified by its label (React-safe: focus + select + insertText)."""
        ok = await self.js(f"""(() => {{ const w=[...document.querySelectorAll('[data-testid=stTextInput]')]
              .find(x => x.innerText.includes({json.dumps(label)})); if(!w) return false;
              const i=w.querySelector('input'); i.scrollIntoView({{block:'center'}}); i.focus(); i.select(); return true; }})()""")
        if ok:
            await self.cmd("Input.insertText", text=value)
            for t in ("keyDown", "keyUp"):
                await self.cmd("Input.dispatchKeyEvent", type=t, key="Tab", code="Tab", windowsVirtualKeyCode=9)
            await self.idle(1.5)
        return ok

    async def map_doc_js(self, body):
        """Run JS inside the folium map iframe (st_folium component, same origin)."""
        return await self.js(f"""(() => {{ const f=[...document.querySelectorAll('iframe')].find(x => {{ try {{ return x.contentDocument
              && x.contentDocument.querySelector('.leaflet-container'); }} catch(e) {{ return false; }} }});
              if(!f) return null; const d=f.contentDocument; {body} }})()""")

    async def map_overlays(self):
        return await self.map_doc_js("return [...d.querySelectorAll('.leaflet-control-layers-overlays label')].map(l => l.innerText.trim());")

    async def map_paths(self):
        return await self.map_doc_js("return d.querySelectorAll('path.leaflet-interactive').length;")

    async def click_map(self, fx=0.55, fy=0.45):
        rect = await self.js("""(() => { const f=[...document.querySelectorAll('iframe')].find(x => { try { return x.contentDocument
              && x.contentDocument.querySelector('.leaflet-container'); } catch(e) { return false; } }); f.scrollIntoView({block:'center'});
              const r=f.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()""")
        await asyncio.sleep(1)
        rect = await self.js("""(() => { const f=[...document.querySelectorAll('iframe')].find(x => { try { return x.contentDocument
              && x.contentDocument.querySelector('.leaflet-container'); } catch(e) { return false; } });
              const r=f.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()""")
        x, y = rect[0] + rect[2] * fx, rect[1] + rect[3] * fy
        for t in ("mousePressed", "mouseReleased"):
            await self.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await self.idle(3)

    async def geo_click(self):
        ok = await self.js("""(() => { const f=[...document.querySelectorAll('iframe')].find(x => (x.src||'').includes('geolocate'));
              if(!f) return 'no-iframe'; f.scrollIntoView({block:'center'});
              const b=f.contentDocument && f.contentDocument.getElementById('geo'); if(!b) return 'no-button'; b.click(); return f.allow || 'no-allow'; })()""")
        await asyncio.sleep(3)
        await self.idle(3)
        return ok

    async def set_geo(self, mode):
        origin = URL.rstrip("/")
        setting = "denied" if mode == "denied" else "granted"
        await self.cmd("Browser.setPermission", _ws=self.bws, permission={"name": "geolocation"}, setting=setting, origin=origin)
        if mode == "granted":
            await self.cmd("Emulation.setGeolocationOverride", latitude=PT[1], longitude=PT[0], accuracy=25)
        elif mode == "unavailable":
            await self.cmd("Emulation.setGeolocationOverride")          # no position -> POSITION_UNAVAILABLE

    async def shot(self, name, width=1680, height=1250, scroll=None):
        """Viewport screenshot at a normal window size (no viewport stretching, which distorts Streamlit's sidebar).
        scroll: 'map' (map into view), 'chat' (latest answer into view) or None."""
        await self.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 700)
        await asyncio.sleep(2)
        if scroll == "map":
            await self.js("(() => { const f=[...document.querySelectorAll('iframe')].find(x => { try { return x.contentDocument && "
                          "x.contentDocument.querySelector('.leaflet-container'); } catch(e) { return false; } }); f && f.scrollIntoView({block:'start'}); })()")
        elif scroll == "chat":
            await self.js("(() => { const m=document.querySelectorAll('[data-testid=stChatMessage]'); m.length && m[0].scrollIntoView({block:'start'}); })()")
        await asyncio.sleep(3)
        s = await self.cmd("Page.captureScreenshot", format="png")
        path = os.path.join(OUT, name)
        open(path, "wb").write(base64.b64decode(s["data"]))
        print("screenshot", path, flush=True)


def first_call(t):
    return (t or {}).get("calls", [{}])[0] if (t or {}).get("calls") else {}


async def main():
    os.makedirs(OUT, exist_ok=True)
    proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}",
                             "--user-data-dir=" + os.path.join(os.environ["LOCALAPPDATA"], "nablus_chrome_ui"),
                             "--window-size=1680,1250", "--hide-scrollbars", "--lang=ar", "--no-first-run", "about:blank"])
    try:
        for _ in range(60):
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json").read())
                ver = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version").read())
                ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
                break
            except Exception:
                time.sleep(0.5)
        async with websockets.connect(ws_url, max_size=2 ** 28) as ws, websockets.connect(ver["webSocketDebuggerUrl"], max_size=2 ** 26) as bws:
            pg = Page(ws, bws)
            await pg.cmd("Page.enable")
            await pg.open()
            txt = await pg.text()
            check("app loads with KPI settings label", "بطاقتا التغطية تُحسبان بإعدادات" in txt and "1.35 م/ث" in txt)
            # ---------------------------------------------------------------- scope: 3 facility types, no documents
            banned = ["وزارة الصحة", "الأسرّة", "التقرير", "وثائق", "طبيب أسنان", "ما عدد سكان مخيم بلاطة عام 2020؟"]
            check("no document / population / dentist items in the interface", not [w for w in banned if w in txt],
                  [w for w in banned if w in txt])
            ov0 = await pg.map_overlays() or []
            legend0 = await pg.map_doc_js("return d.body.innerText;") or ""
            check("map filters + legend show only hospitals, primary care, pharmacies",
                  len([o for o in ov0 if "(" in o and "PCBS" not in o]) == 3 and "أسنان" not in " ".join(ov0) and "أسنان" not in legend0, ov0)
            td0 = await pg.ask("ماذا تقول وزارة الصحة عن عدد المستشفيات والأسرّة؟")
            check("document question: scope message, no tool call (no search_documents)", td0 and td0["calls"] == []
                  and td0["intent"] == "out_of_scope", (td0 or {}).get("answer", "")[:120])

            # ---------------------------------------------------------------- map click selects a point
            await pg.click_map()
            txt = await pg.text()
            check("map click selects a point (sidebar shows coordinates)", "نقطة: لا يوجد" not in txt and "نقطة: 32." in txt)
            # ---------------------------------------------------------------- manual coordinates: invalid then valid
            await pg.click_text("إدخال الإحداثيات يدوياً", "summary")
            await asyncio.sleep(1)
            await pg.set_text_input("خط الطول", "200")
            await pg.set_text_input("دائرة العرض", "95")
            await pg.click_text("تعيين كنقطة مختارة")
            await pg.idle(2)
            txt = await pg.text()
            check("invalid manual coordinates rejected with Arabic message", "الإحداثيات غير صالحة" in txt)
            await pg.set_text_input("خط الطول", str(PT[0]))
            await pg.set_text_input("دائرة العرض", str(PT[1]))
            await pg.click_text("تعيين كنقطة مختارة")
            await pg.idle(2)
            txt = await pg.text()
            check("valid manual coordinates set the point", "32.22053" in txt and "35.25682" in txt)

            # ---------------------------------------------------------------- 1. nearest hospital + walking route on map
            t = await pg.ask("ما أقرب مستشفى إلى النقطة التي اخترتها؟")
            c = first_call(t)
            ov = await pg.map_overlays()
            check("nearest hospital: tool + St Luke's", c.get("name") == "nearest_facility" and c.get("first") == "saint Luke's hospital",
                  {"mcp_args": c.get("mcp_args"), "first": c.get("first"), "timing": (t or {}).get("timing")})
            check("nearest hospital: route layer on the map with fastest-terrain label",
                  any("أسرع مسار مشي مع الانحدار" in o for o in (ov or [])) and (await pg.map_paths() or 0) >= 2, ov)
            txt = await pg.text()
            check("route legend states fastest terrain route + assumed connection",
                  "أسرع مسار مشي منمذج مع الانحدار" in (await pg.map_doc_js("return d.body.innerText;") or "") or
                  "أسرع مسار مشي منمذج مع الانحدار" in txt)
            await pg.shot("ui_01_nearest_hospital_route.png", scroll="map")

            # ---------------------------------------------------------------- 2. pharmacies 500 m (typed) -> 800 m (button)
            t1 = await pg.ask("كم صيدلية ضمن 500 متر من هذا الموقع؟")
            t2 = await pg.click_button_turn("غيّرها لـ800 متر")
            c1, c2 = first_call(t1), first_call(t2)
            same = {k: v for k, v in c1.get("mcp_args", {}).items() if k != "radius_m"} == {k: v for k, v in c2.get("mcp_args", {}).items() if k != "radius_m"}
            check("typed 500 m: find_facilities radius 500 -> 14", c1.get("name") == "find_facilities" and c1["mcp_args"].get("radius_m") == 500
                  and c1.get("count_total") == 14, c1.get("mcp_args"))
            check("button 'غيّرها لـ800 متر': same args, radius 800 -> 22", c2.get("name") == "find_facilities" and same
                  and c2["mcp_args"].get("radius_m") == 800 and c2.get("count_total") == 22, c2.get("mcp_args"))
            txt = await pg.text()
            check("answer shows count 22 and straight-line method", "22" in t2["answer"] and "خط مستقيم" in txt)
            # button 500 -> typed 800
            t3 = await pg.click_button_turn("كم صيدلية تقع ضمن 500 متر من هذا الموقع؟")
            t4 = await pg.ask("غيّرها لـ800 متر")
            check("button 500 -> typed follow-up 800 (14 -> 22)", first_call(t3).get("count_total") == 14 and first_call(t4).get("count_total") == 22
                  and first_call(t4)["mcp_args"].get("radius_m") == 800, [first_call(t3).get("mcp_args"), first_call(t4).get("mcp_args")])
            await pg.shot("ui_02_followup_800m.png", scroll="chat")

            # ---------------------------------------------------------------- 3. coverage + ranking, then change network & speed
            sa1 = await pg.ask("ما نسبة السكان ضمن 15 دقيقة من مستشفى؟")
            rk1 = await pg.ask("رتّب التجمعات حسب نسبة السكان ضمن 15 دقيقة من مستشفى")
            await pg.click_text("الشبكة الصارمة (Strict)", "label")
            await pg.idle(2)
            await pg.click_text("0.94 م/ث (بطيئة)", "label")
            await pg.idle(6)
            txt = await pg.text()
            check("KPI cards follow settings and are labelled", "الشبكة الصارمة (Strict) · 0.94 م/ث" in txt)
            sa2 = await pg.ask("ما نسبة السكان ضمن 15 دقيقة من مستشفى؟")
            rk2 = await pg.ask("رتّب التجمعات حسب نسبة السكان ضمن 15 دقيقة من مستشفى")
            for lab, t, nv, sp in (("service_area inclusive/1.35", sa1, "inclusive", 1.35), ("summarize_by inclusive/1.35", rk1, "inclusive", 1.35),
                                   ("service_area strict/0.94", sa2, "strict", 0.94), ("summarize_by strict/0.94", rk2, "strict", 0.94)):
                c = first_call(t)
                u = c.get("used") or {}
                check(f"settings reach GIS: {lab}", c.get("mcp_args", {}).get("network_version") == nv and c["mcp_args"].get("speed_m_s") == sp
                      and u.get("network") == nv and u.get("speed_m_s") == sp, {"sent": c.get("mcp_args"), "used": u})
            check("service area value changes with settings (31.34% -> lower)",
                  first_call(sa1).get("population_covered_pct") == 31.34 and first_call(sa2).get("population_covered_pct") < 31.34,
                  [first_call(sa1).get("population_covered_pct"), first_call(sa2).get("population_covered_pct")])
            txt = await pg.text()
            check("settings line shown under result", "الشبكة الصارمة (Strict)" in txt and "سرعة المشي: 0.94 م/ث" in txt)
            await pg.shot("ui_03_ranking_strict_094.png", scroll="chat")
            await pg.click_text("الشبكة الشاملة (Inclusive)", "label")
            await pg.idle(2)
            await pg.click_text("1.35 م/ث (افتراضي)", "label")
            await pg.idle(6)

            # ---------------------------------------------------------------- 4. two-layer comparison, then a turn without map output
            tc = await pg.ask("قارن بين الشبكة الصارمة والشاملة لمنطقة خدمة 15 دقيقة من مستشفى")
            ov = await pg.map_overlays() or []
            res_ov = [o for o in ov if o.startswith("📊")]
            check("comparison: two labelled, toggleable map layers", len(tc.get("layers", [])) == 2 and len(res_ov) == 2
                  and any("الصارمة" in o for o in res_ov) and any("الشاملة" in o for o in res_ov), res_ov)
            await pg.shot("ui_04_compare_two_layers.png", scroll="map")
            tn = await pg.ask("أي التجمعات لديها أقل عدد من الصيدليات لكل 10,000 نسمة؟")
            ov2 = await pg.map_overlays() or []
            txt = await pg.text()
            check("no-map turn clears analytical layers, keeps selection", tn.get("layers") == [] and not [o for o in ov2 if o.startswith("📊")]
                  and "نقطة: 32.22053" in txt, ov2)
            # LLM path (document/PCBS question goes to Qwen3) also without map output
            tl = await pg.ask("ما عدد سكان مخيم بلاطة عام 2020؟")
            check("LLM path answers PCBS question (no map layer)", tl and tl["mode"] == "llm" and tl["layers"] == []
                  and first_call(tl).get("name") == "pcbs_indicator" and "15" in tl["answer"],
                  {"mode": (tl or {}).get("mode"), "timing": (tl or {}).get("timing"), "answer": (tl or {}).get("answer", "")[:120]})

            # ---------------------------------------------------------------- 5. missing point, invalid coordinates (chat)
            await pg.click_text("مسح التحديد")
            await pg.idle(3)
            tm = await pg.ask("ما أقرب صيدلية؟")
            check("missing point: clarification, no tool call", tm and tm["calls"] == [] and "الخريطة" in tm["answer"], (tm or {}).get("answer"))
            ti = await pg.ask("ما أقرب مستشفى إلى 35.9, 95.2؟")
            check("invalid coordinates in chat: rejected before any tool", ti and ti["calls"] == [] and "غير صالحة" in ti["answer"])

            # ---------------------------------------------------------------- 6. browser location: denied, unavailable, granted
            await pg.set_geo("denied")
            allow = await pg.geo_click()
            txt = await pg.text()
            check("geolocation iframe allows geolocation", "geolocation" in str(allow), allow)
            check("location denied -> Arabic message + manual option", "رُفض إذن الوصول إلى الموقع" in txt and "النقر على الخريطة" in txt)
            await pg.shot("ui_05_location_denied.png")
            await pg.set_geo("unavailable")
            await pg.geo_click()
            txt = await pg.text()
            check("location unavailable -> Arabic message", "تعذّر تحديد موقعك حالياً" in txt or "انتهت مهلة تحديد الموقع" in txt)
            await pg.set_geo("granted")
            await pg.geo_click()
            txt = await pg.text()
            check("location granted -> point set from browser", "تم تحديد موقعك" in txt and "32.22053" in txt)

            # ---------------------------------------------------------------- 7. direct controls + rule-based fallback with km
            await pg.click_text("تحليل مباشر", "summary")
            await asyncio.sleep(1.5)
            td = await pg.click_button_turn("▶️ تشغيل التحليل")
            cd = first_call(td)
            check("direct control runs the same MCP tool", td and td["intent"] == "direct_count" and cd.get("name") == "find_facilities"
                  and cd["mcp_args"].get("radius_m") == 500, cd.get("mcp_args"))
            await pg.click_text("وضع احتياطي بالقواعد (ليس ذكاءً اصطناعياً)", "label")
            await pg.idle(2)
            tf = await pg.ask("كم صيدلية ضمن 1 كم من هذا الموقع؟")
            check("fallback mode: labelled, km parsed to 1000 m", tf and tf["mode"].startswith("fallback") and first_call(tf)["mcp_args"].get("radius_m") == 1000
                  and "ليس نموذج لغة" in tf["answer"], first_call(tf).get("mcp_args"))
            await pg.shot("ui_06_fallback_km.png", scroll="chat")

            # ---------------------------------------------------------------- 8. narrow viewport layout
            for w in (900, 420):
                await pg.cmd("Emulation.setDeviceMetricsOverride", width=w, height=1250, deviceScaleFactor=1, mobile=w < 700)
                await asyncio.sleep(3)
                over = await pg.js("(() => document.documentElement.scrollWidth > window.innerWidth + 2)()")
                check(f"no horizontal overflow at {w}px", not over)
                await pg.shot(f"ui_07_width_{w}.png", width=w, height=1250 if w > 700 else 900)
                await pg.shot(f"ui_07_width_{w}_chat.png", width=w, height=1250 if w > 700 else 900, scroll="chat")
    finally:
        proc.terminate()
    json.dump(results, open(os.path.join(OUT, "ui_check_results.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{sum(r['pass'] for r in results)}/{len(results)} UI checks passed")


asyncio.run(main())
