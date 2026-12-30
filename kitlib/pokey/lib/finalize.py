"""pokey finalize: publish one test package (evidence upload, report, tracker per subtask by the result rule, QA findings Items, [Bug] tasks, indexes);
re-run safe. Usage: verb `finalize` (pokey.py VERBS). Ends EXIT=<n> (a crash prints EXIT=1 first).
Exit codes: 0 ok · 1 check failed, publish refused, crash · 2 usage (cli.stop; EXIT=2 last).
Sections: L21-281 helpers · L284-331 evidence · L334-530 guards · L533-758 check · L761-890 entry · L893-902 moved"""
import contextlib, datetime as dt, importlib, io, json, os, os.path as osp, re, shlex, shutil, sys, time

from _kit import cli, os_, paths
from _kit.cli import aliases
from _kit.clock import parse as when   # an ISO stamp (naive = local) -> aware datetime | None
from _kit.docs import PRE_EXISTING
from _kit.jsonio import read_json, read_text, write_atomic
from pokey.lib.common import say
from pokey.lib.report import (EVIDENCE_EXT, EVIDENCE_NAME, KIT_CAUSED_FIX, NT_MIN_WORDS, kit_caused_fails, note_full, nt_vague, pass_says_nt, ps as s, report_md, task_link,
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


def bug_parent(tid, routed='', tested=()):
    """A new [Bug]'s parent (owner 2026-12-21): the found-on task's open parent, else the run's routed open task in its area
    (run.json tracker.parent, from runSettings), else top-level -> (id, name, why, its list) | ('', '', '', ''). A task in tested (this run's) is never the parent: its open
    subtask would reopen it."""
    from _kit import tracker
    def open_(i):
        try:
            t = tracker.get_task(i) or {}
        except Exception:
            return {}
        return t if t.get('name') and not tracker.status_is(s(t.get('status')), 'closed') and not tracker.hook('group_parent')(t['name']) else {}
    try:
        up = s((tracker.get_task(tid) or {}).get('parent'))
    except Exception:
        up = ''
    for i, why in ((up, f'the parent of {tid}'), (s(routed), 'the run routes this area there')):
        t = open_(i) if i and i != tid and i not in tested else {}
        if t and (i == up or not tracker.hook('task_key')(t) or tracker.hook('same_area')(t, tid)):   # a routed task with no kit key: the run's word
            return i, s(t['name']), why, s(t.get('list'))
        if t:
            warn(f'bug_parent: routed {i} is outside the area of {tid}: a top-level [Bug]')
    return '', '', '', ''


def file_findings(st, defects, done, save, x):
    """One task's new defects (owner 2026-12-18, never a subtask): this feature -> QA<n> Items + one comment on the task (a defect whose
    signature is already one of its Items: that Item); defect other -> one [Bug] each under bug_parent (none: top-level), linked by a comment
    -> {items, bugs, missing}. x: code, title, date, report (md link), fmt (format_check), evidence, list, owner, can_create, bug (its prefix),
    try (try_say), parent (run.json tracker.parent), tested (the run's task ids)."""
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
    pid, pname, pwhy, plist = bug_parent(tid, x.get('parent'), L(x.get('tested'))) if todo else ('', '', '', '')   # a subtask lives in its parent's list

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


def py_run(rel, *args, timeout=900):
    """A kitlib script (tool()) -> (rc, stdout lines, stderr lines)."""
    from _kit.proc import kit_script
    r = kit_script(rel, *args, timeout=timeout)
    return r.code, (r.out or '').splitlines(), (r.err or '').splitlines()


class Unfinished(RuntimeError):
    """A prose child crashed or ran out of time: nothing was judged."""


@contextlib.contextmanager
def keep_time(path, *newer):
    """The kit's own rewrite of a results.json (names, note length, a patch) keeps its time: that is when the item was tested. newer: files whose later time counts instead."""
    st = max((os.stat(p) for p in (path, *newer) if osp.isfile(p)), key=lambda v: v.st_mtime_ns, default=None)
    try:
        yield
    finally:
        if st and osp.isfile(path):
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def fit_notes(path, evdir, code):
    """kitbag.py prose --fit on a results.json -> FIT lines; Unfinished unless its closing JSON line arrived (exit 1 alone is also a crash)."""
    rc, out, err = py_run(tool('kitbag'), 'prose', '--kind', 'result-note', path, '--fit', evdir, '--code', code, '--json')
    if rc not in (0, 1) or not (out and out[-1].startswith('{"kind"')):
        raise Unfinished(f"the note fit did not finish (exit {rc}: {(err or ['no output'])[-1][-300:]})")
    return [ln for ln in out if ln.startswith('FIT ')]


def tool(name):
    return {'devtools': 'crafty/devtools.py', 'kitbag': 'bossy/kitbag.py'}[name]


def human_doc_on(h_doc_file):
    """Results go into the human testing doc only while it is published and its process doc is on; else the run report (qa-report)."""
    from pokey.lib.common import process_docs
    return osp.exists(h_doc_file) and 'testing-doc' in {d['key'] for d in process_docs()}


def take_lock(name, key):
    """machine_lock Global\\<name> (the one pokey.py takes; elsewhere a cache file lock); waits <key> s -> release fn | None."""
    from _kit.locks import machine_lock
    from _kit.params import add_elapsed, param
    sec, t0, rel = float(param(key) or 60), time.monotonic(), None
    cm = machine_lock('Global\\' + name, timeout=sec, path=osp.join(paths.kit_path('cache', create=True), name))
    with contextlib.suppress(TimeoutError):
        cm.__enter__()
        rel = lambda: cm.__exit__(None, None, None)
    el = time.monotonic() - t0
    if not rel or el >= 1:   # an uncontended lock says nothing
        add_elapsed(key, el, failed=not rel)
    return rel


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
                    (osp.join(r, f) for r, _, fs in os_.walk(run_dir) for f in fs if f.lower() == leaf.lower()), None)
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
    from _kit.os_ import PROSE_UNRUN, prose_check
    lm = {'folderLink': x['d'], 'files': {n: {'link': n} for n in [f['name'] for f in files] + list(v_text) if n}}
    md = report_md(x['title'], x['code'], x['item'], x['res'], lm, x['run'], '-', x['date'], None, d=x['d'])
    # link lists are not prose; the H1 = the lead's run title: a tester cannot fix it; tracker task names are quoted
    mp = md.split('\n## Evidence index')[0] + '\n## Evidence index\nn/a — a file list, not prose'
    mp = re.sub(r'\A# [^\n]*', '', re.sub(r'(?m)^\*\*Evidence:\*\* .*$', '', mp))
    for tn in [re.sub(r'\r?\n', ' ', s(st.get('name')).replace('|', '\\|')).strip() for st in L(x['item'].get('subtasks'))]:
        if tn:
            mp = mp.replace(f'| {tn} |', '| |')
    qa = list(_quiet(prose_check, 'qa-report', text=mp))
    found = list(_quiet(prose_check, 'result-note', path=x.get('rpath') or osp.join(x['d'], x['results']))) + qa
    if unrun := [f for f in found if f.startswith(PROSE_UNRUN)]:
        raise Unfinished(unrun[0])
    return found + _prose_where(mp, qa)


