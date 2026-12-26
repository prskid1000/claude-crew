---
id: new-reject-gate-rule-gate
kind: lesson
load: start
roles: [devy]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
A new reject or gate rule -> gate the write (entity listener) and list every write route (create, activate, PATCH quick-edit) before review; do not gate read by read
**Why:** 6 review rounds of read gates; a PATCH route missed an activate-only rule
