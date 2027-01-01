"""envy verbs: envy verb implementation (envs, status, doctor, deploy, wait, use, release, promote, task, logs, events,
migrations, sql, dbtemp, mark, marks, seed, drop, up, unhold, restart, down, refresh, teardown, restore, lanes, _exec)
plus adapter verb dispatch.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L15-25 base · L28-61 value formatting · L64-80 lane names in shown text · L83-97 process / lease / pool helpers ·
  L100-406 verb helpers · L409-527 the verb · L530-781 verb bodies · L784-1262 service verb bodies · L1265-1285 entry verbs"""
import datetime, importlib, inspect, json, os, re, shutil, subprocess, sys, time, uuid
import os.path as osp

from _kit import adapters, cli, config as kc, log, paths, proc, clock, leases, os_, params
from _kit.fmt import exact_text, fmt_dt, json_text, show_text
from envy.lib import config, kitlib, state


# ---- base: shared helpers of this module
code, db, procs, daemon, cleanup, shared_builds, db_engines, db_presets, lane_standard, tenant_models, tenant_schema = (
    kitlib.Lazy(n) for n in ('code', 'db', 'procs', 'daemon', 'cleanup', 'shared_builds', 'db_engines', 'db_presets', 'lane_standard', 'tenant_models', 'tenant_schema'))

ENVY_VERBS = ['help', 'envs', 'status', 'doctor', 'deploy', 'wait', 'use', 'release', 'promote', 'task', 'logs', 'events', 'migrations', 'sql', 'dbtemp', 'mark',
              'marks', 'restore', 'seed', 'teardown', 'cleanup', 'up', 'unhold', 'restart', 'down', 'drop', 'refresh', 'lanes', '_exec']
USAGE_RX = r'unknown env|-Env needed|No local environments configured|needs -|marks lists the marks'   # $KitVerbOnError: exit 2
WAIT = 4.5          # $Wait of the running verb (minutes); localenv sets it (default guard.warmSec / 60)
JSON = False        # $Json of the running verb
LANE_OUT = True     # shown lane names in text output
STATUS_SNAP = None  # $script:StatusSnap


# ---- value formatting: scalar rendering and JSON output helpers
def _rt(v):
    """A float read back (repr, integral without '.0'); anything else as _s."""
    return exact_text(v, 'E') if isinstance(v, float) else _s(v)


def _s(v):
    """A value for display (floats '.15g', 1E+20 exponents)."""
    return show_text(v, 'E')


def _hm(v, fmt='%H:%M'):
    d = fmt_dt(v)
    return d.strftime(fmt) if d else ''


def _min_since(v):
    """Whole minutes elapsed since timestamp v (banker's rounding)."""
    m = clock.minutes_since(v)
    return None if m is None else round(m)


def _json_out(items, as_array=False):
    """Print JSON output: nothing when empty, object if len==1 (unless as_array), else JSON array."""
    items = list(items)
    if not items:
        return
    print(json_text(items if as_array or len(items) > 1 else items[0]))


def _one(xs):
    """Collapse iterable: empty -> None, 1 item -> item, else list."""
    xs = list(xs)
    return None if not xs else xs[0] if len(xs) == 1 else xs


# ---- lane names in shown text: pool label rewriting for user-facing output
from crafty.lib import wt_pool  # noqa: E402
from crafty.lib.wt_pool import from_lane_label as _from_lane_label, lane_text as _lane_text  # noqa: E402  (one copy)


def _say(x):
    """Print text values with lane labels rewritten when LANE_OUT is active (handling lists and generators)."""
    if x is None:
        return
    if isinstance(x, (list, tuple)) or inspect.isgenerator(x):
        for y in x:
            _say(y)
        return
    if isinstance(x, dict):
        print(json_text(x))
        return
    print(_lane_text(str(x)) if LANE_OUT else str(x))


# ---- process / lease / pool helpers: psutil snapshots, lease history, and pool dispatch


def _poll(sec):
    """Sleep sec seconds, or KIT_POLL_MS ms when overridden by tests."""
    ms = os.environ.get('KIT_POLL_MS')
    time.sleep(int(ms) / 1000 if ms else sec)


def _now_add(minutes):
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)


def _past(at):
    return datetime.datetime.now(datetime.timezone.utc) > at


# ---- verb helpers: request queueing, waiting loops, and state polling
def test_envy_verb(v):
    """Validate built-in or registered envy-verb adapter name, raising cli.Stop on unknown verb."""
    reg = list(adapters.ADAPTERS.get('envy-verb') or {})
    if v in ENVY_VERBS or v in reg:
        return True
    raise cli.Stop(f"unknown verb '{v}' (verbs: {', '.join(x for x in ENVY_VERBS + reg if not x.startswith('_'))}; adapters add more: kind envy-verb)")


