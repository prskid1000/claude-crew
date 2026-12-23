"""Recover, pause, resume: inspect stopped runs with per-area state from host, tracker, and worktrees;
resume briefs from checkpoints (done steps verified: sha, MR, never redone).
Usage: bossy.py recover [-RunId <id>] [-Run a,b] [-Hours 24] [-MaxSeconds 150] [-Takeover] | pause ... | resume -Run <run> | -All.
Exit codes: 0 ok · 1 OFFLINE · 2 usage.
Sections: L18-194 area · L197-395 recover · L398-417 pause · L420-567 resume"""
import datetime, glob, json, os, re, select, socket
import os.path as osp

from _kit import cli, config, jsonio, paths, proc, steps as kit_steps
from bossy.lib import launch as lch, util

_STATES = ['unknown', 'start', 'build', 'open', 'merged', 'done']
_STEPS = ['build', 'review', 'ci', 'merge', 'testing-doc', 'tracker']
_ONCE = {}   # per recover: one call per task, comment, MR
_DEADLINE = None   # resume and its recover share one time budget


# ---- area: state = least done item; failed call = unknown
def _once(key, get):
    if key not in _ONCE:
        _ONCE[key] = get()
    return _ONCE[key]


def _try(fn):
    try:
        return fn()
    except Exception:
        return None


