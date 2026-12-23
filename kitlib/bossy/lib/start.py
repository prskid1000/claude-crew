"""start: the owner's start word, and the answer to the one ask after a crash (crash.py). Reads each stopped or cut run's per-area
state from host, tracker and worktrees; resume briefs from checkpoints (done steps verified: sha, MR, never redone).
Usage: bossy.py start -Task <id> | -Run <run or run id> | -All [-Word "<words>"] [-Takeover <agent you ended>] | -List [-Run <run>] | -Ask <id> [-Pick all|none|1,3] [-Wait <min>] [-Hours 168] [-MaxSeconds 150].
Exit codes: 0 ok · 1 OFFLINE, a stop or an open ask still holds it · 2 usage.
Sections: L17-227 area · L230-291 run · L294-528 finished · L531-543 state · L546-681 resume · L684-778 start"""
import datetime, glob, json, os, re, select, socket, sys, threading, time
import os.path as osp

from _kit import cli, config, jsonio, log, paths, proc, steps as kit_steps, stops, work
from bossy.lib import launch as lch, util

_STATES = ['unknown', 'start', 'build', 'open', 'merged', 'done']
_STEPS = ['build', 'review', 'ci', 'merge', 'testing-doc', 'tracker']
_ONCE = {}   # per start: one call per task, comment, MR


# ---- area: state = least done item; failed call = unknown
_CHECK = threading.local()   # finished's thread has a memo of its own: it may outlive its time limit


def _once(key, get):
    memo = getattr(_CHECK, 'once', None)
    memo = _ONCE if memo is None else memo
    if key not in memo:
        memo[key] = get()
    return memo[key]


def _sure(fn):
    """(result, whether a host call in it failed)."""
    from _kit import host
    n, host.LAST_FAILED = host.FAILS, False
    return fn(), host.FAILS > n or bool(host.LAST_FAILED)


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


def _recent_mrs(t):
    """A task's MRs without a search per task: each repo's newest 100 and all its open ones, read once (a host that cannot list them all: that repo's full search)."""
    from _kit import host
    from bossy.lib import track
    out, rx = list(track.find_task_mrs(t, recent=True) or []), re.compile(rf'(?i){re.escape(config.conf().tracker_tag)}{re.escape(t)}(?![a-z0-9])')
    for r in config.conf().tracker_repos or []:
        if p := track.proj_path(r):
            (rows, whole), bad = _once(f'{p}#open', lambda p=p: _sure(lambda: host.open_mrs(p)))
            if bad:
                host.FAILS += 1   # the memo hides it from the caller's _sure
            if not whole:
                out += track.find_task_mrs(t, [r]) or []
            out += [f"{r}!{m['iid']}" for m in rows if rx.search(f"{m.get('source_branch') or ''} {m.get('title') or ''}")]
    return list(dict.fromkeys(out))


def area_state(ag, stored=(), wts=(), since=None, others=(), reported=(), recent=False):
    """Reconstruct each item's done steps from MRs, tracker status, and testing doc state (excluding MRs created before `since`);
    sure: host and tracker answered every question; unmerged: every open MR but a
    sibling's, whatever else is left out here; recent: a task's MRs from lists per repo, no search per task."""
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
            rows, bad = _sure(lambda: host.invoke('mr.list', {'repo': p, 'source_branch': w['branch'], 'state': 'all'}) or [])
            for x in [x for x in rows if x]:
                add(p, x.get('iid'), 'branch')
            fail = fail or bad
        for t in tasks:
            refs, bad = _once(f'{t}#mrs', lambda: _sure(lambda: _recent_mrs(t) if recent else list(track.find_task_mrs(t) or [])))
            fail = fail or bad
            for r in refs:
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
    open_ = [m['ref'] for m in mrs if m['state'] == 'opened' and not (m['branch'] and util.has(m['branch'], others))]
    mrs = [m for m in mrs if keep(m)]
    t0 = util.parse_at(since)   # offsets: host UTC, launches local
    mrs = [m for m in mrs if m['state'] != 'closed' and (m['pin'] or not t0 or not m['created'] or util.parse_at(m['created']) >= t0 - datetime.timedelta(minutes=10))]   # param-ok: clock slack, MR opened just before the run
    wip = len([w for w in wts if w.get('dirty') or str(w.get('unpushed')) != '0'])   # merged work ignores it: squash leaves the branch ahead
    its, prev, blind = [], '', fail or any(m['state'] == 'UNKNOWN' for m in mrs)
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
        blind = blind or not ts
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
            'sure': bool(items) and not blind, 'unmerged': open_, 'mrs': [allm[k] for k in sorted(allm)], 'loop': _loop_state(items, wts, reg)}


