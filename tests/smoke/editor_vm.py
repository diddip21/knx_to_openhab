"""Exercise the editor on the existing disposable Debian installer CI VM."""

import asyncio
import json
import os
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from tests.smoke.installer_recovery_vm import CONFIG, REPO, healthy, state

MANAGE = ("bash", str(REPO / "installer/editor/manage.sh"))
EDITOR = "knxoh-editor.service"
GATEWAY = "knxoh-editor-gateway.service"
INSTALLER = "knxoh-editor-install.service"
GATEWAY_ENV = Path("/etc/knxoh-editor/gateway.env")
STATE = Path("/var/lib/knxoh-editor")
ORIGIN = "https://127.0.0.1:18443"
SERVICE_URL = f"{ORIGIN}/api/service/{EDITOR}"


def run(*args, check=True, timeout=90, env=None):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, env=env)
    if check and result.returncode:
        raise AssertionError((args[0], args[1], result.returncode, result.stdout, result.stderr))
    return result


def expect_systemd(unit, property_name, expected):
    for _ in range(50):
        value = run("systemctl", "show", "-p", property_name, "--value", unit).stdout.strip()
        if value == expected:
            return
        time.sleep(0.2)
    raise AssertionError((unit, property_name, expected, value))


@contextmanager
def tls_proxy(directory):
    resolved_origin = urlsplit(ORIGIN)
    key, cert = directory / "key.pem", directory / "cert.pem"
    run(
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-days",
        "1",
        "-subj",
        f"/CN={resolved_origin.hostname}",
        "-keyout",
        str(key),
        "-out",
        str(cert),
    )
    snippet = (REPO / "installer/editor/nginx-location.conf").read_text()
    conf = directory / "nginx.conf"
    conf.write_text(
        f"pid {directory}/nginx.pid; error_log stderr; events {{ worker_connections 64; }}\n"
        "http { access_log off; server {\n"
        f" listen {resolved_origin.netloc} ssl;\n ssl_certificate {cert};\n ssl_certificate_key {key};\n"
        f" {snippet}\n"
        " location / { proxy_pass http://127.0.0.1:8085;\n"
        "  proxy_set_header Host $http_host; proxy_set_header X-Forwarded-Host $http_host;\n"
        "  proxy_set_header X-Forwarded-Proto https; proxy_set_header X-Forwarded-For $remote_addr;\n"
        " }\n }\n}\n"
    )
    command = ("/usr/sbin/nginx", "-p", str(directory) + "/", "-c", str(conf))
    run(*command, "-t")
    process = subprocess.Popen([*command, "-g", "daemon off;"])
    try:
        for _ in range(50):
            assert process.poll() is None, "The test Nginx exited during startup"
            try:
                with socket.create_connection(
                    (resolved_origin.hostname, resolved_origin.port), 0.2
                ):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise AssertionError("The test Nginx did not listen for HTTPS")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


async def login(user):
    async with user.get(ORIGIN + "/login", ssl=False) as response:
        csrf = response.cookies["knx_login_csrf"].value
    async with user.post(
        ORIGIN + "/login",
        data={
            "username": "smoke",
            "password": "synthetic-recovery-password-only",
            "csrf_token": csrf,
        },
        headers={"Origin": ORIGIN},
        allow_redirects=False,
        ssl=False,
    ) as response:
        assert response.status == 302, response.status
        assert response.cookies["knx_session"]["secure"]
        return response.cookies["knx_csrf"].value


async def editor_action(user, csrf, action, expected):
    async with user.post(
        f"{SERVICE_URL}/actions/{action}", headers={"X-CSRF-Token": csrf}, ssl=False
    ) as response:
        assert response.status == expected, (action, response.status, await response.text())


async def install_checks():
    from aiohttp import ClientSession, ClientTimeout, CookieJar

    async with ClientSession(
        cookie_jar=CookieJar(unsafe=True), timeout=ClientTimeout(total=15)
    ) as user:
        await editor_action(user, "", "install", 401)
        csrf = await login(user)
        await editor_action(user, "", "install", 403)
        await editor_action(user, csrf, "install", 202)
        for _ in range(240):
            async with user.get(f"{SERVICE_URL}/status", ssl=False) as response:
                status = await response.json()
            assert response.status == 200 and not status["install_failed"], status
            if status["installed"] and status["status"] == "inactive":
                break
            await asyncio.sleep(0.5)
        else:
            raise AssertionError(f"Web installer did not finish: {status}")
        assert status["unit_file_state"] == "disabled", status
        await editor_action(user, csrf, "install", 409)
        async with user.get(f"{SERVICE_URL}/journal", ssl=False) as response:
            assert response.status == 200, await response.text()
            assert "Editor installed" in (await response.json())["text"]


