"""kitbag_tests.py (plugin): the kit test history (owner 2026-12-03) - each kit-tests run's per-check results, stability, the stable tier.

  python -X utf8 kitlib/bossy/kitbag.py tests record [-]   # stdin: one kitlib/tests/kit_tests.py run (JSON: at tree kind areas[a s x c[n s r]])
  python -X utf8 kitlib/bossy/kitbag.py tests record --import   # once: seed area rows from <logs>/kit-tests-areas.jsonl + kit-tests-*.txt
  python -X utf8 kitlib/bossy/kitbag.py tests stats [--json]   # areas and checks: stable / flaky / failing / young / active, seconds each
  python -X utf8 kitlib/bossy/kitbag.py tests audit [--out <file.md>] [--commits 30] [--json]   # duplicates, dead-code tests, slowest, pick time with the tier
  python -X utf8 kitlib/bossy/kitbag.py tests policy [--project <p>] [--dir <repo>] [--base <ref>] [--json]   # dry run: what tests.policy selects and flags
  python -X utf8 kitlib/bossy/kitbag.py tests coverage --build <raw dir> [--tree <id>] | --on   # the per-check coverage map of a wide run (kit_tests.py)
Policy (crafty testing.md Test policy): tests.policy.<project>; map <state>/kit-tests/coverage-<project>.json; adapters test-coverage.
Store: <main clone>/.state/kit-tests/history.jsonl (_paths kit-tests-history, STATE.md): one row per area run {at, tr (tree, 12),
k (pick|area|set|full|import), a, s (seconds), x (1 = the area failed), c ("<id>:<tenths>[!]" per check, ! = FAIL), n (names of new ids)}.
Rows older than kitTests.stableDays' ceil lose c and go unless among their area's newest kitTests.stableRuns-ceil rows.
Stable (rule-data-driven): an area with >= kitTests.stableRuns runs over >= kitTests.stableDays, every run green in its window (the last
stableDays days, at least the last stableRuns runs). Flaky: a pass and a fail on one tree in the window. Stable tier: stable, not
protected (guard areas, a test comment citing an owner or hard rule), names a code file: flow --impact-diff skips it when only the graph
picks it (a file it names still picks it); the weekly full run runs it; one failure ends its tier at once. Removal: audit proposals only.
Exit codes: 0 ok · 1 nothing recorded / no history · 2 usage error.
Sections: L25-127 store · L129-348 stability · L350-440 record · L442-605 audit · L607-853 policy ·
  L855-900 lint TEST-REAL (owner 2026-12-04) · L902-925 lint TEST-BUGNAME (owner 2026-12-09) ·
  L927-1057 lint NAME-TESTPREFIX (owner 2026-12-04)
"""
import ast, bisect, contextlib, datetime, hashlib, itertools, json, os, re, statistics, sys
import os.path as osp

# ---- store: the one append-only file in the main clone's .state
OWNER_RX = re.compile(r'(?i)\bowner\b|hard rule|\brule-[a-z]|standing rule')   # a test's comment or docstring citing an owner or hard rule
GUARD_RX = re.compile(r'(?im)^\s*def\s+test_\w*guard')   # a guard check in an area of another name
CODE_EXT = ('.py', '.js', '.sh')

def store_path(kit=None):
    return kit_path('kit-tests-history', kit=main_clone(kit or KIT_DIR))

def norm(name):
    return re.sub(r'\s+', ' ', str(name).strip().lower())   # case and spaces ignored

def stem(name):
    """A check's name without its run values: the trailing (...) group, or an unclosed one (a stored name cut at 200 chars).
    Expect texts end in interpolated values: each run got its own id ("Failing now" listed one check 9 times)."""
    s, st = str(name).rstrip(), []
    for i, ch in enumerate(s):
        if ch == '(':
            st.append(i)
        elif ch == ')' and st:
            j = st.pop()
            if i == len(s) - 1 and not st:
                return s[:j].rstrip() or s
    return (s[:st[0]].rstrip() or s) if st else s

def check_id(area, name):
    return hashlib.sha1(f'{area}|{norm(stem(name))}'.encode('utf-8')).hexdigest()[:8]

def when(s):
    """Parse ISO timestamp string s into UTC-aware datetime, or None."""
    try:
        t = datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None

def read_rows(path):
    """Read non-empty JSONL test-history records from path."""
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
    """Return configured rolling history retention window duration from params registry."""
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
def flaky_tree(runs):
    """True when one tree (run[1]) both passed and failed (run[2]) among runs."""
    bad = {r[1] for r in runs if not r[2]} - {''}
    return bool(bad) and any(r[2] and r[1] in bad for r in runs)

def since(runs, at):
    """Index of the first of runs (oldest first) at or after at."""
    return bisect.bisect_left(runs, at, key=lambda r: r[0])

def judge(runs, w, now, red=True):
    """runs: [(at, tree, ok, ...)] oldest first -> (state, window runs). young: under stableRuns runs or stableDays days of history.
    red False: none of them failed (most checks), nothing to look for."""
    if not runs:
        return 'young', []
    young = len(runs) < w['runs'] or now - runs[0][0] < datetime.timedelta(days=w['days'])
    if not red:
        return 'young' if young else 'stable', runs
    start = now - datetime.timedelta(days=w['days'])
    win = runs[since(runs, start):]
    if len(win) < w['runs']:
        win = runs[-w['runs']:]
    if flaky_tree(win):
        return 'flaky', win
    if not runs[-1][2]:
        return 'failing', win
    if not all(r[2] for r in win):
        return 'active', win
    return 'young' if young else 'stable', win

CLASSES = ('stable', 'flaky', 'failing', 'active', 'young')

def classes(src, w, end, red=None):
    """{class: {n, s}} over the runs before end (red: the keys that ever failed, None = any; s = the sum of each key's mean seconds over its last stableRuns runs)."""
    cls = {k: {'n': 0, 's': 0.0} for k in CLASSES}
    for key, runs in src.items():
        rs = runs[:since(runs, end)]
        if rs:
            tally(cls, judge(rs, w, end, red is None or key in red)[0], rs, w)
    return cls

def tally(cls, st, runs, w):
    """Count one key in class st of cls, adding its mean seconds over its last stableRuns timed runs."""
    secs = list(itertools.islice((x[3] for x in reversed(runs) if x[3] is not None), w['runs']))
    cls[st]['n'] += 1
    cls[st]['s'] = round(cls[st]['s'] + (statistics.fmean(secs) if secs else 0.0), 1)

