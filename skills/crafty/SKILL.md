---
name: crafty
description: "Load when: you write, fix, test or ship code in a repo of this workspace: as devy from a brief, or directly for one small change. Not when: you coordinate several agents -> bossy; you test deployed work on a test env -> pokey; you audit code without changing it or review someone's MRs -> revy agent."
---

**Load when:** changing code in a workspace repo: `devy` from a brief, or directly for one small change.
**Not when:** coordinating -> `bossy`; deployed work -> `pokey`; reviews/audits -> `revy`; local env admin -> `envy`.
**Hands off to:** `envy` (steps 2, 5), coordinator (merge, deploy), testers via human testing doc (step 6).
**Files** (every file in this folder; read or run each only at its step):

| File | Read / run at |
|---|---|
| `<kit>/LESSONS.md` | step 0 (`bossy.py learn -Read -Skill crafty`) |
| `templates.md` | "Writing standards" whenever you write; steps 4 and 6, D1 |
| `testing.md` | steps 2, 4-5 (impact map, proof per channel, tests: what, how, where, when) |
| `ship.md` | steps 6-9 (MR, docs, tracker, merge, deploy batch; rules Ship, Tracker, Publish) |
| `crafty.py` (`lib/dirs.py`, `lib/checkpoint.py`, `lib/host.py`, `lib/scope.py`, `lib/stack.py`, `lib/stack_presets.py`, `lib/container_tests.py`, `lib/wt_pool.py`, `lib/wt.py`, `lib/gate.py`, `lib/build_heap.py`, `lib/process_gates.py`, `lib/check_stamps.py`, `lib/supervise_report.py`, `lib/pipes.py`, `lib/prior.py`, `lib/runtimes.py`, `lib/local_model.py`, `lib/video.py`, `lib/guard.py`, `lib/guard_scripts.py`, `lib/guard_localenv.py`, `lib/check.py`, `lib/ts_typecheck.py`, `lib/liquibase.py`, `lib/android_sdk.py`, `lib/task_items.py`, `lib/tracker_verb.py`) | steps 1-5, CI wait (`pipes`), the PreToolUse hook (`guard`) |
| `guard_client.py`, `guard_server.py`, `kit_config.py`, `../_kit/*.py`, `adapters/*` | loaded by kit scripts (warm guard: SETUP.md "Wiring"); never by hand |
| `lint_changed.py` | PostToolUse hook: lint on the lines you just changed comes back at once; precheck LINT; never by hand |
| `devtools.py` | steps 6-7, rebase conflicts (`keepboth`) |
| `spec.py` | step 4: `check -Step test` runs it for a web project with no unit-test target |
| `spec.mjs` | step 4: spec.py runs it under node (ref-ok: stays JS, owner 2026-12-04) |
| `module-audit.md` | `revy` kind module (`devtools.py findings`) |
| `kit.example.json` | setup (`bossy.py setup -WriteLocal`; keys: docs/reference/configuration.md); `_paths`: every state path |
| `parity.json` | a new adapter verb (AGENTS.md "Parity"; `kitbag.py parity`) |
| `vocab.json` | built-in defaults (statuses, tracker vendor ids and links, testing docs); config overrides them |

