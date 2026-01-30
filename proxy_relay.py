import asyncio
import base64
import logging
from typing import Optional

from proxy_manager import Proxy

logger = logging.getLogger(__name__)


class ProxyRelay:
    """Local HTTP/HTTPS proxy that forwards traffic through an upstream proxy."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8888):
        self.host = host
        self.port = port
        self._upstream: Optional[Proxy] = None
        self._server: Optional[asyncio.AbstractServer] = None
        self._lock = asyncio.Lock()

    @property
    def upstream(self) -> Optional[Proxy]:
        return self._upstream

    def switch(self, proxy: Proxy):
        """Switch upstream proxy. New connections will use the new proxy."""
        self._upstream = proxy
        logger.info(f"Relay switched upstream to {proxy.masked()}")

    async def start(self):
        self._server = await asyncio.start_server(
            self._handle_client, self.host, self.port
        )
        logger.info(f"Proxy relay listening on {self.host}:{self.port}")

    async def stop(self):
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            logger.info("Proxy relay stopped")

    async def _handle_client(
        self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ):
        try:
            request_line = await asyncio.wait_for(
                client_reader.readline(), timeout=30
            )
            if not request_line:
                client_writer.close()
                return

            request_str = request_line.decode("utf-8", errors="replace").strip()
            parts = request_str.split(" ")
            if len(parts) < 3:
                client_writer.close()
                return

            method = parts[0].upper()

            if method == "CONNECT":
                await self._handle_connect(
                    request_str, client_reader, client_writer
                )
            else:
                await self._handle_http(
                    request_line, client_reader, client_writer
                )
        except Exception as e:
            logger.debug(f"Relay connection error: {e}")
        finally:
            try:
                client_writer.close()
                await client_writer.wait_closed()
            except Exception:
                pass

    def _get_proxy_auth_header(self) -> Optional[str]:
        if self._upstream:
            creds = f"{self._upstream.username}:{self._upstream.password}"
            encoded = base64.b64encode(creds.encode()).decode()
            return f"Proxy-Authorization: Basic {encoded}\r\n"
        return None

    async def _handle_connect(
        self,
        request_str: str,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ):
        """Handle HTTPS CONNECT tunneling through upstream proxy."""
        # Read and discard remaining headers from client
        while True:
            line = await asyncio.wait_for(client_reader.readline(), timeout=10)
            if line in (b"\r\n", b"\n", b""):
                break

        if not self._upstream:
            client_writer.write(b"HTTP/1.1 502 No upstream proxy\r\n\r\n")
            await client_writer.drain()
            return

        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(self._upstream.host, self._upstream.port),
                timeout=10,
            )
        except Exception as e:
            logger.warning(f"Failed to connect to upstream: {e}")
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await client_writer.drain()
            return

        # Send CONNECT to upstream proxy with auth
        connect_req = f"{request_str}\r\n"
        auth_header = self._get_proxy_auth_header()
        if auth_header:
            connect_req += auth_header
        connect_req += "\r\n"

        upstream_writer.write(connect_req.encode())
        await upstream_writer.drain()

        # Read upstream response
        response_line = await asyncio.wait_for(
            upstream_reader.readline(), timeout=10
        )
        response_str = response_line.decode("utf-8", errors="replace").strip()

        # Read remaining response headers
        while True:
            line = await asyncio.wait_for(upstream_reader.readline(), timeout=10)
            if line in (b"\r\n", b"\n", b""):
                break

        if "200" in response_str:
            # Tunnel established — notify client
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()

            # Bidirectional pipe
            await asyncio.gather(
                self._pipe(client_reader, upstream_writer),
                self._pipe(upstream_reader, client_writer),
            )
        else:
            client_writer.write(
                f"HTTP/1.1 502 Upstream refused CONNECT\r\n\r\n".encode()
            )
            await client_writer.drain()

        try:
            upstream_writer.close()
            await upstream_writer.wait_closed()
        except Exception:
            pass

    async def _handle_http(
        self,
        first_line: bytes,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ):
        """Handle plain HTTP request — forward through upstream proxy."""
        if not self._upstream:
            client_writer.write(b"HTTP/1.1 502 No upstream proxy\r\n\r\n")
            await client_writer.drain()
            return

        # Collect full request
        headers = bytearray(first_line)
        auth_header = self._get_proxy_auth_header()
        auth_injected = False

        while True:
            line = await asyncio.wait_for(client_reader.readline(), timeout=10)
            if line in (b"\r\n", b"\n", b""):
                if auth_header and not auth_injected:
                    headers.extend(auth_header.encode())
                    auth_injected = True
                headers.extend(b"\r\n")
                break
            # Skip existing proxy-auth from client
            if line.lower().startswith(b"proxy-authorization:"):
                continue
            headers.extend(line)

        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(self._upstream.host, self._upstream.port),
                timeout=10,
            )
        except Exception as e:
            logger.warning(f"Failed to connect to upstream: {e}")
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            await client_writer.drain()
            return

        upstream_writer.write(bytes(headers))
        await upstream_writer.drain()

        # Pipe response back
        await self._pipe(upstream_reader, client_writer)

        try:
            upstream_writer.close()
            await upstream_writer.wait_closed()
        except Exception:
            pass

    async def _pipe(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ):
        """Pipe data from reader to writer until EOF."""
        try:
            while True:
                data = await asyncio.wait_for(reader.read(65536), timeout=60)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
