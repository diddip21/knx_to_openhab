"""Optional same-origin gateway. Run with the distribution's python3-aiohttp."""

import asyncio
import hashlib
import hmac
import os
import re
import secrets
import sys
from contextlib import suppress
from urllib.parse import urlsplit

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    UnixConnector,
    WSMsgType,
    web,
)
from yarl import URL

PREFIX = "/knx-editor"
SOCKET = "/run/knxoh-editor/bridge/editor.sock"
MAX_UPLOAD = 100 * 1024 * 1024
MAX_MESSAGE = 64 * 1024 * 1024
ASSETS = {"/", "/client.js", "/font.ttf", "/favicon.png", "/favicon.ico"}
FILE = re.compile(r"/files/[A-Za-z0-9_-]+/[^/\\]+")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
RESPONSE_HEADERS = (
    "Content-Type",
    "Content-Length",
    "Content-Disposition",
    "Content-Encoding",
)
PRIVATE = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": "frame-ancestors 'self'",
    "Referrer-Policy": "no-referrer",
}


def public_origin(origin: str) -> tuple[str, str]:
    value = urlsplit(origin)
    if (
        value.scheme not in {"http", "https"}
        or not value.hostname
        or value.username is not None
        or origin != f"{value.scheme}://{value.netloc}"
        or (value.scheme == "http" and value.hostname not in {"127.0.0.1", "localhost", "::1"})
        or any(ord(char) <= 32 or ord(char) >= 127 for char in origin)
        or value.port in {0, 80 if value.scheme == "http" else 443}
    ):
        raise ValueError("Set the public HTTPS origin without a path or default port")
    return value.scheme, value.netloc


