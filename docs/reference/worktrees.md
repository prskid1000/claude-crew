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

## Dependency stores
A store is one installed copy of a repo's dependencies that every worktree of a target links (never copies, never installs into).
- **Name:** `<worktree root>/_deps-<repo>-<target>[-<product>]`: `<repo>` = `repos[].name`, `<target>` = the target branch
  with `/` as `-`, `<product>` only when one target needs a second store (a package the first lacks).
- **Config (one shape):** `repos[].linkFromByTarget.<target>` = a store path, or a list (per package folder the first store
  that has it); `repos[].linkFrom` = the store of `repos[].target` (older form, still read). No entry: the main checkout.
- **Make one:** `git worktree add --detach <store> origin/<target>` + a frozen-lockfile install; then the config entry.
- **In use or orphan:** a store is in use while a config entry names it or a worktree links into it. Only a store with
  neither is an orphan. Read both before any delete proposal, and list them in it: `bossy.ps1 storage -Folders` prints
  `DEP STORE <path>: named by <keys>; <n> worktree link(s)` per store.
- **Checks:** supervise `DEP SOURCE MISSING` (a named store not on disk) and `DEP STORE UNNAMED` (a `_deps-*` folder no
  config names; `envy.ps1 doctor` WARN too); `kitbag.py audit config` `CONFIG-DEPNAME` (a name off the standard);
  `wt remove` and cleanup keep a store in use.
- **Rename** (only when no run is live): `git worktree move <old> <new>` (a plain folder: rename it), the config entry; a slot
  relinks at its next `wt lease`, a lane at its next refresh (links dangle until then). Same volume: no file is rewritten,
  one link per package folder per worktree is re-made.

| Project type | Dependencies live in | Shared | Per worktree |
|---|---|---|---|
| node (`package.json`) | `node_modules` of a `_deps-*` store | linked from the store (`linkDefaults`) | nothing installed; build output |
| Python (`pyproject.toml`, `requirements.txt`) | `.venv` of the store or main checkout | linked the same way | build output, caches |
| Maven (`pom.xml`) | `~/.m2/repository` | the tool's own user cache: no store | `target/` |
| Gradle / Android (`build.gradle*`) | `~/.gradle` (caches, wrapper) | the tool's own user cache: no store | `build/`, `.gradle/` |
| .NET (`*.csproj`) | `~/.nuget/packages` | the tool's own user cache: no store | `bin/`, `obj/` |

Build output is not shared. Options, each measured first (rebuild minutes and GB written per worktree over a declared
window) and an owner decision: Maven build cache extension, Gradle local build cache, a Dev Drive with
block cloning.
