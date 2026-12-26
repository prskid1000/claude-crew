@AGENTS.md

Hooks and plugins (`settings.json`): SETUP.md "Wiring". Skills, workflows and the heartbeat: ROUTER.md "Coordinator".

## Compact instructions
(generated: `kitlib/bossy/compact.json`, `bossy.py compact sections -Fix`)
A compaction summary must hold:
- Word for word: the task, every message still in force, each 'do not / only / until' line, each decision id with its
  reason, a file or environment another agent holds.
- Current step, next step, what you wait for, jobs and agents still running (id, purpose).
- What failed and why, the guard refusals met and the call that worked instead.
- Exact ids: worktree, branch, commit, MR, task, board id and session, brief path.
- One line per finished item. Leave out file contents, logs and code that can be read again.

**After a compaction:** Not in the summary or the put-back text? Search your own transcript before you guess, redo or ask:
`python -X utf8 <kit>/kitlib/bossy/bossy.py compact find -Text "<word>"`.
