"""envy daemon: background env loop, train worker, start worker, and AOT worker.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L18-53 small helpers · L56-113 _kit stand-ins · L116-772 train worker · L775-970 restore and record · L973-1414 entry"""
import contextlib, datetime, json, math, os, sys, time, traceback, types, uuid
import os.path as osp

from _kit import clock, config as kc, gate, jsonio, params, paths, proc, os_
from _kit.fmt import first_line
from envy.lib import config, state, code, db, procs, shared_builds, db_presets, lane_standard, kitlib

ENVY_DIR = osp.dirname(osp.dirname(osp.abspath(__file__)))   # $PSScriptRoot: workers start here
E = ''
TRAIN = ''
PHASES = []   # the release event's phases: where a train's minutes went
SAY_LOG = ''


# ---- small helpers: state and timing accessors
def _hms():
    return time.strftime('%H:%M:%S')


def _ago(at):
    v = clock.minutes_since(at)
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


# ---- train worker: phases, keys, run_train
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
    c = _train_plan(e, st, reqs)
    t = {'repo_out': c.repo_out, 'artifacts': c.artifacts, 'new_n': c.new_n, 'notes': c.notes, 'mig_note': c.mig_note, 'results': c.results, 'reqs': reqs, 'drop_why': c.drop_why}
    if not c.affected:
        record_train(t)
        return
    if not _train_code_leases(c):
        return run_train()
    for rn in c.affected:
        _train_repo(c, rn)
    _train_take_out_failed(c)
    _train_switch_plan(c)
    _train_mig_notes(c)
    _train_db_steps(c)
    _train_mig_checks(c)
    _train_switch_over(c)
    _train_smoke(c)
    _train_cascade_guard(c)
    if c.flag['fallback']:
        fbn = db.restore_fallback(e)
        if fbn:
            c.notes.append(fbn)
    record_train(t)


def _train_plan(e, st, reqs):
    """The train's working state: live and wanted layers per repo, the affected repos, the request results and the release number."""
    c = types.SimpleNamespace(e=e, st=st, reqs=reqs, own=_uniq(r.get('agent') for r in reqs if r.get('agent')), env_repos=config.env_repos(e))
    c.results = {r['id']: {'outcome': 'live', 'message': ''} for r in reqs}
    c.notes, c.mig_note, c.drop_why = [], {}, {}   # drop_why: "<repo>|<branch>" -> why Sync-Repo dropped it
    c.cur, c.want = {}, {}
    for rn in c.env_repos:
        c.cur[rn] = state.layers(st, rn)
        c.want[rn] = list(c.cur[rn])
    c.affected, c.by_branch = [], {}
    shared_builds.JAVA_INC_FULL = False
    c.marks_on = db.marks_on(e)
    c.drops = {}   # repo -> the drop requests that took a layer out of it
    for r in reqs:
        _train_request_layers(c, r)
    c.new_n = int(_rel(st).get('n') or 0) + 1
    c.tag = f'r{c.new_n}-{TRAIN}'
    c.repo_out, c.artifacts, c.new_layers, c.no_switch, c.skipped_repos = {}, {}, {}, [], []   # no_switch: services whose inputs did not change keep running
    c.ok = []
    return c


def _train_request_layers(c, r):
    """One request's effect on the wanted layers: a deploy adds or replaces its branch, a drop removes it, a refresh touches every repo."""
    want, affected = c.want, c.affected
    kind = r.get('kind')
    if kind == 'deploy':
        for rn in list((r.get('shas') or {}).keys()):
            l = {'branch': r.get('branch'), 'agent': r.get('agent'), 'sha': r['shas'][rn], 'at': r.get('at'), 'migrations': bool((r.get('migrations') or {}).get(rn)),
                 'request': r.get('id')}
            if l['migrations']:
                c.mig_note[r['id']] = f"{rn} MIGRATIONS: they change the shared DB{' (the release mark keeps what their DDL destroys: restore -Release undoes them)' if c.marks_on else ''}"
            want[rn] = [x for x in want.get(rn, []) if x.get('branch') != r.get('branch')] + [l]
            c.drops[rn] = [q['id'] for q in c.reqs if q['id'] in (c.drops.get(rn) or []) and q.get('branch') != r.get('branch')]   # dropped, then deployed again: the deploy decides
            c.cur.setdefault(rn, [])
            if rn not in affected:
                affected.append(rn)
            c.by_branch[f"{rn}|{r.get('branch')}"] = r['id']
    elif kind == 'drop':
        for rn in c.env_repos:
            if r.get('branch') in [x.get('branch') for x in want[rn]]:
                want[rn] = [x for x in want[rn] if x.get('branch') != r.get('branch')]
                if r.get('branch') in [x.get('branch') for x in c.cur[rn]]:   # only a live layer can stay
                    c.drops.setdefault(rn, []).append(r.get('id'))
                if rn not in affected:
                    affected.append(rn)
    elif kind == 'refresh':
        if r.get('agent') != 'controller':
            shared_builds.JAVA_INC_FULL = True   # a person's refresh: javaIncremental builds run clean and full
        for rn in c.env_repos:
            if rn not in affected:
                affected.append(rn)


def _train_code_leases(c):
    """Wait for the leases on the services the code change touches, then stop adopted ones; False when late requests joined (start over)."""
    e, st, affected = c.e, c.st, c.affected
    c.svcs = svcs = config.env_services(e)
    live_svcs = [s['name'] for s in svcs if s.get('repo') and not s.get('artifact') and config.repo_of(e, s) in affected]
    adopted = [s['name'] for s in svcs if s.get('artifact') and config.repo_of(e, s) in affected and _sv(st, s['name']).get('status') == 'up'
               and not _sv(st, s['name']).get('artifact')]
    code_svcs = _uniq(live_svcs + adopted)
    c.code_block = _uniq(code_svcs + list(config.dependents(e, code_svcs) or []))
    phase('waiting for leases (code)', c.code_block, affected)
    state.wait_leases(e, c.code_block, list(affected), c.own)
    if shared_builds.join_late_requests(e, TRAIN):
        return False
    for n in adopted:
        print(f'[{e}] {n} runs from its build output (started before run-from-copy): stopping it for the build')
        procs.stop_svc(e, config.svc(e, n), 'rebuilt: restarts from a staged copy')
    phase('merging and building', c.code_block, affected)
    return True


def _train_repo(c, rn):
    """Sync one repo to its wanted layers and build it: unchanged code or inputs skip the build, a failed build drops its culprits."""
    e, st, r = c.e, c.st, c.env_repos[rn]
    prev_keys = _keys(c.cur[rn])

    def is_new(l):
        return key(l) not in prev_keys
    # warm lane (owner 2026-11-25): unchanged layers, no refresh -> stays on its live target commit; a target move alone rebuilds nothing
    pin_base = shared_builds.get_train_pin_base(st, rn, _keys(c.want[rn]), prev_keys, [q.get('kind') for q in c.reqs])
    res = code.sync_repo(e, r, list(c.want[rn]), base=pin_base) if pin_base else code.sync_repo(e, r, list(c.want[rn]))
    want = list(c.want[rn])
    for _ in range(len(want) + 1):   # a new version that does not merge: the live one stays, here as in the other repos; that one can push out the next new version
        _train_dropped(c, rn, res, is_new)
        lost = [(d.get('layer') or {}).get('branch') for d in res.get('dropped') or [] if is_new(d.get('layer') or {}) and not str(d.get('why')).startswith('merged into')]
        old = {l.get('branch'): l for l in c.cur[rn] if l.get('branch') in lost}
        if not old:
            break
        want = [old.get(l.get('branch'), l) for l in want if l.get('branch') in old or l.get('branch') not in lost]
        want.sort(key=lambda l: len(prev_keys) if is_new(l) else prev_keys.index(key(l)))   # the live ones first, in their live order: a new version pushes none out
        res = code.sync_repo(e, r, list(want), base=pin_base) if pin_base else code.sync_repo(e, r, list(want))
    kept = list(res.get('kept') or [])
    target_sha = res.get('targetSha')
    missing = [s for s in c.svcs if s.get('artifact') and config.repo_of(e, s) == rn and not shared_builds.test_release_artifact(s, _sv(st, s['name']).get('artifact'))]
    if _train_unchanged(c, rn, kept, prev_keys, target_sha, missing, pin_base) or _train_same_inputs(c, rn, kept, is_new, target_sha, missing):
        return
    kept = _train_build(c, rn, kept, is_new)
    if kept is None:
        return
    c.new_layers[rn] = [l for l in kept if is_new(l)]
    c.artifacts.update(code.stage_artifacts(e, rn, c.tag) or {})
    c.repo_out[rn] = {'target': r.get('target'), 'targetSha': target_sha, 'layers': list(kept)}
    c.ok.append(rn)


