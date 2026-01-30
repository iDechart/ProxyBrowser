import os
import re
import random
import logging
from dataclasses import dataclass
from typing import Optional
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Proxy:
    host: str
    port: int
    username: str
    password: str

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
    """Parse proxy line in format: user:pass@host:port"""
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
        self._log_event(proxy, "switched")
        return proxy

    def mark_bad(self, proxy: Proxy):
        if proxy in self.used:
            self.used.remove(proxy)
        if proxy in self.available:
            self.available.remove(proxy)
        if proxy not in self.bad:
            self.bad.append(proxy)
        if self.current == proxy:
            self.current = None
        self._log_event(proxy, "marked_bad")
        logger.warning(f"Proxy marked as bad: {proxy.masked()}")

    def get_status(self) -> dict:
        proxies = []
        if self.current:
            proxies.append({"proxy": self.current.masked(), "status": "active"})
        for p in self.available:
            proxies.append({"proxy": p.masked(), "status": "available"})
        for p in self.used:
            if p != self.current:
                proxies.append({"proxy": p.masked(), "status": "used"})
        for p in self.bad:
            proxies.append({"proxy": p.masked(), "status": "bad"})

        return {
            "available": len(self.available),
            "used": len(self.used),
            "bad": len(self.bad),
            "current_proxy": self.current.masked() if self.current else None,
            "proxies": proxies,
            "history": self.history[-50:],
        }

    def _log_event(self, proxy: Proxy, action: str):
        self.history.append({
            "proxy": proxy.masked(),
            "action": action,
            "time": datetime.now().strftime("%H:%M:%S"),
        })
