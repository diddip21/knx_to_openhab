import os
import shutil
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path

from knxoh_paths import get_paths

MANAGED_SERVICES = {"openhab.service", "evcc.service"}
SERVICE_ACTIONS = {"start", "stop", "enable", "disable"}
ALLOWED_SERVICES = MANAGED_SERVICES | {"knxohui.service"}
JOURNAL_LINES = 100
JOURNAL_MAX_CHARS = 65_536
SERVICE_PERMISSION_ERROR = (
    "Service permissions are missing. Run sudo bash installer/migrate_sudoers.sh."
)


def is_registered_openhab_root(openhab_root):
    """Only installer-registered targets may affect the host's openHAB service."""
    if not openhab_root or os.name != "posix":
        return False
    marker = Path(get_paths().config_dir) / "managed_openhab_root"
    try:
        info, parent = marker.lstat(), marker.parent.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or not stat.S_ISDIR(parent.st_mode)
            or info.st_uid != 0
            or parent.st_uid != 0
            or info.st_mode & 0o022
            or parent.st_mode & 0o022
        ):
            return False
        values = marker.read_text(encoding="utf-8").splitlines()
        return (
            len(values) == 1
            and os.path.isabs(values[0])
            and os.path.realpath(values[0]) == os.path.realpath(openhab_root)
        )
    except (OSError, UnicodeError):
        return False


def _model_switch_service_action(action):
    result = subprocess.run(
        ["sudo", "-n", "systemctl", action, "openhab.service"],
        capture_output=True,
        text=True,
        # The official openHAB package allows a 120-second shutdown.
        # Do not abandon the systemd job while it is still quiescing the JVM.
        timeout=150 if action == "stop" else 60,
    )
    if result.returncode:
        raise RuntimeError(f"Cannot {action} openHAB for model format switch: {result.stderr}")


@contextmanager
def paused_openhab_for_model_switch(required, recover, *, openhab_root=None):
    """Keep a running systemd openHAB stopped while its model provider changes.

    Empty DSL files do not reliably unload cached Things. Restoring the old
    bytes before starting on failure also prevents mixed providers on recovery.
    A previously stopped/missing service is never started implicitly.
    """
    if (
        not required
        or not is_registered_openhab_root(openhab_root)
        or shutil.which("systemctl") is None
    ):
        yield
        return
    status = get_service_status("openhab.service")
    if status["status"] in {"inactive", "failed", "not-found"}:
        yield
        return
    if not status.get("active"):
        raise RuntimeError(f"Cannot determine safe openHAB service state: {status['status']}")
    _model_switch_service_action("stop")

    def recover_and_start(error):
        try:
            recover()
        except BaseException as recovery_error:
            error.add_note(f"Cannot recover original model files: {recovery_error}")
            error.add_note("openHAB remains stopped because model recovery is incomplete.")
            return
        try:
            _model_switch_service_action("start")
        except BaseException as start_error:
            error.add_note(f"Cannot restart original openHAB configuration: {start_error}")

    try:
        yield
    except BaseException as error:
        recover_and_start(error)
        raise
    else:
        try:
            _model_switch_service_action("start")
        except BaseException as error:
            # A failed/timed-out start may have partially launched the process.
            # Quiesce it before restoring the old provider's configuration.
            try:
                _model_switch_service_action("stop")
            except BaseException as stop_error:
                error.add_note(f"Cannot stop failed openHAB start: {stop_error}")
                raise error
            recover_and_start(error)
            raise