def prose_findings(x, files, v_text, fit=True):
    """The one prose verdict results patch and finalize -Check share: judged on the notes as -FixNames fits them (kitbag_prose.py notes_fit on a
    temp copy) -> (findings, FIT lines); fit=False: the file is already fitted (-FixNames ran)."""
    found = _prose(x, files, v_text)
    if not fit or not any(re.search(r'\]\.(observed|what_was_done) "', f) for f in found):   # nothing to fit: no second pass
        return found, []
    tmp = osp.join(paths.kit_path('tmp', create=True), f'pokey-fit-{os.getpid()}-{time.monotonic_ns()}')
    try:
        rp, ev = osp.join(tmp, x['results']), osp.join(tmp, 'evidence')
        os.makedirs(tmp)
        write_atomic(rp, json.dumps(x['res'], ensure_ascii=False))
        fits = fit_notes(rp, ev, x['code'])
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
    """results patch: prose_findings on the file as -Check -FixNames judges it, early -> (findings, FIT lines); no run.json or item: ([], []);
    one of the two files there and not read: Unfinished, never a pass."""
    run, d = read_json(f'{run_dir}/run.json'), osp.join(run_dir, code)
    if not isinstance(run, dict) and osp.exists(f'{run_dir}/run.json'):
        raise Unfinished('run.json is there but was not read')
    item = next((i for i in L(run.get('items') if run else None) if isinstance(i, dict) and s(i.get('code')) == code), None)
    if not item:
        return [], []
    res = read_json(osp.join(d, results))
    if not isinstance(res, dict):
        raise Unfinished(f'{results} was not read')
    ev = osp.join(d, 'evidence')
    files = [{'name': n} for n in sorted(os.listdir(ev))] if osp.isdir(ev) else []
    x = {'d': d, 'code': code, 'item': item, 'res': res, 'run': run, 'results': results, 'date': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d'),
         'title': s(run.get('title')) or osp.basename(run_dir)}
    return prose_findings(x, files, {})


