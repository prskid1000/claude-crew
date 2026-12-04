# Heartbeat and dashboard
Reference behind the [README](../../README.md).

## Heartbeat and its output
- Ask the main session; the Router launches the rest. The heartbeat (`bossy.py supervise -AutoFix -Brief`: a recurring durable
  session cron, plus the opt-in OS timer `bossy.py heartbeat install|uninstall|status` that ticks every
  `supervise.osTimerTickMinutes` (5) with `skills/bossy/tick.py`: no Claude Code and no live run -> the dashboard server stops,
  else it runs once the last sweep is a beat old (a session skips one under half a beat), `lib/os_timer.py`) writes the dashboard (below; alone: `bossy.py status [-Watch]`). Its stdout (`supervise.output`):
  `html` (default) = the page link `http://127.0.0.1:<dashboard.port>/`, one line per ACT / WATCH and auto-fix, a count line;
  `chat` = the tables; `both`. After a restart: `bossy.py resume -All`. Every script prints its usage without arguments.

## Live supervisor dashboard
<p align="center"><img src="../../assets/dashboard-dark.png" alt="supervisor dashboard, dark theme, sample data" width="900"></p>

Served only, at `http://127.0.0.1:<dashboard.port>/` (default 47831; "Local server"). Each sweep, the script writes, each file
only when its bytes changed (owner 2026-12-03, disk writes): under `<runtime>/logs/supervise-data/` the shell `index.html`
(layout, CSS, JS) and one data file per section (`<name>.js`), and `supervise-report.json`; its growing lists (history,
`stats.live`, closed flag hours) go to `supervise-<history|live|flaghours>.jsonl`: lines appended, the file rewritten once it
holds as many dropped lines as kept ones.
- header, one row from 1340 px: staleness (amber past 2x NEXT, red past 4x; its tooltip names the time zone), next sweep, a
  `live` / `as of <sweep time>` chip, jump links, ACT / WATCH counts, filter (`/`), auto-refresh (in place) and light / dark
  icon buttons; each section's header says `as of <time its data was gathered>`; no footer or explainer lines;

## Sections, tables and filter
Each number appears once, in the order the owner acts on (owner 2026-11-13). Every section and sub-section is a `<details>`
whose summary reads `<title> (<count>)` (count 0: the summary line only); open by default flags, runs, machine and resources,
trends; shells with none and kit internals folded; the page keeps each one the owner toggles (localStorage `kc-open`). Tables
show 10 rows, then "Show all (N)" (kept); the filter (`/`) searches every section, opens the matches, says "No match"; times
read `HH:mm · <age>` in local time (zone in the header); on a phone a row is a card of two fields a line, low-value columns
hidden; tone-coloured text is mixed toward the foreground (WCAG AA in both themes):

## Heatmaps and flags
- every heatmap: one renderer, a number in each cell, now / today outlined; hours (24 clock hours) or days (`Format-KitDayHeat`:
  rows = series, columns = days, a total); rows from config + data only; rows with no data in the window fold ("N idle rows");
  each widget names its metric (`data-mk`, once per page); kit pages open in an in-page drawer, web links in a new tab;
- flags (owner 2026-11-19): one table, ACT first (level, kind, who, problem, next step, age), a repeat one row with its count,
  auto-fixes and notes one folded row, the 24 h flags heatmap behind a header toggle; promotion holds folded under it;
- task clock (Delivery rows): agent-live min vs `budget.taskMinutes`, phase;

