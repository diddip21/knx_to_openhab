# Release-Version Display Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Display the exact release SemVer in the CLI and Web UI while keeping commit hashes available as diagnostics and avoiding a false release claim for untagged development builds.

**Architecture:** Add one standard-library-only version resolver used by the CLI before importing ETS/configuration modules. The Web UI already receives release tags from its API, so only its rendering, translations, and UI tests change. No update-selection or release-building logic changes.

**Tech Stack:** Python 3.12+, argparse/pathlib/subprocess/json; existing Flask API, vanilla JavaScript, existing i18n catalogs, pytest and Playwright.

**Spec:** `docs/superpowers/specs/2026-11-29-release-version-display-design.md`

## Global Constraints

- Do not change release selection, update eligibility, release artifacts, or `VERSION` generation.
- Use the exact `release_tag` from verified release metadata/API; do not infer a release from `VERSION` inside an untagged Git checkout.
- In a transactional installation, `current/version.json` metadata is authoritative; malformed active metadata must not be masked by a fallback version.
- `--version` must exit before imports of `xknxproject`, `ets_to_openhab`, or `config`.
- Preserve current commit hash/date/message/author details as secondary diagnostics.
- Preserve German and English translations; add no dependencies.
- Commit only anonymized, synthetic UI screenshots under `docs/screenshots/`; no secrets or personal data.

## Review Focus

1. A malformed `current/version.json` must not display a stale SemVer from another source — test invalid active metadata returns the unknown-version message.
2. An untagged development checkout must not be mislabeled with the repository's last `VERSION` — test Git checkout with no exact tag displays a development label plus hash.
3. An exact prerelease/build-metadata tag must be shown verbatim — test `v1.5.0-rc.1+build.2` is not normalized or stripped.
4. Older API responses without release-tag fields must remain usable — test the Web UI falls back to commit metadata without throwing.
5. The CLI `--version` path must not import config/parser modules — test it from a temporary copy containing only the entrypoint, version helper, and version metadata.

---

### Task 1: Resolve and print the CLI version without loading generator configuration

**Files:**
- Create: `knxoh_version.py`
- Modify: `knxproject_to_openhab.py`
- Create: `tests/test_knxoh_version.py`
- Create: `tests/test_cli_version.py`
- Modify: `tests/test_full_generation.py` (mocked argparse namespaces provide `version=False`)

**Interfaces:**
- Produces `get_version_display(app_dir: Path) -> str` in `knxoh_version.py`.
- Resolves a valid `version.json` `release_tag` first. If absent, an exact Git tag is shown; an untagged Git checkout is shown as `Development build · <short-hash>`. Only when no Git repository exists, a valid `VERSION` file may provide `v<SemVer>`. Invalid present release metadata returns `Version unknown` rather than silently falling back.
- The CLI version switch calls this resolver before importing `xknxproject`, `ets_to_openhab`, or `config`.

- [x] **Step 1: Write helper tests first**
  - `test_version_display_uses_transactional_release_metadata`: `version.json` with `release_tag: v1.2.3` returns `v1.2.3`.
  - `test_version_display_preserves_prerelease_and_build_metadata`: `v1.5.0-rc.1+build.2` is returned verbatim.
  - `test_version_display_uses_exact_git_tag`: exact-tag checkout returns the tag.
  - `test_version_display_marks_untagged_checkout_as_development`: untagged Git checkout returns a development label and short hash, not the contents of `VERSION`.
  - `test_version_display_uses_version_file_without_git_metadata`: source archive with `VERSION=1.2.3` and no Git metadata returns `v1.2.3`.
  - `test_version_display_fails_closed_for_invalid_active_metadata`: malformed release tags in `version.json` return `Version unknown`.
  - `test_version_display_fails_closed_for_invalid_transactional_commit_hash`: a valid tag with a malformed commit hash returns `Version unknown`.
- [x] **Step 2: Run the helper tests and confirm they fail for the missing resolver**

Run: `python -m pytest tests/test_knxoh_version.py -q`
Expected: failures because `knxoh_version.get_version_display` does not yet exist.

- [x] **Step 3: Implement the standard-library-only resolver**
  - Use strict ASCII SemVer validation consistent with the repository's `v<SemVer>` release tags.
  - Bound Git subprocesses with a short timeout and never fetch or access the network.
  - Distinguish missing metadata from malformed active release metadata.
- [x] **Step 4: Run helper tests and verify they pass**

Run: `python -m pytest tests/test_knxoh_version.py -q`
Expected: all helper cases pass.

- [x] **Step 5: Add CLI subprocess regressions before implementation**
  - `test_cli_version_exits_before_importing_generator_or_config` copies only the CLI entrypoint and `knxoh_version.py` into a temporary directory, writes `version.json`, and runs `python knxproject_to_openhab.py --version`.
  - Assert exit code 0, exact release tag output, and absence of traceback/import failure. The temporary directory intentionally has no `config.py` or parser package.
  - `test_cli_help_advertises_version_option` runs the real CLI with `--help` and asserts `--version` is documented.
- [x] **Step 6: Run the CLI regressions and confirm they fail before implementation**

Run: `python -m pytest tests/test_cli_version.py -q`
Expected: the early-version test fails on the current import order and the help test fails because `--version` is not listed.

