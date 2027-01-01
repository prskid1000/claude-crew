# Features and switches
Sections: L10-17 How to set a switch · L19-26 Coordination · L28-30 Build, test and deploy · L32-57 Guard ·
  L59-70 Notes, resources, dashboard and adapters · L72-78 Roles · L80-88 Modes · L90-188 Switches ·
  L190-208 Switches outside the settings catalog

Every on / off, mode and adapter switch, by area; numbers live in `skills/crafty/references/configuration.md` and
`bossy.py param show`. The setup interview reads "Roles", "Modes" and "Switches" at run time, so editing a row changes its
questions; lint `SET-FEATURE` keeps rows and settings in step.

## How to set a switch
- **View:** `kitbag.py settings explain <key>` (each layer's value and the winner); search: `settings list --q "<words>"`.
- **Set:** `kitbag.py settings set <key> <value> [--level user|machine|org|project] [--decision <id>]` or the dashboard;
  `settings reset <key>` restores the default.
- **Layers** (order and locks: SETUP.md "Org layer"): `org` is the team's, `user` yours, `machine` this computer.
- **Class:** a is free; b needs `--decision <id>` to turn off; c is fixed. `holdMerge` and `deploy.*` are org only.
- **Work modes** set several switches at once: `settings mode use <mode>` (built-ins `autonomous` (default), `tdd`, `bdd`,
  `spec-driven`, `code-review`, `qa-gated`, plus "Modes"; `settings mode list | show <name>`).

## Coordination
- **Crew models** (`models.mode`, `models.runOn`): `local` and `mixed` need a local model server (`models.local.*`,
  `crafty.py local`), else local starts are refused. A local step that fails (server down, no seat, deadline, a reply its
  schema rejects) reruns on the cloud; supervise raises one WATCH an hour.
- **Standing rules** (`decide.neverAuto`): a saved owner answer answers the same question later (`bossy.py decide rules`,
  `-Revoke <id>`), never for deploy, data, prod or customer questions. A practice seen on 2 or more days joins the daily
  ask: a yes saves a note, a no is never asked again.
- Crew roles, skills and workflows have no off switch; a step's switch skips a role.

## Build, test and deploy
`kitbag.py flow --steps dev|test` prints the step order your layers give; each step has one key, used on every route.
Gates and prechecks: `warn` prints, `block` stops. Who may start a deploy: `skills/opsy/references/deploys.md`.

## Guard
`guard_client.py` (a PreToolUse hook; SETUP.md "Wiring") checks every Bash, PowerShell, Edit, Write, Read, Grep, Monitor and
Agent call. It blocks what can do harm; a style, size or guess rule never blocks: the call runs, cut or fixed where that is
safe, with at most a short hint. `steps.guard.<rule>` turns one rule off; secrets, deployed-env and large-writes are fixed on.
- **Blocked:** private files, writes and client logins on staging or production, a deploy or merge without a person's word,
  ending a process the call did not start, git stash and destructive git on a shared checkout, a heavy build outside the
  memory gate, bulk data, opening a file on the screen, a write into a main checkout or outside the workspace, a shell
  command that does not parse, a workflow step's wait that would end the step early.
- **Base tools** (`guard.baseTools.<class>`: `on` denies, `warn` cuts or hints, `off`): `kill` and `agent` default to `on`,
  `monitor` and `bigdiff` to `warn`. `kill`: only a pid, job or named container the call itself started or names; never a
  name, pattern, list or typed pid, also in inline code and the agent's own scripts (a pid a Python script reads from a
  file is not checked).
- **Long output:** in bypass mode a long Read, cat, grep, ls, find or git diff runs cut and tells how to see the rest, and a
  long foreground wait gets the capped timeout or the background. A Grep with no `head_limit` is cut in every mode.
