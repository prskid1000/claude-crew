"""pokey finalize: publish one test package (evidence upload, report, tracker per subtask by the result rule, QA findings Items, [Bug] tasks, indexes);
re-run safe. Usage: verb `finalize` (pokey.py VERBS). Ends EXIT=<n> (a crash prints EXIT=1 first).
Exit codes: 0 ok · 1 check failed, publish refused, crash · 2 usage (cli.stop; EXIT=2 last).
Sections: L19-281 helpers · L284-331 evidence · L334-524 guards · L527-751 check · L754-860 entry · L863-1267 publish"""
import contextlib, datetime as dt, getpass, io, json, os, os.path as osp, re, shlex, shutil, sys, time

from _kit import cli, paths
from _kit.cli import aliases
from _kit.steps import step_on
from _kit.jsonio import dumps, read_json, read_text, write_atomic
from pokey.lib.report import (EVIDENCE_EXT, EVIDENCE_NAME, KIT_CAUSED_FIX, NT_MIN_WORDS, kit_caused_fails, note_full, nt_question, nt_reasons, nt_vague, pass_says_nt, ps as s, report_html, report_md, task_link,
                              verify_file, verify_status)

POKEY_PY = osp.join(paths.KITLIB, 'pokey', 'pokey.py')
CODE_EXT = r'\.(mjs|cjs|js|jsx|ts|tsx|java|kt|ps1|py|sh)$|\s'
NEW = ('new', 'other')   # defect classes outside the task's own behaviour: new = this feature (a QA<n> Item on the task), other = another feature (a [Bug], bug_parent)


# ---- helpers: former-shell-shaped values, warnings, kit commands, named locks
def L(v):
    """@($x): None -> [], a list as is, else [it]."""
    return [] if v is None else v if isinstance(v, list) else [v]


def eq(a, b):
    """former-shell -eq on two strings: case-insensitive."""
    return s(a).lower() == s(b).lower()


def warn(msg):
    print(f'WARNING: {msg}', file=sys.stderr)
    sys.stderr.flush()


def with_seats(data, seats):
    """data_created plus the run's seat lines ('seat login <name> ...') whose login no row names as a whole word."""
    words = set(re.findall(r'[\w@+-]+(?:\.[\w@+-]+)*', ' '.join(map(s, data))))
    return data + [x for x in seats if x.split()[2] not in words]


def key_area(tasks, key_of=None):
    """The first tested task's naming key as its area '<P>-<A>' (WEB-ORD-12 -> WEB-ORD): a new [Bug]'s key; none: ''."""
    from pokey.lib.common import task_key
    for t in tasks:
        if t and (m := re.match(r'^([A-Z]{2,6}-[A-Z]{2,6})-\d', s((key_of or task_key)(s(t))))):
            return m.group(1)
    return ''


def is_unproven(c):
    """A FAIL whose verify is inconclusive and that names no request: a WATCH (watchy triage), never a [Bug]; it holds the close."""
    return bool(re.match(r'^inconclusive\b', verify_status(c.get('verify')), re.I)) and not re.search(
        r'\b(?:GET|POST|PUT|PATCH|DELETE)\s+(?:https?:|/)|https?://\S|(?:^|[\s(`\'"])/[\w.{}:-]+/', f"{s(c.get('what_was_done'))} {s(c.get('observed'))}")


def own_scope(c, checks, task=None):
    """A `defect: new` FAIL inside the tested task's own scope -> why, else '': it fails the task, never a [Bug] child (owner 2026-12-10):
    it names a sibling check's pipeline, the task's MR (no MRs: a sibling's), or its observed repeats the task's title (4+ words).
    A shared screenshot does not (most new defects are seen during a planned check); an unproven one stays a WATCH.
    checks: the task's checks (publish's `mine`); task: the run item's subtask record {name, mrs}."""
    from _kit.config import setting
    if is_unproven(c):
        return ''
    task, nd_rx = task if isinstance(task, dict) else {}, s(setting('qa.newDefectIdRx', ''))
    planned = lambda o: s(o.get('defect')).lower() not in NEW and (bool(s(o.get('defect'))) or not nd_rx or not re.search(nd_rx, s(o.get('id')), re.I))
    peers = [o for o in L(checks) if o is not c and planned(o)]
    refs = lambda t: ({f'pipeline {n}' for n in re.findall(r'(?i)\bpipelines?(?:\s*#\s*|\s+|/)(\d{4,})', t)}   # one key per way of writing it
                      | {f'{p.lower()}!{n}' for p, n in re.findall(r'(?!\d+/merge_requests/)([\w.-]+)(?:!|/(?:-/)?merge_requests/)(\d+)', t)})
    mine, task_mrs = refs(f"{s(c.get('screen'))} {s(c.get('what_was_done'))}"), refs(' '.join(s(m) for m in L(task.get('mrs'))))
    for o in peers:   # a sibling's MR list may name other tasks' MRs: only its pipeline counts, unless the task lists no MR
        hit = sorted(r for r in mine & refs(f"{s(o.get('screen'))} {s(o.get('what_was_done'))}") if r.startswith('pipeline') or not task_mrs)
        if hit:
            return f"{hit[0]} is check {s(o.get('id'))}'s"
    hit = sorted(mine & task_mrs)
    if hit:
        return f"{hit[0]} is the task's MR"
    title = lambda t: re.sub(r'\s+', ' ', re.sub(r'^\s*\[[^\]]*\]\s*', '', s(t))).strip().lower()
    tn = title(re.split(r' [—-] ', s(task.get('name')), maxsplit=1)[0])
    if len(tn.split()) >= 4 and tn in title(c.get('observed')):
        return "it repeats the task's title"
    return ''


def new_defect(c):
    """A defect publish files apart from the task (QA<n> Item or [Bug]): defect new / other (own: never), no class: an id matching
    qa.newDefectIdRx; a knownBug never."""
    from _kit.config import setting
    if s(c.get('knownBug')).strip():
        return False
    if s(c.get('defect')).lower() in (*NEW, 'own'):
        return s(c.get('defect')).lower() in NEW
    rx = s(setting('qa.newDefectIdRx', ''))
    return bool(rx) and bool(re.search(rx, s(c.get('id')), re.I))


def result_counts(checks, is_new=None, tasks=None):
    """'PASS 7 · FAIL 1 (X1) · unproven X1': what a publish counts; ids for every result but a pass; an own-scope `new` counts as FAIL
    (tasks: the run item's subtasks; each check's task and its checks picked as publish picks `mine`)."""
    is_new = is_new or new_defect
    ts = [t for t in L(tasks) if isinstance(t, dict)]
    task_of = lambda c: next((t for t in ts if eq(t.get('id'), c.get('subtask_id'))), ts[0] if len(ts) == 1 else None)
    mine_of = lambda c: [o for o in L(checks) if eq(o.get('subtask_id'), (task_of(c) or {}).get('id'))] or (L(checks) if len(ts) <= 1 else [])
    scope = lambda c: own_scope(c, mine_of(c), task_of(c))
    new = lambda c: is_new(c) and not scope(c)
    by = {}
    for c in L(checks):
        by.setdefault(s(c.get('result')).upper() or '?', []).append(s(c.get('id')))
    unp = [s(c.get('id')) for c in L(checks) if eq(c.get('result'), 'FAIL') and new(c) and is_unproven(c)]
    own = [f"{s(c.get('id'))} ({scope(c)})" for c in L(checks) if eq(c.get('result'), 'FAIL') and is_new(c) and not new(c)]
    return ' · '.join([f"{k} {len(v)}" + ('' if k.startswith('PASS') else f" ({', '.join(v)})") for k, v in by.items()]
                      + ([f"unproven {', '.join(unp)} (holds the close)"] if unp else [])
                      + ([f"own scope {'; '.join(own)}: fails the task, no [Bug]"] if own else []))