def ensure_loop(e):
    """Ensure the background daemon loop for env e is running, starting it detached if stopped."""
    st = state.read_state(e)
    if state.owned(st.get('loop'), f'_daemon -Env {e}'):
        return
    procs.start_pwsh(['_daemon', '-Env', e], osp.join(paths.KITLIB, 'envy'), f'_daemon -Env {e}', config.log_file(e, 'loop'))
    for _ in range(20):
        time.sleep(0.3)
        if state.read_state(e).get('loop'):
            break


def new_request(e, r):
    """Enqueue request r onto env e's controller state (waking deferred requests) and return its request id."""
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
    """Exit 3 while request r is unfinished, exit 1 on refusal/failure, or return normally on success."""
    if r and r.get('status') != 'done':
        raise SystemExit(3)
    if r and re.search(r'(?i)refus|reject|error|roll|fail', _s((r.get('result') or {}).get('outcome'))):
        raise SystemExit(1)


def _gave_up(e, n, sv):
    """the kit tries a failed service no more: 3 failures in 30 min, or a config error that still holds"""
    recent = [t for t in sv.get('restarts') or [] if t and (clock.minutes_since(t) or 0) < 30]
    why = str(sv.get('why') or '')
    return len(recent) >= 3 or ': config: ' in why and why == str(lane_standard.get_svc_config_error(e, config.svc(e, n)) or '')


def wait_until(e, st_want, names, sec):
    """Poll status until all named services reach st_want, raising SystemExit(1) on failure or timeout."""
    from _kit.os_ import wait_change
    want = list(names) if names else all_managed(e)
    for n in want:
        config.svc(e, n)   # raises for a name the env does not have: never 'up'
    why = ['']

    def step():   # a service's start / stop writes the state file: its folder's change wakes it; port and process states: the backstop
        global STATUS_SNAP
        STATUS_SNAP = os_.proc_snap()
        bad = [x for x in show_status(e, True)['services'] if x['service'] in want and not _s(x['state']).lower().startswith(st_want.lower())]
        why[0] = ', '.join(f"{x['service']} {_s(x['state'])}" for x in bad)
        if not bad:
            return 'ok'
        sv = state.read_state(e)['services']
        return 'failed' if st_want != 'failed' and [x for x in bad if x['state'] == 'failed' and _gave_up(e, x['service'], sv.get(x['service']) or {})] else None
    got = wait_change(step, [osp.dirname(state.state_file(e))], sec, 5, backstop=15, min_gap=2)   # localenv holds every env's state
    if got == 'ok':
        _say(f"[{e}] {', '.join(want)}: {st_want}")
        return
    _say(f'[{e}] failed: {why[0]}' if got else f'[{e}] not {st_want} after {sec} s: {why[0]} (rerun: none failed)')
    raise SystemExit(1)


def wait_request(e, rid):
    """Stream progress lines until request rid completes or -Wait minutes elapse, returning the request dict."""
    from _kit.os_ import wait_change
    said, last = [None], {}

    def step():   # the state file's folder changes on each train phase; a done request ends the wait
        st = state.read_state(e)
        r = last['r'] = next((q for q in st['requests'] if q.get('id') == rid), None)
        if not r:
            raise RuntimeError(f'[{e}] no request {rid}')
        if r.get('status') == 'done':
            return r
        t = st.get('train') or {}
        if r.get('status') == 'queued':
            msg = 'queued' + (f" (train {_s(t.get('id'))} running: {_s(t.get('phase'))})" if st.get('train') else '')
        else:
            wf = [x for x in (t.get('waitingFor') or []) if x is not None]
            msg = f"in train {_s(t.get('id'))}: {_s(t.get('phase'))}" + (f" - waiting for {', '.join(map(_s, wf))}" if wf else '')
        if msg != said[0]:
            print(f"[{e}] {r.get('kind')} {_s(r.get('branch'))}: {msg}")
            said[0] = msg
        ensure_loop(e)
        return None
    r = wait_change(step, [osp.dirname(state.state_file(e))], float(WAIT) * 60, 3)
    if r:
        res = r.get('result') or {}
        rel = ' in release ' + _s(res['release']) if res.get('release') else ''
        msg = ': ' + _s(res['message']) if res.get('message') else ''
        print(f"[{e}] {r.get('kind')} {_s(r.get('branch'))} -> {_s(res.get('outcome')).upper()}{rel}{msg}")
        return r
    r = last['r']
    print(f"[{e}] still {r.get('status')} after {_s(float(WAIT))} min - it keeps going; continue with: envy.py wait -Env {e} -Id {rid}")
    return r


def all_managed(e):
    return [s['name'] for s in config.env_services(e) if config.managed(s)]


