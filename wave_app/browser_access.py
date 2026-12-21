"""Optional local Chrome DevTools DOM adapter; never uploads screen content."""
from __future__ import annotations

import json
import urllib.request
from typing import Any


class BrowserAccessError(RuntimeError):
    pass


def read_browser_elements(port: int = 9222, *, active_title: str = "", timeout: float = 0.8, max_elements: int = 350) -> list[dict[str, Any]]:
    """Read visible DOM element labels and bounds from a locally opted-in Chrome CDP endpoint."""
    if not 1 <= int(port) <= 65535:
        raise BrowserAccessError("Chrome DevTools port must be between 1 and 65535.")
    endpoint = f"http://127.0.0.1:{int(port)}/json"
    try:
        with urllib.request.urlopen(endpoint, timeout=max(0.1, min(float(timeout), 3.0))) as response:
            targets = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise BrowserAccessError(f"Local Chrome DevTools endpoint unavailable at port {port}: {exc}") from exc
    pages = [item for item in targets if item.get("type") == "page" and item.get("webSocketDebuggerUrl")]
    if not pages:
        return []
    # Match the page title exposed by Chrome to the observed foreground window title.
    title_hint = " ".join(str(active_title or "").casefold().split())
    matching = [item for item in pages if str(item.get("title") or "").casefold() in title_hint or title_hint in str(item.get("title") or "").casefold()]
    target = matching[0] if matching else pages[0]
    expression = """(() => {
      const visible = e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e);
        return r.width>2 && r.height>2 && s.visibility!=='hidden' && s.display!=='none' && s.opacity!=='0'; };
      const nodes=[...document.querySelectorAll('button,a,input,textarea,select,[role],[contenteditable="true"]')].filter(visible).slice(0,350);
      return {viewportWidth:innerWidth,viewportHeight:innerHeight,screenX,screenY,outerWidth,outerHeight,devicePixelRatio,elements:nodes.map((e,i)=>{const r=e.getBoundingClientRect(); return {
        id:'cdp_'+i, tag:e.tagName.toLowerCase(), role:e.getAttribute('role')||e.tagName.toLowerCase(),
        text:(e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.value||'').trim().slice(0,220),
        x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height),
        clickable:['BUTTON','A'].includes(e.tagName)||['button','link'].includes(e.getAttribute('role')),
        input:['INPUT','TEXTAREA','SELECT'].includes(e.tagName)||e.isContentEditable
      };})};
    })()"""
    # CDP WebSocket access needs websocket-client. If unavailable, the feature remains cleanly optional.
    try:
        import websocket  # type: ignore
    except ImportError as exc:
        raise BrowserAccessError("Install websocket-client to enable local Chrome DOM access.") from exc
    ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=max(0.1, min(float(timeout), 3.0)))
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expression, "returnByValue": True}}))
        reply = json.loads(ws.recv())
        value = (((reply.get("result") or {}).get("result") or {}).get("value"))
        if not isinstance(value, dict) or not isinstance(value.get("elements"), list):
            return []
        viewport_width = max(1, int(value.get("viewportWidth") or 1))
        viewport_height = max(1, int(value.get("viewportHeight") or 1))
        elements = value["elements"][:max(1, min(int(max_elements), 1000))]
        for item in elements:
            item["viewport_width"] = viewport_width
            item["viewport_height"] = viewport_height
            item["screen_x"] = float(value.get("screenX") or 0)
            item["screen_y"] = float(value.get("screenY") or 0)
            item["outer_width"] = max(1, int(value.get("outerWidth") or viewport_width))
            item["outer_height"] = max(1, int(value.get("outerHeight") or viewport_height))
            item["device_pixel_ratio"] = max(1.0, float(value.get("devicePixelRatio") or 1.0))
        return elements
    finally:
        ws.close()
