---
id: masking-source-config-before-showing
kind: lesson
load: cue
roles: [devy]
cues: [(?i)redact|\.env\b]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
Masking source or config before showing it -> in files known to hold logins hide every string literal, not only key=value pairs
**Why:** a login passed as a plain argument was shown (g-7a41b2a8)
