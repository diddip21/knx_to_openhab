"""Native cfg/ConfigAdmin scoping, byte preservation and guarded file replacement."""

import base64
import io
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from installer import configure_homekit, homekit_files
from installer.homekit_files import HomekitFileError, configure_files, parse_cfg, plan_configuration


def test_new_file_uses_supported_pid_and_numeric_instances():
    result, target, before, after = plan_configuration({}, None, 2)
    assert target == "homekit.cfg" and before == b""
    assert after == b"org.openhab.homekit:instances=2\n"
    assert result["configured_count"] == 2 and result["last_port"] == 9124
    assert result["runtime_status"] == "not_checked"


def test_edit_preserves_pin_network_comments_whitespace_and_line_endings():
    original = b"# Owner config\r\norg.openhab.homekit:pin=private-pin\r\ninstances = 1  \r\nnetworkInterface=local\r\n"
    _, target, _, after = plan_configuration(
        {"custom.cfg": original}, b'instances=I"3"\nport=I"9125"\n', 2
    )
    assert target == "custom.cfg"
    assert after == original.replace(b"instances = 1", b"instances = 3")


def test_exclusive_homekit_file_is_read_but_not_reloaded_automatically():
    original = b"pid:org.openhab.homekit\nname=My Home\npin=private-pin"
    assert plan_configuration({"custom.cfg": original}, None)[0]["configured_count"] == 1
    with pytest.raises(HomekitFileError, match="exclusive HomeKit"):
        plan_configuration({"custom.cfg": original}, None, 2)


def test_exclusive_file_with_sufficient_count_is_a_noop():
    original = b"pid:org.openhab.homekit\ninstances=3\npin=private-pin\n"
    assert plan_configuration({"custom.cfg": original}, None, 2)[3] == original


def test_native_pid_scoping_and_short_pid_are_respected():
    original = b"homekit:pin=private\ninstances=2\nother:value=1\ninstances=90\n"
    entries = parse_cfg("custom.cfg", original)["records"]
    assert [(entry["key"], entry["value"]) for entry in entries] == [("instances", 2)]
    _, _, _, updated = plan_configuration({"custom.cfg": original}, None, 3)
    assert updated == original.replace(b"instances=2", b"instances=3")


@pytest.mark.parametrize("runtime", [b'instances=I"5"\n', b'instances="5"\n', b'instances=L"5"\n'])
def test_larger_main_ui_count_is_adopted_without_reducing_it(runtime):
    result, _, _, updated = plan_configuration({"homekit.cfg": b"instances=2\n"}, runtime, 3)
    assert result["configured_count"] == 5 and updated == b"instances=5\n"


@pytest.mark.parametrize("requested", [1, 2, 5])
def test_higher_native_count_is_never_reduced(requested):
    original = b"instances=5\n"
    result, _, _, after = plan_configuration({"homekit.cfg": original}, None, requested)
    assert result["configured_count"] == 5 and after == original


@pytest.mark.parametrize(
    "files",
    [
        {"homekit.cfg": b"instances=1\ninstances=2\n"},
        {"homekit.cfg": b"instances=1\n", "other.cfg": b"homekit:instances=2\n"},
        {"homekit.cfg": b"instances=2\n", "other.cfg": b"pid:org.openhab.homekit\n"},
        {"homekit.cfg": b"pid:org.openhab.other\n"},
        {"homekit.cfg": b"instances=bad\n"},
        {"homekit.cfg": b"instances=0\n"},
        {"homekit.cfg": b"instances=2 # inline comment is not supported by openHAB\n"},
        {"homekit.cfg": b" pid:org.openhab.homekit\ninstances=2\n"},
        {"homekit.cfg": b"port=9123\n", "other.cfg": b"homekit:port=9124\n"},
    ],
)
def test_ambiguous_or_invalid_native_state_is_not_overwritten(files):
    with pytest.raises(HomekitFileError):
        plan_configuration(files, None, 3)


@pytest.mark.parametrize(
    "runtime", [b'instances=B"true"\n', b'instances=I"0"\n', b'instances=I"1"\ninstances=I"2"\n']
)
def test_unsupported_runtime_state_is_not_assumed_to_be_default(runtime):
    with pytest.raises(HomekitFileError):
        plan_configuration({}, runtime, 2)


def test_capacity_checks_both_native_and_stored_port():
    with pytest.raises(HomekitFileError, match="port range"):
        plan_configuration({}, b'port=I"65535"\n', 2)
    with pytest.raises(HomekitFileError, match="port range"):
        plan_configuration({"homekit.cfg": b"port=9123\n"}, b'port=I"65535"\n', 2)


