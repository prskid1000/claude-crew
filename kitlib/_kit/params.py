"""Tunable parameters (kitlib/bossy/params.registry.json): read,
observe, learn. State: param-state (one JSON, the learn pass is its one writer), <cache>/params-hot.json (effective values;
kitbag.py, kit_config.py, lib/browser.py read it too), log streams params (obs, trig) and params-changes.
Each def names its old function.
Sections: L24-102 values · L105-212 read · L215-307 observe · L310-446 math · L449-742 learn
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime as dt, json, math, os, re
import os.path as osp

from . import clock, paths
from .config import setting
from .jsonio import read_json, read_text, write_atomic
from .locks import locked

_REG_ALL = read_json(osp.join(paths.KITLIB, 'bossy', 'params.registry.json'), {}) or {}
_REG = _REG_ALL.get('params') or {}
_RENAMED = _REG_ALL.get('_renamed') or {}   # old key -> new key: learned state moves with the setting
_MEMO = {}
_URGENT = ('fail', 'newCtx', 'newRule', 'load', 'wake', 'reboot', 'deploy')
_G = 1.02 / 0.98   # DDSketch: 2% relative accuracy
_BOOT = []


# ---- values: time, numbers, registry specs
def _dt(v):
    """A stamp / datetime -> aware datetime (naive = local); None or unparsable -> None."""
    return clock.parse(v)


def now():
    """Return current time from KIT_NOW (test override) or local clock, aware."""
    return clock.now()


def _n(x):
    """A number as text: 12 not 12.0; None -> ''."""
    if x is None:
        return ''
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _num(x):
    """A double as ConvertTo-Json writes it (integral -> int)."""
    return int(x) if isinstance(x, float) and x.is_integer() else x


def _days(a, b):
    """Days from b to a; a missing or unparsable time is infinitely old (dropped from every window)."""
    return (a - b).total_seconds() / 86400 if a and b else math.inf


def _host():
    if n := os.environ.get('COMPUTERNAME'):
        return n
    import socket
    return socket.gethostname()


def spec(key):
    """Parse param registry spec string or dict into normalized spec fields (how='config' is fixed/never learned)."""
    r = _REG.get(key)
    if not r:
        return None
    o = {'how': 'quantile', 'q': 0.95, 'k': 1.5, 'up': 0.25, 'down': 0.1, 'min': 5, 'safe': 'up', 'gate': '', 'class': '', 'sample': 1, 'spec': str(r)}
    if isinstance(r, str):
        w = r.split()
        o['how'] = w[0]
        for x in w[1:]:
            kv = x.split('=', 1)
            o[kv[0]] = float(kv[1]) if len(kv) > 1 and re.fullmatch(r'[\d.]+', kv[1]) else (kv[1] if len(kv) > 1 else None)
    else:
        o.update(r)
        if r.get('kind') and r.get('kind') != 'learn':
            o['how'] = 'config'
        o['spec'] = json.dumps(r, separators=(',', ':'), ensure_ascii=False)
    o['down'] = min(0.1, float(o['down']))   # a risky step (toward failures): at most 10%
    if not o.get('win'):
        o['win'] = {'structural': 60, 'timing': 14, 'counter': 7}.get(str(o.get('tier') or ''), 90)   # observation window (days)
    return o


def clamp(spec_, d):
    """Compute [lo, hi] learning bounds from spec floor/ceil, default/4..x4, and hard owner cap."""
    s = spec_ or {}
    if s.get('ceil'):
        hi = float(s['ceil'])
    elif str(s.get('unit') or '') == '%':
        hi = min(100, 4 * d)
    elif d <= 1 and (str(s.get('unit') or '') in ('ratio', 'share') or str(s.get('src') or '') == 'share'):
        hi = 1
    else:
        hi = 4 * d
    if s.get('cap'):
        hi = min(hi, float(s['cap']))
    return [float(s['floor']) if s.get('floor') else d / 4, hi]


def keys(learned=False):
    """List parameter keys from registry (optionally filtered to learnable keys when learned=True)."""
    return [k for k in _REG if not learned or (spec(k) or {}).get('how') != 'config']


# ---- read: state, hot file, resolve
def read_params(strict=False):
    """the param state; strict (writers): a broken file raises, never overwritten."""
    f = paths.kit_path('param-state')
    if strict and not osp.exists(f):
        return {}
    try:
        s = json.loads(read_text(f) or 'null')
        return s if isinstance(s, dict) else {}
    except ValueError as e:
        if strict:
            raise ValueError(f'param state {f} unreadable: {e}') from None
        return {}


def resolve(key, default=None, context='', st=None, kit=None):
    """the one resolver (stdlib + config only): KIT_PARAM_<KEY> (0 too) > config <key>[.<context>] (then a _renamed
    old key) > pin > learned (params.learning on) > default -> (value, source); kit: another kit's layers (kit_config.kit_param)."""
    st = st or {}
    ev = os.environ.get('KIT_PARAM_' + re.sub(r'\W', '_', key).upper())
    try:
        if ev:
            return float(ev), 'env'
    except ValueError:   # a non-numeric env: the next layers decide
        pass
    olds = [o for o, n in _RENAMED.items() if n == key]   # a layer migrate has not moved yet: its old key still sets it
    for p in [key] + ([f'{key}.{context}'] if context else []) + olds:
        c = setting(p, None, kit)
        if c is not None and isinstance(c, (int, float, bool, str)):
            return c, 'pin (kit.local.json)'
    pins = st.get('pins') or {}
    pn = pins.get(f'{key}|{context}')
    if pn is None:
        pn = pins.get(f'{key}|')   # a pin without context: every context
    if pn is not None:
        return (pn.get('value') if isinstance(pn, dict) else None), 'pin'
    e = ((st.get('byKey') or {}).get(key) or {}).get(context or '_') or {}
    if e.get('value') is not None and str(setting('params.learning', 'on', kit)) == 'on':
        return float(e['value']), 'learned'
    return default, ('default (learned in shadow)' if e.get('rec') is not None else 'default')


