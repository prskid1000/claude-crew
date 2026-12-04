# Ship (crafty steps 6-9, after the local loop passed; `$D`, `$O`, `$P`: crafty SKILL.md "Steps")

```bash
git -C <wt> diff origin/<target>...HEAD   # read your whole diff end to end first; push only a clean one (revy reviews after)
python -X utf8 $D wt sync -Dir <wt>; python -X utf8 $D check -Dir <wt>/<module>; python $P mr <wt> --spec mr.json --check; git -C <wt> push -u origin <branch>
python $P mr <wt> --spec mr.json   # 6. MR (doc schema mr-body); after finish: again
python $P finish <task> cases review --ai cases   # human doc, links block, status
python $P precheck <task> --dir <wt>   # before review (report done, a fix round): 0 problems (SECRET, LINT: finish refuses them too)
#   7. merge (`steps.buildy.merge: mr-only`: never, a person merges; /buildy: the workflow, never you); one small change:
python $P merge <wt> <iid>   #    producers first; last line MERGED|SCHEDULED|WAIT|...
python -X utf8 $O track add -Task <task> -Mrs <repo>!<iid>,...   #    promoted once all merge; no task: python -X utf8 $D tracker create -Spec <json> (2+ related: parent first)
python -X utf8 $O deploy request -Mrs <repo>!<iid>,... -Run <run>   # 8. deploy batch, silently (never deploy, never ask)
python -X utf8 $O board leave -Session <token> -Status done   # 9. final report (templates.md "Final reports")
```

**Rules**
- **Checks** (owner 2026-12-03: a prose rule gets a check): edits in a product worktree get `lint_changed.py` (eslint,
  prettier, `repos[].lint`, changed lines); every agent commit `commit.env` and `commit.precommitStrict` (lane commits: no repo hook), `wt commit` also `precheck --staged`;
  precheck / finish SECRET, ID-COMMENT, LINT + typecheck. The repo's own tools first: `repos[].ownChecks` = precheck skips the
  kit's copy. Product CI and lint configs change only through the repo owners' MRs. Not added: a staged vs unstaged refusal,
  per-edit formatting or typecheck. Next: org `precommitStrict.needs` (gitleaks, semgrep, PMD) -> the owner installs missing
  tools -> repo MRs (layering, OSV / Trivy, Knip, SpotBugs, PIT, SonarQube).
- **Ship:** contracts: a scope change stamped after your head commit is still yours; append-only when you write to it. One
  MR per repo, title `<tag><task>` (`tracker.branchTag`); force-push only your own branch. Task over 2+ repos: open all
  its MRs together (supervise MR-SPREAD), merge each once green, producers (DB/API/library) first (`track add -MergeAfter`
  holds a consumer). MR state in any text: only from the host at write time (`host mr.get`, merge's last line). Over the
  prose limit `wt commit`, `tracker comment`, `mr` refuse: rewrite (`-ProseOk` / `--prose-ok` only for a format the brief
  fixes).
- **Tracker:** only `crafty.py tracker`: `inProgress` -> `review` (MR and `process.docs` posted) -> `promoted` (`track`,
  all merged; `process.gates.promote`) -> `inTest` (coordinator, after deploy). Never set `inTest`, `closed`, a parent's
  (= least open child) or a step back (new code round: `-Back`). review -> failedReview (rejected) or inProgress;
  failedReview, failedTesting -> inProgress; forward skips pass; other moves, a sibling's write while the round owner is live
  and stale QA results are refused. Live names per scope: `tracker roles <scope>` (`tracker.statusMap` overrides).
- **Publish once per key:** docs, evidence: `devtools.py doc|evidence --key <task|run>:<kind>` (dated section per round);
  comments: `tracker comment -Kind <kind>` (edits the last kit one; decisions: `decide` only); `mr` edits the open MR.
- **Dev-env change** (owner 2026-11-26): product-repo change serving only the dev env (lane settings, defaults unchanged)
  keeps its task (tags chore + dev-env): no testing docs, QA or deploy request; closed on merge, never `promoted`.

## In a /buildy wave (devy, from every goal PASS on)
- Every goal PASS: step-5 `checkpoint -Step loop` (owner-waived rerun: `-Evidence "PASS owner word: <words>"`; precheck
  and merge refuse a head changed since the PASS), push, MRs (templates.md "MR spec"), `finish <task> cases review --ai
  cases`, `mr` again (doc links). Fix round (review, CI, failedTesting): a new round in the same AI doc and MR after its
  own PASS; never a new doc or an earlier round removed.
- FIX round (blocking review findings, CI; should-fix: the MR's Follow-ups): task `failedReview`, then `inProgress`. Fix
  or contest each in `disputes` (never a silent skip); every goal's local loop again before the push: cases result / round
  + `doc "<t>" cases --key <task>:testing-ai`, cases add for new checks, `mr --spec` again. Already-merged MR: a follow-up
  MR from a new branch off the target.
- SHIP step (prompt-authorized; never ask): before each merge and on a merge CONFLICT: `$D wt sync -Dir <wt> -Mrs <iid>`
  ("regenerated ...": it pushed repos[].regenerate files -> merge again; "rebase skipped": no push, merge on its CI run).
  Conflict ONLY in append-only files (changelog includes, route/nav lists, i18n keys, barrel/DI lists): `python $P keepboth
  <file>`, no marker left, git add, `git -c core.editor=true rebase --continue`, `$D check -Dir <module>`, `git push
  --force-with-lease`, merge again. In real code: `git rebase --abort`, report mergeState CONFLICT, files.
  `repos[].appendOnly`: one area at a time, the next after the first merged.
- Merge results: the LAST line of `merge` (MERGED / SCHEDULED / WAIT / CONFLICT / PIPELINE_FAILED / NOT_MERGED) is the
  mergeState; merged=true ONLY for MERGED. WAIT: rerun ~2 min later (max 3); "waiting for producer <ref>": report WAIT, no
  rerun. Others: say why.
- `GROUPED TASKS`: one MR per repo; finish each.

## Rule examples (a new repo's conventions, bossy E14)
Copy the block into the org layer's `rules/<name>.md` (personal: `rules/<name>.local.md`) and adapt it; a `paths:` rule
loads only when a matching file is opened.
```markdown
---
paths: ["**/liquibase/**", "**/db/migration/**", "**/Migrations/**", "**/migrations/**", "**/alembic/versions/**", "**/prisma/migrations/**"]
---
# Database migrations
- Only the id/timestamp range your brief assigns; never edit a merged migration; a rollback / down for every change the tool supports.
- Liquibase: the repo's file naming and include layout; append-only master conflicts: `python <kit>/kitlib/crafty/devtools.py keepboth <file>`;
  `crafty.py check -Step migrations` = ISSUES 0 before every push.
- Flyway `V<range>__desc.sql` · Alembic: re-point `down_revision` after a rebase (one head) · EF Core / Prisma / Django: regenerate
  on top of the latest after a rebase, never a merge migration.
```
