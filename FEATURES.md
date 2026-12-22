# Features and switches
Sections: L14-28 How to set a switch · L30-47 Map · L49-61 Coordination · L63-69 Build · L71-78 Test · L80-88 Deploy ·
  L90-99 Guard · L101-107 Memory and notes · L109-111 Resources and gate · L113-118 Dashboard · L120-123 Mirrors ·
  L125-133 Tracker and host adapters · L135-138 Phones · L140-143 Local env · L145-151 Roles · L153-161 Modes ·
  L163-258 Switches · L260-278 Switches outside the settings catalog

Every kit switch, behaviour and adapter choice, by area. The setup interview (SETUP.md "Interview") reads "Roles", "Modes"
and "Switches" at run time, so editing a row changes its questions.
- **In scope:** on / off and mode keys, adapter and mode choices (`*.type`, `*.mode`, `*.trigger`, `*.store`, `*.tool`).
- **Out of scope:** numbers (timeouts, caps, sizes, thresholds) and `params.registry.json` keys (`bossy.py param show`).
- **Check:** lint `SET-FEATURE` makes sure each switch has a row and each row a setting. Details:
  `skills/crafty/references/configuration.md`.

## How to set a switch
`kitbag.py` means `python -X utf8 <kit>/kitlib/bossy/kitbag.py`.
- **View:** `kitbag.py settings explain <key>` shows each layer's value and the winner. Search with `settings list --q
  "<words>"` or `--group "<group>"`.
- **Set:** `kitbag.py settings set <key> <value> [--level user|machine|org|project] [--repo <r>] [--decision <id>]`, or use
  the dashboard. `settings reset <key>` goes back to the default; `settings unset <key> [--level <l>]` removes a renamed or
  dead key.
- **Layers:** their order and locks are in SETUP.md "Org layer". In the Layer column, `org` is the team's (org repo), `user`
  is yours and `machine` is this computer.
- **Class:** a is free; b needs `--decision <id>` to turn off; c is fixed. **Owner** of a value: learned, derived, fixed
  (`--decision`) or setup. `holdMerge` and `deploy.*` are org only; a looser personal merge, LOOP or precommit value needs
  `--decision`.
- **Work modes** set several switches at once: `kitbag.py settings mode use <mode>`. Built-ins: `autonomous` (default),
  `tdd`, `bdd`, `spec-driven`, `code-review`, `qa-gated`, plus the ones in "Modes". One is active (`settings mode list`
  marks it; `settings mode show <name>` lists its keys). With no mode, each key stays as set.

## Map
```mermaid
flowchart LR
  kit((kit)) --> CO[coordination] & BU[build] & TE[test] & DE[deploy] & GU[guard] & ME[memory and notes]
  kit --> RE[resources and gate] & DA[dashboard] & MI[mirrors] & AD[tracker and host adapters] & PH[phones] & LE[local env]
  CO --> CO1[work modes] & CO2[crew models] & CO3[standing rules] & CO4[kit upkeep]
  BU --> BU1[spec and tests] & BU2[review and CI] & BU3[merge] & BU4[gates] & BU5[precheck] & BU6[lessons] & BU7[maven]
  TE --> TE1[test plans] & TE2[verify] & TE3[evidence]
  DE --> DE1[deploy word] & DE2[deploy batch] & DE3[schedule and ssh]
  GU --> GU1[hooks] & GU2[base tools] & GU3[write places] & GU4[env flags]
  ME --> ME1[notes] & ME2[auto memory] & ME3[learning]
  RE --> RE1[gate, leases, pool: learned]
  DA --> DA1[flags] & DA2[server and timer]
  MI --> MI1[kit mirrors]
  AD --> AD1[git host and CI] & AD2[tracker] & AD3[reports and docs] & AD4[secrets, migrations]
  PH --> PH1[phone lanes]
  LE --> LE1[local loop]
