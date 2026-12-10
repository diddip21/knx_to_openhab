"""The UI fixture must keep the entire synthetic subprocess log on failure."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def ui_conftest():
    path = Path(__file__).resolve().parent / "ui" / "conftest.py"
    spec = importlib.util.spec_from_file_location("ui_test_diagnostics_conftest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ui_server_log_keeps_output_before_recent_tail(ui_conftest, tmp_path, monkeypatch):
    monkeypatch.setenv("KNXOH_UI_SERVER_LOG_DIR", str(tmp_path))
    command = [
        sys.executable,
        "-u",
        "-c",
        "import sys; print('early traceback', file=sys.stderr); "
        "[print(f'line {i}') for i in range(150)]; print('final stderr', file=sys.stderr)",
    ]
    for _ in range(2):
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        ) as process:
            recent, reader = ui_conftest._capture_process_output(process)
            assert process.wait(timeout=10) == 0
            reader.join(timeout=10)
            assert not reader.is_alive()
            assert len(recent) == 100
            assert "early traceback" not in "".join(recent)

    files = sorted(tmp_path.glob("server-*.log"))
    assert len(files) == 2
    for file in files:
        lines = file.read_text(encoding="utf-8").splitlines()
        assert lines == ["early traceback", *[f"line {i}" for i in range(150)], "final stderr"]


def test_ui_server_logging_is_opt_in(ui_conftest, tmp_path, monkeypatch):
    monkeypatch.delenv("KNXOH_UI_SERVER_LOG_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    with subprocess.Popen(
        [sys.executable, "-u", "-c", "print('synthetic output')"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as process:
        recent, reader = ui_conftest._capture_process_output(process)
        assert process.wait(timeout=10) == 0
        reader.join(timeout=10)
        assert not reader.is_alive()
    assert list(recent) == ["synthetic output\n"]
    assert list(tmp_path.iterdir()) == []
