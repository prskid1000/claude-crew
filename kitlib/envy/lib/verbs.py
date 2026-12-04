"""envy verbs (envy.py L1954-2412: Test-EnvyVerb, Invoke-LocalEnv, Ensure-Loop, New-Request, Exit-Request, Wait-Until, Wait-Request, Wait-Up, Show-Status, the verb switch).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L12 base · L44 former-shell value rendering · L173 lane names in shown text ·
  L261 private _kit stand-ins / lib/wt_pool.py · L334 verb helpers · L614 the verb · L726 verb bodies · L1369 entry verbs"""
import datetime, glob, importlib, inspect, json, os, re, shutil, subprocess, sys, time, uuid
import os.path as osp

from _kit import adapters, cli, config as kc, log, paths, proc
from envy.lib import config, kitlib, state


# ---- base: shared helpers of this module
class _Lazy:
    """A sibling module imported on first use: siblings are written in parallel and import this one back."""
    def __init__(self, n):
        self._n = n

    def __getattr__(self, a):
        return getattr(importlib.import_module('envy.lib.' + self._n), a)


code, db, procs, daemon, cleanup, shared_builds, db_engines, db_presets, lane_standard, tenant_models, tenant_schema = (
    _Lazy(n) for n in ('code', 'db', 'procs', 'daemon', 'cleanup', 'shared_builds', 'db_engines', 'db_presets', 'lane_standard', 'tenant_models', 'tenant_schema'))

ENVY_VERBS = ['help', 'envs', 'status', 'doctor', 'deploy', 'wait', 'use', 'release', 'promote', 'task', 'logs', 'events', 'migrations', 'sql', 'dbtemp', 'mark',
              'marks', 'restore', 'seed', 'teardown', 'cleanup', 'up', 'unhold', 'restart', 'down', 'drop', 'refresh', 'lanes', '_exec']
USAGE_RX = r'unknown env|-Env needed|No local environments configured|needs -|marks lists the marks'   # $KitVerbOnError: exit 2
WAIT = 4.5          # $Wait of the running verb (minutes)
JSON = False        # $Json of the running verb
LANE_OUT = True     # ConvertTo-KitLaneOut: shown lane names in text output
STATUS_SNAP = None  # $script:StatusSnap
_LANE_RX = None
_DOT = r'(?:·|&#0*183;|&middot;|(?i:&#x0*b7;))'


def _has(m):
    try:
        importlib.import_module('envy.lib.' + m)
        return True
    except ImportError:
        return False


# ---- former-shell value rendering: byte-compatible text and ConvertTo-Json
def _rt(v):
    """A double as .NET ToString() / -f prints it (shortest round trip, integral without .0)."""
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return repr(v).replace('e', 'E')
    return _s(v)


def _s(v):
    """"$v" in a former-shell string: null '', bools True / False, doubles G15, arrays space-joined."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, float):
        return format(v, '.15g').replace('e', 'E')
    if isinstance(v, (list, tuple)):
        return ' '.join(_s(x) for x in v)
    return str(v)


_ISO = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$')


def _ps_dt(v):
    """[datetime] of a value ConvertFrom-Json parsed: 'Z' stays UTC (shown as UTC), an offset becomes local time."""
    if isinstance(v, datetime.datetime):
        return v
    m = _ISO.match(str(v or ''))
    if not m:
        try:
            return datetime.datetime.fromisoformat(str(v))
        except (TypeError, ValueError):
            return None
    t = datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or '')[:7])
    if m.group(3) == 'Z':
        return t.replace(tzinfo=datetime.timezone.utc)
    if m.group(3):
        return datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or '')[:7] + m.group(3)).astimezone().replace(tzinfo=None)
    return t


def _hm(v, fmt='%H:%M'):
    d = _ps_dt(v)
    return d.strftime(fmt) if d else ''


def _min_since(v):
    """[int]((Get-Date) - [datetime]v).TotalMinutes (banker's rounding like [int])."""
    m = kitlib.ago_min(v)
    return None if m is None else round(m)


def _json_str(s):
    out = []
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == '\\':
            out.append('\\\\')
        elif ch in '\b\t\n\f\r':
            out.append({'\b': '\\b', '\t': '\\t', '\n': '\\n', '\f': '\\f', '\r': '\\r'}[ch])
        elif o < 0x20 or ch in '\u0085\u2028\u2029':
            out.append('\\u%04x' % o)
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


def _json_date(s):
    """A date string as ConvertTo-Json writes the DateTime ConvertFrom-Json made of it (yyyy-MM-ddTHH:mm:ss.FFFFFFFK)."""
    m = _ISO.match(s)
    if not m:
        return s
    t = _ps_dt(s)
    fr = (t.strftime('%f') + '0').rstrip('0')
    body = t.strftime('%Y-%m-%dT%H:%M:%S') + ('.' + fr if fr else '')
    if m.group(3) == 'Z':
        return body + 'Z'
    if m.group(3):
        off = t.astimezone().strftime('%z')
        return body + off[:3] + ':' + off[3:]
    return body


def ps_json(v, compress=False, lvl=0):
    """ConvertTo-Json (the former shell / Newtonsoft layout: 2-space indent, '"k": v', [] and {} empty, doubles with .0)."""
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        r = repr(v).replace('e', 'E')
        return r if ('.' in r or 'E' in r or 'n' in r) else r + '.0'
    if isinstance(v, str):
        return _json_str(_json_date(v))
    if isinstance(v, (datetime.datetime, datetime.date)):
        return _json_str(v.isoformat())
    pad, end, sep, nl = ('', '', ':', '') if compress else ('  ' * (lvl + 1), '  ' * lvl, ': ', '\n')
    if isinstance(v, dict):
        if not v:
            return '{}'
        return '{' + nl + (',' + nl).join(f'{pad}{_json_str(str(k))}{sep}{ps_json(x, compress, lvl + 1)}' for k, x in v.items()) + nl + end + '}'
    if isinstance(v, (list, tuple, set)):
        if not v:
            return '[]'
        return '[' + nl + (',' + nl).join(pad + ps_json(x, compress, lvl + 1) for x in v) + nl + end + ']'
    return _json_str(str(v))


def _json_out(items, as_array=False):
    """`$out | ConvertTo-Json`: nothing for none, one object as itself, more as an array (-AsArray: always an array)."""
    items = list(items)
    if not items:
        return
    print(ps_json(items if as_array or len(items) > 1 else items[0]))


def _one(xs):
    """An if-statement's array result as the former shell assigns it: @() -> null, one item -> the item."""
    xs = list(xs)
    return None if not xs else xs[0] if len(xs) == 1 else xs


# ---- lane names in shown text: lib/wt_pool.py Get-KitLaneNames, Get-KitLaneAlias, ConvertTo-KitLaneText, ConvertFrom-KitLaneLabel
def _lane_names():
    envs = kc.setting('localEnv.envs', None)
    if not envs:
        return []
    lm = kitlib.lane_map()
    if lm:
        return [r['id'] for r in lm]
    mx = lambda v: config._int(((v or {}).get('lanes') or {}).get('max'))
    out = []
    if kitlib.lane_ids() == 'bird':
        bn = [kitlib.bird_name(i).lower() for i in range(1, 41)]
        for n, v in envs.items():
            m = re.match(r'^(?P<b>.+?)\d+$', n)
            if m and envs.get(m.group('b')):
                continue
            m2 = re.match(r'^.+-(?P<b>[a-z]+)$', n)
            out += [n] if m2 and m2.group('b') in bn else [f'{n}-{bn[i - 1]}' for i in range(1, max(1, mx(v)) + 1)]
    else:
        for n, v in envs.items():
            out += [n] + [f'{n}{i}' for i in range(2, mx(v) + 1)]
    return list(dict.fromkeys(out))


def _lane_alias():
    al = {}
    for r in kitlib.lane_map():
        al[r['old']] = r['id']
        al[r['bird']] = r['id']
    if kitlib.lane_ids() != 'bird':
        return al
    for l in _lane_names():
        m = re.match(r'^(?P<p>.+)-(?P<b>[a-z]+)$', l)
        if m:
            for i in range(1, 41):
                if kitlib.bird_name(i).lower() == m.group('b').lower():
                    al[m.group('p') + (str(i) if i > 1 else '')] = l
                    break
    return al


def _lane_text(text):
    """ConvertTo-KitLaneText: <env><k> as a word, a base env before ' · ' or after 'env ' / 'lane ' -> its pool label."""
    global _LANE_RX
    if not text:
        return text
    if _LANE_RX is None:
        al, _LANE_RX = _lane_alias(), []
        for l in sorted(_lane_names() + list(al), key=len, reverse=True):
            lb = kitlib.pool_label('env', al.get(l, l))
            if lb == l:
                continue
            q = re.escape(l)
            if re.search(r'\d$', l) and not re.match(r'^lane-\d', l):
                rx = rf'(?<![\w·./\-]){q}(?![\w·./\-])'
            else:   # lane-<nn> only in an env lane context: a phone lane may share the name
                rx = (rf'(?<![\w·./\-]){"(?<!phone )" if re.match(r"^lane-\d", l) else ""}{q}(?= {_DOT} )'
                      rf'|(?:(?<=\benv )|(?<=\blane )){q}(?![\w·./\-]|{_DOT})')
            _LANE_RX.append((re.compile(rx), lb))
    for rx, lb in _LANE_RX:
        text = rx.sub(lambda _m, lb=lb: lb, text)
    return text


def _from_lane_label(name):
    for l in _lane_names():
        if name.lower() in (kitlib.pool_label('env', l).lower(), kitlib.lane_slug(l).lower()):
            return l
    for r in kitlib.lane_map():
        if name.lower() in (r['old'].lower(), r['bird'].lower()):
            return r['id']
    return name


def _say(x):
    """Pipeline output: text lines get shown lane names (ConvertTo-KitLaneOut) unless -Json or a data verb."""
    if x is None:
        return
    if isinstance(x, (list, tuple)) or inspect.isgenerator(x):
        for y in x:
            _say(y)
        return
    if isinstance(x, dict):
        print(ps_json(x))
        return
    print(_lane_text(str(x)) if LANE_OUT else str(x))


# ---- private _kit stand-ins / lib/wt_pool.py: private _kit stand-ins / lib/wt_pool.py
def _proc_snap():
    """Get-KitProcSnap: {procs: pid -> working set, kids: ppid -> [pid], names: pid -> name}."""
    import psutil
    snap = {'procs': {}, 'kids': {}, 'names': {}}
    for p in psutil.process_iter(['pid', 'ppid', 'memory_info', 'name']):
        i = p.info
        snap['procs'][i['pid']] = i['memory_info'].rss if i.get('memory_info') else 0
        snap['names'][i['pid']] = i.get('name')
        snap['kids'].setdefault(i.get('ppid'), []).append(i['pid'])
    return snap


def _lease_last():
    """Get-KitLeaseLast: '<kind>|<name>' -> its newest release / reclaim line."""
    m = {}
    t = None
    try:
        with open(log.log_file('leases'), encoding='utf-8-sig', errors='replace') as fh:
            t = fh.read()
    except OSError:
        pass
    for x in (t or '').splitlines():
        try:
            o = json.loads(x)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get('event') in ('release', 'reclaim'):
            m[f"{o.get('kind')}|{o.get('name')}"] = o
    return m


def _lease_last_text(o):
    """Format-KitLeaseLast."""
    if not o:
        return 'never'
    r, ev = _s(o.get('reason')), _s(o.get('event'))
    why = r if r.lower().startswith(ev.lower()) else ev + (f': {r}' if r else '')
    return f"{_hm(o.get('at'), '%m-%d %H:%M')} by {o.get('agent') or '?'} ({why})"


def _slot_foreign(d, agent):
    """Get-KitSlotForeign (lib/wt_pool.py): the crafty port's when present, else '' (no pool slot check)."""
    try:
        return importlib.import_module('crafty.lib.wt_pool').get_kit_slot_foreign(d, agent) or ''
    except (ImportError, AttributeError):
        return ''


def _lane_pool(fn, *a, **k):
    """Invoke-LaneResync / Invoke-LaneMigrate (lib/wt_pool.py lanes): the crafty port's when present, else envy.py as a child."""
    try:
        f = getattr(importlib.import_module('crafty.lib.wt_pool'), fn)
    except (ImportError, AttributeError):
        args = ['lanes'] + (['-Sync'] if fn == 'invoke_lane_resync' else ['-Migrate'] + (['-LanesOnly'] if k.get('lanes_only') else [])) + (['-DryRun'] if k.get('dry_run') else [])
        return subprocess.run([proc.python_exe(), '-X', 'utf8', osp.join(paths.KITLIB, 'envy', 'envy.py'), *args]).returncode
    return f(*a, **k)


def _poll(sec):
    """Wait-KitPoll: KIT_POLL_MS is the tests' fake clock."""
    ms = os.environ.get('KIT_POLL_MS')
    time.sleep(int(ms) / 1000 if ms else sec)


def _now_add(minutes):
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)


