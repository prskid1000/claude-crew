---
id: kit-tests-default-pick-fails
kind: lesson
load: cue
roles: [kitty]
cues: [kit_tests\.py]
short: A kit-tests FAIL on a loaded machine: `kit_tests.py --failed` before calling it a regression.
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-23
hits: 3
---
A kit-tests FAIL while the machine is loaded (kitbag slots, pokey-visual ui-checks, a local-env test that creates and drops tenants) -> `kit_tests.py --failed` before calling it a regression (3 false FAILs, all green alone).
