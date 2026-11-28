"""Browser regression tests for the HomeKit settings in their own tab."""

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

KEY_EXTENTS = "homekit_rollershutter_sendUpDownForExtents"
KEY_STOP = "homekit_rollershutter_stop"
KEY_STOP_SAME_DIRECTION = "homekit_rollershutter_stopSameDirection"


def _open_homekit_settings(page: Page, base_url: str) -> None:
    page.goto(base_url)
    if page.locator("input[name='username']").count() > 0:
        username = os.getenv("UI_AUTH_USER")
        password = os.getenv("UI_AUTH_PASSWORD")
        if not username or not password:
            pytest.skip("Set UI_AUTH_USER and UI_AUTH_PASSWORD to test authenticated UI")
        page.fill("input[name='username']", username)
        page.fill("input[name='password']", password)
        page.click("button[type='submit']")
        expect(page.locator("#upload-section")).to_be_visible(timeout=10000)

    page.get_by_role("combobox", name="Sprache / Language").select_option("en")
    # The initial configuration load is scheduled shortly after page startup.
    # Wait for it before editing so it cannot overwrite the first save result.
    expect(page.locator("#configStatus")).to_contain_text("Configuration loaded", timeout=10000)
    settings_section = page.locator("#settings-section")
    expect(settings_section).to_be_visible()
    settings_content = page.locator("#settings-content")
    if not settings_content.is_visible():
        settings_section.locator(".card-header").click()
    expect(settings_content).to_be_visible()
    page.get_by_role("button", name="HomeKit", exact=True).click()
    expect(page.locator("#conf-homekit-extents")).to_be_visible(timeout=10000)


def _save_and_reload(page: Page) -> None:
    page.get_by_role("button", name="Save Config").click()
    expect(page.locator("#configStatus")).to_contain_text("Configuration saved")
    page.get_by_role("button", name="Reload Config").click()
    expect(page.locator("#configStatus")).to_contain_text("Configuration loaded")


def _saved_general(ui_server_environment) -> dict:
    config = json.loads(ui_server_environment["generator_config_file"].read_text(encoding="utf-8"))
    return config["general"]


def _maybe_capture_screenshot(page: Page, filename="homekit-settings.png") -> None:
    if os.getenv("SAVE_UI_SCREENSHOTS") == "1":
        project_root = Path(__file__).resolve().parents[2]
        screenshot_dir = project_root / "docs" / "screenshots"
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        screenshot = page.locator("#settings-section").screenshot(
            path=str(screenshot_dir / filename)
        )
        report_dir = project_root / "test-results" / "screenshots"
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / filename).write_bytes(screenshot)


@pytest.mark.ui
def test_homekit_defaults_and_optional_stops_round_trip(
    page: Page, flask_server, ui_server_environment
):
    _open_homekit_settings(page, flask_server)

    expect(page.locator('input[name="conf-homekit-mode"][value="ets"]')).to_be_checked()
    expect(page.locator("#conf-homekit-extents")).to_be_checked()
    expect(page.locator("#conf-homekit-stop")).not_to_be_checked()
    expect(page.locator("#conf-homekit-stop-same")).not_to_be_checked()
    expect(page.locator("#conf-homekit-bridges")).to_have_value("1")

    page.locator("#conf-homekit-extents").uncheck()
    page.locator("#conf-homekit-stop").check()
    page.locator("#conf-homekit-stop-same").check()
    page.locator("#conf-homekit-bridges").fill("2")
    _save_and_reload(page)

    expect(page.locator('input[name="conf-homekit-mode"][value="ets"]')).to_be_checked()
    expect(page.locator("#conf-homekit-extents")).not_to_be_checked()
    expect(page.locator("#conf-homekit-stop")).to_be_checked()
    expect(page.locator("#conf-homekit-stop-same")).to_be_checked()

    general = _saved_general(ui_server_environment)
    assert general[KEY_EXTENTS] is False
    assert general[KEY_STOP] is True
    assert general[KEY_STOP_SAME_DIRECTION] is True
    assert general["homekit_bridge_count"] == 2
    expect(page.locator("#conf-homekit-bridges")).to_have_value("2")
    assert general["central_function_keyword"] == "zentral"
    _maybe_capture_screenshot(page)


@pytest.mark.ui
@pytest.mark.parametrize("invalid", ["0", "-1", "1.5", ""])
def test_invalid_bridge_count_is_not_saved(
    page: Page, flask_server, ui_server_environment, invalid
):
    _open_homekit_settings(page, flask_server)
    before = ui_server_environment["generator_config_file"].read_bytes()
    page.locator("#conf-homekit-bridges").fill(invalid)
    page.get_by_role("button", name="Save Config").click()
    expect(page.locator("#configStatus")).to_contain_text("positive whole number")
    assert ui_server_environment["generator_config_file"].read_bytes() == before


@pytest.mark.ui
def test_config_api_rejects_invalid_bridge_counts_without_writing(
    page: Page, flask_server, ui_server_environment
):
    _open_homekit_settings(page, flask_server)
    config_path = ui_server_environment["generator_config_file"]
    before = config_path.read_bytes()
    invalid_values: tuple[object, ...] = (0, -1, True, "2", 1.5, None, [], {})
    for invalid in invalid_values:
        config = json.loads(before)
        config["general"]["homekit_bridge_count"] = invalid
        response = page.request.post(f"{flask_server}/api/config", data=config)
        assert response.status == 400
        assert "homekit_bridge_count" in response.json()["error"]
        assert config_path.read_bytes() == before


