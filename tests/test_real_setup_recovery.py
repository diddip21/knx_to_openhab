"""Execute the real setup and migration with allowlisted, isolated host operations."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from web_ui.backend.auth import verify_password
from web_ui.backend.storage import load_config

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or os.geteuid() != 0 or shutil.which("bash") is None,
    reason="real setup lock validation requires root-owned Linux temporary paths",
)


def executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize(
    "entry_point,fault",
    [("setup", fault) for fault in ("helpers", "migration", "restart")]
    + [("cli", fault) for fault in ("helpers", "migration", "restart", "packages")],
)
def test_real_setup_restores_services_and_repairs_after_failure(
    tmp_path, monkeypatch, entry_point, fault
):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copytree(ROOT / "installer", source / "installer")
    shutil.copytree(ROOT / "web_ui", source / "web_ui")
    shutil.copy2(ROOT / "config.json", source / "config.json")
    base, config, data, backups = [tmp_path / name for name in ("app", "config", "data", "backups")]
    shutil.copytree(source / "web_ui", base / "web_ui")
    if entry_point == "cli":
        shutil.copytree(source / "installer", base / "installer")
        shutil.copy2(ROOT / "install.sh", base / "install.sh")
    (base / "config.json").write_text('{"rules":"custom"}\n')
    web_config = base / "web_ui/backend/config.json"
    web_config.write_text(
        json.dumps(
            {
                "jobs_dir": "var/lib/knx_to_openhab",
                "backups_dir": "var/backups/knx_to_openhab",
                "auth": {"enabled": True, "user": "tester", "password": "synthetic-secret"},
            }
        )
    )
    legacy_jobs = base / "var/lib/knx_to_openhab"
    legacy_jobs.mkdir(parents=True)
    upload = legacy_jobs / "upload.knxproj"
    upload.write_bytes(b"synthetic upload")
    (legacy_jobs / "jobs.json").write_text(json.dumps({"job-1": {"input": str(upload)}}))
    legacy_backups = base / "var/backups/knx_to_openhab"
    legacy_backups.mkdir(parents=True)
    (legacy_backups / "job-1.tar.gz").write_bytes(b"synthetic backup")
    venv = base / "venv/bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(sys.executable)
    lock = tmp_path / "locks/maintenance.lock"
    lock.parent.mkdir(mode=0o750)
    os.chown(lock.parent, 0, 997)
    lock.touch(mode=0o640)
    os.chown(lock, 0, 997)
    registry = tmp_path / "registry/paths.env"
    registry.parent.mkdir()
    registry.write_text(
        "# Managed by installer/setup.sh; do not edit by hand.\n"
        + "".join(
            f"{key}='{value}'\n"
            for key, value in {
                "KNXOH_INSTALL_DIR": base,
                "KNXOH_CONFIG_DIR": config,
                "KNXOH_DATA_DIR": data,
                "KNXOH_BACKUP_DIR": backups,
                "KNXOH_MAINTENANCE_LOCK_FILE": lock,
            }.items()
        )
    )
    for path in ("etc/systemd/system", "usr/local/sbin"):
        (tmp_path / "host" / path).mkdir(parents=True)
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    initial_active = ["knxohui.service", "knxohui-backup-cleanup.timer"]
    (tmp_path / "active.json").write_text(json.dumps(initial_active))
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    adapter = (ROOT / "tests/fixtures/setup_host.py").read_text()
    executable(fake_bin / "sudo", f"#!{sys.executable}\n" + adapter)
    executable(
        fake_bin / "getent",
        "#!/bin/sh\n"
        'case "$1:$2" in\n'
        "  passwd:knxohui) echo 'knxohui:x:997:997:KNX to OpenHAB:/var/lib/knxohui:/usr/sbin/nologin' ;;\n"
        "  group:knxohui) echo 'knxohui:x:997:' ;;\n"
        "  group:openhab) echo 'openhab:x:998:knxohui' ;;\n"
        "  *) exit 2 ;;\n"
        "esac\n",
    )
    executable(fake_bin / "id", "#!/bin/sh\necho 997\n")
    executable(
        fake_bin / "dpkg-query",
        "#!/bin/sh\n"
        'if [ "$SETUP_FAULT" = packages ] && [ "$4" = python3-venv ]; then exit 1; fi\n'
        "printf 'installed\\n'\n",
    )
    config.mkdir()
    secrets = config / "secrets.env"
    secret_bytes = b"SYNTHETIC_KEEP=installer-recovery-only\n"
    secrets.write_bytes(secret_bytes)
    env = os.environ | {
        "ALLOW_ROOT": "1",
        "KNXOH_INSTALL_DIR": str(base),
        "KNXOH_CONFIG_DIR": str(config),
        "TMPDIR": str(temporary),
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "SETUP_SANDBOX": str(tmp_path),
        "KNXOH_PATHS_FILE": str(registry),
        "KNXOH_MAINTENANCE_LOCK_FILE": str(lock),
    }

    def repair(selected_fault):
        return subprocess.run(
            (
                ["bash", str(base / "install.sh"), "--repair"]
                if entry_point == "cli"
                else ["bash", str(source / "installer/setup.sh")]
            ),
            env=env | {"SETUP_FAULT": selected_fault},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )

    first = repair(fault)
    assert (
        first.returncode == {"helpers": 71, "migration": 1, "restart": 73, "packages": 1}[fault]
    ), (first.stdout + first.stderr)
    if fault == "packages":
        assert "APT failed to install python3-venv" in first.stdout
        assert "Running setup script" not in first.stdout
        assert "Setup completed successfully" not in first.stdout
        assert not (tmp_path / "host/usr/local/libexec").exists()
    else:
        assert "restoring services" in first.stderr, first.stdout + first.stderr
        assert (tmp_path / "host/usr/local/libexec/knx_to_openhab/launch_web.sh").is_file()
        if entry_point == "cli":
            assert f"Setup script failed (status {first.returncode})" in first.stdout
    assert secrets.read_bytes().startswith(secret_bytes)
    assert sorted(json.loads((tmp_path / "active.json").read_text())) == sorted(initial_active)
    for path in (upload, data / "jobs/upload.knxproj"):
        if path.exists():
            assert path.read_bytes() == b"synthetic upload"
    assert upload.exists() or (data / "jobs/upload.knxproj").exists()
    surviving_backup = legacy_backups / "job-1.tar.gz"
    if not surviving_backup.exists():
        surviving_backup = backups / "job-1.tar.gz"
    assert surviving_backup.read_bytes() == b"synthetic backup"
    generator_config = data / "generator.json"
    preserved_rules = generator_config if generator_config.exists() else base / "config.json"
    assert json.loads(preserved_rules.read_text()) == {"rules": "custom"}

    second = repair("")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Installation complete" in second.stdout
    if entry_point == "cli":
        assert "Setup completed successfully" in second.stdout
        assert "installed successfully" in second.stdout
    assert secrets.read_bytes().startswith(secret_bytes)
    assert sorted(json.loads((tmp_path / "active.json").read_text())) == sorted(initial_active)
    assert (data / "jobs/upload.knxproj").read_bytes() == b"synthetic upload"
    assert (backups / "job-1.tar.gz").read_bytes() == b"synthetic backup"
    assert json.loads(generator_config.read_text()) == {"rules": "custom"}
    assert json.loads((data / "jobs/jobs.json").read_text())["job-1"]["input"] == str(
        data / "jobs/upload.knxproj"
    )
    for key, value in {"INSTALL": base, "CONFIG": config, "DATA": data, "BACKUP": backups}.items():
        monkeypatch.setenv(f"KNXOH_{key}_DIR", str(value))
    monkeypatch.setenv("KNXOH_PATHS_FILE", str(registry))
    assert verify_password(load_config(base)["auth"]["password_hash"], "synthetic-secret")
    import fcntl

    for path in (lock, data / "updater.lock"):
        with path.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
