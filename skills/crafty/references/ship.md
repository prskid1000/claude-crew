# Ship (crafty steps 6-9, after the local loop passed; `$D`, `$O`, `$P`: crafty SKILL.md "Steps")

```bash
git -C <wt> diff origin/<target>...HEAD   # read your whole diff end to end first; push only a clean one (revy reviews after)
python -X utf8 $D wt sync -Dir <wt>; python -X utf8 $D check -Dir <wt>/<module>; python -X utf8 $P mr <wt> --spec mr.json --check; python -X utf8 $D wt push -Dir <wt>   # BEHIND n: wt sync first
python -X utf8 $P mr <wt> --spec mr.json   # 6. MR (doc schema mr-body); after finish: again
python -X utf8 $P finish <task> cases review --ai cases   # human doc, links block, status
python -X utf8 $P precheck <task> --dir <wt>   # before review (report done, a fix round): 0 problems (SECRET, LINT: finish refuses them too)
#   7. merge (`steps.dev.merge: mr-only`: never, a person merges; /buildy: the workflow, never you); one small change:
python -X utf8 $P merge <wt> <iid>   #    producers first; last line MERGED|SCHEDULED|WAIT|...
python -X utf8 $O track add -Task <task> -Mrs <repo>!<iid>,...   #    promoted once all merge; no task: python -X utf8 $D tracker create -Spec <json> (2+ related: parent first)
python -X utf8 $O deploy request -Mrs <repo>!<iid>,... -Run <run>   # 8. deploy batch, silently (never deploy, never ask)
python -X utf8 $O board leave -Session <token> -Status done   # 9. final report (templates.md "Final reports")
```

**Rules**
- **Checks:** product-worktree edits get `lint_changed.py`; each commit `commit.env` + `commit.precommitStrict` (lane commits: no repo hook), `wt commit`
  `precheck --staged`; precheck / finish refuse SECRET, ID-COMMENT, LINT + typecheck (`repos[].ownChecks`: the repo's tools
  instead). Product CI and lint configs change only through the repo owners' MRs.
- **Ship:** contracts: a scope change stamped after your head commit is still yours; append-only when you write to it. One
  MR per repo, title `<tag><task>` (`tracker.branchTag`); force-push only your own branch. Task over 2+ repos: open all
  its MRs together (supervise MR-SPREAD), merge each once green, producers (DB/API/library) first (a run's stated
  order holds a consumer by itself; else `track add -MergeAfter`). MR state in any text: only from the host at write time
  (`host mr.get`, merge's last line). Over the prose limit `wt commit`, `tracker comment`, `mr` refuse: rewrite (`-ProseOk` / `--prose-ok` only for a format the brief
  fixes).
- **Tracker:** only `crafty.py tracker`; status roles, never board names: `inProgress` -> `review` (MR and `process.docs`
  posted) -> `promoted` (`track`, all merged; `steps.policy.gates.promote`) -> `inTest` (coordinator, after deploy). A role
  whose `steps.tracker.<role>` is off is skipped; forward skips pass. Never set `inTest`, `closed`, a parent's (= least open
  child) or a step back (new code round: `-Back`); review -> failedReview (rejected); failedReview, failedTesting ->
  inProgress; `onHold` is never set: a held task moves only to inTest, once every MR and open subtask is live (`deploy
  intest` HELD). The script refuses other moves, a sibling's write while the round owner is live and stale QA results;
  live names per scope: `crafty.py tracker roles <scope>`. Own tasks only (`tracker.mineOnly`): the login user's, unless
  one is named.
- **Publish once per key:** docs, evidence: `devtools.py doc|evidence --key <task|run>:<kind>` (dated section per round);
  comments: `tracker comment -Kind <kind>` (edits the last kit one; decisions: `decide` only); `mr` edits the open MR.
- **Dev-env change**: product-repo change serving only the dev env (lane settings, defaults unchanged)
  keeps its task (tags chore + dev-env): no testing docs, QA or deploy request; closed on merge, never `promoted`.

## In a /buildy wave (devy, from every goal PASS on)
- Every goal PASS: step-5 `checkpoint -Step loop` (owner-waived rerun: `-Evidence "PASS owner word: <words>"`; precheck
  and merge refuse a head changed since the PASS), push, MRs (templates.md "MR spec"), `finish <task> cases review --ai
  cases`, `mr` again (doc links). Fix round (review, CI, failedTesting): a new round in the same AI doc and MR after its
  own PASS; never a new doc or an earlier round removed.
- FIX round (blocking review findings, CI; should-fix: the MR's Follow-ups): task `failedReview` (none there:
  it sets `inProgress`), then `inProgress`. Fix or contest each in `disputes` (never a silent skip); every goal's local loop again before the push: cases result / round
  + `doc "<t>" cases --key <task>:testing-ai`, cases add for new checks, `mr --spec` again. Already-merged MR: a follow-up
  MR from a new branch off the target.
- SHIP step (prompt-authorized; never ask): before each merge and on a merge CONFLICT: `$D wt sync -Dir <wt> -Mrs <iid>`
  ("regenerated ...": it pushed repos[].regenerate files -> merge again; "rebase skipped": no push, merge on its CI run; a clean rebase: `$D check` on the touched classes, `$D wt push`,
  merge on its CI; being behind is never a reason to hold).
  Conflict ONLY in append-only files (changelog includes, route/nav lists, i18n keys, barrel/DI lists): `python -X utf8 $P keepboth
  <file>`, no marker left, git add, `git -c core.editor=true rebase --continue`, `$D check -Dir <module>`, `$D wt push
  -Dir <wt>`, merge again. In real code: `git rebase --abort`, report mergeState CONFLICT, files.
  `repos[].appendOnly`: one area at a time, the next after the first merged.
  Pinned `--head`: the MR head must be the pin before the sync (else no sync: NOT_MERGED, unreviewed commits); after a push by
  this step (clean rebase, regenerated files, append-only conflict) `--head` = the head it pushed.
- Merge results: the LAST line of `merge` (MERGED / SCHEDULED / WAIT / CONFLICT / PIPELINE_FAILED / NOT_MERGED / HELD) is the
  mergeState; merged=true ONLY for MERGED. WAIT: rerun ~2 min later (max 3); "waiting for producer <ref>": report WAIT, no
  rerun. HELD: the merge deploys to customers; report HELD with the MR link, no rerun, no other merge way. Others: say why.
- `GROUPED TASKS`: one MR per repo; finish each.
