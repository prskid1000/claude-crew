# Worktrees and lanes
Reference behind the [README](../../README.md).

## Worktrees and lanes
- **Pool slots** (`crafty.ps1 wt lease`): per repo, folder `<bird>-<repo>`, shown `<repo>·<Bird>` (`nn`: `slot-<nn>-<repo>`);
  agents lease one per branch and release it; a free slot sits detached at `origin/<target>`, never on a stale branch; warm free
  slots: 7-day p90 + 1 (`pool.warm` first).
- **Lanes** (envy; ids `localEnv.laneIds`: `skills/envy/reference.md` "Names"): `nn` lane `lane-<nn>`, worktrees
  `lane-<nn>-<repo>` on local branch `lane/<nn>`; `bird` `<product>-<bird>`, `lane-<product>-<bird>-<repo>`,
  `lane/<product>-<bird>`; never pushed: the target + task branches merged as layers. Older names (`localenv-<env>-<repo>`,
  `localenv/<env>`; nn: the bird ones) move when the lane is idle (`envy.ps1 lanes -Migrate [-DryRun]`; supervise each sweep,
  `-LanesOnly`), which also removes clean worktrees of `localenv/*` branches no lane owns, deletes `[gone]` branches merged into
  the target and backups fully on origin, and lists the rest.
- **One lane name:** output shows `<product>·<Bird>`; state and logs keep the id (older ids group as today's); `-Env` takes
  either (ui-check: LANE-ID).
- **Lanes in sync** (`wt pool -Sync` -> `envy.ps1 lanes -Sync`): an idle lane is rebuilt as a build would (`origin/<target>` +
  open layers + prepare; merged layers dropped; a conflict: left as it was, listed); `lane/*` track no upstream; Branches tile:
  `base @ <sha> · behind N · test merges N`.

## Sharing and sync
- **Many to many:** any task branch builds into any lane (merged onto its target); the slot keeps the task's own code. A lane
  branch no worktree holds is pruned (commits on no remote kept first as tag `backup/<branch>-<sha>`).
- **Repo sync** (`wt pool -Sync`, plain `wt pool` previews it; supervise every `sync.everyMinutes`): one fetch per repo, every
  local branch strictly behind its upstream fast-forwarded (checked out: only when clean), merged branches whose upstream is
  gone deleted; diverged or dirty ones are listed (dashboard Branches tile), never touched.