def _train_dropped(c, rn, res, is_new):
    """Layers the sync dropped: a new one refuses its request, a live one becomes a note (with its migrations' way back)."""
    for d in res.get('dropped') or []:
        dl = d.get('layer') or {}
        rid = c.by_branch.get(f"{rn}|{dl.get('branch')}")
        c.drop_why.setdefault(f"{rn}|{dl.get('branch')}", d.get('why'))
        if rid and is_new(dl):
            c.results[rid] = {'outcome': 'refused', 'message': f"{rn} : {d.get('why')}"}
        else:
            mig = ''
            if dl.get('migrations'):
                mig = ' - the DB keeps its migrations' + (f" (restore -Release {dl.get('since')} undoes them)" if c.marks_on and dl.get('since') else '')
            c.notes.append(f"dropped layer {dl.get('branch')} ({dl.get('agent')}) from {rn} : {d.get('why')}{mig}")


def _train_unchanged(c, rn, kept, prev_keys, target_sha, missing, pin_base):
    """Same target commit and layers as the live release: no build, its requests are 'already live'."""
    st = c.st
    live = _rel_repo(st, rn)
    if not (int(_rel(st).get('n') or 0) > 0 and live and live.get('targetSha') == target_sha and not missing and '|'.join(_keys(kept)) == '|'.join(prev_keys)):
        return False
    pin = f"; kept on {str(pin_base)[:9]}, not the moved {c.env_repos[rn].get('target')}: refresh moves it" if pin_base else ''
    print(f'[{c.e}] {rn} unchanged (same target commit and layers{pin}): no build')
    for l in kept:
        if l.get('request') and (c.results.get(l['request']) or {}).get('outcome') == 'live':
            c.results[l['request']]['message'] = 'already live'
    return True


def _train_same_inputs(c, rn, kept, is_new, target_sha, missing):
    """Every service of the repo has unchanged inputs and no new migrations: the running release is this code (no build, no restart)."""
    e, st = c.e, c.st
    repo_svcs = [s for s in c.svcs if config.managed(s) and config.repo_of(e, s) == rn]
    same = list(shared_builds.get_same_inputs(e, rn, st) or []) if int(_rel(st).get('n') or 0) > 0 and not missing else []
    if not (repo_svcs and len(same) == len(repo_svcs) and not [l for l in kept if is_new(l) and l.get('migrations')]):
        return False
    print(f"[{e}] {rn} : inputs of {', '.join(same)} unchanged (services[].inputs): no build, no restart")
    config.event(e, 'build-skip', {'repo': rn, 'services': same})
    for l in kept:
        if l.get('request') and (c.results.get(l['request']) or {}).get('outcome') == 'live':
            c.results[l['request']]['message'] = f"inputs of {', '.join(same)} unchanged: no restart"
    c.new_layers[rn] = [l for l in kept if is_new(l)]
    c.repo_out[rn] = {'target': c.env_repos[rn].get('target'), 'targetSha': target_sha, 'layers': list(kept)}
    c.ok.append(rn)
    c.no_switch += same
    c.skipped_repos.append(rn)
    return True


def _train_build(c, rn, kept, is_new):
    """Build the repo (a failed build finds its culprits); the layers that build, or None: a kill or no good build keeps the running release."""
    e = c.e
    err = code.build_repo(e, rn)
    if _killed() and 'STOP' not in _killed():
        err = code.build_repo(e, rn)
    bst = {'err': err, 'kept': kept}   # kept: the layer set a kill reports
    try:
        if _killed():
            raise RuntimeError(err)
        if err:
            return _train_culprits(c, rn, is_new, bst)
    except RuntimeError as ex:
        if not str(ex).lower().startswith('killed:'):
            raise
        shared_builds.set_killed_build(str(ex), bst['kept'], is_new, c.reqs, c.cur, rn, c.results)
        code.sync_repo(e, c.env_repos[rn], list(c.cur[rn]), no_fetch=True)
        return None
    return kept


def _mix(base, new):
    """The base layers with the new ones on top; a new version replaces its branch's old one."""
    return [l for l in base if l.get('branch') not in [x.get('branch') for x in new]] + list(new)


def _train_culprits(c, rn, is_new, bst):
    """A failed build: the target + live layers must build, then each pass drops one culprit; the layers that build, or None."""
    e, r, results, notes = c.e, c.env_repos[rn], c.results, c.notes
    base = [l for l in bst['kept'] if not is_new(l)]
    cands = [l for l in bst['kept'] if is_new(l)]
    base += [l for l in c.cur[rn] if l.get('branch') in [x.get('branch') for x in cands]]   # the live version of a branch deployed again

    def try_(set_):
        code.sync_repo(e, r, list(set_), no_fetch=True)
        bst['err'] = code.build_repo(e, rn)
        if _killed():
            raise RuntimeError(bst['err'])
        return not bst['err']
    phase(f'build failed in {rn} : finding the culprit among {len(cands)} new layer(s)', c.code_block, c.affected)
    again = [l for l in cands if l.get('branch') in [x.get('branch') for x in c.cur[rn]]]
    good = bool(cands) and try_(base)
    base_err = bst['err']
    if cands and not good and again and try_(_mix(base, again)):   # the live version is what breaks, its new one repairs it
        good, base, cands = True, _mix(base, again), [l for l in cands if l not in again]
    if not good:
        bst['err'] = base_err   # the live layers' own error, not the one of the new versions tried on top
        for l in cands:
            if l.get('request'):
                results[l['request']] = {'outcome': 'rejected', 'message': f"{rn} : the target + the layers already live do not build either: {bst['err']}"}
        notes.append(f"{rn} does not build on its target + current layers: kept the running release ({bst['err']})")
        cur_br = [x.get('branch') for x in c.cur[rn]]
        for q in [q for q in c.reqs if q.get('kind') == 'drop' and q.get('branch') in cur_br]:
            results[q['id']] = {'outcome': 'failed', 'message': f"{rn} does not build without it either: the layer stays ({bst['err']})"}
        code.sync_repo(e, r, list(c.cur[rn]), no_fetch=True)   # worktree back on the live code
        return None
    kept = _mix(base, _train_bisect(c, rn, base, cands, try_, bst))
    bst['kept'] = kept
    code.sync_repo(e, r, kept, no_fetch=True)
    err = code.build_repo(e, rn)
    if _killed():
        raise RuntimeError(err)
    if err:
        notes.append(f'{rn} still does not build after removing culprits: kept the running release ({err})')
        for l in [l for l in kept if is_new(l)]:
            if l.get('request'):
                results[l['request']] = {'outcome': 'rejected', 'message': f'{rn} : {err}'}
        code.sync_repo(e, r, list(c.cur[rn]), no_fetch=True)
        return None
    return kept


