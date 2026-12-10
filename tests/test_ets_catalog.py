"""Public ETS catalog: real parser, real generator, independent fixed oracles."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from xknxproject import XKNXProj

from tests.smoke.catalog import expectation, load_catalog, source_path, text_digest

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "tests/fixtures/openhab_e2e"
CASES = [case for case in load_catalog()["valid"] if case["tier"] != "load"]


def generate(
    source,
    target,
    output_format="legacy",
    *,
    check=True,
    measure_memory=False,
    config_overrides=None,
):
    environment = os.environ.copy()
    for key in tuple(environment):
        if key.startswith("KNXOH_"):
            environment.pop(key)
    configuration = target.parent / (target.name + "-config")
    data = configuration / "data"
    data.mkdir(parents=True, exist_ok=True)
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cfg.update(config_overrides or {})
    (data / "generator.json").write_text(json.dumps(cfg), encoding="utf-8")
    (configuration / "config.json").write_text(
        json.dumps({"openhab_path": str(target)}), encoding="utf-8"
    )
    environment.update(
        KNXOH_CONFIG_DIR=str(configuration),
        KNXOH_DATA_DIR=str(data),
        KNXOH_BACKUP_DIR=str(configuration / "backups"),
        KNXOH_INSTALL_DIR=str(ROOT),
        KNXOH_PATHS_FILE=str(configuration / "absent.env"),
    )
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tests/smoke/catalog_generate.py"),
            str(source),
            str(target),
            "--format",
            output_format,
            *(["--measure-memory"] if measure_memory else []),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_synonyms_are_flat_item_metadata(tmp_path):
    """Regression: GA synonyms used to produce nested DSL braces and no comma."""
    generate(CATALOG / "t03-metadata/flags-11.json", tmp_path / "output")
    items = (tmp_path / "output/items/knx.items").read_text(encoding="utf-8")
    line = next(line for line in items.splitlines() if line.startswith("Switch   i_EG_RM1_Pumpe"))
    assert line.count("{") == line.count("}") == 1, line
    assert ', synonyms="wasser, pumpe"' in line


def test_zero_dpt_subtype_is_preserved(tmp_path):
    generate(CATALOG / "t03-metadata/flags-00.json", tmp_path / "output")
    model = json.loads((tmp_path / "output/model.json").read_text(encoding="utf-8"))
    assert model["items"]["i_EG_RM1_Text01Anzeige"]["type"] == "String"


def test_short_only_room_name_has_identical_legacy_and_yaml_tags(tmp_path):
    """A room named only +RM1 must not gain an empty tag in the DSL."""
    target = tmp_path / "output"
    generate(CATALOG / "t01-parser/project-a.knxproj", target)
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    line = next(
        line
        for line in (target / "items/knx.items").read_text(encoding="utf-8").splitlines()
        if re.match(r"Group\s+map1_1\s", line)
    )
    tags = re.search(r"\[([^]]*)\]", line)
    assert tags is not None
    assert re.findall(r'"([^"]*)"', tags.group(1)) == model["items"]["map1_1"]["tags"]


def test_window_contacts_have_one_semantic_point_and_property(tmp_path):
    generate(CATALOG / "t05-special/project-a.knxproj", tmp_path / "output")
    model = json.loads((tmp_path / "output/model.json").read_text(encoding="utf-8"))
    contacts = [item for item in model["items"].values() if item["type"] == "Contact"]
    assert len(contacts) == 4
    # Status is a Point in old and current openHAB versions; Opening is the
    # Property. OpenState is a child Property of Opening in current openHAB.
    assert all(item["tags"] == ["Status", "Opening"] for item in contacts)


def test_explicit_contact_semantics_override_is_preserved(tmp_path):
    mappings = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["datapoint_mappings"]
    mappings["DPST-1-19"]["semantic_info"] = '["Status", "OpenState"]'
    generate(
        CATALOG / "t05-special/project-a.knxproj",
        tmp_path / "output",
        config_overrides={"datapoint_mappings": mappings},
    )
    model = json.loads((tmp_path / "output/model.json").read_text(encoding="utf-8"))
    contacts = [item for item in model["items"].values() if item["type"] == "Contact"]
    assert len(contacts) == 4
    assert all(item["tags"] == ["Status", "OpenState"] for item in contacts)


@pytest.mark.parametrize(
    "bad_address",
    [
        "1/0/256",
        "1/8/1",
        "32/0/1",
        "1/2048",
        "32/1",
        "-1/0/1",
        "1/-1/1",
        "1/0/-1",
        "1/0/x",
        "1//1",
        "1/0/1/2",
        "",
        None,
        12,
        True,
        " 1/0/1",
    ],
)
def test_invalid_group_address_is_rejected_before_export(tmp_path, bad_address):
    project = json.loads((CATALOG / "t01-parser/project-a.json").read_text(encoding="utf-8"))
    project["group_addresses"]["1/0/14"]["address"] = bad_address
    source = tmp_path / "invalid-ga.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    target = tmp_path / "output"
    result = generate(source, target, check=False)
    assert result.returncode != 0, "Invalid KNX address was exported"
    assert "Invalid KNX group address" in result.stdout + result.stderr
    assert not target.exists()


@pytest.mark.parametrize("address", ["0/0/1", "31/7/255", "1/2047", "31/2047"])
def test_valid_group_address_bounds_and_both_layouts_are_preserved(tmp_path, address):
    project = json.loads((CATALOG / "t01-parser/project-a.json").read_text(encoding="utf-8"))
    project["group_addresses"]["1/0/14"]["address"] = address
    project["group_ranges"][address.split("/")[0]] = project["group_ranges"]["1"]
    source = tmp_path / "valid-boundary.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    generate(source, tmp_path / "output")
    model = json.loads((tmp_path / "output/model.json").read_text(encoding="utf-8"))
    channels = model["things"]["knx:device:bridge:generic"]["channels"]
    assert channels["i_EG_RM1_Temperatur01IstTemperatur"]["config"]["ga"] == "9.001:" + address


def test_equal_display_labels_still_belong_to_distinct_rooms(outputs):
    target = outputs[("t06-structure", "project-a.knxproj", "legacy")]
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    items = [
        (name, item)
        for name, item in model["items"].items()
        if item.get("label") == "identische anzeige"
    ]
    assert len(items) == 2
    assert items[0][0] != items[1][0]
    assert items[0][1]["groups"] != items[1][1]["groups"]


def test_ga_debug_uses_native_yaml_visibility_fields(outputs):
    target = outputs[("t03-metadata", "flags-00.json", "yaml")]
    model = yaml.safe_load((target / "yaml/knx.yaml").read_text(encoding="utf-8"))
    pump = next(
        widget
        for frame in model["sitemaps"]["knx"]["widgets"]
        for room in frame["widgets"]
        for widget in room.get("widgets", [])
        if widget.get("item") == "i_EG_RM1_Pumpe01Schalten"
    )
    assert pump["visibility"] == [{"item": "extended_view", "operator": "==", "argument": "ON"}]
    assert "visibilityRules" not in pump


def test_protected_archive_is_real_and_requires_correct_password():
    from xknxproject.exceptions import InvalidPasswordException

    source = CATALOG / "t07-invalid/protected.knxproj"
    for password in (None, "wrong-password"):
        with pytest.raises(InvalidPasswordException):
            XKNXProj(source, password=password, language="de-DE").parse()
    project = XKNXProj(source, password="synthetic-catalog-password", language="de-DE").parse()
    assert len(project["group_addresses"]) == 15
    assert project["info"]["schema_version"] == "21"


def test_unknown_dpt_is_omitted_without_losing_supported_siblings(tmp_path):
    project = json.loads((CATALOG / "t01-parser/project-a.json").read_text(encoding="utf-8"))
    project["group_addresses"]["1/0/14"]["dpt"] = {"main": 999, "sub": 999}
    source = tmp_path / "unknown-dpt.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    generate(source, tmp_path / "output")
    model = json.loads((tmp_path / "output/model.json").read_text(encoding="utf-8"))
    assert "i_EG_RM1_Temperatur01IstTemperatur" not in model["items"]
    assert "i_EG_RM1_Solltemperatur01SollTemperatur" in model["items"]
    assert "999" not in json.dumps(model)


@pytest.mark.parametrize(
    "directory", ["t01-parser", "t02-functions", "t06-two-level", "t08-medium"]
)
def test_archive_matches_parser_dump(directory):
    archive = CATALOG / directory / "project-a.knxproj"
    actual = XKNXProj(archive, language="de-DE").parse()
    actual["info"].pop("xknxproject_version", None)
    expected = json.loads(archive.with_suffix(".json").read_text(encoding="utf-8"))
    assert actual == expected
    assert actual["communication_objects"]
    assert actual["devices"]["1.1.1"]["communication_object_ids"]
    for address in actual["group_addresses"].values():
        assert address["dpt"] and address["communication_object_ids"]
        for co_id in address["communication_object_ids"]:
            assert (
                address["address"] in actual["communication_objects"][co_id]["group_address_links"]
            )


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("catalog-outputs")
    generated = {}
    for index, case in enumerate(CASES):
        for output_format in ("legacy", "yaml"):
            target = root / f"{index}-{output_format}"
            generate(source_path(case), target, output_format)
            generated[(case["id"], case["source"], output_format)] = target
    return generated


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"] + "/" + case["source"])
def test_fixed_manifest_and_legacy_yaml_parity(case, outputs):
    expected = expectation(case)
    legacy = outputs[(case["id"], case["source"], "legacy")]
    native = outputs[(case["id"], case["source"], "yaml")]
    actual = json.loads((legacy / "model.json").read_text(encoding="utf-8"))
    assert actual == expected["model"]
    assert yaml.safe_load((native / "yaml/knx.yaml").read_text(encoding="utf-8")) == actual
    metrics = json.loads((legacy / "metrics.json").read_text(encoding="utf-8"))
    assert {key: value for key, value in metrics.items() if key != "seconds"} == expected["counts"]
    assert metrics["seconds"] < 30, metrics
    for name, digest in expected["legacy_sha256"].items():
        assert text_digest(legacy / name) == digest, name
    for name in ("persistence/influxdb.persist", "rules/fenster.rules"):
        assert text_digest(native / name) == expected["legacy_sha256"][name]
    # Independent basic DSL parsing verifies actual exported IDs and link pairs,
    # rather than just comparing the generator's internal model to itself.
    lines = (legacy / "items/knx.items").read_text(encoding="utf-8").splitlines()
    item_ids = [
        match.group(1) for line in lines if (match := re.match(r'^\w+(?::\w+)?\s+(\w+)\s+"', line))
    ]
    assert len(item_ids) == len(set(item_ids)) == expected["counts"]["items"]
    assert set(item_ids) == set(actual["items"])
    links = {
        (match.group(1), match.group(2))
        for line in lines
        if (match := re.match(r'^\w+(?::\w+)?\s+(\w+)\s+.*channel="([^"]+)"', line))
    }
    assert links == {
        (name, item["channel"]) for name, item in actual["items"].items() if item.get("channel")
    }


def test_function_contracts_are_independent_of_recorded_output(outputs):
    case = next(case for case in CASES if case["id"] == "t02-functions")
    model = expectation(case)["model"]
    assert expectation(case)["counts"]["group_addresses"] == 45
    assert expectation(case)["counts"]["channels"] == 18
    channels = model["things"]["knx:device:bridge:generic"]["channels"]
    assert channels["i_EG_RM1_Dimmen01DimmWert"]["config"] == {
        "position": "1/0/3+<1/0/4",
        "switch": "1/0/5+<1/0/6",
        "increaseDecrease": "1/0/7",
    }
    assert channels["i_EG_RM1_Jalousie01JalousieAufAb"]["config"] == {
        "upDown": "1/0/8",
        "stopMove": "1/0/9",
        "position": "1/0/10+<1/0/11",
    }
    assert channels["i_EG_RM1_Heizen01Betriebsartvorwahl"]["config"] == {
        "ga": "20.102:1/0/12+<1/0/13"
    }
    assert model["items"]["i_EG_RM1_Temperatur01IstTemperatur"]["dimension"] == "Temperature"
    assert "Setpoint" in model["items"]["i_EG_RM1_Solltemperatur01SollTemperatur"]["tags"]


@pytest.mark.parametrize(
    "homekit,alexa", [(False, False), (False, True), (True, False), (True, True)]
)
def test_flags_tags_and_homekit_extents_contract(homekit, alexa, outputs):
    key = ("t03-metadata", f"flags-{int(homekit)}{int(alexa)}.json", "legacy")
    target = outputs[key]
    model = json.loads((target / "model.json").read_text(encoding="utf-8"))
    namespaces = {
        namespace for item in model["items"].values() for namespace in item.get("metadata", {})
    }
    assert ("homekit" in namespaces) is homekit
    assert ("alexa" in namespaces) is alexa
    pump = model["items"]["i_EG_RM1_Pumpe01Schalten"]
    assert pump["label"] == "pumpe" and pump["icon"] == "pump"
    assert pump["metadata"]["synonyms"]["value"] == "wasser, pumpe"
    assert not any("Ignoriert" in name for name in model["items"])
    scene = model["items"]["i_EG_RM1_Szenen01Aufruf"]
    assert (
        scene["metadata"]["commandDescription"]["config"]["options"] == "0.0=kochen,1.0=fernsehen"
    )
    if homekit:
        blinds = model["items"]["equipment_i_EG_RM1_Jalousie01JalousieAufAb"]["metadata"]["homekit"]
        assert blinds["config"]["sendUpDownForExtents"] is True
        assert "stop" not in blinds["config"] and "stopSameDirection" not in blinds["config"]
    persistence = (target / "persistence/influxdb.persist").read_text(encoding="utf-8")
    assert persistence.count("i_EG_RM1_Pumpe01Schalten") == 1
    rules = (target / "rules/fenster.rules").read_text(encoding="utf-8")
    assert 'registry.getItem("i_EG_RM1_Fenster01Kontakt").state == OPEN' in rules
    assert 'registry.getItem("i_EG_RM1_FensterZwei01Kontakt").state == OPEN' in rules


def test_changes_have_removals_additions_and_changed_dpt():
    cases = [case for case in CASES if case["id"] == "t04-changes"]
    a, b = (expectation(case)["model"] for case in cases)
    assert set(a["items"]) - set(b["items"])
    assert set(b["items"]) - set(a["items"])
    assert any("Dimmen" in name for name in set(a["items"]) - set(b["items"]))
    channel_a = a["things"]["knx:device:bridge:generic"]["channels"]
    channel_b = b["things"]["knx:device:bridge:generic"]["channels"]
    assert any(
        channel_a[name]["config"] != channel_b[name]["config"]
        for name in channel_a.keys() & channel_b.keys()
    )


@pytest.mark.parametrize(
    "case",
    [case for case in load_catalog()["invalid"] if "http_status" not in case],
    ids=lambda case: case["source"],
)
def test_negative_generator_inputs_never_export(case, tmp_path):
    target = tmp_path / "output"
    target.mkdir()
    sentinel = target / "sentinel.txt"
    sentinel.write_bytes(b"unmanaged baseline")
    result = generate(CATALOG / case["source"], target, check=False)
    assert result.returncode != 0
    assert case["error"].casefold() in (result.stdout + result.stderr).casefold()
    assert list(target.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"unmanaged baseline"


def test_catalog_rebuild_is_byte_identical():
    result = subprocess.run(
        [sys.executable, str(CATALOG / "build_catalog.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.slow
def test_large_fixture_is_deterministic_and_bounded(tmp_path):
    case = next(case for case in load_catalog()["valid"] if case["tier"] == "load")
    project = XKNXProj(source_path(case), language="de-DE").parse()
    project["info"].pop("xknxproject_version", None)
    assert project == json.loads(
        (CATALOG / case["id"] / "project-a.json").read_text(encoding="utf-8")
    )
    assert len(project["devices"]) == 40
    assert len(project["communication_objects"]) == 1200
    assert {len(device["communication_object_ids"]) for device in project["devices"].values()} == {
        30
    }
    assert len({device["space_id"] for device in project["devices"].values()}) == 40
    for label in ("first", "second"):
        target = tmp_path / label
        generate(source_path(case), target, measure_memory=True)
        metrics = json.loads((target / "metrics.json").read_text())
        assert metrics["group_addresses"] == metrics["channels"] == 1200
        assert metrics["seconds"] < 45, metrics
        assert 0 < metrics["peak_traced_bytes"] < 512 * 1024 * 1024, metrics
        assert (
            json.loads((target / "model.json").read_text(encoding="utf-8"))
            == expectation(case)["model"]
        )
    assert (tmp_path / "first/model.json").read_bytes() == (
        tmp_path / "second/model.json"
    ).read_bytes()