def by_day(by_a, by_c, w, now, ca=None, red=None):
    """Kit health rows (owner 2026-12-03), per local day of the last 7 with a run: runs (kit-tests runs), areas (area runs),
    min (area minutes), failed (checks that failed; a failed area without one: one), flaky (areas whose tree failed and passed), slow (top 3 areas by minutes),
    cls (the class table as of the day's end); and the 7 days' totals (failed / flaky: distinct)."""
    loc, ca = now.astimezone(), ca or {}
    days = [(loc - datetime.timedelta(days=i)).date() for i in range(6, -1, -1)]
    per = {d: {'ats': set(), 'n': 0, 'sec': {}, 'fa': set(), 'fl': set(), 'bad': set()} for d in days}
    since7 = now - datetime.timedelta(days=7)   # flaky7's window; param-ok: flaky7 = 7 days by name
    for a, runs in by_a.items():   # one pass over the history, each run into its day
        seen = {}
        for at, tr, ok, s in runs:
            d = per.get(at.astimezone().date())
            if d:
                d['ats'].add(at)
                d['n'] += 1
                d['sec'][a] = d['sec'].get(a, 0) + (s or 0)
                if tr and (not ok) in seen.get(tr, ()):
                    d['fl'].add(a)
                if not ok:
                    d['bad'].add(a)
            if tr and at >= since7:
                seen.setdefault(tr, set()).add(ok)
    for c in by_c if red is None else red & by_c.keys():
        for at, _, ok, _ in by_c[c]:
            if not ok and (d := per.get(at.astimezone().date())):
                d['fa'].add(c)
    out, tot = {}, {'runs': 0, 'areas': 0, 'min': 0.0, 'failed': set(), 'flaky': set(), 'sec': {}}
    for dd, d in per.items():
        ats, n_area, sec, fl = d['ats'], d['n'], d['sec'], d['fl']
        if not ats:
            continue
        end = min(now, datetime.datetime.combine(dd + datetime.timedelta(days=1), datetime.time(), loc.tzinfo))
        # a failed area with no failing check (crash, timeout, import rows): one entry
        fa = d['fa'] | {f'area:{a}' for a in d['bad'] - {ca.get(c) for c in d['fa']}}
        mins = sum(sec.values()) / 60
        out[dd.isoformat()] = {'runs': len(ats), 'areas': n_area, 'min': round(mins, 1), 'failed': len(fa), 'flaky': len(fl),
                               'slow': [[a, round(s / 60, 1)] for a, s in sorted(sec.items(), key=lambda x: -x[1])[:3]],
                               'cls': {'areas': classes(by_a, w, end, red), 'checks': classes(by_c, w, end, red)}}
        tot['runs'] += len(ats); tot['areas'] += n_area; tot['min'] += mins; tot['failed'] |= fa; tot['flaky'] |= fl
        for a, s in sec.items():
            tot['sec'][a] = tot['sec'].get(a, 0) + s
    week = {'runs': tot['runs'], 'areas': tot['areas'], 'min': round(tot['min'], 1), 'failed': len(tot['failed']), 'flaky': len(tot['flaky']),
            'slow': [[a, round(s / 60, 1)] for a, s in sorted(tot['sec'].items(), key=lambda x: -x[1])[:3]]}
    return out, week

def area_files(kit):
    """{area: its kitlib/tests/<marker>/test_<area>.py text} (area: _ as -)."""
    d, out = osp.join(kit, 'kitlib', 'tests'), {}
    for m in sorted(os.listdir(d)) if osp.isdir(d) else []:
        for f in sorted(os.listdir(osp.join(d, m))) if osp.isdir(osp.join(d, m)) else []:
            if f.startswith('test_') and f.endswith('.py'):
                with open(osp.join(d, m, f), encoding='utf-8-sig', errors='replace') as fh:
                    out[f[5:-3].replace('_', '-')] = fh.read()
    return out

def kit_files(kit):
    """List tracked repository files under kit directory via git ls-files."""
    rc, out, _ = git(kit, 'ls-files', timeout=kit_param('flow.gitTimeoutSec'))
    if not rc:
        return [x for x in out.split('\n') if x]
    return [osp.normpath(osp.join(osp.relpath(r, kit), f)).replace('\\', '/') for r, ds, fs in os.walk(kit)
            for f in fs if not re.search(r'(^|[\\/])(\.git|\.runtime|\.state|node_modules)([\\/]|$)', osp.relpath(r, kit))]

def keep_reasons(kit, texts=None):
    """{area: why it never leaves the normal tier}: guard areas, a test comment or docstring citing an owner or hard rule, no code file named."""
    texts = texts or area_files(kit)
    code = sorted({osp.basename(f) for f in kit_files(kit) if f.endswith(CODE_EXT) and not f.startswith('kitlib/tests/')}, key=len, reverse=True)
    rx = re.compile(r'(?<![\w.-])(?:' + '|'.join(map(re.escape, code)) + r')(?![\w-])') if code else None
    out = {}
    for a, t in texts.items():
        if a.startswith('guard') or GUARD_RX.search(t):
            out[a] = 'guard area' if a.startswith('guard') else 'holds a guard test'
        elif any(OWNER_RX.search(ln) for ln in t.split('\n') if re.match(r'\s*(#|"""|\'\'\'|def test_)', ln) or ' # ' in ln):
            out[a] = 'cites an owner or hard rule'
        elif not rx or not rx.search(t):
            out[a] = 'names no code file'
    return out

