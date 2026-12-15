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
LOG, OUT = (sys.argv + ["tests/results/ui/ui_turns.jsonl", "tests/results/ui"])[1:3]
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
            ok = await self.click_text(txt)
            if not ok:                              # example groups may be collapsed after a rerun: open them and retry
                for grp in ("الأسئلة الأساسية", "مقارنات", "مسارات وسيناريوهات", "السكان والتجمعات"):
                    if not await self.js(f"[...document.querySelectorAll('button')].some(b => b.innerText.includes({json.dumps(txt)}))"):
                        await self.click_text(grp, "summary")
                        await asyncio.sleep(1)
                ok = await self.click_text(txt)
            assert ok, txt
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

    async def set_point_manual(self, lon, lat, tries=3):
        """Set the selected point through the sidebar's manual-coordinate inputs; verified in the sidebar text."""
        for _ in range(tries):
            vis = await self.js("""(() => { const w=[...document.querySelectorAll('[data-testid=stTextInput]')].find(x => x.innerText.includes('خط الطول'));
                  return !!(w && w.offsetParent); })()""")
            if not vis:
                await self.click_text("إدخال الإحداثيات يدوياً", "summary")
                await asyncio.sleep(1.5)
            await self.set_text_input("خط الطول", str(lon))
            await self.set_text_input("دائرة العرض", str(lat))
            await self.click_text("تعيين كنقطة مختارة")
            await self.idle(2.5)
            if f"نقطة: {lat:.5f}" in await self.text():
                return True
        return False

    async def map_rect(self):
        return await self.js("""(() => { const f=[...document.querySelectorAll('iframe')].find(x => { try { return x.contentDocument
              && x.contentDocument.querySelector('.leaflet-container'); } catch(e) { return false; } });
              const r=f.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()""")

    async def leaflet(self, body):
        """Run JS with `M` = the folium Leaflet map object inside the map iframe."""
        return await self.map_doc_js("const w=d.defaultView; const M=w[Object.keys(w).find(k => k.startsWith('map_') && w[k] && w[k]._container)];"
                                     " if(!M) return null; " + body)

    async def lonlat_to_page(self, lon, lat):
        await self.js("(() => { const f=[...document.querySelectorAll('iframe')].find(x => { try { return x.contentDocument && "
                      "x.contentDocument.querySelector('.leaflet-container'); } catch(e) { return false; } }); f.scrollIntoView({block:'center'}); })()")
        await asyncio.sleep(0.8)
        p = await self.leaflet(f"const p=M.latLngToContainerPoint([{lat}, {lon}]); return [p.x, p.y];")
        r = await self.map_rect()
        return r[0] + p[0], r[1] + p[1]

    async def mouse_click(self, x, y):
        await self.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        for t in ("mousePressed", "mouseReleased"):
            await self.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(0.35)

    async def click_lonlat(self, lon, lat, zoom=None):
        if zoom:
            await self.leaflet(f"M.setView([{lat}, {lon}], {zoom}, {{animate:false}}); return true;")
            await asyncio.sleep(1.5)
        x, y = await self.lonlat_to_page(lon, lat)
        await self.mouse_click(x, y)
        await self.idle(3)

    async def draw_polygon(self, ring, zoom=15):
        """Draw a polygon with the real Leaflet.draw toolbar: polygon tool, vertex clicks, 'Finish'."""
        clon = sum(p[0] for p in ring) / len(ring)
        clat = sum(p[1] for p in ring) / len(ring)
        await self.leaflet(f"M.setView([{clat}, {clon}], {zoom}, {{animate:false}}); return true;")
        await asyncio.sleep(1.5)
        ok = await self.map_doc_js("const a=d.querySelector('.leaflet-draw-draw-polygon'); if(!a) return false; a.click(); return true;")
        await asyncio.sleep(0.8)
        for lon, lat in ring:
            x, y = await self.lonlat_to_page(lon, lat)
            await self.mouse_click(x, y)
        fin = await self.map_doc_js("const a=[...d.querySelectorAll('.leaflet-draw-actions a')].find(x => /Finish|إنهاء/.test(x.title + x.innerText));"
                                    " if(!a) return false; a.click(); return true;")
        await self.idle(4)
        return ok and fin

    async def overlay_paths(self):
        """Visible vector paths per result overlay ('📊 ...'): {label: n_paths}."""
        return await self.leaflet("""const out={};
            const k=Object.keys(w).find(k => k.startsWith('layer_control') && w[k] && w[k].overlays);
            if(!k) return null; const ov=w[k].overlays;
            Object.keys(ov).filter(nm => nm.trim().startsWith('📊')).forEach(nm => { let n=0; const L=ov[nm];
              const walk = g => { if(g._path) { if(M.hasLayer(g)) n++; } else if(g.eachLayer) g.eachLayer(walk); }; walk(L);
              out[nm.trim()] = M.hasLayer(L) ? n : 0; }); return out;""")

    async def toggle_overlay(self, prefix):
        return await self.map_doc_js(f"""const lab=[...d.querySelectorAll('.leaflet-control-layers-overlays label')].find(l => l.innerText.trim().startsWith({json.dumps(prefix)}));
            if(!lab) return false; lab.querySelector('input').click(); return true;""")

    async def count_paths_stroke(self, stroke):
        return await self.map_doc_js(f"return d.querySelectorAll('path.leaflet-interactive[stroke=\"{stroke}\"]').length;")

    async def select_option(self, label, option_contains):
        r = await self.js(f"""(() => {{ const w=[...document.querySelectorAll('[data-testid=stSelectbox]')].find(x => x.innerText.includes({json.dumps(label)}));
              if(!w) return null; w.scrollIntoView({{block:'center'}}); const i=w.querySelector('input') || w;
              const b=i.getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; }})()""")
        if not r:
            return False
        await asyncio.sleep(0.8)
        await self.mouse_click(r[0] + r[2] / 2, r[1] + r[3] / 2)
        await asyncio.sleep(1.2)
        ok2 = await self.js(f"""(() => {{ const o=[...document.querySelectorAll('li[role=option], [role=option]')].find(x => x.innerText.includes({json.dumps(option_contains)}));
              if(!o) return false; o.click(); return true; }})()""")
        await self.idle(4)
        return ok2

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
            t2 = await pg.ask("غيّرها لـ800 متر")
            c1, c2 = first_call(t1), first_call(t2)
            same = {k: v for k, v in c1.get("mcp_args", {}).items() if k != "radius_m"} == {k: v for k, v in c2.get("mcp_args", {}).items() if k != "radius_m"}
            check("typed 500 m: find_facilities radius 500 -> 14", c1.get("name") == "find_facilities" and c1["mcp_args"].get("radius_m") == 500
                  and c1.get("count_total") == 14, c1.get("mcp_args"))
            check("typed 'غيّرها لـ800 متر' (straight line): same args, radius 800 -> 22", c2.get("name") == "find_facilities" and same
                  and c2["mcp_args"].get("radius_m") == 800 and c2.get("count_total") == 22, c2.get("mcp_args"))
            txt = await pg.text()
            check("answer shows count 22 and straight-line method", "22" in t2["answer"] and "خط مستقيم" in txt)
            await pg.shot("ui_02_followup_800m.png", scroll="chat")
            # ---------------------------------------------------------------- 2b. WALKING-NETWORK 500 -> 800 via the example buttons
            w1 = await pg.click_button_turn("كم صيدلية ضمن 500 متر عبر طرق المشي؟")
            w2 = await pg.click_button_turn("غيّر نطاق البحث إلى 800 متر")
            a1, a2 = first_call(w1).get("mcp_args", {}), first_call(w2).get("mcp_args", {})
            check("example 500 m walking network: find_facilities network_distance 500",
                  first_call(w1).get("name") == "find_facilities" and a1.get("distance_method") == "network_distance" and a1.get("radius_m") == 500,
                  {"args": a1, "count": first_call(w1).get("count_total")})
            unchanged = {k: v for k, v in a1.items() if k != "radius_m"} == {k: v for k, v in a2.items() if k != "radius_m"}
            check("example 800 m follow-up: origin, type, network, method unchanged; only radius 800", unchanged and a2.get("radius_m") == 800, a2)
            ids1, ids2 = set(first_call(w1).get("fac_ids") or []), set(first_call(w2).get("fac_ids") or [])
            check("follow-up lists exactly the newly included pharmacies (by facility id)",
                  set(w2.get("added") or []) == ids2 - ids1 and len(w2.get("added") or []) > 0 and ids1 <= ids2,
                  {"before": len(ids1), "after": len(ids2), "added": w2.get("added")})
            txt = await pg.text()
            check("answer + table show the added pharmacies (🆕)", "أُضيفت" in w2["answer"] and "🆕" in txt)
            await pg.shot("ui_08_walking_500_800.png", scroll="chat")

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

            # ---------------------------------------------------------------- 9. new core questions + features (Parts A-C)
            await pg.click_text("نموذج اللغة (Qwen3)", "label")
            await pg.idle(2)
            await pg.click_text("مسح التحديد")
            await pg.idle(3)
            await pg.click_text("تحليل مباشر", "summary")       # collapse the direct-analysis panel again
            await asyncio.sleep(1)
            tq = await pg.click_button_turn("ما أقرب مستشفى من النقطة اللي حددتها؟")
            check("example needing a point asks for it when missing (no tool call)", tq and tq["calls"] == [] and "لم يتم تحديد موقع" in tq["answer"])
            check("point set again through manual coordinates", await pg.set_point_manual(PT[0], PT[1]))
            # polygon drawn with the real Leaflet.draw toolbar
            ring = [(35.2500, 32.2160), (35.2650, 32.2160), (35.2650, 32.2250), (35.2500, 32.2250)]
            await pg.click_text("⬠ رسم مضلع", "label")             # draw mode: vertex clicks do not move the selected point
            await pg.idle(2)
            drew = await pg.draw_polygon(ring)
            await pg.click_text("📍 اختيار نقطة (موقع الانطلاق)", "label")
            await pg.idle(2)
            txt = await pg.text()
            check("polygon drawn in the UI with the draw tool (sidebar: مرسوم), point kept", drew and "مضلع: مرسوم" in txt
                  and "نقطة: 32.22053" in txt, drew)
            for grp in ("مقارنات", "مسارات وسيناريوهات"):                 # open the example groups
                await pg.click_text(grp, "summary")
                await asyncio.sleep(1)
            examples = [("ما أقرب مستشفى من النقطة اللي حددتها؟", "nearest", "nearest_facility"),
                        ("اعرض أقرب ثلاث عيادات", "nearest", "nearest_facility"),
                        ("كم مستشفى وعيادة وصيدلية داخل المنطقة اللي رسمتها؟", "count_area", "find_facilities"),
                        ("من أي أجزاء شبكة الطرق", "service_area", "service_area"),
                        ("هل أقرب مستشفى بالمسافة الجوية", "straight_vs_network", "compare_straight_network"),
                        ("إذا ما في طريق مشي متصل", "nearest_connected", "compare_straight_network"),
                        ("إذا مشيت بسرعة أبطأ", "compare_speed", "nearest_facility"),
                        ("لنفس المستشفى، قارن أقصر طريق", "compare_routes", "compare_routes"),
                        ("من موقعي، أي عيادات وصيدليات", "reachable", "reachable_facilities"),
                        ("هل بتغيّر أقرب مستشفى إذا استخدمت Strict", "compare_nearest_networks", "nearest_facility")]
            got = {}
            for ex, intent, tool in examples:
                t = await pg.click_button_turn(ex)
                got[intent if intent not in got else intent + "2"] = t
                c = first_call(t)
                check(f"example «{ex[:28]}…» -> {tool} ok", t and t["intent"] == intent and c.get("name") == tool and c.get("status") == "ok",
                      {"intent": (t or {}).get("intent"), "calls": [(x.get("name"), x.get("status")) for x in (t or {}).get("calls", [])],
                       "timing": (t or {}).get("timing")})
            # polygon counts vs the structured tool output + markers on the map
            tpo = got["count_area"]
            cpo = first_call(tpo)
            import sys as _s
            _s.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from mcp_server import service as _S
            ref = _S.find_facilities(categories=["hospital", "primary_care", "pharmacy"], polygon=tpo.get("polygon_geom"))["results"]
            check("drawn-polygon counts equal the GIS result for the drawn geometry", cpo.get("count_by_category") == ref["count_by_category"]
                  and cpo.get("count_total") == ref["count_total"] > 0, {"ui": cpo.get("count_by_category"), "gis": ref["count_by_category"]})
            # markers: re-run the polygon question so its layer is on the map now
            tpo2 = await pg.click_button_turn("كم مستشفى وعيادة وصيدلية داخل المنطقة اللي رسمتها؟")
            nmk = await pg.count_paths_stroke("#1d2b3a")
            check("map markers of the polygon result match the count", nmk == first_call(tpo2).get("count_total"), {"markers": nmk, "count": first_call(tpo2).get("count_total")})
            await pg.shot("ui_09_polygon_counts.png", scroll="map")
            # comparison layers toggle independently (Strict vs Inclusive nearest hospital)
            tcmp = await pg.click_button_turn("هل بتغيّر أقرب مستشفى إذا استخدمت Strict")
            p0 = await pg.overlay_paths() or {}
            labs = list(p0)
            ok_t = len(labs) == 2 and all(v > 0 for v in p0.values())
            if ok_t:
                await pg.toggle_overlay(labs[0]); await asyncio.sleep(1)
                p1 = await pg.overlay_paths()
                await pg.toggle_overlay(labs[0]); await pg.toggle_overlay(labs[1]); await asyncio.sleep(1)
                p2 = await pg.overlay_paths()
                await pg.toggle_overlay(labs[1]); await asyncio.sleep(1)
                p3 = await pg.overlay_paths()
                ok_t = p1[labs[0]] == 0 and p1[labs[1]] == p0[labs[1]] and p2[labs[1]] == 0 and p2[labs[0]] == p0[labs[0]] and p3 == p0
            check("each comparison layer toggles independently (layer control)", ok_t, {"all_on": p0, "labels": labs})
            await pg.shot("ui_10_compare_networks_layers.png", scroll="map")
            # no-map question clears result layers, keeps point + polygon
            tnm = await pg.ask("أي التجمعات لديها أقل عدد من الصيدليات لكل 10,000 نسمة؟")
            ovn = await pg.map_overlays() or []
            txt = await pg.text()
            check("after a 2-layer comparison, a no-map answer clears result layers; point and polygon remain",
                  tnm.get("layers") == [] and not [o for o in ovn if o.startswith("📊")] and "المضلع المرسوم" in " ".join(ovn)
                  and "نقطة: 32.22053" in txt and "مضلع: مرسوم" in txt, ovn)
            # reachable: settings reach the tool + route selection
            await pg.click_text("الشبكة الصارمة (Strict)", "label")
            await pg.idle(2)
            await pg.click_text("0.94 م/ث (بطيئة)", "label")
            await pg.idle(6)
            tr_ = await pg.click_button_turn("من موقعي، أي عيادات وصيدليات")
            cr = first_call(tr_)
            check("network + speed reach reachable_facilities (strict, 0.94)", cr.get("mcp_args", {}).get("network_version") == "strict"
                  and cr["mcp_args"].get("speed_m_s") == 0.94 and (cr.get("used") or {}).get("network") == "strict"
                  and (cr.get("used") or {}).get("speed_m_s") == 0.94, {"sent": cr.get("mcp_args"), "used": cr.get("used")})
            check("slower speed + Strict give fewer reachable facilities than defaults",
                  0 < cr.get("count_total", 0) < first_call(got["reachable"]).get("count_total", 0),
                  [cr.get("count_total"), first_call(got["reachable"]).get("count_total")])
            pick_ok = await pg.select_option("اعرض مسار مرفق محدد", "3.")
            picks = [e for e in log_entries() if e["kind"] == "route_pick"]
            check("selecting a facility draws only its route", pick_ok and picks and len(picks[-1].get("routes_drawn") or []) == 1
                  and picks[-1].get("count_total") == cr.get("count_total"), picks[-1] if picks else None)
            await pg.shot("ui_11_reachable_pick.png", scroll="map")
            await pg.click_text("الشبكة الشاملة (Inclusive)", "label")
            await pg.idle(2)
            await pg.click_text("1.35 م/ث (افتراضي)", "label")
            await pg.idle(6)
            # closure: missing segment -> ask; choose the segment on the map; simulate; toggle 3 layers
            tcl0 = await pg.click_button_turn("إذا افترضنا إن هالمقطع من الطريق مغلق")
            check("closure without a selected segment asks for it", tcl0 and tcl0["calls"] == [] and "مقطع" in tcl0["answer"])
            await pg.click_text("🚧 اختيار مقطع طريق مغلق (افتراضي)", "label")
            await pg.idle(2)
            await pg.click_lonlat(35.2569333, 32.2212176, zoom=18)
            segs = [e for e in log_entries() if e["kind"] == "segment"]
            check("map click in segment mode selects the road segment", segs and segs[-1].get("edge_uid") == "inclusive:37164466:37164466:52..37164466:54",
                  segs[-1] if segs else None)
            txt = await pg.text()
            check("point unchanged while selecting a segment", "نقطة: 32.22053" in txt)
            await pg.click_text("📍 اختيار نقطة (موقع الانطلاق)", "label")
            await pg.idle(2)
            tcl = await pg.click_button_turn("إذا افترضنا إن هالمقطع من الطريق مغلق")
            ccl = first_call(tcl)
            check("closure: rerouted to the same hospital, +0.9 min, labelled hypothetical", ccl.get("name") == "closure_reroute"
                  and ccl.get("scenario_status") == "rerouted" and abs((ccl.get("change") or {}).get("walk_terrain_min", 0) - 0.9) < 0.03
                  and "افتراضي" in tcl["answer"], {"change": ccl.get("change"), "layers": tcl.get("layers")})
            pc = await pg.overlay_paths() or {}
            ok_c = len(pc) == 3 and all(v > 0 for v in pc.values())
            if ok_c:
                for lab in pc:
                    await pg.toggle_overlay(lab); await asyncio.sleep(0.8)
                    st_ = await pg.overlay_paths()
                    ok_c = ok_c and st_[lab] == 0 and all(st_[o] == pc[o] for o in pc if o != lab)
                    await pg.toggle_overlay(lab); await asyncio.sleep(0.8)
            check("closure layers (segment, original, alternative) toggle independently", ok_c, pc)
            await pg.shot("ui_12_closure.png", scroll="map")
            tsame = await pg.click_button_turn("ما أقرب مستشفى من النقطة اللي حددتها؟")
            check("normal route unchanged after the closure simulation (St Luke's, 406.9 m)", first_call(tsame).get("first") == "saint Luke's hospital"
                  and first_call(tsame).get("status") == "ok", first_call(tsame))

            # ---------------------------------------------------------------- 9. locations described in the chat (2026-12-15)
            await pg.click_text("مسح التحديد")
            await pg.idle(3)
            txt = await pg.text()
            check("chat hint for describing the location is shown", "يمكنك أيضاً وصف موقعك في المحادثة" in txt)
            ta = await pg.ask("أنا عند دوار عصيرة، وين أقرب مستشفى؟")
            names = [c["name"] for c in (ta or {}).get("calls", [])]
            txt = await pg.text()
            check("text origin: resolve_location then nearest_facility from the resolved point; sidebar label + marker",
                  names == ["resolve_location", "nearest_facility"] and ta["point"] == {"lon": 35.252876, "lat": 32.2312672}
                  and ta["calls"][1]["mcp_args"]["point"] == ta["point"] and "موقع الانطلاق الحالي: دوار عصيرة" in txt
                  and "من وصفك في المحادثة" in txt and (ta.get("origin") or {}).get("source") == "text",
                  {"calls": names, "point": (ta or {}).get("point"), "loc_s": (ta or {}).get("timing", {}).get("location")})
            await pg.shot("ui_13_text_origin_nearest.png", scroll="map")
            tc = await pg.ask("أنا بشارع الجامعة، كيف بروح لمستشفى النجاح؟")
            txt = await pg.text()
            check("long street: clarification with option buttons, no GIS tool, origin unchanged",
                  tc and [c["name"] for c in tc["calls"]] == ["resolve_location"] and tc["intent"] == "location_clarify"
                  and len(tc.get("options") or []) >= 3 and "اختر المكان المقصود" in txt and "📍 تقاطع شارع الجامعة" in txt
                  and tc["point"] == {"lon": 35.252876, "lat": 32.2312672}, {"options": [o["name_ar"] for o in (tc or {}).get("options", [])]})
            await pg.shot("ui_14_clarify_options.png", scroll="chat")
            to = await pg.click_button_turn("📍 جامعة النجاح الوطنية - الحرم القديم")
            txt = await pg.text()
            check("choosing an option answers the original question (route to An-Najah hospital) from the chosen place",
                  to and [c["name"] for c in to["calls"]] == ["resolve_location", "route_to_facility"]
                  and to["calls"][1]["mcp_args"]["facility"] == "N4433190689" and to["point"] == {"lon": 35.2442595, "lat": 32.2202492}
                  and "موقع الانطلاق الحالي: جامعة النجاح الوطنية - الحرم القديم" in txt
                  and any("مسار المشي إلى" in L for L in to.get("layers", [])), {"layers": (to or {}).get("layers")})
            await pg.shot("ui_15_option_route.png", scroll="map")
            tl = await pg.ask("وين مستشفى رفيديا؟")
            check("location-only question: marker layer, no routing tool, origin unchanged",
                  tl and [c["name"] for c in tl["calls"]] == ["resolve_location"] and tl["intent"] == "locate_place"
                  and any(L.startswith("📍") for L in tl.get("layers", [])) and tl["point"] == {"lon": 35.2442595, "lat": 32.2202492},
                  {"layers": (tl or {}).get("layers")})
            await pg.shot("ui_16_locate_only.png", scroll="map")
            tu = await pg.ask("أنا عند دوار الشهداء، وين أقرب صيدلية؟")
            check("unknown place: says so, keeps but does not use the old origin",
                  tu and [c["name"] for c in tu["calls"]] == ["resolve_location"] and "لم أجد" in tu["answer"]
                  and tu["point"] == {"lon": 35.2442595, "lat": 32.2202492})
            await pg.click_text("📝 حدّد موقعك بالكلام (بدون خريطة)", "summary")
            await asyncio.sleep(1.5)
            te = await pg.click_button_turn("أنا عند دوار التعاون، وين أقرب صيدلية؟")
            check("example button (text location group) works", te and [c["name"] for c in te["calls"]] == ["resolve_location", "nearest_facility"]
                  and te["calls"][1]["mcp_args"]["category"] == "pharmacy")
            await pg.idle(5)                                   # the previous turn may still be re-rendering (origin changed -> rerun)
            for _ in range(2):
                await pg.click_lonlat(35.2700, 32.2150, zoom=17)          # empty spot (not on the drawn route or markers)
                await pg.idle(4)
                txt = await pg.text()
                if "نقطة: 32.21500" in txt:
                    break
            side = txt.split("الموقع المختار")[1].split("💬")[0] if "الموقع المختار" in txt else ""   # the origin label only (the hint
            #                                                                   below it quotes «أنا عند دوار التعاون» as an example)
            check("map click after a text origin switches the origin source to the map", "من النقر على الخريطة" in side
                  and "دوار التعاون" not in side, side[:200])
            await pg.shot("ui_17_map_click_after_text.png", scroll="map")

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


if __name__ == "__main__":
    asyncio.run(main())
