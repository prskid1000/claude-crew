# devtools_merge.py: devtools.py merge section (merge now or arm merge-when-green; producers first).
# Usage: devtools.py runs it in its own namespace (_part('merge')): devtools' names are its names; never imported or run alone.
# The verb: devtools.py merge. Exit codes: none (devtools.py's).
# Sections: L6-558 merge

# ---- merge: merge now or arm merge-when-green; producers first
def _remember_automerge(ref, sha='', diff='', target=''):
    """GitLab drops merge-when-green on a new push (e.g. a rebase): record the intent, its head, that head's diff key and the target in .state/automerge.json
    (under the tracking lock, _kit.jsonio.update_tracking); bossy.py track run re-arms that head, or a rebase with the same diff, until the MR merges."""
    path = kit_path('automerge')
    try:
        with locked(os.path.join(kit_path('tasks', create=True), '_tracking')):
            am = (state_read(path) or {}).get('refs') or {}
            am[ref] = {'at': kit_stamp(), 'sha': sha, 'diff': diff, 'target': target}
            state_write(path, {'refs': am})
        return True
    except Exception as e:   # a lost intent is never re-armed
        print(f'[merge] could not record the merge-when-green intent for {ref} in {path}: {e}', file=sys.stderr)
        return False


MERGE_WORDS = ('MERGED', 'SCHEDULED', 'WAIT', 'CONFLICT', 'PIPELINE_FAILED', 'NOT_MERGED', 'HELD')
RESOLVE = 'crafty.py wt sync, resolve, re-check, push --force-with-lease to YOUR branch, then run merge again'
def no_doc_rx():
    """'<first required doc's mrLabel>: none' on one line ('none yet, link below' passes); None when no doc is required."""
    d = next((x for x in docs() if x['required']), None)
    return re.compile(r'(?im)^[ \t>*_-]*' + re.escape(d['mrLabel']) + r'[ \t*_]*:[ \t*_]*(none|n/?a)[ \t.]*($|[|;,(\u00b7])') if d else None


def merge_word(res):
    """auto_merge's last-line status word (NOT_MERGED when none)."""
    last = (str(res or '').strip().splitlines() or [''])[-1].strip()
    return last if last in MERGE_WORDS else 'NOT_MERGED'


def _progress(msg):
    print(f'[merge] {msg}', flush=True)


# no stuck_or_timeout_failure: hanging tests cause it too; a retry would hide them
INFRA = ('ci_quota_exceeded', 'runner_system_failure', 'scheduler_failure', 'api_failure',
         'runner_unsupported', 'no_matching_runner')


def _failed(H, hp, iid):
    """PIPELINE_FAILED text; only infra failure_reasons on the failed jobs -> retry the same sha, not a code fix."""
    hp = hp if isinstance(hp, dict) else {}
    jobs = H('ci.jobs', id=str(hp['id'])) if hp.get('id') else []
    bad = [j for j in jobs if isinstance(j, dict) and j.get('status') == 'failed'] if isinstance(jobs, list) else []
    why = sorted({str(j.get('failure_reason') or j.get('reason') or '') for j in bad})   # reason: the ci adapter's normalised word
    if bad and all(j.get('reason') == 'infra' or str(j.get('failure_reason') or '') in INFRA for j in bad):
        return f'INFRA {", ".join(why)}: retry on the same sha; no code change\nPIPELINE_FAILED'
    return f'pipeline {hp.get("status")} on !{iid}: fix it, do not merge\nPIPELINE_FAILED'


def really_conflicts(m, worktree):
    """The host's stored conflict flag, proved by a trial merge of the MR's head into its target here; git cannot say: the flag stands."""
    sha, tgt = str(m.get('sha') or ''), str(m.get('target_branch') or '')
    if not (sha and tgt and worktree) or kproc.git(worktree, 'fetch', '-q', 'origin', f'+refs/heads/{tgt}:refs/remotes/origin/{tgt}', str(m.get('source_branch') or 'HEAD'), timeout=90).code:   # param-ok: hang bound
        return True
    return kproc.git(worktree, 'merge-tree', '--write-tree', f'origin/{tgt}', sha).code != 0