def stats(kit=None, rows=None, now=None, days=True):
    """Aggregate pass/fail/runtime test stats per area over the configured history window; days: the week's table too (half the time)."""
    kit, now = kit or KIT_DIR, now or datetime.datetime.now(datetime.timezone.utc)
    w, path = window(), store_path(kit)
    rows = read_rows(path) if rows is None else rows
    by_a, by_c, names, ca, red = {}, {}, {}, {}, set()   # red: the areas and checks that ever failed
    ids = {}   # (area, recorded name) -> (its check id, its stem): hashed once, not per result
    rows = sorted(rows, key=lambda r: when(r['at']))
    for r in rows:
        at = when(r['at'])
        by_a.setdefault(r['a'], []).append((at, r.get('tr', ''), not r.get('x'), r.get('s')))
        names.update(r.get('n') or {})
        if r.get('x'):
            red.add(r['a'])
        for x in (r.get('c') or '').split():
            i0, _, t = x.partition(':')
            i = i0
            if i0 in names:   # an id recorded with run values joins its check's history
                nm = names[i0]
                if (r['a'], nm) not in ids:
                    ids[r['a'], nm] = check_id(r['a'], nm), stem(nm)
                i, base = ids[r['a'], nm]
                if i != i0:
                    names.setdefault(i, base)
            ca[i] = r['a']
            sec = t.rstrip('!')
            if sec != t:
                red.add(i)
            by_c.setdefault(i, []).append((at, r.get('tr', ''), sec == t, float(sec) / 10 if sec else None))
    texts = area_files(kit)
    keep = keep_reasons(kit, texts)
    out = {'window': {'runs': w['runs'], 'days': w['days']}, 'store': {'path': path, 'rows': len(rows),
           'bytes': osp.getsize(path) if osp.isfile(path) else 0, 'from': min((r['at'] for r in rows), default='')},
           'areas': {}, 'checks': {}, 'tier': [], 'kept': {}, 'fix': [], 'flaky7': {'areas': [], 'checks': []}}
    since7 = now - datetime.timedelta(days=7)   # param-ok: flaky7 = 7 days by name
    state = {'areas': {}, 'checks': {}}
    for kind, src in (('areas', by_a), ('checks', by_c)):
        cls = {k: {'n': 0, 's': 0.0} for k in CLASSES}
        for key, runs in src.items():
            if key in red and flaky_tree(runs[since(runs, since7):]):   # the 7-day flaky list: one tree failed and passed in the last 7 days, whatever the window
                out['flaky7'][kind].append(key if kind == 'areas' else f"{ca.get(key, '')} · {names.get(key, key)}")
            st, win = judge(runs, w, now, key in red)
            state[kind][key] = st
            tally(cls, st, runs, w)
            if st in ('flaky', 'failing'):
                out['fix'].append({'kind': st, 'area': key if kind == 'areas' else ca.get(key, ''), 'check': '' if kind == 'areas' else names.get(key, key),
                                   'fails': sum(1 for x in win if not x[2]), 'runs': len(win)})
        out[kind] = cls
    # per-check tier (crafty testing.md Test policy): a check is tiered when stable; a young one rides on its area's stable record;
    # an area leaves the per-change and essential runs only when every check of its last run is tiered (the runner runs areas)
    last = {}
    for r in rows:
        if r.get('c'):
            last[r['a']] = [x.split(':')[0] for x in r['c'].split()]
    ctier = 0
    for a, ast_ in state['areas'].items():
        if a not in texts or ast_ != 'stable':   # per-check state only narrows the area's own stable record
            continue
        cs = last.get(a, [])
        ok = [i for i in cs if state['checks'].get(i) in ('stable', 'young')]
        if a in keep:
            out['kept'][a] = keep[a]
            continue
        ctier += len(ok)
        if len(ok) == len(cs):
            out['tier'].append(a)
    out['checkTier'] = ctier
    m = load_json(map_path('kit', kit))[0] if policy('kit', kit)['on'] else None
    if isinstance(m, dict) and m.get('units'):   # the dashboard's coverage line: the map's summary (build_map) + the newest receipt's gap
        rd = osp.join(kit_path('work', kit=main_clone(kit)), 'impact')
        rf = max((osp.join(rd, f) for f in (os.listdir(rd) if osp.isdir(rd) else []) if f.endswith('.json')), key=osp.getmtime, default='')
        g = next((r.get('gap') for r in reversed(((load_json(rf)[0] or {}).get('receipts') or []) if rf else []) if r.get('gap')), None)
        out['coverage'] = dict(m.get('summary') or {}, at=m.get('at', ''), tree=m.get('tree', ''), pct=round(100 * len(m['units']) / max(1, m.get('known') or 1), 1),
                               units=len(m['units']), known=m.get('known', 0), tests=len(m.get('tests') or {}), gap=g)
    out['tier'].sort()
    out['flaky7'] = {k: sorted(v) for k, v in out['flaky7'].items()}
    if days:
        out['byDay'], out['week'] = by_day(by_a, by_c, w, now, ca, red)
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
            _TIER[key] = set(stats(kit, days=False)['tier'])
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
    """Append a completed test run summary row to kit-tests history JSONL store."""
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
                    nm[i] = stem(c.get('n', ''))[:200]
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
        jsonio.write_atomic(path, ''.join(json.dumps(r, separators=(',', ':')) + '\n'   # history first, then what was recorded since
                                          for r in sorted(new + rows, key=lambda r: when(r['at']))))
    return len(new)

# ---- audit: a one-time report of what to cut (proposals only) and what the tier saves
TEST_DEF = re.compile(r'^\s*(?:async\s+)?def\s+(test_\w+)')
ASSERT = re.compile(r'^\s*assert\s+(.+?)\s*$')
PATH_REF = re.compile(r'''\bSRC\s*,\s*((?:['"][\w.-]+['"]\s*,\s*)*['"][\w.-]+['"])''')   # osp.join(SRC, 'skills', ...): the source kit's files, not a test's fixtures
FN_CALL = re.compile(r'''\bkitfn\(\s*['"]([\w.]+)['"]\s*,\s*['"](\w+)['"]''')   # kitfn('<module>', '<function>')

def expects(texts):
    """(area, line, test name, condition) per assert line of a test function."""
    for a, t in texts.items():
        name = ''
        for n, ln in enumerate(t.split('\n'), 1):
            d = TEST_DEF.match(ln)
            name = d.group(1) if d else '' if re.match(r'\s*(?:async\s+)?def\s|class\s|@|[A-Za-z_]\w*\s*[=(]', ln) else name   # a column-0 string or comment line stays in its test; a nested helper def ends it
            m = ASSERT.match(ln) if name else None
            if m:
                yield a, n, name, re.sub(r'\s+', ' ', m.group(1))


def duplicates(texts):
    """Two test asserts whose condition is the same code and whose names say the same (case, spaces, digits ignored): one behaviour, two
    checks. Static: a candidate list for the owner, never cut."""
    by = {}
    for a, n, name, cond in expects(texts):
        if len(cond) < 25:   # short conditions (ok, rc == 0) prove nothing alike
            continue
        by.setdefault(cond, {}).setdefault((a, name), n)   # one test asserting the same twice (before / after) is one check
    out = []
    for cond, hits in by.items():
        seen = {}
        for (a, name), n in hits.items():
            seen.setdefault(re.sub(r'\d+', '#', norm(name.replace('_', ' '))), []).append(f'{a}:{n}')
        out += [{'where': v, 'name': k, 'cond': cond[:120]} for k, v in seen.items() if len(v) > 1]
    return sorted(out, key=lambda d: d['where'])