@pytest.fixture
def layout(tmp_path):
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        pytest.skip("protected inode/ownership checks require Linux core CI running as root")
    root, userdata, config_dir = (tmp_path / name for name in ("openhab", "userdata", "protected"))
    for path in (root, userdata, config_dir):
        path.mkdir()
    return root, userdata, config_dir


def test_file_setup_is_idempotent_with_private_backup(layout):
    root, userdata, config_dir = layout
    first = configure_files(root, userdata, config_dir, 2)
    assert first["configured_count"] == 2 and first["backup_created"] is True
    target = root / "services" / "homekit.cfg"
    initial = target.stat()
    assert target.read_bytes() == b"org.openhab.homekit:instances=2\n"
    second = configure_files(root, userdata, config_dir, 1)
    assert second["changed"] is False and target.stat().st_ino == initial.st_ino
    backups = list((config_dir / "homekit-backups").iterdir())
    assert len(backups) == 1
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(backups[0].parent.stat().st_mode) == 0o700
    assert json.loads(backups[0].read_bytes())["existed"] is False


def test_real_edit_preserves_other_bytes_and_file_metadata(layout):
    root, userdata, config_dir = layout
    services = root / "services"
    services.mkdir()
    target = services / "homekit.cfg"
    original = b"pin=private-pin\ninstances = 2\nnetworkInterface=local\n"
    target.write_bytes(original)
    target.chmod(0o640)
    before = target.stat()
    result = configure_files(root, userdata, config_dir, 3)
    assert result["configured_count"] == 3
    assert target.read_bytes() == original.replace(b"instances = 2", b"instances = 3")
    assert (target.stat().st_uid, target.stat().st_gid, stat.S_IMODE(target.stat().st_mode)) == (
        before.st_uid,
        before.st_gid,
        0o640,
    )
    backup = json.loads(next((config_dir / "homekit-backups").iterdir()).read_bytes())
    assert base64.b64decode(backup["before_b64"]) == original
    assert "private-pin" not in json.dumps(result)


def test_runtime_persistence_is_read_only_and_higher_count_survives(layout):
    root, userdata, config_dir = layout
    stored = userdata / "config" / "org" / "openhab" / "homekit.config"
    stored.parent.mkdir(parents=True)
    original = b'instances=I"4"\nport=I"9125"\npin="private-pin"\n'
    stored.write_bytes(original)
    result = configure_files(root, userdata, config_dir, 2)
    assert result["configured_count"] == 4 and result["first_port"] == 9125
    assert stored.read_bytes() == original
    assert (root / "services" / "homekit.cfg").read_bytes().endswith(b"instances=4\n")


def test_status_does_not_create_services_or_backups(layout):
    root, userdata, config_dir = layout
    assert configure_files(root, userdata, config_dir)["configured_count"] == 1
    assert not (root / "services").exists() and not list(config_dir.iterdir())


@pytest.mark.parametrize("link_type", ["symbolic", "hard", "parent"])
def test_links_cannot_escape_the_managed_boundary(layout, tmp_path, link_type):
    root, userdata, config_dir = layout
    outside = tmp_path / "outside.cfg"
    outside.write_bytes(b"instances=1\n")
    services = root / "services"
    if link_type == "parent":
        services.symlink_to(tmp_path, target_is_directory=True)
    else:
        services.mkdir()
        target = services / "homekit.cfg"
        target.symlink_to(outside) if link_type == "symbolic" else target.hardlink_to(outside)
    with pytest.raises((HomekitFileError, OSError)):
        configure_files(root, userdata, config_dir, 2)
    assert outside.read_bytes() == b"instances=1\n"


def test_atomic_replace_failure_retains_original_and_private_recovery_copy(layout, monkeypatch):
    root, userdata, config_dir = layout
    target = root / "services" / "homekit.cfg"
    target.parent.mkdir()
    target.write_bytes(b"instances=1\npin=private-pin\n")
    monkeypatch.setattr(
        homekit_files.os,
        "replace",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("write failure")),
    )
    with pytest.raises(OSError):
        configure_files(root, userdata, config_dir, 2)
    assert target.read_bytes() == b"instances=1\npin=private-pin\n"
    assert not list(target.parent.glob("*.tmp"))
    assert len(list((config_dir / "homekit-backups").iterdir())) == 1


