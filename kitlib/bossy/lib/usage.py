"""Usage: tokens, cost and time per run, step, role and model for the supervise page (Statistics
"Usage") and bossy.py budget -Usage; board runs; usage limits; dead runs; stats reset. Verb: stats; hook: supervise_flags_usage_limit.
The page and split cells live in usage_page.py, context and waste in usage_context.py, budgets in budget.py, handoffs in board.py,
workflow config in launch.py, step results in outcomes.py (all re-exported here). Cross-area calls are direct imports.
Usage: from bossy.lib import usage; usage.get_usage() (usage.passSec budget) · bossy.py stats [show|reset] [-Reset] [-DryRun]
Exit codes: stats: 0.
Sections: L20-120 helpers · L123-448 usage · L451-591 runs · L595-1053 pass · L1056-1111 limits · L1114-1124 dead runs ·
  L1127-1247 reset · L1250-1285 moved
"""
import collections, contextlib, datetime, glob, importlib, json, math, os, re, time
import os.path as osp
from typing import Literal

from _kit import adapters, clock, config, fmt, jsonio, leases, locks, log, os_, params, paths, proc, status
from _kit.clock import stored as _stamp
from bossy.lib import util
from bossy.lib.util import fparam, parse_at, read_json_files


# ---- helpers: time, numbers, cross-area calls (in-function imports: hooks import this module, the callees are large)
def _day(t):
    """A time's local day yyyy-MM-dd ('' when unparsable)."""
    d = parse_at(t)
    return d.astimezone().strftime('%Y-%m-%d') if d else ''


def _hour(t):
    """A time's local clock hour yyyy-MM-dd HH ('' when unparsable)."""
    d = parse_at(t)
    return d.astimezone().strftime('%Y-%m-%d %H') if d else ''


def _mtime(f):
    try:
        return datetime.datetime.fromtimestamp(osp.getmtime(f)).astimezone()
    except OSError:
        return None