def _final(H, iid, put, st, proj, sha, target, worktree=''):
    """Re-read the MR after the merge call for head sha into target -> result text + status word."""
    from _kit.host import NO_AUTO, diff_key
    m, t0, put = {}, time.monotonic(), put if isinstance(put, dict) else {}
    kit = put.get('auto_merge') == 'kit'   # emulated: nothing settles on the host, bossy.py track run merges it
    no = NO_AUTO + why.split(NO_AUTO, 1)[1][:400] if NO_AUTO in (why := str(put.get('raw') or '')) else ''   # refused: nothing to wait for
    for i in range(4):
        m = H('mr.get')
        m = m if isinstance(m, dict) else {}
        if m.get('state') == 'merged' or m.get('merge_when_pipeline_succeeds') or kit or no or i == 3:
            if i and m.get('state') == 'merged':   # how long the host took to settle after the merge call
                param_obs('merge.rereadSec', time.monotonic() - t0, unit='s')
            break
        _progress(f're-reading !{iid} ({m.get("detailed_merge_status") or m.get("state")})')
        time.sleep(kit_param('merge.rereadSec'))
    hp, old = (m.get('head_pipeline') or {}).get('status'), False
    if m.get('state') == 'merged':
        return f'merged !{iid}\nMERGED'
    if kit and hp in ('failed', 'canceled'):   # red since the first read
        return _failed(H, m.get('head_pipeline'), iid)
    if not no and (m.get('merge_when_pipeline_succeeds') or put.get('merge_when_pipeline_succeeds') or kit):
        if not _remember_automerge(f'{proj}!{iid}', sha, diff_key(H('mr.changes'), sha), target) and kit:
            return f"!{iid}: the kit's merge list could not be written, nothing else merges it: clear that error, run merge again\nNOT_MERGED"
        from _kit import jsonio, stops
        if s := stops.stop_for(mr=f'{proj}!{iid}'):   # the stop came after the merge call, before the list held it: nobody else takes it back
            H('mr.unauto')
            jsonio.update_tracking(lambda t: (t.get('automerge') or {}).pop(f'{proj}!{iid}', None))
            return f'{stops.refusal(s, "merge when green")}: taken back, check !{iid}\nNOT_MERGED'
        from crafty.lib import process_gates
        if no := process_gates.standing_no(proj, iid, str(m.get('source_branch') or '')):   # his no came while this call was under way
            return f"HELD {proj}!{iid}: {no}; {process_gates.take_back(f'{proj}!{iid}', no)}\nHELD"
        by = f' (the kit merges it: bossy.py track run{"; " + put["auto_why"] if put.get("auto_why") else ""})' if kit else ''
        return f'scheduled: !{iid} merges automatically when the pipeline ({st}) succeeds{by}\nSCHEDULED'
    if m.get('has_conflicts') or m.get('detailed_merge_status') == 'conflict':
        if really_conflicts(m, worktree):
            return f'conflict on !{iid}: {RESOLVE}\nCONFLICT'
        old = True
    if hp in ('failed', 'canceled'):
        return _failed(H, m.get('head_pipeline'), iid)
    if no:
        on = '; an auto merge is already on there and can merge early: turn it off' if m.get('merge_when_pipeline_succeeds') else ''
        return f'!{iid}: {no}{on}\nNOT_MERGED'
    if hp in ('running', 'pending', 'unknown') or (not hp and st in ('running', 'pending')):   # the host merges only with required checks
        return f'!{iid}: checks still running, no merge scheduled (no required checks?): run merge again in a few minutes\nWAIT'
    if old:
        return f'!{iid}: the host still says conflict, git merges it without one: its flag is old; run merge again in a minute\nWAIT'
    return f'not merged: !{iid} is {m.get("state")} ({m.get("detailed_merge_status")}); merge reply: {str(put)[:300]}\nNOT_MERGED'


def _norm_ref(ref):
    """'web!12', quoted ref, MR/PR URL or alias -> (repo, iid) as bossy.py track stores them."""
    r = str(ref or '').strip().strip('\'"')
    group = host_group()
    m = re.search(rf'://[^/]+/(?P<p>[\w./-]+?)/{khost.MR_SEG_RX}/(?P<i>\d+)', r)
    if m and not re.search(r'(^|/)(-|api/v\d+/projects)(/|$)', m.group('p')):   # .../-/project/<id>/...: no repo path
        p = m.group('p').replace('/_git/', '/')
        if group and p.lower().startswith(group.lower() + '/'):
            p = p[len(group) + 1:]
        r = f"{p}!{m.group('i')}"
    m = re.match(r'^(?P<repo>[\w./-]+)!(?P<iid>\d+)$', r)
    if not m:
        return None
    repo = m.group('repo')
    known = {n for r in CFG.get('repos') or [] if isinstance(r, dict) for n in [r.get('name')] + list(r.get('aliases') or []) if n}
    if '/' in repo and repo.rsplit('/', 1)[-1] in known:   # <group>/<repo>!<iid> -> the configured repo
        repo = repo.rsplit('/', 1)[-1]
    repo = str((CFG.get('repoAliases') or {}).get(repo) or repo)
    return repo, m.group('iid')


def _same_repo(repo, proj):
    """Does a ref's repo ('web', 'group/web') name the origin path ('group/sub/web')?"""
    a, b = repo.lower().strip('/'), proj.lower().strip('/')
    return a == b or b.endswith('/' + a)


def _host_mr_state(host, proj, repo, iid):
    """State of <repo>!<iid> ('' = unknown), path resolved like bossy.py track."""
    if '/' in repo:
        path = repo
    else:
        group = host_group() if host == 'gitlab' else ''
        path = f"{group or proj.rsplit('/', 1)[0]}/{repo}"
    m = _host('mr.get', type=host, repo=path, n=str(iid))
    return str(m.get('state') or '') if isinstance(m, dict) else ''



