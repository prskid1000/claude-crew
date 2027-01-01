# Setup: from cloned repos to a working kit
Sections: L8-10 Basics · L12-24 Steps · L26-40 Interview · L42-45 Summary · L47-97 Setup groups · L99-126 Layers ·
  L128-153 Wiring · L155-180 Presets · L182-196 Services inventory · L198-213 Org layer · L215-219 Backup and restore of layer 0

Two parts: the machine (`bossy.py setup -Check`: PASS / MISSING / WARN / MANUAL per layer, each with its fix; it never
installs or logs in) and the way of working ("Interview"). Every check id in "Layers (checks)" has a test.

## Basics
Secrets only in `*.local.*` files; layers and locks: "Org layer"; every switch: FEATURES.md; standing rules: FEATURES.md
"Coordination"; deploy words: `skills/opsy/references/deploys.md`.

## Steps
1. Install git, Python 3.12+ and Claude Code (layer 1); clone the kit: `git clone <kit repo> <workspace>/.claude`; then
   `python -m pip install psutil`.
2. A new org: `bossy.py setup -WriteLocal`, fill `kit.local.json` (repos, git host, tracker), create the org repo ("Org
   layer"). Joining one: get the owner's `kit.local.json` or an encrypted backup ("Backup and restore of layer 0"; never a
   login file), then:
   `bossy.py setup -Onboard -Template <file> [-Preset machine16|24|32|64] [-Root <repos dir>]` (org config kept, paths and
   counts for this machine, owner-only items and secrets dropped, a login stub with names only).
3. By hand: `<host CLI> auth login`, `skills/pokey/targets.local.json`, `npm install --prefix kitlib/pokey`, the repo clones, a UAC
   click if the container engine is stopped, `setup -Services -Apply`, the tenant restore (`skills/envy/references/db.md`).
4. `setup -Check` until MISSING is 0 (`kitty` kinds setup / recover work the missing layers and ask only for MANUAL rows).
5. Open Claude Code and say "set me up": the coordinator runs "Interview". The first idle sweep runs the essential kit
   tests (`kit-tests-full.txt`).

