"""Mutation tests prove that runtime acceptance helpers actually reject regressions."""

import copy
import io
import json

import pytest

from tests.smoke.catalog import expectation, load_catalog
from tests.smoke.openhab_log_guard import check_since, snapshot
from tests.smoke.verify_openhab_rest import compare


@pytest.fixture
def logs(tmp_path):
    paths = (tmp_path / "openhab.log", tmp_path / "events.log")
    for path in paths:
        path.write_text("2026-11-28 12:00:00.000 [ERROR] - old startup error\n", encoding="utf-8")
    return paths


def append(path, text):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(text + "\n")


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "line",
    [
        "2026-11-28 12:00:01.000 [ERROR] [knx] - unexpected failure",
        "2026-11-28 12:00:01.000 [ FATAL ] - load failed",
        "2026-11-28 12:00:01.000 [WARN ] - Could not load model knx.items",
        "2026-11-28 12:00:01.000 [WARN ] - Item Missing does not exist",
        "YAMLException: invalid syntax",
        "SAXParseException in configuration",
        "IllegalArgumentException: bad channel",
        "failed to register channel",
        "2026-12-06 23:09:52.203 [ERROR] [Events.Framework] - FrameworkEvent ERROR",
        "[ERROR] - Unsupported 'Bundle-ManifestVersion' value: 1",
        "configuration error: broken thing",
        "[WARN ] - DSL model 'knx.things' is either empty or cannot be parsed correctly!",
        "[WARN ] - YAML model yaml/knx.yaml: version is missing or not a number. Ignoring model.",
        '[WARN ] - Cannot add Thing. It exists already from provider "GenericThingProvider"!',
    ],
)
def test_guard_rejects_each_error_in_both_logs(logs, tmp_path, index, line):
    baseline = snapshot(logs)
    append(logs[index], line)
    report = tmp_path / "report.json"
    with pytest.raises(AssertionError, match="New openHAB errors"):
        check_since(baseline, "mutation", report, logs)
    data = json.loads(report.read_text())
    assert data["status"] == "failed"
    assert data["fatal_lines"][0]["line"] == line


TIMEOUT = (
    "2026-11-28 12:00:01.123 [ERROR] [/IP Tunneling udp://192.0.2.1:3671] - "
    "establishing connection failed, timeout connecting to control endpoint udp://192.0.2.1:3671"
)


@pytest.mark.parametrize("logger", ["/IP", "et/IP"])
def test_only_exact_documentation_gateway_timeout_is_expected(logs, tmp_path, logger):
    baseline = snapshot(logs)
    line = TIMEOUT.replace("[/IP", "[" + logger)
    append(logs[0], line)
    data = check_since(baseline, "timeout", tmp_path / "report.json", logs)
    assert data["expected_gateway_timeouts"] == [{"file": "openhab.log", "line": line}]
    assert not data["fatal_lines"]


@pytest.mark.parametrize(
    "line",
    [
        TIMEOUT.replace("192.0.2.1", "192.0.2.2"),
        TIMEOUT.replace(":3671", ":3672"),
        TIMEOUT.replace("timeout connecting", "authentication failed connecting"),
        TIMEOUT + " (another failure)",
        TIMEOUT.replace("[/IP Tunneling", "[knx /IP Tunneling"),
        TIMEOUT + "\n[ERROR] another unrelated failure",
    ],
)
def test_timeout_exception_does_not_hide_other_errors(logs, tmp_path, line):
    baseline = snapshot(logs)
    append(logs[0], line)
    with pytest.raises(AssertionError):
        check_since(baseline, "not-allowed", tmp_path / "report.json", logs)


def test_guard_ignores_only_prebaseline_lines(logs, tmp_path):
    baseline = snapshot(logs)
    append(logs[0], "[INFO ] - configuration loaded")
    data = check_since(baseline, "clean", tmp_path / "report.json", logs)
    assert data["status"] == "passed"
    assert data["segments"][0]["offset"] == baseline[str(logs[0])][1]


@pytest.mark.parametrize("index", [0, 1])
def test_missing_log_is_failure(logs, tmp_path, index):
    baseline = snapshot(logs)
    logs[index].unlink()
    with pytest.raises(FileNotFoundError):
        check_since(baseline, "missing", tmp_path / "report.json", logs)
    assert json.loads((tmp_path / "report.json").read_text())["status"] == "failed"


def test_rotation_reads_old_tail_and_new_file(logs, tmp_path):
    baseline = snapshot(logs)
    append(logs[0], "[ERROR] old tail must not be lost")
    logs[0].rename(logs[0].with_suffix(".log.1"))
    logs[0].write_text("[INFO] new file\n")
    with pytest.raises(AssertionError, match="old tail must not be lost"):
        check_since(baseline, "rotated", tmp_path / "report.json", logs)