def qa_items(desc, checks, done, key, code, evidence=lambda c: ''):
    """Item lines for same-feature QA findings not yet in done (bugs.json: key(check) -> QA<n>, filled here); numbers go on from
    the task's highest QA<n> (owner 2026-12-18: an Item on the task, never a subtask)."""
    cut = lambda v, n=140: (lambda t: t if len(t) <= n else t[:n - 1] + '…')(re.sub(r'\s+', ' ', s(v)).strip())
    n, add = max([int(v) for v in re.findall(r'\bQA(\d+)\b', s(desc))] + [0]), []
    for c in [c for c in checks if not done.get(key(c))]:
        n += 1
        done[key(c)] = f'QA{n}'
        add.append(f"QA{n} (QA findings): {cut(c.get('screen'), 60)} · check {code} {s(c.get('id'))} · steps: {cut(c.get('what_was_done'))} · saw: "
                   f"{cut(c.get('observed'))} · evidence: {evidence(c) or 'none'}")
    return add


def bug_parent(tid, routed=''):
    """A new [Bug]'s parent (owner 2026-12-21): the found-on task's open parent, else the run's routed open task in its area
    (run.json tracker.parent, from runSettings), else top-level -> (id, name, why, its list) | ('', '', '', '')."""
    from _kit import tracker
    def open_(i):
        try:
            t = tracker.get_task(i) or {}
        except Exception:
            return {}
        return t if t.get('name') and not tracker.status_is(s(t.get('status')), 'closed') else {}
    try:
        up = s((tracker.get_task(tid) or {}).get('parent'))
    except Exception:
        up = ''
    for i, why in ((up, f'the parent of {tid}'), (s(routed), 'the run routes this area there')):
        t = open_(i) if i and i != tid else {}
        if t and (i == up or not tracker.hook('task_key')(t) or tracker.hook('same_area')(t, tid)):   # a routed task with no kit key: the run's word
            return i, s(t['name']), why, s(t.get('list'))
        if t:
            warn(f'bug_parent: routed {i} is outside the area of {tid}: a top-level [Bug]')
    return '', '', '', ''


def file_findings(st, defects, done, save, x):
    """One task's new defects (owner 2026-12-18, never a subtask): this feature -> QA<n> Items + one comment on the task (a defect whose
    signature is already one of its Items: that Item); defect other -> one [Bug] each under bug_parent (none: top-level), linked by a comment
    -> {items, bugs, missing}. x: code, title, date, report (md link), fmt (format_check), evidence, list, owner, can_create, bug (its prefix),
    try (try_say), parent (run.json tracker.parent)."""
    from _kit import tracker
    from _kit.jsonio import read_state, update_task_index
    tid, code = s(st['id']), x['code']
    sid = lambda c: f"{tid}|{code}|{s(c.get('id'))}"
    same, other = [c for c in defects if not eq(c.get('defect'), 'other')], [c for c in defects if eq(c.get('defect'), 'other')]
    if other and not x['can_create']:
        raise RuntimeError('no tracker list for a [Bug] in another feature (tracker.list)')
    if same:
        tracker.clear_memo(tid)
        t = tracker.get_task(tid) or {}
        if not t.get('name'):
            raise RuntimeError(f'QA findings: task {tid} not read: re-run finalize')
        sigs = dict((read_state(paths.task_file(tid)) or {}).get('qaSigs') or {})   # a retest's same defect: its open Item, never a second one
        for c in [c for c in same if not done.get(sid(c))]:
            hit = next((sigs[g] for g in tracker.defect_sigs(c) if g in sigs), None)
            if hit:
                done[sid(c)] = hit
        add = qa_items(t.get('description'), same, done, sid, code, x['evidence'])
        if add:
            from crafty.lib.tracker_verb import add_scope
            add_scope(tid, add)
            save()
            update_task_index(tid, lambda y: y.setdefault('qaSigs', {}).update({g: done[sid(c)] for c in same for g in tracker.defect_sigs(c)}))
        head = f"QA findings: run {x['title']}, package {code}"
        x['try'](lambda: tracker.set_comment(tid, 'qa-findings', f"{head}\n\nItems {', '.join(done[sid(c)] for c in same)} on this task ({x['date']}) · "
                                             f"**Results report:** {x['report']}\n\n" + '\n'.join(x['fmt'](c, done[sid(c)]) for c in same), heading=head), f'QA findings comment on {tid}')
    tl = task_link(tid) if other else ''
    found = f"[{s(st.get('name'))}]({tl})" if tl else f"{s(st.get('name'))} ({tid})"
    cut = lambda v, n: (lambda t: t if len(t) <= n else t[:n - 1] + '…')(re.sub(r'\s+', ' ', s(v)).strip())
    todo = [c for c in other if not done.get(sid(c))]
    pid, pname, pwhy, plist = bug_parent(tid, x.get('parent')) if todo else ('', '', '', '')   # a subtask lives in its parent's list

    def move(bid, to):   # the same verb as crafty.py tracker move -Parent; a failed move stays in bugs.json ('move|<bug>') for the next finalize
        done['move|' + bid] = to
        save()
        if x['try'](lambda: tracker.move_task(bid, parent=to) or True, f'put {bid} under {to}'):
            done.pop('move|' + bid)
            save()
    for k in [k for k in done if k.startswith('move|')]:
        move(k[5:], done[k])
    for c in todo:
        sg, md = tracker.defect_sigs(c), x['fmt'](c)
        r = tracker.add_ask_bug('', 'qa-' + paths.hash_text(sg[0] if sg else md)[:12], f"{x['bug']} {cut(c.get('screen'), 80)}",
                                [f"QA run **{x['title']}** ({x['date']}) found it while testing {found}: {x['report']}"]
                                + ([f"**Parent:** {pname} ({pid}), {pwhy}"] if pid else []),
                                [{'label': f"{code} {s(c.get('id'))}", 'sig': sg, 'md': md, 'group': ''}], list_id=x['list'], assignee=x['owner'],
                                area=key_area([tid]), top=True, home=pid, home_list=plist) or {}
        if r.get('id'):
            done[sid(c)] = s(r['id'])
            save()
            if pid and r.get('action') == 'created':   # an appended collector stays where it is
                move(s(r['id']), pid)
            x['try'](lambda: tracker.add_comment(tid, f"QA run {x['title']} ({x['date']}): {code} {s(c.get('id'))} is in another feature: {r.get('url') or r['id']}"),
                     f"link {r['id']} on {tid}")
    return {'items': list(dict.fromkeys(done[sid(c)] for c in same)), 'bugs': list(dict.fromkeys(done[sid(c)] for c in other if done.get(sid(c)))),
            'missing': [s(c.get('id')) for c in other if not done.get(sid(c))]}