def _loop_state(items, wts, tracked):
    """{status, evidence} of the open items' recorded local loops, the worst one: PASS only when it ran on the code every open MR
    holds (or on the owner's word), FAIL on any of them, else NONE = not proven; {} = no open item."""
    from crafty.lib.checkpoint import loop_passed, newest_loop, owner_passed
    out = []
    for i in [i for i in items if i['state'] == 'open']:
        rec = newest_loop(i['task'], tracked) if i['task'] else None
        ev, hd = str((rec or {}).get('evidence') or ''), str((rec or {}).get('head') or '')
        heads = [m['sha'] for m in i['mrs'] if m['state'] == 'opened']
        hits = [bool(hd and s) and (s.startswith(hd) or any(util.git('diff', '--quiet', hd, s, cwd=w['dir']).code == 0 for w in wts)) for s in heads]
        if loop_passed(rec) and ((hits and all(hits)) or owner_passed(ev)):
            out.append(('PASS', f"{i['item']}: {ev}"))
        elif any(hits) and re.search(r'\bFAIL\b', ev):
            out.append(('FAIL', f"{i['item']}: {ev}"))
        else:
            out.append(('NONE', f"{i['item']}: " + (f"last loop '{ev[:80]}' at {hd or 'no head'}, MR head {', '.join(s[:10] or '?' for s in heads)}" if rec else 'no local loop recorded')))
    return dict(zip(('status', 'evidence'), min(out, key=lambda x: ['FAIL', 'NONE', 'PASS'].index(x[0])))) if out else {}


# ---- run: a stopped run, area state from host, tracker, worktrees
def _local(t, f):
    return t.astimezone().strftime(f) if t else ''


def _area_dirs(ag, board, ck, ours):
    """An agent's linked worktrees (under a worktree root) whose branch names one of its tasks."""
    roots = [str(r).replace('\\', '/').rstrip('/') for r in config.conf().worktree_roots]
    pre, at = str(ag.get('id') or '').lower(), util.item_tasks(ag.get('items'))   # agent ids repeat across runs
    cand = [g for r in config.conf().worktree_roots for g in glob.glob(osp.join(glob.escape(r), f'{glob.escape(pre)}-*')) if osp.isdir(g)]
    cand += [w for b in board if b.get('agent') in (ag.get('id'), f"devy-{ag.get('id')}") for w in (b.get('worktrees') or [])] + (list(ck.get('worktrees') or []) if ours else [])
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
        elif not b and ((r := util.git('status', '--porcelain', cwd=ds[k])).code or r.out.strip() or any(osp.isdir(osp.join(ds[k], proc.git_out(ds[k], 'rev-parse', '--git-path', x) or '-')) for x in ('rebase-merge', 'rebase-apply'))):
            out.append({'dir': ds[k], 'branch': ''})   # cut inside a rebase, or unreadable: it may hold work; a clean idle slot does not
    return out


def _agents(a, board):
    """A run's areas: its args', else one per agent of its board rows."""
    return list(a['agents']) if a.get('agents') else list({b.get('agent'): {'id': b.get('agent'), 'items': b.get('items')} for b in reversed(board)}.values())[::-1]


def _tree(w):
    d = w['dir']
    gd = proc.git_out(d, 'rev-parse', '--absolute-git-dir')
    tf = osp.join(gd, 'claude-target') if gd else ''
    tg, r = _read1(tf) if tf and osp.exists(tf) else '', util.git('status', '--porcelain', cwd=d)
    ahead = proc.git_out(d, 'rev-list', '--count', f'origin/{tg}..HEAD') if tg else '?'
    return {**w, 'target': tg or '?', 'ahead': ahead, 'read': r.code == 0, 'dirty': len([x for x in (r.out or '').splitlines() if x]),
            'unpushed': proc.git_out(d, 'rev-list', '--count', '@{u}..HEAD') or ahead,   # no upstream: every commit unpushed
            'last': proc.git_out(d, 'log', '-1', '--format=%h %cr %s'), 'head': proc.git_out(d, 'rev-parse', 'HEAD')}


def _mrs_of(ck):
    return [x.get('evidence') for x in ck.get('steps') or [] if x.get('step') == 'mr' and x.get('evidence')]