def unmerged_producers(proj, iid, state_of, tracking=None):
    """Unmerged producers of this MR (<proj>!<iid>) from the tracking file's mergeAfter pairs (track add -MergeAfter);
    state_of(repo, iid) -> 'merged'/'opened'/'closed'/''. -> [(producer ref, state, task id)]."""
    try:
        data = read_tracking(tracking)
    except FileNotFoundError:
        data = {}
    except Exception as e:   # order unknown -> WAIT, never "no producers"
        return [(f'(tracking file unreadable: {e})', 'unknown', '-')]
    out = []
    for tid, t in ((data or {}).get('tasks') or {}).items():
        if not isinstance(t, dict):
            continue
        for pair in t.get('mergeAfter') or []:
            dep, sep, on = str(pair).partition('>')
            d, o = _norm_ref(dep), _norm_ref(on)
            if not sep or not d or not o or str(d[1]) != str(iid):
                continue
            if not _same_repo(d[0], proj):
                print(f'[merge] mergeAfter {pair} (task {tid}) names repo {d[0]}, this remote is {proj}: not applied'
                       ' - add kit.local.json repoAliases if they are the same repo', file=sys.stderr)
                continue
            st = state_of(o[0], o[1])
            if st != 'merged':
                out.append((f'{o[0]}!{o[1]}', st or 'unknown', tid))
    return out


def stated_wait(proj, iid, tid, state_of):
    """WAIT text while an area that the run's brief merges first is not merged ('' when none). Read anew on every merge call; the open pairs stand in
    this task's statedAfter, so bossy.py track run merges this MR after them. Two MRs that wait for each other: NOT_MERGED."""
    from _kit import jsonio, tracker
    from crafty.lib.process_gates import stated_run
    brief, tasks, order = stated_run(tid) if tid else ('', {}, {})
    known, me, st, lines, pairs, loop = read_tracking().get('tasks') or {}, _norm_ref(f'{proj}!{iid}') or (proj, iid), {}, [], [], ''
    mine = lambda r: r[1] == me[1] and _same_repo(r[0], proj)

    def refs(area):
        return list(dict.fromkeys(me if mine(r) else r for t in tasks[area] for r in map(_norm_ref, (known.get(t) or {}).get('mrs') or []) if r))

    def state(r):
        if r not in st:
            st[r] = state_of(*r)
        return st[r]

    def first(r):
        """The areas that merge before MR r; one in the same MR never holds it."""
        return list(dict.fromkeys(p for a in order if r in refs(a) or r == me and tid in tasks[a] for p in order[a] if r not in refs(p) and not (r == me and tid in tasks[p])))

    def open_(area):
        return [r for r in refs(area) if state(r) not in ('merged', 'closed')]
    for area in first(me):
        wait, names = open_(area), ', '.join(tasks[area])
        lines += [f'waiting for producer {r[0]}!{r[1]} ({state(r) or "unknown"}; area {area}, task {names})' for r in wait]
        pairs += [r for r in wait if r not in pairs]
        if not any(state(r) != 'closed' for r in refs(area)) and not all((known.get(t) or {}).get('done') or tracker.status_is(str(task(t).get('status') or ''), 'closed') for t in tasks[area]):
            lines.append(f'waiting for producer area {area} (task {names}): it has no MR yet')   # finished without an MR: nothing to wait for
    for r in pairs:
        todo, seen = [r], set()
        while todo and not loop:
            x = todo.pop()
            if x == me:
                loop = f'{r[0]}!{r[1]}'
            elif x not in seen:
                seen.add(x)
                todo += [q for p in first(x) for q in open_(p)]
    said = [] if loop else [f'{me[0]}!{me[1]}>{r[0]}!{r[1]}' for r in pairs]
    if tid in known:
        old = known[tid].get('statedAfter') or []
        now = [x for x in old if _norm_ref(str(x).split('>')[0]) != me] + said
        if now != old:
            jsonio.update_tracking(lambda t: t['tasks'][tid].update(statedAfter=now))
    if not lines:
        return ''
    src = f'merge order in {brief}, its contracts file or args'
    if loop:
        return '\n'.join(lines) + f'\n{proj}!{iid} and {loop} wait for each other: their areas share an MR ({src}): split the MR, or briefy corrects the order\nNOT_MERGED'
    return ('\n'.join(lines) + f'\n{proj}!{iid} merges after them ({src}; wrong there: briefy corrects it, then run merge again)\n'
            + ('not merged now: bossy.py track run (supervise) merges it once they merged' if said and tid in known else 'not merged now: run merge again once they merged') + '\nWAIT')


