"""Inspect both incremental runtime logs; only one exact test timeout is allowed."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

LOG_FILES = (Path("/var/log/openhab/openhab.log"), Path("/var/log/openhab/events.log"))
FATAL = re.compile(
    r"\[\s*(?:ERROR|FATAL)\s*\]|"
    r"\b(?:YAMLException|SAXParseException|JsonParseException|"
    r"InvalidConfigurationException|IllegalArgumentException)\b|"
    r"\b(?:failed|unable|error|invalid)\s+to\s+"
    r"(?:parse|load|read|create|register|resolve|initialize)\b|"
    r"\b(?:parse|parsing|syntax|configuration|channel|item|thing|model)\s+error\b|"
    r"cannot be parsed correctly|version is missing or not a number|"
    r"exists already from provider|has errors, therefore ignoring|"
    r"\[\s*WARN\s*\].*(?:model|item|thing|channel).*(?:could not|failed to|unable to|invalid|not found|does not exist)|"
    r"\[\s*WARN\s*\].*(?:could not|failed to|unable to|invalid|not found|does not exist).*(?:model|item|thing|channel)",
    re.IGNORECASE,
)
EXPECTED_GATEWAY_TIMEOUT = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} "
    # The console pattern truncates the logger; Debian's file pattern retains
    # two more characters. Keep both observed forms exact.
    r"\[ERROR\] \[(?:/IP|et/IP) Tunneling udp://192\.0\.2\.1:3671\] - "
    r"establishing connection failed, timeout connecting to control endpoint "
    r"udp://192\.0\.2\.1:3671$"
)


class LogBaseline(dict):
    """Keep POSIX inodes readable across startup rotation and compression."""

    def __init__(self, paths):
        super().__init__()
        self.streams = {}
        self.observed_inodes = {}
        try:
            for path in paths:
                if os.name == "posix":
                    stream = path.open("rb")
                    self.streams[str(path)] = stream
                    info = os.fstat(stream.fileno())
                else:
                    info = path.stat()
                self[str(path)] = (info.st_ino, info.st_size)
                self.observed_inodes[str(path)] = {info.st_ino}
        except BaseException:
            self.close()
            raise

    def close(self):
        for stream in self.streams.values():
            stream.close()
        self.streams.clear()

    def __del__(self):
        self.close()


def snapshot(paths=LOG_FILES):
    """A missing log is a failed observation, never a successful empty sample."""
    return LogBaseline(paths)


def read_segments(path, previous, preserved=None):
    inode, offset = previous
    current = path.stat()
    segments = []
    if current.st_ino != inode:
        rotated = next(
            (
                candidate
                for candidate in path.parent.glob(path.name + ".*")
                if candidate.is_file() and candidate.stat().st_ino == inode
            ),
            None,
        )
        if rotated is None and preserved is not None:
            preserved.seek(offset)
            old_delta = preserved.read().decode("utf-8", errors="replace")
            with path.open("rb") as stream:
                delta = stream.read().decode("utf-8", errors="replace")
            return [(path.name + " (preserved inode)", offset, old_delta), (path.name, 0, delta)]
        if rotated is None:
            raise AssertionError(f"Lost log segment during rotation: {path}")
        segments.append((rotated, offset))
        offset = 0
    elif current.st_size < offset:
        # Copytruncate may have discarded unobserved bytes: fail closed.
        raise AssertionError(f"Log truncated since baseline: {path}")
    segments.append((path, offset))
    result = []
    for file, start in segments:
        with file.open("rb") as stream:
            stream.seek(start)
            result.append((file.name, start, stream.read().decode("utf-8", errors="replace")))
    return result


def _expected_empty_model(line, paths):
    if not re.search(r"\[\s*WARN\s*\]", line):
        return False
    match = re.search(
        r"DSL model '([^']+)' is either empty or cannot be parsed correctly!$|"
        r"YAML model yaml/([^:]+): version is missing or not a number\. Ignoring model\.$",
        line,
    )
    if match is None:
        return False
    name = match.group(1) or match.group(2)
    return any(
        path.name == name and not path.read_bytes().strip() for path in paths if path.is_file()
    )


def check_since(baseline, label, output, paths=LOG_FILES, *, empty_models=()):
    report = {
        "phase": label,
        "status": "passed",
        "segments": [],
        "fatal_lines": [],
        "expected_gateway_timeouts": [],
        "expected_empty_models": [],
        "warnings": [],
    }
    try:
        for path in paths:
            if str(path) not in baseline:
                raise AssertionError(f"Missing log baseline: {path}")
            if observed := getattr(baseline, "observed_inodes", {}).get(str(path)):
                inode = path.stat().st_ino
                if inode not in observed and len(observed) > 1:
                    raise AssertionError(f"Multiple log rotations within one phase: {path}")
                observed.add(inode)
            preserved = getattr(baseline, "streams", {}).get(str(path))
            for name, offset, delta in read_segments(path, baseline[str(path)], preserved):
                report["segments"].append(
                    {"file": name, "offset": offset, "new_bytes": len(delta.encode())}
                )
                for line in delta.splitlines():
                    entry = {"file": name, "line": line}
                    if EXPECTED_GATEWAY_TIMEOUT.fullmatch(line):
                        report["expected_gateway_timeouts"].append(entry)
                    elif path.name == "openhab.log" and _expected_empty_model(line, empty_models):
                        report["expected_empty_models"].append(entry)
                    elif FATAL.search(line):
                        report["fatal_lines"].append(entry)
                    elif "WARN" in line:
                        report["warnings"].append(entry)
        if report["fatal_lines"]:
            raise AssertionError(f"New openHAB errors after {label}: {report['fatal_lines'][:8]}")
    except (OSError, AssertionError) as error:
        report["status"] = "failed"
        report["reason"] = str(error)
        raise
    finally:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
