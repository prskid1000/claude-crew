"""pokey finalize publish: evidence upload, report, tracker per subtask, indexes (moved from finalize.py; finalize re-exports _publish).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L16-420 publish"""
import contextlib, datetime as dt, getpass, json, os, os.path as osp, re, sys

from _kit import paths
from _kit.clock import parse as when   # an ISO stamp (naive = local) -> aware datetime | None
from _kit.steps import step_on
from _kit.jsonio import dumps, read_json, write_atomic
from pokey.lib.common import say
from pokey.lib.finalize import (L, deployed_before, eq, file_findings, is_unproven, new_defect, own_scope, py_run, results_hash, take_lock,
                                tool, warn)
from pokey.lib.report import EVIDENCE_EXT, nt_question, nt_reasons, ps as s, report_html, report_md


# ---- publish: 1 evidence upload, 2 report, 3 tracker per subtask (result rule, SKILL.md step 5), 4 indexes
def _publish(x, files, v_changed, tr, no_tracker, force):
    from _kit import tracker
    from _kit.config import conf, setting, vocab
    from _kit.jsonio import read_state, update_task_index, write_state
    from _kit.locks import locked
    from _kit.markdown import md_link
    from _kit.os_ import new_temp_file
    from _kit.markdown import format_doc
    from pokey.lib.common import kind_prefix, kit_cmd, mem, task_doc_link
    d, code, item, res, run, run_dir, rtype, title, date = (x[k] for k in ('d', 'code', 'item', 'res', 'run', 'run_dir', 'rtype', 'title', 'date'))
    leaf, run_key, tt = osp.basename(run_dir), x['run_key'], conf().tracker_type
    fin = f'{d}/finalize.json'
    prev = read_json(fin) if osp.exists(fin) and not force else None
    prev = prev if isinstance(prev, dict) else {}
    tester = s(run.get('tester')) or getpass.getuser()
    target = s(item.get('target') or run.get('target'))

    def try_say(fn, what):
        try:
            return fn()
        except Exception as e:
            warn(f'tracker ({tt}): {what} failed: {e}')
            return None
    # 1. evidence: report type host (gdocs: Drive) or the run folder; folder per run item, never the task's dev-loop folder
    map_ = {'folderId': prev.get('folderId'), 'folderLink': prev.get('folderLink'), 'files': {}, 'local': False, 'label': None}
    if prev.get('folderId'):
        map_['files'] = {k: v for k, v in (prev.get('files') or {}).items() if k not in v_changed}
    ea = ['evidence', f'{title} {code} - test evidence ({date})', '--type', rtype, '--key', f'{run_key}:evidence']
    ea += ['--parent', s(run['driveParent'])] if run.get('driveParent') else []
    ea += ['--folder', s(prev['folderId'])] if prev.get('folderId') else []
    lf = new_temp_file('.txt')   # 80+ long paths broke the command-line limit
    with open(lf, 'w', encoding='utf-8') as h:
        h.write(''.join(f['path'] + '\n' for f in files if not map_['files'].get(f['name'])))
    try:
        ev_rc, ev, ev_err = py_run(tool('devtools'), *ea, '--files-from', lf)
    finally:
        with contextlib.suppress(OSError):
            os.remove(lf)
    for ln in ev_err:
        print(ln, file=sys.stderr)
    if ev_rc:
        raise RuntimeError(f"evidence upload ({rtype}) failed (exit {ev_rc}): {' | '.join((ev_err + ev)[-4:])} - nothing was published")
    try:
        evj = json.loads('\n'.join(ev))
    except ValueError:
        evj = None
    evj = evj if isinstance(evj, dict) else {}
    if evj.get('folderId'):
        map_.update(folderId=evj['folderId'], label=evj.get('label'))
        if evj.get('folderLink'):
            map_['folderLink'] = evj['folderLink']
        map_['files'].update(evj.get('files') or {})
    else:
        map_ = {'folderId': None, 'folderLink': d, 'files': {f['name']: {'id': None, 'link': f"{f['dir']}/{f['name']}", 'path': f['path']} for f in files},
                'local': True, 'label': 'Run folder'}
    # 2. report
    checks = L(res.get('checks'))
    cnt = lambda arr, k: len([c for c in arr if eq(c.get('result'), k)])
    guide_url = (item.get('guideUrl') or (f"https://docs.google.com/document/d/{item['guideId']}/edit" if item.get('guideId') and rtype == 'gdocs' else None)
                 or item.get('guideFile') or None)
    missing = [f"{s(c.get('id'))}: {s(e)}" for c in checks for e in L(c.get('evidence')) if e and not map_['files'].get(s(e)) and re.match(EVIDENCE_EXT, osp.splitext(s(e))[1], re.I)]
    if missing:
        raise RuntimeError(f"{code}: {len(missing)} evidence file(s) cited but not uploaded - nothing was published: {'; '.join(missing)}. Check the upload output above, then re-run.")
    with open(f'{d}/report.html', 'w', encoding='utf-8', newline='') as h:
        h.write(s(report_html(title, code, item, res, map_, run, tester, date, guide_url)) + '\n')
    cells = {}
    md = report_md(title, code, item, res, map_, run, tester, date, guide_url, cells=cells, d=d)
    with open(f'{d}/report.md', 'w', encoding='utf-8', newline='') as h:
        h.write(md + '\n')
    pd = s(prev.get('doc'))
    if re.match(r'^https?://', pd, re.I) and '/d//' not in pd and s(prev.get('report')) in ('', rtype):
        doc_url = pd   # a re-run keeps the posted report
    elif not step_on('steps.test.report'):   # off on every route (testy, a direct finalize): report.md stays in the run folder, nothing published
        doc_url = ''
    else:   # human testing doc: per-row results + '<env> run'; else the report by key
        if x['h_doc']:
            with open(f'{d}/cells.json', 'w', encoding='utf-8') as h:
                json.dump(cells, h, indent=2, ensure_ascii=False)
            pa = [f'{d}/report.md', '--key', f"{x['pub_key']}:testing-doc", '--run', f'{d}/cells.json', '--run-id', run_key]
        else:
            pa = [f"{d}/report.{'html' if rtype == 'gdocs' else 'md'}", '--key', f"{x['pub_key']}:qa-report"]
        rc, o, oe = py_run(tool('devtools'), 'doc', f'{title} {code} - Test Results ({date})', pa[0], map_['folderId'] or d, '--type', rtype, *pa[1:], '--label', target)
        ot = ' '.join(o + oe)
        if not rc and o and not o[-1].startswith('devtools.py doc:'):   # the not-published notice is no report
            doc_url = o[-1].strip()
        elif m := re.search(r'(\S+) was uploaded but not shared', ot):
            warn(ot)
            doc_url = m.group(1)
        elif re.match(r'^https?://', pd, re.I):
            warn(f'report publish ({rtype}) failed - keeping the previous report {pd}: {ot}')
            doc_url = pd
        else:
            raise RuntimeError(f'report publish ({rtype}) failed and there is no previous report (nothing was posted to the tracker): {ot}')
    report_file = None if not doc_url or re.match(r'^https?://', doc_url, re.I) else doc_url   # a kept file is attached to the task
    # 3. tracker per subtask
    rh = results_hash(res.get('checks'))
    out = {'report': rtype, 'folderId': map_['folderId'], 'folderLink': map_['folderLink'], 'files': map_['files'], 'doc': doc_url, 'subtasks': [], 'watch': [],
           'resultsHash': rh if not no_tracker and (force or not prev or prev.get('resultsHash') == rh) else prev.get('resultsHash')}   # a kept record keeps its hash: -Check names the correction
    close_status = tr.get('closeStatus') or 'closed'
    is_local = s(item.get('localEnv') or run.get('localEnv'))
    bug_list = s(tr.get('list')) or s(setting('tracker.list', ''))
    can_create = bool(bug_list) or tt == 'none' or bool(mem(mem((vocab() or {}).get('trackers'), tt), 'listless'))
    nt_hold = [s(v) for v in L(setting('qa.holdCauses', [])) if v]
    known_bug = lambda c: bool(s(c.get('knownBug')).strip())

    def evidence(c):
        return ', '.join(f"[{s(e)}]({map_['files'][s(e)].get('link')})" if isinstance(map_['files'].get(s(e)), dict) else s(e) for e in L(c.get('evidence')) if e)

    def format_check(c, hid=''):   # bossy.py bugbrief parses '### <id> — <screen>' + '**Saw:**'; hid: the QA<n> item it became
        cause = f" (cause: {s(c.get('cause'))})" if c.get('cause') else ''
        src = f"check {code} {s(c.get('id'))}: " if hid else ''
        return (f"### {hid or s(c.get('id'))} — {s(c.get('screen'))}{' (flaky)' if c.get('flaky') else ''}\n**Steps:** {src}{s(c.get('what_was_done'))}\n\n**Saw:** {s(c.get('observed'))}{cause}\n\n"
                f"**Independent re-test:** {s(c.get('verify')) if c.get('verify') else 'not re-tested'}\n\n**Evidence:** {evidence(c) or 'none'}\n")

    def sibling_hold(tid):   # last item on a shared task decides; a retest supersedes the FAILs its only list names (K68r)
        h = {'fail': 0, 'notTested': 0, 'notTestedHold': 0, 'bugError': None, 'pending': 0, 'ntWhy': [], 'unproven': []}
        only = [s(v) for v in L(item.get('only')) if v]
        for c in [s(i.get('code')) for i in L(run.get('items')) if s(i.get('code')) != code]:
            fr = read_json(f'{run_dir}/{c}/finalize.json')
            r = next((t for t in L((fr or {}).get('subtasks')) if eq(t.get('id'), tid) and not t.get('noTracker')), None) if isinstance(fr, dict) else None
            if not r:
                continue
            sup = bool(item.get('retest')) and not any(i.get('retest') for i in L(run.get('items')) if s(i.get('code')) == c)
            h['fail'] += int(r.get('fail') or 0) if not sup else len([f for f in L(r.get('failIds')) if s(f) not in only]) if r.get('failIds') is not None and only else 0
            if sup:
                continue
            for k in ('notTested', 'notTestedHold', 'pending'):
                h[k] += int(r.get(k) or 0)
            old = [f"{r.get('notTested')} check(s), blocker not recorded: finalize -Code {c} again"] if int(r.get('notTested') or 0) else []   # a finalize.json from before ntWhy
            h['ntWhy'] += [f'{c}/{s(w)}' for w in L(r.get('ntWhy')) or old]
            h['unproven'] += [f'{c}/{s(u)}' for u in L(r.get('unproven'))]
            if r.get('bugError'):
                h['bugError'] = f"{c}: {r['bugError']}"
        return h
    def add_new_defects(st, defects):   # never a subtask (owner 2026-12-18): this feature -> QA<n> Items + one comment on the tested task; defect other -> one [Bug] each (bug_parent)
        if s(setting('process.qaResult.newDefect', 'items')) == 'none':
            return {'none': True}
        rel = take_lock('kit-bugs-' + paths.hash_text(run_dir.lower())[:16], 'qa.bugsLockSec')
        if not rel:
            from _kit.params import param
            raise RuntimeError(f"bugs.json of {run_dir} is locked by another finalize for {param('qa.bugsLockSec')} s (qa.bugsLockSec): re-run finalize -Code {code}")
        try:
            f = f'{run_dir}/bugs.json'
            m = read_json(f) if osp.exists(f) else {}
            done = dict((m if isinstance(m, dict) else {}).get('findings') or {})   # '<task>|<code>|<check>' -> its QA<n> item or [Bug] id: a re-run adds nothing twice

            def save():   # after each tracker write: a later failure never files it twice
                with open(f, 'w', encoding='utf-8') as h:
                    h.write(dumps({'findings': done}) + '\n')
            return file_findings(st, defects, done, save, {'code': code, 'title': title, 'date': date, 'report': md_link(doc_url), 'fmt': format_check,
                                                           'evidence': evidence, 'list': bug_list, 'owner': s(tr.get('owner')), 'can_create': can_create,
                                                           'bug': kind_prefix('bug'), 'try': try_say, 'parent': s(tr.get('parent'))})
        finally:
            rel()

    def set_failed_testing(rec, st):   # process.qaResult.fail: role (default) | reopen (inProgress) | none (status kept)
        qf = s(setting('process.qaResult.fail', 'role'))
        if qf == 'none':
            rec['keptOpen'] = 'process.qaResult.fail none: status kept'
            return
        if qf == 'reopen':
            ok = try_say(lambda: tracker.set_status(st['id'], 'inProgress', 'failed testing') or True, f"set {st['id']} inProgress (process.qaResult.fail reopen)")
            if ok is not None:
                rec.update(failedTesting=True, statusFallback='inProgress')
            else:
                rec['keptOpen'] = 'the tracker refused inProgress (see warning)'
            return
        sr = try_say(lambda: s(tracker.set_status(st['id'], 'failedTesting')), f"set {st['id']} failedTesting")
        if s(sr).startswith('SKIPPED') and 'has no failedTesting status' not in s(sr):
            rec['keptOpen'] = s(sr)[9:]   # not a role transition from where it is now
            return
        ok = True if sr is not None and 'has no failedTesting status' not in sr else None
        if ok:   # a parent and its subtasks follow one result (owner, 2026-11-19)
            try:
                tracker.clear_memo(st['id'])
                kids = L((tracker.get_task(st['id']) or {}).get('subtasks'))
            except Exception:
                kids = []
            for kid in kids:
                if kid.get('id') and tracker.status_is(s(kid.get('status')), ['promoted', 'inTest']):
                    try_say(lambda: tracker.set_status(kid['id'], 'failedTesting') or True, f"set subtask {kid['id']} failedTesting (its parent {st['id']} failed testing)")
        else:
            ok = try_say(lambda: tracker.set_status(st['id'], 'inProgress', 'failed testing, no failedTesting status') or True, f"set {st['id']} inProgress (fallback: no failedTesting status)")
            if ok is not None:
                rec['statusFallback'] = 'inProgress'
                try_say(lambda: tracker.add_comment(st['id'], format_doc('status-comment', {'event': 'no-failed-status'})), f"comment on {st['id']}")
        if ok is not None:
            rec['failedTesting'] = True
        else:
            rec['keptOpen'] = 'the tracker refused the failedTesting status (see warning)'

    def late_merges(st):   # the task's MRs merged after this item started and not deployed to its target before then
        from _kit import host
        from _kit.jsonio import read_tracking
        from pokey.lib.prepare import deploy_records
        m = re.match(r'^(\d{4}-\d{2}-\d{2}-\d{6})', leaf)
        t0 = dt.datetime.strptime(m.group(1), '%Y-%m-%d-%H%M%S').astimezone() if m else when((read_json(f'{run_dir}/run.json') or {}).get('started'))
        i0 = when(item.get('added')) if item.get('added') else min((dt.datetime.fromtimestamp(osp.getmtime(osp.join(r, f))).astimezone()
                                                                  for r, _, fs in os.walk(f'{d}/evidence') for f in fs), default=None)
        if i0 and (not t0 or i0 > t0):
            t0 = i0
        if not t0:
            return []
        trk = ((read_tracking().get('tasks') or {}).get(s(st['id'])) or {})
        refs = list(dict.fromkeys(v for v in re.split(r'[,\s]+', s(st.get('mrs'))) + [s(v) for v in L(trk.get('mrs'))] if re.match(r'^[\w./-]+!\d+$', v)))
        late, records = [], deploy_records()
        for ref in [r for r in refs if not deployed_before(r, target, t0, records)]:
            rp, iid = ref.split('!', 1)
            try:
                mr = host.invoke('mr.get', {'repo': host.host_project(rp, raw=True), 'n': iid}) or {}
            except Exception:
                mr = {}
            ma = when(mr.get('merged_at')) if isinstance(mr, dict) and mr.get('merged_at') else None
            if ma and ma > t0:
                late.append(ref)
        return late

    def resolve_outcome(rec, st, pend):
        others = [s(i.get('code')) for i in L(run.get('items')) if s(i.get('code')) != code and [t for t in L(i.get('subtasks')) if eq(t.get('id'), st['id'])]
                  and not osp.exists(f"{run_dir}/{s(i.get('code'))}/finalize.json")]
        if others:
            rec['waitingFor'] = others
            return
        if rec.get('late'):   # owner, 2026-11-19
            rec['keptOpen'] = f"status unchanged: {', '.join(rec['late'])} merged after this run started (a newer fix round): retest after their deploy"
            return
        if pend and not rec['fail']:   # an own FAIL decides now
            rec['keptOpen'] = f'{pend} check(s) pending in another lane'
            return
        if not rec['total']:   # 0 of 0 is not a pass
            rec['keptOpen'] = 'no check carries this task id (subtask_id)'
            return
        sib = sibling_hold(st['id'])
        if sib['pending'] and not (rec['fail'] + sib['fail']):
            rec['keptOpen'] = f"{sib['pending']} check(s) of a sibling item pending in another lane"
            return
        if is_local and not (rec['fail'] + sib['fail']) and (rec['notTested'] + sib['notTested']):   # local env: untested = ENV-FIX
            rec['keptOpen'] = f"local env {is_local}: {rec['notTested'] + sib['notTested']} check(s) not tested ({'; '.join(rec['ntWhy'] + sib['ntWhy'])}): ENV-FIX + pokey.py retest"
            return
        if not (rec['fail'] + sib['fail'] + sib['notTested']) and rec['undeployed'] and rec['undeployed'] == rec['notTested']:   # every MR N/A here: another product
            from pokey.lib.prepare import deployed_rows, other_target
            st_mrs = [v for v in re.split(r'[,\s]+', s(st.get('mrs'))) if re.match(r'^[\w./-]+!\d+$', v)]
            if st_mrs and other_target(deployed_rows(st_mrs, target)):
                rec['keptOpen'] = f"other product / target: {', '.join(st_mrs)} N/A on {target} (not undeployed): test it on its own target"
                return
        hold = int(rec['notTestedHold']) + int(sib['notTestedHold'])   # owner decides (close / retest)
        if rec['fail'] + sib['fail'] + rec['notTested'] + sib['notTested'] - hold:
            set_failed_testing(rec, st)
            return
        if hold:
            why = '; '.join(rec['ntWhy'] + sib['ntWhy'])   # each check's exact blocker, never only its cause class (owner 2026-12-07)
            rec['keptOpen'] = f'{hold} check(s) not tested, no developer can fix: {why}. Status kept, the owner decides'
            rec['decision'] = try_say(lambda: ' '.join(kit_cmd(
                'bossy', 'decide', 'ask', '-Run', leaf, '-Agent', f'qa-{code}', '-Item', st['id'], '-Task', st['id'],
                '-Question', nt_question(st['id'], hold, why, doc_url),
                '-Options', 'A: close it — testers see it done; the untested checks stay unproven', 'B: keep it open for a retest — it stays in test until the blockers above are fixed and a run covers those checks',
                '-Recommend', 'B', '-Context', f"the agent run could not test every check of {st['id']}; the rest passed")[1]), f"ask the owner about {st['id']}")
            return
        unp = [s(u) for u in L(rec.get('unproven'))] + sib['unproven']
        if unp:   # a standing FAIL is no pass: closing hid T4 X1 (testy-intest 2026-12-09)
            rec['keptOpen'] = f"unproven FAIL {', '.join(unp)} (verify inconclusive): watchy triage, then finalize -Force"
            return
        if orphans:   # never dropped
            rec['keptOpen'] = f"{len(orphans)} check(s) name no subtask of this item ({', '.join(dict.fromkeys(s(c.get('subtask_id')) or 'none' for c in orphans))}): fix their subtask_id, finalize again"
            return
        if rec.get('bugError') or sib['bugError']:   # never close while a defect is untracked
            rec['keptOpen'] = f"new defects have no Item or [Bug] task ({rec.get('bugError') or sib['bugError']})"
            return
        if rec.get('findings'):   # its own open work now: closes after the fix wave and a retest
            rec['keptOpen'] = f"QA findings {', '.join(rec['findings'])} are open Items on it: supervise ACT -> bugbrief fix wave, then a retest"
            return
        cs = try_say(lambda: s(tracker.set_status(st['id'], close_status)), f"close {st['id']}")
        if s(cs).startswith('SKIPPED'):
            rec.update(ownPassed=True, keptOpen=f'own checks passed; it closes with its last open subtask (rollup): {cs}')
        elif cs is not None:
            rec['closed'] = True
        else:
            rec['keptOpen'] = 'the tracker refused the close (see warning)'

    rel = take_lock('kit-finalize-' + paths.hash_text(run_dir.lower())[:16], 'qa.finalizeLockSec')   # one tracker step per run (siblings deadlocked)
    if not rel:
        from _kit.params import param
        raise RuntimeError(f"another finalize of {run_dir} held the tracker step for {param('qa.finalizeLockSec')} s (qa.finalizeLockSec): re-run finalize -Code {code}")
    save = lambda: write_atomic(fin, dumps(out))
    try:
        subs = L(item.get('subtasks'))
        dups = item.get('dups') if isinstance(item.get('dups'), dict) else {}
        known = [s(t.get('id')).lower() for t in subs] + [s(v).lower() for v in dups.values()]
        orphans = [c for c in checks if s(c.get('subtask_id')).lower() not in known and not eq(c.get('result'), 'PASS')] if len(subs) > 1 else []   # no subtask_id: an orphan too
        for st in subs:
            mine = [c for c in checks if eq(c.get('subtask_id'), st.get('id'))]
            if not mine and len(subs) == 1:
                mine = checks
            dup_of = s(mem(dups, s(st.get('id'))))   # run.json dups share the primary's checks
            if not mine and dup_of:
                mine = [c for c in checks if eq(c.get('subtask_id'), dup_of)]
            all_fails = [c for c in mine if eq(c.get('result'), 'FAIL')]
            known_fails = [c for c in all_fails if known_bug(c)]
            scoped = [(c, own_scope(c, mine, st)) for c in all_fails if new_defect(c)]
            scoped = [(c, why) for c, why in scoped if why]
            news = [c for c in all_fails if new_defect(c) and not any(c is o for o, _ in scoped)]
            unp = [c for c in news if is_unproven(c)]
            news = [c for c in news if not is_unproven(c)]
            own = [c for c in all_fails if (not new_defect(c) and not known_bug(c)) or any(c is o for o, _ in scoped)]
            for c, why in scoped:
                say(f"{st.get('id')}: {s(c.get('id'))} is the task's own failure ({why}): it fails the task, no [Bug]")
            nt_checks = [c for c in mine if eq(c.get('result'), 'NOT_TESTED')]
            nt, pend = len(nt_checks), cnt(mine, 'PENDING')
            pass_, oos = cnt(mine, 'PASS') + cnt(mine, 'PASS_WITH_NOTE'), cnt(mine, 'OUT_OF_SCOPE')
            rec = {'id': st.get('id'), 'pass': pass_, 'total': len(mine), 'fail': len(own), 'newDefects': len(news),
                   'known': [f"{s(c.get('id'))} -> {s(c.get('knownBug')).strip()}" for c in known_fails], 'notTested': nt, 'outOfScope': oos, 'pending': pend,
                   'bug': None, 'closed': False, 'failedTesting': False, 'notTestedHold': len([c for c in nt_checks if s(c.get('cause')) in nt_hold]),
                   'undeployed': len([c for c in nt_checks if s(c.get('cause')) == 'undeployed']), 'unproven': [c.get('id') for c in unp], 'failIds': [c.get('id') for c in own],
                   'ntWhy': nt_reasons(nt_checks)}   # the exact blockers: owner ask, keptOpen, comment (owner 2026-12-07)
            for u in unp:   # supervise reads watch: one WATCH + a watchy triage per unproven finding
                out['watch'].append({'id': u.get('id'), 'task': st.get('id'), 'screen': u.get('screen'), 'env': target, 'observed': u.get('observed')})
            prev_rec = next((t for t in L(prev.get('subtasks')) if eq(t.get('id'), st.get('id'))), None) if prev else None
            if no_tracker:
                if prev_rec and not prev_rec.get('noTracker'):   # a dry run never overwrites a posted record
                    out['subtasks'].append(prev_rec)
                    continue
                rec['noTracker'] = True
                out['subtasks'].append(rec)
                continue
            if prev_rec and (prev_rec.get('noTracker') or prev_rec.get('commentFailed')):   # failed comment: post again
                prev_rec = None
            if prev_rec and (prev_rec.get('closed') or prev_rec.get('failedTesting')):   # keep the first run's record
                out['subtasks'].append(prev_rec)
                continue
            rec['late'] = late_merges(st)
            if prev_rec:   # sibling re-run: re-resolve only
                rec['bug'], rec['findings'] = prev_rec.get('bug'), prev_rec.get('findings')
                rec['bugError'] = prev_rec.get('bugError') or ('new defects have no Item or [Bug] task' if news and not (rec['bug'] or rec['findings']) else None)
                out['subtasks'].append(rec)
                resolve_outcome(rec, st, pend)
                save()
                continue
            icon = '❌' if all_fails else '⚠️' if nt or pend else '✅'
            ids = lambda xs: [s(c.get('id')) for c in xs]   # formats/qa-result.json: one line; details live in the doc
            qa = {'icon': icon, 'retest': bool(item.get('retest')), 'env': target, 'date': date, 'pass': pass_, 'total': len(mine) - oos, 'fails': ids(own),
                  'untested': rec['ntWhy'], 'oos': oos or '', 'unproven': ids(unp), 'pend': pend or '', 'late': [s(v) for v in rec['late']],
                  'known': [f"{s(c.get('id'))} ({s(c.get('knownBug')).strip()})" for c in known_fails]}
            if news:
                b = try_say(lambda: add_new_defects(st, news), 'record the new defects (Items, [Bug])') or {}
                oth = [c for c in news if eq(c.get('defect'), 'other')]
                if b.get('none'):
                    qa.update(defects=ids(news), kept=True)
                elif b.get('items') is None or b.get('missing'):
                    rec['bugError'] = f"new defects {', '.join(b.get('missing') or ids(news))} not recorded (see warning)"
                    warn(f"{st.get('id')}: new defects {', '.join(b.get('missing') or ids(news))} have no Item or [Bug] - task kept open")
                if b.get('items'):
                    rec['findings'] = b['items']
                    qa['findings'] = b['items']
                if b.get('bugs'):
                    rec['bug'] = ', '.join(b['bugs'])
                    qa.update(defects=ids(oth), bug=rec['bug'])   # one link: the report
            if x['h_doc'] and task_doc_link(st.get('id')) is True:   # testing doc links live only in the description
                qa['inDoc'] = True
            else:
                qa['doc'] = doc_url
            try:
                text = format_doc('qa-result', qa)
            except Exception as e:   # one bad format never stops the other subtasks
                warn(f"{st.get('id')}: qa-result format failed: {e}")
                text = f"{icon} {pass_} of {len(mine) - oos} checks pass. Screenshots and evidence: {doc_url}"
            if not step_on('steps.test.comment'):   # no result comment or attachment; the status rule below still runs
                posted = rec['commentOff'] = True
            elif report_file:
                posted = try_say(lambda: tracker.attach_or_link(st['id'], report_file, text, 'qa-result', doc_url) or True, f"post the report on {st.get('id')}")
            else:   # edits the last result comment
                posted = try_say(lambda: tracker.set_comment(st['id'], 'qa-result', text) or True, f"comment on {st.get('id')}")
            out['subtasks'].append(rec)
            if not posted:   # comment failed: post next run
                rec.update(commentFailed=True, keptOpen='the results comment was not posted (see warning): re-run finalize')
                save()
                continue
            save()
            resolve_outcome(rec, st, pend)
            save()
        save()
        # 4. indexes (STATE.md) spare re-reading tracker / run folder; tested = results.json time (prepare compares deploys with it)
        rp = osp.join(d, x.get('results') or 'results.json')
        tested_at = dt.datetime.fromtimestamp(osp.getmtime(rp)).astimezone().isoformat() if osp.isfile(rp) else ''
        for r in [r for r in out['subtasks'] if r.get('id')]:
            er = {'env': target, 'run': leaf, 'code': code, 'pass': int(r.get('pass') or 0), 'fail': int(r.get('fail') or 0), 'notTested': int(r.get('notTested') or 0),
                  'pending': int(r.get('pending') or 0), 'tested': tested_at, 'failIds': L(r.get('failIds')), 'bug': s(r.get('bug')), 'doc': doc_url, 'at': paths.kit_stamp()}
            try:
                update_task_index(s(r['id']), lambda t, er=er: t.update(envRuns=[e for e in L(t.get('envRuns')) if not (e.get('run') == leaf and e.get('code') == code)] + [er]))
            except Exception as e:
                warn(f"task index {r['id']}: {e}")
        rix = osp.join(run_dir, 'index.json')
        try:
            with locked(rix):
                ri = read_state(rix) or {'run': leaf, 'env': target, 'items': {}}
                if not isinstance(ri.get('items'), dict):
                    ri['items'] = {}
                ri['items'][code] = {'tasks': [r.get('id') for r in out['subtasks']], 'doc': doc_url, 'pubKey': x['pub_key'],
                                     'pass': sum(int(r.get('pass') or 0) for r in out['subtasks']), 'fail': sum(int(r.get('fail') or 0) for r in out['subtasks']), 'at': paths.kit_stamp()}
                write_state(rix, ri)
        except Exception as e:
            warn(f'run index {rix}: {e}')
    finally:
        rel()
    return out
