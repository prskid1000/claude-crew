"""envy daemon: background env loop, train worker, start worker, and AOT worker.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L17 small helpers · L59 _kit stand-ins"""
import datetime, json, math, os, socket, sys, time, traceback, uuid
import os.path as osp

from _kit import config as kc, jsonio, log, proc
from envy.lib import config, state, code, db, procs, shared_builds, db_presets, lane_standard, kitlib

ENVY_DIR = osp.dirname(osp.dirname(osp.abspath(__file__)))   # $PSScriptRoot: workers start here
E = ''
TRAIN = ''
PHASES = []   # the release event's phases: where a train's minutes went
SAY_LOG = ''


# ---- small helpers: state and timing accessors
def _first(x):
    return str(x).split('\n')[0]


def _hms():
    return time.strftime('%H:%M:%S')


def _ago(at):
    v = kitlib.ago_min(at)
    return math.inf if v is None else v


def _svcs(st):
    return st.get('services') or {}


def _sv(st, n):
    return _svcs(st).get(n) or {}


def _rel(st):
    return st.get('release') or {}


def _rel_repo(st, rn):
    return (_rel(st).get('repos') or {}).get(rn) or {}


def _killed():
    return str(getattr(code, 'KILLED', '') or '')


def _tree_stopped():
    return getattr(lane_standard, 'TREE_STOPPED', None) or set()


def _uniq(xs):
    return list(dict.fromkeys(x for x in xs if x is not None))


# ---- _kit stand-ins: area core
def _proc_snap():
    """Return {procs: pid -> rss bytes, kids: ppid -> [pid], names: pid -> name} across live processes."""
    import psutil
    snap = {'procs': {}, 'kids': {}, 'names': {}}
    for p in psutil.process_iter(['pid', 'ppid', 'name', 'memory_info']):
        i = p.info
        snap['procs'][i['pid']] = getattr(i.get('memory_info'), 'rss', 0) or 0
        snap['names'][i['pid']] = i.get('name') or ''
        snap['kids'].setdefault(i.get('ppid'), []).append(i['pid'])
    return snap


def _sys_mem():
    """Return host memory stats in GB via psutil: {TotalGB, AvailGB, CacheGB, CommitGB}."""
    import psutil
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    g = 1024 ** 3
    cache = float(getattr(vm, 'cached', 0) or 0) / g
    return {'TotalGB': vm.total / g, 'AvailGB': vm.available / g, 'CacheGB': cache, 'CommitGB': (vm.used + sw.used) / g}


def _gate_avail_gb(m):
    """Compute available GB for memory gating from avail RAM, half of cache, and excess commit ratio."""
    ratio = float(kitlib.param('gate.commitRatio') or 0)
    return round(float(m['AvailGB']) + 0.5 * float(m['CacheGB']) - max(0.0, float(m['CommitGB']) - ratio * float(m['TotalGB'])), 1)


def _param_obs(key, value, context='', result='ok'):
    """Record one parameter observation row in params log when learning is enabled; never fails caller."""
    try:
        sp = kitlib.param_spec(key)
        if not sp or sp.get('how') == 'config' or str(kc.setting('params.learning', 'on')) == 'off':
            return
        log.write_log('params', 'obs', {'key': key, 'ctx': context, 'v': round(float(value), 3), 'r': result, 'd': float(sp.get('default') or 0), 'w': 1,
                                        'host': socket.gethostname()})
    except Exception:
        pass


def _wait_file_change(f, seconds):
    """Poll up to seconds, returning early (after >= 2s) if file f's mtime changes."""
    def mt():
        try:
            return os.path.getmtime(f)
        except OSError:
            return None
    t0 = mt()
    for i in range(int(seconds)):
        time.sleep(1)
        if i >= 2 and mt() != t0:
            return


class _Mutex:
    """[Threading.Mutex] Global\\kit-localenv-loop-<e> (Windows: same name as the old script loop's); POSIX: a flock."""
    def __init__(self, name):
        self.name, self.h, self.fh = name, None, None

    def acquire(self):
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateMutexW.restype = wintypes.HANDLE
            k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.WaitForSingleObject.restype = wintypes.DWORD
            self.k = k
            self.h = k.CreateMutexW(None, False, 'Global\\' + self.name)
            if not self.h:
                return False
            return k.WaitForSingleObject(self.h, 0) in (0, 0x80)   # 0x80: abandoned counts as owned
        import fcntl
        from _kit import paths
        self.fh = open(osp.join(paths.kit_path('tmp', create=True), self.name + '.lock'), 'w')
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def release(self):
        try:
            if self.h:
                self.k.ReleaseMutex(self.h)
                self.k.CloseHandle(self.h)
            if self.fh:
                self.fh.close()
        except Exception:
            pass


class _Tee:
    """Tee-Object -Append: every line to the console and the file."""
    def __init__(self, out, path):
        self.out, self.path = out, path

    def write(self, s):
        try:
            self.out.write(s)
        except Exception:
            pass
        try:
            with open(self.path, 'a', encoding='utf-8') as fh:
                fh.write(s)
        except OSError:
            pass
        return len(s)

    def flush(self):
        try:
            self.out.flush()
        except Exception:
            pass


class _SaySink:
    """Line-buffered writer forwarding complete lines to the daemon loop logger."""
    def __init__(self):
        self.buf = ''

    def write(self, s):
        self.buf += s
        *done, self.buf = self.buf.split('\n')
        for line in done:
            say(line.rstrip('\r'))
        return len(s)

    def flush(self):
        pass

    def close(self):
        if self.buf:
            say(self.buf)
            self.buf = ''


