"""Usage: tokens, cost and time per run, step, role and model for the supervise page (Statistics
"Usage") and bossy.py budget -Usage; context per model call; waste; split cells; budgets; handoffs; usage limits; workflow config;
dead runs; stats reset. Verbs: usage (-Context), stats; hooks: supervise_flags_context / model_override / usage_limit.
Cross-area calls (crafty task_items shown names, supervise_stats heat cells, outcomes, dash_live) are direct imports;
dashboard helper methods (`e`, `n1`, `table`, `bar`, `fold`, `when`, `task_a`, `mr_a`, `row_c`) are supplied in `h`.
Usage: from bossy.lib import usage; usage.get_usage(seconds=60) · bossy.py usage -Context [-Agent|-Run|-Type] [-Since 7d] [-Json] [-Refresh]
  · bossy.py stats [show|reset] [-Reset] [-DryRun]
Exit codes: usage: 0 ok · 1 no usage pass / no agent matches · 2 usage. stats: 0.
Sections: L23-121 helpers · L124-428 usage · L431-667 runs · L670-1082 pass · L1085-1386 page · L1389-2033 context ·
  L2036-2273 context flags · L2276-2416 waste · L2419-2575 split · L2578-2789 budget · L2792-2895 handoffs · L2898-2941 limits ·
  L2944-3067 workflow config · L3070-3080 dead runs · L3083-3200 reset
"""
import contextlib, datetime, glob, hashlib, html, json, math, os, re, time
import os.path as osp
from typing import Literal

from _kit import adapters, cli, clock, config, fmt, jsonio, leases, locks, log, os_, params, paths, proc, status
from _kit.clock import stored as _stamp
from bossy.lib import util
from bossy.lib.util import fparam, param, parse_at, read_json_files


# ---- helpers: time, numbers, cross-area calls (in-function imports: hooks import this module, the callees are large)
def _day(t):
    """A time's local day yyyy-MM-dd ('' when unparsable)."""
    d = parse_at(t)
    return d.astimezone().strftime('%Y-%m-%d') if d else ''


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


def _dump(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def compact_num(v):
    """Format numbers compactly via supervise_stats (`12k`, `3.4M`, `1.2B`, or short value)."""
    from bossy.lib import supervise_stats
    return supervise_stats.compact_num(v)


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
_NUM_RX = {k: re.compile(rf'"{k}":(\d+)') for k in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'ephemeral_1h_input_tokens')}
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
    size = osp.getsize(path)
    if not rec or rec.get('days') is None or _i(rec.get('v')) < 3 or _i(rec.get('off')) > size:
        rec = {'v': 3, 'off': 0, 'in': 0, 'out': 0, 'cr': 0, 'cw': 0, 'cw1': 0, 'n': 0, 'tools': 0, 'model': '', 't0': '', 't1': '', 'lastId': '', 'lastU': [0] * 5, 'days': {}}
    if _i(rec.get('off')) == 0 and rec.get('skip') is None:
        cp = usage_copy_ids(path, cache)
        if cp:
            rec['skip'] = cp
    if rec.get('tm') is None:
        rec.update({'tm': [0.0] * 6, 'tOk': _i(rec['off']) == 0, 'tL': '', 'tK': '', 'tC': 4, 'hrs': {}, 'tOff': _i(rec['off'])})
    if rec.get('tmd') is None and _i(rec['off']) == 0:
        rec['tmd'] = {}
    if rec.get('tOk') and _i(rec.get('tOff')) != _i(rec['off']):
        rec['tOk'] = False
    rec['tOff'] = _i(rec['off'])
    n = int(min(size - _i(rec['off']), max(0, left[0]), 256 * 2 ** 20))
    if n <= 0:
        return rec
    b = _read_chunk(path, _i(rec['off']), n)
    end = b.rfind(b'\n')
    if not b or end < 0:
        return rec
    left[0] -= end + 1
    rec['off'] = _i(rec['off']) + end + 1
    rec['tOff'] = rec['off']
    skip = set(rec.get('skip') or [])
    for ln in b[:end].decode('utf-8', 'replace').split('\n'):
        ts = re.search(r'"timestamp":"([^"]+)"', ln)
        if ts:
            if not rec['t0']:
                rec['t0'] = ts.group(1)
            rec['t1'] = ts.group(1)
            step_usage_time(rec, ln, ts.group(1))
        was = [rec['in'], rec['out'], rec['cr'], rec['cw'], rec['cw1']]
        if '"usage"' not in ln or '"assistant"' not in ln:
            continue
        mid = re.search(r'"id":"(msg_[^"]+)"', ln)
        mid = mid.group(1) if mid else ''
        if mid and mid in skip:
            continue
        rec['tools'] += len(re.findall(r'"type":"tool_use"', ln))
        md = re.search(r'"model":"([^"]+)"', ln)
        if md and md.group(1) != '<synthetic>':
            rec['model'] = md.group(1)
        uu = [int(m.group(1)) if (m := rx.search(ln)) else 0 for rx in _NUM_RX.values()]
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
    for key in ('hrs', 'tmd', 'wd'):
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


def _first_uuid(f):
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            m = re.search(r'"uuid":"([^"]+)"', fh.readline())
        return m.group(1) if m else ''
    except OSError:
        return ''


def usage_copy_ids(path, cache):
    """Return sibling message ids duplicated inside a resumed subagent transcript so they are not double-counted."""
    if not cache or not re.search(r'[\\/]subagents[\\/]', path):
        return []
    root = _first_uuid(path)
    if not root:
        return []
    out = []
    for sib in sorted(glob.glob(osp.join(glob.escape(osp.dirname(path)), '*.jsonl'))):
        if sib == path or sib not in cache or _first_uuid(sib) != root:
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
    """tm = seconds [model, build, ci, browser, other tool, waiting]; tmd the same per day."""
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
    if rec.get('tmd') is not None:
        dk = t.astimezone().strftime('%Y-%m-%d')
        d6 = rec['tmd'].get(dk) or [0] * 6
        was6 = rec.get('tm') or [0] * 6
        rec['tmd'][dk] = [_f(d6[i]) + tm[i] - _f(was6[i]) for i in range(6)]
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
        print(_dump(u))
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
    if [x for x in unp if x.get('only')]:
        s += f"; tokens only (no list price kept): {', '.join(f"{x['model']} {_num(x['tok'])} tokens" for x in unp if x.get('only'))}"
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
            got = host.invoke('mr.list', {'repo': host.host_project(rp, raw=True), 'state': 'merged', 'author_username': hu, 'updated_after': _stamp(cut), 'per_page': 100}) or []
        except Exception:
            err, got = True, []
        for m in _l(got):
            if not isinstance(m, dict) or not m.get('iid') or not m.get('merged_at'):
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


