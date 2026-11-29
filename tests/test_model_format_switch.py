"""A model format switch must never expose both providers to live openHAB."""

import os
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from web_ui.backend import service_manager


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(service_manager, "is_registered_openhab_root", lambda _: True)
    monkeypatch.setattr(
        service_manager, "get_service_status", lambda _: {"status": "active", "active": True}
    )
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/systemctl")
    calls = []

    def run(command, **kwargs):
        assert command == ["sudo", "-n", "systemctl", command[-2], "openhab.service"]
        assert command[-2] in {"stop", "start"}
        calls.append(command[-2])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(service_manager.subprocess, "run", run)
    return calls


def test_live_format_switch_stops_before_writes_and_starts_afterwards(service):
    with service_manager.paused_openhab_for_model_switch(True, lambda: None):
        service.append("write")
    assert service == ["stop", "write", "start"]


def test_same_format_does_not_inspect_or_restart_services(monkeypatch):
    status = Mock(side_effect=AssertionError("must not inspect service"))
    monkeypatch.setattr(service_manager, "get_service_status", status)
    with service_manager.paused_openhab_for_model_switch(False, lambda: None):
        pass
    status.assert_not_called()


@pytest.mark.parametrize("status", ["inactive", "failed", "not-found"])
def test_stopped_service_is_not_started_implicitly(service, monkeypatch, status):
    monkeypatch.setattr(
        service_manager, "get_service_status", lambda _: {"status": status, "active": False}
    )
    with service_manager.paused_openhab_for_model_switch(True, lambda: None):
        service.append("write")
    assert service == ["write"]


def test_unknown_service_state_prevents_format_write(service, monkeypatch):
    monkeypatch.setattr(
        service_manager, "get_service_status", lambda _: {"status": "unknown", "active": False}
    )
    with pytest.raises(RuntimeError, match="state"):
        with service_manager.paused_openhab_for_model_switch(True, lambda: None):
            service.append("write")
    assert service == []


def test_stop_failure_prevents_any_file_write(service, monkeypatch):
    monkeypatch.setattr(
        service_manager.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "denied"),
    )
    with pytest.raises(RuntimeError, match="stop.*denied"):
        with service_manager.paused_openhab_for_model_switch(
            True, lambda: service.append("restore")
        ):
            service.append("write")
    assert service == []


def test_write_failure_restores_before_restarting(service):
    with pytest.raises(OSError, match="disk full"):
        with service_manager.paused_openhab_for_model_switch(
            True, lambda: service.append("restore")
        ):
            service.append("write")
            raise OSError("disk full")
    assert service == ["stop", "write", "restore", "start"]


def test_start_failure_restores_original_files_then_retries(service, monkeypatch):
    def run(command, **kwargs):
        action = command[-2]
        service.append(action)
        code = 1 if action == "start" and service.count("start") == 1 else 0
        return subprocess.CompletedProcess(command, code, "", "failed start" if code else "")

    monkeypatch.setattr(service_manager.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="start.*failed start"):
        with service_manager.paused_openhab_for_model_switch(
            True, lambda: service.append("restore")
        ):
            service.append("write")
    assert service == ["stop", "write", "start", "stop", "restore", "start"]


def test_recovery_failure_is_reported_and_openhab_stays_stopped(service):
    def recover():
        service.append("restore")
        raise OSError("restore denied")

    with pytest.raises(OSError, match="disk full") as caught:
        with service_manager.paused_openhab_for_model_switch(True, recover):
            raise OSError("disk full")
    assert "restore denied" in str(caught.value.__notes__)
    assert "remains stopped" in str(caught.value.__notes__)
    assert service == ["stop", "restore"]


