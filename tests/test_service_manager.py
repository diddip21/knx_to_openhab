"""Tests for the web UI's allowlisted system service controls."""

from unittest.mock import Mock

import pytest

from web_ui.backend import service_manager


def test_restart_service_rejects_unknown_service_without_running_a_command(monkeypatch):
    run = Mock()
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    ok, message = service_manager.restart_service("openhab.service; id")

    assert not ok
    assert message == "Unsupported service"
    run.assert_not_called()


def test_restart_service_runs_only_an_allowlisted_systemctl_command(monkeypatch):
    run = Mock(return_value=Mock(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    ok, output = service_manager.restart_service("evcc.service")

    assert ok
    assert output == ""
    run.assert_called_once_with(
        ["sudo", "systemctl", "restart", "evcc.service"],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_status_rejects_unknown_service_without_running_a_command(monkeypatch):
    run = Mock()
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    result = service_manager.get_service_status("anything.service")

    assert result["status"] == "unsupported"
    assert not result["active"]
    run.assert_not_called()


def test_service_status_reads_state_and_timestamps_with_one_systemctl_call(monkeypatch):
    run = Mock(
        return_value=Mock(
            returncode=0,
            stdout=(
                "LoadState=loaded\n"
                "ActiveState=active\n"
                "UnitFileState=disabled\n"
                "ActiveEnterTimestamp=Mon 2026-11-02 10:00:00 CET\n"
                "StateChangeTimestamp=Mon 2026-11-02 10:00:00 CET\n"
                "InactiveEnterTimestamp=\n"
            ),
            stderr="",
        )
    )
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    result = service_manager.get_service_status("openhab.service")

    assert result["active"]
    assert result["status"] == "active"
    assert result["unit_file_state"] == "disabled"
    assert result["uptime_str"] == "Mon 2026-11-02 10:00:00 CET"
    assert result["last_run_str"] is None
    run.assert_called_once_with(
        [
            "systemctl",
            "show",
            "openhab.service",
            "--property=LoadState,ActiveState,UnitFileState,ActiveEnterTimestamp,"
            "StateChangeTimestamp,InactiveEnterTimestamp",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_service_status_preserves_inactive_time_and_not_found_state(monkeypatch):
    run = Mock(
        return_value=Mock(
            returncode=0,
            stdout=(
                "LoadState=loaded\n"
                "ActiveState=inactive\n"
                "UnitFileState=enabled\n"
                "ActiveEnterTimestamp=\n"
                "StateChangeTimestamp=Mon 2026-11-02 10:00:00 CET\n"
                "InactiveEnterTimestamp=Mon 2026-11-02 10:00:00 CET\n"
            ),
            stderr="",
        )
    )
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    inactive = service_manager.get_service_status("evcc.service")

    assert not inactive["active"]
    assert inactive["status"] == "inactive"
    assert inactive["unit_file_state"] == "enabled"
    assert inactive["last_run_str"] == "Mon 2026-11-02 10:00:00 CET"

    run.return_value.stdout = "LoadState=not-found\nActiveState=inactive\n"
    missing = service_manager.get_service_status("evcc.service")

    assert not missing["active"]
    assert missing["status"] == "not-found"
    assert missing["unit_file_state"] is None


@pytest.mark.parametrize("service", ["openhab.service", "evcc.service"])
@pytest.mark.parametrize("action", ["start", "stop", "enable", "disable"])
def test_service_action_runs_only_the_requested_unit_and_verb(monkeypatch, service, action):
    run = Mock(return_value=Mock(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    assert service_manager.change_service(service, action) == (True, "")
    assert run.call_args.args[0] == ["sudo", "-n", "systemctl", action, service]


@pytest.mark.parametrize(
    ("service", "action"), [("knxohui.service", "stop"), ("openhab.service", "enable --now")]
)
def test_service_action_rejects_unlisted_values(monkeypatch, service, action):
    run = Mock()
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    assert service_manager.change_service(service, action)[0] is False
    run.assert_not_called()


@pytest.mark.parametrize("service", ["openhab.service", "evcc.service"])
def test_journal_reads_bounded_plain_text_for_one_unit(monkeypatch, service):
    output = "\n".join(f"line {number} <test>" for number in range(101))
    run = Mock(return_value=Mock(returncode=0, stdout=output, stderr=""))
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    data, status = service_manager.get_service_journal(service)

    assert status == 200
    assert data == {"text": output.split("\n", 1)[1], "truncated": True}
    assert run.call_args.args[0] == [
        "sudo",
        "-n",
        "journalctl",
        "--no-pager",
        "--quiet",
        "--lines=100",
        "--output=short-iso",
        f"--unit={service}",
    ]


def test_journal_distinguishes_empty_output_and_read_errors(monkeypatch):
    proc = Mock(returncode=0, stdout="", stderr="")
    run = Mock(return_value=proc)
    monkeypatch.setattr(service_manager.subprocess, "run", run)

    assert service_manager.get_service_journal("evcc.service") == (
        {"text": "", "truncated": False},
        200,
    )
    proc.returncode = 1
    proc.stderr = "sudo: a password is required"
    assert service_manager.get_service_journal("evcc.service") == (
        {"error": service_manager.SERVICE_PERMISSION_ERROR},
        403,
    )
    proc.stderr = "Failed to open journal"
    assert service_manager.get_service_journal("evcc.service")[1] == 502

    run.reset_mock()
    assert service_manager.get_service_journal("ssh.service")[1] == 404
    run.assert_not_called()