def run_shown_row(run, subject=''):
    """Resolve `(run, id, topic, role)` from the run's newest launch record or fallback subject."""
    if _LAUNCH['recs'] is None or time.time() - _LAUNCH['at'] > 30:
        _LAUNCH['at'] = time.time()
        _LAUNCH['recs'] = sorted(read_json_files(paths.kit_path('launches'), 'self-*.json'), key=lambda r: parse_at(r.get('at')) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    rs = [r for r in _LAUNCH['recs'] if str(r.get('run')) == run or (r.get('runDir') and osp.basename(str(r['runDir'])) == run)]
    r = rs[-1] if rs else {}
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
    print(_dump(o) if json_ else f"run {run}: spent {o['spent']} ({o['agents']} board agents, no workflow: no cap)")
    return 0


def step_empty(r):
    """Return True if a step result contains no fields besides `ok` or only blank values."""
    if not isinstance(r, dict):
        return False
    return not [k for k, v in r.items() if k != 'ok' and v is not None and (not isinstance(v, str) or v.strip())]


# ok=false, no error and no error line is no failed step (owner 2026-12-09): a wait slice (decide PENDING, a new ask, envy / pokey
# WAITING), or, on its own step type, a probe's 'no' (decide check NO-WORD; release: every line 'no lease held') or a success (RECORDED)
STEP_FAIL_LINE = r'(?m)\b(FAILED|ERROR|REFUSED|MISMATCH|MISSING|Traceback)\b|^\s*error\b'
STEP_NOT_FAILED = (('wait', None, r'(?m)^\s*(PENDING \S+|DECISION \S+ pending\b|WAITING\b)'),
                   ('wait', ('none-word',), r'(?m)^\s*NO-WORD id \S+ .*: no answered record'),   # the cited decision is still open
                   ('wait', ('spike',), r'(?i)\A(?:[^\n]*(?:(?<!not )\banswered\b|\b(?:owner|decide|decision)\b[^\n]*\bdec-[\w-]+)[^\n]*(?:\n|\Z))+\s*\Z'),   # buildy spike: every open one waits on a decide id
                   ('pass', ('none-word',), r'(?m)^\s*NO-WORD (?!id\b)'),   # NO-WORD id <id> answered otherwise: refused, a real failure
                   ('pass', ('release',), r'\A(\s*[\w.-]+: no lease held\b[^\n]*(\n|\Z))+\s*\Z'),
                   ('wait', ('record-args',), r'(?m)^\s*LIVE (?:BEHIND )?\S+'),   # the live clone lags: deferred, relaunch once it is pulled (no runs live), no failure
                   ('pass', ('record-args', 'rule-waiver'), r'(?m)^\s*RECORDED \S+'))


def step_outcome(r, typ=''):
    """Return a workflow step's result from its structured output: wait | pass | fail | empty. typ: the step type (label head)."""
    out, typ = str(r.get('output') or ''), re.sub(r'-(retry|verify)$', '', str(typ))
    if r.get('ok') is False and not r.get('error') and not re.search(STEP_FAIL_LINE, out):
        hit = next((k for k, types, rx in STEP_NOT_FAILED if (not types or typ in types) and re.search(rx, out)), '')
        if hit:
            return hit
    return 'fail' if r.get('error') or r.get('ok') is False else 'empty' if step_empty(r) else 'pass'


def failed_end(f, tail=65536):
    """A failed agent's last words from its transcript tail (the harness's error, e.g. 'Not logged in', or a person's interrupt); ''."""
    try:
        with open(f, 'rb') as fh:
            fh.seek(max(0, os.path.getsize(f) - tail))
            lines = fh.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return ''
    for ln in reversed(lines):
        with contextlib.suppress(ValueError, AttributeError, TypeError):
            d = json.loads(ln)
            if d.get('type') not in ('assistant', 'user'):   # api-request-blob rows hold the system prompt
                continue
            c = (d.get('message') or {}).get('content')
            t = c if isinstance(c, str) else ' '.join(str(x.get('text') or '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')
            if t.strip():
                return re.sub(r'\s+', ' ', t).strip()
    return ''


def launch_keys(launch, run, fnv, wc):
    """Launch-record files of a folder known by its RECORDED line: same run and fnv, written by 30 min after the folder was made (a later
    same-args launch rewrites the file: no longer this folder's)."""
    return [str(x['_file']) for x in launch if x.get('_file') and str(x.get('fnv')).lower() == str(fnv).lower() and str(x.get('run')).lower() == str(run).lower()
            and (parse_at(x.get('at')) or wc) <= wc + datetime.timedelta(minutes=30)]


def run_launches(runs):
    """Workflow folders -> one list per launch (owner 2026-12-18: a run name is reused across launches): by start, a folder joins a group
    of its name only when it shares a launch record (`_lk`) or resumes it (`_rs`: the `.resume.md` brief's stem, a folder id or the run
    name: its group, else the name's last); keys popped."""
    by_name, out = {}, []
    for r in sorted(runs, key=lambda r: str(r['started'])):
        lk, stem = set(r.pop('_lk', None) or []), paths.slug(str(r.pop('_rs', '') or '')).lower()
        gs = by_name.setdefault(str(r['run']), [])
        hit = next((g for g in gs if lk & g[0]), None) or (stem and (next((g for g in gs if stem in {paths.slug(x['id']).lower() for x in g[1]}), None) or (gs or [None])[-1]))
        if hit:
            hit[0] |= lk
            hit[1].append(r)
            continue
        gs.append([lk, [r]])
        out.append(gs[-1][1])
    return out


def retried_ok(rs):
    """A failed try whose retry or later round of the same step passed is no failed step (owner 2026-12-09): result pass (a later
    wait round only: wait), `retried` its error."""
    base = lambda s: re.sub(r'-retry(?=$|[:@~])|~(retry|wait)\d*|@(redo\d*|up)\b', '', str(s.get('label') or ''))
    for i, s in enumerate(rs):
        later = {x.get('result') for x in rs[i + 1:] if base(x) == base(s)}
        if s.get('result') == 'fail' and later & {'pass', 'wait'}:   # a later wait round: still waiting, no pass claimed
            s['result'], s['retried'], s['err'] = 'pass' if 'pass' in later else 'wait', str(s.get('err') or 'fail'), ''
    return rs


def merge_folders(g):
    """One run = one row: a resumed run's workflow folders (oldest first) merge; a retry that passed in a later folder clears the failure."""
    if len(g) == 1:
        return g[0]
    nw, ss = g[-1], retried_ok([s for r in g for s in r['steps']])
    sum_of = lambda p: int(sum(_f(r.get(p)) for r in g))
    mx = lambda p: sorted(str(r.get(p) or '') for r in g)[-1]
    cs0 = [r['cost'] for r in g if r.get('cost') is not None]
    return _with_split({'run': nw['run'], 'id': nw['id'], 'ids': [r['id'] for r in g], 'resumed': len(g) - 1, 'label': nw['label'], 'topic': nw['topic'], 'mandate': nw['mandate'],
                        'qaName': nw['qaName'], 'tasks': list(dict.fromkeys(t for r in g for t in r['tasks'] if t)), 'mrAll': list(dict.fromkeys(m for r in g for m in r['mrAll'] if m)),
                        'kind': nw['kind'], 'started': g[0]['started'], 'status': nw['status'], 'state': nw['state'], 'lastAt': mx('lastAt'),
                        'cap': max(_i(r.get('cap')) for r in g), 'spent': max(_i(r.get('spent')) for r in g), 'tok': sum_of('tok'), 'cost': round(sum(cs0), 2) if cs0 else None,
                        'wall': sum_of('wall'), 'roles': _roles_line(ss), 'done': sum_of('done'), 'total': sum_of('total'),
                        'merged': len({m for s in ss for m in s.get('mrs') or [] if m}), 'items': max(_i(r.get('items')) for r in g), 'loop': sum_of('loop'), 'at': mx('at'), 'steps': ss}, ss)


# ---- pass: aggregate runs, steps, background agents, and coordinator sessions of the last `days` days
def _add(a, b, n):
    a, b = _l(a), _l(b)
    return [(_f(a[i]) if i < len(a) else 0.0) + (_f(b[i]) if i < len(b) else 0.0) for i in range(n)]


def _tok4(v):
    return _i(v[0]) + _i(v[1]) + _i(v[2]) + _i(v[3])


def _split_sums(ss):
    """The steps' split sums (runs, roles, sessions)."""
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


def _roles_line(ss):
    g = {}
    for s in ss:
        k = s.get('role') or ''
        g[k] = g.get(k, 0) + 1
    return ' · '.join(f"{k or 'step'} {n}" for k, n in sorted(g.items(), key=lambda kv: -kv[1]))


def get_usage(now=None, days=7, seconds=60.0):
    """Parse recent transcripts within a time budget (using cached offsets) and update usage cache and result."""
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
    stop = time.time() + seconds
    left, seen = [2 * 2 ** 30], {}
    day_keys = [(now - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    unp, mcost, ctx_day = {}, {}, {}

    def read(f):
        seen[f] = 1
        try:
            if time.time() < stop and left[0] > 0:
                cache[f] = update_context_file(f, update_usage_file(f, cache.get(f), left, cache), left)
            if osp.getsize(f) > _i((cache.get(f) or {}).get('off')) + 65536:
                _PARTIAL[0] = True
        except Exception:
            pass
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
                    hr[hd] = _add(hr.get(hd), hv[:4] + (hc if hc else [0, 0, 0, 0]), 8)
            tm_s = None
            if u.get('tmd'):
                tm_s = [0.0] * 6
                for k, dv in u['tmd'].items():
                    if str(k) in day_keys:
                        for i in range(6):
                            tm_s[i] += _f(_l(dv)[i])
            elif u.get('t0') and parse_at(u['t0']) and parse_at(u['t0']) >= since:
                tm_s = u.get('tm')
            tmv = [round(_f(x) / 60, 1) for x in tm_s] if u.get('tOk') and tm_s is not None else None
            o = {'run': '', 'wid': '', 'label': '', 'type': '', 'role': '', 'model': model, 'in': v[0], 'out': v[1], 'cr': v[2], 'cw': v[3], 'cw1': v[4], 'tok': tk, 'cost': cs, 'cs': c4,
                 'unp': ut, 'unpM': ', '.join(um), 'tm': tmv, 'act': round(sum(tmv), 1) if tmv else None, 'hrs': hr, 'min': mins(u), 'tools': _i(u.get('tools')), 'result': 'pass',
                 'round': 1, 'retry': 0, 'dayc': dc, 'bm': bm, 'at': '', 't0': str(u.get('t0') or ''), 'mrs': [], 'cx': context_summary(u.get('cx'), day_keys)}
            o.update(x)
            for dk, dv in ((u.get('cx') or {}).get('days') or {}).items():
                if dk not in day_keys:
                    continue
                dv = _l(dv)
                cd = ctx_day.setdefault(dk, {'v': [0.0] * 17, 'role': {}})
                for i in range(16):
                    cd['v'][i] += _f(dv[i] if i < len(dv) else 0)
                pk = _f(dv[16] if len(dv) > 16 else 0)
                cd['v'][16] = max(cd['v'][16], pk)
                rk = str(o.get('role') or 'agent')
                if pk > _f(cd['role'].get(rk)):
                    cd['role'][rk] = pk
            return o

        def at_of(u, f):
            t = parse_at((u or {}).get('t1'))
            return _stamp(t or _mtime(f))

        launch = read_json_files(paths.kit_path('launches'))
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
                for s in (x for x in ev if x.get('type') == 'started'):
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
                                      'min': st['min'], 'at': st['at']}, [st]))
        for k in [k for k in cache if k not in seen]:
            del cache[k]   # older than `days`: dropped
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
            day_rows.append({'day': dk, 'cx': {'add': cd['v'][0:8], 'car': cd['v'][8:16], 'pk': cd['v'][16], 'role': cd['role']} if cd else None, 'tok': tk, 'unp': du, 'unpM': ', '.join(dm),
                             'cost': round(sum(dc), 2) if dc else None, 'in': int(t8[0]), 'out': int(t8[1]), 'cr': int(t8[2]), 'cw': int(t8[3]),
                             'cs': [round(x, 4) for x in t8[4:8]] if dc else None, 'runs': len({s['run'] for s in ds if s.get('wid')}), 'merged': merged})
        mr_list = host_mrs['mrs'] if host_mrs else [{'ref': str(mr), 'day': _day(sx.get('at')), 'lead': None} for sx in wf for mr in sx.get('mrs') or [] if mr]
        mr_list = list({str(x['ref']): x for x in sorted(mr_list, key=lambda x: str(x['ref']))}.values())
        usage_out = {'at': _stamp(now), 'since': _stamp(since), 'partial': _PARTIAL[0], 'runs': sorted(runs, key=lambda r: str(r['at']), reverse=True),
                     'bg': sorted((_with_split({'session': g['session'], 'n': g['n'], 'tok': g['tok'], 'cost': round(g['cost'], 2) if g['cost'] is not None else None,
                                                'roles': ' · '.join(f'{k} {v}' for k, v in sorted(g['roles'].items(), key=lambda kv: -kv[1]))}, g['ss']) for g in bg.values()), key=lambda o: -o['tok']),
                     'coord': sorted(coord, key=lambda o: -o['tok']), 'modelCost': [{'k': k, 'v': round(v, 2)} for k, v in mcost.items()],
                     'unpriced': [{'model': k, 'tok': v} for k, v in sorted(unp.items(), key=lambda kv: -kv[1])], 'mrList': mr_list,
                     'merged': {'source': 'host', 'user': host_mrs['user'], 'n': len(host_mrs['mrs'])} if host_mrs else {'source': 'workflows', 'user': '', 'n': len({m for s in wf for m in s.get('mrs') or [] if m})},
                     'byType': grp('type'), 'byModel': by_mod(steps),
                     'byRole': [dict(r, models=by_mod([s for s in steps if s.get('role') == r['k']]), types=grp('type', [s for s in steps if s.get('role') == r['k']])) for r in grp('role')],
                     'rates': step_rates(ended, wf),
                     'days': day_rows,
                     'agentSteps': [{k: s.get(k) for k in ('tf', 'label', 'role', 'model', 'tool', 'tok', 'cost', 'in', 'out', 'cr', 'cw', 'cs', 'tm', 'act', 'min', 'hrs', 'at', 'cx')} for s in steps if s.get('type') == 'agent' and s.get('tf')]}
        # transcripts last written before today -> usage.cold.json (rewritten about once a day)
        today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        hot, cold = {}, {}
        for ck in sorted(cache):
            mt = _mtime(ck)
            (cold if mt and mt < today0 else hot)[ck] = cache[ck]
        with contextlib.suppress(Exception):
            jsonio.write_atomic(cf, _dump({'files': hot, 'host': host_mrs}))
            jsonio.write_atomic(cf_cold, _dump({'files': cold}))
            rf = re.sub(r'\.json$', '.result.json', cf)   # runs apart: 4.7 of 5.9 MB, mostly the same between passes (0.87 GB a day, 2026-12-08)
            write_runs(re.sub(r'\.json$', '.runs.json', rf), usage_out['runs'], today0)
            jsonio.write_atomic(rf, _dump({k: v for k, v in usage_out.items() if k != 'runs'}), volatile=r'^\{"at":"[^"]*","since":"[^"]*"')
        return usage_out
    finally:
        os.close(lkh)
        with contextlib.suppress(OSError):
            os.remove(lk)
        with contextlib.suppress(Exception):
            params.add_elapsed('usage.passSec', time.time() - t_pass, failed=_PARTIAL[0])
            params.add_obs('usage.lockStaleMinutes', (time.time() - t_pass) / 60)


def write_runs(f, runs, today0):
    """Runs last active before today0 -> <f>.cold (rewritten only when they change), the rest + their slots -> f (0.41 GB a day, 2026-12-09)."""
    cold_at = [i for i, x in enumerate(runs) if (parse_at(x.get('lastAt')) or today0) < today0]
    cold, skip = [runs[i] for i in cold_at], frozenset(cold_at)
    jsonio.write_atomic(re.sub(r'\.json$', '.cold.json', f), _dump({'runs': cold}))
    jsonio.write_atomic(f, _dump({'runs': [x for i, x in enumerate(runs) if i not in skip], 'coldAt': cold_at, 'coldIds': [x.get('id') for x in cold]}))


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


# ---- page: render Usage Trends tiles, day rows, spend heatmap, and run pages using page helper methods `h`
def format_usage_html(u, h, runs_only=False):
    """Build the rendered usage HTML fragments (`{runsN, nRunning, tpm, boardRuns, dayRuns, days, mrs, tiles, ocList, dayRows, spend, pages, usageN}`)."""
    if not u or not (u.get('days') or []):
        return {'runsN': None, 'tiles': '', 'dayRows': [], 'spend': '<p class=empty>No usage yet: bossy.py budget -Usage runs each sweep.</p>', 'pages': {}}
    e, n1, table, bar = h['e'], h['n1'], h['table'], h.get('bar')
    fold, when, task_a, mr_a, row_c = h.get('fold'), h.get('when'), h.get('task_a'), h.get('mr_a'), h.get('row_c')

    def tk(v):
        if v is None:
            return '—'
        v = _f(v)
        if v >= 1e9:
            return f'{n1(round(v / 1e9, 2))}B'
        if v >= 1e6:
            return f'{n1(v / 1e6)}M'
        if v >= 1e3:
            return f'{round(v / 1e3)}k'
        return str(int(v))

    def usd(v):
        return '—' if v is None else '$' + (f'{_f(v):,.0f}' if _f(v) >= 1000 else f'{_f(v):.2f}')

    def mn(v):
        return '—' if v is None else (f'{n1(_f(v) / 60)} h' if _f(v) >= 90 else f'{n1(v)} min')

    dy = [d for d in u['days'] if d]
    td, prev = dy[-1], dy[:-1]

    def avg(k):
        vs = [_f(d.get(k)) for d in prev if d.get(k) is not None]
        return sum(vs) / len(vs) if vs else None

    def ssum(k):
        vs = [_f(d.get(k)) for d in dy if d.get(k) is not None]
        return sum(vs) if vs else None

    runs = [r for r in u.get('runs') or [] if r]
    wf_tok, loop = sum(_f(r.get('tok')) for r in runs), sum(_f(r.get('loop')) for r in runs)
    merged, items, rt = sum(_i(r.get('merged')) for r in runs), sum(_i(r.get('items')) for r in runs), u.get('rates') or {}
    hm = u.get('merged') or {}
    on_host, unp = hm.get('source') == 'host', [x for x in u.get('unpriced') or [] if x]

    def pc(a, b):
        return round(100 * _f(a) / _f(b)) if _f(b) else None

    oc = [x for x in (['pass', _f(rt.get('n')) - _f(rt.get('empty')) - _f(rt.get('fail')) - _f(rt.get('stopped')), 'sage', 'pass'], ['empty', rt.get('empty'), 'watch', 'empty'],
                      ['failed', rt.get('fail'), 'act', 'fail'], ['stopped', rt.get('stopped'), 'slate', 'stopped'], ['running', rt.get('running'), 'mt', 'running'],
                      ['stuck', rt.get('stuck'), 'plum', 'stuck'], ['waited', rt.get('wait'), 'mt', 'wait']) if _f(x[1]) > 0]
    share_p = pc(loop, wf_tok) if wf_tok else None
    share_w = bool(wf_tok) and loop / wf_tok > 0.5
    tiles = (f"<div class='tl{' watch' if share_w else ''}' data-mk=review-share title='review + fix share: the review and fix steps' share of the workflow tokens (warn over 50%)'>"
             f"<b>{f'{n1(share_p)}<small>%</small>' if share_p is not None else '—'}</b><span>review + fix share</span></div>")
    for o in oc:
        tin = f"<b>{int(_f(o[1]))}</b><span><i style='background:var(--{o[2]})'></i>{o[0]} steps</span>"
        tiles += (f"<div class=tl title='{o[0]} steps in 7 days'>{tin}</div>" if o[3] == 'pass' else
                  f"<button type=button class='tl ocb' data-oc={o[3]} aria-pressed=false title='{o[0]} steps: open the list'>{tin}</button>")

    def per_mr(base, n):
        if not n:
            return None
        return {'tok': _f(base['tok']) / n, 'in': _f(base['in']) / n, 'out': _f(base['out']) / n, 'cr': _f(base['cr']) / n, 'cw': _f(base['cw']) / n,
                'cs': [_f(x) / n for x in base['cs']] if base.get('cs') is not None else None}

    def s7(xs):
        c = None
        for x in xs:
            if x.get('cs') is not None:
                c = _add(c, x['cs'], 4)
        return {k: sum(_f(x.get(k)) for x in xs) for k in ('tok', 'in', 'out', 'cr', 'cw')} | {'cs': c}

    def tpm_t(lbl, o, tip):
        t = f'{lbl}: {tip}' + (f"\n{split_tip(o, 'per MR:')}" if o else '')
        return f"<div class=tl data-mk=tokens-per-mr title='{e(t)}'><b>{f'{tk(o['out'])}<small>out</small>' if o else '—'}</b><span>{e(lbl)}</span></div>"

    if on_host:
        hn = _i(hm.get('n'))
        tpm = tpm_t('tokens per merged MR', per_mr(s7(dy), hn), f"{hn} MR(s) merged on the git host by {hm.get('user')} · {merged} by workflows · {items} item(s), 7 days")
    else:
        tpm = tpm_t('tokens per workflow MR', per_mr(s7(runs), merged), f'{merged} MR(s) merged by workflows (no git-host login) · {items} item(s), 7 days')
    roles = sorted((r for r in u.get('byRole') or [] if r), key=lambda r: -_f(r.get('sum')))
    r_all = sum(_f(r.get('sum')) for r in roles)
    top = roles[0] if roles else None
    spend = None
    from bossy.lib import supervise_stats
    if not runs_only:
        heat = supervise_stats.format_metric_heat
        mdl = sorted((m for m in u.get('byModel') or [] if m), key=lambda m: -_f(m.get('sum')))[:3]
        w_by = waste_role_cells(waste_items(context_steps(u)))
        sp_rows = []
        for r0 in roles:
            mt = sum(_f(m.get('sum')) for m in r0.get('models') or [] if m)
            msh = [round(100 * sum(_f(m.get('sum')) for m in r0.get('models') or [] if str(m.get('k')) == str(md['k'])) / mt) if mt else 0 for md in mdl]
            tok0 = {k: r0.get(k) for k in ('cost', 'in', 'out', 'cr', 'cw', 'cs')} | {'tok': r0.get('sum')}
            tim0 = {'min': None if _i(r0.get('tmN')) else r0.get('avgMin'), 'tm': [_f(x) / _i(r0['tmN']) for x in r0.get('tm') or []] if _i(r0.get('tmN')) else None, 'tmN': 1}
            cxc = context_role_cells(r0, tk)
            wsc = w_by.get(str(r0['k'])) or {'v': [0, 0, 0], 'tx': ['', '', ''], 'tips': ['none', 'none', 'none'], 'ignored': ''}
            w_tone = ['warn' if wsc['v'][0] else '', 'act' if wsc['v'][1] else '', '']
            types = ' · '.join(f"{t['k']} {t['n']} steps, avg {tk(t['avg'])}" for t in r0.get('types') or [] if t)
            title = f"{r0['k']}: {types}" + (f"\n{context_tip(r0['cx'])}" if r0.get('cx') and _i(r0['cx'].get('n')) else '') + (f"\nwaste ignored:\n{wsc['ignored']}" if wsc.get('ignored') else '')
            t3 = (f"{mn(r0.get('avgMin'))}, avg of {r0['n']} steps: active time" + (f", wall clock for the {r0['wallN']} without a split" if _i(r0.get('wallN')) else '')
                  + (f"; the cell: the {r0['tmN']} with one\n{split_tip({'tm': tim0['tm']})}" if _i(r0.get('tmN')) else ''))
            t4 = f"{mn(r0.get('p90Min'))}, p90 of {r0['n']} steps (active time" + (f"; wall clock for {r0['wallN']}" if _i(r0.get('wallN')) else '') + ')'
            sp_rows.append({'n': str(r0['k']), 'sub': f"{cxc['ag']} agent{'s' if cxc['ag'] != 1 else ''}" if cxc['ag'] else None, 'title': title,
                            'v': [_f(r0['n']), _f(r0['sum']), 100 * _f(r0['sum']) / r_all if r_all else 0, _f(r0.get('avgMin')), _f(r0.get('p90Min'))] + [float(x) for x in msh] + cxc['v'] + wsc['v'],
                            'sk': ['', 'tc', '', 'time', ''], 'so': [None, tok0, None, tim0, None], 'tone': [None] * (5 + len(mdl) + 11) + w_tone,
                            'tips': ['', '', '', t3, t4] + ['' for _ in mdl] + cxc['tips'] + wsc['tips'],
                            'tx': [str(r0['n']), tk(r0['sum']), f"{_num(pc(r0['sum'], r_all))}%", mn(r0.get('avgMin')), mn(r0.get('p90Min'))] + [f'{x}%' if x else '' for x in msh] + cxc['tx'] + wsc['tx']})
        cols = ['steps', 'tokens · est. cost', 'share', 'avg time', 'P90 time'] + [re.sub('^claude-', '', str(m['k'])) for m in mdl] + ['avg start', 'avg peak', 'start / peak'] + [c[1] for c in CTX_CATS] + ['fixable', 'open', 'fixed']
        groups = [g for g in (['Spend', 5], ['Model mix', len(mdl)], ['Context', 11], ['Waste', 3]) if g[1]]
        np_ = f" · not priced: {', '.join(f'{x['model']} {tk(x['tok'])}' for x in unp)}" if unp else ''
        info = ('a column shaded by its peak (a split cell: each tile by its type\'s peak, named in the column head) · Spend: time = active (model + tools + waiting), wall clock where no split is recorded · '
                'Model mix: each model\'s share of the role\'s tokens · Context: start = the first model call\'s context (the instruction load), peak = the largest call, the source columns: each source\'s share of the tokens re-sent with every call '
                f'(bossy.py usage -Context -Type <role>) · Waste: {waste_legend()} · hover a role for its step types and context{np_}')
        inner = heat(sp_rows, cols, 'role · metric', 'spend-role', groups) + legend(f"shade = column peak · amber fixable · red open · {context_legend()}{' · some not priced' if unp else ''}", info)
        extra = f"<span class=fsm>top: {e(top['k'])}, {_num(pc(top['sum'], r_all))}% of the tokens</span>" if top else ''
        spend = fold('u-spend', 'Per role', len(roles), tag='h4', cls='sub st uc ur', extra=extra, inner=inner)

    def step_rows(ss):
        out = []
        for s in ss:
            tip = split_tip(s, str(s.get('label') or ''))
            chip = {'pass': 's-act', 'running': 's-fin', 'stuck': 's-stuck', 'fail': 's-stuck'}.get(s.get('result'), 's-oth')
            out.append([s.get('label'), s.get('role'), re.sub('^claude-', '', str(s.get('model') or '')), {'h': split_cell(s, 'tc', tip)},
                        {'h': split_cell(s, 'time', split_tip({k: s.get(k) for k in ('tm', 'tmN', 'min')}))}, s.get('tools'),
                        {'h': f"<span class='chip {chip}'>{e(s.get('result'))}</span>"}, f"{s.get('round')}{f' · retry {s['retry']}' if s.get('retry') else ''}"])
        return out

    def kind_of(r):
        if r.get('kind'):
            return str(r['kind'])
        if re.fullmatch(r'(kitty \d+( · )?)+', str(r.get('roles') or '')):
            return 'kit'
        return 'test' if 'checky' in str(r.get('roles') or '') else 'build'

    resumed = {str(r['id']) for r in runs if _i(r.get('resumed'))}

    def seg_bar(r):
        tot = max(1, _i(r.get('total')))
        ps = [(k, c, n) for k, c in (('pass', 'sage'), ('empty', 'watch'), ('fail', 'act'), ('running', 'slate'), ('stuck', 'plum'), ('stopped', 'mt'), ('wait', 'mt'))
              if (n := len([s for s in r.get('steps') or [] if s.get('result') == k]))]
        tt = e(' · '.join(f'{k} {n}' for k, _, n in ps))
        segs = ''.join("<i class=" + c + " style='width:" + str(n1(100 * n / tot)) + "%'></i>" for _, c, n in ps)
        return f"<span class='bar sb3' title='{tt}'>{segs}</span><span class=bl>{r.get('done')}/{r.get('total')} steps</span>"

    lb_of = lambda r: r['label'] if str(r.get('label') or '').strip() else r['run']
    page_of = lambda r: f"supervise-runs/{urllib_quote(str(r['id']))}.html"

    def head(r):
        bp = _f(r.get('spent')) / _f(r['cap']) if r.get('cap') else 0
        t = e(f"{r['run']} · {r['id']}" + (f"\n{r['mandate']}" if r.get('mandate') else ''))
        s = (f"<span class=gn0 title='{t}'>{e(lb_of(r))}</span><span class='chip k-{e(kind_of(r))}'>{e(kind_of(r))}</span>" + ("<span class='chip s-oth'>resumed</span>" if str(r['id']) in resumed else '')
             + ("<span class='chip s-act'>running</span>" if r.get('status') == 'running' else '') + seg_bar(r))
        s += split_cell(r, 'tc', split_tip(r)) + split_cell(r, 'time', split_tip({k: r.get(k) for k in ('tm', 'tmN', 'tmAll', 'wall')}))
        if _i(r.get('merged')):
            s += f"<span class='chip s-act'>{r['merged']} merged</span>"
        if r.get('cap') and (r.get('status') == 'running' or bp >= 0.8) and bar:
            s += bar(_f(r.get('spent')), _f(r['cap']), f"budget {tk(r.get('spent'))} of {tk(r['cap'])}", 'watch' if bp >= 0.8 else '')
        return s

    ix = [t for t in read_json_files(paths.kit_path('tasks')) if t.get('envRuns')]

    def res_of(r):
        out = []
        if kind_of(r) == 'test':
            from bossy.lib import outcomes
            q = outcomes.run_qa(r, ix)
            if q:
                tip = e(f"tasks: {len(q.get('closed') or [])} closed · {len(q.get('failed') or [])} failed testing · {len(q.get('untested') or [])} untested")
                cl = 's-stuck' if q.get('fail') else 's-oth' if q.get('nt') else 's-act'
                out.append(f"<span class='chip {cl}' data-tip='{tip}'>checks: {q.get('pass')} pass · {q.get('fail')} fail{f' · {q['nt']} not tested' if q.get('nt') else ''}</span>")
            else:
                out.append("<span class='chip s-oth'>no QA result recorded</span>")
        if _i(r.get('merged')):
            out.append(f"<span class='chip s-act'>{r['merged']} MR(s) merged</span>")
        bad = [s for s in r.get('steps') or [] if s.get('result') in ('fail', 'empty', 'stopped', 'stuck')]
        if bad:
            out.append(f"<span class='chip s-oth' data-tip='{e(chr(10).join(f'{s.get('label')}: {s.get('result')}' for s in bad))}'>{len(bad)} step(s) errored</span>")
        return ''.join(out)

    def links_of(r):
        ts = [t for t in r.get('tasks') or [] if t]
        ms = []
        from _kit.host import mr_link as ml
        for m in list(r.get('mrAll') or []) + [x for s in r.get('steps') or [] for x in s.get('mrs') or []]:
            if not m:
                continue
            try:
                lk = ml(m) or {}
            except Exception:
                lk = {}
            v = lk.get('url') or lk.get('text') or m
            if v not in ms:
                ms.append(v)
        if not ts and not ms:
            return ''
        return f"<span class=lks>{' '.join([task_a(t) for t in ts] + [mr_a(m) for m in ms])}</span>"

    dev_runs = [r for r in runs if kind_of(r) != 'kit']
    day_of = lambda r: _day(r.get('started') or r.get('at'))
    shown = sorted((r for r in dev_runs if r.get('status') != 'running'), key=lambda r: str(r.get('at')), reverse=True)[:25]

    def step_tbl(r):
        def mk():
            t = table(['Step', 'Role', '~Model', 'Tokens · cost', 'Time', '~Tools', 'Result', '~Round'], step_rows(sorted(r.get('steps') or [], key=lambda s: -_f(s.get('tok')))))
            return re.sub(r'<button type=button class=sa[^>]*>[^<]*</button>', '', t.replace("<tr class='f more'>", '<tr class=f>'))
        if not row_c or r.get('status') == 'running':
            return mk()
        from bossy.lib import dash_live
        get_row, add_row = dash_live.dash_row, dash_live.add_dash_row
        sk = f"steps|usage.py:{STEP_TABLE_VERSION}|{_dump(r.get('steps') or [])}"
        sh = get_row(row_c, sk)
        return add_row(row_c, sk, mk()) if sh is None else sh

    pages = {}
    for r in [r for r in dev_runs if r.get('status') == 'running'] + shown:
        lk = links_of(r)
        pages[str(r['id'])] = (f"<div class='ru'><div class=rh>{head(r)}{res_of(r) if r.get('status') != 'running' else ''}</div></div>"
                               + (f'<p class=rpl>Tasks and MRs: {lk}</p>' if lk else '') + f"<div class='sy rst'>{step_tbl(r)}</div>"
                               + legend(split_legend(), 'tokens · cost: a tile per type (its cost below) and the total · time: model, tools, waiting (active) and the total = elapsed (wall clock) · hover a cell for every type'))
    oc_why = {'wait': 'waits on', 'stopped': 'stopped at', 'stuck': 'stuck at', 'fail': 'failed at', 'empty': 'empty answer from', 'running': 'running'}
    oc_list = None
    if not runs_only and when:
        parts = []
        try:   # the list opens on its steps by failure type (owner 2026-12-05): the tile's count, grouped; the agents' action per type stays in learny prep
            from bossy.lib import outcomes
            fgs = outcomes.step_failure_groups(runs)
        except Exception:
            fgs = None
        for o in (o for o in oc if o[3] != 'pass'):
            ok = o[3]
            ft = [[g['sig'], str(g['n']), g['kinds'], g['roles'], g['repos'], g['example']] for g in fgs or [] if g['result'] == ok]
            by_type = (table(['Failure type', 'Steps', 'Step kinds', 'Agents', 'Repos', 'Latest'], ft) if ft else
                       '<p class=m>By failure type: unknown (the grouping failed)</p>' if fgs is None and ok in ('fail', 'stopped', 'wait') else '')
            ss = [(r, s) for r in runs for s in r.get('steps') or [] if s and str(s.get('result')) == ok]
            ss = sorted(ss, key=lambda x: -_f(x[1].get('min'))) if ok in ('stopped', 'wait') else sorted(ss, key=lambda x: str(x[1].get('at')), reverse=True)
            oc_r = []
            for r, s in ss:
                sl, tp = str(s.get('label') or ''), str(s.get('type') or '')
                run_c = (f"<a class=rk href='{page_of(r)}' data-dw='{e(f'Run {lb_of(r)}')}'>{e(lb_of(r))}</a>" if str(r['id']) in pages else
                         f"{e(lb_of(r))} <code class=cp title='Click to copy'>bossy.py report -Run {e(r['run'])}</code>")
                oc_r.append([{'h': run_c + (" <span class='chip s-act'>live</span>" if ok == 'running' and r.get('status') == 'running' else '')}, str(s.get('role') or ''),
                             {'h': ' '.join(task_a(t) for t in r.get('tasks') or [] if t)}, sl, {'h': when(s.get('t0') or s.get('at'))}, mn(s.get('min')),
                             f"{oc_why[ok]} {f'{tp} ({sl.split(':', 1)[1]})' if ':' in sl else tp}"])
            parts.append(f"<div class=ocl data-ocl={ok}>{by_type}{table(['Run', 'Agent', 'Task', 'Step', 'Since', 'How long', 'Why'], oc_r)}</div>")
        oc_list = ''.join(parts)
    b_all = board_runs(parse_at(u.get('since')) or (util.now() - datetime.timedelta(days=7)), u)   # param-ok: get_usage's days default
    b_runs = b_all   # kit runs count too: the header, Runs started and the Runs map's kind chips are one count
    by_day = {}
    for r in runs + b_runs:
        dk = day_of(r)
        if dk:
            by_day.setdefault(dk, []).append(r)
    c_avg, t_avg, ud = avg('cost'), avg('tok'), [str(d['day']) for d in dy]
    np2 = f" + {', '.join(f'{tk(x['tok'])} not priced ({x['model']})' for x in unp)}" if unp else ''
    u_rows = [{'n': 'Est. cost', 'mk': 'cost-day', 'title': f"est. cost per day (budget.prices); 7 d: sum{f' · avg of the 6 days before today {usd(c_avg)}' if c_avg is not None else ''}{np2}",
               'v': [None if d.get('cost') is None else _f(d['cost']) for d in dy], 'fmt': lambda v: '$' + _num(round(_f(v))), 't': usd(ssum('cost')), 'cls': 'ws', 'keep': True, 'sk': 'cost', 'so': dy,
               'tips': [f'\n{split_tip(d)}' for d in dy]},
              {'n': 'tokens', 'mk': 'tokens-day', 'title': f"tokens per day, all agents; 7 d: sum{f' · avg of the 6 days before today {tk(t_avg)}' if t_avg is not None else ''}",
               'v': [None if d.get('tok') is None else _f(d['tok']) for d in dy], 'fmt': tk, 't': tk(ssum('tok')), 'keep': True, 'sk': 'tokens', 'so': dy, 'tips': [f'\n{split_tip(d)}' for d in dy]}]

    def cx_t(d):
        if not d.get('cx'):
            return 'no context record'
        c8, a8 = _l(d['cx'].get('car')), _l(d['cx'].get('add'))
        ct = max(1.0, sum(_f(x) for x in c8))
        return f"\ncarried {tk(ct)} · added {tk(sum(_f(x) for x in a8))}\n" + '\n'.join(f'{CTX_CATS[i][1]} {tk(c8[i])} ({round(100 * _f(c8[i]) / ct)}%)' for i in range(8))

    def cx_r(d):
        rp = (d.get('cx') or {}).get('role')
        if not rp:
            return ''
        return '\n' + ' · '.join(f'{k} {tk(v)}' for k, v in sorted(((str(k), _f(v)) for k, v in rp.items()), key=lambda kv: -kv[1]))

    cx_days = [d for d in dy if d.get('cx')]
    u_rows += [{'n': 'Context mix', 'mk': 'context-mix-day', 'gl': True, 'title': 'tokens re-sent in context per day (each call carries what is in context), the bar: its sources (hover a day; bossy.py usage -Context)',
                'v': [sum(_f(x) for x in d['cx']['car']) if d.get('cx') else None for d in dy], 'fmt': tk, 't': tk(sum(_f(x) for d in cx_days for x in d['cx']['car'])),
                'sb': [context_gradient(d['cx']['car']) if d.get('cx') else '' for d in dy], 'tips': [cx_t(d) for d in dy]},
               {'n': 'Peak context', 'mk': 'context-peak-day', 'title': 'the largest context of one model call that day; 7 d: the highest', 'v': [_f(d['cx']['pk']) if d.get('cx') else None for d in dy],
                'fmt': tk, 't': tk(max([_f(d['cx']['pk']) for d in cx_days] + [0.0])), 'tips': [f"{tk(d['cx']['pk'])}{cx_r(d)}" if d.get('cx') else 'no context record' for d in dy]}]
    for dr in u_rows:
        dr['d'] = ud
    u_out = 0.0
    for d in dy:
        sp = split_parts(d, 'tokens')
        if sp['ok']:
            u_out += sum(_f(p['v']) for p in sp['p4'] if p['k'] == 'out')
    u_ex = ' · '.join(x for x in (f'output tokens {tk(u_out)} in 7 d' if u_out else '', f"top: {top['k']} {_num(pc(top['sum'], r_all))}%" if top and r_all else '') if x)
    u_rows = [{'hd': 'Usage', 'g': 'usage', 'ex': e(u_ex), 'pick': [{'l': 'output tokens', 'mk': ['tokens-day'], 'part': 'out', 'fmt': tk},
                                                                    {'l': 'cost', 'mk': ['cost-day'], 'fmt': lambda v: '$' + _num(round(_f(v)))}]}] + u_rows
    n_running = len([r for r in runs if r.get('status') == 'running']) + len([r for r in b_runs if r.get('live')])
    n_ended = len(runs) + len(b_runs) - n_running
    return {'runsN': f'{n_ended} ended in 7 days' if n_ended else 0, 'nRunning': n_running, 'tpm': tpm, 'boardRuns': b_all, 'dayRuns': by_day, 'days': dy,
            'mrs': [m for m in u.get('mrList') or [] if m], 'tiles': tiles, 'ocList': oc_list, 'dayRows': u_rows, 'spend': spend, 'pages': pages, 'usageN': f"{tk(td.get('tok'))} tokens today"}


STEP_TABLE_VERSION = 1   # bump when step_rows / split cells change: the dash row cache keys on it (ps1 keyed on the code text)


def urllib_quote(s):
    import urllib.parse
    return urllib.parse.quote(s, safe='')


# ---- context: what fills each agent's context per model call (tokens = UTF-8 bytes / 4)
CTX_CATS = [('ki', 'kit instructions'), ('ti', 'task input'), ('cd', 'code reads'), ('kd', 'kit data'), ('bt', 'build + test output'), ('ot', 'other tool output'), ('wd', 'web + docs'), ('mo', 'model output')]
_CTX_P = {}
_CTX_DEF = {'imageTokens': 1600, 'compactMinTokens': 50000, 'compactDrop': 0.5, 'bigResultTokens': 8000, 'logTokens': 4000}


def context_param(key):
    """Read a `usage.context.<key>` setting once per process."""
    if key not in _CTX_P:
        _CTX_P[key] = fparam(f'usage.context.{key}', _CTX_DEF.get(key, 0))
    return _CTX_P[key]


def new_context_rec():
    return {'v': 3, 'off': 0, 'n': 0, 's0': 0, 'pk': 0, 'sum': 0, 'last': 0, 'cmp': 0, 'ho': 0, 'cut': 0, 'kpk': 0, 'lastId': '', 'lastOut': 0, 'add': [0] * 8, 'car': [0] * 8,
            'live': [0.0] * 8, 'pend': {}, 'q': [], 'rd': {}, 'rmax': [0, ''], 'w': [0] * 6, 'top': [], 'days': {}}


def context_cat(name, key):
    """Categorize a context item index (0 kit instructions · 1 task input · 2 code reads · 3 kit data · 4 build + test · 5 other tool · 6 web + docs)."""
    if re.match(r'^(Skill|skill)$', name):
        return 0
    if re.search(r'(?i)^(WebFetch|WebSearch)$|^mcp__.*(doc|drive|gws|google)', name):
        return 6
    if re.match(r'(?i)^(Read|NotebookRead|Grep|Glob|LSP)$', name):
        return context_path_cat(key, 2)
    if re.match(r'(?i)^(Bash|PowerShell)$', name):
        return context_cmd_cat(key)
    return 5


def context_path_cat(p, else_):
    """Classify a file path into its context category based on kit, runtime, brief, and repo structure."""
    p = str(p or '').replace('\\', '/')
    task = bool(re.search(r'(?i)resume-[\w.-]+\.md$|/briefs?/|/contracts?[\w-]*\.(md|json)$|/lead-notes[\w.-]*\.md$|/guides/[^/]+\.md$|/mandate[\w.-]*\.(md|json)$', p))
    if re.search(r'(?i)[/-]\.claude(/|$)', p):
        if task:
            return 1
        if re.search(r'(?i)/\.(runtime|state)/|\.(jsonl?|log)$', p):
            return 3
        if re.search(r'(?i)\.md$', p):
            return 0
    elif task:
        return 1
    return else_


_TOOL_RX = (r'^(?:(?:pwsh|powershell)\S*(?:\s+-\w+)*\s+-c\w*\s+["\']?(?:&\s+)?|timeout\s+\S+\s+|cmd(?:\.exe)?\s+//?c\s+["\']?|(?:ba|z)?sh\s+-l?c\s+["\']?|env\s+(?:\w+=\S*\s+)*|sudo\s+|xvfb-run\s+(?:-\S+\s+)*|time\s+)*'   # ref-ok: product build wrappers in any shell
            r'(?:(?:npx(?:\s+-\S+)*|yarn(?:\s+workspace\s+\S+)?|pnpm(?:\s+exec)?|npm\s+exec|py(?:thon\S*)?(?:\s+-X\s+\S+)?\s+-m|node)\s+)?["\']?(?:\S*[\\/])?(?:mvnw?|mvnd|gradlew?|cypress|pytest|jest|vitest|tsc|py_compile)(?:\.cmd|\.bat|\.js)?["\']?(?:\s|$)')
_BOUNDED = re.compile(r'(?i)\|\s*(tail|head|wc)\b|\|\s*Select-Object\b[^|]*-(First|Last)\b|\|\s*(grep|findstr|Select-String)\s+(?!-v\b)|(?:(?<![\d&>])|(?<=\s1)|(?<=&))>>?\s*(?!&)\S|\bpy_compile\b|\bnode\s+--check\b')   # a build part that cannot paste its full log
_FILED = re.compile(r'(?:^|[^\d&>])&?>>?\s*([^\s&|;>]+)')   # the file a build part writes its output to


def context_cmd_cat(c):
    """Classify a shell command into its context category (matching executed build tools, never operands)."""
    c = str(c or '')
    c1 = re.sub(r'(?i)^\s*cd\s+\S+\s*(&&|;)\s*', '', c)
    c1 = re.sub(r'^\s*(export\s+)?((\w+=\S*)\s+)+', '', c1)
    c1 = re.sub(r'(?i)^\s*(ba|z)?sh\s+-\w*c\s+', '', c1)
    c1 = re.sub(r'^["\']', '', c1)
    if re.match(r'(?i)^(cat|head|tail|sed\s+-n|grep|rg|wc|nl|less|Get-Content|Select-String|git\s+(grep|show|blame))\b', c1) and not re.search(r'&&|;|\|\|', c1):
        return context_path_cat(c1, 2)
    if re.match(r'(?i)^(git|glab|gh)\s', c1) and not re.search(r'&&|;|\|', c1):
        return 5
    segs = []
    for s in re.split(r'&&|\|\||;|\r?\n', c):
        s = re.sub(r'^\s*["\'(]*\s*', '', s)
        s = re.sub(r'(?i)^(?:(?:do|then|else|if|while|until|!)\s+)+', '', s)
        s = re.sub(r'(?i)^(?:(?:\w+=(?:"[^"]*"|\'[^\']*\'|\S*)|export\s+\S+)\s+)+', '', s)
        if _BOUNDED.search(s):
            f = _FILED.search(s)
            if f and f.group(1) != '/dev/null' and re.search(rf'(?i)\b(cat|type|Get-Content|awk\s+1)\s+\S*{re.escape(f.group(1))}(?![^;&|]*\|\s*(head|tail))', c):
                return 4   # the filed log is printed whole later in the call
            continue   # its output is cut or filed: a big result came from another part of the call (supervise 2026-12-09: 5 of 5 were)
        if not re.search(r'(?i)^(cd|cat|head|tail|sed|awk|grep|rg|wc|nl|less|ls|echo|printf|find|git|glab|gh|Get-Content|Select-String)\b|^$|^\w+=\S*\s*$', s):
            segs.append(s)
    run = ' ; '.join(segs)
    if re.search(r'(?i)crafty\.py\S*\s+check\b|\bpy(thon[\d.]*)?(\.exe)?["\']?(\s+-[\w.]+(\s+\w+)?)*\s+("[^"]*|\'[^\']*|\S*)kit_tests\.py|\b(yarn|npm|pnpm)\s+(run\s+)?(test|build|lint|e2e)|\bdotnet\s+(test|build)|\bng\s+(build|test|lint)\b|kitbag\.py\S*\s+(lint|ui-check|port)\b', run) or any(re.search('(?i)' + _TOOL_RX, s) for s in segs):
        return 4
    inst = r'(?i)note\s+inject|\b(SKILL|kit-admin|templates|AGENTS|CLAUDE)\.md'
    if re.search(inst, c):   # a chained call: its other steps decide (CTX-2: board join after note inject counted as instructions)
        rest = [s for s in re.split(r'&&|\|\||;|\r?\n', c) if not re.search(inst, s) and re.search(r'(bossy|crafty|kitbag|envy|devtools)\.py\S*\s+\w', s)]   # another kit verb only (revy: a quoted ; split python -c)
        return context_cmd_cat(' ; '.join(rest)) if rest else 0
    if re.search(r'(?i)resume-[\w.-]+\.md|[\\/]briefs?[\\/]|contracts?[\w-]*\.(md|json)|lead-notes', c):
        return 1
    if re.search(r'(?i)\bgws\b|devtools\.py\S*\s+doc\b', c):
        return 6
    if re.search(r'(?i)bossy\.py\S*\s+(board|supervise|audit|status|track|decide|launch|report|learn|health|budget|usage|param|shells|storage|recover)\b|crafty\.py\S*\s+(checkpoint|dir|gate)\b|kitbag\.py\S*\s+(audit|budget|state|cost|sections)\b|[\\/]\.(state|runtime)[\\/]', c):
        return 3
    if re.match(r'(?i)^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|head|tail|sed\s+-n|grep|rg|wc|nl|Get-Content|Select-String|git\s+(grep|show|blame))\b', c):
        return 2
    return 5


def context_tok(c):
    """text bytes / 4, an image usage.context.imageTokens."""
    if c is None:
        return 0.0
    if isinstance(c, str):
        return len(c.encode('utf-8')) / 4.0
    if isinstance(c, dict):
        if str(c.get('type')) == 'image':
            return context_param('imageTokens')
        return context_tok(c['text'] if c.get('text') is not None else c['content'] if c.get('content') is not None else c['output'] if c.get('output') is not None else '')
    if isinstance(c, list):
        return sum(context_tok(x) for x in c)
    return context_tok(str(c))


def _cx_day(cx, day):
    if day and cx['days'].get(day) is None:
        cx['days'][day] = [0] * 18
    return cx['days'].get(day) if day else None


def add_context_tok(cx, cat, tok, day):
    """Add token counts for a context category into overall, live, and daily buckets."""
    if tok <= 0 or cat < 0:
        return
    cx['live'][cat] = _f(cx['live'][cat]) + tok
    cx['add'][cat] = _i(cx['add'][cat]) + int(tok)
    dv = _cx_day(cx, day)
    if dv is not None:
        dv[cat] = _i(dv[cat]) + int(tok)


def add_context_call(cx, ctx, day):
    """Accumulate one assistant call's context size, compaction drops, and scaled mix."""
    if ctx <= 0:
        return
    lv = cx['live']
    rest = sum(_f(lv[i]) for i in range(1, 8))
    pre0 = -1
    if not _i(cx['n']):
        pre0 = _i(cx['add'][0])
        lv[0] = max(0.0, ctx - rest)
        cx['add'][0] = int(lv[0])
        cx['s0'] = int(ctx)
    elif not _i(cx['cut']) and _f(cx['last']) > context_param('compactMinTokens') and ctx < context_param('compactDrop') * _f(cx['last']):
        cx['cmp'] = _i(cx['cmp']) + 1
        lv[0] = min(_f(lv[0]), _f(cx['s0']))
    lv[0] = min(_f(lv[0]), ctx)
    rest = sum(_f(lv[i]) for i in range(1, 8))
    if rest > 0:
        f = (ctx - _f(lv[0])) / rest
        for i in range(1, 8):
            lv[i] = _f(lv[i]) * f
    else:
        lv[0] = ctx
    dv = _cx_day(cx, day)
    if pre0 >= 0 and dv is not None:
        dv[0] = _i(dv[0]) + _i(cx['add'][0]) - pre0
    for i in range(8):
        cx['car'][i] = _i(cx['car'][i]) + int(_f(lv[i]))
        if dv is not None:
            dv[8 + i] = _i(dv[8 + i]) + int(_f(lv[i]))
    if dv is not None and ctx > _f(dv[16]):
        dv[16] = int(ctx)
    if dv is not None and len(dv) > 17:
        dv[17] = _i(dv[17]) + 1
    if _f(lv[0]) > _f(cx['kpk']):
        cx['kpk'] = int(lv[0])
    cx['n'] = _i(cx['n']) + 1
    cx['sum'] = _i(cx['sum']) + int(ctx)
    cx['last'] = int(ctx)
    cx['cut'] = 0
    if ctx > _f(cx['pk']):
        cx['pk'] = int(ctx)


def reset_context_live(cx):
    """Reset live context breakdown upon a compaction marker while preserving initial load."""
    if not _i(cx['n']) or _i(cx['cut']):
        return
    cx['cmp'] = _i(cx['cmp']) + 1
    cx['cut'] = 1
    for i in range(1, 8):
        cx['live'][i] = 0.0
    cx['live'][0] = min(_f(cx['live'][0]), _f(cx['s0']))


def _mask(s):
    fn = getattr(log, 'mask', None)
    try:
        return str(fn(s)) if fn else s
    except Exception:
        return s


def add_context_result(cx, pend, tok, day, sig='', err=False):
    """Record a tool result's token count and detect context waste signals (`w`, `rmax`, `top`); a re-read = the same range with the same
    result (sig), as guard_client counts it: a re-shot screen or a grown file is new content, a failed Read (err) no read (supervise 2026-12-09)."""
    p = (str(pend or '').split('|', 2) + ['', '', ''])[:3]
    cat = int(p[0]) if re.fullmatch(r'\d', p[0]) else 5
    tool, rk = p[1], p[2]
    is_read = bool(re.match(r'^(Read|NotebookRead)$', tool))
    key = re.sub(r'#L[^#]*$', '', rk) if is_read else rk
    add_context_tok(cx, cat, tok, day)
    w = cx['w']
    if key and is_read and not err:
        k = rk.lower().replace('\\', '/') + (f'|{sig}' if sig else '')
        if k in cx['rd'] or len(cx['rd']) < 1000:
            c = 1 + _i(cx['rd'].get(k))
            cx['rd'][k] = c
            if c >= 2:
                w[0] = _i(w[0]) + 1
                w[1] = _i(w[1]) + int(tok)
            if c > _i(_l(cx['rmax'])[0]):
                cx['rmax'] = [c, key.replace('\\', '/')]
    if tok > context_param('bigResultTokens'):
        w[2] = _i(w[2]) + 1
        w[3] = _i(w[3]) + int(tok)
    if cat == 4 and tok > context_param('logTokens'):
        w[4] = _i(w[4]) + 1
        w[5] = _i(w[5]) + int(tok)
    cm = re.sub(r'^((\w+=\S*)\s+)+', '', re.sub(r'\s+', ' ', key).strip())
    cm = re.sub(r'(?i)(\s-{1,2}(?:p|pw|pwd|passw\w*|password|u|user|token|secret|api-?key|auth)\s+)\S+', r'\1[redacted]', cm)
    cm = re.sub(r'(?i)(\s-u\s*[^\s:]+:)\S+', r'\1[redacted]', cm)
    lb = f"{tool} {_mask(cm) if re.match(r'^(Bash|PowerShell|run_command|shell\w*|exec_command)$', tool) else osp.basename(key.replace(chr(92), '/').rstrip('/'))}"
    if len(lb) > 160:
        sp = lb.rfind(' ', 0, 160)
        lb = lb[:sp if sp > 100 else 159] + ' …'
    cx['top'] = sorted(list(cx.get('top') or []) + [f'{int(tok)}|{cat}|{_mask(lb.strip())}'], key=lambda s: -_f(str(s).split('|')[0]))[:3]


def context_pend(name, inp):
    """Extract a tool call's pending descriptor `'cat|tool|key'` from a dict or JSON input."""
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {'command': inp}
    d = {str(k).lower(): v for k, v in inp.items()} if isinstance(inp, dict) else None

    def v(k):
        x = d.get(k)
        if isinstance(x, str) and x.startswith('"'):
            with contextlib.suppress(ValueError):
                x = json.loads(x)
        if isinstance(x, list):
            x = ' '.join(str(y) for y in x)
        return ('' if x is None else str(x)).strip('"').strip()

    key = ''
    if d is not None:
        for k in ('file_path', 'path', 'notebook_path', 'command', 'url', 'skill'):
            if k in d and v(k):
                key = v(k)
                break
    rg = ','.join(v(k) for k in ('offset', 'limit', 'pages')) if d is not None and re.match(r'^(Read|NotebookRead)$', name) else ''
    return f"{context_cat(name, key)}|{name}|{re.sub(r'[\r\n|]+', ' ', key)}{f'#L{rg}' if re.search(r'[^,]', rg or '') else ''}"


def context_segments(ln, id_key):
    """Size tool results between assistant call boundaries (estimating images via usage.context.imageTokens)."""
    stop = ln.find('"toolUseResult"')
    stop = len(ln) if stop < 0 else stop
    ms = [m for m in re.finditer(rf'"{id_key}":"([^"]+)"', ln) if m.start() < stop]
    img = [m for m in re.finditer(r'"type":"base64"[^}]*?"data":"[^"]*"', ln) if m.start() < stop] if '"base64"' in ln else []
    out = []
    for i, m in enumerate(ms):
        s0 = m.start()
        e = ms[i + 1].start() if i + 1 < len(ms) else stop
        im = [x for x in img if s0 < x.start() < e]
        out.append({'id': m.group(1), 'tok': max(0.0, (e - s0 - 60 - sum(len(x.group(0)) for x in im)) / 4.0) + len(im) * context_param('imageTokens')})
    return out


def step_context_line(cx, ln):
    """one Claude Code transcript line."""
    if len(ln) < 20 or '"type":"api-request' in ln:
        return
    ti = ln.find('"timestamp":"')
    day = ''
    if ti >= 0:
        te = ln.find('"', ti + 13)
        day = _day(ln[ti + 13:te])

    def parse():
        try:
            return json.loads(ln)
        except ValueError:
            return None

    if '"compact_boundary"' in ln and '"type":"system"' in ln:
        reset_context_live(cx)
        return
    if '"type":"assistant"' in ln and '"message"' in ln:
        o = parse()
        m = (o or {}).get('message') if isinstance(o, dict) else None
        if not isinstance(m, dict) or str(o.get('type')) != 'assistant':
            return
        u, mid = m.get('usage'), str(m.get('id') or '')
        if u and mid and mid != str(cx.get('lastId') or ''):
            add_context_call(cx, _f(u.get('input_tokens')) + _f(u.get('cache_read_input_tokens')) + _f(u.get('cache_creation_input_tokens')), day)
            cx['lastId'], cx['lastOut'] = mid, 0
        if u:
            d = _i(u.get('output_tokens')) - _i(cx.get('lastOut'))
            if d > 0:
                add_context_tok(cx, 7, d, day)
                cx['lastOut'] = _i(u.get('output_tokens'))
        for b in _l(m.get('content')):
            if isinstance(b, dict) and b.get('type') == 'tool_use':
                cx['pend'][str(b.get('id'))] = context_pend(str(b.get('name') or ''), b.get('input'))
        return
    if '"type":"user"' in ln and '"tool_use_id"' in ln:
        o = parse() if any(re.search(r'\|(Notebook)?Read\|', str(cx['pend'].get(i))) for i in re.findall(r'"tool_use_id":"([^"]+)"', ln)) else None   # a Read's result only
        bl = {str(b.get('tool_use_id')): b for b in _l(((o or {}).get('message') or {}).get('content')) if isinstance(b, dict)} if isinstance(o, dict) and isinstance(o.get('message'), dict) else {}
        for sg in context_segments(ln, 'tool_use_id'):
            pd = cx['pend'].pop(sg['id'], None)
            b = bl.get(sg['id']) or {}   # the parsed block: same body = same content, whatever its neighbours or key order
            add_context_result(cx, str(pd or ''), sg['tok'], day, hashlib.sha1(json.dumps(b.get('content'), sort_keys=True).encode('utf-8', 'replace')).hexdigest()[:12] if b else '', b.get('is_error') is True)
        return
    if '"type":"user"' in ln:
        o = parse()
        if not isinstance(o, dict) or str(o.get('type')) != 'user':
            return
        c = (o.get('message') or {}).get('content') if isinstance(o.get('message'), dict) else None
        if o.get('isCompactSummary'):
            reset_context_live(cx)
            add_context_tok(cx, 7, context_tok(c), day)
            return
        tx = c if isinstance(c, str) else ' '.join(str(x.get('text')) for x in _l(c) if isinstance(x, dict) and x.get('type') == 'text')
        cat = 0 if re.match(r'^\s*Base directory for this skill', tx) else 5 if o.get('isMeta') else 1
        if cat == 1 and not _i(cx['n']) and re.search(r'resume-[\w.-]+\.md', tx):
            cx['ho'] = 1
        add_context_tok(cx, cat, context_tok(c), day)
        return
    if '"type":"attachment"' in ln and _i(cx['n']):
        o = parse()
        a = (o or {}).get('attachment') if isinstance(o, dict) else None
        if not isinstance(a, dict):
            return
        at = str(a.get('type') or '')
        if at in ('instructions', 'nested_memory'):
            fs = a.get('files') or (a['content'] if isinstance(a.get('content'), dict) else {'path': str(a.get('path') or ''), 'content': str(a.get('content') or '')})
            for nf in _l(fs):
                if isinstance(nf, dict):
                    add_context_tok(cx, context_path_cat(str(nf.get('path') or ''), 2), context_tok(str(nf.get('content') or '')), day)
            return
        if re.match(r'^(instructions|nested_memory|skill_listing|agent_listing_delta|mcp_instructions_delta|deferred_tools_\w+|hook_additional_context|total_tokens_reminder|todo_reminder)$', at):
            cat = 0
        elif at == 'queued_command':
            cat = 1
        elif at == 'edited_text_file':
            cat = context_path_cat(str(a.get('filename') or ''), 2)
        elif at == 'structured_output':
            cat = 7
        else:
            cat = -1
        if cat >= 0:
            body = a['content'] if a.get('content') is not None else a['prompt'] if a.get('prompt') is not None else a['snippet'] if a.get('snippet') is not None else 'x' * max(0, len(ln) - 300)
            add_context_tok(cx, cat, context_tok(body), day)


def update_context_file(path, rec, left):
    """Update per-call context tracking for a usage record up to the token pass offset."""
    if not rec or rec.get('off') is None:
        return rec
    if rec.get('cx') and _i(rec['cx'].get('v')) != 3 and left[0] <= 0:
        return rec
    if rec.get('cx') is None or _i(rec['cx'].get('v')) != 3 or _i(rec['cx'].get('off')) > _i(rec['off']):
        rec['cx'] = new_context_rec()
    cx = rec['cx']
    cx['live'] = [_f(x) for x in cx.get('live') or [0.0] * 8]
    n = int(min(_i(rec['off']) - _i(cx['off']), max(0, left[0]), 256 * 2 ** 20))
    if n <= 0:
        return rec
    b = _read_chunk(path, _i(cx['off']), n)
    end = b.rfind(b'\n')
    if not b or end < 0:
        return rec
    left[0] -= end + 1
    cx['off'] = _i(cx['off']) + end + 1
    for ln in b[:end].decode('utf-8', 'replace').split('\n'):
        step_context_line(cx, ln.rstrip('\r'))
    if cx['days']:
        cut = _keep_cut()
        for dk in [k for k in cx['days'] if str(k) < cut]:
            del cx['days'][dk]
    return rec


def instr_live(file, cache=''):
    """Return kit-instruction tokens currently held in an agent's live context."""
    if not file or not osp.exists(file):
        return 0
    rec = jsonio.read_json(cache) if cache and osp.exists(cache) else None
    if not isinstance(rec, dict) or str(rec.get('file')) != file or _i((rec.get('cx') or {}).get('v')) != 3:   # v3: re-read keys carry the result's hash (path|sig)
        rec = {'file': file, 'cx': new_context_rec()}
    rec['off'] = osp.getsize(file)
    left = [rec['off']]
    update_context_file(file, rec, left)
    if cache:
        with contextlib.suppress(Exception):
            jsonio.write_atomic(cache, _dump(rec))
    return int(max(0.0, _f(rec['cx']['live'][0]) - _f(rec['cx']['s0'])) + instr_cap(0)['start'])


def ctx_check_file(key):
    return osp.join(paths.kit_path('cache', create=True), 'ctx-checks', re.sub(r'[^\w.-]', '_', key) + '.json')


def ctx_check_line(transcript, ctx, design):
    """Format the CONTEXT-CHECK line at budget.reviewAt * design and repeating every budget.reviewEvery tokens."""
    if not transcript or ctx <= 0:
        return None
    key = osp.splitext(osp.basename(transcript))[0]
    cf = ctx_check_file(key)
    at = round(fparam('budget.reviewAt') * design)
    ev = fparam('budget.reviewEvery')
    if at <= 0 or ev <= 0 or ctx < at:
        return None
    th = at + ev * math.floor((ctx - at) / ev)
    rec = jsonio.read_json(cf)
    rec = rec if isinstance(rec, dict) else {}
    if _f(rec.get('asked')) >= th:
        return None
    rec.update({'transcript': transcript, 'asked': th, 'askedAt': _stamp()})
    jsonio.write_atomic(cf, _dump(rec))
    orch = osp.join(paths.KITLIB, 'bossy', 'bossy.py').replace('\\', '/')
    return (f'CONTEXT-CHECK: context {round(ctx / 1000)}k (self-check at {round(th / 1000)}k, next at {round((th + ev) / 1000)}k): decide now: continue when the rest of this phase fits '
            f"(reads in ranges, no new phase), else hand off at the phase end (crafty.py checkpoint -Brief, board leave -Handoff, a fresh agent); record it: python -X utf8 '{orch}' board check -Decision continue|handoff -Reason '<why>' -Ctx {key}")


def set_ctx_check(key, decision, reason, board_file=''):
    """Record an agent's CONTEXT-CHECK decision onto its cache file, board entry, and calls log."""
    cf = ctx_check_file(key)
    rec = jsonio.read_json(cf)
    if not isinstance(rec, dict):
        return f"board check: no CONTEXT-CHECK asked for '{key}' (-Ctx: the key its line prints)"
    ck = {'decision': decision, 'reason': reason, 'at': _stamp(), 'ctx': _i(rec.get('asked'))}
    rec['check'] = ck
    jsonio.write_atomic(cf, _dump(rec))
    if board_file and osp.exists(board_file):
        util.update_entry(board_file, lambda x: dict(x, ctxCheck=ck))
    log.write_log('calls', 'context-check', {'key': key, 'decision': decision, 'reason': reason, 'ctx': _i(rec.get('asked'))})
    return f"context check recorded: {decision} at {round(_f(rec.get('asked')) / 1000)}k ({reason})"


def read_ctx_checks():
    """Return cached context check records keyed by lowercase transcript path."""
    m = {}
    for f in sorted(glob.glob(osp.join(glob.escape(osp.join(paths.kit_path('cache'), 'ctx-checks')), '*.json'))):
        r = jsonio.read_json(f)
        if isinstance(r, dict) and r.get('transcript'):
            m[str(r['transcript']).lower()] = r
    return m


def context_whole(cx):
    """Build a summary dict of overall totals, peaks, carried/added vectors, and top waste results for a context record."""
    return {'n': _i(cx['n']), 's0': _i(cx['s0']), 'pk': _i(cx['pk']), 'sum': _i(cx['sum']), 'last': _i(cx['last']), 'cmp': _i(cx['cmp']), 'ho': _i(cx['ho']), 'agents': 1, 'pks': _i(cx['pk']),
            'kl': int(max(0.0, _f(_l(cx.get('live'))[0] if cx.get('live') else 0) - _f(cx['s0']))), 'kpk': _i(cx.get('kpk')),
            'add': [_i(x) for x in cx['add']], 'car': [_i(x) for x in cx['car']], 'w': [_i(x) for x in cx['w']],
            'rr': [_i(_l(cx.get('rmax'))[0] if cx.get('rmax') else 0), str(_l(cx.get('rmax'))[1] if len(_l(cx.get('rmax'))) > 1 else '')], 'top': list(cx.get('top') or [])}


def context_summary(cx, day_keys=()):
    """Return context metrics for a step, scoped to `day_keys` when specified for multi-day sessions."""
    if not cx or not _i(cx.get('n')):
        return None
    o = context_whole(cx)
    dd = cx.get('days')
    if not day_keys or not isinstance(dd, dict):
        return o
    in_ = [k for k in dd if k in day_keys]
    if not in_ or len(in_) == len(dd):
        return o
    ad, ca, pk, nc, all_ = [0] * 8, [0] * 8, 0, 0, True
    for k in in_:
        dv = _l(dd[k])
        for i in range(8):
            ad[i] += _i(dv[i])
            ca[i] += _i(dv[8 + i])
        pk = max(pk, _i(dv[16]))
        if len(dv) > 17:
            nc += _i(dv[17])
        else:
            all_ = False
    sm = sum(ca)
    if not all_ or not nc:
        nc = int(max(1, round(o['n'] * sm / max(1.0, float(o['sum'])))))
    o.update({'add': ad, 'car': ca, 'sum': sm, 'pk': pk, 'pks': pk, 'n': int(nc)})
    return o


def join_context(lst):
    """summaries added up (sums, highest peak and reread, the 3 largest results; s0 averaged)."""
    ls = [x for x in lst or [] if x and _i(x.get('n'))]
    if not ls:
        return None
    s = lambda k: int(sum(_f(x.get(k)) for x in ls))
    vec = lambda k, n: [int(sum(_f(_l(x.get(k))[i] if i < len(_l(x.get(k))) else 0) for x in ls)) for i in range(n)]
    rr = sorted(ls, key=lambda x: -_i(_l(x.get('rr'))[0] if x.get('rr') else 0))[0].get('rr')
    return {'n': s('n'), 's0': int(s('s0') * 1.0 / max(1, len(ls))), 'pk': int(max(_f(x.get('pk')) for x in ls)), 'sum': s('sum'), 'last': _i(ls[-1].get('last')),
            'cmp': s('cmp'), 'ho': s('ho'), 'agents': s('agents'), 'pks': s('pks'), 'add': vec('add', 8), 'car': vec('car', 8), 'w': vec('w', 6), 'rr': list(_l(rr)),
            'top': sorted((t for x in ls for t in _l(x.get('top')) if t), key=lambda t: -_f(str(t).split('|')[0]))[:3]}


def context_waste(cx):
    """Return the top 3 context waste signals sorted worst first."""
    if not cx:
        return []
    w, rr = _l(cx.get('w')) + [0] * 6, _l(cx.get('rr')) + [0, '']
    o = []
    if _i(rr[0]) >= 2:
        o.append((_f(w[1]), f'read {osp.basename(str(rr[1]))} {rr[0]}x ({_fz(w[1])} tokens re-read)'))
    if _i(w[2]):
        o.append((_f(w[3]), f"{w[2]} result(s) over {_fz(context_param('bigResultTokens'))} tokens ({_fz(w[3])})"))
    if _i(w[4]):
        o.append((_f(w[5]), f'{w[4]} full build / test log(s) pasted ({_fz(w[5])})'))
    sh = _f(cx.get('s0')) * _f(cx.get('agents')) / _f(cx['pks']) if _f(cx.get('pks')) else 0
    if sh >= 0.3:
        o.append((_f(cx.get('s0')) * _f(cx.get('agents')), f"start load {round(100 * sh)}% of the peak (avg start {_fz(cx.get('s0'))})"))
    return [x[1] for x in sorted(o, key=lambda x: -x[0])[:3]]


def context_tip(cx, head=''):
    """Format a tooltip detailing context sizes, per-category carried/added breakdown, waste, and largest results."""
    if not cx:
        return f"{f'{head}{chr(10)}' if head else ''}context not recorded"
    car, add = _l(cx.get('car')), _l(cx.get('add'))
    ct = max(1.0, sum(_f(x) for x in car))
    ls = [head] if head else []
    ag = _i(cx.get('agents'))
    ls.append(f"context peak {_fz(cx.get('pk'))} · start {_fz(cx.get('s0'))}{' (avg)' if ag > 1 else ''} · avg {_fz(_f(cx.get('sum')) / max(1, _i(cx.get('n'))))} · {cx.get('n')} call(s)"
              + (f' · {ag} agents' if ag > 1 else '') + (f" · {cx['cmp']} compaction(s)" if _i(cx.get('cmp')) else '') + (f" · {cx['ho']} resumed from a handoff" if _i(cx.get('ho')) else ''))
    ls.append('carried (re-sent each call) · added:')
    for i in range(8):
        if _f(car[i]) > 0 or _f(add[i]) > 0:
            ls.append(f'{CTX_CATS[i][1]} {_fz(car[i])} ({round(100 * _f(car[i]) / ct)}%) · {_fz(add[i])}')
    ws = context_waste(cx)
    if ws:
        ls.append(f"waste: {' · '.join(ws)}")
    tp = [f'{p[2]} {_fz(p[0])}' for p in ((str(t).split('|', 2) + ['', ''])[:3] for t in _l(cx.get('top')) if t)]
    if tp:
        ls.append('largest results:')
        ls += tp
    return '\n'.join(ls)


def context_gradient(v):
    """Render a category vector as CSS linear-gradient stops."""
    v = _l(v)
    t = sum(_f(x) for x in v)
    if t <= 0:
        return ''
    acc, stops = 0.0, []
    for i in range(8):
        a1 = acc
        acc += 100 * max(0.0, _f(v[i] if i < len(v) else 0)) / t
        stops.append(f'var(--x-{CTX_CATS[i][0]}) {_num(round(a1, 2))}% {_num(round(acc, 2))}%')
    return f"linear-gradient(90deg,{','.join(stops)})"


def context_cell(cx, head=''):
    """Render a Runs-band context cell showing peak tokens above a slim stacked bar."""
    enc = lambda s: html.escape(str(s))
    if not cx or not _i(cx.get('n')):
        return "<span class='gc cxc z' title='context not recorded (no model call read yet)'>—</span>"
    car = _l(cx.get('car'))
    t = max(1.0, sum(_f(x) for x in car))
    bar = ''.join(f"<i class=x-{CTX_CATS[i][0]} style='flex-grow:{max(1, round(1000 * _f(car[i]) / t))}'></i>" for i in range(8) if _f(car[i]) > 0)
    return f"<span class='gc cxc' title='{enc(context_tip(cx, head))}'><b>{enc(compact_num(cx.get('pk')))}</b><span class=cxb aria-hidden=true>{bar}</span></span>"


def context_steps(u):
    """Return workflow steps, standalone agents, and coordinator sessions that carry context records."""
    u = u or {}
    ss = [s for r in u.get('runs') or [] for s in r.get('steps') or []] + list(u.get('agentSteps') or [])
    ss += [{'label': f"session {c.get('session')}", 'role': 'coordinator', 'run': '', 'model': c.get('model'), 'at': c.get('at'), 'cx': c.get('cx'), 'tf': ''} for c in u.get('coord') or []]
    return [s for s in ss if s and s.get('cx') and _i(s['cx'].get('n'))]


def _mix(c):
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    return ', '.join(f'{CTX_CATS[i][1]} {round(100 * _f(car[i]) / ct)}%' for i in sorted(range(8), key=lambda i: -_f(car[i]))[:3])


@cli.aliases()
def usage(*, context: bool = False, agent='', run='', type_='', since='7d', json_: bool = False, refresh: bool = False):
    """Display per-agent context breakdown for the matching run, role, or agent id."""
    if not context:
        cli.stop('usage: bossy.py usage -Context [-Agent <id> | -Run <run> | -Type <role>] [-Since 24h|7d] [-Json] [-Refresh]', 2)
    if re.fullmatch(r'\d+', since):
        since = f'{since}d'
    m = re.fullmatch(r'(\d+)([mhd])', since)
    if not m:
        cli.stop(f"usage -Context: -Since '{since}': <n>m, <n>h or <n>d", 2)
    cut = clock.now() - datetime.timedelta(minutes=float(m.group(1)) * {'m': 1, 'h': 60, 'd': 1440}[m.group(2)])
    u = get_usage(seconds=fparam('usage.passSec')) if refresh else read_usage_result()
    if not u:
        print('usage -Context: no usage pass yet (bossy.py budget -Usage, or -Refresh)')
        return 1
    tx_key = lambda p: str(p).lower().replace('\\', '/')
    run_tx = {tx_key(b['transcript']) for b in read_json_files(paths.kit_path('board')) if run and str(b.get('run')) == run and b.get('transcript')}

    def keep(s):
        at = parse_at(s.get('at'))
        return ((not at or at >= cut) and (not type_ or str(s.get('role')) == type_)
                and (not run or str(s.get('run')) == run or str(s.get('wid')) == run or (s.get('tf') and tx_key(s['tf']) in run_tx))
                and (not agent or agent.lower() in str(s.get('label')).lower() or agent.lower() in osp.splitext(osp.basename(str(s.get('tf') or '')))[0].lower()))

    ss = sorted((s for s in context_steps(u) if keep(s)), key=lambda s: -_f(s['cx'].get('pk')))
    if json_:
        out = []
        for s in ss:
            c = s['cx']
            o = {'label': str(s.get('label') or ''), 'role': str(s.get('role') or ''), 'run': str(s.get('run') or ''), 'model': str(s.get('model') or ''), 'calls': _i(c.get('n')), 'start': _i(c.get('s0')),
                 'peak': _i(c.get('pk')), 'avg': int(_f(c.get('sum')) / max(1, _i(c.get('n')))), 'compactions': _i(c.get('cmp')), 'handoff': _i(c.get('ho')), 'carried': {}, 'added': {},
                 'waste': context_waste(c), 'largest': [{'tokens': _i(p[0]), 'source': CTX_CATS[_i(p[1])][1], 'what': p[2]} for p in ((str(t).split('|', 2) + ['', ''])[:3] for t in _l(c.get('top')) if t)]}
            for i in range(8):
                o['carried'][CTX_CATS[i][1]] = _i(_l(c.get('car'))[i])
                o['added'][CTX_CATS[i][1]] = _i(_l(c.get('add'))[i])
            out.append(o)
        print(_dump(out))
        return 0
    cs = cut.strftime('%m-%d %H:%M')
    if not ss:
        print(f"usage -Context: no agent with a context record{' matches' if agent or run or type_ else ''} since {cs}")
        return 1
    al = join_context([s['cx'] for s in ss])
    print(f"context since {cs}: {len(ss)} agent(s) · avg start {_fz(al['s0'])} · avg peak {_fz(_f(al['pks']) / max(1, _i(al['agents'])))} · highest {_fz(al['pk'])} · carried: {_mix(al)}")
    for w in context_waste(al):
        print(f'  waste: {w}')
    if not type_ and not agent:
        print('by type:')
        g = {}
        for s in ss:
            g.setdefault(str(s.get('role') or ''), []).append(s)
        for name, grp in sorted(g.items(), key=lambda kv: -len(kv[1])):
            jc = join_context([s['cx'] for s in grp])
            wz = (context_waste(jc) or [None])[0]
            print(f"  {name} {len(grp)}: avg start {_fz(jc['s0'])} · avg peak {_fz(_f(jc['pks']) / max(1, _i(jc['agents'])))} · {_mix(jc)}{f' · {wz}' if wz else ''}")
    print('agents (largest peak first):')
    for s in ss[:25]:
        c = s['cx']
        wl = context_waste(c)
        print(f"  {s.get('role')} {s.get('label')}{f' [{s['run']}]' if s.get('run') else ''}: start {_fz(c.get('s0'))} · peak {_fz(c.get('pk'))} · avg {_fz(_f(c.get('sum')) / max(1, _i(c.get('n'))))} · {c.get('n')} calls"
              + (f" · {c['cmp']} compaction(s)" if _i(c.get('cmp')) else '') + f' · {_mix(c)}' + (f" · waste: {'; '.join(wl)}" if wl else ''))
    if len(ss) > 25:
        print(f'  ... {len(ss) - 25} more (-Json for all)')
    return 0


# ---- context flags: a WATCH per live agent, an ACT when a signal repeats in usage.context.actRuns+ agents
def supervise_flags_context(auto_fix: bool = False, sw=None):
    """Supervise hook: emit context usage Watch/ACT flags."""
    if sw is not None and hasattr(sw, 'within') and not sw.within('context'):
        return []
    u = read_usage_result()
    if not u:
        return []
    return context_flags(context_steps(u), clock.now(), observe=auto_fix)


def _resolve_learned(p, role):
    """params.resolve p for a role: the value only when learned or pinned (never the default)."""
    try:
        rv = params.resolve(p, None, role, params.state())
    except Exception:
        return None
    rv = _l(rv)
    return _f(rv[0]) if len(rv) > 1 and not str(rv[1]).startswith('default') else None


_PLAN = {1: 'link the brief, never paste it; a resume brief holds done steps, the next step and open findings', 2: "read ranges, note a file's facts once",
         3: 'ask kit verbs for the summary, details from their file', 4: 'failures only, one rebuild per batch', 5: 'narrow the call (a filter, LIMIT, the lines you need)',
         6: 'fetch only the needed section', 7: 'result first, no recaps; hand off at the phase end'}
_FIX = {4: 'trim build / test output to the failure lines at the source (crafty.py check prints the full log path)', 2: 'read big code files in ranges, keep their facts in notes',
        3: 'kit data commands print a summary, not the whole file', 5: 'make that command print only what the agent asks (a field filter, a line cap)',
        6: 'fetch only the needed section of web pages and docs', 0: 'move detail behind a pointer', 1: 'shorter briefs and prompts', 7: 'shorter agent reports'}


CTX_FIX_GREP = r'^(fix|perf)\(([a-z-]+,)*context(,[a-z-]+)*\)'   # a multi-scope fix(context,tracker) counts too


def context_flags(steps, now, observe=False):
    """Emit WATCH flags for the top 8 live agents, ACT flags for repeated waste signals, and norm observations on ended agents."""
    fl = []
    big, rr_w, fac, n_act = fparam('usage.context.bigResultTokens'), int(fparam('usage.context.rereadWatch')), fparam('usage.context.startFactor'), int(fparam('usage.context.actRuns'))
    beat = leases.beat_minutes()
    ss = [s for s in steps if s.get('cx') and str(s.get('role')) != 'coordinator']
    tx_key = lambda p: str(p).lower().replace('\\', '/')
    rows = {tx_key(b['transcript']): b for b in read_json_files(paths.kit_path('board')) if b.get('transcript')}

    def is_live(s):
        tf = str(s.get('tf') or '')
        b = rows.get(tx_key(tf)) if tf else None
        if b and (b.get('status') in ('left', 'crashed') or util.holder_alive(b) is False):   # KA8-25: a left row or a dead holder flags nothing
            return False
        tw = _mtime(tf) if tf and osp.exists(tf) else None
        if tw and (now - tw).total_seconds() / 60 >= 2 * beat:
            return False
        if s.get('result'):
            return str(s['result']) in ('running', 'stuck')
        at = parse_at(s.get('at'))
        return bool(at) and (now - at).total_seconds() / 60 < 2 * beat

    sfac, sl_min, sl_over = fparam('usage.context.sliceFactor'), fparam('usage.context.wasteMinTokens'), []
    who = lambda s: f"{s.get('role')} {s['label'] if str(s.get('label') or '').strip() else osp.splitext(osp.basename(str(s.get('tf') or '')))[0]}".strip()
    wl, cks = [], read_ctx_checks()
    for s in (s for s in ss if is_live(s)):
        c, nm = s['cx'], who(s)
        w = _l(c.get('w')) + [0] * 6
        bo = budget(tool='local' if str(s.get('tool')) == 'local' else '', model=str(s.get('model') or ''))
        b = bo['budget']
        ck = cks.get(str(s.get('tf') or '').lower()) or {}
        dn = bool(ck.get('check')) and _f(ck['check'].get('ctx')) >= _f(ck.get('asked'))
        if dn:
            fl.append({'level': 'INFO', 'what': f"context: {nm} self-check {ck['check'].get('decision')} at {_fz(ck['check'].get('ctx'))}", 'action': str(ck['check'].get('reason') or '')})
        elif bo['design'] < b and _f(c.get('last')) > bo['design']:
            asked = f"self-check asked at {_fz(ck['asked'])}, no answer" if ck.get('asked') else 'no self-check'
            wl.append((3, f"context: {nm} past the {_fz(bo['design'])} design window", f"at {_fz(c.get('last'))} (the model holds {_fz(b)}), {asked}: board msg it to answer its CONTEXT-CHECK (continue or hand off)"))
        pw = fparam('usage.context.peakWatch')
        if not dn and b and _f(c.get('last')) > pw * b:
            wl.append((3, f'context: {nm} over {round(100 * pw)}% of its budget', f"at {_fz(c.get('last'))} of {_fz(b)}: hand it off now (crafty.py checkpoint -Brief, a fresh agent: crew skill Budget); bossy.py usage -Context -Agent <its label>"))
        ic = instr_cap(b)
        kl = _i(c.get('kl')) + ic['start']
        if kl > ic['cap']:
            fl.append({'level': 'ACT', 'what': f'context: {nm} holds kit instructions over the cap', 'action': f"{_fz(kl)} of cap {_fz(ic['cap'])}: its next board beat prints HANDOFF itself (checkpoint, fresh agent with its phase's instructions); no beat within 2 heartbeats: board msg it to hand off now"})
        elif kl > ic['watch']:
            wl.append((2, f'context: {nm} kit instructions near the cap', f"{_fz(kl)} of cap {_fz(ic['cap'])}: reads whole skills or references; tell it to read only the section its step names"))
        rr = _l(c.get('rr')) + [0, '']
        if _i(rr[0]) >= rr_w and _f(w[1]) >= big:
            wl.append((2, f'context: {nm} re-reads {osp.basename(str(rr[1]))}', f'{rr[0]}x, {_fz(w[1])} tokens re-read: tell it to note what it needs from that file once, or read a range (offset / limit)'))
        t0 = (str((_l(c.get('top')) or [''])[0]).split('|', 2) + ['', '', ''])[:3]
        if _f(t0[0]) > big:
            wl.append((1, f'context: {nm} took an oversized result ({t0[2]})', f'{_fz(t0[0])} tokens in one result: narrow that call (a range, a filter, the failure lines only)'))
        if _i(w[4]):
            wl.append((1, f'context: {nm} pasted full build / test logs', f'{w[4]} log(s), {_fz(w[5])} tokens: read only the failing tests and errors (crafty.py check prints them; the full log stays in its file)'))
        nr = _resolve_learned('usage.context.startNorm', str(s.get('role') or ''))
        if nr and _f(c.get('s0')) > fac * nr:
            wl.append((0, f'context: {nm} start load over its type\'s norm', f"started at {_fz(c.get('s0'))} vs the {s.get('role')} norm {_fz(nr)}: bossy.py usage -Context -Type {s.get('role')}, see what its start loads"))
        sl_w = []
        for si in range(1, 8):
            sn = _resolve_learned(f'usage.context.slice.{CTX_CATS[si][0]}', str(s.get('role') or ''))
            sa = _f(_l(c.get('add'))[si])
            if sn and sa > sfac * sn and sa - sn > sl_min:
                sl_w.append((sa / sn, si, sa, sn))
        sl_w.sort(key=lambda x: -x[0])
        for x in sl_w:
            sl_over.append((s, x[1]))
        if sl_w:
            x = sl_w[0]
            wl.append((0.5, f'context: {nm} {CTX_CATS[x[1]][1]} over its plan', f"{_fz(x[2])} added vs the {s.get('role')} p90 {_fz(x[3])}: {_PLAN[x[1]]}"))
    for x in sorted(wl, key=lambda x: -x[0])[:8]:
        fl.append({'level': 'WATCH', 'what': x[1], 'action': x[2]})
    wfx = waste_fixes()
    c_sha = _git('log', '-1', '-E', f'--grep={CTX_FIX_GREP}', '--format=%H').strip()
    c_at = parse_at(_live_since(c_sha)) if c_sha else None   # cached categories keep pre-fix labels until the clone ran the fix (T1.md: 12-10)

    def post(s, k):
        fs = [t for t in (c_at, (wfx.get(f"waste:{s.get('role')}:{k}") or {}).get('at')) if t]
        fa = sorted(fs)[-1] if fs else None
        if not fa:
            return True
        sa = parse_at(s.get('t0') or s.get('at'))
        return bool(sa) and sa > fa

    og = {}
    for s, si in sl_over:
        if post(s, f'slice{si}'):
            og.setdefault(f"{s.get('role')}|{si}", []).append(s)
    for name, g in sorted(og.items()):
        if len(g) >= n_act:
            r, si = name.split('|')
            fl.append({'level': 'ACT', 'what': f'context: {len(g)} live {r} agents over their {CTX_CATS[int(si)][1]} plan', 'action': f'Spawn kitty (kind fix): make it the default for {r}: {_PLAN[int(si)]} (bossy.py usage -Context -Type {r})'})
    grp_by = {}
    for s in (s for s in ss if post(s, 'bigresult')):
        for tp in (t for t in _l(s['cx'].get('top')) if t):
            p = (str(tp).split('|', 2) + ['', '', ''])[:3]
            if _f(p[0]) <= big:
                continue
            hd = ' '.join(re.sub(r'^(\S+)\s+(?:cd\s+\S+\s*(?:&&|;)\s*)?(?:export\s+)?(?:\w+=\S*\s+)*(?:cd\s+\S+\s*(?:&&|;)\s*)?', r'\1 ', p[2]).split()[:2])   # export A=x; git ..: the tool is git
            if hd.split()[-1].lower().startswith(('python', 'node')) and (sc := re.search(r'([\w.-]+\.(?:py|js|mjs))\b', p[2])):
                hd = f'{hd.split()[0]} {sc.group(1)}'   # the script, not 'python': an agent's own res.py read as a kit command (12-21)
            grp_by.setdefault(f'{p[1]}|{hd}', {})[who(s)] = str(s.get('role') or '')
    cg = {}
    for gk in (k for k in grp_by if len(grp_by[k]) >= n_act):
        cg.setdefault(int(gk.split('|', 1)[0]), []).append(gk)
    for cat in sorted(cg, key=str):
        hs = sorted(cg[cat], key=lambda k: (-len(grp_by[k]), k))
        who2 = {}
        for gk in hs:
            who2.update(grp_by[gk])
        top = ', '.join(f"{k.split('|', 1)[1]} {len(grp_by[k])}" for k in hs[:5]) + (f', +{len(hs) - 5} more' if len(hs) > 5 else '')
        fl.append({'level': 'ACT', 'what': f'context: {CTX_CATS[cat][1]} results over {int(big)} tokens in {len(who2)} agents',
                   'action': f"Spawn kitty (kind fix): {_FIX[cat]} (top: {top}; roles {', '.join(sorted(set(who2.values())))}; bossy.py usage -Context)"})
    lg = [s for s in ss if _i(_l(s['cx'].get('w'))[4]) and post(s, 'buildlog')]
    if len(lg) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: full build / test logs pasted by {len(lg)} agents', 'action': f"Spawn kitty (kind fix): {_FIX[4]} (roles {', '.join(sorted({str(s.get('role')) for s in lg}))})"})
    rr = [s for s in ss if _i(_l(s['cx'].get('rr'))[0]) >= rr_w and _f(_l(s['cx'].get('w'))[1]) >= big and post(s, 'reread')]
    if len(rr) >= n_act:
        fl.append({'level': 'ACT', 'what': f'context: {len(rr)} agents re-read one file {rr_w}+ times', 'action': f"Spawn kitty (kind fix): why guard_client read_rule / image_rule let these unchanged re-reads through (files: bossy.py usage -Context; roles {', '.join(sorted({str(s.get('role')) for s in rr}))})"})
    gr = {}
    for s in (s for s in ss if not is_live(s) and post(s, 'startload')):
        gr.setdefault(str(s.get('role') or ''), []).append(s)
    for name, g in gr.items():
        nr = _resolve_learned('usage.context.startNorm', name)
        if not nr:
            continue
        hi = [s for s in g if _f(s['cx'].get('s0')) > fac * nr]
        if len(hi) >= n_act:
            fl.append({'level': 'ACT', 'what': f'context: {name} start load over {_num(fac)} x its norm in {len(hi)} agents',
                       'action': f"Spawn kitty (kind fix): cut {name}'s start load (avg {_fz(sum(_f(s['cx'].get('s0')) for s in hi) / len(hi))} vs norm {_fz(nr)}; kitbag.py cost, its agent file and skill)"})
    if observe:
        ended = [s for s in ss if not is_live(s)]
        add_context_norm_obs(ended)
        add_waste_signals(waste_items(ss))
    return fl


def _obs(key, v, ctx=''):
    with contextlib.suppress(Exception):
        params.add_obs(key, v, ctx)


def add_context_norm_obs(ended):
    """Learn usage.context.startNorm priors from ended agent start sizes (up to 25 transcripts per sweep)."""
    sf = osp.join(paths.kit_path('cache', create=True), 'context-norm-seen.json')
    seen = jsonio.read_json(sf)
    seen = seen if isinstance(seen, dict) else {}
    cut = _stamp(clock.now() - datetime.timedelta(days=fparam('usage.keepDays')))
    new = 0
    for s in (s for s in ended if s.get('role') and _i(s['cx'].get('s0'))):
        if new >= 25:
            break
        k = str(s['tf'] if s.get('tf') else f"{s.get('run')}|{s.get('label')}")
        if k in seen:
            continue
        seen[k] = _stamp()
        new += 1
        _obs('usage.context.startNorm', _f(s['cx']['s0']), str(s['role']))
        if _i(s['cx'].get('n')) >= 3:
            for si in range(1, 8):
                _obs(f'usage.context.slice.{CTX_CATS[si][0]}', _f(_l(s['cx'].get('add'))[si]), str(s['role']))
            with contextlib.suppress(Exception):
                add_context_flag_obs(s)
    if new:
        for k in [k for k in seen if str(seen[k]) < cut]:
            del seen[k]
        with contextlib.suppress(Exception):
            jsonio.write_atomic(sf, _dump(seen))


def add_context_flag_obs(s):
    """Record observed parameter samples from ended session threshold crossings."""
    c, r = s['cx'], str(s.get('role') or '')
    _obs('usage.context.startAim', _f(c.get('s0')))
    _obs('usage.context.rereadWatch', _f(_l(c.get('rr'))[0]))
    tp = _f(str((_l(c.get('top')) or [''])[0]).split('|')[0])
    if tp:
        _obs('usage.context.bigResultTokens', tp)
    b = budget(tool='local' if str(s.get('tool')) == 'local' else '', model=str(s.get('model') or ''))['budget']
    if _f(b) and _f(c.get('pk')):
        _obs('usage.context.peakWatch', _f(c['pk']) / _f(b))
    nr = _resolve_learned('usage.context.startNorm', r)
    if nr:
        _obs('usage.context.startFactor', _f(c.get('s0')) / nr)
    sl = [_f(_l(c.get('add'))[si]) / sn for si in range(1, 8) if (sn := _resolve_learned(f'usage.context.slice.{CTX_CATS[si][0]}', r))]
    if sl:
        _obs('usage.context.sliceFactor', max(sl))


def context_role_cells(role, tk):
    """Compute role summary cells for context start, peak, ratio, and per-source share of re-sent tokens."""
    c = role.get('cx')
    if not c or not _i(c.get('n')):
        return {'v': [None] * 11, 'tx': [''] * 11, 'tips': ['context not recorded'] * 11, 'ag': 0}
    ag = max(1, _i(c.get('agents')))
    car = _l(c.get('car'))
    ct = max(1.0, sum(_f(x) for x in car))
    pa = _f(c.get('pks')) / ag
    sh = 100 * _f(c.get('s0')) / pa if pa else 0
    pc = [100 * _f(car[i]) / ct for i in range(8)]
    return {'ag': ag, 'v': [_f(c.get('s0')), pa, sh] + pc, 'tx': [tk(c.get('s0')), tk(pa), f'{round(sh)}%'] + [f'{round(x)}%' if x >= 0.5 else '' for x in pc],
            'tips': [f"avg start {tk(c.get('s0'))}: the first call's context (system prompt, tools, instructions, prompt)", f"avg peak {tk(pa)} (highest {tk(c.get('pk'))})",
                     f'the start load is {round(sh)}% of the avg peak'] + [f'{CTX_CATS[i][1]}: {tk(car[i])} re-sent, {round(pc[i])}%' for i in range(8)]}


def context_legend():
    return f"<span class=kleg>{' '.join(f'<i class={chr(39)}lgk x-{k}{chr(39)}></i>{n}' for k, n in CTX_CATS)}</span>"


# ---- waste: fixed · open · fixable · ignored (every item shown, each tagged)
WASTE_FIX = {'startload': "slim the role's start files (kitbag.py budget)", 'reread': 'a note-once / read-range lesson, or a reader agent',
             'bigresult': 'a narrower command (a filter, a range)', 'buildlog': 'the failure lines only (crafty.py check)'}
WASTE_DAYS = 7
_SHA_AT = {}


def _waste_signals():
    return [o for o in jsonio.read_jsonl(paths.kit_path('signals'), contains='waste:') if str(o.get('ref') or '').startswith('waste:')]


def waste_fixes(signals=None):
    """Collect fixed waste signal keys mapped to `{sha, at}` from signals and commit trailers."""
    signals = _waste_signals() if signals is None else signals
    fixed = {}
    for g in (g for g in signals if g and str(g.get('kind')) == 'win'):
        m = re.search(r'fixed in (\w+)', str(g.get('text') or ''))
        sha = m.group(1) if m else 'kit'
        if sha != 'kit' and sha not in _SHA_AT:
            _SHA_AT[sha] = parse_at(_git('log', '-1', '--format=%cI', sha).strip())
        ct = _SHA_AT.get(sha)
        fixed[str(g.get('ref'))] = {'sha': sha, 'at': ct or parse_at(g.get('at'))}
    for cl in _git('log', '--since=30.days', '--grep=Waste-Fix:', '--format=%h%x09%cI%x09%(trailers:key=Waste-Fix,valueonly,separator=%x2C)').splitlines():
        cp = cl.split('\t')
        if len(cp) < 3:
            continue
        for ck in (x for x in re.split(r'\s*,\s*', cp[2]) if x.startswith('waste:')):
            cat = parse_at(cp[1])
            if ck not in fixed or (cat and (not fixed[ck]['at'] or cat > fixed[ck]['at'])):
                fixed[ck] = {'sha': cp[0], 'at': cat}
    return fixed


def waste_items(steps, signals=None):
    """Rank context waste items `[{role, who, run, kind, tokens, what, key, at, tag, why, runs}]` worst first."""
    mn, n_act, aim = fparam('usage.context.wasteMinTokens'), int(fparam('usage.context.actRuns')), fparam('usage.context.startAim')
    signals = _waste_signals() if signals is None else signals
    raised, closed, fixed = {}, {}, waste_fixes(signals)
    for g in (g for g in signals if g and str(g.get('kind')) != 'win'):
        gk = str(g.get('ref'))
        if str(g.get('kind')) == 'false-positive':
            closed[gk] = str(g.get('text') or '')
        else:
            raised[gk] = str(g.get('at') or '')
    its = []
    for s in (s for s in steps if s and s.get('cx') and _i(s['cx'].get('n'))):
        c = s['cx']
        w, rr = _l(c.get('w')) + [0] * 6, _l(c.get('rr')) + [0, '']
        wh = s['label'] if str(s.get('label') or '').strip() else osp.splitext(osp.basename(str(s.get('tf') or '')))[0]
        mk = lambda k, t, what: {'role': str(s.get('role') or ''), 'who': wh, 'run': str(s['run'] if s.get('run') else wh), 'kind': k, 'tokens': int(_f(t)), 'what': what, 'key': f"waste:{s.get('role')}:{k}", 'at': str(s.get('at') or '')}
        if _i(rr[0]) >= 2:
            its.append(mk('reread', w[1], f're-read {osp.basename(str(rr[1]))} {rr[0]}x'))
        if _i(w[2]):
            its.append(mk('bigresult', w[3], f"{w[2]} result(s) over {compact_num(fparam('usage.context.bigResultTokens'))}"))
        if _i(w[4]):
            its.append(mk('buildlog', w[5], f'{w[4]} build / test log(s) pasted'))
    runs_of = {}
    for i in its:
        runs_of.setdefault(i['key'], set()).add(i['run'])
    runs_of = {k: len(v) for k, v in runs_of.items()}
    by_role = {}
    for s in (s for s in steps if s and s.get('cx') and _i(s['cx'].get('n')) and _f(s['cx'].get('s0'))):
        by_role.setdefault(str(s.get('role') or ''), []).append(s)
    for role, g in by_role.items():   # W3 start load: one item per role vs usage.context.startAim
        k = f'waste:{role}:startload'
        fx = fixed.get(k)
        post = [x for x in g if fx and fx.get('at') and parse_at(x.get('at')) and parse_at(x['at']) > fx['at']]
        use = post or g
        av = sum(_f(x['cx']['s0']) for x in use) / len(use)
        if not aim or (av <= aim and not fx):
            continue
        runs_of[k] = len({str(x['run'] if x.get('run') else x.get('label')) for x in use})
        its.append({'role': role, 'who': f'{len(use)} agent(s)', 'run': '', 'kind': 'startload', 'tokens': int(max(0, av - aim)), 'what': f'avg start {compact_num(av)} vs the {compact_num(aim)} aim',
                    'key': k, 'at': str(sorted(post, key=lambda x: str(x.get('at')))[-1].get('at')) if post and av > aim else None})
    rank = {'fixable': 0, 'open': 1, 'fixed': 2, 'ignored': 3}
    out = []
    for i in its:
        n, fx = runs_of.get(i['key'], 0), fixed.get(i['key'])
        ia = parse_at(i.get('at'))
        after = bool(fx and fx.get('at') and ia and ia > fx['at'])
        if fx and not after:
            tag, why = 'fixed', f"fixed in {fx['sha']}"
        elif after:
            tag, why = 'open', f"seen again after the fix {fx['sha']}: {WASTE_FIX[i['kind']]}"
        elif i['key'] in closed:
            tag, why = 'ignored', f"closed by /learny: {closed[i['key']]}"
        elif i['key'] in raised:
            tag, why = 'open', f"retro signal raised {raised[i['key']][:10]}, not fixed: {WASTE_FIX[i['kind']]}"
        elif i['tokens'] >= mn or n >= n_act:
            tag, why = 'fixable', f"{compact_num(i['tokens'])} tokens{f', over {compact_num(mn)}' if i['tokens'] >= mn else ''}{f', in {n} runs: a retro signal' if n >= n_act else ''} -> {WASTE_FIX[i['kind']]}"
        else:
            tag, why = 'ignored', f"{compact_num(i['tokens'])} tokens, under {compact_num(mn)}, one-off"
        out.append(dict(i, tag=tag, why=why, runs=n))
    return sorted(out, key=lambda i: (rank[i['tag']], -i['tokens']))


def add_waste_signals(items):
    """Emit a retro signal for waste patterns appearing across actRuns+ runs that are neither raised nor fixed."""
    n_act, n = int(fparam('usage.context.actRuns')), 0
    g = {}
    for i in (i for i in items if i['tag'] == 'fixable' and i['runs'] >= n_act):
        g.setdefault(i['key'], []).append(i)
    for key, gi in g.items():
        i, tk = gi[0], sum(x['tokens'] for x in gi)
        log.write_log('signals', '', {'skill': i['role'], 'kind': 'friction', 'text': f"waste: {i['role']} {i['kind']} in {i['runs']} runs, {compact_num(tk)} tokens; fix: {WASTE_FIX[i['kind']]}", 'ref': key, 'source': 'supervise'})
        n += 1
    return n


def group_waste_items(items):
    """one item per role + kind (its most urgent tag, its runs, tokens summed)."""
    rk = {'fixable': 0, 'open': 1, 'fixed': 2, 'ignored': 3}
    g = {}
    for i in (i for i in items if i):
        g.setdefault(f"{i['role']}|{i['kind']}", []).append(i)
    out = []
    for gi in g.values():
        gi = sorted(gi, key=lambda i: (rk[i['tag']], -_f(i['tokens'])))
        g0 = gi[0]
        gr = len({str(i['run'] or i['who']) for i in gi})
        out.append({'tag': g0['tag'], 'why': g0['why'], 'role': g0['role'], 'kind': g0['kind'], 'run': g0['run'], 'tokens': sum(_i(i['tokens']) for i in gi),
                    'what': f"{g0['what']} · {len(gi)} items" if len(gi) > 1 else g0['what'], 'who': f'{gr} runs' if gr > 1 else g0['who']})
    return sorted(out, key=lambda i: (rk[i['tag']], -i['tokens']))


def waste_role_cells(items):
    """Summarize waste counts, transcripts, tips, and ignored entries per agent role."""
    by, rg = {}, {}
    for i in group_waste_items(items):
        rg.setdefault(i['role'], []).append(i)
    for role, gi in rg.items():
        ln = lambda t: [f"{i['kind']}: {i['what']} · {i['who']} · {compact_num(_f(i['tokens']))}: {i['why']}" for i in gi if i['tag'] == t]
        c = [ln(t) for t in ('fixable', 'open', 'fixed')]
        by[role] = {'v': [float(len(x)) for x in c], 'tx': [str(len(x)) if x else '' for x in c], 'tips': ['\n'.join(x) if x else 'none' for x in c], 'ignored': '\n'.join(ln('ignored'))}
    return by


def waste_legend(days=WASTE_DAYS):
    return (f"waste, last {days} days, one item per role + kind: fixable = over {compact_num(fparam('usage.context.wasteMinTokens'))} tokens or in {_num(param('usage.context.actRuns'))}+ runs "
            '(supervise raises a retro signal) · open = signal raised, not fixed, or seen again after its fix · fixed = a win signal or a kit commit\'s Waste-Fix: trailer, no run after it shows the pattern · '
            "ignored (the role's tooltip) = under the threshold, one-off, or closed by /learny with its reason · hover a cell for its items")


# ---- split: tokens, cost and time by type in one stacked form
def split_parts(o, kind):
    """Return 2-bucket and 4-bucket tool-time or token splits `{ok, p4, p2}`."""
    o = o or {}
    p = lambda k, lbl, v: {'k': k, 'l': lbl, 'v': _f(v) if v is not None else None, 'c': None}
    none = {'ok': False, 'p4': [], 'p2': []}
    if kind == 'tc':
        t0, c0 = split_parts(o, 'tokens'), split_parts(o, 'cost')
        if c0['ok'] and t0['ok']:
            for i in range(4):
                t0['p4'][i]['c'] = c0['p4'][i]['v']
            for i in range(2):
                t0['p2'][i]['c'] = c0['p2'][i]['v']
        return t0
    if kind == 'time':
        t = _l(o.get('tm'))
        if o.get('tm') is None or len(t) < 6:
            return none
        tl = _f(t[1]) + _f(t[2]) + _f(t[3]) + _f(t[4])
        return {'ok': True, 'p4': [p('mo', 'model', t[0]), p('to', 'tools', tl), p('wa', 'waiting', t[5])], 'p2': [p('mo', 'model', t[0]), p('tw', 'tools + waiting', tl + _f(t[5]))]}
    if kind == 'cost':
        c = _l(o.get('cs'))
        if o.get('cs') is None or len(c) < 4:
            return none
        v = [c[1], c[0], c[3], c[2]]
    elif o.get('out') is None and o.get('cr') is None:
        return none
    else:
        v = [o.get('out'), o.get('in'), o.get('cw'), o.get('cr')]
    return {'ok': True, 'p4': [p('out', 'output', v[0]), p('in', 'fresh in', v[1]), p('cw', 'cache write', v[2]), p('cr', 'cache read', v[3])],
            'p2': [p('wk', 'work (output + fresh in)', _f(v[0]) + _f(v[1])), p('ca', 'cache (write + read)', _f(v[2]) + _f(v[3]))]}


def split_num(v, kind):
    """Format a compact split cell numeric value."""
    if v is None:
        return '—'
    d = _f(v)
    if kind == 'cost':
        return '<$0.01' if 0 < d < 0.005 else '$' + (f'{d:,.0f}' if d >= 1000 else f'{d:.2f}')
    if kind == 'time':
        return f"{f'{round(d / 60, 1):.1f}'.rstrip('0').rstrip('.')} h" if d >= 90 else f'{round(d)} min'
    return '0' if d <= 0 else compact_num(d)


def split_tip(o, head=''):
    """Format a tooltip showing tokens, cost per type/totals, and time splits."""
    o = o or {}
    tk, cs = split_parts(o, 'tokens'), split_parts(o, 'cost')
    cn = lambda i: f" · {split_num(cs['p4'][i]['v'], 'cost')}" if cs['ok'] else ''
    ls = [head] if head else []
    if o.get('tok') is not None or o.get('out') is not None:
        if tk['ok']:
            for i in range(4):
                ls.append(f"{tk['p4'][i]['l']} {split_num(tk['p4'][i]['v'], 'tokens')}{cn(i)}")
        else:
            ls.append('token split not recorded')
        tot = sum(_f(x['v']) for x in tk['p4']) if tk['ok'] else o.get('tok')
        tail = f" · {split_num(sum(_f(x['v']) for x in cs['p4']), 'cost')}" if cs['ok'] else f" · {split_num(o['cost'], 'cost')}" if o.get('cost') is not None else ' · not priced'
        ls.append(f"total {split_num(tot, 'tokens')} tokens{tail}")
    if _f(o.get('unp')) > 0 and (cs['ok'] or o.get('cost') is not None):
        ls.append(f"+ {split_num(o['unp'], 'tokens')} tokens not priced ({o.get('unpM')})")
    tm, t = split_parts(o, 'time'), _l(o.get('tm'))
    el = o['wall'] if o.get('wall') is not None else o.get('min')
    if tm['ok']:
        ls.append(f"model {split_num(t[0], 'time')} · tools {split_num(tm['p4'][1]['v'], 'time')} (builds + tests {split_num(t[1], 'time')}, CI {split_num(t[2], 'time')}, browser / QA {split_num(t[3], 'time')}, "
                  f"other {split_num(t[4], 'time')}) · waiting {split_num(t[5], 'time')} (gate queue, leases, questions, monitors)")
        if el is not None:
            ls.append(f"elapsed {split_num(el, 'time')}" + (f"; the split adds up the agent minutes of {o['tmN']} steps (parallel)" if _i(o.get('tmN')) > 1 else '; the rest: idle between turns'))
    elif el is not None:
        part = f": {_i(o.get('tmN'))} of {o.get('tmAll')} steps have one (a transcript read before the split was recorded stays without; new steps get it)" if _i(o.get('tmAll')) > 0 and _i(o.get('tmN')) < _i(o.get('tmAll')) else ''
        ls.append(f"elapsed {split_num(el, 'time')} · time split not recorded{part}")
    return '\n'.join(ls)


def split_total(o, kind, sp):
    """Aggregate split parts, total cost, and elapsed minutes across a collection."""
    s = sum(_f(x['v']) for x in sp['p4'])
    el = o['wall'] if o.get('wall') is not None else o.get('min')
    cs = [x['c'] for x in sp['p4'] if x.get('c') is not None]
    if kind == 'time' and el is not None:
        return {'k': 'tot', 'l': 'elapsed', 'v': _f(el), 'c': None}
    return {'k': 'tot', 'l': 'total', 'v': s, 'c': sum(_f(x) for x in cs) if cs else None}


def _heat_shade(r):
    from bossy.lib import supervise_stats
    return supervise_stats.heat_shade(r)


def split_cell(o, kind, tip, peaks=None, heat=False, now=False):
    """Render a responsive token/time split cell (p4 wide, p2 medium, total narrow)."""
    o = o or {}
    enc = lambda s: html.escape(str(s))
    sp = split_parts(o, kind)
    nk = 'tokens' if kind == 'tc' else kind
    if not sp['ok']:
        tot = o.get('cost') if kind == 'cost' else (o['wall'] if o.get('wall') is not None else o.get('min')) if kind == 'time' else o.get('tok')
        tx = '—' if tot is None else f"{split_num(tot, nk)}{f' {split_num(o['cost'], 'cost')}' if kind == 'tc' and o.get('cost') is not None else ''}"
        if tot is not None:
            why = ('not split' if kind == 'cost' else f"split: {_i(o.get('tmN'))} of {o.get('tmAll')} steps" if kind == 'time' and 0 < _i(o.get('tmN')) < _i(o.get('tmAll')) else
                   'wall clock' if kind == 'time' else 'split not recorded')
            nr = f'<small class=knr>{why}</small>'
        else:
            nr = ''
        if heat:
            return f"<i class='kst k0{' nw' if now else ''}' title='{enc(tip)}'><b>{enc(tx)}</b>{nr}</i>"
        return f"<span class='gc ks kd-{kind} k0' title='{enc(tip)}'><b>{enc(tx)}</b>{nr}</span>"
    tt = split_total(o, kind, sp)

    def tile(pt, cl):
        sh = ''
        if heat:
            v = _heat_shade(_f(pt['v']) / _f(peaks[pt['k']])) if peaks and _f(peaks.get(pt['k'])) > 0 and _f(pt['v']) > 0 else 0
            sh = f" style='--a:{_num(v)}%'"
        vx = '—' if pt['v'] is None else '0' if _f(pt['v']) <= 0 else split_num(pt['v'], nk)   # never recorded: a dash, never 0
        cost = '<small>' + enc(split_num(pt['c'], 'cost')) + '</small>' if pt.get('c') is not None else ''
        return f"<b class='kq k-{pt['k']} {cl}'{sh}>{enc(vx)}{cost}</b>"

    vs = sum(_f(x['v']) for x in sp['p4'])
    bar = '<span class=kb aria-hidden=true>' + ''.join(f"<i class='k-{x['k']}' style='flex-grow:{round(1000 * _f(x['v']) / max(1e-9, vs))}'></i>" for x in sp['p4'] if _f(x['v']) > 0) + '</span>'
    body = f"<span class=kr4>{''.join(tile(x, 'k4') for x in sp['p4'])}{''.join(tile(x, 'k2') for x in sp['p2'])}{tile(tt, 'kt')}</span>{bar}"
    if heat:
        return f"<i class='kst kd-{kind}{' nw' if now else ''}' title='{enc(tip)}'>{body}</i>"
    return f"<span class='gc ks kd-{kind}' title='{enc(tip)}'>{body}</span>"


def split_peaks(objs, kind):
    """Find peak values per split key and overall total across records."""
    pk = {}
    for o in (o for o in objs if o):
        sp = split_parts(o, kind)
        if not sp['ok']:
            continue
        for pt in sp['p4'] + sp['p2'] + [split_total(o, kind, sp)]:
            if _f(pt['v']) > _f(pk.get(pt['k'])):
                pk[pt['k']] = _f(pt['v'])
    return pk


def split_legend():
    sw = lambda k, lbl: f"<i class='lgk k-{k}'></i>{lbl}"
    return (f"<span class=kleg>Tokens: {sw('out', 'output')} {sw('in', 'fresh')} {sw('cw', 'cache write')} {sw('cr', 'cache read')} {sw('tot', 'total')} · "
            f"Time: {sw('mo', 'model')} {sw('to', 'tools')} {sw('wa', 'waiting')}</span>")


def split_head(kind):
    nm = ([('mo', 'Model', 'k4'), ('to', 'Tools', 'k4'), ('wa', 'Wait', 'k4'), ('mo', 'Model', 'k2'), ('tw', 'Tools+wait', 'k2')] if kind == 'time' else
          [('out', 'Out', 'k4'), ('in', 'Fresh', 'k4'), ('cw', 'C-write', 'k4'), ('cr', 'C-read', 'k4'), ('wk', 'Work', 'k2'), ('ca', 'Cache', 'k2')])
    return f"<span class='kst kh kd-{kind}'><span class=kr4>{''.join(f'<b class={chr(39)}kq k-{a} {c}{chr(39)}>{b}</b>' for a, b, c in nm)}<b class='kq k-tot kt'>Total</b></span></span>"


def legend(keys, info=''):
    """Format a compact swatch legend with optional tooltip explanation."""
    from bossy.lib.supervise_stats import enc as _enc   # WebUtility.HtmlEncode: ' -> &#39;, not html.escape's &#x27;
    enc = _enc(info)
    return f"<div class=hk>{keys}{f' <span class=hki tabindex=0 role=note title={chr(39)}{enc}{chr(39)} aria-label={chr(39)}{enc}{chr(39)}>&#9432;</span>' if info else ''}</div>"


# ---- budget: a tool + model's token budget, its handoff and run-stop fractions
def board_spend(e):
    """Format board spend ratio as `'<spend>k/<cap>k'` or `'—'`."""
    if e.get('spend') is None:
        return '—'
    cap = e['handoff'] if _f(e.get('handoff')) > 0 else e.get('budget')
    return f"{int(_f(e['spend']) / 1000)}k/{int(_f(cap) / 1000)}k"


def update_board_spend(active, board):
    """Refresh live board spend incrementally when token count changes by 5k+."""
    for e in (e for e in active if e and e.get('session')):
        tf1 = str(e.get('transcript') or '') or str((jsonio.read_json(osp.join(board, f"{e['session']}.json")) or {}).get('transcript') or '')
        sp1 = None
        if tf1:
            with contextlib.suppress(Exception):
                sp1 = os_.spend(tf1)
        if not sp1 or (e.get('spend') is not None and abs(_f(sp1.get('spend')) - _f(e['spend'])) < 5000):
            continue
        e['spend'] = sp1.get('spend')
        with contextlib.suppress(Exception):
            util.update_entry(osp.join(board, f"{e['session']}.json"), lambda x: dict(x, spend=sp1.get('spend')))


def show_board_rows(act, brief=False):
    """board show / join lines per run (returns the lines); brief (a crew join): one line per run, each agent with its items and a
    state other than working (padded rows with beat and spend were ~35 tokens per peer, ctxcut-5)."""
    if not act:
        return ['board: no other active agents']
    out = ['board (active agents):']
    g = {}
    for a in act:
        g.setdefault(str(a.get('run') or ''), []).append(a)
    _register_shown([run_shown_row(n, board_run_topic(x)) for n, x in g.items() if n] +
                    [['agent', str(a.get('agent')), re.sub('(?i)^area-', '', str(a.get('area') or '').strip()), str(a.get('type') or '').lower()] for a in act])
    from bossy.lib.supervise_stats import agent_label as label
    for name in sorted(g):
        rt = run_title(name, board_run_topic(g[name])) if name else ''
        if brief:
            its = lambda a: [x for x in re.split(r'[,\s]+', str(a.get('items') or '')) if x]   # whole ids: a cut one looks real
            who = [' '.join(x for x in (str(a.get('agent')), ','.join(its(a)[:2]) + (f' +{len(its(a)) - 2}' if len(its(a)) > 2 else ''),
                                        '' if a.get('status') == 'working' else str(a.get('status') or '')) if x)
                   for a in sorted(g[name], key=lambda a: str(a.get('agent')))]
            out.append(f"  run {rt or '(no run)'}{f' ({name})' if rt != name and name else ''}: {' · '.join(who)}"
                       f"{f' (rows: board show -Run {name})' if name else ''}")
            continue
        if name:
            out.append(f"  run {rt}{f' ({name})' if rt != name else ''}")
        for a in sorted(g[name], key=lambda a: str(a.get('agent'))):
            task = str(a.get('items') or '')
            cl = ','.join(osp.basename(str(w)) for w in _l(a.get('worktrees')) if w)
            al = label({'n': a.get('agent'), 'ar': a.get('area'), 'sub': a.get('type')})
            if re.sub(' · .*$', '', al) != str(a.get('agent')):
                al = f"{al} ({a.get('agent')})"
            hp = f"s{a['holderPid']}" if a.get('holderPid') else ''
            out.append(f"    {al:<24} {hp:<8} {task[:30]:<30} {cl[:22]:<22} {a.get('status')} | beat {util.hhmm(a.get('beat'))}{f' | spend {board_spend(a)}' if a.get('budget') else ''}")
    return out


def instr_cap(window):
    """Compute instruction token start, cap, and watch thresholds for a budget window."""
    ei = (config.example().get('budget') or {}).get('instructions') or {}
    s = lambda k: _f(config.setting(f'budget.instructions.{k}', ei.get(k)))
    cap, pc = s('cap'), s('capPct')
    if window > 0 and pc > 0:
        cap = min(cap, pc * window)
    st = s('start')
    cap = max(cap, st + s('skillAlways'))
    return {'start': int(st), 'cap': int(cap), 'watch': int(max(st, cap * s('watchAt')))}


def local_base():
    """True when this session's API base URL is a local model proxy (models.local.baseUrl's host:port, plus budget.localBaseUrls:
    other proxies), whatever ANTHROPIC_MODEL says."""
    u = str(os.environ.get('ANTHROPIC_BASE_URL') or '').lower()
    ex = (config.example().get('budget') or {}).get('localBaseUrls')
    own = re.sub(r'^\w+://|/.*$', '', str(config.setting('models.local.baseUrl', '') or '').lower())
    return bool(u) and any(str(p).lower() in u for p in [own] + _l(config.setting('budget.localBaseUrls', ex)) if p)


def model_tool(model=''):
    """Identify the active agent tool host (`local`, `claude`, `KIT_TOOL`, `claude (CLAUDECODE)`, or `unknown`)."""
    if re.match(r'^local/', model or '') or os.environ.get('KIT_TOOL') == 'local' or local_base():
        return 'local'
    if re.match(r'(?i)^(claude|fable|opus|sonnet|haiku)', model or ''):
        return 'claude'
    return os.environ.get('KIT_TOOL') or ('claude' if os.environ.get('CLAUDECODE') else 'unknown')


def model_override():
    """Return the active `{model, until}` override if `now < until`, else None."""
    m = str(config.setting('models.override.model', '') or '').strip()
    u = config.setting('models.override.until', '')
    if not m or not u or not re.match(r'^\d{4}-\d\d-\d\d', str(u)):
        return None
    end = parse_at(u)
    n = parse_at(params.now())
    return {'model': m, 'until': end} if end and n < end else None


def _until(ov):
    s = ov['until'].astimezone().strftime('%Y-%m-%d %H:%M %z')
    return s[:-2] + ':' + s[-2:]


def tiers(tool_=''):
    """Resolve model tier mappings (`models.tiers.<tool>`) with fallback and active override precedence."""
    tool_ = tool_ or model_tool()
    ex = (((config.example().get('models') or {}).get('tiers') or {}).get(tool_)) or {}
    lo = config.setting(f'models.tiers.{tool_}', None)
    ov = model_override() if tool_ == 'claude' else None
    t, up = {}, ''
    for k in ('strong', 'balanced', 'fast'):
        v = str((lo.get(k) if isinstance(lo, dict) and k in lo else ex.get(k)) or '')
        if v:
            up = v
        t[k] = ov['model'] if ov else up
    t['inherit'] = ''
    return t


def model_note():
    ov = model_override()
    return f"MODEL {ov['model']} until {_until(ov)}: pass model: '{ov['model']}' to every agent you spawn (models.override)" if ov else None


def model_arg():
    ov = model_override()
    return f", model: '{ov['model']}'" if ov else None


def resolve_plan_model(model, tool_=''):
    ov = model_override() if model and model != 'inherit' and (tool_ or model_tool()) == 'claude' else None
    return ov['model'] if ov else model


def supervise_flags_model_override(auto_fix: bool = False):
    """Supervise hook: emit one INFO flag while a model override is active."""
    ov = model_override()
    if not ov:
        return []
    m = ov['model']
    return [{'level': 'INFO', 'what': f'model override {m} until {_until(ov)}', 'kind': 'MODEL OVERRIDE',
             'action': (f"Pass model: '{m}' on every Agent spawn and in learny args.model; buildy / testy args: bossy.py launch -Check -ArgsFile <args file> [-Script testy.js] writes it, as the LAST key: "
                        f"config: {{ tiers: {{ fast: '{m}', balanced: '{m}', strong: '{m}' }} }} (their first step runs before the CONFIG line; the rest and resumes take it from that line); "
                        'models.tiers stays as it is: after until it applies again (kit.local.json models.override)')}]


def budget(tool='', model='', window=0, role=''):
    """Compute token budget, handoff, instruction cap, and source details for an agent run."""
    ex = config.example().get('budget') or {}

    def row(n):
        o = config.setting(f'budget.defaults.{n}', None)
        return o if o else ((ex.get('defaults') or {}).get(n) or {})

    tool_ = 'local' if local_base() else (tool or model_tool(model))   # the proxy serves every call of this session
    n, tok, src, mis = 'unknown', 0, '', ''
    env = os.environ.get
    if tool_ == 'claude':
        model = model or str(env('ANTHROPIC_MODEL') or '')
        cm = [x for x in _l(config.setting('budget.models', [])) if isinstance(x, dict) and not str(x.get('row')).startswith('local')] or _l(ex.get('models'))
        m = model.lower()
        mr = next((x for x in cm if x.get('match') and re.search(x['match'], m)), None)
        big = bool(mr) and mr.get('row') == 'claude-1m'
        if mr or re.search('claude|opus|sonnet|haiku', m):
            if env('CLAUDE_CODE_DISABLE_1M_CONTEXT') == '1':
                big = False
            n = 'claude-1m' if big else 'claude-200k'
            tok = _i(row(n).get('tokens'))
            if env('CLAUDE_CODE_AUTO_COMPACT_WINDOW'):
                tok, src = _i(env('CLAUDE_CODE_AUTO_COMPACT_WINDOW')), 'env CLAUDE_CODE_AUTO_COMPACT_WINDOW'
            if env('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE'):
                tok, src = min(tok, int((1e6 if big else 2e5) * _f(env('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE')) / 100)), 'env CLAUDE_AUTOCOMPACT_PCT_OVERRIDE'
    elif tool_ == 'local':
        n = 'local'
        lm = re.sub('^local/', '', model).lower() or str(env('ANTHROPIC_MODEL') or '').lower()
        lr = next((x for x in _l(config.setting('budget.models', [])) + _l(ex.get('models')) if isinstance(x, dict) and str(x.get('row')).startswith('local') and x.get('match') and re.search(x['match'], lm) and row(str(x['row']))), None) if lm else None
        if lr:
            n = str(lr['row'])
        elif local_base() and row('local-moe'):
            n = 'local-moe'   # a claude-named model behind the proxy: the served MoE's row
        tok = _i(row(n).get('tokens'))
        if window:
            tok, src = window, 'window given'
        elif _i(env('KIT_LOCAL_CTX')) > 0:
            if lr and tok != _i(env('KIT_LOCAL_CTX')):
                mis = f"CONTEXT MISMATCH: {lm} serves {_i(env('KIT_LOCAL_CTX'))} tokens, budget.defaults.{n}.tokens says {tok} -> set it to the served context (handoff follows the served one)"
            tok, src = _i(env('KIT_LOCAL_CTX')), 'served context (KIT_LOCAL_CTX)'
        elif lr:
            pass
        elif env('LLAMA_ARG_CTX_SIZE'):
            tok, src = _i(env('LLAMA_ARG_CTX_SIZE')), 'llama n_ctx (LLAMA_ARG_CTX_SIZE)'
        elif env('OLLAMA_CONTEXT_LENGTH'):
            tok, src = _i(env('OLLAMA_CONTEXT_LENGTH')), 'ollama OLLAMA_CONTEXT_LENGTH'
    if not tok:
        n, tok = 'unknown', _i(row('unknown').get('tokens'))
    if not src:
        src = row(n).get('source') or ''
    win = _i(config.setting('budget.window', ex.get('window')))
    if win <= 0:
        win = _i(ex.get('window'))
    dw = int(min(win, tok))
    h = _f(config.setting('budget.handoffAt', ex.get('handoffAt')))
    ho, by = int(tok * h), f'{n} {_num(h)} x ({src})'
    rv = config.setting(f'budget.agentCap.{role}', (ex.get('agentCap') or {}).get(role)) if role else None
    kc = _i(rv) if rv is not None else _i(config.setting('budget.agentCap.default', (ex.get('agentCap') or {}).get('default')))
    if 0 < kc < ho:
        ho, by = kc, f"kit budget {role if rv is not None else 'default'}"
    ic = instr_cap(dw)
    return {'tool': tool_, 'model': model, 'row': n, 'budget': tok, 'handoff': ho, 'capBy': by, 'handoffAt': h, 'design': dw, 'instrCap': ic['cap'], 'instrWatch': ic['watch'],
            'runStopAt': _f(config.setting('budget.runStopAt', ex.get('runStopAt'))), 'source': src, 'mismatch': mis}


# ---- handoffs: a budget handoff and its successor
def _items(s):
    return sorted(x for x in re.split(r'[,\s]+', str(s or '')) if x)


def run_lineage(ho, row):
    """Return True if two rows share a run or same type and area on a suffixed lineage."""
    strip = lambda r: re.sub(r'(?<=\d)[a-z]$', '', str(r or ''))
    return str(row.get('run')) == str(ho.get('run')) or bool(ho.get('run') and ho.get('type') and row.get('type') == ho.get('type') and str(row.get('area') or '') == str(ho.get('area') or '')
                                                                and strip(row.get('run')) == strip(ho.get('run')))


def area_heir(ho, row):
    """Return True if another agent of the same type works on the same area, items, or worktree within a run."""
    return (str(row.get('run')) == str(ho.get('run')) and row.get('agent') != ho.get('agent') and (not ho.get('type') or not row.get('type') or row['type'] == ho['type'])
            and ((str(ho.get('area') or '') and str(row.get('area') or '') == str(ho['area'])) or (str(ho.get('items') or '') and _items(row.get('items')) == _items(ho['items']))
                 or any(w and w in _l(row.get('worktrees')) for w in _l(ho.get('worktrees')))))


def handoffs(hours=48, except_='', close=False):
    """Collect open handoffs and close completed ones (`continuedBy: 'closed: <why>'`)."""
    rows, tr = read_json_files(paths.kit_path('board')), None
    n = util.now()
    out = []
    for ho in rows:
        bt = parse_at(ho.get('beat'))
        if not ho.get('handoffBrief') or ho.get('continuedBy') or not bt or (n - bt).total_seconds() / 3600 >= hours:
            continue
        succ = [r for r in rows if (((r.get('agent') == ho.get('agent') and (str(r.get('run')) == str(ho.get('run')) or not ho.get('run') or ho.get('agent') == ho.get('type')))   # no run: its id rejoining under a run continues it
                                     or (r.get('agent') != ho.get('agent') and run_lineage(ho, r) and str(r.get('run')) != str(ho.get('run'))) or area_heir(ho, r))
                                    and r.get('session') != except_ and r.get('session') != ho.get('session') and r.get('joined') and parse_at(r['joined']) and parse_at(r['joined']) > bt)]
        if succ:
            continue
        if tr is None:
            tr = jsonio.read_tracking() or {}
        why = handoff_done(ho, rows, tr, except_)
        if why and close and ho.get('_file'):
            util.update_entry(ho['_file'], lambda x, w=why: dict(x, continuedBy=f'closed: {w}'))
        if not why:
            out.append(ho)
    return out


def _unmerged(run):
    return _git('branch', '--list', '--no-merged', 'origin/main', f'kit/{run}').strip()


def handoff_done(ho, rows, tr, except_=''):
    """Determine why a handoff has no remaining work to continue, or '' if still open."""
    tasks = (tr or {}).get('tasks') or {}
    its = _items(ho.get('items'))
    if not its and ho.get('handoffBrief'):
        try:
            with open(ho['handoffBrief'], encoding='utf-8', errors='replace') as fh:
                hd = fh.readline()
        except OSError:
            hd = ''
        its = [t for t in tasks if re.search(('(?i)(?:tasks?\\s+|#)' if re.fullmatch(r'\d+', str(t)) else '(?<![A-Za-z0-9-])') + re.escape(str(t)) + '(?![A-Za-z0-9-])', hd)]
    if its and all(tasks.get(t) and (tasks[t].get('done') or tasks[t].get('allMergedAt') or re.fullmatch(r'closed|promoted|inTest|merged', str(tasks[t].get('status') or ''))) for t in its):
        return f"items {','.join(its)} merged"
    bt = parse_at(ho.get('beat'))
    if ho.get('run'):
        lr = [x for x in read_json_files(paths.kit_path('launches'), 'self-*.json') if str(x.get('run')) == str(ho['run'])]
        if not [x for x in lr if not x.get('completed') or x.get('next') or x.get('budgetStopped')] and [x for x in lr if parse_at(x.get('completed')) and bt and parse_at(x['completed']) >= bt]:
            return f"run {ho['run']} finished"
    within = lambda r: r.get('joined') and parse_at(r['joined']) and bt and bt < parse_at(r['joined']) < bt + datetime.timedelta(hours=6)   # param-ok: handoff successor window
    nx = sorted((r for r in rows if r.get('session') != ho.get('session') and r.get('session') != except_ and ho.get('subject') and r.get('type') == ho.get('type')
                 and str(r.get('subject') or '') == str(ho['subject']) and within(r)), key=lambda r: str(r.get('joined')))
    if nx:
        return f"{nx[0].get('agent')} continued"
    wts = [w for w in _l(ho.get('worktrees')) if w]
    ho_its = ','.join(sorted(its))
    lin = sorted((r for r in rows if r.get('session') != ho.get('session') and r.get('session') != except_ and r.get('type') == ho.get('type') and r.get('status') == 'left'
                  and not r.get('handoffBrief') and within(r)
                  and ((ho.get('run') and re.fullmatch(re.escape(str(ho['run'])) + r'-\d+', str(r.get('run') or ''))) or re.fullmatch(re.escape(str(ho.get('agent'))) + r'-\d+', str(r.get('agent') or ''))
                       or (ho.get('type') == 'kitty' and any(w and w in wts for w in _l(r.get('worktrees')))) or (ho_its and ','.join(_items(r.get('items'))) == ho_its))), key=lambda r: str(r.get('joined')))
    if lin and not (ho.get('type') == 'kitty' and ho.get('run') and _unmerged(ho['run'])):
        return f"{lin[0].get('agent')} ({lin[0].get('run')}) reported"
    if ho.get('type') == 'kitty' and ho.get('run') and wts and not [w for w in wts if osp.exists(w)] and not _unmerged(ho['run']):
        return f"kit/{ho['run']} landed"
    return ''


def handoff_by_workflow(hh):
    """Return True while a workflow run managing this handoff is still live."""
    t = str(hh.get('transcript') or '')
    m = re.search(r'[\\/]workflows[\\/](wf_[^\\/]+)[\\/]agent-[^\\/]+\.jsonl$', t)
    if not m:
        return False
    wid, wd = m.group(1), osp.dirname(t)
    if not osp.exists(wd):
        return False
    sf = osp.join(osp.dirname(osp.dirname(osp.dirname(wd))), 'workflows', f'{wid}.json')
    if osp.exists(sf):
        st = str((jsonio.read_json(sf) or {}).get('status') or '')
        if st and st != 'running':
            return False
    sm = 3 * fparam('supervise.stuckMinutes')
    bt = parse_at(hh.get('beat'))
    if not bt or (util.now() - bt).total_seconds() / 60 >= sm:
        return False
    own = [x for x in read_json_files(paths.kit_path('launches'), 'self-*.json') if re.match(r'^self-(buildy|testy)-', osp.basename(x.get('_file', ''))) and str(x.get('run')) == str(hh.get('run')) and not x.get('completed')]
    lw = status.workflow_last_write(wd)
    return bool(own) and (util.now() - parse_at(lw)).total_seconds() / 60 < sm


# ---- limits: a model's usage limit -> one ACT per limit with its reset time
def usage_limits(hours=3, tail_bytes=65536):
    """Scan recent agent transcript tails within `hours` for usage-limit notices."""
    cut = clock.now() - datetime.timedelta(hours=hours)
    got = {}
    for wd in _l(status.recent_workflow_dirs(hours=hours)):
        wdp = wd if isinstance(wd, str) else getattr(wd, 'path', None) or str(wd)
        for f in sorted(glob.glob(osp.join(glob.escape(wdp), 'agent-*.jsonl'))):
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
            if 'usage_limit_reached' not in tx:
                continue
            mm = re.search(r'"text":"(You[^"]{0,40}hit your [^"]{0,160})"', tx)
            msg = mm.group(1).replace('\\u00b7', '·') if mm else 'usage limit reached'
            mds = re.findall(r'"model":"(claude-[^"]+)"', tx)
            mdl = mds[-1] if mds else 'a model'
            lm = got.setdefault(msg, {'text': msg, 'models': [], 'runs': [], 'at': mt})
            if mdl not in lm['models']:
                lm['models'].append(mdl)
            if osp.basename(wdp) not in lm['runs']:
                lm['runs'].append(osp.basename(wdp))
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
                    'action': 'buildy / testy steps retry once on the next tier with another model (<label>@up; one model in every tier: none); until the reset: point that tier at an available model (kit.local.json models.tiers), then resume the stopped run (bossy.py resume -All)'})
    return out


