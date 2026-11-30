# Remove Repository AI Automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Remove the repository-integrated OpenCode/AI automation while preserving normal CI, release automation, application code, and ordinary tests.

**Architecture:** Delete the AI workflow/controller surface as one bounded infrastructure cleanup. Update the release archive and documentation references that explicitly mention deleted AI files, then verify the remaining GitHub workflow inventory contains only supported non-AI workflows.

**Tech Stack:** GitHub Actions YAML, Python release-builder/test code, Markdown documentation.

**Spec:** `docs/superpowers/specs/2026-11-30-remove-ai-automation-design.md`

## Global Constraints

- Preserve `.github/workflows/ci.yml` and `.github/workflows/release.yml` byte-for-byte unless a verification-only change is unavoidable.
- Remove issue-triggered AI planning/implementation, CI self-repair/readiness/status, OpenCode smoke/model-router workflows, and their support code/tests/docs.
- Do not change application runtime behavior or ordinary tests.
- Do not remove non-AI workflows such as Dependabot or OpenHAB integration workflows.
- Do not claim tests pass without command output.

## Review Focus

- A workflow hidden under a non-obvious AI/OpenCode filename remains active: inventory all tracked workflow paths after deletion in Task 1.
- A surviving script/test imports deleted automation: search all remaining tracked files for deleted module/path names in Task 2.
- Release archive tests still assert deleted automation paths: update the release exclusion test and run it in Task 3.
- Developer or contributor documentation still advertises deleted AI commands: remove only AI-specific references and inspect the resulting diffs in Task 4.
- Normal CI was accidentally changed during broad cleanup: verify `ci.yml` and `release.yml` are unchanged in Task 5.

---

### Task 1: Delete AI/OpenCode workflows and repository configuration

**Files:**
- Delete: all tracked `.github/workflows/ai-*.yml` and `.github/workflows/opencode-*.yml` files.
- Delete: `.github/opencode-cli-version`, `opencode.jsonc`, `.opencode/agents/*`, `AGENTS.md`, `.github/copilot-instructions.md`.
- Preserve: `.github/workflows/ci.yml`, `.github/workflows/release.yml`, and all non-AI workflows.

**Interfaces:**
- Produces a workflow set with no AI/OpenCode workflow definitions or agent configuration.

- [ ] **Step 1: Remove the listed AI/OpenCode workflow and configuration files**

Use the exact tracked file list from `git ls-files`; do not remove neighboring non-AI workflows or the PR template in this step.

- [ ] **Step 2: Verify the workflow inventory**

Run: `git ls-files '.github/workflows/*'`
Expected: no path starts with `.github/workflows/ai-` or `.github/workflows/opencode-`; `ci.yml` and `release.yml` remain.

- [ ] **Step 3: Commit**

```bash
git add -A .github AGENTS.md opencode.jsonc .opencode
git commit -m "chore: remove AI workflow configuration"
```

### Task 2: Delete AI controller implementation and tests

**Files:**
- Delete: `scripts/ai_merge_readiness.py`, `scripts/ci_repair.py`, `scripts/issue_bot.py`, `scripts/issue_implement.py`, `scripts/opencode_model_router.py`.
- Delete: `scripts/automation/`.
- Delete: `tests/ai_pipeline/` and AI-only test modules `tests/test_ai_dev_pipeline.py`, `tests/test_ai_merge_readiness.py`, `tests/test_ai_planner_runner.py`, `tests/test_ai_workflow_cleanliness.py`, `tests/test_issue_bot.py`, `tests/test_opencode_model_router.py`.

**Interfaces:**
- Produces no importable AI controller or AI-specific test suite.

- [ ] **Step 1: Remove the listed controller and test files**

Delete only the AI-specific paths listed above; retain ordinary release, application, integration, and UI tests.

- [ ] **Step 2: Search for stale references**

Run: `grep -RInE 'ai_merge_readiness|ci_repair|issue_bot|issue_implement|opencode_model_router|scripts/automation|opencode\.jsonc|\.opencode|AGENTS\.md|copilot-instructions' --exclude-dir=.git --exclude-dir=.venv .`
Expected: only intentionally retained design/plan text, if any; no application, workflow, or ordinary test references to deleted runtime files.

- [ ] **Step 3: Commit**

```bash
git add -A scripts tests/ai_pipeline tests/test_ai_dev_pipeline.py tests/test_ai_merge_readiness.py tests/test_ai_planner_runner.py tests/test_ai_workflow_cleanliness.py tests/test_issue_bot.py tests/test_opencode_model_router.py
git commit -m "chore: remove AI automation controllers and tests"
```

