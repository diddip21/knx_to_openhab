# Remove Repository AI Automation

## Intent

Disable and remove the repository-integrated OpenCode/AI automation that reacts to issue events, CI workflow completion, pull-request events, and manual workflow dispatches. The normal application CI (`.github/workflows/ci.yml`), release workflow, application source, and ordinary application tests remain available and unchanged in behavior.

## Goals

- Remove every AI/OpenCode GitHub Actions workflow and its controller/runtime support.
- Remove repository-local AI agent instructions, OpenCode configuration, AI runbooks, and AI-only tests.
- Remove stale documentation and release-builder references that describe or preserve deleted automation.
- Ensure normal CI and release artifacts continue to function without any AI-specific files.

## Non-goals

- Do not change `.github/workflows/ci.yml` or `.github/workflows/release.yml`.
- Do not change application runtime behavior, installer behavior, or normal test coverage.
- Do not disable GitHub's ordinary Dependabot or other non-AI workflows.
- Do not remove the generic pull-request template fields unrelated to AI automation.

## Approach

Delete the complete AI/OpenCode automation surface from the current `main` branch: AI workflows, OpenCode agents/configuration, AI-specific scripts, controller tests, and AI documentation. Keep the release builder's broad `.github`, `.opencode`, and test exclusions, but remove explicit exclusions for deleted AI files and update its regression test to cover only files that still exist or remain intentionally excluded. Remove obsolete AI references from the developer guide and PR template. Verify by checking the remaining workflow inventory and running repository hygiene/release tests plus the normal CI-equivalent checks that are practical locally.

## Compatibility

This intentionally removes issue commands, AI labels/receipts, OpenCode planning/implementation, CI self-repair, AI readiness reporting, and OpenCode smoke/model-router workflows. GitHub Actions may retain historical run records, but no new AI workflow runs can be created from the repository after merge.