def dead_refs(kit, texts):
    """Per area: kit paths it names that no longer exist, Kit functions it calls that no file defines (code it tests was deleted)."""
    files = set(kit_files(kit))
    defs = set()
    for f in files:
        if f.endswith('.py'):
            try:
                with open(osp.join(kit, f), encoding='utf-8-sig', errors='replace') as fh:
                    defs |= set(re.findall(r'(?m)^\s*def\s+(\w+)', fh.read()))
            except OSError:
                pass
    out = {}
    for a, t in texts.items():
        refs = {'/'.join(re.findall(r'''['"]([\w.-]+)['"]''', g)) for g in PATH_REF.findall(t)}
        miss_p = sorted({p for p in refs if re.match(r'(skills|workflows|agents|hooks|docs|rules|kitlib|\.githooks)/.+\.\w+$', p) and p not in files
                         and not re.search(r'[*<>{]|\.local\.|/x\.|example', p)})
        miss_f = sorted({f'{m}.{f}' for m, f in FN_CALL.findall(t) if f not in defs})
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
    fl, im = plugin('flow'), plugin('impact')
    k = fl.load(kit)
    data, texts = fl.page_data(k, []), {f: k.texts.get(f, '') for f in k.files}
    shas = git(kit, 'log', '--first-parent', '--format=%H', f'-{n * 3}', 'origin/main', timeout=kit_param('flow.gitTimeoutSec'))[1].split()
    out = []
    for sha in shas:
        ch = [f for f in git(kit, 'diff', '--name-only', '--no-renames', f'{sha}^', sha, timeout=kit_param('flow.gitTimeoutSec'))[1].split('\n') if f in k.fileset]
        if not any(f.endswith(CODE_EXT) for f in ch):
            continue
        b, a = set(), set()
        for f in ch:
            b |= set(im.pick_areas(kit, data, texts, f, f'{sha}^..{sha}', stable=set(), cover=False)[0])   # hunks of that commit, not up to the worktree
            a |= set(im.pick_areas(kit, data, texts, f, f'{sha}^..{sha}', stable=tier)[0])
        out.append((sha[:10], sorted(b), sorted(a)))
        if len(out) >= n:
            break
    return out

