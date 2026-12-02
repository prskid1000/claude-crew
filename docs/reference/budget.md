# Budget, handoff, pause and resume
Reference behind the [README](../../README.md).

## Models and handoff
The rule: [configuration.md](configuration.md) `budget`; per-tool defaults: `kit.example.json` `budget`. Models (`MODELS` in
each workflow; `agents[].model` / `items[].model` win; owner 2026-11-26): build, fix, docs, test, debate, `complex` = sonnet;
review, verify, audit, spike, one stronger retry = opus; steps (ci, ship, track, close, learn) = haiku. Agents spawned by hand:
their agent file's `model`.

Handoff: the first of 80% x the tool's cap and `budget.agentCap.<role>` (default 400k: the cloud handoff); kit sized to
min(`budget.window`, the cap) (past: WATCH; self-check: C1). Every display divides spend by the handoff, not the tool window.

Local models: `budget.models` `{match, row}` maps a model id to a `budget.defaults.local-<x>` row holding its real context
(samples: `local-moe` 200k -> handoff 160k, `local-dense` 64k -> 51.2k); no match: `local`. `crafty.ps1 local` reads the served
context (`/v1/models/active`, `/v1/models`, `/props`) into `KIT_LOCAL_CTX`: it wins, and `board join` prints
`CONTEXT MISMATCH` when the declared row differs.

## Context plan
Per session (`bossy.ps1 usage -Context`): kit instructions target 30k, max 50k (`budget.instructions`); the others: the role's
p90 (`usage.context.slice.<key>`); over: WATCH with its rule, then ACT. Rules: LESSONS.md "Decisions".

## Pause and resume
- **Checkpoints** (both paths): each agent runs `crafty.ps1 checkpoint` at every step boundary (worktree, commit, testing goals,
  loop round, MR, review, CI, testing doc, tracker, merge; QA: each check): `work/agents/<id>/resume-<run>.json` + `.md` (per
  run: same-named agents never overwrite; an old `resume.json` is still read). Kit state is written atomically (temp + rename)
  or appended; leases, gate slots and board entries keep their process id with its start time (a pid reused after a cold boot
  holds nothing); a lock whose holder died is taken at once (Windows).
- **Pause** (power off, a day offline): `bossy.ps1 pause -All | -Run <run> [-Reason]` returns in seconds; `pause -Status` says
  "safe to power off" (exit 1 until then; `-Wait <min>` blocks): every agent left, or at a checkpoint with a clean worktree and
  no build. The paused agents' gated builds stop at once (queued ones never start: `redo`); agents read `KIT PAUSE` (AGENTS.md
  "Pause") after every tool call (PostToolUse hook) and `board beat`, let a git or MR call finish, checkpoint `-Next 'redo:
  <step>'`, commit WIP locally, release leases, leave the board `paused`; a background finisher stops env services no live
  holder needs; `.state/pauses/` records runs, launch records, agents, checkpoints and worktree heads. Nothing after it needs
  the network.

## Crash and resume
- **Crash** (power loss, kill): SessionStart `health` marks dead board entries and launch records crashed: `paused/crashed runs:
  N -> bossy.ps1 resume`.
- **Resume**: `bossy.ps1 resume -All | -Run <run> [-Wait <min>] [-Hours 24] [-MaxSeconds 150]`: paused runs and runs crashed in
  `-Hours` (a journal ended at its last phase: closed, not listed; also `health`, `pause`); lines stream; past `-MaxSeconds` a
  `partial:` line names the rest; offline: says so, stops. Per agent a brief (`work/agents/<id>/resume-<run>-brief.md`) AT its
  next step: done steps verified (commit, MR state), never redone; the interrupted step's diff and journal results
  (`resumeFromRunId`) kept; a run with all MRs merged skipped; then the exact Workflow call; `board join` shows the CHECKPOINT.
  `launch -RunId` re-binds the self record to the new session; a run is live while a record's holder lives or its folder was
  written within `supervise.stuckMinutes` (then STUCK; STOPPED when every holder is gone).
- **Several sessions** (owner 2026-12-03): SessionStart `health` registers each session process in `work/live-sessions/` (each
  heartbeat beats its row; gone process: expired; a process it cannot check: no sign for `board.rowHours`); a run, paused run or QA run whose launch record
  or board rows a live other session holds is `owned by live session <name>`: listed, never resumed, recovered or finalized
  there (`resume` / `recover -Takeover`: forced, logged to `leases`); its session gone: resumable as above. Health and the
  dashboard say `sessions: N live (<name> coordinating R runs, A agents; <name> interactive)`; a session that coordinates
  nothing reads `heartbeat held by live session <name>` and creates or deletes no cron (that session's beat over 3 intervals
  old: a backup cron here; its sweep steps aside when it returns). No SessionStart hook (another tool):
  the first `supervise` registers the session; ownership needs only the holder process.
- Kept: commits, diffs, MRs, tracker, decisions, checkpoints, launch records, program state (`bossy.ps1 program set|get`). Lost:
  agent conversations (fresh agent from its brief), running builds (rerun), env processes (next lease), browser logins.
