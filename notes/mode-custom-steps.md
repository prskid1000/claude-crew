---
id: mode-custom-steps
kind: rule
load: start
roles: [crafty]
when: [steps.custom=*]
source: owner
protect: true
created: 2026-12-08
updated: 2026-12-08
hits: 1
---
Custom steps (steps.custom set): at each phase boundary run `crafty.py phase run -Phase <code|local|review> -When <pre|post> -Dir <wt> -Task <task>`.
