"""Check the optional editor's DietPi package provisioning without host changes."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[1] / "installer/editor/dietpi-dependencies.sh"
pytestmark = pytest.mark.skipif(
    os.name != "posix" or shutil.which("bash") is None, reason="Bash is required"
)


@pytest.mark.parametrize("already_installed", [False, True])
def test_dietpi_editor_installs_only_missing_dependencies(tmp_path, already_installed):
    log = tmp_path / "packages.log"
    for binary in ("systemctl", "apt-get", "dietpi-software", "python3"):
        binary_path = tmp_path / binary
        binary_path.write_text(
            "#!/bin/sh\nname=${0##*/}\n"
            'if [ "$name" = python3 ]; then exit "$ALREADY_INSTALLED_STATUS"; fi\n'
            'if [ "$name" = systemctl ] && [ "$1" = show ]; then echo "$DOCKER_UNIT"; exit 0; fi\n'
            'printf "%s %s\\n" "$name" "$*" >> "$PACKAGE_LOG"\n',
            encoding="utf-8",
        )
        binary_path.chmod(0o755)
    docker = tmp_path / "docker"
    if already_installed:
        docker.touch(mode=0o755)
    result = subprocess.run(
        [
            "bash",
            "-ec",
            'source "$1"; fail() { echo "$*" >&2; exit 1; }; '
            'prepare_editor_dietpi_dependencies "$2" "$3" "$4"',
            "editor-dietpi",
            str(HELPER),
            str(tmp_path / "dietpi-software"),
            str(docker),
            str(tmp_path / "python3"),
        ],
        env=os.environ
        | {
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_UNIT": "loaded" if already_installed else "not-found",
            "ALREADY_INSTALLED_STATUS": "0" if already_installed else "1",
            "PACKAGE_LOG": str(log),
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    if already_installed:
        assert not log.exists()
    else:
        assert log.read_text(encoding="utf-8").splitlines() == [
            "dietpi-software install 162",
            "systemctl start docker.service",
            "apt-get update -qq",
            "apt-get install -y --no-install-recommends -- python3-aiohttp",
        ]
