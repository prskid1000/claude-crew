# Setup: from cloned repos to a working kit
Sections: L8 New teammate · L19 Layers · L52 Presets · L72 Services inventory · L86 Org layer · L100 Backup and restore of layer 0

Run `bossy.py setup -Check` first: it audits this machine per layer from `kit.local.json` (PASS / MISSING / WARN / MANUAL, the fix beside
each), exits with the MISSING count and never installs or logs in. `kitty` (kinds setup, recover) starts from it, works the missing
layers in order and asks the owner only for the manual steps (logins, UAC clicks, passphrases). Every check id below is tested against the script.

## New teammate (one command, then the manual list)
1. Install git, Python 3.8+, Claude Code (layer 1); clone the kit: `git clone <kit repo> <workspace>/.claude`.
2. Get the owner's `kit.local.json` or an encrypted backup (`backup-local`); never a login file.
3. `python -X utf8 <kit>/kitlib/bossy/bossy.py setup -Onboard -Template <file> [-Preset machine16|24|32|64] [-Root <repos dir>]`
   = `setup -WriteLocal`, then `-FromTemplate -Apply` (org config kept, paths and counts for this machine, owner-only items dropped
   and listed, secrets blanked, login stub with names only), then `setup -Check`.
4. Do what stays: log in (`glab auth login` ...), fill `skills/pokey/targets.local.json`, `npm ci --prefix kitlib/pokey`, clone the repos, a UAC
   click if the container engine is stopped, `setup -Services -Apply`, tenant restore (~1 GB per lane, once), the heartbeat cron.
5. `setup -Check` until MISSING is 0, then `setup -Interview` (configuration.md `workModes`); the first idle sweep runs
   essential kit tests (`kit-tests-full.txt`).

## Layers (checks)
| Layer | Id | What | Why / fix |
|---|---|---|---|
| 0 local files | L0.config | `skills/crafty/kit.local.json` | all org config; `restore-local -In <backup>` or `setup -WriteLocal` |
| | L0.localfile | `localFiles` (`skills/pokey/targets.local.json`) | test logins, per person, never copied |
| | L0.org | the org layer `org/` (SETUP.md "Org layer") | org settings, rules, role rules, lessons |
| | L0.rules | `rules/org/`, `rules/*.local.md` | org rules (from the org layer), personal and standing rules |
| | L0.localOnly | every `localOnly` path | org-only skills and rules |
| | L0.state | `.state/learning.jsonl` | lessons, decisions, outcomes, params; empty on a new machine |
| 1 base tools | L1.git, L1.python | git, Python 3.8+ (real `python.exe` first on PATH; packages: cryptography, playwright, Pillow, pywin32 on Windows) | `winget install` / `brew install` line printed |
| | L1.claude, L1.ffmpeg, L1.jq | Claude Code CLI, ffmpeg (evidence video), jq | optional: WARN |
| 2 CLIs, logins | L2.host, L2.hostauth | the git host's CLI and its login | MANUAL `<cli> auth login` |
| | `setup.checks` | the org's CLIs (tracker, gws, aws, nrql ...): `{layer, name, what, verify, fix, optional}` | ids `L<layer>.<name>` |
| 3 wiring | L3.hooks, L3.settings, L3.allow | `core.hooksPath`, `settings.json` hooks, `settings.local.json` | `bossy.py setup` |
| | L3.mcp | `setup.mcp` server names in `.mcp.json` / `~/.claude.json` | `claude mcp add <name> ...` |
| 4 repos, toolchains | L4.repo, L4.pokey | each `repos[].checkout` is a clone; `kitlib/pokey` packages current | `git clone`, `npm ci --prefix kitlib/pokey`; JDK, Maven, Expo, venvs: `setup.checks`; shared installs `_deps-<repo>-<target>`: configuration.md "Dependency stores" |
| 5 local env | L5.runtime | `runtimes.*.isUp` (container engine, WSL) | WARN: a lease starts it; MANUAL only while `needsOwnerClickIf` answers |
| | L5.size, L5.browser, L5.cacheTask | counts fit RAM, browser policies, the cache-flush task | `setup -Size -Apply`, `setup -BrowserPolicy` |
| | L5.service, L5.services | the services inventory below, re-detected every run | `setup -Services -Apply` |
| | L5.env | lane services, tenant restore, masking | MANUAL `envy.py up`, `doctor`, `restore` |
| 6 phones | L6.sdk, L6.swarm, L6.avd | `adb`, `swarm.config.json`, AVDs from `devices.avd` | `phoney.py avd create` |
| 7 optional | L7.service | `media.stt`, `models.local` servers answer | optional; off on small machines |
| 8 verify | L8.tests, L8.heartbeat | tests, lint, parity; the session cron | MANUAL, commands printed |

