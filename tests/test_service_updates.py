"""The package update UI must never install arbitrary names or unrelated packages."""

import base64
import secrets
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from web_ui.backend import app as app_module
from web_ui.backend import service_updates
from web_ui.backend.auth import hash_password


def completed(args, output="", code=0):
    return subprocess.CompletedProcess(args, code, output, "")


def test_package_comparison_uses_apt_candidate_and_dpkg_order(monkeypatch):
    commands = []

    def run(args, timeout=10):
        commands.append(args)
        if args[0] == "dpkg-query":
            return completed(args, "install ok installed\t5.0.0-1")
        if args[0] == "apt-cache":
            return completed(args, "openhab:\n  Installed: 5.0.0-1\n  Candidate: 5.1.0-1\n")
        return completed(args)

    monkeypatch.setattr(service_updates, "_command", run)
    data = service_updates.package_version("openhab")
    assert data["installed"] == "5.0.0-1"
    assert data["candidate"] == "5.1.0-1"
    assert data["update_available"] is True
    assert commands[-1] == ["dpkg", "--compare-versions", "5.1.0-1", "gt", "5.0.0-1"]
    assert commands[0] == [
        "dpkg-query",
        "-W",
        "-f=${Status}\\t${Version}",
        "--",
        "openhab",
    ]


def test_removed_package_with_residual_config_is_not_supported(monkeypatch):
    calls = []

    def run(args, timeout=10):
        calls.append(args)
        return completed(args, "deinstall ok config-files\t5.0.0-1")

    monkeypatch.setattr(service_updates, "_command", run)
    data = service_updates.package_version("openhab")

    assert data["supported"] is False
    assert data["installed"] is None
    assert calls == [["dpkg-query", "-W", "-f=${Status}\\t${Version}", "--", "openhab"]]


@pytest.mark.parametrize("pkg", ["evcc", "openhab"])
def test_non_apt_service_cannot_update(monkeypatch, pkg):
    monkeypatch.setattr(
        service_updates, "_command", lambda args, timeout=10: completed(args, code=1)
    )
    assert service_updates.package_version(pkg)["supported"] is False


def test_unknown_service_never_runs_command(monkeypatch):
    monkeypatch.setattr(service_updates, "_command", Mock(side_effect=AssertionError("invoked")))
    with pytest.raises(ValueError):
        service_updates.package_version("ssh")
    assert service_updates.ServiceUpdates().start("ssh") == (False, "Unsupported action.")