# ---- workflow config: the CONFIG line of launch -Self
def add_resume_config(aj, leaf):
    """Append today's config to recovered run args, replacing only the trailing config key."""
    t = str(aj).rstrip()
    if leaf not in ('buildy.js', 'testy.js') or not re.fullmatch(r'\{[\s\S]*\S[\s\S]*\}', t):
        return aj
    i = t.rfind(',"config":{')
    if i > 0:
        try:
            json.loads(t[i + 10:len(t) - 1])
            t = t[:i] + '}'
        except ValueError:
            pass
    wc = workflow_config(None)
    return f"{t[:-1]},\"config\":{_dump({'tiers': wc['tiers'], 'models': wc['models']})}}}"


def add_launch_override(file, leaf=''):
    """Write an active models.override as the trailing key in the args file."""
    ov = model_override() if model_tool() == 'claude' else None
    if not ov or not file or not osp.exists(file):
        return None
    with open(file, encoding='utf-8-sig') as fh:
        raw = fh.read().rstrip('\r\n')
    try:
        la = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(la, dict):
        return None
    leaf = leaf or ('testy.js' if 'items' in la and 'agents' not in la else 'buildy.js')
    ct = (la.get('config') or {}).get('tiers') if isinstance(la.get('config'), dict) else None
    if all(str(ct.get(k) if isinstance(ct, dict) else '') == ov['model'] for k in ('fast', 'balanced', 'strong')):
        return None
    new = add_resume_config(raw, leaf)
    if new == raw:
        return None
    jsonio.write_atomic(file, new)
    return f"MODEL OVERRIDE {ov['model']}: config (tiers, models) written as the last key of {file} (fnv {paths.fnv(new)}): launch with the file's args"


