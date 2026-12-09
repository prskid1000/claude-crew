---
id: long-build-test-run-starts
kind: lesson
load: start
roles: [crafty]
phases: [code]
source: migrated:LESSONS.md
created: 2026-12-04
updated: 2026-12-09
hits: 1
---
a long build or test run starts in the foreground with timeout > 120 s -> start it with run_in_background, then wait in <=90 s until-loops on its output (guard fgTimeoutMaxSec refused it 300+ times, each a wasted round trip)