def audit(kit, flags):
    """Evaluate area coverage/staleness/runtime policy checks and emit audit findings."""
    texts, w = area_files(kit), window()
    rows, logs = read_rows(store_path(kit)), kit_path('logs', kit=main_clone(kit))
    keep, secs = keep_reasons(kit, texts), area_seconds(rows, logs)
    st = stats(kit, rows)
    tier = candidates(rows, keep, texts, w)
    rep = replay(kit, int(flags.get('--commits') or 30), set(tier)) if tier or load_map('kit', kit) else []   # after = tier + coverage pick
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
    with contextlib.suppress(OSError), open(osp.join(kit, 'kitlib', 'tests', 'kit_tests.py'), encoding='utf-8-sig') as fh:   # the essential set: every area not in EXTENDED
        ess = essential_areas(texts, fh.read())
        pick.update({'essAreas': len(ess), 'essSeconds': round(cost(ess)), 'essAfterAreas': len([a for a in ess if a not in tier]),
                     'essAfterSeconds': round(cost([a for a in ess if a not in tier]))})
    flaky = [f for f in st['fix'] if f['kind'] == 'flaky']
    cm = load_map('kit', kit)
    prop = proposals(kit, cm, rows) if cm else {}
    res = {'remove': prop, 'risky': risky(kit, cm) if cm else [], 'coverage': st.get('coverage'),'window': st['window'], 'history': st['store'], 'areas': st['areas'], 'candidates': tier, 'kept': keep, 'pick': pick,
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
        print(f"tests audit: {flags['--out']}", file=sys.stderr)   # stdout stays the --json document
    elif not flags.get('--json'):
        print(md)
    return 0

def audit_md(r):
    """Render kit-tests audit summary data as Markdown."""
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
        ['', '## Never tiered', f"- {len(r['kept'])} areas: " + '; '.join(f'{a} ({w})' for a, w in sorted(r['kept'].items()))] + \
        ['', '## Coverage (tests.policy kit; removal = owner proposal, never automatic)'] + \
        ([f"- map {c['at'][:16]}: {c['pct']} % of {c['known']} functions run by {c['tests']} checks"] if (c := r.get('coverage')) else ['- no map yet: the next wide run builds it']) + \
        [f"- {k}: {x['area']} · {x['name'][:90]}" + (f" (within {x['within']})" if x.get('within') else '') for k, v in sorted((r.get('remove') or {}).items()) for x in v[:40]] + \
        [f'- add a test (uncovered, changed often): {u}' for u in r.get('risky') or []]
    return '\n'.join(L) + '\n'

# ---- policy: tests.policy.<project> (crafty testing.md Test policy): coverage per test, selection, gap, removal proposals
ADAPTERS = {}   # test-coverage adapters: read(raw dir) -> (test key, file path, function); a kit key is a check segment "<area>.<n>"

def _lines(d, rx):
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if re.match(rx, f):
            with open(osp.join(d, f), encoding='utf-8', errors='replace') as fh:
                yield from (ln.rstrip('\n').split('\t') for ln in fh if ln.strip())

def read_python(d):
    """kitbag.py's sys.monitoring hook: "<seg> <path> <function>" per process (<module> = top-level code)."""
    for seg, p, n in (x for x in _lines(d, r'py-.*\.tsv$') if len(x) == 3):
        yield seg, p, '(main)' if n == '<module>' else n

def read_node(d):
    """NODE_V8_COVERAGE per check (<dir>/node/<seg>/coverage-*.json): every function that ran; anonymous = top-level code."""
    nd = osp.join(d, 'node')
    for seg in sorted(os.listdir(nd)) if osp.isdir(nd) else []:
        for f in os.listdir(osp.join(nd, seg)):
            for s in (load_json(osp.join(nd, seg, f))[0] or {}).get('result') or []:
                url = str(s.get('url') or '')
                if url.startswith('file:'):
                    for fn in s.get('functions') or []:
                        if any(r.get('count') for r in (fn.get('ranges') or [])[:1]):
                            yield seg, re.sub(r'^file:/*', '', url), fn.get('functionName') or '(main)'

def read_jacoco(d):
    """Slot (JVM): one JaCoCo XML report per test, <dir>/jacoco/<test id>.xml; a method with a covered METHOD counter ran."""
    import xml.etree.ElementTree as ET
    jd = osp.join(d, 'jacoco')
    for f in sorted(os.listdir(jd)) if osp.isdir(jd) else []:
        with contextlib.suppress(ET.ParseError, OSError):
            for pk in ET.parse(osp.join(jd, f)).getroot().iter('package'):
                for cl in pk.iter('class'):
                    src = f"{pk.get('name')}/{cl.get('sourcefilename') or ''}"
                    for m in cl.iter('method'):
                        if any(c.get('type') == 'METHOD' and int(c.get('covered') or 0) for c in m.iter('counter')):
                            yield osp.splitext(f)[0], src, m.get('name')

def read_istanbul(d):
    """Slot (JS / Jest): one Istanbul coverage-final.json per test, <dir>/istanbul/<test id>.json; a function with f[id] > 0 ran."""
    jd = osp.join(d, 'istanbul')
    for f in sorted(os.listdir(jd)) if osp.isdir(jd) else []:
        for p, c in ((load_json(osp.join(jd, f))[0] or {}).items()):
            for k, n in ((c or {}).get('f') or {}).items():
                if n:
                    yield osp.splitext(f)[0], p, (((c.get('fnMap') or {}).get(k) or {}).get('name') or '(main)')

ADAPTERS.setdefault('test-coverage', {})['python'] = {'read': read_python, 'capture': 'kitbag.py sys.monitoring'}
ADAPTERS.setdefault('test-coverage', {})['node'] = {'read': read_node, 'capture': 'NODE_V8_COVERAGE'}
ADAPTERS.setdefault('test-coverage', {})['jacoco'] = {'read': read_jacoco, 'capture': 'slot: a JaCoCo session per test'}
ADAPTERS.setdefault('test-coverage', {})['istanbul'] = {'read': read_istanbul, 'capture': 'slot: jest --coverage per test'}

def rel_of(p, by_lower):
    """A hit's path (a test kit copy, a URL) -> the tracked file it is: the longest tracked path it ends with."""
    q = '/' + str(p).replace('\\', '/').lower().lstrip('/')
    parts = q.split('/')
    for i in range(1, len(parts)):
        t = by_lower.get('/'.join(parts[i:]))
        if t:
            return t
    return None

def policy(project='kit', kit=None):
    """tests.policy.<project> over the layers: {on, coverage [adapters], results, gapTargetPct}; absent = off."""
    kit = kit or KIT_DIR
    eff = merge_config(load_json(osp.join(kit, 'kitlib', 'crafty', 'kit.example.json'))[0] or {}, resolve_config(config_layers(kit)))
    p = ((eff.get('tests') or {}).get('policy') or {}).get(project)
    p = p if isinstance(p, dict) else {'on': p}
    return {'on': p.get('on') in (True, 'on', 'true'), 'coverage': [x for x in (p.get('coverage') or []) if x in ADAPTERS['test-coverage']],
            'results': str(p.get('results') or ''), 'gapTargetPct': float(p.get('gapTargetPct') or 0)}

MAP_V = 2   # 1: a wide run lost every hit of kitlib code loaded over kitlib/tests/.. (pytest.ini)

def map_path(project='kit', kit=None):
    return osp.join(osp.dirname(store_path(kit)), f'coverage-{re.sub(r"[^\w.-]", "-", project)}.json')

def known_units(kit):
    """Every function of the kit's code ('<file>#<name>', the flow graph's fn nodes) + '<file>#(main)' per code file."""
    fl = plugin('flow')
    data = fl.page_data(fl.load(kit), [])
    files = [f['id'] for f in data['files']]
    out = {f'{files[n[2]]}#{str(n[0]).removesuffix("()")}' for n in data['nodes'] if n[1] == 'fn' and 0 <= n[2] < len(files)}
    return out | {f'{f}#(main)' for f in files if f.endswith(CODE_EXT) and not f.startswith('kitlib/tests/')}

def build_map(raw, project='kit', tree='', kit=None, known=None):
    """The raw hits of a wide run -> <state>/kit-tests/coverage-<project>.json {at, tree, units, known, tests {id: [unit idx]}, names, area}."""
    kit = kit or KIT_DIR
    files = {f.lower(): f for f in kit_files(kit)}
    seg = {s: (a, n) for s, a, n in (x for x in _lines(raw, r'seg-.*\.tsv$') if len(x) == 3)}
    units, tests, names, area = {}, {}, {}, {}
    for ad in policy(project, kit)['coverage']:
        for key, p, fn in ADAPTERS['test-coverage'][ad]['read'](raw):
            f = rel_of(p, files)
            if not f or f.startswith('kitlib/tests/') or not key:   # no segment: the runner's own python, no check
                continue
            a, n = seg.get(key) or ((key.rsplit('.', 1)[0], key) if re.match(r'[\w-]+\.\d+$', key) else (project, key))   # after an area's last check: its area
            i = check_id(a, n)
            names[i], area[i] = n[:200], a
            tests.setdefault(i, set()).add(units.setdefault(f'{f}#{fn}', len(units)))
    for s, (a, n) in seg.items():   # a check that ran no kit code: empty (it rides on the previous check's run)
        tests.setdefault(check_id(a, n), set())
        names.setdefault(check_id(a, n), n[:200]), area.setdefault(check_id(a, n), a)
    old = load_json(map_path(project, kit))[0]
    ran = set(area.values())
    if isinstance(old, dict) and old.get('units'):   # a run of some areas: the other areas' checks stay as the last run saw them
        tracked = set(files.values())
        for i, us in (old.get('tests') or {}).items():
            kept = [old['units'][u] for u in us if old['units'][u].split('#', 1)[0] in tracked]
            if (old.get('area') or {}).get(i) not in ran and i not in tests and (kept or not us):   # all its code gone (a removed or ported file): it goes too
                tests[i] = {units.setdefault(x, len(units)) for x in kept}
                names[i], area[i] = (old.get('names') or {}).get(i, ''), (old.get('area') or {}).get(i, '')
    known = known if known is not None else known_units(kit)
    late = _late(old) - ran if isinstance(old, dict) else set()
    out = {'v': MAP_V, 'late': sorted(late & set(area.values())), 'at': kit_stamp(), 'project': project, 'units': sorted(units, key=units.get),
           'tree': tree[:12],   # trees: per area the tree its rows ran on (reach_areas: which test files changed since)
           'trees': {a: tree[:12] if a in ran else str((old.get('trees') or {}).get(a) or '') for a in sorted(set(area.values()))},
           'known': len(known | set(units)), 'tests': {i: sorted(v) for i, v in tests.items()}, 'names': names, 'area': area}
    if project == 'kit':   # the counts the dashboard shows (proposals need the flow graph: once here, not per sweep)
        pr = proposals(kit, out, known=known)
        out['summary'] = dict({k: len(v) for k, v in pr.items()}, empty=sum(1 for v in tests.values() if not v))
    jsonio.write_atomic(map_path(project, kit), json.dumps(out, separators=(',', ':')))
    return out

_MAP = {}

def _late(m):
    """The areas a map holds from before MAP_V, not run since: their hits count, their misses prove nothing."""
    return set(m.get('late') or ()) if m.get('v') == MAP_V else set((m.get('area') or {}).values())

def load_map(project='kit', kit=None):
    """The coverage map + {unit: {test ids}} (None: off or never built); late: _late."""
    kit = kit or KIT_DIR
    key = (osp.normcase(kit), project)
    if key not in _MAP:
        m = load_json(map_path(project, kit))[0] if policy(project, kit)['on'] else None
        if isinstance(m, dict) and m.get('units'):
            m['by'], m['late'] = {}, _late(m)
            for i, us in (m.get('tests') or {}).items():
                for u in us:
                    m['by'].setdefault(m['units'][u], set()).add(i)
        _MAP[key] = m if isinstance(m, dict) and m.get('units') else None
    return _MAP[key]

def long_green(rows, w, now=None):
    """Check ids green in every recorded run whose first run is older than stableDays' ceil (the removal window)."""
    now, first, bad = now or datetime.datetime.now(datetime.timezone.utc), {}, set()
    for r in rows:
        for x in (r.get('c') or '').split():
            i, _, t = x.partition(':')
            first[i] = min(first.get(i, when(r['at'])), when(r['at']))
            if t.endswith('!'):
                bad.add(i)
    cut = now - datetime.timedelta(days=w['daysCeil'])
    return {i for i, t in first.items() if t < cut and i not in bad}

def proposals(kit, m, rows=None, known=None):
    """Removal proposals (owner list, never automatic): redundant (units a subset of another check's), dead (only deleted code),
    idle (green over stableDays' ceil, no unique unit); guard areas never."""
    known, guards = known if known is not None else known_units(kit), plugin('impact').guard_areas(kit)
    us = {i: {m['units'][u] for u in v} for i, v in (m.get('tests') or {}).items()}
    by = {}
    for i, v in us.items():
        for u in v:
            by.setdefault(u, set()).add(i)
    lg = long_green(read_rows(store_path(kit)) if rows is None else rows, window())
    st = {i: 'stable-long' for i in lg}
    red, dead, idle = [], [], []
    for i, v in us.items():
        a = m['area'].get(i, '')
        if not v or a in guards or OWNER_RX.search(m['names'].get(i, '')):
            continue
        sup = {j for j in set.intersection(*(by[u] for u in v)) - {i} if us[j] != v or j < i}   # equal sets: the smallest id stays
        if sup:
            red.append({'check': i, 'area': a, 'name': m['names'].get(i, ''), 'within': f"{m['area'].get(min(sup), '')} · {m['names'].get(min(sup), '')[:60]}"})
        if not v & known:
            dead.append({'check': i, 'area': a, 'name': m['names'].get(i, '')})
        if st.get(i) == 'stable-long' and all(len(by[u]) > 1 for u in v):
            idle.append({'check': i, 'area': a, 'name': m['names'].get(i, '')})
    return {'redundant': red, 'dead': dead, 'idle': idle}

def risky(kit, m, n=15):
    """Uncovered functions in the files changed most over stableDays' ceil: where to add tests first."""
    w = window()
    log = git(kit, 'log', f'--since={int(w["daysCeil"])}.days', '--name-only', '--format=', timeout=kit_param('flow.gitTimeoutSec'))[1].split('\n')
    churn = {}
    for f in log:
        if f.endswith(CODE_EXT) and not f.startswith('kitlib/tests/'):
            churn[f] = churn.get(f, 0) + 1
    cov = set(m['units']) if m else set()
    un = [u for u in known_units(kit) if u not in cov and not u.endswith('#(main)') and u.split('#')[0] in churn]
    return sorted(un, key=lambda u: (-churn[u.split('#')[0]], u))[:n]

def name_pick(d, changed):
    """The fallback without a map (any repo): test files named after each changed file ({name}Test, test_{name}, {name}.spec ...)."""
    tracked = git(d, 'ls-files', timeout=kit_param('flow.gitTimeoutSec'))[1].split('\n')
    tx = re.compile(r'(?i)(^|/)(test_[^/]+|[^/]+(_test|Tests?|IT|\.spec|\.test)\.\w+)$|(^|/)tests?/')
    tests_ = [t for t in tracked if tx.search(t)]
    pick, gap = {}, []
    for f in changed:
        if tx.search(f) or not re.search(r'\.(java|kt|py|js|mjs|ts|tsx|jsx|ps1|cs|go)$', f):
            continue
        stem = osp.splitext(osp.basename(f))[0].lower()
        hit = [t for t in tests_ if re.search(r'(?:^|[/_])' + re.escape(stem) + r'(?:Tests?|IT|_test|\.spec|\.test)?\.\w+$', t, re.I)]
        pick[f] = hit
        if not hit:
            gap.append(f)
    return pick, gap

def cmd_policy(flags):
    """tests policy [--project p] [--dir d] [--base ref] [--json]: a dry run of what the policy would select and flag (no writes)."""
    project = flags.get('--project') if isinstance(flags.get('--project'), str) else 'kit'
    d = osp.abspath(flags['--dir']) if isinstance(flags.get('--dir'), str) else KIT_DIR
    base = flags.get('--base') if isinstance(flags.get('--base'), str) else 'origin/main'
    p, fl, im = policy(project), plugin('flow'), plugin('impact')
    mb = im.merge_base(d, base, 'HEAD')
    changed = [f for f in git(d, '-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', mb, timeout=kit_param('flow.gitTimeoutSec'))[1].split('\n') if f]
    res = {'project': project, 'dir': d, 'on': p['on'], 'policy': p, 'base': base, 'changed': len(changed)}
    m = load_map(project) if osp.normcase(d) == osp.normcase(KIT_DIR) else None
    if osp.normcase(d) == osp.normcase(KIT_DIR):
        k = fl.load(d)
        data, texts = fl.page_data(k, []), {f: k.texts.get(f, '') for f in k.files}
        res['select'] = {f: im.pick_areas(d, data, texts, f, mb)[0] for f in changed}
        res['gap'] = im.diff_gap(d, data, texts, changed, mb)
        res['map'] = {'at': m['at'], 'tree': m['tree'], 'pct': round(100 * len(m['units']) / max(1, m['known']), 1)} if m else None
        res['tier'] = stats(d)['tier']
        if m:
            res['remove'] = {k2: len(v) for k2, v in proposals(d, m).items()}
            res['risky'] = risky(d, m)
    else:
        pick, gap = name_pick(d, changed)
        res['select'], res['gap'] = pick, {'files': gap, 'note': 'no coverage map (tests.policy off or no adapter run): name-based pick'}
    if flags.get('--json'):
        print(json.dumps(res, separators=(',', ':'), default=list))
        return 0
    print(f"tests policy {project}: {'on' if p['on'] else 'off (dry run)'}; coverage {','.join(p['coverage']) or 'none'}; {len(changed)} changed file(s) since {base}")
    if 'map' in res:
        print(f"  map: {('built ' + res['map']['at'][:16] + ', ' + str(res['map']['pct']) + ' % of functions run') if res['map'] else 'none yet (the next wide run builds it)'}")
    for f, s in sorted(res['select'].items()):
        print(f"  select {f}: {','.join(s) or '-'}")
    g = res['gap']
    print(f"  gap: {g['gap']} of {g['lines']} changed code line(s) no test runs or names ({g['pct']} % covered; target {p['gapTargetPct']:g} %)" if 'lines' in g else f"  gap: {len(g['files'])} changed file(s) with no test file: {', '.join(g['files'][:10])}")
    for u in g.get('units', [])[:10]:
        print(f'    GAP {u}')
    if res.get('remove'):
        print(f"  removal proposals: {res['remove']} (tests audit lists them)")
    return 0

# ---- lint TEST-REAL (owner 2026-12-04): logic tests fake; a test that spawns the kit, git or mysqld says so with @pytest.mark.real
REAL_FIXTURES = {'run', 'git_kit', 'mysqld'}
WIDE_FIXTURES = {'kit', 'module_kit', 'module_git_kit'}   # kit copies
WIDE_CALLS = {'copy_kit', 'proc.git', 'subprocess.run', 'subprocess.Popen', 'subprocess.call', 'subprocess.check_call', 'subprocess.check_output',
              'subprocess.getoutput', 'subprocess.getstatusoutput', 'os.system', 'os.popen'}
FN_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)