LEGACY_ARGS = {'verify': ('steps.test.verify',), 'learn': ('steps.dev.learn', 'steps.test.learn'), 'envFixCycles': ('ask.envFixCycles',)}   # launch arg -> its leaf keys


def workflow_steps(run_args, leaf):
    """CONFIG steps of a workflow: {_: key -> value, by: agent id -> its differing values, refused: [why]} (_kit/steps.py; workflows: stepOn)."""
    from _kit import steps
    reg = steps.registry()
    info = lambda k, run: steps.step(k, run=run, info=True)
    wf = re.sub(r'\.js$', '', leaf)
    fam = {'buildy': 'steps.dev.', 'testy': 'steps.test.', 'learny': 'steps.learn.', 'tidy': 'steps.learn.'}.get(wf, f'steps.{wf}.')   # the flow's leaves (gates and precheck codes: scripts read them)
    keys = [k for k, v in reg.items() if not k.startswith(('_', 'steps.dev.gate.', 'steps.dev.precheck.')) and (k.startswith(fam) or k.startswith('ask.') or k.startswith('testing.')
                                                                                                     or (leaf and f'workflows/{leaf}' in _l((v or {}).get('reads') if isinstance(v, dict) else None)))]
    ra = run_args or {}
    pins = dict(ra.get('steps') or {})
    for arg, ks in LEGACY_ARGS.items():   # a legacy launch arg is a run pin: class b still needs args.stepsDecision (refused, listed)
        if ra.get(arg) is not None:
            for k in ks:
                pins.setdefault(k, {True: 'on', False: 'off'}.get(ra[arg], ra[arg]) if isinstance(ra[arg], bool) else ra[arg])
    run = {'steps': pins or None, 'stepsDecision': ra.get('stepsDecision')}
    base, by, ref = {}, {}, []
    for k in keys:
        i = info(k, run)
        base[k] = i.get('value')
        if i.get('refused'):
            ref.append(f"{k} ({'class c: fixed' if i.get('class') == 'c' else i.get('source') if 'locked' in str(i.get('source') or '') else f"class {i.get('class')}: needs args.stepsDecision"})")
    rn = [str(n).lower() for r in _l(config.setting('repos', [])) if isinstance(r, dict) for n in _l(r.get('name')) + _l(r.get('aliases')) if n]
    for ag in (a for a in _l(ra.get('agents')) if isinstance(a, dict)):
        hay = ' '.join(str(x) for x in _l(ag.get('paths')) + _l(ag.get('branch')) + _l(ag.get('branches'))).lower()
        rs = [n for n in rn if re.search(rf'(^|[\s/\\:]){re.escape(n)}([\s/\\:!]|$)', hay)]
        d = {}
        for k in keys:
            v = steps.step(k, str(ag.get('kind') or ''), rs, run)
            if _dump(v) != _dump(base[k]):
                d[k] = v
        if d:
            by[str(ag.get('id'))] = d
    return {'_': base, 'by': by, 'refused': ref}


