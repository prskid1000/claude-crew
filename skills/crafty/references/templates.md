# Templates (crafty)
Sections: L8-56 Writing standards · L57-84 Wave brief · L86-92 buildy.js args · L94-99 Spec · L101-111 Bug-fix brief ·
  L113-117 Resume brief · L119-126 Test cases · L128-133 MR spec · L135-137 Comment refs · L139-141 Decision request ·
  L143-157 Final reports

Copy a section, fill `<...>`; which step fills which: the skill's Files index.

## Writing standards (every artefact the kit reads or writes)
Rules: AGENTS.md "Writing"; every limit is a ceiling. `kitbag.py prose --kind <kind> <file>` measures a text (exit 1 =
findings); the generators (`devtools.py mr/comment/finish`, `crafty.py wt commit`, `bossy.py bugbrief/decide`,
`pokey.py finalize`) run it, print findings, never truncate; fix by rewriting. Listed `##` sections (`## X?`: optional):
in order, never empty or bare "none": `n/a — <why>` (`doc`, `finish` refuse it).
Limits: `Nw` words · `Nl` lines · `Nch` line width · `Nsw` words per sentence · `Nb` bullets · `each:` per `##` section ·
`<Section>:` that section (`_` for a space) · `prose:` without table rows (cells: their own kind) and image lines. Required facts: `link` URL / MR / PR ref · `id` task or check id · `path` file or `file:line` ·
`cmd` a command in backticks · `evidence` a screenshot / JSON / log path or link · `expected` an `Expected:` line ·
`options` A/B lines · `recommended` · `verdict` PASS / FAIL / BLOCKED · `today` a `Today:` line · `conv` subject per `commitStyle` (default Conventional Commits).
Banned everywhere: greetings, thanks · "I hope" · "please note" · "it is worth noting" · "as mentioned" · "in summary" ·
"in conclusion" · "basically" · "simply" · "actually" · "really" · "very" · "successfully" · "feel free" · "let me know" ·
"happy to" · "great job" · "as an AI" · task recap · restating template words.
Markdown: commands, paths, class names, config keys and ids in `backticks` (monospace; nothing else is guessed); labels
`**Label:**`; links `[text](url)`; a blank line between blocks. Code (`docs.<kind>.code`: none · ref = names and one-line
commands <= 80 chars in backticks · block): tracker texts and human docs none, MR and chat ref, briefs, AI docs, specs, runbooks
block; code goes to the repo or `crafty.py tracker attach`, linked; a diagram: `kitbag.py doc diagram`, the image linked.

