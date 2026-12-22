"""pokey evidence: the video flow passthrough to kitlib/pokey/video.py plus the local STT server lease (port of crafty/lib/video.py).
Usage: pokey evidence <verb> [args] -> python video.py <verb> [args] · evidence stt <key> [-WaitMinutes 30] [-Agent a] [-Refresh] (JSON)
Exit codes: 0 ok · 1 problem (video.py's) · 2 usage.
Sections: L18-163 lease · L166-199 stt · L202-222 verb
"""
import contextlib, json, math, os, os.path as osp, subprocess, sys, time

from _kit import clock, leases, net, params, paths
from _kit.config import conf, setting
from _kit.fmt import num_text as _n
from _kit.jsonio import dumps, read_json, write_atomic
from _kit.locks import locked
from _kit.proc import kit_cmd, pid_alive, pid_start, python_exe, run_exe

_DROPPED = []   # $script:KitAiDropped: leases of ended jobs, logged by update_local_ai


# ---- lease: local-stt, one job at a time per server, bound to the job's process
def local_ai_file(name):
    """Return path to local-AI lease state file (<media>/_leases/<name>.json)."""
    try:
        root = paths.kit_path('media', create=True)
    except KeyError:   # an older core without _paths.media
        root = osp.join(paths.kit_path('cache', create=True), 'media')
    d = osp.join(root, '_leases')
    os.makedirs(d, exist_ok=True)
    return osp.join(d, f'{name}.json')


def _alive(x):
    return bool(x) and bool(x.get('pid')) and pid_alive(int(x['pid']), x.get('pidStart'))


def local_ai_state(name):
    """Read local-AI leases and waiting queue for name with dead holder PIDs pruned."""
    global _DROPPED
    s = read_json(local_ai_file(name))
    if not isinstance(s, dict):
        s = {}
    _DROPPED = [x for x in (s.get('leases') or []) if x and not _alive(x)]
    s['leases'] = [x for x in (s.get('leases') or []) if _alive(x)]
    s['waiting'] = [x for x in (s.get('waiting') or []) if _alive(x)]
    return s


def update_local_ai(name, change):
    """Run change(state) under lock on local-AI state, logging any released dead-holder leases."""
    global _DROPPED
    f = local_ai_file(name)
    with locked(f):
        st = local_ai_state(name)
        r = change(st)
        write_atomic(f, dumps(st))
    for d in _DROPPED:
        leases.write_lease_log('release', 'local-ai', name, d, 'holder process ended')
    _DROPPED = []
    return r


def use_local_ai(name, agent=None, session='', wait_minutes=30.0, max_=0):
    """Acquire a local-AI slot (local-stt or local-model), waiting bounded minutes, else return False."""
    agent = agent or os.environ.get('CLAUDE_AGENT') or 'main'
    mx = max_ if max_ > 0 else max(1, int(setting('media.stt.maxConcurrent', 1) or 0))
    pid = os.getpid()
    me = {'agent': agent, 'session': session, 'pid': pid, 'pidStart': pid_start(pid), 'at': paths.kit_stamp()}
    end, said, dem = time.time() + 60 * wait_minutes, False, {'n': 0}
    while True:
        def take(st):
            st['waiting'] = [x for x in st['waiting'] if x.get('pid') != pid]
            dem['n'] = max(dem['n'], len(st['leases']) + len(st['waiting']) + 1)   # seats wanted at once, this caller included
            if len(st['leases']) < mx:
                st['leases'].append(me)
                return True
            st['waiting'].append(me)
            return False
        if update_local_ai(name, take):
            leases.write_lease_log('acquire', 'local-ai', name, me)
            if name == 'local-model':
                params.add_obs('models.local.maxConcurrent', dem['n'])
            return True
        if not said:
            h = (local_ai_state(name)['leases'] or [{}])[0]
            at = clock.parse(h.get('at'), naive=True)
            print(f"waiting for local AI: {name} busy ({h.get('agent') or ''} since {at.strftime('%H:%M') if at else ''})")
            said = True
        if time.time() >= end:
            update_local_ai(name, lambda st: st.__setitem__('waiting', [x for x in st['waiting'] if x.get('pid') != pid]))
            return False
        net.poll_wait(5)


