# Kit state (`.state/` durable, `.runtime/` disposable)
Sections: L7-16 Rules · L18-25 Indexes · L27-85 Inventory · L87-133 Artefacts

Readers: kitty, revy (kit), task agents (Indexes).
Paths: `kit.example.json` `_paths`; schemas: the Inventory (`kitbag.py state lint`; BAD = supervise WATCH).

## Rules
- **One file per key** (task, session, decision, run, publish key); a shared map: one owning writer.
- **Writes:** `state_write`: temp + move, `schemaVersion`, `updated`, `holder`; read-modify-write inside `locked()`. Log
  lines: kitlog only.
- **Reads:** `state_read`: `None` when missing or broken; unknown fields kept.
- **Times:** `kit_stamp` (UTC ISO ms), never in a name; readers accept older forms.
- **Ids:** stable, file-safe; task = tracker id; names: `kitbag.py naming next name <kind> <topic>` (<= 12 chars, tie -2).
- **Change a schema:** bump `v<n>` in its row and the writer; readers accept `n-1`. New file: a `_paths` name + a row.
  Deleting state in use: owner decides.
- **Lifecycle:** `.runtime` ages by `_paths.keep`; `.state` trims Inventory logs only (age, size), deletes `tracking.json.migrated`.

## Indexes
- `.state/tasks/<id>.json`:
  - `track` (`bossy.py track`: MRs in merge order, mergeAfter, onMerged, done, `removed[]`, `routes[]`).
  - `docs.<kind>` (url, key, type: `devtools.py doc --key <id>:<kind>`); `comments.<kind>` (`tracker comment -Kind`).
  - `envRuns[]` (env, run, code, pass, fail, notTested, doc: `pokey.py finalize`); `cases`.
  - `rollup` (`lib/task_rollup.py`; a parent: sections, milestones, `parentClosed`, `closedByRollup`, `closeHold`).
  - Items: `itemIds` / `itemsFrom` / `itemsSig` / `itemsFinal`; `itemsDropped` (`track forget-item`); `itemsOpenMrs`; `heldNote`.
- `<qa run>/index.json`: `items.<code>` -> tasks, doc, pubKey, pass, fail (`pokey.py finalize`); build run: `waves`.

## Inventory
Schema: `<form>[=<glob>] v<n>: <required keys> [+ <allowed keys>]` (another key = drift, BAD); a `<name>:<part>` row =
another file kind there. Forms: json, dir (one JSON per key, default `*.json`), jsonl (last line checked), text; v0 = no schemaVersion.