def results_hash(checks):
    """What decides a publish (result, class, known bug, cause, unproven): changed since the publish = a correction -Force publishes."""
    return paths.hash_text(json.dumps([[*(s(c.get(k)) for k in ('id', 'result', 'defect', 'knownBug', 'subtask_id', 'cause')), is_unproven(c)]
                                       for c in L(checks)]))[:16]


def say(*lines):
    for x in lines:
        print(x)
    sys.stdout.flush()


def py_run(script, *args, timeout=900):
    """& (Get-Python) -X utf8 <kit script> args -> (rc, stdout lines, stderr lines)."""
    from _kit.proc import python_exe, run_exe
    r = run_exe(python_exe(), ['-X', 'utf8', script, *map(str, args)], timeout=timeout)
    return r.code, (r.out or '').splitlines(), (r.err or '').splitlines()


def tool(name):
    return osp.join(paths.KITLIB, *{'devtools': ('crafty', 'devtools.py'), 'kitbag': ('bossy', 'kitbag.py')}[name])


def human_doc_on(h_doc_file):
    """Results go into the human testing doc only while it is published and its process doc is on; else the run report (qa-report)."""
    from pokey.lib.common import process_docs
    return osp.exists(h_doc_file) and 'testing-doc' in {d['key'] for d in process_docs()}


def take_lock(name, key):
    """[Threading.Mutex] Global\\<name> (the one pokey.py takes; Windows), else a file lock; waits <key> s -> release fn | None."""
    from _kit.params import add_elapsed, param
    sec, t0, rel = float(param(key) or 60), time.monotonic(), None
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        h = k32.CreateMutexW(None, False, 'Global\\' + name)
        if k32.WaitForSingleObject(h, int(sec * 1000)) in (0, 0x80):   # WAIT_ABANDONED: ours now
            rel = lambda: (k32.ReleaseMutex(wintypes.HANDLE(h)), k32.CloseHandle(wintypes.HANDLE(h)))
        else:
            k32.CloseHandle(wintypes.HANDLE(h))
    else:
        from _kit.locks import locked
        cm = locked(osp.join(paths.kit_path('cache', create=True), name), stale=max(sec - 10, 1))
        with contextlib.suppress(TimeoutError):
            cm.__enter__()
            rel = lambda: cm.__exit__(None, None, None)
    el = time.monotonic() - t0
    if not rel or el >= 1:   # an uncontended lock says nothing
        add_elapsed(key, el, failed=not rel)
    return rel


def when(v):
    """[datetimeoffset] of an ISO stamp (naive = local) | None."""
    with contextlib.suppress(Exception):
        t = v if isinstance(v, dt.datetime) else dt.datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        return t if t.tzinfo else t.astimezone()
    return None


def deployed_before(ref, target, t0, records):
    """A deploy-log record (its mrs or batch, prepare.last_deploy) put the MR ref on target before t0."""
    from pokey.lib.prepare import last_deploy
    return last_deploy(ref, target, [o for o in records if (when(o.get('at')) or t0) < t0]) is not None


# ---- evidence: copy cited files in, verify files, renames, the file list
def _gather(d, run_dir, code, res, check, results):
    """Evidence lists cleaned and found -> (v_text, v_changed, lost, renamed, remap, files)."""
    v_text = {}
    for c in L(res.get('checks')):
        if vf := verify_file(code, c):
            v_text[vf] = f"{s(c.get('id'))} — {s(c.get('screen'))}: independent re-test and note audit\n\n" + '\n\n'.join(s(c.get('verify')).split(' | ')) + '\n'
    v_changed = []
    if not check:   # re-uploaded in step 1
        os.makedirs(f'{d}/evidence', exist_ok=True)
        for vf, t in v_text.items():
            p = f'{d}/evidence/{vf}'
            if osp.exists(p) and (read_text(p) or '') != t:
                v_changed.append(vf)
            with open(p, 'w', encoding='utf-8', newline='') as h:
                h.write(t)
    lost, remap = [], {}
    ren = read_json(f'{d}/evidence-renames.json')
    renamed = {str(k): s(v) for k, v in ren.items()} if isinstance(ren, dict) else {}
    ren_ci = {k.lower(): v for k, v in renamed.items()}
    have = lambda n: osp.exists(f'{d}/shots/{n}') or osp.exists(f'{d}/evidence/{n}')
    for c in L(res.get('checks')):
        ev = []
        for e in L(c.get('evidence')):
            if not e or re.search(CODE_EXT, s(e), re.I):
                continue
            e = s(e)
            leaf = re.split(r'[\\/]', e)[-1]
            nw = ren_ci.get(leaf.lower())
            if nw and not have(leaf) and have(nw):
                remap[leaf], leaf = nw, nw
            if not have(leaf):
                src = e if osp.isabs(e) and osp.exists(e) else osp.join(d, e) if osp.exists(osp.join(d, e)) else next(
                    (osp.join(r, f) for r, _, fs in os.walk(run_dir) for f in fs if f.lower() == leaf.lower()), None)
                if not src:
                    lost.append((c, leaf))
                elif not check:
                    shutil.copyfile(src, f'{d}/evidence/{leaf}')
            ev.append(leaf)
        c['evidence'] = list(dict.fromkeys(ev))
    files = []
    for sub in ('shots', 'evidence'):
        p = f'{d}/{sub}'
        for n in sorted(os.listdir(p)) if osp.isdir(p) else []:
            fp = osp.join(p, n)
            if osp.isfile(fp) and not n.lower().startswith('tmp') and re.match(EVIDENCE_EXT, osp.splitext(n)[1], re.I):
                files.append({'name': n, 'path': osp.abspath(fp), 'dir': sub, 'size': osp.getsize(fp)})
    return v_text, v_changed, lost, renamed, remap, files


# ---- guards: prose, known bugs, human doc gaps, screenshots
def _quiet(fn, *a, **k):
    with contextlib.redirect_stderr(io.StringIO()):   # 3>$null
        return fn(*a, **k)


def _prose(x, files, v_text):
    from _kit.os_ import prose_check
    lm = {'folderLink': x['d'], 'files': {n: {'link': n} for n in [f['name'] for f in files] + list(v_text) if n}}
    md = report_md(x['title'], x['code'], x['item'], x['res'], lm, x['run'], '-', x['date'], None, d=x['d'])
    # link lists are not prose; the H1 = the lead's run title: a tester cannot fix it; tracker task names are quoted
    mp = md.split('\n## Evidence index')[0] + '\n## Evidence index\nn/a — a file list, not prose'
    mp = re.sub(r'\A# [^\n]*', '', re.sub(r'(?m)^\*\*Evidence:\*\* .*$', '', mp))
    for tn in [re.sub(r'\r?\n', ' ', s(st.get('name')).replace('|', '\\|')).strip() for st in L(x['item'].get('subtasks'))]:
        if tn:
            mp = mp.replace(f'| {tn} |', '| |')
    qa = list(_quiet(prose_check, 'qa-report', text=mp))
    return list(_quiet(prose_check, 'result-note', path=x.get('rpath') or osp.join(x['d'], x['results']))) + qa + _prose_where(mp, qa)