@pytest.mark.parametrize(
    "current,next_files,wanted",
    [
        ({"things/a.things": b"DSL"}, {"things/a.things": b"new DSL"}, False),
        ({"things/a.things": b"DSL"}, {"things/a.things": b"", "yaml/a.yaml": b"YAML"}, True),
        ({"yaml/a.yaml": b"YAML"}, {"yaml/a.yaml": b"", "things/a.things": b"DSL"}, True),
        ({"things/a.things": b"DSL"}, {"things/a.things": b""}, True),
        ({}, {"things/a.things": b"DSL"}, False),
        ({"yaml/a.yaml": b"YAML"}, {"rules/a.rules": b"rule"}, False),
    ],
)
def test_format_detection_uses_actual_files_including_first_deploy(current, next_files, wanted):
    from web_ui.backend.deploy_policy import model_switch_required

    managed = {"things_path": "things/a.things", "yaml_path": "yaml/a.yaml"}
    assert model_switch_required(current, next_files, managed) is wanted


def test_development_host_without_systemctl_keeps_file_only_workflow(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _: None)
    status = Mock(side_effect=AssertionError("must not inspect absent service"))
    monkeypatch.setattr(service_manager, "get_service_status", status)
    with service_manager.paused_openhab_for_model_switch(True, lambda: None):
        pass
    status.assert_not_called()


def test_unregistered_output_target_never_touches_host_services(tmp_path, monkeypatch):
    monkeypatch.setattr(service_manager, "get_paths", lambda: SimpleNamespace(config_dir=tmp_path))
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/systemctl")
    status = Mock(side_effect=AssertionError("temporary deployment must not inspect host service"))
    monkeypatch.setattr(service_manager, "get_service_status", status)
    with service_manager.paused_openhab_for_model_switch(
        True, lambda: None, openhab_root=str(tmp_path / "temporary-openhab")
    ):
        pass
    status.assert_not_called()


@pytest.mark.skipif(
    os.name != "posix", reason="Installer registration uses POSIX owner/mode policy"
)
@pytest.mark.parametrize(
    "file_uid,file_mode,parent_uid,parent_mode,value,wanted",
    [
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o750, "matching", True),
        (1000, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o750, "matching", False),
        (0, stat.S_IFREG | 0o660, 0, stat.S_IFDIR | 0o750, "matching", False),
        (0, stat.S_IFLNK | 0o640, 0, stat.S_IFDIR | 0o750, "matching", False),
        (0, stat.S_IFREG | 0o640, 1000, stat.S_IFDIR | 0o750, "matching", False),
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o770, "matching", False),
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFLNK | 0o750, "matching", False),
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o750, "other", False),
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o750, "relative", False),
        (0, stat.S_IFREG | 0o640, 0, stat.S_IFDIR | 0o750, "two-lines", False),
    ],
)
def test_only_protected_matching_installer_registration_enables_service_cycle(
    tmp_path, monkeypatch, file_uid, file_mode, parent_uid, parent_mode, value, wanted
):
    root = tmp_path / "openhab"
    marker = tmp_path / "managed_openhab_root"
    values = {
        "matching": str(root),
        "other": str(tmp_path / "other"),
        "relative": "openhab",
        "two-lines": str(root) + "\nextra",
    }
    marker.write_text(values[value] + "\n", encoding="utf-8")
    monkeypatch.setattr(service_manager, "get_paths", lambda: SimpleNamespace(config_dir=tmp_path))
    real_lstat = Path.lstat

    def metadata(path):
        if path == marker:
            return SimpleNamespace(st_uid=file_uid, st_mode=file_mode)
        if path == tmp_path:
            return SimpleNamespace(st_uid=parent_uid, st_mode=parent_mode)
        return real_lstat(path)

    monkeypatch.setattr(Path, "lstat", metadata)
    assert service_manager.is_registered_openhab_root(str(root)) is wanted


def test_failed_recovery_start_preserves_original_error(service, monkeypatch):
    def run(command, **kwargs):
        service.append(command[-2])
        return subprocess.CompletedProcess(command, int(command[-2] == "start"), "", "denied")

    monkeypatch.setattr(service_manager.subprocess, "run", run)
    with pytest.raises(OSError, match="disk full") as caught:
        with service_manager.paused_openhab_for_model_switch(
            True, lambda: service.append("restore")
        ):
            raise OSError("disk full")
    assert "denied" in str(caught.value.__notes__)
    assert service == ["stop", "restore", "start"]