def workflow_config(run_args, leaf=''):
    """Assemble the complete workflow configuration (models, tiers, repo roles, fallbacks, serial repos, QA lanes, steps)."""
    roles, local, serial = {}, {}, []
    for r in (r for r in _l(config.setting('repos', [])) if isinstance(r, dict)):
        nm = [str(n).lower() for n in _l(r.get('name')) + _l(r.get('aliases')) if n]
        if r.get('role'):
            for n in nm:
                roles[n] = str(r['role']).lower()
        if [x for x in _l(r.get('appendOnly')) if x]:
            serial += nm
        if str(r.get('localTest') or '') in ('optional', 'none'):
            for n in nm:
                local[n] = 'unit' if str(r.get('localFallback') or '') == 'unit' or (isinstance(r.get('ci'), dict) and r['ci'].get('mrPipelines') is False) else 'ci'
    plain = lambda o: ({k: v for k, v in o.items() if not k.startswith('_')} or None) if isinstance(o, dict) else None
    md = plain(config.setting('models', None))
    ov = model_override() if model_tool() == 'claude' else None
    if md:
        md.pop('runOn', None)
    from bossy.lib import outcomes
    from crafty.lib import local_model, process_gates
    ro = local_model.run_on_config()
    if ov:
        md = md or {}
        for k in list(md):
            if isinstance(md[k], str) and md[k] and md[k] not in ('fast', 'balanced', 'strong', 'inherit') and not k.endswith('Effort'):
                md[k] = ov['model']
    wc = {'models': md, 'tiers': tiers(), 'roles': roles, 'local': local, 'serial': serial, 'humanDoc': bool([d for d in process_gates.process_docs() if d.get('key') == 'testing-doc']),
          'qaLanes': plain(config.setting('qa.lanes', None)), 'intermittentRx': str(config.setting('qa.intermittentRx', '') or ''), 'relaunchTries': _i(param('workflows.relaunchTries')), 'maxHandoffs': {'buildy': _i(param('buildy.maxHandoffs')), 'testy': _i(param('qa.maxHandoffs'))}, 'retestShare': fparam('qa.retestShare'), 'brokenShare': fparam('qa.brokenShare'), 'intermittentAttempts': _i(param('qa.intermittentAttempts')), 'prepareWaitSec': _i(param('qa.prepareWaitSec')), 'prepareRuns': _i(param('qa.prepareRuns'))}
    if ro:
        wc['runOn'] = ro
    if str(leaf).lower().startswith('testy'):   # launch.py's testy match
        from pokey.lib.results import RESULTS
        wc['results'] = list(RESULTS)   # the tester schema's result enum (one owner: pokey)
    if leaf:
        wc['steps'] = workflow_steps(run_args, leaf)
        lw = outcomes.local_waiver_rules() if leaf == 'buildy.js' else []
        if lw:
            wc['localWaiverRule'] = lw[0]   # a standing rule id (the key, else the owner's approved auto local-waiver rule; no steps.registry mode)
    mh, raw = process_gates.merge_held, config.setting('holdMerge', None)   # the one hold check; the workflow only looks names up
    names = {str(n).lower() for r in _l(config.setting('repos', [])) if isinstance(r, dict) for n in _l(r.get('name')) + _l(r.get('aliases')) if n} | {str(x).lower() for x in _l(raw) if isinstance(x, str)}
    hm = True if mh('\0') else sorted(n for n in names if mh(n))
    if hm:
        wc['holdMerge'] = hm
    return wc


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

    def kept(r):
        if str(r.get('status')) == 'running':
            return True
        t = parse_at(r.get('started') or r.get('at'))
        return bool(t) and t >= stats_from

    uo['runs'] = [r for r in u.get('runs') or [] if r and kept(r)]
    uo['days'] = [d if str(d.get('day')) >= cut_day else {'day': str(d.get('day')), 'tok': None, 'cost': None, 'runs': None, 'merged': None} for d in u.get('days') or [] if d]
    if u.get('mrList') is not None:
        uo['mrList'] = [m for m in u['mrList'] if m and str(m.get('day')) >= cut_day]
    if str((u.get('merged') or {}).get('source')) == 'host':
        uo['merged'] = {'source': 'host', 'user': u['merged'].get('user'), 'n': len(uo.get('mrList') or [])}
    wf = [s for r in uo['runs'] for s in r.get('steps') or [] if s]
    end = [s for s in wf if s.get('result') in ('pass', 'empty', 'fail', 'stopped')]
    if u.get('rates') is not None:
        uo['rates'] = step_rates(end, wf)
    return uo
