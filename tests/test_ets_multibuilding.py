"""Fail closed before exporting an unsupported multi-building project (#142)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from xknxproject import XKNXProj

import knxproject_to_openhab as reader
from tests.fixtures.multibuilding import project_archive
from tests.fixtures.openhab_e2e.build_catalog import normalize_parser

ROOT = Path(__file__).resolve().parents[1]
ERROR = "Multiple buildings are not supported"
FIXTURE = ROOT / "tests/fixtures/openhab_e2e/t11-multiple-buildings/project.knxproj"


def test_committed_synthetic_archive_and_parser_reference_match():
    assert FIXTURE.read_bytes() == project_archive()
    assert FIXTURE.with_name("project-empty.knxproj").read_bytes() == project_archive(
        empty_second=True
    )
    parsed = normalize_parser(XKNXProj(str(FIXTURE)).parse())
    assert parsed == json.loads(FIXTURE.with_suffix(".json").read_text(encoding="utf-8"))
    buildings = list(parsed["locations"].values())
    assert [building["name"] for building in buildings] == ["Haus A", "Haus B"]
    assert len(parsed["devices"]) == 2
    assert len(parsed["group_addresses"]) == 4


@pytest.mark.parametrize("variant", ["added", "removed", "moved"])
def test_committed_address_changes_are_reproducible_and_rejected(tmp_path, variant):
    path = FIXTURE.with_name(f"project-{variant}.knxproj")
    assert path.read_bytes() == project_archive(variant=variant)
    project = XKNXProj(str(path)).parse()
    assert len(project["group_addresses"]) == {"added": 5, "removed": 3, "moved": 4}[variant]
    with pytest.raises(ValueError, match=ERROR):
        reader.create_building(project)


@pytest.mark.parametrize("empty_second", [False, True])
def test_real_parser_two_buildings_are_rejected_before_address_assignment(tmp_path, empty_second):
    source = tmp_path / "two-buildings.knxproj"
    source.write_bytes(project_archive(empty_second=empty_second))
    project = XKNXProj(str(source)).parse()
    assert len(project["locations"]) == 2
    assert len(project["group_addresses"]) == 4
    with pytest.raises(ValueError, match=ERROR):
        reader.create_building(project)


@pytest.mark.parametrize("output_format", ["legacy", "yaml"])
@pytest.mark.parametrize("read_dump", [False, True])
def test_actual_cli_rejects_multiple_buildings_without_changing_outputs(
    tmp_path, output_format, read_dump
):
    source = tmp_path / "two-buildings.knxproj"
    source.write_bytes(project_archive())
    if read_dump:
        project = normalize_parser(XKNXProj(str(source)).parse())
        source = tmp_path / "two-buildings.json"
        source.write_text(json.dumps(project), encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    sentinel = output / "operator.items"
    sentinel.write_bytes(b'Switch Operator_Item "preserved"\n')
    before = {p.name: p.read_bytes() for p in output.iterdir()}
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cfg.update(output_format=output_format, openhab_path=str(output))
    for key, name in (
        ("items_path", "knx.items"),
        ("things_path", "knx.things"),
        ("sitemaps_path", "knx.sitemap"),
        ("yaml_path", "knx.yaml"),
        ("influx_path", "influxdb.persist"),
        ("fenster_path", "fenster.rules"),
    ):
        cfg[key] = str(output / name)
    data = tmp_path / "data"
    data.mkdir()
    (data / "generator.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("KNXOH_")}
    env.update(
        KNXOH_INSTALL_DIR=str(ROOT),
        KNXOH_DATA_DIR=str(data),
        KNXOH_CONFIG_DIR=str(tmp_path),
        KNXOH_PATHS_FILE=str(tmp_path / "absent.env"),
    )
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "knxproject_to_openhab.py"),
            "--file_path",
            str(source),
            *(["--readDump"] if read_dump else []),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode != 0
    assert ERROR in result.stderr
    assert {p.name: p.read_bytes() for p in output.iterdir()} == before