### Task 3: Remove AI documentation and clean release archive assertions

**Files:**
- Delete: `docs/AI_AUTOMATION.md`, `docs/AI_DEV_TO_MERGE_QUICKSTART.md`, `docs/AI_ISSUE_TO_MERGE_RUNBOOK.md`, `docs/OPENCODE_CI_REPAIR.md`, `docs/OPENCODE_FREE_SMOKE.md`, `docs/OPENCODE_ISSUE89_IMPLEMENTATION.md`, `docs/OPENCODE_ISSUE_IMPLEMENTATION.md`, `docs/OPENCODE_ISSUE_PLANNER.md`, `docs/OPENCODE_MODEL_ROUTER.md`.
- Modify: `scripts/build_release.py` to remove explicit exclusions for deleted AI controller files while retaining the existing top-level exclusions for `.github`, `.opencode`, tests, and other development-only content.
- Modify: `tests/test_release_automation_exclusions.py` to stop listing nonexistent AI files and to assert the retained release exclusion boundaries.

**Interfaces:**
- `is_excluded_release_path(PurePosixPath)` remains the same public test target; only stale test fixtures and dead explicit exclusions are removed.

- [ ] **Step 1: Delete AI/OpenCode runbooks and guides**

- [ ] **Step 2: Update release-builder exclusions and tests**

Keep application/development helpers in `APPLICATION_FILES`; remove deleted AI paths from fixture lists. Keep `.github` and `.opencode` top-level exclusion assertions so future automation cannot enter release archives accidentally.

- [ ] **Step 3: Run focused release tests**

Run: `python -m pytest tests/test_release_automation_exclusions.py -q -o addopts=`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add -A docs scripts/build_release.py tests/test_release_automation_exclusions.py
git commit -m "chore: remove AI automation documentation"
```

### Task 4: Remove remaining AI references from contributor-facing files

**Files:**
- Modify: `.github/PULL_REQUEST_TEMPLATE.md` to remove the AI-specific authoring disclosure section while preserving summary, scope, compatibility, verification, and review checklist fields.
- Modify: `docs/DEVELOPER_GUIDE.md` to remove the `AGENTS.md` AI-instructions entry from the project tree.

**Interfaces:**
- Contributor documentation remains valid without referring to deleted AI tooling.

- [ ] **Step 1: Make the two targeted documentation edits**

Do not rewrite unrelated contributor or developer guidance.

- [ ] **Step 2: Search remaining tracked content for AI workflow references**

Run: `git grep -n -i -E 'OpenCode|AI automation|AI agent|AI-assisted|/ai (plan|approve|start|implement)|AGENTS\.md|copilot-instructions' -- ':!docs/superpowers/specs/*' ':!docs/superpowers/plans/*'`
Expected: no references in active workflows, scripts, tests, or normal contributor docs.

- [ ] **Step 3: Commit**

```bash
git add .github/PULL_REQUEST_TEMPLATE.md docs/DEVELOPER_GUIDE.md
git commit -m "docs: remove retired AI workflow references"
```

### Task 5: Verify the complete cleanup and normal CI boundary

**Files:**
- No intended source changes.

- [ ] **Step 1: Confirm normal workflows are unchanged**

Run: `git diff origin/main -- .github/workflows/ci.yml .github/workflows/release.yml`
Expected: no diff.

- [ ] **Step 2: Confirm no AI automation files remain**

Run: `git ls-files | grep -Ei '(^|/)(\.github/workflows/(ai|opencode)-|\.opencode|opencode\.jsonc|docs/(AI_|OPENCODE_)|scripts/(ai_merge|ci_repair|issue_|opencode_|automation/)|tests/(ai_pipeline|test_ai_|test_issue_bot|test_opencode))'`
Expected: no output.

- [ ] **Step 3: Run repository hygiene and release tests**

Run: `python -m pytest tests/test_repository_hygiene.py tests/test_release_automation_exclusions.py -q -o addopts=`
Expected: PASS.

- [ ] **Step 4: Run formatting/lint and applicable core checks**

Run: `black --check . --diff && isort --check-only . && flake8 . && python -m pytest -q --ignore=tests/ui --ignore=tests/integration`
Expected: all commands exit 0; report any environment-related skip or failure exactly.

- [ ] **Step 5: Check the final diff**

Run: `git diff --check && git status --short --branch`
Expected: no whitespace errors; only the intended cleanup commits/files are present.
