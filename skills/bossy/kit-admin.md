# Changing the kit
Read by `kitty` at step 0 and by `revy` (kind kit). README "Extending" points here; `[CODE]` = the lint code that enforces a rule.

## Parts
Parts are added, renamed or removed with the scaffold (`kitbag.py new | rename | remove <kind> <name>`, `new adr <title>`:
template, manifest, Router / Events rows, test stub; lint TODO-STUB refuses unfilled ones); then `tools --write`, lint 0, tests. A vendor
adapter sits in its skill's `adapters/` and runs only when config selects it.
- **Registry** [MANIFEST, OLD-NAME]: `_manifest` holds every agent, skill, workflow, Router / Events row and cap; README tables,
  Character blocks and tools lines are generated from it; `renamed` lists old names (no aliases). New step
  label / kind [RUNON]: `workflows.<w>.units`.
- **Parity** [PARITY]: `skills/crafty/parity.json`; new verb: `verbs` / `fallback`, a sibling lacking it: `gaps`.
- **Renames**: no forwarders or old-name stand-ins; outside callers of a renamed path or name (settings, scheduled tasks, notes,
  local files) get the exact edit as a coordinator step in the report.
- **Formats** [SCHEMA, AGENT-TYPE]: SKILL.md and subagent front matter + the Character shape, JSON-Schema checked; every workflow
  `agent()` names a crew agentType. **Versions**: SemVer tags from Conventional Commits (`kitbag.py release`; no CHANGELOG).
  **Decisions**: ADR lines in LESSONS.md "Decisions". Every addition: front matter, manifest entry, reachability edge, test, flow
  node, README row; lint refuses a half-added part.