def prose_findings(x, files, v_text, fit=True):
    """The one prose verdict results patch and finalize -Check share: judged on the notes as -FixNames fits them (kitbag.py notes_fit on a
    temp copy) -> (findings, FIT lines); fit=False: the file is already fitted (-FixNames ran)."""
    found = _prose(x, files, v_text)
    if not fit or not any(re.search(r'\]\.(observed|what_was_done) "', f) for f in found):   # nothing to fit: no second pass
        return found, []
    tmp = osp.join(paths.kit_path('tmp', create=True), f'pokey-fit-{os.getpid()}-{time.monotonic_ns()}')
    try:
        rp, ev = osp.join(tmp, x['results']), osp.join(tmp, 'evidence')
        os.makedirs(tmp)
        write_atomic(rp, json.dumps(x['res'], ensure_ascii=False))
        fits = [ln for ln in py_run(tool('kitbag'), 'prose', '--kind', 'result-note', rp, '--fit', ev, '--code', x['code'])[1] if ln.startswith('FIT ')]
        if not fits:
            return found, []
        return _prose({**x, 'res': read_json(rp), 'rpath': rp}, files + [{'name': n} for n in os.listdir(ev)], v_text), fits
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


PROSE_FIELD = {'Steps': 'what_was_done', 'Saw': 'observed', 'Independent re-test': 'verify'}


def _prose_where(mp, found, top=5):
    """A report over a words / bullets cap names its largest parts (check, results.json field, words): the lead cuts those, not a guess."""
    sent = []   # an over-long sentence: its report line and section (the finding holds only its first 60 chars)
    for f in found:
        m = re.search(r'a sentence of (\d+) words \(max \d+\): (.*?)(?:\.\.\.)?$', f)
        w = re.findall(r'\w+', m.group(2)[:30]) if m else []   # a table cell's excerpt lost its backticks, links and <br>: match on the words
        if m and (at := mp.find(m.group(2))) < 0 and w and (hit := re.search(r'\W*'.join(map(re.escape, w)), mp)):
            at = hit.start()
        if m and at >= 0:
            head = re.findall(r'(?m)^#{2,3} (.*)$', mp[:at])
            sent.append(f"sentence of {m.group(1)} words at report line {mp.count(chr(10), 0, at) + 1}" + (f" ({head[-1].split(' — ')[0].strip()})" if head else ''))
    if not any(re.search(r': \d+ (words|bullets) \(max', f) for f in found):
        return sent
    parts, notes, fi = [], [], 0
    for sec in mp.split('\n## ')[1:]:
        title, _, body = sec.partition('\n')
        if title.strip() == 'Failures in detail':
            for blk in body.split('\n### ')[1:]:
                head, _, rest = blk.partition('\n')
                fw = [(len(v.split()), PROSE_FIELD[f]) for f, v in re.findall(r'\*\*(Steps|Saw|Independent re-test):\*\* (.*)', rest)]
                parts.append((sum(n for n, _ in fw), f"{head.split(' — ')[0].strip()} " + ' + '.join(f'{k} {n}' for n, k in fw if n)))
        elif title.strip() == 'Notes':
            for ln in re.findall(r'(?m)^[-*] (.*)$', body):
                m = re.match(r'\*\*([^*]+)\*\* re-test / note audit: ', ln)
                notes.append(f'{m.group(1)} verify' if m else f'findings[{fi}]')
                fi += 0 if m else 1
                parts.append((len(ln.split()), f'Notes {notes[-1]}'))
    out = [f"largest: {'; '.join(f'{t} ({n} words)' for n, t in sorted(parts, key=lambda p: -p[0])[:top])}"] if parts else []
    return out + ([f"Notes bullets ({len(notes)}): {', '.join(notes)}"] if any(f.startswith('Notes:') for f in found) else []) + sent


def _prose_run(run_dir):
    from _kit.os_ import prose_check
    return [f for pf in (f'{run_dir}/run.json', f'{run_dir}/bugs.json') if osp.exists(pf) for f in _quiet(prose_check, 'result-note', path=pf)]


def prose_now(run_dir, code, results='results.json'):
    """results patch: prose_findings on the file as -Check -FixNames judges it, early -> (findings, FIT lines); no run.json or item: ([], [])."""
    run, d = read_json(f'{run_dir}/run.json'), osp.join(run_dir, code)
    item = next((i for i in L((run or {}).get('items') if isinstance(run, dict) else None) if isinstance(i, dict) and s(i.get('code')) == code), None)
    res = read_json(osp.join(d, results))
    if not item or not isinstance(res, dict):
        return [], []
    ev = osp.join(d, 'evidence')
    files = [{'name': n} for n in sorted(os.listdir(ev))] if osp.isdir(ev) else []
    x = {'d': d, 'code': code, 'item': item, 'res': res, 'run': run, 'results': results, 'date': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d'),
         'title': s(run.get('title')) or osp.basename(run_dir)}
    return prose_findings(x, files, {})


def prose_caps():
    """'result-note <limits> · qa-report <limits>' (kitbag.py prose --kinds): a refusal names the caps the next patch must fit (tidy-27: 64 refusals)."""
    try:
        lim = json.loads('\n'.join(py_run(tool('kitbag'), 'prose', '--kinds', '--json', timeout=60)[1]) or '{}')   # param-ok: hang bound
    except ValueError:
        return ''
    return ' · '.join(f'{k} {lim[k]}' for k in ('result-note', 'qa-report') if isinstance(lim, dict) and lim.get(k))


def _known_bad(item, checks):
    """knownBug: a FAIL already tracked by another OPEN task (an untracked defect must never close a task)."""
    from _kit import tracker
    tested = [s(st.get('id')).strip().lstrip('#').lower() for st in L(item.get('subtasks'))]
    out = []
    for c in checks:
        kb = s(c.get('knownBug')).strip()
        if not kb:
            continue
        try:
            kt = tracker.get_task(kb) or {}
        except Exception:
            kt = {}
        cid = s(c.get('id'))
        if not eq(c.get('result'), 'FAIL'):
            out.append(f"{cid}: knownBug {kb} on a {s(c.get('result'))} check (FAIL only)")
        elif eq(c.get('defect'), 'own'):
            out.append(f'{cid}: knownBug {kb} with defect own (pick one)')
        elif kb.lstrip('#').lower() in tested:
            out.append(f'{cid}: knownBug {kb} is a tested task (its own failure: defect own)')
        elif not s(kt.get('name')).strip():
            out.append(f'{cid}: knownBug {kb} not found in the tracker')
        elif tracker.status_is(s(kt.get('status')), 'closed') or eq(kt.get('status'), 'closed'):
            out.append(f'{cid}: knownBug {kb} is closed (reopen it, or defect new)')
    return out