def wait_up(e, names, wait=None):
    """Wait until all named managed services become healthy (True), or 3 failures in 30 min / timeout (False)."""
    from _kit.os_ import wait_change
    said = [None]

    def step():   # a start writes status up / failed to the state file once healthy (procs start_svc): its folder's change wakes it
        st = state.read_state(e)
        down = [n for n in names if config.managed(config.svc(e, n)) and not procs.healthy(e, config.svc(e, n))]
        if not down:
            for n in names:   # any program that answers on the port is healthy: say whose it is
                c = config.svc(e, n)
                if config.managed(c) and c.get('port') and not state.owned(st['services'].get(n)):
                    pids = ', '.join(map(str, procs.get_port_pids(c['port']))) or '?'
                    print(f'[{e}] {n} adopted: process {pids}, not started by the environment (other code may run there: envy.py restart -Env {e} -Services {n})')
            return 'up'
        sv = lambda n: st['services'].get(n) or {}
        msg = 'waiting for ' + ', '.join(f"{n} ({_s(sv(n).get('status'))})" for n in down) + (f"; train: {_s(st['train'].get('phase'))}" if st.get('train') else '')
        if msg != said[0]:
            print(f'[{e}] {msg}')
            said[0] = msg
        failed = [n for n in down if sv(n).get('status') == 'failed' and _gave_up(e, n, sv(n))]
        if failed:
            print(f"[{e}] {', '.join(failed)} failed for good ({_s(sv(failed[0]).get('why'))}): see envy.py logs -Env {e} -Service {failed[0]}")
            return 'failed'
        ensure_loop(e)
        return None
    got = wait_change(step, [osp.dirname(state.state_file(e))], float(WAIT if wait is None else wait) * 60, 3, backstop=15, min_gap=2)
    if not got:
        print(f'[{e}] not up yet after {_s(float(WAIT))} min (it keeps starting): call the same command again to keep waiting')
    return got == 'up'


def show_status(env1, json_=None, up=None):
    """Show-Status: the env's state (prune persisted); -Json: the object, else the text lines; up: procs.healths of several envs."""
    json_ = JSON if json_ is None else json_
    if osp.exists(state.state_file(env1)):
        state.update_state(env1, lambda x: state.prune(x, env1))
    st = state.read_state(env1)
    state.prune(st, env1)
    snap, up = STATUS_SNAP or os_.proc_snap(), up or procs.healths([env1])
    svcs = []
    for s in config.env_services(env1):
        x = st['services'].get(s['name']) or {}
        h = up[env1, s['name']]
        silent = not h and x.get('status') == 'up' and state.owned(x)
        ids = procs.svc_pids(env1, s, st, snap) if h or silent else []
        listens = None
        if h and ids and os.name == 'nt':
            procs.get_port_pids(0)
            ports = (getattr(procs, 'LISTEN_SNAP', None) or {}).get('ports') or {}
            listens = _one(sorted({int(p) for p, ps in ports.items() if [q for q in (ps or []) if q in ids]}))
        elif h and ids and proc.which('lsof'):
            r = proc.run_exe('lsof', ['-nP', '-a', '-p', ','.join(map(str, ids)), '-iTCP', '-sTCP:LISTEN', '-Fn'], timeout=30)   # param-ok: hang bound
            listens = _one(sorted({int(m.group(1)) for m in (re.search(r':(\d+)$', ln) for ln in r.out.splitlines()) if m}))
        waiting = x.get('status') == 'waiting' and proc.pid_alive(x.get('waitPid'), x.get('waitStart')) if x.get('waitPid') else False
        if h:
            sta = 'up (external)' if not config.managed(s) else 'up' if state.owned(x) else 'up (adopted)'
        elif silent:
            sta = 'not answering'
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
            'restarts30': len([t for t in (x.get('restarts') or []) if t and (clock.minutes_since(t) or 0) < 30])})
    sha9 = lambda v: _s(v)[:9]
    t, kf = st.get('train'), procs.get_keep_free()
    ms = [m for m in (st.get('marks') or []) if m]
    b = ([m for m in ms if m.get('kind') == 'baseline'] or [None])[-1]
    seed = st.get('seed')
    ln = lambda l: (_hm(l['until']) if l.get('owner') else None)
    o = {
        'env': env1, 'release': st['release'].get('n'), 'releasedAt': st['release'].get('at'), 'lastUsed': leases.format_lease_last(leases.lease_last().get(f'env|{env1}')),
        'repos': [{'repo': rn, 'target': rr.get('target'), 'targetSha': sha9(rr.get('targetSha')),
                   'layers': [{'branch': l.get('branch'), 'agent': l.get('agent'), 'sha': sha9(l.get('sha')), 'migrations': bool(l.get('migrations')),
                               'promoted': f"release {_s(l['promoted'].get('release'))}" if l.get('promoted') else None} for l in (rr.get('layers') or []) if l]}
                  for rn, rr in st['release']['repos'].items()],
        'train': {'id': t.get('id'), 'phase': t.get('phase'), 'waitingFor': list(t.get('waitingFor') or []), 'waitSince': t.get('waitSince'),
                  'requests': len(t.get('requests') or []), 'quietMin': state.train_quiet_min(t, env1), 'stallMin': config.TRAIN_STALL_MIN} if t else None,
        'trainDead': dict(st['trainDead']) if st.get('trainDead') and (clock.minutes_since(st['trainDead'].get('at')) or 0) < 120 else None,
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
                  'baselineAgeDays': round((clock.minutes_since(b.get('at')) or 0) / 1440, 1) if b else None,
                  'expired': [m for m in (st.get('expiredMarks') or []) if m], 'binlogDays': (st.get('binlog') or {}).get('days'),
                  'dbDown': db.db_svc_down(env1)} if ms or st.get('binlog') else None,
        'schemaSizes': bool((lambda g: g.get('schemaSizes') or g.get('sizes'))(db_presets.get_db_engine(env1) or {})),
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
        rq, drops = [x for x in o['recent'] if ' -> ' in x], [x for x in o['recent'] if ' -> ' not in x]
        rows = [x for x in rq[:-2] if ' -> live' not in x] + rq[-2:] + drops[-1:]   # what went wrong, the newest two, the newest dropped layer
        yield f"  recent: {'; '.join(rows)}" + (f"; {len(o['recent']) - len(rows)} more: status -Env {env1} -Json" if len(o['recent']) > len(rows) else '')
    mk = o['marks']
    if mk:
        bl = f"{mk['baseline']}, {_s(mk['baselineAgeDays'])} d old" if mk['baseline'] else 'none: seed'
        yield (f"  marks: {mk['count']} (newest {_s(mk['newest'])}; baseline {bl}; binlog keeps {_s(mk['binlogDays'])} d)"
               f"{'; expired ' + _s(len(mk['expired'])) + ': envy.py mark -Env ' + env1 if mk['expired'] else ''}")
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
             minutes: int = 0, wait: float = None, tail: int = 80, grep='', since: float = 0, json_: bool = False, lane: int = 0, until='',
             timeout: int = None, all_services: bool = False):
    """Execute one envy verb (usage errors exit 2, unexpected errors exit 1)."""
    if dry_run and action in (*_VERB_FNS, 'priority') and (action not in DRY_RUN_OK or action == 'doctor' and fix) and not (action == 'drop' and stale):
        cli.no_preview(f'envy {action}', 'restore, lanes, cleanup, drop -Stale, tenant, doctor without -Fix')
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


