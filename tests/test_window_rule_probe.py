"""The runtime regression must preserve the real rule body and observe completion."""

from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from tests.smoke import window_rule_probe as probe


def generated_rule():
    return (
        "import org.openhab.core.model.script.ScriptServiceUtil\n\n"
        '    rule "fensterkontakt check"\n'
        '    when\n        Time cron "0 * * * * ? *"\n    then\n'
        "    val registry = ScriptServiceUtil.getItemRegistry()\n"
        f'    if(registry.getItem("{probe.CONTACT}").state == OPEN){{\n'
        "        // Original rule body\n"
        "    }\n\n    end\n    "
    )


def test_probe_preserves_generated_body_but_uses_manual_execution():
    source = generated_rule()
    result = probe.manual_probe_source(source)
    assert "Time cron" not in result
    assert f'registry.getItem("{probe.CONTACT}").state == OPEN' in result
    assert "// Original rule body" in result
    assert result.index("// Original rule body") < result.index(probe.WITNESS)


def test_probe_rejects_unexpected_rule_shape():
    with pytest.raises(AssertionError):
        probe.manual_probe_source('rule "unexpected" then end')


@pytest.mark.parametrize("execution_fails", [False, True])
def test_probe_requires_rule_before_item_and_cleans_up(tmp_path, monkeypatch, execution_fails):
    root = tmp_path / "openhab"
    (root / "rules").mkdir(parents=True)
    staged = tmp_path / "staged.rules"
    staged.write_text(generated_rule(), encoding="utf-8")
    path = root / "rules/catalog-window-reload.rules"
    job = {"stage_mapping": {str(staged): str(root / "rules/fenster.rules")}}
    state = {"contact": False, "executed": False}
    baseline = MagicMock()
    baseline.__getitem__.return_value = (123, 0)
    baseline.streams = {}
    log = Path("openhab.log")
    monkeypatch.setattr(probe, "LOG_FILES", (log,))
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("OPENHAB_SMOKE_USER", "test")
    monkeypatch.setenv("OPENHAB_SMOKE_PASSWORD", "synthetic")

    def fetch(endpoint):
        if endpoint == "/rules":
            return [{"uid": probe.UID}] if path.exists() else []
        assert endpoint == "/items"
        return [{"name": probe.CONTACT}] if state["contact"] else []

    def run(*args, **kwargs):
        assert path.is_file() and state["contact"]
        state["executed"] = True
        response = Mock()
        if execution_fails:
            response.raise_for_status.side_effect = RuntimeError("execution failed")
        return response

    def segments(*args):
        assert state["executed"]
        return [("openhab.log", 0, "[INFO ] [probe] - " + probe.WITNESS)]

    guard = Mock()
    monkeypatch.setattr(probe, "fetch", fetch)
    monkeypatch.setattr(probe, "check_since", guard)
    monkeypatch.setattr(probe, "read_segments", segments)
    monkeypatch.setattr(probe.requests, "post", run)

    def exercise():
        with probe.window_reload_probe(root, job, probe.PHASE, tmp_path, baseline):
            assert path.is_file() and not state["contact"]
            state["contact"] = True

    if execution_fails:
        with pytest.raises(RuntimeError, match="execution failed"):
            exercise()
    else:
        exercise()
    assert state["executed"] and not path.exists()
    assert all(call.args[0] is baseline for call in guard.call_args_list)
