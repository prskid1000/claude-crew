# Setup: from cloned repos to a working kit
Sections: L8-22 Basics · L24-35 Steps · L37-62 Interview · L64-82 Summary · L84-134 Setup groups · L136-167 Layers ·
  L169-188 Presets · L190-202 Services inventory · L204-216 Org layer · L218-221 Backup and restore of layer 0

Two parts: the machine (`bossy.py setup -Check`: PASS / MISSING / WARN / MANUAL per layer, the fix beside each, never installs or
logs in) and the way of working (the interview: who, role, mode, then FEATURES.md switches). Every check id below is tested.

## Basics
- **Data:** `.runtime/` = disposable output (logs, evidence, scratch), `.state/` = durable local state (leases, decisions,
  lessons, outcomes); both git-ignored, never pushed. Your files: `crafty.py dir`.
- **Notes:** one fact per file, levels kit < org < project < user < machine (README "Memory and notes"); org and project
  notes live only in the private org repo.
- **Secrets:** only in `*.local.*` files (test logins: `skills/pokey/targets.local.json`); git-ignored, pre-push refuses
  them, `org/` and `orgTerms` on every remote ("Org layer").
- **Config layers** (later wins): kit default (`kit.example.json`, registries) < org (the org repo's `kit.org.json`) <
  personal (`kit.personal.local.json`, yours) < machine (`kit.local.json`, this computer) < byKind < byRepo < run args; an
  org `_locks` key holds against every later layer. `kitbag.py settings explain <key>` shows each layer and the winner.
- **Flows:** AGENTS.md "The two flows" (dev: code -> local loop -> review -> merge -> a person's deploy word -> test; QA:
  `/testy`). You talk to the coordinator (main session); it routes by `ROUTER.md` to the crew (README "Crew and skills").
- **Decisions:** a choice the owner must make waits in `bossy.py decide ask`; standing rules answer repeats. Deploys start
  only from a person's word (`deploy.trigger`).
- **Switches:** every on/off and mode choice is a FEATURES.md row; the interview reads that file at run time.

## Steps
1. Install git, Python 3.8+, Claude Code (layer 1); clone the kit: `git clone <kit repo> <workspace>/.claude`.
2. First install of an org: `bossy.py setup -WriteLocal`, fill `kit.local.json` (repos, git host, tracker), create the org
   repo ("Org layer"). Joining one: get the owner's `kit.local.json` or an encrypted backup (`backup-local`; never a login
   file), then `python -X utf8 <kit>/kitlib/bossy/bossy.py setup -Onboard -Template <file> [-Preset machine16|24|32|64]
   [-Root <repos dir>]` (= `-WriteLocal`, `-FromTemplate -Apply`: org config kept, paths and counts for this machine,
   owner-only items dropped and listed, secrets blanked, login stub with names only, then `-Check`).
3. Do what stays: log in (`<host CLI> auth login`), fill `skills/pokey/targets.local.json`, `npm ci --prefix kitlib/pokey`, clone
   the repos, a UAC click if the container engine is stopped, `setup -Services -Apply`, tenant restore (~1 GB per lane, once).
4. `setup -Check` until MISSING is 0 (`kitty`, kinds setup / recover, works the missing layers and asks only for MANUAL rows).
5. Open Claude Code and say "set me up": the coordinator runs the interview below. The first idle sweep runs essential kit
   tests (`kit-tests-full.txt`).

## Interview
The coordinator (ROUTER R21) asks in chat with AskUserQuestion; `kitbag.py settings mode interview` backs it. A later change
("switch me to semi-auto", "I'm testing only today", "turn off <switch>") skips the questions: the coordinator maps it to
`mode`, `roles` or the FEATURES.md row's key, writes only that answer (plus `who`), then steps 6-7. `--change` re-asks all.
1. `interview [--answers <file>] [--change]` prints `{who, roles, mode, pending, questions}`: ask the `questions` (<= 4) as
   given, add the answers to the file (`{"<id>": "<label>" | [labels]}`), rerun until `pending` is 0.