## Split cells and palette
- split cells (owner 2026-11-20): every token count and $ is a row of small muted tiles, one per type (output, fresh in, cache
  write, cache read; a $ each at the model's per-type price) + the total, every duration model / tools / waiting + elapsed
  (transcript gaps; a tool's kind from its command; the gate's printed queue time = waiting); the cell's width picks the form
  (container query): wide all tiles, medium work / cache + total, narrow the total over a 4-part bar; the tooltip holds every
  value; a heatmap's split column names its tiles in the column head; a transcript first read before the split: "split not
  recorded", a duration "wall clock" (a run: "split: N of M steps"); time counts inside the 7-day window only;
- palette: muted sage / slate / stone / clay tokens, each fill capped (`--kcap`) so text keeps 4.5:1 in both themes; every
  legend one short line of swatches and 1-2 word keys, the explanation in an (i) tooltip;

## Runs
- runs: one runs x hour heatmap (a cell = minutes active under that hour's output tokens), live runs on top over the last 24 h,
  ended ones by day (today open on the same 24 h axis, older days folded), in each day a fold per kind (build, test, kit,
  deploy, agents: its sums; the newest open); a run row: short title (run name + task codes; the mandate in its tooltip), kind,
  its steps page, tokens · cost, time (agent minutes added up; elapsed = to its last step's write in the tooltip); agents (steps
  by agent code, live board rows with state and age) under it on a tap; board agents outside a workflow run grouped by their run
  (in one only by proof: its run name or transcript folder), with no run a row each (agents kind);

## Machine and resources
- machine and resources: tiles in one row (RAM used, builds running / queued / today, longest gate wait, QA seats, phone lanes,
  agents live, lane services up, CPU, disk written today, emulators, test browsers) and one RAM bar (used / promised to builds /
  free above the floor / floor); Resources · 24 h: one heatmap, metric switch CPU · RAM | Writes GB | Waits min | Builds min,
  rows in folding groups (count + the worst state): the machine (whole machine, a row per internal drive with free GB, % used,
  fill rate and full-in under 72 h, kit-owned, other processes), env services, builds, worktree slots, phones, browser tabs,
  shells, shared; a row: holder + branch / task; the builds group: a row per gate kind, its owners today as chips, today /
  build-min / failed (red chip) / wait avg / peak; then the top other processes (10%+) folded; shells: their own section;

## Trends and context
- trends (7 calendar days ending today; usage: `bossy.py budget -Usage` reads the transcripts incrementally, `_paths`
  `usage-cache` + `.cold.json`; `budget.prices` per model; delivery: `.state/outcomes.jsonl`): one tile strip (QA first pass %,
  came back %, median fix rounds, p50 hours to promoted (from agent start, first MR; 1 vs 2+ MRs), output tokens per merged MR,
  review + fix share, a tile per step outcome but pass: a tap opens its steps, stopped and waited longest first);
  ONE day heatmap, folding row groups: Delivery (MRs
  per repo, tasks closed, came back, runs started: a cell filters the tasks or runs), Work in flight (today), Outcomes and test
  checks, Usage, Kit health (kit tests: minutes, runs, failed checks, flaky areas; a cell's tooltip: slowest areas, the class
  table; detail: `kitbag.py tests stats`), Disk,
  Repos (a row per repo: branches / worktrees, kept, dirty amber, diverged red); ONE "Per role"
  heatmap, column groups: Spend (steps, tokens · est. cost, share, avg / p90 active time), Model mix, Context, Waste (fixable /
  open / fixed);
- context: a run row's peak cell (bar by source, waste in the tooltip); Trends "Context mix", "Peak context"; Per role Context;
  flags: "Context plan";

## Kit internals
- kit internals (folded): Tuning: Settings = a tile map of key groups (width = keys, sage = changed this week, a source strip; a
  tap opens the group as a full row: a tile per key, colour = learned / shadow / local / default, the value inside, changed in 7
  days outlined), keys changed in 7 days as a key + scope x day heatmap (latest change first; a cell = old→new, up slate, down
  plum, →default = a reset; the value now on the right; full key and reason in the tooltip), the rows as TSV on a tap.
  Settings edit in place (owner 2026-12-01; served 2026-12-02): every catalog key (`kitbag.py settings dash`), facet chips (layer,
  audience, kind, class, state); a value cell opens a control row (toggle, segmented, dropdown, number + unit, duration, chips,
  text, JSON; Save, Cancel, Reset to default, save-to layer); locks, class c and secrets stay read-only with the reason; a
  learned key shows its rule, source, window, clamp and "learning: collecting". Each row: its key, "What it does"
  (`settings.desc.json`) and "How it's learned" (registry spec in words, else "Fixed"; lint STEP-META); a map = a header row plus
  a row per entry, edited as `<key>.<entry>` (owner 2026-12-02). Save signs the edits (page token, 24 h) and POSTs them; they
  apply at once (applied → value, or refused: why). No parity panel (owner 2026-11-24).

## Local server
`skills/bossy/kitbag_serve.py` (dec-dashboard-2/-3): Python stdlib, 127.0.0.1 only, one per machine (a lock file), always up on
one fixed port, `dashboard.port` (default 47831; a taken port: `serve status` says DOWN, set another). The kit keeps it up (owner
2026-12-03: no idle stop of its own; only `tick.py` stops it via `serve stop`, when nothing is live): SessionStart `health`, the OS timer tick and each `supervise -AutoFix` start it when
down (`Start-KitDashServer`, `kitbag.py serve ensure`); it restarts itself when its code (`skills/bossy/kitbag*.py`) or
`dashboard.port` changes; by hand: `kitbag.py serve [status]`. Kit links use its URL.
Access: peer 127.0.0.1, Host `127.0.0.1:<port>` or `localhost:<port>`, an Origin of that origin; a changing POST carries the
page's signed edits doc (`kitbag_settings.py` check_edit_file). Routes: `GET /` (the shell), `GET /<file>` (under the report
folder), `GET /health`, `GET /api/live`, `GET /events`, `POST /api/settings`. State: `<runtime>/cache/dash-server.json`; no request log.
- **Live** (owner 2026-12-04, server-sent events): the served page holds `GET /events` open while its tab is visible: an event
  with `/api/live`'s body (each section file's version and gather time) at once and on each change, a `ping` event every
  `dashboard.keepAliveSeconds` (old name `dashboard.refreshSeconds`: `kitbag.py migrate` moves it). Change source: a folder
  change event (Windows; elsewhere a check every 60 s) on `supervise-data/`, plus a 60-s check of the report. A newer file swaps in
  place (folds, filters, scroll kept; never during a dialog, edit row or typing). The header (updated, next) follows the event's
  `sweep` (newest report, its `osNext`) even when a swap waits. Chip: `live`; `stale` (no event for 3 pings, or the report older
  than 2 x the longer of `supervise.heartbeatMinutes` and the report's NEXT; tooltip: why); `new data` (a swap waits).
  `GET /api/live` stays for scripts. Each open tab holds 1 of the browser's 6 connections per host.
- **Collector**: a server thread, only while a page is open, one gather at a time, woken by events: sweep data older than
  `dashboard.collectSeconds` -> `supervise -Collect -Brief` (no action; skipped under the memory floor); a Runs source changed
  (`lib/dash_live.py` runs_sources: board beats) or a page opened -> `-Collect -Sections runs`, at most once per
  `dashboard.sectionSeconds`; both learned (10x the p95 run time). A render builds only the sections asked for; ended runs' rows
  and step tables come from `<runtime>/cache/runs-rows.jsonl` (appended). The server computes no section value (lint
  SERVE-SECTION). The server's code folder changing restarts it. Server down: the page keeps its data, reconnects (3 s, then
  x2 back-off, at most x10).