def real_uses(fn, fixtures, calls):
    """fn takes one of fixtures or calls one of calls (a call by its dotted name; a name fn binds itself is its own fake)."""
    own = {m.name for m in py_nodes(fn) if isinstance(m, FN_DEFS) and m is not fn} | \
        {t.id for m in py_nodes(fn) if isinstance(m, ast.Assign) for t in m.targets if isinstance(t, ast.Name)}
    return bool({a.arg for a in fn.args.args} & fixtures or any(isinstance(c, ast.Call) and ast.unparse(c.func) in calls - own for c in py_nodes(fn)))

def unmarked_real_tests(src, wide=False, fixtures=(), helpers=()):
    """{test name: line}: tests (module level, Test* class methods, async too) taking run / git_kit / mysqld or calling entry(),
    without a `real` mark (module pytestmark and class marks count). wide: also kit copies (kit, module_kit, copy_kit()), subprocess /
    proc.git calls, one level of the module's fixtures or helpers doing any of these, fixtures (conftest's that do) and helpers
    (helpers.py's that do, when this module imports them)."""
    try:
        tree = py_tree(src)
    except SyntaxError:
        return {}
    real = lambda nodes: any('mark.real' in ast.unparse(n) for n in nodes)
    if real(n.value for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'pytestmark' for t in n.targets)):
        return {}
    fix, calls = (REAL_FIXTURES | WIDE_FIXTURES, {'entry'} | WIDE_CALLS) if wide else (REAL_FIXTURES, {'entry'})
    if wide:   # one level: a module fixture or helper that spawns makes its users real; an import alias spawns as its target
        alias = {a.asname: a.name for m in py_nodes(tree) if isinstance(m, ast.Import) for a in m.names if a.asname}
        alias |= {a.asname or a.name: f'{m.module}.{a.name}' for m in py_nodes(tree) if isinstance(m, ast.ImportFrom) and m.module in ('subprocess', 'os') for a in m.names}
        calls = calls | {f'{k}.{c.split(".", 1)[1]}' for k, v in alias.items() for c in calls if c.startswith(v + '.')} | {k for k, v in alias.items() if v in calls}
        names = {n.name for n in tree.body if isinstance(n, FN_DEFS) and not n.name.startswith('test_') and real_uses(n, fix, calls)}
        used = {a.asname or a.name for m in py_nodes(tree) if isinstance(m, ast.ImportFrom) and m.module == 'helpers' for a in m.names if a.name in helpers}
        fix, calls = fix | names | set(fixtures), calls | names | used
    tests = [(n, []) for n in tree.body if isinstance(n, FN_DEFS)]
    tests += [(m, c.decorator_list) for c in tree.body if isinstance(c, ast.ClassDef) and c.name.startswith('Test') for m in c.body if isinstance(m, FN_DEFS)]
    return {n.name: n.lineno for n, marks in tests if n.name.startswith('test_') and not real(n.decorator_list + marks) and real_uses(n, fix, calls)}

