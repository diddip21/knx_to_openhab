"""The package update UI must never install arbitrary names or unrelated packages."""

import base64
import secrets
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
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
    start.assert_called_once_with("evcc", "0.205.1", operation_lock=app_module.evcc_operation_lock)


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
    start.assert_called_once_with("evcc", "0.205.1", operation_lock=app_module.evcc_operation_lock)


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


def test_editor_install_and_controls_require_session_and_allowlisted_actions(
    client, auth_credentials, monkeypatch
):
    status = {
        "status": "not-found",
        "installed": False,
        "manage_available": True,
        "install_available": True,
    }
    action = Mock(return_value=(True, ""))
    journal = Mock(return_value=({"text": "editor log", "truncated": False}, 200))
    monkeypatch.setattr(app_module, "editor_service_status", lambda: dict(status))
    monkeypatch.setattr(app_module, "run_editor_action", action)
    monkeypatch.setattr(app_module, "editor_journal", journal)
    endpoint = "/api/service/knxoh-editor.service"
    install = endpoint + "/actions/install"
    assert client.post(install).status_code == 401
    assert client.get(endpoint + "/journal").status_code == 401
    headers = {"X-CSRF-Token": sign_in(client, **auth_credentials)}
    assert client.post(install).status_code == 403
    assert client.post(endpoint + "/actions/perform-install", headers=headers).status_code == 404
    assert client.post(endpoint + "/actions/start", headers=headers).status_code == 409
    action.assert_not_called()

    response = client.post(install, headers=headers)
    assert response.status_code == 202
    action.assert_called_once_with("install")
    status["status"] = "installing"
    assert client.post(install, headers=headers).status_code == 409

    status.update(status="inactive", installed=True, install_available=False)
    assert client.post(install, headers=headers).status_code == 409
    assert client.post(endpoint + "/actions/restart", headers=headers).status_code == 200
    action.assert_called_with("restart")
    assert client.get(endpoint + "/status").json["can_manage"]
    response = client.get(endpoint + "/journal")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["text"] == "editor log"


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


@pytest.fixture
def concurrent_operations(client, auth_credentials, monkeypatch, tmp_path):
    """Real locks and worker; only the privileged command and live writes are faked."""
    manager = app_module.JobManager.__new__(app_module.JobManager)
    manager._jobs = {}
    manager.lock = threading.Lock()
    manager.operation_lock = threading.Lock()
    manager.gateway_state_lock = threading.Lock()
    evcc_lock = threading.Lock()
    updater = service_updates.ServiceUpdates()
    monkeypatch.setattr(app_module, "job_mgr", manager)
    monkeypatch.setattr(app_module, "evcc_operation_lock", evcc_lock)
    monkeypatch.setattr(app_module, "service_updates", updater)
    monkeypatch.setattr(app_module, "get_service_status", lambda _: {"status": "active"})
    change = Mock(return_value=(True, ""))
    restart = Mock(return_value=(True, ""))
    monkeypatch.setattr(app_module, "change_service", change)
    monkeypatch.setattr(app_module, "restart_service", restart)
    deploy = Mock(return_value=(True, "deployed"))
    rollback = Mock(return_value=(True, "restored"))
    monkeypatch.setattr(manager, "_deploy_locked", deploy)
    monkeypatch.setattr(manager, "_rollback_locked", rollback)
    helper = tmp_path / "helper"
    helper.touch()
    monkeypatch.setattr(service_updates, "HELPER", str(helper))
    monkeypatch.setattr(
        service_updates,
        "package_version",
        lambda _: {"supported": True, "update_available": True, "candidate": "2.0"},
    )
    entered, finish, done = threading.Event(), threading.Event(), threading.Event()
    outcome = {"code": 0, "exception": None}
    commands = []
    worker = updater._run

    def run(args, **kwargs):
        commands.append(args)
        entered.set()
        if not finish.wait(10):
            raise RuntimeError("Test did not release the APT worker")
        if outcome["exception"] is not None:
            raise outcome["exception"]
        return completed(args, code=outcome["code"])

    def tracked_worker(*args):
        try:
            worker(*args)
        finally:
            done.set()

    monkeypatch.setattr(service_updates.subprocess, "run", run)
    monkeypatch.setattr(updater, "_run", tracked_worker)
    app_module.cfg["auth"].update(mode="basic", allowed_origins=[])
    encoded = base64.b64encode(
        f'{auth_credentials["username"]}:{auth_credentials["password"]}'.encode("utf-8")
    ).decode("ascii")
    headers = {
        "Authorization": f"Basic {encoded}",
        "Origin": "http://localhost",
        "X-Requested-With": "XMLHttpRequest",
    }

    def request(method, path, **kwargs):
        return app_module.app.test_client().open(path, method=method, headers=headers, **kwargs)

    def post(path, **kwargs):
        return request("POST", path, **kwargs)

    def update(action, version="2.0"):
        return post(f"/api/service/updates/{action}", json={"version": version})

    try:
        yield {
            "manager": manager,
            "evcc_lock": evcc_lock,
            "updater": updater,
            "entered": entered,
            "finish": finish,
            "done": done,
            "outcome": outcome,
            "commands": commands,
            "post": post,
            "request": request,
            "update": update,
            "change": change,
            "restart": restart,
            "deploy": deploy,
            "rollback": rollback,
        }
    finally:
        finish.set()
        if entered.is_set() or updater.status()["state"] == "running":
            assert done.wait(10), "APT worker did not finish"