def remove_local_ai(name):
    """Release the current process's local-AI lease and waiting entry for name."""
    pid = os.getpid()

    def drop(st):
        g = [x for x in st['leases'] if x.get('pid') == pid]
        st['leases'] = [x for x in st['leases'] if x.get('pid') != pid]
        st['waiting'] = [x for x in st['waiting'] if x.get('pid') != pid]
        return g
    for g in update_local_ai(name, drop):
        leases.write_lease_log('release', 'local-ai', name, g)


def supervise_guard_local_ai(auto_fix=False):
    """Report local-STT / local-model lease utilization and WATCH flags for long-waiting STT callers and runOn steps falling back."""
    out = []
    for n in ('local-stt', 'local-model'):
        seats = None
        if n == 'local-model':   # None: mode cloud, no seat
            from crafty.lib.local_model import local_model_seats
            seats = local_model_seats()
        if not osp.exists(local_ai_file(n)) and not seats:
            continue
        st = local_ai_state(n)
        if auto_fix and _DROPPED:   # writes out (and logs) the leases of ended jobs
            update_local_ai(n, lambda s: None)
        if seats:
            out += local_fallback_flag()
        tag = f"{n} (mode {seats['mode']}, {len(st['leases'])}/{seats['max']} seats)" if seats else n
        if not (st['leases'] or st['waiting']):
            if seats:
                out.append(f'{tag}: free')
            continue
        now = clock.now(naive=True)
        held = ', '.join(f"{x.get('agent')} {_mins(now, x.get('at'))} min" for x in st['leases']) or 'free'
        wait_txt = f"; {len(st['waiting'])} waiting for local AI" if st['waiting'] else ''
        out.append(f'{tag}: {held}{wait_txt}')
        if n != 'local-stt':   # a local-model start waits at most models.local.queueMinutes
            continue
        long_min = params.num('media.stt.longWaitMinutes')
        long = [x for x in st['waiting'] if _age(now, x.get('at')) >= long_min]
        if long:
            out.append({'level': 'WATCH', 'what': f"waiting for local AI: {n} ({', '.join(str(x.get('agent')) for x in long)} {_n(long_min)}+ min)",
                        'action': 'Normal while the server or RAM is busy; the job degrades (index without transcript) at its wait limit.'})
    return out


_FALL_KINDS = (('no answer in', 'too slow'), ('no JSON answer', 'broken reply'), ('schema invalid', 'broken reply'), ('token limit', 'token limit'),
               ('job copy', 'job copy'), ('job file', 'job copy'), ('too long for', 'context'), ('no local model server', 'server down'), (': RAM ', 'RAM short'), ('QUEUED', 'seat wait'),
               ('OVERFLOW', 'seats full'), ('is not served', 'model not served'), ('forbidden', 'config'), ('not found', 'config'), ('is cloud', 'config'), ('without -SchemaFile', 'config'))


def local_fallback_flag():
    """One WATCH while runOn steps fell back to the cloud in the last hour (seats full included: the owner sees it); its `what`
    holds only a count (flag_key: #), the kinds go in the action, so one ack holds it."""
    from crafty.lib.local_model import run_on_fallbacks
    fb = [str(x.get('why') or '') for x in run_on_fallbacks(1.0)]   # param-ok: the flag says 1 h
    if not fb:
        return []
    kinds = sorted({next((k for s, k in _FALL_KINDS if s in w), 'client error') for w in fb})
    return [{'level': 'WATCH', 'what': f'local model: {len(fb)} runOn step(s) fell back to the cloud in 1 h',
             'action': f"Kinds: {', '.join(kinds)}. The steps still ran, on the cloud. crafty.py local status shows the server and seats: start it or fix models.local.baseUrl; "
                       'seats full: models.local.maxConcurrent vs the server slots; one unit failing alone: set it cloud (models.runOn).'}]


