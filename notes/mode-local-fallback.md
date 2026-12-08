---
id: mode-local-fallback
kind: rule
load: start
roles: [crafty]
phases: [local, ship]
when: [repos[].localTest=optional|none]
source: owner
protect: true
created: 2026-12-09
updated: 2026-12-09
hits: 1
---
No localEnv and `repos[].localTest` `optional` / `none`: `localFallback` (`ci`: green MR pipeline; `unit`: `check -Step test`), `checkpoint -Step loop -Evidence "fallback <ci|unit> PASS"`, report `localTest` NONE + `fallback`; merges on review + green CI.
