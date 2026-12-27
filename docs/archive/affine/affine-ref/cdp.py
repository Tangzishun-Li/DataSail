#!/usr/bin/env python3
"""Minimal CDP driver for the AFFiNE Electron app (port 9222).

Usage:
  cdp.py list                     — list page targets
  cdp.py eval <js>                — evaluate JS in main page, print JSON result
  cdp.py shot <out.png>           — screenshot main page
  cdp.py click <css-selector>     — click element (React synthetic events OK)
  cdp.py text                      — print document.body.innerText (UI inventory)
  cdp.py key <key>                — dispatch keyboard (e.g. "Escape", "Meta+k")
  cdp.py drag x1 y1 x2 y2         — mouse drag (canvas pan) in CSS px
  cdp.py wheel dx dy              — scroll wheel

Uses the websockets lib from the DataSail venv:
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 cdp.py ...
"""
import asyncio, base64, json, os, sys, urllib.request

# local CDP must NOT go through a proxy (clear proxy env the websockets lib honors)
for _k in ("https_proxy", "http_proxy", "all_proxy", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
    os.environ.pop(_k, None)

CDP_URL = "http://127.0.0.1:9222"

def get_pages():
    with urllib.request.urlopen(f"{CDP_URL}/json/list", timeout=5) as r:
        return json.load(r)

def pick_main(pages):
    cands = [t for t in pages
             if t.get("type") == "page"
             and "background-worker" not in t.get("url", "")
             and "shell.html" not in t.get("url", "")
             and t.get("url", "").startswith("assets://")]
    if not cands:
        cands = [t for t in pages if t.get("type") == "page"]
    return cands[0]

class CDP:
    def __init__(self, ws_url):
        import websockets
        self.ws_url = ws_url
        self.id = 0
        self.ws = None

    async def connect(self):
        import websockets
        self.ws = await websockets.connect(self.ws_url, max_size=64 * 1024 * 1024, proxy=None)
        await self.send("Page.enable")
        await self.send("Runtime.enable")

    async def send(self, method, params=None):
        self.id += 1
        msg = {"id": self.id, "method": method, "params": params or {}}
        await self.ws.send(json.dumps(msg))
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=30)
            data = json.loads(raw)
            if data.get("id") == self.id:
                if "error" in data:
                    raise RuntimeError(f"CDP error {method}: {data['error']}")
                return data.get("result", {})

    async def eval(self, expr):
        r = await self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return r.get("result", {}).get("value")

    async def shot(self, path):
        r = await self.send("Page.captureScreenshot", {"format": "png"})
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
        return path

    async def click(self, selector):
        js = f"""
        (() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return "NO_ELEMENT";
          el.scrollIntoView({{block:'center'}});
          const r = el.getBoundingClientRect();
          el.dispatchEvent(new MouseEvent('mousedown', {{bubbles:true, clientX:r.x+r.width/2, clientY:r.y+r.height/2, button:0}}));
          el.dispatchEvent(new MouseEvent('mouseup', {{bubbles:true, clientX:r.x+r.width/2, clientY:r.y+r.height/2, button:0}}));
          el.click();
          return "OK " + r.x.toFixed(0) + "," + r.y.toFixed(0);
        }})()
        """
        return await self.eval(js)

    async def key(self, key):
        parts = key.split("+")
        mods = {"meta": 4, "ctrl": 2, "shift": 8, "alt": 1}
        modifiers = 0
        k = parts[-1]
        for m in parts[:-1]:
            modifiers |= mods.get(m.lower(), 0)
        # key -> VK mapping for common ones
        vk = {"Escape": 27, "Enter": 13, "Tab": 9, "Backspace": 8, "ArrowUp": 38,
              "ArrowDown": 40, "ArrowLeft": 37, "ArrowRight": 39, " ": 32}.get(k, 0)
        if vk:
            await self.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": k, "code": k, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": modifiers})
            await self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": k, "code": k, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": modifiers})
        else:
            # text char
            await self.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": k, "text": k})
            await self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": k})
        return "OK"

    async def drag(self, x1, y1, x2, y2):
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x1, "y": y1})
        await self.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x1, "y": y1, "button": "left", "clickCount": 1})
        steps = 10
        for i in range(1, steps + 1):
            x = x1 + (x2 - x1) * i / steps
            y = y1 + (y2 - y1) * i / steps
            await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": int(x), "y": int(y), "button": "left", "buttons": 1})
            await asyncio.sleep(0.02)
        await self.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x2, "y": y2, "button": "left", "clickCount": 1})
        return "OK"

    async def wheel(self, dx, dy):
        await self.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 500, "y": 300, "deltaX": dx, "deltaY": dy})
        return "OK"

async def main():
    cmd = sys.argv[1]
    pages = get_pages()
    if cmd == "list":
        for t in pages:
            print(t.get("type"), "|", (t.get("title") or "")[:50], "|", (t.get("url") or "")[:70])
        return
    target = pick_main(pages)
    c = CDP(target["webSocketDebuggerUrl"])
    await c.connect()
    if cmd == "eval":
        print(await c.eval(sys.argv[2]))
    elif cmd == "shot":
        print(await c.shot(sys.argv[2]))
    elif cmd == "click":
        print(await c.click(sys.argv[2]))
    elif cmd == "key":
        print(await c.key(sys.argv[2]))
    elif cmd == "text":
        print((await c.eval("document.body.innerText"))[:6000])
    elif cmd == "drag":
        print(await c.drag(*[int(v) for v in sys.argv[2:6]]))
    elif cmd == "wheel":
        print(await c.wheel(int(sys.argv[2]), int(sys.argv[3])))

asyncio.run(main())