def test_update_worker_invokes_only_fixed_helper(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return completed(args)

    monkeypatch.setattr(service_updates.subprocess, "run", run)
    updater = service_updates.ServiceUpdates()
    updater._run("evcc", "0.205.1")
    assert updater.status()["state"] == "completed"
    assert calls[0][0] == ["sudo", "-n", service_updates.HELPER, "evcc"]
    assert calls[0][1]["input"] == "0.205.1\n"
    assert "timeout" not in calls[0][1]


def test_package_list_refresh_fails_on_any_repository_error():
    repo_root = Path(__file__).resolve().parents[1]
    helper = (repo_root / "installer" / "service_update.sh").read_text(encoding="utf-8")
    assert "/usr/bin/apt-get update --error-on=any" in helper


def test_changed_candidate_is_rejected_before_start(monkeypatch):
    monkeypatch.setattr(
        service_updates,
        "package_version",
        lambda _: {"supported": True, "update_available": True, "candidate": "5.2.0-1"},
    )
    updater = service_updates.ServiceUpdates()
    assert updater.start("openhab", "5.1.0-1")[0] is False
    assert updater.status()["state"] == "idle"


@pytest.fixture
def auth_credentials(monkeypatch, tmp_path):
    if not app_module.FLASK_AVAILABLE:
        pytest.skip("Flask unavailable")
    password = secrets.token_urlsafe(24)
    monkeypatch.setitem(
        app_module.cfg,
        "auth",
        {
            "enabled": True,
            "user": "test-operator",
            "password_hash": hash_password(password),
            "mode": "session",
        },
    )
    monkeypatch.setitem(app_module.cfg, "sessions_file", str(tmp_path / "sessions.sqlite3"))
    monkeypatch.setattr(app_module, "_session_store", None)
    monkeypatch.setattr(app_module, "get_session_secret", lambda project_root=None: b"k" * 32)
    return {"username": "test-operator", "password": password}


@pytest.fixture
def client(auth_credentials):
    app_module.app.testing = True
    return app_module.app.test_client()


def sign_in(client, username, password):
    response = client.get("/login")
    assert response.status_code == 200
    csrf_token = client.get_cookie("knx_login_csrf").value
    response = client.post(
        "/login",
        data={"csrf_token": csrf_token, "username": username, "password": password},
    )
    assert response.status_code == 302
    return client.get_cookie("knx_csrf").value


def test_api_requires_auth_and_request_header(client, auth_credentials, monkeypatch):
    start = Mock(return_value=(True, "started"))
    monkeypatch.setattr(app_module.service_updates, "start", start)
    url = "/api/service/updates/evcc"
    assert client.post(url).status_code == 401
    csrf_token = sign_in(client, auth_credentials["username"], auth_credentials["password"])
    headers = {"X-CSRF-Token": csrf_token}
    assert client.post(url, headers=headers).status_code == 403
    assert (
        client.post(
            url,
            headers={**headers, "X-Requested-With": "XMLHttpRequest"},
            json={"version": "0.205.1"},
        ).status_code
        == 202
    )
    start.assert_called_once_with("evcc", "0.205.1")


def test_api_rejects_default_password_and_unlisted_package(client, auth_credentials, monkeypatch):
    start = Mock()
    monkeypatch.setattr(app_module.service_updates, "start", start)
    monkeypatch.setitem(app_module.cfg["auth"], "password_hash", hash_password("logihome"))
    csrf_token = sign_in(client, auth_credentials["username"], "logihome")
    headers = {"X-CSRF-Token": csrf_token, "X-Requested-With": "XMLHttpRequest"}
    assert client.post("/api/service/updates/ssh", headers=headers).status_code == 404
    assert client.post("/api/service/updates/openhab", headers=headers).status_code == 403
    start.assert_not_called()


def test_basic_auth_can_start_update_from_same_origin_without_allowlist(
    client, auth_credentials, monkeypatch
):
    app_module.cfg["auth"].update(mode="basic", allowed_origins=[])
    start = Mock(return_value=(True, "Package operation started."))
    monkeypatch.setattr(app_module.service_updates, "start", start)
    encoded = base64.b64encode(
        f"{auth_credentials['username']}:{auth_credentials['password']}".encode("utf-8")
    ).decode("ascii")

    response = client.post(
        "/api/service/updates/evcc",
        headers={
            "Authorization": f"Basic {encoded}",
            "Origin": "http://localhost",
            "X-Requested-With": "XMLHttpRequest",
        },
        json={"version": "0.205.1"},
    )

    assert response.status_code == 202
    start.assert_called_once_with("evcc", "0.205.1")


def test_service_controls_require_auth_and_csrf(client, auth_credentials, monkeypatch):
    change = Mock(return_value=(True, ""))
    journal = Mock(return_value=({"text": "record", "truncated": False}, 200))
    monkeypatch.setattr(app_module, "change_service", change)
    monkeypatch.setattr(app_module, "get_service_journal", journal)
    monkeypatch.setattr(app_module, "get_service_status", lambda _: {"status": "inactive"})
    action_url = "/api/service/evcc.service/actions/start"
    journal_url = "/api/service/openhab.service/journal"
    assert client.post(action_url).status_code == 401
    assert client.get(journal_url).status_code == 401
    token = sign_in(client, **auth_credentials)
    assert client.post(action_url).status_code == 403
    change.assert_not_called()
    journal.assert_not_called()

    assert client.post(action_url, headers={"X-CSRF-Token": token}).json == {"ok": True}
    change.assert_called_once_with("evcc.service", "start")
    response = client.get(journal_url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json == {"text": "record", "truncated": False}
    journal.assert_called_once_with("openhab.service")


@pytest.mark.parametrize("auth_enabled", [True, False])
def test_service_controls_require_a_personal_password(
    client, auth_credentials, monkeypatch, auth_enabled
):
    change = Mock()
    journal = Mock()
    monkeypatch.setattr(app_module, "change_service", change)
    monkeypatch.setattr(app_module, "get_service_journal", journal)
    app_module.cfg["auth"].update(enabled=auth_enabled, password_hash=hash_password("logihome"))
    headers = {}
    if auth_enabled:
        token = sign_in(client, auth_credentials["username"], "logihome")
        headers = {"X-CSRF-Token": token}

    assert (
        client.post("/api/service/evcc.service/actions/disable", headers=headers).status_code == 403
    )
    response = client.get("/api/service/evcc.service/journal")
    assert response.status_code == 403
    assert response.headers["Cache-Control"] == "no-store"
    change.assert_not_called()
    journal.assert_not_called()


def test_service_controls_reject_missing_units_and_conflicting_updates(
    client, auth_credentials, monkeypatch
):
    change = Mock(return_value=(True, ""))
    monkeypatch.setattr(app_module, "change_service", change)
    monkeypatch.setattr(
        app_module,
        "get_service_status",
        lambda unit: {"status": "not-found" if unit == "openhab.service" else "active"},
    )
    task = {"state": "idle", "action": None}
    monkeypatch.setattr(app_module.service_updates, "status", lambda: task)
    headers = {"X-CSRF-Token": sign_in(client, **auth_credentials)}

    for service, action in (
        ("openhab.service", "stop"),
        ("knxohui.service", "stop"),
        ("evcc.service", "enable-now"),
    ):
        response = client.post(f"/api/service/{service}/actions/{action}", headers=headers)
        assert response.status_code == 404
    assert client.get("/api/service/knxohui.service/journal").status_code == 404
    with app_module.job_mgr.operation_lock:
        response = client.post("/api/service/openhab.service/actions/start", headers=headers)
        assert response.status_code == 409
    task.update(state="running", action="evcc")
    response = client.post("/api/service/evcc.service/actions/stop", headers=headers)
    assert response.status_code == 409
    change.assert_not_called()

    task["action"] = "openhab"
    response = client.post("/api/service/evcc.service/actions/disable", headers=headers)
    assert response.status_code == 200
    change.assert_called_once_with("evcc.service", "disable")


def test_service_action_reports_missing_permissions(client, auth_credentials, monkeypatch):
    permission_error = app_module.SERVICE_PERMISSION_ERROR
    monkeypatch.setattr(app_module, "get_service_status", lambda _: {"status": "inactive"})
    monkeypatch.setattr(app_module, "change_service", lambda *_: (False, permission_error))
    headers = {"X-CSRF-Token": sign_in(client, **auth_credentials)}

    response = client.post("/api/service/evcc.service/actions/start", headers=headers)

    assert response.status_code == 403
    assert response.json == {"error": permission_error}