```

## Coordination
- **Crew models** (`models.mode`, `models.runOn`): `local` and `mixed` need a local model server (`models.local.*`,
  `crafty.py local`); when none answers, local starts are refused. In `mixed`, `models.runOn` picks cloud or local per
  agent. A local step sends its schema as the StructuredOutput tool (a step with no schema runs on the cloud). When the
  server is down, has no free seat, passes its deadline or returns a reply the schema cannot take, the step reruns on the
  cloud, and supervise raises one WATCH while any step fell back in the last hour.
- **Standing rules** (`decide.neverAuto`): a saved owner answer answers the same question later (`bossy.py decide rules`,
  `-Revoke <id>`; per person: `rules/standing-rules.local.md`). Never for deploy, data, prod, customer or
  `decide.neverAuto` words. A practice seen on 2 or more days (`lib/practice.py`) joins that daily ask (5 items): a yes
  saves a note, a no means it is never asked again.
- **Kit upkeep** (`testing.cadence`, `tests.policy.kit.on`, `lint.refLegacy`): turned off, kit test picks are narrower and
  lint skips REF-LEGACY.
- Crew roles, skills and workflows have no off switch: the router or a step calls each. A step's switch skips a role.

## Build
`kitbag.py flow --steps dev` prints the step order your layers give. Each step has one key, used on every route.
- **Spec and tests** (`steps.dev.spec`, `.tests`, `buildy.grouping`): `bdd` needs `spec-first` (lint SET-NEEDS).
- **Review** `advisory`: findings become Follow-ups. **Merge** `mr-only`: agents only raise MRs. `holdMerge` lists repos a
  person merges.
- **Gates and prechecks** (`steps.dev.gate.<gate>`, `steps.dev.precheck.<CHECK>`): `block`, `warn` (printed) or `off`.
- View them: `kitbag.py settings list --group "Steps / buildy"`.

## Test
`kitbag.py flow --steps test` prints the step order.
- **Test plans** (`testing.strategy.<kind>`, `testing.riskFloor`, `testing.missingValueCase`): risky items (money, data
  writes, migrations, auth) get their own check.
- **Verify** (`steps.test.verify`, `.noteAudit`, `.strongRetry`): turned off, a FAIL says "not re-tested" (a [Bug] is
  still raised), notes stay as written and untested checks stay untested.
- **Evidence** (`testTraffic.mark`): turned off, test traffic counts as user traffic.
- View them: `kitbag.py settings list --group "Steps / testy"`.

## Deploy
Who may start a deploy: `skills/opsy/references/deploys.md`; `opsy` runs it.
- **Deploy word** (`deploy.trigger`, `deploy.triggers`, `deploy.hold`): `owner` means only a person's `deploy <env>` starts
  one; `ask` sends one batched ask per env, and its yes is the word; `triggers.<env | repo>: auto` is a standing word;
  `hold` lists envs never asked.
- **Deploy batch** (`steps.dev.deployRequest`): turned off, a person names the MRs in `deploy <env>` and the dashboard
  shows no pending list.
- **Schedule:** order `auto` (by dependencies), `parallel` or `serial`; see `kitbag.py settings explain
  deploy.schedule.mode`.

## Guard
`guard_client.py` (a PreToolUse hook; SETUP.md "Wiring") checks every Bash, PowerShell, Edit, Write, Read, Glob, Monitor
and SQL call. `steps.guard.<rule>` turns one rule off; secrets, deployed-env and large-writes are fixed on.
- **Base tools** (`guard.baseTools.<class>`): a shell command doing a base tool's job is denied (`on`), noted (`warn`) or
  passed (`off`). Classes: read, write, edit, inline, grep, glob, lsp, monitor, kill, agent, sql, websearch, webfetch,
  notebook, timeout, chain, bigout, bigdiff. Default `on`; lsp and bigdiff default to `warn`; grep and glob are `off` in the
  desktop Code tab, which has no Grep / Glob tool.
- **Write places** (`guard.layout`): an agent's write into `.runtime` / `.state` outside its named place is noted (`warn`)
  or refused (`block`). `guard.writeRoots` adds folders agents may create files in.
- **Env flags:** see "Switches outside the settings catalog".

## Memory and notes
- **Notes** (`kitbag.py note save`; levels: README "Memory and notes"): scope a note with `--role`, `--phase`, `--project`,
  `--repos` / `--paths`, or `--when <key>=<v>` (it loads only while that setting holds). `--load find` keeps a note out of
  step 0; `--protect` marks owner words, never trimmed. To turn one off: `note retire <id> --why "<why>"`.
- **Auto memory** (`memory.keepDefault`): `false` keeps Claude Code's own memory off, so notes stay the one store.
- **Learning** (`params.learning`): learned tunables are `on` (used after a shadow period), `shadow` (shown, never used) or
  `off` (defaults). A value set in a layer pins that tunable.

## Resources and gate
The build gate, leases (env lanes, browser tabs, phones), the worktree pool and disk care have no switch; their numbers
are learned (`bossy.py param show`). `repos[].poolSize` 0 turns the pool off for one repo (it uses `wt new` instead).

## Dashboard
Served at `127.0.0.1:<dashboard.port>`; its sections are fixed.
- **Flags** (`steps.watch.flags`, `steps.watch.parity`): WATCH flags are shown, shown as INFO or dropped (ACT always
  shows). Parity raises an ACT when an adapter lacks a verb.
- **OS timer** (`supervise.osTimer`): unset means setup offers it. Off: the server starts only from a session (`bossy.py
  heartbeat install | uninstall`).

## Mirrors
- **Kit mirrors** (`kitMirrors`): remotes of the kit clone that follow `origin/main`. The server's sweep pushes them
  fast-forward, and health flags a drift (KIT MIRROR). Set: `kitbag.py settings set kitMirrors '["<remote>"]' --level
  machine`.

## Tracker and host adapters
Each adapter runs only when config selects it; `kitbag.py parity` lists gaps per verb.
- **Git host and CI** (`gitHostType`, `ci.type`): an unset host type is guessed from `gitHost`; CI `host` means the git
  host's pipelines.
- **Tracker** (`tracker.type`): `none` (local files) turns `steps.tracker.*`, `steps.tags.*` and the tracker doc gates into
  no-ops. With `steps.tracker.<role>` off, agents never set that status. `tracker.caps.<cap>` false turns one vendor
  capability off.
- **Reports and docs** (`reports.type`, `docs.<kind>.code`, `docs.diagram`, `docs.codeSink`): where reports and code go.
- **Migrations** (`migrations.tool`): with an adapter, bug briefs plan a migration check.

## Phones
- **Phone lanes** (`devices.type`): `none` means `phoney.py` verbs refuse and app checks are NOT_TESTED; `android` uses
  emulators; `ios` uses simulators (macOS only). Per machine: `kitbag.py settings set devices.type android --level
  machine`, then `bossy.py setup -Check` (L6).

## Local env
- **Local loop** (`localEnv`, `steps.dev.localOnFail`, `steps.dev.localStrong`): `localEnv.envs` defines the local envs
  devy tests on (`skills/envy/references/reference.md` "Config"); unset means no local env. Each repo's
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
| `steps.dev.ci` | build | with-review / before-review / off | org | MR pipeline during review, its own fix round first, or no wait | dev, lead | | |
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
| `steps.dev.precheck.BEHIND` | build | off / warn / block | org | branch behind or conflicting with its target | dev, lead | | |
| `steps.dev.proof` | build | block / warn / off | org | passing proof per testing goal (class b) | dev, lead | | |
| `steps.dev.learn` `steps.dev.cleanup` `steps.dev.impactMap` | build | on (learn: auto) / off | org | run-end lesson signals, cleanup; impact map before a commit | dev, lead | | |
| `steps.deploy.intestSweep` | build | on / off | org | supervise moves deployed tasks to inTest | ops, lead | | |
| `steps.dev.mr` `steps.dev.spike` `steps.dev.disputes` `steps.dev.reviewData` | build | on / off | org | MR (off: no review, CI, merge), spike, disputes, migration review | dev, lead | | |
| `steps.test.report` `steps.test.comment` `steps.test.dataCleanup` | test | on / off | org | QA report, result comment, data cleanup (off) | test, lead | | |
| `steps.learn.lessons` `steps.learn.notesFold` `steps.learn.kitFix` `steps.learn.practice` `steps.notes.inject` `steps.notes.liveInject` | kit | on / off | org | retro notes, folds, kit fixes, practice capture; notes at start, mid-run | lead | | |
| `steps.guard.base-tools` `steps.guard.full-tests` `steps.guard.file-dumps` `steps.guard.agent-id` `steps.guard.runtimes` `steps.guard.script-faults` `steps.guard.secrets` `steps.guard.deployed-env` `steps.guard.large-writes` | kit | on / off | org | a guard rule each; the last 3 fixed | lead | | |
| `build.mavenOffline` | build | false / true | machine | Maven `-o` when `~/.m2` exists | dev, lead | | |
| `testing.strategy.bug` | test | regression / full / scenario / smoke | org | test plan for bugs | test, lead | | |
| `testing.strategy.feature` | test | scenario / full / regression / smoke | org | test plan for features | test, lead | | |
| `testing.strategy.default` | test | full / scenario / regression / smoke | org | test plan for other kinds | test, lead | | |
| `testing.riskFloor` | test | on / off | org | own checks for risky items (class b) | test, lead | | |
| `testing.missingValueCase` | test | off / on | org | a case with an optional value left out | test, lead | | |
| `steps.test.verify` | test | on / off | org | independent re-test of each FAIL (class b) | test, lead | | |
| `steps.test.noteAudit` | test | on / off | org | audit of pass-with-note checks | test, lead | | |
| `steps.test.strongRetry` | test | on / off | org | one stronger retry of untested checks | test, lead | | |
| `steps.test.retestUntested` | test | on / off | org | one more round when over 25% came back NOT_TESTED | test, lead | | |
| `steps.test.cleanup` | test | on / off | org | run-end cleanup step | test, lead | | |
| `steps.test.learn` | test | on / auto / off | org | run-end lesson signals | test, lead | | |
| `process.humanDocUiOnly` | test | true / false | org | human testing docs: screen clicks only | test, lead | | |
| `testTraffic.mark` | test | true / false | org | kit requests name their sender | test, lead | | |
| `process.qaResult.fail` | test | role / reopen / none | org | status after failed QA: failedTesting, inProgress or unchanged | test, lead | | |
| `process.qaResult.newDefect` | test | items / none | org | new defects: same feature: QA<n> Items on the tested task, another feature: a [Bug] under the tested task's open parent (else top-level); or none | test, lead | | |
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
| `kitMirrors` | mirrors | unset / [remotes] | machine | remotes pushed fast-forward from origin/main | lead | | |
| `gitHostType` | adapters | unset / github / gitlab / bitbucket / azure / gitea / command | org | git host adapter | dev, ops, lead | | |
| `ci.type` | adapters | host / jenkins / command | org | CI adapter | dev, ops, lead | | |
| `tracker.type` | adapters | none / command / clickup / jira / linear / youtrack / azure / github / gitlab | org | tracker adapter | all | | |
| `launch.pullWhileLive` | kit | true / false | org | pull with runs live | all | | |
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
| `KIT_IMPACT_OK=<decision id>` | env | one push | skips the kit impact tests on an owner's answered decision |
| `KIT_TRACKER_TYPE`, `KIT_REPORT_TYPE`, `KIT_MODEL_MODE`, `KIT_LOCAL_BASE_URL` | env | shell | override `tracker.type`, `reports.type`, `models.mode`, `models.local.baseUrl` |
| `KIT_TRACKER_DRYRUN=1`, `KIT_NO_OUTBOX=1` | env | shell | tracker writes printed only; no retry queue for lost writes |
| `KIT_BROWSER_ENGINE` | env | shell | browser engine for `lib/browser.py` |
| `KIT_SERVE=0` | env | shell | no dashboard server start |
| `KIT_GUARD_BASETOOLS=on\|warn\|off` | env | shell | one mode for every base-tools class (tests) |
| `KIT_DOC_GATE=1` | env | shell | tracker doc gates run even with `tracker.type` none (tests) |
| `KIT_ALLOW_RUNTIME_DELETE=1` | env | one command | the guard allows a delete under `.runtime` |
| `KIT_OFFLINE`, `KIT_KEEP_DAEMONS` | env | shell | recovery skips network calls; cleanup keeps scratch DB daemons |
