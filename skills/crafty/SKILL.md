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
| `<kit>/LESSONS.md` | step 0 (`bossy.ps1 learn -Read -Skill crafty`) |
| `templates.md` | "Writing standards" whenever you write; steps 4 and 6, D1 |
| `testing.md` | steps 2, 4-5 (impact map, proof per channel, tests: what, how, where, when) |
| `ship.md` | steps 6-9 (MR, docs, tracker, merge, deploy batch; rules Ship, Tracker, Publish) |
| `crafty.ps1` | steps 1-5, CI wait (`pipes`), the PreToolUse hook (`guard`) |
| `guard_client.mjs`, `guard_server.ps1` | the PreToolUse hook: a warm `guard`; `KIT_GUARD_WARM=0`: the plain path; a guard crash blocks the call (fail-closed), `KIT_GUARD_BYPASS=1` (owner only) lets it through; never by hand |
| `lib.ps1`, `kit-config.mjs` | dot-sourced by every kit script / imported by node ones; never by hand |
| `flagged.ps1` | run by `lib.ps1` / `envy.ps1` for calls pwsh would log; never by hand |
| `devtools.py` | steps 6-7, rebase conflicts (`keepboth`) |
| `adapters/*` | loaded by `lib.ps1` / `devtools.py`; a vendor one (tracker, git host, ci, report) only when config selects it |
| `spec.mjs` | step 4: `check -Step test` runs it for a web project with no unit-test target |
| `module-audit.md` | `revy` kind module (`devtools.py findings`) |
| `kit.example.json` | setup (`bossy.ps1 setup -WriteLocal`; keys: docs/reference/configuration.md); `_paths`: every state path |
| `parity.json` | a new adapter verb (AGENTS.md "Parity"; `kitbag.py parity`) |
| `vocab.json` | built-in defaults (statuses, tracker vendor ids and links, testing docs); config overrides them |

## Steps (every devy; your brief wins where it differs)
```powershell
$D = '<kit>/skills/crafty/crafty.ps1'; $O = '<kit>/skills/bossy/bossy.ps1'; $L = '<kit>/skills/envy/envy.ps1'; $P = '<kit>/skills/crafty/devtools.py'
& $O learn -Read -Skill crafty -Phase <code|local|ship: your PHASE> -Project <repos>   # 0. lessons (no PHASE: no -Phase)
& $D prior -Task <id> -Repo <repo>   # 0. FOUND: stop, tell the coordinator
& $O board join -Type <role> -Run <run> -Area "<area>" -Items "<ids>" -Claims <worktrees> -Contracts <brief>.contracts.md
& $D tracker status <task> inProgress
& $D wt lease -Repo <repo> -Task <task> -Agent <id> [-Target <t>] [-Scope '<globs>']; & $D wt sync -Dir <wt>   # 1. spec-first, by-size (ROUTER): no spec -> ask; a pool slot (<wt>: its "worktree:")
#   2. INVESTIGATE (time-boxed), THEN edit (testing.md "Impact map"): logic, history, tests (disabled
#      too), callers across repos, screens / record types / states, the tester's path; a bug: REPRODUCE it locally (envy "Debug
#      locally"; cases `repro`; fixed on the deployed branch -> stop, report); `cases add` the map (wt commit refuses code without it)
#   3. code (Rules > Scope; a choice the task did not make -> D1 decision request)
#   4. FIRST: cases spec (doc schema cases-goals), human checks from the request (never the code), UI-driven:
#      devtools.py cases add <task> cases.json; automated tests (`testing.md`); each loop round: cases result / round, then
#      devtools.py doc "<title>" cases --key <task>:testing-ai --label "round <n>"
& $D check -Dir <wt>/<module>   # all code first, then: compile, typecheck, lint
& $D check -Dir <wt>/<module> -Step test -Tests "<names>" -Touched   # targeted + every test of the touched files
& $D check -Dir <wt>/<module> -Step migrations   # migrations touched: ISSUES 0
& $D wt commit -Dir <wt> -Spec mr.json   # hooks run
#   5. LOCAL TEST LOOP (envy SKILL.md "Local testing"): deploy, lease, run each goal on its channel (testing.md "Proof";
#      `devtools.py proof <task>` = 0 gaps); a failed goal or bug (yours, checky's)
#      -> back to 3 until 0 open bugs (max 3 rounds; then FAIL + failing goals: a stronger round, then the
#      coordinator); never BLOCKED for an env reason (envy "Unblock yourself", D2); NOTICE "deploy of <svc> starting,
#      pause" -> stop checks until "deploy done", then re-run; 0 bugs, every goal met -> release -> 6
& $D checkpoint -Agent <id> -Run <run> -Step loop -Item <task> -Dir <wt> -Evidence "round <n> PASS"
#   6-9. ship (MR, docs, merge, deploy batch, leave): ship.md
```
- D1. **Decision pause**: about to change user-visible behaviour the task did not ask for (same-behaviour internal logic:
  no pause), or several valid paths (design, data handling, migration strategy, UX)? `& $O decide ask -Run <run>
  -Agent <id> -Item <item> -Question "<q>" -Options "A: <label> — <why>","B: .." -Recommend <A|B> -Contracts
  <brief>.contracts.md` (`-Fyi`: no wait), stop THAT item (`needsDecision`), go on. Answer: contracts
  file (`decide wait -Id <id>`); finish from it. NO-WORD (`decide check`) = no answer: wait or build only the
  brief text, never an open option. A standing rule fits (`decide rules`)? `-Rule <id>` answers it, logged.
