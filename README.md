<p align="center"><img src="assets/claude-crew.svg" alt="claude-crew" width="330"></p>
<p align="center"><b>A crew of AI agents that builds, tests, ships and watches your code, with one coordinator in charge.</b></p>
<p align="center"><img src="assets/badges.svg"
  alt="license MIT · agents: Claude Code · scripts: Python 3 · telemetry: none"></p>

# claude-crew

A kit for Claude Code. You talk to one main session, the coordinator; it routes each request to a crew agent that codes,
reviews, tests or deploys. Any stack, repo layout, database tool, test env, deploy method and tracker: each is a built-in or an
adapter you switch on in settings. Your team's details live in private settings files, never in this repo. A person stays in
charge of deploys.

What can be turned on or off: [FEATURES.md](FEATURES.md).

<p align="center"><img src="assets/dashboard-dark.png"
  alt="The live dashboard: runs per day, machine and resources (writes per hour)" width="900"></p>

## Quick start
1. Install git, Python 3.8+ (pytest, Playwright), Claude Code and `glab` or `gh`. Optional: your tracker's CLI, `gws`, the
   Android SDK.
2. Clone the kit as the `.claude` folder of your workspace and run setup (git hooks, folders, empty local config files):
   ```bash
   git clone https://github.com/prskid1000/claude-crew <workspace>/.claude
   python -X utf8 <workspace>/.claude/kitlib/bossy/bossy.py setup -WriteLocal
   ```
3. Fill in `skills/crafty/kit.local.json` (repos, git host, tracker) and `skills/pokey/targets.local.json` (test logins: the
   only place for passwords); `npm install` in `kitlib/pokey`.
4. `bossy.py setup -Check` lists what is missing and how to fix it. New machine, teammate or org layer: [SETUP.md](SETUP.md).
5. Open Claude Code in the workspace and ask, e.g. "fix task 123" or "test the deployed tasks".

Every script prints its usage with no arguments.

## Stores
| Fact | Kit store |
|---|---|
| rule / standing answer | `kitty` change / `bossy.py decide rules` |
| lesson, fact | `kitbag.py note save` (levels below); a run's scratch: `crafty.py checkpoint -Notes` |
| signal | `bossy.py learn` (logs and artefacts: machine level only) |
| config | layers and locks: SETUP.md "Org layer" |

`kitbag.py settings explain <key>` / `kitbag.py rules` show the winning value; `kitbag.py settings set <key> <value>` or the
dashboard changes one.

## Memory and notes
One store: `kitbag.py note` (no harness auto-memory). One fact per file; the same id at a higher level replaces the lower one.

| Level | Lives in | Reaches |
|---|---|---|
| kit | `notes/` (a save on the live clone waits in `.state/notes/pending/` until /learny folds it) | this public repo |
| org | `<kit>/org/notes/org/` | the private org repo only (`note push`) |
| project | `<kit>/org/notes/project/<project>/` | the private org repo only |
| user | `.state/notes/user/` | this machine only |
| machine | `.state/notes/machine/` | this machine only |

- **Scope:** `--role` (the agents that load it), `--phase`, `--project`, `--repos` / `--paths`, `--when <setting>`; load `start`
  (step 0), `always` (every session), `path` (a Read or Edit of a matching file), `find` (only `note find`).
- **Step 0:** `note inject --role <skill>` (main session: `--event start`); capped at `notes.cap.start` tokens, highest rank
  first; `note why` shows what the cap cut.
- **Save:** `note save "<fact>"`: `--replaces <id>` updates a fact, `--protect` keeps owner words from tidy and expiry; a
  duplicate bumps the old note; an org term at level kit, a secret, or a rule not from the owner is refused.
- **Signals vs notes:** /learny turns repeated `bossy.py learn` signals into a kit fix or a note; `note retire` drops a fixed
  one, and its text saved again flags a regression.

## Folder structure
| Path | Holds |
|---|---|
| `CLAUDE.md`, `AGENTS.md` | rules every session and agent loads (crew agents add `skills/crew/SKILL.md`) |
| `ROUTER.md` | the coordinator's routing table and its own rules |
| `agents/*.md` | one file per crew agent |
| `skills/<skill>/` | a skill: `SKILL.md` and its reference docs |
| `kitlib/` | the scripts: `_kit/` shared library, one folder per skill (`<skill>.py`, `lib/`, `adapters/`), `tests/` |
| `workflows/*.js` | `/buildy`, `/testy`, `/learny` (`tidy.js`: its old name) |
| `settings.json`, `.githooks/` | Claude Code hooks; git hooks |
| `notes/` | kit notes, one fact per file |
| `SETUP.md`, `FEATURES.md` | machine and org setup; every on/off switch by area |
| `.runtime/`, `.state/` | disposable output; durable local state (both git-ignored) |

## Crew and skills
| Agent | Job |
|---|---|
| coordinator | the main session: routes every request, runs the heartbeat |
| briefy | spec and brief before a build |
| devy | builds and fixes code in a worktree, tests it on the local env, opens MRs |
| revy | reviews MRs, docs, plans and kit changes (read-only) |
| checky | tests anything with evidence: deployed tasks, a screen, a smoke after a deploy |
| opsy | runs one deploy end to end, only on a person's word |
| watchy | watches deployed envs, one bug per new issue |
| datay | test data, fixtures, migration data review |
| rechy | research before building or deciding |
| vidy | turns a recording or screenshot into text |
| kitty | the kit itself: fixes, audits, setup, local env |
| steppy | one mechanical workflow step |

Skills: `bossy` (coordinate), `crafty` (build and ship), `crew` (every crew agent's shared rules), `envy` (local env),
`phoney` (phones), `pokey` (test), `reversy` (reverse engineering).

## How it runs
- **Router:** the coordinator matches each request to the first `ROUTER.md` row that fits: big work to `/buildy`, one small
  fix done directly, QA to `/testy`, kit work to `kitty`.
- **Flows:** the dev and test step order comes from settings (`kitbag.py flow --steps dev|test`); deploys start only on a
  person's word (`deploy.trigger`, [FEATURES.md](FEATURES.md)).
- **Events:** the coordinator handles runs, flags, decisions, deploys and failures by `skills/bossy/SKILL.md` "Events".
- **Hooks:** `settings.json` (guard, health, context check, pause) and git hooks (pre-commit lint, pre-push org-term and
  local-file checks): SETUP.md "Wiring".
- **Polling:** the dashboard server sweeps state every `dashboard.collectSec`; while a run is live a session cron runs
  `bossy.py supervise -Brief` every `supervise.heartbeatMinutes`; opt-in OS timer: `bossy.py heartbeat install`. Values:
  `kitbag.py settings explain <key>`.
- **Dashboard:** `http://127.0.0.1:<dashboard.port>/`; without a browser: `bossy.py status -Watch`.

## Contributing
- Change the kit through `kitty`, or by hand in a kit worktree (`crafty.py wt new -Repo <kit> -Branch kit/<name> -Target main`), never in
  the live clone runs execute. Rules, part shapes and lint codes: `skills/kitty/references/kit-admin.md`.
- Before a push: `python -X utf8 kitlib/bossy/kitbag.py lint` = 0, `kitlib/tests/kit_tests.py` (the areas the change touches),
  a `revy` review; Conventional Commits; `main` takes fast-forward pushes only.
- Keep it generic: no org, product, host or person names (pre-push blocks `orgTerms`); org values go to the org layer.
- Update an install with `git pull` when nothing runs. The kit sends no telemetry. License: MIT.
