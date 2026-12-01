# Flows: tasks and status roles
Reference behind the [README](../../README.md).

## Flows
- `/buildy`: devy codes and tests on the local env in a loop, revy reviews, the workflow merges; only a person's `deploy <env>`
  ships it (`deploy.trigger`).
- `/testy`: checky lead / test / verify per testing doc; the result rule closes the task, fails it back to dev or files one
  [Bug].
- Every task the kit builds: rendered from a spec (`skills/crafty/crafty.ps1` "task spec": description, Items and Decisions
  checklists, its line on the parent's Items; `tracker create` refuses free text but a QA / watch defect keyed `qa-` / `watch-`,
  `tracker describe` one that drops a section), the process.docs links before promoted; the rollup closes a parent once every
  subtask is closed (one comment).

## Status roles
- **Status roles**: tasks move through fixed roles, never board names: open -> inProgress -> review -> promoted (all MRs merged)
  -> inTest (deployed) -> closed; review -> failedReview (a person or revy rejects) or inProgress (review changes);
  failedReview, failedTesting -> inProgress; inTest (or promoted: undeployed) -> failedTesting; any role -> inProgress on a new
  code round (`tracker status -Back '<why>'`). Forward skips pass; other moves, a sibling agent's write while the task's round
  owner is live, repeats and stale QA results (MRs merged after the run started) are refused; a parent = its least complete open
  child. Per scope (ClickUp list, Jira project, Linear team, repo) the adapter verb `statuses` reads the live names (cached a
  day, again on an unknown name) and maps them to roles by name and type; `tracker.statusMap.<scope>.<role>` overrides,
  `tracker.statuses` holds the default names. A role the scope lacks: that step is skipped; a live name of no role: supervise
  WATCH. Check: `crafty.ps1 tracker roles <scope>`. The local env: one shared instance per env, branches as layers. WIP commits
  after every dev-flow step: a fresh agent loses nothing after a crash. The kit learns from every run (`/tidy`) and fixes itself
  in a kit worktree.