- D2. **ENV-FIX**: a local-env fix only the coordinator may do (`up`/`down`/`refresh`/`drop`, shared DB repair): `& $O decide ask
  -Kind envfix -Run <run> -Agent <id> -Item <item> -Question "<the fix>"`, stop THAT item (`needsEnvFix`), continue the others.
  `localTest` BLOCKED only for an owner decision or a remote-only dependency (`blockedKind`, `blockedReason`).
- D3. **Deferred** person's step, no code:
  `kind: people` (holds no promotion).
- No `localEnv` for your repo: step 5 = automated tests only; "local env: none" in MR and report. `repos[].localTest`
  `required` (default): the merge waits for a person's word (`localTest.decisionId`); `optional` / `none`: run its
  `localFallback` (`ci`: green MR pipeline; `unit`: `check -Step test`), `checkpoint -Step loop -Evidence "fallback <ci|unit>
  PASS"`, report `localTest` NONE + `fallback`; it merges on review + green CI.

**Rules**
- **Board:** `join` first (DUPLICATE -> stop, write nothing); `beat -Session <t> -Status "<doing>"` before builds
  and pushes; `check -Worktree <wt> -Session <t>` before each commit (claims it: cleanup keeps it; another writer -> stop,
  tell the coordinator); `leave` at the end.
- **Worktrees:** a fixed pool per repo (`pool.size`, `repos[].poolSize`; slots `<repo>·<bird>`, never deleted, caches kept
  warm): `wt lease` one per repo and branch (all busy: it queues), `wt release -Agent <id>` when done (`bossy.ps1 release` does
  it too; uncommitted work becomes a WIP commit (hooks refuse it: a patch file, `wt lease -Branch` prints it),
  else the slot parks for that branch). A fix round, resume or handoff leases the same branch again (any free slot; two
  agents never share one). `wt pool` lists slots; `wt new` only for
  dedicated worktrees (env, deploy merge, kit). Deps-differ warning -> `-LinkFrom <checkout of the target branch>`; `wt
  sync` before editing, before every push, before merging.
- **Gate:** every build/test through `crafty.ps1 check` (or `gate -Cmd "<cmd>"`), never a build or test tool
  directly; waiting and killed builds are normal. Tool timeout 600000 ms, or `run_in_background` bounded
  (timeout or loop cap, no stdin read; killed before `leave`). A gate still queued when you must stop: push, Draft MR with
  `Not run: <gate>`, report NOT_MERGED. No dev servers by hand (the local env runs them), at most one headless browser; phones
  only through `phoney.ps1 acquire` (never `up`/`down`); Docker / WSL / VMs: `crafty.ps1 runtime use
  -Name <r>` first, `release` when done (the guard leases if you forget).