def get_service_status(service_name: str):
    """Get service status (active/inactive/failed/...) and some metadata."""
    if service_name not in ALLOWED_SERVICES:
        return {
            "active": False,
            "status": "unsupported",
            "unit_file_state": None,
            "info": "Unsupported service",
            "uptime_str": None,
            "last_run_str": None,
        }
    try:
        # Read the state and timestamps together in one request.
        proc_show = subprocess.run(
            [
                "systemctl",
                "show",
                service_name,
                "--property=LoadState,ActiveState,UnitFileState,ActiveEnterTimestamp,"
                "StateChangeTimestamp,InactiveEnterTimestamp",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        # Output is like:
        # ActiveEnterTimestamp=Mon 2023-10-23 10:00:00 CEST
        # InactiveEnterTimestamp=...
        info_dict = {}
        for line in proc_show.stdout.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                info_dict[key.strip()] = value.strip()

        status = info_dict.get("ActiveState") or "unknown"
        if info_dict.get("LoadState") == "not-found":
            status = "not-found"
        is_active = proc_show.returncode == 0 and status == "active"

        uptime_str = None
        last_run_str = None

        # Calculate uptime if active
        if is_active:
            ts = info_dict.get("ActiveEnterTimestamp")
            if ts:
                uptime_str = ts
        else:
            # If inactive, show when it stopped or changed state
            ts = info_dict.get("InactiveEnterTimestamp") or info_dict.get("StateChangeTimestamp")
            if ts:
                last_run_str = ts

        # Refine uptime calculation if possible (to show "2 days, 3 hours")
        # For this MVP, showing the exact timestamp is reliable and sufficient.
        # "since Mon 2023-..." is good.

        return {
            "active": is_active,
            "status": status,
            "unit_file_state": info_dict.get("UnitFileState") or None,
            "info": proc_show.stdout or proc_show.stderr,
            "uptime_str": uptime_str,
            "last_run_str": last_run_str,
        }
    except Exception as e:
        return {
            "active": False,
            "status": "error",
            "unit_file_state": None,
            "info": str(e),
            "uptime_str": None,
            "last_run_str": None,
        }


def change_service(service_name: str, action: str) -> tuple[bool, str]:
    if service_name not in MANAGED_SERVICES or action not in SERVICE_ACTIONS:
        return False, "Unsupported service or action."
    try:
        result = subprocess.run(
            ["sudo", "-n", "systemctl", action, service_name],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=150 if action in {"start", "stop"} else 15,
        )
    except subprocess.TimeoutExpired:
        return False, "Service command timed out. Check the current service status."
    except OSError:
        return False, "Service command is unavailable on this host."
    if result.returncode == 0:
        return True, ""
    error = result.stderr.strip()
    if error.startswith("sudo:"):
        return False, SERVICE_PERMISSION_ERROR
    return False, error[-2000:] or "Service command failed."


def get_service_journal(service_name: str) -> tuple[dict, int]:
    if service_name not in MANAGED_SERVICES:
        return {"error": "Unsupported service"}, 404
    return read_service_journal(
        [
            "sudo",
            "-n",
            "journalctl",
            "--no-pager",
            "--quiet",
            f"--lines={JOURNAL_LINES}",
            "--output=short-iso",
            f"--unit={service_name}",
        ]
    )


def read_service_journal(command: list[str]) -> tuple[dict, int]:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"error": "Service journal could not be read."}, 502
    if result.returncode:
        if result.stderr.lstrip().startswith("sudo:"):
            return {"error": SERVICE_PERMISSION_ERROR}, 403
        return {"error": "Service journal could not be read."}, 502
    output = result.stdout.rstrip("\n")
    lines = output.splitlines(keepends=True)
    text = "".join(lines[-JOURNAL_LINES:])
    return {
        "text": text[-JOURNAL_MAX_CHARS:],
        "truncated": len(lines) > JOURNAL_LINES or len(text) > JOURNAL_MAX_CHARS,
    }, 200


def restart_service(service_name: str):
    if service_name not in ALLOWED_SERVICES:
        return False, "Unsupported service"
    try:
        # using sudo; setup script will configure sudoers for the service user
        proc = subprocess.run(
            ["sudo", "systemctl", "restart", service_name],
            capture_output=True,
            text=True,
            timeout=30,
        )
        ok = proc.returncode == 0
        out = proc.stdout + proc.stderr
        return ok, out
    except Exception as e:
        return False, str(e)
