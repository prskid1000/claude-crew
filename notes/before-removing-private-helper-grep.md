---
id: before-removing-private-helper-grep
kind: lesson
load: cue
roles: [kitty]
cues: [flow --impact]
source: agent
created: 2026-12-22
updated: 2026-12-23
hits: 1
---
Before removing a private helper, grep the whole kitlib and tests tree for module._name (incl. quoted setattr forms), not only sibling files -> run flow --impact areas.
**Why:** KA8-50 and KA8-52 each failed a test after review prep