def _train_bisect(c, rn, base, cands, try_, bst):
    """Bisect the new layers: each pass rejects the first one whose addition breaks the build; the candidates left."""
    for _ in range(len(cands)):   # each pass drops one culprit
        if not cands or try_(_mix(base, cands)):
            break
        lo, hi, fail_log = 1, len(cands), bst['err']
        while lo < hi:
            mid = (lo + hi) // 2
            if try_(_mix(base, cands[:mid])):
                lo = mid + 1
            else:
                hi, fail_log = mid, bst['err']
        bad = cands[lo - 1]
        if bad.get('request'):
            c.results[bad['request']] = {'outcome': 'rejected', 'message': f'{rn} : the build fails with this branch (and passes without it): {fail_log}'}
        print(f"[{c.e}] culprit in {rn} : {bad.get('branch')} ({bad.get('agent')})")
        cands = [x for x in cands if key(x) != key(bad)]
    return cands


def _train_take_out_failed(c):
    """A request that failed in one repo leaves the others too: those repos rebuild without its layers (a skipped repo only drops them)."""
    e, ok, repo_out, artifacts, new_layers = c.e, c.ok, c.repo_out, c.artifacts, c.new_layers

    def left():
        for i, q in enumerate(c.reqs):   # dropped, then deployed again, and that deploy failed: the live version stays, so the drop did not happen
            if q.get('kind') == 'drop' and c.results[q['id']].get('outcome') == 'live' and [d for d in c.reqs[i + 1:] if d.get('kind') == 'deploy' and d.get('branch') == q.get('branch')
                                                                                         and c.results[d['id']].get('outcome') != 'live'] and [l for x in c.cur.values() for l in x if l.get('branch') == q.get('branch')]:
                c.results[q['id']] = {'outcome': 'failed', 'message': 'its new version failed: the live layer stays'}
        failed = [k for k, v in c.results.items() if v.get('outcome') != 'live']
        back = lambda x: [k for k in c.drops.get(x) or [] if k in failed]
        return failed, next((x for x in ok if back(x) or [l for l in repo_out[x]['layers'] if l.get('request') in failed]), None)
    for rn in [x for x in c.drops if x in c.affected and x not in ok]:   # it kept its running release: the dropped layer is still in it
        for k in c.drops[rn]:
            if c.results[k].get('outcome') == 'live':
                c.results[k] = {'outcome': 'failed', 'message': f'{rn} kept its running release: the layer stays'}
    for _ in range((len(ok) + 1) ** 2):   # a repo whose rebuild fails here fails its other requests: again, until no failed layer is left
        failed, rn = left()
        if not rn:
            return
        gone = [k for k in c.drops.get(rn) or [] if k in failed]   # a failed drop: its layer comes back, at its old place
        c.drops[rn] = [k for k in c.drops.get(rn) or [] if k not in gone]
        have = [l for l in repo_out[rn]['layers'] if l.get('request') not in failed]
        br = [q.get('branch') for q in c.reqs if q['id'] in gone] + [l.get('branch') for l in repo_out[rn]['layers'] if l.get('request') in failed]   # a failed new version: the live one comes back
        cur = [l.get('branch') for l in c.cur[rn]]
        keep = sorted([l for l in c.cur[rn] if l.get('branch') in br] + have, key=lambda l: cur.index(l['branch']) if l.get('branch') in cur else len(cur))
        print(f'[{e}] {rn} : taking out layers whose request failed in another repo')
        code.sync_repo(e, c.env_repos[rn], keep, no_fetch=True)
        if rn in c.skipped_repos:   # skipped (inputs unchanged): fewer layers, still no build
            repo_out[rn]['layers'] = keep
            new_layers[rn] = [l for l in new_layers.get(rn) or [] if l.get('request') not in failed]
            continue
        err = code.build_repo(e, rn)
        if err:
            ok.remove(rn)
            repo_out.pop(rn, None)
            for s in [s for s in list(artifacts) if config.repo_of(e, config.svc(e, s)) == rn]:
                artifacts.pop(s, None)
            c.notes.append(f'{rn} : rebuild without the failed requests failed, kept the running release ({err})')
            for l in new_layers.pop(rn, None) or []:
                if (c.results.get(l.get('request')) or {}).get('outcome') == 'live':
                    c.results[l['request']] = {'outcome': 'rejected', 'message': f'{rn} : rebuild without the failed requests failed: {err}'}
            for k in c.drops.get(rn) or []:
                if c.results[k].get('outcome') == 'live':
                    c.results[k] = {'outcome': 'failed', 'message': f'{rn} : rebuild without the failed requests failed, the layer stays: {err}'}
            code.sync_repo(e, c.env_repos[rn], list(c.cur[rn]), no_fetch=True)
            continue
        repo_out[rn]['layers'] = keep
        new_layers[rn] = [l for l in new_layers.get(rn) or [] if l.get('request') not in failed]
        for k, v in (code.stage_artifacts(e, rn, c.tag) or {}).items():
            artifacts[k] = v
            c.no_switch = [x for x in c.no_switch if x != k]


def _train_switch_plan(c):
    """The services that switch over (up ones, a tree-stopped one, a down one a lease needs) and the leases they wait for."""
    e, ok = c.e, c.ok
    lane_standard.restart_tree_stopped(e, keep=[x for x in ok if x not in c.skipped_repos])   # the sync stopped them, no switch-over starts them: back before smoke checks
    c.st2 = st2 = state.read_state(e)
    # up services switch over; a down one a lease needs starts on the new release here too (verified now, rolled back on failure)
    wanted = _uniq(n for l in list(st2['leases'].values()) + list(st2['holds'].values()) for n in config.closure(e, [x for x in (l or {}).get('services') or [] if x]))
    ts = _tree_stopped()
    c.switch = switch = [s for s in c.svcs if config.repo_of(e, s) in ok and s['name'] not in c.no_switch and config.managed(s) and not (s.get('hot') and not s.get('artifact'))
                         and (_sv(st2, s['name']).get('status') == 'up' or s['name'] in ts or (s.get('artifact') and s['name'] in wanted))]
    c.verify_down = [s['name'] for s in switch if _sv(st2, s['name']).get('status') != 'up']
    switch_names = [s['name'] for s in switch if s['name'] not in c.verify_down]   # leases wait only for what runs
    c.block = _uniq(switch_names + list(config.dependents(e, switch_names) or []))
    if switch:
        phase('waiting for leases (switch-over)', c.block, c.affected)
        state.wait_leases(e, c.block, [], c.own)
    kept = st2.get('prevSvc') or {}   # a run that died in its switch-over: the row already names its unchecked build
    c.prev_svc = {s['name']: {**_sv(st2, s['name']), **(kept.get(s['name']) or {})} for s in switch}
    was = {n: {'release': p.get('release'), 'artifact': p.get('artifact')} for n, p in c.prev_svc.items()}
    if was:
        state.update_state(e, lambda x: x.update(prevSvc={**kept, **was}))   # until the release is recorded or rolled back
    c.flag = {'restored': False, 'reverted': [], 'fallback': False}
    c.kept_repos, c.rel_mark = [], None