def required_gap(H, m, proj, iid):
    """Refusal text while a repos[].ci.requiredJobs job of this MR is not green ('' when none): a green pipeline hides a manual job nobody started."""
    from crafty.lib.pipes import required_jobs
    row = next((r for r in CFG.get('repos') or [] if isinstance(r, dict) and any(_same_repo(str(n), proj) for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n)), {})
    gaps = required_jobs(row, m, lambda verb, **a: H(verb, **a))
    if not gaps:
        return ''
    say = ', '.join(f'{g["job"]} {g["status"]}' for g in gaps)
    if any(g['status'] in ('failed', 'canceled') for g in gaps):
        return f'required CI job red on !{iid}: {say}: fix it, do not merge\nPIPELINE_FAILED'
    if any(g['status'] in ('manual', 'missing', 'skipped') for g in gaps):
        return f'required CI job not run on !{iid}: {say} (repos[].ci.requiredJobs): start it on the head pipeline (missing: run a new pipeline), then run merge again\nNOT_MERGED'
    return f'required CI job on !{iid}: {say}: crafty.py pipes -Mrs {proj}!{iid}, then run merge again\nWAIT'


def full_gap(H, m, proj, iid, worktree):
    """Refusal text while an app this MR changes (repos[].ci.fullTests, an MR into a main line) has no full green test run on exactly this head ('' otherwise);
    a test that fails on the commit it branched from too does not count. Not asked: a docs-only change."""
    from crafty.lib import pipes
    from crafty.lib.check_stamps import DOC_RX
    row = next((r for r in CFG.get('repos') or [] if isinstance(r, dict) and any(_same_repo(str(n), proj) for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n)), {})
    if not pipes.full_rows(row) or (lines := pipes.main_lines(row)) and m.get('target_branch') not in lines:
        return ''
    ch = H('mr.changes')
    ch = ch if isinstance(ch, dict) else {}
    files = [] if ch.get('overflow') else sorted({p for c in ch.get('changes') or [] for p in (c.get('new_path'), c.get('old_path')) if p})   # none or a cut list: every app
    rows = [] if files and all(re.search(DOC_RX, f) for f in files) else pipes.full_rows(row, files)
    gaps = pipes.full_missing(worktree, str(m.get('sha') or ''), str(m.get('target_branch') or ''), rows) if rows else []
    if not gaps:
        return ''
    crafty = f'python -X utf8 "{KIT_DIR}/kitlib/crafty/crafty.py" check -Dir'.replace('\\', '/')
    out = [f'!{iid}: the full tests of each changed app must be green on exactly this commit (repos[].ci.fullTests):']
    for app, why, at in gaps:
        out.append(f'{app}: {why}' + (f'; with {at[:12]} checked out (git switch --detach {at[:12]}, back: git switch -) run {crafty} "{worktree}/{app}" -Step test -Full'.replace('\\', '/') if at else ': fix them'))
    return '\n'.join(out) + '\nNOT_MERGED'


def local_gap(H, m, proj, iid, worktree):
    """Refusal text while repos[].ci.mrPipelines is false and the MR head has no local build + test record ('' otherwise): no pipeline
    judges such an MR. Not asked: localTest or checks 'none', a docs-only change."""
    if not mr_pipelines(proj, False):
        return ''
    row = next((r for r in CFG.get('repos') or [] if isinstance(r, dict) and any(_same_repo(str(n), proj) for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n)), {})
    if row.get('localTest') == 'none' or row.get('checks') == 'none':   # checks none: check records nothing
        return ''
    from crafty.lib.check_stamps import DOC_RX
    from crafty.lib.pipes import changed_modules, proof_missing
    sha, ch = str(m.get('sha') or ''), H('mr.changes')
    ch = ch if isinstance(ch, dict) else {}
    files = sorted({p for c in ch.get('changes') or [] for p in (c.get('new_path'), c.get('old_path')) if p})
    if ch.get('overflow') or not files:   # cut or not read: git's own list
        files = kproc.git_lines(worktree, '-c', 'core.quotePath=false', 'diff', '--name-only', '--no-renames', f'origin/{m.get("target_branch")}...{sha}')
        if not files:
            return f'!{iid}: its changed files could not be read (host and git): no module is known to be tested; git fetch, then merge again\nNOT_MERGED'
    if all(re.search(DOC_RX, f) for f in files):
        return ''
    gaps = {d: miss for d in changed_modules(worktree, files, sha) or [''] if (miss := proof_missing(worktree, sha, d))}   # each changed module has its own proof
    if not gaps:
        return ''
    check = f'python -X utf8 "{KIT_DIR}/kitlib/crafty/crafty.py" check -Dir'.replace('\\', '/')
    cmds = [f'{check} "{os.path.abspath(os.path.join(worktree, d))}" -Step {s}'.replace('\\', '/') for d in gaps for s in ('quick', 'test -Touched')]
    miss = '; '.join(f'{" or ".join(x)}{f" of {d}" if d.strip(".") else ""}' for d, x in gaps.items())
    return (f'!{iid}: no local {miss} recorded for head {sha[:12]} (repos[].ci.mrPipelines false: no pipeline judges it). '
            f'With that head checked out run, then merge again:\n' + '\n'.join(cmds) + '\nNo test named after a changed file (-Touched exits 1): -Step test -Tests "<the test that covers the change>" instead; a test the step cannot start: -Step test -Cmd "<runner command>".\nNOT_MERGED')