def bad_smokes(src):
    """{test name: line}: a @pytest.mark.smoke test that is async, inside a class or not also @pytest.mark.real."""
    try:
        tree = py_tree(src)
    except SyntaxError:
        return {}
    has = lambda n, m: any(f'mark.{m}' in ast.unparse(d) for d in n.decorator_list)   # noqa: E731
    return {n.name: n.lineno for n in py_nodes(tree) if isinstance(n, FN_DEFS) and n.name.startswith('test_') and has(n, 'smoke')
            and (isinstance(n, ast.AsyncFunctionDef) or n not in tree.body or not has(n, 'real'))}

# ---- lint TEST-BUGNAME (owner 2026-12-09): kit tests cover features and their cases, never one test per bug (kit-admin.md "Hard rules")
BUG_NAME = re.compile(r'(?:^|_)(?:regression|regress|hotfix|bugfix|incident|(?:bug|fix|issue|ticket)_?\d+|20\d\d_[01]\d(?:_[0-3]\d)?)(?:_|$)')   # a date, not a number (test_cap_2048_rows)
BUG_DOC = re.compile(r'^(?:(?:faults|supervise|retro|incident)\s+)?20\d\d-\d\d-\d\d\b'   # an incident date, run id or bug word leads it
                     r'|^(?!(?:utf|sha|iso|rfc|md)-)[a-z]+(?:-[a-z]+)*-\d+(?:\s+[A-Z]\d+)?\s*[:(]|^(?i:regression|bug|hotfix)\b\s*[:(]')

def bug_named_tests(src):
    """{test name: line}: module-level tests named for one bug (regression / issue / ticket words, ids, dates) or whose docstring
    opens with an incident date or run id ('2026-12-08: ...', 'faults 2026-12-08: ...'); an 'owner <date>' spec citation is fine."""
    try:
        tree = py_tree(src)
    except SyntaxError:
        return {}
    return {n.name: n.lineno for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')
            and (BUG_NAME.search(n.name[5:]) or BUG_DOC.search(ast.get_docstring(n) or ''))}

def extended_areas(runner_text, name='EXTENDED'):
    """The area names of kit_tests.py's EXTENDED (or ESSENTIAL) tuple."""
    m = re.search(rf'(?m)^{name} = \(([^)]*)\)', runner_text)
    return re.findall(r"'([\w-]+)'", m.group(1)) if m else []

def essential_areas(texts, runner_text):
    """The areas of texts not in kit_tests.py's EXTENDED."""
    ext = extended_areas(runner_text)
    return sorted(a for a in texts if a not in ext)

# ---- lint NAME-TESTPREFIX (owner 2026-12-04): kitlib/tests mirrors kitlib, tests are test_<unit>_<behaviour> (conftest.py header)
TEST_FOLDERS = {'core': '_kit', 'runner': 'tests'}   # else <pkg>_tests -> kitlib/<pkg>

