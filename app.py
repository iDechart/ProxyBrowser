import asyncio
import logging
import sys

import uvicorn

import config
import server
from proxy_manager import ProxyManager
from proxy_relay import ProxyRelay
from browser import BrowserController

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("proxybrowser")


async def main():
    # 1. Load proxies
    manager = ProxyManager()
    count = manager.load(config.PROXY_FILE)
    logger.info(f"Loaded {count} proxies from {config.PROXY_FILE}")

    # 2. Start proxy relay
    relay = ProxyRelay(config.RELAY_HOST, config.RELAY_PORT)
    await relay.start()

    # 3. Pick first proxy and set on relay
    first_proxy = manager.get_next()
    if not first_proxy:
        logger.error("No proxies available")
        sys.exit(1)
    relay.switch(first_proxy)
    logger.info(f"Initial proxy: {first_proxy.masked()}")

    # 4. Launch Chrome (blocking call in executor)
    browser = BrowserController()
    loop = asyncio.get_event_loop()
    try:
        await loop.run_in_executor(None, browser.launch)
        logger.info("Chrome launched")

        # Check IP
        ip = await loop.run_in_executor(None, browser.get_current_ip)
        if ip:
            logger.info(f"Current IP: {ip}")
        else:
            logger.warning("Could not verify IP — proxy may not be working")
    except Exception as e:
        logger.warning(f"Chrome failed to launch: {e}")
        logger.info("Running without browser — use web UI to relaunch when Chrome is available")

    # 5. Share state with FastAPI server
    server.manager = manager
    server.relay = relay
    server.browser = browser

    # 6. Start FastAPI
    logger.info(f"Web UI: http://{config.WEB_HOST}:{config.WEB_PORT}")
    uvi_config = uvicorn.Config(
        server.app,
        host=config.WEB_HOST,
        port=config.WEB_PORT,
        log_level="warning",
    )
    uvi_server = uvicorn.Server(uvi_config)

    try:
        await uvi_server.serve()
    except KeyboardInterrupt:
        pass
    finally:
        logger.info("Shutting down...")
        await relay.stop()
        browser.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
