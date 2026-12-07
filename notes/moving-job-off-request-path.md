---
id: moving-job-off-request-path
kind: lesson
load: start
roles: [crafty]
phases: [code]
source: migrated:LESSONS.md
created: 2026-11-24
updated: 2026-11-24
hits: 4
---
Moving a job off the request path -> grep its other callers, build the new data before deleting the old (swap in one locked step), scope retries; readiness = the health endpoint answering (data went missing between the steps).
