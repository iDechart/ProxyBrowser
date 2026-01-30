# ProxyBrowser — Design Document

**Date:** 2026-01-30
**Status:** Approved

## Goal

Application for randomizing User-Agent and proxy from provided files without restarting the browser or script. Web UI for control with real-time status updates.

## Architecture

Three main components:

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│  FastAPI     │────>│  Proxy Relay │────>│  External Proxy  │
│  Web UI +   │     │  (localhost)  │     │  (from proxy.txt)│
│  WebSocket  │     └──────────────┘     └─────────────────┘
└─────────────┘            ▲
       │                   │
       │              ┌────┴─────┐
       └─────────────>│ Selenium  │
                      │ Chrome    │
                      └──────────┘
```

- **FastAPI** — web UI + WebSocket for real-time updates
- **Proxy Relay** — local HTTP/HTTPS proxy server, switches upstream on the fly
- **Selenium Chrome** — browser always connected to relay on localhost
- **ProxyManager** — manages proxy pool: validation, excluding bad/used, selecting next

## Workflow

1. Load proxies from file -> validation -> "available" pool
2. Chrome starts with relay proxy on localhost
3. User clicks "switch" in web UI -> relay switches upstream + CDP changes UA
4. Used proxies go to "used", broken ones go to "bad"
5. WebSocket pushes updates to UI in real-time

## Project Structure

```
ProxyBrowser/
├── app.py                 # Entry point, launches all components
├── config.py              # Settings (file paths, ports, timeouts)
├── proxy_manager.py       # Proxy pool: load, validate, rotate, statuses
├── proxy_relay.py         # Local proxy server (relay)
├── browser.py             # Selenium + CDP (launch Chrome, change UA)
├── server.py              # FastAPI + WebSocket endpoints
├── static/
│   ├── index.html         # Web interface
│   └── app.js             # WebSocket client, UI logic
├── proxy.txt              # Proxy file (format: user:pass@host:port)
└── requirements.txt       # Dependencies
```

## Key Classes

### ProxyManager
- Three lists: `available`, `used`, `bad`
- `get_next()` — random from available, moves to used
- `mark_bad(proxy)` — moves to bad
- `get_status()` — returns counters for UI

### ProxyRelay
- asyncio TCP server on localhost
- Holds reference to current upstream proxy
- `switch(proxy)` — changes upstream without restart

### BrowserController
- Selenium wrapper
- `change_useragent(ua)` via CDP
- Chrome launched with proxy pointing to localhost relay

### FastAPI Server
- `POST /switch-proxy` — switch proxy
- `POST /switch-ua` — switch User-Agent
- `POST /switch-both` — switch both
- `GET /status` — current state
- `WS /ws` — real-time push updates

## Web Interface

### Top panel — current state
- Current IP address (via ipify after switch)
- Current User-Agent
- Connection status: connected / disconnected
- Time since last switch

### Center — controls
- Button "Switch Proxy"
- Button "Switch UA"
- Button "Switch Both"
- Buttons disabled when available pool is empty

### Bottom — proxy table

| Proxy | Status | IP | Switched at |
|-------|--------|----|-------------|
| user:***@1.2.3.4:8080 | active | 1.2.3.4 | 14:23:05 |
| user:***@5.6.7.8:3128 | used | 5.6.7.8 | 14:20:11 |
| user:***@9.0.1.2:1080 | bad | — | 14:18:44 |

- Passwords masked in UI
- Event log at the bottom (last 50 events)

## User-Agent

- Generated via `fake-useragent` library (no separate file)
- Filter by browser type configurable in config.py

## Proxy Format

Single format only: `user:pass@host:port`

## Error Handling

- After switch: verify upstream via ipify (10 sec timeout)
- Proxy not responding -> mark bad, take next from available
- 3 bad in a row -> UI notification
- Available empty -> buttons disabled, counter shown
- Relay upstream disconnect -> 502, UI shows "Proxy connection lost"
- proxy.txt empty/missing -> error at startup
- Duplicates in proxy.txt -> auto-removed on load
- Invalid format lines -> skipped, warning logged
- Chrome closed manually -> UI shows "Browser closed", "Relaunch" button