def _areas(agents, board, lin, want=None, recent=False):
    """(area, checkpoint, whether that is this run's, worktrees, area_state) of each area, or of the ids in `want` only."""
    waves = [(jsonio.read_json(f) or {}).get('agents') for f in (osp.join(paths.kit_path('waves'), f'{i}.json') for i in lin['ids']) if osp.exists(f)]
    got = []
    for ag in agents:   # all areas first: an MR on a sibling's branch is the sibling's
        ck = util.area_checkpoint(ag.get('id'), lin['runs']) or util.checkpoint(ag.get('id')) or {}
        ours = bool(ck) and (not ck.get('run') or ck.get('run') in lin['runs'])
        got.append((ag, ck, ours, _area_dirs(ag, board, ck, ours)))
    nth = {x: n for n, x in enumerate(want or ())}
    for ix, (ag, ck, ours, dirs) in sorted(enumerate(got), key=lambda g: nth.get(g[1][0].get('id'), 0)):   # in the order of `want`
        if want is not None and ag.get('id') not in want:
            continue
        rep = [u for w in waves for m in ((jsonio.member(w, ag.get('id')) or {}).get('mrs') or []) for u in [m.get('url') if isinstance(m, dict) else None] if u]
        mine, sib = [_tree(w) for w in dirs], [w['branch'] for j, g in enumerate(got) if j != ix for w in g[3] if w['branch']]
        yield ag, ck, ours, mine, area_state(ag, _mrs_of(ck) if ours else [], mine, lin['since'], sib, rep, recent)


# ---- finished: the one rule of start -List and the crash ask
def is_finished(leaf, ag, ck, board, since, trees, st):
    """Whether an area's work is over: its checkpoint (ck: this run's) says so; else host and tracker answered, every dev step is done, no MR of
    it is open, no tree holds work that no MR has, and the agent cut on it began before its tasks were done (after: a fix round). since: the
    newest launch, an earlier agent's end says nothing about it."""
    from _kit import tracker
    if ck.get('done'):
        return True
    if leaf not in ('buildy.js', 'devy') or not st['sure'] or st['state'] != 'done' or st['unmerged'] \
            or not all(tracker.status_is(i['tracker'], ['promoted', 'inTest', 'closed']) for i in st['items']):   # only dev steps can be read there
        return False
    if any(not w['read'] or w['dirty'] or (str(w['unpushed']), str(w['ahead'])) != ('0', '0') and w['head'] not in [m['sha'] for m in st['mrs']] for w in trees):   # a squash leaves the branch ahead
        return False
    since = util.parse_at(since)
    row = max((b for b in board if b.get('agent') in (ag.get('id'), f"devy-{ag.get('id')}") and not (since and (t := util.parse_at(b.get('joined'))) and t < since)), key=lambda b: str(b.get('beat') or ''), default={})
    over = bool(row.get('handoffBrief')) and not row.get('continuedBy')
    if row.get('status') == 'left' and not any(row.get(k) for k in ('crashed', 'paused', 'stopped')) and not over:
        return True   # its last agent ended by itself
    began = util.parse_at(row.get('beat' if over else 'joined')) if row else since
    reg = (jsonio.read_tracking() or {}).get('tasks') or {}
    ends = [util.parse_at(t.get('doneAt')) if (t := reg.get(i['task']) or {}).get('done') else None for i in st['items']]
    return bool(began) and all(e and e >= began for e in ends)


def _warm(tasks):
    """Read the tasks and each repo's MR lists side by side into the memos of tracker and host. Verdicts never come from here: a call that failed
    is made again, and counted, where its answer is used."""
    from _kit import host, tracker
    from bossy.lib import track
    calls = [lambda p=p: host.open_mrs(p) for r in config.conf().tracker_repos or [] if (p := track.proj_path(r))]
    calls += [lambda r=r: track.find_task_mrs(tasks[0], [r], recent=True) for r in config.conf().tracker_repos or []]
    ths = [threading.Thread(target=_try, args=(c,), daemon=True) for c in calls + [lambda t=t: tracker.get_task(t) for t in tasks[:12]]]   # param-ok: 12 tracker calls at once; a pool would hold up the exit
    for th in ths:
        th.start()
    for th in ths:
        th.join()


