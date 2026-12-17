---
id: foreground-bash-no-exit-line
kind: lesson
load: start
roles: [steppy]
source: agent
created: 2026-12-16
updated: 2026-12-17
hits: 2
---
A foreground Bash with no EXIT= line gives no proof of success -> end every launch with echo EXIT=$? unless the script prints its own EXIT= marker; a backgrounded command: read its output file until EXIT= shows.
**Why:** 9 steps re-ran or guessed after output had no exit code +21 steps 2026-12-17 [g-f1bff84b]
