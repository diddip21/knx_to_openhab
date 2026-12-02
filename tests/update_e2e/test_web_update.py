"""Browser -> Flask -> queue -> shipped worker -> transactional updater acceptance."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import requests
from playwright.sync_api import expect

from scripts.build_release import _tracked_files, build_release
from tests.update_e2e.runtime import create_venv, spawn_server

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(__file__).with_name("runtime.py")
REPOSITORY = "diddip21/knx_to_openhab"
TARGET_TAG = "v1.4.0"
OLD_TAG = "v1.2.3"
pytestmark = [
    pytest.mark.ui,
    pytest.mark.timeout(180),
    pytest.mark.skipif(
        sys.platform != "linux" or os.environ.get("KNXOH_RUN_UPDATE_E2E") != "1",
        reason="opt-in Linux acceptance; run the isolated web-update CI job",
    ),
]


def wait_until(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for the real updater fixture")


def json_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def make_release(root):
    """Use current production files and the real builder in a local Git commit."""
    source = root / "source"
    source.mkdir()
    tracked = list(_tracked_files(ROOT))
    for relative, mode in tracked:
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
        target.chmod(mode & 0o777)
    (source / "VERSION").write_text(TARGET_TAG[1:] + "\n", encoding="utf-8")
    git = ["git", "-C", str(source)]
    subprocess.run([*git, "init", "--initial-branch=fixture"], check=True, capture_output=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run(
        [
            *git,
            "-c",
            "user.name=Update fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-m",
            "Synthetic update release",
        ],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_DATE": "2026-12-02T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-02T00:00:00Z",
        },
    )
    commit = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    tree = subprocess.check_output([*git, "rev-parse", "HEAD^{tree}"], text=True).strip()
    files = list(_tracked_files(source))
    manifest = []
    for relative, mode in files:
        content = (source / relative).read_bytes()
        blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
        manifest.append(
            {"path": relative.as_posix(), "mode": f"{mode:o}", "type": "blob", "sha": blob}
        )

    network = root / "network"
    network.mkdir()
    archive_path, checksum = build_release(source, TARGET_TAG[1:], network)
    source_archive = network / "source.tar.gz"
    with tarfile.open(source_archive, "w:gz") as archive:
        directory = tarfile.TarInfo("fixture-source")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        for relative, mode in files:
            content = (source / relative).read_bytes()
            member = tarfile.TarInfo(f"fixture-source/{relative}")
            member.mode = mode & 0o777
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))

    api = f"https://api.github.com/repos/{REPOSITORY}"
    assets = f"https://github.com/{REPOSITORY}/releases/download/{TARGET_TAG}"
    payloads = {
        f"{api}/releases/latest": {"tag_name": TARGET_TAG, "draft": False, "prerelease": False},
        f"{api}/commits/{TARGET_TAG}": {
            "sha": commit,
            "commit": {
                "committer": {"date": "2026-12-02T00:00:00Z"},
                "author": {"name": "Update fixture"},
                "message": "Synthetic update release",
            },
        },
        f"{api}/git/commits/{commit}": {"tree": {"sha": tree}},
        f"{api}/git/trees/{tree}?recursive=1": {"truncated": False, "tree": manifest},
    }
    mapping = {}
    for index, (url, payload) in enumerate(payloads.items()):
        filename = f"response-{index}.json"
        (network / filename).write_text(json.dumps(payload), encoding="utf-8")
        mapping[url] = filename
    mapping.update(
        {
            f"{assets}/{archive_path.name}": archive_path.name,
            f"{assets}/{checksum.name}": checksum.name,
            f"{api}/tarball/{commit}": source_archive.name,
        }
    )
    (root / "network.json").write_text(json.dumps(mapping), encoding="utf-8")
    return source, commit, mapping


@pytest.fixture
def installation(tmp_path, monkeypatch, request):
    if os.geteuid() != 0:
        pytest.fail("Run this acceptance job as root; production lock checks stay enabled")
    # Never accidentally use a real machine's installed stable maintenance helper.
    assert not Path("/usr/local/libexec/knx_to_openhab/maintenance_lock.sh").exists()
    root = tmp_path
    (root / ".web-update-test-root").touch()
    source, commit, mapping = make_release(root)
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        port = connection.getsockname()[1]
    settings = {
        "python": sys.executable,
        "port": port,
        "target_tag": TARGET_TAG,
        "fail_health": request.param,
        "commit": commit,
    }
    (root / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    old = root / "install/releases/previous"
    shutil.copytree(source, old, ignore=shutil.ignore_patterns(".git"))
    (old / "VERSION").write_text(OLD_TAG[1:] + "\n", encoding="utf-8")
    (root / "install/current").symlink_to("releases/previous", target_is_directory=True)
    (old / "version.json").write_text(
        json.dumps(
            {
                "release_tag": OLD_TAG,
                "commit_hash": "a" * 40,
                "commit_date": "2026-11-01T00:00:00Z",
                "commit_message": "Previous release",
            }
        ),
        encoding="utf-8",
    )
    for name in ("config", "data/jobs", "data/uploads", "backups", "openhab", "bin"):
        (root / name).mkdir(parents=True)
    (root / "config/config.json").write_text(
        json.dumps(
            {
                "auth": {"enabled": False, "user": "fixture", "mode": "basic"},
                "bind_host": "127.0.0.1",
                "port": port,
                "openhab_path": str(root / "openhab"),
                "retention": {"days": 36500, "max_backups": 50, "max_backups_size_mb": 500},
                "general": {"auto_place_unknown": True},
            }
        ),
        encoding="utf-8",
    )
    (root / "config/secrets.env").write_text(
        "KNXOH_SESSION_SECRET_B64="
        + base64.b64encode(b"synthetic-session-secret-00000000").decode()
        + "\nSYNTHETIC_KEEP=fixture-only\n",
        encoding="utf-8",
    )
    shutil.copyfile(ROOT / "config.json", root / "data/generator.json")
    (root / "data/jobs/jobs.json").write_text(
        json.dumps(
            {
                "preserved": {
                    "id": "preserved",
                    "status": "completed",
                    "files": [],
                    "name": "Synthetisches Testprojekt",
                    "created": 1796169600,
                }
            }
        ),
        encoding="utf-8",
    )
    (root / "data/uploads/synthetic.bin").write_bytes(b"synthetic upload\x00\xff\n")
    (root / "backups/existing.bin").write_bytes(b"existing backup\x00\xff\n")
    lock = root / "maintenance.lock"
    lock.touch()
    paths = {
        "KNXOH_INSTALL_DIR": root / "install",
        "KNXOH_CONFIG_DIR": root / "config",
        "KNXOH_DATA_DIR": root / "data",
        "KNXOH_BACKUP_DIR": root / "backups",
        "KNXOH_MAINTENANCE_LOCK_FILE": lock,
    }
    (root / "paths.env").write_text(
        "".join(f"{key}={shlex.quote(str(value))}\n" for key, value in paths.items()),
        encoding="utf-8",
    )
    for key, value in paths.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setenv("KNXOH_PATHS_FILE", str(root / "paths.env"))
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.delenv("FLASK_ENV", raising=False)
    monkeypatch.setenv("PYTHONPATH", str(old))
    for name in (
        "knxohui-update.service",
        "launch_update.sh",
        "launch_web.sh",
        "maintenance_lock.sh",
    ):
        shutil.copyfile(ROOT / "installer" / name, root / name)
    (root / "service-helper").write_text("fixture host boundary\n", encoding="utf-8")
    for name in ("sudo", "systemctl"):
        script = root / "bin" / name
        script.write_text(
            "#!/bin/sh\nexec "
            + shlex.join([sys.executable, str(RUNTIME), name, str(root)])
            + ' "$@"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
    python_shim = root / "bin/python3"
    python_shim.write_text(
        '#!/bin/sh\nif [ "$1" = -m ] && [ "$2" = venv ] && [ "$#" = 3 ]; then\n'
        "exec " + shlex.join([sys.executable, str(RUNTIME), "venv", str(root)]) + ' "$3"\n'
        "fi\nexec " + shlex.quote(sys.executable) + ' "$@"\n',
        encoding="utf-8",
    )
    python_shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(root / "bin") + os.pathsep + os.environ["PATH"])
    create_venv(root, old / "venv")
    preserved = {
        path: path.read_bytes()
        for directory in ("config", "data", "backups")
        for path in (root / directory).rglob("*")
        if path.is_file()
    }
    server = spawn_server(root)
    url = f"http://127.0.0.1:{port}"

    def ready():
        try:
            return requests.get(url + "/api/status", timeout=0.5).status_code == 200
        except requests.RequestException:
            return False

    try:
        wait_until(ready)
        yield root, url, preserved, mapping
    finally:
        processes_file = root / "processes.jsonl"
        if processes_file.exists():
            for entry in reversed(json_lines(processes_file)):
                try:
                    os.killpg(entry["pid"], signal.SIGTERM)
                except ProcessLookupError:
                    pass
        server.wait(timeout=10)
        # Only synthetic diagnostics are published, never config or backup payloads.
        reports = ROOT / "test-results" / request.node.name
        reports.mkdir(parents=True, exist_ok=True)
        for pattern in ("*.log", "*.jsonl", "worker-result.json"):
            for path in root.glob(pattern):
                shutil.copyfile(path, reports / path.name)
        if (root / "install/update.log").exists():
            shutil.copyfile(root / "install/update.log", reports / "update.log")


@pytest.mark.parametrize(
    "installation", [False, True], indirect=True, ids=["success", "health-rollback"]
)
def test_browser_update_through_transactional_worker(page, installation):
    root, url, preserved, mapping = installation
    responses = []
    page.on("response", lambda response: responses.append(response.url))
    page.goto(url)
    page.locator("#versionBadge").click()
    expect(page.locator("#dialogCurrentRelease")).to_have_text(OLD_TAG)
    expect(page.locator("#dialogLatestRelease")).to_have_text(TARGET_TAG)
    with page.expect_response(
        lambda response: response.url == url + "/api/version/update"
        and response.request.method == "POST"
    ) as posted:
        page.locator("#dialogUpdateBtn").click()
    assert posted.value.status == 200
    assert posted.value.json()["status"] == "updating"
    wait_until(lambda: (root / "candidate-health-observed").exists(), timeout=45)
    candidate = (root / "install/current").resolve()
    assert candidate.name != "previous"
    metadata = json.loads((candidate / "version.json").read_text(encoding="utf-8"))
    assert metadata["release_tag"] == TARGET_TAG
    expect(page.locator("#updateSuccessDialog[open]")).to_have_count(0)
    log_path = root / "install/update.log"
    assert "Update completed successfully!" not in log_path.read_text(encoding="utf-8")
    settings = json.loads((root / "settings.json").read_text(encoding="utf-8"))
    assert metadata["commit_hash"] == settings["commit"]
    if not settings["fail_health"]:
        (root / "allow-health").touch()
        expect(page.locator("#updateSuccessDialog[open]")).to_be_visible(timeout=30000)
    else:
        expect(page.locator("#updateLogContent")).to_contain_text(
            "Previous release restored and health check passed.", timeout=45000
        )
        expect(page.locator("#updateLogContent")).to_contain_text(
            "The updated service did not pass its health check."
        )
        expect(page.locator("#updateSuccessDialog[open]")).to_have_count(0)
    wait_until(lambda: (root / "worker-result.json").exists())
    result = json.loads((root / "worker-result.json").read_text(encoding="utf-8"))
    assert result["returncode"] == (1 if settings["fail_health"] else 0)
    version = requests.get(url + "/api/version", timeout=3).json()
    assert version["release_tag"] == (OLD_TAG if settings["fail_health"] else TARGET_TAG)
    active = (root / "install/current").resolve()
    assert (active == root / "install/releases/previous") == settings["fail_health"]
    if settings["fail_health"]:
        assert not candidate.exists()
    log = log_path.read_text(encoding="utf-8")
    request_id = posted.value.json()["message"].split("request_id=", 1)[1].split(")", 1)[0]
    assert f"Update queued for {TARGET_TAG} (request_id={request_id})." in log
    assert "Starting isolated updater" in log
    assert "Backup created and validated:" in log
    assert "Verified release staged at" in log
    if settings["fail_health"]:
        assert "Update completed successfully!" not in log
    else:
        assert log.index("Service health check passed") < log.index(
            "Update completed successfully!"
        )
        assert f"Update completed successfully! (request_id={request_id})" in log
        assert not (active / ".update-in-progress").exists()
    for path, content in preserved.items():
        assert path.read_bytes() == content, f"Existing user data changed: {path.relative_to(root)}"
    assert not (root / "data/update-request.json").exists()
    assert not (root / "data/update-request.running.json").exists()
    import fcntl

    for name in ("updater.lock", "update-request.lock"):
        with (root / "data" / name).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    backups = list((root / "backups").glob("pre-update-*.tar.gz"))
    assert len(backups) == 1
    with tarfile.open(backups[0]) as backup:
        for path, content in preserved.items():
            if path.is_relative_to(root / "backups"):
                continue
            prefix = "configuration" if path.is_relative_to(root / "config") else "runtime data"
            parent = root / ("config" if prefix == "configuration" else "data")
            member = backup.extractfile(f"{prefix}/{path.relative_to(parent).as_posix()}")
            assert member is not None
            assert member.read() == content
    assert {entry["url"] for entry in json_lines(root / "network.jsonl")} == set(mapping)
    assert not (root / "boundary.jsonl").exists(), "Unexpected host/network action attempted"
    assert any(value.endswith("/api/version/log") for value in responses)
    reports = (
        ROOT / "test-results" / f"update-{'rollback' if settings['fail_health'] else 'success'}"
    )
    reports.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(reports / "browser.png"), full_page=True)
    shutil.copyfile(log_path, reports / "update.log")
    (reports / "acceptance.json").write_text(
        json.dumps(
            {
                "result": "passed",
                "scenario": "health-rollback" if settings["fail_health"] else "success",
                "request_id": request_id,
                "worker_exit": result["returncode"],
                "active_release": version["release_tag"],
                "selected_commit": settings["commit"],
                "preserved_files": {
                    path.relative_to(root).as_posix(): hashlib.sha256(content).hexdigest()
                    for path, content in preserved.items()
                },
                "new_backups": len(backups),
                "queue_cleared": True,
                "locks_released": True,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