def hot():
    """<cache>/params-hot.json (pins, learned values, wakeAt, priority), rebuilt when param-state changed;
    src = its write time in .NET ticks + size."""
    f = paths.kit_path('param-state')
    try:
        s0 = os.stat(f)
    except OSError:
        return {}
    src = f'{paths.file_ticks(f)}|{s0.st_size}'
    h = osp.join(paths.kit_path('cache'), 'params-hot.json')
    o = read_json(h)
    if isinstance(o, dict) and o.get('src') == src:
        return o
    s = read_params()
    out = {'src': src, 'pins': s.get('pins'), 'wakeAt': s.get('wakeAt'), 'priority': s.get('priority'), 'priorityRuns': s.get('priorityRuns'), 'byKey': {}}
    for k, byc in (s.get('byKey') or {}).items():
        for c, e in (byc.items() if isinstance(byc, dict) else ()):
            if isinstance(e, dict) and e.get('value') is not None:
                out['byKey'].setdefault(k, {})[c] = {'value': e['value']}
    try:
        write_atomic(osp.join(paths.kit_path('cache', create=True), 'params-hot.json'), json.dumps(out, separators=(',', ':'), ensure_ascii=False))
    except OSError:
        pass
    return out


def _memo(key, getter):
    from .os_ import memo
    return memo(_MEMO, key, 60, getter)


def state():
    """Load cached parameter learning state (hot cache refreshed every 60 s)."""
    return _memo('state', hot)


def param(key, default=None, context=''):
    """Resolve effective parameter value safely without raising (registered default.<context> beats fallback default arg)."""
    sp = spec(key) or {}
    reg = sp.get(f'default.{context}', sp.get('default')) if context else sp.get('default')
    default = reg if reg is not None else default
    try:
        return resolve(key, default, context, state())[0]
    except Exception:
        return default


def num(key, default=None, context='') -> float:
    """Read parameter value parsed as float (0.0 when unset or non-numeric)."""
    v = param(key, default, context)
    try:
        return float(v) if v is not None and not isinstance(v, (dict, list)) else 0.0
    except (TypeError, ValueError):
        return 0.0


def load_tags():
    """Read recent (<1 h) sweep machine load tags {availGB, cpu, agents, lb: 'busy'|'calm'}, else {lb: ''}."""
    def get():
        l = (read_json(paths.kit_path('supervise-state')) or {}).get('load') or {}
        at = _dt(l.get('at')) if isinstance(l, dict) else None
        if not at or (now() - at).total_seconds() >= 3600:
            return {'lb': ''}
        busy = float(l.get('cpu') or 0) >= 80 or float(l.get('agents') or 0) >= float(param('supervise.manyAgents') or 0)
        return {'availGB': l.get('availGB'), 'cpu': l.get('cpu'), 'agents': l.get('agents'), 'lb': 'busy' if busy else 'calm'}
    return _memo('load', get) or {'lb': ''}


# ---- observe: obs, elapsed, triggers, wake
def write_log(stream, event, fields):
    """log.write_log, loaded on the first line: a hook that only reads a param never pays for the mask's rules."""
    from .log import write_log as w
    w(stream, event, fields)