def _train_mig_notes(c):
    """Migration layers that leave a repo keep their DB changes; the repos this release migrates (no marks: no way back)."""
    e, ok = c.e, c.ok

    def undo(l):
        return f" (envy.py restore -Env {e} -Release {l.get('since')} undoes it)" if c.marks_on and l.get('since') else ''
    for rn in list(ok):
        keep_keys = _keys(c.repo_out[rn]['layers'])
        for l in [l for l in c.cur[rn] if l.get('migrations') and key(l) not in keep_keys]:
            c.notes.append(f"migration layer {l.get('branch')} left {rn} : the DB keeps its changes{undo(l)}")
    c.mig_repos = [rn for rn in ok if code.release_migrates(c.env_repos[rn], _rel_repo(c.st, rn).get('targetSha'), c.repo_out[rn].get('targetSha'), c.new_layers.get(rn))]
    if c.mig_repos and not c.marks_on:
        c.notes.append(f"migrations in {', '.join(c.mig_repos)} change the shared DB: no marks (an engine with marks: binlog or snapshot), no way back")


def _train_rollback(c, repos, why):
    """Take repos out of the release, with every repo their requests also changed (half a change never stays live): the requests roll
    back, migrations restore the DB to the release mark, the previous code restarts."""
    e, ok = c.e, c.ok
    restore = c.rel_mark and not c.flag['restored']
    sel = []
    for x in repos:
        if x in ok and x not in sel:
            sel.append(x)
    live = {l.get('branch') for x in c.cur.values() for l in x}
    pair = {d['id']: q['id'] for i, q in enumerate(c.reqs) if q.get('kind') == 'drop' and q.get('branch') in live for d in c.reqs[i + 1:] if d.get('kind') == 'deploy' and d.get('branch') == q.get('branch')}
    ids = lambda x: {l['request'] for l in c.new_layers.get(x) or [] if l.get('request')} | set(c.drops.get(x) or [])
    reqs_of = lambda x: ids(x) | {pair[k] for k in ids(x) if k in pair}   # dropped, then deployed again: both go back, the live version runs on
    for rn in sel:   # grows while it runs: a repo taken in brings its own requests
        more = [x for x in ok if reqs_of(x) & reqs_of(rn)] + (list(c.mig_repos) if restore and rn in c.mig_repos else [])
        sel += [x for x in dict.fromkeys(more) if x in ok and x not in sel]
    for rn in sel:
        print(f'[{e}] rolling back {rn} : {why}')
        for k in reqs_of(rn):
            c.results[k] = {'outcome': 'rolled back', 'message': why}
        if rn in c.kept_repos:
            c.kept_repos[:] = [x for x in c.kept_repos if x != rn]
            c.notes.append(f'{rn} is rolled back after all: its request failed in another repo')
        c.repo_out.pop(rn, None)
        if rn in ok:
            ok.remove(rn)
        for s in [s for s in list(c.artifacts) if config.repo_of(e, config.svc(e, s)) == rn]:
            c.artifacts.pop(s, None)
    rsvcs = sorted([s for s in c.switch if config.repo_of(e, s) in sel], key=lambda s: len(config.closure(e, [s['name']])))   # a dependency before what needs it, in one repo too
    if restore and [x for x in sel if x in c.mig_repos]:
        _train_restore_mark(c, rsvcs)
    names = {rn: [s['name'] for s in rsvcs if config.repo_of(e, s) == rn] for rn in sel}
    needs = {rn: {config.repo_of(e, s) for s in c.svcs if s['name'] in config.closure(e, names[rn])} for rn in sel}
    while sel:   # a dependency first: a dependent's start would start it on the copy that was rolled back
        rn = next((x for x in sel if not needs[x] & set(sel) - {x}), sel[0])
        sel.remove(rn)
        _train_restart_previous(c, rn, [s for s in rsvcs if s['name'] in names[rn]])


def _train_restore_mark(c, rsvcs):
    """Stop the rolled-back services and restore the DB to the release mark (its slices and row flashback)."""
    e, rel_mark = c.e, c.rel_mark
    for s in rsvcs:
        procs.stop_svc(e, s, 'rollback: DB restore')
    began = False
    try:
        rm = db.find_mark(state.read_state(e), rel_mark, 0)   # raises for one never taken (its DB was down)
        sch = list(db.get_mark_scopes(e, rm))
        rp = shared_builds.get_restore_plan(e, rm, sch)
        if rp.get('refused'):
            err = f"the restore plan refuses it: {'; '.join(list(rp['refused'])[:3])}"
        else:
            try:   # state.prune: a worker that dies here raises the alarm
                phase(f"restore to {rel_mark}: {len(rp.get('steps') or [])} structure step(s), roll back of the release", c.block, c.affected)
            except Exception as ex:   # the restore still runs
                c.notes.append(f'the restore phase was not saved: {first_line(ex)}')
            began = True
            err = db.restore_db(e, rm, sch, rp)
    except Exception as ex:
        err = first_line(ex)
    c.notes.append(f"db restore to mark {rel_mark} FAILED, the DB keeps the migrations' changes: {err}" if err else
                   f'db restored to mark {rel_mark} (structure from its slices, rows by flashback)')

    def alarm(x):
        old = x.get('halfRestored') or {}
        if not err and old.get('mark') == rel_mark:
            x['halfRestored'] = None
        elif err and not old:   # an older one stands: nothing has repaired its DB
            x['halfRestored'] = {'mark': rel_mark, 'at': config.now(), 'why': f'roll back of the release: {err}'}
    try:
        if not err or began and 'the DB is unchanged' not in str(err):   # a restore that never began left a whole DB: the note says so
            state.update_state(e, alarm)
        if began:
            phase('switching over: back to the previous release', c.block, c.affected)
    except Exception as ex:   # the previous release still starts
        c.notes.append(f'the half-restored alarm was not saved: {first_line(ex)}')
    if not err:   # what the restore left as it is
        c.notes += list(db.SCOPE_WARN) + [str(w) for w in rp.get('warnings') or []]
    c.flag['restored'] = True
    c.flag['fallback'] = not err and bool(list(getattr(db, 'RESTORE_FALLBACK', []) or []))


def _train_restart_previous(c, rn, rs):
    """Restart a rolled-back repo's services on the previous release: its staged copy, or the live code rebuilt."""
    e, notes, prev_svc = c.e, c.notes, c.prev_svc
    no_copy = [s for s in rs if s.get('artifact') and not ((prev_svc.get(s['name']) or {}).get('artifact') and osp.exists(prev_svc[s['name']]['artifact']))]
    prev_art = {}
    synced = [s for s in rs if not s.get('artifact')] or c.env_repos[rn].get('live') or no_copy
    if synced:
        code.sync_repo(e, c.env_repos[rn], list(c.cur[rn]), no_fetch=True)
        berr = code.build_repo(e, rn)
        if berr:
            notes.append(f'rollback build of {rn} failed: {berr}')
        elif no_copy:
            prev_art = code.stage_artifacts(e, rn, f"r{_rel(c.st).get('n')}-rb{TRAIN}") or {}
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
            def ch(z, s=s, art=art, p=p):   # a failed restart never leaves the rolled-back copy or release for the next lease
                (z.get('prevSvc') or {}).pop(s['name'], None)
                z['services'].setdefault(s['name'], {})['release'] = int(p.get('release') or 0)
                if art:
                    z['services'][s['name']]['artifact'] = art
            state.update_state(e, ch)
            procs.start_svc(e, s, int(p.get('release') or 0), art or '')
        except Exception as ex:
            notes.append(f"rollback of {s['name']} failed too: {first_line(ex)}")
    if not synced:   # its tasks run in this tree
        try:
            code.sync_repo(e, c.env_repos[rn], list(c.cur[rn]), no_fetch=True)
        except Exception as ex:
            notes.append(f'{rn}: the env worktree still holds the rolled-back code: {first_line(ex)}')


