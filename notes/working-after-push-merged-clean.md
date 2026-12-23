---
id: working-after-push-merged-clean
kind: lesson
load: cue
roles: [kitty]
cues: [bossy\.py land |wt remove]
short: After a push, in a merged clean worktree: absolute paths into it in every later command, never cd first (a swept tree sends the command to the live clone).
source: migrated:LESSONS.md
created: 2026-11-19
updated: 2026-12-23
hits: 2
---
Working after a push in a merged clean worktree -> run every later command with absolute paths into it, never cd then a command that falls back to the live clone (cleanup swept the worktree: hard failure).
