"""Frozen byte/state contract for the generator refactoring in Issue #80."""

import json
import os
from pathlib import Path

import pytest
import yaml

from scripts.capture_generator_baseline import (
    FORMATS,
    OUTPUT_PATHS,
    PROJECTS,
    file_bytes,
    fingerprints,
    run_capture,
)

REFERENCE = Path(__file__).parent / "fixtures/expected_output/generator_baseline.json"


@pytest.fixture(scope="module")
def captures(tmp_path_factory):
    root = tmp_path_factory.mktemp("generator-baseline")
    results = {}
    for case in PROJECTS:
        for output_format in FORMATS:
            destination = root / case / output_format
            run_capture(case, output_format, destination)
            results[case, output_format] = file_bytes(destination)
    return results


@pytest.mark.parametrize("case", PROJECTS)
@pytest.mark.parametrize("output_format", FORMATS)
def test_complete_output_and_export_state_match_frozen_baseline(captures, case, output_format):
    # Missing references must fail, never silently skip the compatibility gate.
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    newline = "crlf" if os.linesep == "\r\n" else "lf"
    expected = reference["cases"][f"{case}/{output_format}"][newline]
    actual = fingerprints(captures[case, output_format])
    assert actual.keys() == expected.keys(), "Generated file set changed"
    changed = [name for name in expected if actual[name] != expected[name]]
    assert not changed, f"Byte/state changes for {case}/{output_format}: {changed}"


@pytest.mark.parametrize("output_format", FORMATS)
def test_output_format_emits_only_its_model_files(captures, output_format):
    files = captures["Mini", output_format]
    common = {OUTPUT_PATHS["influx_path"], OUTPUT_PATHS["fenster_path"], "@state.json"}
    model = (
        {OUTPUT_PATHS["yaml_path"]}
        if output_format == "yaml"
        else {OUTPUT_PATHS[key] for key in ("items_path", "things_path", "sitemaps_path")}
    )
    assert set(files) == common | model


def test_composite_feedback_addresses_are_consumed_before_generic_mapping(captures):
    files = captures["Mini", "yaml"]
    model = yaml.safe_load(files["yaml/knx.yaml"])
    channels = model["things"]["knx:device:bridge:generic"]["channels"]
    assert set(channels) == {
        "i_EG_RM1_DimmenDimmWert",
        "i_EG_RM1_JalousieJalousieAufAb",
        "i_EG_RM1_HeizenBetriebsartvorwahl",
    }
    assert channels["i_EG_RM1_DimmenDimmWert"]["config"] == {
        "position": "1/1/1+<1/1/2",
        "switch": "1/1/3",
    }
    state = json.loads(files["@state.json"])
    assert state["remaining_addresses"] == []
    assert state["pending_addresses"] == []


def test_tags_contacts_and_unused_addresses_reach_their_consumers(captures):
    files = captures["MiniEdges", "yaml"]
    model = yaml.safe_load(files["yaml/knx.yaml"])
    items = model["items"]
    temperature = items["i_EG_RM1_Temperatur"]
    assert temperature["icon"] == "temperature"
    assert "i_EG_RM1_Ignoriert" not in items
    assert "i_EG_RM1_Unbekannt" not in items
    state = json.loads(files["@state.json"])
    assert state["influx_items"] == ["i_EG_RM1_Temperatur"]
    assert state["window_contacts"] == [
        {"item_name": "i_EG_RM1_Fenster", "name": "=EG +RM1 Fenster"}
    ]
    assert state["remaining_addresses"] == ["1/4/5"]
    assert b"i_EG_RM1_Temperatur: strategy = everyUpdate" in files["persistence/influxdb.persist"]
    assert items["i_EG_RM1_DimmenDimmWert"]["metadata"]["homekit"]["config"] == {"instance": 1}
    assert "alexa" in items["i_EG_RM1_Temperatur"]["metadata"]
    widgets = model["sitemaps"]["knx"]["widgets"][0]["widgets"][0]["widgets"]
    temperature_widget = next(
        widget for widget in widgets if widget["item"] == "i_EG_RM1_Temperatur"
    )
    assert temperature_widget["visibility"] == [
        {"item": "extended_view", "operator": "==", "argument": "ON"}
    ]
    assert items["i_EG_RM1_Szene"]["metadata"]["commandDescription"]["config"]["options"] == (
        "0.0=Kochen,1.0=TV"
    )


@pytest.mark.parametrize("output_format", FORMATS)
def test_window_rule_resolves_contacts_at_execution_time(captures, output_format):
    rules = captures["MiniEdges", output_format]["rules/fenster.rules"]
    assert b"import org.openhab.core.model.script.ScriptServiceUtil" in rules
    assert b"val registry = ScriptServiceUtil.getItemRegistry()" in rules
    assert b'registry.getItem("i_EG_RM1_Fenster").state == OPEN' in rules
    assert b"i_EG_RM1_Fenster.state" not in rules
    assert b"save_fk_count_i_EG_RM1_Fenster == 15" in rules
    assert b"save_fk_count_i_EG_RM1_Fenster = 0;" in rules
    assert b'Time cron "0 * * * * ? *"' in rules


def test_incomplete_dimmer_is_reported_without_consuming_missing_feedback(captures):
    files = captures["MiniIncomplete", "yaml"]
    state = json.loads(files["@state.json"])
    expected = [{"name": "=EG +RM1 Dimmen:(Dimm Wert)", "address": "1/1/1", "dpt": "DPST-5-1"}]
    assert state["partial_dimmers"] == expected
    assert json.loads(files["partial_report.json"])["partial_dimmers"] == expected
    assert state["pending_addresses"] == []
    assert "1/1/2" not in state["remaining_addresses"]


@pytest.mark.parametrize("output_format", FORMATS)
def test_cli_read_dump_preserves_generator_contract(tmp_path, captures, output_format):
    destination = tmp_path / "cli"
    run_capture("Mini", output_format, destination, "--entry-point", "cli")
    assert file_bytes(destination) == captures["Mini", output_format]


@pytest.mark.parametrize("output_format", FORMATS)
def test_legacy_config_without_optional_homekit_keys_preserves_defaults(
    tmp_path, captures, output_format
):
    destination = tmp_path / "missing-options"
    run_capture("MiniEdges", output_format, destination, "--missing-options")
    assert file_bytes(destination) == captures["MiniEdges", output_format]
