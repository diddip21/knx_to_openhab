"""Deterministic regressions for shared job metadata and worker cleanup (issue #158)."""

import errno
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from web_ui.backend import jobs as jobs_module
from web_ui.backend import storage
from web_ui.backend.jobs import JobManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    manager = JobManager(
        {"jobs_dir": str(tmp_path / "jobs"), "backups_dir": str(tmp_path / "backups")}
    )
    # The test controls when the real worker starts; no timing-based sleeps.
    monkeypatch.setattr(manager.executor, "submit", lambda *_args, **_kwargs: None)
    yield manager
    manager.executor.shutdown(wait=True)


def test_concurrent_atomic_writes_use_distinct_temporary_files(tmp_path, monkeypatch):
    barrier = threading.Barrier(2, timeout=10)
    real_replace = os.replace
    sources = []
    secret = "synthetic-storage-passphrase"
    snapshots = [
        {"first": {"name": "first", "password": secret}},
        {"second": {"name": "München", "password": secret}},
    ]

    def synchronized_replace(src, dst):
        if Path(dst) == tmp_path / "jobs.json":
            sources.append(Path(src))
            assert secret not in Path(src).read_text(encoding="utf-8")
            barrier.wait()
        return real_replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", synchronized_replace)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(storage.save_jobs, tmp_path, snapshot) for snapshot in snapshots]
        for future in futures:
            future.result(timeout=15)

    assert len(set(sources)) == 2
    assert storage.load_jobs(tmp_path) in [
        {"first": {"name": "first"}},
        {"second": {"name": "München"}},
    ]
    assert list(tmp_path.iterdir()) == [tmp_path / "jobs.json"]
    assert all("password" in next(iter(snapshot.values())) for snapshot in snapshots)


def test_failed_replace_preserves_previous_snapshot_even_on_windows(tmp_path, monkeypatch):
    previous = {"old": {"name": "Bestehender Job"}}
    storage.save_jobs(tmp_path, previous)
    original = (tmp_path / "jobs.json").read_bytes()

    def fail_replace(_src, _dst):
        raise PermissionError(errno.EACCES, "synthetic denied replacement")

    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "win32")
        patch.setattr(storage.os, "replace", fail_replace)
        with pytest.raises(PermissionError):
            storage.save_jobs(tmp_path, {"new": {"name": "new"}})

    assert (tmp_path / "jobs.json").read_bytes() == original
    assert storage.load_jobs(tmp_path) == previous
    assert list(tmp_path.iterdir()) == [tmp_path / "jobs.json"]


def test_serialization_failure_cleans_temp_and_preserves_jobs(tmp_path, monkeypatch):
    storage.save_jobs(tmp_path, {"old": {"name": "old"}})
    original = (tmp_path / "jobs.json").read_bytes()

    def fail_dump(_value, file, **_kwargs):
        file.write('{"incomplete":')
        raise OSError(errno.ENOSPC, "synthetic full disk")

    monkeypatch.setattr(storage.json, "dump", fail_dump)
    with pytest.raises(OSError, match="synthetic full disk"):
        storage.save_jobs(tmp_path, {"new": {"name": "new"}})

    assert (tmp_path / "jobs.json").read_bytes() == original
    assert list(tmp_path.iterdir()) == [tmp_path / "jobs.json"]


def _messages(manager, job_id):
    messages = []
    q = manager.queues[job_id]
    while True:
        event = q.get_nowait()
        if event is None:
            return messages
        messages.append(event)


def test_worker_start_save_failure_cleans_secret_and_closes_sse(manager, monkeypatch):
    secret = "synthetic-worker-start-passphrase"
    job_id = manager.create_job("synthetic.knxproj", password=secret)["id"]
    real_save = jobs_module.save_jobs

    def fail_running(jobs_dir, jobs):
        if jobs[job_id]["status"] == "running":
            raise OSError(errno.ENOSPC, f"synthetic failure {secret}")
        return real_save(jobs_dir, jobs)

    monkeypatch.setattr(jobs_module, "save_jobs", fail_running)
    manager._run_job(job_id)

    saved = storage.load_jobs(manager.jobs_dir)[job_id]
    assert saved["status"] == "failed"
    assert secret not in json.dumps(saved)
    assert secret not in json.dumps(_messages(manager, job_id))
    assert job_id not in manager._passwords