def _train_db_steps(c):
    """The DB up for marks and checks, then the release mark (the DB before this release's code runs)."""
    if c.ok and (c.marks_on or c.mig_repos):
        phase('db up for the release marks and checks', c.block, c.affected)
        try:
            procs.ensure_db_up(c.e, c.new_n)
        except Exception as ex:
            c.notes.append(f"db service did not start for the release's DB steps: {first_line(ex)}")
    if c.ok and c.marks_on:   # the DB before this release's code first runs: restore -Release / a rollback come back here
        _train_release_mark(c)


def _train_release_mark(c):
    """Mark release-<n>, tag it in the migration tool (opt-in) and slice the tables the migrations touch."""
    e, new_n, notes = c.e, c.new_n, c.notes
    c.mark_ran = next((m for m in state.read_state(e).get('marks') or [] if m.get('name') == f'release-{new_n}' and m.get('ran')), None)
    code_ = dict(_rel(c.st2).get('repos') or {})
    code_.update(c.repo_out)
    try:
        c.rel_mark = db.new_mark(e, f'release-{new_n}', 'release', code_, new_n)
    except Exception as ex:
        notes.append(f'mark release-{new_n} failed (no restore point): {first_line(ex)}')
        c.rel_mark = None
    if c.rel_mark and c.mark_ran and c.mark_ran.get('lost'):   # before the migrations run
        notes.append(f"mark {c.rel_mark} no longer holds {', '.join(c.mark_ran['lost'])} (restored to an older mark since): no way back for it from this release; take an owner mark first")
        kitlib.warn(f'[{e}] {notes[-1]}')
    if c.rel_mark and c.mig_repos and not c.mark_ran and code.test_mig_tool_rollback(e):   # opt-in tool rollback: its tag
        te = code.mig_tag_rollback(e, 'tag', f'release-{new_n}')
        if te:
            notes.append(f'{code.get_mig_tool(e)} tag release-{new_n} failed (restore -UseToolRollback cannot use it): {te}')
    if c.rel_mark and c.mig_repos:
        _train_slices(c)


def _train_slices(c):
    """Slice the tables the migrations touch into the release mark (a restore past their DDL needs them)."""
    e, env_repos, rel_mark = c.e, c.env_repos, c.rel_mark
    phase(f"slices before the migrations of {', '.join(c.mig_repos)}", c.block, c.affected)
    try:
        by = {}
        for rn in c.mig_repos:
            old = _rel_repo(c.st, rn).get('targetSha')
            head = proc.git(env_repos[rn].get('wt'), 'rev-parse', 'HEAD', timeout=60).out.strip()   # param-ok: hang bound
            by[rn] = code.get_mig_touched(e, rn, str(old) if old else f"origin/{env_repos[rn].get('target')}", head)
        if c.mark_ran:   # the tables are past the migrations now: a copy made here would pass for the one before them
            have = list((c.mark_ran.get('slices') or {}).get('tables') or [])
            late = _uniq(i.get('table') for v in by.values() for i in v.get('items') or [] if i.get('table') not in have)
            c.notes.append(f"mark {rel_mark} kept: this release ran on the DB at {c.mark_ran['ran']} and never went live; a restore goes back to before that run"
                           + (f"; no copy of {', '.join(late)}: a restore past their DDL is not exact" if late else ''))
            return
        sl = code.save_slices(e, rel_mark, by)
        vias = ', '.join(_uniq((v or {}).get('via') for v in by.values()))
        unk = list(sl.get('unknown') or [])
        unk_t = f"; tables not found in {', '.join(unk)}: a restore past their DDL is refused (seed restores the data)" if unk else ''
        c.notes.append(f"mark {rel_mark}: {len(list(sl.get('tables') or []))} touched table(s) sliced ({round(float(sl.get('bytes') or 0) / 1024)} KB; via {vias}){unk_t}")
    except Exception as ex:
        c.notes.append(f"slices for {rel_mark} failed: a restore past this release's DDL is refused ({first_line(ex)})")


def _train_mig_checks(c):
    """Before the switch-over: reset checksums of edited changeSets and run restore.after for the migrated repos."""
    e = c.e
    mig_live = [x for x in c.ok if x in c.mig_repos]
    if not mig_live:   # a layer's changeSet above the target's newest: a "latest changeSet" marker would skip it
        return
    phase(f"migration checks before the switch-over ({', '.join(mig_live)})", c.block, c.affected)
    if c.rel_mark:
        db.set_mark_ran(e, c.rel_mark)
    sub = {rn: c.new_layers[rn] for rn in c.new_layers if rn in mig_live}
    try:
        reset = list(code.reset_edited_checksums(e, c.env_repos, c.cur, sub) or [])
    except Exception as ex:
        reset = [f'checksum reset failed: {first_line(ex)}']
    for n in reset + list(code.restore_after(e, f'release-{c.new_n}', migrations=True, purge=bool(c.rel_mark)) or []):
        c.notes.append(n)
        with open(config.log_file(e, 'migrations'), 'a', encoding='utf-8') as fh:
            fh.write(f'== {config.now()} {n}\n')


def _train_switch_over(c):
    """Start each switching service on the new release: a failure rolls its repo back, a down dependency keeps the release stopped."""
    e, new_n, artifacts = c.e, c.new_n, c.artifacts
    phase('switching over', c.block, c.affected)
    for s in c.switch:
        rn = config.repo_of(e, s)
        if rn not in c.ok:
            continue
        if s['name'] not in c.verify_down and _sv(state.read_state(e), s['name']).get('status') != 'up':
            print(f"[{e}] {s['name']} stopped idle while the train waited: it starts on release {new_n} at its next lease")
            continue
        try:
            procs.start_svc(e, s, new_n, artifacts.get(s['name']) or '')
        except Exception as ex:
            sw = first_line(ex)
            if ': dependency down: ' not in sw:
                _train_rollback(c, [rn], f"{s['name']} did not come up with it: {sw}")
                continue
            # not the code: the release stays, the service waits stopped; the loop starts it once its dependency is up
            def ch(z, s=s):
                z['services'].setdefault(s['name'], {})
                z['services'][s['name']]['release'] = new_n
                if artifacts.get(s['name']):
                    z['services'][s['name']]['artifact'] = artifacts[s['name']]
            state.update_state(e, ch)
            procs.stop_svc(e, s, f'waits for its dependency: {sw}')
            c.notes.append(f"{s['name']} kept release {new_n} but is not up ({sw}): it starts when its dependency is up (no rollback)")
            c.kept_repos.append(rn)


def _train_smoke(c):
    """The env's smoke checks after a switch-over: a failure rolls back every repo not waiting for a dependency."""
    if not (c.switch and c.ok and (config.get_env_cfg(c.e) or {}).get('smoke')):
        return
    phase('smoke checks', c.block, c.affected)
    sf = db.test_smoke(c.e)
    if sf:
        rb = [x for x in c.ok if x not in c.kept_repos]
        if rb:
            _train_rollback(c, rb, f'smoke check failed: {sf}')
        if c.kept_repos:
            c.notes.append(f"smoke check failed with {', '.join(c.kept_repos)} waiting for a dependency (kept): {sf}")


def _train_cascade_guard(c):
    """Migrations may add or change cascading foreign keys: re-install the cascade guard."""
    if not (c.mig_repos and c.marks_on and db_presets.test_cascade_guard(c.e)):
        return
    try:
        g = db_presets.install_db_guard(c.e) or {}
        if g.get('installed') or g.get('removed'):
            c.notes.append(f"cascade guard after the migrations: {g.get('installed')} trigger(s) installed, {g.get('removed')} removed")
    except Exception as ex:
        c.notes.append(f'cascade guard re-install failed (a restore past a cascading delete seeds the child tables): {first_line(ex)}')


