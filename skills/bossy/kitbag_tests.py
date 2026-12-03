"""kitbag_tests.py (plugin): the kit test history (owner 2026-12-03) - each kit-tests run's per-check results, stability, the stable tier.

  python -X utf8 skills/bossy/kitbag.py tests record [-]   # stdin: one tests/kit-tests.ps1 run (JSON: at tree kind areas[a s x c[n s r]])
  python -X utf8 skills/bossy/kitbag.py tests record --import   # once: seed area rows from <logs>/kit-tests-areas.jsonl + kit-tests-*.txt
  python -X utf8 skills/bossy/kitbag.py tests stats [--json]   # areas and checks: stable / flaky / failing / young / active, seconds each
  python -X utf8 skills/bossy/kitbag.py tests audit [--out <file.md>] [--commits 30] [--json]   # duplicates, dead-code tests, slowest, pick time with the tier
Store: <main clone>/.state/kit-tests/history.jsonl (_paths kit-tests-history, STATE.md): one row per area run {at, tr (tree, 12),
k (pick|area|set|full|import), a, s (seconds), x (1 = the area failed), c ("<id>:<tenths>[!]" per check, ! = FAIL), n (names of new ids)}.
Rows older than kitTests.stableDays' ceil lose c and go unless among their area's newest kitTests.stableRuns-ceil rows.
Stable (rule-data-driven): an area with >= kitTests.stableRuns runs over >= kitTests.stableDays, every run green in its window (the last
stableDays days, at least the last stableRuns runs). Flaky: a pass and a fail on one tree in the window. Stable tier: stable, not
protected (guard areas, an Expect citing an owner or hard rule), names a code file: flow --impact-diff skips it when only the graph
picks it (a file it names still picks it); the weekly full run runs it; one failure ends its tier at once. Removal: audit proposals only.
Exit codes: 0 ok · 1 nothing recorded / no history · 2 usage error.
Sections: L20 store · L108 stability · L224 record · L315 audit
"""
import contextlib, datetime, hashlib, json, os, re, statistics, sys
import os.path as osp

# ---- store: the one append-only file in the main clone's .state
OWNER_RX = re.compile(r'(?i)\bowner\b|hard rule|\brule-[a-z]|standing rule')   # an Expect line citing an owner or hard rule
GUARD_RX = re.compile(r'''(?im)^\s*Expect\s+["'][^"'\n]*\bguard\b''')   # a guard check in an area of another name
CODE_EXT = ('.ps1', '.psm1', '.py', '.mjs', '.js', '.sh')

def store_path(kit=None):
    return kit_path('kit-tests-history', kit=main_clone(kit or KIT_DIR))

def norm(name):
    return re.sub(r'\s+', ' ', str(name).strip().lower())   # kit-tests.ps1 TEST-DUP: case and spaces ignored

def check_id(area, name):
    return hashlib.sha1(f'{area}|{norm(name)}'.encode('utf-8')).hexdigest()[:8]

def when(s):
    try:
        t = datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None

def read_rows(path):
    out = []
    try:
        with open(path, encoding='utf-8') as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get('a') and when(r.get('at')):
                    out.append(r)
    except OSError:
        pass
    return out

def window_param(key):
    """A window setting as the main clone sees it (a worktree has no learned state): env / pins / learned there, else kit_param;
    clamped to the registry's floor and ceil."""
    sp = param_spec(((load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('params') or {}).get(key, ''))
    v, main = None, main_clone(KIT_DIR)
    if osp.normcase(main) != osp.normcase(KIT_DIR) and not os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper()):
        st = state_read(kit_path('param-state', kit=main)) or {}
        v = ((st.get('pins') or {}).get(key + '|') or {}).get('value')
        v = v if v is not None else (((st.get('byKey') or {}).get(key) or {}).get('_') or {}).get('value')
    v = float(v) if v is not None else kit_param(key)
    lo, hi = float(sp.get('floor') or 0), float(sp.get('ceil') or 0)
    return max(lo, min(hi, v)) if hi else max(lo, v)

def window():
    sp = (load_json(osp.join(KIT_DIR, PARAMS_JSON))[0] or {}).get('params') or {}
    return {'runs': int(window_param('kitTests.stableRuns')), 'days': window_param('kitTests.stableDays'),
            'runsCeil': int(float(param_spec(sp.get('kitTests.stableRuns', '')).get('ceil') or 100)),
            'daysCeil': float(param_spec(sp.get('kitTests.stableDays', '')).get('ceil') or 60)}

