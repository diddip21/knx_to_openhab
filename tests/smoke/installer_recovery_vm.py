"""Destructive acceptance: ONLY the dedicated disposable Debian CI VM (#145)."""

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

REPO = Path.cwd().resolve()
REPORT = REPO / "test-results/installer-recovery"
BASE = Path("/opt/knx_to_openhab")
CONFIG = Path("/etc/knx_to_openhab")
DATA = Path("/var/lib/knx_to_openhab")
BACKUPS = Path("/var/backups/knx_to_openhab")
UNIT = "knxohui-backup-cleanup.service"
UNITS = ("knxohui.service", "knxohui-update.service", UNIT, "knxohui-backup-cleanup.timer")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def snapshot(paths):
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
        if path.is_file() and not path.is_symlink()
    }


def state():
    return {
        unit: command(
            "systemctl",
            "show",
            unit,
            "--property=LoadState,ActiveState,SubState,ActiveEnterTimestampMonotonic",
        )
        for unit in UNITS
    }


def repair(name, success):
    with (REPORT / f"{name}.log").open("w") as log:
        result = subprocess.run(
            ["bash", str(BASE / "install.sh"), "--repair"],
            env=os.environ | {"ALLOW_ROOT": "1"},
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=600,
            check=False,
        )
    contents = (REPORT / f"{name}.log").read_text()
    assert (result.returncode == 0) == success, (name, result.returncode)
    assert ("Setup completed successfully" in contents) == success
    return contents, result.returncode


