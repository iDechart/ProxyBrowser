import json
import os
import random
import zipfile
import tempfile
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from fake_useragent import UserAgent


# -----------------------------
# Настройки
# -----------------------------
PROXY_FILE = "proxy.txt"

MULTI_OS = ["Windows", "Linux", "Ubuntu", "Chrome OS", "Mac OS X"]

# URL для проверки прокси (можно заменить на любой стабильный)
TEST_URL = "https://api.ipify.org/?format=json"
TEST_TIMEOUT_SEC = 8

# Сколько максимум попыток сделать (если 1000 строк — можно оставить 1000)
MAX_TRIES = 5

# Оставлять ли окно Chrome открытым после окончания скрипта
DETACH_BROWSER = True


# -----------------------------
# Модели и парсинг
# -----------------------------
@dataclass(frozen=True)
class ProxyLine:
    raw: str
    username: str
    password: str
    host: str
    port: int

    @property
    def proxy_url_http(self) -> str:
        # requests понимает http://user:pass@host:port
        return f"http://{self.username}:{self.password}@{self.host}:{self.port}"

    @property
    def hostport(self) -> str:
        return f"{self.host}:{self.port}"


def parse_proxy_line(line: str) -> Optional[ProxyLine]:
    """
    Формат строки: login:password@ip:port
    """
    s = line.strip()
    if not s or s.startswith("#"):
        return None

    try:
        creds, addr = s.split("@", 1)
        username, password = creds.split(":", 1)
        host, port_str = addr.split(":", 1)
        port = int(port_str)
        return ProxyLine(raw=s, username=username, password=password, host=host, port=port)
    except Exception:
        # Невалидная строка
        return None


def load_proxies(path: str) -> List[ProxyLine]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Не найден файл {path}")

    proxies: List[ProxyLine] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            p = parse_proxy_line(line)
            if p:
                proxies.append(p)

    if not proxies:
        raise ValueError("В proxy.txt не найдено ни одной валидной строки вида login:password@ip:port")

    return proxies


# -----------------------------
# Проверка прокси
# -----------------------------
def check_proxy(proxy: ProxyLine) -> Tuple[bool, str]:
    """
    Проверяем прокси через requests: если ответ 200 и в body есть ip — считаем ок.
    """
    proxies = {
        "http": proxy.proxy_url_http,
        #"https": proxy.proxy_url_http,  # многие http-proxy работают и для https CONNECT
    }

    try:
        r = requests.get(TEST_URL, proxies=proxies, timeout=TEST_TIMEOUT_SEC)
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}"
        # просто проверим, что это похоже на json с ip
        text = r.text.strip()
        if "ip" in text:
            return True, text
        return True, text
    except requests.exceptions.ProxyError as e:
        return False, f"ProxyError: {e}"
    except requests.exceptions.ConnectTimeout:
        return False, "ConnectTimeout"
    except requests.exceptions.ReadTimeout:
        return False, "ReadTimeout"
    except Exception as e:
        return False, f"Error: {e}"


# -----------------------------
# Расширение Chrome (MV3) для прокси с авторизацией
# -----------------------------
def build_proxy_extension_mv3(proxy: ProxyLine) -> str:
    """
    Создаёт ZIP-расширение (MV3) в temp-папке и возвращает путь к .zip
    """
    manifest = {
        "name": "Proxy Auth Extension (MV3)",
        "version": "1.0.0",
        "manifest_version": 3,
        "permissions": ["proxy", "storage", "webRequest", "webRequestAuthProvider"],
        "host_permissions": ["<all_urls>"],
        "background": {"service_worker": "background.js"},
    }

    background_js = f"""
chrome.runtime.onInstalled.addListener(() => {{
  chrome.proxy.settings.set({{
    value: {{
      mode: "fixed_servers",
      rules: {{
        singleProxy: {{
          scheme: "http",
          host: "{proxy.host}",
          port: {proxy.port}
        }},
        bypassList: ["localhost", "127.0.0.1"]
      }}
    }},
    scope: "regular"
  }});
}});

chrome.webRequest.onAuthRequired.addListener(
  (details) => {{
    return {{
      authCredentials: {{
        username: "{proxy.username}",
        password: "{proxy.password}"
      }}
    }};
  }},
  {{ urls: ["<all_urls>"] }},
  ["blocking"]
);
"""

    tmp_dir = tempfile.mkdtemp(prefix="proxy_ext_")
    zip_path = os.path.join(tmp_dir, "proxy_auth_ext.zip")

    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("background.js", background_js)

    return zip_path


# -----------------------------
# Запуск Selenium
# -----------------------------
def start_chrome_with_proxy(proxy: ProxyLine) -> webdriver.Chrome:
    ext_zip = build_proxy_extension_mv3(proxy)

    options = Options()
    ua = UserAgent(os=MULTI_OS)

    random_ua = ua.random

    if DETACH_BROWSER:
        options.add_experimental_option("detach", True)

    # (опционально) чуть меньше "палевных" признаков автоматизации:
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument(f"--user-agent={random_ua}")

    # Подключаем расширение с прокси-авторизацией
    options.add_extension(ext_zip)

    driver = webdriver.Chrome(options=options)

    # (опционально) убираем navigator.webdriver
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"},
    )

    return driver


# -----------------------------
# Основной сценарий
# -----------------------------
def main():
    proxies = load_proxies(PROXY_FILE)

    # Чтобы брать "случайную строку" и не повторяться — перемешаем список
    random.shuffle(proxies)

    tries = min(MAX_TRIES, len(proxies))
    last_error = None

    for i in range(tries):
        proxy = proxies[i]
        ok, info = check_proxy(proxy)

        print(f"[{i+1}/{tries}] Проверка {proxy.raw} -> {'OK' if ok else 'FAIL'} ({info})")

        if not ok:
            last_error = info
            continue

        print(f"✅ Найден рабочий прокси: {proxy.raw}")
        print("🚀 Запускаю Chrome через Selenium...")

        driver = start_chrome_with_proxy(proxy)
        driver.get("https://api.ipify.org/?format=json")
        print("Chrome запущен. Можно пользоваться вручную.")

        # Если DETACH_BROWSER=True, то скрипт может завершаться — браузер останется.
        return

    raise RuntimeError(f"Не удалось найти рабочий прокси за {tries} попыток. Последняя ошибка: {last_error}")


if __name__ == "__main__":
    main()
