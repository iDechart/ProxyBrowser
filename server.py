import asyncio
import logging
from pathlib import Path

import requests as http_requests
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import config
from proxy_manager import ProxyManager
from proxy_relay import ProxyRelay
from browser import BrowserController

logger = logging.getLogger(__name__)

app = FastAPI(title="ProxyBrowser")

# Shared state — set by app.py before starting uvicorn
manager: ProxyManager = None
relay: ProxyRelay = None
browser: BrowserController = None

# WebSocket clients
_ws_clients = set()


async def broadcast(data: dict):
    """Push state update to all connected WebSocket clients."""
    dead = set()
    for ws in list(_ws_clients):
        try:
            await ws.send_json(data)
        except Exception:
            dead.add(ws)
    for ws in dead:
        _ws_clients.discard(ws)


async def broadcast_status():
    """Broadcast current full status to all clients."""
    status = manager.get_status()
    status["current_ua"] = browser.current_ua if browser else None
    status["browser_alive"] = browser.is_alive if browser else False
    await broadcast({"type": "status", "data": status})


# --- Static files ---

static_dir = Path(__file__).parent / "static"


@app.get("/")
async def index():
    return FileResponse(static_dir / "index.html")


app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# --- REST endpoints ---

@app.get("/status")
async def get_status():
    status = manager.get_status()
    status["current_ua"] = browser.current_ua if browser else None
    status["browser_alive"] = browser.is_alive if browser else False
    return JSONResponse(status)


def _check_ip_via_proxy(proxy) -> str | None:
    """Check IP through proxy using requests (fallback when browser is down)."""
    try:
        r = http_requests.get(
            config.TEST_URL,
            proxies={"http": proxy.as_url(), "https": proxy.as_url()},
            timeout=config.TEST_TIMEOUT_SEC,
        )
        r.raise_for_status()
        return r.json().get("ip")
    except Exception as e:
        logger.warning(f"Proxy IP check via requests failed: {e}")
        return None


async def _verify_proxy_ip(proxy) -> str | None:
    """Verify proxy works. Uses browser if alive, otherwise requests."""
    loop = asyncio.get_event_loop()
    if browser and browser.is_alive:
        try:
            return await loop.run_in_executor(None, browser.get_current_ip)
        except Exception:
            pass
    return await loop.run_in_executor(None, _check_ip_via_proxy, proxy)


@app.post("/switch-proxy")
async def switch_proxy():
    proxy = manager.get_next()
    if not proxy:
        return JSONResponse({"error": "No available proxies left"}, status_code=400)

    relay.switch(proxy)

    ip = await _verify_proxy_ip(proxy)

    if ip is None:
        manager.mark_bad(proxy)
        await broadcast_status()
        # Try next automatically
        next_proxy = manager.get_next()
        if next_proxy:
            relay.switch(next_proxy)
            ip = await _verify_proxy_ip(next_proxy)
            if ip is None:
                manager.mark_bad(next_proxy)
                await broadcast_status()
                return JSONResponse({"error": "Proxy failed, marked as bad"}, status_code=502)

    await broadcast_status()
    return JSONResponse({"ip": ip, "proxy": manager.current.masked() if manager.current else None})


@app.post("/switch-ua")
async def switch_ua():
    if not browser or not browser.is_alive:
        return JSONResponse({"error": "Browser is not running"}, status_code=400)

    loop = asyncio.get_event_loop()
    ua = await loop.run_in_executor(None, browser.change_useragent)
    await broadcast_status()
    return JSONResponse({"ua": ua})


@app.post("/switch-both")
async def switch_both():
    # Switch proxy first
    proxy = manager.get_next()
    if not proxy:
        return JSONResponse({"error": "No available proxies left"}, status_code=400)

    relay.switch(proxy)

    loop = asyncio.get_event_loop()

    # Switch UA
    ua = None
    if browser and browser.is_alive:
        ua = await loop.run_in_executor(None, browser.change_useragent)

    # Verify IP
    ip = await _verify_proxy_ip(proxy)

    if ip is None:
        manager.mark_bad(proxy)
        await broadcast_status()
        return JSONResponse({"error": "Proxy failed, marked as bad"}, status_code=502)

    await broadcast_status()
    return JSONResponse({
        "ip": ip,
        "proxy": manager.current.masked() if manager.current else None,
        "ua": ua,
    })


@app.post("/clear-cache")
async def clear_cache():
    if not browser or not browser.is_alive:
        return JSONResponse({"error": "Browser is not running"}, status_code=400)

    loop = asyncio.get_event_loop()
    try:
        await loop.run_in_executor(None, browser.clear_cache)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

    await broadcast_status()
    return JSONResponse({"status": "cache_cleared"})


@app.post("/relaunch")
async def relaunch_browser():
    loop = asyncio.get_event_loop()
    if browser:
        await loop.run_in_executor(None, browser.close)
        await loop.run_in_executor(None, browser.launch)
    await broadcast_status()
    return JSONResponse({"status": "relaunched"})


# --- WebSocket ---

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    _ws_clients.add(ws)
    logger.info(f"WebSocket client connected ({len(_ws_clients)} total)")

    # Send initial status
    try:
        status = manager.get_status()
        status["current_ua"] = browser.current_ua if browser else None
        status["browser_alive"] = browser.is_alive if browser else False
        await ws.send_json({"type": "status", "data": status})
    except Exception:
        pass

    try:
        while True:
            await ws.receive_text()  # Keep connection alive
    except WebSocketDisconnect:
        pass
    finally:
        _ws_clients.discard(ws)
        logger.info(f"WebSocket client disconnected ({len(_ws_clients)} total)")
