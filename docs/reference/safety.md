# Layout, state and safety
Reference behind the [README](../../README.md).

## Layout, state and safety
- `<kit>/.runtime/` disposable (`work/` runs, `cache/` rebuildable, `logs/` service logs), `<kit>/.state/` durable; both
  git-ignored. `kit.example.json` `_paths` is the one map: scripts resolve names (`Get-KitPath`, `kit_path`, `kitPath`, `rp()`;
  lint RUNTIME-RAW), `_paths.keep` the retention per name, `_paths.schema` the schema per name (`skills/bossy/STATE.md`,
  `kitbag.py state lint`). Agents write only under `crafty.ps1 dir`: `work/agents/<agent>/[<item>/]` (scratch) and
  `work/evidence/<item>/` (`<agent>-<what>.<ext>`); names lowercase-kebab, dates ISO. The guard notes any other write into
  either root (`guard.layout: block` denies it).

## Logs
- Logs: every line through kitlog (`Write-KitLog`, `kitlog()`; lint LOG-DIRECT), masked, with time, run, agent, task, script,
  verb: streams `calls` (each verb's start / end, rc, ms), `builds` (gate wait, peak, code), `env`, `guard` in
  `.state/audit/<date>/<stream>.jsonl` (30 d); `signals`, `decisions-log`, `deploy-log`, `scope-log` in their `.state` files
  (raw for the learned `logs.keepDays`, then one line per month in `logs-summary.jsonl`: cleanup); `params-changes`
  (append-only). Size caps on top (cleanup, learned from each cleanup's sizes, 60 d window): a line file over `logs.maxMB`
  loses its oldest lines to half the cap, the audit folder over `logs.auditMaxMB` its oldest days. `bossy.ps1 audit -Run | -Agent | -Task [-Since]` merges them with the workflow journal and the board into one
  timeline.

## Cleanup
- `bossy.ps1 cleanup [-DryRun]` removes only kit-created leftovers: `_paths.keep` ages, entries off the layout (runtime root
  after 3 d, `work/` 14 d, `cache/`, `logs/` 30 d; durable ones listed only), and, in every repo (`repos[].checkout`, git
  checkouts under `reposRoot`, the kit), local branches (merged, MR merged at the tip, upstream gone or a local copy, its tip on
  the host; never protected, checked out or unpushed), clean idle worktrees no board agent or process holds, records of missing
  folders and worktree-root folders no repo lists (links unlinked, never followed; files only when all are in git, runtime or
  state; kept ones listed), loose files in a root once idle (`-WorktreesOnly`; `-Detail`: each item and what stays, why; counts
  per repo: health line, dashboard); Claude session temp: reported only. `crafty.ps1 wt remove` prunes and deletes its branch by
  the same rule.

## Guard
- The PreToolUse guard (one deny or rewrite per call, each named `(rule <id>)`, logged to the audit `guard.jsonl`: `bossy.ps1
  audit`, supervise WATCH) rewrites what it can fix exactly and runs the corrected command (Claude Code `updatedInput`; asked
  first outside bypassPermissions; the reason in context): a script file in command position through its interpreter (`python -X
  utf8`, `node`, `pwsh -NoProfile -File`; rule `open-file`), Git Bash `/d/...` paths for Windows programs as `D:/...` and `/x`
  args with `MSYS_NO_PATHCONV=1` (rule `msys-path`, Windows only).

## What the guard blocks
It blocks `git stash`, `--no-verify`, ungated builds, `adb kill-server`, whole-drive searches (`find /`, `grep -r C:/`: scope
them), a doc or folder opened by its association (`start` / `ii` / `code`, a path as the command: the Read tool instead), script
faults (rule `script-faults`), a shell command doing a base tool's job (rule `base-tools`, AGENTS.md "Base tools first": the
tool to use; `guard.baseTools`), the push rule (`push`: force on a shared branch, a deploy branch `repos[].deploys[].branch`: a
deploy MR only, `bossy.ps1 deploy merge -Mr`; a protected product branch; kit main: fast-forward only), the write-place rule
(`write-place`: a stray `.runtime`, scratch at a main checkout's top, a loose file or a non-worktree folder in a worktree root,
shared temp names, a drive root or outside the workspace, kit, repo, worktree, temp, `~/.claude`, `~/Downloads` and
`guard.writeRoots`: `crafty.ps1 dir` instead), the secret store (`secrets`: a command or a Read), edits to the live kit clone's
tracked or new files (edit a kit worktree; a deliberate live edit: `KIT_LIVE_EDIT=1`), and a raw `glab mr create` / `gh pr
create` without `<tag><id>` in title or branch and a raw `glab mr merge` / `gh pr merge` of an MR no task tracks (no task:
`KIT_NO_TASK=<reason>`, logged). The hook client answers Read size, SQL (`SELECT *` over 10 rows, rows without `LIMIT`;
aggregates pass), screenshot re-reads and long idle waits itself, logged the same way. Deploys start only from a person's word.
Never production. One machine (a local memory gate).

## Enforcement plan
Rules that live in prose get a check (owner 2026-12-03). The kit runs the repo's own tools first: a repo whose commit hook runs a
check names it in `repos[].ownChecks` (a list, or `{checks, when, paths}`: `when` = a file the hook needs, absent in a worktree =
the kit's copy runs; `paths` = the globs it covers); precheck skips the kit's copy there. Product CI and lint configs change only
through the repo owners' MRs.

| Where | What runs | Refuses |
|---|---|---|
| PostToolUse on Edit / Write / MultiEdit in a linked product worktree (`lint_changed.mjs`) | the repo's eslint (warnings count), prettier parse check, `repos[].lint` rows, on the changed lines | the edit's findings come back at once |
| every agent commit: `wt commit` (deploy-merge too), wt-pool WIP release, envy lane commits, org settings push | `commit.env` for the repo's hooks; `commit.precommitStrict`'s variable = 1 while every tool in its `needs` runs (else off, one health / supervise ACT names the tool and its install); `wt commit` also `precheck --staged` | a secret or an id in the staged diff; the hook's own refusal |
| `precheck` before review, `devtools.py finish` | SECRET (gitleaks, else key patterns), ID-COMMENT (comments, log messages, changelog / migration lines), LINT (changed lines + typecheck per changed TypeScript package) | each at `block` (`steps.policy.precheck.<CODE>`) |

Not added: a staged vs unstaged refusal (owner 2026-12-03). Formatting stays the commit hook's job (lint-staged); the typecheck
runs at precheck / finish, not per edit (a project-wide `tsc` per edit costs more than the memory gate allows). Envy's lane commits
are local-only and keep their no-hooks folder: they get `commit.env`, no repo hook.

| Idea | Kit change | Cost | Tool here (2026-12-03) |
|---|---|---|---|
| lint per edit, gate at done | `lint_changed.mjs` hook; precheck / finish LINT | 1-5 s per JS / TS edit | repo eslint, prettier, tsc |
| secrets scan | SECRET at `wt commit`, precheck, finish | < 1 s | gitleaks installed |
| lint on changed lines | `lint_changed.mjs`; other linters through `repos[].lint` | none extra | - |
| rules only in prose (ids, secret literals) | ID-COMMENT and SECRET widened | < 1 s | semgrep missing |
| suppression reasons, layering (ArchUnit), PMD | none: repo config, tests, a `repos[].lint` row once installed | 5-10 s per file | pmd missing |
| SpotBugs, OSV / Trivy, Knip, dependency-cruiser, PIT / Stryker, SonarQube | repo CI first; later a `repos[].lint` row | CI minutes | missing |

Order: kit hook and gates -> org `commit.precommitStrict.needs` (gitleaks, semgrep, PMD) + `repos[].ownChecks` -> owner installs
the missing tools (strict turns on by itself) -> repo MRs: suppression reasons, layering, PMD, OSV / Trivy, Knip,
SpotBugs, PIT / Stryker, SonarQube.