async def gateway_checks():
    from aiohttp import ClientSession, ClientTimeout, CookieJar, WSMsgType, WSServerHandshakeError

    def session():
        return ClientSession(cookie_jar=CookieJar(unsafe=True), timeout=ClientTimeout(total=10))

    editor_url = ORIGIN + "/knx-editor/"
    websocket_url = editor_url + "ws"
    same_origin = {"Origin": ORIGIN}
    async with session() as guest, session() as user:
        for _ in range(40):
            async with guest.get(editor_url + "status", ssl=False) as response:
                if response.status == 401:
                    break
            await asyncio.sleep(0.25)
        else:
            raise AssertionError("Gateway did not begin enforcing authentication")
        for path in ("", "status", "files/test/test"):
            async with guest.get(editor_url + path, ssl=False) as response:
                assert response.status == 401, (path, response.status)
        try:
            async with guest.ws_connect(websocket_url, headers=same_origin, ssl=False):
                raise AssertionError("Unauthenticated WebSocket accepted")
        except WSServerHandshakeError as error:
            assert error.status == 401

        async def status(expected):
            for _ in range(120):
                async with user.get(editor_url + "status", ssl=False) as response:
                    if response.status == expected:
                        return await response.json()
                await asyncio.sleep(0.5)
            raise AssertionError(f"Editor did not return status {expected}")

        csrf = await login(user)
        assert await status(200) == {"state": "ready"}
        async with user.get(editor_url, ssl=False) as response:
            assert response.status == 200 and '<canvas id="ui">' in await response.text()
        async with user.post(
            editor_url + "upload?dialog=1&name=synthetic.knxproj",
            headers={"Origin": "https://other.invalid"},
            data=b"synthetic",
            ssl=False,
        ) as response:
            assert response.status == 403
        async with user.ws_connect(websocket_url, headers=same_origin, ssl=False) as ws:
            message = await ws.receive(timeout=10)
            assert message.type in {WSMsgType.TEXT, WSMsgType.BINARY}, message.type
            async with user.post(
                ORIGIN + "/api/logout", headers={"X-CSRF-Token": csrf}, ssl=False
            ) as response:
                assert response.status == 200
            async with asyncio.timeout(15):
                async for _ in ws:
                    pass
            assert ws.close_code == 1008
        csrf = await login(user)
        await editor_action(user, csrf, "enable", 200)
        expect_systemd(EDITOR, "UnitFileState", "enabled")
        expect_systemd(GATEWAY, "UnitFileState", "enabled")
        await editor_action(user, csrf, "stop", 200)
        expect_systemd(EDITOR, "ActiveState", "inactive")
        expect_systemd(GATEWAY, "ActiveState", "inactive")
        await editor_action(user, csrf, "disable", 200)
        expect_systemd(EDITOR, "UnitFileState", "disabled")
        expect_systemd(GATEWAY, "UnitFileState", "disabled")
        await editor_action(user, csrf, "start", 200)
        assert await status(200) == {"state": "ready"}
        await editor_action(user, csrf, "restart", 200)
        assert await status(200) == {"state": "ready"}


