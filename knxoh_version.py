"""Resolve a user-facing application version without importing the generator."""

import json
import re
import subprocess
from pathlib import Path
from typing import Optional

_SEMVER_PATTERN = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")


def _valid_semver(value: str, *, require_tag_prefix: bool) -> bool:
    if require_tag_prefix:
        if not value.startswith("v"):
            return False
        value = value[1:]

    match = _SEMVER_PATTERN.fullmatch(value)
    if match is None:
        return False

    prerelease = match.group(4)
    if prerelease:
        for identifier in prerelease.split("."):
            if identifier.isdigit() and len(identifier) > 1 and identifier.startswith("0"):
                return False
    return True


def _read_release_tag(version_file: Path) -> Optional[str]:
    try:
        metadata = json.loads(version_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None

    if not isinstance(metadata, dict):
        return None
    commit_hash = metadata.get("commit_hash")
    if not isinstance(commit_hash, str) or not re.fullmatch(r"[0-9a-f]{40}", commit_hash):
        return None
    release_tag = metadata.get("release_tag")
    if not isinstance(release_tag, str) or not _valid_semver(release_tag, require_tag_prefix=True):
        return None
    return release_tag


def _run_git(app_dir: Path, *args: str) -> Optional[str]:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=app_dir,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def get_version_display(app_dir: Path) -> str:
    """Return the installed release tag or an honest development fallback."""
    app_dir = Path(app_dir)
    version_file = app_dir / "version.json"
    if version_file.exists():
        release_tag = _read_release_tag(version_file)
        return release_tag if release_tag is not None else "Version unknown"

    git_dir = _run_git(app_dir, "rev-parse", "--git-dir")
    if git_dir is not None:
        release_tag = _run_git(app_dir, "describe", "--tags", "--exact-match", "HEAD")
        if release_tag and _valid_semver(release_tag, require_tag_prefix=True):
            return release_tag

        commit_hash = _run_git(app_dir, "rev-parse", "--short=7", "HEAD")
        if commit_hash and _COMMIT_PATTERN.fullmatch(commit_hash):
            return f"Development build · {commit_hash}"
        return "Development build"

    try:
        version = (app_dir / "VERSION").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "Version unknown"
    if not _valid_semver(version, require_tag_prefix=False):
        return "Version unknown"
    return f"v{version}"
