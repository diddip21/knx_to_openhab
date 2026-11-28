"""Explicit oracle maintenance command. Never invoked by tests or runtime CI.

Inspect the resulting semantic and DSL hash diffs before accepting new output;
recording existing output alone does not establish that the behavior is correct.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.smoke.catalog import CATALOG, load_catalog, make_expectation, source_path
from tests.test_ets_catalog import generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accept-output-changes", action="store_true", required=True)
    parser.parse_args()
    grouped = {}
    with tempfile.TemporaryDirectory() as temporary:
        for index, case in enumerate(load_catalog()["valid"]):
            target = Path(temporary) / str(index)
            generate(source_path(case), target)
            grouped.setdefault(case["id"], {})[case["source"]] = make_expectation(target)
    for name, cases in grouped.items():
        (CATALOG / name / "expected.json").write_text(
            json.dumps(
                {"schema_version": 1, "cases": cases}, ensure_ascii=False, indent=2, sort_keys=True
            )
            + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