- **Add a route:** `kitbag_serve.py` (or a plugin via `plugin('serve')`): `@route('GET'|'POST', '/api/<name>')` on
  `def h(req, path, body)` returning `(code, content type, bytes | str | dict)`; a changing POST checks a signed doc as
  `_settings` does; a test in `tests/py/supervise/test_supervise_flags.py` "dashboard server".

## Layout rule and ui-check
Inline CSS, JS and SVG; no request leaves the machine (only the local server's routes); every data value is HTML-escaped.
Layout rule: every list of short items (tiles, cards, bars, key-value pairs) goes through one grid helper (`$grid`, CSS `.cg`: a wrapping row, a min width per item, optional max across, top-aligned, the
last row's items grow; card grids pack as masonry: each card in page order into the shortest column; a tile grid (`data-fill`)
takes the column count, of up to 3, with the least empty area, and each column's last tile stretches to the tallest, its last
graph growing (capped at 170 px; under 2 points: "no trend yet")), never one full-width row per item; repeated words (running,
queued, today, wait, RAM) are one icon set (`Format-KitIcon`, a title and aria-label each); a flag text over 25 words shows a
one-line summary that opens to the full text; tables only for many-column rows; 8-12 px gaps, every card as tall as its content.

## ui-check
Content never truncates; it wraps (every kit page: `kitbag.py ui-check <page>` fails on clipped text at 1920, 1366, 900 and 390
px (390: touch emulation, taps), on a `data-fit` card with 24+ px blank below its content, on a card row 24+ px short of its box
at 1280+ px (an empty column), on a canvas page's `window.uiBoxes()` node or label off-screen or overlapping, and on each issue
a page's own `window.uiChecks()` returns: the dashboard checks a one-row header at desktop width, a text label on every bar and
sparkline, and no card under a column with 48+ px free above it). It checks a page at rest, never after a fixed sleep: fonts
loaded, finite animations done, each toggle event run and the page's own `window.uiBusy()` false (the kit map: a pending
resize).