def _localenv(action, op, from_, tenant, as_, mask, env_name, agent, branch, repo, dir_, services, service, task, note, id_, session, artifact, query, kill,
              owner, name, mark, release, schemas, dry_run, refresh, stale, migrate, lanes_only, sync, quick, check, use_tool_rollback, fix, minutes, wait,
              tail, grep, since, json_, lane, until, timeout, all_services):
    global WAIT, JSON, LANE_OUT, STATUS_SNAP
    warm = float(params.param('guard.warmSec') or 270)   # -Wait / -Timeout unset: the longest wait an agent may sit in
    wait, timeout = warm / 60 if wait is None else wait, int(warm) if timeout is None else timeout
    agent_given = agent is not None
    agent = agent if agent_given else os_.agent_id('main')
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
    typed = env_name   # the label lookup below can turn a group name into lane 1's id
    if env_name:   # -Env takes the id or the shown name (shop·Kestrel, shop-kestrel)
        env_name = _from_lane_label(env_name)
    clash = list(lane_standard.test_port_clash() or [])
    if clash:
        m = f"localEnv port clash (envs run side by side; give each service its own port): {'; '.join(map(str, clash))}"
        if action in ('envs', 'status', 'doctor', 'logs', 'events', 'release', '_exec'):
            kitlib.warn(m)
        else:
            raise RuntimeError(m)
    names_all = config.env_names()
    named = _named_lane(env_name, names_all, typed)
    if env_name:
        env_name = config.resolve_env_alias(env_name)
        lanes = config.lane_names(env_name) if lane else []
        if lane and _s(typed).lower() != _s(config.get_env_cfg(env_name).get('group')).lower() and env_name != (lanes[lane - 1:lane] or [env_name])[0]:   # a group name: -Lane picks
            raise RuntimeError(f'-Env {env_name} and -Lane {lane} ({lanes[lane - 1]}) name different envs: pass only one of them')
    if not env_name and action == 'release':   # release without -Env: the env (lane) the agent leases (retro 2026-11-23)
        held = [n for n in names_all if agent in state.read_state(n)['leases']]
        if len(held) == 1:
            env_name = held[0]
        elif held:
            raise RuntimeError(f"-Env needed: {agent} leases {', '.join(held)} (envy.py release -Env <env>)")
    if not env_name and action == 'wait' and id_:   # a request id names one env
        env_name = next((n for n in names_all if any(r.get('id') == id_ for r in state.read_state(n)['requests'])), env_name)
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
        env_name = shared_builds.select_lane(env_name, agent, lane, action, id_, named=named)
    elif env_name and agent != 'main' and (action == 'deploy' or (action == 'wait' and id_)) and config._int(config.get_env_cfg(env_name).get('lane')) > 1:
        env_name = shared_builds.select_lane(env_name, agent, 0, action, id_, env_name)   # a named lane another agent leases: a free one
    e = env_name
    p = dict(e=e, op=op, from_=from_, tenant=tenant, as_=as_, mask=mask, env_name=env_name, agent=agent, agent_given=agent_given, branch=branch, repo=repo,
             dir_=dir_, services=services, task=task, note=note, id_=id_, session=session, artifact=artifact, query=query, kill=kill, owner=owner, name=name,
             mark=mark, release=release, schemas=schemas, dry_run=dry_run, refresh=refresh, stale=stale, migrate=migrate, lanes_only=lanes_only, sync=sync,
             quick=quick, check=check, use_tool_rollback=use_tool_rollback, fix=fix, minutes=minutes, wait=wait, tail=tail, grep=grep, since=since,
             json_=json_, lane=lane, until=until, timeout=timeout, all_services=all_services)
    fn = _VERB_FNS.get(action)
    if fn:
        return fn(p)
    return _adapter_verb(action, p)