def rotate(path, rows, w, now):
    """By age: past stableDays' ceil a row loses its detail (c) and goes unless among its area's newest runsCeil (any window fits);
    names carried to the first remaining use. Rewrites only when that changes something, at most once a day (a day's slack)."""
    cut_r = now - datetime.timedelta(days=w['daysCeil'] + 1)
    names = {k: v for r in rows for k, v in (r.get('n') or {}).items()}
    per, keep, changed = {}, [], False
    for r in reversed(rows):
        per[r['a']] = per.get(r['a'], 0) + 1
        if when(r['at']) < cut_r and per[r['a']] > w['runsCeil']:
            changed = True
            continue
        if when(r['at']) < cut_r and 'c' in r:
            r, changed = {k: v for k, v in r.items() if k != 'c'}, True
        keep.append(r)
    if not changed:   # nothing aged out: no rewrite (rule-minimal-disk)
        return rows
    keep = [{k: v for k, v in r.items() if k != 'n'} for r in reversed(keep)]
    seen = set()
    for r in keep:
        new = {i: names[i] for i in (x.split(':')[0] for x in (r.get('c') or '').split()) if i not in seen and i in names}
        seen |= set(new)
        if new:
            r['n'] = new
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        fh.writelines(json.dumps(r, separators=(',', ':'), ensure_ascii=False) + '\n' for r in keep)
    try:
        os.replace(tmp, path)
    except OSError:   # a reader holds it (Windows): the next run retries
        os.remove(tmp)
        return rows
    return keep

# ---- stability: per area and per check, over the learned window
def judge(runs, w, now):
    """runs: [(at, tree, ok)] oldest first -> (state, window runs). young: under stableRuns runs or stableDays days of history."""
    if not runs:
        return 'young', []
    start = now - datetime.timedelta(days=w['days'])
    win = [r for r in runs if r[0] >= start]
    if len(win) < w['runs']:
        win = runs[-w['runs']:]
    trees = {}
    for at, tr, ok in win:
        if tr:
            trees.setdefault(tr, set()).add(ok)
    if any(len(v) == 2 for v in trees.values()):
        return 'flaky', win
    if not runs[-1][2]:
        return 'failing', win
    if not all(ok for _, _, ok in win):
        return 'active', win
    if len(runs) < w['runs'] or now - runs[0][0] < datetime.timedelta(days=w['days']):
        return 'young', win
    return 'stable', win

def area_files(kit):
    """{area: its tests/<area>.tests.ps1 text}."""
    d, out = osp.join(kit, 'tests'), {}
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if f.endswith('.tests.ps1'):
            with open(osp.join(d, f), encoding='utf-8-sig', errors='replace') as fh:
                out[f[:-10]] = fh.read()
    return out

def kit_files(kit):
    rc, out, _ = git(kit, 'ls-files', timeout=30)
    if not rc:
        return [x for x in out.split('\n') if x]
    return [osp.relpath(osp.join(r, f), kit).replace('\\', '/') for r, ds, fs in os.walk(kit)
            for f in fs if not re.search(r'(^|[\\/])(\.git|\.runtime|\.state|node_modules)([\\/]|$)', osp.relpath(r, kit))]

def keep_reasons(kit, texts=None):
    """{area: why it never leaves the normal tier}: guard areas, an Expect citing an owner or hard rule, no code file named."""
    texts = texts or area_files(kit)
    code = sorted({osp.basename(f) for f in kit_files(kit) if f.endswith(CODE_EXT) and not f.startswith('tests/')}, key=len, reverse=True)
    rx = re.compile(r'(?<![\w.-])(?:' + '|'.join(map(re.escape, code)) + r')(?![\w-])') if code else None
    out = {}
    for a, t in texts.items():
        if a.startswith('guard') or GUARD_RX.search(t):
            out[a] = 'guard area' if a.startswith('guard') else 'holds a guard test'
        elif any('Expect' in ln and OWNER_RX.search(ln) for ln in t.split('\n')):
            out[a] = 'cites an owner or hard rule'
        elif not rx or not rx.search(t):
            out[a] = 'names no code file'
    return out