@pytest.mark.ui
def test_homekit_mode_override_round_trip(page: Page, flask_server, ui_server_environment):
    _open_homekit_settings(page, flask_server)

    page.locator('input[name="conf-homekit-mode"][value="disabled"]').check()
    _save_and_reload(page)
    expect(page.locator('input[name="conf-homekit-mode"][value="disabled"]')).to_be_checked()
    assert _saved_general(ui_server_environment)["homekit_enabled"] is False

    page.locator('input[name="conf-homekit-mode"][value="enabled"]').check()
    _save_and_reload(page)
    expect(page.locator('input[name="conf-homekit-mode"][value="enabled"]')).to_be_checked()
    assert _saved_general(ui_server_environment)["homekit_enabled"] is True

    page.locator('input[name="conf-homekit-mode"][value="ets"]').check()
    _save_and_reload(page)
    expect(page.locator('input[name="conf-homekit-mode"][value="ets"]')).to_be_checked()
    general = _saved_general(ui_server_environment)
    assert "homekit_enabled" not in general
    assert general["central_function_keyword"] == "zentral"


@pytest.mark.ui
def test_bridge_setup_checks_openhab_then_saves_siblings(
    page: Page, flask_server, ui_server_environment
):
    """Emulate the restricted local helper; keep actual Flask config writes."""
    calls = []

    def bridges(route):
        request = route.request
        calls.append((request.method, request.post_data_json if request.method == "POST" else None))
        route.fulfill(
            json={
                "requested_count": 2,
                "configured_count": 2,
                "previous_count": 1,
                "changed": request.method == "POST",
                "first_port": 9123,
                "last_port": 9124,
                "runtime_status": "not_checked",
            }
        )

    page.route("**/api/homekit/bridges", bridges)
    _open_homekit_settings(page, flask_server)
    page.locator("#conf-homekit-bridges").fill("2")
    page.locator("#conf-homekit-extents").uncheck()
    page.locator("#conf-homekit-stop").check()
    page.locator("#conf-homekit-stop-same").check()
    page.locator("#homekit-bridge-status").click()
    expect(page.locator("#homekit-bridge-message")).to_contain_text(
        "2 bridges planned in local files"
    )
    page.locator("#homekit-bridge-setup").click()
    expect(page.locator("#homekit-bridge-message")).to_contain_text("generator setting saved")
    assert calls == [("GET", None), ("POST", {"count": 2})]
    general = _saved_general(ui_server_environment)
    assert general["homekit_bridge_count"] == 2
    assert general[KEY_EXTENTS] is False and general[KEY_STOP] is True
    assert general[KEY_STOP_SAME_DIRECTION] is True
    assert general["central_function_keyword"] == "zentral"
    expect(page.locator("#homekit-bridge-message")).to_contain_text("Pair additional bridges")
    _maybe_capture_screenshot(page, "homekit-bridge-setup.png")


@pytest.mark.ui
@pytest.mark.parametrize("code", ["setup_required", "conflict", "unavailable", "busy"])
def test_bridge_setup_failure_does_not_save_generator_settings(
    page: Page, flask_server, ui_server_environment, code
):
    _open_homekit_settings(page, flask_server)
    before = ui_server_environment["generator_config_file"].read_bytes()
    page.route(
        "**/api/homekit/bridges", lambda route: route.fulfill(status=503, json={"code": code})
    )
    page.locator("#conf-homekit-bridges").fill("2")
    page.locator("#homekit-bridge-setup").click()
    expect(page.locator("#homekit-bridge-message")).to_have_class("status-message error")
    expect(page.locator("#homekit-bridge-setup")).to_be_enabled()
    assert ui_server_environment["generator_config_file"].read_bytes() == before


@pytest.mark.ui
def test_setup_reports_partial_success_if_generator_save_fails(page: Page, flask_server):
    _open_homekit_settings(page, flask_server)
    page.route(
        "**/api/homekit/bridges",
        lambda route: route.fulfill(
            json={
                "configured_count": 2,
                "first_port": 9123,
                "last_port": 9124,
                "runtime_status": "not_checked",
            }
        ),
    )
    page.route(
        "**/api/config",
        lambda route: (
            route.fulfill(status=500, json={"error": "test save failure"})
            if route.request.method == "POST"
            else route.continue_()
        ),
    )
    page.locator("#conf-homekit-bridges").fill("2")
    page.locator("#homekit-bridge-setup").click()
    expect(page.locator("#homekit-bridge-message")).to_contain_text(
        "generator setting could not be saved"
    )
    expect(page.locator("#homekit-bridge-message")).to_contain_text(
        "bridge file configuration is retained"
    )


@pytest.mark.ui
def test_setup_rejects_invalid_input_before_contacting_openhab(page: Page, flask_server):
    _open_homekit_settings(page, flask_server)
    calls = []
    page.route("**/api/homekit/bridges", lambda route: calls.append(route.request.method))
    page.locator("#conf-homekit-bridges").fill("0")
    page.locator("#homekit-bridge-setup").click()
    expect(page.locator("#homekit-bridge-message")).to_contain_text("positive whole number")
    assert calls == []
