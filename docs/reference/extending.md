# Extending the kit
Reference behind the [README](../../README.md).

## Extending (change the kit)
The kit is the workspace's `.claude` folder, a git clone of this repo; `kitty` changes it in a kit worktree while runs execute
the live clone, keeps it generic, gets a `revy` review and pushes main (`main` is protected: fast-forward pushes only, never
force or delete; the guard denies force, delete and move from the kit clone and its worktrees; `bossy.py setup` sets it on the
origin (host verb `branch.protect`; else the by-hand line), `health` reports it missing). The rules, part shapes, lint codes and
pre-push checks: `skills/bossy/kit-admin.md`. A script over ~2,000 tokens opens each part with a `# ---- <name>: <what>` line
(`// ----` in JS) and maps them in a `Sections:` header line (`kitbag.py sections --fix`; lint SECTION-MAP, SECTION-UNMAPPED; a
section over 600 lines: audit WARN SECTION-BIG). Token budgets (UTF-8 bytes / 4, the Configuration table excluded): what a role
loads at start (always-loaded files + its agent file, skill and lessons; lint START-BUDGET), per file (lint BUDGET), docs
reached only through a SKILL.md pointer (lint ORPHAN-DOC); scripts are run, never named as files to read. `kitbag.py budget`
prints each role's start, the per-type caps (`BUDGETS`) and the repo / tests totals (INFO, no cap).

One behaviour, one test case: in `tests/py/<marker>/test_<area>.py`, shared setup in `tests/py/conftest.py`. Tests only for code-level
logic, or behaviour in a few cases; none for UI, prose, config, docs or wiring (rule-tests-only, owner 2026-12-04): a page is checked by hand (`kitbag.py
ui-check`); `-Set essential` holds the safety gates and core flows (owner 2026-12-01).

## Rule examples
Path-scoped rule templates to copy into `rules/` (database migrations, any tool): `skills/bossy/kit-admin.md` "Rule examples".