- **Builds** (75-450 MB written each; WATCH past `gate.buildsPerHour`): the changed module and named tests only (`-Tests`,
  `-Touched`); no `-Step build` (the env builds its own); review fixes batched into one rebuild; a flaky test rerun alone;
  docs and MR text need none (check skips unchanged sources; `-Force` reruns).
- **Tests:** `testing.md` (ship, shape, place, run; reviewers check them).
- **Commits:** subject per `commitStyle` (default Conventional Commits) + any attribution trailer your harness or org
  asks for; `wt commit` only; never `--no-verify`, never type a hook's marker, never change shared git config or `git stash`.
- **Checkpoint** (crash, pause): at each step boundary (worktree, commit sha, testing goals, loop round N + result, MR url,
  review round, CI result, testing doc url, tracker, merge) `& $D checkpoint -Agent <id> -Run <run> -Step <worktree|commit|goals|
  loop|mr|review|ci|doc|tracker|merge> -Evidence "<sha|url|result>" -Dir <wt>`, and a WIP commit (`chore(wip): <step>`) after
  steps 1-5. `board join` prints CHECKPOINT: start at that step; verify the done ones, never redo them; keep an uncommitted
  diff. `board beat` prints KIT PAUSE (AGENTS.md "Pause"; a gate line `stopped by the kit: PAUSE` = that build or test is
  not done: checkpoint `-Next 'redo: <step>'`, never a fix round). Phases (code + unit, local loop, ship): under 80% of your
  budget go on into the next one yourself; at 80% hand off: checkpoint, then HANDOFF as the beat says.
- **Big modules:** a module too big to read: spawn a short read-only reader (`rechy` kind question: the question, the
  paths, "facts only, <= 30 lines"); it returns `file:line`, signatures and callers, never file dumps.
- **Scope:** your items, in the brief's area `paths` (`wt commit`, `devtools.py mr / merge` refuse others; exception: owner's
  `decide record -Gate scope` id, `-ScopeOk`/`--scope-ok`); additive (optional fields, new params, flags); never
  remove features or inputs; DTOs not entities in APIs; foreign files: listed one-line hooks in `paths`;
  decisions in the brief are final, a NEW one -> D1.
- **Shared code:** a shared helper, hook, service, formatter, validator, default or global style: every caller in the impact
  map; overrides opt-in; key shared formatters by field; a round-trip test; callers listed in the MR.
  A fix on one path: grep every other path that writes, serves or proxies the same data (sibling services, other products,
  every render path) and fix them in the same MR. An API status-code change: grep the API / e2e specs for the
  endpoint and delete stale known-bug blocks in the same MR.
- **Text files:** Write creates, Edit changes (AGENTS.md "Base tools first"), pass file paths (MR, commit, test docs:
  specs). No throwaway scripts (owner 2026-12-01): a one-off job runs inline (`python -X utf8 -c`); a script file only
  when reused, multi-step logic, or over 8 lines.
- **Migrations** (any tool): only your assigned range; never edit a merged migration; a down / rollback for every change;
  append-only changelog conflicts: `python devtools.py keepboth <file>`; before every push `check -Step migrations` = exit 0
  (`repos[].migrations.check`, else the `migrations.tool` adapter; exit 5 = UNRUN: say so in the MR). Local env DB drift (a
  leftover table, a missing user): report it, never "fix" the shared DB by hand.
- **Evidence:** UI -> screenshots, backend -> `pokey.ps1 api -Save` JSON (names: pokey SKILL.md "Evidence"); never production;
  a 404/405 on an endpoint that exists on the target branch = stale deploy, not a code bug.
- **Ship, Tracker, Publish:** ship.md (steps 6-9); re-read `<brief>.contracts.md` and the brief's bottom before the
  local test loop and before every push.

**Learn:** something cost time, failed or worked well ->
`& $O learn -Skill crafty -Kind <kind> -Text "<what + fix>"`.
A guard hook block names the right command.
