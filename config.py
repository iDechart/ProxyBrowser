import os

PROXY_FILE = os.getenv("PROXY_FILE", "proxy.txt")

RELAY_HOST = "127.0.0.1"
RELAY_PORT = int(os.getenv("RELAY_PORT", "8888"))

WEB_HOST = "127.0.0.1"
WEB_PORT = int(os.getenv("WEB_PORT", "8090"))

TEST_URL = "https://api.ipify.org/?format=json"
TEST_TIMEOUT_SEC = 10

HEADLESS = False
DETACH_BROWSER = True