**Container engine** (`runtimes.<docker|podman|colima>`; leased, started, stopped by `crafty.py runtime`): `isUp` = `<engine> info`.
Windows Docker Desktop runs on the services `com.docker.service` (starting it raises UAC), `WSLService`, `vmcompute`, `hns`, then
the `docker-desktop` WSL distro: with the services running, `docker desktop start` brings the engine up without a prompt
(`up`); `needsOwnerClickIf` = a probe that answers only while `com.docker.service` is stopped. Podman: `podman machine start`
(Testcontainers: `DOCKER_HOST` = its socket); Colima: `colima start`.

**Wiring:** hooks guard, guard-sendmessage, health, cleanup; `KIT_GUARD_BYPASS=1` passes a crashed guard (owner only),
`KIT_GUARD_WARM=0` = plain; jdtls-lsp off (owner 2026-12-01: ~11 GB/week).

## Presets (`setup -Size`, `kit.example.json` `setup.presets`)
`-Size` reads RAM, cores, GPU and free disk, picks the preset (RAM < 20 / 28 / 48 GB: machine16 / 24 / 32, else 64) and prints
current vs recommended; `-Apply` writes `kit.local.json` (backup beside it) and only raises a count while runs are live. Every
key stays a plain config key; override one by hand, the next `-Size` shows the difference. Lanes are also capped by RAM:
`laneShare` (0.6) x (RAM - `gate.keepFreeGB`) / laned envs / the env's `services[].ramGB` sum.

| Key | machine16 | machine24 | machine32 | machine64 | Source |
|---|---|---|---|---|---|
| `pool.size` / `pool.warm` | 3 / 1 | 5 / 1 | 7 / 2 | 10 / 2 | slots are disk, not RAM; under 100 GB free disk: 3 / 1 |
| `localEnv.envs.*.lanes.max` | 1 | 2 (RAM cap) | 2 | 3 | lane = its `services[].ramGB` (measured per service) |
| phone lanes (`swarm.config.json`) | 0 (1 only with no lane up) | 1 | 2 | 3 | `devices.phoneGB` 4.5 per emulator, `phoneShare` 0.25 |
| `qa.lanes.web / api .parallel` | 1 / 2 | 2 / 3 | 3 / 4 | 5 / 5 | `qa.seatGB` web 1.5, api 0.4 |
| `gate.keepFreeGB` | 6 | 7 | 8 | 10 | configuration.md: 15% of RAM, min 6; builds queue instead of swapping |
| `models.mode`, `models.runOn.*` | cloud | cloud | cloud | unchanged | a local model needs `models.local.needGB` free beside lanes |
| `models.tiers.claude` | haiku / sonnet / opus | same | same | same | cheapest safe tier per phase |
| `cleanup.maxBrowserProfiles`, `idle.graceMinutes` | 2, 5 | 3, 8 | 4, 10 | 4, 10 | small disks and RAM free resources sooner |
| `supervise.minDiskFreeGB` | 40 | 35 | 30 | 30 | earlier disk alarm on small drives |
Limited on small machines: several lanes, phone lanes beside a lane, the local model, parallel testers (RAM per seat).
OS task (`supervise.osTimer`; `heartbeat install|uninstall`; health re-registers an old one) runs python `tick.py`: idle -> stop the dashboard server; live -> `kitbag.py serve ensure`.

