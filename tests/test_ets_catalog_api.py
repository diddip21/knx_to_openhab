"""Real HTTP worker lifecycle with temporary filesystem state, no backend mocks."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

from tests.fixtures.multibuilding import project_archive
from tests.smoke.catalog import (
    CATALOG,
    MANAGED_FILES,
    expectation,
    file_snapshot,
    load_catalog,
    source_path,
)
from tests.smoke.web_deploy_e2e import WebClient, assert_backup, assert_staged, verify_files
from tests.test_ets_metadata_contract import PUMP, archive_with_metadata

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    os.name == "nt",
    reason="Production deployment uses POSIX file descriptors; exercised on Linux CI",
)


@pytest.fixture(scope="module")
def catalog_server(tmp_path_factory):
    root = tmp_path_factory.mktemp("catalog-http")
    oh = root / "openhab"
    config_dir, data, backups = (root / name for name in ("config", "data", "backups"))
    for path in (oh, config_dir, data, backups):
        path.mkdir()
    for name in MANAGED_FILES:
        path = oh / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    for name in ("unknown_report.json", "partial_report.json", "completeness_report.json"):
        (oh / name).write_bytes(b"")
    sentinel = oh / "items/catalog-unmanaged.items"
    sentinel.write_bytes(b'Switch Catalog_Unmanaged "unmanaged"\n')
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cfg["openhab_path"] = str(oh)
    for key, name in zip(
        ("items_path", "things_path", "sitemaps_path", "yaml_path", "influx_path", "fenster_path"),
        MANAGED_FILES,
    ):
        cfg[key] = str(oh / name)
    cfg["transform_dir_path"] = str(oh / "transform")
    (data / "generator.json").write_text(json.dumps(cfg), encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    (config_dir / "config.json").write_text(
        json.dumps(
            {
                "openhab_path": str(oh),
                "bind_host": "127.0.0.1",
                "port": port,
                "auth": {"enabled": False},
                "retention": {"days": 14, "max_backups": 200, "max_backups_size_mb": 1000},
            }
        ),
        encoding="utf-8",
    )
    environment = {key: value for key, value in os.environ.items() if not key.startswith("KNXOH_")}
    environment.update(
        KNXOH_INSTALL_DIR=str(ROOT),
        KNXOH_CONFIG_DIR=str(config_dir),
        KNXOH_DATA_DIR=str(data),
        KNXOH_BACKUP_DIR=str(backups),
        KNXOH_PATHS_FILE=str(root / "missing.env"),
    )
    client = WebClient(f"http://127.0.0.1:{port}")
    with (root / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "web_ui.backend"],
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                assert process.poll() is None, (root / "server.log").read_text()
                try:
                    if client.request("/api/status").status_code == 200:
                        break
                except requests.ConnectionError:
                    time.sleep(0.2)
            else:
                pytest.fail("Real catalog HTTP server did not become ready")
            yield client, oh
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


@pytest.mark.parametrize(
    "case",
    [case for case in load_catalog()["valid"] if case["tier"] != "load"],
    ids=lambda case: case["id"] + "/" + case["source"],
)
def test_http_upload_stages_fixed_manifest_without_touching_live_files(catalog_server, case):
    client, root = catalog_server
    for output_format in ("legacy", "yaml"):
        client.format(output_format)
        before = file_snapshot(root)
        job = client.upload(source_path(case))
        assert_staged(job, expectation(case), output_format)
        assert file_snapshot(root) == before
        if case["source"].endswith(".knxproj"):
            assert any("parsed knxproj" in entry["text"] for entry in job["log"])


def test_http_repeat_format_changes_and_rollback(catalog_server):
    client, root = catalog_server
    cases = [case for case in load_catalog()["valid"] if case["id"] == "t04-changes"]
    sentinel = (root / "items/catalog-unmanaged.items").read_bytes()
    first_files = None
    for case, output_format in (
        (cases[0], "legacy"),
        (cases[0], "legacy"),
        (cases[1], "legacy"),
        (cases[1], "yaml"),
        (cases[0], "legacy"),
    ):
        client.format(output_format)
        before = file_snapshot(root)
        job = client.upload(source_path(case))
        result = client.json(f"/api/job/{job['id']}/deploy", "POST", {})
        assert result["success"] is True
        job = client.json(f"/api/job/{job['id']}")
        assert_backup(job, {**before, "items/catalog-unmanaged.items": sentinel})
        verify_files(root, expectation(case), output_format)
        if first_files is None:
            first_files = file_snapshot(root)
        if case == cases[0]:
            assert file_snapshot(root) == first_files
        assert (root / "items/catalog-unmanaged.items").read_bytes() == sentinel
    sentinel = b'Switch Catalog_Unmanaged "operator edit after backup"\n'
    (root / "items/catalog-unmanaged.items").write_bytes(sentinel)
    result = client.json(f"/api/job/{job['id']}/rollback", "POST", {})
    assert result["ok"] is True
    verify_files(root, expectation(cases[1]), "yaml")
    assert (root / "items/catalog-unmanaged.items").read_bytes() == sentinel


def test_http_protected_archive_accepts_correct_password(catalog_server):
    client, root = catalog_server
    client.format("legacy")
    before = file_snapshot(root)
    job = client.upload(
        CATALOG / "t07-invalid/protected.knxproj", password="synthetic-catalog-password"
    )
    case = next(case for case in load_catalog()["valid"] if case["id"] == "t01-parser")
    assert_staged(job, expectation(case), "legacy")
    assert file_snapshot(root) == before


@pytest.mark.parametrize("output_format", ["legacy", "yaml"])
def test_metadata_jobs_and_preview_do_not_leak_state(catalog_server, tmp_path, output_format):
    client, root = catalog_server
    sources = [
        archive_with_metadata(
            tmp_path / "a.knxproj", "homekit=true;alexa=false", building_name="Haus A"
        ),
        archive_with_metadata(
            tmp_path / "b.knxproj", "homekit=true;alexa=true", building_name="Haus B", influx=False
        ),
    ]
    initial = client.json("/api/config")
    first_bytes = None
    try:
        for index in (0, 0, 1, 0):
            cfg = client.json("/api/config")
            general = dict(cfg["general"])
            general["homekit_enabled"] = False if index else None
            client.json(
                "/api/config", "POST", {**cfg, "general": general, "output_format": output_format}
            )
            saved = client.json("/api/config")
            assert saved["defines"] == cfg["defines"]
            assert saved["datapoint_mappings"] == cfg["datapoint_mappings"]
            for key, value in cfg["general"].items():
                if key != "homekit_enabled":
                    assert saved["general"][key] == value
            preview = client.request("/api/project/preview", "POST", upload=sources[index])
            assert preview.ok, preview.text
            metadata = preview.json()["metadata"]
            assert metadata["project_name"] == ("Haus B" if index else "Haus A")
            assert metadata["homekit_enabled"] is (not bool(index))
            assert metadata["alexa_enabled"] is bool(index)
            before = file_snapshot(root)
            job = client.upload(sources[index])
            staged = {
                Path(real).relative_to(root).as_posix(): Path(src).read_bytes()
                for src, real in job["stage_mapping"].items()
            }
            output = staged[
                "items/knx.items" if output_format == "legacy" else "yaml/knx.yaml"
            ].decode("utf-8")
            assert ("homekit" in output) is (not bool(index))
            assert ("alexa" in output) is bool(index)
            assert ("Haus B" if index else "Haus A") in output
            assert staged["persistence/influxdb.persist"].decode("utf-8").count(PUMP) == int(
                not index
            )
            assert file_snapshot(root) == before
            if not index:
                if first_bytes is None:
                    first_bytes = staged
                assert staged == first_bytes
    finally:
        client.json("/api/config", "POST", initial)


@pytest.mark.parametrize(
    "comment,scene,error",
    [
        ("homekit=true;homekit=false", None, "Conflicting project flag homekit"),
        ("homekit=false", "65='TooHigh'", "Invalid scene mapping"),
    ],
)
def test_invalid_metadata_job_cannot_deploy(catalog_server, tmp_path, comment, scene, error):
    client, root = catalog_server
    source = archive_with_metadata(tmp_path / "invalid.knxproj", comment, scene_description=scene)
    if scene is None:
        preview = client.request("/api/project/preview", "POST", upload=source)
        assert preview.status_code == 400, preview.text
        assert error in preview.json()["error"]
    before = file_snapshot(root)
    job = client.upload(source, expected_status="failed")
    assert error in str(job)
    assert client.request(f"/api/job/{job['id']}/deploy", "POST", {}).status_code == 400
    assert file_snapshot(root) == before


@pytest.mark.parametrize("output_format", ["legacy", "yaml"])
def test_multibuilding_preview_and_jobs_fail_without_touching_live_files(
    catalog_server, tmp_path, output_format
):
    client, root = catalog_server
    client.format(output_format)
    before = file_snapshot(root)
    for index, options in enumerate(
        (
            {},
            {},
            {"variant": "b"},
            {"variant": "added"},
            {"variant": "removed"},
            {"variant": "moved"},
            {"empty_second": True},
            {"invalid_reference": True},
            {},
        )
    ):
        source = tmp_path / f"multiple-{index}.knxproj"
        source.write_bytes(project_archive(**options))
        preview = client.request("/api/project/preview", "POST", upload=source)
        assert preview.status_code == 400, preview.text
        assert "Multiple buildings are not supported" in preview.json()["error"]
        job = client.upload(source, expected_status="failed")
        assert "Multiple buildings are not supported" in str(job)
        assert not job.get("stage_mapping")
        assert client.request(f"/api/job/{job['id']}/deploy", "POST", {}).status_code == 400
        assert file_snapshot(root) == before


@pytest.mark.parametrize("negative", load_catalog()["invalid"], ids=lambda case: case["source"])
def test_http_invalid_inputs_cannot_deploy_or_change_live_configuration(catalog_server, negative):
    client, root = catalog_server
    before = file_snapshot(root)
    response = client.request("/api/upload", "POST", upload=CATALOG / negative["source"])
    if "http_status" in negative:
        assert response.status_code == negative["http_status"]
    else:
        assert response.status_code == 201, response.text
        job = client.await_job(response.json()["id"], "failed")
        assert negative["error"].casefold() in json.dumps(job).casefold()
        result = client.request(f"/api/job/{job['id']}/deploy", "POST", {})
        assert result.status_code == 400, result.text
    assert file_snapshot(root) == before
