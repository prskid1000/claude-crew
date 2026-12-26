---
id: screen-spec-use-component-real
kind: lesson
load: path
roles: [devy]
paths: [**/*.spec.ts]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
A screen spec -> use the component's real form, never a factory-built copy (a missing control passes CI)
**Why:** a broken setValue passed CI for 9 days (g-83b84168)
