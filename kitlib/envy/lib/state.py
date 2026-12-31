"""envy state: per-env JSON state under file lock, process ownership, layer drops, leases, and idle services.
Module globals hold runtime state (ENV_LEASE_WHY, PREEMPTED, LEASE_WAIT0).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L22-24 base · L27-147 state · L150-295 layer drops · L298-529 leases"""
import contextlib, datetime, json, os, re, shutil, time, uuid
import os.path as osp

from _kit import clock, jsonio, leases, locks, log, params, paths, proc, status
from envy.lib import config, kitlib

ENV_LEASE_WHY = {}   # Prune's reason per 'leases|<key>' / 'holds|<key>' (leases.jsonl)
PREEMPTED = []
LEASE_WAIT0 = None
DONE_WORD = 'deploy'
_STATE_LOCKED = False
_ESTAB = None


AGENT = 'main'   # the verb's -Agent ($Agent of envy.py): verbs set state.AGENT before any work


# ---- base: shared helpers of this module
def agent():
    return AGENT


# ---- state: state
def state_file(e):
    return osp.join(paths.kit_path('localenv', create=True), f'{e}.json')


def read_kept(f):
    """JSON file f that its reader writes back: None when missing or no JSON (a copy stays as <f>.broken); a file that cannot be
    read raises after 2 s: empty in its place, the next write would lose it."""
    def text():
        with open(f, encoding='utf-8-sig', errors='replace') as fh:
            return fh.read()
    try:
        t = jsonio._unheld(text)
    except FileNotFoundError:
        return None
    try:
        return json.loads(t)
    except ValueError as ex:
        shutil.copyfile(f, f + '.broken')
        kitlib.warn(f'localenv: {f} is no JSON, starting afresh (copy: {f}.broken): {ex}')
        return None


def read_state(e):
    """Read env e's JSON state ensuring required sections (broken JSON: a fresh state, see read_kept; a file that cannot be read raises)."""
    f, st = state_file(e), None
    if osp.exists(f):
        with contextlib.nullcontext() if _STATE_LOCKED else locks.locked(f):
            st = read_kept(f)
    if not isinstance(st, dict):
        st = {}
    st.pop('sandboxes', None)   # retired
    for k in ('services', 'leases', 'holds', 'notices'):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    for k in ('requests', 'releases'):
        v = st.get(k)
        st[k] = [x for x in (v if isinstance(v, list) else [v]) if x]
    if not isinstance(st.get('release'), dict):
        st['release'] = {'n': 0, 'repos': {}}
    if not isinstance(st['release'].get('repos'), dict):
        st['release']['repos'] = {}
    if isinstance(st.get('layers'), dict) and not st['release']['repos']:
        for rn, ls in st['layers'].items():
            st['release']['repos'][rn] = {'layers': [x for x in (ls or []) if x]}
        st.pop('layers')
    return st


def update_state(e, change):
    """Update env state under lock cleanly (no write if unchanged) and emit acquire/release entries to leases.jsonl."""
    global _STATE_LOCKED, ENV_LEASE_WHY
    f = state_file(e)
    with locks.locked(f):
        _STATE_LOCKED = True
        try:
            st = read_state(e)
        finally:
            _STATE_LOCKED = False
        was = json.dumps(st, sort_keys=True, default=str)
        ENV_LEASE_WHY = {}
        had = {f'{k}|{n}': st[k][n] for k in ('leases', 'holds') for n in list(st[k])}
        had = json.loads(json.dumps(had, default=str))
        change(st)
        if json.dumps(st, sort_keys=True, default=str) == was and osp.exists(f):
            return   # nothing changed: no write (the loop calls this every tick)
        text = json.dumps(st, indent=2, ensure_ascii=False, default=str)
        jsonio.write_atomic(f, text)   # retries a reader holding the file (Windows) itself
        try:   # leases.jsonl: each lease / hold that came or went; never fails a write
            for k in ('leases', 'holds'):
                for n in [n for n in st[k] if f'{k}|{n}' not in had]:
                    l = dict(st[k][n] or {})
                    if not l.get('agent'):
                        l['agent'] = n
                    leases.write_lease_log('acquire', 'env', e, l)
                for hk in [h for h in had if h.startswith(k + '|') and h[len(k) + 1:] not in st[k]]:
                    l = dict(had[hk] or {})
                    if not l.get('agent'):
                        l['agent'] = hk[len(k) + 1:]
                    leases.write_lease_log('release', 'env', e, l, ENV_LEASE_WHY.get(hk, ''))
        except Exception:
            pass


