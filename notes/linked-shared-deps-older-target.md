---
id: linked-shared-deps-older-target
kind: lesson
load: cue
roles: [crafty]
phases: [code]
cues: [crafty\.py check\b|\b(yarn|npm|mvn)]
short: Typecheck, build or unit tests fail on linked shared deps older than the target: keep the earlier local result, no reinstall, CI decides.
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 7
---
Linked shared deps older than the target fail typecheck, build or unit tests -> keep the earlier local result, no reinstall, CI decides (a reinstall breaks every linked worktree).