def online(host_name=None, ms=5000, port=None):
    """Test TCP reachability to git host across all resolved addresses in parallel (avoids dead IPv6 stalls)."""
    if os.environ.get('KIT_OFFLINE'):
        return os.environ['KIT_OFFLINE'] == '0'
    host_name = host_name or config.conf().git_host
    port = int(port or util.param('net.probePort', 443))
    try:
        addrs = {(a[0], a[4]) for a in socket.getaddrinfo(host_name, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return False
    socks = []
    try:
        for fam, sa in addrs:
            s = socket.socket(fam, socket.SOCK_STREAM)
            s.setblocking(False)
            s.connect_ex(sa)
            socks.append(s)
        end = util.now().timestamp() + ms / 1000
        pm = max(10, int(util.param('net.pollMs', 100) or 100)) / 1000
        while socks and util.now().timestamp() < end:
            _, w, _ = select.select([], socks, [], pm)
            if any(s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0 for s in w):
                return True
            for s in w:
                socks.remove(s)
        return False
    finally:
        for s in socks:
            s.close()


def area_state(ag, stored=(), wts=(), since=None, others=(), reported=()):
    """Reconstruct each item's done steps from MRs, tracker status, and testing doc state (excluding MRs created before `since`)."""
    from _kit import host, tracker
    txt = f"{ag.get('items') or ''} {ag.get('note') or ''}"
    tasks, c, fail = util.item_tasks(ag.get('items')), {}, False

    def add(repo, n, by):
        k = f'{repo}!{n}'
        if repo and n and (c.get(k) or {}).get('by') != 'pin' and (k not in c or by != 'task'):
            c[k] = {'repo': repo, 'n': str(n), 'by': by}
    for by, xs in (('pin', stored), ('report', reported)):
        for u in [host.mr_url_parts(x) for x in xs or []]:
            if u:
                add(u['repo'], u['n'], by)
    for m in re.finditer(r'([\w./-]+)!(\d+)', txt):   # a note names any MR: on an area branch, else a task MR
        mp = host.host_project(m.group(1), raw=True)
        if f'{mp}!{m.group(2)}' not in c:
            add(mp, m.group(2), 'mention')
    kb = {}   # repo -> area branches
    up = _once('online', online)
    from bossy.lib import track
    if up:
        for w in [w for w in wts if w.get('branch')]:
            m = re.match(r'^(?:\w+://)?(?:[^@/]+@)?[^/:]+[:/](?P<p>.+?)(?:\.git)?/?$', util.git('remote', 'get-url', 'origin', cwd=w['dir']).out or '')
            if not m:
                continue
            p = m.group('p')
            kb.setdefault(p, []).append(w['branch'])
            for x in [x for x in (host.invoke('mr.list', {'repo': p, 'source_branch': w['branch'], 'state': 'all'}) or []) if x]:
                add(p, x.get('iid'), 'branch')
            fail = fail or bool(host.LAST_FAILED)
        for t in tasks:
            for r in _once(f'{t}#mrs', lambda: list(track.find_task_mrs(t) or [])):
                fail = fail or bool(host.LAST_FAILED)
                m = re.match(r'^(?P<r>.+)!(?P<n>\d+)$', str(r))
                if m:
                    add(host.host_project(m.group('r'), raw=True), m.group('n'), 'task')
    elif c or tasks or [w for w in wts if w.get('branch')]:
        fail = True
    mrs = []
    for k, v in c.items():
        h = (_once(f'mr:{k}', lambda: _try(lambda: host.invoke('mr.get', dict(v)))) if up else None) or {}
        mrs.append({'ref': k, 'url': h.get('web_url') or k, 'repo': v['repo'].split('/')[-1], 'state': str(h.get('state') or 'UNKNOWN'),
                    'text': f"{h.get('source_branch') or ''} {h.get('title') or ''}", 'body': f"{h.get('description') or ''}{h.get('body') or ''}",
                    'pin': v['by'] in ('pin', 'report'), 'by': v['by'], 'branch': str(h.get('source_branch') or ''), 'rp': v['repo'], 'created': h.get('created_at'), 'sha': str(h.get('sha') or '')})
    for m in [m for m in mrs if m['by'] in ('pin', 'branch') and m['branch']]:   # area branch MRs only (task ids span areas)
        kb.setdefault(m['rp'], []).append(m['branch'])
    any_ = [x for x in [ag.get('branch')] + list(ag.get('branches') or []) if x]

    def keep(m):
        b = [x for x in kb.get(m['rp'], []) + any_ if x]
        if m['by'] == 'mention':
            m['pin'] = bool(m['branch'] and util.has(m['branch'], b))
            return m['pin'] or bool(m['branch'] and not b and not util.has(m['branch'], others))
        return m['by'] in ('pin', 'branch') or not m['branch'] or util.has(m['branch'], b) or (not b and not util.has(m['branch'], others))
    mrs = [m for m in mrs if keep(m)]
    t0 = util.parse_at(since)   # offsets: host UTC, launches local
    mrs = [m for m in mrs if m['state'] != 'closed' and (m['pin'] or not t0 or not m['created'] or util.parse_at(m['created']) >= t0 - datetime.timedelta(minutes=10))]   # param-ok: clock slack, MR opened just before the run
    wip = len([w for w in wts if w.get('dirty') or str(w.get('unpushed')) != '0'])   # merged work ignores it: squash leaves the branch ahead
    its, prev = [], ''
    for x in [x.strip() for x in re.split(r',(?![^()]*\))', str(ag.get('items') or '')) if x.strip()]:   # '<task> a, b': b is the same task
        t = (util.item_tasks(x) or [''])[0]
        prev = t = t or prev
        its.append({'item': x, 'task': t})
    reg = (jsonio.read_tracking() or {}).get('tasks') or {}

    def nr(r):   # track add's ref form; tracked = tracker step done
        x = re.sub(r'^.*/', '', str(r))
        m = re.match(r'^(?P<r>[\w.-]+)!(?P<n>\d+)$', x)
        al = jsonio.member(config.conf().repo_aliases, m.group('r')) if m else None
        return f"{al}!{m.group('n')}" if al else x
    hit = lambda m, t: bool(t) and bool(re.search(rf'(?i)(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])', m['text']))
    loose = [m for m in mrs if not [i for i in its if hit(m, i['task'])]]
    rx = r'(?i)testing doc(?: \(human\))?\W{0,6}(https?://[^\s)\]"<>]+)'   # description links block is current: read first
    items = []
    for it in its:
        t = it['task']
        mine = [m for m in mrs if hit(m, t)]
        guess = not mine and bool(loose) and len(its) > 1
        if not mine and len(its) == 1:
            mine = loose
        tk = (_once(t, lambda: _try(lambda: tracker.get_task(t))) if t else None) or {}
        ts = str(tk.get('status') or '')
        late = bool(ts) and tracker.status_is(ts, ['promoted', 'inTest', 'closed'])   # dev steps done (failedTesting: back to dev)
        doc = None
        if t and not late:
            m = re.search(rx, f"{tk.get('description') or ''} {' '.join(x['body'] for x in mine)}")
            if not m:
                m = re.search(rx, _once(f'{t}#c', lambda: _try(lambda: json.dumps(tracker.get_comments(t), ensure_ascii=False)) or ''))
            doc = m.group(1) if m else None
        opn = len([m for m in mine if m['state'] == 'opened'])
        known = not fail and not guess and not [m for m in mine if m['state'] == 'UNKNOWN']
        if late:
            done = list(_STEPS)
        else:
            done = []
            if known and mine and not (opn and wip):   # the code is there; an open MR proves no local loop (_loop_state)
                done.append('build')
            if known and mine and not opn:
                done += ['review', 'ci', 'merge']
            if (doc or {'testing-doc', 'testing-ai'} <= set(kit_steps.off_under('steps.docs.'))) and mine:   # a doc older than this run's MR is earlier work; a step switched off is done
                done.append('testing-doc')
            rt = reg.get(t) or {} if t else {}
            tr = [nr(x) for x in rt.get('mrs') or []]
            if known and mine and not opn and not rt.get('holdPromotion') and not [m for m in mine if not util.has(nr(m['ref']), tr)]:   # resume releases a HELD promotion
                done.append('tracker')
        st = 'done' if len(done) == len(_STEPS) else 'merged' if 'merge' in done else 'open' if 'build' in done else 'unknown' if not known else 'build' if wip else 'start'
        items.append({'item': it['item'], 'task': t, 'state': st, 'done': done, 'mrs': mine, 'tracker': ts, 'doc': doc,
                      'deployed': bool(ts and tracker.status_is(ts, ['inTest', 'closed']))})
    area = (sorted(items, key=lambda i: _STATES.index(i['state']))[0]['state'] if items else '') or 'start'
    allm = {m['ref'].lower(): m for i in items for m in i['mrs']}
    return {'state': area, 'skip': [s for s in _STEPS if items and not [i for i in items if s not in i['done']]], 'items': items,
            'mrs': [allm[k] for k in sorted(allm)], 'loop': _loop_state(items, wts, reg)}


def _loop_state(items, wts, tracked):
    """{status, evidence} of the open items' recorded local loops, the worst one: PASS only when it ran on the code every open MR
    holds (or on the owner's word), FAIL on any of them, else NONE = not proven; {} = no open item."""
    from crafty.lib.checkpoint import loop_passed, newest_loop
    out = []
    for i in [i for i in items if i['state'] == 'open']:
        rec = newest_loop(i['task'], tracked) if i['task'] else None
        ev, hd = str((rec or {}).get('evidence') or ''), str((rec or {}).get('head') or '')
        heads = [m['sha'] for m in i['mrs'] if m['state'] == 'opened']
        hits = [bool(hd and s) and (s.startswith(hd) or any(util.git('diff', '--quiet', hd, s, cwd=w['dir']).code == 0 for w in wts)) for s in heads]
        if loop_passed(rec) and ((hits and all(hits)) or re.search(r'(?i)\bPASS\W+owner word\b', ev)):
            out.append(('PASS', f"{i['item']}: {ev}"))
        elif any(hits) and re.search(r'\bFAIL\b', ev):
            out.append(('FAIL', f"{i['item']}: {ev}"))
        else:
            out.append(('NONE', f"{i['item']}: " + (f"last loop '{ev[:80]}' at {hd or 'no head'}, MR head {', '.join(s[:10] or '?' for s in heads)}" if rec else 'no local loop recorded')))
    return dict(zip(('status', 'evidence'), min(out, key=lambda x: ['FAIL', 'NONE', 'PASS'].index(x[0])))) if out else {}


# ---- recover: stopped runs; area state from host, tracker, worktrees
def _local(t, f):
    return t.astimezone().strftime(f) if t else ''


def _area_dirs(ag, board, ck, ours):
    """An agent's linked worktrees (under a worktree root) whose branch names one of its tasks."""
    roots = [str(r).replace('\\', '/').rstrip('/') for r in config.conf().worktree_roots]
    pre, at = str(ag.get('id') or '').lower(), util.item_tasks(ag.get('items'))   # agent ids repeat across runs
    cand = [g for r in config.conf().worktree_roots for g in glob.glob(osp.join(glob.escape(r), f'{glob.escape(pre)}-*')) if osp.isdir(g)]
    cand += [w for b in board if b.get('agent') == ag.get('id') for w in (b.get('worktrees') or [])] + (list(ck.get('worktrees') or []) if ours else [])
    ds = {}
    for x in [str(x) for x in cand if x]:
        n = x.replace('\\', '/').rstrip('/')
        if osp.isdir(x) and [r for r in roots if n.lower().startswith(r.lower() + '/')]:
            full = osp.abspath(x).rstrip('\\/')
            ds.setdefault(full.lower(), full)
    out = []
    for k in sorted(ds):
        b = proc.git_out(ds[k], 'branch', '--show-current')
        if b and (not at or [t for t in at if re.search(rf'(?i)(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])', b)]):
            out.append({'dir': ds[k], 'branch': b})
    return out


def _pending_decisions(run):
    from _kit.decisions import records
    return [o for o in records() if o.get('status') == 'pending' and o.get('run') == run]


def _recover_run(s, everyone, wf_dirs):
    """One stopped run's lines: board, per-area worktrees + state, resume brief, RESUME / RELAUNCH calls."""
    out = print
    lr = jsonio.read_json(s.get('selfFile') or s['file']) or {}
    a = lr.get('args') if isinstance(lr.get('args'), dict) else {}
    aj = lch.launch_args_json(lr)
    if not a.get('runDir') and lr.get('runDir'):
        a['runDir'] = lr['runDir']
    out(f"== {s['leaf']} run {s.get('runId') or '<id unknown>'} ({s['run']}), launched {_local(s['at'], '%Y-%m-%d %H:%M')}")
    from bossy.lib import supervise_resources
    if not s.get('paused') and util.holder_alive(s.get('record') or lr) is not True:
        for x in supervise_resources.stop_learn(s, 'recover') or []:
            out(f'  {x}')
    out(f"  args: {s['selfFile'] + ' (.args, written by the workflow: exact)' if s.get('selfFile') else s['file'] + ' (.args, typed by the coordinator: a missing field breaks resumeFromRunId)'}")
    lin = lch.lineage(s, wf_dirs)
    board = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('run') in lin['runs']]   # relaunch continues ancestors' agents
    for b in sorted([b for b in board if b.get('status') != 'left' or b.get('paused') or b.get('crashed')], key=lambda b: str(b.get('agent') or '').lower()):
        stt = 'paused' if b.get('paused') else 'crashed' if b.get('crashed') else b.get('status')
        out(f"  board: {b.get('agent')} {stt}, last beat {_local(util.parse_at(b.get('beat')), '%d %b %H:%M')}{', session gone' if util.holder_alive(b) is False else ''} | {b.get('area')}")
    nl = len([b for b in board if b.get('status') == 'left'])
    if nl:
        out(f'  board: {nl} entr(ies) left')
    brief, resume = [], {}
    waves = [(jsonio.read_json(f) or {}).get('agents') for f in (osp.join(paths.kit_path('waves'), f'{i}.json') for i in lin['ids']) if osp.exists(f)]
    if a.get('agents'):
        agents = list(a['agents'])
    else:
        agents, seen = [], {}
        for b in board:
            if b.get('agent') not in seen:
                seen[b.get('agent')] = True
                agents.append({'id': b.get('agent'), 'items': b.get('items')})
    cks, ours, own, rep, dirs, sib = {}, {}, {}, {}, {}, {}   # all areas first: an MR on a sibling's branch is the sibling's
    for ix, ag in enumerate(agents):
        ck = next((c for c in (util.checkpoint(ag.get('id'), str(r)) for r in lin['runs']) if c and c.get('run') in lin['runs']), None) or util.checkpoint(ag.get('id')) or {}
        cks[ix], ours[ix] = ck, bool(ck) and (not ck.get('run') or ck.get('run') in lin['runs'])
        own[ix] = [x.get('evidence') for x in (ck.get('steps') or []) if x.get('step') == 'mr' and x.get('evidence')] if ours[ix] else []
        rep[ix] = [u for w in waves for m in ((jsonio.member(w, ag.get('id')) or {}).get('mrs') or []) for u in [m.get('url') if isinstance(m, dict) else None] if u]
        dirs[ix] = _area_dirs(ag, board, ck, ours[ix])
        sib[ix] = [w['branch'] for w in dirs[ix]]
    for ix, ag in enumerate(agents):
        mine, ck = [], cks[ix]
        for w in dirs[ix]:
            d, br = w['dir'], w['branch']
            gd = proc.git_out(d, 'rev-parse', '--absolute-git-dir')
            tf = osp.join(gd, 'claude-target') if gd else ''
            tg = _read1(tf) if tf and osp.exists(tf) else ''
            dirty = len([x for x in (util.git('status', '--porcelain', cwd=d).out or '').splitlines() if x])
            ahead = proc.git_out(d, 'rev-list', '--count', f'origin/{tg}..HEAD') if tg else '?'
            up = proc.git_out(d, 'rev-list', '--count', '@{u}..HEAD') or ahead   # no upstream: every commit unpushed
            last = proc.git_out(d, 'log', '-1', '--format=%h %cr %s')
            line = f"{ag.get('id')} {d}: branch {br} (target {tg or '?'}), {ahead} commit(s) not on the target, {dirty} uncommitted file(s); last: {last}"
            out(f'  worktree: {line}')
            brief.append(f'- {line}')
            mine.append({'dir': d, 'branch': br, 'dirty': dirty, 'unpushed': up})
        st = area_state(ag, own[ix], mine, lin['since'], [b for j in sib if j != ix for b in sib[j]], rep[ix])
        sl =f"{ag.get('id')} state: {st['state']}" + (f" (skip: {', '.join(st['skip'])})" if st['skip'] else '')
        if st['loop']:
            sl += f"; local loop {'not proven' if st['loop']['status'] == 'NONE' else st['loop']['status']} ({st['loop']['evidence']})"
        out(f'  {sl}')
        brief += [f'- {sl}', '', f"| {ag.get('id')} item | State | Done: skipped | Missing: runs | MRs | Tracker | Testing doc | Deployed |", '|---|---|---|---|---|---|---|---|']
        for i in st['items']:
            mx = ', '.join(f"{m['url']} {m['state']}" for m in i['mrs'])
            miss = ', '.join(x for x in _STEPS if x not in i['done'])
            tk = f"; tracker {i['tracker']}" if i['tracker'] else ''
            out(f"    item {i['item']}: {i['state']}; runs: {miss or 'nothing'}{f'; MRs: {mx}' if mx else ''}{tk}")
            brief.append(f"| {i['item']} | {i['state']} | {', '.join(i['done'])} | {miss} | {mx} | {i['tracker']} | {i['doc'] or ''} | {'yes' if i['deployed'] else 'no'} |")
        brief.append('')
        resume[ag.get('id')] = {'state': st['state'], 'skip': st['skip'], 'loop': st['loop'], 'doc': next((i['doc'] for i in st['items'] if i['doc']), ''),
                                'mrs': [{'url': m['url'], 'repo': m['repo'], 'merged': m['state'] == 'merged'} for m in st['mrs']],
                                'worktrees': [w['dir'] for w in mine], 'uncommitted': [f"{w['dir']} ({w['dirty']} file(s))" for w in mine if w['dirty']]}
        if ours[ix] and not ck.get('done'):
            dn = '; '.join(f"{x.get('step')} {x.get('evidence') or ''}".strip() for x in ck.get('steps') or [])
            ln = f"{ag.get('id')} checkpoint: next {ck.get('next')}; done: {dn}"
            out(f'  {ln}')
            brief.append(f"- {ln} (start there; crafty.py checkpoint -Agent {ag.get('id')} -Read)")
    for d in _pending_decisions(s['run']):
        out(f"  decision pending: {d.get('id')} {d.get('agent')} item {d.get('item')}: {d.get('question')}")
    if s['leaf'] == 'testy.js' and a.get('runDir'):
        out(f"  QA run folder: {a['runDir']} (unpublished items: below)")
    rf = ''
    if s['leaf'] == 'buildy.js' and agents:
        rf = osp.join(paths.kit_path('launches', create=True), f"{paths.slug(s.get('runId') or s['run'])}.resume.md")
        txt = [f"# Resume brief: {s['run']} (`{s['leaf']}` {s.get('runId') or ''})", f"**Result:** mode resume; the original brief `{a.get('brief') or ''}` wins where this differs.",
               '**Takeover:** `board join -Agent <id> -Resume` (TAKEOVER); `crafty.py wt lease -Branch <b>` per branch (the slot that has it) + `wt status`; read the task, comments, open / merged MRs;',
               'continue, never redo finished work; files changing under you (another writer): stop, report. Steps per item (host + tracker, checked now): build, review,',
               'ci, merge, testing-doc, tracker; done: skipped, missing: run; unknown = a call failed: check it first.', '', '## State at recovery', ''] + brief
        jsonio.write_atomic(rf, '\n'.join(txt) + '\n')
        out(f'  resume brief: {rf}')
    aj = lch.add_resume_config(aj, s['leaf'])   # today's tiers / models; the recorded args stay a byte-exact prefix
    sp = str(s.get('script') or '').replace('\\', '/')
    if s.get('runId'):
        ref = ' (refused: its session ended, use RELAUNCH)' if util.holder_alive(s.get('record') or lr) is False else ''
        out(f"  RESUME{ref}: Workflow({{ scriptPath: '{sp}', resumeFromRunId: '{s['runId']}', args: {aj} }})")
    if s['leaf'] == 'buildy.js' and agents:
        na = json.loads(aj)
        na.update(brief=rf.replace('\\', '/'), mode='resume', resume=resume)
        if not na.get('agents'):
            na['agents'] = [{'id': x.get('id'), 'items': x.get('items')} for x in agents]
        for ra, v in resume.items():
            for u in v['uncommitted']:
                out(f'  UNCOMMITTED: {ra} {u}: the relaunched agent keeps them (never reset)')
        out(f"  RELAUNCH (resume refused; finished steps skipped per area): Workflow({{ scriptPath: '{sp}', args: {json.dumps(na, ensure_ascii=False, separators=(',', ':'))} }})")
    elif a.get('runDir'):
        out(f"  RELAUNCH (resume refused): Workflow({{ scriptPath: '{sp}', args: {{ runDir: '{a['runDir']}', kitDir: '{paths.KIT_DIR.replace(chr(92), '/')}' }} }}) (item claims skip published items)")
    out(f"  then: bossy.py launch -RunId <new id> ... ; the old one: bossy.py launch -Done -RunId {s.get('runId') or '<id>'}")


def _read1(f):
    with open(f, encoding='utf-8-sig') as fh:
        return fh.read().strip()


@cli.aliases(everyone=['Takeover'])
def recover(*, run_id='', run: list = None, hours: int = 24, max_seconds: int = 150, everyone=False):
    """Inspect stopped runs -> per-area state, resume briefs, RESUME/RELAUNCH commands, plus QA/lease/outbox recovery."""
    global _DEADLINE, _ONCE
    from _kit import log, status, tracker
    from bossy.lib import hooks, sessions
    run = config.split_list(run or [])
    if not _DEADLINE:   # resume did both: one budget, one scan
        _DEADLINE = util.now() + datetime.timedelta(seconds=max_seconds)
        hooks.run('close_finished_runs')
    runs = [s for s in lch.stopped_runs(hours=hours, all_=bool(run_id or run)) if (not run_id or s.get('runId') == run_id) and (not run or s['run'] in run)]
    if run_id and not runs:
        print(f'no launch record for {run_id} within {hours} h (bossy.py launch -List)')
        return 0
    cut = util.now().timestamp() - hours * 3600
    wf_dirs = [d for d in status.workflow_dirs() if osp.getmtime(d) > cut]
    for s in runs:   # transcript beats time pairing
        if s.get('selfFile'):
            r = lch.resolve_run_id(s, wf_dirs, fnv_only=bool(s.get('runId')))
            if r:
                s['runId'] = r
    runs = sorted(lch._group_last(runs), key=lambda s: s['at'])
    _ONCE = {}
    for ri, s in enumerate(runs):
        if util.now() >= _DEADLINE:   # host + tracker calls add up per area: stop in time, say what is left
            rest = runs[ri:]
            print(f"partial: time budget ({max_seconds} s) used; {len(rest)} run(s) not checked: {', '.join(str(x['run']) for x in rest)}. "
                  f"Rerun: bossy.py recover -Run '{','.join(dict.fromkeys(str(x['run']) for x in rest))}'")
            break
        ow = sessions.owned_line(s, everyone)
        if ow:
            print(ow)
            continue
        _recover_run(s, everyone, wf_dirs)
    if not runs:
        print('no stopped workflow runs')
    pokey = osp.join(paths.KITLIB, 'pokey', 'pokey.py')
    for q in lch.orphan_qa(hours):
        if q.get('owner') and not everyone:
            print(f"== OWNED: QA run {q['run']} belongs to {q['owner']}: finalize it there, or -Takeover")
            continue
        if q.get('owner'):
            log.write_log('leases', 'takeover', {'kind': 'qa-run', 'run': q['run'], 'owner': q['owner']})
        fl = f" (unverified FAIL in {', '.join(q['fails'])}: checky first)" if q.get('fails') else ''
        print(f"== QA {q['run']}: tested, never published: {', '.join(q.get('codes') or [])}{fl}")
        for c in q.get('codes') or []:
            print(f"  python -X utf8 {pokey} finalize -RunDir '{q['dir']}' -Code {c}")
    util.emit(hooks.run('recover_lines'))   # env and phone leases with no live holder
    from bossy.lib import board as brd
    for b in brd.handoffs(hours) or []:
        print(f"== HANDOFF {b.get('agent')} ({b.get('run')}): a fresh {b.get('type') or 'agent'} with -Agent {b.get('agent')} -Run {b.get('run')} "
              f"continues from {b.get('handoffBrief')} (a workflow agent: its workflow starts it)")
    for ln in tracker.flush_outbox(dry_run=True) or []:
        print(f"== tracker outbox: {ln} (the server's sweep replays it)")
    print(f'== heartbeat: {sessions.beat_arm_line()}')
    return 0


# ---- pause: checkpoint, commit WIP, release leases, stop (the finisher: supervise_resources start_pause)
def wt_state(d):
    """Inspect git worktree state (branch, dirty/ahead counts, latest commit)."""
    if not osp.exists(d):
        return {'dir': d, 'gone': True, 'dirty': []}
    return {'dir': d, 'branch': proc.git_out(d, 'branch', '--show-current'), 'head': proc.git_out(d, 'rev-parse', '--short', 'HEAD'),
            'dirty': [x[3:] for x in (util.git('status', '--porcelain', cwd=d).out or '').splitlines() if x]}


def set_launch_field(files, name, value):
    """Update or clear (when value is None) a single field on matching launch records."""
    for x in [f for f in files if f and osp.exists(f)]:
        util.update_entry(x, lambda j: {**{k: v for k, v in j.items() if k != name}, **({} if value is None else {name: value})})


@cli.aliases(everyone=['Takeover'])
def pause(*, run='', all_=False, reason='owner pause', wait: float = 10, status=False, finish='', everyone=False, kind='all'):
    """Pause active kit/product runs (`bossy.py pause`) or report/stop active pause windows."""
    from bossy.lib import supervise_resources
    return supervise_resources.start_pause(run=run, all_=all_, reason=reason, wait=wait, status=status, finish=finish, everyone=everyone, kind=kind)


# ---- resume: paused and crashed runs; done steps verified (sha, MR), never redone
_MR_NOW = {}   # one fresh read per MR per resume: agents share MRs


def step_evidence(st):
    """Verify live step evidence (MR state, commit SHA in worktree, or 'recorded')."""
    from _kit import host
    e = str(st.get('evidence') or '').strip()
    u = None
    if re.match(r'^https?://', e):
        u = host.mr_url_parts(e)
    else:
        m = re.match(r'^(?P<r>[\w./-]+)!(?P<n>\d+)$', e)
        if m:
            u = {'repo': host.host_project(m.group('r'), raw=True), 'n': m.group('n')}
    if u:
        mk = f"{u['repo']}!{u['n']}"
        if mk not in _MR_NOW:
            _MR_NOW[mk] = _try(lambda: host.invoke('mr.get', dict(u), no_memo=True))
        h = _MR_NOW[mk]
        return {'mr': e, 'state': str((h or {}).get('state') or ''), 'text': f"MR {h.get('state') if h else 'UNKNOWN (host call failed): check it'}"}
    sha = e if re.fullmatch(r'[0-9a-f]{7,40}', e) else st.get('head')
    if st.get('dir') and sha:
        ok = osp.exists(st['dir']) and util.git('cat-file', '-e', f'{sha}^{{commit}}', cwd=st['dir']).code == 0
        return {'text': f'commit {sha} present' if ok else f'commit {sha} not found (rebased? check the branch; redo only what it lacks)'}
    return {'text': 'link recorded' if re.match(r'^https?://', e) else 'recorded'}


def _restore(pauses):
    """Launch records and checkpoints a pause saved: cleanup may have removed them (agents/ after 7 d)."""
    for p in pauses:
        for r in p.get('runs') or []:
            for f, o in ((r.get('file'), r.get('launch')), (r.get('selfFile'), r.get('self'))):
                if f and o and not osp.exists(f):
                    os.makedirs(osp.dirname(f), exist_ok=True)
                    jsonio.write_atomic(f, json.dumps(o, indent=2, ensure_ascii=False))
        for a in [a for a in p.get('agents') or [] if a.get('checkpoint')]:
            cf = paths.checkpoint_file(a.get('agent'), str(a['checkpoint'].get('run') or ''), write=True)
            if not osp.exists(cf):
                os.makedirs(osp.dirname(cf), exist_ok=True)
                jsonio.write_atomic(cf, json.dumps(a['checkpoint'], indent=2, ensure_ascii=False))


def _waiting(board):
    """Board rows still inside their board leave -Status paused wait (its -Wait, 1.5 min by default, twice): no relaunch."""
    return [b for b in board if b.get('paused') and (util.minutes_since(b.get('paused')) or 1e9) < 2 * float(b.get('pauseWait') or 1.5)]


def _resume_run(s):
    """One paused / crashed run: its agents' resume briefs; False when its agents still wait in board leave."""
    from _kit import markdown, status
    board = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('run') == s['run']]
    waiting = _waiting(board)
    set_launch_field([s.get('file'), s.get('selfFile')], 'paused', None)
    set_launch_field([s.get('file'), s.get('selfFile')], 'learned', None)   # next stop learns again
    if waiting:
        print(f"  still running: {', '.join(str(b.get('agent')) for b in waiting)} wait in board leave; released, they rejoin and continue (no relaunch)")
        return False
    lr = jsonio.read_json(s.get('selfFile') or s['file']) or {}
    wf = next((d for d in status.workflow_dirs() if s.get('runId') and lch._leaf(d) == s['runId']), None)
    jl = []
    if wf:
        jl = list(jsonio.read_jsonl(osp.join(wf, 'journal.jsonl')))
    res = {x.get('agentId') for x in jl if x.get('type') == 'result'}
    steps = [{'who': re.sub(r'@.*$', '', str(x.get('label') or '').split(':', 1)[-1]), 'done': x.get('agentId') in res} for x in jl if x.get('type') == 'started']
    mrs, no_mr = [], 0
    ad = paths.kit_path('agents')   # checky's checkpoints under its <CODE>
    cks = [c.get('agent') for f in glob.glob(osp.join(glob.escape(ad), 'resume*.json')) + glob.glob(osp.join(glob.escape(ad), '*', 'resume*.json'))
           for c in [jsonio.read_json(f)] if isinstance(c, dict) and c.get('run') == s['run']]
    la = lr.get('args') if isinstance(lr.get('args'), dict) else {}
    ags = list(dict.fromkeys(x for x in [g.get('id') for g in la.get('agents') or [] if isinstance(g, dict)] + [b.get('agent') for b in board] + cks if x))
    for ag in ags:
        my = [x for x in steps if x['who'] == ag]
        ck = util.checkpoint(ag, str(s['run']))
        if not ck or ck.get('done') or (ck.get('run') and ck.get('run') != s['run']):
            tail = '; its steps have journal results: not relaunched (resumeFromRunId keeps them)' if my and not [x for x in my if not x['done']] else ''
            print(f'  {ag}: no open checkpoint{tail}')
            continue
        b = [f"# Resume brief: {ag} (run `{s['run']}`)", f"**Result:** Start AT step: {ck.get('next')}; the steps below are done, verified: never redo them.", '', '## Done (verified)', '']
        if not [x for x in ck.get('steps') or [] if x.get('step') == 'mr']:
            no_mr += 1
        rows = []
        for st in ck.get('steps') or []:
            v = step_evidence(st)
            if v.get('mr'):
                mrs.append(v)
            rows.append([st.get('step'), st.get('item'), st.get('evidence'), v['text']])
        b.append(markdown.md_table(['Step', 'Item', 'Evidence', 'Check'], rows))
        wrows = []
        for d in ck.get('worktrees') or []:
            w = wt_state(d)
            wrows.append([f'`{d}`', 'GONE: recreate the worktree from its branch' if w.get('gone') else f"{w['branch']} @ {w['head']}", ', '.join(w['dirty'])])
        b += ['', f"## Interrupted step `{ck.get('next')}`", 'Rerun it from the kept diff (never discard it).', '', markdown.md_table(['Worktree', 'Branch @ head', 'Uncommitted (kept)'], wrows)]
        b += ['', '## Open', '', f"**Leases to take again:** {', '.join(map(str, ck.get('leases') or []))}", f"**Decisions:** {', '.join(map(str, ck.get('decisions') or []))}"]
        bf = util.resume_brief_file(ag, str(s['run']))
        jsonio.write_atomic(bf, '\n'.join(b) + '\n')
        print(f"  {ag}: resume at '{ck.get('next')}' -> {bf}")   # streamed: each line as it is known
    if mrs and not [m for m in mrs if m['state'] != 'merged'] and not no_mr:
        print(f'  all {len(mrs)} MR(s) merged: the relaunch runs only the missing post-merge steps (recover\'s per-area skip list)')
    return True


