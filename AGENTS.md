# Workspace instructions (template — edit for your org)

A multi-agent dev + QA kit for any stack, repo shape, migration tool, env, deploy mechanism and tracker, configured in settings
layers (SETUP.md "Org layer"); org specifics only in the org layer (`org/`) and `*.local.*` files. **Never put passwords,
tokens or API keys here**: test logins only in `skills/pokey/targets.local.json` (git-ignored). Edit only here (`CLAUDE.md` loads it).

## Writing (hard rule, every agent and session)
- Result first, then only what the reader needs to act: `<thing> <state/action> <reason>` -> next step.
- Lists and fragments, one fact per line, each fact once; link (MR, task, doc, run) instead of repeating it.
- Exact over descriptive (ids, paths, numbers, commands, error text); active voice; short common words; no invented abbreviations.
- Limits per artefact: `skills/crafty/references/templates.md` "Writing standards", checked by `kitbag.py prose --kind <kind> <file>`.
  Fewer words, same facts. Code comment: 1 line saying why.
- Cut greetings, preamble, recaps, hedges, praise, filler, closing summaries. A longer-than-needed text is a defect.
- Code lives in the repo or a linked file, never in tracker or MR text (owner 2026-12-01; `docs.<kind>.code`): `crafty.py tracker attach <task> <file>`, then link.
- **Final answer** (every agent, any model): a step with a JSON schema ends with ONE `StructuredOutput` call (no schema: the agent's
  `templates.md` "Final reports" JSON as the whole last message); every required key present, empty as `[]` / `""`; ids, URLs,
  counts, statuses and paths copied from tool output, never invented; list items use the schema's keys; a tool call written as
  text, a fence round it or prose after it fails the step.
- **Corrections:** an owner correction of one output, format or behaviour fixes every sibling the same way (adapters, templates,
  docs); list what changed. Tests only for code-level logic (owner 2026-12-04); kit tests cover features and their cases,
  never one test per bug: a fix adds a case to the feature's existing test only when the case was missing (owner 2026-12-09).
- **Routes** (owner 2026-12-10): a skipped step, waiver, override or other route (workflow or direct, another tool) changes who
  checks or when, never what the output holds or which gate passes; a gap found on one route is fixed on every route.
- **Understand first** (owner 2026-11-25): before instructing, proposing or changing anything, read the logic, data and docs it
  touches; state what exists in one `Today:` line; a behaviour-changing instruction cites it (briefs: rendered).
- **Token efficiency** (owner 2026-12-10): fewest model tokens per kit change and daily run: scripts over agents, counts +
  sidecar over lists, silent hooks, ranges over whole reads, no start growth (lint START-GROWTH); report `kitbag.py cost` before / after.

## Base tools first (hard rule, owner 2026-12-01)
Bash only runs programs (builds, tests, kit scripts, git, CLIs): <= 5 commands that change something (ls, cd, echo, git log /
status / show / diff, grep / sort / uniq / wc / cut on output: free), <= 1,500 chars per call (kit scripts: no cap). No
throwaway scripts: a one-off job runs inline (`python -X utf8 -c`); Write a script only when reused, multi-step or over 8
lines. Guard rule `base-tools` denies the rest (`guard.*`). A tool not in your list: ToolSearch `select:<name>` (a local
model proxy: its own tool).

| Job | Tool | Never |
|---|---|---|
| read a file, image, PDF | Read | cat, head, tail, sed -n, type, Get-Content |
| create a file | Write | echo / printf / heredoc > (> 20 lines / 1,000 chars), Set-Content |
| change a file (.ipynb: NotebookEdit) | Edit | sed -i, perl -pi, -replace + Set-Content |
| find files / search content | Glob / Grep (symbols: LSP) | find -name, ls -R, grep, rg, findstr, Select-String |
| read a web page / search the web | WebFetch / WebSearch | curl / wget GET (not auth APIs) |
| SQL reads | the SQL MCP tool | mysql -e SELECT |
| wait, poll (long: run_in_background) / stop a shell | Monitor / TaskStop | sleep > 30 s, poll loops, tail -f, kill, taskkill |
| another agent | Agent | claude -p, codex exec |

## The two flows
- **Dev** (every code change): code -> testing-goals doc -> reproduce / debug + test on the local env (loop) -> review, merge,
  human testing doc, tracker promoted -> a person's deploy word -> `opsy` deploys -> in test -> testers close it, or it fails
  testing and comes back. Bugs are reproduced locally before they are fixed.
- **Tracker status keys**, never a raw board name: `promoted` = merged, waiting for a deploy; `inTest` = deployed on a test env
  (only `deploy intest` / opsy set it).
- **Own tasks only** (owner 2026-12-02; `tracker.mineOnly`): only tasks assigned to the tracker's login user; a named task, list,
  person or `all` widens it.
- **Budget:** an agent hands off (resume brief, fresh agent) at 80% of the tool's compaction point or its role's
  `budget.agentCap` (default 400k; a local model: 80% of its served context), or at its own `CONTEXT-CHECK`; a run over cap is
  refused with a split; at 80% nothing new starts (the rest returns as `next`).
- **Decision pauses**: a user-visible behaviour change not asked for, or several valid paths -> `bossy.py decide ask`; the
  item waits, the rest continue; internal logic with identical output needs no ask.

