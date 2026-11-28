"""Local HomeKit configuration editing, shared by the protected helper and tests.

Only the instances assignment is changed. ConfigAdmin state is read to avoid
reducing a count previously configured through Main UI; it is never written.
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import uuid
from pathlib import Path

PID = "org.openhab.homekit"
MAX_FILE = 1024 * 1024
DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


class HomekitFileError(ValueError):
    def __init__(self, message: str, code="conflict", status=409):
        super().__init__(message)
        self.code = code
        self.status = status


def positive_integer(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise HomekitFileError(
            "Bridge count must be a positive integer within the port range.", "invalid_count", 400
        )
    return value


def _number(value):
    if not re.fullmatch(r"[0-9]+", value.strip()):
        raise HomekitFileError("Unsupported HomeKit number in existing configuration.")
    return positive_integer(int(value))


def parse_cfg(name: str, content: bytes):
    """Match ConfigDispatcher PID scoping and retain exact replacement spans."""
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        raise HomekitFileError("Cannot safely read existing service configuration.") from None
    if text.startswith("\ufeff"):
        raise HomekitFileError("A service cfg BOM is not supported by openHAB PID parsing.")
    basename = name.removesuffix(".cfg")
    current_pid = basename if "." in basename else "org.openhab." + basename
    exclusive = None
    records = []
    offset = 0
    for index, line in enumerate(text.splitlines(keepends=True)):
        stripped = line.strip().removeprefix("\ufeff")
        if index == 0 and stripped.startswith("pid:"):
            if not line.startswith("pid:"):
                raise HomekitFileError("Unsupported service PID marker formatting.")
            exclusive = stripped[4:].strip()
            current_pid = exclusive
        elif stripped and not stripped.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            key = key.strip().removeprefix("\ufeff")
            if ":" in key:
                current_pid, key = (part.strip() for part in key.split(":", 1))
                if "." not in current_pid:
                    current_pid = "org.openhab." + current_pid
            if not key:
                raise HomekitFileError("Invalid service configuration property.")
            if current_pid == PID and key in {"instances", "port"}:
                number = _number(value)
                start = offset + line.index("=") + 1 + len(value) - len(value.lstrip())
                records.append(
                    {
                        "key": key,
                        "value": number,
                        "start": start,
                        "end": start + len(value.strip()),
                        "name": name,
                    }
                )
        offset += len(line)
    return {"text": text, "records": records, "exclusive": exclusive, "last_pid": current_pid}


def parse_runtime(content: bytes | None):
    """Read only integral instances/port from Felix ConfigAdmin persistence."""
    result: dict[str, int] = {}
    if content is None:
        return result
    for line in content.decode("latin-1").splitlines():
        if not re.match(r"^\s*(instances|port)\b", line):
            continue
        match = re.fullmatch(
            r'\s*(instances|port)\s*=\s*(?:[TILXSilxs]?"([0-9]+)"|([0-9]+))\s*', line
        )
        if not match or match[1] in result:
            raise HomekitFileError("Unsupported HomeKit ConfigAdmin number.")
        result[match[1]] = _number(match[2] or match[3])
    return result


def plan_configuration(files: dict[str, bytes], runtime: bytes | None, requested=None):
    parsed = {name: parse_cfg(name, data) for name, data in files.items()}
    records = [entry for value in parsed.values() for entry in value["records"]]
    counts = [entry for entry in records if entry["key"] == "instances"]
    exclusives = [name for name, value in parsed.items() if value["exclusive"] == PID]
    if len(counts) > 1 or len(exclusives) > 1:
        raise HomekitFileError("Multiple HomeKit instances definitions; consolidate them first.")
    if counts and exclusives and counts[0]["name"] != exclusives[0]:
        raise HomekitFileError("HomeKit instance definition conflicts with an exclusive PID file.")
    runtime_values = parse_runtime(runtime)
    before = max(runtime_values.get("instances", 1), counts[0]["value"] if counts else 1)
    ports = {entry["value"] for entry in records if entry["key"] == "port"}
    if len(ports) > 1:
        raise HomekitFileError("Conflicting HomeKit port definitions.")
    port = next(iter(ports), runtime_values.get("port", 9123))
    count = before if requested is None else max(before, positive_integer(requested))
    if max(port, runtime_values.get("port", port)) + count - 1 > 65535:
        raise HomekitFileError(
            "Requested bridges exceed the available TCP port range.", "invalid_count", 400
        )
    target = counts[0]["name"] if counts else (exclusives[0] if exclusives else "homekit.cfg")
    original = files.get(target, b"")
    entry = parsed.get(target, {"text": "", "exclusive": None})
    if entry["exclusive"] not in {None, PID}:
        raise HomekitFileError("HomeKit target belongs to another exclusive PID.")
    text = entry["text"]
    if counts:
        record = counts[0]
        updated = text[: record["start"]] + str(count) + text[record["end"] :]
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        separator = "" if not text or text.endswith(("\r", "\n")) else newline
        updated = text + separator + f"{PID}:instances={count}" + newline
    if requested is not None and entry["exclusive"] == PID and updated.encode("utf-8") != original:
        raise HomekitFileError(
            "An exclusive HomeKit PID file requires manual review to preserve stored settings."
        )
    return (
        {
            "previous_count": before,
            "configured_count": count,
            "first_port": port,
            "last_port": port + count - 1,
            "runtime_status": "not_checked",
            "configuration_source": "files",
        },
        target,
        original,
        updated.encode("utf-8"),
    )


def _open_directory(path: Path):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise HomekitFileError(
            "Local file setup requires the Linux installer.", "setup_required", 503
        )
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise HomekitFileError("Invalid protected configuration path.", "setup_required", 503)
    descriptor = os.open("/", DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            child = os.open(part, DIR_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _read_at(directory, name):
    try:
        descriptor = os.open(name, FILE_FLAGS, dir_fd=directory)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            raise HomekitFileError("Configuration must be a bounded single-link regular file.")
        data = bytearray()
        while chunk := os.read(descriptor, 65536):
            data.extend(chunk)
            if len(data) > MAX_FILE:
                raise HomekitFileError("Configuration exceeds the supported size.")
        return bytes(data), info
    finally:
        os.close(descriptor)


def _snapshot(services):
    return {
        name: _read_at(services, name)
        for name in sorted(os.listdir(services))
        if name.endswith(".cfg")
    }


def _same_snapshot(first, second):
    def fingerprint(snapshot):
        return {
            name: (
                None
                if value is None
                else (
                    value[0],
                    tuple(
                        getattr(value[1], field)
                        for field in (
                            "st_dev",
                            "st_ino",
                            "st_size",
                            "st_mtime_ns",
                            "st_ctime_ns",
                            "st_uid",
                            "st_gid",
                            "st_mode",
                        )
                    ),
                )
            )
            for name, value in snapshot.items()
        }

    return fingerprint(first) == fingerprint(second)


def _runtime(userdata):
    try:
        descriptor = _open_directory(Path(userdata) / "config" / "org" / "openhab")
    except FileNotFoundError:
        return None
    try:
        result = _read_at(descriptor, "homekit.config")
        return result[0] if result else None
    finally:
        os.close(descriptor)


def _write_all(descriptor, data):
    remaining = memoryview(data)
    while remaining:
        written = os.write(descriptor, remaining)
        if written <= 0:
            raise OSError("short configuration write")
        remaining = remaining[written:]
    os.fsync(descriptor)


def _backup(config_dir, target, original, existed):
    parent = _open_directory(config_dir)
    try:
        try:
            os.mkdir("homekit-backups", 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        backup_dir = os.open("homekit-backups", DIR_FLAGS, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(backup_dir)
        if info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o077:
            raise HomekitFileError(
                "HomeKit backup directory must be root-private.", "setup_required", 503
            )
        descriptor = os.open(
            uuid.uuid4().hex + ".json",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=backup_dir,
        )
        try:
            data = {
                "file": target,
                "existed": existed,
                "before_b64": base64.b64encode(original).decode("ascii"),
            }
            _write_all(descriptor, json.dumps(data).encode("ascii"))
        finally:
            os.close(descriptor)
        os.fsync(backup_dir)
    finally:
        os.close(backup_dir)


def configure_files(root: Path, userdata: Path, config_dir: Path, count=None, openhab_gid=0):
    """Atomically persist an additive count; preserve all other bytes and metadata."""
    if count is not None:
        positive_integer(count)
    root_fd = _open_directory(root)
    try:
        try:
            services = os.open("services", DIR_FLAGS, dir_fd=root_fd)
        except FileNotFoundError:
            if count is None:
                result, _, _, _ = plan_configuration({}, _runtime(userdata))
                return {**result, "changed": False, "backup_created": False}
            os.mkdir("services", 0o750, dir_fd=root_fd)
            services = os.open("services", DIR_FLAGS, dir_fd=root_fd)
            os.fchown(services, 0, openhab_gid)
    finally:
        os.close(root_fd)
    temporary = None
    try:
        snapshot = _snapshot(services)
        if any(value is None for value in snapshot.values()):
            raise HomekitFileError("Service configuration changed while being read.")
        files = {name: value[0] for name, value in snapshot.items()}
        runtime = _runtime(userdata)
        result, target, original, updated = plan_configuration(files, runtime, count)
        changed = count is not None and (target not in files or original != updated)
        result.update(changed=changed, backup_created=False)
        if count is None or not changed:
            return result
        _backup(config_dir, target, original, target in files)
        temporary = ".knx-homekit-" + uuid.uuid4().hex + ".tmp"
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=services
        )
        try:
            previous = snapshot.get(target)
            info = previous[1] if previous else None
            os.fchown(descriptor, info.st_uid if info else 0, info.st_gid if info else openhab_gid)
            os.fchmod(descriptor, stat.S_IMODE(info.st_mode) if info else 0o640)
            if info and hasattr(os, "listxattr"):
                original_fd = os.open(target, FILE_FLAGS, dir_fd=services)
                try:
                    source_info = os.fstat(original_fd)
                    if (source_info.st_dev, source_info.st_ino) != (info.st_dev, info.st_ino):
                        raise HomekitFileError(
                            "HomeKit configuration changed before metadata copy."
                        )
                    for attribute in os.listxattr(original_fd):
                        os.setxattr(descriptor, attribute, os.getxattr(original_fd, attribute))
                finally:
                    os.close(original_fd)
            _write_all(descriptor, updated)
        finally:
            os.close(descriptor)
        if not _same_snapshot(_snapshot(services), snapshot) or _runtime(userdata) != runtime:
            raise HomekitFileError("HomeKit configuration changed; check again before retrying.")
        os.replace(temporary, target, src_dir_fd=services, dst_dir_fd=services)
        temporary = None
        try:
            os.fsync(services)
            if _read_at(services, target)[0] != updated:
                raise OSError("saved configuration changed")
        except (OSError, HomekitFileError, TypeError):
            raise HomekitFileError(
                "Saved HomeKit file could not be verified.", "not_verified", 409
            ) from None
        return {**result, "backup_created": True}
    finally:
        if temporary is not None:
            os.unlink(temporary, dir_fd=services)
        os.close(services)