def add_obs(key, value, context='', result='ok', default=0):
    """Append parameter observation log entry (ok | fail | timeout | oom | short) without raising."""
    try:
        sp = spec(key)
        if not sp or sp['how'] == 'config' or str(setting('params.learning', 'on')) == 'off':
            return
        default = float(default or 0)
        if default <= 0 and sp.get('default'):
            default = float(sp['default'])
        t = now()
        w = 1
        if result == 'ok' and float(sp.get('sample') or 1) > 1:   # 1 in N ok lines, weight N; failures always
            ms = round((t.replace(tzinfo=None) - dt.datetime(1, 1, 1)) / dt.timedelta(milliseconds=1))
            if ms % int(sp['sample']):
                return
            w = int(sp['sample'])
        if not _BOOT:
            from .leases import boot_time
            _BOOT.append(boot_time().astimezone().isoformat(timespec='minutes'))   # a reboot changes it
        ld = load_tags()
        o = {'at': paths.kit_stamp('stored', t), 'key': key, 'ctx': context, 'v': _num(round(float(value), 3)), 'r': result, 'd': _num(default),
             'w': w, 'boot': _BOOT[0], 'host': _host(), 'lb': ld.get('lb')}
        if ld.get('availGB') is not None:
            o['load'] = {'availGB': ld['availGB'], 'cpu': ld['cpu'], 'agents': ld['agents']}
        wk = _dt(state().get('wakeAt'))
        if wk and (t - wk).total_seconds() / 60 < 60:
            o['wake'] = round((t - wk).total_seconds() / 60)
        write_log('params', 'obs', o)
    except Exception:
        pass


def add_elapsed(key, seconds, failed=False, context=''):
    """Record elapsed duration against param threshold in its configured unit (marking >=90% timeouts); never raises."""
    try:
        u = {'ms': 1000, 's': 1, 'min': 1 / 60, 'h': 1 / 3600}.get(str((spec(key) or {}).get('unit') or ''))
        if not u:
            return
        v = float(seconds) * u
        to = v >= 0.9 * float(param(key, None, context))
        if failed and not to:
            return
        add_obs(key, v, context, 'timeout' if to else 'ok')
    except Exception:
        pass


def add_trigger(why, key='*', context=''):
    """Record an external reset/re-evaluation trigger for param learning (wake, reboot, deploy)."""
    write_log('params', 'trig', {'at': paths.kit_stamp('stored', now()), 'key': key, 'ctx': context, 'why': why})


def _last_wake():
    """Windows: the last Power-Troubleshooter event 1 (resume) time; None elsewhere or on error."""
    if os.name != 'nt':
        return None
    from .proc import run_exe
    q = "*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and (EventID=1)]]"
    r = run_exe('wevtutil', ['qe', 'System', f'/q:{q}', '/c:1', '/rd:true', '/f:xml'], timeout=num('params.wakeQuerySec'))
    m = re.search(r"SystemTime='([^']+)'", r.out or '') if r.code == 0 else None
    return _dt(re.sub(r'(\.\d{6})\d*', r'\1', m.group(1))) if m else None


def wake_due():
    """Detect system reboot or sleep wake since last SessionStart check -> 'reboot' | 'wake' | None."""
    from .leases import boot_time
    boot, wake = _dt(boot_time()), _last_wake()
    f = paths.kit_path('param-state', create=True)
    why = None
    with locked(f):
        s = read_params(strict=True)
        sb, sw = _dt(s.get('boot')), _dt(s.get('wake'))   # an unparsable stored time counts as none
        if boot and sb and abs((boot - sb).total_seconds()) / 60 > 2:
            why = 'reboot'
        elif wake and sw and wake > sw + dt.timedelta(seconds=1):
            why = 'wake'
        if why:
            s['wakeAt'] = paths.kit_stamp('stored', wake if why == 'wake' else boot)
        if boot:
            s['boot'] = paths.kit_stamp('stored', boot)
        if wake:
            s['wake'] = paths.kit_stamp('stored', wake)
        write_atomic(f, json.dumps(s, separators=(',', ':'), ensure_ascii=False))
    if why:
        add_trigger(why)
    return why


# ---- math: quantiles, sketches, windows, recommendations
def quantile(v, q, w=None):
    """Compute weighted quantile q from weighted observations (None if empty)."""
    v = list(v or [])
    if not v:
        return None
    w = list(w) if w else [1.0] * len(v)
    ix = sorted(range(len(v)), key=lambda i: v[i])
    tot, acc = sum(w), 0.0
    for i in ix:
        acc += w[i]
        if acc >= q * tot - 1e-9:
            return v[i]
    return v[ix[-1]]


def add_sketch(h, v, w=1):
    """Bucket observation value v with weight into DDSketch histogram."""
    i = str(int(math.ceil(math.log(v) / math.log(_G)))) if v > 0 else 'z'
    h[i] = float(h.get(i) or 0) + w


def sketch_value(i):
    """Return representative float value for a DDSketch bucket index key."""
    return 0.0 if i == 'z' else 2 * math.pow(_G, int(i)) / (_G + 1)


def update_window(e, now_, new):
    """raw obs kept 14 d and at most 50; older ok ones roll into hourly sketches (kept 90 d)."""
    if not isinstance(e.get('hr'), dict):
        e['hr'] = {}

    def roll(x):
        at = _dt(x[0])
        if x[2] == 'ok' and at:
            hk = at.astimezone().strftime('%Y-%m-%dT%H:00')
            if not isinstance(e['hr'].get(hk), dict):
                e['hr'][hk] = {}
            add_sketch(e['hr'][hk], float(x[1]), float(x[3]) if len(x) > 3 and float(x[3] or 0) > 0 else 1)
    allx = [x for x in (e.get('obs') or []) if x] + ([new] if new else [])
    wl = []
    for x in allx:
        if _days(now_, _dt(x[0])) <= 14:
            wl.append(x)
        else:
            roll(x)
    while len(wl) > 50:
        roll(wl.pop(0))
    e['obs'] = wl
    for hk in list(e['hr']):
        if _days(now_, _dt(hk)) > 90:
            del e['hr'][hk]


