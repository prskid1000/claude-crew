# Leases
Reference behind the [README](../../README.md).

## Leases
One rule (`lib.ps1` `Update-KitLease`, lint LEASE-HOLDER) for env services, browser tabs, phones, builds, runtimes, worktree
slots; only owner holds (`envy.ps1 up -Owner`, phone `manual`) keep minutes, with a reminder.
- **Worktree slots** (`crafty.ps1 wt lease / release / pool`): a fixed pool per repo (`pool.size`), created lazily, never
  deleted; a released slot keeps its build caches and goes detached, a fair queue when all are leased; a slot belongs to the
  board session that leased it: another live session's release (the same lease name) keeps it. Names:
  [worktrees.md](worktrees.md).
- **Local AI**, held by a process: `local-stt` (`skills/pokey/media.md`) one job, RAM via the memory gate; `local-model`
  (`crafty.ps1 local`) `models.local.maxConcurrent` seats.
- **GPU** (`gpu.exclusive.<kind>`, `lib.ps1` `Use-KitGpu`): one kind at a time (e.g. lane emulators), others wait (`waiting for
  GPU: held by <holder>`); `processes` (regex) hold it; `idleExcept` (the kind's own backend): also waits on any other
  nvidia-smi process, or over `idleMaxMB` (512) with its backend down; `minFreeMB` (caller's, lanes 2048; 0 off): waits while
  `memory.free` is lower, then refuses naming the processes; no nvidia-smi: one warning.
- **Test locks** (`repos[].exclusiveTests` `[{dir, match, lock}]`, `lib.ps1` `Use-KitLock`): a `check -Step test` under `dir`
  whose test names or sources match `match` (no names: all) holds `lock`; others queue up to the learned `gate.waitMinutes`
  (context `lock:<name>`), then exit 3; an ended holder is dropped; supervise RAM rows show `lock <name>`.
- **Landing queue** (`bossy.ps1 land`, lock `kit-land`, held by a board session): one `kit/*` branch at a time rebases, runs
  `kit-tests.ps1` and pushes main. `land take` -> HELD (exit 0) or QUEUED #n (exit 3: keep working, no rebase or tests);
  `land release` (or `board leave`) passes it to the next in line with a board msg `LAND HELD`; a dead holder: the grace rule
  above (supervise sweeps). Pre-push blocks a `kit/*` push to main while another branch is first in line.

## End, activity and log
- **End:** an agent ends with `bossy.ps1 release -Agent <id>` (every lease of that id: lane + its emulator, env and its layers,
  GPU, build, tabs); `board leave` and /buildy, /testy after each agent stage repeat it. A holder on the board with no live
  entry is dead (its holder pid is the shared session process); `supervise -AutoFix` reclaims every kind after the grace (lanes
  stop with `emu kill`).
- **Activity** (`lib.ps1` `Get-KitLastActivity`, for leases, STUCK and stale board rows, shell owners): the newest board beat or
  transcript write (+ task outputs it names); a workflow step counts under any run name it joined with.
- **Log:** `.state/leases.jsonl` (`lib.ps1` `Write-KitLeaseLog`): a line per acquire / release / reclaim / down (kind, name,
  agent, session, run, since, reason); past 1 MB the newest half kept. Last used: `bossy.ps1 status`, lane and env status.