def _past(at):
    return datetime.datetime.now(datetime.timezone.utc) > at


# ---- verb helpers: verb helpers
def test_envy_verb(v):
    """Test-EnvyVerb: a built-in verb or one an adapter registered (kind envy-verb)."""
    reg = list(adapters.ADAPTERS.get('envy-verb') or {})
    if v in ENVY_VERBS or v in reg:
        return True
    raise cli.Stop(f"unknown verb '{v}' (verbs: {', '.join(x for x in ENVY_VERBS + reg if not x.startswith('_'))}; adapters add more: kind envy-verb)")


def ensure_loop(e):
    """Ensure-Loop: the env's controller runs (started detached when not)."""
    st = state.read_state(e)
    if state.owned(st.get('loop'), f'_daemon -Env {e}'):
        return
    procs.start_pwsh(['_daemon', '-Env', e], osp.join(paths.KITLIB, 'envy'), f'_daemon -Env {e}', config.log_file(e, 'loop'))
    for _ in range(20):
        time.sleep(0.3)
        if state.read_state(e).get('loop'):
            break


def new_request(e, r):
    """New-Request: queued for the controller (due drops ride along) -> its id."""
    r.update(id=uuid.uuid4().hex[:8], at=config.now(), status='queued', agent=state.AGENT)

    def ch(x):
        for q in [q for q in x['requests'] if q.get('status') == 'deferred']:
            q['status'] = 'queued'
        x['requests'] = list(x['requests']) + [r]
    state.update_state(e, ch)
    config.event(e, 'request', {'id': r['id'], 'kind': r.get('kind'), 'agent': state.AGENT, 'branch': r.get('branch')})
    ensure_loop(e)
    return r['id']


def exit_request(r):
    """Exit-Request: 3 still running, 1 refused / failed, else go on."""
    if r and r.get('status') != 'done':
        raise SystemExit(3)
    if r and re.search(r'(?i)refus|reject|error|roll|fail', _s((r.get('result') or {}).get('outcome'))):
        raise SystemExit(1)


def wait_until(e, st_want, names, sec):
    """Wait-Until (K48): one process polls the status; 0 reached, 1 failed / timeout."""
    global STATUS_SNAP
    end = time.time() + sec
    want = list(names) if names else [s['name'] for s in config.env_services(e) if config.managed(s)]
    while True:
        STATUS_SNAP = _proc_snap()
        bad = [x for x in show_status(e, True)['services'] if x['service'] in want and not _s(x['state']).lower().startswith(st_want.lower())]
        if not bad:
            _say(f"[{e}] {', '.join(want)}: {st_want}")
            return
        why = ', '.join(f"{x['service']} {_s(x['state'])}" for x in bad)
        if [x for x in bad if x['state'] == 'failed'] and st_want != 'failed':
            _say(f'[{e}] failed: {why}')
            raise SystemExit(1)
        if time.time() >= end:
            _say(f'[{e}] not {st_want} after {sec} s: {why} (rerun: none failed)')
            raise SystemExit(1)
        _poll(5)


def wait_request(e, rid):
    """Wait-Request: progress lines until done or -Wait min (it keeps going) -> the request."""
    until, said = _now_add(WAIT), None
    while True:
        st = state.read_state(e)
        r = next((q for q in st['requests'] if q.get('id') == rid), None)
        if not r:
            raise RuntimeError(f'[{e}] no request {rid}')
        if r.get('status') == 'done':
            res = r.get('result') or {}
            rel = ' in release ' + _s(res['release']) if res.get('release') else ''
            msg = ': ' + _s(res['message']) if res.get('message') else ''
            print(f"[{e}] {r.get('kind')} {_s(r.get('branch'))} -> {_s(res.get('outcome')).upper()}{rel}{msg}")
            return r
        t = st.get('train') or {}
        if r.get('status') == 'queued':
            msg = 'queued' + (f" (train {_s(t.get('id'))} running: {_s(t.get('phase'))})" if st.get('train') else '')
        else:
            wf = [x for x in (t.get('waitingFor') or []) if x is not None]
            msg = f"in train {_s(t.get('id'))}: {_s(t.get('phase'))}" + (f" - waiting for {', '.join(map(_s, wf))}" if wf else '')
        if msg != said:
            print(f"[{e}] {r.get('kind')} {_s(r.get('branch'))}: {msg}")
            said = msg
        if _past(until):
            print(f"[{e}] still {r.get('status')} after {_s(float(WAIT))} min - it keeps going; continue with: envy.py wait -Env {e} -Id {rid}")
            return r
        ensure_loop(e)
        time.sleep(3)


def all_managed(e):
    return [s['name'] for s in config.env_services(e) if config.managed(s)]


def wait_up(e, names, wait=None):
    """Wait-Up: True once every named managed service is healthy; False on 3 failures in 30 min or past -Wait (wait: minutes, default the verb's)."""
    until, said = _now_add(WAIT if wait is None else wait), None
    while True:
        st = state.read_state(e)
        down = [n for n in names if config.managed(config.svc(e, n)) and not procs.healthy(e, config.svc(e, n))]
        if not down:
            return True
        sv = lambda n: st['services'].get(n) or {}
        msg = 'waiting for ' + ', '.join(f"{n} ({_s(sv(n).get('status'))})" for n in down) + (f"; train: {_s(st['train'].get('phase'))}" if st.get('train') else '')
        if msg != said:
            print(f'[{e}] {msg}')
            said = msg
        failed = [n for n in down if sv(n).get('status') == 'failed' and len([t for t in (sv(n).get('restarts') or []) if t and (kitlib.ago_min(t) or 0) < 30]) >= 3]
        if failed:
            print(f"[{e}] {', '.join(failed)} failed 3 times: see envy.py logs -Env {e} -Service {failed[0]}")
            return False
        if _past(until):
            print(f'[{e}] not up yet after {_s(float(WAIT))} min (it keeps starting): call the same command again to keep waiting')
            return False
        ensure_loop(e)
        time.sleep(3)