- [x] **Step 7: Add the early `--version` path before project/config imports**
  - Keep the existing normal CLI parsing and behavior unchanged.
  - Handle `--version` with argparse-compatible flag semantics and print the helper result before heavyweight imports.
  - Include `--version` in the normal parser's help output and handle it if `main()` is called directly.
  - Keep the existing generator path active when argparse returns `version=False`; tests that mock the parsed namespace must set this new boolean explicitly.
- [x] **Step 8: Run the focused CLI and helper tests**

Run: `python -m pytest tests/test_knxoh_version.py tests/test_cli_version.py -q`
Expected: all pass.

- [x] **Step 9: Commit the CLI deliverable**

```bash
git add knxoh_version.py knxproject_to_openhab.py tests/test_knxoh_version.py tests/test_cli_version.py
git commit -m "feat: expose application version in CLI"
```

### Task 2: Show release tags in the Web UI while retaining commit diagnostics

**Files:**
- Modify: `web_ui/templates/index.html`
- Modify: `web_ui/static/app.js`
- Modify: `web_ui/static/i18n.js`
- Modify: `tests/ui/test_update_system.py`
- Modify: `web_ui/static/style.css` only if the release tag clips at supported viewport widths

**Interfaces:**
- `/api/version` supplies current `release_tag` when known.
- `/api/version/check` supplies `current_release_tag` and `latest_release_tag`.
- UI rendering uses those fields, preserving existing commit fields for details.

- [x] **Step 1: Add Playwright assertions before changing rendering**
  - Update the mocked version routes with explicit current/latest release tags.
  - Add tests that expect the badge to show `v1.2.3`, the dialog to show current `v1.2.3` and latest stable `v1.4.0`, and the commit hashes to remain visible in secondary fields.
  - Add a test with no release tag that expects the development/commit fallback.
  - Add a test with a response lacking the new optional fields to ensure legacy API responses still render safely.
- [x] **Step 2: Run the focused UI tests and confirm the new assertions fail**

Run: `python -m pytest tests/ui/test_update_system.py -m ui -o addopts= -q`
Expected: the new release-tag assertions fail while existing behavior tests remain diagnostic.

- [x] **Step 3: Update the version badge and update-dialog markup/rendering**
  - Keep the existing badge interaction and update flow unchanged.
  - Prefer the exact release tag in the badge; when absent, display the localized development label and short commit hash, or the existing unknown state.
  - Add distinct current-release and latest-stable-release rows in the dialog; retain commit hashes, messages, dates, and author as secondary information.
  - Add German and English translation keys for any new visible text.
- [x] **Step 4: Run the focused UI tests and verify release and fallback cases**

Run: `python -m pytest tests/ui/test_update_system.py -m ui -o addopts= -q`
Expected: all version-dialog cases pass; no update-selection behavior changes.

- [x] **Step 5: Commit the UI behavior and regression tests**

```bash
git add web_ui/templates/index.html web_ui/static/app.js web_ui/static/i18n.js tests/ui/test_update_system.py web_ui/static/style.css
git commit -m "feat: show release versions in the web UI"
```

### Task 3: Capture review screenshots and verify the full change

**Files:**
- Modify: `tests/ui/test_update_system.py` (opt-in screenshot capture following the existing screenshot-test convention)
- Create: `docs/screenshots/release-version-badge.png`
- Create: `docs/screenshots/release-version-dialog.png`
- Include in the PR: `docs/superpowers/specs/2026-11-29-release-version-display-design.md`
- Include in the PR: `docs/superpowers/plans/2026-11-29-release-version-display.md`

- [x] **Step 1: Add deterministic, opt-in screenshot capture**
  - Use the test's synthetic release API responses; no real release/network, secret, personal data, or host configuration.
  - Capture the header badge with a release tag and the open update dialog showing current/latest tags and commit details.
- [x] **Step 2: Run the screenshot test and inspect both images**

Run: `CAPTURE_RELEASE_VERSION_SCREENSHOTS=1 python -m pytest tests/ui/test_update_system.py -m ui -o addopts= -q -k release_version_screenshots`
Expected: both screenshots are generated under `docs/screenshots/` and visibly show the intended release version and secondary commit information.

- [x] **Step 3: Run formatting, lint, focused tests, and the full applicable test suite**

Run: `python -m black --check .`, `python -m isort --check-only .`, `python -m flake8 .`, `python -m mypy .`, focused CLI/UI tests, the repository core suite, and `git diff --check`.
Expected: all applicable checks pass; report any platform-specific skips/failures without masking them.

- [x] **Step 4: Commit screenshot assets and screenshot documentation references**

```bash
git add tests/ui/test_update_system.py docs/screenshots/release-version-badge.png docs/screenshots/release-version-dialog.png docs/superpowers/specs/2026-11-29-release-version-display-design.md docs/superpowers/plans/2026-11-29-release-version-display.md
git commit -m "test: capture release version UI screenshots"
```

- [x] **Step 5: Open the Issue #30 follow-up PR against `dev`**
  - Link Issue #30 and summarize UI/CLI behavior, untagged fallback, preserved commit details, tests, and screenshots.
  - Push the feature branch and create the PR against `dev`; do not merge it or promote changes to `main`. Release promotion from `dev` to `main` is a separate release action.