## Hard rules
- **Doc and plumbing file caps** (`_manifest.caps`) [FILE-CAP, PLUMBING-CAP]: docs = tracked `.md` files; plumbing
  = LICENSE, .gitignore, .gitattributes, .githooks/*, .github/*, settings.json. Templates fold into a SKILL.md, an agent or
  `skills/crafty/templates.md`; tests in `tests/<area>.tests.ps1` (shared helpers: `tests/harness.ps1`).
- **Token budgets** (UTF-8 bytes / 4): a role's start load (always-loaded + its agent file, skill
  and lessons) [START-BUDGET, 12000], each file by type [BUDGET] (kitbag `BUDGETS`, `kitbag.py budget`; LESSONS.md: 40 lines per
  skill). Over: `kitbag.py forget` first, then trim (dense prose, dedupe, no golf) or move detail behind a pointer.
- **Progressive loading** [ORPHAN-DOC, SCRIPT-READ]: a doc outside the start set is named in the Files index of the skill whose
  step reads it; scripts are run (their header prints usage), never named as text to read.
- **Reached from the root** [REACH-NONE, REACH-MENTION]: CLAUDE.md -> ROUTER.md -> skill / workflow / agent -> its Files
  row; mentions do not count; every edge has its reason.
- **Generic** [ORG-TERM, RETIRED-WORD]: no org, product, tenant, host, id, person, local path or assumed stack; org values, rules, roles,
  lessons -> the org layer (README "Org layer") [LESSONS-ORG]; a person's -> `*.local.*`.
- **Neutral** [ARCH-*, `lint-vocab.json`]: defaults off / none; vendor calls in `adapters/`; Windows calls checked.
  A changed default = a `kitbag.py migrate` LEGACY_DEFAULTS row.

## Shapes
- **Script** [SCRIPT-HEADER, PS-VERSION, RUNTIME-RAW, RUNTIME-MAP, DESKTOP-OPEN, SECTION-MAP, SECTION-UNMAPPED]: one entry file per area with
  verbs, each function in a `---- <name>:` section (README "Extending"); header with usage, `Sections:` and `Exit codes:` (0 ok · 1 problem · 2 usage); shared params `-Env -Run -Item -Repo -Dir -Agent -Mr -Text -DryRun -Json -Quiet`; a
  failed call is UNKNOWN; paths via `Get-KitPath` / `kit_path` / `kitPath` / `rp()`; bounded network calls; no desktop opens
  without `--open` / `-Open`.
- **Skill** [SKILL-DESC, SKILL-BLOCK, FILES-*]: `description: "Load when: ... Not when: ... -> <sibling>."`; blocks Load when,
  Not when, Hands off to, Files (each file with its step), steps, Rules, Learn.
- **Agent** [AGENT-SPAWN, AGENT-SKILL, TOOLS-SCOPE]: description with "Spawned by", "Precondition", "Not for"; `tools`: the
  `_manifest` allowlist; body: Character, Kind, Load first, non-negotiables (+ Budget), `STEP:` rule, report, self-improvement.
- **Workflow** [WF-WHEN, WF-CLOCK, WF-CRLF]: `whenToUse` = its router row; every arg in the header; no clock calls; LF; plan +
  budget gate (README "Configuration" `budget`); ends with Learn + cleanup; check with `node --check` and `cost --steps`.
- **Rule**: always-loaded only for short hard rules; else `paths:` front matter (README "Rule examples"). **Text** [PROSE]: a row
  in templates.md "Writing standards" per artefact type. **Config key** [CONFIG-UNDOC]: optional, a README "Configuration" row, a
  `kit.example.json` sample. **Hook**: `pwsh` exec form, SessionStart < 2 s, slow work async.

## Before every push
`agents/kitty.md` step 8 (lint, tests, org terms, cost); the full suite runs idle every
`kitTests.fullEveryDays`. pre-commit regenerates staged `Sections:` maps and agents'
Character / tools lines (a staged source), blocks on lint (`flow: <reason>`: deliberate); pre-push: org terms, local files.
Impact gate (`kit/*`): each committed file in a `flow --impact[-diff]` receipt; push to main: its areas green on the tree.

## kitty steps 1-3 (`$A` = `python -X utf8 <wt>/skills/bossy/kitbag.py audit`)
1. **Setup:** `setup -Check` first (SETUP.md; a new check: an id in setup-check.ps1 and SETUP.md). `$A setup` (clone, git hooks, `localOnly` excludes, runtime + state folders, clean fast hooks, CLIs and
   auth: check only). `$A setup --fix` runs `bossy.ps1 setup` (idempotent).
2. **Missing config:** `$A config` (local files vs `kit.example.json`, the README "Configuration" table and the keys scripts
   read). `--fill` writes only documented defaults (backup next to the file). Org values (hosts, ids, credentials, `orgTerms`)
   = ASK lines `<file> <key>: why`; never guess them, never print or copy a value from a `*.local.*` file.
3. **Recover:** `$A recover` (uncommitted changes, behind/ahead, kit worktrees, merged kit branches, tracked local files, launch
   records of dead runs, stale board entries, orphan worktrees, cleanup dry run, runtime size). `--fix` only when step 0 found
   nothing running; unmerged work is listed with its exact command, never deleted.

## kitty steps 5-6 (audit; build / fix / docs: on what you change)
5. **Generic & agnostic:** `kitbag.py lint --org-terms <kit>/skills/crafty/kit.local.json` = 0 ORG-TERM; no hard-coded
   product, tenant, status, list id, host, path, stack, DB; each such value -> config key with default, org value in report
   additions. Any stack, local env shape, deploy mechanism and tracker must work through config.
6. **Consistency:** Files indexes vs disk; README "Configuration" vs script keys; manifest vs agents, skills, workflows,
   Router and Events; DESKTOP-OPEN, reach from root, budgets (`kitbag.py
   budget`), script headers, parity (`kitbag.py parity`).
   Writing: lint PROSE for kit files; `kitbag.py prose --kind <kind> <file>` on sample artefacts (MR bodies,
   comments, briefs, testing docs, QA reports).

## Flows to trace (kitty step 4)
| Flow | Hops |
|---|---|
| dev | Router -> bossy -> `buildy.js` (build + local loop, decisions, review, fix, ci, ship, track, deploy batch, learn) -> `devy` -> `revy` -> crafty (`crafty.ps1 wt/check/gate/stack`, `devtools.py mr/doc/merge`) -> local env -> `bossy.ps1 track`, `deploy` |
| test-only | Router -> `testy.js` (prepare, load-run, test, audit, verify, close) -> `checky` lead / test / verify -> `pokey.ps1 seat/deployed/api/finalize` -> result rule -> `bossy.ps1 supervise` (failedTesting, [Bug]) -> bugfix /buildy |
| coordinator | `bossy.ps1 supervise -AutoFix -Brief` -> board, track, decide, launch, recover, outbox, report, cleanup; adapter hooks |
| kit | `settings.json` hooks (`crafty.ps1 guard`, `bossy.ps1 health/guard-sendmessage`, `bossy.ps1 cleanup -IfDue`), `.githooks`, `kitbag.py lint/flow`, `kitty` -> `revy` -> push main |

## Script pitfalls
pwsh 7: case-insensitive variables (`$L` = `$l`); `-File x.ps1 -List a,b` passes one string (`Split-KitList`); short helper names
that are aliases (`r`, `rd`, `h`, `del`, `diff`: an alias beats a function and can delete files); `[IO.File]` resolves against the
process directory; `exit` in a dot-sourced file ends the caller; `SilentlyContinue` hides throws; native commands never throw
(`$LASTEXITCODE`); `-split` limit -1 = one element: no limit. Python: `encoding='utf-8'`, `shutil.which` for shims, timeouts. JS workflows: no `Date.now()` / `new Date()`,
LF only, every `agentType` a crew literal in the `agent()` call (lint AGENT-TYPE).

## Rule examples
Copy the block into `rules/<name>.md` (org-only: `rules/<name>.local.md`, in `localOnly`) and adapt it; a `paths:` rule loads only
when a matching file is opened.

### Database migrations (any tool)
```markdown
---
paths: ["**/liquibase/**", "**/db/migration/**", "**/Migrations/**", "**/migrations/**", "**/alembic/versions/**", "**/prisma/migrations/**"]
---
# Database migrations
- Only the id/timestamp range your brief assigns; never edit a merged migration; a rollback / down for every change the tool supports.
- Liquibase: the repo's file naming and include layout; append-only master conflicts: `python <kit>/skills/crafty/devtools.py keepboth <file>`;
  `crafty.ps1 check -Step migrations` = ISSUES 0 before every push.
- Flyway `V<range>__desc.sql` · Alembic: re-point `down_revision` after a rebase (one head) · EF Core / Prisma / Django: regenerate
  on top of the latest after a rebase, never a merge migration.
```

## Script header (every kit script; kit-lint SCRIPT-HEADER)
```powershell
<#
<file>: <purpose, one line>. Run from pwsh 7:
  & <kit>/skills/<skill>/<file> <verb> [args]
Verbs: <verb> <params> — <what>
Inputs: <config keys, files, env>. Outputs: <text / JSON with -Json / files>.
Exit codes: 0 ok · 1 problem found · 2 usage error.
Sections: L<n> <name> · ... (kitbag.py sections --fix writes it)
#>
#Requires -Version 7
```

## Audit report
Saved to `<runtime>/logs/kitty-audits/<run>.md` (kitty step 9).
```markdown
# Kit audit <run> (<date>, <commit>, branch kit/<run>)
## Result
- <N> fixed (<commits>), <N> proposed, <N> ASK, <N> rejected · lint 0 · tests ok · org terms 0 · docs <n>/<cap> · plumbing <n>/<cap> · max start <n>
## ASK
- `<file> <key>`: <why> (never values)
## Findings
| # | Severity | Where | Problem (evidence) | Status |
|---|---|---|---|---|
## Improvements · kit.local.json additions · Next audit
```
