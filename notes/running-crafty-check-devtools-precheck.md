---
id: running-crafty-check-devtools-precheck
kind: lesson
load: start
roles: [buildy]
source: migrated:LESSONS.md
created: 2026-12-02
updated: 2026-12-02
hits: 1
---
running crafty check or devtools precheck -> run unpiped in background with Monitor, read the output file; never pipe to tail and never a foreground timeout over 120 s (signup-api lost 25+ min to empty piped output; 7 guard denies on 600 s timeouts)
