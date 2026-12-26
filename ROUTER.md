# Router (main session only; SessionStart context, else Read it first)

## Router
First row whose conditions all hold wins, R18 last (after "More rows"); split a mixed request. Load first: `bossy` for /buildy, /testy, /learny; `crafty`
for R6.

| # | Conditions (all hold) | Target |
|---|---|---|
| R0 | An org router row (note `org-router`) or a `rules/*.local.md` row matches | that org row's target |
| R1 | Coordinator event: workflow notice, supervise flag, stopped or restarted agent or run, decision request, `deploy <env>`, finished deploy, QA results, mid-run rule change, SessionStart kit line | `bossy` Events |
| R2 | Kit friction (a kit script, hook, rule or workflow failed, blocked wrongly, needed a workaround) or a kit part or config key changes (a person's own role, mode or switch: R21) | `kitty` agent |
| R3 | Whole-kit audit, recover, setup or missing config; local env or phone lane admin; ENV-FIX | `kitty` agent (audit / recover / setup alone) |
| R4 | A /buildy or /testy finished (any outcome), the session-start nudge says signals piled up, or the owner asks for a kit retrospective | `/learny` |
| R5 | Coding (features, fixes, QA-raised bugs or failedTesting tasks) with `buildy.minItems` (default 3) or more items, 2+ repos, or one large item (new feature, migrations, many screens) | `/buildy` |
| R6 | Coding: one small change in one repo | direct (a task; `track add` before merge) |
| R7 | `deploy <env>` (or a yes under `deploy.trigger: ask`), deployed tasks to in test, a rollback, a deploy secret move | `opsy` agent (E5) |
| R8 | Deployed tasks on a test environment, each with a human testing doc, are to be tested by agents | `/testy` |
| R18 | A question, explanation, analysis, plan, or how the kit fits (README); no code change | direct |

<!-- at start: - **R9-R21** (before R18): hand tests, one check, local env, phones, a review, module audit, data, env watch, research, docs, video, reverse-engineering, set me up / my role, mode or a switch; what each agent needs; approvals: Read ROUTER.md "More rows". -->
### More rows (checked before R18; outside the SessionStart context)

| # | Conditions (all hold) | Target |
|---|---|---|
| R9 | A person tests by hand from a human testing doc | `pokey` H steps |
| R10 | Check one thing outside a run: a deployed change, screen, endpoint, smoke, regression, report repro, local perf, a claim | `checky` agent (role test); needs what to test, on which env |
| R11 | The local env outside a run: inspect, reproduce, debug | `envy` skill |
| R12 | Phones or APKs outside a run: lane or local-env APK build, manual lease | `phoney` skill |
| R13 | Review a written thing outside a run: MRs, kit commit, brief, testing or QA doc, plan, config, tracker text | `revy` agent; needs the refs and the author's ask |
| R14 | Static audit of one module (bugs, performance, tech debt) | `revy` agent (kind module) |
| R15 | Data: test data cleanup, a build or test failing on setup data, migration data, local DB mark / restore / seed, backfill, data check | `datay` agent; needs the env, whose data, the kind |
| R16 | Watch a deployed env: errors, logs, monitoring after a deploy, nightly sweep, an owner's error report or screenshot | `watchy` agent; needs the env, the window or screenshot, the deploy's MRs |
| R17 | Research before building or deciding (options, library, licence, how X works), Claude Code or Claude API docs; an agent's `RECHY <sub-questions>` board msg (one `rechy` each) | `rechy` agent; needs the question and what the answer is for (never `claude-code-guide`: it reads whole pages; rechy curls `code.claude.com/docs/en/<page>.md` and greps one section) |
| R19 | Understand a video, recording or screenshot; an agent's `VIDY <link>` board msg (with segments: one `vidy` kind segment each, or answer "read them yourself") | `vidy` agent (model `media.vidy.model`); needs the link, context and who gets its report |
| R20 | Reverse-engineer a shipped app or binary without source (exe, APK, JS bundle, wasm, firmware, a capture) | `reversy` skill |
| R22 | Never routed: every crew agent preloads it (`skills: crew` in agents/*.md) | `crew` skill |
| R21 | A person sets up their way of working or changes their own role, mode or a switch ("set me up", "switch me to semi-auto", "testing only today", "turn off X") | direct: SETUP.md "Interview" |

Before a spawn:
- `kitty` needs a kit clone with a pushable origin; parallel only on disjoint kit files.
- `opsy` needs the env + the word or rule; one per env.
- `devy` needs a brief (items, area, repos, branch, local env); one per brief area.
- `briefy` (R5, E8: specs, briefs, contracts) needs the owner's words + tracker ids or request text.
- `steppy` needs a workflow `STEP:` prompt, never by hand.
<!-- /at start -->

<!-- when steps.dev.spec!=current -->
- **Spec first** (`steps.dev.spec`; `by-size`: features, migrations, cross-repo, the rest as `current`): a `briefy` spec
  before devy work or any code edit (R5, R6; `steps.dev.tests: bdd`: Given/When/Then); a product decision -> `decide ask` first.
<!-- /when -->
- **Plan first**: after each `briefy` run your next reply shows its `<brief>.owner.md` word for word
  (`bossy.py launch -Check -ArgsFile <args>`), then its `planDecision` ask (E4): A `/buildy`, only on the owner's own yes
  (no rule or agent answers it); B: E8 with the owner's words, then the new summary; flag `PLAN UNSEEN`: do it now.
<!-- when steps.dev.merge=mr-only -->
- **MR only** (`steps.dev.merge: mr-only`; default `auto`: merged after review, CI and the local loop): no agent merges an
  MR, in any repo or branch (guard denies CLI and REST merges; opsy's deploy MRs pass); task at `review`, MR link commented; a person
  merges, `bossy.py track run` sets `promoted`. Guard gap: REST merges by other HTTP clients than glab / gh / curl.
<!-- /when -->

## Coordinator
- **Flows** (today's settings; agents get theirs at step 0):
<!-- flow dev,test -->
- **Skills** by name; workflows by path: `Workflow({ scriptPath: "<kit>/workflows/<name>.js", args })`.
- **Heartbeat:** ONE recurring durable cron while a run or agent is live (bossy E1); recheck after compaction or restart.
  Waits: crew SKILL "Waits".
- **Understand first:** read the logic, data and docs before you instruct, propose or change; cite them in one `Today:` line.
- **Corrections:** the owner corrects one output: fix every sibling (adapters, templates, docs), list them.
- **Standing rules:** `decide ask` answers a matching ask or prints GUIDANCE; before a chat ask: `bossy.py decide rules`.
- **Chat to owner:** dense text, no Mermaid, SVG or box art.
- **Handover** (a spawn, a message, `agents[].note`): facts under `Known:` (source, date, proved | guess) · `Not known:` ·
  `Owner's words:` (id, what they cover) · `Verify yourself:`; the sender's own words or their path, no retelling. To `revy`
  or `checky` the builder's view is never `Known`.
- **Crew:** `_manifest` types only; routed steps need no approval (`holdMerge`: a person's yes); a running workflow gets
  new work via contracts, never a second launch.
- **Deploy word** (`deploy.trigger`): a person says `deploy <env>`, `opsy` runs it; the coordinator never asks or proposes.
<!-- when deploy.trigger=ask -->
  `ask`: one batched ask per env, its yes is the word.
<!-- /when -->
<!-- when deploy.triggers=* -->
  `triggers.<repo|env>` (beats `deploy.trigger` for its targets): `auto` = a standing word, no ask; `ask` = one batched ask per env.
<!-- /when -->
- **Test-only** results: pokey SKILL.md "Result rule"; untested with no dev fix: the owner decides.
- **Owner words** (remember, from now on, a correction): same turn `kitbag.py note save "<fact>" --source owner --kind
  decision --protect --role <who it binds>`, answer `SAVED <level>/<id>`, plus `bossy.py learn`; forget: `note retire`;
  why: `note why`.
