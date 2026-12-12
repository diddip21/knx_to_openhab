import asyncio
import secrets
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

import pytest
from aiohttp import TCPConnector, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from installer.editor import gateway


@pytest.mark.parametrize(
    "origin", ["http://knx.example", "https://knx.example/", "https://u@knx.example"]
)
def test_gateway_rejects_invalid_public_origins(origin):
    with pytest.raises(ValueError):
        gateway.public_origin(origin)


def test_editor_proxy_http_and_websocket(monkeypatch):
    async def scenario():
        origin = "https://knx.example"
        first_token, second_token = (secrets.token_urlsafe(32) for _ in range(2))
        sessions = {first_token, second_token}
        editor_cookies = []

        async def auth(request):
            assert request.path == "/api/editor/session"
            return web.Response(
                status=204 if request.cookies.get("knx_session") in sessions else 401
            )

        async def upstream(request):
            assert request.headers["X-Forwarded-Proto"] == "https"
            assert request.headers["X-Forwarded-Host"] == "knx.example"
            assert request.headers.get("Authorization") is None
            assert set(request.cookies) == {"xknx_web_session"}
            editor_cookies.append(request.cookies["xknx_web_session"])
            assert len(editor_cookies[-1]) == 64
            if request.path == "/ws":
                socket = web.WebSocketResponse()
                await socket.prepare(request)
                async for message in socket:
                    if message.type.name == "TEXT":
                        await socket.send_str(message.data)
                    elif message.type.name == "BINARY":
                        await socket.send_bytes(message.data)
                return socket
            if request.path == "/upload":
                assert request.headers["Origin"] == origin
                assert request.query == {"dialog": "4", "name": "synthetic.knxproj"}
                assert await request.read() == b"synthetic upload"
                return web.json_response({"name": request.query["name"]})
            if request.path.startswith("/files/"):
                assert request.query_string == ""
                return web.Response(
                    text="<script>window.shouldNotRun = true</script>",
                    content_type="text/html",
                    headers={"Content-Disposition": 'inline; filename="report.html"'},
                )
            response = web.Response(text="Editor", content_type="text/html")
            response.set_cookie("xknx_web_session", "upstream-cookie")
            return response

        auth_app = web.Application()
        auth_app.router.add_get("/api/editor/session", auth)
        upstream_app = web.Application()
        upstream_app.router.add_route("*", "/{tail:.*}", upstream)
        monkeypatch.setattr(gateway, "UnixConnector", lambda **kwargs: TCPConnector())
        async with AsyncExitStack() as stack:
            auth_server = await stack.enter_async_context(TestServer(auth_app))
            editor_server = await stack.enter_async_context(TestServer(upstream_app))
            proxy = gateway.EditorGateway(origin, auth_server.port, 18086)
            proxy.editor_url = str(editor_server.make_url("/")).rstrip("/")
            proxy.recheck_seconds = 0.02
            client = await stack.enter_async_context(TestClient(TestServer(proxy.app())))
            host = {"Host": "knx.example"}
            cookie = {"knx_session": first_token}
            headers = {**host, "Origin": origin, "Authorization": "test-should-not-be-forwarded"}
            ws_headers = {**headers, "Cookie": f"knx_session={first_token}"}
            root = "/knx-editor/"

            assert (await client.get(root, headers=host)).status == 401
            assert (await client.get(root + "files/key/report.html", headers=host)).status == 401
            assert (await client.get(root + "host", headers=host, cookies=cookie)).status == 404
            assert (await client.get(root + "mcp", headers=host, cookies=cookie)).status == 404
            assert (
                await client.get(root, headers={"Host": "other.example"}, cookies=cookie)
            ).status == 403
            assert (
                await client.post(
                    root + "upload",
                    headers={**host, "Origin": "https://other.example"},
                    cookies=cookie,
                )
            ).status == 403
            assert (await client.post(root + "upload", headers=host, cookies=cookie)).status == 403
            assert (await client.post(root + "upload", headers=headers)).status == 401
            with pytest.raises(WSServerHandshakeError) as unauthenticated:
                await client.ws_connect(root + "ws", headers=headers)
            assert unauthenticated.value.status == 401
            with pytest.raises(WSServerHandshakeError) as wrong_origin:
                await client.ws_connect(root + "ws", headers={**ws_headers, "Origin": "null"})
            assert wrong_origin.value.status == 403

            status = await client.get(root + "status", headers=host, cookies=cookie)
            assert await status.json() == {"state": "ready"}
            page = await client.get(root, headers=headers, cookies=cookie)
            assert page.status == 200
            assert await page.text() == "Editor"
            assert page.headers["X-Frame-Options"] == "SAMEORIGIN"
            assert "Set-Cookie" not in page.headers
            assert editor_cookies[0] == editor_cookies[1]
            assert first_token not in editor_cookies

            async with client.ws_connect(root + "ws", headers=ws_headers) as socket:
                await socket.send_str("text")
                assert await socket.receive_str(timeout=2) == "text"
                await socket.send_bytes(b"binary")
                assert await socket.receive_bytes(timeout=2) == b"binary"
                uploaded = await client.post(
                    root + "upload?dialog=4&name=synthetic.knxproj&secret=not-forwarded",
                    headers=headers,
                    cookies=cookie,
                    data=b"synthetic upload",
                )
                assert await uploaded.json() == {"name": "synthetic.knxproj"}
                download = await client.get(
                    root + "files/key/report.html?show=1", headers=host, cookies=cookie
                )
                assert download.headers["Content-Type"] == "application/octet-stream"
                assert (
                    download.headers["Content-Disposition"] == 'attachment; filename="report.html"'
                )
                assert b"shouldNotRun" in await download.read()
                sessions.remove(first_token)
                assert (await socket.receive(timeout=2)).data == 1008

            assert (await client.get(root, headers=host, cookies=cookie)).status == 401
            assert (
                await client.get(root, headers=host, cookies={"knx_session": second_token})
            ).status == 200
            assert editor_cookies[-1] != editor_cookies[0]
            await editor_server.close()
            offline = await client.get(
                root + "status", headers=host, cookies={"knx_session": second_token}
            )
            assert offline.status == 503
            assert await offline.json() == {"state": "editor_unavailable"}

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "linux", reason="The installed editor uses a Linux Unix socket")
def test_gateway_reads_editor_via_unix_socket(monkeypatch):
    async def scenario(socket_path):
        token = secrets.token_urlsafe(32)

        async def auth(request):
            assert request.cookies.get("knx_session") == token
            return web.Response(status=204)

        async def editor(request):
            assert request.cookies.get("xknx_web_session") != token
            return web.Response(text="Editor", content_type="text/html")

        auth_app = web.Application()
        auth_app.router.add_get("/api/editor/session", auth)
        editor_app = web.Application()
        editor_app.router.add_get("/", editor)
        monkeypatch.setattr(gateway, "SOCKET", str(socket_path))
        runner = web.AppRunner(editor_app)
        await runner.setup()
        try:
            await web.UnixSite(runner, str(socket_path)).start()
            async with TestServer(auth_app) as auth_server:
                proxy = gateway.EditorGateway("https://knx.example", auth_server.port, 18086)
                async with TestClient(TestServer(proxy.app())) as client:
                    response = await client.get(
                        "/knx-editor/status",
                        headers={"Host": "knx.example"},
                        cookies={"knx_session": token},
                    )
                    assert response.status == 200
                    assert await response.json() == {"state": "ready"}
        finally:
            await runner.cleanup()

    # Keep the socket name below Linux's 108-byte sockaddr_un limit.
    with tempfile.TemporaryDirectory(prefix="knx-editor-", dir="/tmp") as directory:
        asyncio.run(scenario(Path(directory) / "editor.sock"))