def _num(v):
    """"$x" of a number (legacy form): 3 not 3.0, 12.5 (15 digits); other values as text."""
    return fmt.ps_num(v, text=True, digits=15) if isinstance(v, float) else ('' if v is None else str(v))


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _i(v):
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def _l(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


def compact_num(v):
    """Format numbers compactly via supervise_cards (`12k`, `3.4M`, `1.2B`, or short value)."""
    from bossy.lib import supervise_cards
    return supervise_cards.compact_num(v)


def _fz(v):
    """'0' at or under 0, else compact (the $f helper of the context code)."""
    return '0' if _f(v) <= 0 else compact_num(_f(v))


def _shown(row):
    """Normalize an agent or task row display name via task_items."""
    from crafty.lib import task_items
    return task_items.shown_name(*row)


def _register_shown(rows):
    from crafty.lib import task_items
    task_items.register_shown_names(rows)


def _git(*a):
    return proc.git(paths.KIT_DIR, *a, timeout=30).out   # param-ok: hang bound


def step_rates(ended, steps):
    """Step-result counts: ended steps by empty / fail / stopped, every step by stuck / running / wait."""
    n = lambda xs, r: sum(1 for s in xs if s.get('result') == r)
    return {'n': len(ended), **{r: n(ended, r) for r in ('empty', 'fail', 'stopped')}, **{r: n(steps, r) for r in ('stuck', 'running', 'wait')}}


_LIVE_AT = {}   # sha -> when this clone first held it (fixed once known: each sweep asked git up to 61 times)


def _live_since(sha):
    """When this clone's HEAD first held sha (its reflog; agents run the clone, not origin), else the commit time; '' when unknown."""
    if _LIVE_AT.get(sha):
        return _LIVE_AT[sha]
    at, rows = '', [ln.partition(' ') for ln in _git('reflog', '-n', '60', '--format=%H %gd', '--date=iso-strict', 'HEAD').splitlines()]   # newest first
    held = lambda h: not proc.git(paths.KIT_DIR, 'merge-base', '--is-ancestor', sha, h, timeout=30).code   # param-ok: hang bound
    if rows and not held(rows[-1][0]):   # else older than the window: its commit time
        for h, _, sel in rows:
            if not held(h):
                break
            at = sel[sel.find('{') + 1:-1]
    at = at or _git('log', '-1', '--format=%cI', sha).strip()
    if re.fullmatch(r'[0-9a-f]{40}', str(sha)):   # a sha, not a ref that moves
        _LIVE_AT[sha] = at
    return at


def transcript_root():
    """Resolve the Claude project transcript root folder via the transcript adapter or config fallback."""
    try:
        return str((adapters.invoke('transcript', 'claude', 'root') or {}).get('dir') or '')
    except (LookupError, NotImplementedError):
        return config.conf().claude_project_dir


# ---- usage: one transcript's totals since its last read offset (append-only files); per message id; vector [in, out, cr, cw, cw1]
_PARTIAL = [False]
_WAIT_CALL = re.compile(r'"type":"tool_use"[^\n]{0,200}?"name":"Monitor"|"name":"Bash","input":\{"command":"(?:[^"\\]|\\.)*?(?:\b(?:until|while)\b[^"]*?;\s*do\b|(?:(?<=")|[;&|(]\s*)sleep\s+\d)')   # a wait turn


def _keep_cut():
    return (clock.now() - datetime.timedelta(days=fparam('usage.keepDays'))).strftime('%Y-%m-%d')


def _read_chunk(path, off, n):
    with open(path, 'rb') as fs:
        fs.seek(off)
        return fs.read(n)


def update_usage_file(path, rec, left, cache=None):
    """Incrementally advance `rec` over newly written whole lines in a transcript within the shared byte budget."""
    if not osp.isfile(path):
        return rec
    size, was = osp.getsize(path), rec
    if not rec or rec.get('days') is None or _i(rec.get('v')) < 5 or _i(rec.get('off')) > size:
        rec = {'v': 5, 'off': 0, 'in': 0, 'out': 0, 'cr': 0, 'cw': 0, 'cw1': 0, 'n': 0, 'tools': 0, 'model': '', 't0': '', 't1': '', 'lastId': '', 'lastU': [0] * 5, 'days': {}}
    if _i(rec.get('off')) == 0 and rec.get('skip') is None:
        cp = usage_copy_ids(path, cache)
        if cp:
            rec['skip'] = cp
    if rec.get('tm') is None:
        rec.update({'tm': [0.0] * 6, 'tOk': _i(rec['off']) == 0, 'tL': '', 'tK': '', 'tC': 4, 'hrs': {}, 'tOff': _i(rec['off'])})
    if rec.get('tmh') is None and _i(rec['off']) == 0:
        rec['tmh'] = {}
    if rec.get('tOk') and _i(rec.get('tOff')) != _i(rec['off']):
        rec['tOk'] = False
    rec['tOff'] = _i(rec['off'])
    n = int(min(size - _i(rec['off']), max(0, left[0]), 256 * 2 ** 20))
    if n <= 0:
        return rec
    b = _read_chunk(path, _i(rec['off']), n)
    end = b.rfind(b'\n')
    if end < 0 and n < size - _i(rec['off']):   # the budget ends inside a line: the pass is over, an old version's record stays until it is read again
        left[0] = 0
        return was
    if not b or end < 0:
        return rec
    left[0] -= end + 1
    rec['off'] = _i(rec['off']) + end + 1
    rec['tOff'] = rec['off']
    skip = set(rec.get('skip') or [])
    for ln in b[:end].decode('utf-8', 'replace').split('\n'):
        ts = re.search(r'"timestamp":"([^"]+)"', ln)
        if ts:
            if not rec['t0'] or not rec['n'] and '"type":"user"' in ln:   # a step's first line carries the start of its workflow: the last prompt before the first answer is its own
                rec['t0'] = ts.group(1)
            rec['t1'] = ts.group(1)
            step_usage_time(rec, ln, ts.group(1))
        was = [rec['in'], rec['out'], rec['cr'], rec['cw'], rec['cw1']]
        if '"usage"' not in ln or '"assistant"' not in ln:
            continue
        mid = re.search(r'"id":"(msg_[^"]+)"', ln)
        mid = mid.group(1) if mid else ''
        if mid and mid in skip:   # the copied start of a fork: its time counts with the original too
            rec.update(t0=rec['t1'], tm=[0.0] * 6)
            if rec.get('tmh') is not None:
                rec['tmh'] = {}
            continue
        rec['tools'] += len(re.findall(r'"type":"tool_use"', ln))
        md = re.search(r'"model":"([^"]+)"', ln)
        if md and md.group(1) != '<synthetic>':
            rec['model'] = md.group(1)
        uu = os_.usage_vector(ln)
        if mid and mid == rec.get('lastId'):
            p = [_i(x) for x in rec.get('lastU') or [0] * 5]
        else:
            p = [0] * 5
            rec['n'] += 1
        for i, k in enumerate(('in', 'out', 'cr', 'cw', 'cw1')):
            rec[k] += uu[i] - p[i]
        rec['lastId'], rec['lastU'] = mid, uu
        if ts:
            t = parse_at(ts.group(1))
            if t:
                dk = f"{t.astimezone().strftime('%Y-%m-%d')}|{rec['model']}"   # tokens by day and model (a /model switch mid-session)
                dv = rec['days'].get(dk) or [0] * 5
                now5 = [rec['in'], rec['out'], rec['cr'], rec['cw'], rec['cw1']]
                rec['days'][dk] = [_i(dv[i]) + now5[i] - was[i] for i in range(5)]
                if _WAIT_CALL.search(ln) and rec.get('wdId') != (mid or ln[:80]):   # kitbag.py cost --waits: wait turns a day, once a message (owner 2026-12-22)
                    rec['wdId'], wd, d = mid or ln[:80], rec.setdefault('wd', {}), dk[:10]
                    wd[d] = [_i((wd.get(d) or [0, 0])[0]) + 1, _i((wd.get(d) or [0, 0])[1]) + uu[2]]
                if rec.get('tOk'):
                    hk = f"{t.astimezone().strftime('%Y-%m-%d %H')}|{rec['model']}"
                    if any(now5[i] - was[i] for i in range(5)):
                        hv = rec['hrs'].get(hk) or [0] * 5
                        rec['hrs'][hk] = [_i(hv[i]) + now5[i] - was[i] for i in range(5)]
    cut = _keep_cut()
    for key in ('hrs', 'tmh', 'wd'):
        if rec.get(key):
            for k in [k for k in rec[key] if str(k) < cut]:
                del rec[key][k]
    return rec


def wait_days(days=7):
    """[(day, wait turns, cache-read tokens)] of the last days from the usage cache (hot + cold), oldest first: kitbag.py cost --waits."""
    cf = paths.kit_path('usage-cache')
    recs = [r for f in (cf, re.sub(r'\.json$', '.cold.json', cf)) for r in ((jsonio.read_json(f) or {}).get('files') or {}).values() if isinstance(r, dict)]
    tot, cut = {}, (clock.now() - datetime.timedelta(days=days - 1)).strftime('%Y-%m-%d')
    for r in recs:
        for d, v in (r.get('wd') or {}).items():
            if str(d) >= cut:
                t, v = tot.setdefault(d, [0, 0]), _l(v) + [0, 0]
                t[0], t[1] = t[0] + _i(v[0]), t[1] + _i(v[1])
    return [(d, *tot[d]) for d in sorted(tot)]


_UUID = {}   # transcript: its first uuid (its first line never changes)


def _first_uuid(f):
    if f in _UUID:
        return _UUID[f]
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            m = re.search(r'"uuid":"([^"]+)"', fh.readline())
        if m:
            _UUID[f] = m.group(1)
        return m.group(1) if m else ''
    except OSError:
        return ''


def usage_copy_ids(path, cache):
    """The message ids a forked or resumed subagent transcript copied from the older one (they count there), whatever order the files are read in."""
    if cache is None or not re.search(r'[\\/]subagents[\\/]', path):
        return []
    root = _first_uuid(path)
    if not root:
        return []
    age = lambda f: (_i((jsonio.read_json(re.sub(r'\.jsonl$', '.meta.json', f)) or {}).get('spawnDepth')), getattr(os.stat(f), 'st_birthtime', None) or osp.getctime(f), f)   # a fork is spawned one level below its source
    out = []
    for sib in sorted(glob.glob(osp.join(glob.escape(osp.dirname(path)), '*.jsonl'))):
        if sib == path or _first_uuid(sib) != root or age(sib) > age(path):
            continue
        try:
            with open(sib, encoding='utf-8', errors='replace') as fh:
                tx = fh.read()
        except OSError:
            continue
        for m in re.finditer(r'"id":"(msg_[^"]+)"[^\n]*"usage"', tx):
            if m.group(1) not in out:
                out.append(m.group(1))
    return out


def step_usage_time(rec, ln, ts):
    """tm = seconds [model, build, ci, browser, other tool, waiting]; tmd the same per day, tmh per clock hour (each where rec keeps it)."""
    if '"type":"api-request' in ln:
        return
    is_a, is_r = '"role":"assistant"' in ln, '"tool_result"' in ln
    is_u = not is_a and (is_r or '"type":"user"' in ln)
    if not is_a and not is_u:
        return
    t = parse_at(ts)
    if not t:
        return
    tl = parse_at(rec.get('tL'))
    gap = max(0.0, (t - tl).total_seconds()) if tl else 0.0
    tm = [_f(x) for x in rec.get('tm') or [0.0] * 6]
    if is_a:
        if rec.get('tK') and gap <= 1800:
            tm[0] += gap
        if '"type":"tool_use"' in ln:
            rec['tK'], rec['tC'] = 'a', tool_time_kind(ln)
        else:
            rec['tK'] = 'e'
    elif is_r:
        if rec.get('tK') in ('a', 'r'):
            q = min(gap, sum(float(m) for m in re.findall(r'\[gate\] starting:[^\\"]*?queued (\d+) s', ln)))
            tm[_i(rec.get('tC'))] += gap - q
            tm[5] += q
        rec['tK'] = 'r'
    else:
        rec['tK'] = 'u'
    was6 = rec.get('tm') or [0] * 6
    for key, n in (('tmd', 10), ('tmh', 13)):
        if rec.get(key) is not None and tm != was6:
            k = t.astimezone().strftime('%Y-%m-%d %H')[:n]
            d6 = rec[key].get(k) or [0] * 6
            rec[key][k] = [round(_f(d6[i]) + tm[i] - _f(was6[i]), 3) for i in range(6)]
    rec['tm'], rec['tL'] = tm, ts


_TK_WORDS = ('"monitor"', '"schedulewakeup"', '"askuserquestion"', 'decide ask', 'phoney.py', 'lease', 'wt train', 'merge-wait', 'start-sleep', 'sleep ',
             'crafty.py', 'kit_tests.py', 'glab', 'gh ', 'pipeline', 'devtools.py', 'browser.py', 'pokey.py', 'mcp__')


def tool_time_kind(ln):
    """Classify a tool call time bucket (5 waiting · 1 builds + tests · 2 CI · 3 browser / QA / phones · 4 other)."""
    lo = ln.lower()
    if not any(w in lo for w in _TK_WORDS):   # every pattern below needs one of these words: no regex scan over a long line
        return 4
    if re.search(r'(?i)"name":"(Monitor|ScheduleWakeup|AskUserQuestion)"|decide ask|phoney\.py\S*\s+acquire|\blease\b|wt train|merge-wait|Start-Sleep|\bsleep \d', ln):
        return 5
    if re.search(r'(?i)crafty\.py\S*\s+(check|gate)\b|kit_tests\.py', ln):
        return 1
    if re.search(r'(?i)\b(glab|gh)\s+(ci|run|pr checks|pipeline)|pipelines|mr-pipeline|devtools\.py\S*\s+(ci|merge)\b', ln):
        return 2
    if re.search(r'(?i)browser\.py|pokey\.py|phoney\.py|"name":"mcp__[\w-]*(chrome|playwright|puppeteer|browser)', ln):
        return 3
    return 4


def usage_parts(rec, day_keys):
    """Return per-day, per-model usage slices for the requested days."""
    out = []
    for k, v in ((rec or {}).get('days') or {}).items():
        dk, _, md = str(k).partition('|')
        if dk in day_keys:
            out.append({'day': dk, 'model': md, 'v': [_i(x) for x in v]})
    return out


_PRICES = [None]


def usage_cost_split(tok, model):
    """Return [input, output, cache read, cache write] USD cost breakdown, or None if unpriced (0 for local models)."""
    if re.match(r'^local/', model or ''):
        return [0.0, 0.0, 0.0, 0.0]
    if _PRICES[0] is None:
        _PRICES[0] = (config.example().get('budget') or {}).get('prices') or {}
    pr = config.setting('budget.prices', dict(_PRICES[0]))   # a layer's prices add to the kit's, per model
    if not pr or not model:
        return None
    mid = re.sub('^claude-', '', re.sub(r'\[[^\]]*\]$', '', model.lower()))
    pv = pr.get(mid) if not mid.startswith('_') else None   # an exact entry beats a kit prefix after the merge
    for name, val in pr.items():
        if pv is not None or name.startswith('_'):
            continue
        if mid == name or mid.startswith(f'{name}-') or ('-' not in mid and name.lower().startswith(f'{mid}-')):
            pv = val
            break
    if pv is None or len(_l(pv)) < 4:
        return None
    pv = [float(x) for x in _l(pv)]
    w1 = pv[4] if len(pv) > 4 else 2 * pv[0]
    t = [_f(x) for x in tok]
    return [t[0] * pv[0] / 1e6, t[1] * pv[1] / 1e6, t[2] * pv[2] / 1e6, ((t[3] - t[4]) * pv[3] + t[4] * w1) / 1e6]


def usage_cost(tok, model):
    """Return total USD cost across usage tokens, or None if unpriced."""
    cs = usage_cost_split(tok, model)
    return sum(cs) if cs is not None else None


def show_usage(seconds, json_=False):
    """the one summary line, or the result JSON."""
    u = get_usage(seconds=seconds) or {}
    if json_:
        print(jsonio.compact(u))
        return
    d0 = (u.get('days') or [{}])[-1]
    cs = d0.get('cs')
    cost = ''
    if d0.get('cost') is not None:
        cost = f", est. ${_num(d0['cost'])}"
        if cs:
            cost += f' (output ${_num(round(cs[1], 2))}, fresh in ${_num(round(cs[0], 2))}, cache write ${_num(round(cs[3], 2))}, cache read ${_num(round(cs[2], 2))})'
    unp = u.get('unpriced') or []
    s = (f"usage: today {_num(d0.get('tok'))} tokens (output {_num(d0.get('out'))}, fresh in {_num(d0.get('in'))}, cache write {_num(d0.get('cw'))}, cache read {_num(d0.get('cr'))}){cost}; "
         f"7 days {_num(sum(_i(d.get('tok')) for d in u.get('days') or []))} tokens, {len(u.get('runs') or [])} run(s), {sum(_i(b.get('n')) for b in u.get('bg') or [])} agent(s) outside workflows, {len(u.get('coord') or [])} coordinator session(s)")
    if unp:
        s += f"; not priced (add to budget.prices): {', '.join(f"{x['model']} {_num(x['tok'])} tokens" for x in unp)}"
    if u.get('partial'):
        s += '; transcripts still being read (run again)'
    print(s)


def usage_host_mrs(since, now, prev):
    """Return the owner's merged MRs since `since` (excluding deploy MRs), cached 2 beats; None if unavailable."""
    if prev and str(prev.get('since')) == since.strftime('%Y-%m-%d') and parse_at(prev.get('at')) and (now - parse_at(prev['at'])).total_seconds() / 60 < 2 * leases.beat_minutes():
        return prev
    kc = config.conf()
    repos = [r for r in (getattr(kc, 'tracker_repos', None) or [x.get('name') for x in (config.value('repos', []) or []) if isinstance(x, dict)]) if r]
    if not repos:
        return None
    from _kit import host
    try:
        hu = host.host_user()
    except Exception:
        hu = ''
    if not hu:
        return None
    cut = since.astimezone(datetime.timezone.utc)
    mrs, err = [], False
    for rp in repos:
        try:
            got = {}   # every page of 100: a busy week has more (218 of 231 shown, 2026-12-25)
            for pg in range(1, 21):
                ans = host.invoke('mr.list', {'repo': host.host_project(rp, raw=True), 'state': 'merged', 'author_username': hu, 'updated_after': _stamp(cut), 'per_page': 100, 'page': pg})
                if ans is None:   # a failed read, not an empty page
                    raise OSError('mr.list: page not read')
                page = [m for m in _l(ans) if isinstance(m, dict)]
                new = {str(m.get('iid')): m for m in page if str(m.get('iid')) not in got}
                got.update(new)
                if len(page) < 100 or not new:
                    break
        except Exception:
            err, got = True, {}
        for m in got.values():
            if not m.get('iid') or not m.get('merged_at'):
                continue
            au = (m.get('author') or {}).get('username') if isinstance(m.get('author'), dict) else str(m.get('author') or '')
            ma = parse_at(m['merged_at'])
            if (not au or au == hu) and ma and ma >= cut and not host.deploy_mr(rp, str(m.get('source_branch') or ''), str(m.get('target_branch') or '')):
                ca = parse_at(m.get('created_at'))
                mrs.append({'ref': f"{rp}!{m['iid']}", 'day': ma.astimezone().strftime('%Y-%m-%d'), 'lead': round((ma - ca).total_seconds() / 3600, 1) if ca else None})
    if err:   # a host error keeps the cache only for the same window
        return prev if prev and str(prev.get('since')) == since.strftime('%Y-%m-%d') else None
    uniq = {x['ref']: x for x in sorted(mrs, key=lambda x: x['ref'])}
    return {'at': _stamp(now), 'since': since.strftime('%Y-%m-%d'), 'user': hu, 'mrs': list(uniq.values())}


def pct(vals, p):
    """Return the p-quantile value using a floor index, or None if empty."""
    s = sorted(float(v) for v in _l(vals) if v is not None)
    return s[int(min(len(s) - 1, math.floor(p * len(s))))] if s else None


# ---- runs: names, topics, board runs outside workflows
def run_topic(a, run_dir=''):
    """Resolve a run topic from args.label, run.json, QA target, brief name, mandate, or first agent area."""
    a = a or {}
    lb = str(a.get('label') or '').strip()
    rd = run_dir or str(a.get('runDir') or '')
    if rd and not lb:
        lb = str((jsonio.read_json(osp.join(rd, 'run.json'), {}) or {}).get('label') or '').strip()
    if lb:
        return lb
    cand = []
    if a.get('name'):
        cand.append(f"{a['name']}{f' · {a.get('target')}' if a.get('target') else ''}")
    if a.get('brief'):
        cand.append(osp.splitext(osp.basename(str(a['brief'])))[0])
    cand += _l(a.get('mandate'))
    ags = _l(a.get('agents'))
    cand.append((ags[0] or {}).get('area') if ags and isinstance(ags[0], dict) else None)
    for c in cand:
        c = re.sub(r'\s+', ' ', str(c or '')).strip()
        if c and not c.startswith('<'):
            return c
    return None


def run_label_row(a, run='', run_dir='', role=''):
    """Build the raw `[kind, id, topic, role]` tuple describing a workflow or standalone agent run."""
    rd = run_dir or str((a or {}).get('runDir') or '')
    if not run and rd:
        run = osp.basename(rd)
    tp = str(run_topic(a, rd) or '')
    return ['run', run, tp, role] if run else ['desc', tp, '', '']


_LAUNCH = {'at': 0.0, 'recs': None}


def launch_rec(run):
    """The newest launch record of a run, by its name, its run folder or its workflow folder; {} when none."""
    if _LAUNCH['recs'] is None or time.time() - _LAUNCH['at'] > 30:
        _LAUNCH['at'] = time.time()
        _LAUNCH['recs'] = sorted(read_json_files(paths.kit_path('launches'), 'self-*.json'), key=lambda r: parse_at(r.get('at')) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    rs = [r for r in _LAUNCH['recs'] if str(r.get('run')) == run or any(r.get(k) and osp.basename(osp.normpath(str(r[k]))) == run for k in ('runDir', 'wfDir'))]
    return rs[-1] if rs else {}


def run_shown_row(run, subject=''):
    """Resolve `(run, id, topic, role)` from the run's newest launch record or fallback subject."""
    r = launch_rec(run)
    if r.get('args'):
        return ['run', run, str(run_topic(r['args'], str(r.get('runDir') or '')) or ''), osp.splitext(osp.basename(str(r.get('script') or '')))[0]]
    return ['run', run, subject, '']


def board_run_topic(rows):
    """Resolve a board run topic from its first subject or first agent area."""
    for v in [str(r.get('subject') or '') for r in rows] + [re.sub('(?i)^area-', '', str(r.get('area') or '')) for r in rows]:
        if v.strip():
            return v
    return None


def run_title(run, subject=''):
    return _shown(run_shown_row(run, subject))


def run_mandate(a):
    m = re.sub(r'\s+', ' ', ' · '.join(str(x) for x in _l((a or {}).get('mandate')) if x)).strip()
    return m[:399] + '…' if len(m) > 400 else m


def board_runs(since, u=None, all_=False, run='', no_label=False):
    """Group non-workflow board runs into `[{run, label, kind, started, at, live, spend, agents, rows}]`."""
    cut_s = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc) if all_ else stats_cutoff()
    from bossy.lib import outcomes
    wf = outcomes.workflow_run_names(u) or {}
    rows = [b for b in read_json_files(paths.kit_path('board')) if b.get('run') and (not run or str(b['run']) == run) and str(b['run']) != 'solo' and str(b.get('type')) != 'coordinator'
            and b.get('joined') and b.get('beat') and parse_at(b['beat']) and parse_at(b['beat']) >= since and str(b['run']) not in wf and not re.search(r'[\\/]workflows[\\/]', str(b.get('transcript') or ''))]
    kind_of = {'devy': 'build', 'briefy': 'build', 'checky': 'test', 'kitty': 'kit', 'opsy': 'deploy'}
    grp = {}
    for b in rows:
        grp.setdefault(str(b['run']), []).append(b)
    grp = dict(sorted(grp.items()))
    if not no_label:
        _register_shown([run_shown_row(n, board_run_topic(g)) for n, g in grp.items()])
    out = []
    for name, g in grp.items():
        ty = list(dict.fromkeys(str(x.get('type')) for x in g if x.get('type')))
        st0 = sorted(parse_at(x['joined']) for x in g)[0]
        lv = any(x.get('status') not in ('left', 'crashed') and util.holder_alive(x) is not False for x in g)
        if not lv and st0 < cut_s:
            continue
        out.append({'run': name, 'label': None if no_label else run_title(name, board_run_topic(g)),
                    'kind': 'build' if 'devy' in ty else (kind_of[ty[0]] if ty and ty[0] in kind_of else 'agents'),
                    'started': st0, 'at': sorted(parse_at(x['beat']) for x in g)[-1], 'live': lv,
                    'spend': int(sum(_f(x.get('spend')) for x in g)), 'agents': len(g), 'rows': g})
    return out


def board_live():
    """Return active non-coordinator board entries with a fresh beat and live holder."""
    bm = fparam('idle.beatMinutes')
    n = util.now()
    rows = [b for b in read_json_files(paths.kit_path('board')) if b.get('agent') and b.get('status') != 'left' and str(b.get('type')) != 'coordinator' and b.get('beat')
            and parse_at(b['beat']) and (n - parse_at(b['beat'])).total_seconds() / 60 < bm and util.holder_alive(b) is not False]
    return sorted(rows, key=lambda b: str(b.get('agent')))


def board_run_agents(board_runs_, agents, live=()):
    """Combine status rows, live board-only rows, and finished entries for a run's agent summary."""
    out = list(agents or [])
    have = {f"{a.get('run')}|{str(a.get('name') or '').split(' ')[0]}" for a in out}
    runs_live = {str(a.get('run')) for a in out if a and not re.search(r'\(workflow\)$', str(a.get('name') or '')) and not re.match(r'^(FINISHED|STOPPED|CRASHED)', str(a.get('state') or ''))}
    for b in live or []:
        if b and str(b.get('run')) not in runs_live:
            out.append({'name': f"{b.get('agent')} ({b.get('type')})", 'area': str(b.get('area') or ''), 'run': str(b.get('run') or ''), 'tx': str(b.get('transcript') or ''), 'tool': str(b.get('tool') or ''), 'bs': str(b.get('session') or ''),
                        'started': b.get('joined'), 'since': b.get('joined'), 'last': b.get('beat'), 'state': 'ACTIVE', 'spend': b.get('spend')})
    for br in board_runs_ or []:
        if not br or br.get('live'):
            continue
        for b in br.get('rows') or []:
            if b and f"{b.get('run')}|{b.get('agent')}" not in have:
                out.append({'name': f"{b.get('agent')} ({b.get('type')})", 'area': str(b.get('area') or ''), 'run': str(b.get('run') or ''), 'tx': str(b.get('transcript') or ''), 'tool': str(b.get('tool') or ''), 'bs': str(b.get('session') or ''),
                            'started': b.get('joined'), 'ended': b.get('beat'), 'last': b.get('beat'), 'since': b.get('beat'), 'state': 'FINISHED'})
    from bossy.lib import sessions
    cs = sessions.caller_sessions(read_json_files(paths.kit_path('board')))
    for a in out:   # the tool session that started it: the Runs map's session group
        if a and not a.get('ps') and cs.get(str(a.get('bs') or a.get('session') or '')):
            a['ps'] = cs[str(a.get('bs') or a.get('session'))]
    return out


def write_board_run_budget(run, json_=False):
    """Print budget status for a non-workflow run (`budget -Run`) and return exit code."""
    brs = board_runs(datetime.datetime.min.replace(tzinfo=datetime.timezone.utc), all_=True, run=run, no_label=True)
    if not brs:
        print(f'no launch record or board agent for run {run}')
        return 1
    o = {'run': run, 'spent': int(brs[0]['spend']), 'agents': int(brs[0]['agents']), 'cap': 0, 'workflow': False}
    print(jsonio.compact(o) if json_ else f"run {run}: spent {o['spent']} ({o['agents']} board agents, no workflow: no cap)")
    return 0



# ---- pass: aggregate runs, steps, background agents, and coordinator sessions of the last `days` days
def _add(a, b, n):
    a, b = _l(a), _l(b)
    return [(_f(a[i]) if i < len(a) else 0.0) + (_f(b[i]) if i < len(b) else 0.0) for i in range(n)]


def _tok4(v):
    return _i(v[0]) + _i(v[1]) + _i(v[2]) + _i(v[3])


def _split_sums(ss):
    """The steps' split sums (runs, roles, sessions)."""
    from bossy.lib.usage_context import join_context
    ss = [s for s in ss if s]
    c4, t6, tn = None, None, 0
    for s in ss:
        if s.get('cs') is not None:
            c4 = _add(c4, s['cs'], 4)
        if s.get('tm') is not None:
            t6 = _add(t6, s['tm'], 6)
            tn += 1
    um = []
    for s in ss:
        for m in str(s.get('unpM') or '').split(', ') if s.get('unpM') else []:
            if m not in um:
                um.append(m)
    return {'in': sum(_i(s.get('in')) for s in ss), 'out': sum(_i(s.get('out')) for s in ss), 'cr': sum(_i(s.get('cr')) for s in ss), 'cw': sum(_i(s.get('cw')) for s in ss),
            'unp': sum(_i(s.get('unp')) for s in ss), 'unpM': ', '.join(um), 'cs': [round(x, 4) for x in c4] if c4 is not None else None,
            'tm': [round(x, 1) for x in t6] if tn else None, 'tmN': tn, 'tmAll': len(ss), 'cx': join_context([s.get('cx') for s in ss])}


def _with_split(o, ss):
    o.update(_split_sums(ss))
    return o


def step_cut(x, keep):
    """A step's record over the clock hours keep(hour) takes, so a row counts only its own window; None: no hour of it there."""
    from bossy.lib.usage_context import context_cut
    hv = {k: v for k, v in (x.get('hrs') or {}).items() if keep(k)}
    tm = [v for k, v in (x.get('tmh') or {}).items() if keep(k)]
    if not x.get('hrs') or not (hv or tm):
        return None
    t = [sum(_f(v[i]) if i < len(v) else 0.0 for v in hv.values()) for i in range(9)]
    whole, cs = len(hv) == len(x['hrs']), t[4:8] if t[8] < sum(t[:4]) or not hv else None   # tool time only: no tokens, no cost
    return dict(x, **{'hrs': hv, 'in': int(t[0]), 'out': int(t[1]), 'cr': int(t[2]), 'cw': int(t[3]), 'tok': int(sum(t[:4])), 'cs': cs, 'cost': sum(cs) if cs else None,
                      'unp': int(t[8]), 'unpM': x.get('unpM') if t[8] else '', 'tm': [round(sum(v[i] for v in tm), 1) for i in range(6)] if x.get('tmh') is not None else None,
                      'cx': x.get('cx') if whole else context_cut(x['cx'], {k: v for k, v in x['cxh'].items() if keep(k)}) if x.get('cxh') and x.get('cx') else None})


def _roles_line(ss):
    g = {}
    for s in ss:
        k = s.get('role') or ''
        g[k] = g.get(k, 0) + 1
    return ' · '.join(f"{k or 'step'} {n}" for k, n in sorted(g.items(), key=lambda kv: -kv[1]))


def add_unread(f, rec, behind, fresh=False):
    """Add f's read and whole bytes to behind, with whole lines unread (tokens or context) the clock hours they can touch; fresh: this pass read f
    to its end, up to 64 KB are what it grew by since."""
    from bossy.lib.usage_context import CTX_V
    st, cx = os.stat(f), rec.get('cx') or {}
    off, c_off = _i(rec.get('off')) if _i(rec.get('v')) >= 5 else 0, _i(cx.get('off')) if _i(cx.get('v')) == CTX_V else 0
    behind['size'] += st.st_size
    done = min(off, c_off)
    rest = st.st_size - done
    behind['read'] += done
    if rest <= (65536 if fresh else 0) or rest <= (2 ** 28 if fresh else 2 ** 20 if done else 0) and b'\n' not in _read_chunk(f, done, rest):   # an unfinished last line: nothing to count yet
        return
    end = datetime.datetime.fromtimestamp(st.st_mtime).astimezone()
    born = datetime.datetime.fromtimestamp(getattr(st, 'st_birthtime', None) or st.st_ctime).astimezone()
    if c_off >= off > 0:
        t = parse_at(rec.get('t1'))
    elif c_off and cx.get('hours'):   # only the context is behind: from the last hour it holds
        t = datetime.datetime.strptime(max(cx['hours']), '%Y-%m-%d %H').astimezone()
    else:   # never read: its first line's time (a fork opens with older lines)
        head = None if rec.get('t0') else re.search(rb'"timestamp":"([^"]+)"', _read_chunk(f, 0, 65536))
        t = parse_at(head.group(1).decode() if head else rec.get('t0'))
    t = min(end, t or born).astimezone()
    t = max(t, end - datetime.timedelta(days=fparam('usage.keepDays'))).replace(minute=0, second=0, microsecond=0)
    while t <= end:
        behind['hours'].add(t.strftime('%Y-%m-%d %H'))
        t += datetime.timedelta(hours=1)


def get_usage(now=None, days=7, seconds=None):
    """Parse recent transcripts within a time budget (seconds, default usage.passSec; cached offsets) and update usage cache and result."""
    from bossy.lib.outcomes import failed_end, launch_keys, merge_folders, retried_ok, run_launches, step_outcome
    from bossy.lib.usage_context import CTX_V, NC, context_summary, update_context_file
    now = now or clock.now()
    cf = paths.kit_path('usage-cache', create=True)
    all_ = jsonio.read_json(cf) or {}
    cache = all_.get('files') if isinstance(all_.get('files'), dict) else {}
    cf_cold = re.sub(r'\.json$', '.cold.json', cf)
    cold_all = jsonio.read_json(cf_cold) or {}
    for ck, cv in (cold_all.get('files') or {}).items():
        cache.setdefault(ck, cv)   # the hot file wins
    root = transcript_root()
    since = (now.replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=days - 1))
    stop = time.time() + (fparam('usage.passSec') if seconds is None else seconds)
    left, seen, behind = [2 * 2 ** 30], {}, {'read': 0, 'size': 0, 'hours': set()}
    day_keys = [(now - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    unp, mcost, ctx_day = {}, {}, {}
    ax0, ax3 = ((now - datetime.timedelta(hours=h)).astimezone().strftime('%Y-%m-%d %H') for h in (23, 20))   # the 24 h map's first hour, now and for a page drawn up to 3 h later

    def read(f):
        seen[f], fresh = 1, False
        try:
            if time.time() < stop and left[0] > 0:
                cache[f] = update_context_file(f, update_usage_file(f, cache.get(f), left, cache), left)
                fresh = left[0] > 0
        except Exception:
            pass
        with contextlib.suppress(OSError):
            add_unread(f, cache.get(f) or {}, behind, fresh)
        return cache.get(f)

    _PARTIAL[0] = False
    lk = cf + '.lock'
    lkh = locks.try_lock(lk, stale=fparam('usage.lockStaleMinutes') * 60)
    if lkh is None:
        return read_usage_result()
    t_pass = time.time()
    try:
        def meta(f):
            return jsonio.read_json(re.sub(r'\.jsonl$', '.meta.json', f)) or {}

        def mins(r):
            a0, a1 = parse_at(r.get('t0')), parse_at(r.get('t1'))
            if a0 and a1:
                a0 = max(a0, since)
                return round(max(0.0, (a1 - a0).total_seconds() / 60), 1)
            return None

        def price(v, model):
            c = usage_cost_split(v, model)
            tk = _tok4(v)
            if c is None and tk:
                mk = model or '(no model)'
                unp[mk] = unp.get(mk, 0) + tk
            return c

        def mk_step(u, model, x):
            u = u or {}
            if u.get('days') and _i(u.get('v')) < 3:
                return None
            v, cs, c4, dc, ut, um, bm = [0] * 5, None, None, {}, 0, {}, {}
            for pt in usage_parts(u, day_keys):
                for i in range(5):
                    v[i] += pt['v'][i]
                pm = pt['model'] or model
                s4 = price(pt['v'], pm)
                c = sum(s4) if s4 is not None else None
                if c is not None:
                    cs = (cs or 0.0) + c
                    mcost[pm] = mcost.get(pm, 0.0) + c
                    c4 = _add(c4, s4, 4)
                d0 = dc.get(pt['day']) or [0, None] + [0] * 9
                pu = _tok4(pt['v']) if c is None else 0
                if pu:
                    ut += pu
                    um[pm or '(no model)'] = 1
                bk = pm or '(no model)'
                b0 = bm.get(bk) or [0, None]
                bm[bk] = [b0[0] + _tok4(pt['v']), (_f(b0[1]) + _f(c)) if (c is not None or b0[1] is not None) else None]
                dc[pt['day']] = [d0[0] + _tok4(pt['v']), (_f(d0[1]) + _f(c)) if (c is not None or d0[1] is not None) else None] + _add(d0[2:6], pt['v'], 4) + _add(d0[6:10], s4, 4) + [_i(d0[10]) + pu]
            tk = _tok4(v)
            if not tk and u.get('days'):
                return None
            hr = {}
            if u.get('tOk') and u.get('hrs'):
                for k, hv in u['hrs'].items():
                    hd, _, hm = str(k).partition('|')
                    if hd[:10] not in day_keys:
                        continue
                    hv = [_i(x) for x in hv]
                    hc = usage_cost_split(hv, hm or model)
                    hr[hd] = _add(hr.get(hd), hv[:4] + (hc or [0, 0, 0, 0]) + [0 if hc else _tok4(hv)], 9)   # the 9th: tokens without a price
            tm_s, tmh = None, {k: dv for k, dv in (u.get('tmh') or {}).items() if k[:10] in day_keys}
            if tmh:
                tm_s = [sum(_f(dv[i]) for dv in tmh.values()) for i in range(6)]
            elif u.get('t0') and parse_at(u['t0']) and parse_at(u['t0']) >= since:
                tm_s = u.get('tm')
            tmv = [round(_f(x) / 60, 1) for x in tm_s] if u.get('tOk') and tm_s is not None else None
            o = {'run': '', 'wid': '', 'label': '', 'type': '', 'role': '', 'model': model, 'in': v[0], 'out': v[1], 'cr': v[2], 'cw': v[3], 'cw1': v[4], 'tok': tk, 'cost': cs, 'cs': c4,
                 'unp': ut, 'unpM': ', '.join(um), 'tm': tmv, 'act': round(sum(tmv), 1) if tmv else None, 'hrs': hr, 'min': mins(u), 'tools': _i(u.get('tools')), 'result': 'pass',
                 'round': 1, 'retry': 0, 'dayc': dc, 'bm': bm, 'at': '', 't0': str(u.get('t0') or ''), 'mrs': [], 'cx': context_summary(u.get('cx'), day_keys),
                 'tmh': {k: [round(_f(x) / 60, 2) for x in dv] for k, dv in tmh.items()} if u.get('tOk') and u.get('tmh') is not None else None}
            hs = {k: h for k, h in ((u.get('cx') or {}).get('hours') or {}).items() if k[:10] in day_keys} if _i((u.get('cx') or {}).get('v')) == CTX_V else {}
            if hs and (n_board[osp.basename(str(x.get('tf') or ''))] > 1 or min(hs) < ax3 and (max(hs) >= ax0 or min(hs)[:10] < max(hs)[:10])):   # a day row, the 24 h map or its board rows cut it: its context per hour goes along
                o['cxh'] = hs
            o.update(x)
            for dk, dv in ((k[:10], h[0]) for k, h in hs.items()):
                cd = ctx_day.setdefault(dk, {'v': [0] * (2 * NC), 'pk': 0, 'role': {}})
                cd['v'] = [a + _i(b) for a, b in zip(cd['v'], dv)]
                pk = _i(dv[-2])
                cd['pk'] = max(cd['pk'], pk)
                rk = str(o.get('role') or 'agent')
                if pk > _f(cd['role'].get(rk)):
                    cd['role'][rk] = pk
            return o

        def at_of(u, f):
            t = parse_at((u or {}).get('t1'))
            return _stamp(t or _mtime(f))

        launch = read_json_files(paths.kit_path('launches'))
        n_board = collections.Counter(re.split(r'[\\/]', str(b['transcript']))[-1] for b in read_json_files(paths.kit_path('board')) if b.get('transcript'))   # board rows per transcript
        stuck = fparam('supervise.stuckMinutes')
        runs, steps, bg, coord = [], [], {}, []

        def to_bg(k, st, rl):
            g = bg.setdefault(k, {'session': k, 'n': 0, 'tok': 0, 'cost': None, 'roles': {}, 'at': '', 'ss': []})
            g['n'] += 1
            g['ss'].append(st)
            g['tok'] += st['tok']
            if st.get('cost') is not None:
                g['cost'] = _f(g['cost']) + st['cost']
            g['roles'][rl] = g['roles'].get(rl, 0) + 1
            if str(st.get('at')) > g['at']:
                g['at'] = st['at']
            steps.append(st)

        for sd in sorted(os.scandir(root), key=lambda e: e.name) if osp.isdir(root) else []:
            if not sd.is_dir():
                continue
            sub = osp.join(sd.path, 'subagents')
            if not osp.isdir(sub):
                continue
            wroot = osp.join(sub, 'workflows')
            for w in sorted(os.scandir(wroot), key=lambda e: e.name) if osp.isdir(wroot) else []:
                if not w.is_dir() or _mtime(w.path) <= since:
                    continue
                j = osp.join(w.path, 'journal.jsonl')
                if not osp.exists(j):
                    continue
                ev = list(jsonio.read_jsonl(j))
                res = {x.get('agentId'): x.get('result') for x in ev if x.get('type') == 'result'}
                failed = {str(x.get('agentId')) for x in ev if x.get('type') == 'failed'}
                rec = _l(status.workflow_records(w.path, ev, launch))
                name = next((r.get('run') for r in rec if r.get('run')), None) or w.name
                cap = next((r.get('cap') for r in rec if r.get('cap')), None)
                spent = next((r.get('spent') for r in rec if r.get('spent')), None)
                rst = status.run_state(w.path, rec, ev, now)
                live = rst in ('running', 'stuck')
                last_w = status.workflow_last_write(w.path)
                labels, no_res, rs = {}, {}, []
                for s in {str(x.get('agentId')): x for x in ev if x.get('type') == 'started'}.values():   # a resumed agent starts twice in the journal: one transcript, one step
                    f = osp.join(w.path, f"agent-{s.get('agentId')}.jsonl")
                    if not osp.exists(f):
                        continue
                    u, m = read(f), meta(f)
                    lb = str(s.get('label') or '')
                    labels[lb] = labels.get(lb, 0) + 1
                    r = res.get(s.get('agentId'))
                    age = (now - _mtime(f)).total_seconds() / 60
                    fend = ''
                    if r:
                        r = r if isinstance(r, dict) else {'output': r}
                        out = step_outcome(r, re.sub(r'-[A-Z][\w-]*$', '', lb.split(':')[0]))
                    elif str(s.get('agentId')) in failed:   # the transcript's last words: a person's stop or the error (no output before)
                        fend = failed_end(f)
                        out = 'stopped' if fend.startswith('[Request interrupted by user') else 'fail'
                    elif live:
                        out = 'running' if age < stuck else 'stuck'
                    else:
                        out = 'stopped'
                    model = (u or {}).get('model') or str(m.get('model') or '')
                    rmrs = _l((r or {}).get('mrs'))
                    st = mk_step(u, model, {'run': name, 'wid': w.name, 'label': lb, 'type': re.sub(r'-[A-Z][\w-]*$', '', lb.split(':')[0]), 'role': str(m.get('agentType') or ''),
                                            'result': out, 'round': labels[lb], 'retry': no_res.get(lb, 0), 'at': at_of(u, f),
                                            'err': str(r.get('error') or r.get('output') or '')[:400] if r and out in ('fail', 'wait') else fend[:400] if not r and out == 'fail' else '',   # learny prep groups failures by it
                                            'mrs': [str(x.get('url') or x.get('ref')) for x in rmrs if isinstance(x, dict) and x.get('merged')],
                                            'mrAll': [y for y in (str((x.get('url') or x.get('ref') or '') if isinstance(x, dict) else x) for x in rmrs) if re.search(r'[!#]\d+$|^https?://', y)],
                                            # learny prep: a failed step joins its agent's guard denies; deviations become friction signals
                                            **({'aid': str(s.get('agentId') or '')} if out != 'pass' else {}), **({'dev': [str(x)[:200] for x in _l(r.get('deviations'))[:5]]} if r and r.get('deviations') else {})})
                    if not r:
                        no_res[lb] = no_res.get(lb, 0) + 1
                    if st:
                        rs.append(st)
                        steps.append(st)
                if not rs:
                    continue
                retried_ok(rs)
                w_end = sorted([t.astimezone() for t in (parse_at(x.get('at')) for x in rs) if t] + [_mtime(j)])[-1]
                items = len({t.strip() for r in rec for a in _l((r.get('args') or {}).get('agents')) if isinstance(a, dict) for t in str(a.get('items') or '').split(',') if t.strip()})
                a0 = next((r['args'] for r in rec if r.get('args')), None)
                scr = osp.basename(str(next((r.get('script') for r in rec if r.get('script')), '') or ''))
                lkeys = [str(r.get('_file')) for r in rec if r.get('_file')]   # lk is the lock path until the finally block
                if not rec:   # launch record gone or relaunched: name, kind and args from the record-args line; its launch by fnv
                    rm = next((m for m in (re.search(r'RECORDED (\S+) (\S+) \(fnv (\w+)', str((x.get('result') or {}).get('output') if isinstance(x.get('result'), dict) else '')) for x in ev if x.get('type') == 'result') if m), None)
                    if rm:
                        name, scr = rm.group(2), rm.group(1)
                        wc = datetime.datetime.fromtimestamp(osp.getctime(w.path)).astimezone()
                        lkeys = launch_keys(launch, name, rm.group(3), wc)
                        cand = sorted((x for x in launch if x.get('run') == name and x.get('args') and osp.basename(str(x.get('script'))) == scr),
                                      key=lambda x: abs(((parse_at(x.get('at')) or wc) - wc).total_seconds()))
                        a0 = cand[0]['args'] if cand else None
                a0 = a0 or {}
                r_tasks = []
                for t in [a.get('task') for a in _l(a0.get('agents')) if isinstance(a, dict)] + _l((a0.get('select') or {}).get('tasks') if isinstance(a0.get('select'), dict) else None) + _l(a0.get('tasks')) + _l(a0.get('task')):
                    t = str(t or '').strip()
                    if re.fullmatch(r'(?=[\w-]*\d)[\w-]{4,}', t) and t not in r_tasks:
                        r_tasks.append(t)
                wcreated = datetime.datetime.fromtimestamp(osp.getctime(w.path)).astimezone()
                run_dir = [r.get('runDir') for r in rec if r.get('runDir')]
                costs = [x['cost'] for x in rs if x.get('cost') is not None]
                runs.append(_with_split({'run': name, 'id': w.name, 'label': run_label_row(a0, name if name != w.name else '', str(run_dir[-1]) if run_dir else '', osp.splitext(scr)[0]),
                                         'mandate': run_mandate(a0), 'qaName': str(a0.get('name') or ''), 'tasks': r_tasks,
                                         'mrAll': list(dict.fromkeys(y for x in rs for y in _l(x.get('mrAll')) if y)),
                                         'kind': 'test' if 'testy' in scr else 'build' if 'buildy' in scr else 'kit' if re.search('learny|tidy|retro', scr) else '',
                                         'started': _stamp(wcreated), 'status': 'running' if live else 'paused' if rst == 'paused' else 'ended', 'state': rst, 'lastAt': _stamp(last_w),
                                         'cap': _i(cap), 'spent': _i(spent), 'tok': sum(x['tok'] for x in rs), 'cost': round(sum(costs), 2) if costs else None,
                                         'wall': round((w_end - wcreated).total_seconds() / 60), 'roles': _roles_line(rs),
                                         'done': len([x for x in rs if x['result'] in ('pass', 'empty', 'fail', 'wait')]), 'total': len(rs),
                                         'merged': len({m for x in rs for m in x.get('mrs') or [] if m}), 'items': items,
                                         'loop': sum(x['tok'] for x in rs if x.get('type') in ('review', 'fix')), 'at': _stamp(w_end), 'steps': rs,
                                         '_lk': lkeys, '_rs': (re.search(r'([^\\/]+)\.resume\.md$', str(a0.get('brief') or ''), re.I) or [''] * 2)[1]}, rs))
            for f in sorted(glob.glob(osp.join(glob.escape(sub), 'agent-*.jsonl'))):   # Agent-tool spawns, by coordinator session
                if _mtime(f) <= since:
                    continue
                u, m = read(f), meta(f)
                model = (u or {}).get('model') or str(m.get('model') or '')
                rl = str(m.get('agentType') or '') or 'agent'
                st = mk_step(u, model, {'label': str(m.get('description') or ''), 'type': 'agent', 'role': rl, 'tool': 'claude', 'at': _stamp(_mtime(f)), 'tf': f})
                if st:
                    to_bg(sd.name, st, rl)
        for f in sorted(glob.glob(osp.join(glob.escape(root), '*.jsonl'))) if root else []:   # main sessions: the coordinator's own turns
            if _mtime(f) <= since:
                continue
            u = read(f)
            st = mk_step(u, str((u or {}).get('model') or ''), {'label': f'session {osp.splitext(osp.basename(f))[0]}', 'type': 'coordinator', 'role': 'coordinator', 'at': at_of(u, f)})
            if not st or not st['tok']:
                continue
            steps.append(st)
            coord.append(_with_split({'session': osp.splitext(osp.basename(f))[0], 'model': st['model'], 'tok': st['tok'], 'cost': round(st['cost'], 2) if st.get('cost') is not None else None,
                                      'min': st['min'], 'at': st['at'], **{k: st.get(k) for k in ('hrs', 'tmh', 'cxh')}}, [st]))
        for k in [k for k in cache if k not in seen]:
            del cache[k]   # older than `days`: dropped
        _PARTIAL[0] = bool(behind['hours'])
        # label rows -> shown names (one normaliser call); topic: the Runs list's one name
        _register_shown([r['label'] for r in runs])
        for r in runs:
            lr = r['label']
            r['label'] = _shown(lr)
            r['topic'] = str(lr[2]) if lr[0] == 'run' else ''
        runs = [merge_folders(g) for g in run_launches(runs)]

        def grp(by, ss=None):
            ss = steps if ss is None else ss
            gs = {}
            for s in ss:
                if s.get(by) and s.get('tok'):
                    gs.setdefault(str(s[by]), []).append(s)
            out = []
            for k, g in gs.items():
                tv = [s['act'] if s.get('act') is not None else s.get('min') for s in g]
                tv = [x for x in tv if x is not None]
                cg = [s['cost'] for s in g if s.get('cost') is not None]
                out.append(_with_split({'k': k, 'n': len(g), 'sum': sum(s['tok'] for s in g), 'cost': round(sum(cg), 2) if cg else None, 'avg': int(round(sum(s['tok'] for s in g) / len(g))),
                                        'p50': pct([s['tok'] for s in g], 0.5), 'p90': pct([s['tok'] for s in g], 0.9), 'avgMin': round(sum(tv) / len(tv), 1) if tv else None,
                                        'p90Min': pct(tv, 0.9), 'wallN': len([s for s in g if s.get('act') is None and s.get('min') is not None])}, g))
            return sorted(out, key=lambda o: -o['avg'] * o['n'])

        def by_mod(ss):
            mm = {}
            for s in ss:
                for k, v in (s.get('bm') or {}).items() if s else []:
                    m0 = mm.get(k) or [0, None]
                    mm[k] = [m0[0] + _i(v[0]), (_f(m0[1]) + _f(v[1])) if (v[1] is not None or m0[1] is not None) else None]
            return sorted(({'k': k, 'sum': v[0], 'cost': round(v[1], 2) if v[1] is not None else None} for k, v in mm.items()), key=lambda o: -o['sum'])

        wf = [s for s in steps if s.get('run')]
        ended = [s for s in wf if s['result'] in ('pass', 'empty', 'fail', 'stopped')]
        host_mrs = usage_host_mrs(since, now, all_.get('host'))
        day_rows = []
        for dk in day_keys:
            ds = [s for s in steps if (s.get('dayc') or {}).get(dk)]
            tk, du, dm, dc, t8 = 0, 0, {}, [], [0.0] * 8
            for x in ds:
                dv = x['dayc'][dk]
                tk += _i(dv[0])
                if dv[1] is not None:
                    dc.append(_f(dv[1]))
                t8 = _add(t8, dv[2:10], 8)
                if _i(dv[10]):
                    du += _i(dv[10])
                    for mk in str(x.get('unpM') or '').split(', '):
                        dm[mk] = 1
            cd = ctx_day.get(dk)
            merged = (len([m for m in host_mrs['mrs'] if str(m.get('day')) == dk]) if host_mrs else
                      len({m for s in steps if str(s.get('at') or '').startswith(dk) for m in s.get('mrs') or [] if m}))
            day_rows.append({'day': dk, 'cx': {'add': cd['v'][:NC], 'car': cd['v'][NC:], 'pk': cd['pk'], 'role': cd['role']} if cd else None, 'tok': tk, 'unp': du, 'unpM': ', '.join(dm),
                             'cost': round(sum(dc), 2) if dc else None, 'in': int(t8[0]), 'out': int(t8[1]), 'cr': int(t8[2]), 'cw': int(t8[3]),
                             'cs': [round(x, 4) for x in t8[4:8]] if dc else None, 'runs': len({s['run'] for s in ds if s.get('wid')}), 'merged': merged})
        mr_list = host_mrs['mrs'] if host_mrs else [{'ref': str(mr), 'day': _day(sx.get('at')), 'lead': None} for sx in wf for mr in sx.get('mrs') or [] if mr]
        mr_list = list({str(x['ref']): x for x in sorted(mr_list, key=lambda x: str(x['ref']))}.values())
        usage_out = {'at': _stamp(now), 'since': _stamp(since), 'partial': _PARTIAL[0], 'unread': dict(behind, hours=sorted(h for h in behind['hours'] if h[:10] in day_keys)), 'runs': sorted(runs, key=lambda r: str(r['at']), reverse=True),
                     'bg': sorted((_with_split({'session': g['session'], 'n': g['n'], 'tok': g['tok'], 'cost': round(g['cost'], 2) if g['cost'] is not None else None,
                                                'roles': ' · '.join(f'{k} {v}' for k, v in sorted(g['roles'].items(), key=lambda kv: -kv[1]))}, g['ss']) for g in bg.values()), key=lambda o: -o['tok']),
                     'coord': sorted(coord, key=lambda o: -o['tok']), 'modelCost': [{'k': k, 'v': round(v, 2)} for k, v in mcost.items()],
                     'unpriced': [{'model': k, 'tok': v} for k, v in sorted(unp.items(), key=lambda kv: -kv[1])], 'mrList': mr_list,
                     'merged': {'source': 'host', 'user': host_mrs['user'], 'n': len(host_mrs['mrs'])} if host_mrs else {'source': 'workflows', 'user': '', 'n': len({m for s in wf for m in s.get('mrs') or [] if m})},
                     'byType': grp('type'), 'byModel': by_mod(steps),
                     'byRole': [dict(r, models=by_mod([s for s in steps if s.get('role') == r['k']]), types=grp('type', [s for s in steps if s.get('role') == r['k']])) for r in grp('role')],
                     'rates': step_rates(ended, wf),
                     'days': day_rows,
                     'agentSteps': [{k: s.get(k) for k in ('tf', 'label', 'role', 'model', 'tool', 'tok', 'cost', 'in', 'out', 'cr', 'cw', 'cs', 'unp', 'unpM', 'tm', 'act', 'min', 'hrs', 'tmh', 'cxh', 'at', 'cx')} for s in steps if s.get('type') == 'agent' and s.get('tf')]}
        # transcripts last written before today -> usage.cold.json (rewritten about once a day)
        today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        hot, cold = {}, {}
        for ck in sorted(cache):
            mt = _mtime(ck)
            (cold if mt and mt < today0 else hot)[ck] = cache[ck]
        with contextlib.suppress(Exception):
            jsonio.write_atomic(cf, jsonio.compact({'files': hot, 'host': host_mrs}))
            jsonio.write_atomic(cf_cold, jsonio.compact({'files': cold}))
            rf = re.sub(r'\.json$', '.result.json', cf)   # runs apart: 4.7 of 5.9 MB, mostly the same between passes (0.87 GB a day, 2026-12-08)
            write_runs(re.sub(r'\.json$', '.runs.json', rf), usage_out['runs'], today0)
            jsonio.write_atomic(rf, jsonio.compact({k: v for k, v in usage_out.items() if k != 'runs'}), volatile=r'^\{"at":"[^"]*","since":"[^"]*"')
        return usage_out
    finally:
        os.close(lkh)
        with contextlib.suppress(OSError):
            os.remove(lk)
        with contextlib.suppress(Exception):
            if not _PARTIAL[0]:   # a pass cut at the cap goes on next time: it is no proof the cap is short (180 -> 540 while p90 was 20 s)
                params.add_elapsed('usage.passSec', time.time() - t_pass)
            params.add_obs('usage.lockStaleMinutes', (time.time() - t_pass) / 60)


def write_runs(f, runs, today0):
    """Runs last active before today0 -> <f>.cold (rewritten only when they change), the rest + their slots -> f (0.41 GB a day, 2026-12-09)."""
    cold_at = [i for i, x in enumerate(runs) if (parse_at(x.get('lastAt')) or today0) < today0]
    cold, skip = [runs[i] for i in cold_at], frozenset(cold_at)
    jsonio.write_atomic(re.sub(r'\.json$', '.cold.json', f), jsonio.compact({'runs': cold}))
    jsonio.write_atomic(f, jsonio.compact({'runs': [x for i, x in enumerate(runs) if i not in skip], 'coldAt': cold_at, 'coldIds': [x.get('id') for x in cold]}))


def read_runs(f):
    """write_runs' runs in their order ([] when unreadable)."""
    h, c = jsonio.read_json(f), jsonio.read_json(re.sub(r'\.json$', '.cold.json', f))
    hot, cold = list((h or {}).get('runs') or []) if isinstance(h, dict) else [], list((c or {}).get('runs') or []) if isinstance(c, dict) else []
    at, ids = ((h.get('coldAt') or [], h.get('coldIds')) if isinstance(h, dict) else ([], None))
    if len(at) != len(cold) or ids != [x.get('id') for x in cold]:
        return hot   # a torn pair: the live runs only
    for i, x in zip(at, cold):
        hot.insert(i, x)
    return hot


def read_usage_result():
    """Read the last `budget -Usage` result JSON (its runs from usage.result.runs[.cold].json), or None if unavailable."""
    rf = re.sub(r'\.json$', '.result.json', paths.kit_path('usage-cache'))
    u = jsonio.read_json(rf)
    if isinstance(u, dict) and 'runs' not in u:
        u['runs'] = read_runs(re.sub(r'\.json$', '.runs.json', rf))
    return u


# ---- limits: a model's usage limit -> one ACT per limit with its reset time
def _rec(ln):
    """One transcript line as a record; {} for a cut or foreign line."""
    try:
        o = json.loads(ln) if 'usage_limit_reached' in ln else {}
    except ValueError:
        o = {}
    return o if isinstance(o, dict) else {}


def usage_limits(hours=3, tail_bytes=65536):
    """Scan recent agent transcript tails within `hours` for usage-limit notices."""
    cut = clock.now() - datetime.timedelta(hours=hours)
    got = {}
    dirs = [wd if isinstance(wd, str) else getattr(wd, 'path', None) or str(wd) for wd in _l(status.recent_workflow_dirs(hours=hours))]
    files = [(osp.basename(w), sorted(glob.glob(osp.join(glob.escape(w), 'agent-*.jsonl')))) for w in dirs]
    files += [(osp.basename(f)[:-6], [f]) for f in sorted(status.live_transcripts(minutes=60 * hours))]   # started directly: no workflow folder
    for who, fs_ in files:
        for f in fs_:
            mt = _mtime(f)
            if not mt or mt <= cut:
                continue
            try:
                with open(f, 'rb') as fs:
                    fs.seek(0, 2)
                    n = min(tail_bytes, fs.tell())
                    fs.seek(-n, 2)
                    tx = fs.read(n).decode('utf-8', 'replace')
            except OSError:
                tx = ''
            hit = next((o for o in map(_rec, reversed(tx.splitlines())) if o.get('apiError') == 'usage_limit_reached'), None)   # a record's own field, never a text an agent read
            if not hit:
                continue
            mm = re.search(r'"text": ?"(You[^"]{0,40}hit your [^"]{0,160})"', json.dumps(hit, ensure_ascii=False))
            msg = mm.group(1) if mm else 'usage limit reached'
            mds = re.findall(r'"model":"(claude-[^"]+)"', tx)
            mdl = mds[-1] if mds else 'a model'
            lm = got.setdefault(msg, {'text': msg, 'models': [], 'runs': [], 'at': mt})
            if mdl not in lm['models']:
                lm['models'].append(mdl)
            if who not in lm['runs']:
                lm['runs'].append(who)
            if mt > lm['at']:
                lm['at'] = mt
    return list(got.values())


def supervise_flags_usage_limit(auto_fix: bool = False, hours=3):
    """Supervise hook: emit flags for detected model usage limits."""
    out = []
    for lm in usage_limits(hours):
        ms = ', '.join(lm['models'])
        out.append({'level': 'ACT', 'what': f"USAGE LIMIT: {lm['text']}", 'kind': 'USAGE LIMIT', 'who': f"{ms} in run(s) {', '.join(lm['runs'])}", 'age': f"{int((clock.now() - lm['at']).total_seconds() / 60)} min",
                    'problem': f"{lm['text']} (agents on {ms}); they stop",
                    'action': 'buildy / testy steps retry once on the next tier with another model (<label>@up; one model in every tier: none); until the reset: point that tier at an available model (kit.local.json models.tiers), then start the stopped run (bossy.py start -All)'})
    return out


# ---- dead runs: a wave whose run is marked done, or whose workflow folder is quiet 3x supervise.stuckMinutes
def wave_dead(w):
    """Return True if a workflow wave appears stalled or dead."""
    from bossy.lib import supervise
    if str(w.get('run')) in (supervise.finished_runs() or []):
        return True
    wd = next((d for d in _l(status.workflow_dirs()) if osp.basename(d if isinstance(d, str) else str(getattr(d, 'path', d))) == str(w.get('run'))), None)
    if not wd:
        return False
    lw = parse_at(status.workflow_last_write(wd))
    return bool(lw) and (util.now() - lw).total_seconds() / 60 >= 3 * fparam('supervise.stuckMinutes')


# ---- reset: bossy.py stats [-Reset] (the files only the page's charts read); stats reset deletes the history
def stats_files():
    """List chart-only runtime state files matching relative patterns."""
    rt = paths.runtime_dir()
    sd = osp.dirname(paths.kit_path('disk-writes'))
    cache = paths.kit_path('cache')
    from bossy.lib import dash_live
    ps = [paths.kit_path('disk-writes'), paths.kit_path('mem-samples'), osp.splitext(paths.kit_path('supervise-report'))[0] + '.json', osp.join(cache, 'supervise-writes.json'),
          osp.join(cache, 'runs-rows.jsonl')] + list(dash_live.dash_roll_paths())
    out = []
    for p in ps:
        in_state = p.lower().startswith(sd.lower())
        out.append({'path': p, 'rel': osp.join(paths.MAP['stateDir'] if in_state else paths.MAP['runtimeDir'], osp.relpath(p, sd if in_state else rt))})
    return out


def _new_name(kind, folder):
    """Generate a unique `stats-reset` archive folder name inside `folder`."""
    from crafty.lib import task_items
    return task_items.new_name(kind, '', folder)


def stats_cutoff():
    """Return the creation timestamp of the newest stats-reset folder, or datetime.min."""
    fg = paths.kit_path('forgotten')
    ts = sorted(datetime.datetime.fromtimestamp(osp.getctime(osp.join(fg, d))).astimezone() for d in (os.listdir(fg) if osp.isdir(fg) else [])
                if re.fullmatch(r'stats-reset(?:-\d+)*', d) and osp.isdir(osp.join(fg, d)))
    return ts[-1] if ts else datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def remove_stats_history(dry_run=False):
    """Archive or reset outcomes and clock streams and advance the stats cutoff timestamp to now."""
    oc = paths.kit_path('outcomes')
    gone = [oc, oc + '.lock']
    ad = paths.kit_path('audit')
    for d in sorted(os.listdir(ad)) if osp.isdir(ad) else []:
        if osp.isdir(osp.join(ad, d)):
            gone += [osp.join(ad, d, 'clock.jsonl'), osp.join(ad, d, 'clock.jsonl.lock')]
    gone = [f for f in gone if osp.exists(f)]
    for f in gone:
        kb = _num(round(osp.getsize(f) / 1024, 1))
        if dry_run:
            print(f'would delete  {f} ({kb} KB)')
            continue
        try:
            os.remove(f)
            print(f'deleted  {f} ({kb} KB)')
        except OSError as ex:
            print(f'busy  {f}: {ex}')
    if dry_run:
        print('would set  the outcomes sweep stamp and the stats cutoff to now (test check history before it hidden; QA run folders kept)')
        return 0
    now = clock.now()
    with open(paths.kit_path('outcomes-sweep', create=True), 'w', encoding='utf-8') as fh:
        fh.write(_stamp(now) + '\n')
    fg = paths.kit_path('forgotten', create=True)
    cut = osp.join(fg, _new_name('stats-reset', fg))
    os.makedirs(cut, exist_ok=True)
    print(f'cutoff  {cut} (test checks, outcomes and Trends start {_stamp(now)}; QA run folders and reports kept)')
    log.write_log('calls', 'stats-reset', {'deleted': len(gone), 'cutoff': cut})
    return 0


def stats(action: Literal['show', 'reset'] = 'show', *, reset: bool = False, dry_run: bool = False):
    """Show or reset historical statistics (`bossy.py stats [show|reset] [-Reset] [-DryRun]`)."""
    if action == 'reset':
        return remove_stats_history(dry_run)
    dst = None
    if reset:
        fg = paths.kit_path('forgotten', create=True)
        dst = osp.join(fg, _new_name('stats-reset', fg))
    moved = 0
    for f in stats_files():
        if not osp.isfile(f['path']):
            print(f"absent  {f['rel']}")
            continue
        kb = _num(round(osp.getsize(f['path']) / 1024, 1))
        if not reset:
            print(f"stats  {f['rel']} ({kb} KB)")
            continue
        to = osp.join(dst, f['rel'])
        os.makedirs(osp.dirname(to), exist_ok=True)
        try:
            os.replace(f['path'], to)
            moved += 1
            print(f"moved  {f['rel']} ({kb} KB)")
        except OSError as ex:
            print(f"busy  {f['rel']}: {ex}")
    if moved:
        print(f'-> {dst}')
        log.write_log('calls', 'stats-reset', {'to': dst, 'files': moved})
    return 0


def usage_since(u, stats_from):
    """a usage result without what came before stats_from (runs, days, MRs; rates recounted)."""
    if not u or stats_from == datetime.datetime.min.replace(tzinfo=datetime.timezone.utc):
        return u
    cut_day = stats_from.astimezone().strftime('%Y-%m-%d')
    uo = dict(u)
    uo['cutInside'] = any(d and str(d.get('day')) < cut_day for d in u.get('days') or [])   # the sums per role, type and model are kept whole: the page says so

    def kept(r):
        if str(r.get('status')) == 'running':
            return True
        t = parse_at(r.get('started') or r.get('at'))
        return bool(t) and t >= stats_from

    uo['runs'] = [r for r in u.get('runs') or [] if r and kept(r)]
    uo['days'] = [d if str(d.get('day')) >= cut_day else {'day': str(d.get('day')), 'tok': None, 'cost': None, 'runs': None, 'merged': None} for d in u.get('days') or [] if d]
    if u.get('unread'):
        uo['unread'] = dict(u['unread'], hours=[h for h in u['unread'].get('hours') or [] if str(h)[:10] >= cut_day])
    if u.get('mrList') is not None:
        uo['mrList'] = [m for m in u['mrList'] if m and str(m.get('day')) >= cut_day]
    if str((u.get('merged') or {}).get('source')) == 'host':
        uo['merged'] = {'source': 'host', 'user': u['merged'].get('user'), 'n': len(uo.get('mrList') or [])}
    wf = [s for r in uo['runs'] for s in r.get('steps') or [] if s]
    end = [s for s in wf if s.get('result') in ('pass', 'empty', 'fail', 'stopped')]
    if u.get('rates') is not None:
        uo['rates'] = step_rates(end, wf)
    return uo


# ---- moved: page and split cells in usage_page.py, context and waste in usage_context.py, budget and models in budget.py,
# handoffs in board.py, workflow config in launch.py, step results in outcomes.py; loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.board': (
        '_items', 'handoff_by_workflow', 'handoff_done', 'handoffs'
    ),
    'bossy.lib.budget': (
        'budget', 'instr_cap', 'model_arg', 'model_note', 'model_override', 'model_tool', 'resolve_plan_model', 'show_board_rows',
        'supervise_flags_model_override', 'tiers', 'update_board_spend'
    ),
    'bossy.lib.launch': (
        'add_launch_override', 'add_resume_config', 'workflow_steps'
    ),
    'bossy.lib.outcomes': (
        'STEP_NOT_FAILED', 'failed_end', 'launch_keys', 'merge_folders', 'retried_ok', 'run_launches', 'step_outcome'
    ),
    'bossy.lib.usage_context': (
        'CTX_CATS', 'CTX_FIX_GREP', '_PLAN', '_obs', 'add_context_call', 'add_context_tok', 'context_cell', 'context_cmd_cat',
        'context_flags', 'context_gradient', 'context_legend', 'context_path_cat', 'context_pend', 'context_role_cells', 'context_steps',
        'context_summary', 'context_tip', 'context_whole', 'ctx_check_line', 'instr_live', 'join_context', 'new_context_rec',
        'set_ctx_check', 'step_context_line', 'supervise_flags_context', 'update_context_file', 'usage', 'waste_items', 'waste_legend',
        'waste_role_cells'
    ),
    'bossy.lib.usage_page': (
        'format_usage_html', 'legend', 'reading_note', 'split_cell', 'split_head', 'split_legend', 'split_num', 'split_parts',
        'split_peaks', 'split_tip', 'split_total'
    ),
}


def __getattr__(name):
    """old `usage.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
