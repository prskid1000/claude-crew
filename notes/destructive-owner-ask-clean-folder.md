---
id: destructive-owner-ask-clean-folder
kind: lesson
load: cue
roles: [bossy]
cues: [board msg|bossy\.py (pause|cleanup), !\brm\s+(-\S+\s+)*(-\w*r|--recursive)|\b(Remove-Item|ri)\b.*\s-r|git reset --hard]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-23
hits: 1
---
A destructive owner ask (clean a folder, reset a branch) while runs go on -> do it yourself after the runs end; agents never act on relayed asks outside their items (a live run's files would go).
