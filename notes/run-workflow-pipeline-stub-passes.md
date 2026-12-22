---
id: run-workflow-pipeline-stub-passes
kind: lesson
load: start
roles: [kitty]
source: agent
created: 2026-12-22
updated: 2026-12-22
hits: 1
---
run_workflow's pipeline stub passes the whole agents array to each stage, so buildy.js stalls past its Build pipeline: wrap the source with a per-item pipeline in the test (test_helpers_workflow.py test_buildy_step_relaunch_reruns_the_command) until helpers.py maps per item.
**Why:** buildy.js stalled in helpers.run_workflow on the step-relaunch test (commit 6655f484a)