def show_status(env1, json_=None):
    """Show-Status: the env's state (prune persisted); -Json: the object, else the text lines."""
    json_ = JSON if json_ is None else json_
    if osp.exists(state.state_file(env1)):
        state.update_state(env1, lambda x: state.prune(x, env1))
    st = state.read_state(env1)
    state.prune(st, env1)
    snap = STATUS_SNAP or _proc_snap()
    svcs = []
    for s in config.env_services(env1):
        x = st['services'].get(s['name']) or {}
        h = procs.healthy(env1, s)
        ids = procs.svc_pids(env1, s, st, snap) if h else []
        listens = None
        if h and ids and os.name == 'nt':
            procs.get_port_pids(0)
            ports = (getattr(procs, 'LISTEN_SNAP', None) or {}).get('ports') or {}
            listens = _one(sorted({int(p) for p, ps in ports.items() if [q for q in (ps or []) if q in ids]}))
        elif h and ids and proc.which('lsof'):
            r = proc.run_exe('lsof', ['-nP', '-a', '-p', ','.join(map(str, ids)), '-iTCP', '-sTCP:LISTEN', '-Fn'], timeout=30)
            listens = _one(sorted({int(m.group(1)) for m in (re.search(r':(\d+)$', ln) for ln in r.out.splitlines()) if m}))
        waiting = x.get('status') == 'waiting' and proc.pid_alive(x.get('waitPid'), x.get('waitStart')) if x.get('waitPid') else False
        if h:
            sta = 'up (external)' if not config.managed(s) else 'up' if state.owned(x) else 'up (adopted)'
        elif x.get('status') in ('starting', 'failed'):
            sta = x['status']
        elif waiting:
            sta = (f"waiting ({x.get('waitFor') or 'RAM'}"
                   f"{', until ' + _hm(x['waitUntil']) if x.get('waitUntil') and _s(x.get('waitFor')).upper() in ('', 'RAM', 'CPU') else ''})")
        else:
            sta = 'down'
        svcs.append({
            'service': s['name'], 'state': sta, 'port': s.get('port'), 'gb': procs.tree_gb(ids, snap) if ids else 0, 'release': x.get('release'),
            'need': [n for n in (x.get('need') or []) if n], 'idleMin': _min_since(x['lastNeed']) if h and x.get('lastNeed') else None,
            'graceMin': procs.grace_min(env1, s) if config.managed(s) else None, 'listens': listens,
            'why': None if waiting else x.get('why'), 'hot': bool(s.get('hot')),
            'waitMin': _min_since(x['waitSince']) if waiting and x.get('waitSince') else None,
            'restarts30': len([t for t in (x.get('restarts') or []) if t and (kitlib.ago_min(t) or 0) < 30])})
    sha9 = lambda v: _s(v)[:9]
    t, kf = st.get('train'), procs.get_keep_free()
    ms = [m for m in (st.get('marks') or []) if m]
    b = ([m for m in ms if m.get('kind') == 'baseline'] or [None])[-1]
    seed = st.get('seed')
    ln = lambda l: (_hm(l['until']) if l.get('owner') else None)
    o = {
        'env': env1, 'release': st['release'].get('n'), 'releasedAt': st['release'].get('at'), 'lastUsed': _lease_last_text(_lease_last().get(f'env|{env1}')),
        'repos': [{'repo': rn, 'target': rr.get('target'), 'targetSha': sha9(rr.get('targetSha')),
                   'layers': [{'branch': l.get('branch'), 'agent': l.get('agent'), 'sha': sha9(l.get('sha')), 'migrations': bool(l.get('migrations')),
                               'promoted': f"release {_s(l['promoted'].get('release'))}" if l.get('promoted') else None} for l in (rr.get('layers') or []) if l]}
                  for rn, rr in st['release']['repos'].items()],
        'train': {'id': t.get('id'), 'phase': t.get('phase'), 'waitingFor': list(t.get('waitingFor') or []), 'waitSince': t.get('waitSince'),
                  'requests': len(t.get('requests') or []), 'quietMin': state.train_quiet_min(t, env1), 'stallMin': config.TRAIN_STALL_MIN} if t else None,
        'trainDead': dict(st['trainDead']) if st.get('trainDead') and (kitlib.ago_min(st['trainDead'].get('at')) or 0) < 120 else None,
        'halfRestored': dict(st['halfRestored']) if st.get('halfRestored') else None,
        'queue': [f"{q.get('agent')}: {q.get('kind')} {_s(q.get('branch'))}" for q in st['requests'] if q.get('status') == 'queued'],
        'services': svcs,
        'leases': [{'agent': a, 'services': list(l.get('services') or []), 'until': ln(l), 'release': l.get('release'), 'note': l.get('note'), 'graceLeft': l.get('graceLeft'),
                    'ageMin': _min_since(l['at']) if l.get('at') else None, 'usedMinAgo': _min_since(l['lastUse']) if l.get('lastUse') else None,
                    'trainWaits': (f"train {_s(t.get('id'))} waits {_min_since(t['waitSince']) if t.get('waitSince') else 0}/{_s(config.LEASE_MIN)} min"
                                   if t and a in (t.get('waitingFor') or []) else None)} for a, l in st['leases'].items()],
        'holds': [{'who': a, 'services': list(h.get('services') or []), 'owner': bool(h.get('owner')), 'until': _hm(h['until']) if h.get('until') else None,
                   'at': h.get('at'), 'graceLeft': h.get('graceLeft')} for a, h in st['holds'].items()],
        'due': [f"{q.get('agent')}: drop {_s(q.get('branch'))} ({_s(q.get('why'))})" for q in st['requests'] if q.get('status') == 'deferred'],
        'recent': [f"{q.get('agent')}: {q.get('kind')} {_s(q.get('branch'))} -> {_s((q.get('result') or {}).get('outcome'))}"
                   f"{' (release ' + _s(q['result']['release']) + ')' if (q.get('result') or {}).get('release') else ''}"
                   for q in [q for q in st['requests'] if q.get('status') == 'done'][-5:]] + list(state.get_layer_drops(env1)),
        'keepFree': f"{_s(kf.get('gb'))} GB: {_s(kf.get('why'))}", 'keepFreeGB': float(kf.get('gb') or 0),
        'marks': {'count': len(ms), 'newest': ms[-1].get('name') if ms else None, 'baseline': b.get('name') if b else None,
                  'baselineAgeDays': round((kitlib.ago_min(b.get('at')) or 0) / 1440, 1) if b else None,
                  'expired': [m for m in (st.get('expiredMarks') or []) if m], 'binlogDays': (st.get('binlog') or {}).get('days'),
                  'dbDown': db.db_svc_down(env1)} if ms or st.get('binlog') else None,
        'schemaSizes': bool((lambda g: g.get('schemaSizes') or g.get('sizes'))(db_presets.get_db_engine(env1) or {})) if _has('db_presets') else False,
        'seed': {'at': seed.get('at'), 'ok': bool(seed.get('ok')), 'missing': [m for m in (seed.get('missing') or []) if m],
                 'drift': [m for m in (seed.get('drift') or []) if m]} if seed else None,
        'loop': f"running (pid {_s(st['loop'].get('pid'))})" if state.owned(st.get('loop'), f'_daemon -Env {env1}') else 'stopped (starts on the next request)',
        'lanesOpen': shared_builds.get_lanes_open(env1),
    }
    ag = state.AGENT
    if ag and st['notices'].get(ag):
        o['notice'] = f"{_hm(st['notices'][ag].get('at'))} {_s(st['notices'][ag].get('text'))}"
    if ag and ag != 'main' and st['leases'].get(ag):
        l = st['leases'][ag]
        since = config._int(l.get('release'))
        chg = [f'{c} in release {_s(rel.get("n"))}' for rel in st['releases'] if config._int(rel.get('n')) > since for c in (rel.get('changed') or [])]
        mine = list(dict.fromkeys(r for r in (config.repo_of(env1, config.svc(env1, n)) for n in config.closure(env1, list(l.get('services') or []))) if r))
        hits = [c for c in chg if c.split(' ')[0] in mine]
        o['mine'] = (f"CHANGED since your lease started (release {since}): {'; '.join(hits)} - re-run the checks that touch them" if hits
                     else f'unchanged since your lease started (release {since})')
    if json_:
        return o
    return list(_status_text(env1, o, ag))


