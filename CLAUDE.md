@AGENTS.md

## Claude Code mechanics
- **Hooks** (`settings.json`): PreToolUse `crafty.ps1 guard` (Bash, PowerShell, file edits) and `bossy.ps1 guard-sendmessage` (SendMessage);
  SessionStart `bossy.ps1 health` (git state, gates, stopped runs, lint, retro / audit nudges) and `bossy.ps1 cleanup -IfDue
  -Quiet` (async).
- **Plugins** (`settings.json` `enabledPlugins`): jdtls-lsp off in workspace sessions (owner 2026-12-01: its index rewrote ~11 GB/week);
  your own sessions: `settings.local.json` `enabledPlugins` wins.
- **Skills** (`skills/*/SKILL.md`): loaded by name through the Skill tool. Launch workflows by path:
  `Workflow({ scriptPath: "<kit>/workflows/<name>.js", args })` (named lookup fails after a `cd`).
- **Heartbeat** (bossy E1): while a run or agent is live, ONE recurring durable cron (CronList; none -> the `CronCreate` call
  health prints: `recurring: true`, `durable: true`, prompt = stderr `HEARTBEAT_PROMPT=` word for word; no one-shot; nothing runs -> CronDelete). After a
  compaction or restart, check first. The prompt holds the reply rule; WATCH lines: bossy E2.
