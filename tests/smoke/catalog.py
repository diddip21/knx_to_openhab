"""The allowlisted synthetic catalog and its committed, reviewable expectations."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "tests/fixtures/openhab_e2e"
MANAGED_FILES = (
    "items/knx.items",
    "things/knx.things",
    "sitemaps/knx.sitemap",
    "yaml/knx.yaml",
    "persistence/influxdb.persist",
    "rules/fenster.rules",
)


def load_catalog():
    catalog = json.loads((CATALOG / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["schema_version"] == 1
    return catalog


def source_path(case):
    path = (CATALOG / case["id"] / case["source"]).resolve()
    if not path.is_relative_to(CATALOG) or not path.is_file():
        raise ValueError("Invalid catalog source")
    return path


def expectation(case):
    path = CATALOG / case["id"] / "expected.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    return data["cases"][case["source"]]


def text_digest(path):
    # Windows and Linux exports may use different platform line endings.
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def file_snapshot(root):
    return {
        name: (root / name).read_bytes() if (root / name).exists() else None
        for name in MANAGED_FILES
    }


def make_expectation(output):
    model = json.loads((output / "model.json").read_text(encoding="utf-8"))
    metrics = json.loads((output / "metrics.json").read_text(encoding="utf-8"))
    return {
        "counts": {key: value for key, value in metrics.items() if key != "seconds"},
        "model": model,
        "legacy_sha256": {
            name: text_digest(output / name)
            for name in MANAGED_FILES
            if name != "yaml/knx.yaml" and (output / name).is_file()
        },
        "allowed_status": {
            "knx:ip:bridge": ["ONLINE", "OFFLINE:COMMUNICATION_ERROR"],
            "knx:device:bridge:generic": ["ONLINE", "OFFLINE:BRIDGE_OFFLINE", "OFFLINE:NONE"],
        },
    }
