---
id: local-env-test-creates-drops
kind: lesson
load: start
roles: [kitty]
source: migrated:LESSONS.md
created: 2026-12-01
updated: 2026-12-01
hits: 2
---
A local-env test that creates and drops tenants fails once in a parallel kit-tests run -> rerun that area alone before calling it a regression (areas share the machine).
