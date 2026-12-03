"""Capture the unchanged generator in a fresh process for Issue #80.

This is a test tool, not an alternate generator. Imports deliberately happen
after installing an isolated configuration and working directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = {
    "Charne": ROOT / "tests/Charne.knxproj.json",
    "UploadJson": ROOT / "tests/upload.knxprojarchive.json",
    "Mini": ROOT / "tests/fixtures/mini_project.json",
    "MiniEdges": ROOT / "tests/fixtures/mini_project.json",
    "MiniIncomplete": ROOT / "tests/fixtures/mini_project.json",
}
FORMATS = ("legacy", "yaml")
OUTPUT_PATHS = {
    "items_path": "items/knx.items",
    "things_path": "things/knx.things",
    "sitemaps_path": "sitemaps/knx.sitemap",
    "influx_path": "persistence/influxdb.persist",
    "fenster_path": "rules/fenster.rules",
    "yaml_path": "yaml/knx.yaml",
}


def project_for_case(case):
    """Use existing projects and anonymous, deliberately small edge cases."""
    project = json.loads(PROJECTS[case].read_text(encoding="utf-8"))
    if case == "MiniIncomplete":
        del project["group_addresses"]["ga_dim_status"]
    if case == "MiniEdges":
        project["info"]["comment"] = "homekit=true;alexa=true"
        for key, name, address, dpt, description in (
            ("temperature", "Temperatur", "1/4/1", (9, 1), "influx;debug;icon=temperature"),
            ("contact", "Fenster", "1/4/2", (1, 19), ""),
            ("scene", "Szene", "1/4/3", (17, 1), "1='Kochen', 2='TV'"),
            ("ignored", "Ignoriert", "1/4/4", (9, 1), "ignore"),
            ("unsupported", "Unbekannt", "1/4/5", (250, 1), ""),
        ):
            co_id = f"co_{key}"
            project["communication_objects"][co_id] = {
                "name": name,
                "number": len(project["communication_objects"]) + 40,
                "text": name,
                "function_text": name,
                "device_address": "1.1.1",
                "channel": key,
                "dpts": [{"main": dpt[0], "sub": dpt[1]}],
                "flags": {"read": True, "write": False, "transmit": True},
                "group_address_links": [address],
            }
            project["devices"]["1.1.1"]["communication_object_ids"].append(co_id)
            project["group_addresses"][key] = {
                "name": f"=EG +RM1 {name}",
                "address": address,
                "description": description,
                "comment": "",
                "communication_object_ids": [co_id],
                "dpt": {"main": dpt[0], "sub": dpt[1]},
            }
    return project


def capture(case, output_format, destination, entry_point="generator", missing_options=False):
    """Run once, using real parsing/generation/export and no host operations."""
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    output = destination / "openhab"
    raw_config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    raw_config.update({key: str(output / value) for key, value in OUTPUT_PATHS.items()})
    raw_config.update(output_format=output_format, openhab_path=str(output))
    if missing_options:
        for key in (
            "homekit_rollershutter_sendUpDownForExtents",
            "homekit_rollershutter_stop",
            "homekit_rollershutter_stopSameDirection",
        ):
            raw_config["general"].pop(key, None)

    with tempfile.TemporaryDirectory(prefix="knx-baseline-runtime-") as temporary, chdir(temporary):
        runtime = Path(temporary)
        (runtime / "generator.json").write_text(json.dumps(raw_config), encoding="utf-8")
        project_path = runtime / "project.json"
        project_path.write_text(json.dumps(project_for_case(case)), encoding="utf-8")
        for name in ("items.template", "things.template", "sitemap.template"):
            shutil.copyfile(ROOT / name, runtime / name)
        os.environ.update(
            KNXOH_INSTALL_DIR=str(ROOT),
            KNXOH_CONFIG_DIR=str(runtime),
            KNXOH_DATA_DIR=str(runtime),
            KNXOH_BACKUP_DIR=str(runtime / "backups"),
            KNXOH_PATHS_FILE=str(runtime / "missing-paths.env"),
        )
        sys.path.insert(0, str(ROOT))
        # Only host path discovery is stubbed. Config normalization is real.
        with patch("subprocess.run", side_effect=FileNotFoundError("isolated openhab-cli")):
            import ets_to_openhab as generator
            import knxproject_to_openhab as parser
            from config import config

        config.update(openhab_path=str(output), target_user=None, target_group=None)

        if entry_point == "cli":
            sys.argv = ["knxproject_to_openhab.py", "--file_path", str(project_path), "--readDump"]
            parser.main()
        else:
            project = json.loads(project_path.read_text(encoding="utf-8"))
            building = parser.create_building(project)
            addresses = parser.get_addresses(project)
            house = parser.put_addresses_in_building(building, addresses, project)
            generator.floors = house[0]["floors"]
            generator.all_addresses = addresses
            generator.GWIP = parser.get_gateway_ip(project)
            generator.B_HOMEKIT = parser.resolve_homekit_mode(project, config.get("general"))
            generator.B_ALEXA = parser.is_alexa_enabled(project)
            generator.PRJ_NAME = house[0]["name_long"]
            generator.main(configuration=config)

        # Capture state used by remaining-address diagnostics and exports.
        # This is not a snapshot of every private local variable.
        state = {
            "remaining_addresses": [address["Address"] for address in generator.all_addresses],
            "pending_addresses": generator.used_addresses,
            "influx_items": generator.export_to_influx,
            "window_contacts": generator.FENSTERKONTAKTE,
            "partial_dimmers": generator.partial_dimmers,
            "partial_other": generator.partial_unknowns,
        }
        (destination / "state.json").write_bytes(
            json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
        )


def file_bytes(destination):
    """Include every generated file so additions/removals are observable."""
    output = Path(destination) / "openhab"
    files = {
        path.relative_to(output).as_posix(): path.read_bytes()
        for path in sorted(output.rglob("*"))
        if path.is_file()
    }
    assert "@state.json" not in files, "Generated filename collides with the state snapshot"
    files["@state.json"] = (Path(destination) / "state.json").read_bytes()
    return files


def fingerprints(files):
    return {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}


def run_capture(case, output_format, destination, *extra):
    """Keep import-time state independent of pytest and previous captures."""
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "capture",
            case,
            output_format,
            str(destination),
            *extra,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    )


def freeze(reference):
    """Explicitly record a reference; refuse to overwrite an existing one."""
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()
    result = {"baseline_commit": commit, "cases": {}}
    with tempfile.TemporaryDirectory(prefix="knx-baseline-freeze-") as temporary:
        for case in PROJECTS:
            for output_format in FORMATS:
                destination = Path(temporary) / case / output_format
                run_capture(case, output_format, destination)
                files = file_bytes(destination)
                # Only reference recording derives both platform variants.
                # Tests hash actual output bytes without any normalization.
                lf = {name: content.replace(b"\r\n", b"\n") for name, content in files.items()}
                crlf = {
                    name: content if name == "@state.json" else content.replace(b"\n", b"\r\n")
                    for name, content in lf.items()
                }
                assert files == (crlf if os.linesep == "\r\n" else lf)
                result["cases"][f"{case}/{output_format}"] = {
                    "lf": fingerprints(lf),
                    "crlf": fingerprints(crlf),
                }
    with Path(reference).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser("freeze", help="Record once before changing the generator")
    record.add_argument("reference", type=Path)
    run = commands.add_parser("capture", help="Capture one case in a fresh process")
    run.add_argument("case", choices=PROJECTS)
    run.add_argument("output_format", choices=FORMATS)
    run.add_argument("destination", type=Path)
    run.add_argument("--entry-point", choices=("generator", "cli"), default="generator")
    run.add_argument("--missing-options", action="store_true")
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args.reference)
    else:
        capture(
            args.case, args.output_format, args.destination, args.entry_point, args.missing_options
        )


if __name__ == "__main__":
    main()