| Name | Owner | Schema | Lifecycle |
|---|---|---|---|
| `tasks` | `_kit.jsonio.update_tracking`, `devtools.py doc --key`, `pokey.py finalize` | `dir v1: task` | keep |
| `tracking` | none (legacy) | `json v0: tasks` | until in `tasks` |
| `automerge` | `devtools.py merge`, `bossy.py track run` | `json v1: refs` | an entry until its MR merges |
| `mr-ignore` | `bossy.py track ignore` | `json v1: mrs` | keep |
| `published` | `devtools.py doc --key`, `crafty.py tracker create -Key` | `dir v1: key` | keep |
| `desc-backups` | `Set-TrackerDescription` | `text v0` | newest 10 per task |
| `wip-patches` | `wt release` | `text v0` | until applied |
| `param-state` | `_kit.params` | `json v0: byKey` | keep (raw obs 14 d, hourly sketches 90 d) |
| `params-changes` | `kitlog` (`Write-KitParamChange`) | `jsonl v0: at key ctx` | keep (append-only) |
| `logs-summary` | `kitlog` (`Invoke-KitLogTrim`) | `jsonl v0: at stream period n` | keep |
| `outcomes` | `kitlog` (`lib/outcomes.py`: supervise, `learny prep`) | `jsonl v0: at task stage` | keep (append-only) |
| `standing-rules` | `bossy.py decide rules`, `decide answer` (its ask) | `json v1: rules` | keep (approved ones -> `rules/standing-rules.local.md`) |
| `forgotten` | `kitbag.py forget` | `text v0` | `forget --purge` |
| `naming` | `kitbag.py naming` | `json v1` | keep |
| `local-bench` | `localbench.py` | `dir v0` | keep |
| `local-fallbacks` | `lib/local_model.py` | `jsonl v0: at unit why` | 30 d |
| `pool-usage` | `lib/wt_pool.py` | `json v1: repos` | keep (samples 7 d) |
| `disk-writes` | `bossy.py supervise` | `jsonl v0: at m k o + d` | 35 d |
| `kit-tests-db` | `kitlib/tests/mysqld.py` | `json v0: server port key holders` | keep |
| `kit-tests-history` | `kitbag.py tests` | `jsonl v0: at tr k a x + s c n` | age |
| `kit-tests-compare` | `test_compare.py` | `dir v0` | keep |
| `outcomes-sweep` | `lib/outcomes.py` | `text v0` | 30 d |
| `signals` | `bossy.py learn` | `jsonl v0: at skill kind text + run script verb ref source id` | `logs.keepDays`, then `logs-summary` (retired: kept) |
| `notes` | `kitbag.py note` | `dir v0` (`pending/`, `org/`, `project/<p>/` without an org layer, `user/`, `machine/`, `use.json`) | keep |
| `decisions-log` | `kitlog` | `jsonl v0: at` | `logs.keepDays`, then `logs-summary` |
| `deploy-log` | `kitlog` | `jsonl v0: at` | `logs.keepDays`, then `logs-summary` |
| `scope-log` | `kitlog` | `jsonl v0: at` | `logs.keepDays`, then `logs-summary` |
| `leases` | `kitlog` | `jsonl v0: at event kind` | keep, capped |
| `outbox` | tracker writes | `jsonl v0: at` | until replayed |
| `audit` | `kitlog` streams | `text v0` | 30 d |
| `last-retro` | `bossy.py learny done` | `text v0` | keep |
| `retro-ledger` | `learny`, `learn -Fixed` | `jsonl v0: id src sig status + n w first last again retro verdict judgedAt ref` | `logs.keepDays` |
| `last-kitty-audit` | `kitbag.py audit stamp` | `text v0` | keep |
| `pauses` | `bossy.py pause / resume` | `dir v1: at run state` | keep |
| `programs` | `bossy.py program` | `dir v1: updated` | keep |
| `browser-ports` | `lib/browser.py` | `json v0` | keep |
| `owner-apps` | `bossy.py supervise` | `json v0` | keep |
| `runtimes` | `crafty.py runtime`, `land` | `dir v0` | keep |
| `locks` | `_kit.gate` (`repos[].exclusiveTests`) | `json v0: held waiting` | keep |
| `board` | `bossy.py board` | `dir v1: agent session run beat status` | 14 d |
| `live-sessions` | `bossy.py health` | `dir v1: session holderPid` | `board.rowHours` |
| `launches` | `bossy.py launch`, workflows (`args-*`) | `dir=self-*.json v1: script run args` | 3 d |
| `agents` | `crafty.py checkpoint` | `dir=*/resume*.json v1: agent run steps` | 7 d |
| `decisions` | `bossy.py decide` | `dir v2: id status question + kind run agent item options blocking contracts at task mrs answer by answeredAt recommend commit parentId gate source usedAt usedBy usedFor supersedes scopeId rationale ask branches noSpecChange statusBefore withdrawnAt withdrawnBy withdrawnWhy` | 14 d |
| `qa-runs` | `testy.js`, `pokey.py finalize` | `dir=*/index.json v1: run items` | 14 d |
| `qa-runs:run` | `pokey.py prepare`, `retest` | `dir=*/run.json v0: title runDir items + name label started kitDir tracker target mandate left lanes tester envLines localEnv envFixCycles webParallel apiParallel verify learn context contextFiles alsoTargets outOfScope runSettings devices skipClose driveParent instance` | 14 d |
| `qa-runs:results` | testy.js CHECKS_SCHEMA, `pokey.py results patch` | `dir=*/*/results.json v0: code checks + findings setup_changes data_created assumptions skipped handoff deviations` | 14 d |
| `qa-runs:held` | `pokey.py results hold` | `dir=*/*/held.json v0: code held at + envFix summary` | 14 d |
| `qa-runs:bugs` | `pokey.py finalize` | `dir=*/bugs.json v0: groups` | 14 d |
| `qa-runs:cells` | `pokey.py finalize` | `dir=*/*/cells.json v0` | 14 d |
| `waves` | `bossy.py report` | `dir v0: run` | 14 d |
| `supervise-state` | `bossy.py supervise` | `json v0` | 30 d |
| `live-steps` | `bossy.py supervise` | `json v0: at` | 30 d |