def healthy():
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            with urlopen("http://127.0.0.1:8085/api/status", timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise AssertionError("Real systemd Web UI did not become healthy")


def main():
    assert os.environ.get("KNXOH_RUN_INSTALLER_VM") == "1"
    assert os.environ.get("CI") == os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.geteuid() == 0 and Path("/proc/1/comm").read_text().strip() == "systemd"
    release = Path("/etc/os-release").read_text()
    assert "ID=debian\n" in release and 'VERSION_ID="13"' in release
    assert not any(path.exists() for path in (BASE, CONFIG, DATA, BACKUPS))
    assert not Path("/usr/local/libexec/knx_to_openhab").exists()
    assert all("LoadState=not-found" in value for value in state().values())
    REPORT.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "rsync",
            "-a",
            "--exclude=.git",
            "--exclude=.venv",
            "--exclude=test-results",
            str(REPO) + "/",
            str(BASE) + "/",
        ],
        check=True,
    )
    config = json.loads((BASE / "web_ui/backend/config.json").read_text())
    config.update(bind_host="127.0.0.1", port=8085, openhab_path="/var/lib/knxoh-smoke/openhab")
    config["auth"] = {
        "enabled": True,
        "mode": "basic",
        "user": "smoke",
        "password": "synthetic-recovery-password-only",
    }
    config["jobs_dir"] = "var/lib/knx_to_openhab"
    config["backups_dir"] = "var/backups/knx_to_openhab"
    (BASE / "web_ui/backend/config.json").write_text(json.dumps(config))
    Path(config["openhab_path"]).mkdir(parents=True)
    legacy = BASE / "var/lib/knx_to_openhab"
    legacy.mkdir(parents=True)
    upload = legacy / "synthetic.knxproj"
    upload.write_bytes(b"synthetic upload\x00\xff\n")
    (legacy / "jobs.json").write_text(
        json.dumps(
            {
                "preserved": {
                    "id": "preserved",
                    "input": str(upload),
                    "status": "completed",
                    "files": [],
                    "name": "Synthetic recovery project",
                    "created": time.time(),
                }
            }
        )
    )
    legacy_backup = BASE / "var/backups/knx_to_openhab/preserved.bin"
    legacy_backup.parent.mkdir(parents=True)
    legacy_backup.write_bytes(b"synthetic backup\x00\xff\n")

    # Full CLI preflight must reject foreign/unmarked units without changing
    # service state, runtime data, accounts, helpers or any existing unit.
    collisions = []
    for location in (Path("/etc/systemd/system"), Path("/usr/lib/systemd/system")):
        collision = location / UNIT
        assert not collision.exists()
        collision.write_text(
            "[Unit]\nDescription=Foreign synthetic service\n"
            "[Service]\nExecStart=/bin/sleep infinity\n"
        )
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "start", UNIT], check=True)
        before_state = state()
        preserved = snapshot(
            [
                collision,
                *legacy.rglob("*"),
                legacy_backup,
                BASE / "web_ui/backend/config.json",
                BASE / "config.json",
            ]
        )
        log, status = repair(f"collision-{location.parts[1]}", False)
        assert "Refusing to replace" in log
        assert state() == before_state
        assert snapshot(map(Path, preserved)) == preserved
        assert not CONFIG.exists() and not Path("/usr/local/libexec/knx_to_openhab").exists()
        assert subprocess.run(["id", "knxohui"], capture_output=True).returncode != 0
        collisions.append({"location": str(collision), "exit": status, "unchanged": True})
        subprocess.run(["systemctl", "stop", UNIT], check=True)
        collision.unlink()
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "reset-failed", UNIT], check=False, capture_output=True)

    # Fail the REAL migration on an unsafe destination. Neither script is
    # modified or replaced. Remove only our injected conflict before retry.
    conflict = DATA / "jobs/synthetic.knxproj"
    conflict.parent.mkdir(parents=True)
    subprocess.run(["groupadd", "-r", "knxohui"], check=True)
    subprocess.run(
        ["useradd", "-r", "-g", "knxohui", "-s", "/usr/sbin/nologin", "knxohui"], check=True
    )
    for path in (DATA, conflict.parent):
        shutil.chown(path, user="knxohui", group="knxohui")
    managed = Path("/etc/systemd/system") / UNIT
    managed.write_text(
        "# Managed by knx_to_openhab installer\n[Service]\nExecStart=/bin/sleep infinity\n"
    )
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "start", UNIT], check=True)
    conflict.symlink_to("/dev/null")
    log, failed_status = repair("migration-failure", False)
    assert "Migrating configuration, jobs, staging data and backups" in log
    assert "Setup script failed" in log and "restoring services" in log
    assert "ActiveState=active" in state()[UNIT]
    assert upload.read_bytes() == b"synthetic upload\x00\xff\n"
    assert legacy_backup.read_bytes() == b"synthetic backup\x00\xff\n"
    with (DATA / "updater.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    conflict.unlink()
    repair("migration-retry", True)
    healthy()
    assert (DATA / "jobs/synthetic.knxproj").read_bytes() == b"synthetic upload\x00\xff\n"
    assert (BACKUPS / "preserved.bin").read_bytes() == b"synthetic backup\x00\xff\n"
    assert json.loads((DATA / "jobs/jobs.json").read_text())["preserved"]["input"] == str(
        DATA / "jobs/synthetic.knxproj"
    )
    paths = [
        CONFIG / "config.json",
        CONFIG / "secrets.env",
        CONFIG / "paths.env",
        DATA / "generator.json",
        DATA / "jobs/jobs.json",
        DATA / "jobs/synthetic.knxproj",
        BACKUPS / "preserved.bin",
    ]
    baseline = snapshot(paths)
    assert len(baseline) == len(paths)
    repeats = []
    for number in (1, 2):
        before = state()
        repair(f"repair-{number}", True)
        healthy()
        after = state()
        assert snapshot(paths) == baseline
        assert "ActiveState=active" in after["knxohui.service"]
        assert "ActiveState=active" in after["knxohui-backup-cleanup.timer"]
        with (DATA / "updater.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        repeats.append({"before": before, "after": after, "preserved": True})
    # Preserve the administrator's mask, matching the established #87 contract.
    # Full repair may repair other units, but must never unmask/start this timer.
    timer = "knxohui-backup-cleanup.timer"
    timer_path = Path("/etc/systemd/system") / timer
    timer_contents = timer_path.read_bytes()
    subprocess.run(["systemctl", "stop", timer], check=True)
    timer_path.unlink()
    subprocess.run(["systemctl", "mask", timer], check=True)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    assert timer_path.is_symlink() and os.readlink(timer_path) == "/dev/null"
    log, mask_status = repair("administrator-masked-timer", True)
    assert "Preserving the administrator-masked unit" in log
    assert timer_path.is_symlink() and os.readlink(timer_path) == "/dev/null"
    assert "LoadState=masked" in state()[timer]
    assert "ActiveState=inactive" in state()[timer]
    assert snapshot(paths) == baseline
    healthy()
    subprocess.run(["systemctl", "unmask", timer], check=True)
    timer_path.write_bytes(timer_contents)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "start", timer], check=True)
    (REPORT / "result.json").write_text(
        json.dumps(
            {
                "status": "passed",
                "os": release,
                "init": "systemd",
                "collisions": collisions,
                "migration_failure_exit": failed_status,
                "repeated_repairs": repeats,
                "administrator_mask": {"exit": mask_status, "preserved": True, "started": False},
                "preserved_sha256": baseline,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