def history(e):
    """Expand DDSketch buckets into weighted historical observations [hour, value, 'ok', weight]."""
    hr = e.get('hr') or {}
    return [[hk, sketch_value(i), 'ok', float(hr[hk][i])] for hk in sorted(hr) for i in hr[hk]]


def rec(spec_, obs, cur, now_, since=None):
    """Compute parameter tuning recommendation (quantile | peak | ewma | aimd) filtering spikes (> median + 5 MAD) with CUSUM drift detection."""
    if spec_['how'] == 'config':
        return None
    allo = list(obs or [])
    ok = [x for x in allo if x[2] in ('ok', 'short')]
    sd_ = _dt(since)
    new = [x for x in allo if not sd_ or _dt(x[0]) > sd_]
    mn = float(spec_['min'])
    if spec_['how'] == 'aimd':
        if len(new) < mn or any(x[2] != 'ok' for x in new):
            return None
        return {'v': cur * 1.1, 'n': len(allo), 'conf': 1, 'why': 'quiet: +10% (AIMD)'}
    okv = [float(x[1]) for x in ok if x[2] == 'ok']
    hang = len(okv) >= 5 and quantile(okv, 0.99) < 0.1 * cur
    if spec_['how'] == 'quantile' and len(new) >= mn and sum(1 for x in new if x[2] == 'timeout') > 0.1 * len(new):
        if hang:
            return {'v': cur, 'n': len(allo), 'conf': 1, 'why': 'timeouts are hangs (ok p99 < 0.1 x the value): retry, never raise'}
        return {'v': cur * (1 + float(spec_['up'])), 'n': len(allo), 'conf': 1, 'why': 'over 10% timed out: step up'}
    v = [float(x[1]) for x in ok]
    wt = [float(x[3]) if len(x) > 3 and float(x[3] or 0) > 0 else 1.0 for x in ok]
    if len(v) < max(1.0, mn):   # min 0 and no ok values: nothing to learn from
        return None
    med = quantile(v, 0.5) or 0.0
    mad = quantile([abs(y - med) for y in v], 0.5) or 0.0
    why, drift = '', False
    if mad > 0:
        keep = [i for i in range(len(v)) if v[i] <= med + 5 * mad]
        if len(keep) < len(v):
            why = f'{len(v) - len(keep)} spike(s) dropped; '
        ok, wt, v = [ok[i] for i in keep], [wt[i] for i in keep], [v[i] for i in keep]
    lg = [math.log(max(1e-6, y)) for y in v]
    lm = quantile(lg, 0.5)
    ls = 1.4826 * quantile([abs(y - lm) for y in lg], 0.5)
    if ls > 0 and len(v) >= 10:
        hi = lo = 0.0
        cut = -1
        for i, y in enumerate(lg):
            z = (y - lm) / ls
            hi, lo = max(0.0, hi + z - 0.5), max(0.0, lo - z - 0.5)
            if hi > 4.5 or lo > 4.5:
                cut, hi, lo = i, 0.0, 0.0
        if cut >= 0:
            fr = max(0, int(min(cut, len(v) - mn)))
            ok, wt, v = ok[fr:], wt[fr:], v[fr:]
            why += 'drift (CUSUM): window restarted; '
            drift = True
    k = float(spec_['k'])
    if spec_['how'] == 'peak':
        w = [wt[i] * math.pow(0.5, max(0.0, _days(now_, _dt(ok[i][0]))) / 7) for i in range(len(ok))]
        x = quantile(v, 0.95, w) * k
        oom = [float(o[1]) for o in allo if o[2] == 'oom']
        if oom:
            x = max(x, 1.2 * max(oom))
            why += 'OOM bump; '
        why += f'peak q95 x{_n(k)}'
    elif spec_['how'] == 'ewma':
        m, var = v[0], 0.0
        for y in v:
            dl = y - m
            m += 0.3 * dl
            var = 0.7 * (var + 0.3 * dl * dl)
        x = m + k * math.sqrt(var)
        why += f'ewma + {_n(k)} sigma'
    else:
        nw, q = sum(wt), float(spec_['q'])
        if q > 0.9 and nw < 5 / (1 - q):
            x = quantile(v, 0.9, wt) * 2 * k
            why += f'p90 x{_n(2 * k)} (n {_n(nw)} < {round(5 / (1 - q))} for p{round(100 * q)})'
        else:
            x = quantile(v, q, wt) * k
            why += f'p{round(100 * q)} x{_n(k)}'
    mean = sum(v) / len(v)
    sd = math.sqrt(sum((y - mean) ** 2 for y in v) / len(v))
    conf = len(v) / (len(v) + 5) * (1 if spec_['how'] == 'quantile' or not mean else 1 - min(1.0, sd / mean))
    return {'v': x, 'n': len(v), 'conf': round(conf, 2), 'p50': quantile(v, 0.5), 'p90': quantile(v, 0.9), 'max': max(v), 'why': why,
            'drift': drift, 'hang': hang}