def stats(kit=None, rows=None, now=None):
    kit, now = kit or KIT_DIR, now or datetime.datetime.now(datetime.timezone.utc)
    w, path = window(), store_path(kit)
    rows = read_rows(path) if rows is None else rows
    by_a, by_c, names, ca = {}, {}, {}, {}
    for r in sorted(rows, key=lambda r: when(r['at'])):
        at = when(r['at'])
        by_a.setdefault(r['a'], []).append((at, r.get('tr', ''), not r.get('x'), r.get('s')))
        names.update(r.get('n') or {})
        for x in (r.get('c') or '').split():
            i, _, t = x.partition(':')
            ca[i] = r['a']
            by_c.setdefault(i, []).append((at, r.get('tr', ''), not t.endswith('!'), float(t.rstrip('!')) / 10 if t.rstrip('!') else None))
    texts = area_files(kit)
    keep = keep_reasons(kit, texts)
    out = {'window': {'runs': w['runs'], 'days': w['days']}, 'store': {'path': path, 'rows': len(rows),
           'bytes': osp.getsize(path) if osp.isfile(path) else 0, 'from': min((r['at'] for r in rows), default='')},
           'areas': {}, 'checks': {}, 'tier': [], 'kept': {}, 'fix': [], 'flaky7': {'areas': [], 'checks': []}}
    since7 = now - datetime.timedelta(days=7)
    for kind, src in (('areas', by_a), ('checks', by_c)):
        cls = {k: {'n': 0, 's': 0.0} for k in ('stable', 'flaky', 'failing', 'active', 'young')}
        for key, runs in src.items():
            t7 = {}   # the dashboard tile (owner 2026-12-03): one tree failed and passed in the last 7 days, whatever the window
            for at, tr, ok, _ in runs:
                if tr and at >= since7:
                    t7.setdefault(tr, set()).add(ok)
            if any(len(v) == 2 for v in t7.values()):
                out['flaky7'][kind].append(key if kind == 'areas' else f"{ca.get(key, '')} · {names.get(key, key)}")
            st, win = judge([x[:3] for x in runs], w, now)
            secs = [x[3] for x in runs if x[3] is not None][-w['runs']:]
            mean = statistics.fmean(secs) if secs else 0.0
            cls[st]['n'] += 1
            cls[st]['s'] = round(cls[st]['s'] + mean, 1)
            if kind == 'areas' and st == 'stable' and key in texts:   # a deleted area file: no tier
                if key in keep:
                    out['kept'][key] = keep[key]
                else:
                    out['tier'].append(key)
            if st in ('flaky', 'failing'):
                out['fix'].append({'kind': st, 'area': key if kind == 'areas' else ca.get(key, ''), 'check': '' if kind == 'areas' else names.get(key, key),
                                   'fails': sum(1 for x in win if not x[2]), 'runs': len(win)})
        out[kind] = cls
    out['tier'].sort()
    out['flaky7'] = {k: sorted(v) for k, v in out['flaky7'].items()}
    out['tierSeconds'] = round(sum(statistics.fmean([x[3] for x in by_a[a] if x[3] is not None] or [0]) for a in out['tier']), 1)
    out['fix'].sort(key=lambda f: (f['kind'] != 'flaky', f['area'], f['check']))
    return out

def stable_tier(kit=None):
    """The areas flow --impact-diff may skip when only the graph picks them (KIT_TESTS_TIER=off: none)."""
    if os.environ.get('KIT_TESTS_TIER') == 'off':
        return set()
    key = osp.normcase(kit or KIT_DIR)
    if key not in _TIER:   # once per process: pick_areas asks per changed file
        try:
            _TIER[key] = set(stats(kit)['tier'])
        except Exception:   # a broken history never narrows a pick
            _TIER[key] = set()
    return _TIER[key]

_TIER = {}

# ---- record: one kit-tests run -> one row per area
def streak_obs(prev, now):
    """A failure after a green streak: the streak's runs and days (kitTests.stableRuns / stableDays learn the window from them)."""
    n, first = 0, None
    for r in reversed(prev):
        if r.get('x'):
            break
        n, first = n + 1, when(r['at'])
    if n:
        param_obs('kitTests.stableRuns', n, 'area')
        param_obs('kitTests.stableDays', (now - first).total_seconds() / 86400, 'area')

