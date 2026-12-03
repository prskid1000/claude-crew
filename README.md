<p align="center"><img src="assets/claude-crew.svg" alt="claude-crew" width="330"></p>
<p align="center"><b>A crew of AI agents that builds, tests, ships and watches your code, with one coordinator in charge.</b></p>
<p align="center"><img src="assets/badges.svg"
  alt="license MIT · agents: Claude Code · scripts: PowerShell 7, Python 3 · telemetry: none"></p>

# claude-crew

claude-crew is a kit for Claude Code. You talk to one main session, the coordinator. It splits your request and hands each
part to a crew member: one writes the code, one reviews it, one tests it, one deploys it when a person says so. It works with
any stack, repo layout, database tool, test env, deploy method and task tracker. Out of the box it assumes none of them (no
tenants, no web + API + app trio, no testing docs either): each is a built-in or an adapter you switch on in settings.
Your team's details live in private settings files, never in this repo.

**Who it is for:** developers and teams on Claude Code who want agents to carry a task all the way to tested, merged code,
while a person stays in charge of deploys.

<p align="center"><img src="assets/dashboard-dark.png"
  alt="The live dashboard: runs, agents, flags and machine load (sample data)" width="900"></p>

## Quick start
1. Install git, PowerShell 7, Python 3.8+, Node 18+, Claude Code and `glab` or `gh`. Optional: your tracker's CLI, `gws`,
   the Android SDK.
2. Clone the kit as the `.claude` folder of your workspace, then run setup. It adds git hooks, folders and empty local
   config files.
   ```powershell
   git clone https://github.com/prskid1000/claude-crew <workspace>/.claude
   pwsh -File <workspace>/.claude/skills/bossy/bossy.ps1 setup -WriteLocal
   ```
3. Fill in `skills/crafty/kit.local.json` (repos, git host, tracker) and `skills/pokey/targets.local.json` (test logins: the
   only place for passwords). Phones: `swarm.config.json`.
4. Run `npm install` in `skills/pokey`.
5. Run `bossy.ps1 setup -Check`: it lists what is missing and how to fix it. A new machine or teammate: [SETUP.md](SETUP.md).
6. Open Claude Code in the workspace and ask, for example "fix task 123" or "test the deployed tasks".

**What you will see:** the coordinator says who takes the request and starts it. A heartbeat checks the work every few
minutes and rewrites the dashboard, `.runtime/logs/supervise-report.html`. It shows what runs, flags that need you (ACT)
and things to keep an eye on (WATCH). Every kit script prints its usage when run with no arguments. Update the kit with
`git pull` when nothing runs.

## How work flows
**Dev flow** (every code change):
1. You ask for a change. Big work goes to `/buildy`; one small fix is done directly.
2. A developer agent writes the code in its own git worktree.
3. It writes down what to test, then tests on your local env until it passes. A bug is reproduced before it is fixed.
4. A reviewer agent reviews the merge request; the developer fixes the blocking findings, the rest become follow-ups.
5. Review, CI and local tests pass: the change is merged and the task is "promoted".
6. A person says `deploy <env>`. Only then the deploy agent ships it, checks it and moves the task to "in test".
7. Testers close the task, or it fails testing and goes back to step 2.

**Test flow** (deployed tasks, when you ask):
1. You ask to test tasks on a test env: `/testy`.
2. A lead tester reads each task's testing doc and plans the checks.
3. Testers run each check on the web, the API or a phone, with screenshots and logs as proof.
4. A verifier re-tests every failure.
5. All pass: the task is closed. A check fails: it goes back to dev. A new defect: one bug task under the original one.

After each run, `/tidy` looks back at what went wrong and the kit fixes it. More: [flows](docs/reference/flows.md).

## The crew
- **coordinator**: the main session. Routes every request (`ROUTER.md`) and watches the runs.
- **briefy**: writes the spec and the plan before a build.
- **devy**: builds and fixes code in any stack, tests it locally, opens merge requests.
- **revy**: reviews code, docs, plans and kit changes. Never edits.
- **checky**: tests anything and keeps proof: deployed tasks, one screen, a smoke test after a deploy.
- **opsy**: runs a deploy from start to end, only on a person's word.
- **watchy**: watches deployed envs for new errors and files one bug per real issue.
- **datay**: cleans and fixes test data, reviews database migrations.
- **rechy**: researches a question before anyone builds or decides.
- **vidy**: turns a screen recording or screenshot into text and finds where it failed.
- **kitty**: looks after the kit: fixes, audits, setup, the local env.
- **steppy**: runs one plain step of a workflow.