# ---- learn: changes, the learn pass, sweeps' observations
def write_change(key, ctx, from_, to, why, data=None, who='learner'):
    """append-only params-changes (learned, pinned, approved, reset) with host + load bucket; who: learner | the verb's caller."""
    o = {'at': paths.kit_stamp('stored', now()), 'key': key, 'ctx': ctx, 'from': from_, 'to': to, 'why': why, 'who': who, 'host': _host(), 'lb': load_tags().get('lb')}
    if data:
        o['data'] = data
    write_log('params-changes', 'change', o)


def changes(since):
    """Read parameter change 'SETTINGS:' entries from supervise heartbeat logs since timestamp."""
    from .log import read_log
    return [f"SETTINGS: {o.get('key')} [{o.get('ctx') or ''}] {_n(o['from']) if o.get('from') is not None else 'default'} -> "
            f"{_n(o['to']) if o.get('to') is not None else 'default'} ({o.get('why') or ''})" for o in read_log(['params-changes'], since)]


def _learn_obs(st, o, now_, enq, respec):
    """Ingest one params observation row into its key/context learning accumulator."""
    sp = spec(o.get('key'))
    if not sp or sp['how'] == 'config':
        return
    key, ctx = o['key'], str(o.get('ctx') or '') or '_'
    st['byKey'].setdefault(key, {})
    e = st['byKey'][key].get(ctx)
    if not e:
        e = st['byKey'][key][ctx] = {'since': st['cursor'], 'obs': []}
        enq(key, ctx, 'newCtx')
    respec(e, sp, key, ctx)
    if float(o.get('d') or 0):
        e['d'] = float(o['d'])
    r, ov = o.get('r'), float(o.get('v') or 0)
    if sp.get('gate') == 'accuracy' and r == 'ok' and ov:
        est = float(e['rec']) if e.get('rec') is not None else float(e.get('d') or 0)
        e['errs'] = ([x for x in (e.get('errs') or []) if x is not None] + [round(abs(est - ov) / ov, 3)])[-10:]
    update_window(e, now_, [st['cursor'], ov, str(r or ''), float(o.get('w') or 1), str(o.get('lb') or '')])
    e['fresh'] = int(e.get('fresh') or 0) + 1
    if not e['fresh'] % 5:
        enq(key, ctx, 'n:5')
    hr = (_dt(o.get('at')) or now_).astimezone().strftime('%Y-%m-%dT%H')
    if e.get('lastHour') and e['lastHour'] != hr:
        enq(key, ctx, 'hourly')
    e['lastHour'] = hr
    if o.get('lb') and e.get('lb') and o['lb'] != e['lb']:
        enq(key, ctx, 'load')
    if o.get('lb'):
        e['lb'] = str(o['lb'])
    d = float(e.get('d') or 0)
    if r in ('timeout', 'oom', 'short') and d > 0:   # one safe step; timeout keys move 10%
        enq(key, ctx, 'fail')
        e['lastFail'] = st['cursor']
    if r == 'timeout' and sp.get('class') == 'timeout':
        okv = [float(x[1]) for x in e['obs'] if x[2] == 'ok']
        if len(okv) >= 5 and quantile(okv, 0.99) < 0.1 * ov:
            e['hangs'] = int(e.get('hangs') or 0) + 1
    elif r in ('timeout', 'oom', 'short') and d > 0:
        cur = float(e['value']) if e.get('value') is not None else d
        dn = sp.get('safe') == 'down'
        f = 2 if sp['how'] == 'aimd' else 1.5
        need = 1.2 * ov if r == 'oom' else (float(sp['k']) * ov if r == 'short' and sp['how'] != 'aimd' else None)
        t = min(cur / f, need if need is not None else cur) if dn else max(cur * f, float(need or 0))
        lo, hi = clamp(sp, d)
        t = round(min(hi, max(lo, t)), 2)
        e['hold'] = paths.kit_stamp('stored', _dt(st['cursor']) + dt.timedelta(days=num('params.holdDays')))
        e['live'], e['fresh'] = True, 0
        if t != cur:
            e.update(rec=t, changed=st['cursor'], dir='down' if dn else 'up', why=f"failure: {r} at {_n(o.get('v'))}")