# ---- restore and record: run_restore, record_train, say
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
            refuse(first_line(ex))
            return
        for w in list(getattr(db, 'SCOPE_WARN', []) or []):
            notes.append(w)
    phase(f"restore to {m.get('name')}: plan")
    try:
        procs.ensure_db_up(e, int(_rel(st).get('n') or 0))
    except Exception as ex:
        refuse(f'the db service did not start: {first_line(ex)}')
        return
    try:
        plan = shared_builds.get_restore_plan(e, m, schemas)
    except Exception as ex:
        refuse(f'plan failed: {first_line(ex)}')
        return
    if plan.get('refused'):
        refuse('; '.join(list(plan['refused'])[:3]))
        return
    all_ = [s['name'] for s in config.env_services(e) if config.managed(s)]
    holders = [k for k in st['leases'] if k != req.get('agent') and not k.startswith(f"{req.get('agent')}/task")]
    if holders:
        state.send_lease_notice(e, holders, f"restore of {e} to mark {m.get('name')} starting: pause your checks; resume after 'restore done'")
        state.PREEMPTED = holders
    phase(f"restore to {m.get('name')}: code", all_, list(env_repos))
    for rn in list(env_repos):
        mr = (m.get('repos') or {}).get(rn)
        live = _rel_repo(st, rn)
        if not mr or (live and str(live.get('targetSha')) == str(mr.get('targetSha')) and '|'.join(_keys(live.get('layers'))) == '|'.join(_keys(mr.get('layers')))):
            continue   # not deployed then, or the same code
        try:
            res = code.sync_repo(e, env_repos[rn], [x for x in mr.get('layers') or [] if x], base=str(mr.get('targetSha')))
        except Exception as ex:
            repo_out[rn] = {}   # back() puts it on the live code again
            refuse(f'the code of the mark was not merged in {rn}: {first_line(ex)}')
            return
        for d in res.get('dropped') or []:
            notes.append(f"{rn} : layer {(d.get('layer') or {}).get('branch')} of the mark left out: {d.get('why')}")
        repo_out[rn] = {'target': env_repos[rn].get('target'), 'targetSha': res.get('targetSha'), 'layers': list(res.get('kept') or [])}
        err = code.build_repo(e, rn)
        if err:
            refuse(f"the code of mark {m.get('name')} does not build in {rn} : {err}")
            return
        artifacts.update(code.stage_artifacts(e, rn, tag) or {})
    ts = _tree_stopped()
    stop = [s for s in config.env_services(e) if s.get('repo') and config.managed(s) and (procs.running(e, s) or s['name'] in ts)]
    stop.reverse()   # dependents first
    phase(f"restore to {m.get('name')}: stopping {', '.join(s['name'] for s in stop)}", all_, list(env_repos))
    for s in stop:
        procs.stop_svc(e, s, f"restore to {m.get('name')}")
    phase(f"restore to {m.get('name')}: {len(plan.get('steps') or []) + len(plan.get('drops') or []) + len(plan.get('renames') or [])} structure step(s), {plan.get('statements')} row change(s)",
          all_, list(env_repos))
    try:
        procs.ensure_db_up(e, int(_rel(st).get('n') or 0))   # it may have gone down during the build
        p2 = shared_builds.get_restore_plan(e, m, schemas)   # writers stopped: the end position is final
    except Exception as ex:
        p2 = {'refused': [first_line(ex)]}
    if p2.get('refused'):
        why = '; '.join(list(p2['refused'])[:3])
        err = f'plan after stopping the writers: {why}; the DB is unchanged by the kit'
    else:
        plan = p2
        try:
            err = db.restore_db(e, m, schemas, plan, use_tool=bool(req.get('useTool')))
        except Exception as ex:
            err = f'restore crashed part way (the DB is half-restored): {first_line(ex)}'
    if err and 'the DB is unchanged' in str(err):
        back()   # the live code runs on the unchanged DB again

    if 'the DB is unchanged' not in str(err):   # else it repaired nothing: a standing alarm stays
        state.update_state(e, lambda x: x.update(halfRestored={'mark': m.get('name'), 'at': config.now(), 'why': err} if err else None))   # status + supervise ACT until a restore passes
    stop.reverse()
    for s in stop:
        art = artifacts.get(s['name']) or _sv(state.read_state(e), s['name']).get('artifact')
        try:
            rel = new_n if repo_out.get(config.repo_of(e, s)) else int(_sv(state.read_state(e), s['name']).get('release') or 0)
            procs.start_svc(e, s, rel, art or '')
        except Exception as ex:
            notes.append(f"{s['name']} did not come up after the restore: {first_line(ex)}")
    sf = db.test_smoke(e) if stop and (config.get_env_cfg(e) or {}).get('smoke') else None
    if sf:
        notes.append(f'smoke check failed after the restore: {sf}')
    fbn = db.restore_fallback(e) if not err else None
    if fbn:
        notes.append(fbn)
    reg = code.get_registry_scope(e)
    for n in [] if err else list(code.restore_after(e, m.get('name'), purge=not reg or reg in schemas) or []):   # a failed restore: no orphan deletes, no marker resets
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
            for s in [s for s in config.env_services(e) if config.repo_of(e, s) in changed]:   # recorded: its build is the one to go back to
                (x.get('prevSvc') or {}).pop(s['name'], None)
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


# ---- entry: run_daemon, start workers, the loop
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
            say(f'aot training of {aot} failed: {first_line(ex)}')
        return
    if start:   # start worker: one service start (RAM wait, lock, health) off the loop
        _start_worker(e, start, release, artifact)
        return
    _loop(e)


def _still_needed(e, name):
    """Raises NotNeeded when no lease or hold asks for the service, or for one that depends on it, any more (a down, an unhold, a release), or while a restore runs."""
    st = state.read_state(e)
    if not [l for l in [*st['leases'].values(), *st['holds'].values()] if name in config.closure(e, [x for x in (l or {}).get('services') or [] if x])]:
        raise procs.NotNeeded(f'[{e}] {name}: no lease or hold needs it any more, not started')
    t = st.get('train') or {}
    if str(t.get('phase') or '').startswith('restore to ') and name in (t.get('blockServices') or []):   # it would write into the DB being restored
        raise procs.NotNeeded(f'[{e}] {name}: a restore runs, not started (the loop starts it after)')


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
                procs.start_svc(e, s, int(release or 0), artifact or '', latest=True, needed=lambda: _still_needed(e, name))
            finally:
                sys.stdout, sys.stderr = out, errs
                sink.close()
    except Exception as ex:
        why, off = first_line(ex), isinstance(ex, procs.NotNeeded)
        say(f"start of {name} {'called off' if off else 'failed'}: {why}")

        def ch(z):
            v = z['services'].setdefault(name, {})
            if off:   # no try of the service
                v['restarts'] = list(v.get('restarts') or [])[:-1]
                if v.get('status') in ('up', 'starting') and state.owned(v):   # another start brought it up: its idle grace ends it
                    return
            v['status'], v['why'] = 'down' if off else 'failed', why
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
    mx = kitlib.NamedLock(f'kit-localenv-loop-{e}', osp.join(paths.kit_path('tmp', create=True), f'kit-localenv-loop-{e}.lock'))
    if not mx.acquire():
        return
    pid = os.getpid()
    say(f'loop started (pid {pid})')
    lp = types.SimpleNamespace(pid=pid, cfg_at=procs.get_loop_stamp(), reload=False,   # kit.local.json and the scripts as read at start
                               quiet_since=time.time(), tick=0, client_need={}, starters={}, misses={}, log_pos={}, fails=0, last_err=None, beat_at=0.0, ram_at=0.0,
                               chore_at={'temp': datetime.datetime.min, 'pool': datetime.datetime.min, 'marks': datetime.datetime.min})
    try:
        while True:   # write-ok: update_state skips an unchanged state; loop.beat once a minute; a state-file change wakes it
            lp.tick += 1
            try:   # a failing tick is logged and retried with backoff; the controller keeps running
                wait = _loop_tick(e, lp)
            except Exception as ex:
                if _loop_tick_failed(lp, ex):
                    break
                continue
            if wait is None:
                break
            lp.fails, lp.last_err = 0, None
            _wait_file_change(state.state_file(e), wait)   # idle: 15 s, a request wakes it
    except Exception as ex:
        say(f'loop crashed: {ex} {traceback.format_exc().strip()}')
    finally:
        _loop_end(e, lp, mx)


