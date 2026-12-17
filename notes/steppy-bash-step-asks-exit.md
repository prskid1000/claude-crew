---
id: steppy-bash-step-asks-exit
kind: lesson
load: start
roles: [steppy]
source: agent
created: 2026-12-17
updated: 2026-12-17
hits: 1
---
steppy Bash step asks the EXIT=$? suffix -> append it on the first call; a backgrounded command: read its output file until EXIT= shows
**Why:** 21 steps ran without an exit marker, exit code unconfirmed
