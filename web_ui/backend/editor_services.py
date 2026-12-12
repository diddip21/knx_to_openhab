"""Systemd controls for the optional editor and its gateway as one service."""

import os
import platform
import subprocess

from .service_manager import SERVICE_PERMISSION_ERROR, read_service_journal

EDITOR_SERVICE = "knxoh-editor.service"
GATEWAY_SERVICE = "knxoh-editor-gateway.service"
INSTALLER_SERVICE = "knxoh-editor-install.service"
ACTIONS = {"install", "start", "stop", "restart", "enable", "disable"}
_HELPER = "/usr/local/libexec/knx_to_openhab/editor/control.sh"


def _unit_info():
    if platform.system() != "Linux" or platform.machine() not in {"aarch64", "x86_64"}:
        return None
    names = (EDITOR_SERVICE, GATEWAY_SERVICE, INSTALLER_SERVICE)
    if not any(os.path.lexists(f"/etc/systemd/system/{unit}") for unit in names):
        # A standalone checkout or an older installation has nothing to inspect.
        if not os.path.isdir("/run/systemd/system"):
            return None
        return {unit: {"LoadState": "not-found"} for unit in names}
    try:
        result = subprocess.run(
            [
                "systemctl",
                "show",
                "--property=Id,LoadState,ActiveState,UnitFileState,FragmentPath,DropInPaths",
                *names,
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    blocks = [
        dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        for block in result.stdout.strip().split("\n\n")
    ]
    return {block["Id"]: block for block in blocks if "Id" in block}


def _unit_state(units, name):
    unit = units.get(name, {})
    if unit.get("LoadState") == "not-found":
        return "missing"
    if (
        unit.get("LoadState") == "loaded"
        and unit.get("FragmentPath") == f"/etc/systemd/system/{name}"
        and not unit.get("DropInPaths")
    ):
        return "loaded"
    return "unavailable"


def editor_service_status():
    units = _unit_info() or {}
    editor_units = (EDITOR_SERVICE, GATEWAY_SERVICE)
    loaded = [_unit_state(units, name) for name in editor_units]
    states = [units.get(name, {}).get("ActiveState", "unknown") for name in editor_units]
    autostart = [units.get(name, {}).get("UnitFileState") for name in editor_units]
    installer = _unit_state(units, INSTALLER_SERVICE) == "loaded" and os.access(_HELPER, os.X_OK)
    installation = units.get(INSTALLER_SERVICE, {}).get("ActiveState") if installer else None
    installed = loaded == ["loaded", "loaded"]
    running = installation in {"active", "activating", "reloading", "deactivating"}
    if running:
        status = "installing"
    elif "unavailable" in loaded:
        status = "error" if units else "unsupported"
    elif not installed:
        status = "not-found"
    elif states == ["active", "active"]:
        status = "active"
    elif "failed" in states:
        status = "failed"
    elif states[0] == states[1]:
        status = states[0]
    else:
        status = "degraded"
    return {
        "editor": True,
        "installed": installed,
        "status": status,
        "active": status == "active",
        "can_stop": installed and any(state in {"active", "activating"} for state in states),
        "unit_file_state": (autostart[0] if autostart[0] == autostart[1] else "mixed"),
        "install_available": installer and "unavailable" not in loaded and not installed,
        "install_failed": installation == "failed" and not installed,
        "journal_available": (
            installer
            and "unavailable" not in loaded
            and (installed or running or installation == "failed")
        ),
        "manage_available": installer,
        "dietpi": os.access("/boot/dietpi/dietpi-software", os.X_OK),
    }


def run_editor_action(action):
    if action not in ACTIONS:
        return False, "Unsupported service or action."
    try:
        result = subprocess.run(
            ["sudo", "-n", _HELPER, action],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=55 if action in {"start", "stop", "restart"} else 15,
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


def editor_journal():
    return read_service_journal(["sudo", "-n", _HELPER, "journal"])
