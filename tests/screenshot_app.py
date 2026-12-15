"""
Capture real screenshots of the running Streamlit app with the installed Chrome (headless, DevTools protocol).
The page is loaded with ?q=<Arabic question>[&lon=&lat=] so the app runs the question LIVE (LLM + MCP); the script waits
until the answer is rendered, then captures the full page. Separate Chrome profile on D: (no personal profile touched).
Usage: .venv\\Scripts\\python.exe tests\\screenshot_app.py <out.png> "<question>" [lon lat] [max_wait_s]
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import websockets

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9333


async def shoot(url, out, max_wait):
    proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", "--user-data-dir=" + os.path.join(os.environ["LOCALAPPDATA"], "nablus_chrome_shots"),
                             "--window-size=1680,1250", "--hide-scrollbars", "--lang=ar", "--no-first-run", "about:blank"])
    try:
        for _ in range(60):
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json").read())
                ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
                break
            except Exception:
                time.sleep(0.5)
        async with websockets.connect(ws_url, max_size=2 ** 28) as ws:
            n = 0

            async def cmd(method, **params):
                nonlocal n
                n += 1
                await ws.send(json.dumps({"id": n, "method": method, "params": params}))
                while True:
                    m = json.loads(await ws.recv())
                    if m.get("id") == n:
                        return m.get("result", {})

            await cmd("Page.enable")
            await cmd("Emulation.setDeviceMetricsOverride", width=1680, height=1250, deviceScaleFactor=1, mobile=False)
            await cmd("Page.navigate", url=url)
            t0 = time.time()
            js = ("(() => { const t = document.body.innerText; return [t.includes('اكتمل خلال'), t.includes('تفاصيل الاستدعاء'),"
                  " !!document.querySelector('iframe')]; })()")
            done = False
            while time.time() - t0 < max_wait:
                await asyncio.sleep(3)
                r = await cmd("Runtime.evaluate", expression=js, returnByValue=True)
                v = r.get("result", {}).get("value") or [False, False, False]
                if (v[0] and v[1]) or ("q=" not in url and v[2]):
                    done = True
                    break
            await asyncio.sleep(6)            # let the map iframe render tiles and result layers
            h = await cmd("Runtime.evaluate", expression="document.querySelector('section.main, [data-testid=stMain]')?.scrollHeight || 1250",
                          returnByValue=True)
            height = min(4000, max(1250, int(h.get("result", {}).get("value") or 1250)))
            await cmd("Emulation.setDeviceMetricsOverride", width=1680, height=height, deviceScaleFactor=1, mobile=False)
            await asyncio.sleep(3)
            shot = await cmd("Page.captureScreenshot", format="png", captureBeyondViewport=True)
            open(out, "wb").write(base64.b64decode(shot["data"]))
            print(json.dumps({"out": out, "answer_rendered": done, "seconds": round(time.time() - t0, 1), "height": height}))
    finally:
        proc.terminate()


if __name__ == "__main__":
    out, q = sys.argv[1], sys.argv[2]
    params = {"q": q} if q else {}
    if len(sys.argv) > 4:
        params.update(lon=sys.argv[3], lat=sys.argv[4])
    wait = float(sys.argv[5]) if len(sys.argv) > 5 else 400
    url = "http://127.0.0.1:8501/" + ("?" + urllib.parse.urlencode(params) if params else "")
    asyncio.run(shoot(url, out, wait))
