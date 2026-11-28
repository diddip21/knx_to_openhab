"""Inspect both incremental runtime logs; only one exact test timeout is allowed."""

from __future__ import annotations

import json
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
    r"\[\s*WARN\s*\].*(?:could not|failed to|unable to|invalid|not found|does not exist)",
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


def snapshot(paths=LOG_FILES):
    """A missing log is a failed observation, never a successful empty sample."""
    return {str(path): (path.stat().st_ino, path.stat().st_size) for path in paths}


def read_segments(path, previous):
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


def check_since(baseline, label, output, paths=LOG_FILES):
    report = {
        "phase": label,
        "status": "passed",
        "segments": [],
        "fatal_lines": [],
        "expected_gateway_timeouts": [],
        "warnings": [],
    }
    try:
        for path in paths:
            if str(path) not in baseline:
                raise AssertionError(f"Missing log baseline: {path}")
            for name, offset, delta in read_segments(path, baseline[str(path)]):
                report["segments"].append(
                    {"file": name, "offset": offset, "new_bytes": len(delta.encode())}
                )
                for line in delta.splitlines():
                    entry = {"file": name, "line": line}
                    if EXPECTED_GATEWAY_TIMEOUT.fullmatch(line):
                        report["expected_gateway_timeouts"].append(entry)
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
