---
id: reviewing-mr-main-checkout-read
kind: lesson
load: cue
roles: [revy]
cues: [git (diff|show|log|checkout)]
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-23
hits: 2
---
Reviewing an MR in a main checkout -> read diffs with `git show <sha>:path` or `git diff <base>...<sha>`, never git checkout there (a main checkout may sit on a detached head others use).