class EditorGateway:
    def __init__(self, origin: str, generator_port: int, listen_port: int):
        self.scheme, self.host = public_origin(origin)
        self.origin = origin
        if not (1 <= generator_port <= 65535 and 1 <= listen_port <= 65535):
            raise ValueError("Invalid gateway or generator port")
        if generator_port == listen_port:
            raise ValueError("The gateway and generator need separate loopback ports")
        self.auth_url = f"http://127.0.0.1:{generator_port}/api/editor/session"
        self.editor_url = "http://127.0.0.1:8080"
        self.secret = secrets.token_bytes(32)
        self.recheck_seconds = 3

    async def clients(self, _app):
        async with (
            ClientSession(cookie_jar=DummyCookieJar(), timeout=ClientTimeout(total=4)) as auth,
            ClientSession(
                connector=UnixConnector(path=SOCKET, limit=32),
                cookie_jar=DummyCookieJar(),
                timeout=ClientTimeout(total=None, connect=5, sock_read=90),
                auto_decompress=False,
            ) as editor,
        ):
            self.auth = auth
            self.editor = editor
            yield

    async def auth_status(self, token: str) -> int:
        if not TOKEN.fullmatch(token):
            return 401
        try:
            async with self.auth.get(
                self.auth_url, cookies={"knx_session": token}, allow_redirects=False
            ) as response:
                if response.status in {204, 401, 403, 404}:
                    return response.status
        except (ClientError, TimeoutError):
            pass
        return 503

    async def watch_session(self, token: str):
        while True:
            await asyncio.sleep(self.recheck_seconds)
            if await self.auth_status(token) != 204:
                return

    async def websocket(self, request, token: str, headers):
        browser = web.WebSocketResponse(max_msg_size=MAX_MESSAGE, heartbeat=20, compress=False)
        if not browser.can_prepare(request).ok or request.headers.get("Sec-WebSocket-Protocol"):
            return web.Response(status=400, headers=PRIVATE)
        async with self.editor.ws_connect(
            self.editor_url + "/ws", headers=headers, heartbeat=20, max_msg_size=MAX_MESSAGE
        ) as upstream:
            await browser.prepare(request)
            tasks = [
                asyncio.create_task(copy_messages(browser, upstream)),
                asyncio.create_task(copy_messages(upstream, browser)),
                asyncio.create_task(self.watch_session(token)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                session_ended = not tasks[-1].cancelled()
                with suppress(ConnectionError):
                    await browser.close(code=1008 if session_ended else 1000)
        return browser

    async def forward(self, request, path: str, headers):
        upload = path == "/upload"
        if upload:
            if request.content_length is None:
                return web.Response(status=411, headers=PRIVATE)
            if request.content_length > MAX_UPLOAD:
                return web.Response(status=413, headers=PRIVATE)
            dialog = request.query.get("dialog", "")
            name = request.query.get("name", "")
            if not (re.fullmatch(r"[0-9]{1,10}", dialog) and 0 < len(name) <= 255):
                return web.Response(status=400, headers=PRIVATE)
            headers.update(
                {
                    "Content-Length": str(request.content_length),
                    "Content-Type": "application/octet-stream",
                }
            )
        else:
            dialog = name = ""
        status = path == "/status"
        async with self.editor.request(
            "GET" if status else request.method,
            URL(self.editor_url).with_path("/" if status else path),
            headers=headers,
            params={"dialog": dialog, "name": name} if upload else None,
            data=request.content.iter_chunked(64 * 1024) if upload else None,
            allow_redirects=False,
        ) as upstream:
            if status or 300 <= upstream.status < 400 or upstream.status >= 500:
                ready = status and upstream.status == 200 and upstream.content_type == "text/html"
                return web.json_response(
                    {"state": "ready" if ready else "editor_unavailable"},
                    status=200 if ready else 503,
                    headers=PRIVATE,
                )
            forwarded = {
                name: upstream.headers[name]
                for name in RESPONSE_HEADERS
                if name in upstream.headers
            }
            if path.startswith("/files/"):
                # The editor can offer active content, such as an HTML report. Keep it a download.
                disposition = forwarded.get("Content-Disposition", "")
                filename = disposition.partition(";")[2]
                forwarded["Content-Disposition"] = (
                    f"attachment;{filename}" if filename else "attachment"
                )
                forwarded["Content-Type"] = "application/octet-stream"
            response = web.StreamResponse(status=upstream.status, headers={**forwarded, **PRIVATE})
            await response.prepare(request)
            try:
                async for chunk in upstream.content.iter_chunked(64 * 1024):
                    await response.write(chunk)
            except (ClientError, ConnectionError, TimeoutError):
                # Headers are already on the wire. Abort the incomplete transfer.
                if request.transport is not None:
                    request.transport.close()
            return response

    async def handle(self, request):
        path = request.path[len(PREFIX) :]
        websocket = path == "/ws" and request.method == "GET"
        upload = path == "/upload" and request.method == "POST"
        read = request.method in {"GET", "HEAD"} and (
            path in ASSETS or path == "/status" or FILE.fullmatch(path)
        )
        if not (websocket or upload or read):
            return web.Response(status=404, headers=PRIVATE)
        origin = request.headers.get("Origin")
        if (
            request.host != self.host
            or request.headers.get("Sec-Fetch-Site") not in {None, "none", "same-origin"}
            or ((websocket or upload or origin is not None) and origin != self.origin)
        ):
            return web.Response(status=403, headers=PRIVATE)
        token = request.cookies.get("knx_session", "")
        auth_status = await self.auth_status(token)
        if auth_status != 204:
            return web.Response(status=auth_status, headers=PRIVATE)
        editor_session = hmac.new(self.secret, token.encode("ascii"), hashlib.sha256).hexdigest()
        headers = {
            "Cookie": f"xknx_web_session={editor_session}",
            "X-Forwarded-Host": self.host,
            "X-Forwarded-Proto": self.scheme,
        }
        if origin is not None:
            headers["Origin"] = self.origin
        try:
            if websocket:
                return await self.websocket(request, token, headers)
            return await self.forward(request, path, headers)
        except (ClientError, TimeoutError):
            return web.json_response({"state": "editor_unavailable"}, status=503, headers=PRIVATE)

    def app(self):
        app = web.Application()
        app.cleanup_ctx.append(self.clients)
        app.router.add_route("*", PREFIX + "/{tail:.*}", self.handle)
        return app


async def copy_messages(source, destination):
    async for message in source:
        if message.type == WSMsgType.TEXT:
            await destination.send_str(message.data)
        elif message.type == WSMsgType.BINARY:
            await destination.send_bytes(message.data)
        else:
            return


def main():
    if sys.version_info < (3, 13):
        raise SystemExit("KNX Editor gateway requires Python 3.13 or newer")
    try:
        gateway_port = int(os.environ.get("KNXOH_EDITOR_GATEWAY_PORT", "18086"))
        gateway = EditorGateway(
            os.environ.get("KNXOH_EDITOR_ORIGIN", ""),
            int(os.environ.get("KNXOH_EDITOR_GENERATOR_PORT", "8085")),
            gateway_port,
        )
        web.run_app(gateway.app(), host="127.0.0.1", port=gateway_port, access_log=None, print=None)
    except (ValueError, OSError):
        raise SystemExit(
            "KNX Editor gateway: check the HTTPS origin and available loopback ports"
        ) from None


if __name__ == "__main__":
    main()