## Artefacts (drift guard)
Each agent-written kind (templates.md, run files): writer (renderer or `free: <who> (<plan>)`), place,
shape (`md <first-line regex>`, `todo <regex>` (`state todo` items), `json <keys>`, `any`; longest place
wins). Lint [ARTEFACT]: a kind with no row fails. `state lint`: an unlisted `.md` / `.json` in
`work/briefs|waves` or a QA run's folder = BAD; in `work/docs`, `work/agents/<id>/` or loose in `work/` = WARN.

| Kind | Writer | Where (runtime) | Shape |
|---|---|---|---|
| `skill` | free: kitty (kit) | — | — |
| `skill-step` | free: kitty (kit) | — | — |
| `agent` | free: kitty (kit) | — | — |
| `rule` | free: kitty (kit) | — | — |
| `reference` | free: kitty (kit) | — | — |
| `note` | `kitbag.py note save` | — | — |
| `wave-brief` | `devtools.py render wave-brief` | `work/briefs/*.md` | `md ^# (Wave brief\|Bugfix wave\|Contracts)` |
| `bug-brief` | `bossy.py bugbrief` | `work/briefs/*.md` | `md ^# Bug-fix brief:` |
| `resume-brief` | `crafty.py checkpoint`, `bossy.py recover` | `work/briefs/*.md` | `md ^# Resume brief:` |
| `handoff` | `crafty.py checkpoint -Brief` | `work/briefs/handoff-*.md` | `md ^# Resume brief:` |
| `testing-goals` | `devtools.py cases render` | `work/docs/*-goals.md` | `md ^# Testing goals:` |
| `testing-doc` | `devtools.py cases render` | `work/docs/*-human.md` | `md ^# Testing:` |
| `published` | `devtools.py doc` (kept copies) | `work/docs/*` | `any` |
| `testing-ai` | `devtools.py cases render` | `work/docs/*-ai.md` | `md ^# Testing doc \(AI\):` |
| `qa-report` | `pokey.py finalize` | `work/qa-runs/*/report.md` | `any` |
| `qa-run` | `testy.js`, `pokey.py results` (once, deltas by id) | `work/qa-runs/*/*.json` | `any` |
| `lead-notes` | `pokey.py prepare`, `lead-notes add` | `work/qa-runs/*/lead-notes.md` | `md ^# Lead notes:` |
| `video-analysis` | `pokey.py evidence doc` | — | — |
| `comment-video` | `pokey.py evidence doc` | — | — |
| `result-note` | `pokey.py finalize` (results.json cells) | — | — |
| `mr-title` | `devtools.py render` | — | — |
| `mr-body` | `devtools.py render` | `work/agents/*/*.md` | `md ^## Summary` |
| `commit` | `crafty.py wt commit` | — | — |
| `merge-commit` | `crafty.py wt commit` | — | — |
| `task-name` | `crafty.py tracker` | — | — |
| `task-description` | `crafty.py tracker` | — | — |
| `qa-result` | `pokey.py finalize` | — | — |
| `watch-<env>` | free: watchy (`crafty.py tracker comment -Kind watch-<env>`) | — | — |
| `milestone` | `bossy.py track rollup` | — | — |
| `decisions` | `bossy.py decide` | — | — |
| `decision-request` | `bossy.py decide` | — | — |
| `kit-report` | `bossy.py supervise`; free: kit audit | — | — |
| `retro` | `devtools.py render retro` | — | — |
| `runbook` | opsy step 7 (`doc fill runbook`; `devtools.py doc` checks it) | — | — |
| `final-report` | `devtools.py render final-report` (role JSON) | — | — |
| `owner-message` | free: the coordinator (`doc render owner-message`) | — | — |
| `spec` | free: the agent (renderer input: task, cases, MR spec) | `work/agents/*/*.json` | `any` |
| `resume` | `crafty.py checkpoint` | `work/agents/*/resume*.md` | `any` |
| `kitty-todo` | `kitbag.py state todo` | `work/agents/kitty/*.md` | `todo ^# ` |
