# Changelog

Notable changes to KNX to OpenHAB are documented here in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format. Release versions are maintained in `VERSION` and published as Git tags.

## [Unreleased]

### Added

- Install the optional KNX Editor from the Services section and manage the editor and gateway together, including restart, boot activation and systemd logs.

- Optional KNX Editor panel, with a separate offline XKNX Editor service and session-protected same-origin gateway.
- Semantic versioning metadata and deterministic source release artifacts.
- A path-by-path audit of `dev` in `docs/AUDIT_dev.md`.
- HomeKit rollershutter settings in the Web UI and `general.homekit_*` configuration keys.
- Installed release tags in the Web UI version badge and update dialog, with development/commit fallbacks; CLI `--version` (#146).
- Independent runtime and autostart controls for openHAB and evcc, plus recent systemd journal logs in the Services panel (#160).
- Synthetic ETS catalog with real Debian/openHAB 5.2 deployment and rollback checks, generator compatibility baselines, transactional Web UI update and systemd installer recovery acceptance tests (#141, #148, #150, #151, #152).

### Changed

- Python 3.13 is the minimum runtime. On DietPi, installer dependencies use the software catalog where entries exist. The optional Editor can provision Docker through DietPi-Software.
- Documentation now distinguishes CLI and Web UI defaults, the actual test commands, and safe uninstallation behavior.
- HomeKit rollershutters now send `sendUpDownForExtents=true` on the `WindowCovering` group by default; existing configurations without the key inherit the new default, and an explicit `false` opts out.
- Switching between legacy DSL and native YAML now pauses a running openHAB service only for the registered installation target, including format-changing rollback. Same-format deployments still use live reload (#141).
- ETS project flags and description tags use explicit tokens and stricter validation; supported tag values retain their case and take precedence over applicable mapping defaults (#149).
- Generator internals are split into recognition, metadata and output steps without changing their public interfaces (#154).
- Isolated runtime CI now serializes openHAB startup and provisioning and verifies shutdown evidence without relaxing log checks (#157).

### Fixed

- Correct legacy synonym metadata and empty room tags, native YAML Sitemap visibility, YAML string keys and HomeKit Boolean options. Reject invalid used KNX group addresses before export; use compatible `Status, Opening` semantics for window contacts (#141).
- Preserve project comments from ETS archives (including protected archives), apply Ignore before address pairing, avoid duplicate persistence entries and accept scene mappings independently of description-tag order (#149).
- Reject unsupported multiple-building projects before generation or deployment, rather than silently selecting the first building or encountering ID collisions (#152).
- Serialize conflicting package updates, service actions, deployment and rollback until the relevant operation completes; openHAB and evcc retain independent service controls (#160).
- Save job snapshots atomically with unique private temporary files, synchronize concurrent saves and report failed final persistence as a failure. Upload failure diagnostics omit request data and exception values; password cleanup also runs on failure (#161).
- Resolve window-contact items from the current openHAB Item Registry on each rule execution in both output formats, avoiding stale references after asynchronous model reloads (#163).

### Removed

- Twelve superseded internal planning and design drafts after maintainer approval and an internal reference check; no runtime code or tests depended on them.
- Retired repository AI/OpenCode automation workflows, controllers and their associated tests and documentation; ordinary CI and release tooling remain (#156).

### Upgrade notes

- Existing installations need the updated restricted sudoers policy for the new service controls and journals; see the [production upgrade guide](docs/PRODUCTION_GUIDE.md#upgrading-service-permissions).
- Review the [user guide migration checklist](docs/USER_GUIDE.md#reprocessing-existing-projects) before reprocessing older projects. Legacy remains the default; no new generator configuration keys are required for these fixes.