def prose_caps():
    """'result-note <limits> · qa-report <limits>' (templates.md, read in-process): a refusal names the caps the next patch must fit (tidy-27: 64 refusals)."""
    from _kit.docs import writing_standards
    kinds = writing_standards()[0]
    return ' · '.join(f'{k} {kinds[k]["limits"]}' for k in ('result-note', 'qa-report') if (kinds.get(k) or {}).get('limits'))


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
    with keep_time(rf), open(rf, 'w', encoding='utf-8', newline='') as h:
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
    pre_ex = [s(c.get('id')) for c in checks if re.match(r'^PASS', s(c.get('result')), re.I) and PRE_EXISTING.search(note_full(d, c, 'observed'))]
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
                 (f" -ExpectChecks {a['expect_checks']}" if a['expect_checks'] >= 0 else '') + (f" -ExpectOpen {a['expect_open']}" if a['expect_open'] >= 0 else '') + (f' -Results {results}' if results != 'results.json' else ''))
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
    if x['twice']:
        fail = True
        say(f"{code} evidence check: {x['twice']}")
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
        return finalize(run_dir=x['run_dir'], code=code, no_tracker=a['no_tracker'], force=a['force'], expect_checks=a['expect_checks'], expect_open=a['expect_open'], report=a['report'], date=x['date'])
    say('EXIT=0')
    return 0


