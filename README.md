<p align="center"><img src="assets/claude-crew.svg" alt="claude-crew" width="330"></p>
<p align="center"><b>A crew of AI agents that builds, tests, ships and watches your code, with one coordinator in charge.</b></p>
<p align="center"><img src="assets/badges.svg" alt="license MIT · agents: Claude Code · scripts: PowerShell 7, Python 3 · telemetry: none"></p>

# claude-crew

Kit map (every command, step, decision and loop), on demand: `python -X utf8 skills/bossy/kitbag.py flow --html [out.html]` (default `.runtime/cache/kit-flow.html`).

A multi-agent dev + QA kit for Claude Code for **any project type**: any stack, migration tool,
local env shape, test env, deploy mechanism and tracker. Org specifics live only in git-ignored config
(settings layers, the private "Org layer"). Core defaults assume no tenants, no web + API + app trio, no database
engine, migration tool, testing docs or deploy mechanism: each is a built-in or adapter that runs only when config selects it.

## The crew
The owner talks to the coordinator; it routes each request to a workflow or one crew member (`kit.example.json` `_manifest`).
Board and disagreements: AGENTS.md "Crew".

## Flows
- `/buildy`: devy codes and tests on the local env in a loop, revy reviews, the workflow merges; only a person's `deploy <env>`
  ships it (`deploy.trigger`).