@cli.aliases(everyone=['Takeover'])
def resume(*, run='', all_=False, wait: float = 0, hours: int = 24, max_seconds: int = 150, everyone=False):
    """Resume paused runs and recently crashed runs via generated resume briefs and recover commands."""
    global _DEADLINE
    from _kit import net
    from bossy.lib import board as brd, hooks, sessions
    if not (run or all_):
        print('usage: bossy.py resume -Run <run> | -All [-Wait <min> for the network] [-Hours 24] [-MaxSeconds 150] [-Takeover]')
        return 2
    until = util.now() + datetime.timedelta(minutes=wait)
    while not online():
        if util.now() >= until:
            print(f'OFFLINE: {config.conf().git_host}:443 unreachable; resume needs the git host and the tracker. Connect, then run bossy.py resume again (-Wait <min> waits for the network)')
            return 1
        net.poll_wait(30)
    pauses = [p for p in util.read_json_files(paths.kit_path('pauses')) if p.get('state') != 'resumed' and (everyone or not sessions.run_owner(p))
              and (all_ or p.get('run') in ('*', run))]   # another live coordinator's pause: its own resume
    _restore(pauses)
    _DEADLINE = util.now() + datetime.timedelta(seconds=max_seconds)   # recover below shares it
    hooks.run('close_finished_runs')
    brd.set_crashed()
    go, todo = [], [s for s in lch.stopped_runs(hours=hours) if all_ or s['run'] == run]
    for ri, s in enumerate(todo):
        if util.now() >= _DEADLINE:
            rest = todo[ri:]
            print(f"partial: time budget ({max_seconds} s) used; {len(rest)} run(s) not resumed: {', '.join(str(x['run']) for x in rest)}. Rerun: bossy.py resume -Run <run> (one each); the pause stays")
            pauses = []
            break
        ow = sessions.owned_line(s, everyone)
        if ow:   # its pause stays
            print(ow)
            pauses = [p for p in pauses if p.get('run') != s['run']]
            continue
        print(f"== {s['leaf']} run {s['run']} ({'paused' if s.get('paused') else 'crashed'})")
        if _resume_run(s):
            go.append(s['run'])
    for p in pauses:   # '*' pause resumed for one run: others stay paused
        def upd(j):
            if all_ or j.get('run') != '*':
                return {**j, 'state': 'resumed', 'resumedAt': paths.kit_stamp()}
            return {**j, 'released': list(dict.fromkeys(x for x in list(j.get('released') or []) + [run] if x))}
        util.update_entry(p['_file'], upd)
    if go:
        return recover(run=go, hours=hours, max_seconds=max_seconds, everyone=everyone)
    print('nothing to relaunch')
    return 0