def test_concurrent_cfg_edit_is_not_lost(layout, monkeypatch):
    root, userdata, config_dir = layout
    target = root / "services" / "homekit.cfg"
    target.parent.mkdir()
    target.write_bytes(b"instances=1\n")
    original = homekit_files._backup

    def backup(*args):
        original(*args)
        target.write_bytes(b"instances=5\n")

    monkeypatch.setattr(homekit_files, "_backup", backup)
    with pytest.raises(HomekitFileError, match="changed"):
        configure_files(root, userdata, config_dir, 2)
    assert target.read_bytes() == b"instances=5\n"


def test_root_entry_rejects_untrusted_request_fields_before_paths_are_read(monkeypatch, capsys):
    if os.name != "posix":
        pytest.skip("root entry requires POSIX")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(configure_homekit, "_libraries", lambda: (homekit_files, None))
    monkeypatch.setattr("sys.argv", ["configure_homekit.py"])
    for payload in (
        {"action": "ensure", "count": True},
        {"action": "ensure", "count": 2, "path": "/etc/passwd"},
        {"action": "delete"},
    ):
        monkeypatch.setattr(
            "sys.stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(payload).encode()))
        )
        assert configure_homekit.main() == 1
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == 400


def test_root_entry_runs_real_file_edit_and_returns_no_pin(layout, monkeypatch, capsys):
    import grp
    import pwd

    root, userdata, config_dir = layout
    target = root / "services" / "homekit.cfg"
    target.parent.mkdir()
    target.write_bytes(b"pin=private-pin\ninstances=1\n")
    monkeypatch.setattr(configure_homekit, "_libraries", lambda: (homekit_files, None))
    monkeypatch.setattr(configure_homekit, "protected_paths", lambda *_args: layout)
    monkeypatch.setattr(pwd, "getpwnam", lambda *_args: SimpleNamespace(pw_uid=1001))
    monkeypatch.setattr(grp, "getgrnam", lambda *_args: SimpleNamespace(gr_gid=0))
    monkeypatch.setattr("sys.argv", ["configure_homekit.py"])
    monkeypatch.setattr(
        "sys.stdin", SimpleNamespace(buffer=io.BytesIO(b'{"action":"ensure","count":2}'))
    )
    assert configure_homekit.main() == 0
    output = capsys.readouterr().out
    assert json.loads(output)["configured_count"] == 2 and "private-pin" not in output
    assert target.read_bytes() == b"pin=private-pin\ninstances=2\n"


def test_existing_acl_and_extended_attributes_survive(layout):
    if not hasattr(os, "setxattr"):
        pytest.skip("xattrs unavailable")
    root, userdata, config_dir = layout
    target = root / "services" / "homekit.cfg"
    target.parent.mkdir()
    target.write_bytes(b"instances=1\n")
    try:
        os.setxattr(target, "user.homekit-test", b"preserved")
    except OSError:
        pytest.skip("filesystem does not support xattrs")
    configure_files(root, userdata, config_dir, 2)
    assert os.getxattr(target, "user.homekit-test") == b"preserved"


def test_userdata_detection_uses_local_cli_and_can_be_overridden_at_install(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("installer imports POSIX account modules")
    from installer import provision_managed_files

    expected = tmp_path / "custom userdata"
    monkeypatch.delenv("OPENHAB_USERDATA", raising=False)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["timeout"] == 5
        return SimpleNamespace(
            returncode=0, stdout=f"  OPENHAB_USERDATA | {expected} | openhab:openhab\n"
        )

    monkeypatch.setattr(provision_managed_files.subprocess, "run", run)
    assert provision_managed_files.detect_openhab_userdata() == expected
    assert calls == [["openhab-cli", "info"]]
    monkeypatch.setenv("OPENHAB_USERDATA", str(tmp_path / "override"))
    assert provision_managed_files.detect_openhab_userdata() == tmp_path / "override"
    assert len(calls) == 1
    monkeypatch.setenv("OPENHAB_USERDATA", "../outside")
    assert provision_managed_files.detect_openhab_userdata(str(expected)) == expected
    with pytest.raises(ValueError):
        provision_managed_files.detect_openhab_userdata()


def test_protected_userdata_marker_preserves_service_read_access(layout):
    from installer import provision_managed_files

    root, userdata, config_dir = layout
    provision_managed_files.write_protected_openhab_root(
        config_dir, userdata, 0, "managed_openhab_userdata"
    )
    marker = config_dir / "managed_openhab_userdata"
    assert marker.read_text(encoding="utf-8") == f"{userdata}\n"
    assert marker.stat().st_uid == 0 and stat.S_IMODE(marker.stat().st_mode) == 0o640
    with pytest.raises(ValueError):
        provision_managed_files.write_protected_openhab_root(config_dir, root, 0, "../outside")
