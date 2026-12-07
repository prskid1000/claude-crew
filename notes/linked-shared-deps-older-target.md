---
id: linked-shared-deps-older-target
kind: lesson
load: start
roles: [crafty]
phases: [code, local]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-01
hits: 7
---
Linked shared deps older than the target fail typecheck, build or unit tests -> keep the earlier local result, no reinstall, CI decides (a reinstall breaks every linked worktree).
