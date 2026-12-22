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
run_workflow's pipeline stub passes the whole agents array to each stage, so buildy.js cannot run past its Build pipeline in helpers.run_workflow; a test wraps the source with a per-item pipeline (test_helpers_workflow.py test_buildy_step_relaunch_reruns_the_command) until helpers.py maps per item
