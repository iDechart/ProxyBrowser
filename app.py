import json
import os
import random
import tempfile
import time
import zipfile
from dataclasses import dataclass
from typing import List, Optional, Tuple

import requests
from fake_useragent import UserAgent
from selenium import webdriver
from selenium.webdriver.chrome.options import Options


# -----------------------------
# Настройки
# -----------------------------
PROXY_FILE = "proxy.txt"

MULTI_OS = ["Windows", "Linux", "Ubuntu", "Chrome OS", "Mac OS X"]

TEST_URL = "https://api.ipify.org/?format=json"
TEST_TIMEOUT_SEC = 10

MAX_TRIES = 5

DETACH_BROWSER = True  # оставить окно Chrome открытым после завершения скрипта
HEADLESS = False       # headless может ломать расширения/авторизацию — лучше False при отладке

# -----------------------------
# Модель прокси
# -----------------------------
@dataclass(frozen=True)
class Proxy:
    host: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None

    @property
    def has_auth(self) -> bool:
        return bool(self.username) and bool(self.password)

    def as_requests_proxy(self) -> dict:
        # requests принимает http/https прокси. Для ipify (https) нам нужен и https.
        if self.has_auth:
            auth = f"{self.username}:{self.password}@"
        else:
            auth = ""
        p = f"http://{auth}{self.host}:{self.port}"
        return {"http": p, "https": p}

    def as_chrome_proxy_server(self) -> str:
        # В Chrome задаём только host:port (без логина), логин/пароль — через расширение.
        return f"http://{self.host}:{self.port}"


def parse_proxy_line(line: str) -> Optional[Proxy]:
    """
    Поддерживаем форматы:
      1) host:port
      2) user:pass@host:port
      3) user:pass:host:port
    """
    s = line.strip()
    if not s or s.startswith("#"):
        return None

    # user:pass@host:port
    m = re.match(r"^(?P<u>[^:@\s]+):(?P<p>[^@\s]+)@(?P<h>[^:\s]+):(?P<port>\d+)$", s)
    if m:
        return Proxy(m.group("h"), int(m.group("port")), m.group("u"), m.group("p"))

    # user:pass:host:port
    m = re.match(r"^(?P<u>[^:\s]+):(?P<p>[^:\s]+):(?P<h>[^:\s]+):(?P<port>\d+)$", s)
    if m:
        return Proxy(m.group("h"), int(m.group("port")), m.group("u"), m.group("p"))

    # host:port
    m = re.match(r"^(?P<h>[^:\s]+):(?P<port>\d+)$", s)
    if m:
        return Proxy(m.group("h"), int(m.group("port")))

    return None


def load_proxies(path: str) -> List[Proxy]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Не найден файл с прокси: {path}")
    proxies: List[Proxy] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            p = parse_proxy_line(line)
            if p:
                proxies.append(p)
    if not proxies:
        raise RuntimeError("В proxy.txt не найдено ни одного валидного прокси.")
    return proxies


# -----------------------------
# Проверка прокси (requests)
# -----------------------------
def test_proxy_requests(proxy: Proxy) -> Tuple[bool, str]:
    try:
        r = requests.get(TEST_URL, proxies=proxy.as_requests_proxy(), timeout=TEST_TIMEOUT_SEC)
        r.raise_for_status()
        return True, r.text.strip()
    except Exception as e:
        return False, str(e)


# -----------------------------
# Расширение MV2 только для Proxy-Auth
# -----------------------------
def build_auth_extension_mv2(username: str, password: str) -> str:
    """
    Делает MV2-расширение, которое отвечает на 407 Proxy Authentication Required
    через webRequest.onAuthRequired и отдаёт креды.

    ВАЖНО: прокси как таковой мы задаём флагом --proxy-server.
    Это обходной путь, который обычно работает стабильнее, чем proxy API в расширении.
    """
    manifest = {
        "name": "Proxy Auth Helper (MV2)",
        "version": "1.0.0",
        "manifest_version": 2,
        "permissions": [
            "webRequest",
            "webRequestBlocking",
            "<all_urls>"
        ],
        "background": {
            "scripts": ["background.js"],
            "persistent": True
        }
    }

    background_js = f"""
var username = {json.dumps(username)};
var password = {json.dumps(password)};

chrome.webRequest.onAuthRequired.addListener(
  function(details) {{
    // Если это прокси-аутентификация, chrome обычно ставит isProxy=true
    if (details.isProxy) {{
      return {{ authCredentials: {{ username: username, password: password }} }};
    }}
  }},
  {{urls: ["<all_urls>"]}},
  ["blocking"]
);
"""

    tmp_dir = tempfile.mkdtemp(prefix="proxy_auth_ext_")
    ext_path = os.path.join(tmp_dir, "proxy_auth_mv2.zip")
    with zipfile.ZipFile(ext_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("background.js", background_js)
    return ext_path


# -----------------------------
# Запуск Chrome
# -----------------------------
def start_chrome_with_proxy(proxy: Proxy) -> webdriver.Chrome:
    options = Options()

    # UA
    try:
        ua = UserAgent(os=MULTI_OS).random
        options.add_argument(f"--user-agent={ua}")
    except Exception:
        pass

    # ВАЖНО: прокси задаём ДО запуска браузера — тогда первый запрос уже пойдёт через прокси.
    options.add_argument(f"--proxy-server={proxy.as_chrome_proxy_server()}")

    # Убираем возможный bypass (иногда помогает, если в системе есть PAC/исключения)
    options.add_argument("--proxy-bypass-list=<-loopback>")

    if HEADLESS:
        # в новых Chrome лучше headless=new
        options.add_argument("--headless=new")

    if DETACH_BROWSER:
        options.add_experimental_option("detach", True)

    # Если есть auth — подключаем расширение только для onAuthRequired
    if proxy.has_auth:
        ext_zip = build_auth_extension_mv2(proxy.username, proxy.password)
        options.add_extension(ext_zip)

    # Можно добавить свой профиль, если нужно
    # options.add_argument(r'--user-data-dir=C:\path\to\profile')

    driver = webdriver.Chrome(options=options)

    # Дадим Chrome/расширению пару секунд, чтобы подняться до первых ручных действий.
    time.sleep(2.0)
    return driver


def main() -> None:
    proxies = load_proxies(PROXY_FILE)
    random.shuffle(proxies)

    last_err = None
    for i, p in enumerate(proxies[:MAX_TRIES], start=1):
        ok, info = test_proxy_requests(p)
        if ok:
            print(f"[{i}/{MAX_TRIES}] Проверка прокси через requests OK: {info}")
            print(f"✅ Выбран прокси: {p.host}:{p.port} (auth={'yes' if p.has_auth else 'no'})")
            driver = start_chrome_with_proxy(p)

            # Проверяем в Chrome
            driver.get(TEST_URL)
            print("🌐 Chrome открыл страницу проверки IP. Сравни IP в окне и из requests выше.")
            print("Chrome запущен. Можно пользоваться вручную.")
            return
        else:
            print(f"[{i}/{MAX_TRIES}] Прокси не прошёл проверку: {info}")
            last_err = info

    raise RuntimeError(f"Не удалось найти рабочий прокси за {MAX_TRIES} попыток. Последняя ошибка: {last_err}")


if __name__ == "__main__":
    import re
    main()