## Services inventory (`setup -Services [-Apply] [-Detect <json>]`)
Wanted: every `localEnv.envs.*.services[]` named like MySQL / MariaDB, Elasticsearch / OpenSearch, Redis, a queue or a mail sandbox, with its
port, version and `ramGB`. Found: listening ports (and their process), running Windows services, `docker ps`, WSL distros, versions
(MySQL / MariaDB greeting packet, the search root endpoint, Redis `INFO server`, read on each wanted port; no credentials are used). A service is classed by its name, else by the program its `start` runs. Decision per service:
| Decision | When | Effect |
|---|---|---|
| reuse | a service of that kind runs and its version fits | `-Apply` sets that port (a container's published one) in the lane's `services[].port`; nothing of yours is changed |
| kit | the service has a `start` command and its port is free | the kit starts it on lease, no container |
| running | an instance of that kind already listens on the port | used as is |
| docker | none found, or a version the lane cannot use | the kit's own container on its port |
| conflict | the port belongs to another program | the next free port (not another lane's, not a kind's default) goes into `services[].port` on `-Apply` |
Never stopped, reconfigured or deleted; a lane writes only its own new schema. Low RAM: reuse beats a container (the table says
so). `-Apply` records the decisions in `.state/setup-services.json`, writes the chosen ports (a MySQL service: `db.host` / `db.port`) into `kit.local.json` (backup `.bak`), then runs `envy.py doctor` on those lanes: a port FAIL puts the old file back (exit 1). `setup -Check` re-detects each run and flags a reused service that moved or went.

## Org layer
A private org repo at `<kit>/org` (git-ignored; `org.repo`, else a kit remote's `<url>-org`): `bossy.py setup` clones / pulls it
and writes `rules/org/`; health says when it is missing, behind or unpushed. It holds `kit.org.json` (settings), `rules/*.md`,
`notes/org/`, `notes/project/<p>/` (role rules too: `note inject`; only here; `note push`; repo docs: `note render`), `projects/<p>.md` (module audits),
`skills/<name>/` (setup links each to `skills/<name>`: a junction on Windows, a symlink elsewhere, git-excluded; a folder already
there wins; its router rows: the org rules' "Org router rows").
- **Settings**, last wins: kit default < org < personal (`kit.personal.local.json`) < machine (`kit.local.json`) < byKind < byRepo
  < run args < class c clamp; objects (kit's too) merge per key, named lists per `name`; the org's `_locks: {key: reason}` holds; `tracker.owner`,
  `memory`, `guard.writeRoots`, `setup.ownerOnly`, `deploy.ssh.key` never come from it. `kitbag.py settings explain <key>`.
- **Rule text**, same order: a block holding `{#<id>}` (router row: its first cell) in a personal file replaces the org's, an org one
  the kit's; others stack. `kitbag.py rules`.
- **Never public:** pre-push refuses `org/`, `rules/org/`, `*.local.*` paths and `orgTerms` on every remote. Standing rules and "my
  tasks only" filters are keyed to the person (`tracker.owner`, else git `user.email`).

## Backup and restore of layer 0
`backup-local -Out <file> [-Full] [-Force]`: `kit.local.json`, `localFiles`, `localOnly` paths, `*.local.*` (rules too) and `.state`
(files under 20 MB; not bulk folders such as media, runtimes, backups; `-Full` keeps them) in one AES-256-GCM zip (passphrase prompt or `KIT_BACKUP_PASSPHRASE`).
`restore-local -In <file> [-Force]` writes them back and keeps any file newer on disk (exit 1, listed) unless `-Force`.
