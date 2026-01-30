# ProxyBrowser Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a proxy browser app with web UI that switches proxy and User-Agent on the fly without restarting Chrome.

**Architecture:** Local proxy relay (asyncio) sits between Chrome and external proxies. FastAPI serves web UI and WebSocket for real-time updates. Selenium + CDP controls Chrome (UA changes). ProxyManager tracks available/used/bad pools.

**Tech Stack:** Python 3.12, FastAPI, uvicorn, websockets, aiohttp, fake-useragent, Selenium 4 (CDP), asyncio

---

### Task 1: Config module

**Files:**
- Create: `config.py`

**Step 1: Create config.py**

```python
import os

PROXY_FILE = os.getenv("PROXY_FILE", "proxy.txt")
RELAY_HOST = "127.0.0.1"
RELAY_PORT = int(os.getenv("RELAY_PORT", "8888"))
WEB_HOST = "127.0.0.1"
WEB_PORT = int(os.getenv("WEB_PORT", "8080"))
TEST_URL = "https://api.ipify.org/?format=json"
TEST_TIMEOUT_SEC = 10
HEADLESS = False
DETACH_BROWSER = True
```

**Step 2: Commit**

```bash
git add config.py
git commit -m "feat: add config module"
```

---

### Task 2: Proxy model and ProxyManager

**Files:**
- Create: `proxy_manager.py`

**Step 1: Create proxy_manager.py**

Reuse existing `Proxy` dataclass from app.py. Add ProxyManager class with:
- `load(path)` — parse proxy.txt, only `user:pass@host:port` format, deduplicate
- `get_next()` -> Optional[Proxy] — random from available, move to used
- `mark_bad(proxy)` — move from used to bad
- `get_status()` -> dict with counts and lists
- `current` property — currently active proxy

```python
import os
import re
import random
import logging
from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class Proxy:
    host: str
    port: int
    username: str
    password: str

    @property
    def has_auth(self) -> bool:
        return bool(self.username) and bool(self.password)

    def as_url(self) -> str:
        return f"http://{self.username}:{self.password}@{self.host}:{self.port}"

    def masked(self) -> str:
        return f"{self.username}:***@{self.host}:{self.port}"

    def __hash__(self):
        return hash((self.host, self.port, self.username))

    def __eq__(self, other):
        if not isinstance(other, Proxy):
            return False
        return (self.host, self.port, self.username) == (other.host, other.port, other.username)


def parse_proxy_line(line: str) -> Optional[Proxy]:
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    m = re.match(r"^(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@(?P<h>[^:\s]+):(?P<port>\d+)$", s)
    if m:
        return Proxy(m.group("h"), int(m.group("port")), m.group("u"), m.group("p"))
    logger.warning(f"Skipping invalid proxy line: {s}")
    return None


class ProxyManager:
    def __init__(self):
        self.available: list[Proxy] = []
        self.used: list[Proxy] = []
        self.bad: list[Proxy] = []
        self.current: Optional[Proxy] = None
        self.history: list[dict] = []

    def load(self, path: str) -> int:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Proxy file not found: {path}")
        seen = set()
        proxies = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                p = parse_proxy_line(line)
                if p and p not in seen:
                    seen.add(p)
                    proxies.append(p)
        if not proxies:
            raise RuntimeError("No valid proxies found in file")
        self.available = proxies
        self.used = []
        self.bad = []
        self.current = None
        logger.info(f"Loaded {len(proxies)} proxies")
        return len(proxies)

    def get_next(self) -> Optional[Proxy]:
        if not self.available:
            return None
        proxy = random.choice(self.available)
        self.available.remove(proxy)
        self.used.append(proxy)
        self.current = proxy
        self.history.append({
            "proxy": proxy.masked(),
            "action": "switched",
            "time": datetime.now().strftime("%H:%M:%S"),
        })
        return proxy

    def mark_bad(self, proxy: Proxy):
        if proxy in self.used:
            self.used.remove(proxy)
        if proxy in self.available:
            self.available.remove(proxy)
        if proxy not in self.bad:
            self.bad.append(proxy)
        self.history.append({
            "proxy": proxy.masked(),
            "action": "marked_bad",
            "time": datetime.now().strftime("%H:%M:%S"),
        })
        logger.warning(f"Proxy marked as bad: {proxy.masked()}")

    def get_status(self) -> dict:
        return {
            "available": len(self.available),
            "used": len(self.used),
            "bad": len(self.bad),
            "current": self.current.masked() if self.current else None,
            "proxies": (
                [{"proxy": p.masked(), "status": "active"} for p in ([self.current] if self.current else [])] +
                [{"proxy": p.masked(), "status": "available"} for p in self.available] +
                [{"proxy": p.masked(), "status": "used"} for p in self.used if p != self.current] +
                [{"proxy": p.masked(), "status": "bad"} for p in self.bad]
            ),
            "history": self.history[-50:],
        }
```

