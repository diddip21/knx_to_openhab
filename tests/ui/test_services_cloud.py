"""UI tests for services section and cloud info card."""

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect


def _setup_services_routes(
    page: Page,
    cloud_info=None,
    *,
    update_available=False,
    update_requests=None,
    action_requests=None,
    service_states=None,
):
    cloud_info = cloud_info or {
        "uuid": "abc-123-def-456",
        "secret": "super-secret-value",
        "uuid_path": "/var/lib/openhab/uuid",
        "secret_path": "/var/lib/openhab/openhabcloud/secret",
    }
    restart_requests = []
    update_requests = update_requests if update_requests is not None else []
    states = (
        service_states
        if service_states is not None
        else {
            "openhab.service": ("active", "enabled"),
            "evcc.service": ("inactive", "disabled"),
        }
    )

    def _fulfill(route, data, status=200):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(data))

    def handler(route, request):
        url = request.url
        method = request.method

        if url.endswith("/api/jobs"):
            return _fulfill(route, [])
        if url.endswith("/api/service/updates/status"):
            return _fulfill(route, {"action": None, "state": "idle", "message": ""})
        if re.search(r"/api/service/(openhab|evcc)/version$", url):
            return _fulfill(
                route,
                {
                    "installed": "5.0.0-1",
                    "candidate": "5.1.0-1" if update_available else "5.0.0-1",
                    "supported": True,
                    "update_available": update_available,
                    "message": "APT candidate from local package lists.",
                },
            )
        if re.search(r"/api/service/(openhab|evcc)\.service/status$", url):
            service = re.search(r"/api/service/([^/]+)/status$", url).group(1)
            status, autostart = states[service]
            active = status == "active"
            return _fulfill(
                route,
                {
                    "active": active,
                    "status": status,
                    "unit_file_state": autostart,
                    "uptime_str": "Mon 2026-10-26 10:00:00 UTC" if active else None,
                    "last_run_str": None,
                },
            )
        if match := re.search(r"/api/service/(openhab|evcc)\.service/actions/(\w+)$", url):
            service = f"{match.group(1)}.service"
            action = match.group(2)
            if action_requests is not None:
                action_requests.append((service, action))
            status, autostart = states[service]
            if action in ("start", "stop"):
                status = "active" if action == "start" else "inactive"
            else:
                autostart = "enabled" if action == "enable" else "disabled"
            states[service] = status, autostart
            return _fulfill(route, {"ok": True})
        if url.endswith("/api/service/restart") and method == "POST":
            restart_requests.append(json.loads(request.post_data or "{}"))
            return _fulfill(route, {"ok": True, "output": "Service restarted"})
        if re.search(r"/api/service/updates/(openhab|evcc)$", url) and method == "POST":
            update_requests.append({"url": url, "body": json.loads(request.post_data or "{}")})
            return _fulfill(
                route,
                {"action": url.rsplit("/", 1)[-1], "state": "running", "message": "Starting APT…"},
                status=202,
            )
        if url.endswith("/api/openhab/cloud-info"):
            return _fulfill(route, cloud_info)
        if url.endswith("/api/version/check"):
            return _fulfill(route, {"update_available": False})
        if url.endswith("/api/version"):
            return _fulfill(route, {"commit_short": "abc123"})
        if url.endswith("/api/config"):
            return _fulfill(route, {})
        if url.endswith("/api/status"):
            return _fulfill(route, {"status": "ok"})

        return _fulfill(route, {"error": f"unmocked {url}"}, status=404)

    page.route("**/api/**", handler)
    return restart_requests