def main():
    assert os.environ.get("KNXOH_RUN_EDITOR_VM") == "1"
    assert os.environ.get("CI") == os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.geteuid() == 0 and Path("/proc/1/comm").read_text().strip() == "systemd"
    assert 'VERSION_ID="13"' in Path("/etc/os-release").read_text()
    assert (
        json.loads((CONFIG / "config.json").read_text())["openhab_path"]
        == "/var/lib/knxoh-smoke/openhab"
    )
    assert not STATE.exists()
    healthy()
    baseline = state()
    missing = run(*MANAGE, "install", check=False)
    assert missing.returncode and "the Docker CLI at /usr/bin/docker is missing" in missing.stderr
    runner = (
        "runuser",
        "-u",
        "knxohui",
        "--",
        "sudo",
        "-n",
        "/usr/local/libexec/knx_to_openhab/editor/control.sh",
    )
    assert run(*runner, "perform-install", check=False).returncode
    for helper in ("control.sh", "manage.sh", "container.sh", "gateway.py"):
        assert run(
            "runuser",
            "-u",
            "knxohui",
            "--",
            "test",
            "-w",
            f"/usr/local/libexec/knx_to_openhab/editor/{helper}",
            check=False,
        ).returncode
    run(*runner, "install")
    expect_systemd(INSTALLER, "ActiveState", "failed")
    assert (
        "the Docker CLI at /usr/bin/docker is missing"
        in run("journalctl", "--no-pager", "-u", INSTALLER).stdout
    )
    assert state() == baseline
    run(
        "apt-get",
        "install",
        "-y",
        "--no-install-recommends",
        "docker.io",
        "docker-cli",
        "apparmor",
        "python3-aiohttp",
        "nginx",
        "openssl",
        timeout=600,
        env=os.environ | {"DEBIAN_FRONTEND": "noninteractive"},
    )
    run("systemctl", "start", "docker.service")
    config = CONFIG / "config.json"
    original_config = config.read_bytes()
    updated = json.loads(original_config)
    updated.update(knx_editor_enabled=True, trusted_proxy_hops=1)
    updated["auth"]["mode"] = "session"
    config.write_text(json.dumps(updated))
    try:
        run("systemctl", "restart", "knxohui.service")
        healthy()
        baseline = state()
        with tempfile.TemporaryDirectory(prefix="knx-editor-ci-") as temporary:
            with tls_proxy(Path(temporary)):
                asyncio.run(install_checks())
                sentinel = STATE / "projects/ci-marker.txt"
                sentinel.write_text("editor test data\n")
                GATEWAY_ENV.write_text(f"KNXOH_EDITOR_ORIGIN={ORIGIN}\n")
                run(*MANAGE, "install", timeout=180)
                assert sentinel.read_text() == "editor test data\n"
                with socket.socket() as occupied:
                    occupied.bind(("127.0.0.1", 18086))
                    occupied.listen()
                    run("systemctl", "start", GATEWAY)
                    expect_systemd(GATEWAY, "Result", "exit-code")
                    run("systemctl", "stop", GATEWAY)
                run("systemctl", "start", EDITOR, GATEWAY)
                asyncio.run(gateway_checks())
        container = json.loads(run("docker", "inspect", "knxoh-editor").stdout)[0]
        assert container["Config"]["User"].split(":")[0] not in {"", "0", "root"}
        assert container["HostConfig"]["NetworkMode"] == "none"
        assert not container["HostConfig"]["PortBindings"]
        assert container["HostConfig"]["ReadonlyRootfs"]
        assert {mount["Destination"] for mount in container["Mounts"]} == {
            "/container.py",
            "/bridge",
            "/data",
            "/projects",
        }
        processes = run("docker", "top", "knxoh-editor", "-eo", "pid,uid,args").stdout
        assert "--no-bus-writes" in processes and "--no-connect" in processes
        python_version = "import platform; print(platform.python_version())"
        versions = {}
        for unit in ("knxohui.service", GATEWAY):
            pid = int(run("systemctl", "show", "-p", "MainPID", "--value", unit).stdout)
            assert pid > 0, unit
            versions[unit] = run(f"/proc/{pid}/exe", "-I", "-c", python_version).stdout.strip()
        versions[EDITOR] = run(
            "docker", "exec", "knxoh-editor", "/app/.venv/bin/python", "-I", "-c", python_version
        ).stdout.strip()
        assert all(version.split(".")[:2] == ["3", "13"] for version in versions.values()), versions
        print("Python versions in the Debian 13 reference deployment:", versions)
        run("systemctl", "stop", EDITOR)
        assert run("docker", "inspect", "knxoh-editor", check=False).returncode
        run(*MANAGE, "remove")
        expect_systemd(EDITOR, "LoadState", "not-found")
        expect_systemd(GATEWAY, "LoadState", "not-found")
        assert sentinel.read_text() == "editor test data\n"
        assert state() == baseline
    finally:
        run("systemctl", "stop", EDITOR, GATEWAY, check=False)
        config.write_bytes(original_config)
        run("systemctl", "restart", "knxohui.service")
    print("Editor production checks passed (Debian 13, systemd, Docker, Gunicorn, Nginx/TLS)")


if __name__ == "__main__":
    main()
