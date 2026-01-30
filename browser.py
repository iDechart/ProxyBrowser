import json
import logging
from typing import Optional

from fake_useragent import UserAgent
from selenium import webdriver
from selenium.webdriver.chrome.options import Options

import config

logger = logging.getLogger(__name__)


class BrowserController:
    def __init__(self):
        self._driver: Optional[webdriver.Chrome] = None
        self._current_ua: Optional[str] = None

    @property
    def is_alive(self) -> bool:
        if not self._driver:
            return False
        try:
            _ = self._driver.window_handles
            return True
        except Exception:
            return False

    @property
    def current_ua(self) -> Optional[str]:
        return self._current_ua

    def launch(self):
        """Launch Chrome with proxy pointing to local relay."""
        options = Options()

        # Set proxy to local relay
        proxy_url = f"http://{config.RELAY_HOST}:{config.RELAY_PORT}"
        options.add_argument(f"--proxy-server={proxy_url}")
        options.add_argument("--proxy-bypass-list=<-loopback>")

        # Initial random UA
        ua = self._generate_ua()
        options.add_argument(f"--user-agent={ua}")
        self._current_ua = ua

        if config.HEADLESS:
            options.add_argument("--headless=new")

        if config.DETACH_BROWSER:
            options.add_experimental_option("detach", True)

        # Suppress automation flags
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])

        self._driver = webdriver.Chrome(options=options)
        logger.info(f"Chrome launched with UA: {ua[:60]}...")

    def change_useragent(self) -> str:
        """Change User-Agent via CDP without restart. Returns new UA."""
        if not self.is_alive:
            raise RuntimeError("Browser is not running")

        ua = self._generate_ua()
        self._driver.execute_cdp_cmd(
            "Network.setUserAgentOverride", {"userAgent": ua}
        )
        self._current_ua = ua
        logger.info(f"UA changed to: {ua[:60]}...")
        return ua

    def get_current_ip(self) -> Optional[str]:
        """Navigate to ipify and return current IP."""
        if not self.is_alive:
            return None
        try:
            self._driver.get(config.TEST_URL)
            body = self._driver.find_element("tag name", "body").text
            data = json.loads(body)
            return data.get("ip")
        except Exception as e:
            logger.warning(f"Failed to get IP: {e}")
            return None

    def clear_cache(self):
        """Clear browser cache, cookies, and storage via CDP."""
        if not self.is_alive:
            raise RuntimeError("Browser is not running")

        self._driver.execute_cdp_cmd("Network.clearBrowserCache", {})
        self._driver.execute_cdp_cmd("Network.clearBrowserCookies", {})
        self._driver.execute_cdp_cmd(
            "Storage.clearDataForOrigin",
            {"origin": "*", "storageTypes": "all"},
        )
        # Close extra tabs to free memory
        handles = self._driver.window_handles
        if len(handles) > 1:
            for h in handles[1:]:
                self._driver.switch_to.window(h)
                self._driver.close()
            self._driver.switch_to.window(handles[0])

        self._driver.get("about:blank")
        logger.info("Browser cache, cookies, and storage cleared")

    def close(self):
        if self._driver:
            try:
                self._driver.quit()
            except Exception:
                pass
            self._driver = None

    def _generate_ua(self) -> str:
        try:
            return UserAgent(browsers=["Chrome", "Firefox", "Edge"]).random
        except Exception:
            return "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