def _named_lane(raw, names_all, typed=''):
    """-Env names a lane (raw: its id after the label lookup), not an old alias or, as typed, the group name (laneIds unset: lane 1 id == group): use / task stay on it."""
    return raw in names_all and _s(typed or raw).lower() != _s(config.get_env_cfg(raw).get('group')).lower()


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
    whole = {}
    for n in config.env_names():
        ln, c = config.lane_names(n), config.get_env_cfg(n)
        lx = f" (lane {_s(c.get('lane'))} of {ln[0]}; deploy -Env {ln[0]} picks one)" if len(ln) > 1 else ''
        _say(f"{n}{lx}{' - ' + _s(c['description']) if c.get('description') else ''}")
        svcs = config.env_services(n)
        whole[n] = [{k: v for k, v in s.items() if k in ('name', 'repo', 'dir', 'dependsOn', 'hot', 'static', 'artifact', 'aiStack')} for s in svcs] + [c.get('tasks')]
        if n != ln[0] and whole[n] == whole.get(ln[0]):   # a lane differs by its ports only
            _say(f"  as {ln[0]}, ports: " + ', '.join(f"{_s(s['name'])} :{_s(s['port'])}{' debug :' + _s(s['debugPort']) if s.get('debugPort') else ''}" for s in svcs if s.get('port')))
            continue
        for s in svcs:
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
    STATUS_SNAP = os_.proc_snap()
    up = procs.healths(names)
    out = [show_status(n, up=up) for n in names]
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
        _say(f"  {_s(m.get('name')):<34} {_s(m.get('kind')):<8} {_hm(m.get('at'), '%Y-%m-%d %H:%M')}  release {_s(m.get('release')):<4} {_s(m.get('pos'))}"
             + (f" (no longer holds {', '.join(m['lost'])})" if m.get('lost') else ''))
    if st.get('expiredMarks'):
        _say(f"  expired (binlog gone): {', '.join(map(_s, st['expiredMarks']))}")
    if st.get('binlog'):
        _say(f"  the binlog keeps {_s(st['binlog'].get('days'))} d (oldest {_s(st['binlog'].get('oldest'))})")


def _v_restore(p):   # owner / coordinator: DB (flashback + rollbacks) and code back to a mark; -DryRun: the plan
    e = p['e']
    if not p['dry_run'] and (why := db_presets.writer_refusal(state.AGENT)):
        raise RuntimeError(f'restore refused: {why}; -DryRun shows the plan')
    if not db.marks_on(e):
        raise RuntimeError(f'[{e}] restore needs marks: a marks engine (envy.py mark says which)')
    if not p['mark'] and p['release'] < 0:
        raise RuntimeError('restore needs -Mark <name> or -Release <n> (envy.py mark -Env <env> lists them)')
    st = state.read_state(e)
    m = db.find_mark(st, p['mark'], p['release'])
    sch = db.test_restore_scopes(e, p['schemas']) if p['schemas'] else list(db.get_mark_scopes(e, m) or [])
    if p['dry_run']:
        pl = shared_builds.get_restore_plan(e, m, sch)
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
    down = db.db_port_down(p['e'])   # DB down: one fix line, not an ERROR 2003 per item (kitty-envfix-8 2026-12-08)
    if down:
        ds = (db.db_svc(p['e']) or {}).get('name') or '<db service>'
        _say(f"{down}; agents: envy.py use -Env {p['e']} -Services {ds}, then seed again")
        raise SystemExit(1)
    _say(db.run_seed(p['e'], check=p['check']))
    if getattr(db, 'SEED_BAD', False):
        raise SystemExit(1)


def _v_lanes(p):   # owner / supervise / wt pool -Sync
    if p['sync']:
        r = wt_pool.lane_resync(dry_run=p['dry_run'])
    elif p['migrate']:
        r = wt_pool.lane_migrate(lanes_only=p['lanes_only'], dry_run=p['dry_run'])
    else:
        raise RuntimeError('usage: envy.py lanes -Migrate [-LanesOnly] [-DryRun] | -Sync [-DryRun]')
    _say(r)


def _v_cleanup(p):   # owner / coordinator: orphans of envs no longer configured; -Quick: old releases + cleanup.quick
    _say(cleanup.env_cleanup(quick=p['quick'], dry_run=p['dry_run']))