## Steps (every devy; your brief wins where it differs)
```bash
D=<kit>/skills/crafty/crafty.py; O=<kit>/skills/bossy/bossy.py; L=<kit>/skills/envy/envy.py; P=<kit>/skills/crafty/devtools.py
python -X utf8 $O learn -Read -Skill crafty -Phase <code|local|ship: your PHASE> -Project <repos>   # 0. lessons (no PHASE: no -Phase)
python -X utf8 $D prior -Task <id> -Repo <repo>   # 0. FOUND: stop, tell the coordinator; reads: AGENTS.md "File inspection" (a file's facts once, then ranges)
python -X utf8 $O board join -Type <role> -Run <run> -Area "<area>" -Items "<ids>" -Claims <worktrees> -Contracts <brief>.contracts.md
python -X utf8 $D tracker status <task> inProgress
python -X utf8 $D wt lease -Repo <repo> -Task <task> -Agent <id> [-Target <t>] [-Scope '<globs>']; python -X utf8 $D wt sync -Dir <wt>   # 1. spec-first, by-size (ROUTER): no spec -> ask; pool slot <wt> = "worktree:"
#   2. INVESTIGATE (time-boxed), THEN edit (testing.md "Impact map"): logic, history, tests (disabled
#      too), callers across repos, screens / record types / states, the tester's path; a bug: REPRODUCE it locally (envy "Debug
#      locally"; cases `repro`; fixed on the deployed branch -> stop, report); `cases add` the map (wt commit refuses code without it)
#   3. code (Rules > Scope; a choice the task did not make -> D1 decision request)
#   4. FIRST: cases spec (doc schema cases-goals), human checks from the request (never the code), UI-driven:
#      devtools.py cases add <task> cases.json; automated tests (`testing.md`); each loop round: cases result / round, then
#      devtools.py doc "<title>" cases --key <task>:testing-ai --label "round <n>"
python -X utf8 $D check -Dir <wt>/<module>   # all code first, then: compile, typecheck, lint
python -X utf8 $D check -Dir <wt>/<module> -Step test -Tests "<names>" -Touched   # targeted + every test of the touched files
python -X utf8 $D check -Dir <wt>/<module> -Step migrations   # migrations touched: ISSUES 0
python -X utf8 $D wt commit -Dir <wt> -Spec mr.json   # hooks run
#   5. LOCAL TEST LOOP (envy SKILL.md "Local testing"): deploy, lease, run each goal on its channel (testing.md "Proof";
#      `devtools.py proof <task>` = 0 gaps); a failed goal or bug (yours, checky's) -> back to 3 (max 3 rounds; then FAIL
#      + failing goals); never BLOCKED for an env reason (D2); NOTICE "deploy of <svc> starting" -> pause checks until
#      "deploy done", re-run; 0 bugs, every goal met -> release -> 6
python -X utf8 $D checkpoint -Agent <id> -Run <run> -Step loop -Item <task> -Dir <wt> -Evidence "round <n> PASS"
#   6-9. ship (MR, docs, merge, deploy batch, leave): ship.md
```
- D1. **Decision pause** (AGENTS.md "Decision pauses"; design, data handling, migration strategy, UX):
  `python -X utf8 $O decide ask -Run <run> -Agent <id> -Item <item> -Question "<q>" -Options "A: <label> — <why>" "B: .."
  -Recommend <A|B> -Contracts <brief>.contracts.md` (`-Fyi`: no wait), stop THAT item (`needsDecision`), go on;
  the answer lands in the contracts file
  (`decide wait -Id <id>`). NO-WORD (`decide check`): wait or build only the brief text, never an open option. A standing
  rule fits (`decide rules`)? `-Rule <id> -Gate <its [gate]>` answers it, logged.
- D2. **ENV-FIX**: a local-env fix only the coordinator may do (`up`/`down`/`refresh`/`drop`, shared DB repair):
  `python -X utf8 $O decide ask -Kind envfix -Run <run> -Agent <id> -Item <item> -Question "<the fix>"`,
  stop THAT item (`needsEnvFix`), continue the others.
  `localTest` BLOCKED only for an owner decision or a remote-only dependency (`blockedKind`, `blockedReason`).
- D3. **Deferred** person's step, no code:
  `kind: people` (holds no promotion).
- No `localEnv` for your repo: step 5 = automated tests only; "local env: none" in MR and report. `repos[].localTest`
  `required` (default): the merge waits for a person's word (`localTest.decisionId`: the id your agent note names,
  copied exactly); `optional` / `none`: its `localFallback` (`ci`: green MR pipeline; `unit`: `check -Step test`),
  `checkpoint -Step loop -Evidence "fallback <ci|unit> PASS"`, report `localTest` NONE + `fallback`; merges on review + green CI.

**Rules**
- **Board:** `join` first (DUPLICATE -> stop, write nothing); `beat -Session <t> -Status "<doing>"` before builds
  and pushes; `check -Worktree <wt> -Session <t>` before each commit (claims it: cleanup keeps it; another writer -> stop,
  tell the coordinator); `leave` at the end.
