# Release-Version Display Design

## Intent
Make the selected application release identifiable to both CLI and Web UI users. Release tags are already available from the updater API; today the UI prioritizes commit hashes, and the generator CLI has no `--version` option.

## Goals
- Show the exact SemVer release tag prominently in the Web UI badge and update dialog when available.
- Keep commit hashes visible as secondary diagnostic information.
- Add `python knxproject_to_openhab.py --version` with a low-side-effect, clear result.
- Represent untagged development builds honestly rather than inferring a release from the `VERSION` file in a Git checkout.
- Commit safe, reproducible UI screenshots for PR review.

## Non-goals
- Do not change release selection, update eligibility, or updater behavior.
- Do not change release artifact or `VERSION` generation.
- Do not remove commit metadata or introduce a package/version dependency.

## Current design and constraints
- `web_ui/backend/updater.py` already exposes `release_tag` for an installed tagged/transactional release, `latest_release_tag` for the latest stable release, and commit hashes.
- `web_ui/static/app.js` currently renders only commit hashes in the badge and update dialog; `tests/ui/test_update_system.py` pins that behavior.
- `knxproject_to_openhab.py` imports `ets_to_openhab` and `config` at module import time. `config.py` has import-time file/configuration effects, so `--version` must short-circuit before those imports.
- Transactional releases include a generated `version.json` with `release_tag` and commit metadata. Source checkouts can identify a release only when HEAD is exactly tagged; otherwise present a development/commit fallback instead of claiming `VERSION` is the installed release.
- Preserve German and English UI translations and existing responsive layout.

## Approaches considered
1. **UI only:** use tags in the badge/modal and defer CLI. Smallest change, but leaves the stated CLI part of Issue #30 open.
2. **Version-only everywhere:** replace commit hashes with tags. Simple, but removes useful diagnostics and behaves poorly for untagged development builds.
3. **Unified release identity (selected):** show SemVer as the primary identity when a release tag is available, retain the commit as secondary detail, use an explicit development/commit fallback for untagged builds, and add an import-light CLI `--version` path. This completes the issue without changing update behavior.

## Chosen behavior
- Web UI badge: `vX.Y.Z` when `release_tag` exists; otherwise `Dev · <short-commit>` when commit metadata exists; otherwise the existing unknown state.
- Web UI update dialog: show current and latest stable release tags prominently. Keep the corresponding short commit hashes, dates, messages, and author as secondary details. If a tag is absent, show the development/unknown fallback and do not synthesize a SemVer value.
- CLI: `--version` prints the installed `version.json` release tag when running a transactional release; for an exact-tag source checkout, print that tag; for an untagged Git checkout, print a development label with short commit; for a source archive without Git metadata, use the validated `VERSION` file. The option exits before loading KNX parser, generator, or configuration modules.
- Do not change how version checks or update requests are made.

## Verification and screenshots
- Unit/subprocess tests cover transactional metadata, exact Git tags, untagged development builds, source-archive fallback, and `--version` without importing `config` or `xknxproject`.
- UI tests cover tagged and fallback badges plus current/latest tags and retained commit details in the update dialog; missing tag fields remain safe.
- Commit anonymized screenshots of the version badge and update dialog under `docs/screenshots/`, with release tags and synthetic commit data only.