| Kind | Purpose | Format (sections in order) | Limits | Required facts |
|---|---|---|---|---|
| skill | how an agent does one job | front matter, Load when, Not when, Hands off to, Files, numbered steps, Rules, Learn | 3000t 130ch | path |
| skill-step | one numbered step | `N. **Name:** action -> result` + commands | 90w 30sw | cmd |
| agent | an agent's contract (a crew member holds its own steps) | front matter, Character, Kind, Load first, non-negotiables, report shape, self-improvement | 2400t 130ch | path |
| rule | a hard rule for one file kind | `paths:` front matter (path-scoped), bullets | 900t 12b 130ch | — |
| reference | a guide inside a SKILL.md / README | `##` per topic, bullets, tables | each:250w 130ch | path |
| note | one note file's body (`kitbag.py note save`) | `<when> -> <do this>` or one fact + optional `**Why:** <cost>` line | 2l 60w 400ch | — |
| wave-brief | what a wave builds, by whom | ## Repos, ## Agents, ## openQuestions, ## Findings (rechy), ## Rule changes during the wave (newest last) | 600w each:12b 130ch | id path today |
| spec | a task's or subject's spec ("Spec") | every section always: answered, `n/a — <why>` or its open question; S-id rules + acceptance; change log | 2500w 130ch | id |
| bug-brief | one bug to fix | the "Bug-fix brief" template + failed checks + evidence | 350w 130ch | id evidence |
| testing-goals | local goals file, never published (`cases render goals`) | ## Goals, ## Test plan (automated), ## Data needed, ## Reproduction (bugs), ## Rounds | 700w Goals:20b each:8b | id expected |
| testing-doc | the human testing doc (positive UI cases; a screenshot each; `cases render human`) | ## What changed, ## Before you start / Feature switches, ## Checks, ## Out of scope, ## Result (testers) | 1500w What_changed:80w 25sw | expected |
| testing-ai | the AI testing doc (the local loop record; `cases render ai`) | setup line, case table, Rounds table | 2500w 25sw | expected |
| qa-report | the QA run report (an "<env> run" section of the human doc) | header table, ## Tasks, ## Results, ## Failures in detail, ## Notes, ## Setup changes and test data, ## Evidence index | prose:900w each:15b 25sw | id verdict evidence |
| video-analysis | vidy's video doc | `**Result:**`, ## Context, ## Timeline, ## Failure points?, ## Key points, ## Task vs video?, ## Reproduction?, ## Open questions?, ## Confidence | prose:900w each:15b | evidence |
| comment-video | its comment | `Video analysis: <link>` | 40w 1l | link |
| result-note | a results.json `observed` / `what_was_done` | `<observed> vs <expected>; <evidence>` | 40w 1l | — |
| mr-title | MR / PR title ("MR spec") | `mrTitleFormat` when set; else a keyed task: `<type>(<scope>): <change> [<KEY>]`; default `<type>(<scope>): <change> (<task id>)` | 1l 90ch | conv |
| mr-body | MR / PR description | ## Summary, ## Changes, ## How tested, ## Risks, ## Links | 260w each:3b Links:9b Summary:40w | link |
| commit | commit message ("MR spec") | `commitFormat` subject; blank line; body bullets | first:72ch 12l 100ch | conv |
| merge-commit | a merge commit (deploy merge, target into a branch) | subject naming both branches; blank line; why | 12l 100ch | — |
| task-name | tracker task name (`tracker create`: `naming make title`) | `<outcome>`, plain words (dec-60: Code, Area, Product in the description's kit table; `naming.titleKind: prefix`: `[Kind] <outcome>`); kind, broad area, product: one tag each (`naming tags`); DUP-WORDS | 1l 100ch | — |
| task-description | tracker task text (`tracker create -Spec`; Items, doc links, the kit table uncounted) | Problem, Goal, Items, Acceptance, Links | 200w each:6b | link |
| qa-result | QA result comment (`pokey.py finalize`) | one line: icon, env, date, pass of n, fails, untested, [Bug], evidence | 1l 120w | — |
| watch-<env> | watchy's comment on a known signature (fill `watch-comment`) | counts vs baseline, window, sample, query | 8l 120w | evidence |
| milestone | parent task milestone (`track rollup`) | `All <n> subtasks merged / deployed to <env> / closed`, the detail's place | 1l 30w | — |
| decisions | a task's Decisions checklist | `decide publish`: `<id> · <question> → <answer> · <by> <MM-dd>`, open unresolved | 80l 600ch | — |
| decision-request | a decision the owner makes | the "Decision request" template | 120w 4b | options recommended |
| kit-report | supervise report, retro, lead notes, resume brief | `# <title>`, a `**Result:**` line, `##` sections, tables for like items | prose:400w 130ch | — |
| retro | the /tidy retro (`render retro`) | ## Changed, ## Awaiting approval, ## Rejected | prose:400w 130ch | — |
| runbook | an ops procedure (deploy, restore, rollback; fill `runbook`) | ## Purpose, ## Preconditions, ## Steps, ## Verify, ## Rollback | 800w 130ch | cmd |
| final-report | an agent's last reply | the "Final reports" JSON of its role (`render final-report`) | 200w 25sw | link |
| owner-message | coordinator -> owner (fill `owner-message`: status, decision, run end) | result first, then the ask / next step | 150w 25sw 8b | — |
## Wave brief
Fill `wave-brief` (`doc schema wave-brief`), then `devtools.py render wave-brief <spec.json> <brief.md>` (+ `.contracts.md`
`.args.json` `.order.json`).
**Areas** (owner 2026-11-25: each MR costs pipelines and builds; the 30-min task goal comes from parallel work and fewer
waits, never from more MRs): split a task only into parts with disjoint files that truly run in parallel; else one item, one
MR per repo per task. Group by disjoint screens / packages / files, not item count; a shared one-line hook -> one owner plus
its glob in `overlaps`; producers get `dependsOn` consumers wait on; migration ranges never overlap. Render refuses two areas
sharing a glob (unless `overlaps` names it) and a same-repo `dependsOn` chain on one task. **Grouping** (owner 2026-12-01,
`buildy.grouping: area`): areas of several tasks on the same repo and paths become one agent, one MR per repo for all of them
(`tasks`); `shipAlone: true` or `grouping: task` keeps them apart. Each area's `id` says what it covers
(<= 12 chars: `ask-prompts`; render refuses `area-<AREA>-<n>`; none: from `area`). Each area's `paths`: repo-relative globs
(`wt commit`, `devtools.py mr / merge` refuse other files): the full file set the fix touches, from the impact check
(mappers, DTOs, serializers, tests); a test- or spec-only area gets only its test / spec globs; an area
with no human-facing change (its consumers show it) gets `kind: foundation` (no human testing doc of its own);
one that only serves the dev env (every default unchanged): `kind: dev-env` (crafty ship.md "Dev-env change").
**Debate** (launch arg `agents[].debate: { item, question, options: ["A: ..", "B: .."] }`, one per run; `owner: true` only
when the owner asked for it): 2 valid designs that differ in user-visible behaviour, cost or risk, or a risky change
(migration, money / pricing, auth, a cross-repo contract) with a real choice; a test that can answer it -> a goal, no debate.
**Tasks** (new ones only): `crafty.py tracker create -Spec <json>` each (fill `task` with `kitbag.py doc fill`; schema: `doc schema task`; items = its item table
rows, `desc` = Title plus ports; links = full URLs, never a local path); 2+ related: the parent first, the rest with its
`parent` (another list: an Items link); flat ones:
`tracker group -Parent <p> -Tasks <ids>`; the item table `items.md` (`ID | Area | Title`, optional Sev, Ports) beside
the brief with `{ agents: [{ id: <Area>, task }] }` in a `.json`, then `bossy.py track rollup -Task <parent> -From
<brief dir>` and `crafty.py tracker order <parent> -Apply <brief>.order.json`
(waits-on links + wave-<n> tags; titles stay clean).
**Data `task`** = the tracker task the areas build (`agents[].task` when they differ): 2+ areas on one task get a subtask each
at launch (`AREA TASK` lines); one item, one area or a bug under a bug: the task itself, no subtask (`tracker create` answers
`reused`; `-Force` only for a split the owner asked for).

## buildy.js args
`.args.json` (render writes it; unknown keys refused): `brief` (required), `agents[]` (the spec's, no repos / services;
migrationRange -> `migrations`, startAfter -> `dependsOn` / `note`; + kind, branch(es); debate: { item, question, options: [A, B], owner }), `mode`
(feature | bugfix | resume), `mandate`, `task`, `openQuestions`, `holdMerge`, `kitDir`, `label`, `debateModels`, `resume` +
`config` (`bossy.py recover`), `complex`, `phases`, `learn` (+ `'auto'`), `batch`, `runtimeDir`, `run`, `argsFile`, `steps`
(class b: + `stepsDecision`; c: refused), `localWaiver`.
Returns: outcome, `{ resumedDone }` / `{ refused, batch | taskGaps, next }` / `{ spikeOpen, next }`.

## Spec
Rendered, never hand-written: `devtools.py spec write <task|subject> <spec.json>` (`spec --help`; sections per kind:
`spec template <kind>`); one per task (its Spec line) or a subject spec tasks link (`spec link`). S-ids (`S<n>`, never
reused): cases cite them, MR / commit specs list `specIds`; finish refuses an uncited one (`spec trace`) and a feature /
subject with no diagram (or `n/a — <why>`). A `change` line -> v<n+1>, a change-log row (S-ids touched), `RETEST` on their
tasks; a draft spec refuses the wave brief.

## Bug-fix brief
`bossy.py bugbrief -Task <id>` writes it (failed checks, evidence, repos), added to the wave brief:
```markdown
1. Read the bug: crafty.py tracker view <id> + comments (the QA comment lists failed and untested checks).
2. Investigate before any edit (crafty step 2): reproduce LOCALLY (envy "Debug locally" -> `repro` case; not reproducible
   locally -> say why, reproduce on the test env) -> the impact map.
3. Classify each check: real bug (root cause + regression test red before, green after) · stale deploy (name the missing commit)
   · expected (cite the decision) · config/data (what to set where).
4. Fix, then re-run the same reproduction as the first local check; then the full testing goals.
5. Final reply: verdict + root cause per check, MRs, local proof, human testing doc link.
```

## Resume brief
Rendered, never hand-written: `bossy.py recover` (crash) or, at a budget HANDOFF, `crafty.py checkpoint -Agent <id> -Run <run>
-Step <last done> -Next <step> -Notes '<one line>' -Brief <the path HANDOFF names>`. The next agent joins with the same id + `-Resume` (TAKEOVER), then
`wt lease -Branch <b>` + `wt status`, reads the task and its MRs; files changing under it: stop, report.
`<run>.resume.md`: per area, done (skip) / missing (run) steps.

## Test cases (goals file, AI doc, human doc)
devy writes ONE spec per task (crafty step 4), never the three docs: fill `cases-goals` with `kitbag.py doc fill`; schema:
`doc schema cases-goals`; then `devtools.py cases add <task> <spec.json>` (merged by id), each loop round `cases result <task> <id>
PASS|FAIL|NOT_TESTED_LOCAL <file>=<evidence link> ...` (the link reads as its type: json, screenshot, log) + `cases round <task> --fix <sha>
--bugs "<what>"`; `cases render <task> goals|ai|human` prints the file (goals: local, never published). Publish: `devtools.py doc
"<title>" cases --key <task>:testing-ai --label "round <n>"` each round; after the loop PASS `devtools.py finish <task> cases
review --ai cases`.
Rules (what the gates judge): `testing.md` "Impact map", "Proof", "Test cases".

## MR spec (title, body, commit)
Fill `mr-body` with `kitbag.py doc fill`; schema: `doc schema mr-body`: one spec renders the MR title (`mrTitleFormat`), body
(How tested is a table) and the commit (`commitFormat` subject + change bullets + trailers):
`devtools.py mr <wt> --spec mr.json`, `crafty.py wt commit -Dir <wt> -Spec mr.json`; `devtools.py render mr-title|mr-body|commit
mr.json` reads it first. Local env row: the loop checkpoint (`checkpoint -Step loop -Evidence`) unless `localEnv`; testing doc
lines: `devtools.py finish` (`builtin:testingDocs`: merge refuses without). `devtools.py mr` refuses over the caps (the table above).

## Decision request
`bossy.py decide ask` writes it to the contracts file (`skills/bossy/assets/formats.json` "decision-request": DECISION NEEDED head, Question,
Blocking, Option / Choice / Trade-off table, Recommended, Answer); structured options feed the question tools (bossy E4).

## Final reports (one JSON shape per crew member, <= 200 words)
The last reply is <= 10 lines, then one fenced `json` block, `role` first; the coordinator reads it with `devtools.py render final-report <file>`.
Before it: stop every Monitor and background shell you started (by id; supervise flags leftovers).
- **devy**: `{ "role": "devy", "agent", "mrs": [{ "url", "state" }], "localTest": { "status", "rounds", "envFix": [], "blocked" },
  "doc": "<testing doc link>", "done": [], "deferred": [], "needsDecision": [], "seed": "<settings / data>", "hooks": [], "disputes": [] }`
- **revy**: `{ "role": "revy", "findings": [{ "where": "<file:line | section>", "severity", "change": "<patch hunk | rewritten text>" }] }`
- **checky**: `{ "role": "checky", "summary": ["<a line per package>"], "report": "<lead: run report link>", "rule": "<result rule applied>",
  "results": "<results.json path>" }`
- **kitty**: `{ "role": "kitty", "branch", "commits": [], "fixed": 0, "proposed": 0, "ask": 0, "report": "<path>", "next": [] }`
- the rest's keys (meaning: their agent file):
  briefy `specs brief contracts areas order impact openQuestions launchArgs messaged decisions ownerSummary planDecision` · datay `items leftovers decisions` ·
  opsy `env mrs shape prechecks verify recorded inTest rollback watch` · rechy `answer findings recommendation confidence unread
  decisions` · vidy `answer doc timeline steps errors proof confidence gaps index frames tokens` · watchy `env window baseline sources
  signatures bugs comments escalation nextWindow`
- others: `{ "role", "agent", "result": "<one line>", "links": [], "next": [] }`