def record(run, path=None, now=None):
    if not path and not osp.isfile(store_path()):   # the store's first run: the history the logs still hold
        import_logs()
    path, now = path or store_path(), now or datetime.datetime.now(datetime.timezone.utc)
    os.makedirs(osp.dirname(path), exist_ok=True)
    with locked(path):
        rows = read_rows(path)
        known = {i for r in rows for i in (r.get('n') or {})}
        new = []
        for ar in run.get('areas') or []:
            a = str(ar.get('a') or '')
            if not a:
                continue
            row = {'at': kit_stamp('stored', now), 'tr': str(run.get('tree') or '')[:12], 'k': run.get('kind') or 'area', 'a': a}
            if ar.get('s') is not None:
                row['s'] = int(ar['s'])
            row['x'] = 1 if ar.get('x') else 0
            cs, nm = [], {}
            for c in ar.get('c') or []:
                i = check_id(a, c.get('n', ''))
                cs.append(i + ':' + ('' if c.get('s') is None else str(int(round(float(c['s']) * 10)))) + ('!' if str(c.get('r')).upper().startswith('F') else ''))
                if i not in known:
                    nm[i] = str(c.get('n', ''))[:200]
                    known.add(i)
            if cs:
                row['c'] = ' '.join(cs)
            if nm:
                row['n'] = nm
            if row['x']:
                streak_obs([r for r in rows if r['a'] == a], now)
            new.append(row)
        with open(path, 'a', encoding='utf-8') as fh:
            fh.writelines(json.dumps(r, separators=(',', ':'), ensure_ascii=False) + '\n' for r in new)
        rotate(path, rows + new, window(), now)
    return len(new)

LOG_AREA = re.compile(r'^== ([\w-]+) \((\d+) s\)(?::\s*(\d+) passed(?:, (\d+) failed)?)?', re.M)

def log_runs(logs):
    """The kit-tests-*.txt logs: [(at, {area: (seconds, failed)})], at = the file's time."""
    out = []
    for f in sorted(os.listdir(logs)) if osp.isdir(logs) else []:
        if re.match(r'kit-tests-.*\.txt$', f):
            p = osp.join(logs, f)
            with open(p, encoding='utf-8', errors='replace') as fh:
                t = fh.read()
            m = {a: (int(s), bool(fl and int(fl))) for a, s, _, fl in LOG_AREA.findall(t)}
            if m:
                out.append((datetime.datetime.fromtimestamp(osp.getmtime(p), datetime.timezone.utc), m, f))
    return out

def import_logs(path=None):
    """Seed: each kit-tests-areas.jsonl record and each older full log as area rows (k import), once (an import row: skip)."""
    path = path or store_path()
    if any(r.get('k') == 'import' for r in read_rows(path)):
        return 0
    logs = kit_path('logs', kit=main_clone(KIT_DIR))
    recs = []
    with contextlib.suppress(OSError), open(osp.join(logs, 'kit-tests-areas.jsonl'), encoding='utf-8-sig') as fh:
        for line in fh:
            with contextlib.suppress(ValueError):
                recs.append(json.loads(line))
    recs = [r for r in recs if isinstance(r, dict)]
    first = min((when(r.get('at')) for r in recs if when(r.get('at'))), default=None)
    new = [{'at': kit_stamp('stored', when(r['at'])), 'tr': str(r.get('tree') or '')[:12], 'k': 'import', 'a': a, 'x': int(v != 'pass')}
           for r in recs if when(r.get('at')) for a, v in (r.get('areas') or {}).items()]
    for at, m, _ in log_runs(logs):
        if not first or at < first:
            new += [{'at': kit_stamp('stored', at), 'tr': '', 'k': 'import', 'a': a, 's': s, 'x': int(fl)} for a, (s, fl) in m.items()]
    new.sort(key=lambda r: r['at'])
    os.makedirs(osp.dirname(path), exist_ok=True)
    with locked(path):
        rows = read_rows(path)
        if any(r.get('k') == 'import' for r in rows):   # a parallel first run imported meanwhile
            return 0
        with open(path, 'w', encoding='utf-8') as fh:   # history first, then what was recorded since
            fh.writelines(json.dumps(r, separators=(',', ':')) + '\n' for r in sorted(new + rows, key=lambda r: when(r['at'])))
    return len(new)

