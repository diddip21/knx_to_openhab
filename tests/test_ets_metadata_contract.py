"""Issue #90: contracts through the production reader and three-pass generator."""

import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

import knxproject_to_openhab as reader
from tests.fixtures.openhab_e2e.build_catalog import (
    PUBLIC_PASSWORD,
    archive_bytes,
    protected_archive,
)
from tests.test_ets_catalog import generate
from tests.test_rollershutter_homekit_extents import _generate

CATALOG = Path(__file__).parent / "fixtures/openhab_e2e"
PUMP = "i_EG_RM1_Pumpe01Schalten"
SCENE = "i_EG_RM1_Szenen01Aufruf"


def metadata_project():
    return json.loads((CATALOG / "t03-metadata/flags-00.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", ["homekit", "alexa"])
@pytest.mark.parametrize(
    "text,expected",
    [
        ("{key}", True),
        (" {key} = FALSE ", False),
        ("{key}=YeS", True),
        ("kein {key}", False),
        ("{key}_backup", False),
        ("{key}=0", False),
        ("{key}=true;{key}=true", True),
        ("", False),
        (None, False),
    ],
)
def test_project_flags_use_whole_trimmed_tokens(key, text, expected):
    project = {"info": {"comment": text.format(key=key) if text is not None else None}}
    assert getattr(reader, f"is_{key}_enabled")(project) is expected


@pytest.mark.parametrize("key", ["homekit", "alexa"])
@pytest.mark.parametrize("value", ["t.r.u.e", "maybe", "", "true;{key}=false"])
def test_invalid_or_contradictory_flags_fail_clearly(key, value):
    with pytest.raises(ValueError, match=key):
        getattr(reader, f"is_{key}_enabled")(
            {"info": {"comment": f"{key}=" + value.format(key=key)}}
        )


@pytest.mark.parametrize("comment,ignored", [(" IGNORE ", True), ("do_not_ignore", False)])
def test_comment_ignore_is_an_exact_tag(comment, ignored):
    project = metadata_project()
    project["group_addresses"]["1/0/21"]["comment"] = comment
    found = {address["Address"] for address in reader.get_addresses(project)}
    assert ("1/0/21" not in found) is ignored


def test_description_values_and_priority_are_preserved():
    project = metadata_project()
    project["group_addresses"]["1/0/21"]["description"] = (
        " Icon = Pump ; Semantic = Control, Water ; Name = Wohnzimmer ;"
        " Synonyms = Wasser,Pumpe ; Debug "
    )
    items, _, model = _generate(project, reader.config["general"])
    pump = model["items"][PUMP]
    assert pump["label"] == "Wohnzimmer"
    assert pump["icon"] == "Pump"
    assert pump["tags"] == ["Control", "Water"]
    assert pump["metadata"]["synonyms"]["value"] == "Wasser, Pumpe"
    assert '"Wohnzimmer"' in items
    assert any(
        widget.get("visibility")
        for frame in model["sitemaps"]["knx"]["widgets"]
        for room in frame["widgets"]
        for widget in room.get("widgets", [])
        if widget.get("item") == PUMP
    )


@pytest.mark.parametrize("description", [" ignore ", "IGNORE;influx"])
def test_ignored_status_cannot_be_consumed_by_another_channel(description):
    project = metadata_project()
    project["group_addresses"]["1/0/2"]["description"] = description
    _, _, model = _generate(project, reader.config["general"])
    assert (
        model["things"]["knx:device:bridge:generic"]["channels"]["i_EG_RM1_Licht01Schalten"][
            "config"
        ]["ga"]
        == "1/0/1"
    )
    assert not any("Licht01Status" in name for name in model["items"])


@pytest.mark.parametrize("description,persisted", [(" INFLUX ", True), ("kein_influx", False)])
@pytest.mark.parametrize("output_format", ["legacy", "yaml"])
def test_persistence_requires_an_exact_description_tag(
    tmp_path, description, persisted, output_format
):
    project = metadata_project()
    project["group_addresses"]["1/0/21"]["description"] = description
    source = tmp_path / "metadata.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    target = tmp_path / "output"
    generate(source, target, output_format)
    persistence = (target / "persistence/influxdb.persist").read_text(encoding="utf-8")
    assert persistence.count(PUMP) == int(persisted)


@pytest.mark.parametrize(
    "description", ["icon=movecontrol;1='Cooking', 64='TV'", "1='Cooking',64='TV';icon=movecontrol"]
)
def test_scene_mapping_is_independent_of_other_tags(description):
    project = metadata_project()
    project["group_addresses"]["1/0/18"]["description"] = description
    _, _, model = _generate(project, reader.config["general"])
    assert model["items"][SCENE]["metadata"]["commandDescription"]["config"]["options"] == (
        "0.0=Cooking,63.0=TV"
    )


@pytest.mark.parametrize(
    "description", ["0='Zero'", "65='TooHigh'", "1='A',1='B'", "1=", "1='A=B'"]
)
def test_invalid_scene_mappings_are_rejected(description):
    project = metadata_project()
    project["group_addresses"]["1/0/18"]["description"] = description
    with pytest.raises(ValueError, match="scene"):
        _generate(project, reader.config["general"])


@pytest.mark.parametrize("description", ['name=Bad"Label', "name=", "icon=bad>icon", "synonyms="])
def test_unrenderable_description_values_are_rejected(description):
    project = metadata_project()
    project["group_addresses"]["1/0/21"]["description"] = description
    with pytest.raises(ValueError, match="tag"):
        _generate(project, reader.config["general"])


def test_floor_and_room_tags_share_the_same_contract(caplog):
    project = metadata_project()
    building = next(iter(project["locations"].values()))
    floor = next(iter(building["spaces"].values()))
    room = next(iter(floor["spaces"].values()))
    floor["description"] = " NAME = Erst ;name=Erdgeschoss; Synonyms = Unten,EG "
    room["description"] = " NAME = Küche ; Semantic = Kitchen ; ICON = kitchen "
    _, _, model = _generate(project, reader.config["general"])
    assert model["items"]["map1"]["label"] == "Erdgeschoss"
    assert model["items"]["map1"]["metadata"]["synonyms"]["value"] == "Unten, EG"
    assert model["items"]["map1_1"]["label"] == "Küche"
    assert model["items"]["map1_1"]["tags"] == ["Kitchen"]
    frame = model["sitemaps"]["knx"]["widgets"][0]
    assert frame["label"] == "Erdgeschoss"
    assert frame["widgets"][0]["label"] == "Küche"
    assert "Duplicate" in caplog.text


def archive_with_metadata(
    path,
    comment,
    *,
    protected=False,
    building_name="Test House",
    influx=True,
    scene_description=None,
):
    """Change only standard documented attributes in a public synthetic archive."""
    with ZipFile(CATALOG / "t03-metadata/project-a.knxproj") as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    meta = next(name for name in members if name.endswith("/project.xml"))
    xml = ET.fromstring(members[meta])
    xml.find("{*}Project/{*}ProjectInformation").set("Comment", comment)
    members[meta] = ET.tostring(xml)
    installation = next(name for name in members if name.endswith("/0.xml"))
    xml = ET.fromstring(members[installation])
    xml.find(".//{*}Locations/{*}Space").set("Name", building_name)
    for ga in xml.findall(".//{*}GroupAddress"):
        if "Pumpe01" in ga.get("Name", ""):
            ga.set("Description", "name=Wohnzimmer" + (";influx" if influx else ""))
        if scene_description is not None and "Szenen01" in ga.get("Name", ""):
            ga.set("Description", scene_description)
    members[installation] = ET.tostring(xml)
    path.write_bytes(protected_archive(members) if protected else archive_bytes(members))
    return path


@pytest.mark.parametrize("protected", [False, True])
def test_real_archive_project_comment_is_imported(tmp_path, protected):
    path = archive_with_metadata(
        tmp_path / "flags.knxproj", " homekit=true ; alexa=false ", protected=protected
    )
    project = reader.parse_knx_project(path, password=PUBLIC_PASSWORD if protected else None)
    assert reader.is_homekit_enabled(project) is True
    assert reader.is_alexa_enabled(project) is False
    _, _, model = _generate(deepcopy(project), reader.config["general"])
    assert any("homekit" in item.get("metadata", {}) for item in model["items"].values())
    assert not any("alexa" in item.get("metadata", {}) for item in model["items"].values())


def test_rtf_comment_and_missing_comment_remain_supported(tmp_path):
    path = archive_with_metadata(tmp_path / "rtf.knxproj", r"{\rtf1\ansi homekit=true;alexa=false}")
    assert reader.is_homekit_enabled(reader.parse_knx_project(path))
    project = reader.parse_knx_project(CATALOG / "t01-parser/project-a.knxproj")
    assert reader.is_homekit_enabled(project) is False
    assert reader.is_alexa_enabled(project) is False


@pytest.mark.parametrize("output_format", ["legacy", "yaml"])
def test_cli_archive_flags_and_tags_reach_output(tmp_path, output_format):
    root = Path(__file__).resolve().parents[1]
    source = archive_with_metadata(tmp_path / "cli.knxproj", "homekit=true;alexa=false")
    data = tmp_path / "data"
    data.mkdir()
    target = tmp_path / "output"
    cfg = json.loads((root / "config.json").read_text(encoding="utf-8"))
    cfg["output_format"] = output_format
    (data / "generator.json").write_text(json.dumps(cfg), encoding="utf-8")
    (tmp_path / "config.json").write_text(
        json.dumps({"openhab_path": str(target)}), encoding="utf-8"
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith("KNXOH_")}
    env.update(
        KNXOH_CONFIG_DIR=str(tmp_path),
        KNXOH_DATA_DIR=str(data),
        KNXOH_PATHS_FILE=str(tmp_path / "absent.env"),
    )
    # CLI keeps its normal diagnostic dump in cwd/tests, isolated here as well.
    (tmp_path / "tests").mkdir()
    for template in root.glob("*.template"):
        (tmp_path / template.name).write_bytes(template.read_bytes())
    result = subprocess.run(
        [sys.executable, str(root / "knxproject_to_openhab.py"), "--file_path", str(source)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    output = (
        target / ("items/knx.items" if output_format == "legacy" else "yaml/knx.yaml")
    ).read_text(encoding="utf-8")
    assert "Wohnzimmer" in output and "homekit" in output
    assert "alexa" not in output
    assert (target / "persistence/influxdb.persist").read_text(encoding="utf-8").count(PUMP) == 1


def test_metadata_priority_and_disabled_integrations(monkeypatch):
    import ets_to_openhab as generator

    defines = deepcopy(reader.config["defines"])
    defines["switch"]["change_metadata"] = {
        "Pumpe": {
            "semantic_info": '["Control", "Pressure"]',
            "item_icon": "fan",
            "equipment": "Pump",
            "homekit": ', homekit="Switchable"',
            "alexa": ', alexa="Switch"',
        }
    }
    monkeypatch.setitem(reader.config, "defines", defines)
    mappings = deepcopy(generator.datapoint_mappings)
    mappings["DPST-9-1"]["semantic_info"] = '["Measurement", "Pressure"]'
    monkeypatch.setattr(generator, "datapoint_mappings", mappings)
    project = metadata_project()
    _, _, model = _generate(deepcopy(project), reader.config["general"])
    pump = model["items"][PUMP]
    assert pump["tags"] == ["control"]  # description > change_metadata
    assert pump["icon"] == "pump"
    assert not {"homekit", "alexa"} & pump.get("metadata", {}).keys()
    assert model["items"]["equipment_" + PUMP]["tags"] == ["Pump"]
    assert model["items"]["i_EG_RM1_Temperatur01IstTemperatur"]["tags"] == [
        "Measurement",
        "Pressure",
    ]
    project["group_addresses"]["1/0/21"]["description"] = "unknown=future;debug;debug"
    _, _, model = _generate(project, reader.config["general"])
    assert model["items"][PUMP]["tags"] == ["Control", "Pressure"]
    assert model["items"][PUMP]["icon"] == "fan"


def test_scene_without_mapping_has_a_visible_warning(caplog):
    project = metadata_project()
    project["group_addresses"]["1/0/18"]["description"] = "icon=movecontrol"
    _, _, model = _generate(project, reader.config["general"])
    assert SCENE not in model["items"]
    assert "no mapping for scene" in caplog.text


@pytest.mark.parametrize(
    "icon", ["material:favorite", "oh:classic:switch", "if:mdi:lightbulb", "custom.svg"]
)
def test_existing_openhab_icon_sources_are_preserved(icon):
    project = metadata_project()
    project["group_addresses"]["1/0/21"]["description"] = "icon=" + icon
    items, _, model = _generate(project, reader.config["general"])
    assert model["items"][PUMP]["icon"] == icon
    assert f"<{icon}>" in items


def test_group_range_and_configured_keyword_sources(monkeypatch):
    general = {
        **reader.config["general"],
        "central_function_keyword": "shared",
        "notification_sensor_keyword": "alert",
    }
    monkeypatch.setitem(reader.config, "general", general)
    project = metadata_project()
    ga = project["group_addresses"]["1/0/21"]
    ga["name"] = "SHARED function"
    assert reader.check_is_centralFunction(ga, project["group_ranges"])
    ga["name"] = "Ordinary function"
    assert not reader.check_is_centralFunction(ga, project["group_ranges"])
    project["group_ranges"]["1"]["name"] = "ALERT functions"
    assert reader.check_is_notification_sensor(ga, project["group_ranges"])
    project["group_ranges"]["1"]["name"] = "=EG"
    project["group_ranges"]["1"]["group_ranges"]["1/0"]["name"] = "SHARED functions"
    assert reader.check_is_centralFunction(ga, project["group_ranges"])