- **Worktrees:** a fixed pool per repo (`pool.size`, `repos[].poolSize`; slots never deleted, caches warm): `wt lease` one
  per repo and branch (all busy: it queues), `wt release -Agent <id>` when done (uncommitted work becomes a WIP commit, or a
  patch file `wt lease -Branch` prints). A fix round, resume or handoff leases the same branch again (never shared); `wt
  new` only for env, deploy merge, kit. Deps-differ warning -> `-LinkFrom <target checkout>`; `wt sync` before editing,
  every push, merging.
- **Gate:** every build/test through `crafty.py check` (or `gate -Cmd "<cmd>"`); waits and kills are normal. Run it in
  the background (bounded, no stdin read, killed before `leave`), then Read its output (a 600 s foreground wait is
  denied). A gate still queued when you must stop: push, Draft MR `Not run: <gate>`, report NOT_MERGED. No dev
  servers by hand, at most one headless browser; phones only through `phoney.py acquire`; Docker / WSL / VMs:
  `crafty.py runtime use -Name <r>` first, `release` when done.
- **Builds** (75-450 MB each; WATCH past `gate.buildsPerHour`): the changed module and named tests only (`-Tests`,
  `-Touched`); no `-Step build` (the env builds its own); review fixes in one rebuild; a flaky test rerun alone; docs and
  MR text need none (`-Force` reruns unchanged sources).
- **Tests:** `testing.md` (ship, shape, place, run; reviewers check them).
- **Commits:** subject per `commitStyle` (default Conventional Commits) + any attribution trailer your harness or org
  asks for; `wt commit` only; never `--no-verify`, never type a hook's marker, never change shared git config or `git stash`.
- **Checkpoint** (crash, pause): at each step boundary
  `python -X utf8 $D checkpoint -Agent <id> -Run <run> -Step <worktree|commit|goals|loop|mr|review|ci|doc|tracker|merge>
  -Evidence "<sha|url|result>" -Dir <wt>`, and a WIP commit (`chore(wip): <step>`) after steps 1-5.
  `board join` prints CHECKPOINT: start there; verify the done steps, never redo them; keep an uncommitted diff.
  `board beat` prints KIT PAUSE (AGENTS.md "Pause"; a gate line `stopped by the kit: PAUSE`: checkpoint `-Next 'redo:
  <step>'`, never a fix round). At 80% of your budget: checkpoint, then HANDOFF as the beat says.
- **Big modules:** too big to read: spawn `rechy` (kind question: the question, the paths, "facts only, <= 30 lines":
  `file:line`, signatures, callers).
- **Scope:** your items, in the brief's area `paths` (`wt commit`, `mr`, `merge` refuse others unless the owner's `decide
  record -Gate scope` id, `-ScopeOk`); additive (optional fields, new params, flags); never remove features or inputs;
  DTOs not entities in APIs; foreign files: listed one-line hooks in `paths`; brief decisions are final, a NEW one -> D1.
- **Shared code** (helper, hook, service, formatter, validator, default, global style): every caller in the impact map;
  overrides opt-in; shared formatters keyed by field; a round-trip test; callers listed in the MR. A fix on one path: fix
  every other path that writes, serves or proxies the same data (siblings, other products, render paths) in the same MR;
  an API status-code change: delete stale known-bug blocks in its API / e2e specs too.
- **Text files:** Write creates, Edit changes (AGENTS.md "Base tools first"); pass file paths (MR, commit, test docs: specs).
- **Migrations** (any tool): only your assigned range; never edit a merged migration; a down / rollback for every change;
  append-only changelog conflicts: `python devtools.py keepboth <file>`; before every push `check -Step migrations` = exit 0
  (exit 5 = UNRUN: say so in the MR). Local env DB drift (a leftover table, a missing user): report it, never "fix" the
  shared DB by hand.
- **Evidence:** UI -> screenshots, backend -> `pokey.py api -Save` JSON (names: pokey SKILL.md "Evidence"); never production;
  a 404/405 on an endpoint that exists on the target branch = stale deploy, not a code bug.
- **Ship, Tracker, Publish:** ship.md; re-read `<brief>.contracts.md` and the brief's bottom before the local loop and
  every push.

A guard hook block names the right command.