def held(proj):
    """mr-only, or holdMerge: true, a repo, a list (the one check: process_gates.merge_held over this run's CFG)."""
    from crafty.lib.process_gates import merge_held
    return merge_held(proj, CFG)


def mr_pipelines(proj, on):
    """repos[].ci.mrPipelines is set to on: false = CI runs only on other branches (deploy), an MR never gets a pipeline; true = every MR
    gets checks, from an external CI too (no CI config in the repo is then no proof of no CI)."""
    return any(isinstance(r, dict) and isinstance(r.get('ci'), dict) and r['ci'].get('mrPipelines') is on
               and any(_same_repo(str(n), proj) for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n)
               for r in CFG.get('repos') or [])


def auto_merge(worktree, iid, max_wait=90, head=''):
    """Enable auto-merge on MR/PR iid inside worktree within max_wait seconds; head (merge --head) is checked by the proof adapter."""
    STOP_AT[0] = time.time() + max_wait   # 10 s floor per call
    try:
        return _auto_merge(worktree, iid, max_wait, head)
    except SystemExit as e:   # decide_check's timeout: a merge word, so the caller runs it again
        if str(e) != kproc.LOOKUP_TIMED_OUT:
            raise
        return f'!{iid}: {e}\nWAIT'
    finally:
        STOP_AT[0] = 0.0


def _mr_task(m, proj, iid):
    """The task of an MR: its branch's tag, else the tracked task that lists it ('' when none)."""
    return task_of_branch(m.get('source_branch')) or next((t for t, x in (read_tracking().get('tasks') or {}).items() if any(
        (lambda r: r and r[1] == iid and _same_repo(r[0], proj))(_norm_ref(y)) for y in (x or {}).get('mrs') or [])), '')


def bug_prefix():
    """The bug kind's task-name prefix: tracker.kindPrefixes.bug, else [Bug]."""
    return ((CFG.get('tracker') or {}).get('kindPrefixes') or {}).get('bug') or '[Bug]'


def bug_fix_rx():
    """process.bugFixRx, else a bug-fix branch (naming's fix type: naming.branchTypes.fix (fix)/, or bugfix/), a fix(...): title or the bug kind prefix."""
    br = re.escape(str((cfg('naming.branchTypes') or {}).get('fix') or 'fix') + '/') + '|bugfix/'
    return re.compile(py_rx(cfg('process.bugFixRx') or (r'(?im)^(?:' + br + r')|^fix(?:\([^)]*\))?!?:|' + re.escape(bug_prefix()))))


REPRO = re.compile(r'(?i)\brepro(?:duc\w*|s)?\b')


def _repro_row(p):
    """builtin:reproRow for bugFix: the AI testing doc of a bug fix's task has a repro row (no task / no stored rounds: unknown, passes)."""
    tid = p.get('task')   # steps.docs.testing-ai off: no AI doc, so no repro row is due
    rounds = [str(r.get('body') or '') for r in (_pub_read(f'{tid}:testing-ai').get('rounds') or [])] if tid and 'testing-ai' not in off_under('steps.docs.', cfg=CFG) else []
    if not rounds or any(REPRO.search(b) for b in rounds):
        return True, ''
    return (True, '') if _loop_waived(tid) else (False, f'bug fix of task {tid} with no local reproduction in its AI testing doc')


def _loop_waived(tid):
    """A proof word on the task (a standing-rule record too) that decide check marks as a clear local waiver: no repro row is due (tidy-23)."""
    w = decide_check(['-Gate', 'proof', '-Item', tid, '-MaxHours', str(int(kit_param('decide.scopeWordHours')))])
    return bool(re.match(r'WORD \S+ \(waives local; ', w))   # decide_rules.waives_local, as buildy.js noneWordOk


