"""Exercise the production HTTP upload/staging/deploy/rollback flow in a CI VM."""

from __future__ import annotations

import argparse
import json
import os
import tarfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError

import requests

from tests.smoke.catalog import (
    CATALOG,
    MANAGED_FILES,
    expectation,
    file_snapshot,
    load_catalog,
    source_path,
    text_digest,
)
from tests.smoke.openhab_log_guard import check_since, snapshot
from tests.smoke.runtime_lifecycle import prepare_stop
from tests.smoke.verify_openhab_rest import fetch, verify
from tests.smoke.window_rule_probe import window_reload_probe


class WebClient:
    def __init__(self, url="http://127.0.0.1:8085", reports=None, auth=None):
        self.url = url
        self.reports = reports
        self.session = requests.Session()
        self.session.auth = auth
        self.session.headers.update({"Origin": url, "Accept": "application/json"})

    def request(self, endpoint, method="GET", payload=None, upload=None):
        if upload is not None:
            with upload.open("rb") as stream:
                return self.session.request(
                    method,
                    self.url + endpoint,
                    files={"file": (upload.name, stream, "application/octet-stream")},
                    data=payload or {},
                    timeout=30,
                )
        timeout = 600 if endpoint.endswith(("/deploy", "/rollback")) else 30
        return self.session.request(method, self.url + endpoint, json=payload, timeout=timeout)

    def json(self, endpoint, method="GET", payload=None):
        response = self.request(endpoint, method, payload)
        assert (
            response.ok
        ), f"{method} {endpoint}: HTTP {response.status_code}: {response.text[:2000]}"
        value = response.json()
        assert isinstance(value, dict), f"Expected object at {endpoint}"
        return value

    def format(self, value):
        original = self.json("/api/config")
        updated = {**original, "output_format": value}
        self.json("/api/config", "POST", updated)
        saved = self.json("/api/config")
        assert saved["output_format"] == value
        for key in ("defines", "datapoint_mappings", "general", "devices"):
            assert saved[key] == original[key], f"Saving format discarded {key}"

    def await_job(self, job_id, expected_status="completed", timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.json(f"/api/job/{job_id}")
            if job.get("status") in ("completed", "failed"):
                if self.reports:
                    (self.reports / f"job-{job_id}.json").write_text(
                        json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                    )
                assert job["status"] == expected_status, str(job)
                return job
            time.sleep(0.25)
        raise AssertionError(f"Job {job_id} did not reach {expected_status} in {timeout}s")

    def upload(self, source, expected_status="completed", password=None):
        response = self.request(
            "/api/upload",
            "POST",
            payload={"password": password} if password else None,
            upload=source,
        )
        assert response.status_code == 201, response.text
        return self.await_job(response.json()["id"], expected_status)


def assert_staged(job, expected, output_format):
    assert job["staged"] is True and job["output_format"] == output_format
    mapping = job["stage_mapping"]
    assert mapping
    staged = {
        Path(real).relative_to(job["openhab_root"]).as_posix(): Path(src)
        for src, real in mapping.items()
    }
    if output_format == "legacy":
        for name, digest in expected["legacy_sha256"].items():
            assert text_digest(staged[name]) == digest, f"Staged {name} differs from manifest"
    else:
        import yaml

        assert (
            yaml.safe_load(staged["yaml/knx.yaml"].read_text(encoding="utf-8")) == expected["model"]
        )
        for name in ("persistence/influxdb.persist", "rules/fenster.rules"):
            assert text_digest(staged[name]) == expected["legacy_sha256"][name]


def assert_backup(job, before):
    assert job["backups"], "Deploy did not create a real rollback archive"
    backup = Path(job["backups"][-1]["path"])
    assert backup.is_file()
    with tarfile.open(backup) as archive:
        members = {
            member.name.removeprefix("./").removeprefix("openhab/"): member
            for member in archive.getmembers()
            if member.isfile()
        }
        for name, content in before.items():
            if content is not None:
                assert name in members, f"Backup omitted {name}"
                stream = archive.extractfile(members[name])
                assert (
                    stream is not None and stream.read() == content
                ), f"Wrong backup content: {name}"
        assert "items/catalog-unmanaged.items" in members, "Full backup omitted unmanaged files"


def verify_files(root, expected, output_format):
    active = ("yaml/knx.yaml",) if output_format == "yaml" else MANAGED_FILES[:3]
    retired = MANAGED_FILES[:3] if output_format == "yaml" else ("yaml/knx.yaml",)
    for name in active:
        assert (root / name).read_text(encoding="utf-8").strip(), f"Empty active file {name}"
    for name in retired:
        assert not (root / name).read_bytes().strip(), f"Old format remains active: {name}"
    if output_format == "legacy":
        for name, digest in expected["legacy_sha256"].items():
            assert text_digest(root / name) == digest, name
    else:
        import yaml

        assert (
            yaml.safe_load((root / "yaml/knx.yaml").read_text(encoding="utf-8"))
            == expected["model"]
        )
        for name in ("persistence/influxdb.persist", "rules/fenster.rules"):
            assert text_digest(root / name) == expected["legacy_sha256"][name]


def verify_live(
    expected,
    label,
    reports,
    baseline,
    owned_items,
    owned_channels,
    timeout=240,
    output_format="legacy",
):
    deadline = time.monotonic() + timeout
    stable_since = None
    last = ["No observation"]
    inactive = (
        ("items/knx.items", "things/knx.things", "sitemaps/knx.sitemap")
        if output_format == "yaml"
        else ("yaml/knx.yaml",)
    )
    empty_models = [Path("/etc/openhab") / name for name in (*inactive, "rules/fenster.rules")]
    try:
        while time.monotonic() < deadline:
            # Inspect new log records even while REST is still converging.
            check_since(baseline, label, reports / f"{label}-logs.json", empty_models=empty_models)
            try:
                last, objects = verify(expected, owned_items, owned_channels)
            except (HTTPError, URLError, TimeoutError, ValueError, KeyError) as error:
                last, objects = [str(error)], {}
            (reports / f"{label}-rest.json").write_text(
                json.dumps({"errors": last, "objects": objects}, ensure_ascii=False, indent=2)
                + "\n",
                encoding="utf-8",
            )
            if not last:
                if stable_since is None:
                    stable_since = time.monotonic()
                # A continuing successful REST comparison and clean log window
                # catch file-watcher errors that occur after the first response.
                if time.monotonic() - stable_since >= 8:
                    return
            else:
                stable_since = None
            time.sleep(1)
        raise AssertionError(f"Runtime did not converge for {label}: {last[:15]}")
    finally:
        check_since(baseline, label, reports / f"{label}-logs.json", empty_models=empty_models)


def wait_for_gateway_idle(reports, label, timeout=90):
    """Observe a fresh completed synthetic handshake before planned shutdown.

    Cancelling an in-flight Calimero handshake logs InterruptedException. Keep
    that an error, and begin the intentional service cycle just after the
    documented timeout and matching OFFLINE state instead of masking it.
    """
    baseline = snapshot()
    deadline = time.monotonic() + timeout
    observed_timeout = None
    seen = 0
    report = {"status": "failed", "observations": []}
    try:
        while time.monotonic() < deadline:
            delta = check_since(baseline, label, reports / f"{label}-idle-logs.json")
            timeouts = delta["expected_gateway_timeouts"]
            if len(timeouts) > seen:
                observed_timeout = time.monotonic()
                seen = len(timeouts)
                report["timeout_witness"] = timeouts[-1]
            try:
                thing = fetch("/things/knx:ip:bridge")
                state = thing.get("statusInfo", {})
                report["observations"].append({"UID": thing.get("UID"), "state": state})
                if (
                    thing.get("UID") == "knx:ip:bridge"
                    and state.get("status") == "OFFLINE"
                    and state.get("statusDetail") == "COMMUNICATION_ERROR"
                    and observed_timeout is not None
                    and time.monotonic() - observed_timeout < 2
                ):
                    report["status"] = "passed"
                    return
            except (HTTPError, URLError, TimeoutError, ValueError) as error:
                report["last_error"] = str(error)
            time.sleep(0.5)
        raise AssertionError(
            "Synthetic gateway never reached a freshly observed idle OFFLINE state"
        )
    finally:
        baseline.close()
        (reports / f"{label}-idle.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )


def wait_before_format_switch(root, output_format, reports, label):
    current = (
        "yaml"
        if (root / "yaml/knx.yaml").read_bytes().strip()
        else "legacy" if (root / "things/knx.things").read_bytes().strip() else None
    )
    if current is not None and current != output_format:
        wait_for_gateway_idle(reports, label)
        prepare_stop(reports, label)


def run(tier, reports):
    assert (
        os.environ.get("CI") == os.environ.get("GITHUB_ACTIONS") == "true"
    ), "Disposable CI VM only"
    root = Path("/etc/openhab")
    reports.mkdir(parents=True, exist_ok=True)
    client = WebClient(reports=reports, auth=("smoke", "smoke-only-not-a-secret-12345"))
    catalog = load_catalog()
    cases = [case for case in catalog["valid"] if case["tier"] == tier]
    assert cases, f"No cases for {tier}"
    # A stateful sentinel must survive every upload, deploy, transition, failure
    # and rollback. Its REST object is checked alongside exact file bytes.
    sentinel = root / "items/catalog-unmanaged.items"
    sentinel_bytes = (
        b'Switch Catalog_Unmanaged "unmanaged"\nSwitch extended_view "debug visibility"\n'
    )
    sentinel.write_bytes(sentinel_bytes)
    owned_items = set()
    owned_channels = set()
    for case in catalog["valid"]:
        model = expectation(case)["model"]
        owned_items.update(model["items"])
        owned_channels.update(
            f"{uid}:{name}"
            for uid, thing in model["things"].items()
            for name in thing.get("channels", {})
        )

    phases = []
    previous_backups = set()

    def phase(case, output_format, label, rerun=None, upload_source=None, password=None):
        expected = expectation(case)
        client.format(output_format)
        before = file_snapshot(root)
        baseline = snapshot()
        if rerun:
            result = client.json(f"/api/job/{rerun['id']}/rerun", "POST", {})
            job = client.await_job(result["id"])
        else:
            job = client.upload(upload_source or source_path(case), password=password)
        assert file_snapshot(root) == before, "Generation changed live configuration before deploy"
        assert_staged(job, expected, output_format)
        with window_reload_probe(root, job, label, reports, baseline):
            wait_before_format_switch(root, output_format, reports, label + "-before-deploy")
            result = client.json(f"/api/job/{job['id']}/deploy", "POST", {})
            assert result.get("success") is True, result
            job = client.json(f"/api/job/{job['id']}")
            assert job["deployed"] is True
            assert_backup(job, {**before, "items/catalog-unmanaged.items": sentinel_bytes})
            newest = job["backups"][-1]["path"]
            assert newest not in previous_backups, "Backup name reused across deployments"
            previous_backups.add(newest)
            verify_files(root, expected, output_format)
            verify_live(
                expected,
                label,
                reports,
                baseline,
                owned_items,
                owned_channels,
                output_format=output_format,
            )
            assert sentinel.read_bytes() == sentinel_bytes
            assert any(
                item["name"] == "Catalog_Unmanaged" for item in fetch("/items")
            ), "Unmanaged REST Item disappeared"
        phases.append({"phase": label, "job": job["id"], "status": "passed"})
        (reports / "phases.json").write_text(json.dumps(phases, indent=2) + "\n", encoding="utf-8")
        print(f"PASS {label}", flush=True)
        return job

    def rollback(job, case, output_format, label, expected_files):
        nonlocal sentinel_bytes
        # An operator edit AFTER the backup distinguishes managed-only restore
        # from accidentally unpacking the entire archive over unrelated files.
        sentinel_bytes = (
            'Switch Catalog_Unmanaged "operator edit after backup"\n'
            'Switch extended_view "debug visibility"\n'
            f"// {label}\n"
        ).encode()
        sentinel.write_bytes(sentinel_bytes)
        baseline = snapshot()
        wait_before_format_switch(root, output_format, reports, label + "-before-rollback")
        # Change managed bytes too, so an ineffective rollback cannot pass just
        # because generation had already produced the expected configuration.
        active = root / "yaml/knx.yaml"
        marker = b"\n# operator edit before rollback\n"
        if not active.read_bytes().strip():
            active = root / "items/knx.items"
            marker = b"\n// operator edit before rollback\n"
        with active.open("ab") as stream:
            stream.write(marker)
        rolled = client.json(f"/api/job/{job['id']}/rollback", "POST", {})
        assert rolled.get("ok") is True, rolled
        assert (
            file_snapshot(root) == expected_files
        ), "Rollback failed to restore exact managed bytes"
        assert sentinel.read_bytes() == sentinel_bytes
        verify_live(
            expectation(case),
            label,
            reports,
            baseline,
            owned_items,
            owned_channels,
            output_format=output_format,
        )
        phases.append({"phase": label, "job": job["id"], "status": "passed"})
        (reports / "phases.json").write_text(json.dumps(phases, indent=2) + "\n", encoding="utf-8")
        print(f"PASS {label}", flush=True)

    first_yaml_job = None
    before_yaml = None
    # Group formats to avoid restarting openHAB for every individual fixture.
    # Each source still gets real generation, repeat and nontrivial rollback in
    # BOTH formats; dedicated cross-format rollbacks below exercise both ways.
    for output_format in ("legacy", "yaml"):
        for index, case in enumerate(cases):
            label = f"{index:02}-{case['id']}-{Path(case['source']).stem}-{output_format}"
            before = file_snapshot(root)
            first = phase(case, output_format, label)
            if output_format == "yaml" and first_yaml_job is None:
                first_yaml_job, before_yaml = first, before
            generated = file_snapshot(root)
            again = phase(case, output_format, label + "-repeat", rerun=first)
            assert file_snapshot(root) == generated, "Repeated deploy changed generated file bytes"
            rollback(again, case, output_format, label + "-rollback", generated)

    before_return = file_snapshot(root)
    first_return_job = None
    for index, case in enumerate(cases):
        job = phase(
            case, "legacy", f"{index:02}-{case['id']}-{Path(case['source']).stem}-return-legacy"
        )
        if first_return_job is None:
            first_return_job = job
    rollback(first_return_job, cases[-1], "yaml", "cross-rollback-to-yaml", before_return)
    rollback(first_yaml_job, cases[-1], "legacy", "cross-rollback-to-legacy", before_yaml)
    if tier == "short":
        parser_case = next(case for case in cases if case["id"] == "t01-parser")
        phase(
            parser_case,
            "legacy",
            "protected-correct-password",
            upload_source=CATALOG / "t07-invalid/protected.knxproj",
            password="synthetic-catalog-password",
        )
        # Prove changed model restoration as well as fresh B -> A generation.
        case_a = next(
            case for case in cases if case["id"] == "t04-changes" and "-a." in case["source"]
        )
        case_b = next(
            case for case in cases if case["id"] == "t04-changes" and "-b." in case["source"]
        )
        phase(case_a, "legacy", "changes-baseline-a")
        state_a = file_snapshot(root)
        changed = phase(case_b, "legacy", "changes-first-b")
        rollback(changed, case_a, "legacy", "changes-rollback-a", state_a)
        phase(case_b, "legacy", "changes-final-b")
        phase(case_a, "legacy", "changes-final-a")
        for negative in catalog["invalid"]:
            client.format(negative.get("format", "legacy"))
            before = file_snapshot(root)
            baseline = snapshot()
            source = CATALOG / negative["source"]
            response = client.request("/api/upload", "POST", upload=source)
            if "http_status" in negative:
                assert response.status_code == negative["http_status"], response.text
            else:
                assert response.status_code == 201, response.text
                failed = client.await_job(response.json()["id"], "failed")
                assert negative["error"].casefold() in json.dumps(failed).casefold()
                denied = client.request(f"/api/job/{failed['id']}/deploy", "POST", {})
                assert denied.status_code == 400, denied.text
            assert (
                file_snapshot(root) == before
            ), "Invalid upload/deploy modified live configuration"
            assert sentinel.read_bytes() == sentinel_bytes
            verify_live(
                expectation(case_a),
                "negative-"
                + source.name.replace(".", "-")
                + "-"
                + negative.get("format", "legacy"),
                reports,
                baseline,
                owned_items,
                owned_channels,
            )
    (reports / "result.json").write_text(
        json.dumps(
            {"status": "passed", "tier": tier, "cases": len(cases), "phases": phases}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=("short", "medium", "load"), default="short")
    parser.add_argument("--reports", type=Path, required=True)
    arguments = parser.parse_args()
    run(arguments.tier, arguments.reports)
