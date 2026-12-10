"""APT package versions and deliberately narrow, asynchronous service upgrades."""

import logging
import os
import subprocess
import threading
from _thread import LockType
from typing import Any

logger = logging.getLogger(__name__)

PACKAGES = {"openhab": "openhab.service", "evcc": "evcc.service"}
HELPER = "/usr/local/sbin/knxohui-service-update"


def _command(args: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )


def package_version(package: str) -> dict[str, Any]:
    """Compare installed package against the candidate in the local APT lists."""
    if package not in PACKAGES:
        raise ValueError("Unsupported service")
    result: dict[str, Any] = {
        "package": package,
        "installed": None,
        "candidate": None,
        "update_available": False,
        "supported": False,
        "message": "APT package is not installed on this host.",
    }
    try:
        installed = _command(["dpkg-query", "-W", "-f=${Status}\\t${Version}", "--", package])
        if installed.returncode != 0 or not installed.stdout.strip():
            return result
        status, separator, installed_version = installed.stdout.strip().partition("\t")
        if status != "install ok installed" or not separator or not installed_version:
            return result
        result["installed"] = installed_version
        policy = _command(["apt-cache", "policy", package])
        if policy.returncode != 0:
            result["message"] = "APT package information is unavailable."
            return result
        candidate = next(
            (
                line.split(":", 1)[1].strip()
                for line in policy.stdout.splitlines()
                if line.strip().startswith("Candidate:")
            ),
            None,
        )
        if not candidate or candidate == "(none)":
            result["message"] = "No APT candidate is available for this package."
            return result
        result["candidate"] = candidate
        result["supported"] = True
        newer = _command(["dpkg", "--compare-versions", candidate, "gt", result["installed"]])
        result["update_available"] = newer.returncode == 0
        result["message"] = "APT candidate from local package lists."
        return result
    except (OSError, subprocess.TimeoutExpired):
        result["message"] = "APT package information could not be read."
        return result


class ServiceUpdates:
    """One update or package-list refresh at a time in the single UI worker."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.task: dict[str, Any] = {"action": None, "state": "idle", "message": ""}

    def status(self) -> dict[str, Any]:
        with self.lock:
            return self.task.copy()

    def start(
        self,
        action: str,
        expected_version: str | None = None,
        *,
        operation_lock: LockType | None = None,
    ) -> tuple[bool, str]:
        if action not in (*PACKAGES, "refresh"):
            return False, "Unsupported action."
        if operation_lock is not None and not operation_lock.acquire(blocking=False):
            return False, "A service action is already running."
        handed_off = False
        try:
            if action in PACKAGES:
                version = package_version(action)
                if not version["supported"] or not version["update_available"]:
                    return False, "No APT update is available for this package."
                if not expected_version or expected_version != version["candidate"]:
                    return False, "APT candidate changed. Refresh the view and confirm again."
            if not os.path.isfile(HELPER):
                return (
                    False,
                    "Update helper is not installed. Run sudo bash installer/setup.sh once.",
                )
            with self.lock:
                if self.task["state"] == "running":
                    return False, "Another package operation is already running."
                self.task = {"action": action, "state": "running", "message": "Starting APT…"}
                try:
                    threading.Thread(
                        target=self._run,
                        args=(action, expected_version, operation_lock),
                        daemon=True,
                    ).start()
                except Exception:
                    logger.exception("Could not start package operation worker")
                    message = "Package operation could not be started."
                    self.task = {"action": action, "state": "failed", "message": message}
                    return False, message
                # A primitive Lock may be released by a different thread. The worker
                # now owns the reservation, including if APT finishes immediately.
                handed_off = True
            return True, "Package operation started."
        finally:
            if operation_lock is not None and not handed_off:
                operation_lock.release()

    def _run(
        self,
        action: str,
        expected_version: str | None,
        operation_lock: LockType | None = None,
    ) -> None:
        state, message = "failed", "APT operation failed."
        try:
            proc = subprocess.run(
                ["sudo", "-n", HELPER, action],
                input=f"{expected_version}\n" if expected_version else None,
                capture_output=True,
                text=True,
                check=False,
            )
            state = "completed" if proc.returncode == 0 else "failed"
            output = (proc.stderr or proc.stdout).strip()
            message = (
                (
                    "Package lists refreshed."
                    if action == "refresh"
                    else f"{action} update finished."
                )
                if proc.returncode == 0
                else (output[-800:] or "APT operation failed.")
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            state, message = "failed", str(exc)
        except Exception:
            state, message = "failed", "APT operation failed."
            logger.exception("Unexpected package operation failure")
        finally:
            with self.lock:
                self.task = {"action": action, "state": state, "message": message}
                if operation_lock is not None:
                    operation_lock.release()