def _status_text(env1, o, ag):
    ra = f" ({_hm(o['releasedAt'])})" if o['releasedAt'] else ''
    yield f"== {env1}  release {_s(o['release'])}{ra}   controller: {o['loop']}   keep-free {o['keepFree']}   last used {o['lastUsed']}"
    t = o['train']
    if t:
        yield (f"  TRAIN {_s(t['id'])}: {_s(t['phase'])}{' - waiting for ' + ', '.join(map(_s, t['waitingFor'])) if t['waitingFor'] else ''}"
               f" ({t['requests']} request(s); quiet {_s(t['quietMin'])}/{_s(t['stallMin'])} min)")
    hr = o['halfRestored']
    if hr:
        yield f"  HALF-RESTORED to {_s(hr.get('mark'))} at {_hm(hr.get('at'))}: {_s(hr.get('why'))}"
    td = o['trainDead']
    if td:
        fl = [x for x in (td.get('failed') or []) if x is not None]
        yield f"  TRAIN {_s(td.get('id'))} ended {_hm(td.get('at'))}: {_s(td.get('why'))}; requeued{', failed: ' + ', '.join(map(_s, fl)) if fl else ''}"
    lo = o['lanesOpen']
    if lo and config.get_env_cfg(env1).get('lane') == 1:
        yield f"  lanes open {_s(lo.get('open'))} of {_s(lo.get('of'))} ({_s(lo.get('why'))})"
    if o['queue']:
        yield f"  queued: {'; '.join(o['queue'])}"
    if o['due']:
        yield f"  on the next lease: {'; '.join(o['due'])}"
    for x in o['services']:
        extra, up = [], _s(x['state']).lower().startswith('up')
        if x['need'] and up:
            extra.append(f"needed: {', '.join(map(_s, x['need']))}")
        elif up and x['idleMin'] is not None and x['graceMin']:
            extra.append(f"idle {x['idleMin']}/{_s(x['graceMin'])} min")
        if x['release']:
            extra.append(f"r{_s(x['release'])}")
        ls = x['listens'] if isinstance(x['listens'], list) else [] if x['listens'] is None else [x['listens']]
        if [p for p in ls if _s(p) != _s(x['port'])]:
            extra.append(f"listens {'/'.join(map(_s, ls))}")
        if x['state'] in ('down', 'failed') and x['why']:
            extra.append(_s(x['why']))
        port = f":{_s(x['port'])}" if x['port'] else ''
        yield f"  {_s(x['service']):<14} {_s(x['state']):<16} {port:>6} {_rt(x['gb']):>6} GB  {' | '.join(extra)}"
    for r in o['repos']:
        yield f"  {r['repo']} @ {_s(r['target'])} {r['targetSha']}{' (no layers)' if not r['layers'] else ''}"
        for l in r['layers']:
            pr = f"  PROMOTED ({l['promoted']})" if l['promoted'] else ''
            yield f"    + {_s(l['branch']):<42} {_s(l['agent']):<10} {l['sha']}{pr}{'  MIGRATIONS' if l['migrations'] else ''}"
    gr = lambda x: f" - no live holder: ends in {_s(x['graceLeft'])} min" if x['graceLeft'] is not None else ''
    if o['leases']:
        yield '  leases: ' + '; '.join(
            f"{x['agent']} [{','.join(map(_s, x['services']))}] {('owner until ' + _s(x['until'])) if x['until'] else 'while live'} (r{_s(x['release'])}), age {_s(x['ageMin'])} min"
            f"{', used ' + _s(x['usedMinAgo']) + ' min ago' if x['usedMinAgo'] is not None else ''}{' ' + _s(x['note']) if x['note'] else ''}"
            f"{' - ' + x['trainWaits'] if x['trainWaits'] else ''}{gr(x)}" for x in o['leases'])
    if o['holds']:
        yield '  holds: ' + '; '.join(f"{x['who']} [{','.join(map(_s, x['services']))}] {('owner until ' + _s(x['until'])) if x['owner'] else 'while live'}{gr(x)}" for x in o['holds'])
    if o['recent']:
        yield f"  recent: {'; '.join(o['recent'])}"
    mk = o['marks']
    if mk:
        bl = f"{mk['baseline']}, {_s(mk['baselineAgeDays'])} d old" if mk['baseline'] else 'none: seed'
        yield (f"  marks: {mk['count']} (newest {_s(mk['newest'])}; baseline {bl}; binlog keeps {_s(mk['binlogDays'])} d)"
               f"{'; expired ' + ', '.join(map(_s, mk['expired'])) if mk['expired'] else ''}")
    sd = o['seed']
    if sd and not sd['ok']:
        yield f"  seed: DRIFT {', '.join(map(_s, sd['missing'] + sd['drift']))} ({_hm(sd['at'], '%m-%d %H:%M')}): seed -Env {env1}"
    if o.get('mine'):
        yield f"  YOU ({ag}): {o['mine']}"
    if o.get('notice'):
        yield f"  NOTICE ({ag}): {o['notice']}"


# ---- the verb: the verb
@cli.aliases(env_name=['env'], task=['item'], name=['run'], all_services=['all'])
def localenv(action, op='', *, from_='', tenant='', as_='', mask='', env_name='', agent=None, branch='', repo: list = None, dir_: list = None,
             services: list = None, service='', task='', note='', id_='', session='', artifact='', query='', kill='', owner: bool = False, name='',
             mark='', release: int = -1, schemas: list = None, dry_run: bool = False, refresh: bool = False, stale: bool = False, migrate: bool = False,
             lanes_only: bool = False, sync: bool = False, quick: bool = False, check: bool = False, use_tool_rollback: bool = False, fix: bool = False,
             minutes: int = 0, wait: float = 4.5, tail: int = 80, grep='', since: float = 0, json_: bool = False, lane: int = 0, until='',
             timeout: int = 270, all_services: bool = False):
    """Invoke-LocalEnv: one envy verb; a usage refusal exits 2 ('envy.py: <why>'), any other throw 1."""
    try:
        return _localenv(**{k: v for k, v in locals().items()})
    except (cli.Stop, SystemExit, KeyboardInterrupt):
        raise
    except Exception as ex:
        m = str(ex)
        if re.search(USAGE_RX, m, re.I):
            raise cli.Stop(f'envy.py: {m}', 2) from None
        if type(ex) is RuntimeError:
            raise cli.Stop(f'LocalEnv FAILED: {m}', 1) from None
        raise


invoke_local_env = localenv


def _localenv(action, op, from_, tenant, as_, mask, env_name, agent, branch, repo, dir_, services, service, task, note, id_, session, artifact, query, kill,
              owner, name, mark, release, schemas, dry_run, refresh, stale, migrate, lanes_only, sync, quick, check, use_tool_rollback, fix, minutes, wait,
              tail, grep, since, json_, lane, until, timeout, all_services):
    global WAIT, JSON, LANE_OUT, STATUS_SNAP
    agent_given = agent is not None
    agent = agent if agent_given else (os.environ.get('CLAUDE_AGENT') or 'main')
    state.AGENT, WAIT, JSON = agent, wait, json_
    LANE_OUT = not json_ and action not in ('sql', 'logs', 'api', 'events')
    config.load_adapters()   # adapter modules load before any verb: their kinds and envy verbs
    test_envy_verb(action)
    if action == 'help':
        print(importlib.import_module('__main__').__doc__ or '')
        return
    if action == 'marks':   # the list form agents guess
        if name:
            raise RuntimeError(f'marks lists the marks; to make one: mark -Name {name}')
        action = 'mark'
    repo, services, schemas = kc.split_list(repo or []), kc.split_list(services or []), kc.split_list(schemas or [])
    if service and not services:
        services = [service]
    if not config.env_names() and action != 'envs':
        raise RuntimeError('No local environments configured: add "localEnv": { "envs": { "<env>": { "services": [...] } } } to kit.local.json (see skills/crafty/references/configuration.md, localEnv).')
    if env_name:   # -Env takes the id or the shown name (shop·Kestrel, shop-kestrel)
        env_name = _from_lane_label(env_name)
    clash = list(lane_standard.test_port_clash() or [])
    if clash:
        m = f"localEnv port clash (envs run side by side; give each service its own port): {'; '.join(map(str, clash))}"
        if action in ('envs', 'status', 'doctor', 'logs', 'events', 'release', '_exec'):
            kitlib.warn(m)
        else:
            raise RuntimeError(m)
    if env_name:
        env_name = config.resolve_env_alias(env_name)
    names_all = config.env_names()
    if not env_name and action == 'release':   # release without -Env: the env (lane) the agent leases (retro 2026-11-23)
        held = [n for n in names_all if agent in state.read_state(n)['leases']]
        if len(held) == 1:
            env_name = held[0]
        elif held:
            raise RuntimeError(f"-Env needed: {agent} leases {', '.join(held)} (envy.py release -Env <env>)")
    if not env_name and action == 'down' and len(names_all) > 1:   # -All stops every env and lane (owner "down all")
        if all_services:
            for de in names_all:
                localenv('down', env_name=de, agent=agent)
            return
        cli.stop(f"usage: envy.py down -Env <env> [-Services <s>] | down -All (every env and lane). Envs: {', '.join(names_all)}")
    if not env_name and action not in ('envs', 'status', 'doctor', 'cleanup', 'lanes', 'priority') and not stale:
        if len(names_all) == 1:
            env_name = names_all[0]
        else:
            ex = f'; list: envy.py marks -Env {names_all[0]}' if action == 'mark' else ''
            raise RuntimeError(f"-Env needed: {', '.join(names_all)} (e.g. envy.py {action} -Env {names_all[0]}{' -Name <name>' + ex if action == 'mark' else ''})")
    if (env_name and lane) or (env_name and agent != 'main' and action in ('deploy', 'wait', 'use', 'release', 'promote', 'task', 'logs', 'events', 'status', 'migrations', 'sql', 'drop')
                               and not (action == 'drop' and (branch or stale)) and config.get_env_cfg(env_name).get('lane') == 1 and len(config.lane_names(env_name)) > 1):
        env_name = shared_builds.select_lane(env_name, agent, lane, action, id_)
    elif env_name and agent != 'main' and (action == 'deploy' or (action == 'wait' and id_)) and config._int(config.get_env_cfg(env_name).get('lane')) > 1:
        env_name = shared_builds.select_lane(env_name, agent, 0, action, id_, env_name)   # a named lane another agent leases: a free one
    e = env_name
    if e and ((((config.le() or {}).get('envs') or {}).get(e) or {}).get('db') or {}).get('engine') and not _has('db_presets'):   # stop before anything changes
        if action in ('deploy', 'drop', 'refresh', 'promote', 'mark', 'restore', 'seed', 'teardown', 'tenant'):
            print(f'envy.py: env {e} (db.engine): db.engine presets missing: restore lib/db_presets.py', file=sys.stderr)
            raise SystemExit(1)
    p = dict(e=e, op=op, from_=from_, tenant=tenant, as_=as_, mask=mask, env_name=env_name, agent=agent, agent_given=agent_given, branch=branch, repo=repo,
             dir_=dir_, services=services, task=task, note=note, id_=id_, session=session, artifact=artifact, query=query, kill=kill, owner=owner, name=name,
             mark=mark, release=release, schemas=schemas, dry_run=dry_run, refresh=refresh, stale=stale, migrate=migrate, lanes_only=lanes_only, sync=sync,
             quick=quick, check=check, use_tool_rollback=use_tool_rollback, fix=fix, minutes=minutes, wait=wait, tail=tail, grep=grep, since=since,
             json_=json_, lane=lane, until=until, timeout=timeout, all_services=all_services)
    fn = _VERB_FNS.get(action)
    if fn:
        return fn(p)
    return _adapter_verb(action, p)