def _loop_tick(e, lp):
    """One tick: beat, reload check, trains, demand, idle stops, starts, chores; the seconds to wait, or None when the loop ends."""
    _loop_beat(e, lp)
    st = state.read_state(e)
    # ---- config or env scripts edited: between trains a fresh loop takes over (all else stays)
    cfg_now = procs.get_loop_stamp()
    if not st.get('train') and cfg_now != lp.cfg_at and _cfg_readable():   # a half-written file waits
        say('kit.local.json or the env scripts changed: the loop restarts with them')
        config.event(e, 'loop-reload', {'pid': lp.pid})
        lp.reload = True
        return None
    st = _loop_train(e, st)
    st = _loop_demand(e, lp, st)
    need, block = _loop_need(e, lp, st)
    pressure = procs.pressure()
    st = _loop_stop_idle(e, st, need, pressure)
    st, needs_build = _loop_start_needed(e, lp, st, need, block)
    if needs_build:
        _loop_queue_refresh(e, st, needs_build)
    for k in list(procs.db_chores(e, st, lp.chore_at) or []):
        say(k)
    # ---- exit when idle
    st = state.read_state(e)
    busy = bool(st.get('train') or [r for r in st['requests'] if r.get('status') not in ('done', 'deferred')] or st['leases'] or st['holds']
                or [v for v in lp.starters.values() if state.owned(v)]
                or [s for s in config.env_services(e) if config.managed(s) and _sv(st, s['name']).get('status') in ('up', 'starting')])
    if busy:
        lp.quiet_since = time.time()
    elif (time.time() - lp.quiet_since) / 60 >= config.LOOP_EXIT_M:
        if hasattr(db_presets, 'run_db_pool') and not db.db_svc_down(e):
            try:
                for k in kc.to_list(db_presets.run_db_pool(e, now=True)):
                    say(k)
            except Exception:
                pass
        say('idle: loop exits')
        return None
    return 3 if busy or pressure else 15


def _loop_tick_failed(lp, ex):
    """A failed tick: logged once per distinct error, backoff up to 60 s; True after 30 in a row (the loop gives up)."""
    lp.fails += 1
    m = first_line(ex)
    if m != lp.last_err:
        say(f"tick {lp.tick} failed ({lp.fails} in a row, retrying): {ex} {traceback.format_exc().strip()}")
        lp.last_err = m
    if lp.fails >= 30:
        say('loop gives up after 30 failed ticks in a row (the next request starts it again)')
        return True
    time.sleep(min(60.0, 3 * math.pow(2, min(lp.fails, 5))))
    return False


def _loop_beat(e, lp):
    """The loop's beat (once a minute or a new pid), the stall clock of a train after a sleep, and a RAM sample once a minute."""
    pid = lp.pid
    beat = time.time() - lp.beat_at >= 60

    def ch(x):
        if x.get('train') and (x.get('loop') or {}).get('beat') and _ago(x['loop']['beat']) >= 3:
            x['train']['phaseAt'] = config.now()   # asleep or a new loop: the stall clock restarts
        state.prune(x, e)
        if beat or not x.get('loop') or x['loop'].get('pid') != pid:   # a write only on change or once a minute
            x['loop'] = {**state.mine(pid), 'beat': config.now()}
    state.update_state(e, ch)
    if beat:
        lp.beat_at = time.time()
    if time.time() - lp.ram_at >= 60:
        procs.add_ram_sample(gate.ram_avail_gb(gate.sys_mem()))   # the learned floor is RAM's
        lp.ram_at = time.time()


def _loop_train(e, st):
    """No train running and requests queued: one train worker takes them all (a restore runs alone); the state after."""
    queued = [r for r in st['requests'] if r.get('status') == 'queued']
    rq = next((r for r in queued if r.get('kind') == 'restore'), None)
    queued = [rq] if rq else [r for r in queued if r.get('kind') != 'restore']   # a restore runs alone
    if st.get('train') or not queued:
        return st
    tid = uuid.uuid4().hex[:6]
    ids = [r.get('id') for r in queued]

    def ch(x):
        if [h for h in x['holds'].values() if h.get('tenant') and not h.get('migrating')]:   # a tenant import or drop writes the DB: the queue waits for its end
            return
        x['train'] = {'id': tid, 'pid': None, 'phase': 'starting', 'requests': ids, 'at': config.now(), 'blockServices': [], 'blockRepos': []}
        for r in x['requests']:
            if r.get('id') in ids:
                r['status'] = 'in-train'
    state.update_state(e, ch)
    st = state.read_state(e)
    if (st.get('train') or {}).get('id') != tid:
        return st
    wp = procs.start_pwsh(['_daemon', '-Env', e, '-Train', tid], ENVY_DIR, f'_daemon -Env {e} -Train {tid}', config.log_file(e, f'train-{tid}'))

    def ch2(x):
        if x.get('train') and x['train'].get('id') == tid:
            m = state.mine(wp)
            x['train']['pid'], x['train']['pstart'] = m['pid'], m['pstart']
    state.update_state(e, ch2)
    what = '; '.join(f"{q.get('kind')} {q.get('branch') or ''}" for q in queued)
    say(f'train {tid} started for {len(ids)} request(s): {what}')
    for q in [q for q in queued if q.get('kind') == 'deploy' and q.get('at')]:   # queue waits teach Select-Lane's cold-lane threshold
        params.add_obs('localEnv.lanes.openAfterMinutes', _ago(q['at']))
    return state.read_state(e)


def _loop_demand(e, lp, st):
    """Every 5th tick: client traffic, lease use, peak RAM and out-of-memory lines of the up services; the state after."""
    if lp.tick % 5 != 1:
        return st
    snap = os_.proc_snap()
    env_pids = [p for s in config.env_services(e) for p in (procs.svc_pids(e, s, st, snap) or [])]
    lp.client_need, used = {}, {}
    for s in [s for s in config.env_services(e) if config.managed(s) and _sv(st, s['name']).get('status') == 'up']:
        _loop_sample(e, lp, st, s, snap, env_pids, used)
    used_names = list(used)
    if used_names:
        def ch(z):
            waited = set((z.get('train') or {}).get('blockServices') or [])   # traffic (an idle pool) never holds a lease the train waits on
            for l in z['leases'].values():
                held = config.closure(e, list(l.get('services') or []))
                if not l.get('owner') and not waited.intersection(held) and [n for n in held if n in used_names] and \
                        not (l.get('lastTraffic') and _ago(l['lastTraffic']) * 60 < 60):
                    l['lastUse'] = config.now()
                    l['lastTraffic'] = l['lastUse']
        state.update_state(e, ch)
    return state.read_state(e)