def _age(now, at):
    t = clock.parse(at, naive=True)
    return (now - t).total_seconds() / 60 if t else 0.0


def _mins(now, at):
    return int(round(_age(now, at)))


# ---- stt: the transcribe stage under the lease and the memory gate; a wait past the limit degrades (JSON on the last line)
def video_stt(key, wait_minutes, agent, refresh=False):
    """Run speech-to-text transcription stage for key under local-stt lease and memory gate."""
    vp = osp.join(conf().kit, 'kitlib/pokey/video.py')
    ix = None
    with contextlib.suppress(Exception):
        ix = json.loads((run_exe(python_exe(), ['-X', 'utf8', vp, 'paths', key], 120).out or '').strip().split('\n')[-1]).get('ixDir')
    if not ix:
        return {'degraded': True, 'reason': f'FAILED: no index folder for {key} (video.py paths)'}
    t0 = time.time()
    seat = use_local_ai('local-stt', agent=agent, wait_minutes=wait_minutes)
    if seat:   # a seat wait that ended: the WATCH line's normal
        params.add_obs('media.stt.longWaitMinutes', (time.time() - t0) / 60)
    else:
        return {'degraded': True, 'reason': f'waiting for local AI: local-stt still busy after {_n(wait_minutes)} min'}
    try:
        cmd = f'"{python_exe()}" -X utf8 "{vp}" transcribe {key} {"--refresh" if refresh else ""}'
        r = kit_cmd('crafty', 'gate', '-Dir', osp.dirname(osp.dirname(ix)), '-Cmd', cmd, '-NeedGB', _n(params.num('media.stt.ramGB')), '-NeedKey', 'media.stt.ramGB',
                    '-WaitMinutes', str(max(1, math.ceil(wait_minutes))), timeout=None)
        g, code = [x for x in f'{r.out}\n{r.err}'.split('\n') if x], r.code
        for x in g:   # read once: the gate marked it read
            if x.startswith('[gate] MESSAGE'):
                print(x)
        last = [x for x in g if x.startswith(('[gate] waiting', '[gate] could not'))][-1:]
        for x in last:
            print(f'media transcribe: {x}')
        if code == 3:
            return {'degraded': True, 'reason': f'waiting for RAM: the memory gate did not start it within {_n(wait_minutes)} min'}
        j = read_json(osp.join(ix, 'transcribe.json'))
        if code or not isinstance(j, dict):
            return {'degraded': True, 'reason': f"stage failed (exit {code}): {([x for x in g if not x.startswith('[gate]')] or [''])[-1]}"}
        return {'sec': j.get('stageSec'), 'degraded': bool(j.get('degraded')), 'reason': str(j.get('reason') or '')}
    finally:
        remove_local_ai('local-stt')


# ---- verb: pokey evidence (raw arguments: video.py parses them)
def evidence(*args):
    """CLI handler forwarding `pokey evidence` subcommands (stt via local gate, or video.py)."""
    a = [str(x) for x in args]
    if a[:1] == ['stt']:
        wait, agent, i = 30.0, os.environ.get('CLAUDE_AGENT') or 'main', 2
        while i < len(a):
            if a[i].lower() == '-waitminutes' and i + 1 < len(a):
                wait, i = float(a[i + 1]), i + 1
            elif a[i].lower() == '-agent' and i + 1 < len(a):
                agent, i = a[i + 1], i + 1
            i += 1
        if len(a) < 2 or not a[1]:
            print('evidence stt: <key> is required', file=sys.stderr)
            return 2
        return json.dumps(video_stt(a[1], wait, agent, any(x.lower() == '-refresh' for x in a)), ensure_ascii=False, separators=(',', ':'))
    if a[:1] == ['status']:   # then video.py status too
        s = local_ai_state('local-stt')
        held = f"held by {', '.join(str(x.get('agent')) for x in s['leases'])}" if s['leases'] else 'free'
        print(f"local-stt: {held}; {len(s['waiting'])} waiting", flush=True)
    return subprocess.call([python_exe(), '-X', 'utf8', osp.join(conf().kit, 'kitlib/pokey/video.py'), *a])