def _learn_eval(st, key, ctx, sp, now_, mode, shadow, enq, respec, flag):
    """Evaluate one key/context learning candidate entry; returns False when skipped."""
    e = st['byKey'][key][ctx]
    respec(e, sp, key, ctx)
    d = float(e.get('d') or 0)
    q = st['queue'].get(f'{key}|{ctx}')
    if d <= 0 or (e.get('frozen') and _dt(e['frozen']) > now_):
        st['queue'].pop(f'{key}|{ctx}', None)
        return False
    c = e['cad'] if isinstance(e.get('cad'), dict) else {'min': 60, 'stable': 0}
    qw = list((q or {}).get('why') or [])
    mn = 15 if any(w in _URGENT for w in qw) else float(c.get('min') or 0)   # an urgent trigger waits 15 min at most
    if not ((q and (not e.get('evalAt') or (now_ - _dt(e['evalAt'])).total_seconds() / 60 >= mn)) or not c.get('due') or now_ >= _dt(c['due'])):
        return False   # debounced to its cadence
    whys = qw if q else ['cadence']
    st['queue'].pop(f'{key}|{ctx}', None)
    e['evalAt'] = paths.kit_stamp('stored', now_)
    update_window(e, now_, None)
    lo, hi = clamp(sp, d)
    allo = [x for x in history(e) + list(e.get('obs') or []) if x]
    win = [x for x in allo if _days(now_, _dt(x[0])) <= float(sp['win'])]
    ats = [a for a in (_dt(x[0]) for x in allo) if a]
    span = round(_days(now_, min(ats)), 1) if ats else 0   # data coverage, not the window

    def fails(xs):
        return sum(1 for x in xs if x[2] in ('timeout', 'oom', 'short'))
    if e.get('changed') and e.get('value') is not None:   # rollback: 2x the failure rate after a change (2+ failures)
        ch = _dt(e['changed']) or now_
        af = [x for x in e['obs'] if (_dt(x[0]) or ch) > ch]
        bf = [x for x in e['obs'] if (_dt(x[0]) or ch) <= ch]
        ra = fails(af) / len(af) if af else 0
        rb = fails(bf) / len(bf) if bf else 0
        if len(af) >= 5 and fails(af) >= 2 and ra > 2 * rb:
            hit = [h for h in (st.get('history') or []) if h and h.get('key') == key and h.get('ctx') == ctx and _n(h.get('to')) == _n(e['value'])]
            old = hit[-1].get('from') if hit else None
            e['rec'] = old
            e['why'] = f'rollback: failures {round(100 * ra)}% after the change vs {round(100 * rb)}% before'
            e['frozen'] = paths.kit_stamp('stored', now_ + dt.timedelta(days=num('params.holdDays')))
            whys.append('rollback')
            c['min'] = min(1440.0, 4 * float(c.get('min') or 60))
            flag('WATCH', f"param {key} [{ctx}] rolled back to {_n(old) if old is not None else f'default {_n(d)}'} ({e['why']}); frozen {_n(num('params.holdDays'))} d",
                 'Nothing to do unless it repeats (bossy.py param history).')
    cur = float(e['rec']) if e.get('rec') is not None else d
    r = None if e.get('frozen') and _dt(e['frozen']) > now_ else rec(sp, win, cur, now_, e.get('changed'))
    moved = False
    if r:
        for n in ('n', 'conf', 'p50', 'p90', 'max'):
            e[n] = round(r[n], 3) if isinstance(r.get(n), float) else r.get(n)
        if r.get('drift'):
            whys.append('drift')
        t = min(hi, max(lo, r['v']))
        e['clamp'] = t != r['v']
        up = t > cur
        risky = up == (sp.get('safe') == 'down')
        f = float(sp['down'] if risky else sp['up'])
        young = not up and t < cur and sp.get('tier') == 'structural' and span < float(sp['win'])   # structural: shrinks on a full window only
        e['note'] = f"structural: {_n(span)} d of data < its {_n(sp['win'])} d window: no shrink" if young else None
        if not young and (not e.get('changed') or (now_ - _dt(e['changed'])).total_seconds() / 3600 >= 24) and \
                not (risky and (int(e.get('fresh') or 0) < 5 or (e.get('hold') and _dt(e['hold']) > now_))):
            t = round(min(cur * (1 + f), t) if up else max(cur * (1 - f), t), 2)
            if t != cur and abs(t - cur) >= 0.99 * cur * min(0.1, f):   # 10% hysteresis
                e.update(rec=t, changed=paths.kit_stamp('stored', now_), why=r['why'], dir='up' if up else 'down', fresh=0)
                moved = True
    groups = {}
    for x in e.get('obs') or []:   # per load bucket: shown, not applied
        if len(x) > 4 and x[4] and x[2] == 'ok':
            groups.setdefault(x[4], []).append(float(x[1]))
    e['byLoad'] = {g: {'n': len(vs), 'p90': round(quantile(vs, 0.9), 3)} for g, vs in groups.items()}
    if any(w in _URGENT + ('drift',) for w in whys):   # cadence: urgent -> 15 min; 3 stable passes -> x2 (max 1 d)
        c['min'], c['stable'] = 15, 0
    elif moved:
        c['stable'] = 0
    elif int(c.get('stable') or 0) >= 2:
        c['min'], c['stable'] = min(1440.0, 2 * float(c.get('min') or 0)), 0
    else:
        c['stable'] = int(c.get('stable') or 0) + 1
    c['lastTrig'] = f"{','.join(whys)} {paths.kit_stamp('stored', now_)}"
    c['due'] = paths.kit_stamp('stored', now_ + dt.timedelta(minutes=float(c['min'])))
    e['cad'] = c
    errs = e.get('errs') or []
    acc = sp.get('gate') != 'accuracy' or (len(errs) >= 10 and sum(errs) / len(errs) <= 0.2)
    val = float(e['rec']) if mode == 'on' and e.get('rec') is not None and acc and \
        (e.get('live') or (_days(now_, _dt(e.get('since'))) >= shadow and float(e.get('conf') or 0) >= 0.5)) else None
    cx = ctx if ctx != '_' else ''
    if val is not None and val > 2 * d and not st['approved'].get(f'{key}|{cx}') and not st['approved'].get(f'{key}|'):
        if not e.get('ask'):
            e['ask'] = paths.kit_stamp('stored', now_)
            flag('WATCH', f'param {key} [{ctx}] learned {_n(val)}, past 2x its default {_n(d)}: held at {_n(2 * d)}',
                 f"Owner decision (bossy.py decide ask); yes -> bossy.py param approve {key}{f' -Context {chr(39)}{ctx}{chr(39)}' if cx else ''}")
        val = 2 * d
    if val is not None:
        val = min(hi, max(lo, val))   # an owner cap holds at once
    if _n(val) != _n(e.get('value')):
        data = {'src': str(sp.get('src') or ''), 'tier': str(sp.get('tier') or ''), 'win': sp['win'], 'span': span, 'n': e.get('n'), 'p50': e.get('p50'),
                'p90': e.get('p90'), 'max': e.get('max'), 'clamp': [lo, hi]}   # the data the change used
        st['history'] = ([h for h in (st.get('history') or []) if h] + [{'at': paths.kit_stamp('stored', now_), 'key': key, 'ctx': ctx, 'from': e.get('value'),
                                                                          'to': val, 'why': str(e.get('why') or ''), 'data': data}])[-200:]
        write_change(key, ctx, e.get('value'), val, str(e.get('why') or ''), data)
        e['value'] = val
    return True


