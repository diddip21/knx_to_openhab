"""Exercise the T06 generated rule with its Item model deliberately loaded later."""

import os
import time
from contextlib import contextmanager
from pathlib import Path

import requests

from tests.smoke.openhab_log_guard import LOG_FILES, check_since, read_segments
from tests.smoke.verify_openhab_rest import BASE_URL, fetch

PHASE = "10-t06-structure-project-a-return-legacy"
CONTACT = "i_EG_RM2_Fenster02Kontakt"
UID = "catalog-window-reload-1"
WITNESS = "catalog-window-reload-completed"


def manual_probe_source(source):
    """Use the real generated DSL body, but run it once, explicitly, in CI."""
    trigger = '\n    when\n        Time cron "0 * * * * ? *"\n    then\n'
    ending = "\n    end\n    "
    assert source.count(trigger) == 1 and source.endswith(ending)
    assert CONTACT in source
    source = source.replace(trigger, "\n    then\n", 1)
    return source[: -len(ending)] + (
        f'\n    logInfo("catalog-window-reload", "{WITNESS}")' + ending
    )


@contextmanager
def window_reload_probe(root, job, label, reports, baseline):
    """Do not alter the production rule or move/reset the phase log baseline."""
    if label != PHASE:
        yield
        return
    assert os.environ.get("CI") == os.environ.get("GITHUB_ACTIONS") == "true"
    path = root / "rules/catalog-window-reload.rules"
    assert not path.exists(), "Probe file already exists"
    staged_rule = next(
        Path(source)
        for source, target in job["stage_mapping"].items()
        if Path(target) == root / "rules/fenster.rules"
    )
    empty_models = [root / "yaml/knx.yaml", root / "rules/fenster.rules"]
    log_report = reports / f"{label}-rule-probe-logs.json"

    def check_logs():
        check_since(baseline, label, log_report, empty_models=empty_models)

    def wait_for(predicate, description):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            check_logs()
            if predicate():
                return
            time.sleep(0.25)
        raise AssertionError(f"Window rule probe: {description}")

    def has_contact():
        return any(item["name"] == CONTACT for item in fetch("/items"))

    def has_rule():
        return any(rule["uid"] == UID for rule in fetch("/rules"))

    def completed():
        log = LOG_FILES[0]
        segments = read_segments(log, baseline[str(log)], baseline.streams.get(str(log)))
        return any(
            line.endswith(" - " + WITNESS)
            for _, _, delta in segments
            for line in delta.splitlines()
        )

    assert not has_contact(), "T05 must not already contain the new T06 contact"
    assert not has_rule(), "Probe rule already registered"
    source = manual_probe_source(staged_rule.read_text(encoding="utf-8"))
    try:
        path.write_text(source, encoding="utf-8")
        wait_for(has_rule, "rule never registered before the deployment")
        assert not has_contact(), "Item appeared before the rule registration witness"
        # The real HTTP deploy and the existing file/REST/log checks run here.
        yield
        assert has_contact(), "T06 contact missing after real deployment"
        response = requests.post(
            f"{BASE_URL}/rules/{UID}/runnow",
            auth=(os.environ["OPENHAB_SMOKE_USER"], os.environ["OPENHAB_SMOKE_PASSWORD"]),
            json={},
            timeout=30,
        )
        response.raise_for_status()
        # HTTP 200 alone does not establish that the rule body ran successfully.
        wait_for(completed, "no successful execution witness")
        check_logs()
    finally:
        path.unlink(missing_ok=True)
        check_logs()
    wait_for(lambda: not has_rule(), "probe rule was not unloaded")
