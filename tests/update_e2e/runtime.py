"""Process-local network and service boundaries for Issue #144.

No application endpoint, queue, worker, release verifier or updater is replaced.
Only exact fixture URLs and a small set of privileged host operations are allowed.
This module lives outside the packaged application and is never installed by setup.
"""

from __future__ import annotations

import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def read_settings(root):
    root = Path(root).resolve(strict=True)
    if not (root / ".web-update-test-root").is_file():
        raise RuntimeError("Not an isolated Web update test root")
    return root, json.loads((root / "settings.json").read_text(encoding="utf-8"))


def record(root, name, value):
    with (root / name).open("a", encoding="utf-8") as output:
        output.write(json.dumps(value) + "\n")


class FixtureResponse(io.BytesIO):
    def __init__(self, path, url):
        payload = path.read_bytes()
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}
        self.url = url

    def geturl(self):
        return self.url


def install_boundaries(root):
    """Install adapters only inside fixture interpreters, including child venvs."""
    import requests

    root, settings = read_settings(root)
    mapping = json.loads((root / "network.json").read_text(encoding="utf-8"))
    original_open = urllib.request.OpenerDirector.open
    original_send = requests.sessions.Session.send
    original_run = subprocess.run

    def fixture_path(url):
        if url not in mapping:
            record(root, "boundary.jsonl", {"denied_url": url})
            raise RuntimeError(f"Unconfigured external URL: {url}")
        path = (root / "network" / mapping[url]).resolve(strict=True)
        path.relative_to(root / "network")
        record(root, "network.jsonl", {"url": url})
        return path

    def is_loopback(url):
        parsed = urlsplit(url)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
            and parsed.port == settings["port"]
        )

    def open_url(opener, request, *args, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if is_loopback(url):
            return original_open(opener, request, *args, **kwargs)
        return FixtureResponse(fixture_path(url), url)

    def send(session, request, **kwargs):
        if is_loopback(request.url):
            return original_send(session, request, **kwargs)
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response.request = request
        response._content = fixture_path(request.url).read_bytes()
        response.headers["Content-Type"] = "application/json"
        return response

    def run(command, *args, **kwargs):
        if isinstance(command, (list, tuple)) and command:
            executable = os.fspath(command[0])
            if Path(executable).name in {"sudo", "systemctl"}:
                command = [str(root / "bin" / Path(executable).name), *command[1:]]
        return original_run(command, *args, **kwargs)

    urllib.request.OpenerDirector.open = open_url
    requests.sessions.Session.send = send
    subprocess.run = run


def create_venv(root, destination):
    root, settings = read_settings(root)
    destination = Path(destination).resolve()
    destination.relative_to(root / "install" / "releases")
    # Dependencies are already installed in the disposable CI interpreter.
    # pip still runs for real, offline, against the actual requirements file.
    subprocess.run(
        [settings["python"], "-m", "venv", "--system-site-packages", str(destination)],
        check=True,
    )
    site_packages = next((destination / "lib").glob("python*/site-packages"))
    (site_packages / "sitecustomize.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
        "from runtime import install_boundaries\n"
        f"install_boundaries({str(root)!r})\n",
        encoding="utf-8",
    )
    # gunicorn is an actual installed package, with an entry point in this venv.
    gunicorn = destination / "bin/gunicorn"
    gunicorn.write_text(
        f"#!{destination}/bin/python\n" "from gunicorn.app.wsgiapp import run\n" "run()\n",
        encoding="utf-8",
    )
    gunicorn.chmod(0o755)


def spawn_server(root):
    app_dir = (root / "install/current").resolve(strict=True)
    with (root / "server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(app_dir / "venv/bin/python"), str(Path(__file__).resolve()), "serve", str(root)],
            cwd=app_dir,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    (root / "server.pid").write_text(str(process.pid), encoding="ascii")
    record(root, "processes.jsonl", {"pid": process.pid})
    return process


def serve(root):
    from flask import request

    root, settings = read_settings(root)
    app_dir = (root / "install/current").resolve(strict=True)
    sys.path.insert(0, str(app_dir))
    from web_ui.backend import updater

    # The setup readiness checks still inspect real files, all fixture-owned.
    updater._UPDATE_WORKER_UNIT = root / "knxohui-update.service"
    updater._UPDATE_WORKER_LAUNCHER = root / "launch_update.sh"
    updater._WEB_UI_LAUNCHER = root / "launch_web.sh"
    updater._SERVICE_UPDATE_HELPER = str(root / "service-helper")

    from web_ui.backend.app import app

    @app.before_request
    def candidate_health_boundary():
        if request.path != "/api/status":
            return None
        version = json.loads((app_dir / "version.json").read_text(encoding="utf-8"))
        if version["release_tag"] == settings["target_tag"]:
            (root / "candidate-health-observed").touch()
            if settings["fail_health"] or not (root / "allow-health").exists():
                return {"status": "starting"}, 503
        return None

    app.run(host="127.0.0.1", port=settings["port"], debug=False, use_reloader=False)


def stop_server(root):
    pid_file = root / "server.pid"
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text(encoding="ascii")), signal.SIGTERM)
        except ProcessLookupError:
            pass