def _doc_gaps(x):
    """Human doc rows neither this run nor an earlier published run covers (devtools.py docgaps)."""
    if not x['h_doc']:
        return []
    from _kit.os_ import new_temp_file
    extra = []
    if x['results'] != 'results.json' and osp.exists(osp.join(x['d'], 'results.json')):   # a scoped retry: results.json covers the rest
        extra = L((read_json(osp.join(x['d'], 'results.json')) or {}).get('checks'))
    gc = {}
    for c in L(x['res'].get('checks')) + extra:
        if isinstance(c, dict) and s(c.get('id')).lower() not in {k.lower() for k in gc}:
            gc[s(c.get('id'))] = {'result': s(c.get('result')), 'case': s(c.get('case')), 'screen': s(c.get('screen'))}
    gf = new_temp_file('.json')
    with open(gf, 'w', encoding='utf-8') as h:
        json.dump(gc, h, ensure_ascii=False)
    try:
        rc, out, err = py_run(tool('devtools'), 'docgaps', '--key', f"{x['pub_key']}:testing-doc", '--run', gf, '--run-id', x['run_key'])
    finally:
        with contextlib.suppress(OSError):
            os.remove(gf)
    if rc:
        raise RuntimeError(f"devtools.py docgaps failed (exit {rc}): {' | '.join((out + err)[-3:])}")
    return [ln.strip() for ln in out if ln.strip()]


def _no_shot(x):
    """Human doc checks run from the UI need a screenshot each; a 'No UI trigger' row may take a .log; JSON alone = API-only."""
    if not x['h_doc']:
        return []
    rec = read_json(x['h_doc_file'])
    rounds = L(rec.get('rounds')) if isinstance(rec, dict) else []
    body = s(rounds[-1].get('body')) if rounds and isinstance(rounds[-1], dict) else ''
    rows, no_ui, in_cases = set(), set(), False
    for ln in re.split(r'\r?\n', body):
        if not re.match(r'^\s*\|', ln):
            in_cases = False
            continue
        if re.match(r'^\s*\|\s*#\s*\|', ln) and re.search(r'\|\s*Result\s*\|', ln, re.I):
            in_cases = True
            continue
        if in_cases and (m := re.match(r'^\s*\|\s*([^|\s]+)\s*\|(.*)', ln)) and not re.match(r'^[-:]+$', m.group(1)):
            rows.add(m.group(1).lower())
            if re.match(r'^\s*\**No UI trigger', m.group(2), re.I):
                no_ui.add(m.group(1).lower())
    out = []
    for c in L(x['res'].get('checks')):
        if s(c.get('result')).upper() not in ('PASS', 'PASS_WITH_NOTE', 'FAIL'):
            continue
        ev = [s(e) for e in L(c.get('evidence')) if e]
        if [e for e in ev if re.search(r'\.(png|jpe?g)$', e, re.I)]:
            continue
        sm = re.match(r'^\s*([A-Za-z]*\d+[a-z]?)\b', s(c.get('screen')), re.I)
        sc = [r.lower() for r in [s(c.get('id'))] + re.split(r'[\s,;]+', s(c.get('case'))) + ([sm.group(1)] if sm else []) if r]
        if not [r for r in sc if r in rows]:
            continue
        if [r for r in sc if r in no_ui] and [e for e in ev if re.search(r'\.log$', e, re.I)]:
            continue
        out.append(s(c.get('id')) + (' (API-only evidence: run it from the UI, keep the JSON that action caused as extra)' if [e for e in ev if re.search(r'\.json$', e, re.I)] else ''))
    return out


GAP_WHY = ('human testing doc row(s) neither this run nor an earlier published run covers (each row\'s Result / Evidence comes from the checks with its id, '
           '"case": "<row id>" or a screen starting with it): give those checks the row id, or add a NOT_TESTED check per row with cause and env_fix')


# ---- check: -Check / -FixNames (names, notes, untested blockers, scope, screenshots, doc rows, prose, upload dry run)
def _standard_namer(code, checks, files):
    ids = sorted(dict.fromkeys(s(c.get('id')) for c in checks if s(c.get('id'))), key=len, reverse=True)
    ref_by = {}
    for c in checks:
        for e in L(c.get('evidence')):
            if e and s(e) not in ref_by:
                ref_by[s(e)] = s(c.get('id'))
    taken = {f['name'].lower() for f in files}

    def name(n):
        ext, stem = osp.splitext(n)[1].lower(), osp.splitext(n)[0]
        stem = re.sub(rf'(?i)^{re.escape(code)}(?=$|[^A-Za-z0-9])[-_. ]*', '', stem, count=1)
        cid = None
        for i in ids:
            if re.match(rf'(?i)^{re.escape(i)}(?=$|[^A-Za-z0-9])', stem):
                cid, stem = i, stem[len(i):]
                break
        cid = cid or ref_by.get(n) or None
        if not cid and (m := re.match(r'^([A-Za-z]{1,3}\d+[a-z]?)(?=[-_. ]|$)', stem, re.I)):   # an uncited file of a check id no longer in results
            cid, stem = m.group(1), stem[len(m.group(1)):]
        verify = bool(re.search(r'(?i)(^|[^a-z])verify([^a-z]|$)', stem))
        stem = re.sub(r'(?i)(^|[^a-z])verify(?=[^a-z]|$)', r'\1', stem)
        nn = -1
        if m := re.search(r'(?<![A-Za-z0-9])(\d{1,2})m?(?![A-Za-z0-9])', stem):
            nn, stem = int(m.group(1)), stem[:m.start()] + stem[m.end():]
        what = re.sub(r'[^a-z0-9]+', '-', stem.lower()).strip('-') or ('screen' if re.match(r'^\.(jpe?g|png)$', ext) else 'evidence')
        vs = '_verify' if verify else ''

        def make(k):
            c1 = f'{code}-{cid}{vs}_{k:02d}_{what}{ext}' if cid else None
            return c1 if c1 and re.match(EVIDENCE_NAME, c1, re.I) else f'{code}-{k:02d}-{what}{ext}'   # else the setup form
        if nn < 0:   # no number: next free one
            pre = (f'{code}-{cid}{vs}_' if cid else f'{code}-').lower()
            used = [int(m.group(1)) for t in taken if t.startswith(pre) and (m := re.match(r'^(\d{2})m?[_-]', t[len(pre):]))]
            nn = max(used) + 1 if used else 1 if cid else 0
        k = nn
        cand = make(k)
        while (cand.lower() in taken or not re.match(EVIDENCE_NAME, cand, re.I)) and k < 99:
            k += 1
            cand = make(k)
        if not re.match(EVIDENCE_NAME, cand, re.I) or cand.lower() in taken:
            return None
        taken.add(cand.lower())
        return cand
    return name


