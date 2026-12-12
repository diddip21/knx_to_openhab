import subprocess
from unittest.mock import Mock

from web_ui.backend import editor_services as editor


def unit(name, active="inactive", boot="disabled"):
    return {
        "Id": name,
        "LoadState": "loaded",
        "FragmentPath": f"/etc/systemd/system/{name}",
        "ActiveState": active,
        "UnitFileState": boot,
    }


def test_service_status_reports_group_state_and_autostart(monkeypatch):
    states = {
        editor.EDITOR_SERVICE: unit(editor.EDITOR_SERVICE, "active", "enabled"),
        editor.GATEWAY_SERVICE: unit(editor.GATEWAY_SERVICE, "failed"),
        editor.INSTALLER_SERVICE: unit(editor.INSTALLER_SERVICE),
    }
    monkeypatch.setattr(editor, "_unit_info", lambda: states)
    monkeypatch.setattr(editor.os, "access", lambda *args: True)
    status = editor.editor_service_status()
    assert status["installed"] and status["can_stop"]
    assert status["status"] == "failed"
    assert status["unit_file_state"] == "mixed"
    assert not status["install_available"]
    assert status["journal_available"]

    states[editor.GATEWAY_SERVICE].update(ActiveState="active", UnitFileState="enabled")
    status = editor.editor_service_status()
    assert status["active"]
    assert status["unit_file_state"] == "enabled"


def test_install_status_supports_retry_but_blocks_conflicting_units(monkeypatch):
    states = {
        name: {"Id": name, "LoadState": "not-found"}
        for name in (editor.EDITOR_SERVICE, editor.GATEWAY_SERVICE)
    } | {editor.INSTALLER_SERVICE: unit(editor.INSTALLER_SERVICE, "activating")}
    monkeypatch.setattr(editor, "_unit_info", lambda: states)
    monkeypatch.setattr(editor.os, "access", lambda *args: True)
    status = editor.editor_service_status()
    assert status["status"] == "installing"
    assert status["journal_available"]

    states[editor.INSTALLER_SERVICE]["ActiveState"] = "failed"
    status = editor.editor_service_status()
    assert status["status"] == "not-found"
    assert status["install_failed"] and status["install_available"]
    assert status["journal_available"]

    states[editor.EDITOR_SERVICE] = unit(editor.EDITOR_SERVICE)
    states[editor.EDITOR_SERVICE]["DropInPaths"] = "/etc/systemd/system/example.conf"
    status = editor.editor_service_status()
    assert status["status"] == "error"
    assert not status["install_available"]


def test_actions_use_only_the_fixed_root_helper(monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""))
    monkeypatch.setattr(editor.subprocess, "run", run)
    assert editor.run_editor_action("perform-install")[0] is False
    run.assert_not_called()
    assert editor.run_editor_action("install") == (True, "")
    assert run.call_args.args[0] == [
        "sudo",
        "-n",
        "/usr/local/libexec/knx_to_openhab/editor/control.sh",
        "install",
    ]


def test_missing_editor_registration_requires_no_host_service_command(monkeypatch):
    run = Mock()
    monkeypatch.setattr(editor.platform, "system", lambda: "Linux")
    monkeypatch.setattr(editor.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(editor.os.path, "lexists", lambda _: False)
    monkeypatch.setattr(editor.os.path, "isdir", lambda _: True)
    monkeypatch.setattr(editor.subprocess, "run", run)
    assert editor.editor_service_status()["status"] == "not-found"
    assert not editor.editor_service_status()["install_available"]
    run.assert_not_called()