def test_final_save_failure_is_visible_and_closes_sse(manager, monkeypatch, caplog):
    secret = "synthetic-worker-final-passphrase"
    job_id = manager.create_job("synthetic.knxproj", password=secret)["id"]
    real_save = jobs_module.save_jobs

    def fail_generation(_root):
        raise RuntimeError(f"synthetic parser failure {secret}")

    def fail_final(jobs_dir, jobs):
        if jobs[job_id]["status"] == "failed":
            raise OSError(errno.ENOSPC, f"synthetic save failure {secret}")
        return real_save(jobs_dir, jobs)

    monkeypatch.setattr(jobs_module, "_reload_generator_modules", fail_generation)
    monkeypatch.setattr(jobs_module, "save_jobs", fail_final)
    with pytest.raises(OSError):
        manager._run_job(job_id)

    # The previously valid disk snapshot is untouched. The failure is visible
    # in memory and on SSE, even when there is no way to write a new snapshot.
    assert storage.load_jobs(manager.jobs_dir)[job_id]["status"] == "running"
    assert manager.list_jobs()[0]["status"] == "failed"
    job = manager.get_job(job_id)
    assert job["error"] == "Failed to persist job state"
    assert secret not in json.dumps(job)
    events = _messages(manager, job_id)
    assert any(event.get("message") == "Failed to persist job state" for event in events)
    assert secret not in json.dumps(events)
    assert secret not in caplog.text
    assert job_id not in manager._passwords


def test_update_failure_does_not_replace_preexisting_log(manager, monkeypatch):
    job_id = manager.create_job("synthetic.knxproj")["id"]
    manager.update_job(job_id, {"log": [{"text": "existing"}]})
    previous = storage.load_jobs(manager.jobs_dir)

    def fail_save(*_args):
        raise OSError(errno.ENOSPC, "synthetic full disk")

    monkeypatch.setattr(jobs_module, "save_jobs", fail_save)
    with pytest.raises(OSError):
        manager.update_job(job_id, {"log": [{"text": "replacement"}]})

    assert manager.get_job(job_id)["log"] == previous[job_id]["log"]
    assert storage.load_jobs(manager.jobs_dir) == previous


def test_failed_creation_does_not_rewrite_old_snapshot(manager, monkeypatch):
    first_id = manager.create_job("old.knxproj")["id"]
    previous = storage.load_jobs(manager.jobs_dir)
    attempts = []

    def fail_save(*_args):
        attempts.append(True)
        raise OSError(errno.ENOSPC, "synthetic full disk")

    monkeypatch.setattr(jobs_module, "save_jobs", fail_save)
    with pytest.raises(OSError):
        manager.create_job("new.knxproj", password="synthetic-new-passphrase")

    assert attempts == [True]
    assert set(manager._jobs) == {first_id}
    assert set(manager.queues) == {first_id}
    assert set(manager._passwords) == {first_id}
    assert storage.load_jobs(manager.jobs_dir) == previous


def test_active_job_not_replaced_by_reload_and_api_reads_are_snapshots(manager):
    job_id = manager.create_job("synthetic.knxproj")["id"]
    original = manager._jobs[job_id]
    manager.list_jobs()
    assert manager._jobs[job_id] is original
    response = manager.get_job(job_id)
    response["log"].append({"text": "not a persistence operation"})
    assert manager._jobs[job_id]["log"] == []


def test_upload_oserror_logs_stage_errno_and_stack_without_password(tmp_path, monkeypatch, caplog):
    import io
    import zipfile

    pytest.importorskip("flask")
    from web_ui.backend import app as app_module

    password = "synthetic-http-diagnostics-passphrase"
    monkeypatch.setitem(app_module.app.config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setitem(app_module.app.config, "TESTING", True)
    monkeypatch.setitem(app_module.cfg, "auth", {"enabled": False})

    def fail_creation(*_args, **_kwargs):
        raise OSError(errno.ENOENT, f"synthetic failure {password}")

    monkeypatch.setattr(app_module.job_mgr, "create_job", fail_creation)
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

    assert response.status_code == 500
    assert response.get_json() == {"error": "Failed to save uploaded file"}
    assert "create_job" in caplog.text
    assert "errno=2" in caplog.text
    assert "FileNotFoundError" in caplog.text
    assert "fail_creation" in caplog.text
    assert password not in caplog.text
    assert password not in response.get_data(as_text=True)
    assert list(tmp_path.iterdir()) == []
