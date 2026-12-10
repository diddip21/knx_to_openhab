"""Lifecycle controls for the disposable Debian/openHAB catalog VM only."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from tests.smoke.catalog import MANAGED_FILES
from tests.smoke.openhab_log_guard import LOG_FILES, check_since, snapshot
from tests.smoke.verify_openhab_rest import fetch

USERDATA = Path("/var/lib/openhab")
RUNTIME = Path("/usr/share/openhab/runtime")
EXTENDERS = {
    "org.ops4j.pax.web.pax-web-extender-whiteboard",
    "org.ops4j.pax.web.pax-web-extender-war",
}
WHITEBOARD = "org.ops4j.pax.web.pax-web-extender-whiteboard"


def require_vm():
    assert os.environ.get("CI") == os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.name == "posix" and os.geteuid() == 0
    assert Path("/proc/1/comm").read_text().strip() == "systemd"
    release = Path("/etc/os-release").read_text()
    assert re.search(r"^ID=debian$", release, re.M)
    assert re.search(r'^VERSION_ID="?13"?$', release, re.M)


def write_report(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def seed_cold_cache(userdata=USERDATA):
    """Avoid the launcher's temporary bootstrap JVM sharing a cold OSGi cache.

    This is an empty *fresh VM* cache, never a cache reset or repair of live data.
    Equinox builds it normally in the one systemd-owned JVM. See the upstream
    launcher references and limitations in RUNTIME_CI_LIFECYCLE.md.
    """
    cache = userdata / "cache/org.eclipse.osgi"
    cache.mkdir(parents=True, exist_ok=False)
    return cache


def console(command):
    karaf_environment = {
        "OPENHAB_HOME": "/usr/share/openhab",
        "OPENHAB_CONF": "/etc/openhab",
        "OPENHAB_USERDATA": USERDATA.as_posix(),
        "KARAF_HOME": RUNTIME.as_posix(),
        "KARAF_BASE": USERDATA.as_posix(),
        "KARAF_DATA": USERDATA.as_posix(),
        "KARAF_ETC": (USERDATA / "etc").as_posix(),
    }
    result = subprocess.run(
        [
            "sudo",
            "-u",
            "openhab",
            "env",
            *(key + "=" + value for key, value in karaf_environment.items()),
            str(RUNTIME / "bin/client"),
            "-u",
            "openhab",
            "-p",
            "habopen",
            "-r",
            "3",
            "-b",
        ],
        input=command + "\n",
        text=True,
        capture_output=True,
        timeout=60,
        env=os.environ.copy(),
    )
    output = result.stdout + result.stderr
    if (
        result.returncode
        or "Error executing command" in output
        or "Error stopping bundle" in output
    ):
        raise AssertionError(f"Karaf lifecycle command failed: {output}")
    return output


def bundle_rows(output):
    rows = {}
    for line in output.splitlines():
        columns = [column.strip() for column in re.split(r"[|│]", line)]
        if len(columns) >= 5 and columns[0].isdigit():
            rows[columns[-1]] = {"id": int(columns[0]), "state": columns[1], "version": columns[-2]}
    assert rows, "Karaf returned no parseable bundle inventory"
    return rows


def prepare_stop(reports, label):
    """Transiently stop Pax Web extenders while no other bundle is stopping.

    Their asynchronous STOPPED listener can otherwise submit to an already
    terminated executor during framework shutdown (Pax Web 8.0.35). The transient
    flag preserves auto-start at the next real systemd start. No log exception
    or alternative application deploy/rollback path is used.
    """
    require_vm()
    report = {"status": "failed"}
    try:
        report["before_console"] = console("bundle:list -s -t 0 --no-ellipsis")
        before = bundle_rows(report["before_console"])
        report["before"] = before
        assert before.get(WHITEBOARD, {}).get("state") == "Active", "Whiteboard is not active"
        targets = {
            name: row
            for name, row in before.items()
            if name in EXTENDERS and row["state"] == "Active"
        }
        command = "bundle:stop -t " + " ".join(str(row["id"]) for row in targets.values())
        report["command"] = command
        report["console"] = console(command)
        report["after_console"] = console("bundle:list -s -t 0 --no-ellipsis")
        after = bundle_rows(report["after_console"])
        report["after"] = after
        for name in targets:
            assert after.get(name, {}).get("state") == "Resolved", f"Extender did not stop: {name}"
        report["status"] = "passed"
    finally:
        write_report(reports / f"{label}-runtime-stop.json", report)


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(reports, label):
    """Keep package/source/cache identities; no auth storage or personal inputs."""
    report = {
        "packages": subprocess.check_output(
            ["dpkg-query", "-W", "-f=${Package} ${Version}\\n", "openhab", "openhab-addons"],
            text=True,
        ),
        "files": [],
    }
    sources = [RUNTIME / "bin/karaf", *Path("/usr/share/openhab/addons").glob("*.kar")]
    sources += list((USERDATA / "cache/org.eclipse.osgi").glob("*/0/bundleFile"))
    for path in sources:
        if not path.is_file():
            continue
        record = {
            "path": str(path),
            "size": path.stat().st_size,
            "sha256": file_digest(path),
        }
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                if "META-INF/MANIFEST.MF" in archive.namelist():
                    manifest = archive.read("META-INF/MANIFEST.MF").decode(
                        "utf-8", errors="replace"
                    )
                    record["bundle_headers"] = [
                        line
                        for line in manifest.splitlines()
                        if line.startswith(
                            ("Bundle-ManifestVersion:", "Bundle-SymbolicName:", "Bundle-Version:")
                        )
                    ]
        report["files"].append(record)
    report["service"] = subprocess.check_output(
        [
            "systemctl",
            "show",
            "openhab",
            "-p",
            "MainPID,InvocationID,ActiveState,SubState,ExecMainStartTimestamp,TimeoutStopUSec",
        ],
        text=True,
    )
    write_report(reports / f"runtime-{label}.json", report)


def observe_jvms():
    pids = []
    for value in (
        Path("/sys/fs/cgroup/system.slice/openhab.service/cgroup.procs").read_text().split()
    ):
        try:
            command = Path("/proc", value, "cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            continue
        if b"org.apache.karaf.main.Main" in command:
            pids.append(int(value))
    return sorted(pids)


def public_fetch(endpoint):
    with urlopen("http://127.0.0.1:8080/rest" + endpoint, timeout=5) as response:
        return json.load(response)


def start(reports, timeout=600):
    """Observe the whole first startup, including errors before REST readiness."""
    for path in LOG_FILES:
        if not path.exists():
            path.touch(exist_ok=False)
            shutil.chown(path, user="openhab", group="openhab")
    baseline = snapshot()
    diagnostic = {"status": "failed", "jvm_observations": []}
    try:
        subprocess.run(["systemctl", "enable", "--now", "openhab"], check=True, timeout=60)
        deadline = time.monotonic() + timeout
        authenticated = False
        pre_auth_stable = None
        stable = None
        previous_activity = None
        while time.monotonic() < deadline:
            check_since(
                baseline,
                "startup",
                reports / "startup-logs.json",
                empty_models=[Path("/etc/openhab") / name for name in MANAGED_FILES],
            )
            pids = observe_jvms()
            diagnostic["jvm_observations"].append({"pids": pids})
            assert len(pids) <= 1, "Concurrent openHAB JVMs share the Equinox cache"
            try:
                activity = [
                    line
                    for line in LOG_FILES[0].read_text().splitlines()
                    if "FeatureInstaller" in line or "Starting openHAB" in line
                ][-20:]
                if activity != previous_activity:
                    stable = pre_auth_stable = None
                    previous_activity = activity
                diagnostic["startup_activity"] = activity
                if not authenticated:
                    # Do not initialize the auth servlet while addon installation
                    # can still refresh REST/DS services. Observe public read-only
                    # binding readiness first; authentication remains mandatory
                    # for the subsequent readiness and all catalog operations.
                    types = public_fetch("/thing-types/knx:ip")
                    telegram = public_fetch("/thing-types/telegram:telegramBot")
                    assert types["UID"] == "knx:ip"
                    assert telegram["UID"] == "telegram:telegramBot"
                    if pre_auth_stable is None:
                        pre_auth_stable = time.monotonic()
                    diagnostic["pre_auth_stable_seconds"] = time.monotonic() - pre_auth_stable
                    if diagnostic["pre_auth_stable_seconds"] < 30:
                        write_report(reports / "readiness.json", diagnostic)
                        time.sleep(1)
                        continue
                    result = subprocess.run(
                        [
                            sys.executable,
                            "tests/smoke/create_openhab_admin.py",
                            os.environ["OPENHAB_SMOKE_USER"],
                            os.environ["OPENHAB_SMOKE_PASSWORD"],
                        ],
                        text=True,
                        capture_output=True,
                        timeout=150,
                    )
                    (reports / "admin-signup.log").write_text(result.stdout + result.stderr)
                    assert result.returncode == 0, "Admin bootstrap failed"
                    authenticated = True
                diagnostic["addon_configuration"] = fetch("/services/org.openhab.addons/config")
                types = fetch("/thing-types/knx:ip")
                addons = {name: fetch("/addons/binding-" + name) for name in ("knx", "telegram")}
                diagnostic.update(thing_type=types, addons=addons)
                assert types["UID"] == "knx:ip"
                assert all(addon["installed"] is True for addon in addons.values())
                fetch("/links")
                if stable is None:
                    stable = time.monotonic()
                diagnostic["stable_seconds"] = time.monotonic() - stable
                if diagnostic["stable_seconds"] >= 30:
                    diagnostic["status"] = "passed"
                    break
            except (
                HTTPError,
                URLError,
                TimeoutError,
                ConnectionError,
                AssertionError,
                KeyError,
            ) as error:
                diagnostic["last_error"] = repr(error)
                stable = pre_auth_stable = None
            write_report(reports / "readiness.json", diagnostic)
            time.sleep(1)
        else:
            raise AssertionError("Authenticated REST and required bindings never became ready")
        check_since(
            baseline,
            "startup",
            reports / "startup-logs.json",
            empty_models=[Path("/etc/openhab") / name for name in MANAGED_FILES],
        )
    except BaseException:
        diagnostic["status"] = "failed"
        raise
    finally:
        baseline.close()
        write_report(reports / "readiness.json", diagnostic)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "start", "collect"])
    parser.add_argument("reports", type=Path)
    args = parser.parse_args()
    require_vm()
    if args.action == "prepare":
        assert subprocess.run(["systemctl", "is-active", "--quiet", "openhab"]).returncode != 0
        cache = seed_cold_cache()
        shutil.chown(cache, user="openhab", group="openhab")
        write_report(
            args.reports / "cold-cache.json",
            {
                "path": str(cache),
                "initially_empty": not any(cache.iterdir()),
                "mode": "single-systemd-jvm",
            },
        )
        inventory(args.reports, "before-start")
    elif args.action == "start":
        start(args.reports)
        inventory(args.reports, "ready")
    else:
        inventory(args.reports, "exit")


if __name__ == "__main__":
    main()
