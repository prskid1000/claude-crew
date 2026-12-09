# Features and switches
Sections: L14-24 How to set a switch · L26-65 Map · L67-77 Coordination · L79-92 Build · L94-103 Test · L105-114 Deploy ·
  L116-127 Guard · L129-136 Memory and notes · L138-140 Resources and gate · L142-148 Dashboard · L150-153 Mirrors ·
  L155-166 Tracker and host adapters · L168-171 Phones · L173-177 Local env · L179-187 Roles · L189-196 Modes ·
  L198-298 Switches · L300-318 Switches outside the settings catalog

Every kit feature you can turn on or off, every behaviour choice and every adapter choice, by area.
- **In scope:** on/off and modes keys, adapter and mode choices (`*.type`, `*.mode`, `*.trigger`, `*.store`, `*.tool`).
- **Out of scope, by category:** numbers (timeouts, intervals, caps, budgets, sizes, retries, thresholds) and every
  `params.registry.json` key: the kit tunes those itself (`bossy.py param show`).
- **Check:** lint `SET-FEATURE` fails when a switch has no row in "Switches" or a row names no setting.
- Each key's full text: `kitbag.py settings explain <key>`; config details: `skills/crafty/references/configuration.md`.

## How to set a switch
`kitbag.py` = `python -X utf8 <kit>/kitlib/bossy/kitbag.py`.
- **View:** `kitbag.py settings explain <key>` (each layer's value, the winner); `kitbag.py settings list --q "<words>"`.
- **Set:** `kitbag.py settings set <key> <value> [--level user|machine|org|project] [--repo <r>] [--decision <id>]`;
  `kitbag.py settings reset <key>`; the dashboard Settings page does the same.
- **Layers** (later wins): kit default < org (`kit.org.json`, SETUP.md "Org layer") < user (`kit.personal.local.json`) < machine
  (`kit.local.json`) < `steps.byKind.<kind>` < `steps.byRepo.<repo>` < run args. An org `_locks` key holds.
- **Layer column** below: `org` = a team choice (pushed to the org repo); `user` = yours; `machine` = this computer.
- **Class:** a = free; b = turning it off needs `--decision <id>` (an owner word, `bossy.py decide ask`); c = fixed.
- **Work modes** set several switches at once: `kitbag.py settings mode use <mode>`; built-ins `autonomous` (default),
  `tdd`, `bdd`, `spec-driven`, `code-review`, `qa-gated` + "Modes"; one active; `settings mode list` shows each.

## Map
```mermaid
flowchart LR
  kit((kit)) --> CO[coordination] & BU[build] & TE[test] & DE[deploy] & GU[guard] & ME[memory and notes]
  kit --> RE[resources and gate] & DA[dashboard] & MI[mirrors] & AD[tracker and host adapters] & PH[phones] & LE[local env]
  CO --> CO1[work modes] --> CO1k["settings mode use"]
  CO --> CO2[crew models] --> CO2k["models.mode"]
  CO --> CO3[standing rules] --> CO3k["decide rules"]
  CO --> CO4[kit upkeep] --> CO4k["testing.cadence · tests.policy.kit.on · lint.refLegacy"]
  BU --> BU1[spec and tests] --> BU1k["steps.buildy.spec · .tests · buildy.grouping"]
  BU --> BU2[review and CI] --> BU2k["steps.buildy.review · .debate · .followUps · steps.pipeline.ci"]
  BU --> BU3[merge] --> BU3k["steps.buildy.merge · holdMerge"]
  BU --> BU4[gates] --> BU4k["steps.policy.GATE (5)"]
  BU --> BU5[precheck] --> BU5k["steps.policy.precheck.CHECK (19)"]
  BU --> BU6[lessons] --> BU6k["steps.buildy.learn"]
  BU --> BU7[maven] --> BU7k["build.mavenOffline"]
  TE --> TE1[test plans] --> TE1k["testing.strategy.KIND · .riskFloor · .missingValueCase"]
  TE --> TE2[verify] --> TE2k["steps.testy.verify · .noteAudit · .strongRetry · .learn"]
  TE --> TE3[evidence] --> TE3k["process.humanDocUiOnly · testTraffic.mark"]
  DE --> DE1[deploy word] --> DE1k["deploy.trigger · deploy.triggers · deploy.hold"]
  DE --> DE2[deploy batch] --> DE2k["steps.buildy.deployBatch"]
  DE --> DE3[schedule and ssh] --> DE3k["deploy.schedule.mode · deploy.ssh.sudo"]
  GU --> GU1[hooks] --> GU1k["settings.json"]
  GU --> GU2[base tools] --> GU2k["guard.baseTools.CLASS"]
  GU --> GU3[write places] --> GU3k["guard.layout"]
  GU --> GU4[env flags] --> GU4k["KIT_GUARD_BYPASS · KIT_LIVE_EDIT"]
  ME --> ME1[notes] --> ME1k["note save --level"]
  ME --> ME2[auto memory] --> ME2k["memory.keepDefault"]
  ME --> ME3[learning] --> ME3k["params.learning"]
  RE --> RE1[gate, leases, pool] --> RE1k["no switch: learned"]
  DA --> DA1[flags] --> DA1k["steps.flags.watch · .parity"]
  DA --> DA2[server and timer] --> DA2k["supervise.osTimer"]
  MI --> MI1[kit mirrors] --> MI1k["kitMirrors"]
  AD --> AD1[git host and CI] --> AD1k["gitHostType · ci.type"]
  AD --> AD2[tracker] --> AD2k["tracker.type · .mineOnly · steps.tracker.ROLE · steps.tags.GROUP"]
  AD --> AD3[reports and docs] --> AD3k["reports.type · docs.KIND.code · docs.diagram · docs.codeSink"]
  AD --> AD4[secrets, migrations] --> AD4k["secrets.store · migrations.tool"]
  PH --> PH1[phone lanes] --> PH1k["devices.type · devices.snapshotSave"]
  LE --> LE1[local loop] --> LE1k["localEnv · steps.buildy.local.onFail · .strong"]
```

## Coordination
- **Work modes:** a named set of switches (above). Off: none; each key stays as set. View: `kitbag.py settings mode show`.
- **Crew models** (`models.mode`): where agents run. `local` and `mixed` need a local model server (`models.local.*`,
  `crafty.py local`); none answering: local starts are refused. `models.runOn` picks cloud or local per agent in `mixed`.
- **Standing rules:** an owner answer saved as a rule answers the same question later (`bossy.py decide rules`, `-Revoke
  <id>`); deploy, data, prod and customer questions, and `decide.neverAuto` words, never get one. File:
  `rules/standing-rules.local.md` (per person). No rule: every such question waits for the owner.
- **Kit upkeep** (`testing.cadence`, `tests.policy.kit.on`, `lint.refLegacy`): when kitty tests kit changes, the kit
  test policy, the legacy-name lint. Off: narrower kit test picks, no REF-LEGACY check.
- Crew roles, skills and workflows have no off switch: each runs only when the router or a step calls it. A step's
  switch below (spec, debate, verify, deploy) is what skips a role.

## Build
`/buildy` (`workflows/buildy.js`) runs code -> local loop -> review -> merge -> track -> deploy batch -> learn.
- **Spec and tests** (`steps.buildy.spec`, `.tests`, `buildy.grouping`): briefy spec first or not; tests after, first or
  BDD (`bdd` needs `spec` = `spec-first`, lint SET-NEEDS); one agent per area or per task.
- **Review and CI** (`steps.buildy.review`, `.debate`, `.followUps`, `steps.pipeline.ci`): `advisory` turns revy's
  blocking findings into Follow-ups (failed CI still blocks); debate off = a plain A/B owner ask.
- **Merge** (`steps.buildy.merge`, `holdMerge`): `mr-only` = agents only raise MRs; the guard denies every agent merge,
  `/buildy` skips ship. `holdMerge` lists repos (or `true`) whose MRs a person merges.
- **Gates** (`steps.policy.<gate>`) and **precheck** (`steps.policy.precheck.<CHECK>`): `block`, `warn` (printed, passes)
  or `off` (skipped). Off loses the proof check at that point; revy still reads the MR. `COMMITS` is fixed.
- **Lessons** (`steps.buildy.learn`): run-end learn signals feed `/tidy`; off = cleanup only, no lessons from the run.
- **Maven offline** (`build.mavenOffline`): `-o` builds when `~/.m2` exists; avoids lock fights between parallel builds.
- View: `kitbag.py settings list --group "Steps / buildy"`; set e.g. `kitbag.py settings set steps.buildy.merge mr-only
  --level org --decision <id>`.

## Test
`/testy` (`workflows/testy.js`) runs prepare -> test -> verify -> close.
- **Test plans** (`testing.strategy.<kind>`, `testing.riskFloor`, `testing.missingValueCase`): how many checks a task
  kind gets; risky items (money, data writes, migrations, auth) get their own check; a missing-value case is required.
- **Verify** (`steps.testy.verify`, `.noteAudit`, `.strongRetry`, `.learn`): an independent re-test of each FAIL, an
  audit of pass-with-note checks, one stronger retry of untested checks. Off: a FAIL says "not re-tested" (a [Bug] is
  still raised); notes stay; untested stays untested.
- **Evidence** (`process.humanDocUiOnly`, `testTraffic.mark`): human testing docs hold screen clicks only; kit requests
  name their sender so monitoring can filter them. `testTraffic.mark` off: test traffic counts as user traffic.
- View: `kitbag.py settings list --group "Steps / testy"`.

## Deploy
Deploys start only from a person's word; `opsy` runs them.
- **Deploy word** (`deploy.trigger`, `deploy.triggers`, `deploy.hold`): `owner` = only a person's `deploy <env>`; `ask` =
  one batched ask per env (its yes is the word); `triggers.<env | repo>: auto` = a standing word; `hold` = envs never
  asked.
- **Deploy batch** (`steps.buildy.deployBatch`): merged MRs recorded as pending deploys. Off: a person names them in
  `deploy <env>`; the dashboard shows no pending list.
- **Schedule and SSH** (`deploy.schedule.mode`, `deploy.ssh.sudo`): pipeline order (`auto` by dependencies, `parallel`,
  `serial`); remote commands through `sudo -n`.
- Detail: `skills/opsy/references/deploys.md`. View: `kitbag.py settings explain deploy.trigger`.

## Guard
The PreToolUse hook `guard_client.py` checks every Bash, PowerShell, Edit, Write, Read, Monitor and SQL call.
- **Hooks** (`settings.json`): SessionStart `bossy.py health`, `cleanup -IfDue`, `health -Fetch`; PreToolUse guard,
  `guard-sendmessage`; PostToolUse `lint_changed.py`, `ctx_hook.py`. No switch: removing one drops its safety (force
  pushes, stray writes, ungated builds, context handoffs). Change them only in a kit worktree.
- **Base tools** (`guard.baseTools.<class>`): a shell command doing a base tool's job is denied (`on`), noted (`warn`) or
  passed (`off`). Classes: read, write, edit, inline, grep, glob, lsp, monitor, kill, agent, sql, websearch,
  webfetch, notebook, timeout, chain. Default `on` (lsp `warn`; grep and glob `off` in the desktop Code tab, which
  has no Grep / Glob tool).
- **Write places** (`guard.layout`): an agent's own write into `.runtime` / `.state` outside its named place is noted
  (`warn`) or refused (`block`). `guard.writeRoots` adds folders agents may create files in.
- **Env flags:** "Switches outside the settings catalog" below.

## Memory and notes
- **Notes** (`kitbag.py note save`): one fact per file. Levels kit < org < project < user < machine; scope by `--role`,
  `--phase`, `--project`, `--repos`/`--paths`, `--when <key>=<v>` (loads only while a setting holds); `--load find`
  keeps a note out of step 0; `--protect` = owner words, never trimmed. Off: `note retire <id> --why "<why>"`.
- **Auto memory** (`memory.keepDefault`): Claude Code's own memory; `false` keeps it off so notes stay the one store.
- **Learning** (`params.learning`): learned tunables `on` (used after a shadow period), `shadow` (shown, never used) or
  `off` (defaults). A value set in a layer pins that tunable.
- **Lessons:** `steps.buildy.learn`, `steps.testy.learn` (Build, Test).

## Resources and gate
The build gate, leases (env lanes, browser tabs, phones), the worktree pool and disk care have no on/off switch: their
numbers are learned (`bossy.py param show`). `repos[].poolSize` 0 turns the pool off for one repo (`wt new` instead).

## Dashboard
Served at `127.0.0.1:<dashboard.port>`; sections are fixed (no per-section switch).
- **Flags** (`steps.flags.watch`, `steps.flags.parity`): WATCH flags shown, shown as INFO or dropped (ACT always
  shows); a parity ACT when an adapter lacks a verb.
- **OS timer** (`supervise.osTimer`): unset = offered, `true` = installed, `false` = off. Off: the server starts only
  from a session (`bossy.py heartbeat install | uninstall`).
- View: `kitbag.py settings explain steps.flags.watch`.

## Mirrors
- **Kit mirrors** (`kitMirrors`): more remotes of the kit clone that follow `origin/main`; the server's sweep pushes
  them fast-forward, health flags a drift (KIT MIRROR). Unset = off. Machine layer:
  `kitbag.py settings set kitMirrors '["<remote>"]' --level machine`.

## Tracker and host adapters
Each adapter runs only when config selects it.
- **Git host and CI** (`gitHostType`, `ci.type`): github, gitlab, bitbucket, azure, gitea or command (unset: guessed
  from `gitHost`); CI `host` (the git host's pipelines), a vendor (jenkins) or command.
- **Tracker** (`tracker.type`, `tracker.mineOnly`): none (local files), command, clickup, jira, linear, youtrack,
  azure, github, gitlab. `none` makes `steps.tracker.*`, `steps.tags.*` and tracker doc gates no-ops.
  `steps.tracker.<role>` off: agents never set that status. `tracker.caps.<cap>` false turns one vendor capability off.
- **Reports and docs** (`reports.type`, `docs.<kind>.code`, `docs.diagram`, `docs.codeSink`): where reports go
  (markdown, html, command, gdocs, pdf, confluence, notion); code allowed per text kind (none, ref, block).
- **Secrets and migrations** (`secrets.store`, `migrations.tool`): file (default), env, keychain or command; a migration
  adapter makes bug briefs plan a migration check (unset: none).
- View: `kitbag.py settings explain tracker.type`; parity: `kitbag.py parity`.

## Phones
- **Phone lanes** (`devices.type`, `devices.snapshotSave`): none (default: `phoney.py` verbs refuse, app checks are
  NOT_TESTED), android (emulators) or ios (simulators, macOS). Snapshot save off keeps the golden emulator image.
- Set per machine: `kitbag.py settings set devices.type android --level machine`; then `bossy.py setup -Check` (L6).

## Local env
- **Local loop** (`localEnv`, `steps.buildy.local.onFail`, `steps.buildy.local.strong`): `localEnv.envs` defines the
  local envs devy tests on (`skills/envy/references/reference.md` "Config"); unset = no local env. Then each repo's
  `repos[].localTest` (required, optional, none) and `localFallback` (ci, unit) decide the proof. After failed rounds:
  MRs stay Draft (`hold`) or the owner is asked (`ask`); `strong` adds one round on a stronger model.

## Roles
Setup (SETUP.md "Interview") reads these tables and "Switches" at run time: edit a row, the questions follow.

| Role | Uses |
|---|---|
| `dev` | dev flow: /buildy, devy, local env, worktrees, MRs |
| `test` | QA flow: /testy, pokey, phones, test envs |
| `ops` | deploys: opsy, deploy words, watchy windows |
| `lead` | every flow: routing, deploy words, decisions, kit upkeep |

## Modes
How much a person approves (personal level, `settings mode use`); never an org-locked key; deploys always wait for a word.

| Mode | Means |
|---|---|
| `manual` | the agent proposes, you approve each step: branch tests and MR review by you, merges, tracker moves, decisions |
| `semi-auto` | agents code, test and raise MRs; you approve merges, promotions, closes and decisions |
| `autonomous` | the layers' values (default): everything runs without pauses except deploys and decision pauses |

## Switches
Sorted by area. Values: the default first.
- **Roles:** the roles asked about it (`all` = every role). **Needs:** asked only while each holds: `key=value`, `key!=value`,
  or `key` (set, not off / none / false / empty). **Modes:** `<mode>: <value>` per preset; a mode not named keeps the layers' value.

| Key | Area | Values | Layer | Effect | Roles | Needs | Modes |
|---|---|---|---|---|---|---|---|
| `models.mode` | coordination | cloud / local / mixed | machine | where agents run | all | | |
| `models.local.overflow` | coordination | cloud / wait | machine | mixed mode, local seats full: the cloud, or wait and exit QUEUED | all | `models.mode!=cloud` | |
| `testing.cadence` | coordination | end / step | org | kitty tests kit changes once at the end or after each change | lead | | |
| `decide.neverAuto` | coordination | [] / [regex words] | org | questions that never get or use a standing rule (`.` = every one) | lead | | manual: `[.]` · semi-auto: `[.]` |
| `tests.policy.kit.on` | coordination | true / false | org | kit test policy: coverage, gap check; off = name picks only | lead | | |
| `lint.refLegacy` | coordination | true / false | org | lint REF-LEGACY on legacy script names | lead | | |
| `steps.buildy.spec` | build | current / by-size / spec-first | org | when briefy writes a spec | dev, lead | | |
| `steps.buildy.tests` | build | after / test-first / bdd | org | test order; bdd needs spec-first | dev, lead | | |
| `buildy.grouping` | build | area / task | org | one agent and MR per area or per task | dev, lead | | |
| `steps.buildy.flow` | build | [code, local, review, merge] / with local:person, review:person | user | the phases; `<phase>:person` = a person steps in | dev, lead | | manual: `[code, local, local:person, review, review:person, merge]` |
| `steps.buildy.review` | build | blocking / advisory | org | revy blocking findings get fix rounds or become Follow-ups (class b) | dev, lead | | |
| `steps.pipeline.ci` | build | with-review / before-review | org | MR pipeline during review or its own fix round first | dev, lead | | |
| `steps.buildy.debate` | build | once / always / off | org | rechy debate before a split owner ask | dev, lead | | |
| `steps.buildy.followUps` | build | on / off | org | should-fix findings into the MR Follow-ups | dev, lead | | |
| `steps.buildy.merge` | build | auto / mr-only | org | agents merge, or only raise MRs (class b) | dev, lead | | manual: mr-only · semi-auto: mr-only |
| `holdMerge` | build | [] / [repos] / true | org | repos whose MRs a person merges | dev, lead | `steps.buildy.merge=auto` | |
| `steps.policy.promote` | build | block / warn / off | org | testing-doc gate before promoted (class b) | dev, lead | | |
| `steps.policy.merge` | build | block / warn / off | org | testing docs and local loop gate before merge (class b) | dev, lead | | |
| `steps.policy.finish` | build | block / warn / off | org | proof-gap gate at finish (class b) | dev, lead | | |
| `steps.policy.bugFix` | build | block / warn / off | org | a bug fix needs a reproduction row (class b) | dev, lead | | |
| `steps.policy.mrBody` | build | block / warn / off | org | MR body required sections (class b) | dev, lead | | |
| `steps.policy.precheck.TITLE` | build | block / warn / off | org | MR title format | dev, lead | | |
| `steps.policy.precheck.SECTIONS` | build | block / warn / off | org | MR body sections filled | dev, lead | | |
| `steps.policy.precheck.PROSE` | build | block / warn / off | org | MR title and body writing limits | dev, lead | | |
| `steps.policy.precheck.HOW-TESTED` | build | block / warn / off | org | How tested table with a Not run line (class b) | dev, lead | | |
| `steps.policy.precheck.UI` | build | block / warn / off | org | changed UI files need a UI: line | dev, lead | | |
| `steps.policy.precheck.DOCS` | build | block / warn / off | org | a link line per testing doc (class b) | dev, lead | | |
| `steps.policy.precheck.TRACKER` | build | block / warn / off | org | the body links the tracker task | dev, lead | `tracker.type!=none` | |
| `steps.policy.precheck.LINKS` | build | block / warn / off | org | sibling MRs named with their URL | dev, lead | | |
| `steps.policy.precheck.COMMITS` | build | block | kit | WIP commits, message rules, commit marker (class c, fixed) | dev, lead | | |
| `steps.policy.precheck.EOL` | build | block / warn / off | org | line-ending-only changes | dev, lead | | |
| `steps.policy.precheck.SCOPE` | build | block / warn / off | org | files outside the task's area paths (class b) | dev, lead | | |
| `steps.policy.precheck.LOOP` | build | block / warn / off | org | a passing local loop on the current code (class b) | dev, lead | | |
| `steps.policy.precheck.BEHIND` | build | off / warn / block | org | branch behind or conflicting with its target | dev, lead | | |
| `steps.policy.precheck.ID-COMMENT` | build | block / warn / off | org | task ids in added comments and logs | dev, lead | | |
| `steps.policy.precheck.SECRET` | build | block / warn / off | org | added lines that look like a secret | dev, lead | | |
| `steps.policy.precheck.LINT` | build | block / warn / off | org | lint and typecheck on changed lines | dev, lead | | |
| `steps.policy.precheck.BODY-LINES` | build | block / warn / off | org | a body line per `mr.requiredLines` regex | dev, lead | | |
| `steps.policy.precheck.PROOF` | build | block / warn / off | org | passing proof per testing goal (class b) | dev, lead | | |
| `steps.policy.precheck.DEFAULTS` | build | block / warn / off | org | a changed or dropped default value (class b) | dev, lead | | |
| `steps.buildy.learn` | build | on / auto / off | org | run-end lesson signals | dev, lead | | |
| `build.mavenOffline` | build | false / true | machine | Maven `-o` when `~/.m2` exists | dev, lead | | |
| `testing.strategy.bug` | test | regression / full / scenario / smoke | org | test plan for bugs | test, lead | | |
| `testing.strategy.feature` | test | scenario / full / regression / smoke | org | test plan for features | test, lead | | |
| `testing.strategy.default` | test | full / scenario / regression / smoke | org | test plan for other kinds | test, lead | | |
| `testing.riskFloor` | test | on / off | org | own checks for risky items (class b) | test, lead | | |
| `testing.missingValueCase` | test | off / on | org | a case with an optional value left out | test, lead | | |
| `steps.testy.verify` | test | on / off | org | independent re-test of each FAIL (class b) | test, lead | | |
| `steps.testy.noteAudit` | test | on / off | org | audit of pass-with-note checks | test, lead | | |
| `steps.testy.strongRetry` | test | on / off | org | one stronger retry of untested checks | test, lead | | |
| `steps.testy.learn` | test | on / auto / off | org | run-end lesson signals | test, lead | | |
| `process.humanDocUiOnly` | test | true / false | org | human testing docs: screen clicks only | test, lead | | |
| `testTraffic.mark` | test | true / false | org | kit requests name their sender | test, lead | | |
| `process.qaResult.fail` | test | role / reopen / none | org | status after failed QA: failedTesting, inProgress or unchanged | test, lead | | |
| `process.qaResult.newDefect` | test | collector / per-defect / none | org | new defects: one collector [Bug], one each, or none | test, lead | | |
| `deploy.trigger` | deploy | owner / ask | org | who starts a deploy | ops, lead | | |
| `deploy.triggers` | deploy | {} / {env or repo: auto} | org | a standing deploy word | ops, lead | | |
| `deploy.hold` | deploy | unset / [envs] | org | envs never asked or deployed | ops, lead | | |
| `steps.buildy.deployBatch` | deploy | on / off | org | merged MRs recorded as pending deploys (class b) | ops, lead | | |
| `deploy.schedule.mode` | deploy | auto / parallel / serial | org | pipeline order | ops, lead | | |
| `deploy.ssh.sudo` | deploy | false / true | org | remote commands through `sudo -n` | ops, lead | | |
| `guard.layout` | guard | warn / block | org | writes outside the named runtime and state places | lead | | |
| `memory.keepDefault` | memory and notes | false / true | user | Claude Code auto memory | all | | |
| `params.learning` | memory and notes | on / shadow / off | org | learned tunables used, shown or off | lead | | |
| `steps.flags.watch` | dashboard | on / info / off | user | supervise WATCH flags | lead | | |
| `steps.flags.parity` | dashboard | off / on | org | an ACT for adapter parity gaps | lead | | |
| `supervise.osTimer` | dashboard | unset / true / false | machine | the OS heartbeat timer | all | | |
| `kitMirrors` | mirrors | unset / [remotes] | machine | remotes pushed fast-forward from origin/main | lead | | |
| `gitHostType` | adapters | unset / github / gitlab / bitbucket / azure / gitea / command | org | git host adapter | dev, ops, lead | | |
| `ci.type` | adapters | host / jenkins / command | org | CI adapter | dev, ops, lead | | |
| `tracker.type` | adapters | none / command / clickup / jira / linear / youtrack / azure / github / gitlab | org | tracker adapter | all | | |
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
| `media.vidy.docTarget` | adapters | report / file | org | vidy's analysis doc: published through `reports.type`, or the Markdown path | all | | |
| `media.vidy.attach` | adapters | item / none | org | the analysis doc linked on the task and MR given, or returned only | all | | |
| `docs.codeSink` | adapters | attach / drive / none | org | where `tracker attach` puts code files | lead | | |
| `secrets.store` | adapters | file / env / keychain / command | machine | test login and secret backend | all | | |
| `migrations.tool` | adapters | none / an adapter | org | migration adapter | dev, lead | | |
| `devices.type` | phones | none / android / ios | machine | phone lanes for app checks | test, lead | | |
| `devices.snapshotSave` | phones | false / true | machine | emulator rewrites its snapshot on close | test, lead | `devices.type!=none` | |
| `steps.buildy.local.onFail` | local env | hold / ask | org | after failed local rounds: Draft MRs or an owner ask | dev, lead | `localEnv.envs` | manual: ask · semi-auto: ask |
| `steps.buildy.local.strong` | local env | on / off | org | one more round on a stronger model | dev, lead | `localEnv.envs` | |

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
| `KIT_TRACKER_TYPE`, `KIT_REPORT_TYPE`, `KIT_MODEL_MODE` | env | shell | override `tracker.type`, `reports.type`, `models.mode` |
| `KIT_TRACKER_DRYRUN=1`, `KIT_NO_OUTBOX=1` | env | shell | tracker writes printed only; no retry queue for lost writes |
| `KIT_BROWSER_ENGINE` | env | shell | browser engine for `lib/browser.py` |
| `KIT_SERVE=0` | env | shell | no dashboard server start |
| `KIT_GUARD_BASETOOLS=on\|warn\|off` | env | shell | one mode for every base-tools class (tests) |
| `KIT_DOC_GATE=1` | env | shell | tracker doc gates run even with `tracker.type` none (tests) |
| `KIT_ALLOW_RUNTIME_DELETE=1` | env | one command | the guard allows a delete under `.runtime` |
| `KIT_OFFLINE`, `KIT_KEEP_DAEMONS` | env | shell | recovery skips network calls; cleanup keeps scratch DB daemons |