@pytest.mark.parametrize("package", ["openhab", "evcc", "refresh"])
@pytest.mark.parametrize("code", [0, 1])
def test_package_worker_reserves_only_affected_service_until_completion(
    concurrent_operations, package, code
):
    c = concurrent_operations
    c["outcome"]["code"] = code
    assert c["update"](package).status_code == 202
    assert c["entered"].wait(10)
    assert c["updater"].status()["state"] == "running"
    # The HTTP request has returned, but the actual APT helper is still blocked.
    assert c["manager"].operation_lock.locked() == (package == "openhab")
    assert c["evcc_lock"].locked() == (package == "evcc")

    for unit in ("openhab", "evcc"):
        expected = 409 if package == unit else 200
        for action in ("start", "stop", "enable", "disable"):
            response = c["post"](f"/api/service/{unit}.service/actions/{action}")
            assert response.status_code == expected
        response = c["post"]("/api/service/restart", json={"service": f"{unit}.service"})
        assert response.status_code == expected
    expected_units = {f"{unit}.service" for unit in ("openhab", "evcc") if package != unit}
    assert {call.args[0] for call in c["change"].call_args_list} == expected_units
    assert {call.args[0] for call in c["restart"].call_args_list} == expected_units

    expected = 409 if package == "openhab" else 200
    assert c["post"]("/api/job/test/deploy").status_code == expected
    assert c["post"]("/api/job/test/rollback", json={}).status_code == expected
    assert c["deploy"].call_count == (expected == 200)
    assert c["rollback"].call_count == (expected == 200)
    if package == "openhab":
        # These synchronous routes also use the openHAB lock. They must not
        # block the single production HTTP worker for the duration of APT.
        for method, path, data in (
            ("DELETE", "/api/job/test", None),
            ("POST", "/api/homekit/bridges", {"count": 1}),
            ("POST", "/api/gateway/ip", {"ip_address": "192.0.2.1"}),
            ("POST", "/api/gateway/ip/reset", None),
            ("POST", "/api/gateway/ip/undo", None),
            ("POST", "/api/config", {"general": {}}),
        ):
            response = c["request"](method, path, json=data)
            assert response.status_code == 409
            assert response.json == {"error": "A package update is running."}

    # APT operations remain globally serialized, even across the two packages.
    for action in ("openhab", "evcc", "refresh"):
        assert c["update"](action).status_code == 409
    assert len(c["commands"]) == 1
    assert c["manager"].operation_lock.locked() == (package == "openhab")
    assert c["evcc_lock"].locked() == (package == "evcc")

    c["finish"].set()
    assert c["done"].wait(10)
    assert c["updater"].status()["state"] == ("completed" if code == 0 else "failed")
    assert not c["manager"].operation_lock.locked()
    assert not c["evcc_lock"].locked()
    assert c["post"]("/api/job/test/deploy").status_code == 200
    assert c["post"]("/api/job/test/rollback", json={}).status_code == 200
    for unit in ("openhab", "evcc"):
        assert c["post"](f"/api/service/{unit}.service/actions/start").status_code == 200