2. Order: **who** (detected: the org layer has settings -> `teammate`, else `owner`; an agent passes `recover`), **roles**
   (FEATURES.md "Roles", several allowed), **mode** ("Modes"); then one plain question per **setup group** ("Setup groups"
   below: dev method, local tests, testing docs, review, person steps, merge, tracker moves, QA depth, QA fail,
   reports, deploy asks); then per area one Keep / Review question for the switches no group covers (Review first on the
   owner's or a lead's first setup; an area with one switch: that switch); then each switch of a reviewed area, a row's
   Needs parent first, a false parent skips it.
3. Adaptive, no fixed count: a group's Ask if / Skip if read the roles, the mode and earlier answers (autonomous settles
   merge and tracker moves; tracker none skips them; manual adds person steps); an option's Implies settles another group;
   its Detail asks for a value next (repos, envs: typed as Other). The kit's own switches (group `kit`) are never asked.
4. Asked only: groups and rows for your roles, at your layers (owner: org, personal, machine; teammate: personal, machine;
   recover: detected machine values, no questions), not org-locked, not set yet (`--change`: set ones too, current value
   shown). An answer outside your layers is saved at personal. Roles land in `workModes.roles`, the mode in
   `workModes.active` (personal); both show in the session-start `you:` line. Options: the recommended first (your mode's
   value, else the current one), tagged `your mode` / `now` (a group: the keys it sets).
5. Detected, not asked: the git host type (`gitHost`), phone lanes (`adb`, `xcrun`), the CLIs on PATH.
6. `interview --answers <file> --plan`: show the summary below word for word, then one ask: Apply / Change.
7. Apply: `interview --answers <file> --apply`: all checked first (a refusal writes nothing), then org (its pull or push can
   stop it: rerun), roles, the mode (`settings mode use`), each answer (`settings set`; one over a mode key: personal). In
   your session your answer is your word, as a dashboard edit; a spawned agent's class b off needs `--decision`. Relay the
   `applied <layer>` lines. Change: drop the answers to redo from the file, back to step 1.

## Summary
`--plan` prints it; `--apply` prints it again plus one `applied <layer>: <n> key(s) in <file>` line per layer. A later change
shows only its diff. Format (one line each, areas in FEATURES.md order):
```text
SETUP PLAN · who <owner|teammate|recover> · roles <r1, r2> [(was <old>)] · mode <mode> [(was <old>)]
Groups: <group> <option> [(implied by <group>)] · ...
<area>
  ON  <key>  <old> -> <new> · <effect> · <org|personal|machine> [(mode|detected)]
  OFF <key>  <old> -> <new> · <effect> · <layer>
  SET <key>  <old> -> <new> · <effect> · <layer>
  LOCKED <key> <value> · org lock: <why>
  REFUSED <why>
Kit decides: <n> switch(es) keep the layers' value (settings explain <key>): <keys>
Detected: <key> <value> [(already set)] · CLIs <names>
Needs a person: <setup -Check MISSING / MANUAL rows: logins, secrets in *.local files, org-layer push> | nothing
Next: <steps>
Confirm: Apply / Change
```
`ON` = off, none, false or empty -> a value; `OFF` = the reverse; `SET` = any other change.

## Setup groups
Read at run time by the interview ("Interview"): one question per group; the option picked sets each key in its Sets (each a
FEATURES.md "Switches" row; lint SET-FEATURE). A group's first row holds Roles, Ask if, Skip if and Question; each row is one
option, the kit default first.
- **Ask if / Skip if:** any one atom holds: `mode=<m>`, `role=<r>`, `<group>=<option>`, `<key>=<value>`, `<key>!=<value>`. An
  atom naming a group not settled yet holds the question back a round.