# ---- audit: a one-time report of what to cut (proposals only) and what the tier saves
EXPECT = re.compile(r'''\bExpect\s+(?:"((?:[^"`]|`.)*)"|'((?:[^']|'')*)')\s+(.+?)\s*$''')
PATH_REF = re.compile(r'''(?:\$src[/\\]|Join-Path\s+\$src\s+['"])((?:skills|workflows|agents|hooks|docs|rules|\.githooks)/[\w./-]+\.(?:ps1|psm1|py|mjs|js|json|md|sh))(?![\w-])''')   # the source kit's files, not a test's fixtures
FN_CALL = re.compile(r'(?<![\w$-])((?:Get|Set|New|Test|Invoke|Add|Remove|Update|Read|Write|Format|Start|Stop|Resolve|Find|Select|Clear|Close|Complete|Send|Use|Wait|Show|Merge|Register|Enter|Exit)-Kit\w+)\b')

def expects(texts):
    for a, t in texts.items():
        for n, ln in enumerate(t.split('\n'), 1):
            m = EXPECT.search(ln)
            if m:
                yield a, n, (m.group(1) if m.group(1) is not None else m.group(2)), re.sub(r'\s+', ' ', m.group(3))

def duplicates(texts):
    """Two Expects whose condition is the same code and whose names say the same (case, spaces, digits ignored): one behaviour, two
    checks. Static: a candidate list for the owner, never cut."""
    by = {}
    for a, n, name, cond in expects(texts):
        if len(cond) < 25 or '$' not in cond:   # short or constant conditions ($true, $ok) prove nothing alike
            continue
        by.setdefault(cond, []).append((a, n, name))
    out = []
    for cond, hits in by.items():
        seen = {}
        for a, n, name in hits:
            seen.setdefault(re.sub(r'\d+', '#', norm(re.sub(r'\$\(.*?\)|\$\w+', '', name))), []).append(f'{a}:{n}')
        out += [{'where': v, 'name': k, 'cond': cond[:120]} for k, v in seen.items() if len(v) > 1]
    return sorted(out, key=lambda d: d['where'])

def dead_refs(kit, texts):
    """Per area: kit paths it names that no longer exist, Kit functions it calls that no file defines (code it tests was deleted)."""
    files = set(kit_files(kit))
    defs = set()
    for f in files:
        if f.endswith(('.ps1', '.psm1')):
            try:
                with open(osp.join(kit, f), encoding='utf-8-sig', errors='replace') as fh:
                    defs |= set(re.findall(r'(?i)\bfunction\s+(?:script:|global:)?([\w-]+)', fh.read()))
            except OSError:
                pass
    for t in texts.values():   # stubs a test writes (a fake adapter in a string) are its own, not deleted code
        defs |= set(re.findall(r'(?i)\bfunction\s+(?:script:|global:)?([\w-]+)', t))
    defs = {d.lower() for d in defs}
    out = {}
    for a, t in texts.items():
        miss_p = sorted({p for p in PATH_REF.findall(t) if p not in files and not re.search(r'[*<>{]|\.local\.|/x\.|example', p)})
        miss_f = sorted({f for f in FN_CALL.findall(t) if f.lower() not in defs})
        if miss_p or miss_f:
            out[a] = {'paths': miss_p, 'functions': miss_f}
    return out

def area_seconds(rows, logs):
    """{area: median seconds} over the store's rows and the logs."""
    s = {}
    for r in rows:
        if r.get('s') is not None:
            s.setdefault(r['a'], []).append(r['s'])
    for _, m, _ in log_runs(logs):
        for a, (sec, _) in m.items():
            s.setdefault(a, []).append(sec)
    return {a: statistics.median(v) for a, v in s.items()}

def candidates(rows, keep, texts, w):
    """The tier once the window fills: areas green in every recorded run, >= stableRuns runs (the days rule waits for history)."""
    runs = {}
    for r in rows:
        runs.setdefault(r['a'], []).append(not r.get('x'))
    return sorted(a for a, v in runs.items() if a in texts and a not in keep and len(v) >= w['runs'] and all(v))

