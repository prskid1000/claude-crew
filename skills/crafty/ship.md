# Ship (crafty steps 6-9; read at the ship phase, after the local test loop passed)
`$D`, `$O`, `$P`: crafty SKILL.md "Steps".

```powershell
git -C <wt> diff origin/<target>...HEAD   # read your whole diff end to end first; push only a clean one (revy reviews after)
& $D wt sync -Dir <wt>; & $D check -Dir <wt>/<module>; python $P mr <wt> --spec mr.json --check; git -C <wt> push -u origin <branch>
python $P mr <wt> --spec mr.json   # 6. MR (doc schema mr-body); after finish: again
python $P finish <task> cases review --ai cases   # human doc, links block, status; an open MR without a tester guide: refused
python $P precheck <task> --dir <wt>   # before review (report done, a fix round): 0 problems; its fix per line
#   7. merge (`steps.buildy.merge: mr-only`: never, task stays review, a person merges; /buildy: the workflow, never you); one small change:
python $P merge <wt> <iid>   #    producers first; last line MERGED|SCHEDULED|WAIT|...
& $O track add -Task <task> -Mrs <repo>!<iid>,...   #    promoted once all merge; no task: & $D tracker create -Spec <json> (crafty.ps1 "task spec"; 2+ related: parent first)
& $O deploy request -Mrs <repo>!<iid>,... -Run <run>   # 8. deploy batch, silently (never deploy, never ask)
& $O board leave -Session <token> -Status done   # 9. final report (templates.md "Final reports")
```

**Rules**
- **Ship:** contracts (crafty Rules "Ship, Tracker, Publish"): a scope change stamped after your head commit is still
  yours; append-only when you write to it. One MR per repo, title `<tag><task>` (`tracker.branchTag`); force-push only
  your own branch. A task over 2+ repos: open all its MRs together (supervise MR-SPREAD), merge each once green,
  producers (DB/API/library) first (`track add -MergeAfter` holds a consumer). MR state in any text: only from the host at
  write time (`crafty.ps1 host mr.get`, merge's last line), never the brief or memory. Over the prose limit,
  `wt commit`, `tracker comment`, `devtools.py mr` refuse: rewrite (`-ProseOk` / `--prose-ok "<why>"` only for a format
  the brief fixes).
- **Tracker:** only `crafty.ps1 tracker`: `inProgress` -> `review` (MR and `process.docs` posted) -> `promoted` (`track`, all
  merged; passes `process.gates.promote`, `builtin:testingDocs`: doc links atop the description) -> `inTest` (coordinator,
  after deploy). Never set `inTest`, `closed`, a parent's (= least open child) or a step back (new code round: `-Back`).
- **Publish once per key:** docs, evidence: `devtools.py doc|evidence --key <task|run>:<kind>` (same link, a dated section
  per round); comments: `tracker comment -Kind <kind>` (edits the last kit one; decisions: `bossy.ps1 decide` only);
  `devtools.py mr` edits the open MR.
- **Dev-env change** (owner 2026-11-26): a product-repo change serving only the dev env (lane settings, defaults unchanged)
  keeps its task (tags chore + dev-env): no testing docs, QA or deploy request; closed on merge, never `promoted` (`python $P
  precheck --help`).

## In a /buildy wave (devy, from every goal PASS on)
- Every goal PASS: the step-5 `checkpoint -Step loop` (owner-waived rerun: `-Evidence "PASS owner word: <words>"`; precheck
  and merge refuse a head changed since the PASS), push, MRs (templates.md "MR spec"), `devtools.py finish <task> cases
  review --ai cases`, then `devtools.py mr` again (doc links). A fix round (review, CI, failedTesting): a new round in
  the same AI doc and MR after its own PASS; never a new doc, never an earlier round removed.
- FIX round (blocking review findings, CI; should-fix: the MR's Follow-ups): a blocking finding sets the task
  `failedReview`, then `inProgress`. Fix or contest each in `disputes` (never a silent skip); every goal's local loop again
  before the push; in that push: cases result / round + `devtools.py doc "<t>" cases --key <task>:testing-ai`, cases add
  for new checks, `mr --spec` again. An already-merged MR: a follow-up MR from a new branch off the target.
- SHIP step (prompt-authorized; never ask): before each merge and on a `devtools.py merge`
  CONFLICT: `crafty.ps1 wt sync -Dir <worktree> -Mrs <iid>` ("regenerated ...": it pushed repos[].regenerate files -> merge
  again; "rebase skipped": no push, merge on its CI run). A conflict ONLY in append-only files (changelog includes,
  route/nav lists, i18n keys, barrel/DI lists): `python devtools.py keepboth <file>`, no marker left, git add, `git -c
  core.editor=true rebase --continue`, `crafty.ps1 check -Dir <module>`, `git push --force-with-lease` (own branch),
  merge again. In real code: `git rebase --abort`, report mergeState CONFLICT, files. `repos[].appendOnly`: one
  area at a time, the next after the first merged.
- Merge results: the LAST line of `devtools.py merge` (MERGED / SCHEDULED / WAIT / CONFLICT / PIPELINE_FAILED / NOT_MERGED)
  is the mergeState; merged=true ONLY for MERGED. WAIT: rerun ~2 min later (max 3); "waiting for producer <ref>": report
  WAIT, no rerun. Others: say why.
- `GROUPED TASKS`: one MR per repo; finish each.
