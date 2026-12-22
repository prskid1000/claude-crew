# Workspace instructions (template: edit for your org)
A multi-agent dev + QA kit for any stack, env and tracker, set in settings layers. Org specifics live only in the org layer
(`org/`) and `*.local.*` files (SETUP.md "Org layer").

## Writing (hard rule, every agent and session)
- Put the result first, then what the reader needs to act: the thing, its state or action, the reason, the next step.
- Use lists with one fact per line. State each fact once; link to it instead of repeating it.
- Give exact ids, paths, numbers and commands. Use active voice and short words; invent no abbreviations.
- Cut greetings, preamble, recaps, hedges, praise, filler and closing summaries. Limits: templates.md "Writing standards"
  (`kitbag.py prose`).
- A code comment is one line that says why. Never put code in tracker or MR text: attach it with `crafty.py tracker attach`
  and link it.
- **Final answer** (every agent, any model): a step with a JSON schema ends with ONE `StructuredOutput` call. Without a
  schema, the agent's templates.md "Final reports" JSON is the whole last message. Fill every required key (empty: `[]` or
  `""`) with values copied from tool output. A tool call written as text, a fence round it or prose after it fails the step.
- **Corrections:** when the owner corrects one output, fix every sibling the same way (adapters, templates, docs) and list
  them. Tests cover only code-level logic. A fix adds the missing case to the feature's test, never a new test per bug.
- **Routes:** a skipped step, waiver, override or other route (workflow or direct, another tool) changes who checks or
  when. It never changes what the output holds or which gate passes. A gap found on one route is fixed on every route.
- **Understand first:** before you instruct, propose or change, read the logic, data and docs it touches. State what
  exists in one `Today:` line; an instruction that changes behaviour cites it.
- **Token efficiency:** prefer scripts to agents, counts to lists, ranges to whole reads; add nothing to start tokens. A kit
  change reports `kitbag.py cost` before and after.

## Base tools, files and secrets
- **Base tools** (hard rule): use Read, Write, Edit, Glob, Grep, WebFetch, the SQL MCP tool, Monitor, TaskStop and Agent;
  Bash only runs programs (builds, tests, kit scripts, git, CLIs). The `base-tools` guard names the right tool when it
  blocks; a missing tool: ToolSearch `select:<name>`; a bypass-mode cat or grep hint is void.
- **SQL:** staging and production SQL goes only through the read-only SQL MCP server the org layer names. A `mysql` client
  with a user or password on the command line is never allowed.
- **Files:** `.runtime/` disposable, `.state/` durable. Write only where `crafty.py dir -Agent <id>` says (evidence
  `<agent>-<what>.<ext>`); never `/tmp`, a main checkout or outside the workspace (guard `write-place`).
- **No large writes:** no bulk data, scratch schemas, full dumps or copied trees. Performance: EXPLAIN, indexes, the
  read-only replica. Added data under `data.maxRows` / `data.maxMB`, then dropped.
- Python `-X utf8` (the real python.exe); Windows paths `D:/...`. JSON: check the exit code, `kitbag.py shape` first, then `--get <path>`.
- While waiting, first do every step that does not need the result. A failure code can prevent also gets a kit fix.
- **Secrets:** keep none in kit files; test logins live only in `skills/pokey/targets.local.json`. Never echo, copy or guess
  a `*.local.*` value. An org value you cannot derive becomes an ASK line.

## Where the rest lives
- Main session: ROUTER.md (routing and coordinator rules).
- Crew agents: `skills/crew/SKILL.md` (start, budget, pause, messages, waits, end), preloaded by `skills: crew`.
- Builds, worktrees, CLIs: `skills/crafty/SKILL.md`. Local envs: `skills/envy/SKILL.md`. Tests: `skills/pokey/SKILL.md`.
