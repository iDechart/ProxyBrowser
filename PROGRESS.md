# ProxyBrowser — Progress

## 2026-01-30: Initial rewrite (v2)

### What was done
- Rewrote single-run `app.py` into modular architecture:
  - `config.py` — settings (ports, paths, timeouts)
  - `proxy_manager.py` — proxy pool with available/used/bad tracking
  - `proxy_relay.py` — async HTTP/HTTPS relay on localhost (switches upstream on the fly)
  - `browser.py` — Selenium + CDP controller (UA switching without restart)
  - `server.py` — FastAPI + WebSocket (REST API + real-time web UI)
  - `static/index.html` + `static/app.js` — dark-themed web interface
- Proxy format: `user:pass@host:port` only
- User-Agent: generated via `fake-useragent` library
- Tested with 7 proxy-seller.com proxies — all working, different IPs confirmed

### Architecture
```
Chrome → localhost:8888 (relay) → upstream proxy (switchable)
Web UI (localhost:8090) → FastAPI → relay + browser control
```

### How to run
```bash
cd ProxyBrowser
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
# Add proxies to proxy.txt (format: user:pass@host:port)
python app.py
# Open http://localhost:8090
```

### Known limitations
- Chrome must be installed on the target machine
- Without Chrome, proxy switching still works (validated via requests)
- WEB_HOST defaults to 127.0.0.1 — change to 0.0.0.0 for remote access