def learn(due=False, deadline=None, max_rows=1500):
    """Run parameter learning pass (invoked by supervise -AutoFix and learny prep; <=1 update/day/key) -> [flag dict]."""
    mode = str(setting('params.learning', 'on'))
    if mode == 'off':
        return []
    now_ = now()
    f = paths.kit_path('param-state', create=True)
    flags = []
    shadow = float(setting('params.shadowDays', 14))
    dl = _dt(deadline) if deadline else None

    def flag(level, what, action):
        flags.append({'level': level, 'what': what, 'action': action})
    with locked(f):
        st = read_params(strict=True)
        for n in ('byKey', 'pins', 'approved', 'queue'):
            if not isinstance(st.get(n), dict):
                st[n] = {}
        for old, new in _RENAMED.items():   # a renamed setting keeps its learned value, pins and queue rows
            if old in st['byKey'] and new not in st['byKey']:
                st['byKey'][new] = st['byKey'].pop(old)
            for n in ('pins', 'approved', 'queue'):
                for k in [k for k in st[n] if k == old or k.startswith(old + '|')]:
                    st[n].setdefault(new + k[len(old):], st[n].pop(k))

        def enq(k, c, why):
            qk = f'{k}|{c}'
            if not isinstance(st['queue'].get(qk), dict):
                st['queue'][qk] = {'at': paths.kit_stamp('stored', now_), 'why': []}
            if why not in (st['queue'][qk].get('why') or []):
                st['queue'][qk]['why'] = list(st['queue'][qk].get('why') or []) + [why]

        def respec(e, sp, key, ctx):   # registry entry changed: relearn from the default (tier / src / cap / win labels kept)
            # spec()'s own defaults q=.95 k=1.5 written or left out are one rule (tidy-27 dropped them from the registry: no relearn)
            strip = lambda s: re.sub(r'\s(?:(tier|src|cap|win)=\S+|q=0?\.95(?=\s|$)|k=1\.5(?=\s|$))', '', s)   # noqa: E731
            if strip(str(e.get('spec') or '')) != strip(sp['spec']):
                if e.get('spec'):
                    for n in ('rec', 'value', 'hold', 'changed', 'clamp', 'dir', 'why', 'ask'):
                        e.pop(n, None)
                    e.update(obs=[], hr={}, fresh=0)
                    enq(key, ctx, 'newRule')
                    st['history'] = ([h for h in (st.get('history') or []) if h] + [{'at': paths.kit_stamp('stored', now_), 'key': key, 'ctx': ctx, 'from': None,
                                                                                      'to': None, 'why': 'rule changed: relearn from the default'}])[-200:]
            e['spec'] = sp['spec']   # a label or default-only change: the text follows the registry, no relearn
        if due and _days(now_, _dt(st.get('lastPass'))) * 1440 < 15:
            _MEMO.clear()
            return flags
        since = _dt(st['cursor']) if st.get('cursor') else now_ - dt.timedelta(days=num('params.firstPassDays'))
        if st.get('cursor'):   # a pass: max_rows rows, none over params.passMaxAgeHours old; the first 150 count
            since = max(since, now_ - dt.timedelta(hours=num('params.passMaxAgeHours')))
        from .log import read_log
        rows = [o for o in read_log(['params'], since) if o.get('event') in ('obs', 'trig') and (_dt(o.get('at')) or since) > since]
        rows = sorted(rows[:max_rows], key=lambda o: _dt(o['at']))
        for n_row, o in enumerate(rows):
            if n_row >= 150 and dl and dt.datetime.now().astimezone() > dl:
                break
            st['cursor'] = paths.kit_stamp('stored', _dt(o['at']))
            if o['event'] == 'trig':
                for k in [k for k in st['byKey'] if o.get('key') in ('*', k)]:
                    for c in [c for c in st['byKey'][k] if not o.get('ctx') or c == o.get('ctx')]:
                        enq(k, c, str(o.get('why') or ''))
                continue
            _learn_obs(st, o, now_, enq, respec)
        ev_dl = max(dl, dt.datetime.now().astimezone()) + dt.timedelta(seconds=num('params.evalGraceSec')) if dl else None
        kcs = [(k, c, st['byKey'][k][c].get('evalAt')) for k in st['byKey'] for c in st['byKey'][k]]
        for key, ctx, _at in sorted(kcs, key=lambda x: (1, _dt(x[2])) if x[2] else (0, clock.MIN)):   # oldest first
            if ev_dl and dt.datetime.now().astimezone() > ev_dl:
                break
            sp = spec(key)
            if not sp or sp['how'] == 'config':
                continue
            _learn_eval(st, key, ctx, sp, now_, mode, shadow, enq, respec, flag)
        st['lastPass'] = paths.kit_stamp('stored', now_)
        write_atomic(f, json.dumps(st, separators=(',', ':'), ensure_ascii=False, default=str))
    _MEMO.clear()
    return flags


