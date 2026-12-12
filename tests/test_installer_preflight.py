"""Host checks that must stop the installer before system changes."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"
pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None,
    reason="the installer preflight requires Linux and Bash",
)


def _executable(path, contents):
    path.write_text(contents, encoding="utf-8")
    path.chmod(0o755)


def _environment(tmp_path, *, python_version="3.13", free_kib=1048576):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _executable(
        fake_bin / "python3",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-c" ]; then printf "%s\\n" "$PREFLIGHT_PYTHON_VERSION"; exit 0; fi\n'
        'exec "$PREFLIGHT_REAL_PYTHON" "$@"\n',
    )
    _executable(
        fake_bin / "df",
        "#!/bin/sh\n"
        'printf "%s\\n" "$2" >> "$PREFLIGHT_DF_LOG"\n'
        "printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'\n"
        'printf "/dev/test 99999999 0 %s 0%% /\\n" "$PREFLIGHT_FREE_KIB"\n',
    )
    _executable(
        fake_bin / "stat",
        "#!/bin/sh\n"
        'if [ "$2" = "%d" ]; then printf "1\\n"; exit 0; fi\n'
        'if [ "$4" = "$PREFLIGHT_SERVICE_WRITABLE_DIR" ] || [ "$4" = "$PREFLIGHT_UNTRUSTED_PARENT" ]; then printf "1001 755 1\\n"; else printf "0 755 1\\n"; fi\n',
    )
    _executable(
        fake_bin / "sudo",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "mktemp" ]; then\n'
        '    printf "%s\\n" "$3" > "$PREFLIGHT_PROBE_TEMPLATE_LOG"\n'
        '    probe_root="$(command mktemp -d "$3")" || exit $?\n'
        '    printf "%s\\n" "$probe_root" > "$PREFLIGHT_PROBE_ROOT_LOG"\n'
        '    chmod 000 "$probe_root"\n'
        '    printf "%s\\n" "$probe_root"\n'
        "    exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "rm" ]; then\n'
        '    if [ -f "$PREFLIGHT_PROBE_ROOT_LOG" ]; then chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"; fi\n'
        "    shift\n"
        '    exec /bin/rm "$@"\n'
        "fi\n"
        'printf "called\\n" >> "$PREFLIGHT_SUDO_LOG"\n'
        "exit 99\n",
    )
    environment = os.environ.copy()
    environment.update(
        {
            "ALLOW_ROOT": "1",
            "KNXOH_INSTALL_DIR": str(tmp_path / "not-created" / "install"),
            "KNXOH_CONFIG_DIR": str(tmp_path / "config"),
            "PATH": f"{fake_bin}{os.pathsep}{environment['PATH']}",
            "PREFLIGHT_PYTHON_VERSION": python_version,
            "PREFLIGHT_REAL_PYTHON": sys.executable,
            "PREFLIGHT_FREE_KIB": str(free_kib),
            "PREFLIGHT_DF_LOG": str(tmp_path / "df.log"),
            "PREFLIGHT_SUDO_LOG": str(tmp_path / "sudo.log"),
            "PREFLIGHT_PROBE_TEMPLATE_LOG": str(tmp_path / "probe-template.log"),
            "PREFLIGHT_PROBE_ROOT_LOG": str(tmp_path / "probe-root.log"),
        }
    )
    return environment


@pytest.mark.parametrize("option", ["--help", "--cancel"])
def test_help_and_cancel_work_without_python(tmp_path, option):
    environment = _environment(tmp_path)
    (tmp_path / "bin" / "python3").unlink()
    _executable(tmp_path / "bin" / "cat", '#!/bin/sh\nexec /bin/cat "$@"\n')
    environment["PATH"] = str(tmp_path / "bin")

    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), option],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "sudo.log").exists()


def test_missing_python_has_explicit_error_before_path_resolution(tmp_path):
    environment = _environment(tmp_path)
    (tmp_path / "bin" / "python3").unlink()
    environment["PATH"] = str(tmp_path / "bin")
    environment.pop("KNXOH_INSTALL_DIR")
    environment.pop("KNXOH_CONFIG_DIR")

    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), "--install"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "python3 was not found" in result.stdout + result.stderr
    assert not (tmp_path / "sudo.log").exists()


def test_unsupported_python_stops_before_sudo(tmp_path):
    environment = _environment(tmp_path, python_version="3.12")

    result = subprocess.run(
        ["bash", str(INSTALLER), "--install"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "Python 3.13 or newer is required" in result.stdout + result.stderr
    assert not (tmp_path / "sudo.log").exists()


def test_sudo_python_must_meet_installer_minimum(tmp_path):
    environment = _environment(tmp_path)
    environment["PREFLIGHT_SUDO_PYTHON_VERSION"] = "3.12"
    _executable(
        tmp_path / "bin" / "sudo",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "python3" ]; then printf "%s\\n" "$PREFLIGHT_SUDO_PYTHON_VERSION"; exit 0; fi\n'
        'printf "called\\n" >> "$PREFLIGHT_SUDO_LOG"\n'
        "exit 99\n",
    )

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; check_sudo_installer_python', "preflight", str(INSTALLER)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "must be available through sudo as python3" in result.stdout + result.stderr


def test_unsupported_python_is_rejected_before_reading_saved_paths(tmp_path):
    environment = _environment(tmp_path, python_version="3.12")
    environment.pop("KNXOH_INSTALL_DIR")
    environment.pop("KNXOH_CONFIG_DIR")
    paths_file = tmp_path / "paths.env"
    paths_file.write_text("KNXOH_INSTALL_DIR='unterminated\n", encoding="utf-8")
    environment["KNXOH_PATHS_FILE"] = str(paths_file)

    result = subprocess.run(
        ["bash", str(INSTALLER), "--install"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "Python 3.13 or newer is required" in result.stdout + result.stderr
    assert "No closing quotation" not in result.stderr
    assert not (tmp_path / "sudo.log").exists()


def test_installed_dependencies_do_not_refresh_package_lists(tmp_path):
    environment = _environment(tmp_path)
    dpkg_query = """#!/bin/sh