def _adapter_verb(action, p):
    """A verb an adapter registered (kind envy-verb: {ops, run}); run(a, verb) gets every parameter ('from', 'as', 'e', ...)."""
    vd = (adapters.ADAPTERS.get('envy-verb') or {}).get(action) or {}
    ops = list(vd.get('ops') or [])
    if ops and p['op'] and p['op'] not in ops:
        raise RuntimeError(f"{action} {p['op']} : unknown ({', '.join(ops)})")
    a = {k.rstrip('_'): v for k, v in p.items()}
    run = vd.get('run') or vd.get(p['op']) or vd.get('*')
    r = run(a, action)
    if isinstance(r, int) and not isinstance(r, bool):
        return r
    _say(r)


# ---- verb bodies: p = the parameters, p['e'] = the env
def _v_envs(p):   # -Json: env, group, lane, ports (pokey.py lane targets)
    if p['json_']:
        _json_out(({'env': n, 'group': config.get_env_cfg(n).get('group'), 'lane': config.get_env_cfg(n).get('lane'),
                    'ports': {s['name']: config._int(s['port']) for s in config.env_services(n) if s.get('port')}} for n in config.env_names()), as_array=True)
        return
    for n in config.env_names():
        ln, c = config.lane_names(n), config.get_env_cfg(n)
        lx = f" (lane {_s(c.get('lane'))} of {ln[0]}; -Env {ln[0]} picks one)" if len(ln) > 1 else ''
        _say(f"{n}{lx}{' - ' + _s(c['description']) if c.get('description') else ''}")
        for s in config.env_services(n):
            where = f"{_s(s.get('repo'))}/{_s(s.get('dir'))}" if s.get('repo') else 'external'
            kind = ('  hot' if s.get('hot') else '  static (built files)' if s.get('static') else '  runs from artifact' if s.get('artifact') else '') + ('  AI path' if s.get('aiStack') else '')
            _say(f"  {_s(s.get('name')):<14} {where:<28}{'  :' + _s(s['port']) if s.get('port') else ''}{'  debug :' + _s(s['debugPort']) if s.get('debugPort') else ''}"
                 f"{'  needs ' + ','.join(map(_s, s['dependsOn'])) if s.get('dependsOn') else ''}{kind}")
        if c.get('tasks'):
            _say(f"  tasks: {', '.join(c['tasks'])}")


def _v_status(p):
    global STATUS_SNAP
    names = [p['env_name']] if p['env_name'] else config.env_names()
    if state.AGENT != 'main':
        for n in names:
            state.touch_lease(n, state.AGENT)
    STATUS_SNAP = _proc_snap()
    out = [show_status(n) for n in names]
    if p['json_']:
        _json_out(out)
    else:
        for lines in out:
            _say(lines)


def _v_doctor(p):
    rows = []
    for n in ([p['env_name']] if p['env_name'] else config.env_names()):
        d = list(lane_standard.get_doctor(n, p['fix']) or [])
        rows += d or [{'level': 'OK', 'env': n, 'what': 'nothing to fix'}]
    if p['json_']:
        _json_out(rows)
    else:
        for r in rows:
            _say(f"{_s(r.get('level')):<4} {_s(r.get('env'))}: {_s(r.get('what'))}")
    if [r for r in rows if r.get('level') == 'FAIL']:
        raise SystemExit(1)


def _v_mark(p):   # -Name: a mark of the DB now (zero bytes); without: the env's marks
    e = p['e']
    if not db.marks_on(e):
        raise RuntimeError(f'[{e}] marks need db.engine with marks (lib/db_engines.py): this env has none')
    if p['name']:
        n = db.new_mark(e, p['name'], 'owner')
        pos = next((m.get('pos') for m in (state.read_state(e).get('marks') or []) if m and m.get('name') == n), None)
        _say(f'[{e}] mark {n} at {_s(pos)}: envy.py restore -Env {e} -Mark {n} [-DryRun]')
        return
    st = state.read_state(e)
    for m in [m for m in (st.get('marks') or []) if m]:
        _say(f"  {_s(m.get('name')):<34} {_s(m.get('kind')):<8} {_hm(m.get('at'), '%Y-%m-%d %H:%M')}  release {_s(m.get('release')):<4} {_s(m.get('pos'))}")
    if st.get('expiredMarks'):
        _say(f"  expired (binlog gone): {', '.join(map(_s, st['expiredMarks']))}")
    if st.get('binlog'):
        _say(f"  the binlog keeps {_s(st['binlog'].get('days'))} d (oldest {_s(st['binlog'].get('oldest'))})")


def _v_restore(p):   # owner / coordinator: DB (flashback + rollbacks) and code back to a mark; -DryRun: the plan
    e = p['e']
    if not db.marks_on(e):
        raise RuntimeError(f'[{e}] restore needs marks: a marks engine (envy.py mark says which)')
    if not p['mark'] and p['release'] < 0:
        raise RuntimeError('restore needs -Mark <name> or -Release <n> (envy.py mark -Env <env> lists them)')
    st = state.read_state(e)
    m = db.find_mark(st, p['mark'], p['release'])
    sch = db.test_restore_scopes(e, p['schemas']) if p['schemas'] else list(db.get_mark_scopes(e, m) or [])
    if p['dry_run']:
        pl = shared_builds.get_restore_plan(e, m, sch, f"dryrun-{m.get('name')}")
        _say(f"[{e}] restore to {m.get('name')} ({m.get('kind')}, {_hm(m.get('at'), '%Y-%m-%d %H:%M')}, release {_s(m.get('release'))}) - dry run, nothing changes:")
        for w in list(getattr(db, 'SCOPE_WARN', None) or []):
            _say(f'  WARN {w}')
        for x in shared_builds.restore_plan_text(pl) or []:
            _say(f'  {x}')
        for rn, mr in (m.get('repos') or {}).items():
            ls = [l for l in (mr.get('layers') or []) if l]
            _say(f"  code {rn} : {_s(mr.get('targetSha'))[:9]} + {len(ls)} layer(s): {', '.join(_s(l.get('branch')) for l in ls)}")
        if (pl or {}).get('refused'):
            raise SystemExit(1)
        return
    for w in list(getattr(db, 'SCOPE_WARN', None) or []):
        _say(f'[{e}] WARN {w}')
    rid = new_request(e, {'kind': 'restore', 'branch': m.get('name'), 'mark': m.get('name'), 'schemas': sch, 'useTool': bool(p['use_tool_rollback'])})
    _say(f"[{e}] restore to {m.get('name')} queued as {rid} (holders are told to pause)")
    exit_request(wait_request(e, rid))


def _v_seed(p):
    _say(db.invoke_seed(p['e'], check=p['check']))
    if getattr(db, 'SEED_BAD', False):
        raise SystemExit(1)


def _v_lanes(p):   # owner / supervise / wt pool -Sync
    if p['sync']:
        r = _lane_pool('invoke_lane_resync', dry_run=p['dry_run'])
    elif p['migrate']:
        r = _lane_pool('invoke_lane_migrate', lanes_only=p['lanes_only'], dry_run=p['dry_run'])
    else:
        raise RuntimeError('usage: envy.py lanes -Migrate [-LanesOnly] [-DryRun] | -Sync [-DryRun]')
    if isinstance(r, int) and not isinstance(r, bool):
        return r
    _say(r)


def _v_cleanup(p):   # owner / coordinator: orphans of envs no longer configured; -Quick: old releases + cleanup.quick
    _say(cleanup.invoke_env_cleanup(quick=p['quick'], dry_run=p['dry_run']))


def _v_teardown(p):   # owner: the cascade guard's triggers and journal schema removed (doctor installs them again)
    e = p['e']
    if not db.marks_on(e):
        raise RuntimeError(f'[{e}] teardown: no marks here (db.engine mysql or mariadb, lib/db_presets.py)')
    g = db_presets.install_db_guard(e, remove=True) or {}
    _say(f"[{e}] cascade guard removed: {_s(g.get('removed'))} trigger(s), the journal schema dropped; envy.py doctor -Env {e} installs it again")


def _git(d, *a):
    return proc.git(d, *a, timeout=60)


