---
id: test-fails-untouched-file-run
kind: lesson
load: start
roles: [devy]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
A test fails in an untouched file -> run the same test on the target branch first, then call it unrelated or blocking
**Why:** specs already red on the target branch were blamed on the change
