@AGENTS.md

## Claude Code mechanics
- **Hooks, plugins** (`settings.json`): SETUP.md "Wiring".
- **Skills** (`skills/*/SKILL.md`): loaded by name through the Skill tool. Launch workflows by path:
  `Workflow({ scriptPath: "<kit>/workflows/<name>.js", args })` (named lookup fails after a `cd`).
- **Heartbeat** (bossy E1): while a run or agent is live, ONE recurring durable cron (CronList; none -> the `CronCreate` call
  health prints: `recurring: true`, `durable: true`, prompt = stderr `HEARTBEAT_PROMPT=` word for word; no one-shot; nothing runs -> CronDelete; `heartbeat held by live session <name>` -> none here). After a
  compaction or restart, check first. The prompt holds the reply rule; WATCH lines: bossy E2.
