"""The local file helper boundary, public API protection and CLI."""

import base64
import json
import subprocess
from types import SimpleNamespace

import pytest

from web_ui.backend import homekit_bridges
from web_ui.backend.homekit_bridges import COMMAND, HomekitBridgeClient, HomekitBridgeError


@pytest.fixture
def helper(monkeypatch):
    state = {"calls": [], "count": 1, "error": None}

    def run(command, **kwargs):
        assert command == COMMAND
        assert kwargs["timeout"] == 15 and kwargs["capture_output"] is True
        payload = json.loads(kwargs["input"])
        state["calls"].append(payload)
        before = state["count"]
        if state["error"]:
            return SimpleNamespace(
                returncode=1, stdout=json.dumps({"code": state["error"], "error": "private secret"})
            )
        if payload["action"] == "ensure":
            state["count"] = max(state["count"], payload["count"])
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "configured_count": state["count"],
                    "first_port": 9123,
                    "last_port": 9122 + state["count"],
                    "changed": before != state["count"],
                    "backup_created": before != state["count"],
                    "pin": "private secret",
                }
            ),
        )

    monkeypatch.setattr(homekit_bridges.subprocess, "run", run)
    return HomekitBridgeClient(), state


def test_only_fixed_command_and_numeric_json_cross_the_privilege_boundary(helper):
    client, state = helper
    assert client.status()["configured_count"] == 1
    result = client.ensure_count(2)
    assert result["configured_count"] == 2
    assert result["configuration_source"] == "files"
    assert result["runtime_status"] == "not_checked"
    assert result["backup_created"] is True
    assert "secret" not in json.dumps(result) and "pin" not in result
    assert state["calls"] == [{"action": "status"}, {"action": "ensure", "count": 2}]
    assert COMMAND == [
        "/usr/bin/sudo",
        "-n",
        "/usr/local/sbin/knxohui-service-update",
        "homekit-bridges",
    ]


@pytest.mark.parametrize("count", [0, -1, True, "2", 1.5, None, [], {}, 65536])
def test_invalid_input_never_invokes_privileged_helper(helper, count):
    client, state = helper
    with pytest.raises(ValueError):
        client.ensure_count(count)
    assert state["calls"] == []


@pytest.mark.parametrize("count", [1, 2, 3])
def test_already_higher_counts_are_retained(helper, count):
    client, state = helper
    state["count"] = 3
    result = client.ensure_count(count)
    assert result["configured_count"] == 3 and result["changed"] is False


@pytest.mark.parametrize(
    "code,status",
    [("setup_required", 503), ("conflict", 409), ("busy", 409), ("invalid_count", 400)],
)
def test_helper_errors_are_sanitized(helper, code, status):
    client, state = helper
    state["error"] = code
    with pytest.raises(HomekitBridgeError) as caught:
        client.ensure_count(2)
    assert caught.value.status == status and caught.value.code == code
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    "error", [FileNotFoundError("secret"), subprocess.TimeoutExpired("secret", 15)]
)
def test_missing_or_timed_out_helper_is_not_retried(monkeypatch, error):
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        raise error

    monkeypatch.setattr(homekit_bridges.subprocess, "run", run)
    with pytest.raises(HomekitBridgeError) as caught:
        HomekitBridgeClient().ensure_count(2)
    assert caught.value.code == "setup_required" and "secret" not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "[]",
        '{"configured_count":true}',
        '{"configured_count":2,"first_port":9123,"last_port":9999}',
        '{"configured_count":1,"first_port":9123,"last_port":9123}',
    ],
)
def test_invalid_or_insufficient_helper_reply_is_not_success(monkeypatch, payload):
    monkeypatch.setattr(
        homekit_bridges.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload),
    )
    with pytest.raises(HomekitBridgeError):
        HomekitBridgeClient().ensure_count(2)


def test_cli_uses_same_token_free_transport(helper, monkeypatch, capsys):
    _, state = helper
    monkeypatch.setattr("sys.argv", ["homekit_bridges", "--count", "2"])
    homekit_bridges.main()
    result = json.loads(capsys.readouterr().out)
    assert result["configured_count"] == 2 and "secret" not in json.dumps(result)
    assert state["calls"] == [{"action": "ensure", "count": 2}]


def test_api_uses_local_helper_and_validates_before_invoking_it(helper, monkeypatch):
    from web_ui.backend import app as app_module

    _, state = helper
    monkeypatch.setitem(app_module.cfg["auth"], "enabled", False)
    client = app_module.app.test_client()
    for value in ({}, [], {"count": 0}, {"count": "2"}, {"count": True}):
        assert client.post("/api/homekit/bridges", json=value).status_code == 400
    assert state["calls"] == []
    response = client.post("/api/homekit/bridges", json={"count": 2})
    assert response.status_code == 200 and response.json["configured_count"] == 2
    assert response.json["configuration_source"] == "files"
    assert "secret" not in response.get_data(as_text=True)
    state["error"] = "conflict"
    assert client.post("/api/homekit/bridges", json={"count": 3}).status_code == 409


def test_api_requires_authentication_and_origin_before_invoking_helper(helper, monkeypatch):
    from web_ui.backend import app as app_module

    _, state = helper
    for key, value in {
        "enabled": True,
        "legacy_password": "test-only-password",
        "mode": "basic",
        "user": "homekit-test",
    }.items():
        monkeypatch.setitem(app_module.cfg["auth"], key, value)
    monkeypatch.delitem(app_module.cfg["auth"], "password_hash", raising=False)
    client = app_module.app.test_client()
    assert client.get("/api/homekit/bridges").status_code == 401
    assert client.post("/api/homekit/bridges", json={"count": 2}).status_code == 401
    authorization = "Basic " + base64.b64encode(b"homekit-test:test-only-password").decode()
    assert (
        client.post(
            "/api/homekit/bridges",
            json={"count": 2},
            headers={"Authorization": authorization, "Origin": "https://untrusted.example"},
        ).status_code
        == 403
    )
    assert state["calls"] == []