@pytest.mark.parametrize(
    ("unit", "operation"),
    [("openhab", "deploy"), ("openhab", "rollback")]
    + [
        (unit, action)
        for unit in ("openhab", "evcc")
        for action in ("start", "stop", "enable", "disable", "restart")
    ],
)
def test_operation_first_blocks_same_package_but_not_other(concurrent_operations, operation, unit):
    c = concurrent_operations
    other = "evcc" if unit == "openhab" else "openhab"
    relevant_lock = c["manager"].operation_lock if unit == "openhab" else c["evcc_lock"]

    operation_entered, operation_finish = threading.Event(), threading.Event()

    def while_locked(*args):
        assert relevant_lock.locked()
        operation_entered.set()
        assert operation_finish.wait(10), "Test did not release the service operation"
        return True, "done"

    if operation in {"deploy", "rollback"}:
        c[operation].side_effect = while_locked
        path = f"/api/job/test/{operation}"
        data = {} if operation == "rollback" else None
    elif operation == "restart":
        c["restart"].side_effect = while_locked
        path, data = "/api/service/restart", {"service": f"{unit}.service"}
    else:
        c["change"].side_effect = while_locked
        path, data = f"/api/service/{unit}.service/actions/{operation}", None

    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(c["post"], path, json=data)
        try:
            assert operation_entered.wait(10)
            assert c["update"](unit).status_code == 409
            assert c["updater"].status()["state"] == "idle"
            assert c["commands"] == []
            assert c["update"](other).status_code == 202
            assert c["entered"].wait(10)
        finally:
            operation_finish.set()
        assert result.result(timeout=10).status_code == 200
    c["finish"].set()
    assert c["done"].wait(10)
    assert not relevant_lock.locked()
    assert c["updater"].status()["state"] == "completed"


@pytest.mark.parametrize("error", [OSError("helper failed"), RuntimeError("unexpected")])
def test_worker_exception_releases_operation_lock(concurrent_operations, error):
    c = concurrent_operations
    c["outcome"]["exception"] = error
    assert c["update"]("openhab").status_code == 202
    assert c["entered"].wait(10)
    assert c["manager"].operation_lock.locked()
    c["finish"].set()
    assert c["done"].wait(10)
    assert c["updater"].status()["state"] == "failed"
    assert not c["manager"].operation_lock.locked()
    assert c["post"]("/api/job/test/deploy").status_code == 200


def test_rejected_start_releases_operation_lock(concurrent_operations):
    c = concurrent_operations
    assert c["update"]("openhab", version="1.0").status_code == 409
    assert c["updater"].status()["state"] == "idle"
    assert not c["manager"].operation_lock.locked()
    assert c["commands"] == []
    assert c["post"]("/api/job/test/deploy").status_code == 200


def test_thread_start_failure_releases_operation_lock(concurrent_operations, monkeypatch):
    c = concurrent_operations
    with monkeypatch.context() as m:
        thread = Mock()
        thread.start.side_effect = RuntimeError("no thread")
        m.setattr(service_updates.threading, "Thread", Mock(return_value=thread))
        assert c["update"]("openhab").status_code == 409
        thread.start.assert_called_once_with()
    assert c["updater"].status()["state"] == "failed"
    assert not c["manager"].operation_lock.locked()
    assert c["commands"] == []
    assert c["post"]("/api/job/test/deploy").status_code == 200