**Step 2: Commit**

```bash
git add proxy_manager.py
git commit -m "feat: add ProxyManager with pool tracking"
```

---

### Task 3: Proxy Relay server

**Files:**
- Create: `proxy_relay.py`

**Step 1: Create proxy_relay.py**

Async HTTP/HTTPS proxy relay using asyncio. Listens on localhost, forwards to current upstream proxy. Supports CONNECT method for HTTPS tunneling.

Key design:
- `ProxyRelay` class with `start()`, `stop()`, `switch(proxy)`
- On CONNECT: establish TCP tunnel through upstream proxy
- On HTTP: forward request through upstream proxy
- Thread-safe proxy switching via asyncio lock

**Step 2: Commit**

```bash
git add proxy_relay.py
git commit -m "feat: add async proxy relay server"
```

---

### Task 4: Browser controller

**Files:**
- Create: `browser.py`

**Step 1: Create browser.py**

Selenium wrapper using CDP for UA changes:
- `launch(relay_host, relay_port)` — start Chrome with proxy pointing to relay
- `change_useragent(ua)` — CDP `Network.setUserAgentOverride`
- `get_current_ip()` — navigate to ipify, parse result
- `is_alive()` — check if browser window still open
- `relaunch()` — restart browser

Auth extension (MV2) is NOT needed — relay handles authentication to upstream.

**Step 2: Commit**

```bash
git add browser.py
git commit -m "feat: add browser controller with CDP UA switching"
```

---

### Task 5: FastAPI server + WebSocket

**Files:**
- Create: `server.py`

**Step 1: Create server.py**

Endpoints:
- `GET /` — serve static index.html
- `GET /status` — return current state JSON
- `POST /switch-proxy` — switch proxy, return new IP
- `POST /switch-ua` — switch UA via CDP
- `POST /switch-both` — both at once
- `POST /relaunch` — relaunch browser
- `WS /ws` — push real-time updates

WebSocket manager: broadcast state changes to all connected clients.

**Step 2: Commit**

```bash
git add server.py
git commit -m "feat: add FastAPI server with WebSocket"
```

---

### Task 6: Web UI (static files)

**Files:**
- Create: `static/index.html`
- Create: `static/app.js`

**Step 1: Create index.html**

Single-page UI with three zones:
- Top: current IP, UA, connection status
- Center: Switch Proxy / Switch UA / Switch Both buttons
- Bottom: proxy table + event log

Dark theme, clean layout. Vanilla JS + WebSocket.

**Step 2: Create app.js**

WebSocket client:
- Connect to `ws://localhost:8080/ws`
- Update UI on each message
- Button click handlers call REST endpoints
- Auto-reconnect on disconnect

**Step 3: Commit**

```bash
git add static/
git commit -m "feat: add web UI with WebSocket"
```

---

### Task 7: Entry point (app.py rewrite)

**Files:**
- Modify: `app.py`

**Step 1: Rewrite app.py**

Orchestrate all components:
1. Load proxies via ProxyManager
2. Start ProxyRelay on localhost
3. Pick first proxy, set it on relay
4. Launch Chrome via BrowserController
5. Start FastAPI server (uvicorn)

All async, single event loop.

**Step 2: Commit**

```bash
git add app.py
git commit -m "feat: rewrite app.py as orchestrator"
```

---

### Task 8: Update requirements.txt

**Files:**
- Modify: `requirements.txt`

**Step 1: Add new dependencies**

Add: `fastapi`, `uvicorn[standard]`, `aiohttp`

**Step 2: Commit**

```bash
git add requirements.txt
git commit -m "chore: update requirements with fastapi, uvicorn, aiohttp"
```

---

### Task 9: Integration test

**Step 1: Manual test**

1. Add real proxies to proxy.txt
2. Run `python app.py`
3. Open `http://localhost:8080` in another browser
4. Click Switch Proxy — verify IP changes
5. Click Switch UA — verify UA changes in Chrome
6. Verify bad proxies excluded from rotation
7. Verify used proxies excluded from rotation

**Step 2: Final commit**

```bash
git add -A
git commit -m "feat: ProxyBrowser v2 — web UI with live proxy/UA switching"
```
