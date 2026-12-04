# Leases
Reference behind the [README](../../README.md).

## Leases
One rule (`_kit.leases.update_lease``, lint LEASE-HOLDER) for env services, browser tabs, phones, builds, runtimes, worktree
slots; only owner holds (`envy.py up -Owner`, phone `manual`) keep minutes, with a reminder.
- **Worktree slots** (`crafty.py wt lease / release / pool`): a fixed pool per repo (`pool.size`), created lazily, never
  deleted; a released slot keeps its build caches and goes detached, a fair queue when all are leased; a slot belongs to the
  board session that leased it: another live session's release (the same lease name) keeps it, and while that session's row
  is not left and beat within `board.rowHours` no grace frees it (`wt lease` names the holder). Names:
  [worktrees.md](worktrees.md).
- **Local AI**, held by a process: `local-stt` (`skills/pokey/media.md`) one job, RAM via the memory gate; `local-model`
  (`crafty.py local`) `models.local.maxConcurrent` seats.
- **GPU** (`gpu.exclusive.<kind>`, `_kit.gate.use_gpu``): one kind at a time (e.g. lane emulators), others wait (`waiting for
  GPU: held by <holder>`); `processes` (regex) hold it; `idleExcept` (the kind's own backend): also waits on any other
  nvidia-smi process, or over `idleMaxMB` (512) with its backend down; `minFreeMB` (caller's, lanes 2048; 0 off): waits while
  `memory.free` is lower, then refuses naming the processes; no nvidia-smi: one warning.
- **Test locks** (`repos[].exclusiveTests` `[{dir, match, lock}]`, `_kit.gate` named lock): a `check -Step test` under `dir`
  whose test names or sources match `match` (no names: all) holds `lock`; others queue up to the learned `gate.waitMinutes`
  (context `lock:<name>`), then exit 3; an ended holder is dropped; supervise RAM rows show `lock <name>`.
- **Landing queue** (`bossy.py land`, lock `kit-land`, held by a board session): one `kit/*` branch at a time rebases, runs
  `kit_tests.py` and pushes main. `land take` -> HELD (exit 0) or QUEUED #n (exit 3: keep working, no rebase or tests);
  `land release` (or `board leave`) passes it to the next in line with a board msg `LAND HELD`; a dead holder: the grace rule
  above (supervise sweeps). Pre-push blocks a `kit/*` push to main while another branch is first in line.
- **Land train** (`land board`, the default): a committed branch whose pick is green on HEAD boards; one detached `land
  conduct` takes `kit-land` (pid holder, its first boarding's place), cherry-picks the boarded branches onto origin/main on
  `kit/train` (`-After` deps, an `-Alone` entry rides by itself), runs only the red areas of the union (an area green on a tree
  nothing touched is reused; chunks of `kitTests.maxAreas`), retries a failed area once (pass = FLAKY msg), bisects the rest,
  bounces the culprit or a conflict, pushes ff, moves each lander's branch to its landed commit; LANDED / BOUNCED / TRAIN
  STOPPED board msgs; `land status` shows it. Queued or boarded time is no `budget.stepHours` step time; the orphan sweep
  skips boarded worktrees.

## End, activity and log
- **End:** an agent ends with `bossy.py release -Agent <id>` (every lease of that id: lane + its emulator, env and its layers,
  GPU, build, tabs); `board leave` and /buildy, /testy after each agent stage repeat it. A holder on the board with no live
  entry is dead (its holder pid is the shared session process); `supervise -AutoFix` reclaims every kind after the grace (lanes
  stop with `emu kill`).
- **Activity** (`_kit.status.last_activity``, for leases, STUCK and stale board rows, shell owners): the newest board beat or
  transcript write (+ task outputs it names); a workflow step counts under any run name it joined with.
- **Log:** `.state/leases.jsonl` (`_kit.leases.write_lease_log``): a line per acquire / release / reclaim / down (kind, name,
  agent, session, run, since, reason); past 1 MB the newest half kept. Last used: `bossy.py status`, lane and env status.