def replay(kit, n, tier):
    """The impact pick of each of the last n code commits on origin/main, without and with the tier: [(sha, before, after)]."""
    fl = plugin('flow')
    k = fl.load(kit)
    data, texts = fl.page_data(k, []), {f: k.texts.get(f, '') for f in k.files}
    shas = git(kit, 'log', '--first-parent', '--format=%H', f'-{n * 3}', 'origin/main', timeout=30)[1].split()
    out = []
    for sha in shas:
        ch = [f for f in git(kit, 'diff', '--name-only', '--no-renames', f'{sha}^', sha, timeout=30)[1].split('\n') if f in k.fileset]
        if not any(f.endswith(CODE_EXT) for f in ch):
            continue
        b, a = set(), set()
        for f in ch:
            b |= set(fl.pick_areas(kit, data, texts, f, f'{sha}^..{sha}', stable=set())[0])   # hunks of that commit, not up to the worktree
            a |= set(fl.pick_areas(kit, data, texts, f, f'{sha}^..{sha}', stable=tier)[0])
        out.append((sha[:10], sorted(b), sorted(a)))
        if len(out) >= n:
            break
    return out

def audit(kit, flags):
    texts, w = area_files(kit), window()
    rows, logs = read_rows(store_path(kit)), kit_path('logs', kit=main_clone(kit))
    keep, secs = keep_reasons(kit, texts), area_seconds(rows, logs)
    st = stats(kit, rows)
    tier = candidates(rows, keep, texts, w)
    rep = replay(kit, int(flags.get('--commits') or 30), set(tier)) if tier else []
    cost = lambda xs: sum(secs.get(x, 0) for x in xs)
    wall = lambda xs: max([secs.get(x, 0) for x in xs] or [0])
    pick = {'runs': len(rep), 'beforeSeconds': round(statistics.fmean([cost(b) for _, b, _ in rep]), 1) if rep else 0,
            'afterSeconds': round(statistics.fmean([cost(a) for _, _, a in rep]), 1) if rep else 0,
            'beforeWall': round(statistics.fmean([wall(b) for _, b, _ in rep]), 1) if rep else 0,
            'afterWall': round(statistics.fmean([wall(a) for _, _, a in rep]), 1) if rep else 0,
            'beforeAreas': round(statistics.fmean([len(b) for _, b, _ in rep]), 1) if rep else 0,
            'afterAreas': round(statistics.fmean([len(a) for _, _, a in rep]), 1) if rep else 0}
    runs = {}
    for r in rows:   # one run = its rows' time; pick-sized (<= kitTests.maxAreas areas): the runs agents made
        runs.setdefault(r['at'], []).append(r['a'])
    real = [v for v in runs.values() if len(v) <= kit_param('kitTests.maxAreas')]
    pick.update({'logged': len(real), 'loggedAreas': round(statistics.fmean([len(v) for v in real]), 1) if real else 0,
                 'loggedSeconds': round(statistics.fmean([cost(v) for v in real]), 1) if real else 0,
                 'loggedWall': round(statistics.fmean([wall(v) for v in real]), 1) if real else 0})
    with contextlib.suppress(OSError), open(osp.join(kit, 'tests', 'kit-tests.ps1'), encoding='utf-8-sig') as fh:   # the essential set: every area not in $extended
        m = re.search(r"(?m)^\$extended = @\(([^)]*)\)", fh.read())
        ess = sorted(a for a in texts if a not in re.findall(r"'([\w-]+)'", m.group(1) if m else ''))
        pick.update({'essAreas': len(ess), 'essSeconds': round(cost(ess)), 'essAfterAreas': len([a for a in ess if a not in tier]),
                     'essAfterSeconds': round(cost([a for a in ess if a not in tier]))})
    flaky = [f for f in st['fix'] if f['kind'] == 'flaky']
    res = {'window': st['window'], 'history': st['store'], 'areas': st['areas'], 'candidates': tier, 'kept': keep, 'pick': pick,
           'replay': [{'sha': s, 'before': b, 'after': a} for s, b, a in rep], 'flaky': flaky,
           'failing': [f for f in st['fix'] if f['kind'] == 'failing'], 'duplicates': duplicates(texts), 'dead': dead_refs(kit, texts),
           'slowest': sorted(({'area': a, 'seconds': s} for a, s in secs.items()), key=lambda d: -d['seconds'])[:15]}
    if flags.get('--json'):
        print(json.dumps(res, indent=1))
    md = audit_md(res)
    if isinstance(flags.get('--out'), str):
        os.makedirs(osp.dirname(osp.abspath(flags['--out'])), exist_ok=True)
        with open(flags['--out'], 'w', encoding='utf-8') as fh:
            fh.write(md)
        print(f"tests audit: {flags['--out']}")
    elif not flags.get('--json'):
        print(md)
    return 0