# ---- entry: finalize CLI verb entry point
@aliases(code=['Item'])
def finalize(*, run_dir, code, no_tracker=False, force=False, check=False, fix_names=False, expect_checks: int = -1, expect_open: int = -1, results='results.json', report='', date=''):
    """Publish one test package; -Check runs evidence/text checks only (EXIT=<n>); -FixNames also repairs names before publishing."""
    from _kit.config import conf
    from pokey.lib.results import RESULTS, stale_items, stale_text, unknown_results, use_retry_results
    cli.ON_ERROR = lambda e: say('EXIT=1')   # a crash exits 1, EXIT=1 first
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
    if stale := stale_items(run_dir, [code]):
        raise RuntimeError(stale_text(stale))
    d, leaf = f'{run_dir}/{code}', osp.basename(run_dir)
    subs = L(item.get('subtasks'))
    pub_key = s(subs[0].get('id')) if len(subs) == 1 else f'{leaf}-{code}'   # one report per task, else per run item
    h_doc_file = osp.join(paths.kit_path('published'), re.sub(r'[^\w.-]+', '_', pub_key) + '_testing-doc.json')
    if results == 'results.json':
        use_retry_results(d)
    if fix_names and isinstance(read_json(osp.join(d, results)), dict):   # notes over the result-note cap keep their first words, the full text becomes an evidence file (kitbag_prose.py notes_fit)
        with keep_time(osp.join(d, results)):
            say(*(f'  {ln}' for ln in fit_notes(osp.join(d, results), f'{d}/evidence', code)))
    res = read_json(osp.join(d, results))
    if not isinstance(res, dict):
        raise RuntimeError(f'{code}: {results} is missing or not JSON in {d}')
    date = date or dt.datetime.fromtimestamp(osp.getmtime(osp.join(d, results)), dt.timezone.utc).strftime('%Y-%m-%d')   # the day it was tested, not published
    from pokey.lib.targets import seat_data   # the run's seat logins are test data the tester need not list
    res['data_created'] = with_seats(L(res.get('data_created')), seat_data(leaf))
    if expect_checks >= 0 and len(L(res.get('checks'))) < expect_checks:   # more: the tester saved rows its answer left out, the file is complete
        m = (f"{code}: {results} has {len(L(res.get('checks')))} check(s), the workflow sent {expect_checks} - a truncated copy; nothing published. "
             'Write the JSON again, complete.')
        if check:
            say(m, 'EXIT=1')
            return 1
        raise RuntimeError(m)
    rows = L(res.get('checks'))
    if 0 <= expect_checks < len(rows):   # rows the workflow never saw publish only when none of them opens a verdict it did not verify
        say(f'NOTE {code}: {len(rows) - expect_checks} row(s) more than the workflow sent')
    opened = [s(c.get('id')) for c in rows if s(c.get('result')).upper() in ('FAIL', 'NOT_TESTED', 'PENDING')]
    m = ''
    if odd := unknown_results(rows):   # it counts as neither pass nor fail: the task would close
        m = (f"{code}: {results} has result word(s) the kit does not know: {', '.join(odd)}; allowed: {', '.join(RESULTS)}. Nothing published, the task stays open: "
             'set the right word (pokey.py results patch), then finalize again.')
    elif expect_open >= 0 and expect_open != len(opened):   # fewer: a failure the workflow saw is not in the file
        m = f"{code}: {results} has {len(opened)} FAIL / NOT_TESTED / PENDING row(s) ({', '.join(opened)}), the workflow sent {expect_open}; nothing published."
    if m:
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
    names = [f['name'].lower() for f in files]
    twice = sorted({n for n in names if names.count(n) > 1})
    twice = twice and f"in both shots/ and evidence/, links go by file name (rename one, and its row in {results}): {', '.join(twice)}"
    st_ids = [s(st.get('id')) for st in subs]
    x = {'twice': twice, 'd': d, 'code': code, 'item': item, 'res': res, 'run': run, 'run_dir': run_dir, 'results': results, 'date': date, 'rtype': rtype,
         'title': s(run.get('title')) or leaf, 'h_doc': human_doc_on(h_doc_file), 'h_doc_file': h_doc_file, 'pub_key': pub_key, 'run_key': f'{leaf}-{code}',
         'pr_why': f'{code} prose check: shorten the named field (file, path) (crafty/templates.md "Writing standards")',
         'doc_sib': any(s(i.get('code')) != code and [t for t in L(i.get('subtasks')) if s(t.get('id')) in st_ids] for i in L(run.get('items')) if isinstance(i, dict))}
    if check:
        a = {'fix_names': fix_names, 'publish_after': publish_after, 'expect_checks': expect_checks, 'expect_open': expect_open, 'no_tracker': no_tracker, 'force': force, 'report': report}
        return _check(x, a, files, v_text, renamed, remap, bad_names, bad_types, lost_list)
    if lost_list:
        raise RuntimeError(f"{code}: {len(lost_list)} evidence file(s) listed in results.json are missing - nothing was published: {'; '.join(lost_list)}. Save them or fix results.json, then re-run.")
    if twice:
        raise RuntimeError(f'{code}: nothing was published: {twice}')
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
    from pokey.lib.finalize_publish import _publish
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


# ---- moved: the publish step now in finalize_publish.py, loaded on first use (no import cycle)
_MOVED = {'pokey.lib.finalize_publish': ('_publish',)}


def __getattr__(name):
    """old `finalize.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