@pytest.mark.skipif(os.name == "nt", reason="Production deploy requires POSIX dir_fd")
@pytest.mark.parametrize("direction", ["yaml", "legacy"])
@pytest.mark.parametrize("operation", ["deploy", "rollback"])
def test_real_file_transaction_switches_provider_while_stopped(
    tmp_path, monkeypatch, service, direction, operation
):
    from web_ui.backend import deploy_policy

    root = tmp_path / "openhab"
    stage = tmp_path / "stage"
    managed = {"things_path": "things/a.things", "yaml_path": "yaml/a.yaml"}
    old = {"things/a.things": b"DSL", "yaml/a.yaml": b""}
    new = {"things/a.things": b"", "yaml/a.yaml": b"YAML"}
    if direction == "legacy":
        old, new = new, old
    mapping = {}
    for relative in old:
        target, source = root / relative, stage / "openhab" / relative
        target.parent.mkdir(parents=True)
        source.parent.mkdir(parents=True)
        target.write_bytes(old[relative])
        source.write_bytes(new[relative])
        mapping[str(source)] = str(target)
    sentinel = root / "things/manual.things"
    sentinel.write_bytes(b"operator configuration")
    real_replace = deploy_policy._replace_file_contents
    real_copy = deploy_policy._copy_file_descriptors

    def checked_replace(*args):
        assert service == ["stop"]
        return real_replace(*args)

    def checked_copy(*args):
        assert service == ["stop"]
        return real_copy(*args)

    monkeypatch.setattr(deploy_policy, "_replace_file_contents", checked_replace)
    monkeypatch.setattr(deploy_policy, "_copy_file_descriptors", checked_copy)
    if operation == "deploy":
        deploy_policy.deploy_staged_files(mapping, str(stage), str(root), managed)
    else:
        backup = tmp_path / "before.tar.gz"
        with tarfile.open(backup, "w:gz") as archive:
            archive.add(stage / "openhab", arcname="openhab")
        deploy_policy.restore_managed_files(backup, str(root), iter(managed.values()))
    assert service == ["stop", "start"]
    assert {name: (root / name).read_bytes() for name in new} == new
    assert sentinel.read_bytes() == b"operator configuration"


@pytest.mark.skipif(os.name == "nt", reason="Production deploy requires POSIX dir_fd")
def test_real_deploy_restores_every_file_before_restart_on_partial_copy_failure(
    tmp_path, monkeypatch, service
):
    from web_ui.backend import deploy_policy

    root, stage = tmp_path / "openhab", tmp_path / "stage"
    old = {"things/a.things": b"DSL", "yaml/a.yaml": b""}
    new = {"things/a.things": b"", "yaml/a.yaml": b"YAML"}
    mapping = {}
    for relative in old:
        target, source = root / relative, stage / "openhab" / relative
        target.parent.mkdir(parents=True)
        source.parent.mkdir(parents=True)
        target.write_bytes(old[relative])
        source.write_bytes(new[relative])
        mapping[str(source)] = str(target)
    calls = 0
    real_copy = deploy_policy._copy_file_descriptors

    def broken_copy(source, target):
        nonlocal calls
        calls += 1
        real_copy(source, target)
        if calls == 2:
            raise OSError("copy interrupted")

    def service_action(action):
        if action == "start":
            assert {name: (root / name).read_bytes() for name in old} == old
        service.append(action)

    monkeypatch.setattr(deploy_policy, "_copy_file_descriptors", broken_copy)
    monkeypatch.setattr(service_manager, "_model_switch_service_action", service_action)
    with pytest.raises(OSError, match="copy interrupted"):
        deploy_policy.deploy_staged_files(
            mapping,
            str(stage),
            str(root),
            {"things_path": "things/a.things", "yaml_path": "yaml/a.yaml"},
        )
    assert service == ["stop", "start"]
