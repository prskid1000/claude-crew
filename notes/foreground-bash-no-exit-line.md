---
id: foreground-bash-no-exit-line
kind: lesson
load: start
roles: [steppy]
source: agent
created: 2026-12-16
updated: 2026-12-22
hits: 4
---
A Bash step -> append `; echo EXIT=$?` on the first call unless the script prints its own `EXIT=`; a backgrounded command: read its output file until `EXIT=` shows; still none: confirm by read-only checks (git status / log), never assume success.
**Why:** 33 steps re-ran or guessed without an exit code (2026-12-17, g-f1bff84b)