def audit_md(r):
    p, h = r['pick'], r['history']
    L = [f"# Kit tests audit {kit_stamp('display')}", '',
         f"History: {h['rows']} area rows since {h['from'][:10] or '-'} ({h['path']}); window {r['window']['runs']} runs / {r['window']['days']:g} days.",
         '', '## Pick run time (replay of the last code commits on origin/main)',
         f"- commits replayed: {p['runs']}; candidate stable tier: {len(r['candidates'])} areas ({', '.join(r['candidates']) or 'none'})",
         f"- areas per pick: {p['beforeAreas']} -> {p['afterAreas']}",
         f"- area-seconds per pick (sum, median area time): {p['beforeSeconds']} -> {p['afterSeconds']}",
         f"- wall per pick (slowest area, parallel run): {p['beforeWall']} -> {p['afterWall']} s",
         f"- essential set (idle, once per kit change): {p.get('essAreas')} -> {p.get('essAfterAreas')} areas, {p.get('essSeconds')} -> {p.get('essAfterSeconds')} area-s",
         f"- logged pick-sized runs: {p['logged']}, {p['loggedAreas']} areas, {p['loggedSeconds']} area-s, {p['loggedWall']} s wall each (median area times)",
         '- candidates: green in every recorded run; an area joins the live tier (tests stats) once its window of history fills (rule-data-driven)', '',
         '## Flaky (fix, not hidden)'] + [f"- {f['area']}{' · ' + f['check'] if f['check'] else ''}: {f['fails']} of {f['runs']} runs failed on a tree that also passed" for f in r['flaky']] + \
        (['- none'] if not r['flaky'] else []) + ['', '## Failing now'] + [f"- {f['area']}{' · ' + f['check'] if f['check'] else ''}: {f['fails']} of {f['runs']}" for f in r['failing']] + \
        (['- none'] if not r['failing'] else []) + ['', '## Slowest areas (median s)'] + [f"- {s['area']}: {s['seconds']:g}" for s in r['slowest']] + \
        ['', '## Duplicate candidates (same condition, same name; removal = owner proposal)'] + [f"- {', '.join(d['where'])}: {d['name'][:90]}" for d in r['duplicates']] + \
        (['- none'] if not r['duplicates'] else []) + ['', '## Tests of deleted code (removal = owner proposal)'] + \
        [f"- {a}: {', '.join(v['paths'] + v['functions'])[:300]}" for a, v in sorted(r['dead'].items())] + (['- none'] if not r['dead'] else []) + \
        ['', '## Never tiered', f"- {len(r['kept'])} areas: " + '; '.join(f'{a} ({w})' for a, w in sorted(r['kept'].items()))]
    return '\n'.join(L) + '\n'

# ---- command
def cmd_tests(a):
    flags, rest = parse_opts(a, {'--out', '--commits'})
    verb = rest[0] if rest else ''
    if verb == 'record':
        if flags.get('--import'):
            print(f'tests record --import: {import_logs()} area row(s) from the logs')
            return 0
        try:
            run = json.loads(sys.stdin.read() or '{}')
        except ValueError as e:
            print(f'tests record: stdin is no JSON ({e})', file=sys.stderr)
            return 2
        n = record(run)
        print(f'tests record: {n} area row(s) -> {store_path()}')
        return 0 if n else 1
    if verb == 'stats':
        s = stats()
        if flags.get('--json'):
            print(json.dumps(s, separators=(',', ':')))
            return 0
        print(f"kit tests: {s['store']['rows']} rows since {s['store']['from'][:10] or '-'}; window {s['window']['runs']} runs / {s['window']['days']:g} d")
        for kind in ('areas', 'checks'):
            print(f'  {kind}: ' + ' · '.join(f"{k} {v['n']} ({v['s']:g} s)" for k, v in s[kind].items()))
        print(f"  stable tier: {len(s['tier'])} area(s), {s['tierSeconds']:g} s{': ' + ', '.join(s['tier']) if s['tier'] else ''}")
        for f in s['fix']:
            print(f"  {f['kind'].upper()} {f['area']}{' · ' + f['check'] if f['check'] else ''}: {f['fails']} of {f['runs']} runs")
        return 0 if s['store']['rows'] else 1
    if verb == 'audit':
        return audit(KIT_DIR, flags)
    print(__doc__)
    return 2

COMMANDS = {'tests': cmd_tests}
ARGS = {'tests': ({'--json', '--import'}, {'--out', '--commits'}, False)}
