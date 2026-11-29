"""Tests for displaying the installed KNX to openHAB release version."""

import importlib
import importlib.util
import json
import subprocess
from pathlib import Path


def _version_display(app_dir: Path) -> str:
    spec = importlib.util.find_spec("knxoh_version")
    assert spec is not None, "knxoh_version resolver has not been implemented"
    module = importlib.import_module("knxoh_version")
    return module.get_version_display(app_dir)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    return result.stdout.strip()


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "--initial-branch=main")
    _git(path, "config", "user.name", "Version display test")
    _git(path, "config", "user.email", "version-test@example.invalid")
    (path / "tracked.txt").write_text("version fixture\n", encoding="utf-8")
    _git(path, "add", "tracked.txt")
    _git(path, "commit", "-m", "version fixture")


def test_version_display_uses_transactional_release_metadata(tmp_path):
    (tmp_path / "version.json").write_text(
        json.dumps({"release_tag": "v1.2.3", "commit_hash": "a" * 40}),
        encoding="utf-8",
    )

    assert _version_display(tmp_path) == "v1.2.3"


def test_version_display_preserves_prerelease_and_build_metadata(tmp_path):
    (tmp_path / "version.json").write_text(
        json.dumps({"release_tag": "v1.5.0-rc.1+build.2", "commit_hash": "a" * 40}),
        encoding="utf-8",
    )

    assert _version_display(tmp_path) == "v1.5.0-rc.1+build.2"


def test_version_display_uses_an_exact_git_tag(tmp_path):
    _make_git_repo(tmp_path)
    _git(tmp_path, "tag", "v1.2.3")

    assert _version_display(tmp_path) == "v1.2.3"


def test_version_display_marks_untagged_checkout_as_development(tmp_path):
    _make_git_repo(tmp_path)
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="ascii")
    short_hash = _git(tmp_path, "rev-parse", "--short=7", "HEAD")

    assert _version_display(tmp_path) == f"Development build · {short_hash}"


def test_version_display_uses_version_file_without_git_metadata(tmp_path):
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="ascii")

    assert _version_display(tmp_path) == "v1.2.3"


def test_version_display_fails_closed_for_invalid_active_metadata(tmp_path):
    (tmp_path / "version.json").write_text(
        json.dumps({"release_tag": "main", "commit_hash": "a" * 40}),
        encoding="utf-8",
    )
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="ascii")

    assert _version_display(tmp_path) == "Version unknown"


def test_version_display_fails_closed_for_invalid_transactional_commit_hash(tmp_path):
    (tmp_path / "version.json").write_text(
        json.dumps({"release_tag": "v1.2.3", "commit_hash": "invalid"}),
        encoding="utf-8",
    )

    assert _version_display(tmp_path) == "Version unknown"