def alive(p):
    return bool(p) and proc.pid_alive(p)


def p_start(p):
    return proc.pid_start(p) or None


def cmd_line(p):
    """CmdLine: a process's command line ('' when gone)."""
    try:
        import psutil
        return ' '.join(psutil.Process(int(p)).cmdline())
    except Exception:
        return ''


def owned(x, tag=''):
    """Owned: a recorded process {pid, pstart} still ours (a reused pid is not); an old record without pstart: its command line holds tag."""
    if not (x and x.get('pid') and alive(x['pid'])):
        return False
    if x.get('pstart'):
        return proc.pid_alive(x['pid'], x['pstart'])
    return not tag or tag in cmd_line(int(x['pid']))


def mine(p):
    return {'pid': p, 'pstart': str(proc.pid_start(p))}


def env_process(p, e):
    c = cmd_line(p)
    return bool(c) and (paths.kit_path('localenv') in c or f'localenv-{e}-' in c or f'lane-{kitlib.lane_slug(e)}-' in c or f'_exec -Env {e} ' in c)


def layers(st, rn):
    return [x for x in (((st.get('release') or {}).get('repos') or {}).get(rn) or {}).get('layers') or [] if x]


# ---- layer drops: layer drops
def test_parked(a):
    """Return True if env is paused/handed off on the board or covered by a stop."""
    from _kit import leases, stops
    rows = sorted([b for b in status.read_json_files(paths.kit_path('board')) if b.get('agent') == a], key=lambda b: str(b.get('beat') or ''))
    if not rows:
        return False
    b = rows[-1]
    if b.get('paused') or b.get('handoffBrief'):
        return True
    return any(leases.pause_covers(p, b.get('run'), a) for p in stops.open_holds())


def prune_requests_pending(x):
    return [q.get('branch') for q in x['requests'] if q.get('kind') == 'drop' and q.get('status') != 'done']


def add_layer_drops(e, drops):
    """Add-LayerDrops: one drop request per branch; nobody leases or holds the env: deferred to the next lease."""
    from envy.lib import verbs
    out = []

    def ch(x):
        prune(x, e)
        pending = prune_requests_pending(x)
        due = not x['leases'] and not x['holds']
        for dp in drops or []:
            if dp.get('branch') in pending:
                continue
            pending.append(dp.get('branch'))
            rid = uuid.uuid4().hex[:8]
            x['requests'].append({'id': rid, 'kind': 'drop', 'branch': dp.get('branch'), 'agent': dp.get('agent'), 'by': agent(), 'why': dp.get('why'),
                                  'at': config.now(), 'status': 'deferred' if due else 'queued'})
            out.append(f"[{e}] drop {dp.get('branch')} {'due on the next lease' if due else f'queued as {rid}'}: {dp.get('why')}")
    update_state(e, ch)
    if out and [q for q in read_state(e)['requests'] if q.get('status') == 'queued']:
        verbs.ensure_loop(e)
    return out


def write_layer_log(e, rn, was, kept, reqs, drop_why):
    """Log acquire/release events in leases.jsonl for added or dropped branch layers."""
    kept_b = [l.get('branch') for l in kept or []]
    was_b = [l.get('branch') for l in was or []]
    for l in [l for l in kept or [] if l.get('branch') not in was_b]:
        leases.write_lease_log('acquire', 'env-layer', f'{e}/{rn}', {'agent': l.get('agent'), 'since': l.get('at')}, f"layer: {l.get('branch')}")
    for l in [l for l in was or [] if l.get('branch') not in kept_b]:
        q = next((q for q in reqs or [] if q.get('kind') == 'drop' and q.get('branch') == l.get('branch')), None)
        sw = str((drop_why or {}).get(f"{rn}|{l.get('branch')}") or '')
        b = l.get('branch')
        why = (q.get('why') if q and q.get('why') else f'merged: {b} {sw}' if sw.startswith('merged') else f'orphan: {b} {sw}' if sw == 'branch and commit gone'
               else f"{'conflict' if sw.startswith('conflicts') else 'left'}: {b} {sw}" if sw else f"drop: {b} by {q.get('agent')}" if q else f'left: {b}')
        leases.write_lease_log('release', 'env-layer', f'{e}/{rn}', {'agent': l.get('agent'), 'since': l.get('at')}, why)


