---
id: deploy-plan-script-whose-final
kind: lesson
load: cue
roles: [bossy]
cues: [deploy plan]
source: migrated:LESSONS.md
created: 2026-11-18
updated: 2026-12-23
hits: 1
---
a deploy plan or script whose final JSON you need -> run it in the foreground with a timeout, not as a background task (background run lost the JSON 3x; monitor waited on unsettled output, ENOENT on the task file)