# ==== train worker
def phase(p, block_services=(), block_repos=()):
    """Update the active train phase and blocked services/repos in env state."""
    def ch(x):
        t = x.get('train')
        if t:
            if t.get('phase') != p:
                t['phaseAt'] = config.now()
            t['phase'], t['blockServices'], t['blockRepos'], t['waitingFor'] = p, list(block_services or []), list(block_repos or []), []
    state.update_state(E, ch)
    PHASES.append({'phase': p, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')})
    print(f'{_hms()} [{E}] train {TRAIN} : {p}')


def key(l):
    return f"{(l or {}).get('branch')}@{(l or {}).get('sha')}"


def _keys(ls):
    return [key(l) for l in ls or [] if l]


def run_train():
    """Execute the queued train requests for env E: restore, layer build/sync, service start, and smoke checks."""
    e = E
    st = state.read_state(e)
    if not st.get('train') or st['train'].get('id') != TRAIN:
        print(f"[{e}] train {TRAIN} is not the env's current train: nothing to do")
        return
    tids = list(st['train'].get('requests') or [])
    reqs = [r for r in st['requests'] if r.get('id') in tids]
    if len(reqs) == 1 and reqs[0].get('kind') == 'restore':
        run_restore(st, reqs[0], reqs)
        return
    own = _uniq(r.get('agent') for r in reqs if r.get('agent'))
    env_repos = config.env_repos(e)
    results = {r['id']: {'outcome': 'live', 'message': ''} for r in reqs}
    notes, mig_note, drop_why = [], {}, {}   # drop_why: "<repo>|<branch>" -> why Sync-Repo dropped it
    cur, want = {}, {}
    for rn in env_repos:
        cur[rn] = state.layers(st, rn)
        want[rn] = list(cur[rn])
    affected, by_branch = [], {}
    shared_builds.JAVA_INC_FULL = False
    marks_on = db.marks_on(e)
    for r in reqs:
        kind = r.get('kind')
        if kind == 'deploy':
            for rn in list((r.get('shas') or {}).keys()):
                l = {'branch': r.get('branch'), 'agent': r.get('agent'), 'sha': r['shas'][rn], 'at': r.get('at'), 'migrations': bool((r.get('migrations') or {}).get(rn)),
                     'request': r.get('id')}
                if l['migrations']:
                    mig_note[r['id']] = f"{rn} MIGRATIONS: they change the shared DB{' (the release mark keeps what their DDL destroys: restore -Release undoes them)' if marks_on else ''}"
                want[rn] = [x for x in want.get(rn, []) if x.get('branch') != r.get('branch')] + [l]
                cur.setdefault(rn, [])
                if rn not in affected:
                    affected.append(rn)
                by_branch[f"{rn}|{r.get('branch')}"] = r['id']
        elif kind == 'drop':
            for rn in env_repos:
                if r.get('branch') in [x.get('branch') for x in want[rn]]:
                    want[rn] = [x for x in want[rn] if x.get('branch') != r.get('branch')]
                    if rn not in affected:
                        affected.append(rn)
        elif kind == 'refresh':
            if r.get('agent') != 'controller':
                shared_builds.JAVA_INC_FULL = True   # a person's refresh: javaIncremental builds run clean and full
            for rn in env_repos:
                if rn not in affected:
                    affected.append(rn)
    new_n = int(_rel(st).get('n') or 0) + 1
    tag = f'r{new_n}-{TRAIN}'
    repo_out, artifacts, new_layers, no_switch, skipped_repos = {}, {}, {}, [], []   # no_switch: services whose inputs did not change keep running
    ok = []
    t = {'repo_out': repo_out, 'artifacts': artifacts, 'new_n': new_n, 'notes': notes, 'mig_note': mig_note, 'results': results, 'reqs': reqs, 'drop_why': drop_why}
    if not affected:
        record_train(t)
        return

    svcs = config.env_services(e)
    live_svcs = [s['name'] for s in svcs if s.get('repo') and not s.get('artifact') and config.repo_of(e, s) in affected]
    adopted = [s['name'] for s in svcs if s.get('artifact') and config.repo_of(e, s) in affected and _sv(st, s['name']).get('status') == 'up'
               and not _sv(st, s['name']).get('artifact')]
    code_svcs = _uniq(live_svcs + adopted)
    code_block = _uniq(code_svcs + list(config.dependents(e, code_svcs) or []))
    phase('waiting for leases (code)', code_block, affected)
    state.wait_leases(e, code_block, list(affected), own)
    if shared_builds.join_late_requests(e, TRAIN):
        return run_train()
    for n in adopted:
        print(f'[{e}] {n} runs from its build output (started before run-from-copy): stopping it for the build')
        procs.stop_svc(e, config.svc(e, n), 'rebuilt: restarts from a staged copy')
    phase('merging and building', code_block, affected)

    for rn in affected:
        r = env_repos[rn]
        prev_keys = _keys(cur[rn])

        def is_new(l, prev_keys=prev_keys):
            return key(l) not in prev_keys
        # warm lane (owner 2026-11-25): unchanged layers, no refresh -> stays on its live target commit; a target move alone rebuilds nothing
        pin_base = shared_builds.get_train_pin_base(st, rn, _keys(want[rn]), prev_keys, [q.get('kind') for q in reqs])
        res = code.sync_repo(e, r, list(want[rn]), base=pin_base) if pin_base else code.sync_repo(e, r, list(want[rn]))
        for d in res.get('dropped') or []:
            dl = d.get('layer') or {}
            rid = by_branch.get(f"{rn}|{dl.get('branch')}")
            drop_why.setdefault(f"{rn}|{dl.get('branch')}", d.get('why'))
            if rid and is_new(dl):
                results[rid] = {'outcome': 'refused', 'message': f"{rn} : {d.get('why')}"}
            else:
                mig = ''
                if dl.get('migrations'):
                    mig = ' - the DB keeps its migrations' + (f" (restore -Release {dl.get('since')} undoes them)" if marks_on and dl.get('since') else '')
                notes.append(f"dropped layer {dl.get('branch')} ({dl.get('agent')}) from {rn} : {d.get('why')}{mig}")
        kept = list(res.get('kept') or [])
        target_sha = res.get('targetSha')
        live = _rel_repo(st, rn)
        missing = [s for s in svcs if s.get('artifact') and config.repo_of(e, s) == rn and not shared_builds.test_release_artifact(s, _sv(st, s['name']).get('artifact'))]
        if int(_rel(st).get('n') or 0) > 0 and live and live.get('targetSha') == target_sha and not missing and '|'.join(_keys(kept)) == '|'.join(prev_keys):
            pin = f"; kept on {str(pin_base)[:9]}, not the moved {r.get('target')}: refresh moves it" if pin_base else ''
            print(f'[{e}] {rn} unchanged (same target commit and layers{pin}): no build')
            for l in kept:
                if l.get('request') and (results.get(l['request']) or {}).get('outcome') == 'live':
                    results[l['request']]['message'] = 'already live'
            continue
        repo_svcs = [s for s in svcs if config.managed(s) and config.repo_of(e, s) == rn]
        same = list(shared_builds.get_same_inputs(e, rn, st) or []) if int(_rel(st).get('n') or 0) > 0 and not missing else []
        if repo_svcs and len(same) == len(repo_svcs) and not [l for l in kept if is_new(l) and l.get('migrations')]:   # inputs unchanged, no new migrations: the running release is this code
            print(f"[{e}] {rn} : inputs of {', '.join(same)} unchanged (services[].inputs): no build, no restart")
            config.event(e, 'build-skip', {'repo': rn, 'services': same})
            for l in kept:
                if l.get('request') and (results.get(l['request']) or {}).get('outcome') == 'live':
                    results[l['request']]['message'] = f"inputs of {', '.join(same)} unchanged: no restart"
            new_layers[rn] = [l for l in kept if is_new(l)]
            repo_out[rn] = {'target': r.get('target'), 'targetSha': target_sha, 'layers': list(kept)}
            ok.append(rn)
            no_switch += same
            skipped_repos.append(rn)
            continue
        err = code.build_repo(e, rn)
        if _killed() and 'PAUSE' not in _killed():
            err = code.build_repo(e, rn)
        try:
            if _killed():
                raise RuntimeError(err)
            if err:
                base = [l for l in kept if not is_new(l)]
                cands = [l for l in kept if is_new(l)]
                bst = {'err': err}

                def try_(set_, r=r, rn=rn, bst=bst):
                    code.sync_repo(e, r, list(set_), no_fetch=True)
                    bst['err'] = code.build_repo(e, rn)
                    if _killed():
                        raise RuntimeError(bst['err'])
                    return not bst['err']
                phase(f'build failed in {rn} : finding the culprit among {len(cands)} new layer(s)', code_block, affected)
                if not cands or not try_(base):
                    for l in cands:
                        if l.get('request'):
                            results[l['request']] = {'outcome': 'rejected', 'message': f"{rn} : the target + the layers already live do not build either: {bst['err']}"}
                    notes.append(f"{rn} does not build on its target + current layers: kept the running release ({bst['err']})")
                    cur_br = [x.get('branch') for x in cur[rn]]
                    for q in [q for q in reqs if q.get('kind') == 'drop' and q.get('branch') in cur_br]:
                        results[q['id']] = {'outcome': 'failed', 'message': f"{rn} does not build without it either: the layer stays ({bst['err']})"}
                    code.sync_repo(e, r, list(cur[rn]), no_fetch=True)   # worktree back on the live code
                    continue
                for _ in range(len(cands)):   # each pass drops one culprit
                    if not cands or try_(base + cands):
                        break
                    lo, hi, fail_log = 1, len(cands), bst['err']
                    while lo < hi:
                        mid = (lo + hi) // 2
                        if try_(base + cands[:mid]):
                            lo = mid + 1
                        else:
                            hi, fail_log = mid, bst['err']
                    bad = cands[lo - 1]
                    if bad.get('request'):
                        results[bad['request']] = {'outcome': 'rejected', 'message': f'{rn} : the build fails with this branch (and passes without it): {fail_log}'}
                    print(f"[{e}] culprit in {rn} : {bad.get('branch')} ({bad.get('agent')})")
                    cands = [c for c in cands if key(c) != key(bad)]
                kept = base + cands
                code.sync_repo(e, r, kept, no_fetch=True)
                err = code.build_repo(e, rn)
                if _killed():
                    raise RuntimeError(err)
                if err:
                    notes.append(f'{rn} still does not build after removing culprits: kept the running release ({err})')
                    for l in [l for l in kept if is_new(l)]:
                        if l.get('request'):
                            results[l['request']] = {'outcome': 'rejected', 'message': f'{rn} : {err}'}
                    code.sync_repo(e, r, list(cur[rn]), no_fetch=True)
                    continue
        except RuntimeError as ex:
            if not str(ex).lower().startswith('killed:'):
                raise
            shared_builds.set_killed_build(str(ex), kept, is_new, reqs, cur, rn, results)
            code.sync_repo(e, r, list(cur[rn]), no_fetch=True)
            continue
        new_layers[rn] = [l for l in kept if is_new(l)]
        artifacts.update(code.stage_artifacts(e, rn, tag) or {})
        repo_out[rn] = {'target': r.get('target'), 'targetSha': target_sha, 'layers': list(kept)}
        ok.append(rn)
    failed = [k for k, v in results.items() if v.get('outcome') != 'live']
    for rn in list(ok):
        if not [l for l in repo_out[rn]['layers'] if l.get('request') in failed]:
            continue
        keep = [l for l in repo_out[rn]['layers'] if l.get('request') not in failed]
        print(f'[{e}] {rn} : taking out layers whose request failed in another repo')
        code.sync_repo(e, env_repos[rn], keep, no_fetch=True)
        if rn in skipped_repos:   # skipped (inputs unchanged): fewer layers, still no build
            repo_out[rn]['layers'] = keep
            new_layers[rn] = [l for l in new_layers.get(rn) or [] if l.get('request') not in failed]
            continue
        err = code.build_repo(e, rn)
        if err:
            ok.remove(rn)
            repo_out.pop(rn, None)
            for s in [s for s in list(artifacts) if config.repo_of(e, config.svc(e, s)) == rn]:
                artifacts.pop(s, None)
            notes.append(f'{rn} : rebuild without the failed requests failed, kept the running release ({err})')
            code.sync_repo(e, env_repos[rn], list(cur[rn]), no_fetch=True)
            continue
        repo_out[rn]['layers'] = keep
        new_layers[rn] = [l for l in new_layers.get(rn) or [] if l.get('request') not in failed]
        for k, v in (code.stage_artifacts(e, rn, tag) or {}).items():
            artifacts[k] = v
            no_switch = [x for x in no_switch if x != k]

    lane_standard.restart_tree_stopped(e, keep=[x for x in ok if x not in skipped_repos])   # the sync stopped them, no switch-over starts them: back before smoke checks
    st2 = state.read_state(e)
    # up services switch over; a down one a lease needs starts on the new release here too (verified now, rolled back on failure)
    wanted = _uniq(n for l in list(st2['leases'].values()) + list(st2['holds'].values()) for n in config.closure(e, [x for x in (l or {}).get('services') or [] if x]))
    ts = _tree_stopped()
    switch = [s for s in svcs if config.repo_of(e, s) in ok and s['name'] not in no_switch and config.managed(s) and not (s.get('hot') and not s.get('artifact'))
              and (_sv(st2, s['name']).get('status') == 'up' or s['name'] in ts or (s.get('artifact') and s['name'] in wanted))]
    verify_down = [s['name'] for s in switch if _sv(st2, s['name']).get('status') != 'up']
    switch_names = [s['name'] for s in switch if s['name'] not in verify_down]   # leases wait only for what runs
    block = _uniq(switch_names + list(config.dependents(e, switch_names) or []))
    if switch:
        phase('waiting for leases (switch-over)', block, affected)
        state.wait_leases(e, block, [], own)

    def undo(l):
        return f" (envy.py restore -Env {e} -Release {l.get('since')} undoes it)" if marks_on and l.get('since') else ''
    for rn in list(ok):
        keep_keys = _keys(repo_out[rn]['layers'])
        for l in [l for l in cur[rn] if l.get('migrations') and key(l) not in keep_keys]:
            notes.append(f"migration layer {l.get('branch')} left {rn} : the DB keeps its changes{undo(l)}")
    rel_mark = None
    # repos whose release brings migrations: new layers with migrations, or a target that moved past migration files
    mig_repos = []
    for rn in ok:
        old = _rel_repo(st, rn).get('targetSha')
        if [l for l in new_layers.get(rn) or [] if l.get('migrations')] or (old and old != repo_out[rn].get('targetSha')
                                                                          and code.has_migrations((env_repos[rn].get('cfg') or {}).get('checkout'), env_repos[rn].get('target'), old)):
            mig_repos.append(rn)
    if mig_repos and not marks_on:
        notes.append(f"migrations in {', '.join(mig_repos)} change the shared DB: no marks (db.engine mysql / mariadb), no way back")

    prev_svc = {s['name']: _sv(st2, s['name']) for s in switch}
    flag = {'restored': False, 'reverted': [], 'fallback': False}
    kept_repos = []

    def rollback(repos, why):
        sel = []
        for x in repos:
            if x in ok and x not in sel:
                sel.append(x)
        if rel_mark and not flag['restored'] and [x for x in sel if x in mig_repos]:
            for x in mig_repos:
                if x in ok and x not in sel:
                    sel.append(x)
        for rn in sel:
            print(f'[{e}] rolling back {rn} : {why}')
            for l in new_layers.get(rn) or []:
                if l.get('request'):
                    results[l['request']] = {'outcome': 'rolled back', 'message': why}
            repo_out.pop(rn, None)
            if rn in ok:
                ok.remove(rn)
            for s in [s for s in list(artifacts) if config.repo_of(e, config.svc(e, s)) == rn]:
                artifacts.pop(s, None)
        rsvcs = [s for s in switch if config.repo_of(e, s) in sel]
        if rel_mark and not flag['restored'] and [x for x in sel if x in mig_repos]:
            for s in rsvcs:
                procs.stop_svc(e, s, 'rollback: DB restore')
            rm = db.find_mark(state.read_state(e), rel_mark, 0)
            try:
                sch = list(db.get_mark_scopes(e, rm))
            except Exception:
                sch = list(db.get_data_scopes(e))
            try:
                rp = shared_builds.get_restore_plan(e, rm, sch, f'rb-{tag}')
                if rp.get('refused'):
                    err = f"refused: {'; '.join(list(rp['refused'])[:3])}"
                else:
                    err = db.restore_db(e, rm, sch, rp)
            except Exception as ex:
                err = _first(ex)
            notes.append(f"db restore to mark {rel_mark} FAILED, the DB keeps the migrations' changes: {err}" if err else
                         f'db restored to mark {rel_mark} (structure from its slices, rows by flashback)')
            flag['restored'] = True
            flag['fallback'] = not err and bool(list(getattr(db, 'RESTORE_FALLBACK', []) or []))
        for rn in sel:
            rs = [s for s in rsvcs if config.repo_of(e, s) == rn]
            no_copy = [s for s in rs if s.get('artifact') and not ((prev_svc.get(s['name']) or {}).get('artifact') and osp.exists(prev_svc[s['name']]['artifact']))]
            prev_art = {}
            if [s for s in rs if not s.get('artifact')] or env_repos[rn].get('live') or no_copy:
                code.sync_repo(e, env_repos[rn], list(cur[rn]), no_fetch=True)
                berr = code.build_repo(e, rn)
                if berr:
                    notes.append(f'rollback build of {rn} failed: {berr}')
                elif no_copy:
                    prev_art = code.stage_artifacts(e, rn, f"r{_rel(st).get('n')}-rb{TRAIN}") or {}
            for s in rs:
                p = prev_svc.get(s['name']) or {}
                if prev_art.get(s['name']):
                    art = prev_art[s['name']]
                elif s.get('artifact') and p.get('artifact') and osp.exists(p['artifact']):
                    art = p['artifact']
                else:
                    art = None
                if s.get('artifact') and not art:
                    notes.append(f"rollback of {s['name']}: no build of the previous release, left stopped")
                    continue
                try:
                    if s.get('artifact'):   # a failed restart never leaves the rolled-back copy for the next lease
                        def ch(z, s=s, art=art, p=p):
                            z['services'].setdefault(s['name'], {})
                            z['services'][s['name']]['artifact'] = art
                            z['services'][s['name']]['release'] = int(p.get('release') or 0)
                        state.update_state(e, ch)
                    procs.start_svc(e, s, int(p.get('release') or 0), art or '')
                except Exception as ex:
                    notes.append(f"rollback of {s['name']} failed too: {_first(ex)}")

    if ok and (marks_on or mig_repos):
        phase('db up for the release marks and checks', block, affected)
        try:
            procs.ensure_db_up(e, new_n)
        except Exception as ex:
            notes.append(f"db service did not start for the release's DB steps: {_first(ex)}")
    if ok and marks_on:   # the DB before this release's code first runs: restore -Release / a rollback come back here
        code_ = dict(_rel(st2).get('repos') or {})
        code_.update(repo_out)
        try:
            rel_mark = db.new_mark(e, f'release-{new_n}', 'release', code_, new_n)
        except Exception as ex:
            notes.append(f'mark release-{new_n} failed (no restore point): {_first(ex)}')
            rel_mark = None
        if rel_mark and mig_repos and code.test_mig_tool_rollback(e):   # opt-in tool rollback: its tag
            te = code.mig_tag_rollback(e, 'tag', f'release-{new_n}')
            if te:
                notes.append(f'{code.get_mig_tool(e)} tag release-{new_n} failed (restore -UseToolRollback cannot use it): {te}')
        if rel_mark and mig_repos:
            phase(f"slices before the migrations of {', '.join(mig_repos)}", block, affected)
            try:
                by = {}
                for rn in mig_repos:
                    old = _rel_repo(st, rn).get('targetSha')
                    head = proc.git(env_repos[rn].get('wt'), 'rev-parse', 'HEAD', timeout=60).out.strip()
                    by[rn] = code.get_mig_touched(e, rn, str(old) if old else f"origin/{env_repos[rn].get('target')}", head)
                sl = code.save_slices(e, rel_mark, by)
                vias = ', '.join(_uniq((v or {}).get('via') for v in by.values()))
                unk = list(sl.get('unknown') or [])
                unk_t = f"; tables not found in {', '.join(unk)}: a restore past their DDL is refused (seed restores the data)" if unk else ''
                notes.append(f"mark {rel_mark}: {len(list(sl.get('tables') or []))} touched table(s) sliced ({round(float(sl.get('bytes') or 0) / 1024)} KB; via {vias}){unk_t}")
            except Exception as ex:
                notes.append(f"slices for {rel_mark} failed: a restore past this release's DDL is refused ({_first(ex)})")
    mig_live = [x for x in ok if x in mig_repos]
    if mig_live:   # a layer's changeSet above the target's newest: a "latest changeSet" marker would skip it
        phase(f"migration checks before the switch-over ({', '.join(mig_live)})", block, affected)
        sub = {rn: new_layers[rn] for rn in new_layers if rn in mig_live}
        try:
            reset = list(code.reset_edited_checksums(e, env_repos, cur, sub) or [])
        except Exception as ex:
            reset = [f'checksum reset failed: {_first(ex)}']
        for n in reset + list(code.restore_after(e, f'release-{new_n}', migrations=True) or []):
            notes.append(n)
            with open(config.log_file(e, 'migrations'), 'a', encoding='utf-8') as fh:
                fh.write(f'== {config.now()} {n}\n')
    phase('switching over', block, affected)
    for s in switch:
        rn = config.repo_of(e, s)
        if rn not in ok:
            continue
        if s['name'] not in verify_down and _sv(state.read_state(e), s['name']).get('status') != 'up':
            print(f"[{e}] {s['name']} stopped idle while the train waited: it starts on release {new_n} at its next lease")
            continue
        try:
            procs.start_svc(e, s, new_n, artifacts.get(s['name']) or '')
        except Exception as ex:
            sw = _first(ex)
            if ': dependency down: ' not in sw:
                rollback([rn], f"{s['name']} did not come up with it: {sw}")
                continue
            # not the code: the release stays, the service waits stopped; the loop starts it once its dependency is up
            def ch(z, s=s):
                z['services'].setdefault(s['name'], {})
                z['services'][s['name']]['release'] = new_n
                if artifacts.get(s['name']):
                    z['services'][s['name']]['artifact'] = artifacts[s['name']]
            state.update_state(e, ch)
            procs.stop_svc(e, s, f'waits for its dependency: {sw}')
            notes.append(f"{s['name']} kept release {new_n} but is not up ({sw}): it starts when its dependency is up (no rollback)")
            kept_repos.append(rn)
    if switch and ok and (config.get_env_cfg(e) or {}).get('smoke'):
        phase('smoke checks', block, affected)
        sf = db.test_smoke(e)
        if sf:
            rb = [x for x in ok if x not in kept_repos]
            if rb:
                rollback(rb, f'smoke check failed: {sf}')
            if kept_repos:
                notes.append(f"smoke check failed with {', '.join(kept_repos)} waiting for a dependency (kept): {sf}")
    if mig_repos and marks_on and db_presets.test_cascade_guard(e):   # migrations may add / change cascading foreign keys
        try:
            g = db_presets.install_db_guard(e) or {}
            if g.get('installed') or g.get('removed'):
                notes.append(f"cascade guard after the migrations: {g.get('installed')} trigger(s) installed, {g.get('removed')} removed")
        except Exception as ex:
            notes.append(f'cascade guard re-install failed (a restore past a cascading delete seeds the child tables): {_first(ex)}')
    if flag['fallback']:
        fbn = db.restore_fallback(e)
        if fbn:
            notes.append(fbn)
    record_train(t)


def run_restore(st, req, reqs=None):
    """A restore train (its request alone): holders told to pause, the mark's code built, writers stopped, the DB restored, started."""
    e = E
    state.DONE_WORD = 'restore'
    results = {req['id']: {'outcome': 'live', 'message': ''}}
    notes, mig_note, repo_out, artifacts = [], {}, {}, {}
    new_n = int(_rel(st).get('n') or 0) + 1
    tag = f'r{new_n}-{TRAIN}'
    env_repos = config.env_repos(e)
    t = {'repo_out': repo_out, 'artifacts': artifacts, 'new_n': new_n, 'notes': notes, 'mig_note': mig_note, 'results': results, 'reqs': reqs or [req], 'drop_why': {}}

    def back():
        for k in list(repo_out):
            code.sync_repo(e, env_repos[k], state.layers(st, k), no_fetch=True, base=str(_rel_repo(st, k).get('targetSha') or ''))
        repo_out.clear()
        artifacts.clear()

    def refuse(why):
        back()
        results[req['id']] = {'outcome': 'refused', 'message': f'nothing changed: {why}'}
        record_train(t)
    try:
        m = db.find_mark(st, req.get('mark'), 0)
    except Exception as ex:
        refuse(str(ex))
        return
    schemas = [x for x in req.get('schemas') or [] if x]
    if not schemas:
        try:
            schemas = list(db.get_mark_scopes(e, m) or [])
        except Exception as ex:
            refuse(_first(ex))
            return
        for w in list(getattr(db, 'SCOPE_WARN', []) or []):
            notes.append(w)
    phase(f"restore to {m.get('name')}: plan")
    try:
        procs.ensure_db_up(e, int(_rel(st).get('n') or 0))
    except Exception as ex:
        refuse(f'the db service did not start: {_first(ex)}')
        return
    try:
        plan = shared_builds.get_restore_plan(e, m, schemas, tag)
    except Exception as ex:
        refuse(f'plan failed: {_first(ex)}')
        return
    if plan.get('refused'):
        refuse('; '.join(list(plan['refused'])[:3]))
        return
    all_ = [s['name'] for s in config.env_services(e) if config.managed(s)]
    holders = [k for k in st['leases'] if k != req.get('agent') and k != f"{req.get('agent')}/task"]
    if holders:
        state.send_lease_notice(e, holders, f"restore of {e} to mark {m.get('name')} starting: pause your checks; resume after 'restore done'")
        state.PREEMPTED = holders
    phase(f"restore to {m.get('name')}: code", all_, list(env_repos))
    for rn in list(env_repos):
        mr = (m.get('repos') or {}).get(rn)
        live = _rel_repo(st, rn)
        if not mr or (live and str(live.get('targetSha')) == str(mr.get('targetSha')) and '|'.join(_keys(live.get('layers'))) == '|'.join(_keys(mr.get('layers')))):
            continue   # not deployed then, or the same code
        res = code.sync_repo(e, env_repos[rn], [x for x in mr.get('layers') or [] if x], base=str(mr.get('targetSha')))
        for d in res.get('dropped') or []:
            notes.append(f"{rn} : layer {(d.get('layer') or {}).get('branch')} of the mark left out: {d.get('why')}")
        repo_out[rn] = {'target': env_repos[rn].get('target'), 'targetSha': res.get('targetSha'), 'layers': list(res.get('kept') or [])}
        err = code.build_repo(e, rn)
        if err:
            refuse(f"the code of mark {m.get('name')} does not build in {rn} : {err}")
            return
        artifacts.update(code.stage_artifacts(e, rn, tag) or {})
    ts = _tree_stopped()
    stop = [s for s in config.env_services(e) if s.get('repo') and config.managed(s) and (procs.healthy(e, s) or s['name'] in ts)]
    stop.reverse()   # dependents first
    phase(f"restore to {m.get('name')}: stopping {', '.join(s['name'] for s in stop)}", all_, list(env_repos))
    for s in stop:
        procs.stop_svc(e, s, f"restore to {m.get('name')}")
    phase(f"restore to {m.get('name')}: {len(plan.get('steps') or []) + len(plan.get('drops') or []) + len(plan.get('renames') or [])} structure step(s), {plan.get('statements')} row change(s)",
          all_, list(env_repos))
    try:
        p2 = shared_builds.get_restore_plan(e, m, schemas, tag)   # writers stopped: the end position is final
    except Exception:
        p2 = None
    if not p2 or p2.get('refused'):
        why = '; '.join(list(p2['refused'])[:3]) if p2 else 'failed'
        err = f'plan after stopping the writers: {why}; the DB is unchanged by the kit'
    else:
        plan = p2
        try:
            err = db.restore_db(e, m, schemas, plan, use_tool=bool(req.get('useTool')))
        except Exception as ex:
            err = f'restore crashed part way (the DB is half-restored): {_first(ex)}'
    if err and 'the DB is unchanged' in str(err):
        back()   # the live code runs on the unchanged DB again

    def ch(x):   # status + supervise ACT until a restore passes
        x['halfRestored'] = {'mark': m.get('name'), 'at': config.now(), 'why': err} if err and 'the DB is unchanged' not in str(err) else None
    state.update_state(e, ch)
    stop.reverse()
    for s in stop:
        art = artifacts.get(s['name']) or _sv(state.read_state(e), s['name']).get('artifact')
        try:
            rel = new_n if repo_out.get(config.repo_of(e, s)) else int(_sv(state.read_state(e), s['name']).get('release') or 0)
            procs.start_svc(e, s, rel, art or '')
        except Exception as ex:
            notes.append(f"{s['name']} did not come up after the restore: {_first(ex)}")
    sf = db.test_smoke(e) if stop and (config.get_env_cfg(e) or {}).get('smoke') else None
    if sf:
        notes.append(f'smoke check failed after the restore: {sf}')
    fbn = db.restore_fallback(e) if not err else None
    if fbn:
        notes.append(fbn)
    for n in list(code.restore_after(e, m.get('name')) or []):
        notes.append(n)
    if err:
        results[req['id']] = {'outcome': 'failed', 'message': err}
    else:
        msg = (f"DB and code at mark {m.get('name')} (release {m.get('release')}): {plan.get('statements')} row change(s) undone, {len(plan.get('steps') or [])} structure step(s), "
               f"{len(plan.get('objects') or []) + len(plan.get('objectDrops') or [])} object step(s)")
        if fbn:
            msg += f'; {fbn}'
        if plan.get('warnings'):
            msg += f"; WARN {'; '.join(plan['warnings'])}"
        if sf:
            msg += f'; smoke FAILED: {sf}'
        results[req['id']] = {'outcome': 'live', 'message': msg}
    record_train(t)


def record_train(t):
    """Record-Train: the release (changed repos, staged artifacts, notes), request results, the release event and its last lines.
    t = the train's locals: repo_out, artifacts, new_n, notes, mig_note, results, reqs, drop_why."""
    e = E
    repo_out, artifacts, new_n, notes, mig_note, results = t['repo_out'], t['artifacts'], t['new_n'], t['notes'], t['mig_note'], t['results']
    changed = list(repo_out)
    lane_standard.restart_tree_stopped(e, changed, new_n)

    def ch(x):
        if changed:
            for rn in changed:
                prev = [l for l in ((x['release'].get('repos') or {}).get(rn) or {}).get('layers') or [] if l]
                for l in repo_out[rn].get('layers') or []:
                    was = next((w for w in prev if key(w) == key(l)), None)
                    if was and was.get('promoted'):
                        l['promoted'] = was['promoted']
                    l['since'] = was['since'] if was and was.get('since') else (int(x['release'].get('n') or 0) if was else new_n)   # first release with this commit live
                try:
                    state.write_layer_log(e, rn, state.layers(x, rn), list(repo_out[rn].get('layers') or []), t['reqs'], t['drop_why'])
                except Exception:
                    pass   # never fails a release
                x['release'].setdefault('repos', {})[rn] = repo_out[rn]
            x['release']['n'], x['release']['at'], x['release']['train'] = new_n, config.now(), TRAIN
            for sn in artifacts:
                if not x['services'].get(sn):
                    x['services'][sn] = {'status': 'down'}
                if x['services'][sn].get('status') != 'up':
                    x['services'][sn]['artifact'] = artifacts[sn]
                    x['services'][sn]['release'] = new_n
                    state.clear_start_backoff(x['services'][sn], f'release {new_n} staged')
            x['releases'] = (list(x.get('releases') or []) + [{'n': new_n, 'at': config.now(), 'train': TRAIN, 'changed': changed, 'notes': list(notes)}])[-20:]
        for i in list(mig_note):
            if results.get(i) and results[i].get('outcome') == 'live':
                results[i]['message'] = '; '.join(v for v in (results[i].get('message'), mig_note[i]) if v)
        for r in x['requests']:
            if r.get('id') in results:
                r['status'] = 'done'
                r['result'] = results[r['id']]
                r['result']['release'] = (new_n if changed else x['release'].get('n')) if results[r['id']].get('outcome') == 'live' else None
        x['train'] = None
    state.update_state(e, ch)
    if state.PREEMPTED:
        state.send_lease_notice(e, state.PREEMPTED, f"{state.DONE_WORD} done{f' (release {new_n})' if changed else ''}: re-run your checks; your lease continues")
    config.event(e, 'release', {'n': new_n if changed else None, 'train': TRAIN, 'changed': changed, 'results': results, 'notes': list(notes), 'phases': list(PHASES)})
    for n in notes:
        print(f'[{e}] {n}')
    done = f"release {new_n} ({', '.join(changed)})" if changed else 'no new release'
    print(f'{_hms()} [{e}] train {TRAIN} done: {done}')


def say(m):
    """Say: one stamped line to <env>-loop.log (loop + start workers share it)."""
    line = f'{_hms()} {m}\n'
    for _ in range(20):
        try:
            with open(SAY_LOG, 'a', encoding='utf-8') as fh:
                fh.write(line)
            return
        except OSError:
            time.sleep(0.05)


# ==== entry
def run_daemon(env, train='', start='', aot='', release=0, artifact=''):
    """Run train, service-start, AOT worker, or the main env loop daemon (logs under <logs>/<env>-loop.log / -train.log)."""
    global E, TRAIN, PHASES, SAY_LOG
    E, TRAIN, PHASES = env, train or '', []
    e = env
    SAY_LOG = config.log_file(e, 'loop')
    if train:
        for _ in range(20):
            if ((state.read_state(e).get('train') or {}).get('id')) == train:
                break
            time.sleep(0.25)
        tlog = config.log_file(e, 'train')
        out, errs = sys.stdout, sys.stderr
        try:
            sys.stdout, sys.stderr = _Tee(out, tlog), _Tee(errs, tlog)
            try:
                run_train()
            finally:
                sys.stdout, sys.stderr = out, errs
        except Exception as ex:
            why = str(ex)
            with open(tlog, 'a', encoding='utf-8') as fh:
                fh.write(f'[{e}] train {train} crashed: {why} {traceback.format_exc()}\n')
            try:   # never left stopped by the sync
                sys.stdout = sys.stderr = open(tlog, 'a', encoding='utf-8')
                try:
                    lane_standard.restart_tree_stopped(e)
                finally:
                    sys.stdout.close()
                    sys.stdout, sys.stderr = out, errs
            except Exception:
                sys.stdout, sys.stderr = out, errs
            if state.PREEMPTED:
                state.send_lease_notice(e, state.PREEMPTED, 'deploy ended without a release (train crashed): resume your checks; your lease continues')

            def ch(x):
                ids = list((x.get('train') or {}).get('requests') or [])
                for r in x['requests']:
                    if r.get('status') == 'in-train' and r.get('id') in ids:
                        r['status'], r['result'] = 'done', {'outcome': 'error', 'message': f'train crashed: {why}'}
                x['train'] = None
            state.update_state(e, ch)
        return
    if aot:   # AOT training worker: one run for one artifact, gated, off the loop and the start lock
        try:
            code.aot_train(e, config.svc(e, aot), artifact)
        except Exception as ex:
            say(f'aot training of {aot} failed: {_first(ex)}')
        return
    if start:   # start worker: one service start (RAM wait, lock, health) off the loop
        _start_worker(e, start, release, artifact)
        return
    _loop(e)


def _start_worker(e, name, release, artifact):
    s = config.svc(e, name)
    try:
        if procs.healthy(e, s):
            say(f'start of {name}: already up')

            def ch(z):
                if z['services'].get(name) and z['services'][name].get('status') != 'up':
                    z['services'][name]['status'] = 'up'
            state.update_state(e, ch)
        else:   # a restart counts only when one runs (backoff: 3 / 30 min), never an "already up"
            def ch(z):
                if not z['services'].get(name):
                    z['services'][name] = {'status': 'down'}
                z['services'][name]['restarts'] = [r for r in z['services'][name].get('restarts') or [] if r and _ago(r) < 30] + [config.now()]
            state.update_state(e, ch)
            sink, out, errs = _SaySink(), sys.stdout, sys.stderr
            sys.stdout = sys.stderr = sink
            try:
                procs.start_svc(e, s, int(release or 0), artifact or '', latest=True)
            finally:
                sys.stdout, sys.stderr = out, errs
                sink.close()
    except Exception as ex:
        why = _first(ex)
        say(f'start of {name} failed: {why}')

        def ch(z):
            z['services'].setdefault(name, {})
            z['services'][name]['status'], z['services'][name]['why'] = 'failed', why
        state.update_state(e, ch)


def _cfg_readable():
    f = kc.config_file()
    if not f or not osp.exists(f):
        return True
    try:
        json.loads(jsonio.read_text(f))
        return True
    except Exception:
        return False


# ==== env loop
def _loop(e):
    mx = _Mutex(f'kit-localenv-loop-{e}')
    if not mx.acquire():
        return
    pid = os.getpid()
    say(f'loop started (pid {pid})')
    cfg_at, reload = procs.get_loop_stamp(), False   # kit.local.json and the scripts as read at start
    quiet_since, tick, client_need, starters, misses, log_pos, fails, last_err = time.time(), 0, {}, {}, {}, {}, 0, None
    beat_at, ram_at = 0.0, 0.0
    chore_at = {'temp': datetime.datetime.min, 'pool': datetime.datetime.min, 'marks': datetime.datetime.min}
    try:
        while True:
            tick += 1
            busy, pressure = False, ''
            try:   # a failing tick is logged and retried with backoff; the controller keeps running
                beat = time.time() - beat_at >= 60

                def ch(x):
                    if x.get('train') and (x.get('loop') or {}).get('beat') and _ago(x['loop']['beat']) >= 3:
                        x['train']['phaseAt'] = config.now()   # asleep or a new loop: the stall clock restarts
                    state.prune(x, e)
                    if beat or not x.get('loop') or x['loop'].get('pid') != pid:   # a write only on change or once a minute
                        x['loop'] = {**state.mine(pid), 'beat': config.now()}
                state.update_state(e, ch)
                if beat:
                    beat_at = time.time()
                if time.time() - ram_at >= 60:
                    procs.add_ram_sample(_gate_avail_gb(_sys_mem()))
                    ram_at = time.time()
                st = state.read_state(e)
                # ---- config or env scripts edited: between trains a fresh loop takes over (all else stays)
                cfg_now = procs.get_loop_stamp()
                if not st.get('train') and cfg_now != cfg_at and _cfg_readable():   # a half-written file waits
                    say('kit.local.json or the env scripts changed: the loop restarts with them')
                    config.event(e, 'loop-reload', {'pid': pid})
                    reload = True
                    break

                # ---- trains: one worker takes all queued requests
                queued = [r for r in st['requests'] if r.get('status') == 'queued']
                rq = next((r for r in queued if r.get('kind') == 'restore'), None)
                queued = [rq] if rq else [r for r in queued if r.get('kind') != 'restore']   # a restore runs alone
                if not st.get('train') and queued:
                    tid = uuid.uuid4().hex[:6]
                    ids = [r.get('id') for r in queued]

                    def ch(x):
                        x['train'] = {'id': tid, 'pid': None, 'phase': 'starting', 'requests': ids, 'at': config.now(), 'blockServices': [], 'blockRepos': []}
                        for r in x['requests']:
                            if r.get('id') in ids:
                                r['status'] = 'in-train'
                    state.update_state(e, ch)
                    wp = procs.start_pwsh(['_daemon', '-Env', e, '-Train', tid], ENVY_DIR, f'_daemon -Env {e} -Train {tid}', config.log_file(e, f'train-{tid}'))

                    def ch(x):
                        if x.get('train') and x['train'].get('id') == tid:
                            m = state.mine(wp)
                            x['train']['pid'], x['train']['pstart'] = m['pid'], m['pstart']
                    state.update_state(e, ch)
                    what = '; '.join(f"{q.get('kind')} {q.get('branch') or ''}" for q in queued)
                    say(f'train {tid} started for {len(ids)} request(s): {what}')
                    for q in [q for q in queued if q.get('kind') == 'deploy' and q.get('at')]:   # queue waits teach Select-Lane's cold-lane threshold
                        _param_obs('localEnv.lanes.openAfterMinutes', _ago(q['at']))
                    st = state.read_state(e)

                # ---- demand; every 5th tick: client traffic, lease use, peak RAM, out-of-memory lines
                snap = _proc_snap()
                env_pids = [p for s in config.env_services(e) for p in (procs.svc_pids(e, s, st, snap) or [])]
                if tick % 5 == 1:
                    client_need, used = {}, {}
                    for s in [s for s in config.env_services(e) if config.managed(s) and _sv(st, s['name']).get('status') == 'up']:
                        x = _sv(st, s['name'])
                        if s.get('port') and state.client_pids(int(s['port']), env_pids, any_=True):
                            used[s['name']] = True
                            sup = st.get('suppress') or {}
                            suppressed = sup and s['name'] in (sup.get('services') or []) and _ago(sup.get('until')) < 0
                            if not suppressed and state.client_pids(int(s['port']), env_pids):
                                client_need[s['name']] = True
                        gb = procs.tree_gb(procs.svc_pids(e, s, st, snap), snap)
                        if gb > float(x.get('peakGB') or 0) + 0.05:
                            def ch(z, n=s['name'], gb=gb):
                                if z['services'].get(n):
                                    z['services'][n]['peakGB'] = gb
                            state.update_state(e, ch)
                        oom = procs.find_new_log_line(config.log_file(e, s['name']), config.OOM_PATTERN, log_pos)
                        if oom:
                            say(f"{s['name']} ran out of memory ({oom}): restarting it")
                            config.event(e, 'oom', {'service': s['name'], 'line': oom})
                            procs.stop_svc(e, s, f'out of memory: {oom}')

                            def ch(z, n=s['name']):
                                z['services'][n]['status'] = 'failed'
                            state.update_state(e, ch)
                    used_names = list(used)
                    if used_names:
                        def ch(z):
                            for l in z['leases'].values():
                                if not l.get('owner') and [n for n in config.closure(e, list(l.get('services') or [])) if n in used_names] and \
                                        not (l.get('lastTraffic') and _ago(l['lastTraffic']) * 60 < 60):
                                    l['lastUse'] = config.now()
                                    l['lastTraffic'] = l['lastUse']
                        state.update_state(e, ch)
                    st = state.read_state(e)
                need = {}

                def add_need(names, why):
                    for n in config.closure(e, list(names or [])):
                        need.setdefault(n, []).append(why)
                for a in st['leases']:
                    add_need((st['leases'][a] or {}).get('services'), f'lease:{a}')
                for a in st['holds']:
                    add_need((st['holds'][a] or {}).get('services'), f'hold:{a}')
                for n in client_need:
                    add_need([n], 'clients')
                block = list((st.get('train') or {}).get('blockServices') or [])
                need_names = list(need)

                def ch(z):   # reasons that ended
                    for n in list(z['services']):
                        if z['services'][n].get('need') and n not in need_names:
                            z['services'][n]['need'] = []
                state.update_state(e, ch)

                # ---- stop first: every service idle past its grace, or idle under pressure (dependents first, biggest first)
                pressure = procs.pressure()
                idle_block = state.get_idle_block(st, e)
                for _ in range(20):
                    idle = list(state.get_idle_services(e, st, need, idle_block, pressure) or [])
                    if not idle:
                        break
                    for s in (idle[:1] if pressure else idle):
                        why = state.idle_why(procs.grace_min(e, s), pressure)
                        say(f"stopping {s['name']}: {why}")
                        procs.stop_svc(e, s, why)
                    st = state.read_state(e)
                    if pressure:
                        break   # under pressure the biggest idle one per tick, then pressure is measured again

                # ---- start needed (a start worker each), restart crashes with backoff
                needs_build = False
                for s in [s for s in config.env_services(e) if config.managed(s)]:
                    n = s['name']
                    x = _svcs(st).get(n)
                    if not need.get(n):
                        continue
                    nw = list(need[n])
                    if not x or not x.get('lastNeed') or _ago(x['lastNeed']) * 60 >= 60 or ','.join(map(str, x.get('need') or [])) != ','.join(nw):
                        def ch(z, n=n, nw=nw):
                            z['services'].setdefault(n, {'status': 'down'})
                            z['services'][n]['lastNeed'], z['services'][n]['need'] = config.now(), nw
                        state.update_state(e, ch)
                    x = x or {}
                    if n in block:
                        continue
                    if state.owned(starters.get(n)):
                        continue   # its start worker runs
                    if procs.healthy(e, s):
                        misses[n] = 0
                        if x.get('status') != 'up':
                            def ch(z, n=n):
                                z['services'][n]['status'] = 'up'
                            state.update_state(e, ch)
                        continue
                    if x.get('status') == 'up' and state.owned(x):
                        misses[n] = misses.get(n, 0) + 1
                        if misses[n] < 3:
                            continue   # a busy service: 3 health misses in a row first
                    if not state.leased(need[n]):
                        continue
                    if x.get('status') == 'starting' and state.owned(x) and x.get('startedAt') and _ago(x['startedAt']) < procs.start_min(s):
                        continue
                    if x.get('status') == 'waiting' and x.get('waitPid') and proc.pid_alive(x['waitPid'], x.get('waitStart')):
                        continue   # a worker of an earlier controller waits for RAM
                    if [d for d in s.get('dependsOn') or [] if d and not procs.healthy(e, config.svc(e, d))]:
                        continue   # dependencies first
                    recent = [r for r in x.get('restarts') or [] if r and _ago(r) < 30]
                    if x.get('status') == 'failed' and len(recent) >= 3:
                        continue   # backoff: 3 tries / 30 min
                    if x.get('status') == 'failed' and ': config: ' in str(x.get('why') or '') and str(x.get('why') or '') == str(lane_standard.get_svc_config_error(e, s) or ''):
                        continue   # a config error: once, until the config changes
                    if s.get('repo') and (int(_rel(st).get('n') or 0) == 0 or (s.get('artifact') and not (x.get('artifact') and osp.exists(x['artifact'])))):
                        needs_build = True
                        continue
                    wpid = procs.start_pwsh(['_daemon', '-Env', e, '-Start', n, '-Release', str(int(_rel(st).get('n') or 0)), '-Artifact', str(x.get('artifact') or '')],
                                            ENVY_DIR, f'_daemon -Env {e} -Start {n}', config.log_file(e, f'start-{n}'))
                    starters[n] = state.mine(wpid)
                    say(f"start of {n}: worker pid {starters[n]['pid']}")
                    st = state.read_state(e)
                if needs_build and not st.get('train') and not [r for r in st['requests'] if r.get('status') not in ('done', 'deferred')]:
                    rid = uuid.uuid4().hex[:8]

                    def ch(z):
                        z['requests'] = list(z['requests']) + [{'id': rid, 'kind': 'refresh', 'agent': 'controller', 'at': config.now(), 'status': 'queued'}]
                    state.update_state(e, ch)
                    say('queued a refresh: a needed service has no build yet')

                for k in list(procs.db_chores(e, st, chore_at) or []):
                    say(k)

                # ---- exit when idle
                st = state.read_state(e)
                busy = bool(st.get('train') or [r for r in st['requests'] if r.get('status') not in ('done', 'deferred')] or st['leases'] or st['holds']
                            or [v for v in starters.values() if state.owned(v)]
                            or [s for s in config.env_services(e) if config.managed(s) and _sv(st, s['name']).get('status') in ('up', 'starting')])
                if busy:
                    quiet_since = time.time()
                elif (time.time() - quiet_since) / 60 >= config.LOOP_EXIT_M:
                    if hasattr(db_presets, 'run_db_pool') and not db.db_svc_down(e):
                        try:
                            for k in list(db_presets.run_db_pool(e, now=True) or []):
                                say(k)
                        except Exception:
                            pass
                    say('idle: loop exits')
                    break
            except Exception as ex:
                fails += 1
                m = _first(ex)
                if m != last_err:
                    say(f"tick {tick} failed ({fails} in a row, retrying): {ex} {traceback.format_exc().strip()}")
                    last_err = m
                if fails >= 30:
                    say('loop gives up after 30 failed ticks in a row (the next request starts it again)')
                    break
                time.sleep(min(60.0, 3 * math.pow(2, min(fails, 5))))
                continue
            fails, last_err = 0, None
            _wait_file_change(state.state_file(e), 3 if busy or pressure else 15)   # idle: 15 s, a request wakes it
    except Exception as ex:
        say(f'loop crashed: {ex} {traceback.format_exc().strip()}')
    finally:
        def ch(x):
            if x.get('loop') and x['loop'].get('pid') == pid:
                x['loop'] = None
        try:
            state.update_state(e, ch)
        finally:
            mx.release()
            if reload:   # after the mutex: the new loop owns it
                procs.start_pwsh(['_daemon', '-Env', e], ENVY_DIR, f'_daemon -Env {e}', config.log_file(e, 'loop'))