@pytest.mark.parametrize(
    "old_tail,new_line",
    [("[ERROR] old compressed tail", "[INFO] new"), ("[INFO] old", "[ERROR] new file")],
)
def test_rotated_inode_remains_observed_after_compression(logs, tmp_path, old_tail, new_line):
    baseline = snapshot(logs)
    # Emulate the retained POSIX descriptor without requiring unlink-open-file
    # semantics on Windows; Linux CI also exercises actual service rotation.
    append(logs[0], old_tail)
    if str(logs[0]) not in baseline.streams:
        baseline.streams[str(logs[0])] = io.BytesIO(logs[0].read_bytes())
    logs[0].rename(tmp_path / "old-unlinked-log")
    logs[0].write_text(new_line + "\n")
    (tmp_path / "old-unlinked-log").unlink()
    with pytest.raises(AssertionError, match="New openHAB errors"):
        check_since(baseline, "compressed", tmp_path / "report.json", logs)


def test_preserved_log_streams_can_be_closed_explicitly(logs):
    baseline = snapshot(logs)
    streams = list(baseline.streams.values())
    baseline.close()
    baseline.close()
    assert all(stream.closed for stream in streams)
    assert baseline.streams == {}


def test_unrecoverable_rotation_still_fails_closed(logs, tmp_path):
    baseline = snapshot(logs)
    baseline.close()
    logs[0].rename(tmp_path / "deleted-log")
    logs[0].write_text("new log\n")
    (tmp_path / "deleted-log").unlink()
    with pytest.raises(AssertionError, match="Lost log segment"):
        check_since(baseline, "lost", tmp_path / "report.json", logs)


def test_second_rotation_cannot_silently_drop_an_intermediate_segment(logs, tmp_path):
    baseline = snapshot(logs)
    logs[0].rename(logs[0].with_suffix(".log.1"))
    logs[0].write_text("[INFO] first replacement\n")
    check_since(baseline, "first", tmp_path / "report.json", logs)
    logs[0].rename(logs[0].with_suffix(".log.2"))
    logs[0].write_text("[INFO] second replacement\n")
    with pytest.raises(AssertionError, match="Multiple log rotations"):
        check_since(baseline, "second", tmp_path / "report.json", logs)


@pytest.mark.parametrize("kind", ["dsl", "yaml"])
@pytest.mark.parametrize("content", [b"", b"actual active model"])
def test_empty_model_warning_is_allowed_only_for_explicit_inactive_empty_file(
    logs, tmp_path, kind, content
):
    name = "knx.things" if kind == "dsl" else "knx.yaml"
    model = tmp_path / name
    model.write_bytes(content)
    line = (
        "[WARN ] - DSL model 'knx.things' is either empty or cannot be parsed correctly!"
        if kind == "dsl"
        else "[WARN ] - YAML model yaml/knx.yaml: version is missing or not a number. Ignoring model."
    )
    baseline = snapshot(logs)
    append(logs[0], line)
    if content:
        with pytest.raises(AssertionError, match="New openHAB errors"):
            check_since(baseline, "active", tmp_path / "report.json", logs, empty_models=[model])
    else:
        report = check_since(
            baseline, "inactive", tmp_path / "report.json", logs, empty_models=[model]
        )
        assert report["expected_empty_models"] == [{"file": "openhab.log", "line": line}]


def test_startup_voice_warning_is_recorded_without_hiding_model_failures(logs, tmp_path):
    baseline = snapshot(logs)
    line = "[WARN ] [VoiceManagerConfiguration] - No configuration description found for system:voice, unable to apply defaults!"
    append(logs[0], line)
    report = check_since(baseline, "startup", tmp_path / "report.json", logs)
    assert report["warnings"] == [{"file": "openhab.log", "line": line}]
    append(logs[0], "[WARN ] - unable to apply invalid Thing model")
    with pytest.raises(AssertionError):
        check_since(baseline, "model-error", tmp_path / "report.json", logs)


def test_truncation_fails_closed(logs, tmp_path):
    baseline = snapshot(logs)
    logs[0].write_bytes(b"x")
    with pytest.raises(AssertionError, match="truncated"):
        check_since(baseline, "truncated", tmp_path / "report.json", logs)


@pytest.fixture
def runtime():
    case = next(case for case in load_catalog()["valid"] if case["source"] == "flags-11.json")
    expected = expectation(case)
    items, things, links = [], [], []
    for name, item in expected["model"]["items"].items():
        items.append(
            {
                "name": name,
                "type": item["type"] + (":" + item["dimension"] if item.get("dimension") else ""),
                "label": item.get("label", ""),
                "category": item.get("icon", ""),
                "groupNames": item.get("groups", []),
                "tags": item.get("tags", []),
                "metadata": copy.deepcopy(item.get("metadata", {})),
            }
        )
        if item.get("channel"):
            links.append({"itemName": name, "channelUID": item["channel"]})
    for uid, thing in expected["model"]["things"].items():
        things.append(
            {
                "UID": uid,
                "bridgeUID": thing.get("bridge"),
                "configuration": copy.deepcopy(thing.get("config", {})),
                "statusInfo": {
                    "status": "OFFLINE",
                    "statusDetail": (
                        "COMMUNICATION_ERROR" if uid == "knx:ip:bridge" else "BRIDGE_OFFLINE"
                    ),
                },
                "channels": [
                    {
                        "uid": f"{uid}:{name}",
                        "channelTypeUID": "knx:" + channel["type"],
                        "configuration": copy.deepcopy(channel["config"]),
                    }
                    for name, channel in thing.get("channels", {}).items()
                ],
            }
        )
    return expected, items, things, links