## Interview
The coordinator (ROUTER R21) asks with AskUserQuestion; `kitbag.py settings mode interview` backs it. A later change ("switch
me to semi-auto", "I'm testing only today", "turn off <switch>") skips the questions: the coordinator maps it to `mode`,
`roles` or the switch's key, writes only that answer (plus `who`), then steps 2-3. `--change` re-asks all.
1. `interview [--answers <file>] [--change]` prints `{who, roles, mode, pending, questions}`: ask the `questions` (<= 4) as
   given, add the answers to the file (`{"<id>": "<label>" | [labels]}`), rerun until `pending` is 0.
2. `interview --answers <file> --plan`: show "Summary" word for word, then one ask: Apply / Change.
3. Apply: `interview --answers <file> --apply` (all checked first: a refusal writes nothing; an org pull or push can stop
   it: rerun). In your session your answer is your word; a spawned agent's class b off needs `--decision`. Relay the
   `applied <layer>` lines. Change: drop the answers to redo, back to step 1.

It asks, in order: **who** (`owner`, `teammate`; an agent passes `recover`), **roles** (FEATURES.md "Roles"), **mode**
(FEATURES.md "Modes"), one question per "Setup groups" group, then per area Keep / Review for the other switches. Only
your roles' and layers' keys, not org-locked, not set yet (`--change`: set ones too); the recommended option first. The git
host type, phone lanes and CLIs on PATH are detected, not asked.

## Summary
`--plan` prints it (`SETUP PLAN` line, groups, per FEATURES.md area `ON` / `OFF` / `SET` / `LOCKED` / `REFUSED` rows, kit
decides, detected, needs a person, next, `Confirm: Apply / Change`); `--apply` prints it again plus one `applied <layer>`
line per layer; a later change shows only its diff. `ON` = off, none, false or empty -> a value; `OFF` = the reverse.

## Setup groups
The interview reads this table at run time: one question per group; the picked option sets each key in its Sets (each a
FEATURES.md "Switches" row; lint SET-FEATURE). A group's first row holds Roles, Ask if, Skip if and Question; each row is
one option, the kit default first.
- **Ask if / Skip if:** any one atom holds: `mode=<m>`, `role=<r>`, `<group>=<option>`, `<key>=<value>`, `<key>!=<value>`;
  an atom naming an unsettled group holds the question back a round.
- **Implies** `<group>=<option>`: that group is settled, not asked. **Detail:** a key asked next as free text.
- **`kit`:** switches the kit decides: never asked, the layers' value, listed in the plan.

| Group | Roles | Ask if | Skip if | Question | Option | Sets | Implies | Detail |
|---|---|---|---|---|---|---|---|---|
| `dev-method` | dev, lead | | `mode=tdd, mode=bdd, mode=spec-driven` | How do agents start a change? | code first | `steps.dev.spec=current` `steps.dev.tests=after` | | |
| | | | | | spec first | `steps.dev.spec=spec-first` `steps.dev.tests=after` | | |
| | | | | | test first | `steps.dev.spec=current` `steps.dev.tests=test-first` | | |
| | | | | | bdd | `steps.dev.spec=spec-first` `steps.dev.tests=bdd` | | |
| `local-tests` | dev, lead | | | Do agents test each change on the local env before its MR? | every change | `steps.dev.local=block` `steps.dev.gate.merge=block` | | |
| | | | | | only when I say | `steps.dev.local=off` `steps.dev.gate.merge=warn` | | |
| | | | | | warn only | `steps.dev.local=warn` `steps.dev.gate.merge=warn` | | |
| `testing-docs` | dev, test, lead | | | Which testing docs do agents write? | human and AI | `steps.docs.testing-doc=on` `steps.docs.testing-ai=on` `steps.docs.goals=on` | | |
| | | | | | human only | `steps.docs.testing-doc=on` `steps.docs.testing-ai=off` `steps.docs.goals=on` | | |
| | | | | | AI only | `steps.docs.testing-doc=off` `steps.docs.testing-ai=on` `steps.docs.goals=on` | | |
| | | | | | none at all | `steps.docs.testing-doc=off` `steps.docs.testing-ai=off` `steps.docs.goals=off` | | |
| `review` | dev, lead | | | What do review findings do? | fix rounds | `steps.dev.review=blocking` | | |
| | | | | | follow-ups | `steps.dev.review=advisory` | | |
| `person-steps` | dev, lead | `mode=manual, mode=semi-auto` | | Where do you step in yourself before merge? | nowhere | `steps.dev.localPerson=off` `steps.dev.reviewPerson=off` | | |
| | | | | | review | `steps.dev.localPerson=off` `steps.dev.reviewPerson=on` | | |
| | | | | | local and review | `steps.dev.localPerson=on` `steps.dev.reviewPerson=on` | | |
| `merge` | dev, lead | | `mode=autonomous` | Who merges the MRs? | agents | `steps.dev.merge=auto` | | |
| | | | | | agents, some repos me | `steps.dev.merge=auto` | | `holdMerge` |
| | | | | | me | `steps.dev.merge=mr-only` | `tracker-moves=up to review` | |
| `tracker-moves` | dev, lead | | `tracker.type=none, mode=autonomous` | Which task statuses do agents set? | all | `steps.tracker.inProgress=on` `steps.tracker.review=on` `steps.tracker.failedReview=on` `steps.tracker.promoted=on` | | |
| | | | | | up to review | `steps.tracker.inProgress=on` `steps.tracker.review=on` `steps.tracker.failedReview=on` `steps.tracker.promoted=off` | | |
| | | | | | none | `steps.tracker.inProgress=off` `steps.tracker.review=off` `steps.tracker.failedReview=off` `steps.tracker.promoted=off` | | |
| `qa-depth` | test, lead | | | How deep do test runs go? | by task kind | `testing.strategy.bug=regression` `testing.strategy.feature=scenario` `testing.strategy.default=full` | | |
| | | | | | full | `testing.strategy.bug=full` `testing.strategy.feature=full` `testing.strategy.default=full` | | |
| | | | | | smoke | `testing.strategy.bug=smoke` `testing.strategy.feature=smoke` `testing.strategy.default=smoke` | | |
| `qa-failed` | test, lead | | `tracker.type=none` | What happens when QA fails a task? | failed testing, findings as Items | `process.qaResult.fail=role` `process.qaResult.newDefect=items` | | |
| | | | | | reopen, findings as Items | `process.qaResult.fail=reopen` `process.qaResult.newDefect=items` | | |
| | | | | | leave it to me | `process.qaResult.fail=none` `process.qaResult.newDefect=none` | | |
| `reports` | test, ops, lead | | | Where do reports go? | markdown | `reports.type=markdown` | | |
| | | | | | html | `reports.type=html` | | |
| | | | | | gdocs | `reports.type=gdocs` | | |
| | | | | | confluence | `reports.type=confluence` | | |
| `deploy-asks` | ops, lead | | | Who starts a deploy? | my word only | `deploy.trigger=owner` | | |
| | | | | | agents ask me | `deploy.trigger=ask` | | |
| | | | | | agents ask, some envs never | `deploy.trigger=ask` | | `deploy.hold` |
| `kit` | | | | | | `testing.cadence` `tests.policy.kit.on` `lint.refLegacy` `steps.dev.ci` `steps.dev.debate` `steps.dev.learn` `steps.test.learn` | | |
| | | | | | | `steps.test.noteAudit` `steps.test.strongRetry` `steps.dev.localStrong` `build.mavenOffline` `params.learning` `steps.watch.flags` | | |
| | | | | | | `steps.watch.parity` `supervise.osTimer` `testTraffic.mark` `memory.keepDefault` `docs.diagram` `models.local.overflow` `deploy.schedule.mode` | | |
| | | | | | | `steps.dev.precheck.TITLE` `steps.dev.precheck.SECTIONS` `steps.dev.precheck.PROSE` `steps.dev.precheck.UI` | | |
| | | | | | | `steps.dev.precheck.LINKS` `steps.dev.precheck.EOL` `steps.dev.precheck.BEHIND` `steps.dev.precheck.LINT` | | |

## Layers (checks)
| Layer | Id | What | Why / fix |
|---|---|---|---|
| 0 local files | L0.config | `skills/crafty/kit.local.json` | all org config; `restore-local -In <backup>` or `setup -WriteLocal` |
| | L0.localfile | `localFiles` (`skills/pokey/targets.local.json`) | test logins, per person, never copied |
| | L0.org | `org/` ("Org layer") | org settings, rules, role rules, lessons |
| | L0.rules | `rules/org/`, `rules/*.local.md` | org rules, personal rules |
| | L0.localOnly | every `localOnly` path | org-only skills and rules |
| | L0.state | `.state/learning.jsonl` | lessons, decisions, outcomes, params; empty on a new machine |
| 1 base tools | L1.git, L1.python | git, Python 3.12+ (the real `python.exe` first on PATH) | the `winget` / `brew` line printed |
| | L1.packages | Python packages: psutil needed, the others optional | the `pip` line printed |
| | L1.claude, L1.ffmpeg, L1.jq | Claude Code CLI, ffmpeg (evidence video), jq | optional: WARN |
| 2 CLIs, logins | L2.host, L2.hostauth, L2.trackerStatuses | the git host's CLI and login; each tracked list's statuses map to a kit role | MANUAL `<cli> auth login`; `crafty.py tracker roles` |
| | `setup.checks` | the org's CLIs (tracker, gws, aws ...): `{layer, name, what, verify, fix, optional}` | ids `L<layer>.<name>` |
| 3 wiring | L3.hooks, L3.settings, L3.allow | `core.hooksPath`, `settings.json` hooks ("Wiring"), `settings.local.json` | `bossy.py setup` |
| | L3.mcp | `setup.mcp` server names in `.mcp.json` / `~/.claude.json` | `claude mcp add <name> ...` |
| | L3.ideIgnore | VS Code in use: `<workspace>/.vscode/settings.json` `python.analysis.ignore` holds the runtime and worktree folders (IDE diagnostics on agent files reach the session) | MANUAL: WARN names the missing globs |
| 4 repos, toolchains | L4.repo, L4.pokey | each `repos[].checkout` is a clone (no path set: the check prints the clone command into `reposRoot` and the `kit.local.json` line); `kitlib/pokey` packages current | `git clone`, `npm install --prefix kitlib/pokey`; JDK, Maven, Expo, venvs: `setup.checks`; shared installs: configuration.md "Dependency stores" |
| 5 local env | L5.runtime | `runtimes.*.isUp` (container engine, WSL) | WARN: a lease starts it; MANUAL only while `needsOwnerClickIf` answers |
| | L5.size, L5.browser, L5.cacheTask | counts fit RAM, browser policies, the cache-flush task | `setup -Size -Apply`, `setup -BrowserPolicy` |
| | L5.service, L5.services | "Services inventory", re-detected every run | `setup -Services -Apply` |
| | L5.env | lane services, tenant restore, masking | MANUAL `envy.py up`, `doctor`, `restore` |
| 6 phones | L6.sdk, L6.swarm, L6.avd | `adb`, `swarm.config.json`, AVDs from `devices.avd` | `setup -WriteLocal` (a stub to fill in), `phoney.py avd create` |
| 7 optional | L7.service | `media.stt`, `models.local` servers answer | optional; off on small machines |
| 8 verify | L8.tests, L8.heartbeat, L8.timer | tests, lint, parity; the session cron; the OS task `claude-crew-heartbeat` | MANUAL, commands printed; L8.timer: `bossy.py setup` |

**Container engine** (`runtimes.<docker|podman|colima>`, leased by `crafty.py runtime`): `isUp` = `<engine> info`. Docker
Desktop on Windows starts without a prompt once `com.docker.service` runs (a UAC click; `needsOwnerClickIf` until then).

## Wiring
`settings.json` hooks (check L3.settings); no switch: removing one drops its safety (force pushes, stray writes, ungated
builds, context handoffs); change them only in a kit worktree.

| Event | Hooks |
|---|---|
| SessionStart | `bossy.py health`, `practice_capture.py notice`; async: `bossy.py cleanup -IfDue -Quiet`, `bossy.py health -Fetch`; after a compaction: `lib/compact.py after` (task, messages, step put back) |
| PreCompact | `lib/compact.py before` (what the summary must hold) |
| UserPromptSubmit | `practice_capture.py hook` (drops an agent's `WAITING:` notice, adds the WAKE lines to a `wake wait` notice) |
| PreToolUse | `guard_client.py` (Bash, PowerShell, Edit, Write, MultiEdit, NotebookEdit, Read, Grep, Monitor, Agent); `bossy.py guard-sendmessage` (SendMessage) |
| PostToolUse | `lint_changed.py` (Edit, Write, MultiEdit), `ctx_hook.py` (every tool; the first after a compaction: the ids its summary lacks) |
| Stop, SubagentStop | `bossy.py stop-wait` (a wait with no waker: blocks once; crew SKILL "Waits") |

Each hook carries a `statusMessage` label (`kit: ...`). A kit crew agent run with `--agent` (local or headless) gets no router,
status or owner-turn line from SessionStart (a crew agent loads its notes itself); the async cleanup and fetch still run, gated.
Bytecode (owner dec-turn-one): one folder, runtime path `pyc` (`<kit>/.runtime/cache/pyc`; `cleanup` drops a removed folder's).
Hooks pass `-X pycache_prefix=`; any kit python sets it on `_kit` import and hands it to its children; the settings env sets
`PYTHONDONTWRITEBYTECODE` empty. A machine `PYTHONPYCACHEPREFIX` to the same folder is optional. Health warns while writes are
off or the folder differs.

The guard hook has `onFailure: block`: a guard that cannot start blocks the call (owner dec-make-guard). The guard client
hands each call to a warm `guard_server.py`; env flags `KIT_GUARD_BYPASS`, `KIT_GUARD_WARM`: FEATURES.md "Switches outside
the settings catalog". Plugin jdtls-lsp stays off (~11 GB/week). `pyrightconfig.json` keeps
Pyright's diagnostics to syntax errors (the rest was 2 M tokens a day of false findings on the kit's imports). Pyright reads
only the config of the folder the session starts in: started in the workspace, put there a `pyrightconfig.json` with
`{"ignore": [".claude/.runtime", ".claude/.state", ".kit-worktrees"]}`.

## Presets
`setup -Size` (`lib/setup_check.py` PRESETS; overrides: `setup.presets`) reads RAM, cores, GPU and free disk, picks the
preset (RAM < 20 / 28 / 48 GB: machine16 / 24 / 32, else 64) and prints current vs recommended; `-Apply` writes
`kit.local.json` (backup beside it), only raising counts while runs are live. A hand override stays and shows as a
difference on the next `-Size`. Lanes are also capped by RAM (`laneShare`).

| Key | machine16 | machine24 | machine32 | machine64 | Source |
|---|---|---|---|---|---|
| `pool.size` / `pool.warm` | 3 / 1 | 5 / 1 | 7 / 2 | 10 / 2 | disk, not RAM: under 100 GB free, 3 / 1; kit-tuned: `kitbag.py settings explain pool.size` |
| `localEnv.envs.*.lanes.max` | 1 | 2 (RAM cap) | 2 | 3 | each service's measured `services[].ramGB` |
| phone lanes (`swarm.config.json`) | 0 (1 only with no lane up) | 1 | 2 | 3 | the preset's count, capped at `phoneShare` x free RAM / `gate.kindGB.emulator` per emulator |
| `qa.lanes.web / api .parallel` | 1 / 2 | 2 / 3 | 3 / 4 | 5 / 5 | RAM per seat; kit-tuned: `kitbag.py settings explain qa.seatGB` |
| `gate.keepFreeGB` | 6 | 7 | 8 | 10 | 15% of RAM, min 6: builds queue instead of swapping |
| `models.mode`, `models.runOn.*` | cloud | cloud | cloud | unchanged | a local model needs `models.local.needGB` free beside lanes |
| `models.tiers.claude` | haiku / sonnet / opus | same | same | same | cheapest safe tier per phase |
| `cleanup.maxBrowserProfiles`, `idle.graceMinutes` | 2, 5 | 3, 8 | 4, 10 | 4, 10 | frees resources sooner; kit-tuned: `kitbag.py settings explain idle.graceMinutes` |
| `supervise.minDiskFreeGB` | 40 | 35 | 30 | 30 | earlier disk alarm on small drives |

The OS task `claude-crew-heartbeat` (`supervise.osTimer`; Windows Task Scheduler, cron or launchd) is a background check every 5
minutes (`supervise.osTimerTickMinutes`). It runs `tick.py`: when nothing runs it stops the dashboard server; while a run is live
it runs `kitbag.py serve ensure`.
- Install: `bossy.py setup` (a second run changes nothing) or `bossy.py heartbeat install`, only from the live clone;
  health puts back a missing or moved one.
- See: `bossy.py heartbeat status`, `bossy.py setup -Check` (L8.timer), or the OS task list.
- Remove: `bossy.py heartbeat uninstall`; setup and health then leave it off.
- An old task `claude-crew-heartbeat-<code>` is replaced by setup or the next session start, once the new one ran well.

## Services inventory (`setup -Services [-Apply] [-Detect <json>]`)
Matches each `localEnv.envs.*.services[]` entry (database, search, cache, queue, mail sandbox) against what runs here:
listening ports, Windows services, `docker ps`, WSL distros, versions read without credentials.

| Decision | When | Effect |
|---|---|---|
| reuse | one of that kind runs, version fits | `-Apply` sets its port in `services[].port` |
| kit | a `start` command and a free port | started on lease, no container |
| running | that kind already listens on the port | used as is |
| docker | none found, or a version the lane cannot use | the kit's own container |
| conflict | another program holds the port | the next free port into `services[].port` on `-Apply` |

Your services are never stopped, reconfigured or deleted; a lane writes only its own new schema. `-Apply` records the
decisions in `.state/setup-services.json`, writes the ports into `kit.local.json` (backup `.bak`) and runs `envy.py doctor`
on those lanes: a port FAIL puts the old file back (exit 1).

## Org layer
A private org repo at `<kit>/org` (git-ignored; `org.repo`, else a kit remote's `<url>-org`): `bossy.py setup` clones or pulls
it and writes `rules/org/`; health says when it is missing, behind or unpushed. It holds `kit.org.json` (settings),
`rules/*.md`, `notes/org/`, `notes/project/<p>/` (role rules too: `note inject`; `note push`, `--task <id>`: as
an MR; repo docs: `note render`), `projects/<p>.md` (module audits) and `skills/<name>/` (setup links each to `skills/<name>`: a
junction on Windows, a symlink elsewhere, git-excluded; a folder already there wins; its router rows: the org note `org-router`).
- **Settings** (the one layer order; later wins): kit default (`kit.example.json`, registries) < org (`kit.org.json`) <
  personal (`kit.personal.local.json`) < machine (`kit.local.json`) < `steps.byKind.<kind>` < `steps.byRepo.<repo>` < run
  args < class c clamp. Objects (the kit's too) merge per key, named lists per `name`; an org `_locks: {key: reason}` holds
  against every later layer; `tracker.owner`, `memory`, `guard.writeRoots`, `setup.ownerOnly`, `deploy.ssh.key` never come
  from the org. Each layer and the winner: `kitbag.py settings explain <key>`.
- **Rule text**, same order, by `{#<id>}` (router row: its first cell; `kitbag.py rules`); rule notes too (`{#<id> @<role>}`:
  their step 0, the main session's start).
- **Never public:** secrets live only in `*.local.*` files (test logins: `skills/pokey/targets.local.json`); pre-push refuses
  a key in a pushed commit (gitleaks, else the kit's key forms), `org/`, `rules/org/`, `*.local.*` paths and `orgTerms` on every remote. Standing rules and "my tasks only" filters are keyed
  to the person (`tracker.owner`, else git `user.email`).

## Backup and restore of layer 0
- `backup-local -Out <file> [-Full] [-Force]`: `kit.local.json`, `localFiles`, `localOnly` paths, `*.local.*` (rules too) and
  `.state` files under 20 MB (bulk folders such as media, runtimes, backups: only with `-Full`) in one AES-256-GCM zip
  (passphrase prompt or `KIT_BACKUP_PASSPHRASE`).
- `restore-local -In <file> [-Force]` writes them back; a file newer on disk is kept and listed (exit 1) unless `-Force`.