def _v_deploy(p):
    e = p['e']
    bad = [r for r in (lane_standard.get_doctor(e) or []) if r.get('level') == 'FAIL']
    if bad:
        for r in bad:
            _say(f"FAIL {_s(r.get('what'))}")
        print(f'envy.py: deploy stopped: fix the FAIL lines (envy.py doctor -Env {e})', file=sys.stderr)
        raise SystemExit(1)
    state.touch_lease(e, state.AGENT)
    env_repos = config.env_repos(e)
    br, repo = p['branch'], p['repo']
    if p['dir_']:   # one worktree per repo (-Dir a,b), all on one branch
        dir_br, repo = {}, []
        for dd in kc.split_list(p['dir_'], ','):   # commas only: a path may hold a space
            if not osp.exists(dd):
                raise RuntimeError(f"Cannot find path '{dd}' because it does not exist.")
            dd = osp.abspath(dd)
            common = _git(dd, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip()
            if not common:
                raise RuntimeError(f'[{e}] {dd} is not a git worktree')
            dir_br[dd] = _git(dd, 'rev-parse', '--abbrev-ref', 'HEAD').out.strip()
            common = osp.normcase(osp.abspath(common))
            hit = next((r for r in env_repos.values() if osp.normcase(osp.abspath(_git(r['cfg'].get('checkout', ''), 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip() or '?')) == common), None)
            if not hit:
                raise RuntimeError(f"[{e}] {dd} is not a worktree of a repo this env runs ({', '.join(env_repos)})")
            repo.append(hit['name'])
            why = _slot_foreign(dd, state.AGENT)
            if why:
                print(f'envy.py: [{e}] deploy refused: {why}', file=sys.stderr)
                raise SystemExit(1)
            if _git(dd, 'status', '--porcelain', '--untracked-files=no').out.strip():
                kitlib.warn(f'{dd} has uncommitted changes: only committed work is deployed (crafty.py wt commit first)')
        one = list(dict.fromkeys(dir_br.values()))
        if len(one) > 1:
            raise RuntimeError(f"[{e}] -Dir worktrees are on different branches ({'; '.join(f'{k}: {v}' for k, v in dir_br.items())}): one deploy per branch; deploy one -Dir per call")
        br = one[0]
    if not br:
        raise RuntimeError('deploy needs -Dir <your worktree> or -Branch <branch>')
    if re.match(r'(?i)^(localenv|lane)/', br):
        raise RuntimeError('that is the env branch itself')
    if repo:   # a second target only by name (-Repo <repo>@<target>)
        targets = [x if x in env_repos else config.get_repo_cfg(x)['name'] for x in repo]
    else:
        targets = [r['name'] for r in env_repos.values() if '@' not in r['name'] and code.resolve_ref(r['cfg'].get('checkout'), br)]
    targets = [t for t in targets if t in env_repos]
    if not targets:
        raise RuntimeError(f"[{e}] branch {br} not found in any repo of this env ({', '.join(env_repos)})")
    shas, mig = {}, {}
    for rn in targets:   # the commit at request time
        sha = code.resolve_ref(env_repos[rn]['cfg'].get('checkout'), br)
        if not sha:
            raise RuntimeError(f'[{e}] {br} not found in {rn}')
        shas[rn] = sha
        mig[rn] = code.has_migrations(env_repos[rn]['cfg'].get('checkout'), env_repos[rn]['target'], sha)
    rid = new_request(e, {'kind': 'deploy', 'branch': br, 'shas': shas, 'migrations': mig})
    _say(f"[{e}] deploy {br} ({', '.join(f'{k} @ {v[:9]}' for k, v in shas.items())}) queued as request {rid}")
    for rn in [k for k, v in mig.items() if v]:
        _say(f"[{e}]   {rn} MIGRATIONS: they change the shared local DB"
             f"{'; the release mark keeps what their DDL destroys (envy.py migrations -Env ' + e + ' -Branch ' + br + ' lists the tables)' if db.marks_on(e) else ''}")
    exit_request(wait_request(e, rid))


def _v_drop(p):   # -Agent (release): a finished agent's layers; -Stale (supervise): merged, gone, orphan layers, all envs
    e, ag = p['e'], state.AGENT
    if p['stale']:
        for n in ([p['env_name']] if p['env_name'] else config.env_names()):
            sl = list(state.get_stale_layers(n, dry_run=p['dry_run']) or [])
            if p['dry_run']:
                for x in sl:
                    _say(f"[{n}] stale {_s(x.get('why'))}")
            elif sl:
                _say(state.add_layer_drops(n, sl))
        return
    if not p['branch'] and p['agent_given']:
        if state.test_parked(ag):
            _say(f'[{e}] layers of {ag} kept: it paused or handed off')
            return
        st = state.read_state(e)
        mine = [l for rn in st['release']['repos'] for l in state.layers(st, rn) if l.get('agent') == ag]
        if not mine:
            _say(f'[{e}] {ag} has no layer')
            return
        _say(state.add_layer_drops(e, [{'branch': l.get('branch'), 'agent': ag, 'why': f"finished: {l.get('branch')} ({p['note'] or 'agent finished'})"} for l in mine]))
        return
    if not p['branch']:
        raise RuntimeError('drop needs -Branch, -Agent or -Stale')
    rid = new_request(e, {'kind': 'drop', 'branch': p['branch']})
    _say(f"[{e}] drop {p['branch']} queued as {rid}")
    exit_request(wait_request(e, rid))


def _v_refresh(p):
    rid = new_request(p['e'], {'kind': 'refresh', 'branch': ''})
    _say(f"[{p['e']}] refresh queued as {rid}")
    exit_request(wait_request(p['e'], rid))


def _v_wait(p):
    if p['until']:
        wait_until(p['e'], p['until'], p['services'], p['timeout'])
        return
    if not p['id_']:
        raise RuntimeError('wait needs -Id <request> or -Until <state> [-Services a,b] [-Timeout 270]')
    state.touch_lease(p['e'], state.AGENT)
    exit_request(wait_request(p['e'], p['id_']))


def _qa_refusal(e, ag):
    """A QA tester (test:<CODE>@<run tag>) leases only for an item run.json gives a local env (2026-11-20: 4.7 GB of lane writes)."""
    m = re.match(r'^test:(?P<c>[^@]+)@(?P<t>.+)$', ag, re.I)
    if not m:
        return None
    tc, tt = m.group('c'), m.group('t')
    qd = paths.kit_path('qa-runs')
    dirs = sorted([d for d in (os.listdir(qd) if osp.isdir(qd) else []) if osp.isdir(osp.join(qd, d)) and
                   (d.lower() == tt.lower() or re.match(rf'(?i)^\d{{4}}-\d\d-\d\d-{re.escape(tt)}(-|$)', d))], reverse=True)
    tj = next((osp.join(qd, d, 'run.json') for d in dirs if osp.exists(osp.join(qd, d, 'run.json'))), None)
    tr = None
    if tj:
        try:
            with open(tj, encoding='utf-8-sig') as fh:
                tr = json.load(fh)
        except (OSError, ValueError):
            tr = None
    ti = None
    if isinstance(tr, dict):
        items = [x for x in (tr.get('items') or []) if isinstance(x, dict)]
        ti = next((x for x in items if _s(x.get('code')).lower() == tc.lower()), None) or next((x for x in items if _s(x.get('code')).lower() == re.sub(r'[A-Z]$', '', tc).lower()), None)
    if ti and not [x for x in (ti.get('localParts') or []) if x] and not _s(ti.get('localEnv')) and not _s(tr.get('localEnv')):
        return (f"[{e}] use refused for {ag}: item {tc} tests target {_s(ti.get('target') or tr.get('target'))} and run.json gives it no localParts or localEnv; "
                'a check that needs the local env: NOT_TESTED with env_fix / a lead-notes question (the lead adds localParts), never a lease of its own')
    return None


def _v_use(p):
    e, ag, services = p['e'], state.AGENT, p['services']
    # a lease starts only what it names (+ deps): owner 2026-11-20 "a lane might not need all resources"
    if not services and ag.lower().startswith('test:'):
        _say(f'[{e}] use refused for {ag}: name the services its checks call (-Services api[,web]); a tester never leases the whole env')
        raise SystemExit(2)
    qr = _qa_refusal(e, ag)
    if qr:
        _say(qr)
        raise SystemExit(1)
    if not services and not p['all_services']:
        _say(f"[{e}] use refused for {ag}: name the services you test (-Services {','.join(all_managed(e))} or a part; their dependencies come along); the whole env only with -All")
        raise SystemExit(2)
    names = config.closure(e, services or all_managed(e))
    for n in names:
        config.svc(e, n)
    mn = min(p['minutes'] or config.LEASE_MIN, config.MAX_LEASE_MIN)
    state.wake_deferred(e, until_done=True)   # drops due since the env went idle: the lease starts on the refreshed code
    until, said, o = _now_add(WAIT), None, {}
    while True:
        o['ok'] = False

        def ch(x):
            state.prune(x, e)
            blocked = [s for s in ((x.get('train') or {}).get('blockServices') or []) if s in names]
            old = x['leases'].get(ag)
            o['fresh'] = not old
            if old and blocked:   # a train waits on it: kept, not extended
                o.update(ok=True, rel=old.get('release'), capped=True)
            elif not blocked:   # a second use adds its services; the release moves to the current one
                x['leases'][ag] = {'services': list(dict.fromkeys(s for s in list((old or {}).get('services') or []) + names if s)),
                                   'repos': [r for r in ((old or {}).get('repos') or []) if r], 'release': config._int(x['release'].get('n')),
                                   'note': p['note'] or _s((old or {}).get('note')), 'lastUse': config.now(),
                                   **kitlib.new_kit_lease(ag, p['session'], mn if p['owner'] else 0)}   # no live holder: Prune frees it
                o.update(ok=True, rel=x['release'].get('n'))
            else:
                o['why'] = f"train {_s(x['train'].get('id'))} is switching {', '.join(blocked)} ({_s(x['train'].get('phase'))})"
        state.update_state(e, ch)
        if o['ok']:
            break
        if o.get('why') != said:
            _say(f"[{e}] lease waits: {o.get('why')}")
            said = o.get('why')
        ensure_loop(e)
        if _past(until):
            _say(f'[{e}] no lease yet after {_s(float(WAIT))} min: call use again to keep waiting')
            raise SystemExit(3)
        time.sleep(3)
    config.event(e, 'lease', {'agent': ag, 'services': names, 'minutes': mn})
    if o.get('fresh') and db.marks_on(e):
        try:
            mk = db.new_mark(e, f'use-{ag}', 'use')
            _say(f'[{e}] mark {mk} (restore -Mark {mk} brings the DB back to this start)')
        except Exception as ex:
            kitlib.warn(f'[{e}] no mark at the lease: {str(ex).splitlines()[0] if str(ex) else ""}')
    _say(f"[{e}] lease for {ag} on {', '.join(names)} {f'for {mn} min (owner)' if p['owner'] else 'while you are live'} (release {_s(o.get('rel'))})."
         f"{' Kept as is: a train waits for it - release when done.' if o.get('capped') else ' End: release.'}")
    ensure_loop(e)
    if wait_up(e, names):
        _say(show_status(e))
    else:
        raise SystemExit(1)


def _v_release(p):
    e, ag = p['e'], state.AGENT
    state.update_state(e, lambda x: x['leases'].pop(ag, None))
    config.event(e, 'release-lease', {'agent': ag})
    _say(f'[{e}] lease of {ag} released')


def _v_up(p):   # -Owner: the owner's hold for -Minutes (120); else a hold that lives while its holder does
    e, ag = p['e'], state.AGENT
    if not p['services']:
        st = state.read_state(e)
        state.prune(st, e)
        need = '; '.join(f"{k} [{','.join(map(_s, v.get('services') or []))}]" for k, v in st['leases'].items())
        _say(f"[{e}] up needs -Services <svc,..>. Leases need: {need}{'nothing' if not st['leases'] else ''}")
        raise SystemExit(1)
    names, mn = config.closure(e, p['services']), p['minutes'] or 120
    state.wake_deferred(e, until_done=True)

    def ch(x):
        x['holds'][ag] = {'services': names, **kitlib.new_kit_lease(ag, p['session'], mn if p['owner'] else 0)}
        x['suppress'] = None
    state.update_state(e, ch)
    _say(f"[{e}] holding {', '.join(names)} for {ag} {f'(owner) for {mn} min: unhold when done' if p['owner'] else 'while it is live (board beat / step / pid): unhold when done'}")
    ensure_loop(e)
    if wait_up(e, names):
        _say(show_status(e))
    else:
        raise SystemExit(1)


def _v_unhold(p):   # ends a hold (-Services: only those); services stop when idle, never at once
    e, ag, sv = p['e'], state.AGENT, p['services']

    def ch(x):
        if x['holds'].get(ag):
            cl = config.closure(e, sv) if sv else []
            left = [s for s in (x['holds'][ag].get('services') or []) if sv and s not in cl]
            if left:
                x['holds'][ag]['services'] = left
            else:
                x['holds'].pop(ag)
    state.update_state(e, ch)
    config.event(e, 'unhold', {'agent': ag, 'services': list(sv)})
    _say(f"[{e}] hold of {ag} {'on ' + ', '.join(sv) + ' ' if sv else ''}removed: services stop after their idle grace")


def _v_restart(p):   # down ends leases and stops dependents: this stops -Services only; the controller restarts them
    e = p['e']
    if not p['services']:
        raise RuntimeError('restart needs -Services <svc,..>')
    order = [s for s in config.env_services(e) if s['name'] in p['services'] and config.managed(s)][::-1]
    for s in order:
        if procs.healthy(e, s):
            procs.stop_svc(e, s, 'restarted')
        art = (state.read_state(e)['services'].get(s['name']) or {}).get('artifact')
        _say(f"[{e}] {s['name']} restarting{' from ' + _s(art) if art else ''}")

    def ch(x):
        for s in order:
            state.clear_start_backoff(x['services'].get(s['name']), 'restart asked')
    state.update_state(e, ch)
    config.event(e, 'restart', {'agent': state.AGENT, 'services': [s['name'] for s in order]})
    st = state.read_state(e)
    state.prune(st, e)
    wanted = [n for v in list(st['leases'].values()) + list(st['holds'].values()) for n in config.closure(e, list(v.get('services') or []))]
    idle = [s['name'] for s in order if s['name'] not in wanted]
    if idle:
        _say(f"[{e}] no lease or hold needs {', '.join(idle)}: down until the next use / up")
    back = [s['name'] for s in order if s['name'] in wanted]
    if back:
        ensure_loop(e)
        if wait_up(e, back):
            _say(show_status(e))
        else:
            raise SystemExit(1)


def _v_down(p):
    e = p['e']
    names = list(dict.fromkeys(p['services'] + config.dependents(e, p['services']))) if p['services'] else all_managed(e)
    o = {'lost': []}

    def ch(x):
        for a in list(x['holds']):
            x['holds'][a]['services'] = [s for s in (x['holds'][a].get('services') or []) if s not in names]
            if not x['holds'][a]['services']:
                x['holds'].pop(a)
        for a in list(x['leases']):
            if [s for s in (x['leases'][a].get('services') or []) if s in names]:
                o['lost'].append(a)
                x['leases'].pop(a)
        x['suppress'] = {'services': names, 'until': paths.kit_stamp('stored', _now_add(30))}
    state.update_state(e, ch)
    if o['lost']:
        _say(f"[{e}] ended the leases of {', '.join(o['lost'])}")
    for s in [s for s in config.env_services(e) if s['name'] in names][::-1]:   # dependents first
        if config.managed(s) and procs.healthy(e, s):
            procs.stop_svc(e, s, 'stopped by down')
            _say(f"[{e}] {s['name']} stopped")


def _v_promote(p):
    e, br = p['e'], p['branch']
    if not br:
        raise RuntimeError('promote needs -Branch')
    o = {'hit': []}

    def ch(x):
        for rn in list(x['release']['repos']):
            for l in [l for l in (x['release']['repos'][rn].get('layers') or []) if l]:
                if l.get('branch') == br:
                    l['promoted'] = {'by': state.AGENT, 'at': config.now(), 'release': x['release'].get('n'), 'sha': l.get('sha'), 'note': p['note'] or None}
                    o['hit'].append(rn)
    state.update_state(e, ch)
    if not o['hit']:
        raise RuntimeError(f'[{e}] {br} is not live here: deploy it first, test, then promote')
    config.event(e, 'promote', {'agent': state.AGENT, 'branch': br, 'release': state.read_state(e)['release'].get('n')})
    _say(f"[{e}] {br} promoted locally in {', '.join(o['hit'])} (release {_s(state.read_state(e)['release'].get('n'))})")


def _v_task(p):
    e, ag, tk = p['e'], state.AGENT, p['task']
    tasks = config.get_env_cfg(e).get('tasks') or {}
    t = tasks.get(tk) if isinstance(tasks, dict) else None
    if not t:
        raise RuntimeError(f"env {e} has no task '{tk}' ({', '.join(tasks) if isinstance(tasks, dict) else ''})")
    rn, key = config.repo_of(e, t), f'{ag}/task'
    state.wake_deferred(e, until_done=True)
    until, o = _now_add(WAIT), {}
    while True:
        def ch(x):
            state.prune(x, e)
            if rn not in ((x.get('train') or {}).get('blockRepos') or []):
                x['leases'][key] = {'services': [], 'repos': [rn], 'release': config._int(x['release'].get('n')), 'note': f'task {tk}',
                                    **kitlib.new_kit_lease(ag, p['session'], process_id=os.getpid())}
                o['ok'] = True
        state.update_state(e, ch)
        if o.get('ok'):
            break
        if _past(until):
            _say(f'[{e}] a train is changing {rn} : run the task again later')
            raise SystemExit(3)
        time.sleep(3)
    try:
        r = config.env_repos(e)[rn]
        if not osp.exists(osp.join(r['wt'], '.git')):
            raise RuntimeError(f'[{e}] {rn} has no env worktree yet: run envy.py refresh -Env {e} first')
        lane_standard.sync_dep_links(e, r)
        sdir = config.svc_dir(e, t)
        cmd = config.expand_placeholders(str(t.get('cmd') or ''), e, t, sdir, '')
        _say(f'[{e}] task {tk} in {sdir} : {cmd}')
        sys.stdout.flush()
        with config.with_env(config.env_vars(e, t)):
            if t.get('gated'):
                rc = subprocess.run([proc.python_exe(), '-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'crafty.py'), 'gate', '-Dir', sdir, '-Cmd', cmd]).returncode
            elif os.name == 'nt':
                bat = osp.join(paths.kit_path('localenv', create=True), f'run/{e}-task-{tk}.cmd')
                os.makedirs(osp.dirname(bat), exist_ok=True)
                with open(bat, 'w', encoding='ascii', errors='replace', newline='') as fh:
                    fh.write(f'@echo off\r\n{cmd}\r\n')
                rc = subprocess.run(f'cmd.exe /d /c "{bat}"', cwd=sdir).returncode
            else:
                rc = subprocess.run(['/bin/sh', '-c', cmd], cwd=sdir).returncode
    finally:
        state.update_state(e, lambda x: x['leases'].pop(key, None))
    if rc:
        raise RuntimeError(f'[{e}] task {tk} failed (exit {rc})')


def _v_migrations(p):   # live migration layers, or the tables -Branch's migrations touch (what its release mark slices)
    e, br = p['e'], p['branch']
    env_repos, st = config.env_repos(e), state.read_state(e)
    if p['dir_'] and not br:
        br = _git(osp.abspath(kc.split_list(p['dir_'], ',')[0]), 'rev-parse', '--abbrev-ref', 'HEAD').out.strip()
    if not br:
        for rn in st['release']['repos']:
            for l in [l for l in state.layers(st, rn) if l.get('migrations')]:
                _say(f"[{e}] {rn} {_s(l.get('branch'))} ({_s(l.get('agent'))}) since release {_s(l.get('since'))}: MIGRATIONS")
        return
    for r in env_repos.values():
        sha = code.resolve_ref(r['cfg'].get('checkout'), br)
        if not sha or not code.has_migrations(r['cfg'].get('checkout'), r['target'], sha):
            continue
        tm = code.get_mig_touched(e, r['name'], f"origin/{r['target']}", sha) or {}
        items = list(tm.get('items') or [])
        _say(f"== {r['name']} {br}: {len(items)} table(s) touched (via {_s(tm.get('via'))}){' - none found: a restore past its DDL is refused' if tm.get('unknown') else ''}")
        for i in items:
            cols = list(i.get('columns') or [])
            _say(f"   {_s(i.get('kind')):<7} {_s(i.get('table'))}{' (' + ', '.join(map(_s, cols)) + ')' if cols else ''}")


def _v_sql(p):   # read-only via db.query (engine preset or env hook); -Query schemaSizes: the engine's query; -Fix: one guarded write (ENV-FIX)
    e, q = p['e'], p['query']
    down = db.db_port_down(e)
    if down:
        _say(down)
        raise SystemExit(1)
    if p['fix']:
        _say(db_presets.invoke_db_sql_fix(e, q, state.AGENT))
        return
    eng = (db_presets.get_db_engine(e) or {}) if _has('db_presets') else {}
    if q == 'schemaSizes' and callable(eng.get('sizes')):
        _say(eng['sizes']({'e': e}))
        return
    if q == 'schemaSizes':
        q = eng.get('schemaSizes')
        if not q:
            raise RuntimeError(f'engine {db_presets.get_db_engine_name(e)}: no schemaSizes query (lib/db_engines.py)')
    if not cleanup.test_read_only_sql(q):
        raise RuntimeError('sql needs -Query with ONE read-only statement (select / show / explain / with ...)')
    err = db.invoke_hook(e, 'query', {'sql': q})
    _say(list(getattr(db, 'HOOK_OUT', None) or []))
    if err:
        raise RuntimeError(err)


def _v_dbtemp(p):   # '<id> <temp GB> <seconds> <query>' a connection (storage.db.use); -Kill <id> ends one (storage.db.kill)
    e = p['e']
    if not _has('db_presets') or not hasattr(db_presets, 'get_db_temp_use') or not db_presets.test_db_temp_use(e):
        raise RuntimeError(f'[{e}] dbtemp needs an engine with tempSql (lib/db_engines.py)')
    if db.db_svc_down(e):   # a resting lane DB: no connections, no temp
        _say(f"[{e}] dbtemp: {_s((db.db_svc(e) or {}).get('name'))} rests (starts with a lease): no temp")
        return
    down = db.db_port_down(e)
    if down:
        _say(f'{down}; dbtemp: no temp')
        return
    if p['kill']:
        db_presets.stop_db_conn(e, p['kill'])
        config.event(e, 'db-kill', {'id': p['kill'], 'by': state.AGENT})
        _say(f"[{e}] db connection {p['kill']} killed")
        return
    for q in db_presets.get_db_temp_use(e) or []:
        _say(f"{_s(q.get('id'))} {_rt(q.get('gb'))} {_s(q.get('secs'))} {log.mask(_s(q.get('query')))}")


def _v_logs(p):
    e, sv = p['e'], p['services']
    if not sv:   # no -Service: localEnv.defaultService, else the only service, else usage (no crash)
        sn = [s['name'] for s in config.env_services(e)]
        dsv = _s(config.opt('defaultService', ''))
        sv = [dsv] if dsv and dsv in sn else [sn[0]] if len(sn) == 1 else []
        if not sv:
            _say(f"logs needs -Service: one of {', '.join(sn)} (envy.py logs -Env {e} -Service <name>)")
            raise SystemExit(2)
    state.touch_lease(e, state.AGENT)
    f = config.log_file(e, sv[0])
    _say(procs.read_log_tail(f, p['tail'], p['grep'], p['since']) if osp.exists(f) else f'no log yet: {f}')


def _v_events(p):
    e = p['e']
    state.touch_lease(e, state.AGENT)
    ev = [x for x in log.read_log(['env'], datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)) if x.get('env') == e]
    ev = ev[-p['tail']:] if p['tail'] > 0 else []
    if not ev:
        _say('no events yet')
    for x in ev:
        _say(ps_json({k: v for k, v in x.items() if k != 'stream'}, compress=True))


def _v_exec(p):
    """_exec: the service wrapper the controller starts; output copied byte for byte into the log (rotated past logMaxMB)."""
    e = p['e']
    s = config.svc(e, p['services'][0])
    sdir, lg = config.svc_dir(e, s), config.log_file(e, s['name'])
    cmd = config.start_cmd(e, s, p['artifact'])
    # its temp files in one folder per service, emptied each start (a live instance keeps its files); env vars below win
    stmp = osp.join(paths.kit_path('localenv', create=True), f"tmp/{e}-{s['name']}")
    if not (s.get('port') and procs.test_port_listening(config._int(s['port']))):
        shutil.rmtree(stmp, ignore_errors=True)
    os.makedirs(stmp, exist_ok=True)
    os.environ['TMP'] = os.environ['TEMP'] = os.environ['TMPDIR'] = osp.abspath(stmp)   # arch-ok: the service's own temp, under <runtime>/localenv
    config.clear_empty_env()
    for k, v in config.env_vars(e, s).items():
        config.set_env_var(k, v)
    os.chdir(sdir)
    eol = '\r\n' if os.name == 'nt' else '\n'

    def add(t):
        with open(lg, 'a', encoding='utf-8', newline='') as fh:
            fh.write(t + eol)
    add(f'== {config.now()} start in {sdir} : {cmd}')
    if os.name == 'nt':
        bat = osp.join(paths.kit_path('localenv', create=True), f"run/{e}-{s['name']}.cmd")
        os.makedirs(osp.dirname(bat), exist_ok=True)
        with open(bat, 'w', encoding='ascii', errors='replace', newline='') as fh:
            fh.write(f'@echo off\r\n({cmd}\r\n) 2>&1\r\n')
        pr = subprocess.Popen(f'cmd.exe /d /c "{bat}"', cwd=sdir, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    else:
        pr = subprocess.Popen(['/bin/sh', '-c', f'{{ {cmd}\n}} 2>&1'], cwd=sdir, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    cap = int(float(s.get('logMaxMB') or config.LOG_MAX_MB) * (1 << 20))
    out = open(lg, 'ab')
    try:
        for buf in iter(lambda: pr.stdout.read1(65536), b''):   # until the service's output ends
            out.write(buf)
            out.flush()
            if cap > 0 and out.tell() > cap:   # a reader holding it: next time
                out.close()
                try:
                    os.replace(lg, lg + '.prev')
                except OSError:
                    pass
                out = open(lg, 'ab')
        pr.wait()
    finally:
        out.close()
    add(f'== {config.now()} exited {pr.returncode}')


_VERB_FNS = {'envs': _v_envs, 'status': _v_status, 'doctor': _v_doctor, 'mark': _v_mark, 'restore': _v_restore, 'seed': _v_seed, 'lanes': _v_lanes,
             'cleanup': _v_cleanup, 'teardown': _v_teardown, 'deploy': _v_deploy, 'drop': _v_drop, 'refresh': _v_refresh, 'wait': _v_wait, 'use': _v_use,
             'release': _v_release, 'up': _v_up, 'unhold': _v_unhold, 'restart': _v_restart, 'down': _v_down, 'promote': _v_promote, 'task': _v_task,
             'migrations': _v_migrations, 'sql': _v_sql, 'dbtemp': _v_dbtemp, 'logs': _v_logs, 'events': _v_events, '_exec': _v_exec}


# ---- entry verbs: one function per verb, localenv's flags minus `action`
def verb(name):
    """envy.py VERBS target for one verb: localenv(name, ...) with localenv's signature minus action."""
    def fn(*a, **k):
        return localenv(name, *a, **k)
    sig = inspect.signature(localenv)
    fn.__signature__ = sig.replace(parameters=[x for x in sig.parameters.values() if x.name != 'action'])
    fn.__kit_aliases__ = localenv.__kit_aliases__
    fn.__name__ = fn.__qualname__ = name
    return fn


ENTRY_VERBS = [v for v in ENVY_VERBS if v != 'help'] + ['tenant', 'priority']
for _v in ENTRY_VERBS:
    globals()['verb_' + _v.strip('_')] = verb(_v)


def adapter_verbs():
    """Verbs the envy adapter modules register (kind envy-verb) -> {name: entry function}."""
    config.load_adapters()
    return {k: verb(k) for k in adapters.ADAPTERS.get('envy-verb') or {}}