def shape_gaps(checks, n_subs):
    """Rows off the one row shape (testy.js CHECKS_SCHEMA = results patch's RESULT_ROW_KEYS): ids without a subtask_id on a multi-subtask item, unknown keys."""
    from pokey.lib.results import RESULT_ROW_KEYS
    rows = [c for c in L(checks) if isinstance(c, dict)]
    return ([s(c.get('id')) for c in rows if n_subs > 1 and not s(c.get('subtask_id'))],
            sorted({k for c in rows for k in c if k not in RESULT_ROW_KEYS}))


def _fix_names(d, results, files, suggest, remap, renamed):
    """-FixNames: rename each suggested file and retag results (earlier renames too); suggest keeps the ones it could not rename."""
    rf = osp.join(d, results)
    raw = read_text(rf) or ''
    retag = lambda t, old, new: re.sub(r'(?<![\w.-])' + re.escape(old) + r'(?![\w-]|\.\w)', lambda _: new, t, flags=re.I)   # any case
    for o, n in remap.items():
        raw = retag(raw, o, n)
        say(f'  {results}: {o} -> {n} (renamed by an earlier -FixNames)')
    for b in list(suggest):
        new = suggest[b]
        if not new:
            continue
        f = next(f for f in files if f['name'].lower() == b.lower())
        os.rename(f['path'], osp.join(osp.dirname(f['path']), new))
        raw = retag(raw, b, new)
        renamed[b] = new
        say(f"  renamed {f['dir']}/{b} -> {f['dir']}/{new}")
        del suggest[b]
    with open(rf, 'w', encoding='utf-8', newline='') as h:
        h.write(raw)
    write_atomic(f'{d}/evidence-renames.json', json.dumps(renamed, indent=2, ensure_ascii=False))


def _text_checks(x, checks):
    """Row text rules (note class, subtask, blocker, status words, pre-existing, kit-caused, known bug, scope) -> (fail, a text fix is due)."""
    from _kit.config import setting
    d, code, run = x['d'], x['code'], x['run']
    fail = False
    no_class = [s(c.get('id')) for c in checks if eq(c.get('result'), 'PASS_WITH_NOTE') and not (c.get('verify') and not re.match(r'^Note audit', s(c.get('verify')), re.I))
                and not re.match(r'^\s*\([a-d]\)\s', s(c.get('observed')), re.I)]   # a classless note hides defects (re-tests exempt)
    if no_class:
        fail = True
        say(f"{code} note check: PASS_WITH_NOTE without its class (observed starts with '(a|b|c|d) <why>', pokey SKILL.md step 5; else FAIL): {', '.join(no_class)}")
    no_sub, odd = shape_gaps(checks, len(L(x['item'].get('subtasks'))))
    if no_sub:   # publish counts a row only under its subtask: without one it never closed or failed any
        fail = True
        say(f"{code} shape check: no subtask_id on a {len(L(x['item'].get('subtasks')))}-subtask item (set it to the tracker id the check belongs to): {', '.join(no_sub)}")
    if odd:
        say(f"{code} shape check WARN: row key(s) outside testy.js CHECKS_SCHEMA (publish ignores them; results patch refuses them): {', '.join(odd)}")
    vague = nt_vague(checks)
    if vague:
        fail = True
        say(f"{code} blocker check: NOT_TESTED without the exact blocker (env_fix: what stopped it and what unblocks it, >= {NT_MIN_WORDS} words, e.g. "
            f"'no unbooked quote older than 30 days on staging: seed one, then run the purge job'): {', '.join(vague)}")
    said_nt = pass_says_nt(checks, d)
    if said_nt:
        fail = True
        say(f"{code} status check: PASS but the text says NOT_TESTED, or the row ran differently (notAsWritten): set result NOT_TESTED with env_fix, or reword / run it as written: {', '.join(said_nt)}")
    pre_rx = (r'(?i)\b(known|ignored?|waived?|accepted|not (our|my|this)|out of scope)\b.{0,40}pre-?existing|pre-?existing\b.{0,30}\b(bug|defect|issue|failure|error|overlap|'
              r'problem|broken|behaviou?r)|\b(unrelated to|not caused by) (this|the) (change|task)\b')
    pre_ex = [s(c.get('id')) for c in checks if re.match(r'^PASS', s(c.get('result')), re.I) and re.search(pre_rx, note_full(d, c, 'observed'))]
    if pre_ex:
        fail = True
        say(f"{code} pre-existing check: a check of the doc is the task's own: a defect in it is FAIL (defect own; outside the change: new), never waived as pre-existing: {', '.join(pre_ex)}")
    kc_bad = kit_caused_fails(checks, d)
    if kc_bad:
        fail = True
        say(f"{code} kit-caused check: a FAIL citing a console error the kit browser causes (its service-worker block): {KIT_CAUSED_FIX}: {', '.join(kc_bad)}")
    kb_bad = _known_bad(x['item'], checks)
    if kb_bad:
        fail = True
        say(f"{code} known-bug check: {'; '.join(kb_bad)}")
    # OUT_OF_SCOPE only for a qa.outOfScope channel (run.json outOfScope wins), named in the check
    oos_ch = [s(v).strip() for v in L(run['outOfScope'] if run.get('outOfScope') is not None else setting('qa.outOfScope', [])) if s(v).strip()]
    oos_bad = [s(c.get('id')) for c in checks if eq(c.get('result'), 'OUT_OF_SCOPE') and not [ch for ch in oos_ch if re.search(
        rf'(?i)\b{re.escape(ch)}\b', f"{s(c.get('screen'))} {note_full(d, c, 'what_was_done')} {note_full(d, c, 'observed')}")]]
    if oos_bad:
        fail = True
        say(f"{code} scope check: OUT_OF_SCOPE is only for a qa.outOfScope channel ({', '.join(oos_ch) if oos_ch else 'none set'}), named in the check: {', '.join(oos_bad)}. "
            'A part with no build on the target: test it on the local env (phoney.py build -Local + a lane, a "local run"); no lane can run it -> NOT_TESTED phone-only (the owner decides)')
    return fail, bool(no_class or vague or said_nt or pre_ex or kc_bad or kb_bad or oos_bad)


def _upload_dry_run(x, code, results):
    """The publish's upload launch, dry: a title the launcher or a CLI shim mangles fails here, not after the checks (retro tidy-6) -> failed."""
    up_title = f"{x['title']} {code} - Test Results ({x['date']})"
    up_rc, up_out, up_err = py_run(tool('devtools'), 'doc', up_title, osp.join(x['d'], results), '--type', x['rtype'], '--dry-run')
    up_all = up_out + up_err
    try:
        up_got = json.loads([ln for ln in up_all if ln.startswith('{')][-1]).get('title')
    except (IndexError, ValueError, AttributeError):
        up_got = None
    if up_rc or up_got != up_title:
        why = f"title arrived as '{up_got}', sent '{up_title}'" if not up_rc and up_got is not None else ' | '.join(up_all[-3:])
        say(f"{code} upload check ({x['rtype']} dry run, exit {up_rc}): {why} - fix run.json title or the CLI, then re-run")
        return True
    return False


