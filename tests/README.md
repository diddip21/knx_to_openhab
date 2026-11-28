# Testing Guide for knx_to_openhab

This repository contains automated tests to ensure the application works reliably across platforms (especially Raspberry Pi with DietPi).

The [public synthetic ETS catalog](fixtures/openhab_e2e/README.md) documents the
T01–T09 fixtures, fixed runtime manifests, negative cases, rebuild commands and
the real Debian/openHAB 5.2 upload/deploy/REST/log workflow for issue #93.

## Test Structure

```
tests/
├── conftest.py              # Shared pytest fixtures
├── integration/             # Integration tests
│   ├── test_output_validation.py  # Golden file comparison
│   ├── test_business_logic.py     # Log/warning verification
│   ├── test_file_import.py        # JSON and .knxproj import
│   └── test_installer.py          # Installer script validation
├── ui/                      # UI tests with Playwright
│   ├── test_web_interface.py
│   ├── test_upload_flow.py
│   ├── test_job_actions.py
│   └── ...
├── fixtures/                # Test data
│   ├── Charne.knxproj       # KNX binary project file
│   ├── mini_project.json    # Minimal test project
│   └── expected_output/     # Golden files
│       ├── common/          # Shared outputs
│       ├── Charne/
│       ├── Mini/
│       └── UploadJson/
├── test_address_selection.py
├── test_auto_place_unknowns.py
├── test_core_functionality.py
├── test_ets_helpers.py
├── test_full_generation.py
├── test_output_config.py
├── test_things_completeness.py
├── test_web_ui_job_endpoints.py
└── README.md               # This file
```

## Prerequisites

### Base Installation
```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### For UI Tests
```bash
python -m playwright install chromium
```

## Running Tests

### Core Tests (default)
```bash
pytest -q
```

The default configuration skips the Playwright UI suite. To run the UI tests,
install Chromium and use the command below.

### Root-Level Tests
```bash
pytest -q --ignore=tests/ui --ignore=tests/integration
```

The `unit` and `integration` markers are declared in `pytest.ini` but no current tests use them (`rg -l '@pytest.mark.unit|@pytest.mark.integration' tests` returned no files). Select directories instead.

### Integration Tests Only
```bash
pytest tests/integration -v
```

### UI Tests
```bash
python -m playwright install chromium
pytest tests/ui/ -v -m ui
```

The UI fixture starts an isolated Flask subprocess on port 8085 by default. Keep
that port free or set `UI_BASE_URL`. Authenticated screenshot tests use a
temporary port; no production or development server needs to be running.

### Tests with Coverage
```bash
pytest --cov=. --cov-report=html
# Open htmlcov/index.html in browser
```

### Specific Tests
```bash
# Filter by name
pytest -k "test_login"

# By marker
pytest -m unit
pytest -m integration
pytest tests/ui/ -m ui
```

## CI/CD Pipeline

Tests run automatically on every push via GitHub Actions:

- **Lint:** Black + isort + flake8 + mypy
- **Core Tests:** Python 3.11 + 3.12 + 3.13 matrix on ubuntu-latest
- **UI Tests:** Playwright with Chromium (depends on core tests passing)

Status: [GitHub Actions](https://github.com/diddip21/knx_to_openhab/actions/workflows/ci.yml)

## Golden File Testing

Golden files are reference outputs for regression testing. Located in `tests/fixtures/expected_output/` with three projects: Charne, Mini, UploadJson. Identical persistence output is stored once in `common/influxdb.persist`; a project keeps its own file only when its output differs from that shared reference.

### Regenerate Golden Files
```bash
python scripts/regenerate_golden.py
```

### How It Works
1. Each test loads a JSON project fixture
2. Runs the full generation pipeline
3. Compares output line-by-line against golden files using `difflib.unified_diff`
4. Fails on ANY difference

## Writing New Tests

### Unit Test Example
```python
# tests/test_example.py
import pytest

def test_example_function():
    """Test description."""
    result = your_function()
    assert result == expected_value
```

### Integration Test with Golden Files
```python
# tests/integration/test_output_validation.py
import pytest

GOLDEN_CASES = [
    ("Charne", "tests/Charne.knxproj.json", False),
    ("Mini", "tests/fixtures/mini_project.json", False),
]

@pytest.mark.parametrize("name,path,password", GOLDEN_CASES)
def test_output_matches_golden(name, path, password, temp_output_dir):
    # ... generate and compare
```

### UI Test Example
```python
# tests/ui/test_example.py
import pytest
from playwright.sync_api import Page

@pytest.mark.ui
def test_page_loads(page: Page):
    """Test that page loads correctly."""
    page.goto("http://localhost:8085")
    assert "KNX" in page.title()
```

## ARM Testing (Raspberry Pi Simulation)

### With Docker
```bash
docker buildx build --platform linux/arm64 -f Dockerfile.test -t knx-test:arm64 .
docker run --platform linux/arm64 knx-test:arm64
```

### On Real Raspberry Pi
```bash
ssh pi@raspberrypi.local
git clone https://github.com/diddip21/knx_to_openhab.git
cd knx_to_openhab
pip install -r requirements-dev.txt
pytest -q -m "not ui" --ignore=tests/ui
```

## Troubleshooting

### Tests Can't Find Modules
```bash
# Ensure pytest.ini exists or set PYTHONPATH
export PYTHONPATH=.
pytest
```

### UI Tests Failing
```bash
# Check if server is running
curl http://localhost:8085

# Reinstall Playwright browser
playwright install --force chromium
```

### ARM Tests Not Working
```bash
# Install QEMU (Linux)
sudo apt-get install qemu-user-static

# Set up Docker Buildx
docker buildx create --use
```

## Best Practices

1. **Isolation**: Each test should be independent
2. **Use Fixtures**: Use `conftest.py` for shared setup logic
3. **Markers**: Use `@pytest.mark.ui`, `@pytest.mark.slow` etc.
4. **Docstrings**: Write descriptions for every test
5. **Coverage**: Aim for at least 80%

## Support

If you encounter issues:
1. Check [GitHub Actions Logs](https://github.com/diddip21/knx_to_openhab/actions)
2. Open an issue with test logs
3. Local debug output: `pytest -vv --tb=long`