def _repro_gap(m, proj, iid):
    """NOT_MERGED text when steps.policy.gates.bugFix refuses a bug fix (builtin:reproRow: its AI testing doc holds no local reproduction;
    a devy merged a [Bug] fix on unit tests only); '' when no bug fix, the gate passes or --override."""
    if not gate_how('bugFix') or not bug_fix_rx().search(f"{m.get('source_branch') or ''}\n{m.get('title') or ''}"):
        return ''
    tid = _mr_task(m, proj, iid)
    ok, why, how = process_gate('bugFix', {'task': tid, 'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '', 'title': m.get('title') or ''})
    if ok:
        return ''
    if OVERRIDE:
        kitlog('calls', 'repro-override', {'task': tid, 'mr': f'{proj}!{iid}', 'reason': OVERRIDE})
        return ''
    if how != 'builtin:reproRow':
        return f'!{iid}: steps.policy.gates.bugFix ({how}): {why}; --override "<why>" passes, logged\nNOT_MERGED'
    nd = ' (--no-docs exempts the testing docs, not this bug-fix proof)' if NO_DOCS else ''   # !709: --no-docs alone read as enough
    return (f'!{iid}: the miss is the "repro" row of {tid}:testing-ai only{nd}: {why}. Reproduce it first (envy SKILL.md "Debug locally"),'
            f' add the row (the bug before the fix, the same steps after; not reproducible locally: the row says why),'
            f' devtools.py doc --key {tid}:testing-ai, merge again; or --override "<the repro evidence>" passes, logged\nNOT_MERGED')


def _merge_docs(m, proj, iid, H, body):
    """builtin:testingDocs for merge -> NOT_MERGED text or '': a task MR (a tracker task link in its body) links every required doc
    (written here from the published records), its first doc line never says "none", its AI doc has no ai_doc_gaps (a
    waiver line passes); --no-docs passes, logged, and still
    writes a task's published doc lines (a waiver changes when docs come, never drops them: owner 2026-12-10)."""
    req, link = [d for d in docs() if d['required']], task_link()
    if NO_DOCS:   # 2026-11-21: a refused foundation MR stalled 5 areas
        kitlog('calls', 'docs-exempt', {'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '', 'reason': NO_DOCS})
        _progress(f'!{iid}: testing-docs gate passed by --no-docs ({NO_DOCS}), logged')
        tid = _mr_task(m, proj, iid) if req and link and link in body and not all(doc_link_rx(d).search(body) for d in req) else ''
        if tid and (new := with_doc_lines(body, tid)[0]) != body and (H('mr.update', title=m.get('title') or '', body=new) or {}).get('web_url'):
            _progress(f'!{iid}: testing doc lines written from task {tid}\'s published docs')
        return ''
    tid = _mr_task(m, proj, iid) if link and link in body else ''
    if link and link in body and not all(doc_link_rx(d).search(body) for d in req):   # a task's MR: the docs linked first
        new, nodoc = with_doc_lines(body, tid) if tid else (body, [d['key'] for d in req])
        if nodoc or not (H('mr.update', title=m.get('title') or '', body=new) or {}).get('web_url'):   # body fixed here: 4 runs lost merges to it
            return (f'!{iid}: a task MR without {" and ".join(chr(34) + d["mrLabel"] + ": <url>" + chr(34) for d in req)} lines (task {tid or "unknown"}: no published {" / ".join(nodoc) or "doc write"});'
                    f' after the local loop PASS: devtools.py finish (it writes them), merge again\nNOT_MERGED')
        _progress(f'!{iid}: testing doc lines written from task {tid}\'s published docs'); body = new
    nd = no_doc_rx()
    if nd and nd.search(body):   # merged 3x with no doc
        return (f'!{iid}: the MR body says "{req[0]["mrLabel"]}: none"; every change gets a human testing doc: write it, devtools.py doc, '
                f'put its link in the MR body, merge again\nNOT_MERGED')
    return merge_quality_gap(tid, iid) if tid else ''   # the finish gate on every route (owner 2026-12-10)


BUILTIN_GATES.update({'testingDocs': {'finish': _finish_strict}, 'reproRow': {'bugFix': _repro_row}})   # merge / mrBody testingDocs: inline (host calls)


def _keep_head(ref, head, tids=()):
    """The reviewed head of an MR that waits for its producer (tasks tids): bossy.py track run merges only that one. A head kept before, on any task, follows a later review."""
    tasks = read_tracking().get('tasks') or {}
    tids = [k for k, x in tasks.items() if k in tids or (x.get('mergeHeads') or {}).get(ref, head) != head]
    if head and tids:
        from _kit import jsonio
        jsonio.update_tracking(lambda t: [t['tasks'][k].setdefault('mergeHeads', {}).update({ref: head}) for k in tids if k in t['tasks']])


def _auto_merge(worktree, iid, max_wait, head=''):
    """Merge when green (host auto-merge), at once when green or without CI; waits <= max_wait s. Last line: a merge_word
    (MERGED SCHEDULED WAIT CONFLICT PIPELINE_FAILED NOT_MERGED HELD: a live deploy branch with no owner's word); an unmerged producer (track -MergeAfter): WAIT."""
    iid = str(iid).strip().rsplit('!', 1)[-1].lstrip('#')   # '!203' / 'web!203' / '#12' -> the number
    host, proj = remote(worktree)
    if held(proj):
        return f'{proj}!{iid} held (holdMerge / mr-only): a person merges it\nNOT_MERGED'
    waiting = unmerged_producers(proj, iid, lambda r, i: _host_mr_state(host, proj, r, i))
    if waiting:
        lines =[f'waiting for producer {ref} ({st}; task {tid}): {proj}!{iid} merges only after it' for ref, st, tid in waiting]
        _keep_head(f'{proj}!{iid}', head, [tid for _, _, tid in waiting])
        if any(st == 'closed' for _, st, _ in waiting):
            return '\n'.join(lines) + '\nproducer MR closed: fix the merge order (bossy.py track add -Task <t> -MergeAfter <producer>) with the coordinator\nNOT_MERGED'
        return '\n'.join(lines) + '\nnot merged now: bossy.py track run (supervise) merges it once the producer merged\nWAIT'
    H = _mr_api(host, proj, iid)
    for i in range(2):   # one retry: a blip must not cost an agent round
        raw = H('mr.get')
        m = raw if isinstance(raw, dict) else {}
        if m.get('state') or i:
            break
        time.sleep(kit_param('merge.rereadSec'))
    if m.get('state') == 'merged':
        return f'already merged !{iid}\nMERGED'
    if not m.get('state'):
        return f'!{iid}: no MR state from the git host for {proj} (auth status? network? path?); reply: {str(raw)[:300]}\nWAIT'
    if m.get('state') != 'opened':
        return f'!{iid} is {m.get("state")}, not open\nNOT_MERGED'
    a, b = str(m.get('sha') or '').lower(), str(head or '').strip().lower()
    if head and not (min(len(a), len(b)) >= 7 and (a.startswith(b) or b.startswith(a))):   # the head this call merges, not the adapter's earlier read; a host may give a short sha
        return f'HEAD MOVED: !{iid} is at {str(m.get("sha") or "?")[:12]}, the reviewed head is {str(head)[:12]}: review the later commits\nNOT_MERGED'
    _keep_head(f'{proj}!{iid}', head)
    from crafty.lib.process_gates import live_hold, standing_no
    no = standing_no(proj, iid, str(m.get('source_branch') or ''))
    if why := f'HELD {proj}!{iid}: {no}' if no else live_hold(proj, iid, str(m.get('target_branch') or ''), str(m.get('sha') or '')):
        if m.get('merge_when_pipeline_succeeds'):   # armed before the word was withdrawn or the MR retargeted: the host would deploy on green
            from _kit import jsonio
            if kproc.LOOKUP_TIMED_OUT in why:
                why += '; its scheduled merge was cancelled meanwhile: bossy.py track run sets it again'
            else:
                jsonio.update_tracking(lambda t: (t.get('automerge') or {}).pop(f'{proj}!{iid}', None))
            H('mr.unauto')
            now = H('mr.get')
            if not isinstance(now, dict) or not now.get('state') or now.get('merge_when_pipeline_succeeds'):
                why += f'; its scheduled merge is NOT confirmed cancelled: cancel it on !{iid} now'
                jsonio.update_tracking(lambda t: t.setdefault('automerge', {}).update({f'{proj}!{iid}': {'cancel': why[:300]}}))   # each sweep tries again
        return f'{why}\n{"WAIT" if kproc.LOOKUP_TIMED_OUT in why else "HELD"}'   # no answer is not a person's no
    if gap := stated_wait(proj, iid, _mr_task(m, proj, iid), lambda r, i: _host_mr_state(host, proj, r, i)):
        from _kit import jsonio
        _keep_head(f'{proj}!{iid}', head, [_mr_task(m, proj, iid)])
        if f'{proj}!{iid}' in (read_tracking().get('automerge') or {}):   # else track run arms it again
            jsonio.update_tracking(lambda t: (t.get('automerge') or {}).pop(f'{proj}!{iid}', None))
        if m.get('merge_when_pipeline_succeeds'):   # the order came after the schedule: the host would merge it on green
            H('mr.unauto')
            now = H('mr.get')
            if not isinstance(now, dict) or not now.get('state') or now.get('merge_when_pipeline_succeeds'):
                return f'its scheduled merge is NOT confirmed cancelled: check and cancel it on !{iid} now\n{gap}'
        return gap
    ref = f'{proj.rsplit("/", 1)[-1]}!{iid}'
    if globs := merge_scope(SCOPE, scope_of(worktree, '', ref, branch=m.get('source_branch') or '')):   # the host's diff: what merges
        ch = H('mr.changes')
        ch = ch if isinstance(ch, dict) else {}
        files = sorted({p for c in ch.get('changes') or [] for p in (c.get('new_path'), c.get('old_path')) if p})
        if ch.get('overflow') or not files or (len(files) >= 100 and host != 'gitlab'):   # unpaged lists stop at 100: a cut list is no in-area proof
            files.append('<the host change list is empty or cut: merge by hand or --scope-ok>')
        scope_note(m.get('web_url') or '', globs, m.get('source_branch') or '')
        if no := scope_refusal(files, globs, m.get('source_branch') or '', ref, 'merge'):
            return f'!{iid}: {no}\nNOT_MERGED'
    body = str(m.get('description') or m.get('body') or '').replace('\r\n', '\n')
    if gate_how('merge') == 'builtin:testingDocs':   # the lines are always written; steps.dev.gate.merge decides whether a gap refuses
        if need_docs() and (no := _merge_docs(m, proj, iid, H, body)) and gate_fail('merge', no.replace('\nNOT_MERGED', '')):
            return no
    elif gate_how('merge'):   # a hook: the MR facts on stdin
        ok, why, how = process_gate('merge', {'task': _mr_task(m, proj, iid), 'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '',
                                              'target': m.get('target_branch') or '', 'title': m.get('title') or '', 'body': body})
        if not ok:
            return f'!{iid}: steps.policy.gates.merge ({how}): {why}\nNOT_MERGED'
    if gap := _repro_gap(m, proj, iid):
        return gap
    if gap := globals().get('merge_loop_gap', lambda *a: '')(m, proj, iid, worktree): return gap
    if (m.get('has_conflicts') or m.get('detailed_merge_status') == 'conflict') and really_conflicts(m, worktree):
        return f'CONFLICT: {RESOLVE}\nCONFLICT'
    st = (m.get('head_pipeline') or {}).get('status')
    if st in ('failed', 'canceled'):
        return _failed(H, m.get('head_pipeline'), iid)
    if gap := full_gap(H, m, proj, iid, worktree) or local_gap(H, m, proj, iid, worktree):
        return gap
    # no CI config: merge now; no pipeline 5 min after an update: NOT_MERGED
    no_ci = False
    if st in (None, 'unknown'):
        if mr_pipelines(proj, False):
            no_ci = True
            _progress(f'repos[].ci.mrPipelines is false for {proj} (CI runs on other branches only): merging !{iid} on review + local checks')
        elif st:   # not read is no proof of anything: neither green nor 'no CI'
            return f'the CI state of !{iid} could not be read ({str(m["head_pipeline"].get("why") or "")[:200]}): not merged; run merge again, or fix the token when the host refuses it\nWAIT'
        elif not mr_pipelines(proj, True) and H('ci.config', ref=m.get('target_branch') or '') is False:
            no_ci = True
            _progress(f'repo has no CI (no CI config on {m.get("target_branch")}): merging !{iid} now')
        else:
            from datetime import datetime, timezone
            sha = m.get('sha') or ''

            run = []

            def _no_ci():   # HEAD pipelines only
                runs = H('ci.runs', repo=str(m.get('source_project_id') or proj), ref=m.get('source_branch') or '', sha=sha, per_page=5)
                if not isinstance(runs, list):   # unknown, never 'no CI'
                    return False, False
                head = [p for p in runs if isinstance(p, dict) and (not sha or p.get('sha') == sha)]
                run[:] = head
                return not head, bool(head)

            when = m.get('updated_at') or m.get('created_at') or ''
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(when.replace('Z', '+00:00'))).total_seconds() if when else 0
            none_yet, has = _no_ci()
            waited, poll, no_ci_after = 0, kit_param('merge.ciPollSec'), kit_param('merge.noCiAfterSec')
            while none_yet and age + waited <= no_ci_after and waited + poll <= max_wait:   # progress: a tool timeout kills a silent sleep
                _progress(f'no pipeline on !{iid} yet; checking again in {poll:g} s ({int(no_ci_after - age - waited)} s until it counts as no CI)')
                time.sleep(poll)
                waited += poll
                none_yet, has = _no_ci()
            if has:   # its own word: a red run of the head never reaches the merge call
                st, m['head_pipeline'] = khost.ci_word(run[0].get('status')) or 'running', run[0]
                if st in ('failed', 'canceled'):
                    return _failed(H, run[0], iid)
                if st == 'success':   # one green run is not the head's whole CI: the host's own green decides
                    st = 'running'
            if none_yet and age + waited > no_ci_after:   # never merge without CI
                return (f'no pipeline for the head of !{iid} although the repo has CI (skipped by rules or never started): '
                  f'run it, then merge again (or the coordinator merges by hand)\nNOT_MERGED')
            if not has:
                return f'WAIT: no pipeline on !{iid} yet (a pipeline is still expected); run merge again in {int(max(30, no_ci_after + 10 - age - waited)) if none_yet else 60} s\nWAIT'
    if not no_ci and (gap := required_gap(H, m, proj, iid)):
        return gap
    if st in ('manual', 'skipped'):   # merge-when-green never fires
        return f'pipeline {st} on !{iid}: start its manual jobs (or ask the coordinator), then run merge again\nNOT_MERGED'
    if st == 'scheduled':
        return f'pipeline scheduled (delayed job) on !{iid}: run merge again once it runs\nWAIT'
    put = H('mr.merge', sha=m.get('sha') or '', auto=st != 'success' and not no_ci)   # sha: a later push refuses it
    return _final(H, iid, put, st, proj, m.get('sha') or '', m.get('target_branch') or '', worktree)