def finished(us, seconds, hours=168):
    """{unit key: is it finished} of these crash units (crash.units), in at most `seconds`: a key that is missing was not reached."""
    out, end = {}, time.monotonic() + seconds

    def solo(u, board):
        from bossy.lib import units
        b = next((b for b in reversed(board) if (b.get('agent'), b.get('run') or '') == (u['agent'], u['run'])), {})
        if b.get('type') != 'devy' or not u['tasks']:
            return False
        ag, ck = {'id': u['agent'], 'items': b.get('items')}, units.state(b)
        trees = [_tree(w) for w in _area_dirs(ag, [b], ck, True)]
        return is_finished('devy', ag, ck, [b], None, trees, area_state(ag, _mrs_of(ck), trees, recent=True))

    def read():
        if not online():
            return out.update({u['key']: False for u in us})
        if tasks := list(dict.fromkeys(t for u in us for t in u['tasks'])):
            _warm(tasks)
        board = sorted(util.read_json_files(paths.kit_path('board')), key=lambda b: str(b.get('beat') or ''))
        areas = {}
        for u in us:
            if u['kind'] == 'run' and u['agent']:
                areas.setdefault(u['run'], {})[u['agent']] = u['key']
        runs, wf_dirs = _runs(hours, lambda s: s['run'] in areas) if areas else ([], [])
        for u in us:   # its order: what an earlier check did not reach comes first, whatever kind it is
            s = next((s for s in runs if s['run'] == u['run']), None) if u['kind'] == 'run' else None
            if u['key'] in out:
                continue
            if not s:
                out[u['key']] = u['kind'] != 'run' and solo(u, board)
                if time.monotonic() > end:
                    return
                continue
            lin, want = lch.lineage(s, wf_dirs), areas[s['run']]
            rows = [b for b in board if b.get('run') in lin['runs']]
            for ag, ck, ours, trees, st in _areas(_agents(lch.run_args(s) or {}, rows), rows, lin, want, recent=True):
                out[want[ag['id']]] = is_finished(s['leaf'], ag, ck if ours else {}, rows, s['at'], trees, st)
                if time.monotonic() > end:
                    return
            out.setdefault(u['key'], False)   # an area its run does not name

    def run():
        _CHECK.once = {}
        try:
            read()
        except Exception as e:   # noqa: BLE001 (what it could not read counts as unfinished)
            print(f'finished work not checked: {type(e).__name__}: {e}', file=sys.stderr)
            out.update({u['key']: False for u in us if u['key'] not in out})
    th = threading.Thread(target=run, daemon=True)   # a call that hangs never holds up a session start
    th.start()
    th.join(seconds)
    return dict(out)


def _pending_decisions(run):
    from _kit.decisions import records
    return [o for o in records() if o.get('status') == 'pending' and o.get('run') == run]