def _loop_sample(e, lp, st, s, snap, env_pids, used):
    """One up service: its port's clients (used, needed unless suppressed), its peak RAM, a new out-of-memory line (restart)."""
    x = _sv(st, s['name'])
    if s.get('port') and state.client_pids(int(s['port']), env_pids, any_=True):
        used[s['name']] = True
        sup = st.get('suppress') or {}
        suppressed = sup and s['name'] in (sup.get('services') or []) and _ago(sup.get('until')) < 0
        if not suppressed and state.client_pids(int(s['port']), env_pids):
            lp.client_need[s['name']] = True
    gb = procs.tree_gb(procs.svc_pids(e, s, st, snap), snap)
    if gb > float(x.get('peakGB') or 0) + 0.05:
        def ch(z, n=s['name'], gb=gb):
            if z['services'].get(n):
                z['services'][n]['peakGB'] = gb
        state.update_state(e, ch)
    oom = procs.find_new_log_line(config.log_file(e, s['name']), config.OOM_PATTERN, lp.log_pos)
    if oom:
        say(f"{s['name']} ran out of memory ({oom}): restarting it")
        config.event(e, 'oom', {'service': s['name'], 'line': oom})
        procs.stop_svc(e, s, f'out of memory: {oom}')

        def ch2(z, n=s['name']):
            z['services'][n]['status'] = 'failed'
        state.update_state(e, ch2)


def _loop_need(e, lp, st):
    """(need: service -> reasons from leases, holds and clients; the services the train blocks); ended reasons are cleared."""
    need = {}

    def add_need(names, why):
        for n in config.closure(e, list(names or [])):
            need.setdefault(n, []).append(why)
    for a in st['leases']:
        add_need((st['leases'][a] or {}).get('services'), f'lease:{a}')
    for a in st['holds']:
        add_need((st['holds'][a] or {}).get('services'), f'hold:{a}')
    for n in lp.client_need:
        add_need([n], 'clients')
    block = list((st.get('train') or {}).get('blockServices') or [])
    need_names = list(need)

    def ch(z):   # reasons that ended
        for n in list(z['services']):
            if z['services'][n].get('need') and n not in need_names:
                z['services'][n]['need'] = []
    state.update_state(e, ch)
    return need, block


def _loop_stop_idle(e, st, need, pressure):
    """Stop every service idle past its grace, or under pressure the biggest idle one (dependents first); the state after."""
    idle_block = state.get_idle_block(st, e)
    for _ in range(20):
        idle = list(state.get_idle_services(e, st, need, idle_block, pressure) or [])
        if not idle:
            break
        for s in (idle[:1] if pressure else idle):
            now = state.read_state(e)   # a stop takes long: somebody may have been given it since
            taken = [l for k in ('leases', 'holds') for l in now.get(k, {}).values() if s['name'] in config.closure(e, list((l or {}).get('services') or []))]
            if taken:
                idle_block = [*(idle_block or []), s['name']]
                continue
            why = state.idle_why(procs.grace_min(e, s), pressure)
            say(f"stopping {s['name']}: {why}")
            procs.stop_svc(e, s, why)
        st = state.read_state(e)
        if pressure:
            break   # under pressure the biggest idle one per tick, then pressure is measured again
    return st


def _loop_start_needed(e, lp, st, need, block):
    """A start worker for each needed service that is down (crashes restart with backoff); (the state after, a service needs a build)."""
    needs_build = []
    for s in [s for s in config.env_services(e) if config.managed(s)]:
        n = s['name']
        x = _svcs(st).get(n)
        if not need.get(n):
            continue
        x = _loop_need_mark(e, x, n, list(need[n]))
        go = _loop_start_gate(e, lp, st, s, x, need[n], block)
        needs_build += [n] if go == 'build' else []
        if go != 'start':
            continue
        wpid = procs.start_pwsh(['_daemon', '-Env', e, '-Start', n, '-Release', str(int(_rel(st).get('n') or 0)), '-Artifact', str(x.get('artifact') or '')],
                                ENVY_DIR, f'_daemon -Env {e} -Start {n}', config.log_file(e, f'start-{n}'))
        lp.starters[n] = state.mine(wpid)
        say(f"start of {n}: worker pid {lp.starters[n]['pid']}")
        st = state.read_state(e)
    return st, needs_build


def _loop_need_mark(e, x, n, nw):
    """Stamp the service's need reasons (a write once a minute or on a change); its state, {} when it has none."""
    if not x or not x.get('lastNeed') or _ago(x['lastNeed']) * 60 >= 60 or ','.join(map(str, x.get('need') or [])) != ','.join(nw):
        def ch(z):
            z['services'].setdefault(n, {'status': 'down'})
            z['services'][n]['lastNeed'], z['services'][n]['need'] = config.now(), nw
        state.update_state(e, ch)
    return x or {}


def _loop_start_gate(e, lp, st, s, x, nw, block):
    """'start' a needed service, 'build' when it has no build yet, or 'skip' (blocked, starting, healthy, backoff, dependencies down)."""
    n = s['name']
    if n in block:
        return 'skip'
    if state.owned(lp.starters.get(n)):
        return 'skip'   # its start worker runs
    if procs.healthy(e, s):
        lp.misses[n] = 0
        if x.get('status') != 'up':
            def ch(z):
                z['services'][n]['status'] = 'up'
            state.update_state(e, ch)
        return 'skip'
    if x.get('status') == 'up' and state.owned(x):
        lp.misses[n] = lp.misses.get(n, 0) + 1
        if lp.misses[n] < 3:
            return 'skip'   # a busy service: 3 health misses in a row first
    if not state.leased(nw):
        return 'skip'
    if x.get('status') == 'starting' and state.owned(x) and x.get('startedAt') and _ago(x['startedAt']) < procs.start_min(s):
        return 'skip'
    if x.get('status') == 'waiting' and x.get('waitPid') and proc.pid_alive(x['waitPid'], x.get('waitStart')):
        return 'skip'   # a worker of an earlier controller waits for RAM
    if [d for d in s.get('dependsOn') or [] if d and not procs.healthy(e, config.svc(e, d))]:
        return 'skip'   # dependencies first
    recent = [r for r in x.get('restarts') or [] if r and _ago(r) < 30]
    if x.get('status') == 'failed' and len(recent) >= 3:
        return 'skip'   # backoff: 3 tries / 30 min
    if x.get('status') == 'failed' and ': config: ' in str(x.get('why') or '') and str(x.get('why') or '') == str(lane_standard.get_svc_config_error(e, s) or ''):
        return 'skip'   # a config error: once, until the config changes
    if s.get('repo') and (int(_rel(st).get('n') or 0) == 0 or (s.get('artifact') and not (x.get('artifact') and osp.exists(x['artifact'])))):
        return 'build'
    return 'start'


def _loop_queue_refresh(e, st, names=()):
    """A needed service has no build yet and nothing is queued or running: queue a controller refresh."""
    if st.get('train') or [r for r in st['requests'] if r.get('status') not in ('done', 'deferred')]:
        return
    last, names = st.get('refreshFor') or {}, sorted(names)
    if names and last.get('names') == names and _ago(last.get('at')) < 30:
        return   # its build failed: again in 30 min, a deploy or `refresh` builds at once
    rid = uuid.uuid4().hex[:8]

    def ch(z):
        z['requests'] = list(z['requests']) + [{'id': rid, 'kind': 'refresh', 'agent': 'controller', 'at': config.now(), 'status': 'queued'}]
        z['refreshFor'] = {'names': names, 'at': config.now()}
    state.update_state(e, ch)
    say('queued a refresh: a needed service has no build yet')


def _loop_end(e, lp, mx):
    """Clear this loop's state entry, release the mutex, and start the new loop after a reload."""
    def ch(x):
        if x.get('loop') and x['loop'].get('pid') == lp.pid:
            x['loop'] = None
    try:
        state.update_state(e, ch)
    finally:
        with contextlib.suppress(Exception):
            mx.release()
            mx.close()
        if lp.reload:   # after the mutex: the new loop owns it
            procs.start_pwsh(['_daemon', '-Env', e], ENVY_DIR, f'_daemon -Env {e}', config.log_file(e, 'loop'))
