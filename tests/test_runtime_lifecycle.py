"""Regression coverage for fresh-cache startup and ordered Pax Web shutdown."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.smoke import runtime_lifecycle as runtime


def table(state="Active", symbol=runtime.WHITEBOARD, separator="|"):
    return f"ID {separator} State {separator} Lvl {separator} Version {separator} Symbolic name\n7 {separator} {state} {separator} 80 {separator} 8.0.35 {separator} {symbol}\n"


@pytest.mark.parametrize("separator", ["|", "│"])
def test_console_inventory_accepts_actual_ascii_and_unicode_tables(separator):
    assert runtime.bundle_rows(table(separator=separator)) == {
        runtime.WHITEBOARD: {"id": 7, "state": "Active", "version": "8.0.35"}
    }


@pytest.mark.parametrize("value", ["", "Error executing command: failed", "ID | State | Version"])
def test_malformed_console_output_is_not_empty_success(value):
    with pytest.raises(AssertionError, match="no parseable"):
        runtime.bundle_rows(value)


def test_fresh_cache_is_empty_and_existing_cache_is_never_repaired(tmp_path):
    cache = runtime.seed_cold_cache(tmp_path)
    assert not list(cache.iterdir())
    witness = cache / "operator-data"
    witness.write_bytes(b"preserve")
    with pytest.raises(FileExistsError):
        runtime.seed_cold_cache(tmp_path)
    assert witness.read_bytes() == b"preserve"


@pytest.mark.parametrize("after", ["Resolved", "Active", "Installed"])
def test_pax_stop_is_transient_and_verified(tmp_path, monkeypatch, after):
    monkeypatch.setattr(runtime, "require_vm", lambda: None)
    client = Mock(side_effect=[table(), "", table(after)])
    monkeypatch.setattr(runtime, "console", client)
    if after == "Resolved":
        runtime.prepare_stop(tmp_path, "format")
    else:
        with pytest.raises(AssertionError, match="did not stop"):
            runtime.prepare_stop(tmp_path, "format")
    assert client.call_args_list[0].args == ("bundle:list -s -t 0 --no-ellipsis",)
    assert client.call_args_list[1].args == ("bundle:stop -t 7",)
    assert client.call_args_list[2].args == ("bundle:list -s -t 0 --no-ellipsis",)
    assert json.loads((tmp_path / "format-runtime-stop.json").read_text())["status"] == (
        "passed" if after == "Resolved" else "failed"
    )


def test_missing_whiteboard_or_console_failure_cannot_qualify_shutdown(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "require_vm", lambda: None)
    client = Mock(return_value=table(symbol="another.bundle"))
    monkeypatch.setattr(runtime, "console", client)
    with pytest.raises(AssertionError, match="not active"):
        runtime.prepare_stop(tmp_path, "missing")
    assert client.call_count == 1
    assert json.loads((tmp_path / "missing-runtime-stop.json").read_text())["status"] == "failed"


@pytest.mark.parametrize(
    "code,message",
    [
        (1, "connection refused"),
        (0, "Error executing command: failure"),
        (0, "Error stopping bundle 7"),
    ],
)
def test_console_rejects_native_and_karaf_command_errors(monkeypatch, code, message):
    monkeypatch.setattr(
        runtime.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=code, stdout=message, stderr=""),
    )
    with pytest.raises(AssertionError, match="command failed"):
        runtime.console("bundle:list -s")


def test_vm_guard_prevents_host_changes(monkeypatch, tmp_path):
    monkeypatch.delenv("CI", raising=False)
    client = Mock()
    monkeypatch.setattr(runtime, "console", client)
    with pytest.raises(AssertionError):
        runtime.prepare_stop(tmp_path, "host")
    client.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_startup_error_is_checked_before_rest_or_signup(tmp_path, monkeypatch):
    paths = (tmp_path / "openhab.log", tmp_path / "events.log")
    for path in paths:
        path.write_text("")
    monkeypatch.setattr(runtime, "LOG_FILES", paths)
    # The real guard is exercised against temporary logs; its default paths
    # otherwise refer to the disposable VM's fixed /var/log/openhab directory.
    from tests.smoke.openhab_log_guard import check_since, snapshot

    monkeypatch.setattr(runtime, "snapshot", lambda: snapshot(paths))
    monkeypatch.setattr(
        runtime,
        "check_since",
        lambda baseline, label, output, **kwargs: check_since(baseline, label, output, paths),
    )

    def start(*args, **kwargs):
        paths[0].write_text(
            "[ERROR] Failed installing binding: Unsupported 'Bundle-ManifestVersion' value: 1\n"
        )

    monkeypatch.setattr(runtime.subprocess, "run", start)
    probe = Mock()
    monkeypatch.setattr(runtime, "urlopen", probe)
    with pytest.raises(AssertionError, match="New openHAB errors"):
        runtime.start(tmp_path, timeout=1)
    probe.assert_not_called()
    assert json.loads((tmp_path / "startup-logs.json").read_text())["status"] == "failed"
    assert json.loads((tmp_path / "readiness.json").read_text())["status"] == "failed"


@pytest.mark.parametrize(
    "mode", ["empty-yaml", "invalid-yaml", "overlapping-jvms", "public-denied"]
)
def test_startup_observes_normal_empty_slots_and_rejects_real_failures(tmp_path, monkeypatch, mode):
    from contextlib import nullcontext

    from tests.smoke.openhab_log_guard import check_since, snapshot

    paths = (tmp_path / "openhab.log", tmp_path / "events.log")
    for path in paths:
        path.write_text("")
    yaml = tmp_path / "knx.yaml"
    yaml.write_text("invalid active model" if mode == "invalid-yaml" else "")
    monkeypatch.setattr(runtime, "MANAGED_FILES", (yaml,), raising=False)
    monkeypatch.setattr(runtime, "LOG_FILES", paths)
    monkeypatch.setattr(runtime, "snapshot", lambda: snapshot(paths))
    monkeypatch.setattr(
        runtime,
        "check_since",
        lambda baseline, label, output, **kwargs: check_since(
            baseline, label, output, paths, **kwargs
        ),
    )
    monkeypatch.setattr(
        runtime, "observe_jvms", lambda: [12, 13] if mode == "overlapping-jvms" else [12]
    )
    clock = [0.0]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        runtime.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )

    commands = []

    def command(args, **kwargs):
        commands.append((clock[0], args[0]))
        if args[0] == "systemctl":
            paths[0].write_text(
                "[WARN ] - YAML model yaml/knx.yaml: version is missing or not a number. Ignoring model.\n"
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime, "urlopen", lambda *a, **k: nullcontext())
    monkeypatch.setenv("OPENHAB_SMOKE_USER", "synthetic-user")
    monkeypatch.setenv("OPENHAB_SMOKE_PASSWORD", "synthetic-password")

    def fetch(endpoint):
        if endpoint.startswith("/thing-types/"):
            return {"UID": endpoint.rsplit("/", 1)[-1]}
        return {"installed": True}

    monkeypatch.setattr(runtime, "fetch", fetch)

    def public(endpoint):
        assert endpoint.startswith("/thing-types/"), "Admin-only addon API before signup"
        if mode == "public-denied":
            from urllib.error import URLError

            raise URLError("Public binding inventory unavailable")
        return fetch(endpoint)

    monkeypatch.setattr(runtime, "public_fetch", public, raising=False)
    if mode == "empty-yaml":
        runtime.start(tmp_path, timeout=65)
        signup = [when for when, command in commands if command != "systemctl"]
        assert len(signup) == 1 and signup[0] >= 30
        assert clock[0] == 60
        assert json.loads((tmp_path / "startup-logs.json").read_text())["expected_empty_models"]
    else:
        with pytest.raises(
            AssertionError, match="New openHAB errors|Concurrent openHAB JVMs|never became ready"
        ):
            runtime.start(tmp_path, timeout=65)
    if mode == "public-denied":
        assert all(command == "systemctl" for _, command in commands)
    assert json.loads((tmp_path / "readiness.json").read_text())["status"] == (
        "passed" if mode == "empty-yaml" else "failed"
    )


def test_sudo_client_receives_explicit_fixed_karaf_paths(monkeypatch):
    command = Mock(return_value=SimpleNamespace(returncode=0, stdout="ok", stderr=""))
    monkeypatch.setattr(runtime.subprocess, "run", command)
    runtime.console("bundle:list -s")
    args = command.call_args.args[0]
    assert args[:4] == ["sudo", "-u", "openhab", "env"]
    assert "KARAF_BASE=/var/lib/openhab" in args
    assert "KARAF_ETC=/var/lib/openhab/etc" in args
    assert "OPENHAB_USERDATA=/var/lib/openhab" in args
    assert command.call_args.kwargs["input"] == "bundle:list -s\n"
