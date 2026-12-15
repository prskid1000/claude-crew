---
id: foreground-bash-no-exit-line
kind: lesson
load: start
roles: [steppy]
source: agent
created: 2026-12-16
updated: 2026-12-16
hits: 1
---
A foreground Bash with no EXIT= line gives no proof of success -> end every launch with echo EXIT=$? unless the script prints its own EXIT= marker.
**Why:** 9 steps re-ran or guessed after output had no exit code [g-f1bff84b]