def pkg_modules(files):
    """{package: its module names}: kitlib/<pkg>/../<module>.py, skills/<s>/scripts/<module>.py (<s>_tests: conftest.py AREAS)."""
    mods = {}
    for f in files:
        p = f.split('/')
        if f.endswith('.py') and p[-1] != '__init__.py' and (p[0] == 'kitlib' and len(p) >= 3 and (p[1] != 'tests' or len(p) == 3)
                                                             or p[0] == 'skills' and len(p) == 4 and p[2] == 'scripts'):
            mods.setdefault(p[1], set()).add(p[-1][:-3].strip('_'))
    return mods

def tested_module(test, mods):
    """(package, module) of kitlib/tests/<folder>/test_<module>[_<topic>].py, the longest module name that fits; None: outside the mirror."""
    d, name = test.split('/')[2], osp.basename(test)[5:-3]
    pkg = TEST_FOLDERS.get(d) or (d[:-6] if d.endswith('_tests') else '')
    return max(((pkg, m) for m in mods.get(pkg, ()) if name == m or name.startswith(m + '_')), key=lambda x: len(x[1]), default=None)

def prefix_problems(files, texts, runner_text=''):
    """NAME-TESTPREFIX: a test file outside the mirror (folder not core / runner / <pkg>_tests, or a name not
    test_<module>[_<topic>] of that package); a test named with one word (test_<unit>_<behaviour>); a test_* function outside a
    test file (pytest collects a fixture or helper so named); an EXTENDED or ESSENTIAL area with no test file."""
    mods, out, areas = pkg_modules(files), [], set()
    for f in sorted(x for x in files if x.startswith('kitlib/tests/') and x.endswith('.py')):
        p, name = f.split('/'), osp.basename(f)
        is_test = name.startswith('test_')
        if is_test and len(p) != 4:   # pytest collects it, the runner's areas never do
            out.append(('NAME-TESTPREFIX', f, f'{name}: tests sit one folder deep: kitlib/tests/<pkg>_tests/test_<module>[_<topic>].py (conftest.py header)'))
        elif is_test:
            areas.add(name[5:-3].replace('_', '-'))
            if not tested_module(f, mods):
                out.append(('NAME-TESTPREFIX', f, f'{name}: tests mirror kitlib: kitlib/tests/<pkg>_tests/test_<module>[_<topic>].py for kitlib/<pkg>/../<module>.py '
                                                  f'or skills/<pkg>/scripts/<module>.py (core: kitlib/_kit, runner: kitlib/tests; conftest.py header)'))
        try:
            tree = py_tree(texts.get(f) or '')
        except SyntaxError:
            continue
        for n in py_nodes(tree):
            if isinstance(n, ast.FunctionDef) and n.name.startswith('test_') and n.col_offset == 0:
                if not is_test:
                    out.append(('NAME-TESTPREFIX', f'{f}:{n.lineno}', f'{n.name}: test_* names only tests; rename this helper or fixture'))
                elif '_' not in n.name[5:].strip('_'):
                    out.append(('NAME-TESTPREFIX', f'{f}:{n.lineno}', f'{n.name}: name a test test_<unit>_<behaviour>'))
    out += [('NAME-TESTPREFIX', 'kitlib/tests/kit_tests.py', f'{s} names area {a!r}: no kitlib/tests/*/test_{a.replace("-", "_")}.py')
            for s in ('EXTENDED', 'ESSENTIAL') for a in extended_areas(runner_text, s) if a not in areas]
    return out

def lint_hook(k, problems, flags):
    """NAME-TESTPREFIX, TEST-REAL (wide: kit copies, subprocess, one fixture or helper level) and TEST-BUGNAME on every test file."""
    problems += prefix_problems(k.files, k.texts, k.texts.get('kitlib/tests/kit_tests.py') or '')
    outer = {}   # conftest: fixtures (taken as args); helpers.py: functions (called once imported)
    for f in ('kitlib/tests/conftest.py', 'kitlib/tests/helpers.py'):
        with contextlib.suppress(SyntaxError):
            outer[f] = {n.name for n in py_tree(k.texts.get(f) or '').body if isinstance(n, FN_DEFS)
                        and real_uses(n, REAL_FIXTURES | WIDE_FIXTURES, {'entry'} | WIDE_CALLS)}
    for f in sorted(x for x in k.files if re.match(r'kitlib/tests/(.+/)?test_[^/]+\.py$', x)):
        src = k.texts.get(f) or ''
        problems += [('TEST-REAL', f'{f}:{ln}', f'{name} uses run / entry / git_kit / mysqld, copies the kit or spawns a process (directly or through '
                      'one fixture or helper) without @pytest.mark.real: make it an in-process fake test (kit_env, fake_exe, fake_tracker, fake_host) '
                      'or mark it real (kitlib/tests/conftest.py header)')
                     for name, ln in unmarked_real_tests(src, True, outer.get('kitlib/tests/conftest.py', ()), outer.get('kitlib/tests/helpers.py', ())).items()]
        problems += [('TEST-REAL', f'{f}:{ln}', f'{name}: a smoke is a module-level sync test also marked real (kit_tests.py real_smokes reads only those)')
                     for name, ln in bad_smokes(src).items()]
        problems += [('TEST-BUGNAME', f'{f}:{ln}', f'{name} is named or described for one bug: fold its case into the feature\'s test under a '
                      'behaviour name, or drop it when another test covers it (kit-admin.md "Hard rules")')
                     for name, ln in bug_named_tests(src).items()]

# ---- command
def cmd_tests(a):
    """CLI handler for `kitbag.py tests` (record, stats, audit, policy, coverage)."""
    flags, rest = parse_opts(a, ARGS['tests'][1])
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
    if verb == 'policy':
        return cmd_policy(flags)
    if verb == 'coverage':   # kit_tests.py after a wide run: --build <raw dir> [--tree <id>]; --on: exit 0 when the kit's policy captures
        if flags.get('--on'):
            return 0 if policy('kit')['on'] and policy('kit')['coverage'] else 1
        if not isinstance(flags.get('--build'), str):
            print(__doc__)
            return 2
        m = build_map(flags['--build'], 'kit', flags.get('--tree') if isinstance(flags.get('--tree'), str) else '')
        print(f"tests coverage: {len(m['tests'])} check(s), {len(m['units'])} of {m['known']} function(s) run -> {map_path()}")
        return 0
    print(__doc__)
    return 2

COMMANDS = {'tests': cmd_tests}
ARGS = {'tests': ({'--json', '--import', '--on'}, {'--out', '--commits', '--project', '--dir', '--base', '--build', '--tree'}, False)}


_MOVED = {   # moved to kitbag_impact.py
    'impact': (
        '_GUARD', 'changed_units', 'cover_pick', 'def_source', 'diff_gap', 'doc_lines', 'doc_skip', 'guard_areas',
        'moved_as_is', 'moved_unit', 'verb_runs'
    ),
}


def __getattr__(name):
    """old `plugin('tests').<name>` callers of the moved names keep working (loaded on first use)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(plugin(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
