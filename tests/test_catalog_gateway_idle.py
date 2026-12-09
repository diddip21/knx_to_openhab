"""Intentional service cycles wait for evidence, without hiding KNX errors."""

import json
from unittest.mock import Mock

import pytest

from tests.smoke import web_deploy_e2e as runner


@pytest.fixture
def idle(monkeypatch):
    clock = [0.0]
    baseline = Mock()
    monkeypatch.setattr(runner, "snapshot", lambda: baseline)
    monkeypatch.setattr(runner.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        runner.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    return clock, baseline


def bridge(status="OFFLINE", detail="COMMUNICATION_ERROR", uid="knx:ip:bridge"):
    return {"UID": uid, "statusInfo": {"status": status, "statusDetail": detail}}


@pytest.mark.parametrize(
    "observed,timeout_count,passed",
    [
        (bridge(), 1, True),
        (bridge(), 0, False),
        (bridge("UNKNOWN", "NONE"), 1, False),
        (bridge("ONLINE", "NONE"), 1, False),
        (bridge(detail="CONFIGURATION_ERROR"), 1, False),
        (bridge(uid="knx:ip:other"), 1, False),
    ],
)
def test_idle_requires_fresh_known_timeout_and_exact_gateway_state(
    tmp_path, monkeypatch, idle, observed, timeout_count, passed
):
    monkeypatch.setattr(runner, "fetch", lambda _: observed)
    monkeypatch.setattr(
        runner, "check_since", lambda *a, **k: {"expected_gateway_timeouts": [{}] * timeout_count}
    )
    if passed:
        runner.wait_for_gateway_idle(tmp_path, "idle", timeout=3)
    else:
        with pytest.raises(AssertionError, match="freshly observed idle"):
            runner.wait_for_gateway_idle(tmp_path, "idle", timeout=3)
    assert json.loads((tmp_path / "idle-idle.json").read_text())["status"] == (
        "passed" if passed else "failed"
    )
    idle[1].close.assert_called_once()


def test_stale_timeout_cannot_qualify_later_offline_state(tmp_path, monkeypatch, idle):
    clock, _ = idle
    monkeypatch.setattr(
        runner,
        "check_since",
        lambda *a, **k: {"expected_gateway_timeouts": [{}] * (2 if clock[0] >= 3 else 1)},
    )
    monkeypatch.setattr(
        runner, "fetch", lambda _: bridge("UNKNOWN", "NONE") if clock[0] < 2 else bridge()
    )
    runner.wait_for_gateway_idle(tmp_path, "fresh", timeout=4)
    assert clock[0] == 3


def test_unexpected_log_error_aborts_idle_wait_immediately(tmp_path, monkeypatch, idle):
    check = Mock(side_effect=AssertionError("unexpected KNX error"))
    fetch = Mock()
    monkeypatch.setattr(runner, "check_since", check)
    monkeypatch.setattr(runner, "fetch", fetch)
    with pytest.raises(AssertionError, match="unexpected KNX error"):
        runner.wait_for_gateway_idle(tmp_path, "error")
    fetch.assert_not_called()
    idle[1].close.assert_called_once()
    assert json.loads((tmp_path / "error-idle.json").read_text())["status"] == "failed"


@pytest.mark.parametrize(
    "current,wanted,waits",
    [
        ("legacy", "legacy", False),
        ("yaml", "yaml", False),
        ("legacy", "yaml", True),
        ("yaml", "legacy", True),
        (None, "legacy", False),
        (None, "yaml", False),
    ],
)
def test_only_actual_format_switches_wait_for_gateway(
    tmp_path, monkeypatch, current, wanted, waits
):
    for name, active_format in (("things/knx.things", "legacy"), ("yaml/knx.yaml", "yaml")):
        path = tmp_path / name
        path.parent.mkdir()
        path.write_bytes(b"active model" if current == active_format else b"")
    wait = Mock()
    monkeypatch.setattr(runner, "wait_for_gateway_idle", wait)
    prepare = Mock()
    monkeypatch.setattr(runner, "prepare_stop", prepare)
    runner.wait_before_format_switch(tmp_path, wanted, tmp_path, "format")
    assert wait.call_count == int(waits)
    assert prepare.call_count == int(waits)
