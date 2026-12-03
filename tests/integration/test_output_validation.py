"""
Output Validation Tests - Golden File Comparison

These tests verify that the OpenHAB file generation produces consistent,
expected output by comparing generated files with reference "Golden Files".
"""

import difflib
import filecmp
import json
import os
import sys
from pathlib import Path

import pytest

# Add project root to sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
sys.path.append(PROJECT_ROOT)

import ets_to_openhab
import knxproject_to_openhab
from config import config

# Paths
TESTS_DIR = Path(__file__).parent.parent
GOLDEN_CASES = [
    ("Charne", TESTS_DIR / "Charne.knxproj.json"),
    ("UploadJson", TESTS_DIR / "upload.knxprojarchive.json"),
    ("Mini", TESTS_DIR / "fixtures" / "mini_project.json"),
]


def persistence_golden_path(case_name, expected_output_dir=None):
    """Return the case-specific persistence golden, or its shared fallback."""
    if expected_output_dir is None:
        expected_output_dir = TESTS_DIR / "fixtures" / "expected_output"
    case_golden = expected_output_dir / case_name / "influxdb.persist"
    if case_golden.exists():
        return case_golden
    return expected_output_dir / "common" / "influxdb.persist"


class TestOutputValidation:

    def setup_method(self):
        """Setup for each test - reset global state"""
        # Reset module-level variables
        ets_to_openhab.floors = []
        ets_to_openhab.all_addresses = []
        ets_to_openhab.used_addresses = []
        ets_to_openhab.equipments = {}
        ets_to_openhab.FENSTERKONTAKTE = []
        ets_to_openhab.export_to_influx = []

        # Set config defaults
        config["general"]["FloorNameAsItIs"] = False
        config["general"]["RoomNameAsItIs"] = False
        config["general"]["addMissingItems"] = True

        knxproject_to_openhab.FloorNameAsItIs = False
        knxproject_to_openhab.RoomNameAsItIs = False
        knxproject_to_openhab.ADD_MISSING_ITEMS = True

    def _generate_openhab_files(self, tmp_path, project_path: Path):
        """Helper to generate OpenHAB files from test project"""
        # Load test project
        with open(project_path, encoding="utf-8") as f:
            project = json.load(f)

        # Generate building structure and addresses
        building = knxproject_to_openhab.create_building(project)
        addresses = knxproject_to_openhab.get_addresses(project)
        house = knxproject_to_openhab.put_addresses_in_building(building, addresses, project)

        # Set module variables for ets_to_openhab
        ets_to_openhab.floors = house[0]["floors"]
        ets_to_openhab.all_addresses = addresses
        ets_to_openhab.GWIP = knxproject_to_openhab.get_gateway_ip(project)
        ets_to_openhab.B_HOMEKIT = knxproject_to_openhab.is_homekit_enabled(project)
        ets_to_openhab.B_ALEXA = knxproject_to_openhab.is_alexa_enabled(project)
        ets_to_openhab.PRJ_NAME = house[0]["name_long"]

        # Generate items, sitemap, things
        items, sitemap, things = ets_to_openhab.gen_building()

        # Temporarily override config paths to write to tmp_path
        original_paths = {
            "items_path": config["items_path"],
            "things_path": config["things_path"],
            "sitemaps_path": config["sitemaps_path"],
            "influx_path": config["influx_path"],
        }

        config["items_path"] = str(tmp_path / "knx.items")
        config["things_path"] = str(tmp_path / "knx.things")
        config["sitemaps_path"] = str(tmp_path / "knx.sitemap")
        config["influx_path"] = str(tmp_path / "influxdb.persist")

        # Export files
        ets_to_openhab.export_output(items, sitemap, things)

        # Restore original paths
        for key, value in original_paths.items():
            config[key] = value

        return tmp_path

    def _compare_files(self, generated_file, golden_file):
        """Compare two files and return diff if they differ"""
        if not golden_file.exists():
            pytest.fail(f"Golden file not found: {golden_file}")

        if not generated_file.exists():
            pytest.fail(f"Generated file not found: {generated_file}")

        # Git may check fixtures out with either EOL style. Adapt only the
        # reference to the generator's native text-file convention; never
        # normalize actual output, which would hide byte changes.
        generated_bytes = generated_file.read_bytes()
        golden_bytes = golden_file.read_bytes().replace(b"\r\n", b"\n")
        golden_bytes = golden_bytes.replace(b"\n", os.linesep.encode("ascii"))

        # Compare - fail on any diff to catch behavioral changes
        if generated_bytes != golden_bytes:
            generated_lines = generated_bytes.decode("utf-8").splitlines(keepends=True)
            golden_lines = golden_bytes.decode("utf-8").splitlines(keepends=True)
            diff = list(
                difflib.unified_diff(
                    golden_lines,
                    generated_lines,
                    fromfile=f"golden/{golden_file.name}",
                    tofile=f"generated/{generated_file.name}",
                    lineterm="",
                )
            )
            diff_text = "\n".join(diff[:200])
            pytest.fail(
                f"Generated output differs from golden for {golden_file.name} (showing first 200 lines):\n{diff_text}"
            )

    def test_comparison_rejects_missing_reference(self, tmp_path):
        generated = tmp_path / "generated"
        generated.write_bytes(b"output\n")
        with pytest.raises(pytest.fail.Exception, match="Golden file not found"):
            self._compare_files(generated, tmp_path / "missing")

    def test_comparison_rejects_changed_line_endings(self, tmp_path):
        generated = tmp_path / "generated"
        golden = tmp_path / "golden"
        golden.write_text("output\n", encoding="utf-8")
        wrong_newline = b"\n" if os.linesep == "\r\n" else b"\r\n"
        generated.write_bytes(b"output" + wrong_newline)
        with pytest.raises(pytest.fail.Exception, match="Generated output differs"):
            self._compare_files(generated, golden)

    @pytest.mark.parametrize("case_name, project_path", GOLDEN_CASES)
    def test_generate_items_file(self, tmp_path, case_name, project_path):
        """Test that generated items file matches golden file"""
        output_dir = self._generate_openhab_files(tmp_path, project_path)

        generated = output_dir / "knx.items"
        golden = TESTS_DIR / "fixtures" / "expected_output" / case_name / "knx.items"

        self._compare_files(generated, golden)

    @pytest.mark.parametrize("case_name, project_path", GOLDEN_CASES)
    def test_generate_things_file(self, tmp_path, case_name, project_path):
        """Test that generated things file matches golden file"""
        output_dir = self._generate_openhab_files(tmp_path, project_path)

        generated = output_dir / "knx.things"
        golden = TESTS_DIR / "fixtures" / "expected_output" / case_name / "knx.things"

        self._compare_files(generated, golden)

    @pytest.mark.parametrize("case_name, project_path", GOLDEN_CASES)
    def test_generate_sitemap_file(self, tmp_path, case_name, project_path):
        """Test that generated sitemap file matches golden file"""
        output_dir = self._generate_openhab_files(tmp_path, project_path)

        generated = output_dir / "knx.sitemap"
        golden = TESTS_DIR / "fixtures" / "expected_output" / case_name / "knx.sitemap"

        self._compare_files(generated, golden)

    @pytest.mark.parametrize("case_name, project_path", GOLDEN_CASES)
    def test_generate_persistence_file(self, tmp_path, case_name, project_path):
        """Test that generated persistence file matches golden file"""
        output_dir = self._generate_openhab_files(tmp_path, project_path)

        generated = output_dir / "influxdb.persist"
        golden = persistence_golden_path(case_name)
        assert golden.is_file(), f"Persistence golden file not found: {golden}"
        self._compare_files(generated, golden)

    def test_persistence_golden_prefers_case_override(self, tmp_path):
        """A project-specific golden takes precedence over the shared default."""
        expected_output_dir = tmp_path / "expected_output"
        case_golden = expected_output_dir / "Charne" / "influxdb.persist"
        shared_golden = expected_output_dir / "common" / "influxdb.persist"
        case_golden.parent.mkdir(parents=True)
        shared_golden.parent.mkdir(parents=True)
        case_golden.write_text("case-specific\n", encoding="utf-8")
        shared_golden.write_text("shared\n", encoding="utf-8")

        assert persistence_golden_path("Charne", expected_output_dir) == case_golden

        case_golden.unlink()
        assert persistence_golden_path("Charne", expected_output_dir) == shared_golden

    @pytest.mark.parametrize("case_name, project_path", GOLDEN_CASES)
    def test_all_files_generated(self, tmp_path, case_name, project_path):
        """Test that all expected files are generated"""
        output_dir = self._generate_openhab_files(tmp_path, project_path)

        expected_files = ["knx.items", "knx.things", "knx.sitemap", "influxdb.persist"]

        for filename in expected_files:
            file_path = output_dir / filename
            assert file_path.exists(), f"Expected file not generated: {filename}"
            assert file_path.stat().st_size > 0, f"Generated file is empty: {filename}"


if __name__ == "__main__":
    sys.exit(pytest.main(["-v", __file__]))
