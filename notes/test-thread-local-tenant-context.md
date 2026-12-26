---
id: test-thread-local-tenant-context
kind: lesson
load: start
roles: [devy]
source: agent
created: 2026-12-26
updated: 2026-12-26
hits: 1
---
A test on thread-local tenant context fails only in multi-class runs -> clear the context (TenantContext.clear()) in arrange
**Why:** an earlier test left its tenant on the thread (g-413bbf3f, g-ed7d61ef)