- `/testy`: checky lead / test / verify per testing doc; the result rule closes the task, fails it back to dev or files one [Bug].
- Every task the kit builds: rendered from a spec (`skills/crafty/crafty.ps1` "task spec": description, Items and Decisions checklists, its
  line on the parent's Items; `tracker create` refuses free text but a QA / watch defect keyed `qa-` / `watch-`, `tracker describe` one that drops a section), the process.docs links before promoted; the rollup closes a parent once every subtask is
  closed (one comment).
- **Status roles**: tasks move through fixed roles, never board names: open -> inProgress -> review -> promoted (all MRs merged)
  -> inTest (deployed) -> closed; review -> failedReview (a person or revy rejects) or inProgress (review changes); failedReview,
  failedTesting -> inProgress; inTest (or promoted: undeployed) -> failedTesting; any role -> inProgress on a new code round
  (`tracker status -Back '<why>'`). Forward skips pass; other moves, a sibling agent's write while the task's round owner is live,
  repeats and stale QA results (MRs merged after the run started) are refused; a parent = its least complete open child. Per scope
  (ClickUp list, Jira project, Linear team, repo) the adapter verb `statuses` reads the live names (cached a day, again on an
  unknown name) and maps them to roles by name and type; `tracker.statusMap.<scope>.<role>` overrides, `tracker.statuses` holds the
  default names. A role the scope lacks: that step is skipped; a live name of no role: supervise WATCH. Check: `crafty.ps1 tracker
  roles <scope>`. The local env: one shared
  instance per env, branches as layers. WIP commits after every dev-flow step: a fresh agent loses nothing after a crash. The kit
  learns from every run (`/tidy`) and fixes itself in a kit worktree.

## Budget and handoff
The rule: "Configuration" `budget`; per-tool defaults: `kit.example.json` `budget`. Models (`MODELS` in each workflow; `agents[].model` / `items[].model`
win; owner 2026-11-26): build, fix, docs, test, debate, `complex` = sonnet; review, verify, audit, spike, one stronger
retry = opus; steps (ci, ship, track, close, learn) = haiku. Agents spawned by hand: their agent file's `model`.

Handoff: the first of 80% x the tool's cap and `budget.agentCap.<role>`; kit sized to
min(`budget.window`, the cap) (past: WATCH; self-check: C1).

### Context plan
Per session (`bossy.ps1 usage -Context`): kit instructions target 30k, max 50k (`budget.instructions`); the
others: the role's p90 (`usage.context.slice.<key>`); over: WATCH with its rule, then ACT. Rules: LESSONS.md
"Decisions".

## Leases
One rule (`lib.ps1` `Update-KitLease`, lint LEASE-HOLDER) for env services, browser tabs, phones, builds, runtimes, worktree slots;
only owner holds (`envy.ps1 up -Owner`, phone `manual`) keep minutes, with a reminder.
Worktree slots (`crafty.ps1 wt lease / release / pool`): a fixed pool per repo (`pool.size`), created lazily, never deleted; a
released slot keeps its build caches and goes detached, a fair queue when all are leased; a slot belongs to the board session that
leased it: another live session's release (the same lease name) keeps it. Names: "Worktrees and lanes".
Local AI, held by a process: `local-stt` (`skills/pokey/media.md`) one job, RAM via the memory gate; `local-model`
(`crafty.ps1 local`) `models.local.maxConcurrent` seats.
GPU (`gpu.exclusive.<kind>`, `lib.ps1` `Use-KitGpu`): one kind at a time (e.g. lane emulators), others wait (`waiting for GPU:
held by <holder>`); `processes` (regex) hold it; `idleExcept` (the kind's own backend): also waits on any other nvidia-smi process,
or over `idleMaxMB` (512) with its backend down; `minFreeMB` (caller's, lanes 2048; 0 off): waits while `memory.free` is lower,
then refuses naming the processes; no nvidia-smi: one warning.
Test locks (`repos[].exclusiveTests` `[{dir, match, lock}]`, `lib.ps1` `Use-KitLock`): a `check -Step test` under `dir` whose test
names or sources match `match` (no names: all) holds `lock`; others queue up to the learned `gate.waitMinutes` (context
`lock:<name>`), then exit 3; an ended holder is dropped; supervise RAM rows show `lock <name>`.
- **End:** an agent ends with `bossy.ps1 release -Agent <id>` (every lease of that id: lane + its emulator, env and its layers, GPU, build, tabs);
  `board leave` and /buildy, /testy after each agent stage repeat it. A holder on the board with no live entry is dead (its holder
  pid is the shared session process); `supervise -AutoFix` reclaims every kind after the grace (lanes stop with `emu kill`).
- **Activity** (`lib.ps1` `Get-KitLastActivity`, for leases, STUCK and stale board rows, shell owners): the newest board beat or
  transcript write (+ task outputs it names); a workflow step counts under any run name it joined with.
- **Log:** `.state/leases.jsonl` (`lib.ps1` `Write-KitLeaseLog`): a line per acquire / release / reclaim / down (kind, name, agent,
  session, run, since, reason); past 1 MB the newest half kept. Last used: `bossy.ps1 status`, lane and env status.

## Worktrees and lanes
- **Pool slots** (`crafty.ps1 wt lease`): per repo, folder `<bird>-<repo>`, shown `<repo>·<Bird>`
  (`nn`: `slot-<nn>-<repo>`); agents lease one per branch and release it; a free slot sits detached at `origin/<target>`, never on a
  stale branch; warm free slots: 7-day p90 + 1 (`pool.warm` first).
- **Lanes** (envy; ids `localEnv.laneIds`: `skills/envy/reference.md` "Names"): `nn` lane `lane-<nn>`, worktrees
  `lane-<nn>-<repo>` on local branch `lane/<nn>`; `bird` `<product>-<bird>`, `lane-<product>-<bird>-<repo>`, `lane/<product>-<bird>`;
  never pushed: the target + task branches merged as layers. Older names (`localenv-<env>-<repo>`, `localenv/<env>`; nn: the
  bird ones) move when the lane is idle (`envy.ps1 lanes -Migrate [-DryRun]`; supervise each sweep, `-LanesOnly`), which
  also removes clean worktrees of `localenv/*` branches no lane owns, deletes `[gone]` branches merged into the target and
  backups fully on origin, and lists the rest.
- **One lane name:** output shows `<product>·<Bird>`; state and logs keep the id (older ids group as today's); `-Env` takes either (ui-check: LANE-ID).
- **Lanes in sync** (`wt pool -Sync` -> `envy.ps1 lanes -Sync`): an idle lane is rebuilt as a build would (`origin/<target>` +
  open layers + prepare; merged layers dropped; a conflict: left as it was, listed); `lane/*` track no upstream; Branches tile:
  `base @ <sha> · behind N · test merges N`.
- **Many to many:** any task branch builds into any lane (merged onto its target); the slot keeps the task's own code. A lane
  branch no worktree holds is pruned (commits on no remote kept first as tag `backup/<branch>-<sha>`).
- **Repo sync** (`wt pool -Sync`, plain `wt pool` previews it; supervise every `sync.everyMinutes`): one fetch per repo, every local branch strictly behind its
  upstream fast-forwarded (checked out: only when clean), merged branches whose upstream is gone deleted; diverged or dirty ones
  are listed (dashboard Branches tile), never touched.

## Pause and resume
- **Checkpoints** (both paths): each agent runs `crafty.ps1 checkpoint` at every step boundary (worktree, commit, testing goals,
  loop round, MR, review, CI, testing doc, tracker, merge; QA: each check): `work/agents/<id>/resume-<run>.json` + `.md` (per run: same-named agents never overwrite; an old `resume.json` is still read). Kit
  state is written atomically (temp + rename) or appended; leases, gate slots and board entries keep their process id with its
  start time (a pid reused after a cold boot holds nothing); a lock whose holder died is taken at once (Windows).
- **Pause** (power off, a day offline): `bossy.ps1 pause -All | -Run <run> [-Reason]` returns in seconds; `pause -Status`
  says "safe to power off" (exit 1 until then; `-Wait <min>` blocks): every agent left, or at a checkpoint with a clean
  worktree and no build. The paused agents' gated builds stop at once (queued ones never start: `redo`); agents read `KIT PAUSE` (AGENTS.md
  "Pause") after every tool call (PostToolUse hook) and `board beat`, let a git or MR call finish, checkpoint `-Next 'redo: <step>'`, commit WIP locally,
  release leases, leave the board `paused`; a background finisher stops env services no live holder needs;
  `.state/pauses/` records runs, launch records, agents, checkpoints and worktree heads. Nothing after it needs the network.
- **Crash** (power loss, kill): SessionStart `health` marks dead board entries and launch records crashed: `paused/crashed runs: N -> bossy.ps1 resume`.
- **Resume**: `bossy.ps1 resume -All | -Run <run> [-Wait <min>] [-Hours 24] [-MaxSeconds 150]`: paused runs and runs crashed
  in `-Hours` (a journal ended at its last phase: closed, not listed; also `health`, `pause`); lines stream; past `-MaxSeconds`
  a `partial:` line names the rest; offline: says so, stops. Per agent a brief (`work/agents/<id>/resume-<run>-brief.md`) AT
  its next step: done steps verified (commit, MR state), never redone; the interrupted step's diff and journal results
  (`resumeFromRunId`) kept; a run with all MRs merged skipped; then the exact Workflow call; `board join` shows the CHECKPOINT.
  `launch -RunId` re-binds the self record to the new session; a run is live while a record's holder lives or its folder was
  written within `supervise.stuckMinutes` (then STUCK; STOPPED when every holder is gone).
- Kept: commits, diffs, MRs, tracker, decisions, checkpoints, launch records, program state (`bossy.ps1 program set|get`).
  Lost: agent conversations (fresh agent from its brief), running builds (rerun), env processes (next lease), browser logins.

## Install
```powershell
git clone https://github.com/prskid1000/claude-crew <workspace>/.claude
pwsh -File <workspace>/.claude/skills/bossy/bossy.ps1 setup -WriteLocal   # git hooks, excludes, .runtime/.state, local config stubs
```
Needs pwsh 7, Python 3.8+, git, Node 18+, `glab` or `gh`; optional: the tracker CLI, `gws`, the Android SDK. Fill
`skills/crafty/kit.local.json`, `skills/pokey/targets.local.json` (the only place for passwords), phones: `swarm.config.json`;
`npm install` in `skills/pokey`. Update: `git pull` once nothing runs. A new machine: `SETUP.md` (`bossy.ps1 setup -Check`, `-Onboard`).
Org specifics: the org layer below; personal: `kit.personal.local.json`, `rules/*.local.md`, `ROLES.local.md`; machine:
`kit.local.json`; org-only skills in `localOnly`.
## Org layer
A team's shared private settings and rules: a private org repo at `<kit>/org`, never in this kit. Layers, rule ids, locks,
setup and the push gate: SETUP.md "Org layer".
## Using it
- Ask the main session; the Router launches the rest. The heartbeat (`bossy.ps1 supervise -AutoFix -Brief`: a recurring durable
  session cron, plus the opt-in OS timer `bossy.ps1 heartbeat install|uninstall|status` that ticks every `supervise.osTimerTickMinutes` (5) and runs it once the last sweep is a beat old (a session skips one under half a beat),
  `adapters/os-timer.ps1`) writes the dashboard ("Live supervisor dashboard" below; alone: `bossy.ps1 status
  [-Watch]`). Its stdout (`supervise.output`): `html` (default) = the page link, one line per ACT /
  WATCH and auto-fix, a count line; `chat` = the tables; `both`. `supervise.publish` (unset = off): a pwsh command run detached
  after each write, `$env:KIT_SUPERVISE_HTML` = the page, `$env:KIT_SUPERVISE_RUNS` = its run pages folder (linked as
  `supervise-runs/`: upload both; the bytes never pass through the model). After a restart: `bossy.ps1 resume -All`.
  Every script prints its usage without arguments.

## Live supervisor dashboard
<p align="center"><img src="assets/dashboard-dark.png" alt="supervisor dashboard, dark theme, sample data" width="900"></p>

Each sweep, the script (no model tokens) rewrites `<runtime>/logs/supervise-report.html` and its `.json` (compact data):
- header, one row from 1100 px: staleness (amber past 2x NEXT, red past 4x), next sweep, jump links, ACT / WATCH counts, filter
  (`/`), auto-refresh 60 s and light / dark icon buttons;
Each number appears once, in the order the owner acts on (owner 2026-11-13). Every section and sub-section is a `<details>` whose
summary reads `<title> (<count>)` (count 0: the summary line only); open by default flags, runs, machine and resources,
trends; shells with none and kit internals folded; the page keeps each one the owner toggles (localStorage `kc-open`). Tables show 10
rows, then "Show all (N)" (kept); the filter (`/`) searches every section, opens the matches, says "No match"; times read `HH:mm · <age>` in local time (zone in the footer); on a phone a row is a card
of two fields a line, low-value columns hidden; tone-coloured text is mixed toward the foreground (WCAG AA in both themes):
- every heatmap: one renderer, a number in each cell, now / today outlined; hours (24 clock hours) or days (`Format-KitDayHeat`:
  rows = series, columns = days, a total); rows from config + data only; rows with no data in the window fold ("N idle rows");
  each widget names its metric (`data-mk`, once per page); kit pages open in an in-page drawer, web links in a new tab;
- flags (owner 2026-11-19): one table, ACT first (level, kind, who, problem, next step, age), a repeat one row with its count,
  auto-fixes and notes one folded row, the 24 h flags heatmap behind a header toggle; promotion holds folded under it;
- task clock (Delivery rows): agent-live min vs `budget.taskMinutes`, phase;
- split cells (owner 2026-11-20): every token count and $ is a row of small muted tiles, one per type (output, fresh in, cache
  write, cache read; a $ each at the model's per-type price) + the total, every duration model / tools / waiting + elapsed
  (transcript gaps; a tool's kind from its command; the gate's printed queue time = waiting); the cell's width picks the form
  (container query): wide all tiles, medium work / cache + total, narrow the total over a 4-part bar; the tooltip holds every
  value; a heatmap's split column names its tiles in the column head; a transcript first read before the split: "split not
  recorded", a duration "wall clock" (a run: "split: N of M steps"); time counts inside the 7-day window only;
- palette: muted sage / slate / stone / clay tokens, each fill capped (`--kcap`) so text keeps 4.5:1 in both themes; every
  legend one short line of swatches and 1-2 word keys, the explanation in an (i) tooltip;
- runs: one runs x hour heatmap (a cell = minutes active under that hour's output tokens), live runs on top over the last 24 h,
  ended ones by day (today open on the same 24 h axis, older days folded), in each day a fold per kind (build, test, kit, deploy,
  agents: its sums; the newest open); a run row: short title (run name + task codes; the mandate in its tooltip), kind, its steps page, tokens · cost, time (agent minutes
  added up; elapsed = to its last step's write in the tooltip); agents (steps by agent code, live board rows with
  state and age) under it on a tap; board agents outside a workflow run grouped by their run (in one only by proof: its run name or transcript folder), with no run a row each (agents kind);
- machine and resources: tiles in one row (RAM used, builds running / queued / today, longest gate wait, QA seats, phone lanes, agents
  live, lane services up, CPU, disk written today,
  emulators, test browsers) and one RAM bar (used / promised to builds / free above the floor / floor); Resources · 24 h: one
  heatmap, metric switch CPU · RAM | Writes GB | Waits min | Builds min, rows in folding groups (count + the worst state): the
  machine (whole machine, a row per internal drive with free GB, % used, fill rate and full-in under 72 h, kit-owned, other
  processes), env services, builds, worktree slots, phones, browser tabs, shells, shared; a row: holder + branch / task; the
  builds group: a row per gate kind, its owners today as chips, today / build-min / failed (red chip) / wait avg / peak; then
  the top other processes (10%+) folded; shells: their own section;
- trends (7 calendar days ending today; usage: `bossy.ps1 budget -Usage` reads the transcripts incrementally, `_paths`
  `usage-cache` + `.cold.json`; `budget.prices` per model; delivery: `.state/outcomes.jsonl`): one tile strip (QA first pass %,
  came back %, median fix rounds, p50 hours to promoted (from agent start, first MR; 1 vs 2+ MRs), output tokens per merged MR, review + fix share, a tile per step outcome: a tap
  shows the runs with it); ONE day heatmap, folding row groups: Delivery (MRs per repo, tasks closed, came back, runs
  started: a cell filters the tasks or runs), Work in flight (today), Outcomes and test checks, Usage, Kit health, Disk,
  Repos
  (a row per repo: branches / worktrees, kept, dirty amber, diverged red); ONE "Per role" heatmap, column groups: Spend (steps,
  tokens · est. cost, share, avg / p90 active time), Model mix, Context, Waste (fixable / open / fixed);
- context: a run row's peak cell (bar by source, waste in the tooltip); Trends "Context mix", "Peak context"; Per role
  Context; flags: "Context plan";
- kit internals (folded): Tuning: Settings = a tile map of key groups (width = keys, sage = changed this week, a source strip; a
  tap opens the group as a full row: a tile per key, colour = learned / shadow / local / default, the value inside, changed in 7
  days outlined), keys changed in 7 days as a key + scope x day heatmap (latest change first; a cell = old→new, up slate,
  down plum, →default = a reset; the value now on the right; full key and reason in the tooltip), the rows as TSV on a tap;
  "Edit settings" opens the Settings panel (`kitbag.py settings open`: every key, multi-select facets, a control per type, saves
  to personal / machine / org; `kitbag_settings.py` header).
  No parity panel (owner 2026-11-24): parity stays internal (`kitbag.py parity`).

One self-contained file: inline CSS, JS and SVG, no request leaves it; every data value is HTML-escaped. Layout rule: every list of
short items (tiles, cards, bars, key-value pairs) goes through one grid helper (`$grid`, CSS `.cg`: a wrapping row, a min width per item,
optional max across, top-aligned, the last row's items grow; card grids pack as masonry: each card in page order into the
shortest column; a tile grid (`data-fill`) takes the column count, of up to 3, with the least empty area, and each column's
last tile stretches to the tallest, its last graph growing (capped at 170 px; under 2 points: "no trend yet")), never one full-width row per item; repeated words (running, queued, today, wait, RAM) are one icon set
(`Format-KitIcon`, a title and aria-label each); a flag text over 25 words shows a one-line summary that opens to the full text;
tables only for many-column rows; 8-12 px gaps, every card
as tall as its content. Content never truncates; it wraps (every kit page: `kitbag.py ui-check <page>` fails on clipped text at
1920, 1366, 900 and 390 px (390: touch emulation, taps), on a `data-fit` card with 24+ px blank below its content, on a card row
24+ px short of its box at 1280+ px (an empty column), on a canvas page's
`window.uiBoxes()` node or label off-screen or overlapping, and on each issue a page's own `window.uiChecks()` returns: the
dashboard checks a one-row header at desktop width, a text label on every bar and sparkline, and no card under a column with
48+ px free above it). It checks a page at rest, never after a fixed sleep: fonts loaded, finite animations done, each toggle event
run and the page's own `window.uiBusy()` false (the kit map: a pending resize).

## Configuration
`skills/crafty/kit.local.json`, every key optional; the table follows `kit.example.json` (`_readme` / `_doc`): change both together (lint CONFIG-UNDOC).
| Key | Example / default | Meaning |
|---|---|---|
| `gitHost`, `gitHostType`, `githubHost`, `gitHostGroup` | gitlab.com | git host (no default), owner in &lt;repo&gt;!&lt;n&gt; (was `gitlabGroup`, still read) |
| `reposRoot`, `worktreeRoots`, `repoAliases`, `protectedBranches` | /path/to/src | checkouts (default the workspace), worktrees (&lt;repos&gt;-wt); short repo names; branches never force-pushed; `protectedBranchesMode` extend (replace: without main/master/develop) |
| `commitStyle`, `mrTitleFormat`, `commitFormat`, `commit.ignore`, `locale.testCommentPattern`, `locale.proseTerms` |  | subject rule conventional (free / a regex); formats: devtools.py render; globs wt commit never stages; English defaults: testing comment, prose required words ({expected: regex, ...}) |
| `devices` | {"type": "none"} | type: none (default: verbs refuse, app checks NOT_TESTED) / android / ios (swarm-ios.ps1); avd {api, device, tag, extra: {config.ini key: value}}; phoneGB (4.5: memory gate need per phone); snapshotSave (false: no multi-GB snapshot save on each close) |
| `trackerRepos`, `trackerLists`, `productTargets` | ["backend", "frontend", "mobile-app"] | repos searched for a task's MRs; lists for deploy intest and tracker list without -List / tracker.list; env per path |
| `holdMerge` | [] | repos (or true = all) whose MRs a person merges (their target deploys): merge prints NOT_MERGED, held |
| `formats` | {"retro": {"blocks": [{"id": "lint", "off": true}]}, "destinations": {"wiki": ["<cmd>", "{{file}}", "{{id}}"]}} | Document kinds (`skills/bossy/formats/<kind>.json`, `kitbag.py doc schema|fill|render|read|check`): per kind blocks by id (on / off, title, minDetail, needs, words, empty text), labels, title, detail {offset, min, max}, origin {title: keep / prefix-only / rewrite, body: append-blocks / comment-only / off}; destinations.<name> = a command ({{file}} {{id}} {{kind}}); goldens test the kit defaults |
| `docs` | {"presets": {"compact": 15, "detailed": 50, "full": 85}, "weights": {"items": 6, "areas": 15, "repos": 15, "files": 1, "migrations": 25, "risks": 20, "decisions": 5}} | The detail dial 0-100: presets (marks on it, `--level`), weights of the complexity score a doc's detail starts from |
| `steps` | {"buildy": {"merge": "auto", "spec": "current"}} | Step switches, one entry each in `skills/bossy/steps.registry.json` (class a / b / c, modes, replacement); layers ("Org layer"): default < org < personal < machine < byKind.<kind>.<key> < byRepo.<repo>.<key> (strictest repo) < run args.steps (class b: stepsDecision; c fixed); also ask.waitMinutes, ask.envFixCycles, testing.cadence (`kitbag.py settings explain <key>`). buildy.merge auto (default: agents merge after review, CI, local loop) / mr-only (ROUTER "MR only": devtools.py merge NOT_MERGED, host mr.merge refused, guard denies CLI and REST merges via glab / gh api / curl (other HTTP clients: a known gap), /buildy skips ship, `track run` never re-arms auto-merge; opsy's deploy MRs pass, branches read from the host); buildy.spec current (default) / spec-first (ROUTER "Spec first") |
| `repos` | [{"name": "backend", "aliases": ["api"], "checkout":… | poolSize: worktree slots (pool.size; 0 = none); role producer / consumer; migrations.check, else migrations.tool (envy db.md); exclusiveTests: README Leases; regenerate: wt sync conflicts -&gt; target's copy, run ({mr} {target}), amend, push; ci.mrPipelines false = CI on deploy branches only: pipes no-ci, merge on review + local checks; deploys[] per env (production: untested): CI branch + job (= target: trunk), laneApk; ssh, awsStack, probe, tag, manual, from, paths, serves, after [repos], lock (one deploy per name); kind: bossy deploys.md; localTest required (default) / optional / none -&gt; localFallback ci (default) / unit; commitStyle: subject regex: wt commit refuses a miss, -ProseOk too; commitMarker: text the commit hook adds; a head without it: wt commit / precheck error; hooksPath: hook folder (default .husky; its _ copied into new worktrees); appendOnly: globs a lane train merges keeping both sides |
| `driveParent` | &lt;Drive folder or shared-drive id (gdocs)&gt; | Drive folder for testing docs, reports (gdocs) |
| `supervise` | {"ramActPct": 90, "minDiskFreeGB": 30, "briefSeconds": 40,… | heartbeat: ramActPct, ramCleanupPct (85: RAM % to clean), minDiskFreeGB, ramNames (_manifest.ram), briefSeconds; heartbeatMinutes (15): NEXT=&lt;n&gt; (5-30; manyAgents 8); stuckMinutes (20) / shellStuckMinutes (30, learned): an idle agent = STUCK / a shell with no CPU, IO, output = STALLED; finishedMinutes (30): -Brief drops older FINISHED; output, historySweeps, publish: README Using it; sectionMinutes: section cadence |
| `idle` | {"graceMinutes": 10} | README Leases: no live holder for graceMinutes -&gt; released; a board beat counts for beatMinutes |
| `cleanup` | {"maxBrowserProfiles": 4} | maxBrowserProfiles: profiles kept; worktreeDays (7): idle days before a clean worktree with a gone upstream goes; idleDaemons: idle build daemons to stop [{process, match, label, busyKinds}] |
| `kitBranch`, `models` |  | kit branch (origin/HEAD); &lt;phase&gt;: tier fast / balanced / strong / inherit, or a model id; tiers.&lt;tool&gt;: tier -&gt; model (unset: next stronger); mode cloud / local (every unit) / mixed (runOn); runOn: cloud / local per run unit (local bench runon lists them; evidence: bench report -WriteRunonEvidence, never flips it); local: crafty.ps1 local (token env:&lt;VAR&gt; / secret:&lt;name&gt;; commands, env, bench.env; bench.set: frozen compare set (standard-200, never rebuilt); bench.withinPoints: local qualifies within N points) |
| `localOnly`, `orgTerms`, `org` | ["skills/&lt;org-only-skill&gt;", "&lt;another org-only path&gt;"] | org-only paths out of git; words pre-push blocks; org.repo: README 'Org layer' |
| `localFiles` | {"skills/pokey/targets.local.json": {"_readme": "One entry per TEST… | example (setup -WriteLocal) |
| `localEnv` |  | local envs the dev flow tests on; `defaults` / `envs.&lt;env&gt;.extends` share one shape (envy reference.md); baseMove {targets, donorPort, verifyPort, bin, service, adminSchema, registryTable, poolTable}: mysql-base-move.ps1 |
| `runtimes` |  | runtimes agents lease (container engine, WSL distro, VM): &lt;name&gt;: isUp, up, down, match, needsOwnerClick (true or the step's text: the start waits on a person, e.g. a UAC prompt, runtimeProbe.ownerWaitMinutes; the coordinator gets a hold msg) |
| `media` |  | evidence videos -&gt; text index (pokey media.md); stt {baseUrl, model, maxConcurrent (1), ramGB (2)}: local speech-to-text |
| `writes` |  | tracer {csv, time, kind, process, folder, mb, disk}: a disk-write tracer CSV and its column names (tracerCsv: older csv key); drives {csv, names}: GB per drive; soft/hardGBPerHour, kitBudgetGBPerDay: params |
| `findings` |  | required: fields every module-audit finding fills (default root_cause, why_today, why_not_prod, db_migration, code_location) |
| `gpu` |  | exclusive.&lt;kind&gt;.processes (regex): one kind on the GPU at a time; unset: no limit |
| `process` |  | gates.&lt;promote/merge/finish/bugFix/mrBody&gt;: unset = pass, builtin:testingDocs / builtin:reproRow, or a hook (payload JSON on stdin, exit 0 = pass); docs[] {key, label, linkRx, headerRx, required, columns} (unset: vocab.json pair, [] = none); humanDocUiOnly (default true); bugFixRx; qaResult {fail: role (default) / reopen / none, newDefect: collector (default) / per-defect / none} |
| `mr` |  | footer: last line of every MR body ("" = none); uiFilesRx: UI files (devtools.py) |
| `protectedBranchesBase`, `linkDefaults`, `stack.presets` |  | protected branches (main/master/develop/release/*): never swept, force-pushed or pushed to (MR only), a deploy-MR source; dep folders wt lease / new link; false = no built-in stack presets |
| `api`, `auth` |  | api.defaultUser (unset: a target's only user), api.tokenFields (login answer token fields, [] = none); targets: auth.tokenField / auth.preset oauth2 / oidc; userAuth.&lt;user&gt; = that login's auth fields (path, body, tokenField, ...) over auth + its tenant; profiles.&lt;name&gt; {login, secret, auth, fields (tenant, {placeholders})} |
| `secrets` |  | store: file (default: targets.local.json) / env (KIT_SECRET_&lt;NAME&gt;) / keychain / command (secrets.command.&lt;verb&gt;); &lt;store&gt;.paths: guard-denied; secret:&lt;name&gt; values resolve through it |
| `masking`, `migrations` |  | masking.rules {table.column glob: kind}, logins, names {first, last, streets}; migrations.tool (none), lbcheck.*, historyTables (envy db.md) |
| `configVersion` | 4 | below 4: migrate adds old defaults |
| `gitHostApi` | {"commands": {}} | commands: host verb -&gt; command; hostCli: more MR CLIs [{exe, noun, type, allow (setup -Allow entries), source, target, title, valued}] |
| `ci` | {"type": "host"} |  |
| `naming` | {"products": {}} | products / areas {CODE: name}, digits (3): &lt;PRODUCT&gt;-&lt;AREA&gt;-&lt;nnn&gt; keys in the description's kit table, plain titles (dec-60); tags.&lt;group&gt;: [values] / false (kitbag.py naming tags); tags.areaMap: {AREA code: broad tag} (wide modules, default the area name); titleStrip: [regex] old codes tracker retag cuts (old title kept in the description) |
| `tracker` | {"type": "none", "repo": "&lt;owner/name, for github issues&gt;", "list":… | type: none (default) / command / a vendor adapter. Status roles (fixed, transitions README "Flows": open inProgress review failedReview promoted inTest failedTesting closed): statuses = default names per role (first set, all match; null skips the step); caps.&lt;cap&gt; false = off (checklist, commentEdit, commentDelete, statuses, move, attach; README Adapters); statusMap.&lt;scope&gt;.&lt;role&gt; = one scope's names (a list id, Jira project, Linear team, repo; .other = names that are no role) over its live names (crafty.ps1 tracker roles &lt;scope&gt;); statusLabelPrefix: github status labels (status:); priorities: names of 1-4; branchTag: branch / MR task tag; bugPrefix: defect names; bugBranchPrefix: bug-fix brief branches (fix/); ciTaskPattern: CI-raised test task names, closed when their job passes (unset: off). branchRx, bugBranchRx, kindPrefixes, nameFormat, taskTemplate, urlFragment, bugCollectorTitle: vocabulary (default: vocab.json). blockLinkType: Jira link type of waits on… |
| `reports` | {"type": "markdown"} | type: markdown, html (a kept file) / command ('&lt;cli&gt; {title} {path} {parent} {url} {tags}' prints the URL); gdocs (Google Doc + Drive evidence via gws), pdf, confluence, notion: adapters. share (gdocs): anyone (default) / domain:&lt;domain&gt; / none. parent (notion): a page or a database (rows; tags = its Tags multi-select). evidence: report (default: the type's host; kept docs: &lt;docs&gt;/&lt;name&gt;/) / local / command (evidenceCommand {name} {parent} {files} prints '&lt;file&gt; &lt;URL&gt;' lines) |
| `qa` | {"seatGB": {"web": 1.5, "api": 0.4, "app": 0.4}, "matrix":… | lanes {&lt;lane&gt;: {kind, parallel (unset: free RAM sets it), followUp, devices}} (unset: one web lane); newDefectIdRx, holdCauses (none), guideDoc (first process doc). shutterText / confirmText: camera label regexes. outOfScope: channels QA never tests (OUT_OF_SCOPE). targets: /testy env rules (target: '&lt;group&gt;'; first match of lists / repos / nameRegex / pathRegex; localEnv: live = in its running release). seatGB: RAM per seat. testerViewport {web, mobile}: the testers' screen per ui goal (testing.md "Proof"). aiWaiver: owner decision id waiving an ai goal's local run while its env runs no services[].aiStack. preflight {env, tool, tenantSql, roles, maxScanRows}: testing.md "Preflight" (unset: off). matrix: UI cases at viewports (WxH) x fontScales x themes x locales. matrixRun {parallel (4), variantSec (300: then FAIL), full / newScreen: path regexes a diff needs every variant for, reduced {viewports, locales} else; tests: paths never counted (specs, cypress, test_*)}: devtools.py… |
| `deploy` | {"trigger": "owner", "minIntervalHours": {"default": 4, "&lt;target&gt;":… | trigger: owner (default: a person says deploy &lt;env&gt;) / ask (one batched ask per env, at most one per minIntervalHours: a number or per target + default); minIntervalScope: repo (default: a repo's own last deploy to the env starts its window) / env; planTimeoutSec bounds supervise's plan per env (late = UNKNOWN); hold: [&lt;env&gt;] never asked; triggers {&lt;env / repo&gt;: auto}: standing word; answerWords {yes, no, noAll, wait}: more answer words; productionPattern, branchPrefix, mergeMethod, commitTemplate, ssh: bossy deploys.md. deploy run -To &lt;env&gt;: each row's kind deploy verb. schedule {mode auto / parallel / serial, maxParallel (0 = none), marginMinutes 2, historyRuns 10, historyDays 60, deployJobRx, migrationPathRx, breakingMigrationRx (a match in a producer's added migration lines, or a migration file in code, = strict edge)}: deploy schedule / watch (bossy deploys.md) |
| `net` | {"timeoutSec": 60} | timeoutSec per git-host / tracker CLI call; transient errors retry; lost tracker writes wait in .state/outbox.jsonl (supervise replays) |
| `tests` | {"maven": {"testFor": ["{name}Test", "{name}IT"]}} | Per stack: testFor = test names -Touched derives from a changed file's name ({name}). e2e (check -Step e2e): specs (default *.cy.*, e2e/*.spec, *.e2e.*), map[] {dir?, paths, specs}, else folder, name, import, route; run[] {dir, cmd?, env?, split?: folder, portFiles?: lane ports swapped in}. ciRuns: ["&lt;repo&gt;/&lt;module&gt;" globs] whose MR pipeline runs build + suite: check -Step build / test -AllTests skip there (-Force runs). containerWhen: {"&lt;repo&gt;/&lt;module&gt;" glob: [path globs]}: container / IT tests named alone run locally only when the diff touches one, else CI. |
| `browsers` | {"chromePolicies": {}} | chromePolicies: {&lt;key under Software/Policies, e.g. Google/Chrome&gt;: {&lt;policy&gt;: &lt;number or text&gt;}}: bossy.ps1 setup writes them per user (HKCU; an admin-only key: prints the elevated command); setup -BrowserPolicy -Undo removes them, -Clean deletes model folders in kit and Cypress profiles. |
| `decide` | {"neverAuto": []} | neverAuto: regex words a question never gets a standing rule for, added to the built-in deploy / prod / data / customer list (bossy outcomes.ps1) |
| `guard` | {"layout": "warn", "writeRoots": []} | heavyPatterns / e2ePatterns: commands that need the gate. layout: warn (default) / block: an agent's own write into .runtime / .state outside the _paths names (crafty.ps1 dir; kit scripts exempt). writeRoots: more folders agents may create files in; envChangeCommands: more deployed-env change commands to deny (regexes; built-in: vocab.json); a new file at a drive root or outside the workspace, kit, repos, worktree roots, temp, ~/.claude, ~/Downloads is denied. |
| `memory` | {"keepDefault": false} | false = auto memory off (settings.json); true = on (settings.local.json). |
| `kitAudit` | {"everyDays": 7} | everyDays: SessionStart nudges a kitty audit past it (default 7; 0 = off). |
| `build` | {"mavenOffline": false} | mavenOffline: Maven -o when ~/.m2/repository exists (default false). |
| `reverse` | {"toolsDir": ""} | toolsDir: the reversy engines (Ghidra, JADX, apktool, ilspycmd, WABT, frida, ...); default &lt;runtime&gt;/tools, never pruned by cleanup; relative = from the kit. pins: &lt;tool&gt; {version, asset, sha256} overrides one entry of skills/reversy/pins.json (no pin = no download). |
| `gate` | {} | keepFreeGB (default 15% of RAM, min 6): RAM builds leave free; startHeapGB, heapMinGB: adapters/build-heap.ps1; GB defaults (heaps, params gate.kindGB.&lt;kind&gt;) fit 64 GB RAM and scale down with it (a quarter at 16 GB); cacheFlush (unset) = a command supervise -AutoFix runs when a gate head waited 10+ min and the file cache is 25%+ of RAM (at most every 30 min). labels {row: kindRx}. |
| `storage` | {"watch": [], "sampleSeconds": 60, "keepDays": 30, "watchFreeGB": 50,… | free GB/drive per sampleSeconds (keepDays). ACT+rescue: 10 min fill, full in actHours or factor x normal (&gt;= minRateGBh) below watchFreeGB; kit-drive floors. Rescue: kill db temp holder, hold builds holdMinutes. Scans: drop &gt;= scanDropGB (scanCooldownMin), scanHours; toolCaches (~, {localAppData}), watch[], learned (drillGB, flatDays). db.use: &lt;id&gt; &lt;GB&gt; &lt;s&gt; &lt;query&gt;; db.kill {id}; db.maxGB. TODO-PARAM. |
| `watch` | {"windows": ["15m", "2h", "24h"], "rising": {"factor": 3, "hits": 10}} | watchy after a deploy: windows = one-shot timers (default 15m, 2h, 24h; bossy E15); rising = a signature at factor x its baseline and at least hits (default 3, 10) |
| `setup` | {"presets": {...}} | `bossy.ps1 setup -Size / -Check / -FromTemplate` (SETUP.md): presets.machine16 / 24 / 32 / 64 {set, existing, laneShare, phoneShare, phoneLanes}; checks [{layer, name, what, verify, fix, optional}]: the org's CLIs and toolchains; mcp: MCP server names; ownerOnly: keys a template drops (models.local, media.stt always) |
| `pool` | {"size": 10} | size = worktree slots per repo (default 10; repos[].poolSize, 0 = no pool: wt new), permanent; total = slots over all repos (0: none; full: waits); shrinkWindowMonths (2): unused that long: removed; warm = free slots kept made (default 2; repos[].poolWarm); sync.everyMinutes (60): supervise runs wt pool -Sync (fetch, fast-forward, prune, idle slots at origin/&lt;target&gt;); names: the n-th member of every pool (slot, env lane, phone lane); wipRestore: [globs] tracked files a test run rewrites, restored on release (no WIP commit) |
| `params` | {"learning": "on", "shadowDays": 14} | Tunables (param show; keys: params.registry.json) learn both ways per machine (.state/params.json) within default/4..x4: a failure (timeout, OOM, short: holder back past grace, handoff, 2+ new ACTs a sweep) steps safe next use (x1.5 or the need); risky steps &lt;= 10%/day after 5 new samples, none 7 d after a failure; shadowDays: shown, then used; past 2x default: param approve (owner). kit.local.json value = pin; learning on / shadow / off. |
| `budget` | {"window": 200000, "agentCap": {"_readme": "kit handoff budget per… | Budget = an agent tool's compaction point: handoff at handoffAt x it or a step &gt; stepHours (0: off); run cap = planned budgets: estimate &gt; runStopAt x cap refused (split), at it no new item; runMinutes: a testy run's wall-clock cap (args.maxMinutes wins; 0: none); defaults.&lt;tool&gt;: its compaction point; models: claude id -&gt; row; estimate per agent, item |
| `tools` | {"roles": {}, "mainOnly": []} | coordinator: every tool; crew: _manifest.agents.&lt;role&gt;.tools + roles.&lt;role&gt; grants (["mcp__&lt;server&gt;"], kitbag.py tools --write and the kittools filter render them); a server no role grants: health line (mainOnly: quiet). A disabled server for one task: the owner enables it (/mcp), grants a role, then reverts both |
Env vars: `CLAUDE_RUNTIME`, `CLAUDE_WT_ROOT`, `CLAUDE_AGENT`, `CLAUDE_GATE_KEEP_FREE_GB`, `KIT_TRACKER_TYPE`, `KIT_TRACKER_DRYRUN`,
`KIT_REPORT_TYPE`, `KIT_NET_TIMEOUT_SEC` / `KIT_NET_TRIES` / `KIT_NO_OUTBOX`, `CHROME_PATH`; adapters name theirs (file header).
A repo whose stack is detected wrongly: `.claude-stack.json` next to its build file (`{ "commands": { "test": "make test T={tests}" } }`).

## Adapters
One interface per kind, chosen by config; `command` = your CLI per verb (`{placeholders}` in, JSON out); `kitbag.py new adapter <kind> <name>` scaffolds one.
Vendor adapters sit in `skills/crafty/adapters/` and load only when config selects them (env vars / keys: each file's header).
Registry: `skills/crafty/parity.json` (per family: verbs, caps, fallbacks, declared gaps); `kitbag.py parity [--json]` prints
adapter x verb (native, config, fallback, gap); lint PARITY fails a verb with neither.
`kitbag.py parity next [--n 3]`: the cells to close next (kit-admin.md "Parity"); supervise ACT `PARITY next batch` only with `steps.flags.parity: on` (default off: kitty keeps parity per adapter change).
`kitbag.py faults [next]`: agents' failed commands -> recurring script-fault items (ACT `SCRIPT-FAULTS`; guard: `adapters/guard-scripts.ps1`).

## Layout, state and safety
- `<kit>/.runtime/` disposable (`work/` runs, `cache/` rebuildable, `logs/` service logs), `<kit>/.state/` durable; both
  git-ignored. `kit.example.json` `_paths` is the one map: scripts resolve names (`Get-KitPath`, `kit_path`, `kitPath`, `rp()`;
  lint RUNTIME-RAW), `_paths.keep` the retention per name, `_paths.schema` the schema per name (`skills/bossy/STATE.md`, `kitbag.py state lint`). Agents write only under `crafty.ps1 dir`: `work/agents/<agent>/[<item>/]`
  (scratch) and `work/evidence/<item>/` (`<agent>-<what>.<ext>`); names lowercase-kebab, dates ISO. The guard notes any other
  write into either root (`guard.layout: block` denies it).
- Logs: every line through kitlog (`Write-KitLog`, `kitlog()`; lint LOG-DIRECT), masked, with time, run, agent, task, script,
  verb: streams `calls` (each verb's start / end, rc, ms), `builds` (gate wait, peak, code), `env`, `guard` in
  `.state/audit/<date>/<stream>.jsonl` (30 d); `signals`, `decisions-log`, `deploy-log`, `scope-log` in their `.state` files (raw for the learned
  `logs.keepDays`, then one line per month in `logs-summary.jsonl`: cleanup); `params-changes` (append-only).
  `bossy.ps1 audit -Run | -Agent | -Task [-Since]` merges them with the workflow journal and the board into one timeline.
- `bossy.ps1 cleanup [-DryRun]` removes only kit-created leftovers: `_paths.keep` ages, entries off the layout (runtime root
  after 3 d, `work/` 14 d, `cache/`, `logs/` 30 d; durable ones listed only), and, in every repo (`repos[].checkout`, git
  checkouts under `reposRoot`, the kit), local branches (merged, MR merged at the tip, upstream gone or a local copy, its tip on the host;
  never protected, checked out or unpushed), clean idle worktrees no board agent or process holds, records of missing folders
  and worktree-root folders no repo lists (links unlinked, never followed; files only when all are in git, runtime or state; kept ones listed), loose files in a root once idle (`-WorktreesOnly`;
  `-Detail`: each item and what stays, why; counts per repo: health line, dashboard); Claude session temp: reported only.
  `crafty.ps1 wt remove` prunes and deletes its branch by the same rule.
- The PreToolUse guard (one deny or rewrite per call, each named `(rule <id>)`, logged to the audit `guard.jsonl`: `bossy.ps1 audit`,
  supervise WATCH) rewrites what it can fix exactly and runs the corrected command (Claude Code `updatedInput`; asked first outside bypassPermissions; the reason in
  context): a script file in command position through its interpreter (`python -X utf8`, `node`, `pwsh -NoProfile -File`; rule
  `open-file`), Git Bash `/d/...` paths for Windows programs as `D:/...` and `/x` args with `MSYS_NO_PATHCONV=1` (rule `msys-path`, Windows only).
  It blocks `git stash`, `--no-verify`, ungated builds, `adb kill-server`, whole-drive searches (`find /`, `grep -r C:/`: scope
  them), a doc or folder opened by its association (`start` / `ii` / `code`, a path as the command: the Read tool instead), script
  faults (rule `script-faults`), a shell command doing a base tool's job (rule `base-tools`, AGENTS.md "Base tools first": the tool to use; `guard.baseTools`), the push rule (`push`: force on a shared branch, a deploy branch `repos[].deploys[].branch`: a
  deploy MR only, `bossy.ps1 deploy merge -Mr`; a protected product branch; kit main: fast-forward only), the write-place rule
  (`write-place`: a stray `.runtime`, scratch at a main checkout's top, a loose file or a non-worktree folder in a worktree root,
  shared temp names, a drive root or outside the workspace,
  kit, repo, worktree, temp, `~/.claude`, `~/Downloads` and `guard.writeRoots`: `crafty.ps1 dir` instead), the secret store
  (`secrets`: a command or a Read), edits to the live kit clone's tracked or new files (edit a kit worktree; a deliberate live
  edit: `KIT_LIVE_EDIT=1`), and a raw `glab mr create` / `gh pr create` without `<tag><id>` in title or branch and a raw
  `glab mr merge` / `gh pr merge` of an MR no task tracks (no task: `KIT_NO_TASK=<reason>`, logged). The hook client answers
  Read size, SQL (`SELECT *` over 10 rows, rows without `LIMIT`; aggregates pass), screenshot re-reads and long idle waits
  itself, logged the same way. Deploys start only from a person's word. Never production. One machine (a local memory gate).
## Extending (change the kit)
The kit is the workspace's `.claude` folder, a git clone of this repo; `kitty` changes it in a kit worktree while runs execute the
live clone, keeps it generic, gets a `revy` review and pushes main (`main` is protected:
fast-forward pushes only, never force or delete; the guard denies force, delete and move from the kit clone and its worktrees;
`bossy.ps1 setup` sets it on the origin (host verb `branch.protect`; else the by-hand line), `health` reports it missing).
The rules, part shapes, lint codes and pre-push checks: `skills/bossy/kit-admin.md`. A script over
~2,000 tokens opens each part with a `# ---- <name>: <what>` line (`// ----` in JS) and maps them in a `Sections:` header line
(`kitbag.py sections --fix`; lint SECTION-MAP, SECTION-UNMAPPED; a section over 600 lines: audit WARN SECTION-BIG). Token budgets
(UTF-8 bytes / 4, the Configuration table excluded): what a role loads at start (always-loaded files + its agent file, skill and
lessons; lint START-BUDGET), per file (lint BUDGET), docs reached only through a SKILL.md pointer (lint ORPHAN-DOC); scripts are
run, never named as files to read. `kitbag.py budget` prints each role's start, the per-type caps (`BUDGETS`) and the repo / tests totals (INFO, no cap).

One behaviour, one test case: in `tests/`, shared setup in `tests/harness.ps1`; a case name
(its PASS / FAIL line) seen twice fails `tests/kit-tests.ps1` (TEST-DUP). No page layout, visual or help-text tests: a page is checked
by hand (`kitbag.py ui-check`); `-Set essential` holds the safety gates and core flows (owner 2026-12-01).

## Rule examples
Path-scoped rule templates to copy into `rules/` (database migrations, any tool):
`skills/bossy/kit-admin.md` "Rule examples".