def _run_lines(s, wf_dirs, go, only=()):
    """One run's areas (done, left with the steps that still run); go: its resume brief and its Workflow call too, for the areas of `only` (none: all left)."""
    out, more = print, print if go else lambda *a: None
    lr = jsonio.read_json(s.get('selfFile') or s['file']) or {}
    a = lr.get('args') if isinstance(lr.get('args'), dict) else {}
    aj = lch.launch_args_json(lr)
    if not a.get('runDir') and lr.get('runDir'):
        a['runDir'] = lr['runDir']
    out(f"== {s['leaf']} run {s.get('runId') or '<id unknown>'} ({s['run']}), launched {_local(s['at'], '%Y-%m-%d %H:%M')}")
    from bossy.lib import supervise_resources
    if go and not s.get('paused') and util.holder_alive(s.get('record') or lr) is not True:
        for x in supervise_resources.stop_learn(s, 'start') or []:
            out(f'  {x}')
    more(f"  args: {s['selfFile'] + ' (.args, written by the workflow: exact)' if s.get('selfFile') else s['file'] + ' (.args, typed by the coordinator: a missing field breaks resumeFromRunId)'}")
    lin = lch.lineage(s, wf_dirs)
    board = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('run') in lin['runs']]   # relaunch continues ancestors' agents
    for b in sorted([b for b in board if b.get('status') != 'left' or b.get('paused') or b.get('crashed')], key=lambda b: str(b.get('agent') or '').lower()):
        stt = 'paused' if b.get('paused') else 'crashed' if b.get('crashed') else b.get('status')
        more(f"  board: {b.get('agent')} {stt}, last beat {_local(util.parse_at(b.get('beat')), '%d %b %H:%M')}{', session gone' if util.holder_alive(b) is False else ''} | {b.get('area')}")
    nl = len([b for b in board if b.get('status') == 'left'])
    if nl:
        more(f'  board: {nl} entr(ies) left')
    brief, resume, fin, agents = [], {}, [], _agents(a, board)
    want = [g.get('id') for g in agents if g.get('id') in (only or s.get('left') or [x.get('id') for x in agents])]
    for ag, ck, ours, mine, st in _areas(agents, board, lin):
        if is_finished(s['leaf'], ag, ck if ours else {}, board, s['at'], mine, st):
            fin.append(ag.get('id'))
        for w in mine:
            line = f"{ag.get('id')} {w['dir']}: branch {w['branch']} (target {w['target']}), {w['ahead']} commit(s) not on the target, {w['dirty']} uncommitted file(s); last: {w['last']}"
            more(f'  worktree: {line}')
            brief.append(f'- {line}')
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
        if ours and not ck.get('done'):
            dn = '; '.join(f"{x.get('step')} {x.get('evidence') or ''}".strip() for x in ck.get('steps') or [])
            ln = f"{ag.get('id')} checkpoint: next {ck.get('next')}; done: {dn}"
            more(f'  {ln}')
            brief.append(f"- {ln} (start there; crafty.py checkpoint -Agent {ck.get('agent') or ag.get('id')} -Run {ck.get('run') or s['run']} -Read)")
        for b in [b for b in board if b.get('agent') in (ag.get('id'), f"devy-{ag.get('id')}") and b.get('handoffBrief') and not b.get('continuedBy')]:
            brief.append(f"- {ag.get('id')} handed over before the cut: read {b['handoffBrief']} first")
    for d in _pending_decisions(s['run']):
        out(f"  decision pending: {d.get('id')} {d.get('agent')} item {d.get('item')}: {d.get('question')}")
    if not go:
        out(f"  {len(fin)} of {len(agents)} area(s) done{': ' + ', '.join(map(str, fin)) if fin else ''}; start: bossy.py start -Run {s['run']}")
        return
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
    split = False
    live = s.get('runId') and not only and not s.get('left') and util.holder_alive(s.get('record') or lr) is True   # its session runs on: the journal's results count
    if live:
        out(f"  RESUME: Workflow({{ scriptPath: '{sp}', resumeFromRunId: '{s['runId']}', args: {aj} }})")
    if s['leaf'] == 'buildy.js' and agents:
        na = json.loads(aj)
        na.update(brief=rf.replace('\\', '/'), mode='resume', resume={i: resume[i] for i in want},
                  agents=[x for x in a.get('agents') or [{'id': x.get('id'), 'items': x.get('items')} for x in agents] if x.get('id') in want])
        for i, g in enumerate(na['agents']):
            deps = [g['dependsOn']] if isinstance(g.get('dependsOn'), str) else list(g.get('dependsOn') or [])
            if gone := [p for p in deps if p not in want]:   # buildy refuses an area it does not get
                na['agents'][i] = {**g, 'dependsOn': [p for p in deps if p in want],
                                   'note': f"{g.get('note') or ''} Depends on {', '.join(gone)}, not in this run: check that its MR is merged first; not merged: stop and report.".strip()}
        split = bool(set(s.get('left') or resume) - set(want))
        if split:   # the areas not picked stay with the old run: another name, or it would count as relaunched
            na['run'] = _free_name(s['run'])
        for ra in want:
            for u in resume[ra]['uncommitted']:
                out(f'  UNCOMMITTED: {ra} {u}: the relaunched agent keeps them (never reset)')
        why = 'finished steps skipped per area'
    elif a.get('runDir'):
        na, why = {'runDir': a['runDir'], 'kitDir': paths.KIT_DIR.replace('\\', '/'), **{k: a[k] for k in ('only', 'instance') if a.get(k)}}, 'item claims skip published items'
    else:
        na, why = None, 'it had saved nothing to go on from'
    out(f"  {'only if that call is refused, ' if live else ''}RELAUNCH ({why}): Workflow({{ scriptPath: '{sp}', args: {json.dumps(na, ensure_ascii=False, separators=(',', ':')) if na else aj} }})")
    out('  then: bossy.py launch -RunId <new id> ...' + ('; the old run keeps the areas left out: no -Done for it' if split else f"; the old one: bossy.py launch -Done -RunId {s.get('runId') or '<id>'}"))