- **Private files** (AGENTS.md "Secrets"; `_kit/private_files.py`): the coordinator and kitty read all, told by the hook
  payload's agent fields alone. Every other agent: the login store is refused; a file with secrets (`.env`, keys,
  credentials; a `*.local.*` or secret-named file whose text holds one, unsure counts) is refused to Edit, Write and
  shell commands, and Read or Grep runs on its masked view; a `*.local.*` without secrets is open. A folder Grep leaves such
  files out. Only those two start a kitty or a Claude Code session; a session started from an agent's shell has no such right. Free: ls, test, stat, rm, wc, git status / add / rm, a write with `>`, `ssh -i`, a name in a todo, note or
  message. `crafty.py env show | set` (`-FromStore`, `-FromFile`), `env drop -Lines <a-b>` (comment lines of an env file in the caller's own worktree), `crafty.py diff`: masked. A `git diff`, `show`, `log -p` or
  `stash show -p` whose patch holds such a file is refused. Not covered: a file name or commit computed at run time. A
  Python or Node script git does not track that opens one by a literal path is refused
  (not: through a module it imports, a shell script, `uv run`, `python -m <own module>`).
- **Write places** (`guard.layout`): an agent's write into `.runtime` / `.state` outside its named place is noted (`warn`)
  or refused (`block`). `guard.writeRoots` adds folders agents may create files in.
- **Env flags:** see "Switches outside the settings catalog".

## Notes, resources, dashboard and adapters
- Notes (README "Memory and notes"): `note save --when <key>=<v>` loads a note only while that setting holds.
- The build gate, leases (env lanes, browser tabs, phones), the worktree pool and disk care have no switch; their numbers
  are learned (`bossy.py param show`). `repos[].poolSize` 0 turns the pool off for one repo.
- The dashboard (`127.0.0.1:<dashboard.port>`) has fixed sections; `supervise.osTimer` off: the server starts only from a
  session (`bossy.py heartbeat install | uninstall`).
- Each adapter runs only when config selects it; `kitbag.py parity` lists gaps per verb. An unset `gitHostType` is guessed
  from `gitHost`. `tracker.type: none` turns `steps.tracker.*`, `steps.tags.*` and the tracker doc gates into no-ops.
- Phones (`devices.type`): `none` -> `phoney.py` verbs refuse and app checks are NOT_TESTED; `ios` needs macOS. Set it per
  machine (`--level machine`), then `bossy.py setup -Check`.
- Local env: `localEnv.envs` defines the envs devy tests on (`skills/envy/references/reference.md` "Config"); each repo's
  `repos[].localTest` (required, optional, none) and `localFallback` (ci, unit) decide the proof.

## Roles
| Role | Uses |
|---|---|
| `dev` | dev flow: /buildy, devy, local env, worktrees, MRs |
| `test` | QA flow: /testy, pokey, phones, test envs |
| `ops` | deploys: opsy, deploy words, watchy windows |
| `lead` | every flow: routing, deploy words, decisions, kit upkeep |

## Modes
How much a person approves (personal level, `settings mode use`). A mode never changes an org-locked key, and deploys
always wait for a word.

| Mode | Means |
|---|---|
| `manual` | the agent proposes, you approve each step: branch tests and MR review by you, merges, tracker moves, decisions |
| `semi-auto` | agents code, test and raise MRs; you approve merges, promotions, closes and decisions |
| `autonomous` | the layers' values (default): everything runs without pauses except deploys and decision pauses |

## Switches
Sorted by area; in Values the default comes first.
- **Roles:** the roles asked about it (`all` is every role).
- **Needs:** asked only while each holds: `key=value`, `key!=value`, or `key` (set, and not off / none / false / empty).
- **Modes:** `<mode>: <value>` per preset; a mode not named keeps the layers' value.

| Key | Area | Values | Layer | Effect | Roles | Needs | Modes |
|---|---|---|---|---|---|---|---|
| `models.mode` | coordination | cloud / local / mixed | machine | where agents run | all | | |
| `models.local.overflow` | coordination | cloud / wait | machine | mixed mode, local seats full: the cloud, or wait and exit QUEUED | all | `models.mode!=cloud` | |
| `testing.cadence` | coordination | end / step | org | kitty tests kit changes once at the end or after each change | lead | | |
| `decide.neverAuto` | coordination | [] / [regex words] | org | questions that never get or use a standing rule (`.` = every one) | lead | | manual: `[.]` · semi-auto: `[.]` |
| `tests.policy.kit.on` | coordination | true / false | org | kit test policy: coverage, gap check; off = name picks only | lead | | |
| `lint.refLegacy` | coordination | true / false | org | lint REF-LEGACY on legacy script names | lead | | |
| `steps.dev.spec` | build | current / by-size / spec-first | org | when briefy writes a spec | dev, lead | | |
| `steps.dev.tests` | build | after / test-first / bdd | org | test order; bdd needs spec-first | dev, lead | | |
| `buildy.grouping` | build | area / task | org | one agent and MR per area or per task | dev, lead | | |
| `steps.dev.localPerson` `steps.dev.reviewPerson` | build | off / on | user | a person tests the branch / reviews the MRs before merge | dev, lead | | manual: on |
| `steps.dev.review` | build | blocking / advisory / off | org | revy blocking findings get fix rounds or become Follow-ups (class b) | dev, lead | | |
| `steps.dev.ci` | build | with-review / before-review / off | org | MR pipeline during review, its own fix round first, or no wait (class b) | dev, lead | | |
| `steps.dev.debate` | build | once / always / off | org | rechy debate before a split owner ask | dev, lead | | |
| `steps.dev.followUps` | build | on / off | org | should-fix findings into the MR Follow-ups | dev, lead | | |
| `steps.dev.merge` | build | auto / mr-only | org | agents merge, or only raise MRs (class b) | dev, lead | | manual: mr-only · semi-auto: mr-only |
| `holdMerge` | build | [] / [repos] / true | org | repos whose MRs a person merges | dev, lead | `steps.dev.merge=auto` | |
| `steps.dev.gate.promote` `steps.dev.gate.merge` `steps.dev.gate.finish` `steps.dev.gate.bugFix` `steps.dev.gate.mrBody` | build | block / warn / off | org | one process gate each: promote, merge, finish, bug fix, MR body (class b) | dev, lead | | |
| `steps.dev.precheck.TITLE` `steps.dev.precheck.SECTIONS` `steps.dev.precheck.PROSE` `steps.dev.precheck.HOW-TESTED` `steps.dev.precheck.UI` `steps.dev.precheck.DOCS` `steps.dev.precheck.LINKS` `steps.dev.precheck.EOL` `steps.dev.precheck.SCOPE` `steps.dev.precheck.ID-COMMENT` `steps.dev.precheck.SECRET` `steps.dev.precheck.LINT` `steps.dev.precheck.BODY-LINES` `steps.dev.precheck.DEFAULTS` | build | block / warn / off | org | one precheck code each (`devtools.py precheck`; HOW-TESTED, DOCS, SCOPE, DEFAULTS: class b) | dev, lead | | |
| `steps.docs.testing-doc` `steps.docs.testing-ai` `steps.docs.goals` | build | on / off | user | off: ungated | dev, test, lead | | |
| `steps.dev.precheck.TRACKER` | build | block / warn / off | org | the body links the tracker task | dev, lead | `tracker.type!=none` | |
| `steps.dev.precheck.COMMITS` | build | block | kit | WIP commits, message rules, commit marker (class c, fixed) | dev, lead | | |
| `steps.dev.local` | build | block / warn / off | org | a passing local loop on the current code (class b) | dev, lead | | |
| `steps.dev.precheck.BEHIND` | build | off / warn / block | org | branch conflicting with its target | dev, lead | | |
| `steps.dev.proof` | build | block / warn / off | org | passing proof per testing goal (class b) | dev, lead | | |
| `steps.dev.learn` `steps.dev.cleanup` `steps.dev.impactMap` | build | on (learn: auto) / off | org | run-end lesson signals, cleanup; impact map before a commit | dev, lead | | |
| `steps.deploy.intestSweep` | build | on / off | org | supervise moves deployed tasks to inTest | ops, lead | | |
| `steps.dev.mr` `steps.dev.spike` `steps.dev.disputes` `steps.dev.reviewData` | build | on / off | org | MR (off: no review, CI, merge), spike, disputes, migration review (mr, reviewData: class b) | dev, lead | | |
| `steps.test.report` `steps.test.comment` `steps.test.dataCleanup` | test | on / off | org | QA report, result comment, data cleanup (default off) (report, comment: class b) | test, lead | | |
| `steps.learn.lessons` `steps.learn.notesFold` `steps.learn.kitFix` `steps.learn.practice` `steps.notes.inject` `steps.notes.liveInject` | kit | on / off | org | retro notes, folds, kit fixes, practice capture; notes at start, mid-run | lead | | |
| `steps.context.protect` | kit | on / off | org | before a compaction what the summary must hold, after it task, messages and missing ids put back | lead | | |
| `steps.context.pieces` | kit | on / alternate / off | org | role, kind and step lines before a compaction; alternate (default): every second agent, to compare in `bossy.py compact check` | lead | | |
| `steps.guard.base-tools` `steps.guard.full-tests` `steps.guard.agent-id` `steps.guard.runtimes` `steps.guard.script-faults` `steps.guard.secrets` `steps.guard.deployed-env` `steps.guard.large-writes` `steps.guard.owner-word` | kit | on / off | org | a guard rule each; the first 3 class b, the last 4 fixed | lead | | |
| `build.mavenOffline` | build | false / true | machine | Maven `-o` when `~/.m2` exists | dev, lead | | |
| `testing.strategy.bug` | test | regression / full / scenario / smoke | org | test plan for bugs | test, lead | | |
| `testing.strategy.feature` | test | scenario / full / regression / smoke | org | test plan for features | test, lead | | |
| `testing.strategy.default` | test | full / scenario / regression / smoke | org | test plan for other kinds | test, lead | | |
| `testing.riskFloor` | test | on / off | org | own checks for risky items (class b) | test, lead | | |
| `testing.missingValueCase` | test | off / on | org | a case with an optional value left out | test, lead | | |
| `steps.test.verify` | test | on / off | org | independent re-test of each FAIL (class b) | test, lead | | |
| `steps.test.noteAudit` | test | on / off | org | audit of pass-with-note checks | test, lead | | |
| `steps.test.strongRetry` | test | on / off | org | one stronger retry of untested checks | test, lead | | |
| `steps.test.retestUntested` | test | on / off | org | one more round when over qa.retestShare (25%) came back NOT_TESTED | test, lead | | |
| `steps.test.cleanup` | test | on / off | org | run-end cleanup step | test, lead | | |
| `steps.test.learn` | test | on / auto / off | org | run-end lesson signals | test, lead | | |
| `process.humanDocUiOnly` | test | true / false | org | human testing docs: screen clicks only | test, lead | | |
| `testTraffic.mark` | test | true / false | org | kit requests name their sender | test, lead | | |
| `process.qaResult.fail` | test | role / reopen / none | org | status after failed QA: failedTesting, inProgress or unchanged | test, lead | | |
| `process.qaResult.newDefect` | test | items / none | org | new defects: same feature: QA<n> Items on the tested task, another feature: its own top-level [Bug], linked to the tested task; or none | test, lead | | |
| `deploy.trigger` | deploy | owner / ask | org | who starts a deploy | ops, lead | | |
| `deploy.triggers` | deploy | {} / {env or repo: auto} | org | a standing deploy word | ops, lead | | |
| `deploy.hold` | deploy | unset / [envs] | org | envs never asked or deployed | ops, lead | | |
| `steps.dev.deployRequest` | deploy | on / off | org | merged MRs recorded as pending deploys (class b) | ops, lead | | |
| `deploy.schedule.mode` | deploy | auto / parallel / serial | org | deploy order; `kitbag.py settings explain deploy.schedule.mode` | ops, lead | | |
| `deploy.ssh.sudo` | deploy | false / true | org | remote commands through `sudo -n` | ops, lead | | |
| `guard.layout` | guard | warn / block | org | writes outside the named runtime and state places | lead | | |
| `memory.keepDefault` | memory and notes | false / true | user | Claude Code auto memory | all | | |
| `params.learning` | memory and notes | on / shadow / off | org | learned tunables used, shown or off | lead | | |
| `steps.watch.flags` | dashboard | on / info / off | user | supervise WATCH flags | lead | | |
| `steps.watch.parity` | dashboard | off / on | org | an ACT for adapter parity gaps | lead | | |
| `supervise.osTimer` | dashboard | unset / true / false | machine | the OS heartbeat timer | all | | |
| `kitMirrors` | mirrors | unset (every remote) / [remotes] / [] (none) | machine | remotes pushed fast-forward from origin/main after each land | lead | | |
| `gitHostType` | adapters | unset / github / gitlab / bitbucket / azure / gitea / command | org | git host adapter | dev, ops, lead | | |
| `ci.type` | adapters | host / jenkins / command | org | CI adapter | dev, ops, lead | | |
| `tracker.type` | adapters | none / command / clickup / jira / linear / youtrack / azure / github / gitlab | org | tracker adapter | all | | |
| `launch.pullWhileLive` | kit | false / true | org | pull with runs live | all | | |
| `tracker.mineOnly` | adapters | true / false | user | sweeps keep only your tasks | all | `tracker.type!=none` | |
| `steps.tracker.inProgress` | adapters | on / off | org | agents set in progress | dev, lead | `tracker.type!=none` | manual: off |
| `steps.tracker.review` | adapters | on / off | org | agents set in review | dev, lead | `tracker.type!=none` | manual: off |
| `steps.tracker.failedReview` | adapters | on / off | org | agents set failed review | dev, lead | `tracker.type!=none` | manual: off |
| `steps.tracker.promoted` | adapters | on / off | org | agents set promoted (class b) | dev, lead | `tracker.type!=none` | manual: off · semi-auto: off |
| `steps.tracker.inTest` | adapters | on | kit | agents set in test after a recorded deploy (class c, fixed) | lead | `tracker.type!=none` | |
| `steps.tracker.failedTesting` | adapters | on / off | org | agents set failed testing | test, lead | `tracker.type!=none` | manual: off |
| `steps.tracker.closed` | adapters | on / off | org | agents set closed (class b) | test, lead | `tracker.type!=none` | manual: off · semi-auto: off |
| `steps.tags.kind` | adapters | off / on | org | kind tags on tasks | lead | `tracker.type!=none` | |
| `steps.tags.area` | adapters | off / on | org | area tags on tasks | lead | `tracker.type!=none` | |
| `steps.tags.product` | adapters | off / on | org | product tags on tasks | lead | `tracker.type!=none` | |
| `steps.tags.repo` | adapters | off / on | org | repo tags on tasks | lead | `tracker.type!=none` | |
| `steps.tags.flow` | adapters | off / on | org | the flow=dev-env tag (class b) | lead | `tracker.type!=none` | |
| `reports.type` | adapters | markdown / html / command / gdocs / pdf / confluence / notion | org | where reports go | all | | |
| `docs.<kind>.code` | adapters | none (tracker texts) / ref (MR, chat, owner) / block (briefs, specs, runbooks) | org | code allowed in that text kind | lead | | |
| `docs.diagram` | adapters | image / source | org | diagrams rendered or raw | lead | | |
| `media.vidy.docTarget` | adapters | report / file | org | vidy doc: `reports.type` or a Markdown file | all | | |
| `media.vidy.attach` | adapters | item / none | org | doc linked on task and MR, or only returned | all | | |
| `docs.codeSink` | adapters | attach / drive / none | org | where `tracker attach` puts code files | lead | | |
| `secrets.store` | adapters | file / env / keychain / command | machine | test login and secret backend | all | | |
| `migrations.tool` | adapters | none / an adapter | org | migration adapter | dev, lead | | |
| `devices.type` | phones | none / android / ios | machine | phone lanes for app checks | test, lead | | |
| `devices.snapshotSave` | phones | false / true | machine | emulator rewrites its snapshot on close | test, lead | `devices.type!=none` | |
| `steps.dev.localOnFail` | local env | hold / ask | org | after failed local rounds: Draft MRs or an owner ask | dev, lead | `localEnv.envs` | manual: ask · semi-auto: ask |
| `steps.dev.localStrong` | local env | on / off | org | one more round on a stronger model | dev, lead | `localEnv.envs` | |
| `localEnv.idle.enabled` | local env | true / false | org | stop a service nobody holds after its idle time | lead | `localEnv.envs` | |

## Switches outside the settings catalog
| Switch | Values | Where | Effect |
|---|---|---|---|
| `guard.baseTools.<class>` | on / warn / off | any layer | base-tools guard per class (Guard) |
| `tracker.caps.<cap>` | true / false | org | one tracker capability (checklist, commentEdit, commentDelete, statuses, move, attach) |
| `formats.<kind>.blocks[].off` | false / true | org | one block of a generated document |
| `KIT_GUARD_BYPASS=1` | env | owner's shell | a crashed guard lets calls through (owner only, while it is fixed) |
| `KIT_GUARD_WARM=0` | env | shell | the guard runs its plain path, no warm server |
| `KIT_LIVE_EDIT=1` | env | one command | allows an edit in the live kit clone |
| `KIT_NO_TASK=<reason>` | env | one command | an MR command with no tracker task (logged) |
| `KIT_IMPACT_OK=<decision id>` | env | one push | skips the kit impact tests on an owner decision answered yes |
| `KIT_TRACKER_TYPE`, `KIT_REPORT_TYPE`, `KIT_MODEL_MODE`, `KIT_LOCAL_BASE_URL` | env | shell | override `tracker.type`, `reports.type`, `models.mode`, `models.local.baseUrl` |
| `KIT_TRACKER_DRYRUN=1`, `KIT_NO_OUTBOX=1` | env | shell | tracker writes printed only; no retry queue for lost writes |
| `KIT_BROWSER_ENGINE` | env | shell | browser engine for `lib/browser.py` |
| `KIT_SERVE=0` | env | shell | no dashboard server start |
| `KIT_GUARD_BASETOOLS=on\|warn\|off` | env | shell | one mode for every base-tools class (tests) |
| `KIT_DOC_GATE=1` | env | shell | tracker doc gates run even with `tracker.type` none (tests) |
| `KIT_ALLOW_RUNTIME_DELETE=1` | env | one command | the guard allows a delete under `.runtime` |
| `KIT_OFFLINE`, `KIT_KEEP_DAEMONS` | env | shell | recovery skips network calls; cleanup keeps scratch DB daemons |