def get_layer_drops(e):
    """Return the env's last 3 layer drops from leases.jsonl ('layer <reason> (<agent>, HH:mm)')."""
    lf = log.log_file('leases')
    if not osp.exists(lf):
        return []
    rows = []
    with open(lf, encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            if '"env-layer"' not in ln:
                continue
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            if o.get('event') != 'acquire' and str(o.get('name') or '').startswith(f'{e}/'):
                rows.append(o)
    out = []
    for o in rows[-3:]:
        t = clock.parse(o.get('at'))
        hm = t.astimezone().strftime('%H:%M') if t else ''
        out.append(f"layer {o.get('reason', '')} ({o.get('agent', '')}, {hm})")
    return out


def wake_deferred(e, until_done=False):
    """Promote deferred requests in env e back to queued and trigger the daemon loop."""
    from envy.lib import verbs
    ids = []

    def ch(x):
        for q in [q for q in x['requests'] if q.get('status') == 'deferred']:
            q['status'] = 'queued'
            ids.append(q.get('id'))
    update_state(e, ch)
    if not ids:
        return
    verbs.ensure_loop(e)
    if until_done:
        for i in ids:
            verbs.wait_request(e, i)


def get_stale_layers(e, dry_run=False):
    """Find active branch layers that are merged into target, deleted on origin, or expired without a live holder (paused/handed-off kept)."""
    from envy.lib import code
    st, env_repos, why = read_state(e), config.env_repos(e), {}
    pending = prune_requests_pending(st)
    for rn in list(st['release']['repos']):
        r = env_repos.get(rn)
        ls = [l for l in layers(st, rn) if l.get('branch') not in pending]
        if not r or not ls:
            continue
        d = r['wt'] if osp.exists(osp.join(r['wt'], '.git')) else r['cfg'].get('checkout')
        fetched = proc.git(d, 'fetch', '-q', 'origin', r['target']).code == 0
        hr = proc.git(d, 'ls-remote', '--heads', 'origin', *[l.get('branch') for l in ls], timeout=60)   # param-ok: hang bound
        listed, heads = hr.code == 0, hr.out.splitlines()
        for l in ls:
            b = l.get('branch')
            mw = code.get_merged_why(d, b, l.get('sha'), r['target'], f"origin/{r['target']}") if fetched and l.get('sha') else None
            if mw:
                why[f'{rn}|{b}'] = f'merged: {b} {mw}'
            elif listed and not str(b).startswith('detached/') and not [h for h in heads if re.search(rf'\srefs/heads/{re.escape(b)}$', h)] and \
                    proc.git(d, 'rev-parse', '-q', '--verify', f'refs/heads/{b}', timeout=30).code != 0:   # param-ok: hang bound
                why[f'{rn}|{b}'] = f'orphan: {b} is gone from origin'

    def judge(x):
        for rn in list(x['release']['repos']):
            for l in layers(x, rn):
                k = f"{rn}|{l.get('branch')}"
                if why.get(k) or l.get('branch') in pending or not l.get('agent') or test_parked(l['agent']):
                    continue
                if dry_run:
                    h = dict(l['holder']) if l.get('holder') else {'agent': l['agent']}
                    gm = float(h.get('graceMin') or params.param('idle.graceMinutes', 10))
                    if not leases.live(h) and h.get('seen') and (clock.minutes_since(h['seen']) or 0) >= gm:
                        why[k] = f"orphan: {l['branch']} has no live holder ({l['agent']}) for {gm:g} min"
                    continue
                if not l.get('holder'):
                    l['holder'] = {'agent': l['agent']}
                if not leases.update_lease(l['holder']):
                    why[k] = f"orphan: {l['branch']} has no live holder ({l['agent']}) for {l['holder'].get('graceMin')} min"
    if dry_run:
        judge(st)
    else:
        update_state(e, judge)
    st = read_state(e)
    groups = {}
    for rn in list(st['release']['repos']):
        for l in layers(st, rn):
            groups.setdefault(l.get('branch'), []).append({'branch': l.get('branch'), 'agent': l.get('agent'), 'why': why.get(f"{rn}|{l.get('branch')}")})
    return [{'branch': b, 'agent': g[0]['agent'], 'why': g[0]['why']} for b, g in groups.items() if not [x for x in g if not x['why']]]


# ---- leases: leases
def prune(st, e=''):
    """Prune: leases / holds past their holder, unused leases, old notices and requests, a dead or stalled train."""
    for a in list(st['leases']):
        l = st['leases'][a]
        if not leases.update_lease(l):
            st['leases'].pop(a)
            ENV_LEASE_WHY[f'leases|{a}'] = f"reclaim: no live holder for {l.get('graceMin')} min" if l.get('graceMin') else 'owner lease ended'
            continue
        if not l.get('owner') and l.get('lastUse') and (clock.minutes_since(l['lastUse']) or 0) >= config.LEASE_IDLE_MIN:
            if leases.agent_busy(str(l.get('agent') or a.split('/')[0])):
                l['lastUse'] = config.now()
                continue
            st['leases'].pop(a)
            ENV_LEASE_WHY[f'leases|{a}'] = f'unused for {config.LEASE_IDLE_MIN:g} min'
            set_notice(st, l.get('agent') or a, f"lease on {','.join(l.get('services') or [])} released: unused for {config.LEASE_IDLE_MIN:g} min (use again to re-lease)")
    for a in list(st['holds']):
        h = st['holds'][a]
        if h.get('tenant') and not proc.pid_alive(h.get('pid'), h.get('pidStart')):   # a tenant import / drop: its process, never its session
            ENV_LEASE_WHY[f'holds|{a}'] = 'its process ended'
            st['holds'].pop(a)
            continue
        if not leases.update_lease(h):
            ENV_LEASE_WHY[f'holds|{a}'] = f"reclaim: no live holder for {h.get('graceMin')} min" if h.get('graceMin') else 'owner hold ended'
            st['holds'].pop(a)
    for v in [v for v in (st.get('services') or {}).values() if v and v.get('status') == 'starting']:   # its worker writes up / failed within seconds
        if not owned(v) and (clock.minutes_since(v.get('startedAt')) or 0) >= 1:
            v.update(status='down', why='its start died without a result')
    if not isinstance(st.get('notices'), dict):
        st['notices'] = {}
    for a in list(st['notices']):
        if (clock.minutes_since(st['notices'][a].get('at')) or 0) >= 120:
            st['notices'].pop(a)
    st['requests'] = [r for r in st['requests'] if r.get('status') != 'done' or (clock.minutes_since(r.get('at')) or 0) < 1440][-60:]
    t = st.get('train')
    stall = train_stall(st, e) if t else None
    if t and (stall or (not owned(t, f"-Train {t.get('id')}") and (t.get('pid') or (clock.minutes_since(t.get('at')) or 0) * 60 > 60))):
        if stall and owned(t, f"-Train {t.get('id')}"):
            proc.kill_tree(int(t['pid']))
        why, failed = stall or 'worker gone (or its pid reused)', []
        for r in st['requests']:
            if r.get('status') == 'in-train' and r.get('id') in (t.get('requests') or []):   # worker died or hung: the train runs again; a crash loop ends too
                r['stalls'] = int(r.get('stalls') or 0) + 1
                if r['stalls'] >= (2 if stall else 3):
                    r['status'] = 'done'
                    r['result'] = {'outcome': 'failed', 'message': f"train stalled or died {r['stalls']} times: {why}"}
                    failed.append(r.get('id'))
                else:
                    r['status'] = 'queued'
        st['trainDead'] = {'id': t.get('id'), 'phase': t.get('phase'), 'why': why, 'at': config.now(), 'requests': list(t.get('requests') or []), 'failed': failed}
        m = re.match(r'^restore to (\S+): \d+ structure', str(t.get('phase') or ''))
        if m and not (str(t['phase']).endswith('roll back of the release') and st.get('halfRestored')):   # a roll back repairs no older one
            st['halfRestored'] = {'mark': m.group(1), 'at': config.now(), 'why': f"train {t.get('id')} died in '{t.get('phase')}': {why}"}
        config.event(e, 'train-dead', {'id': t.get('id'), 'pid': t.get('pid'), 'phase': t.get('phase'), 'why': why, 'failed': failed})
        st['train'] = None


def train_quiet_min(t, e):
    """Minutes since the last phase change or write across env e's train/build/migration logs."""
    d = paths.kit_path('localenv-logs', create=True)
    rx = re.compile(rf'^{re.escape(e)}-(train(-\w+)?|.+-build|migrations|smoke)\.log$')
    ts = [osp.getmtime(osp.join(d, n)) for n in os.listdir(d) if rx.match(n)]
    ts += [x for x in (clock.epoch(t.get(k)) for k in ('phaseAt', 'at')) if x]
    return int((time.time() - max(ts)) / 60) if ts else 0


def train_stall(st, e):
    """Return stall diagnostic string if a running train exceeded localEnv.trainStallMinutes without progress."""
    t = st.get('train') or {}
    beat = (st.get('loop') or {}).get('beat')
    if str(t.get('phase') or '').startswith('waiting for leases') or not beat or (clock.minutes_since(beat) or 0) >= 3:
        return None
    q = train_quiet_min(t, e)
    if q >= config.TRAIN_STALL_MIN:
        return f"phase '{t.get('phase')}' quiet {q} min (localEnv.trainStallMinutes {config.TRAIN_STALL_MIN:g})"
    return None


def set_notice(st, a, text):
    if not isinstance(st.get('notices'), dict):
        st['notices'] = {}
    st['notices'][a] = {'at': config.now(), 'text': text}


def touch_lease(e, a):
    """Refresh lastUse timestamp on agent a's lease (throttled to at most once every 30 s)."""
    l = read_state(e)['leases'].get(a)
    if not l or l.get('owner') or (l.get('lastUse') and (clock.minutes_since(l['lastUse']) or 0) * 60 < 30):
        return

    def ch(x):
        if x['leases'].get(a):
            x['leases'][a]['lastUse'] = config.now()
    update_state(e, ch)


def send_lease_notice(e, keys, text):
    """Record lease notice in env state and notify owning agents on the board."""
    who = {}

    def ch(x):
        for k in keys:
            a = str((x['leases'].get(k) or {}).get('agent') or k.split('/')[0])
            who[a] = True
            set_notice(x, a, text)
    update_state(e, ch)
    for a in who:
        proc.kit_cmd('bossy', 'board', 'msg', '-Agent', f'localenv-{e}', '-To', a, '-Kind', 'hold', '-Text', f'[{e}] {text}', timeout=30)   # param-ok: hang bound
    config.event(e, 'lease-notice', {'agents': list(who), 'text': text})


def wait_leases(e, services, repos, skip_agents, say=print):
    """Wait up to leaseMinutes (or maxLeaseMinutes for running checks) for lease holders, then notify and proceed."""
    global LEASE_WAIT0, PREEMPTED
    from envy.lib import shared_builds
    said, held, w0 = None, [], None
    lw, lx, ln = shared_builds.get_lease_wait_min(e)

    def log_wait():
        if held:
            config.event(e, 'lease-wait', {'services': list(services or []), 'holders': held, 'min': round((time.time() - w0) / 60, 1)})
    while True:   # write-ok: update_state skips an unchanged state
        who = []

        def ch(x):
            global LEASE_WAIT0
            prune(x, e)
            queued = [q.get('agent') for q in x['requests'] if q.get('kind') == 'deploy' and q.get('status') == 'queued']
            for k, l in x['leases'].items():
                if k in (skip_agents or []) or k in PREEMPTED or k in queued:
                    continue
                if [s for s in (l.get('services') or []) if s in (services or [])] or [r for r in (l.get('repos') or []) if r in (repos or [])]:
                    who.append(k)
            if who and not LEASE_WAIT0:
                LEASE_WAIT0 = time.time()
            if x.get('train'):
                x['train']['waitingFor'] = list(who)
                x['train']['waitSince'] = paths.kit_stamp('stored', datetime.datetime.fromtimestamp(LEASE_WAIT0, datetime.timezone.utc)) if LEASE_WAIT0 else None
        update_state(e, ch)
        if not who:
            log_wait()
            return
        held = list(dict.fromkeys(held + who))
        w0 = w0 or time.time()
        waited = (time.time() - LEASE_WAIT0) / 60
        on = ', '.join(x for x in list(services or []) + list(repos or []) if x)
        busy = lw <= waited < lx and any(shared_builds.test_lease_busy(e, a) for a in who)
        if waited >= lw and not busy:
            if shared_builds.test_late_requests(e):
                log_wait()
                return
            send_lease_notice(e, who, f"deploy of {on} starting (a train waited {int(waited)} min, leaseMinutes {lw}{ln}): pause your checks there; resume after 'deploy done'")
            PREEMPTED = list(dict.fromkeys(PREEMPTED + who))
            say(f"[{e}] told {', '.join(who)} after {int(waited)} min: deploying while their leases stay")
            log_wait()
            return
        msg = f"waiting for lease(s) of {', '.join(who)} on {on} (at most {f'{lx} min: a check runs' if busy else f'{lw} min'})"
        if msg != said:
            say(f'[{e}] {msg}')
            said = msg
        if waited > lx + 60:   # past maxLeaseMinutes the busy clause is off: never reached, a guard only
            log_wait()
            return
        time.sleep(5)   # param-ok: local poll step


def leased(why):
    return any(re.match(r'^(lease|hold):', str(w)) for w in (why or []))


def clear_start_backoff(v, why):
    if v and v.get('status') == 'failed':
        v['status'], v['restarts'], v['why'] = 'down', [], f"{why}: backoff cleared (was: {v.get('why')})"


def idle_why(m, pressure):
    return f'idle, stopped under memory pressure ({pressure})' if pressure else f'idle: no holder for {m:g} min (starts on the next lease)'


def get_idle_block(st, e):
    from envy.lib import db
    t = st.get('train')
    if not t or str(t.get('phase') or '').startswith('waiting for leases'):
        return []
    extra = [(db.db_svc(e) or {}).get('name')] if e else []
    return list(dict.fromkeys(x for x in list(t.get('blockServices') or []) + extra if x))


def db_hold(e, name):
    """Why service name stays up: it is the DB of an env with a tenant import or drop, or a train past its lease wait (a stop mid-way leaves half a DB); '' = may stop."""
    from envy.lib import db
    if name != (db.db_svc(e) or {}).get('name'):
        return ''
    st = read_state(e)
    prune(st, e)   # a dead train holds nothing
    for a in [a for a in st['holds'] if st['holds'][a].get('tenant')]:
        return f'[{e}] {name} stays up: {a} holds it; again once envy.py status -Env {e} no longer shows it'
    t = st.get('train') or {}
    return (f"[{e}] {name} stays up: train {t.get('id')} ({t.get('phase')}) holds it; again once envy.py status -Env {e} shows no TRAIN"
            if name in get_idle_block(st, e) else '')


def get_idle_services(e, st, need, block, pressure):
    """Return unneeded running services past their idle grace period (or any under RAM pressure), largest first."""
    from envy.lib import procs
    out = []
    for s in config.env_services(e):
        n = s.get('name')
        x = st['services'].get(n) or {}
        if not config.managed(s) or x.get('status') != 'up' or (need or {}).get(n) or n in (block or []):
            continue
        since = x.get('lastNeed') or x.get('upAt') or config.now()
        dep = [d for d in config.dependents(e, [n]) if (st['services'].get(d) or {}).get('status') in ('up', 'starting') or
               ((st['services'].get(d) or {}).get('status') == 'waiting' and proc.pid_alive((st['services'][d]).get('waitPid'), (st['services'][d]).get('waitStart'))) or d in (block or [])]
        if not dep and (pressure or (config.IDLE_ON and (clock.minutes_since(since) or 0) >= procs.grace_min(e, s))):
            out.append(s)
    return sorted(out, key=lambda s: -float((st['services'].get(s['name']) or {}).get('gb') or 0))


def client_pids(port, exclude=(), any_=False):
    """ClientPids: established clients of a port (one snapshot per 2 s); any_: headless browsers too."""
    global _ESTAB
    import psutil
    if not _ESTAB or time.time() - _ESTAB[0] > 2:
        try:
            _ESTAB = (time.time(), [c for c in psutil.net_connections('tcp') if c.pid and c.raddr and c.status == psutil.CONN_ESTABLISHED])
        except (psutil.Error, OSError):
            _ESTAB = (time.time(), [])
    pids = list(dict.fromkeys(c.pid for c in _ESTAB[1] if c.raddr.port == port and c.pid not in (exclude or [])))
    if not pids or any_:
        return pids
    return [p for p in pids if '--headless' not in cmd_line(p)]