def _free_name(run):
    """<run>-2, -3 ..: the first no launch record has."""
    base = re.sub(r'-\d$', '', str(run))
    names = {str(r.get('run') or lch.launch_run_name(r.get('args'))).lower() for r in util.read_json_files(paths.kit_path('launches'))}
    return next(x for x in (f'{base}-{n}' for n in range(2, 1000)) if x.lower() not in names)


def _read1(f):
    with open(f, encoding='utf-8-sig') as fh:
        return fh.read().strip()


def _runs(hours, pick):
    """The stopped and cut runs that pick(s) takes, each once, its run id read from the transcript (it beats time pairing)."""
    from _kit import status
    cut = util.now().timestamp() - hours * 3600
    wf_dirs = [d for d in status.workflow_dirs() if osp.getmtime(d) > cut]
    runs = lch.stopped_runs(hours=hours)
    for s in runs:
        if s.get('selfFile'):
            s['runId'] = lch.resolve_run_id(s, wf_dirs, fnv_only=bool(s.get('runId'))) or s.get('runId')
    return sorted(lch._group_last([s for s in runs if pick(s)]), key=lambda s: s['at']), wf_dirs


def _owed(hours):
    """Work due that no run names: QA results never published, leases and handoffs nobody holds, tracker writes that wait."""
    from _kit import tracker
    from bossy.lib import board, hooks
    pokey = osp.join(paths.KITLIB, 'pokey', 'pokey.py')
    for q in lch.orphan_qa(hours):
        fl = f" (unverified FAIL in {', '.join(q['fails'])}: checky first)" if q.get('fails') else ''
        print(f"== QA {q['run']}: tested, never published: {', '.join(q.get('codes') or [])}{fl}{' (owned by ' + q['owner'] + ')' if q.get('owner') else ''}")
        for c in [] if q.get('owner') else q.get('codes') or []:
            print(f"  python -X utf8 {pokey} finalize -RunDir '{q['dir']}' -Code {c}")
    util.emit(hooks.run('lease_lines'))   # env and phone leases with no live holder
    for b in board.handoffs(hours) or []:
        print(f"== HANDOFF {b.get('agent')} ({b.get('run')}): no fresh agent yet, brief {b.get('handoffBrief')}")
    for ln in tracker.flush_outbox(dry_run=True) or []:
        print(f"== tracker outbox: {ln} (the server's sweep replays it)")


# ---- state: a worktree, a launch record's field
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


# ---- resume: stopped and cut runs; done steps verified (sha, MR), never redone
_MR_NOW = {}   # one fresh read per MR per start: agents share MRs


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


def _agent_briefs(s, only=()):
    """One stopped / cut run: its agents' resume briefs."""
    from _kit import markdown, status
    board = [b for b in util.read_json_files(paths.kit_path('board')) if b.get('run') == s['run']]
    set_launch_field([s.get('file'), s.get('selfFile')], 'paused', None)
    set_launch_field([s.get('file'), s.get('selfFile')], 'learned', None)   # next stop learns again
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
    ags = list(dict.fromkeys(x for x in [g.get('id') for g in la.get('agents') or [] if isinstance(g, dict)] + [b.get('agent') for b in board] + cks if x and (not only or x.removeprefix('devy-') in only or x in only)))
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
        print(f'  all {len(mrs)} MR(s) merged: the relaunch runs only the missing post-merge steps (per-area skip list)')


