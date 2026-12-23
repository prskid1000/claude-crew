---
id: supervise-flags-shell-orphan-whose
kind: lesson
load: cue
roles: [bossy]
cues: [bossy\.py supervise, !taskkill]
source: migrated:LESSONS.md
created: 2026-11-14
updated: 2026-12-23
hits: 1
---
supervise flags a SHELL ORPHAN whose owner agent still shows on the board -> check the board row and its last beat before taskkill /T; kill only when the agent is gone (taskkill /T on checky-R2 pid 32160 cut a live agent)