def _check(x, a, files, v_text, renamed, remap, bad_names, bad_types, lost_list):
    """The -Check branch: prints its findings -> exit code (publish after a clean -FixNames)."""
    d, code, res, results = x['d'], x['code'], x['res'], x['results']
    checks = L(res.get('checks'))
    cited = {s(e): s(c.get('id')) for c in checks for e in L(c.get('evidence')) if e}
    empty = [f for f in files if f['size'] == 0 and f['name'] in cited]   # 0 bytes = failed capture: report, never rename
    empty_names = {f['name'] for f in empty}
    if results != 'results.json':
        bad_names = [b for b in bad_names if b in cited]
    namer = _standard_namer(code, checks, files)
    suggest = {b: None if b in empty_names else namer(b) for b in bad_names}
    if a['fix_names'] and (suggest or remap):
        _fix_names(d, results, files, suggest, remap, renamed)
        bad_names = list(suggest)
    seen = {}
    for c in checks:
        if c.get('id'):
            k = s(c['id']).lower()
            seen.setdefault(k, [s(c['id']), 0])[1] += 1
    dups = [f'{n} (x{k})' for n, k in seen.values() if k > 1]
    say(f'{code} results ({results}, what a publish counts): ' + result_counts(checks, tasks=x['item'].get('subtasks')))
    fj = f'{d}/finalize.json'
    pf = read_json(fj) if osp.exists(fj) else None
    if isinstance(pf, dict) and (s(pf.get('resultsHash')) != results_hash(checks) if pf.get('resultsHash') else osp.getmtime(osp.join(d, results)) > osp.getmtime(fj)):
        say(f'{code}: changed since the last publish (a correction): finalize -Force publishes the report and task records again')
    fail = False
    if lost_list:
        fail = True
        say(f'{code} evidence check: {len(lost_list)} file(s) listed in results.json but missing:', *(f'  {t}' for t in lost_list))
    can_fix = len([v for v in suggest.values() if v])
    pr, fits = prose_findings(x, files, v_text, fit=not a['fix_names'])
    check_cmd = (f"python -X utf8 {shlex.quote(POKEY_PY)} finalize -RunDir {shlex.quote(x['run_dir'])} -Code {code} -Check" + (' -FixNames' if can_fix or fits else '') +
                 (f" -ExpectChecks {a['expect_checks']}" if a['expect_checks'] >= 0 else '') + (f' -Results {results}' if results != 'results.json' else ''))
    if bad_names:   # a name -FixNames renames blocks until renamed; one it cannot rename is a WARN
        fail = fail or bool(can_fix)
        say(f"{code} evidence check{'' if can_fix else ' WARN'}: {len(bad_names)} off-standard name(s) (pokey SKILL.md Evidence):")
        say(*(f"  {b} -> {suggest.get(b) or ('(empty file: not renamed, see below)' if b in empty_names else '(no suggestion: rename by hand)')}" for b in bad_names))
        if can_fix:
            say(f'  rename them all with: {check_cmd}')
    if empty:
        fail = True
        say(f'{code} evidence check: {len(empty)} empty file(s) cited (0 bytes: the capture failed; re-capture or drop them from results.json; -FixNames leaves them):',
            *(f"  {cited[f['name']]}: {f['dir']}/{f['name']}" for f in empty))
    if dups:
        fail = True
        say(f"{code} evidence check: duplicate check id(s) in results.json (merge or renumber them): {', '.join(dups)}")
    t_fail, t_fix = _text_checks(x, checks)
    fail = fail or t_fail
    shot_bad = _no_shot(x)
    if shot_bad:
        fail = True
        say(f"{code} screenshot check: human testing doc check(s) without a screenshot of the visible result (pokey SKILL.md Evidence: run each from the UI; JSON is extra, never instead): {', '.join(shot_bad)}")
    gaps = _doc_gaps(x)
    if gaps:
        fail = fail or not x['doc_sib']
        say(f"{code} doc check{' WARN (a sibling item tests the same task)' if x['doc_sib'] else ''}: {', '.join(gaps)}: {GAP_WHY}")
    if bad_types:
        fail = True
        sup = re.sub(r'^\^\\\.\(|\)\$$', '', EVIDENCE_EXT).replace('|', ' ')
        say(f'{code} evidence check: {len(bad_types)} file(s) listed but unsupported type (never published; supported: {sup}):', *(f'  {t}' for t in bad_types))
    if pr:
        fail = True
        say(f'{x["pr_why"]}:', *(f'  {t}' for t in pr))
    if fits:   # what -FixNames fits, plain -Check names: one verdict for both
        fail = True
        say(f'{code} prose check: {len(fits)} note(s) over the result-note cap; -FixNames fits them (the full text becomes an evidence file):', *(f'  {t}' for t in fits))
    pr_run = _prose_run(x['run_dir'])
    if pr_run:
        say(f'{code} prose WARN (run.json / bugs.json, shared by every package: fix there; does not hold this close):', *(f'  {t}' for t in pr_run))
    fail = _upload_dry_run(x, code, results) or fail
    if fail:
        fix_text = pr or t_fix or dups or (gaps and not x['doc_sib'])
        say(f"next: {f'fix the text above in {results}' + (' (renamed files already in it)' if renamed else '') + ', then ' if fix_text else ''}ONE run: {check_cmd}", 'EXIT=1')
        return 1
    say(f"{code} evidence check: OK ({len(files)} files, standard names, supported types, none empty, unique check ids, note classes, untested blockers, prose"
        f"{', every human doc row covered, each with a screenshot' if x['h_doc'] else ''})")
    if a['publish_after']:
        return finalize(run_dir=x['run_dir'], code=code, no_tracker=a['no_tracker'], force=a['force'], expect_checks=a['expect_checks'], report=a['report'], date=x['date'])
    say('EXIT=0')
    return 0