def start_runs(run='', all_=False, picks=None, wait: float = 0, hours: int = 168, max_seconds: int = 150, go=True):
    """Each stopped or cut run of `run`, all, or picks {run: [area ids]}: its state; go: its briefs and one Workflow call."""
    global _ONCE
    from _kit import net
    from bossy.lib import board as brd, crash, hooks, sessions
    until = util.now() + datetime.timedelta(minutes=wait)
    while go and not online():
        if util.now() >= until:
            print(f'OFFLINE: {config.conf().git_host}:443 unreachable; start needs the git host and the tracker. Connect, then run bossy.py start again (-Wait <min> waits for the network)')
            return 1
        net.poll_wait(30)
    pauses = [p for p in util.read_json_files(paths.kit_path('pauses')) if go and p.get('state') != 'resumed' and (all_ or p.get('run') in ('*', run))]
    _restore(pauses)
    end, _ONCE = util.now() + datetime.timedelta(seconds=max_seconds), {}
    _MR_NOW.clear()
    if go:
        hooks.run('close_finished_runs')
        brd.set_crashed()
    low = {str(x).lower() for x in ([run] if run else picks or ())}
    todo, wf_dirs = _runs(hours, lambda s: all_ or low & {str(s['run']).lower(), str(s.get('runId') or '').lower()})
    for ri, s in enumerate(todo):
        if util.now() >= end:   # host + tracker calls add up per area: stop in time, say what is left
            print(f"partial: time budget ({max_seconds} s) used; {len(todo) - ri} run(s) not read: {', '.join(str(x['run']) for x in todo[ri:])}. Rerun: {crash.again(x['run'] for x in todo[ri:]) if picks else 'bossy.py start ' + ('' if go else '-List ') + '-Run <run> (one each)'}")
            pauses = []
            break
        if ow := sessions.owned_line(s, go):
            print(ow)
            continue
        if go and not picks and (why := crash.held(run=s['run'])):   # -All, or a run id: what the owner left out waits for its own word
            print(f"== {s['run']} not started: {why}")
            continue
        only = next((v for k, v in (picks or {}).items() if k.lower() == str(s['run']).lower()), None) or []
        if go:
            _agent_briefs(s, only)
        _run_lines(s, wf_dirs, go, only)
    for p in pauses:   # '*' pause resumed for one run: others stay paused
        def upd(j):
            if all_ or j.get('run') != '*':
                return {**j, 'state': 'resumed', 'resumedAt': paths.kit_stamp()}
            return {**j, 'released': list(dict.fromkeys(x for x in list(j.get('released') or []) + [run] if x))}
        util.update_entry(p['_file'], upd)
    if not todo:
        print('nothing to relaunch' if go else 'no stopped workflow run')
    return 0


# ---- start: the owner's start word: its stops go, then one start line per run
def no_deploy(b):
    return ' Start or repeat no deploy: read what its target runs and report it.' if b.get('type') == 'opsy' else ''


def _agent_lines(rows, mine, goal='', takeover=''):
    """One Agent call per agent of these board rows (its newest row) with an open checkpoint; one no cleared stop covered and that still beats goes on by itself (takeover: the caller ended it)."""
    from bossy.lib import orphans, units
    out, last = [], {}
    for b in sorted(rows, key=lambda b: str(b.get('beat') or '')):
        last[b.get('agent')] = b
    for a, b in last.items():
        ck = units.state(b)
        if b.get('type') == 'coordinator' or any(b.get(k) for k in ('handoffBrief', 'takenOverBy', 'finished')) or ck.get('done') or not (ck or goal):
            continue
        by = [s for s in mine if stops.covers(s, stops.unit_of(own=False, agent=a, run=b.get('run')))]
        covered, beat = bool(by), util.minutes_since(b.get('beat'), None, 1e9)
        if not covered and a != takeover and b.get('status') != 'left' and util.holder_alive(b) is not False and beat < util.fparam('idle.beatMinutes'):
            out.append(f'{a} still runs: nothing to start. You ended it (TaskStop): the same call with -Takeover {a}')
            continue
        if covered and b.get('status') != 'left' and util.holder_alive(b) is True and beat < max(util.fparam('idle.beatMinutes'), *(util.minutes_since(s.get('at'), None, 1e9) for s in by)):   # it may not have seen the stop
            out.append(f'{a} may still run (its last beat is {int(beat)} min old): TaskStop it first, then this call:')
        g = goal or f'run {b.get("run")}'
        if ck.get('unit'):   # its place is in the work record
            try:
                out.append(orphans.format_agent(b['type'], f'go on with {g}', units.prompt(ck['unit'])))
            except (work.Held, work.Lost) as e:   # one bad record never keeps the others' lines back
                out.append(f'NOT STARTED {a}: {e}')
            continue
        out.append(orphans.format_agent(b.get('type') or 'devy', f'go on with {g}', f"Go on with {g}: board join -Agent {a} -Run '{b.get('run')}' -Resume, then your checkpoint's next step; never redo a finished one." + ('' if ck or not b.get('transcript') else f" It has no checkpoint: its order is in its transcript, {b['transcript']}.") + no_deploy(b)))
    return out


