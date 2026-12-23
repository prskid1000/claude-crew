---
id: reviewing-mr-main-checkout-read
kind: lesson
load: cue
roles: [revy]
cues: [!git (checkout|switch|reset|pull)]
short: Reviewing in a main checkout: the diff by `crafty.py diff -Repo <checkout> -Base origin/<target> -Head <sha>`, a file by `git show <sha>:<path>`; never git checkout, switch, reset or pull there.
source: migrated:LESSONS.md
created: 2026-11-13
updated: 2026-12-23
hits: 2
---
Reviewing an MR in a main checkout -> the diff by `crafty.py diff -Repo <checkout> -Base origin/<target> -Head <sha>`, a file by `git show <sha>:<path>`; never git checkout, switch, reset or pull there (a main checkout may sit on a detached head others use).