- **Implies** `<group>=<option>`: that group is settled, not asked. **Detail:** a key asked next as free text.
- **`kit`:** switches the kit decides (never asked; the layers' value; the plan lists them).

| Group | Roles | Ask if | Skip if | Question | Option | Sets | Implies | Detail |
|---|---|---|---|---|---|---|---|---|
| `dev-method` | dev, lead | | `mode=tdd, mode=bdd, mode=spec-driven` | How do agents start a change? | code first | `steps.buildy.spec=current` `steps.buildy.tests=after` | | |
| | | | | | spec first | `steps.buildy.spec=spec-first` `steps.buildy.tests=after` | | |
| | | | | | test first | `steps.buildy.spec=current` `steps.buildy.tests=test-first` | | |
| | | | | | bdd | `steps.buildy.spec=spec-first` `steps.buildy.tests=bdd` | | |
| `local-tests` | dev, lead | | | Do agents test each change on the local env before its MR? | every change | `steps.policy.precheck.LOOP=block` `steps.policy.merge=block` | | |
| | | | | | only when I say | `steps.policy.precheck.LOOP=off` `steps.policy.merge=warn` | | |
| | | | | | warn only | `steps.policy.precheck.LOOP=warn` `steps.policy.merge=warn` | | |
| `testing-docs` | dev, test, lead | | | Which testing docs do agents write? | human and AI | `steps.docs.testing-doc=on` `steps.docs.testing-ai=on` `steps.docs.goals=on` | | |
| | | | | | human only | `steps.docs.testing-doc=on` `steps.docs.testing-ai=off` `steps.docs.goals=on` | | |
| | | | | | AI only | `steps.docs.testing-doc=off` `steps.docs.testing-ai=on` `steps.docs.goals=on` | | |
| | | | | | none at all | `steps.docs.testing-doc=off` `steps.docs.testing-ai=off` `steps.docs.goals=off` | | |
| `review` | dev, lead | | | What do review findings do? | fix rounds | `steps.buildy.review=blocking` | | |
| | | | | | follow-ups | `steps.buildy.review=advisory` | | |
| `person-steps` | dev, lead | `mode=manual, mode=semi-auto` | | Where do you step in yourself before merge? | nowhere | `steps.buildy.flow=[code, local, review, merge]` | | |
| | | | | | review | `steps.buildy.flow=[code, local, review, review:person, merge]` | | |
| | | | | | local and review | `steps.buildy.flow=[code, local, local:person, review, review:person, merge]` | | |
| `merge` | dev, lead | | `mode=autonomous` | Who merges the MRs? | agents | `steps.buildy.merge=auto` | | |
| | | | | | agents, some repos me | `steps.buildy.merge=auto` | | `holdMerge` |
| | | | | | me | `steps.buildy.merge=mr-only` | `tracker-moves=up to review` | |
| `tracker-moves` | dev, lead | | `tracker.type=none, mode=autonomous` | Which task statuses do agents set? | all | `steps.tracker.inProgress=on` `steps.tracker.review=on` `steps.tracker.failedReview=on` `steps.tracker.promoted=on` | | |
| | | | | | up to review | `steps.tracker.inProgress=on` `steps.tracker.review=on` `steps.tracker.failedReview=on` `steps.tracker.promoted=off` | | |
| | | | | | none | `steps.tracker.inProgress=off` `steps.tracker.review=off` `steps.tracker.failedReview=off` `steps.tracker.promoted=off` | | |
| `qa-depth` | test, lead | | | How deep do test runs go? | by task kind | `testing.strategy.bug=regression` `testing.strategy.feature=scenario` `testing.strategy.default=full` | | |
| | | | | | full | `testing.strategy.bug=full` `testing.strategy.feature=full` `testing.strategy.default=full` | | |
| | | | | | smoke | `testing.strategy.bug=smoke` `testing.strategy.feature=smoke` `testing.strategy.default=smoke` | | |
| `qa-failed` | test, lead | | `tracker.type=none` | What happens when QA fails a task? | failed testing, one bug | `process.qaResult.fail=role` `process.qaResult.newDefect=collector` | | |
| | | | | | reopen, a bug each | `process.qaResult.fail=reopen` `process.qaResult.newDefect=per-defect` | | |
| | | | | | leave it to me | `process.qaResult.fail=none` `process.qaResult.newDefect=none` | | |
| `reports` | test, ops, lead | | | Where do reports go? | markdown | `reports.type=markdown` | | |
| | | | | | html | `reports.type=html` | | |
| | | | | | gdocs | `reports.type=gdocs` | | |
| | | | | | confluence | `reports.type=confluence` | | |
| `deploy-asks` | ops, lead | | | Who starts a deploy? | my word only | `deploy.trigger=owner` | | |
| | | | | | agents ask me | `deploy.trigger=ask` | | |
| | | | | | agents ask, some envs never | `deploy.trigger=ask` | | `deploy.hold` |
| `kit` | | | | | | `testing.cadence` `tests.policy.kit.on` `lint.refLegacy` `steps.pipeline.ci` `steps.buildy.debate` `steps.buildy.learn` `steps.testy.learn` | | |
| | | | | | | `steps.testy.noteAudit` `steps.testy.strongRetry` `steps.buildy.local.strong` `build.mavenOffline` `params.learning` `steps.flags.watch` | | |
| | | | | | | `steps.flags.parity` `supervise.osTimer` `testTraffic.mark` `memory.keepDefault` `docs.diagram` `models.local.overflow` `deploy.schedule.mode` | | |
| | | | | | | `steps.policy.precheck.TITLE` `steps.policy.precheck.SECTIONS` `steps.policy.precheck.PROSE` `steps.policy.precheck.UI` | | |
| | | | | | | `steps.policy.precheck.LINKS` `steps.policy.precheck.EOL` `steps.policy.precheck.BEHIND` `steps.policy.precheck.LINT` | | |

## Layers (checks)
| Layer | Id | What | Why / fix |
|---|---|---|---|
| 0 local files | L0.config | `skills/crafty/kit.local.json` | all org config; `restore-local -In <backup>` or `setup -WriteLocal` |
| | L0.localfile | `localFiles` (`skills/pokey/targets.local.json`) | test logins, per person, never copied |
| | L0.org | the org layer `org/` (SETUP.md "Org layer") | org settings, rules, role rules, lessons |
| | L0.rules | `rules/org/`, `rules/*.local.md` | org rules (from the org layer), personal and standing rules |
| | L0.localOnly | every `localOnly` path | org-only skills and rules |
| | L0.state | `.state/learning.jsonl` | lessons, decisions, outcomes, params; empty on a new machine |
| 1 base tools | L1.git, L1.python | git, Python 3.8+ (real `python.exe` first on PATH; packages: cryptography, playwright, Pillow, pywin32 on Windows) | `winget install` / `brew install` line printed |
| | L1.claude, L1.ffmpeg, L1.jq | Claude Code CLI, ffmpeg (evidence video), jq | optional: WARN |
| 2 CLIs, logins | L2.host, L2.hostauth | the git host's CLI and its login | MANUAL `<cli> auth login` |
| | `setup.checks` | the org's CLIs (tracker, gws, aws, nrql ...): `{layer, name, what, verify, fix, optional}` | ids `L<layer>.<name>` |
| 3 wiring | L3.hooks, L3.settings, L3.allow | `core.hooksPath`, `settings.json` hooks, `settings.local.json` | `bossy.py setup` |
| | L3.mcp | `setup.mcp` server names in `.mcp.json` / `~/.claude.json` | `claude mcp add <name> ...` |
| 4 repos, toolchains | L4.repo, L4.pokey | each `repos[].checkout` is a clone; `kitlib/pokey` packages current | `git clone`, `npm ci --prefix kitlib/pokey`; JDK, Maven, Expo, venvs: `setup.checks`; shared installs `_deps-<repo>-<target>`: configuration.md "Dependency stores" |
| 5 local env | L5.runtime | `runtimes.*.isUp` (container engine, WSL) | WARN: a lease starts it; MANUAL only while `needsOwnerClickIf` answers |
| | L5.size, L5.browser, L5.cacheTask | counts fit RAM, browser policies, the cache-flush task | `setup -Size -Apply`, `setup -BrowserPolicy` |
| | L5.service, L5.services | the services inventory below, re-detected every run | `setup -Services -Apply` |
| | L5.env | lane services, tenant restore, masking | MANUAL `envy.py up`, `doctor`, `restore` |
| 6 phones | L6.sdk, L6.swarm, L6.avd | `adb`, `swarm.config.json`, AVDs from `devices.avd` | `phoney.py avd create` |
| 7 optional | L7.service | `media.stt`, `models.local` servers answer | optional; off on small machines |
| 8 verify | L8.tests, L8.heartbeat | tests, lint, parity; the session cron | MANUAL, commands printed |

**Container engine** (`runtimes.<docker|podman|colima>`; leased, started, stopped by `crafty.py runtime`): `isUp` = `<engine> info`.
Windows Docker Desktop runs on the services `com.docker.service` (starting it raises UAC), `WSLService`, `vmcompute`, `hns`, then
the `docker-desktop` WSL distro: with the services running, `docker desktop start` brings the engine up without a prompt
(`up`); `needsOwnerClickIf` = a probe that answers only while `com.docker.service` is stopped. Podman: `podman machine start`
(Testcontainers: `DOCKER_HOST` = its socket); Colima: `colima start`.

**Wiring:** hooks guard, guard-sendmessage, health, cleanup; `KIT_GUARD_BYPASS=1` passes a crashed guard (owner only),
`KIT_GUARD_WARM=0` = plain; jdtls-lsp off (owner 2026-12-01: ~11 GB/week).

## Presets (`setup -Size`, `kit.example.json` `setup.presets`)
`-Size` reads RAM, cores, GPU and free disk, picks the preset (RAM < 20 / 28 / 48 GB: machine16 / 24 / 32, else 64) and prints
current vs recommended; `-Apply` writes `kit.local.json` (backup beside it) and only raises a count while runs are live. Every
key stays a plain config key; override one by hand, the next `-Size` shows the difference (kit-tuned ones are off the dashboard
until changed: `kitbag.py settings explain <key>`). Lanes are also capped by RAM:
`laneShare` (0.6) x (RAM - `gate.keepFreeGB`) / laned envs / the env's `services[].ramGB` sum.

| Key | machine16 | machine24 | machine32 | machine64 | Source |
|---|---|---|---|---|---|
| `pool.size` / `pool.warm` | 3 / 1 | 5 / 1 | 7 / 2 | 10 / 2 | slots are disk, not RAM; under 100 GB free disk: 3 / 1; kit-tuned: `kitbag.py settings explain pool.size` |
| `localEnv.envs.*.lanes.max` | 1 | 2 (RAM cap) | 2 | 3 | lane = its `services[].ramGB` (measured per service) |
| phone lanes (`swarm.config.json`) | 0 (1 only with no lane up) | 1 | 2 | 3 | `devices.phoneGB` 4.5 per emulator, `phoneShare` 0.25 |
| `qa.lanes.web / api .parallel` | 1 / 2 | 2 / 3 | 3 / 4 | 5 / 5 | `qa.seatGB` web 1.5, api 0.4; kit-tuned: `kitbag.py settings explain qa.seatGB` |
| `gate.keepFreeGB` | 6 | 7 | 8 | 10 | configuration.md: 15% of RAM, min 6; builds queue instead of swapping |
| `models.mode`, `models.runOn.*` | cloud | cloud | cloud | unchanged | a local model needs `models.local.needGB` free beside lanes |
| `models.tiers.claude` | haiku / sonnet / opus | same | same | same | cheapest safe tier per phase |
| `cleanup.maxBrowserProfiles`, `idle.graceMinutes` | 2, 5 | 3, 8 | 4, 10 | 4, 10 | small disks and RAM free resources sooner; kit-tuned: `kitbag.py settings explain idle.graceMinutes` |
| `supervise.minDiskFreeGB` | 40 | 35 | 30 | 30 | earlier disk alarm on small drives |
Limited on small machines: several lanes, phone lanes beside a lane, the local model, parallel testers (RAM per seat).
OS task (`supervise.osTimer`; `heartbeat install|uninstall`; health re-registers an old one) runs python `tick.py`: idle -> stop the dashboard server; live -> `kitbag.py serve ensure`.

## Services inventory (`setup -Services [-Apply] [-Detect <json>]`)
Wanted: every `localEnv.envs.*.services[]` named like MySQL / MariaDB, Elasticsearch / OpenSearch, Redis, a queue or a mail sandbox, with its
port, version and `ramGB`. Found: listening ports (and their process), running Windows services, `docker ps`, WSL distros, versions
(MySQL / MariaDB greeting packet, the search root endpoint, Redis `INFO server`, read on each wanted port; no credentials are used). A service is classed by its name, else by the program its `start` runs. Decision per service:
| Decision | When | Effect |
|---|---|---|
| reuse | a service of that kind runs and its version fits | `-Apply` sets that port (a container's published one) in the lane's `services[].port`; nothing of yours is changed |
| kit | the service has a `start` command and its port is free | the kit starts it on lease, no container |
| running | an instance of that kind already listens on the port | used as is |
| docker | none found, or a version the lane cannot use | the kit's own container on its port |
| conflict | the port belongs to another program | the next free port (not another lane's, not a kind's default) goes into `services[].port` on `-Apply` |
Never stopped, reconfigured or deleted; a lane writes only its own new schema. Low RAM: reuse beats a container (the table says
so). `-Apply` records the decisions in `.state/setup-services.json`, writes the chosen ports (a MySQL service: `db.host` / `db.port`) into `kit.local.json` (backup `.bak`), then runs `envy.py doctor` on those lanes: a port FAIL puts the old file back (exit 1). `setup -Check` re-detects each run and flags a reused service that moved or went.

## Org layer
A private org repo at `<kit>/org` (git-ignored; `org.repo`, else a kit remote's `<url>-org`): `bossy.py setup` clones / pulls it
and writes `rules/org/`; health says when it is missing, behind or unpushed. It holds `kit.org.json` (settings), `rules/*.md`,
`notes/org/`, `notes/project/<p>/` (role rules too: `note inject`; only here; `note push`; repo docs: `note render`), `projects/<p>.md` (module audits),
`skills/<name>/` (setup links each to `skills/<name>`: a junction on Windows, a symlink elsewhere, git-excluded; a folder already
there wins; its router rows: the org note `org-router`).
- **Settings**, last wins: kit default < org < user (`kit.personal.local.json`) < machine (`kit.local.json`) < byKind < byRepo
  < run args < class c clamp; objects (kit's too) merge per key, named lists per `name`; the org's `_locks: {key: reason}` holds; `tracker.owner`,
  `memory`, `guard.writeRoots`, `setup.ownerOnly`, `deploy.ssh.key` never come from it. `kitbag.py settings explain <key>`.
- **Rule text**, same order, by `{#<id>}` (router row: its first cell; `kitbag.py rules`); rule notes too
  (`{#<id> @<role>}`: their step 0, the main session's start).
- **Never public:** pre-push refuses `org/`, `rules/org/`, `*.local.*` paths and `orgTerms` on every remote. Standing rules and "my
  tasks only" filters are keyed to the person (`tracker.owner`, else git `user.email`).

## Backup and restore of layer 0
`backup-local -Out <file> [-Full] [-Force]`: `kit.local.json`, `localFiles`, `localOnly` paths, `*.local.*` (rules too) and `.state`
(files under 20 MB; not bulk folders such as media, runtimes, backups; `-Full` keeps them) in one AES-256-GCM zip (passphrase prompt or `KIT_BACKUP_PASSPHRASE`).
`restore-local -In <file> [-Force]` writes them back and keeps any file newer on disk (exit 1, listed) unless `-Force`.
