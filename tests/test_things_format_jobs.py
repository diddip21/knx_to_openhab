"""Tests for Things-format selection, safe migration, and staged reports."""

import json
import queue
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from web_ui.backend import jobs as jobs_module
from web_ui.backend import things_format
from web_ui.backend.jobs import JobManager
from web_ui.backend.things_format import (
    assert_no_unmanaged_bridge_definitions,
    find_unmanaged_bridge_definitions,
    validate_yaml_compatibility,
)


def _run_staged_generation(
    tmp_path, monkeypatch, current_format, previous_format, manual=None, run_job=None
):
    openhab_root = tmp_path / "openhab"
    openhab_root.mkdir()
    managed = {
        "items_path": "items/knx.items",
        "things_path": "things/knx.things",
        "sitemaps_path": "sitemaps/knx.sitemap",
        "influx_path": "persistence/knx.persist",
        "fenster_path": "rules/fenster.rules",
        "yaml_path": "yaml/knx.yaml",
        "completeness_report.json": "completeness_report.json",
        "unknown_report.json": "unknown_report.json",
        "partial_report.json": "partial_report.json",
    }
    for relative in managed.values():
        target = openhab_root / Path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("before\n", encoding="utf-8")

    if manual:
        manual_path = openhab_root / manual[0]
        manual_path.parent.mkdir(parents=True, exist_ok=True)
        manual_path.write_text(manual[1], encoding="utf-8")

    configuration = {
        "openhab_path": str(openhab_root),
        "output_format": "legacy" if current_format == "dsl" else "yaml",
        "items_path": "openhab/items/knx.items",
        "things_path": "openhab/things/knx.things",
        "sitemaps_path": "openhab/sitemaps/knx.sitemap",
        "influx_path": "openhab/persistence/knx.persist",
        "fenster_path": "openhab/rules/fenster.rules",
        "yaml_path": "openhab/yaml/knx.yaml",
    }
    global_config = SimpleNamespace(config=configuration)
    knx_module = SimpleNamespace(
        config=configuration,
        create_building=lambda _project: {},
        get_addresses=lambda _project: [],
        put_addresses_in_building=lambda _building, _addresses, _project: [
            {"name_long": "Test House", "floors": []}
        ],
        get_gateway_ip=lambda _project: "192.168.1.20",
        detect_gateway_ip=lambda _project: "192.168.1.20",
        is_homekit_enabled=lambda _project: False,
        is_alexa_enabled=lambda _project: False,
    )

    class FakeEtsModule:
        def main(self, configuration):
            assert manager.operation_lock.locked()
            for key in ("items_path", "sitemaps_path", "influx_path", "fenster_path"):
                target = Path(configuration[key])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("generated\n", encoding="utf-8")
            if configuration["output_format"] == "yaml":
                target = Path(configuration["yaml_path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    "version: 1\nthings:\n"
                    "  knx:ip:bridge:\n"
                    "    isBridge: true\n"
                    "  knx:device:bridge:generic:\n"
                    "    bridge: knx:ip:bridge\n"
                    "    channels:\n"
                    "      light:\n"
                    "        type: switch\n"
                    "        label: Light\n"
                    "        config: {ga: '1/1/1'}\n",
                    encoding="utf-8",
                )
            else:
                target = Path(configuration["things_path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    'Bridge knx:ip:bridge [ type="ROUTER" ] {\n'
                    'Type switch : light "Light" [ ga="1/1/1" ]\n}\n',
                    encoding="utf-8",
                )

    ets_module = FakeEtsModule()
    monkeypatch.setattr(
        jobs_module,
        "_reload_generator_modules",
        lambda _project_root: (global_config, ets_module, knx_module),
    )
    monkeypatch.setattr(
        jobs_module,
        "configured_managed_paths",
        lambda _config, _project_root: (str(openhab_root), managed),
    )
    monkeypatch.setattr(
        "web_ui.backend.project_preview.build_project_preview",
        lambda *_args, **_kwargs: {},
    )

    manager = JobManager(
        {
            "jobs_dir": str(tmp_path / "jobs"),
            "staging_dir": str(tmp_path / "staging"),
            "backups_dir": str(tmp_path / "backups"),
        }
    )
    manager.executor.shutdown(wait=False)
    previous_id = "previous"
    manager._jobs[previous_id] = {
        "id": previous_id,
        "deployed": True,
        "deployed_at": 1,
        "output_format": "legacy" if previous_format == "dsl" else "yaml",
    }
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    job = {
        "id": "current",
        "input": str(project_path),
        "status": "queued",
        "created": 2,
        "backups": [],
        "log": [],
    }
    manager._jobs[job["id"]] = job
    manager.queues[job["id"]] = queue.Queue()
    if run_job is None:
        manager._run_job(job["id"])
    else:
        run_job(manager, job)
    return manager, job, openhab_root, managed


def test_last_deployed_format_defaults_legacy_jobs_to_dsl():
    manager = JobManager.__new__(JobManager)
    manager._jobs = {
        "legacy": {"id": "legacy", "deployed": True, "created": 10},
        "yaml": {
            "id": "yaml",
            "deployed": True,
            "deployed_at": 20,
            "output_format": "yaml",
        },
    }
    manager._reload_jobs = lambda: None

    assert manager.get_last_deployed_things_format() == "yaml"

    manager._jobs = {"legacy": {"id": "legacy", "deployed": True, "created": 10}}
    assert manager.get_last_deployed_things_format() == "dsl"


def test_format_switch_rejects_unmanaged_duplicate_bridge(tmp_path):
    manual = tmp_path / "things" / "manual.things"
    manual.parent.mkdir()
    manual.write_text('Bridge knx:ip:bridge [ type="ROUTER" ]\n', encoding="utf-8")

    with pytest.raises(ValueError, match="manual.things"):
        assert_no_unmanaged_bridge_definitions(
            str(tmp_path), {"things/knx.things", "yaml/knx.yaml"}
        )


def test_unmanaged_dsl_bridge_inside_multiline_block_comment_is_ignored(tmp_path):
    manual = tmp_path / "manual.things"
    manual.write_text(
        '/* disabled bridge example\nBridge knx:ip:bridge [ type="ROUTER" ]\n*/\n',
        encoding="utf-8",
    )

    assert find_unmanaged_bridge_definitions(str(tmp_path), set()) == []


def test_unmanaged_dsl_bridge_after_block_comment_is_detected(tmp_path):
    manual = tmp_path / "manual.things"
    manual.write_text(
        '/* a disabled example */\nBridge knx:ip:bridge [ type="ROUTER" ]\n',
        encoding="utf-8",
    )

    assert find_unmanaged_bridge_definitions(str(tmp_path), set()) == ["manual.things"]


@pytest.mark.parametrize("comment_marker", ["/*", "//"])
def test_dsl_comment_markers_inside_quoted_strings_do_not_hide_bridges(tmp_path, comment_marker):
    manual = tmp_path / "manual.things"
    manual.write_text(
        f'Thing demo:device:sample [ label="{comment_marker}" ]\n'
        'Bridge knx:ip:bridge [ type="ROUTER" ]\n',
        encoding="utf-8",
    )

    assert find_unmanaged_bridge_definitions(str(tmp_path), set()) == ["manual.things"]


def test_unterminated_dsl_block_comment_fails_closed_with_path(tmp_path):
    manual = tmp_path / "manual.things"
    manual.write_text("/* unfinished comment\n", encoding="utf-8")

    with pytest.raises(ValueError, match="manual.things.*unterminated block comment"):
        find_unmanaged_bridge_definitions(str(tmp_path), set())


def test_shared_dsl_comment_scanner_preserves_offsets_lines_and_quoted_markers():
    content = (
        'Bridge knx:ip:bridge [ label="/* literal */ // literal" ] // line comment\r\n'
        "/* block comment\r\nBridge knx:ip:bridge [ ]\r\n*/\r\n"
    )

    stripped = things_format.strip_dsl_comments(content, "sample.things")

    assert len(stripped) == len(content)
    assert stripped.count("\r\n") == content.count("\r\n")
    assert 'label="/* literal */ // literal"' in stripped
    assert "line comment" not in stripped
    assert "block comment" not in stripped
    assert "Bridge knx:ip:bridge [ ]" not in stripped


def test_shared_dsl_comment_scanner_reports_default_source_for_unterminated_block():
    with pytest.raises(ValueError, match="DSL content.*unterminated block comment"):
        things_format.strip_dsl_comments("/* unfinished")


@pytest.mark.parametrize(
    ("things_format", "active_key", "retired_key", "output_format"),
    [
        ("dsl", "things_path", "yaml_path", "legacy"),
        ("yaml", "yaml_path", "things_path", "yaml"),
    ],
)
def test_job_stages_selected_model_and_retired_output(
    tmp_path, monkeypatch, things_format, active_key, retired_key, output_format
):
    manager, job, _root, managed = _run_staged_generation(
        tmp_path, monkeypatch, things_format, things_format
    )

    assert job["status"] == "completed"
    targets = {
        Path(target).relative_to(job["openhab_root"]).as_posix()
        for target in job["stage_mapping"].values()
    }
    assert managed[active_key] in targets
    assert managed[retired_key] in targets
    retired_staged = next(
        Path(staged)
        for staged, target in job["stage_mapping"].items()
        if Path(target).resolve() == (Path(job["openhab_root"]) / managed[retired_key]).resolve()
    )
    assert retired_staged.read_text(encoding="utf-8") == ""
    assert job["output_format"] == output_format
    assert job["active_things_path"] == managed[active_key]
    manager.executor.shutdown(wait=False)


@pytest.mark.parametrize(
    ("current_format", "previous_format", "retired_key"),
    [
        ("yaml", "dsl", "things_path"),
        ("dsl", "yaml", "yaml_path"),
    ],
)
def test_job_migration_retires_previous_managed_model(
    tmp_path, monkeypatch, current_format, previous_format, retired_key
):
    manager, job, _root, managed = _run_staged_generation(
        tmp_path, monkeypatch, current_format, previous_format
    )

    assert job["status"] == "completed"
    mapping = job["stage_mapping"]
    active_key = "yaml_path" if current_format == "yaml" else "things_path"
    targets = {
        Path(target).relative_to(job["openhab_root"]).as_posix() for target in mapping.values()
    }
    assert managed[active_key] in targets
    assert managed[retired_key] in targets
    retired_staged = next(
        Path(staged)
        for staged, target in mapping.items()
        if Path(target).resolve() == (Path(job["openhab_root"]) / managed[retired_key]).resolve()
    )
    assert retired_staged.read_text(encoding="utf-8") == ""
    assert job["output_format"] == ("legacy" if current_format == "dsl" else "yaml")
    assert job["active_things_path"] == managed[active_key]
    manager.executor.shutdown(wait=False)


def test_yaml_deploy_without_provisioned_target_preserves_dsl_and_deployment_metadata(
    tmp_path, monkeypatch
):
    manager, job, openhab_root, managed = _run_staged_generation(
        tmp_path, monkeypatch, "yaml", "dsl"
    )
    dsl_target = openhab_root / managed["things_path"]
    original_dsl = dsl_target.read_bytes()
    yaml_target = openhab_root / managed["yaml_path"]
    yaml_target.unlink()
    yaml_target.parent.rmdir()

    with pytest.raises(FileNotFoundError):
        manager.deploy(job["id"])

    assert dsl_target.read_bytes() == original_dsl
    assert not yaml_target.exists()
    assert not yaml_target.parent.exists()
    assert job.get("deployed") is not True
    assert manager.get_last_deployed_things_format() == "dsl"
    assert manager._jobs["previous"].get("deployed") is True
    manager.executor.shutdown(wait=False)


def test_format_switch_rejects_unmanaged_duplicate_bridge_in_job(tmp_path, monkeypatch):
    manager, job, _root, _managed = _run_staged_generation(
        tmp_path,
        monkeypatch,
        "yaml",
        "dsl",
        manual=("manual/manual.things", 'Bridge knx:ip:bridge [ type="ROUTER" ]\n'),
    )

    assert job["status"] == "failed"
    assert "manual/manual.things" in job["error"]
    assert not job.get("stage_mapping")
    manager.executor.shutdown(wait=False)


def test_format_switch_preflight_rejection_does_not_restore_backup(tmp_path, monkeypatch):
    manager, job, openhab_root, managed = _run_staged_generation(
        tmp_path, monkeypatch, "yaml", "dsl"
    )
    manual_path = openhab_root / "manual" / "manual.things"
    manual_path.parent.mkdir(parents=True)
    manual_path.write_text('Bridge knx:ip:bridge [ type="ROUTER" ]\n', encoding="utf-8")
    monkeypatch.setattr(jobs_module, "package_version", lambda _package: {"installed": "5.2.0"})
    managed_dsl = openhab_root / managed["things_path"]
    restore_calls = []
    deploy_calls = []
    original_preflight = jobs_module.assert_no_unmanaged_bridge_definitions

    def edit_after_backup_then_reject(root, managed_relpaths):
        managed_dsl.write_text("newer live edit\n", encoding="utf-8")
        return original_preflight(root, managed_relpaths)

    def record_rollback(_backup_path, _root, _managed_relatives):
        restore_calls.append(True)
        managed_dsl.write_text("before\n", encoding="utf-8")

    monkeypatch.setattr(
        jobs_module,
        "assert_no_unmanaged_bridge_definitions",
        edit_after_backup_then_reject,
    )
    monkeypatch.setattr(jobs_module, "restore_managed_files", record_rollback)
    monkeypatch.setattr(
        jobs_module,
        "deploy_staged_files",
        lambda *_args: deploy_calls.append(True),
    )

    with pytest.raises(
        ValueError, match="Unmanaged KNX bridge definition found: manual/manual.things"
    ):
        manager.deploy(job["id"])

    assert managed_dsl.read_text(encoding="utf-8") == "newer live edit\n"
    assert (openhab_root / managed["yaml_path"]).read_text(encoding="utf-8") == "before\n"
    assert restore_calls == []
    assert deploy_calls == []
    assert job["backups"]
    assert job.get("deployed") is not True
    manager.executor.shutdown(wait=False)


def test_format_switch_rolls_back_both_files_on_partial_deploy_failure(tmp_path, monkeypatch):
    manager, job, openhab_root, managed = _run_staged_generation(
        tmp_path, monkeypatch, "yaml", "dsl"
    )
    old_dsl = openhab_root / managed["things_path"]
    old_yaml = openhab_root / managed["yaml_path"]
    assert old_dsl.read_text(encoding="utf-8") == "before\n"
    assert old_yaml.read_text(encoding="utf-8") == "before\n"
    monkeypatch.setattr(jobs_module, "package_version", lambda _package: {"installed": "5.2.0"})

    def fail_after_deactivating_old_format(mapping, _staging_dir, _openhab_root, _managed):
        staged, target = next(iter(mapping.items()))
        Path(target).write_bytes(Path(staged).read_bytes())
        raise OSError("failure after deactivating the old Things file")

    def restore_from_backup(backup_path, root, managed_relatives):
        archive_root = Path(root).name
        with tarfile.open(backup_path, "r:gz") as archive:
            for relative in managed_relatives:
                try:
                    member = archive.extractfile(f"{archive_root}/{relative}")
                except KeyError:
                    continue
                if member is None:
                    continue
                with member:
                    (Path(root) / relative).write_bytes(member.read())

    monkeypatch.setattr(jobs_module, "deploy_staged_files", fail_after_deactivating_old_format)
    monkeypatch.setattr(jobs_module, "restore_managed_files", restore_from_backup)

    with pytest.raises(OSError, match="after deactivating"):
        manager.deploy(job["id"])

    assert old_dsl.read_text(encoding="utf-8") == "before\n"
    assert old_yaml.read_text(encoding="utf-8") == "before\n"
    assert not job.get("deployed")
    manager.executor.shutdown(wait=False)


def test_deploy_rejects_yaml_for_known_openhab_51_before_writing(tmp_path, monkeypatch):
    manager, job, openhab_root, managed = _run_staged_generation(
        tmp_path, monkeypatch, "yaml", "yaml"
    )
    live_yaml = openhab_root / managed["yaml_path"]
    original = live_yaml.read_text(encoding="utf-8")
    backups_before = len(job["backups"])
    monkeypatch.setattr(jobs_module, "package_version", lambda _package: {"installed": "5.1.12"})

    with pytest.raises(ValueError, match="5.2"):
        manager.deploy(job["id"])

    assert live_yaml.read_text(encoding="utf-8") == original
    assert len(job["backups"]) == backups_before
    assert not job.get("deployed")
    manager.executor.shutdown(wait=False)


def test_deploy_discloses_unknown_yaml_compatibility(tmp_path, monkeypatch):
    manager, job, _openhab_root, _managed = _run_staged_generation(
        tmp_path, monkeypatch, "yaml", "yaml"
    )
    monkeypatch.setattr(jobs_module, "package_version", lambda _package: {"installed": None})
    monkeypatch.setattr(
        jobs_module,
        "deploy_staged_files",
        lambda mapping, *_args: len(mapping),
    )

    success, _message = manager.deploy(job["id"])

    assert success is True
    assert "not confirmed" in job["compatibility_warning"]
    assert job["deployed"] is True
    manager.executor.shutdown(wait=False)


def test_unmanaged_yaml_bridge_is_reported_but_managed_file_is_excluded(tmp_path):
    managed = tmp_path / "yaml" / "knx.yaml"
    managed.parent.mkdir()
    managed.write_text(
        "version: 1\nthings:\n  knx:ip:bridge:\n    isBridge: true\n", encoding="utf-8"
    )
    manual = tmp_path / "misc" / "manual.yaml"
    manual.parent.mkdir()
    manual.write_text(
        "version: 1\nthings:\n  knx:ip:bridge:\n    isBridge: true\n", encoding="utf-8"
    )

    assert find_unmanaged_bridge_definitions(str(tmp_path), {"yaml/knx.yaml"}) == [
        "misc/manual.yaml"
    ]


def test_invalid_unmanaged_yaml_fails_closed_with_its_path(tmp_path):
    invalid = tmp_path / "yaml" / "manual.yaml"
    invalid.parent.mkdir()
    invalid.write_text("things: [unterminated\n", encoding="utf-8")

    with pytest.raises(ValueError, match="manual.yaml"):
        find_unmanaged_bridge_definitions(str(tmp_path), set())


def test_yaml_compatibility_requires_openhab_5_2_and_warns_when_unknown():
    with pytest.raises(ValueError, match="5.2"):
        validate_yaml_compatibility("5.1.12")

    assert validate_yaml_compatibility("5.2.0") is None
    assert "not confirmed" in validate_yaml_compatibility(None)


def test_completeness_report_uses_generated_things_for_yaml_output(tmp_path):
    openhab = tmp_path / "openhab"
    openhab.mkdir()
    manager = JobManager.__new__(JobManager)

    report_path = manager._write_completeness_report(
        None,
        str(openhab),
        things_text='Type switch : light "Light" [ ga="1/1/1" ]\n',
    )

    report = json.loads((openhab / "completeness_report.json").read_text(encoding="utf-8"))
    assert report_path.endswith("completeness_report.json")
    assert report["summary"]["total_things_checked"] == 1
    assert report["summary"]["missing_required"] == 0


def test_upload_during_final_job_persistence(tmp_path, monkeypatch):
    """Force the old worker/upload collision at os.replace, without timing sleeps."""
    import io
    import os
    import threading
    import zipfile
    from concurrent.futures import ThreadPoolExecutor

    from web_ui.backend import app as app_module
    from web_ui.backend import storage

    password = "synthetic-parallel-upload-passphrase"
    roles = threading.local()
    worker_at_replace = threading.Event()
    worker_replaced = threading.Event()
    upload_attempt = threading.Event()
    upload_at_replace = threading.Event()
    release_worker = threading.Event()
    release_upload = threading.Event()
    held_at_attempt = []

    def run_job_and_upload(manager, job):
        # The fixture has shut down the executor. Accept the new job without
        # starting another generator; the first real worker must finish normally.
        monkeypatch.setattr(manager.executor, "submit", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(app_module, "job_mgr", manager)
        monkeypatch.setitem(app_module.app.config, "UPLOAD_FOLDER", manager.jobs_dir)
        monkeypatch.setitem(app_module.app.config, "TESTING", True)
        monkeypatch.setitem(app_module.cfg, "auth", {"enabled": False})

        original_lock = manager.lock

        class ObservedLock:
            def __enter__(self):
                if getattr(roles, "name", None) == "upload" and not upload_attempt.is_set():
                    held_at_attempt.append(original_lock.locked())
                    upload_attempt.set()
                original_lock.acquire()
                return self

            def __exit__(self, *_args):
                original_lock.release()

        manager.lock = ObservedLock()
        original_replace = os.replace
        jobs_path = Path(manager.jobs_dir) / "jobs.json"

        def controlled_replace(source, destination):
            if Path(destination) != jobs_path:
                return original_replace(source, destination)
            if getattr(roles, "name", None) == "worker" and job["status"] == "completed":
                worker_at_replace.set()
                assert release_worker.wait(15), "worker replacement was not released"
                result = original_replace(source, destination)
                worker_replaced.set()
                return result
            if getattr(roles, "name", None) == "upload" and not worker_replaced.is_set():
                upload_at_replace.set()
                assert release_upload.wait(15), "upload replacement was not released"
            return original_replace(source, destination)

        monkeypatch.setattr(storage.os, "replace", controlled_replace)

        def worker():
            roles.name = "worker"
            manager._run_job(job["id"])

        def upload():
            roles.name = "upload"
            project = io.BytesIO()
            with zipfile.ZipFile(project, "w") as archive:
                archive.writestr("project.xml", "<knxproj><project>synthetic</project></knxproj>")
            project.seek(0)
            with app_module.app.test_client() as client:
                response = client.post(
                    "/api/upload",
                    data={"file": (project, "synthetic.knxproj"), "password": password},
                    content_type="multipart/form-data",
                )
                return response.status_code, response.get_json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            worker_result = pool.submit(worker)
            try:
                assert worker_at_replace.wait(15), "worker did not reach its final write"
                upload_result = pool.submit(upload)
                assert upload_attempt.wait(15), "upload did not attempt the manager lock"
                if not held_at_attempt[0]:
                    # Old implementation: both snapshots use jobs.json.tmp.
                    # Let the worker consume the temp name before the upload.
                    assert upload_at_replace.wait(15), "upload did not reach the shared temp file"
                    release_worker.set()
                    assert worker_replaced.wait(15), "worker did not replace the file"
                release_worker.set()
                release_upload.set()
                worker_result.result(timeout=15)
                status, response = upload_result.result(timeout=15)
            finally:
                release_worker.set()
                release_upload.set()

        assert status == 201, response
        assert held_at_attempt == [True]
        new_id = response["id"]
        saved = storage.load_jobs(manager.jobs_dir)
        assert set(saved) == {"previous", job["id"], new_id}
        assert saved[job["id"]]["status"] == "completed"
        assert saved[job["id"]]["staged"] is True
        assert saved[new_id]["status"] == "queued"
        assert saved[new_id]["name"] == "synthetic.knxproj"
        assert Path(saved[new_id]["input"]).is_file()
        assert password not in json.dumps(saved)
        assert password not in json.dumps(response)
        assert manager._passwords == {new_id: password}
        assert not list(Path(manager.jobs_dir).glob(".config-*"))
        assert not (Path(manager.jobs_dir) / "jobs.json.tmp").exists()

    _run_staged_generation(tmp_path, monkeypatch, "dsl", "dsl", run_job=run_job_and_upload)


def test_successful_generation_with_failed_final_write_never_publishes_completion(
    tmp_path, monkeypatch
):
    """A staging success is not a committed completion if metadata cannot be saved."""
    import errno

    from web_ui.backend import storage

    def run_with_failed_save(manager, job):
        password = "synthetic-completion-passphrase"
        manager._passwords = {job["id"]: password}
        real_save = jobs_module.save_jobs

        def fail_final(jobs_dir, jobs):
            if jobs[job["id"]]["status"] == "completed":
                raise OSError(errno.ENOSPC, "synthetic final write failure")
            return real_save(jobs_dir, jobs)

        monkeypatch.setattr(jobs_module, "save_jobs", fail_final)
        with pytest.raises(OSError, match="synthetic final write failure"):
            manager._run_job(job["id"])

        assert job["status"] == "failed"
        assert job["error"] == "Failed to persist job state"
        assert manager._passwords == {}
        assert storage.load_jobs(manager.jobs_dir)[job["id"]]["status"] == "running"
        q = manager.queues[job["id"]]
        events = []
        while True:
            event = q.get_nowait()
            if event is None:
                break
            events.append(event)
        assert not any(event.get("type") == "status" for event in events)
        assert any(event.get("message") == "Failed to persist job state" for event in events)
        assert password not in json.dumps(job)
        assert password not in json.dumps(events)

    _run_staged_generation(tmp_path, monkeypatch, "dsl", "dsl", run_job=run_with_failed_save)