def _v_teardown(p):   # owner: the cascade guard's triggers and journal schema removed (doctor installs them again)
    e = p['e']
    if not db_presets.test_db_marks(e):   # the guard journals for binlog marks; snapshot engines have none
        raise RuntimeError(f'[{e}] teardown: no cascade guard here (an engine with binlog marks, lib/db_presets.py)')
    g = db_presets.install_db_guard(e, remove=True) or {}
    _say(f"[{e}] cascade guard removed: {_s(g.get('removed'))} trigger(s), the journal schema dropped; envy.py doctor -Env {e} installs it again")


def _git(d, *a):
    return proc.git(d, *a, timeout=60)   # param-ok: hang bound


def _head_dirs(p):
    """The worktrees whose HEAD a call means: -Dir a,b (commas only: a path may hold a space), else for -Branch HEAD the caller's folder."""
    return kc.split_list(p['dir_'], ',') if p['dir_'] else [os.getcwd()] if str(p['branch']).upper() == 'HEAD' else []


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
    br, repo, heads = p['branch'], p['repo'], {}
    dirs = _head_dirs(p)
    if dirs and repo and not p['dir_']:
        raise RuntimeError(f'[{e}] -Branch HEAD deploys the repo of the current folder: leave out -Repo, or pass -Dir <your worktree>')
    if dirs:   # one worktree per repo (-Dir a,b), all on one branch or all detached
        dir_br, repo = {}, []
        for dd in dirs:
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
            sha = _git(dd, 'rev-parse', 'HEAD').out.strip()
            if heads.get(hit['name'], (sha,))[0] != sha:
                raise RuntimeError(f"[{e}] -Dir names two commits of {hit['name']}: pass one worktree per repo")
            repo.append(hit['name'])
            heads[hit['name']] = (sha, dd)
            why = wt_pool.slot_foreign(dd, state.AGENT)
            if why:
                print(f'envy.py: [{e}] deploy refused: {why}', file=sys.stderr)
                raise SystemExit(1)
            if _git(dd, 'status', '--porcelain', '--untracked-files=no').out.strip():
                kitlib.warn(f'{dd} has uncommitted changes: only committed work is deployed (crafty.py wt commit first)')
        one = list(dict.fromkeys(dir_br.values()))
        if len(one) > 1:
            raise RuntimeError(f"[{e}] -Dir worktrees are on different branches ({'; '.join(f'{k}: {v}' for k, v in dir_br.items())}): one deploy per branch; deploy one -Dir per call")
        if one[0] == 'HEAD' and state.AGENT == 'main':
            raise RuntimeError(f'[{e}] a detached deploy needs -Agent <id>: its layer is named after the agent')
        br = one[0] if one[0] != 'HEAD' else f'detached/{state.AGENT}'   # the layer's name: the agent's next detached deploy replaces it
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
        sha = heads.get(rn, ('',))[0] or code.resolve_ref(env_repos[rn]['cfg'].get('checkout'), br)
        if not sha:
            raise RuntimeError(f'[{e}] {br} not found in {rn}')
        shas[rn] = sha
        mig[rn] = code.has_migrations(env_repos[rn]['cfg'].get('checkout'), env_repos[rn]['target'], sha)
    rid = new_request(e, {'kind': 'deploy', 'branch': br, 'shas': shas, 'migrations': mig})
    _say(f"[{e}] deploy {br} ({', '.join(f'{k} @ {v[:9]}' for k, v in shas.items())}) queued as request {rid}")
    for rn in [k for k, v in mig.items() if v]:
        ref = f'-Dir "{heads[rn][1]}"' if rn in heads else f'-Branch {br}'
        _say(f"[{e}]   {rn} MIGRATIONS: they change the shared local DB"
             f"{'; the release mark keeps what their DDL destroys (envy.py migrations -Env ' + e + ' ' + ref + ' lists the tables)' if db.marks_on(e) else ''}")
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


# ---- service verb bodies: wait, use, release, up, down, promote, task, migrations, sql, logs, exec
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


def _keep_end(l, p, old):
    """The new lease l of a use / up: -Owner sets the end time, a plain repeat keeps a running one."""
    if not p['owner'] and (old or {}).get('owner') and (clock.minutes_since(old.get('until')) or 0) < 0:
        l.update(owner=True, until=old['until'])
    return l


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
    while True:   # write-ok: update_state skips an unchanged state; lease seen moves once a minute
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
                                   **_keep_end(leases.new_lease(ag, p['session'], mn if p['owner'] else 0), p, old)}   # no live holder: Prune frees it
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
        time.sleep(3)   # param-ok: local poll step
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
    o = {}
    state.update_state(e, lambda x: o.update(had=x['leases'].pop(ag, None)))
    if not o['had']:
        held = [n for n in config.env_names() if ag in state.read_state(n)['leases']]
        _say(f"[{e}] nothing released: {ag} has no lease here" + (f"; it still leases {', '.join(held)} (envy.py release -Env <env>)" if held else ' or on another env'))
        if held:
            raise SystemExit(1)
        return
    config.event(e, 'release-lease', {'agent': ag})
    _say(f'[{e}] lease of {ag} released')


