"""CLI version output must not require generator or configuration imports."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cli_help_advertises_version_option():
    result = subprocess.run(
        [sys.executable, str(ROOT / "knxproject_to_openhab.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr
    assert "--version" in result.stdout


def test_cli_version_exits_before_importing_generator_or_config(tmp_path):
    shutil.copy2(ROOT / "knxproject_to_openhab.py", tmp_path / "knxproject_to_openhab.py")
    shutil.copy2(ROOT / "knxoh_version.py", tmp_path / "knxoh_version.py")
    (tmp_path / "version.json").write_text(
        json.dumps({"release_tag": "v1.2.3", "commit_hash": "a" * 40}),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, str(tmp_path / "knxproject_to_openhab.py"), "--version"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "v1.2.3"
    assert "ModuleNotFoundError" not in result.stderr