printf "installed\\n" >> "$PREFLIGHT_DPKG_LOG"
printf "installed\\n"
"""
    _executable(
        tmp_path / "bin" / "dpkg-query",
        dpkg_query,
    )

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; install_dependencies', "preflight", str(INSTALLER)],
        env={**environment, "PREFLIGHT_DPKG_LOG": str(tmp_path / "dpkg.log")},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert len((tmp_path / "dpkg.log").read_text(encoding="utf-8").splitlines()) == 5
    assert not (tmp_path / "sudo.log").exists()


@pytest.mark.parametrize("catalog_state", ["working", "failed", "absent"])
def test_dependency_sources_for_dietpi_and_debian(tmp_path, catalog_state):
    environment = _environment(tmp_path)
    tools_log = tmp_path / "packages.log"
    _executable(
        tmp_path / "bin" / "dpkg-query",
        '#!/bin/sh\ncase "$4" in\n'
        '  git|python3|python3-venv) [ -f "$CATALOG_STATE" ] || exit 1 ;;\n'
        "  rsync) exit 1 ;;\n"
        "esac\nprintf 'installed\\n'\n",
    )
    _executable(
        tmp_path / "bin" / "sudo",
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$TOOLS_LOG"\n'
        'case "$1" in\n'
        '  dietpi-software) [ "$CATALOG_OK" = yes ] || exit 1; touch "$CATALOG_STATE" ;;\n'
        "  apt-get) exit 0 ;;\n"
        "  *) exit 99 ;;\n"
        "esac\n",
    )
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; dietpi_catalog_path() { '
            '[[ "$CATALOG_MODE" != absent ]] && echo dietpi-software; }; install_dependencies',
            "dietpi-preflight",
            str(INSTALLER),
        ],
        env=environment
        | {
            "TOOLS_LOG": str(tools_log),
            "CATALOG_STATE": str(tmp_path / "catalog-installed"),
            "CATALOG_OK": "yes" if catalog_state == "working" else "no",
            "CATALOG_MODE": catalog_state,
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert (result.returncode == 0) == (catalog_state != "failed"), result.stderr
    expected = {
        "working": [
            "dietpi-software install 17 130",
            "apt-get update -qq",
            "apt-get install -y -qq -- rsync",
        ],
        "failed": ["dietpi-software install 17 130"],
        "absent": [
            "apt-get update -qq",
            "apt-get install -y -qq -- git python3 python3-venv rsync",
        ],
    }[catalog_state]
    assert tools_log.read_text(encoding="utf-8").splitlines() == expected


def test_low_disk_space_stops_before_sudo_or_release_lookup(tmp_path):
    environment = _environment(tmp_path, free_kib=1048575)

    result = subprocess.run(
        ["bash", str(INSTALLER), "--install"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "At least 1 GiB of free space" in result.stdout + result.stderr
    assert (tmp_path / "df.log").read_text(encoding="utf-8").splitlines() == [str(tmp_path)]
    assert not (tmp_path / "sudo.log").exists()


def test_os_check_handles_missing_id_like(tmp_path):
    environment = _environment(tmp_path)
    os_release = tmp_path / "os-release"
    os_release.write_text('ID=example\nPRETTY_NAME="Example Linux"\n', encoding="utf-8")

    result = subprocess.run(
        [
            "/bin/bash",
            "-c",
            'source "$1"; check_os "$2"',
            "preflight",
            str(INSTALLER),
            str(os_release),
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert "designed for Debian-based systems" in result.stdout + result.stderr
    assert "unbound variable" not in result.stderr


def test_venv_probe_fails_cleanly_before_setup(tmp_path):
    environment = _environment(tmp_path)
    different_tmp = tmp_path / "tmpdir"
    different_tmp.mkdir()
    environment["TMPDIR"] = str(different_tmp)
    _executable(tmp_path / "bin" / "python3", "#!/bin/sh\nexit 7\n")

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; verify_venv_support', "preflight", str(INSTALLER)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert "Could not create a temporary Python virtual environment" in result.stdout
    assert (tmp_path / "probe-template.log").read_text(encoding="utf-8").strip() == str(
        tmp_path / ".knxoh-preflight.XXXXXX"
    )
    assert list(tmp_path.glob(".knxoh-preflight.*")) == []
    assert list(different_tmp.iterdir()) == []


def test_venv_probe_accepts_usable_interpreter_and_cleans_up(tmp_path):
    environment = _environment(tmp_path)
    different_tmp = tmp_path / "tmpdir"
    different_tmp.mkdir()
    environment["TMPDIR"] = str(different_tmp)
    _executable(
        tmp_path / "bin" / "sudo",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "mktemp" ]; then\n'
        '    printf "%s\\n" "$3" > "$PREFLIGHT_PROBE_TEMPLATE_LOG"\n'
        '    probe_root="$(command mktemp -d "$3")" || exit $?\n'
        '    printf "%s\\n" "$probe_root" > "$PREFLIGHT_PROBE_ROOT_LOG"\n'
        '    chmod 000 "$probe_root"\n'
        '    printf "%s\\n" "$probe_root"\n'
        "    exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "python3" ]; then\n'
        "    shift\n"
        '    chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    "$PREFLIGHT_REAL_PYTHON" "$@"\n'
        "    status=$?\n"
        '    chmod 000 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    exit "$status"\n'
        "fi\n"
        'if [ -f "$PREFLIGHT_PROBE_ROOT_LOG" ] && [ "$1" = "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")/venv/bin/python" ]; then\n'
        '    chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    exec "$@"\n'
        "fi\n"
        'if [ "${1:-}" = "rm" ]; then\n'
        '    if [ -f "$PREFLIGHT_PROBE_ROOT_LOG" ]; then chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"; fi\n'
        "    shift\n"
        '    exec /bin/rm "$@"\n'
        "fi\n"
        'exec "$@"\n',
    )

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; verify_venv_support', "preflight", str(INSTALLER)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "probe-template.log").read_text(encoding="utf-8").strip() == str(
        tmp_path / ".knxoh-preflight.XXXXXX"
    )
    assert list(tmp_path.glob(".knxoh-preflight.*")) == []
    assert list(different_tmp.iterdir()) == []


def test_venv_probe_checks_the_complete_ancestor_chain(tmp_path):
    environment = _environment(tmp_path)
    untrusted_parent = tmp_path / "writable-parent"
    trusted_candidate = untrusted_parent / "root-owned"
    install_dir = trusted_candidate / "install"
    install_dir.mkdir(parents=True)
    environment["KNXOH_INSTALL_DIR"] = str(install_dir)
    environment["PREFLIGHT_SERVICE_WRITABLE_DIR"] = str(install_dir)
    environment["PREFLIGHT_UNTRUSTED_PARENT"] = str(untrusted_parent)
    different_tmp = tmp_path / "tmpdir"
    different_tmp.mkdir()
    environment["TMPDIR"] = str(different_tmp)
    _executable(
        tmp_path / "bin" / "sudo",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "mktemp" ]; then\n'
        '    printf "%s\\n" "$3" > "$PREFLIGHT_PROBE_TEMPLATE_LOG"\n'
        '    probe_root="$(command mktemp -d "$3")" || exit $?\n'
        '    printf "%s\\n" "$probe_root" > "$PREFLIGHT_PROBE_ROOT_LOG"\n'
        '    chmod 000 "$probe_root"\n'
        '    printf "%s\\n" "$probe_root"\n'
        "    exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "python3" ]; then\n'
        "    shift\n"
        '    chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    "$PREFLIGHT_REAL_PYTHON" "$@"\n'
        "    status=$?\n"
        '    chmod 000 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    exit "$status"\n'
        "fi\n"
        'if [ -f "$PREFLIGHT_PROBE_ROOT_LOG" ] && [ "$1" = "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")/venv/bin/python" ]; then\n'
        '    chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"\n'
        '    exec "$@"\n'
        "fi\n"
        'if [ "${1:-}" = "rm" ]; then\n'
        '    if [ -f "$PREFLIGHT_PROBE_ROOT_LOG" ]; then chmod 700 "$(cat "$PREFLIGHT_PROBE_ROOT_LOG")"; fi\n'
        "    shift\n"
        '    exec /bin/rm "$@"\n'
        "fi\n"
        'exec "$@"\n',
    )

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; verify_venv_support', "preflight", str(INSTALLER)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "probe-template.log").read_text(encoding="utf-8").strip() == str(
        tmp_path / ".knxoh-preflight.XXXXXX"
    )
    assert list(install_dir.iterdir()) == []
    assert list(tmp_path.glob(".knxoh-preflight.*")) == []
    assert list(different_tmp.iterdir()) == []


def test_venv_probe_supports_service_owned_mount_root(tmp_path):
    environment = _environment(tmp_path)
    mount_root = tmp_path / "mount-root"
    mount_root.mkdir()
    environment["KNXOH_INSTALL_DIR"] = str(mount_root)
    environment["PREFLIGHT_SERVICE_WRITABLE_DIR"] = str(mount_root)
    environment["PREFLIGHT_MOUNT_ROOT_DIR"] = str(mount_root)
    environment["PREFLIGHT_PROBE_USER_LOG"] = str(tmp_path / "probe-user.log")
    _executable(
        tmp_path / "bin" / "id",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-u" ] && [ "${2:-}" = "knxohui" ]; then echo 1001; exit 0; fi\n'
        "exit 1\n",
    )
    _executable(
        tmp_path / "bin" / "stat",
        "#!/bin/sh\n"
        'if [ "$2" = "%d" ]; then\n'
        '    if [ "$4" = "$PREFLIGHT_MOUNT_ROOT_DIR" ]; then echo 2; else echo 1; fi\n'
        "    exit 0\n"
        "fi\n"
        'if [ "$2" = "%u %a" ]; then\n'
        '    if [ "$4" = "$PREFLIGHT_MOUNT_ROOT_DIR" ]; then echo "1001 755"; else echo "0 755"; fi\n'
        "    exit 0\n"
        "fi\n"
        'if [ "$4" = "$PREFLIGHT_MOUNT_ROOT_DIR" ]; then echo "1001 755 2"; else echo "0 755 1"; fi\n',
    )
    _executable(
        tmp_path / "bin" / "sudo",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-u" ] && [ "${2:-}" = "knxohui" ]; then\n'
        "    shift 2\n"
        '    printf "%s\\n" "$*" >> "$PREFLIGHT_PROBE_USER_LOG"\n'
        '    exec "$@"\n'
        "fi\n"
        'printf "Unexpected root sudo call: %s\\n" "$*" >&2\n'
        "exit 99\n",
    )

    result = subprocess.run(
        ["bash", "-c", 'source "$1"; verify_venv_support', "preflight", str(INSTALLER)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    probe_calls = (tmp_path / "probe-user.log").read_text(encoding="utf-8").splitlines()
    assert probe_calls[0].startswith("mktemp -d ")
    assert probe_calls[1].startswith("python3 -m venv ")
    assert probe_calls[2].endswith("/venv/bin/python -c import sys")
    assert probe_calls[3].startswith("rm -rf -- ")
    assert list(mount_root.iterdir()) == []
