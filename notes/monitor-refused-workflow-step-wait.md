---
id: monitor-refused-workflow-step-wait
kind: lesson
load: cue
roles: [checky]
cues: [until |sleep]
source: agent
created: 2026-12-22
updated: 2026-12-23
hits: 1
---
Monitor is refused as a workflow step -> wait with one bounded until-loop (<= 90 s) and Read only new output lines, rerun on early return
**Why:** 13x [g-7e73b42f]: Monitor refusal cost a retry per close step
