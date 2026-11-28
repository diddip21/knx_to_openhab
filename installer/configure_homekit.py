#!/usr/bin/python3
"""Root-owned entry point for exactly one local HomeKit configuration action."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

PATHS_FILE = Path("/etc/knx_to_openhab/paths.env")


def _libraries():
    if __package__:
        from . import homekit_files, provision_managed_outputs
    else:
        directory = Path(__file__).absolute().parent
        # -I excludes the writable application's import paths. Only add this
        # installer-owned directory, after checking its code and ancestry.
        for path in (directory, *directory.parents):
            info = path.lstat()
            sticky_root = (
                info.st_uid == 0 and stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX
            )
            if (
                stat.S_ISLNK(info.st_mode)
                or info.st_uid != 0
                or (info.st_mode & 0o022 and not sticky_root)
            ):
                raise ValueError("Untrusted local helper installation")
        for name in ("homekit_files.py", "provision_managed_outputs.py"):
            info = (directory / name).lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != 0
                or info.st_mode & 0o022
            ):
                raise ValueError("Untrusted local helper module")
        sys.path.insert(0, str(directory))
        import homekit_files
        import provision_managed_outputs

    return homekit_files, provision_managed_outputs


def protected_paths(policy, service_uid):
    paths = policy._read_data_paths(PATHS_FILE, service_uid)
    config_dir = paths["KNXOH_CONFIG_DIR"]
    policy._require_protected_directory(config_dir, service_uid)
    roots = []
    for marker in ("managed_openhab_root", "managed_openhab_userdata"):
        path = config_dir / marker
        policy._require_protected_file(path, service_uid)
        values = path.read_text(encoding="utf-8").splitlines()
        if len(values) != 1 or not values[0] or ".." in Path(values[0]).parts or "\0" in values[0]:
            raise ValueError("Invalid protected openHAB path")
        root = Path(values[0])
        if not root.is_absolute():
            raise ValueError("Invalid protected openHAB path")
        roots.append(root)
    policy._require_trusted_directory_chain(roots[0], service_uid)
    return roots[0], roots[1], config_dir


def main():
    if len(sys.argv) != 1 or not hasattr(os, "geteuid") or os.geteuid() != 0:
        print(
            json.dumps(
                {
                    "error": "Installer-owned local helper required.",
                    "code": "setup_required",
                    "status": 503,
                }
            )
        )
        return 1
    try:
        import fcntl
        import grp
        import pwd

        files, policy = _libraries()
        raw = sys.stdin.buffer.read(4097)
        try:
            if len(raw) > 4096:
                raise ValueError
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise files.HomekitFileError(
                "Invalid local helper request.", "invalid_request", 400
            ) from None
        if not isinstance(payload, dict) or payload.get("action") not in {"status", "ensure"}:
            raise files.HomekitFileError("Invalid local helper request.", "invalid_request", 400)
        expected = {"action"} if payload["action"] == "status" else {"action", "count"}
        if set(payload) != expected:
            raise files.HomekitFileError("Invalid local helper request.", "invalid_request", 400)
        count = None if payload["action"] == "status" else files.positive_integer(payload["count"])
        service_uid = pwd.getpwnam("knxohui").pw_uid
        group_id = grp.getgrnam("openhab").gr_gid
        root, userdata, config_dir = protected_paths(policy, service_uid)
        lock = os.open(config_dir / "homekit.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(lock)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != 0
                or info.st_mode & 0o077
            ):
                raise ValueError("Untrusted local helper lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise files.HomekitFileError(
                    "Another HomeKit file operation is active.", "busy", 409
                ) from None
            result = files.configure_files(root, userdata, config_dir, count, group_id)
        finally:
            os.close(lock)
        print(json.dumps(result))
        return 0
    except Exception as error:
        # Never serialize configuration contents, PINs, underlying exception
        # strings or application-controlled paths across the privilege boundary.
        code = getattr(error, "code", "setup_required")
        status = getattr(error, "status", 503)
        print(
            json.dumps(
                {
                    "error": "Local HomeKit file setup could not be completed; check the configuration and installer.",
                    "code": code,
                    "status": status,
                }
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
