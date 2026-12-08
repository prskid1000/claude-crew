---
id: mode-test-first
kind: rule
load: start
roles: [crafty]
phases: [code]
when: [steps.buildy.tests=test-first|bdd]
source: owner
protect: true
created: 2026-12-08
updated: 2026-12-08
hits: 1
---
Test-first (steps.buildy.tests: test-first | bdd), step 3: write step 4's cases and failing tests first (bdd: from the spec's Given/When/Then), run them red, `cases result <task> <case> FAIL <log>` (kept as red), then code to green, then refactor.