def _v_up(p):   # -Owner: the owner's hold for -Minutes (localEnv.ownerHoldMinutes); else a hold that lives while its holder does
    e, ag = p['e'], state.AGENT
    if not p['services']:
        st = state.read_state(e)
        state.prune(st, e)
        need = '; '.join(f"{k} [{','.join(map(_s, v.get('services') or []))}]" for k, v in st['leases'].items())
        _say(f"[{e}] up needs -Services <svc,..>. Leases need: {need}{'nothing' if not st['leases'] else ''}")
        raise SystemExit(1)
    names, mn = config.closure(e, p['services']), p['minutes'] or int(params.num('localEnv.ownerHoldMinutes'))
    state.wake_deferred(e, until_done=True)

    def ch(x):
        state.prune(x, e)   # an ended hold gives nothing to the new one
        old = x['holds'].get(ag) or {}   # a second up adds its services
        x['holds'][ag] = {'services': list(dict.fromkeys([*(old.get('services') or []), *names])),
                          **_keep_end(leases.new_lease(ag, p['session'], mn if p['owner'] else 0), p, old)}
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
    for n in sv:
        config.svc(e, n)   # an unknown name is refused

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
    for n in p['services']:
        config.svc(e, n)
    order = [s for s in config.env_services(e) if s['name'] in p['services'] and config.managed(s)][::-1]
    def free(sv):
        for why in [w for w in (state.db_hold(e, s['name']) for s in sv) if w]:
            raise RuntimeError(why)
    free(order)   # a refusal comes before the first stop
    for s in order:
        free([s])   # a train may have started since
        if procs.running(e, s):
            procs.stop_svc(e, s, 'restarted')
        art = (state.read_state(e)['services'].get(s['name']) or {}).get('artifact')
        _say(f"[{e}] {s['name']} restarting{' from ' + _s(art) if art else ''}")

    def ch(x):
        for s in order:
            state.clear_start_backoff(x['services'].get(s['name']), 'restart asked')
    state.update_state(e, ch)
    config.event(e, 'restart', {'agent': state.AGENT, 'services': [s['name'] for s in order]})
    try:   # the practice ledger: a restart from a person's own shell is practice (plan P2)
        from bossy.lib.practice_capture import record_action
        record_action('env.restart', [f"{e}:{s['name']}" for s in order])
    except ImportError:
        pass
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
    for n in p['services']:
        config.svc(e, n)
    names = list(dict.fromkeys(p['services'] + config.dependents(e, p['services']))) if p['services'] else all_managed(e)
    for why in [w for w in (state.db_hold(e, n) for n in names) if w]:   # the rest still stops (-All, a pause)
        _say(why)
    names = [n for n in names if not state.db_hold(e, n)]
    o = {'lost': []}

    def ch(x):
        for kind in ('holds', 'leases'):
            for a, l in list(x[kind].items()):
                left = [s for s in (l.get('services') or []) if s not in names]
                if l.get('tenant') or len(left) == len(l.get('services') or []):   # a tenant import or drop ends its own claim; a task leases no service
                    continue
                l['services'] = left
                o['lost'].append(a)
                if not left:
                    x[kind].pop(a)
        x['suppress'] = {'services': names, 'until': paths.kit_stamp('stored', _now_add(params.num('localEnv.downQuietMinutes')))}
    state.update_state(e, ch)
    if o['lost']:
        lost = list(dict.fromkeys(o['lost']))
        _say(f"[{e}] taken out of the leases and holds of {', '.join(lost)}: {', '.join(names)}")
        told = [a for a in lost if a.split('/')[0] != state.AGENT]
        if told:
            state.send_lease_notice(e, told, f"{state.AGENT} stopped {', '.join(names)}: your lease no longer holds them (use them again when you need them)")
    for s in [s for s in config.env_services(e) if s['name'] in names][::-1]:   # dependents first
        if config.managed(s) and procs.running(e, s):
            why = state.db_hold(e, s['name'])   # a train may have started while the dependents stopped
            if why:
                _say(why)
                continue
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


def _task_key(agent, pid=0):
    """one lease per task run: the first run to end leaves the second's in place"""
    return f'{agent}/task/{pid or os.getpid()}'


