"""Allowlisted host adapter for the real setup recovery tests; never use on a host."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(os.environ["SETUP_SANDBOX"]).resolve()
args = sys.argv[1:]
with (root / "commands.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\n")
fault = os.environ.get("SETUP_FAULT", "")


def local(value):
    path = Path(value).resolve()
    if not path.is_relative_to(root):
        raise RuntimeError(f"Refusing path outside sandbox: {path}")
    return path


def sandbox_host_path(value):
    path = Path(value)
    resolved = path.resolve()
    if resolved.is_relative_to(root):
        return resolved
    if not path.is_absolute():
        return local(value)
    return (root / "host" / path.relative_to(path.anchor)).resolve()


def execute(command):
    os.execvpe(command[0], command, os.environ)


if args[:2] == ["-n", "true"]:
    sys.exit(0)
if args[:2] == ["-u", "knxohui"]:
    args = args[2:]
command = args[0]
if command == "systemctl":
    state_file = root / "active.json"
    active = json.loads(state_file.read_text())
    action, unit = args[1], args[-1]
    if action == "is-active":
        sys.exit(0 if unit in active else 3)
    if action == "show":
        if "--property=LoadState" in args:
            # This adapter records installed files in the sandbox but does not
            # load units into systemd. Active state is modeled separately above.
            print("not-found")
        elif "--property=FragmentPath" in args:
            print(f"/etc/systemd/system/{unit}")
        else:
            print("active" if unit in active else "inactive")
    elif action in {"start", "restart", "stop"}:
        if action == "restart" and fault == "restart":
            sys.exit(73)
        if action == "stop":
            active = [value for value in active if value != unit]
        elif unit not in active:
            active.append(unit)
        state_file.write_text(json.dumps(active))
    elif action not in {"list-jobs", "daemon-reload", "enable"}:
        raise RuntimeError(f"Unexpected systemctl action: {args}")
elif command == "install":
    rewritten = []
    for value in args[1:]:
        if value in {"knxohui", "root"}:
            rewritten.append("root")
        elif value.startswith(("/usr/local/", "/etc/")):
            rewritten.append(str(root / "host" / value.lstrip("/")))
        else:
            if value.startswith("/"):
                local(value)
            rewritten.append(value)
    if fault == "helpers" and args[-1].endswith("/launch_backup_cleanup.sh"):
        sys.exit(71)
    sys.exit(subprocess.call(["/usr/bin/install", *rewritten]))
elif command == "mktemp":
    if len(args) == 3 and args[1] == "-d" and ".knxoh-preflight." in args[2]:
        # /tmp has a sticky writable ancestor, so the real preflight can choose
        # / as its trusted same-filesystem anchor. Map only that exact template
        # into the fixture; never create a probe on the actual host root.
        if args[2] in {"/.knxoh-preflight.XXXXXX", "//.knxoh-preflight.XXXXXX"}:
            target = root / "probes/.knxoh-preflight.XXXXXX"
            target.parent.mkdir(exist_ok=True)
        else:
            target = local(args[2])
        print(tempfile.mkdtemp(prefix=".knxoh-preflight.", dir=target.parent))
        sys.exit(0)
    if len(args) != 2 or "XXXXXX" not in args[1]:
        raise RuntimeError(f"Unexpected mktemp invocation: {args}")
    target = sandbox_host_path(args[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    prefix, _, suffix = target.name.partition("XXXXXX")
    descriptor, name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=target.parent)
    os.close(descriptor)
    print(name)
elif command == "cat":
    if len(args) != 3 or args[1] != "--":
        raise RuntimeError(f"Unexpected cat invocation: {args}")
    sys.stdout.buffer.write(local(args[2]).read_bytes())
elif command == "mv":
    paths = [value for value in args[1:] if value not in {"-f", "--"}]
    if len(paths) != 2:
        raise RuntimeError(f"Unexpected mv invocation: {args}")
    os.replace(local(paths[0]), local(paths[1]))
elif command == "rm":
    if len(args) == 4 and args[1:3] == ["-rf", "--"]:
        target = local(args[3])
        if not target.name.startswith(".knxoh-preflight."):
            raise RuntimeError(f"Unexpected recursive removal: {args}")
        shutil.rmtree(target)
        sys.exit(0)
    paths = [value for value in args[1:] if value not in {"-f", "--"}]
    if not paths:
        raise RuntimeError(f"Unexpected rm invocation: {args}")
    for value in paths:
        local(value).unlink(missing_ok=True)
elif command in {"chown", "chmod", "usermod", "systemd-tmpfiles"}:
    pass  # Ownership, account membership and host tmpfiles are outside this test.
elif command == "mkdir":
    for value in args[1:]:
        if not value.startswith("-"):
            local(value).mkdir(parents=True, exist_ok=True)
elif command == "env":
    # The fixture precreates a real root-owned lock instead of provisioning a user.
    if "ensure_maintenance_lock" not in " ".join(args):
        raise RuntimeError(f"Unexpected env invocation: {args}")
elif command == "bash":
    script = local(args[1])
    if script.name != "migrate_sudoers.sh":
        if script.name not in {
            "hold_updater_locks.sh",
            "quiesce_systemd_unit.sh",
            "quiesce_update_service.sh",
        }:
            raise RuntimeError(f"Unexpected shell script: {script}")
        execute(args)
elif command == "kill":
    execute(args)
elif command == "rsync":
    source, destination = local(args[-2]), local(args[-1])
    if source == destination:
        # CLI repair runs setup from the installed checkout. Real rsync treats
        # this as a no-op; copytree/copy2 would fail on the same files.
        sys.exit(0)
    for child in source.iterdir():
        if child.name in {"config.json", "venv", ".git"}:
            continue
        target = destination / child.name
        if child.is_dir():
            shutil.copytree(
                child,
                target,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("config.json") if child.name == "web_ui" else None,
            )
        else:
            shutil.copy2(child, target)
elif command == "python3" or command.endswith("/venv/bin/python"):
    if command != "python3":
        # A real venv's python is a symlink to the trusted CI interpreter.
        # Validate its fixture-owned parent AND that exact target.
        if not Path(command).parent.resolve().is_relative_to(root) or (
            Path(command).resolve() != Path(sys.executable).resolve()
        ):
            raise RuntimeError(f"Unexpected probe interpreter: {command}")
    if args[1:] in (
        ["-c", 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'],
        ["-c", "import sys"],
        ["-c", "import sys; sys.exit(sys.version_info < (3, 13))"],
    ):
        execute(args)
    if command != "python3" and args[1:3] == ["-m", "pip"]:
        if args[3:] in (["install", "--upgrade", "pip"], ["check"]):
            sys.exit(0)
        if args[3:5] == ["install", "-r"] and len(args) == 6:
            if local(args[5]) in {root / part / "requirements.txt" for part in ("app", "source")}:
                sys.exit(0)
        raise RuntimeError(f"Unexpected pip invocation: {args}")
    if args[1:3] == ["-m", "venv"]:
        destination = local(args[3])
        if destination.parent.name.startswith(".knxoh-preflight."):
            execute(args)
        # The setup fixture already supplies the interpreter.
    else:
        script = local(args[1])
        if script.name in {
            "migrate_runtime_data.py",
            "configure_auth.py",
            "configure_bind.py",
            "web_ui_endpoint.py",
        }:
            registry = root / "registry" / "paths.env"
            if fault == "migration" and script.name == "migrate_runtime_data.py":
                previous = registry.read_bytes()
                registry.unlink()
                registry.mkdir()
                try:
                    sys.exit(subprocess.call(args))
                finally:
                    registry.rmdir()
                    registry.write_bytes(previous)
            execute(args)
        elif script.name.startswith("knxoh-check-web-port."):
            # Model the checker's input consumption as well as its success.
            # Closing the pipe early races the upstream cat under pipefail.
            sys.stdin.buffer.read()
        elif script.name not in {
            "write_maintenance_lock_tmpfiles.py",
            "provision_managed_files.py",
        }:
            raise RuntimeError(f"Unexpected Python script: {script}")
elif command == "apt-get":
    if args == ["apt-get", "update", "-qq"]:
        sys.exit(0)
    if args == ["apt-get", "install", "-y", "-qq", "--", "python3-venv"]:
        sys.exit(79 if fault == "packages" else 0)
    raise RuntimeError(f"Unexpected package operation: {args}")
else:
    raise RuntimeError(f"Unexpected privileged command: {args}")