def service_command(root, arguments):
    root, settings = read_settings(root)
    record(root, "services.jsonl", arguments)
    if (
        len(arguments) == 3
        and arguments[0] == "show"
        and arguments[1] in {"knxohui.service", "evcc.service", "openhab.service"}
        and arguments[2]
        == (
            "--property=LoadState,ActiveState,UnitFileState,ActiveEnterTimestamp,"
            "StateChangeTimestamp,InactiveEnterTimestamp"
        )
    ):
        active = arguments[1] == "knxohui.service"
        print(f"LoadState=loaded\nActiveState={'active' if active else 'inactive'}")
        print(f"UnitFileState={'enabled' if active else 'disabled'}")
        return 0
    if arguments == ["restart", "knxohui.service"]:
        stop_server(root)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket() as connection:
                if connection.connect_ex(("127.0.0.1", settings["port"])) != 0:
                    spawn_server(root)
                    return 0
            time.sleep(0.05)
        raise RuntimeError("Previous fixture server did not stop")
    if arguments in (
        ["is-active", "knxohui.service"],
        ["is-active", "evcc.service"],
        ["is-active", "openhab.service"],
    ):
        return 0 if arguments[1] == "knxohui.service" else 3
    record(root, "boundary.jsonl", {"denied_service": arguments})
    return 86


def sudo_command(root, arguments):
    root, settings = read_settings(root)
    record(root, "privileged.jsonl", arguments)
    if arguments == ["-n", "-l"] or arguments == [
        "-n",
        "-l",
        str(root / "service-helper"),
        "start-web-update",
    ]:
        print("systemctl restart knxohui.service is permitted")
        return 0
    if arguments == ["-n", str(root / "service-helper"), "start-web-update"]:
        with (root / "worker.log").open("a", encoding="utf-8") as log:
            process = subprocess.Popen(
                [settings["python"], str(Path(__file__).resolve()), "worker", str(root)],
                cwd=root,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            record(root, "processes.jsonl", {"pid": process.pid})
        return 0
    if arguments == ["-n", "/usr/local/sbin/knxohui-service-update", "provision-yaml"]:
        return 0
    if arguments and arguments[0] == "systemctl":
        return service_command(root, arguments[1:])
    record(root, "boundary.jsonl", {"denied_privilege": arguments})
    return 86


def main():
    command, raw_root, *arguments = sys.argv[1:]
    root, _settings = read_settings(raw_root)
    if command == "serve":
        serve(root)
    elif command == "venv":
        create_venv(root, arguments[0])
    elif command == "sudo":
        return sudo_command(root, arguments)
    elif command == "systemctl":
        return service_command(root, arguments)
    elif command == "worker":
        # Execute the shipped stable launcher, real worker and real update.sh.
        result = subprocess.run(["/bin/bash", str(root / "launch_update.sh")], check=False)
        (root / "worker-result.json").write_text(
            json.dumps({"returncode": result.returncode}), encoding="utf-8"
        )
        return result.returncode
    else:
        raise RuntimeError(f"Unexpected fixture command: {command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