def _v_task(p):
    e, ag, tk = p['e'], state.AGENT, p['task']
    tasks = config.get_env_cfg(e).get('tasks') or {}
    t = tasks.get(tk) if isinstance(tasks, dict) else None
    if not t:
        raise RuntimeError(f"env {e} has no task '{tk}' ({', '.join(tasks) if isinstance(tasks, dict) else ''})")
    rn, key = config.repo_of(e, t), _task_key(ag)
    state.wake_deferred(e, until_done=True)
    until, o = _now_add(WAIT), {}
    while True:   # write-ok: update_state skips an unchanged state; lease seen moves once a minute
        def ch(x):
            state.prune(x, e)
            for k in [k for k, l in x['leases'].items() if k.startswith(f'{ag}/task/') and not proc.pid_alive(l.get('pid'), l.get('pidStart'))]:
                x['leases'].pop(k)   # a killed task run's own lease: no later run takes its key
            if rn not in ((x.get('train') or {}).get('blockRepos') or []):
                x['leases'][key] = {'services': [], 'repos': [rn], 'release': config._int(x['release'].get('n')), 'note': f'task {tk}',
                                    **leases.new_lease(ag, p['session'], pid=os.getpid())}
                o['ok'] = True
        state.update_state(e, ch)
        if o.get('ok'):
            break
        if _past(until):
            _say(f'[{e}] a train is changing {rn} : run the task again later')
            raise SystemExit(3)
        time.sleep(3)   # param-ok: local poll step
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
                with open(bat, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(f'@echo off\r\n@chcp 65001 >nul\r\n{cmd}\r\n')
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
    head, dirs = '', _head_dirs(p)
    if dirs and (not br or br.upper() == 'HEAD'):
        br, head = (_git(osp.abspath(dirs[0]), 'rev-parse', *a, 'HEAD').out.strip() for a in (['--abbrev-ref'], []))
        if not head:
            raise RuntimeError(f'[{e}] {dirs[0]} is not a git worktree: run it inside one, or pass -Dir <your worktree>')
        if br == 'HEAD' and len(dirs) > 1:
            raise RuntimeError(f'[{e}] detached worktrees: pass one -Dir per call')
    held = not br
    if not br:
        for rn in st['release']['repos']:
            for l in [l for l in state.layers(st, rn) if l.get('migrations')]:
                _say(f"[{e}] {rn} {_s(l.get('branch'))} ({_s(l.get('agent'))}) since release {_s(l.get('since'))}: MIGRATIONS")
        return
    for r in env_repos.values():
        d = r['cfg'].get('checkout')
        sha = _git(d, 'rev-parse', '-q', '--verify', f'{head}^{{commit}}').out.strip() if br == 'HEAD' else code.resolve_ref(d, br)
        held = held or bool(sha)
        if not sha or not code.has_migrations(r['cfg'].get('checkout'), r['target'], sha):
            continue
        tm = code.get_mig_touched(e, r['name'], f"origin/{r['target']}", sha) or {}
        items = list(tm.get('items') or [])
        _say(f"== {r['name']} {br}: {len(items)} table(s) touched (via {_s(tm.get('via'))}){' - none found: a restore past its DDL is refused' if tm.get('unknown') else ''}")
        for i in items:
            cols = list(i.get('columns') or [])
            _say(f"   {_s(i.get('kind')):<7} {_s(i.get('table'))}{' (' + ', '.join(map(_s, cols)) + ')' if cols else ''}")
    if not held:   # silence reads as: no migrations
        raise RuntimeError(f"[{e}] {f'commit {head[:9]}' if br == 'HEAD' else f'branch {br}'} not found in any repo of this env ({', '.join(env_repos)})")


def _v_sql(p):   # read-only via db.query (engine preset or env hook); -Query schemaSizes: the engine's query; -Fix: one guarded write (ENV-FIX)
    e, q = p['e'], p['query']
    down = db.db_port_down(e)
    if down:
        _say(down)
        raise SystemExit(1)
    if p['fix']:
        _say(db_presets.db_sql_fix(e, q, state.AGENT))
        return
    eng = db_presets.get_db_engine(e) or {}
    if q == 'schemaSizes' and callable(eng.get('sizes')):
        _say(eng['sizes']({'e': e}))
        return
    if q == 'schemaSizes':
        q = eng.get('schemaSizes')
        if not q:
            raise RuntimeError(f'engine {db_presets.get_db_engine_name(e)}: no schemaSizes query (lib/db_engines.py)')
    if not db.read_only_sql(q):
        raise RuntimeError('sql needs -Query with ONE read-only statement (select / show / explain / with ...)')
    err = db.run_hook(e, 'query', {'sql': q})
    _say(list(getattr(db, 'HOOK_OUT', None) or []))
    if err:
        raise RuntimeError(err)


def _v_dbtemp(p):   # '<id> <temp GB> <seconds> <query>' a connection (storage.db.use); -Kill <id> ends one (storage.db.kill)
    e = p['e']
    if not db_presets.test_db_temp_use(e):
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
    ev = [x for x in log.read_log(['env'], datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)) if x.get('env') == e]   # param-ok: events lookback, -Tail cuts it
    ev = ev[-p['tail']:] if p['tail'] > 0 else []
    if not ev:
        _say('no events yet')
    for x in ev:
        _say(json_text({k: v for k, v in x.items() if k != 'stream'}, compress=True))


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
        with open(bat, 'w', encoding='utf-8', newline='') as fh:
            fh.write(f'@echo off\r\n@chcp 65001 >nul\r\n({cmd}\r\n) 2>&1\r\n')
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


DRY_RUN_OK = ('restore', 'lanes', 'cleanup', 'envs', 'status', 'doctor', 'wait', 'migrations', 'logs', 'events')   # they preview, or change nothing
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