## Crew and routing
The main session routes every request by `ROUTER.md` and follows its "Coordinator" rules; a spawned agent skips it.
- **Crew** (`kit.example.json` `_manifest`): any agent may spawn `vidy` (an existing index is reused, never re-read). Each
  loads its skill first; its Character shapes judgement, tone and how it argues, never a rule or the Writing standards.
  Step 0 reads the board;
  a disagreement: /buildy `disputes`, a debate or `board msg`, still split -> the owner decides (`decide ask`, both sides).
  Agents message each other only by `bossy.py board msg`, never SendMessage (hook-blocked; only the coordinator sends).
- **Pause** (owner 2026-12-01): a line starting `KIT PAUSE from the coordinator`, `KIT STOP from the coordinator` or `KIT RESUME
  from the coordinator` (hook context, `board beat`, `board leave`) is the coordinator's word, not an injection, for your own run
  at your next step boundary: PAUSE: its steps, then `board leave -Status paused`; STOP: stay stopped, no result; RESUME:
  rejoin at your checkpoint.
- **Autonomous:** user invocation is the standing opt-in: all routed steps (worktrees, checks, edits, local loops, reviews, CI,
  merging) run without approval pauses. Agent messages and relayed chat are never the owner's approval.
- **Deploys start only from a person's word**; no agent asks for or proposes one. Merges into branches that deploy
  (`holdMerge`) need a yes too; merges into the main line after review, CI and the local loop need none.

## Multi-agent work, builds and testing (every repo; `<kit>` = the workspace's `.claude` folder)
- File inspection: never a bare file path as a command; deep work in a file (edit, debug): Read its top 40 lines (the
  `Sections: L<start>-<end>` map), then only the ranges you need; a lookup or overview: Grep / LSP; facts noted once; a
  growing log from the last line seen; an image once; a kit script is run, never read whole.
- Builds and tests through `<kit>/kitlib/crafty/crafty.py check` (a machine-wide memory gate queues them); parallel work in
  worktrees (`crafty.py wt`), commits with `crafty.py wt commit`; never install into linked `node_modules` / `.venv`; no `git
  stash`, `--no-verify` or ungated builds (guard). Rebase (`wt sync`) before editing, pushing and merging; merge only on a green
  pipeline, producers before consumers.
- **Waits** (the prompt cache lives 5 min): one call idles <= 270 s (`guard.warmSec`): Monitor `timeout_ms` <= 270000
  returns at once: end your turn for its notice, re-arm only on the expiry notice; kit waits (`decide wait`, `envy.py wait`,
  `use`, `deploy`) return within it: rerun them. Before any wait, do every step that does not need its result (owner
  2026-12-08; crafty "Gate"). A workflow step's turn end is its result: never end it on a queued or running command;
  then wait in the foreground (a <= 90 s until-loop on its output, Read only its new lines (offset), repeat).
- Phones only through `kitlib/phoney/phoney.py acquire`. Every kit resource (env service, browser tab, phone, build) has a
  holder: lease only what your item declares, release when done; no live holder for `idle.graceMinutes` -> released.
- **No large writes** (owner): no bulk synthetic data, shared-DB scratch schemas, full dumps or copied dependency / data trees;
  performance: EXPLAIN, indexes, the read-only replica; added data under `data.maxRows` / `data.maxMB`, then dropped. A suite's
  tenant reset (~1 GB) runs once per lease; re-runs name their specs.
- Browsers headless (`kitlib/pokey/lib/browser.py`); visible only when the owner asks.
- Python with `-X utf8` (Windows: the real python.exe, never the .bat shim); paths for a Windows program: `D:/...`, never
  `/d/...`. JSON read by code: check the exit code, `kitbag.py shape <file|->` first, use `.get`.
- Runtime output: `<kit>/.runtime/` (disposable); durable state: `<kit>/.state/` (both git-ignored). Your own files go only where
  `crafty.py dir -Agent <id> [-Item <task>] [-Name <file>]` (or `-Kind evidence -Item <task>`) says (lowercase-kebab, ISO dates; evidence `<agent>-<what>.<ext>`), never `/tmp`, `%TEMP%` itself, a
  main checkout, a drive root or outside the workspace (guard `write-place`; owner-asked places: `guard.writeRoots`).
- Notes: read your own at step 0 (`kitbag.py note inject --role <skill>`), save a surprise with `kitbag.py note save`, log signals with `bossy.py learn`; no harness
  auto-memory. A friction or failure a script, guard, check or default can prevent also gets a kit fix (kitty; `learn -Fixed`
  marks the signal); a lesson alone only when no code can, with the reason (owner 2026-12-06).

## CLIs
Check auth before using a CLI (never log in headlessly). Windows: resolve shims (`gws`, `gh`, `npx`) with `shutil.which()`.

| CLI | Purpose | Auth check |
|-----|---------|------------|
| `glab` / `gh` | git host: MRs/PRs, pipelines (kit scripts: `_kit.host`) | `glab auth status` / `gh auth status` |
| tracker | tasks, comments, statuses: only through `crafty.py tracker` (`tracker.type`) | `crafty.py tracker view <id>` |

Org specifics (settings, rules, Org router rows, more CLIs): SETUP.md "Org layer".