@pytest.mark.ui
class TestServicesSection:
    def test_editor_install_controls_and_combined_logs(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        requests = []
        status = {
            "editor": True,
            "installed": False,
            "status": "not-found",
            "active": False,
            "can_stop": False,
            "unit_file_state": None,
            "install_available": True,
            "install_failed": False,
            "journal_available": False,
            "manage_available": True,
            "can_manage": True,
            "panel_enabled": False,
            "dietpi": True,
        }

        def action(route):
            operation = route.request.url.rsplit("/", 1)[-1]
            requests.append(operation)
            if operation == "install":
                status["status"] = "installing"
            elif operation in {"start", "restart", "stop"}:
                running = operation != "stop"
                status.update(
                    status="active" if running else "inactive", active=running, can_stop=running
                )
            elif operation in {"enable", "disable"}:
                status["unit_file_state"] = "enabled" if operation == "enable" else "disabled"
            route.fulfill(status=202 if operation == "install" else 200, json={"ok": True})

        page.route(
            "**/api/service/knxoh-editor.service/status", lambda route: route.fulfill(json=status)
        )
        page.route("**/api/service/knxoh-editor.service/actions/*", action)
        page.route(
            "**/api/service/knxoh-editor.service/journal",
            lambda route: route.fulfill(
                json={
                    "text": "systemd[1]: Started KNX Editor.\nsystemd[1]: Started KNX Editor gateway.",
                    "truncated": False,
                }
            ),
        )
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(base_url)
        card = page.locator('[data-service-name="knxoh-editor.service"]')
        install = card.get_by_role("button", name="Editor installieren")
        expect(install).to_be_enabled()
        screenshot_dir = Path("test-results")
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        card.screenshot(path=str(screenshot_dir / "issue-166-editor-install.png"))
        install.click()
        expect(card.locator(".service-status")).to_have_text("Editor wird installiert …")
        expect(install).to_be_disabled()
        status.update(
            installed=True,
            status="inactive",
            unit_file_state="disabled",
            install_available=False,
            journal_available=True,
        )
        expect(install).to_have_count(0)
        expect(card).to_contain_text("HTTPS-Proxy")
        card.get_by_role("button", name="Starten", exact=True).click()
        expect(card.locator(".service-status")).to_have_text("Aktiv")
        expect(card.locator(".service-autostart")).to_have_text("Autostart: Deaktiviert")
        card.get_by_role("button", name="Autostart aktivieren").click()
        expect(card.locator(".service-autostart")).to_have_text("Autostart: Aktiviert")
        card.screenshot(path=str(screenshot_dir / "issue-166-editor-service.png"))
        status["panel_enabled"] = True
        proxy = {"state": "editor_unavailable"}
        page.route(
            "**/knx-editor/status",
            lambda route: route.fulfill(
                status=200 if proxy["state"] == "ready" else 503, json=proxy
            ),
        )
        card.get_by_role("button", name="Neu starten").click()
        expect(card.locator(".service-action-result")).to_contain_text("abgeschlossen")
        expect(card).to_contain_text("Der Editor ist gestoppt oder startet noch.")
        proxy["state"] = "ready"
        expect(card).not_to_contain_text("Der Editor ist gestoppt oder startet noch.")
        expect(card.get_by_role("link", name="Editor öffnen")).to_be_visible()
        card.get_by_role("button", name="Stoppen").click()
        expect(card.locator(".service-status")).to_have_text("Inaktiv")
        expect(card.locator(".service-autostart")).to_have_text("Autostart: Aktiviert")
        card.get_by_role("button", name="Autostart deaktivieren").click()
        expect(card.locator(".service-autostart")).to_have_text("Autostart: Deaktiviert")
        card.get_by_role("button", name="Dienstlogs").click()
        journal = page.get_by_role("dialog", name="Dienstlogs für KNX Editor")
        expect(journal.locator("pre")).to_contain_text("Started KNX Editor gateway")
        journal.screenshot(path=str(screenshot_dir / "issue-166-editor-service-logs.png"))
        assert requests == ["install", "start", "enable", "restart", "stop", "disable"]

    def test_services_list_renders(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        services = page.locator("#servicesList .service-item")
        expect(services).to_have_count(2, timeout=10000)

    def test_runtime_and_autostart_controls_are_independent(
        self, page: Page, base_url, flask_server
    ):
        requests: list[tuple[str, str]] = []
        _setup_services_routes(page, action_requests=requests)
        page.goto(base_url)
        openhab = page.locator('[data-service-name="openhab.service"]')
        evcc = page.locator('[data-service-name="evcc.service"]')
        start = evcc.get_by_role("button", name="Starten", exact=True)
        expect(start).to_be_enabled()
        start.click()
        assert requests == []
        page.on("dialog", lambda dialog: dialog.accept())

        start.click()
        expect(evcc.locator(".service-status")).to_have_text("Aktiv")
        expect(evcc.locator(".service-autostart")).to_have_text("Autostart: Deaktiviert")
        evcc.get_by_role("button", name="Autostart aktivieren").click()
        expect(evcc.locator(".service-autostart")).to_have_text("Autostart: Aktiviert")
        expect(evcc.locator(".service-status")).to_have_text("Aktiv")

        openhab.get_by_role("button", name="Stoppen").click()
        expect(openhab.locator(".service-status")).to_have_text("Inaktiv")
        expect(openhab.locator(".service-autostart")).to_have_text("Autostart: Aktiviert")
        openhab.get_by_role("button", name="Autostart deaktivieren").click()
        expect(openhab.locator(".service-autostart")).to_have_text("Autostart: Deaktiviert")
        expect(openhab.locator(".service-status")).to_have_text("Inaktiv")
        expect(evcc.locator(".service-status")).to_have_text("Aktiv")
        assert requests == [
            ("evcc.service", "start"),
            ("evcc.service", "enable"),
            ("openhab.service", "stop"),
            ("openhab.service", "disable"),
        ]

    def test_journal_displays_stopped_service_text_empty_output_and_error(
        self, page: Page, base_url, flask_server
    ):
        _setup_services_routes(page)
        text = 'evcc stopped\n<img src=x onerror="window.journalRanAsHtml = true">'
        responses = iter(
            [
                (200, {"text": text, "truncated": False}),
                (200, {"text": "", "truncated": False}),
                (
                    403,
                    {
                        "error": "Service permissions are missing. Run sudo bash installer/migrate_sudoers.sh."
                    },
                ),
            ]
        )

        def journal(route):
            status, data = next(responses)
            route.fulfill(status=status, json=data)

        page.route("**/api/service/evcc.service/journal", journal)
        page.goto(base_url)
        evcc = page.locator('[data-service-name="evcc.service"]')
        expect(evcc.locator(".service-status")).to_have_text("Inaktiv")
        evcc.get_by_role("button", name="Dienstlogs").click()
        dialog = page.get_by_role("dialog", name="Dienstlogs für evcc.service")
        expect(dialog).to_be_visible()
        expect(dialog.locator("pre")).to_have_text(text)
        expect(dialog.locator("img")).to_have_count(0)
        refresh = dialog.get_by_role("button", name="Logs neu laden")
        refresh.click()
        expect(dialog.get_by_role("status")).to_contain_text("keine Einträge")
        refresh.click()
        expect(dialog.get_by_role("status")).to_contain_text("installer/migrate_sudoers.sh")
        expect(dialog.locator("pre")).to_be_hidden()

    def test_missing_service_disables_controls(self, page: Page, base_url, flask_server):
        _setup_services_routes(
            page,
            service_states={
                "openhab.service": ("active", "enabled"),
                "evcc.service": ("not-found", None),
            },
        )
        page.goto(base_url)
        evcc = page.locator('[data-service-name="evcc.service"]')
        expect(evcc.locator(".service-status")).to_have_text("Dienst nicht gefunden")
        expect(evcc.get_by_role("button", name="Starten", exact=True)).to_be_disabled()
        expect(evcc.get_by_role("button", name="Neu starten")).to_be_disabled()
        expect(evcc.get_by_role("button", name="Dienstlogs")).to_be_disabled()

    def test_package_update_shows_progress_without_waiting_for_service_refresh(
        self, page: Page, base_url, flask_server
    ):
        update_requests: list[dict[str, object]] = []
        page.on("dialog", lambda dialog: dialog.accept())
        _setup_services_routes(
            page,
            cloud_info={
                "uuid": "demo-uuid-0001",
                "secret": "demo-only-not-valid",
                "uuid_path": "/var/lib/openhab/uuid",
                "secret_path": "/var/lib/openhab/openhabcloud/secret",
            },
            update_available=True,
            update_requests=update_requests,
        )
        page.goto(base_url)
        update_button = page.locator("#servicesList .upgrade-btn").first
        expect(update_button).to_be_enabled(timeout=10000)

        page.evaluate("""() => {
          window.serviceRefreshBlocked = false
          window.refreshServices = async () => {
            window.serviceRefreshBlocked = true
            await new Promise(resolve => { window.releaseServiceRefresh = resolve })
          }
        }""")
        with page.expect_response(
            lambda response: "/api/service/updates/openhab" in response.url
            and response.request.method == "POST"
        ):
            update_button.click()

        expect(update_button).to_be_disabled()
        expect(page.locator("#refreshPackagesBtn")).to_be_disabled()
        expect(page.locator("#packageOperationStatus")).to_contain_text("APT wird gestartet")
        assert update_requests == [
            {"url": f"{base_url}/api/service/updates/openhab", "body": {"version": "5.1.0-1"}}
        ]
        assert not page.evaluate("window.serviceRefreshBlocked")
        Path("test-results").mkdir(parents=True, exist_ok=True)
        page.locator("#service-section").screenshot(
            path="test-results/issue-67-update-in-progress.png"
        )

    def test_concurrent_service_refreshes_do_not_duplicate_entries(
        self, page: Page, base_url, flask_server
    ):
        _setup_services_routes(page)
        page.goto(base_url)
        expect(page.locator("#servicesList .service-item")).to_have_count(2, timeout=10000)
        expect(page.locator("#servicesList #cloud-info-card")).to_have_count(1, timeout=10000)

        page.evaluate("Promise.all([refreshServices(), refreshServices()])")

        expect(page.locator("#servicesList .service-item")).to_have_count(2, timeout=10000)
        expect(page.locator("#servicesList #cloud-info-card")).to_have_count(1, timeout=10000)

    def test_services_after_package_refresh_screenshot(self, page: Page, base_url, flask_server):
        _setup_services_routes(
            page,
            cloud_info={
                "uuid": "demo-uuid-0001",
                "secret": "demo-only-not-valid",
                "uuid_path": "/var/lib/openhab/uuid",
                "secret_path": "/var/lib/openhab/openhabcloud/secret",
            },
        )
        page.goto(base_url)
        expect(page.locator("#servicesList .service-item")).to_have_count(2, timeout=10000)
        expect(page.locator("#servicesList #cloud-info-card")).to_have_count(1, timeout=10000)

        page.evaluate("refreshServices()")

        expect(page.locator("#servicesList .service-item")).to_have_count(2, timeout=10000)
        expect(page.locator("#servicesList #cloud-info-card")).to_have_count(1, timeout=10000)
        screenshot_dir = Path("test-results")
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        page.locator("#service-section").screenshot(
            path=str(screenshot_dir / "services-after-package-refresh.png")
        )
        page.locator("#service-section").screenshot(
            path=str(screenshot_dir / "issue-159-service-controls.png"),
            style="#cloud-info-card { display: none !important; }",
        )
        page.route(
            "**/api/service/evcc.service/journal",
            lambda route: route.fulfill(
                json={
                    "text": "\n".join(
                        (
                            "2026-12-08T17:10:43+0100 demo-host systemd[1]: Started evcc.service - evcc.",
                            "2026-12-08T17:10:44+0100 demo-host evcc[912]: [main] INFO evcc started",
                            "2026-12-08T18:42:11+0100 demo-host systemd[1]: Stopping evcc.service - evcc...",
                            "2026-12-08T18:42:12+0100 demo-host systemd[1]: evcc.service: Deactivated successfully.",
                            "2026-12-08T18:42:12+0100 demo-host systemd[1]: Stopped evcc.service - evcc.",
                        )
                    ),
                    "truncated": False,
                }
            ),
        )
        page.locator('[data-service-name="evcc.service"]').get_by_role(
            "button", name="Dienstlogs"
        ).click()
        journal = page.get_by_role("dialog", name="Dienstlogs für evcc.service")
        expect(journal.locator("pre")).to_contain_text("Deactivated successfully")
        journal.screenshot(path=str(screenshot_dir / "issue-159-service-journal.png"))

    def test_service_shows_status(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        expect(page.locator("#servicesList")).to_contain_text("openhab.service")
        expect(page.locator("#servicesList")).to_contain_text("evcc.service")

    def test_service_labels_switch_language_without_translating_package_data(
        self, page: Page, base_url, flask_server
    ):
        _setup_services_routes(page)
        page.goto(base_url)
        expect(page.locator("#servicesList .service-item")).to_have_count(2, timeout=10000)

        openhab = page.locator("#servicesList .service-item").first
        expect(openhab).to_contain_text("Aktiv")
        expect(openhab).to_contain_text("Installiert:")
        expect(openhab).to_contain_text("APT-Kandidat:")
        expect(openhab.locator(".restart-btn")).to_have_text("Neu starten")
        expect(openhab.locator(".upgrade-btn")).to_have_text("Kein Update")

        page.get_by_role("combobox", name="Sprache / Language").select_option("en")
        openhab = page.locator("#servicesList .service-item").first
        expect(openhab).to_contain_text("Active")
        expect(openhab).to_contain_text("Installed:")
        expect(openhab).to_contain_text("APT candidate:")
        expect(openhab).to_contain_text("5.0.0-1")
        expect(openhab.locator(".restart-btn")).to_have_text("Restart")
        expect(openhab.locator(".upgrade-btn")).to_have_text("No update")
        expect(openhab).to_contain_text("openhab.service")

    def test_cloud_info_card_survives_a_failed_locale_refresh(
        self, page: Page, base_url, flask_server
    ):
        _setup_services_routes(page)
        fail_cloud_info = False

        def cloud_info_route(route):
            if fail_cloud_info:
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps({"error": "Temporary cloud info failure"}),
                )
                return
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "uuid": "abc-123-def-456",
                        "secret": "super-secret-value",
                        "uuid_path": "/var/lib/openhab/uuid",
                        "secret_path": "/var/lib/openhab/openhabcloud/secret",
                    }
                ),
            )

        page.route("**/api/openhab/cloud-info", cloud_info_route)
        page.goto(base_url)

        cloud_card = page.locator("#servicesList #cloud-info-card")
        expect(cloud_card).to_contain_text("abc-123-def-456", timeout=10000)
        expect(cloud_card.locator("#cloud-secret-val")).to_be_visible()
        fail_cloud_info = True

        with page.expect_response(
            lambda response: response.url.endswith("/api/openhab/cloud-info")
            and response.status == 503
        ):
            page.get_by_role("combobox", name="Sprache / Language").select_option("en")

        expect(cloud_card).to_be_visible()
        expect(cloud_card).to_contain_text("abc-123-def-456")
        expect(cloud_card.locator("#cloud-secret-val")).to_be_visible()

    def test_superseded_cloud_info_response_recovers_card_after_refresh_failure(
        self, page: Page, base_url, flask_server
    ):
        _setup_services_routes(page)
        page.add_init_script("window.setInterval = () => 0")
        page.add_init_script("""(() => {
          window.pendingCloudInfoResponses = []
          const originalFetch = window.fetch.bind(window)
          window.fetch = (resource, options) => {
            if (String(resource).endsWith('/api/openhab/cloud-info')) {
              return new Promise(resolve => window.pendingCloudInfoResponses.push(resolve))
            }
            return originalFetch(resource, options)
          }
          document.addEventListener('DOMContentLoaded', () => {
            const originalLoadCloudInfo = window.loadCloudInfo
            window.cloudInfoLoadCompletions = 0
            window.loadCloudInfo = async (...args) => {
              const result = await originalLoadCloudInfo(...args)
              window.cloudInfoLoadCompletions += 1
              return result
            }
          }, { once: true })
        })()""")
        page.goto(base_url, wait_until="domcontentloaded")
        page.wait_for_function("window.pendingCloudInfoResponses.length === 1")

        page.get_by_role("combobox", name="Sprache / Language").select_option("en")
        page.wait_for_function("window.pendingCloudInfoResponses.length === 2")

        page.evaluate("""() => window.pendingCloudInfoResponses[1](new Response(
          JSON.stringify({ error: 'Temporary cloud info failure' }),
          { status: 503, headers: { 'Content-Type': 'application/json' } }
        ))""")
        page.wait_for_function("window.cloudInfoLoadCompletions === 1")

        page.evaluate("""() => window.pendingCloudInfoResponses[0](new Response(
          JSON.stringify({
            uuid: 'abc-123-def-456',
            secret: 'super-secret-value',
            uuid_path: '/var/lib/openhab/uuid',
            secret_path: '/var/lib/openhab/openhabcloud/secret'
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        ))""")
        page.wait_for_function("window.cloudInfoLoadCompletions === 2")

        cloud_card = page.locator("#servicesList #cloud-info-card")
        expect(cloud_card).to_be_visible()
        expect(cloud_card).to_contain_text("abc-123-def-456")
        expect(cloud_card.locator("#cloud-secret-val")).to_be_visible()

    def test_service_restart_button(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        restart_btns = page.locator("#servicesList .restart-btn")
        expect(restart_btns.first).to_be_visible()

    def test_service_restart_posts_selected_service(self, page: Page, base_url, flask_server):
        restart_requests = _setup_services_routes(page)
        page.goto(base_url)

        restart_btn = page.locator("#servicesList .restart-btn").first
        with page.expect_response("**/api/service/restart") as response_info:
            restart_btn.click()

        assert response_info.value.status == 200
        assert json.loads(response_info.value.request.post_data or "{}") == {
            "service": "openhab.service"
        }
        expect(restart_btn).to_have_text("Neu starten")
        assert restart_requests == [{"service": "openhab.service"}]

    def test_restart_action_stays_disabled_during_language_change(
        self, page: Page, base_url, flask_server
    ):
        pending_restart = []
        _setup_services_routes(page)
        page.route("**/api/service/restart", lambda route: pending_restart.append(route))
        page.goto(base_url)

        with page.expect_request("**/api/service/restart"):
            page.locator("#servicesList .restart-btn").first.click()
        expect(page.locator("#servicesList .restart-btn").first).to_be_disabled()

        page.get_by_role("combobox", name="Sprache / Language").select_option("en")
        restart_button = page.locator("#servicesList .restart-btn").first
        expect(restart_button).to_have_text("Restarting…")
        expect(restart_button).to_be_disabled()

        pending_restart[0].fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"ok": True, "output": "Service restarted"}),
        )
        expect(page.locator("#servicesList .restart-btn").first).to_have_text("Restart")
        expect(page.locator("#servicesList .restart-btn").first).to_be_enabled()


@pytest.mark.ui
class TestCloudInfoCard:
    def test_cloud_info_loads(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        cloud_card = page.locator(".cloud-info-card")
        expect(cloud_card).to_be_visible(timeout=10000)
        expect(cloud_card).to_contain_text("abc-123-def-456")

    def test_cloud_secret_masked_by_default(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        cloud_card = page.locator(".cloud-info-card")
        expect(cloud_card).to_be_visible(timeout=10000)

        secret_value = page.locator(".cloud-secret-masked")
        if secret_value.count() > 0:
            expect(secret_value.first).not_to_contain_text("super-secret-value")

    def test_cloud_secret_toggle(self, page: Page, base_url, flask_server):
        _setup_services_routes(page)
        page.goto(base_url)

        toggle_btn = page.locator(".cloud-toggle-btn")
        secret_value = page.locator("#cloud-secret-val")
        expect(toggle_btn).to_be_visible(timeout=10000)
        expect(secret_value).to_have_class(re.compile(r"cloud-secret-masked"))

        toggle_btn.click()

        expect(secret_value).to_have_text("super-secret-value")
        expect(secret_value).not_to_have_class(re.compile(r"cloud-secret-masked"))