@cli.aliases(all_=['All'], list_=['List'], ask=['Ask'], pick=['Pick'], takeover=['Takeover'])
def start(*, run='', task='', all_=False, list_=False, ask='', pick='', word='', takeover='', wait: float = 0, hours: int = 168, max_seconds: int = 150):
    """Start stopped or crashed work on the owner's word (`bossy.py start`), or list it (-List). It never starts a deploy."""
    from bossy.lib import crash, launch, units
    seen = stops.stops()
    _ONCE.clear()   # each command reads host and tracker afresh
    if list_:
        for s in seen:
            print(f'{stops.names(s)}')
        start_runs(run, not run, hours=hours, max_seconds=max_seconds, go=False)
        if not run:
            util.emit(crash.lines(hours, seconds=60) + crash.left_lines(hours))
            _owed(hours)
        return 0
    if ask:
        return crash.answer(ask, pick, word, wait=wait, max_seconds=max_seconds)
    if bool(run) + bool(task) + bool(all_) != 1:
        print('usage: bossy.py start -Task <id> | -Run <run> | -All [-Word "<the owner\'s words>"] [-Takeover <agent you ended>] [-Wait <min> for the network] | -List [-Run <run>] | -Ask <id> [-Pick all|none|1,3]')
        return 2
    mine = [s for s in seen if all_ or (s.get('scope'), str(s.get('name')).lower()) == (('run', run.lower()) if run else ('task', task.lower()))]
    crash.refresh()
    if not mine and (n := crash.unanswered(run, task)):   # its question comes first; a stop the owner lifts here is his word already
        print(n)
        return 1
    unit = {'run': run} if run else {'task': task} if task else {'run': 'kit-start'}
    held = next((s for s in seen if s not in mine and stops.covers(s, stops.unit_of(own=False, **unit))), None)   # a wider stop holds: its own stop stays too, with what it took back
    if not held:
        stops.clear_stops([s['id'] for s in mine])   # only what was read above: a stop written since holds
        held = next((s for s in stops.stops() if stops.covers(s, stops.unit_of(own=False, **unit))), None)
    if held:
        print(stops.refusal(held, 'start'))
        return 1
    if mine:
        log.write_log('calls', 'start', {'stops': [s['id'] for s in mine], 'word': word})
        print(f"STARTED: {', '.join(map(stops.names, mine))} cleared")
    back = [m for s in mine for m in s.get('disarmed') or []]
    if back:
        print(f"  merge when green was taken back, set it again after a look at the head (devtools.py merge): {', '.join(back)}")
    took = [] if all_ else crash.take(run, task)   # left out of an answered crash ask: this word starts them
    if task and took:
        return crash.start_units(took, wait, max_seconds)
    if task:
        ids = stops.both_ids([task])
        rows = sorted((b for b in units.rows(util.read_json_files(paths.kit_path('board'))) if ids & {x.lower() for x in util.item_tasks(b.get('items'))}), key=lambda b: str(b.get('beat') or ''))
        going = [b for b in rows if not (c := units.state(b)).get('done') and (c or b.get('status') != 'left')]   # no checkpoint yet: open until it leaves
        util.emit(_agent_lines(going, mine, task, takeover) or _agent_lines(rows[-1:], mine, task, takeover) or f'no agent has open work on {task}: start it as new work')
        return 0

    def recent(b):   # beat within `hours`, counted back from a cleared stop: a stop over a weekend loses nobody
        age, own = util.minutes_since(b.get('beat'), None, 1e9), stops.unit_of(own=False, agent=b.get('agent'), run=b.get('run'))
        old = 24 * 60 if all_ else hours * 60   # param-ok: -All means today's work, not every old checkpoint
        return age < old or any(age < old + util.minutes_since(s.get('at'), None, 0) if s.get('scope') == 'all' else stops.covers(s, own) for s in mine)
    launched = {str(r.get('run')).lower() for r in launch.stopped_runs(hours=hours, all_=True)}
    solo = [u for u in took if u['kind'] != 'run']
    crash.start_units(solo, quiet=True)
    lines = _agent_lines([b for b in units.rows(util.read_json_files(paths.kit_path('board'))) if str(b.get('run') or '').lower() not in launched
                          and (all_ or str(b.get('run') or '').lower() == run.lower()) and recent(b) and (b.get('agent'), b.get('run') or '') not in {(u['agent'], u['run']) for u in solo}
                          and not crash.held(b.get('agent') or '', b.get('run') or '')], mine, takeover=takeover)
    util.emit(lines)   # agents started one by one: no launch record names them
    if (lines or solo) and run:
        return 0
    return start_runs(run, all_, wait=wait, hours=hours, max_seconds=max_seconds)
