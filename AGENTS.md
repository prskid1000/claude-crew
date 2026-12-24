# Workspace instructions (template: edit for your org)
A multi-agent dev + QA kit for any stack. Org specifics live only in `org/` and `*.local.*` files (SETUP.md "Org layer").
Main session: ROUTER.md. Crew agents: the preloaded `crew` skill.

## Writing (every agent and session)
- Result first, then what the reader needs to act: state, reason, next step. Lists, one fact per line, each fact once; exact
  ids, paths, numbers, commands. No preamble, recap, hedge, filler or invented abbreviation. Limits: templates.md "Writing
  standards".
- **Final answer:** a step with a JSON schema ends with ONE `StructuredOutput` call; else the agent's templates.md "Final
  reports" JSON is the whole last message. Fill every required key (empty: `[]` or `""`) from tool output. A tool call
  written as text, a fence round it or prose after it fails the step.
- **Routes:** a skipped step, waiver, override or other route changes who checks or when, never what the output holds or
  which gate passes. A gap on one route is fixed on every route.
- Prefer scripts to agents, counts to lists, ranges to whole reads.

## Tools, files and secrets
- **Base tools:** prefer Read, Glob and Grep; in Bash a plain call of reads, greps, finds and git reads runs too, with a
  hint (long output may be cut); with a variable, a loop, `> file` or another program beside the read it is refused. Hard rule: Write, Edit,
  WebFetch, the SQL MCP tool, Monitor, TaskStop and Agent do their own job, never the shell; the guard names the right tool
  when it blocks. A missing tool: ToolSearch `select:<name>`.
- **SQL:** staging and production only through the read-only SQL MCP server; never a `mysql` client with a user or password
  on the command line.
- **Files:** write only where `crafty.py dir -Agent <id>` says; never `/tmp`, a main checkout or outside the workspace. No
  bulk data, scratch schemas, full dumps or copied trees; added data under `data.maxRows` / `data.maxMB`, then dropped.
- Python `-X utf8`; Windows paths `D:/...`.
- **Secrets:** none in kit files; test logins only in `skills/pokey/targets.local.json`. Secret values (.env, keys,
  logins): seen by the coordinator and kitty only; others: `crafty.py env show | set | drop`, logins by script. Never echo, copy or
  guess one: an ASK line.