def add_spend_obs(e, r='ok'):
    """Record agent spend observation against budget.estimate.<type>."""
    est = ((read_json(osp.join(paths.KITLIB, 'crafty', 'kit.example.json'), {}) or {}).get('budget') or {}).get('estimate') or {}
    d = est.get(str(e.get('type') or ''))
    if e.get('type') and float(e.get('spend') or 0) > 0 and d is not None:
        add_obs('budget.estimate', float(e['spend']), e['type'], r, d)


def add_act_obs(state_, acts, now_, sec=None, done=None):
    """Track new supervise ACT keys since previous sweep and update supervise.heartbeatMinutes observations."""
    from .leases import boot_time
    sec = sec or {}
    acts = list(acts or [])
    was = [a for a in (state_.get('acts') or []) if a]
    ps = state_['actSec'] if isinstance(state_.get('actSec'), dict) else {}

    def is_open(k, m):
        return done is not None and m.get(k) and m[k] not in done
    carry = [a for a in was if a not in acts and is_open(a, ps)]
    held = [a for a in acts if a not in was and is_open(a, sec)]   # new from an unfinished section: unseen until it finishes
    fresh = [a for a in acts if a not in was and a not in held]
    new = len(fresh)   # 2+ new ACTs in one sweep: the beat was too long (short)
    now_ = _dt(now_) or now()
    boot = _dt(boot_time())
    rat = _dt((state_.get('report') or {}).get('at')) if isinstance(state_.get('report'), dict) else None
    gap = bool(rat) and (now_ - rat).total_seconds() / 60 > 2 * max(5.0, float(state_.get('nextBeat') or 0))
    la = _dt(state_.get('lastAct'))
    if gap or not la or (boot and boot > la):   # censored: a gap over 2 beats, a reboot or no (valid) last ACT
        state_['lastAct'] = la = None
    if new:
        if la:
            add_obs('supervise.heartbeatMinutes', _days(now_, la) * 1440, '', 'short' if new >= 2 else 'ok', 15)
        state_['lastAct'] = paths.kit_stamp('stored', now_)
    state_['acts'] = [a for a in acts if a not in held] + carry
    state_['actSec'] = {k: sec.get(k) or ps.get(k) for k in state_['acts'] if sec.get(k) or ps.get(k)}
    return fresh


def remove_learned_keys(cfg):
    """Strip auto-learned keys from kit.local.json export dict (user-pinned values stay intact)."""
    for pk in keys(learned=True):
        pp, o = pk.split('.'), cfg
        for x in pp[:-1]:
            o = o.get(x) if isinstance(o, dict) else None
        if isinstance(o, dict):
            o.pop(pp[-1], None)
