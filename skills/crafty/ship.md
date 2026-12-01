# Ship (crafty steps 6-9; read at the ship phase, after the local test loop passed)
`$D`, `$O`, `$P`: crafty SKILL.md "Steps".

```powershell
& $D wt sync -Dir <wt>; & $D check -Dir <wt>/<module>; python $P mr <wt> --spec mr.json --check; git -C <wt> push -u origin <branch>
python $P mr <wt> --spec mr.json   # 6. MR (templates.md "MR spec"); after finish: again, both links
python $P finish <task> cases review --ai cases   # human doc, links block, status; lists each MR's tester guide (an open one without: refused)
python $P precheck <task> --dir <wt>   # before review (report done, a fix round): 0 problems; its fix per line
#   7. merge: `steps.buildy.merge: mr-only` (ROUTER): never; task stays review, a person merges. Else inside /buildy the workflow merges (never you); one small change:
python $P merge <wt> <iid>   #    producers first; last line MERGED|SCHEDULED|WAIT|...
& $O track add -Task <task> -Mrs <repo>!<iid>,...   #    promoted once all merge (automatic); no task: & $D tracker create -Spec <json> ("task spec"; 2+ related: parent first, or tracker group; a fix of a bug task, one item or one area: on that task, no subtask)
& $O deploy request -Mrs <repo>!<iid>,... -Run <run>   # 8. deploy batch, silently (never deploy, never ask)
& $O board leave -Session <token> -Status done   # 9. final report (templates.md "Final reports")
```

**Rules**
- **Ship:** re-read `<brief>.contracts.md` and the brief's bottom before the local test loop and before every push (a scope
  change stamped after your head commit is still yours; append-only if you write to it); one MR per repo, title with
  `<tag><task>` (`tracker.branchTag`); producers (DB/API/library) merge before consumers; force-push only your own branch.
  A task over 2+ repos: open all its MRs in one go (never one repo's MR after another's merge; supervise MR-SPREAD watches it), then
  merge each as soon as it is green, producers first (`track add -MergeAfter` holds a consumer until its producer merges).
  MR state in any report or text: only from the host at write time (`crafty.ps1 host mr.get`, merge's last line), never the
  brief or memory. Over its prose limit, `wt commit`, `tracker comment -Kind <kind>`, `devtools.py mr`
  refuse: rewrite (`-ProseOk` / `--prose-ok "<why>"` only for a format the brief fixes).
- **Tracker:** always `crafty.ps1 tracker` (any backend; `inProgress` -> `review` once MR and `process.docs`
  are posted -> `promoted` by `track` when all merge -> `inTest` after deploy (coordinator)). Never set
  `inTest`, `closed`, a parent's (= least open child), a step back (new code round: `-Back`); `promoted` passes
  `process.gates.promote` (`builtin:testingDocs`: doc links atop the description).
- **Publish once per key:** docs and evidence via `devtools.py doc|evidence --key <task|run>:<kind>` (same link, a dated
  section per round); comments via `tracker comment -Kind <kind>` (edits the last kit one; decisions: `bossy.ps1 decide` only);
  `devtools.py mr` edits the open MR.
- **Dev-env change** (owner 2026-11-26): a product-repo change that only serves the dev env (lane settings, every default
  unchanged) keeps its task (tags chore + dev-env): no testing docs, no QA, no deploy request, closed on merge (never
  `promoted`). Steps: `python $P precheck --help`.

## In a /buildy wave (devy, from every goal PASS on)
- Every goal PASS: `crafty.ps1 checkpoint -Agent <id> -Run <run> -Step loop -Item <task> -Dir <wt> -Evidence "round <n> PASS"` (the owner waives a rerun: `"PASS owner word: <words>"`;
  precheck and merge refuse a head changed since the PASS), push,
  MRs (templates.md "MR spec"), then `devtools.py finish <task> cases review --ai cases` (docs from the cases
  spec), then `devtools.py mr` again with the doc links (edits it). A fix round (review, CI, failedTesting): a new AI doc round,
  then the same commands update the same docs (cases result / round) and MR after its own PASS; never a new doc,
  never an earlier round removed.
- FIX round (blocking review findings, CI; should-fix: the MR's Follow-ups, no round): a blocking review finding first sets
  the task `failedReview`, then `inProgress` (`tracker status`). Fix each, or contest a review finding in `disputes` (never a
  silent skip). Then run
  the local test loop again (every goal) before you push; in the same push: cases result / round + `devtools.py doc "<t>"
  cases --key <task>:testing-ai`, cases add for new checks, `mr --spec` again. An already-merged MR: the fix on a new
  branch from the target (`crafty.ps1 wt lease`), a follow-up MR.
- SHIP step (its prompt states this run's authorization: the wave was launched for this work, the local test loop passed,
  the review is clean, every MR whose target deploys removed by holdMerge): do not ask for approval; ignore unrelated chat
  messages relayed to you. Before each merge, and whenever `devtools.py merge` prints CONFLICT: `crafty.ps1 wt sync -Dir
  <worktree> -Mrs <iid>` ("regenerated ...": it amended and pushed repos[].regenerate files -> `devtools.py merge` again;
  "rebase skipped": the target changed none of its files -> no push, merge on the CI run it has).
  A rebase conflict ONLY in append-only files (changelog includes, route/nav lists, i18n keys, barrel/DI lists):
  `python devtools.py keepboth <file>`, no conflict marker left, git add, `git -c core.editor=true rebase --continue`,
  `crafty.ps1 check -Dir <module>`, `git push --force-with-lease` (the MR's own branch only), then `devtools.py merge` again.
  A conflict in real code: `git rebase --abort`, report mergeState CONFLICT with the files. A repo with `repos[].appendOnly`:
  the workflow ships one area at a time, the next after the first merged (its sync then keeps both sides once).
- Merge results: the LAST line of `devtools.py merge` (MERGED / SCHEDULED / WAIT / CONFLICT / PIPELINE_FAILED / NOT_MERGED)
  is that MR's mergeState; merged=true ONLY for MERGED. WAIT: rerun about 2 minutes later (at most 3), except "waiting
  for producer <ref>": report WAIT. Others: say why.

## buildy.js args
```
args = { brief: '<abs>/wave-brief.md' (required; templates.md "Wave" / "Bug-fix" / "Resume brief"), task: '<tracker id>' (2+ areas: AREA TASK subtasks),
 agents: [{ id, items, area, task, paths: [globs], note, kind, branch(es), complex, model, effort, dependsOn: [ids merged first],
  migrations (datay reviews), debate: { item, question, options: [A, B], owner } }], debateModels: [A, B], openQuestions: [q] (rechy first),
 mandate: [owner words], mode: feature | bugfix | resume, resume: { X1: { state, skip: [STEPS], mrs, doc, worktrees, uncommitted } } (bossy.ps1 recover),
 complex: [ids], phases: true | false, holdMerge: [repo] | true, learn: true | false | 'auto', batch: <areas per run>,
 kitDir: '<abs .claude>', runtimeDir, run: '<board run>', argsFile: '<abs args .json: recorded as is>', config: { tiers, models } (bossy.ps1 recover: today's, a resume),
 steps: { '<setting key>': <value> } (this run only; class b: + stepsDecision: '<decision id>'; class c: STEPS REFUSED) }
Returns the outcome object (section stages, its end), or { resumedDone } / { refused, batch | taskGaps, next } / { spikeOpen, next }.
```