# ---- entry: finalize CLI verb entry point
@aliases(code=['Item'])
def finalize(*, run_dir, code, no_tracker=False, force=False, check=False, fix_names=False, expect_checks: int = -1, results='results.json', report='', date=''):
    """Publish one test package; -Check runs evidence/text checks only (EXIT=<n>); -FixNames also repairs names before publishing."""
    from _kit.config import conf
    from pokey.lib.results import use_retry_results
    cli.ON_ERROR = lambda e: say('EXIT=1')   # a crash exits 1, EXIT=1 first
    date = date or dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d')
    usage = lambda m: cli.stop(f'{m}\nEXIT=2')   # testy waits for the EXIT= line
    if results != 'results.json' and not check:
        usage('-Results works only with -Check (publishing reads results.json)')
    publish_after = fix_names and not check   # -FixNames alone: publish after a clean rename
    check = check or fix_names
    rtype = report or conf().report_type
    if not osp.isdir(run_dir):
        usage(f"Cannot find path '{osp.abspath(run_dir)}' because it does not exist.")
    run_dir = osp.abspath(run_dir)
    run = read_json(f'{run_dir}/run.json')
    if not isinstance(run, dict):
        usage(f'no readable run.json in {run_dir}')
    item = next((i for i in L(run.get('items')) if isinstance(i, dict) and s(i.get('code')) == code), None)
    if not item:
        usage(f'no item {code} in {run_dir}/run.json')
    d, leaf = f'{run_dir}/{code}', osp.basename(run_dir)
    subs = L(item.get('subtasks'))
    pub_key = s(subs[0].get('id')) if len(subs) == 1 else f'{leaf}-{code}'   # one report per task, else per run item
    h_doc_file = osp.join(paths.kit_path('published'), re.sub(r'[^\w.-]+', '_', pub_key) + '_testing-doc.json')
    if results == 'results.json':
        use_retry_results(d)
    if fix_names:   # notes over the result-note cap keep their first words, the full text becomes an evidence file (kitbag.py notes_fit)
        _, fo, _ = py_run(tool('kitbag'), 'prose', '--kind', 'result-note', osp.join(d, results), '--fit', f'{d}/evidence', '--code', code)
        say(*(f'  {ln}' for ln in fo if ln.startswith('FIT ')))
    res = read_json(osp.join(d, results))
    if not isinstance(res, dict):
        raise RuntimeError(f'{code}: {results} is missing or not JSON in {d}')
    from pokey.lib.targets import seat_data   # the run's seat logins are test data the tester need not list
    res['data_created'] = with_seats(L(res.get('data_created')), seat_data(leaf))
    if expect_checks >= 0 and len(L(res.get('checks'))) != expect_checks:
        m = (f"{code}: {results} has {len(L(res.get('checks')))} check(s), the workflow sent {expect_checks} - a truncated copy; nothing published. "
             'Write the JSON again, complete.')
        if check:
            say(m, 'EXIT=1')
            return 1
        raise RuntimeError(m)
    v_text, v_changed, lost, renamed, remap, files = _gather(d, run_dir, code, res, check, results)
    bad_names = [f['name'] for f in files if not re.match(EVIDENCE_NAME, f['name'], re.I) and f['name'] not in v_text]
    namer = _standard_namer(code, L(res.get('checks')), files) if bad_names and not check else None
    fixable = [b for b in bad_names if namer(b)] if namer else []
    if fixable:   # tidy-23: published anyway; a name -FixNames cannot rename stays a warning (no refusal loop)
        raise RuntimeError(f"{code}: evidence names not following the standard (SKILL.md \"Evidence\"): {', '.join(fixable)} - nothing was published. "
                           f"finalize -FixNames renames them, then publishes")
    if bad_names and not check:
        warn(f"evidence names not following the standard, no rename possible (published; rename by hand): {', '.join(bad_names)}")
    bad_types = list(dict.fromkeys(f"{s(c.get('id'))}: {s(e)}" for c in L(res.get('checks')) for e in L(c.get('evidence'))
                                   if e and not re.match(EVIDENCE_EXT, osp.splitext(s(e))[1], re.I)))
    if bad_types and not check:
        warn(f"evidence listed but of an unsupported type (not published): {'; '.join(bad_types)}")
    lost_list = [f"{s(c.get('id'))}: {n}" for c, n in lost]
    st_ids = [s(st.get('id')) for st in subs]
    x = {'d': d, 'code': code, 'item': item, 'res': res, 'run': run, 'run_dir': run_dir, 'results': results, 'date': date, 'rtype': rtype,
         'title': s(run.get('title')) or leaf, 'h_doc': human_doc_on(h_doc_file), 'h_doc_file': h_doc_file, 'pub_key': pub_key, 'run_key': f'{leaf}-{code}',
         'pr_why': f'{code} prose check: shorten the named field (file, path) (crafty/templates.md "Writing standards")',
         'doc_sib': any(s(i.get('code')) != code and [t for t in L(i.get('subtasks')) if s(t.get('id')) in st_ids] for i in L(run.get('items')) if isinstance(i, dict))}
    if check:
        a = {'fix_names': fix_names, 'publish_after': publish_after, 'expect_checks': expect_checks, 'no_tracker': no_tracker, 'force': force, 'report': report}
        return _check(x, a, files, v_text, renamed, remap, bad_names, bad_types, lost_list)
    if lost_list:
        raise RuntimeError(f"{code}: {len(lost_list)} evidence file(s) listed in results.json are missing - nothing was published: {'; '.join(lost_list)}. Save them or fix results.json, then re-run.")
    pr = _prose(x, files, v_text)
    if pr:
        raise RuntimeError(f"{x['pr_why']}, then re-run - nothing was published: {'; '.join(pr)}")
    kb_bad = _known_bad(item, L(res.get('checks')))
    if kb_bad:
        raise RuntimeError(f"{code} known-bug check: {'; '.join(kb_bad)} - nothing was published. Fix knownBug in results.json (or drop it: defect own / new), then re-run.")
    kc_bad = kit_caused_fails(L(res.get('checks')), x['d'])
    if kc_bad:
        raise RuntimeError(f"{code} kit-caused check: a FAIL citing a console error the kit browser causes: {KIT_CAUSED_FIX}: {', '.join(kc_bad)} - nothing was published.")
    gaps = _doc_gaps(x)
    if gaps and not x['doc_sib']:
        raise RuntimeError(f"{code} doc check: {', '.join(gaps)}: {GAP_WHY} - nothing was published.")
    if gaps:
        warn(f"{code} doc check: {', '.join(gaps)} stay empty until a sibling item of the task covers them")
    from pokey.lib.common import add_qa_parent
    tr = run.get('tracker') if isinstance(run.get('tracker'), dict) else {}
    if tr.get('parent'):   # supervise reads it for new [Bug] tasks (30 d)
        try:
            add_qa_parent(s(tr['parent']))
        except Exception as e:
            warn(f'QA parents index: {e}')
    here = os.getcwd()
    os.chdir(run_dir)   # tracker CLIs run inside the run folder
    try:
        out = _publish(x, files, v_changed, tr, no_tracker, force)
    finally:
        os.chdir(here)
    say(f"{code} report ({rtype}): {out['doc']}")
    got = [s(r.get('id')) for r in out['subtasks']]
    if sorted(got) != sorted(st_ids):   # a task link mismatch closed only the published task (tidy-23)
        say(f"{code} task ids: requested {', '.join(st_ids) or 'none'}, published {', '.join(got) or 'none'}")
    for r in out['subtasks']:
        fb = f" (set {r['statusFallback']})" if r.get('statusFallback') else ''
        state = ('closed' if r.get('closed') else f'failed testing{fb}' if r.get('failedTesting')
                 else f"open (waiting for {', '.join(map(s, L(r.get('waitingFor'))))})" if r.get('waitingFor') else f"open ({s(r.get('keptOpen'))})")
        say(f"  {s(r.get('id'))}: {s(r.get('pass'))}/{s(r.get('total'))} pass, failed {s(r.get('fail'))}, new defects {int(r.get('newDefects') or 0)}, unproven {len(L(r.get('unproven')))}, known {len(L(r.get('known')))}, "
            f"not tested {s(r.get('notTested'))}, out of scope {int(r.get('outOfScope') or 0)}, pending {s(r.get('pending'))}, bug {s(r.get('bug'))}, {state}")
    say('EXIT=0')
    return 0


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
                posted = try_say(lambda: tracker.add_attachment(st['id'], report_file, text) or True, f"post the report on {st.get('id')}")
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