Their skills: `bossy` (coordinate), `crafty` (build), `envy` (local env), `phoney` (phones), `pokey` (test), `reversy`
(reverse engineering). Roles, tools and characters: `skills/crafty/kit.example.json` `_manifest`. Board and disagreements:
[AGENTS.md](AGENTS.md) "Crew".

## Everyday commands
| You want to | Say or run |
|---|---|
| Build or fix tasks | ask in chat, or `/buildy` |
| Test deployed tasks | `/testy` |
| Deploy merged work | say `deploy <env>` |
| Look back at the last run | `/tidy` |
| See what runs now | the dashboard, or `bossy.ps1 status -Watch` |
| Stop safely before a power off | `bossy.ps1 pause -All`, then `bossy.ps1 pause -Status` |
| Go on after a pause or a crash | `bossy.ps1 resume -All` |
| Check this machine's setup | `bossy.ps1 setup -Check` |
| Change settings | the dashboard's Settings section (click a value), or `kitbag.py settings set <key> <value>` |
| Clean up old files and branches | `bossy.ps1 cleanup -DryRun`, then without `-DryRun` |
| See the whole kit as a map | `kitbag.py flow --html [out.html]` (default `.runtime/cache/kit-flow.html`) |

Scripts live in `skills/<skill>/`. Run `.ps1` files with `pwsh -File` and `.py` files with `python -X utf8`.

## Settings
Settings come in layers; a later layer wins:
1. **Kit defaults**: `skills/crafty/kit.example.json`.
2. **Org**: your team's private repo at `<kit>/org` (`kit.org.json`, rules, roles). It never goes into this kit. The org can
   lock a key so later layers keep its value.
3. **Personal**: `kit.personal.local.json`, `rules/*.local.md`, `ROLES.local.md`.
4. **Machine**: `skills/crafty/kit.local.json`. Paths only your org uses stay out of git (`localOnly`).

Which layer won: `kitbag.py settings explain <key>`; for rules: `kitbag.py rules`.
Org layer setup: [SETUP.md](SETUP.md#org-layer).

**Change a key:** in the dashboard's Settings section, click a value: a control for its type opens; Save writes a signed
edits file to `<kit>/.runtime/settings-inbox` (Edge / Chrome ask for that folder once; other browsers download it) and the
next `supervise -AutoFix` sweep applies it to the key's layer. Chips filter by layer, audience, kind, class and state. From a
shell: `kitbag.py settings set <key> <value> [--layer personal|machine|org]`. Every key and its default:
[configuration](docs/reference/configuration.md).

## Safety in short
- Deploys start only when a person says so.
- A guard checks every command an agent runs, fixes what it can and blocks the rest (force pushes, skipped hooks, secrets).
- Passwords live only in git-ignored local files; a pre-push check blocks org names and local files.
- Builds wait in one memory queue, so the machine does not run out of RAM.
- The kit sends no telemetry.

## Where to go next
| Topic | Read |
|---|---|
| Task specs and status roles | [flows](docs/reference/flows.md) |
| Agent budgets, models and handoff | [budget](docs/reference/budget.md) |
| Adding, tiering and removing tests | [test policy](docs/reference/test-policy.md) |
| Who holds env services, phones, GPU, builds | [leases](docs/reference/leases.md) |
| Worktree pools and local env lanes | [worktrees](docs/reference/worktrees.md) |
| Pause, crash and resume | [pause and resume](docs/reference/budget.md#pause-and-resume) |
| Heartbeat and dashboard | [dashboard](docs/reference/dashboard.md) |
| Every setting | [configuration](docs/reference/configuration.md) |
| Trackers, git hosts and other adapters | [adapters](docs/reference/adapters.md) |
| Files, logs, cleanup and the guard | [safety](docs/reference/safety.md) |
| Changing the kit, rule examples | [extending](docs/reference/extending.md) |
| Machine setup and the org layer | [SETUP.md](SETUP.md) |
| Rules every agent follows | [AGENTS.md](AGENTS.md) |
