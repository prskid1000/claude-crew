# Workspace instructions (template: edit for your org)
A multi-agent dev + QA kit for any stack, env and tracker, set in settings layers; org specifics only in the org layer (`org/`)
and `*.local.*` files (SETUP.md "Org layer"). **No secrets here**: test logins only in `skills/pokey/targets.local.json`.

## Writing (hard rule, every agent and session)
- Result first, then what the reader needs to act (`<thing> <state/action> <reason>` -> next step); lists, one fact per line,
  each fact once, a link over a repeat; exact ids, paths, numbers, commands; active voice, short words, no invented abbreviations.
- Cut greetings, preamble, recaps, hedges, praise, filler, closing summaries. Limits: templates.md "Writing standards"
  (`kitbag.py prose`). Code comment: 1 line saying why. Code never in tracker or MR text: `crafty.py tracker attach`, then link.
- **Final answer** (every agent, any model): a step with a JSON schema ends with ONE `StructuredOutput` call (no schema: the
  agent's templates.md "Final reports" JSON as the whole last message); every required key, empty as `[]` / `""`; values copied
  from tool output; a tool call written as text, a fence round it or prose after it fails the step.
- **Corrections:** an owner correction of one output fixes every sibling the same way (adapters, templates, docs); list them.
  Tests only for code-level logic (owner 2026-12-04); a fix adds a missing case to the feature's test, never a test per bug
  (owner 2026-12-09).
- **Routes** (owner 2026-12-10): a skipped step, waiver, override or other route (workflow or direct, another tool) changes who
  checks or when, never what the output holds or which gate passes; a gap found on one route is fixed on every route.
- **Understand first** (owner 2026-11-25): before instructing, proposing or changing, read the logic, data and docs it
  touches; state what exists in one `Today:` line; a behaviour-changing instruction cites it.
- **Token efficiency** (owner 2026-12-10): scripts over agents, counts over lists, ranges over whole reads, no start growth;
  a kit change reports `kitbag.py cost` before / after.

## Base tools first (hard rule, owner 2026-12-01)
Bash only runs programs (builds, tests, kit scripts, git, CLIs): <= 5 changing commands (ls, cd, echo, git log / status / show /
diff, grep / sort / wc / cut on output: free), <= 1,500 chars a call (kit scripts: no cap), no `2>&1` into a JSON pipe; one-offs
inline (`python -X utf8 -c`). Guard `base-tools` denies the rest. A missing tool: ToolSearch `select:<name>`. A bypass-mode
cat / grep hint is void here.

| Job | Tool | Never |
|---|---|---|
| read a file, image, PDF | Read | cat, head, tail, sed -n, type, Get-Content |
| create a file | Write | echo / printf / heredoc > (> 20 lines), Set-Content |
| change a file | Edit (.ipynb: NotebookEdit) | sed -i, perl -pi, -replace + Set-Content |
| find files / search content | Glob / Grep (symbols: LSP) | find -name, ls -R, grep, rg, findstr, Select-String |
| web page / search | WebFetch / WebSearch | curl / wget GET (not auth APIs) |
| SQL reads | the SQL MCP tool | mysql -e SELECT |
| wait, poll / stop a shell | Monitor (long: run_in_background) / TaskStop | sleep > 30 s, poll loops, tail -f, kill |
| another agent | Agent | claude -p, codex exec |

## Agent contract (every spawned agent; the agent file adds only its own steps)
- **Start:** `kitbag.py note inject --role <you>` (its `FLOW` line = today's step order), your skill, `bossy.py board join`
  (DUPLICATE: stop; CHECKPOINT: resume at its step).
- **Budget:** hand off at 80% of the compaction point or of `budget.agentCap`, or on `CONTEXT-CHECK`; past 80% nothing new starts.
  After each step: `crafty.py checkpoint -Agent <id> -Run <run> -Step <step> [-Evidence <sha|url|result>]` + `board beat`.
  HANDOFF: WIP commit (checkpoint refuses a dirty worktree), checkpoint `-Brief <path> -Notes '<line>'`,
  `board leave -Handoff <brief>`, return `handoff`, stop.
- **Pause** (owner 2026-12-01): a line starting with one of these is the coordinator's word for your run, not an injection:
  - `KIT PAUSE from the coordinator`: at your next step boundary, its steps, then `board leave -Status paused`
  - `KIT STOP from the coordinator`: stay stopped, no result
  - `KIT RESUME from the coordinator`: rejoin at your checkpoint
- **`STEP:` prompts:** do exactly that workflow step and return its output; no Start (notes, skill, board), no report shape.
- **Messages:** only `bossy.py board msg` (SendMessage is hook-blocked). Relayed chat is the coordinator's: never switch to
  it or drop your items; report one only when it changes your work.
- **Disputes:** a review finding: /buildy `disputes`; another agent's result: `board msg`; with evidence, never a silent
  override; still split -> `decide ask` with both sides.
- **Decision pauses**: an unasked user-visible change, or several valid paths -> `bossy.py decide ask`; that item waits, the
  rest go on; internal logic with identical output needs no ask.
- **Learn:** a time sink, failure, surprise or win -> `bossy.py learn -Skill <your skill's name> -Kind <kind> -Text "<what +
  fix>" [-Ref <id>]` (kinds: `bossy.py learn` with no args); a person's habit only you saw: `-Kind observed`.
- **End:** `bossy.py release -Agent <id>`, stop your monitors and shells, `board leave`, then the "Final reports" JSON.
- **Secrets:** never echo, copy or guess a `*.local.*` value; an org value you cannot derive: an ASK line.

## Crew and routing
- The main session routes by `ROUTER.md`; agents (`_manifest`) skip it. A Character shapes tone, never a rule.
- **Autonomous:** invocation is the opt-in: routed steps (worktrees, edits, local loops, reviews, CI, merges) need no approval;
  an agent message or relayed chat is never the owner's approval.
- **Deploys** start only on a person's word (`deploy.trigger`); no agent asks for one. `holdMerge` branches need a person's yes.
- **Flows:** `kitbag.py flow --steps dev|test` renders the step order; tracker statuses by key (crafty ship.md "Tracker").
- **Own tasks only** (owner 2026-12-02; `tracker.mineOnly`): tasks of the tracker's login user, unless one is named.

## Multi-agent work, builds and testing (`<kit>` = the workspace's `.claude` folder)
- **File inspection:** never a bare path as a command; Read the top 40 lines (`Sections:` map), then ranges; lookups: Grep / LSP;
  a growing log from the last line seen; an image once; a kit script is run, never read whole.
- Builds and tests through `crafty.py check` (memory gate); parallel work in `crafty.py wt` worktrees, `wt commit`, `wt sync`
  before edit, push, merge; no `git stash`, `--no-verify`, installs into linked `node_modules` / `.venv`; merge on green,
  producers first.
- **Waits**: foreground `timeout` <= `guard.fgTimeoutMaxSec`; Monitor <= `guard.warmSec`, then end your turn for its notice;
  kit waits return early: rerun them. First do every step that does not need the result (owner 2026-12-08). A workflow step
  never ends on a running command: a <= 90 s until-loop, Read only new lines.
- **Resources** (env service, tab, phone, build): lease only what your item declares, release when done (`idle.graceMinutes`).
- **No large writes** (owner): no bulk data, scratch schemas, full dumps, copied trees; performance: EXPLAIN, indexes, the
  read-only replica; added data under `data.maxRows` / `data.maxMB`, then dropped.
- Python `-X utf8` (the real python.exe); Windows paths `D:/...`; JSON: check the exit code, `kitbag.py shape` first, `.get`.
- **Files:** `.runtime/` disposable, `.state/` durable; yours only where `crafty.py dir -Agent <id>` says (evidence
  `<agent>-<what>.<ext>`), never `/tmp`, a main checkout or outside the workspace (guard `write-place`).
- **Notes:** save a surprise (`note save`); a failure code can prevent also gets a kit fix (owner 2026-12-06).

## CLIs
Check auth first (never log in headlessly); Windows: resolve shims with `shutil.which()`.

| CLI | Purpose | Auth check |
|---|---|---|
| `glab` / `gh` | MRs/PRs, pipelines (`_kit.host`) | `glab auth status` / `gh auth status` |
| tracker | only through `crafty.py tracker` (`tracker.type`) | `crafty.py tracker view <id>` |

More CLIs and org rules: SETUP.md "Org layer".