def test_rest_oracle_accepts_complete_model_and_unmanaged_items(runtime):
    expected, items, things, links = runtime
    items.append({"name": "unmanaged"})
    assert compare(expected, items, things, links) == []


@pytest.mark.parametrize("key", ["sendUpDownForExtents", "stop", "stopSameDirection"])
@pytest.mark.parametrize("wanted,observed", [(True, 1), (False, 0)])
def test_homekit_option_boolean_cannot_be_replaced_with_numeric_value(
    runtime, key, wanted, observed
):
    expected, items, things, links = runtime
    name = "equipment_i_EG_RM1_Jalousie01JalousieAufAb"
    expected["model"]["items"][name]["metadata"]["homekit"]["config"][key] = wanted
    item = next(item for item in items if item["name"] == name)
    item["metadata"]["homekit"]["config"][key] = observed
    assert any("not boolean" in error for error in compare(expected, items, things, links))


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_item",
        "wrong_type",
        "wrong_label",
        "wrong_icon",
        "wrong_group",
        "wrong_tags",
        "missing_metadata",
        "wrong_metadata",
        "wrong_parameter",
        "wrong_homekit_instance",
        "boolean_homekit_instance",
        "missing_thing",
        "missing_channel",
        "wrong_dpt",
        "wrong_ga",
        "wrong_channel_type",
        "wrong_bridge",
        "wrong_gateway",
        "offline_configuration_error",
        "missing_link",
        "wrong_link",
        "extra_link",
        "stale_item",
        "stale_channel",
        "stale_metadata",
    ],
)
def test_rest_oracle_rejects_each_mutation(runtime, mutation):
    expected, items, things, links = runtime
    item = next(item for item in items if item["name"] == "i_EG_RM1_Pumpe01Schalten")
    owned_items, owned_channels = set(expected["model"]["items"]), set()
    channel = things[1]["channels"][0] if things[1]["channels"] else things[0]["channels"][0]
    device = next(thing for thing in things if thing["UID"] == "knx:device:bridge:generic")
    bridge = next(thing for thing in things if thing["UID"] == "knx:ip:bridge")
    match mutation:
        case "missing_item":
            items.remove(item)
        case "wrong_type":
            item["type"] = "String"
        case "wrong_label":
            item["label"] = "wrong"
        case "wrong_icon":
            item["category"] = "wrong"
        case "wrong_group":
            item["groupNames"] = ["wrong"]
        case "wrong_tags":
            item["tags"] = ["wrong"]
        case "missing_metadata":
            item["metadata"].pop("synonyms")
        case "wrong_metadata":
            item["metadata"]["synonyms"]["value"] = "wrong"
        case "wrong_parameter":
            item["metadata"]["homekit"]["config"]["wrong"] = "true"
        case "wrong_homekit_instance":
            item["metadata"]["homekit"]["config"]["instance"] = "1"
        case "boolean_homekit_instance":
            item["metadata"]["homekit"]["config"]["instance"] = True
        case "missing_thing":
            things.remove(device)
        case "missing_channel":
            device["channels"].remove(channel)
        case "wrong_dpt":
            channel["configuration"] = {"ga": "99.999:1/0/1"}
        case "wrong_ga":
            channel["configuration"][next(iter(channel["configuration"]))] = "1/7/255"
        case "wrong_channel_type":
            channel["channelTypeUID"] = "knx:string"
        case "wrong_bridge":
            device["bridgeUID"] = "knx:ip:wrong"
        case "wrong_gateway":
            bridge["configuration"]["ipAddress"] = "192.0.2.2"
        case "offline_configuration_error":
            device["statusInfo"]["statusDetail"] = "CONFIGURATION_ERROR"
        case "missing_link":
            links.pop()
        case "wrong_link":
            links[0]["channelUID"] = links[-1]["channelUID"]
        case "extra_link":
            links.append(
                {"itemName": item["name"], "channelUID": "knx:device:bridge:generic:wrong"}
            )
        case "stale_item":
            items.append({"name": "old_item"})
            owned_items.add("old_item")
        case "stale_channel":
            device["channels"].append({"uid": "knx:device:bridge:generic:old"})
            owned_channels.add("knx:device:bridge:generic:old")
        case "stale_metadata":
            item = next(item for item in items if "homekit" not in item.get("metadata", {}))
            item["metadata"]["homekit"] = {"value": "stale"}
    assert compare(expected, items, things, links, owned_items, owned_channels), mutation
