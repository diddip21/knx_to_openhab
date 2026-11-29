"""The disposable admin bootstrap tolerates refresh disconnects, never weak auth."""

from contextlib import nullcontext
from http.client import RemoteDisconnected
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from tests.smoke import create_openhab_admin as admin


def response():
    return nullcontext(SimpleNamespace(status=200))


@pytest.mark.parametrize("during_probe", [False, True])
def test_auth_disconnect_is_not_success_or_an_unhandled_error(monkeypatch, during_probe):
    results = (
        [response(), RemoteDisconnected("bundle refresh")]
        if during_probe
        else [RemoteDisconnected("bundle refresh")]
    )
    monkeypatch.setattr(admin, "urlopen", Mock(side_effect=results))
    assert admin.assert_basic_auth("synthetic-admin", "synthetic-password-12345") is False


def test_unauthenticated_early_200_is_not_authentication_proof(monkeypatch):
    monkeypatch.setattr(admin, "urlopen", Mock(side_effect=[response(), response()]))
    assert admin.assert_basic_auth("synthetic-admin", "synthetic-password-12345") is False


@pytest.mark.parametrize("status", [401, 403])
def test_authentication_requires_rejected_invalid_credentials(monkeypatch, status):
    denied = HTTPError(admin.LINKS_URL, status, "Unauthorized", None, None)
    monkeypatch.setattr(admin, "urlopen", Mock(side_effect=[response(), denied]))
    assert admin.assert_basic_auth("synthetic-admin", "synthetic-password-12345") is True


@pytest.fixture
def bootstrap(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(
        admin.sys,
        "argv",
        ["create_openhab_admin.py", "synthetic-admin", "synthetic-password-12345"],
    )
    monkeypatch.setattr(admin.time, "sleep", lambda _: None)


def test_signup_disconnect_can_recover_only_after_authenticated_probe(monkeypatch, bootstrap):
    probe = Mock(side_effect=[False, True])
    signup = Mock(side_effect=RemoteDisconnected("bundle refresh"))
    monkeypatch.setattr(admin, "assert_basic_auth", probe)
    monkeypatch.setattr(admin, "create_account", signup)
    admin.main()
    assert probe.call_count == 2
    signup.assert_called_once()


def test_persistent_disconnect_remains_bounded_failure(monkeypatch, bootstrap, capsys):
    signup = Mock(side_effect=RemoteDisconnected("bundle refresh"))
    monkeypatch.setattr(admin, "assert_basic_auth", lambda *a: False)
    monkeypatch.setattr(admin, "create_account", signup)
    with pytest.raises(SystemExit, match="Could not create or authenticate"):
        admin.main()
    assert signup.call_count == 8
    assert "PASS" not in capsys.readouterr().out
