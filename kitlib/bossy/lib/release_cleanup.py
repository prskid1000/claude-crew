"""Release and cleanup: release (every lease of an agent: builds, slots, phones, envs, seats, browsers; idempotent) and the
idle-resource cleanup hooks (leases, locks, agent dirs, task files, scratch trees). Cleanup hooks take ctx (now, dry_run,
actions list, gone(path, why), old(path, hours)). Moved from supervise_resources.py (re-exported there).
Usage: imported by supervise_resources (_MOVED), bossy.lib.hooks and bossy.py release; no CLI of its own. Exit codes: none (library).

Sections: L18-119 release · L122-300 cleanup"""
import datetime, glob, json, os, re
import os.path as osp

from _kit import config, gate, jsonio, leases, locks, log, os_, params, paths, proc
from _kit.clock import parse as _dt
from bossy.lib import util
from bossy.lib.supervise_resources import (
    UTC, _browser_sweep, _has_playwright, _json_files, _ledger_entries, _min, _norm_path, _p, flag, kit_cmd, land_line,
    local_env_status, lock_state, resource_rows, run_cmd, sweep_procs)


# ---- release: every lease of an agent (release, board leave, workflows after each stage); idempotent
def agent_builds(agent, dirs=(), queue=False, but=()):
    """Find live gated builds (queue: the builds waiting at the gate) for `agent` ('*' matches all) via gate holder or worktree path; but: worktrees of the same name in another run."""
    def inside(p, dirs=dirs):
        p = _norm_path(p) if p else ''
        return bool(p) and any(w and (p == _norm_path(w) or p.startswith(_norm_path(w) + '/')) for w in dirs)   # kitty-1 never matches kitty-10
    return [t for t in _ledger_entries(queue) if agent == '*' or inside(t.get('dir')) or t.get('owner') == agent and not inside(t.get('dir'), but)]


def stop_agent_builds(agent, reason, dirs=(), but=()):
    """Kill live gated builds and gate waiters matching `agent` and annotate each with `reason`."""
    out = []
    for t in agent_builds(agent, dirs, True, but) + agent_builds(agent, dirs, but=but):   # the queue first: a waiter that starts meanwhile is in the second list
        if not proc.pid_alive(int(t['pid'])):
            continue
        f = t.pop('_file')
        t['reclaimed'] = reason
        jsonio.write_atomic(f, json.dumps(t, indent=2))
        proc.kill_tree(int(t['pid']))
        out.append(f"{t.get('owner')} build: stopped {t.get('kind')} (pid {t['pid']})")
    return out


def release_agent(agents, reason='agent finished', session='', keep=()):
    """Release every resource lease held by each named agent (phone, slot, env, gpu, seat, builds, land queue, tabs, stale log holds); keep: kinds ('slot', 'env') left held."""
    agents = config.split_list(agents if isinstance(agents, (list, tuple)) else [agents])
    if not agents:
        from _kit import cli
        cli.stop('usage: bossy.py release -Agent <id>[,<id>] [-Reason <why>]')

    def sub(name, a):
        r = run_cmd(name, a, 180)
        lines = [x.strip() for x in re.split(r'\r?\n', f'{r.out} {r.err}') if x.strip()]
        if r.code:
            return f"FAILED {' | '.join(lines[-4:])[:400]}"   # the last line alone was a bare 'env:' (its cause sat a line above)
        return (lines or [''])[-1]
    out = []
    from bossy.lib import land_train
    with leases.lease_reason(reason):
        envs = []
        lfs = glob.glob(osp.join(glob.escape(paths.kit_path('localenv')), '*.json'))
        if any(any(f'"{a}"' in (jsonio.read_text(f) or '') for a in agents) for f in lfs):
            envs = local_env_status()
        tabs = [v for o in _json_files(paths.kit_path('sessions'), 'tabs-*.json') for k, v in o.items() if k != '_file' and isinstance(v, dict) and v.get('agent')]
        has_pw = _has_playwright()
        for a in agents:
            n = 0
            phones = lambda: [p for p in _json_files(paths.kit_path('phones')) if isinstance(p, dict)]
            slots = lambda: [s for s in _json_files(paths.kit_path('wt-slots')) if isinstance(s, dict) and s.get('slot') and s.get('agent') == a]   # lanes.json there is a list
            if kit_cmd('swarm') and any(p.get('agent') == a for p in phones()):
                out.append(f"{a} phone: {sub('swarm', ['release', '-Agent', a])}")
                n += 1
            if 'slot' not in keep and [s for s in slots() if not s.get('parked')]:   # WIP commit or parked: never lost
                out.append(f"{a} slot: {sub('dev', ['wt', 'release', '-Agent', a, '-Reason', reason] + (['-Session', session] if session else []))}")
                n += 1
            for ev in ([] if 'env' in keep else envs):
                if any(l.get('agent') == a for l in ev.get('leases') or []):
                    out.append(f"{a} env: {sub('local', ['release', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(h.get('who') == a for h in ev.get('holds') or []):
                    out.append(f"{a} env: {sub('local', ['unhold', '-Env', ev['env'], '-Agent', a])}")
                    n += 1
                if any(l and l.get('agent') == a for r in ev.get('repos') or [] for l in r.get('layers') or []):
                    out.append(f"{a} env: {sub('local', ['drop', '-Env', ev['env'], '-Agent', a, '-Note', reason])}")
                    n += 1
            g0 = sum(1 for l in (gate.gpu_state() or {}).get('leases') or [] if l.get('holder') == a)
            if g0:
                gate.remove_gpu(holder=a)
                out.append(f'{a} gpu: {g0} lease(s) released')
                n += 1
            # a QA seat ('test:T1@<run>'): pokey releases it
            if any(s.get('agent') == a for s in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats'))):
                out.append(f"{a} seat: {sub('qa', ['seat', 'release', '-Agent', a])}")
                n += 1
            but = [w for b in _json_files(paths.kit_path('board')) if isinstance(b, dict) and session and b.get('agent') == a and b.get('session') != session
                   and b.get('status') != 'left' and util.holder_alive(b) is not False for w in b.get('worktrees') or []]   # the same name at work in another run
            for x in stop_agent_builds(a, reason, but=but):
                out.append(x)
                n += 1
            if any(e.get('agent') == a and (not session or e.get('session') == session) for e in land_line(lock_state())):
                land_train.update_land('release', a, session)
                out.append(f'{a} land: left the kit landing queue')
                n += 1
            mine_tabs = [t for t in tabs if t.get('agent') == a]
            swept = False
            if mine_tabs and has_pw:
                r = _browser_sweep(a, 120)
                out.append(f"{a} tabs: {r.out.strip() or '0'} closed" if r.code == 0 else f'{a} tabs: sweep failed (exit {r.code})')
                n += 1
                swept = True
            # a hold only the leases log still has: kinds whose stores were checked above and hold nothing of a
            kinds = ([] if 'env' in keep else ['env', 'env-layer']) + ['gpu'] + (['tab'] if swept or not mine_tabs else []) + ([] if slots() or 'slot' in keep else ['slot']) + ([] if any(p.get('agent') == a for p in phones()) else ['lane']) \
                + ([] if any(e.get('agent') == a for e in land_line(lock_state())) else ['land'])
            lo = [x for x in resource_rows(util.now() - datetime.timedelta(hours=_p('supervise.windowHours'))) if x['key'].split('|')[0] in kinds and a in x['agents']]
            for x in lo:
                xk, xn = x['key'].split('|', 1)
                leases.write_lease_log('release', xk, xn, {'agent': a}, f'{reason} (no store held it: log row closed)')
            if lo:
                out.append(f"{a}: {len(lo)} stale log hold(s) closed: {', '.join(x['resource'] for x in lo)}")
            elif not n:
                out.append(f'{a}: no lease held')
    return out


# ---- cleanup: idle resources (ctx: now, dry_run, actions, gone(path, why), old(path, hours))
def _cn(ctx):
    return getattr(ctx, 'now', None) or util.now()


def tab_held(key):
    """True when a live process holds a tab of login key in the shared tab file or in that of any run's own folder: one login has one port, so they share its browser."""
    name, work = osp.join(osp.relpath(paths.kit_path('sessions'), paths.kit_path('runtime')), f"tabs-{key.replace('|', '__')}.json"), glob.escape(paths.kit_path('work'))
    files = [osp.join(paths.kit_path('runtime'), name)] + [f for d in ('*', '*/*', '*/*/*') for f in glob.glob(osp.join(work, d, glob.escape(name)))]
    return any(isinstance(v, dict) and v.get('pid') and proc.pid_alive(v['pid']) for t in map(jsonio.read_json, files) if isinstance(t, dict) for v in t.values())


def cleanup_resources(ctx):
    """Clean up holderless test browsers, idle/surplus browser profiles, idle daemons and broken kit test slots."""
    from _kit import test_slots
    test_slots.prune(ctx.gone, dry_run=ctx.dry_run)
    now = _cn(ctx)
    profiles = paths.kit_path('chrome-profiles')
    rx = re.compile(r'(?i)^(chrome|msedge|chromium(-browser)?|chrome-headless-shell|headless_shell|google chrome|microsoft edge|firefox|MiniBrowser|WebKitWebProcess)(\.exe)?$')
    chromes = [p for p in sweep_procs(True) if rx.match(p['name']) and re.search(r'--?headless|-juggler', p['cmd'] or '') and profiles in (p['cmd'] or '')]
    qa_runs = [osp.basename(x) for x in glob.glob(osp.join(glob.escape(paths.kit_path('qa-runs')), '*')) if osp.isdir(x)]
    bm = _p('idle.beatMinutes')
    qa_active = sum(1 for e in _json_files(paths.kit_path('board')) if e.get('status') != 'left' and _min(now, _dt(e.get('beat'))) < bm and (e.get('run') in qa_runs or 'chrome:' in str(e.get('worktrees') or '')))
    ports = jsonio.read_json(paths.kit_path('browser-ports'), {}) or {}
    key_of = {str(v): k for k, v in ports.items()}
    ids = {c['pid'] for c in chromes}
    for c in (c for c in chromes if c['ppid'] not in ids):
        tabs = None
        m = re.search(r'--remote-debugging-port=(\d+)', c['cmd'] or '')
        if m and key_of.get(m[1]):
            tf = osp.join(paths.kit_path('sessions'), f"tabs-{key_of[m[1]].replace('|', '__')}.json")
            tabs = jsonio.read_json(tf)
            if not isinstance(tabs, dict) and osp.exists(tf) and not ctx.old(tf, 24):
                continue   # its tabs cannot be read now: not "no tabs"; not written for a day: nobody uses it
        tabs = tabs if isinstance(tabs, dict) else {}
        if m and key_of.get(m[1]) and tab_held(key_of[m[1]]):
            continue
        since = datetime.datetime.fromtimestamp(int(tabs['_idle']) / 1000, UTC) if tabs.get('_idle') else c['created']
        if _min(now, since) >= _p('idle.graceMinutes'):
            ctx.actions.append(f"killed headless browser pid {c['pid']} (no live tab holder for {int(_min(now, since))} min)")
            if not ctx.dry_run:
                proc.kill_tree(c['pid'])
    in_use = sorted({m[1] for c in chromes for m in [re.search(r'chrome-profiles[\\/](\d+)', c['cmd'] or '')] if m})
    pdirs = [x for x in glob.glob(osp.join(glob.escape(profiles), '*')) if osp.isdir(x)]
    for p in pdirs:
        if osp.basename(p) not in in_use and ctx.old(p, 24):
            ctx.gone(p, 'idle browser profile')
    seats_active = sum(1 for s in _json_files(osp.join(paths.kit_path('qa-seats'), 'seats')) if util.holder_alive(s) is not False)
    mx = max(0, config.conf().max_browser_profiles)   # the one reader (default 4): 0 here deleted every idle profile (audit P4)
    if not seats_active and not qa_active:   # Chrome rewrites "Local State" on use
        left = []
        for p in (x for x in pdirs if osp.exists(x)):
            ls = osp.join(p, 'Local State')
            left.append((p, osp.getmtime(ls) if osp.exists(ls) else osp.getmtime(p)))
        for p, _u in sorted(left, key=lambda x: -x[1])[mx:]:
            if osp.basename(p) not in in_use:
                ctx.gone(p, f'browser profile beyond the newest {mx} (cleanup.maxBrowserProfiles)')
    # cleanup.idleDaemons: stopped after cleanup.idleDaemonMinutes while no gate build of busyKinds runs
    for dm in (x for x in (config.setting('cleanup.idleDaemons', []) or []) if isinstance(x, dict) and x.get('match')):
        if os.environ.get('KIT_KEEP_DAEMONS'):
            break   # tests: their own gate dir cannot see the machine's builds
        if dm.get('busyKinds') and any(re.search(dm['busyKinds'], str(e.get('kind') or '')) for e in _ledger_entries(False)):
            continue
        for d in sweep_procs():
            if not re.search(str(dm.get('process') or '.'), d['name']) or not re.search(dm['match'], d['cmd'] or ''):
                continue
            if d['created'] and _min(now, d['created']) > _p('cleanup.idleDaemonMinutes'):
                ctx.actions.append(f"stopped idle {dm.get('label') or dm['match']} pid {d['pid']} ({d['ws'] / 2 ** 30:.1f} GB)")
                if hasattr(ctx, 'freed'):
                    ctx.freed += int(d['ws'])
                if not ctx.dry_run:
                    proc.kill_tree(d['pid'])


def cleanup_locks(ctx):
    """Delete unheld orphaned lock files older than 24 h (up to 4 levels deep); file-locks/ (locks.lock_path): unheld ones > 7 d."""
    fl = paths.kit_path('file-locks', kit=paths.main_clone())
    for lk in [osp.join(fl, f) for f in os.listdir(fl)] if osp.isdir(fl) else []:
        if not ctx.old(lk, 168) or (fd := locks.try_hold(lk)) is None:
            continue
        try:
            if os.name != 'nt':   # unlink under the hold: a waiter's inode recheck sees it
                ctx.gone(lk, 'unheld file lock > 7 d')
        finally:
            os.close(fd)
        if os.name == 'nt':   # Windows cannot delete an open file
            ctx.gone(lk, 'unheld file lock > 7 d')
    for rt in (paths.kit_path('work'), paths.kit_path('cache')):
        base = rt.rstrip('\\/').count(os.sep)
        for dp, dn, fn in os.walk(rt):
            if dp.count(os.sep) - base >= 3 or osp.normcase(dp) == osp.normcase(fl):
                dn[:] = []
                if osp.normcase(dp) == osp.normcase(fl):
                    continue
            for f in fn:
                if not f.endswith('.lock'):
                    continue
                lk = osp.join(dp, f)
                data = lk[:-5]
                try:
                    small = osp.getsize(lk) <= 64
                except OSError:
                    continue
                if small and re.search(r'\.(json|jsonl|md|txt)$', data) and not osp.exists(data) and ctx.old(lk, 24) and not locks.held_file(lk):
                    ctx.gone(lk, 'lock file of a gone file')


_SCRATCH_TREE = re.compile(r'^(pytest-of-.+|pytest-\d+|popen-gw\d+|kit-template-.+|kit-test-git)$')   # pytest basetemps, test kit templates and git kit pools


def scratch_trees(p, depth=3):
    """The kit tree copies (kitlib/_kit; older kits skills/bossy/kitbag.py) and pytest / kit-test temps at or under p within depth
    levels: only these go, never the agent files beside them; links and junctions are never followed."""
    if not osp.isdir(p) or osp.islink(p) or osp.isjunction(p):
        return []
    if _SCRATCH_TREE.match(osp.basename(p)) or osp.isdir(osp.join(p, 'kitlib', '_kit')) or osp.isfile(osp.join(p, 'skills', 'bossy', 'kitbag.py')):
        return [p]
    try:
        subs = [osp.join(p, n) for n in os.listdir(p) if n not in ('.git', 'node_modules')]
    except OSError:
        return []
    return [s for x in subs for s in scratch_trees(x, depth - 1)] if depth > 0 else []


_WAY_BACK = re.compile(r'(?i)^resume.*\.json$|-brief\.md$')   # checkpoints and briefs: what a start after a stop or crash reads


def cleanup_agent_dirs(ctx):
    """work/agents/<id>: kit tree copies and pytest temps idle 24+ h go (agents' compares and test runs, rule-minimal-disk); then a
    folder over cleanup.agentDirMaxMB loses entries idle 24+ h, largest first: never the way back of its work, and none when that cannot reach the cap."""
    from bossy.lib import crash
    full, kept = lambda p: osp.normcase(osp.abspath(p)), None

    def stays(p):
        q = full(p)
        return any(k == q or k.startswith(q + os.sep) for k in kept) or any(_WAY_BACK.search(f) for f in ([osp.basename(p)] if osp.isfile(p) else [f for _, _, fs in os_.walk(p) for f in fs]))
    cap = _p('cleanup.agentDirMaxMB') * 2 ** 20
    peak = 0
    for ad in (x for x in glob.glob(osp.join(glob.escape(paths.kit_path('agents')), '*')) if osp.isdir(x)):
        dropped = {}   # top entry -> bytes the scratch sweep took (a dry run keeps them on disk)
        for top in (osp.join(ad, x) for x in os.listdir(ad)):
            for sc in (s for s in scratch_trees(top) if ctx.old(s, 24)):
                dropped[top] = dropped.get(top, 0) + os_.tree_size(sc)
                ctx.gone(sc, 'kit copy or test temp in an agent folder > 24 h')
        parts = [(top, os_.tree_size(top) - (dropped.get(top, 0) if ctx.dry_run else 0)) for top in (osp.join(ad, x) for x in os.listdir(ad))
                 if osp.lexists(top) and not (ctx.dry_run and dropped.get(top) and os_.tree_size(top) <= dropped[top])]
        total = sum(s for _p0, s in parts)
        peak = max(peak, total)   # the run's largest folder, before pruning
        if total <= cap:
            continue
        kept = crash.kept() if kept is None else kept
        may = [] if full(ad) in kept else [(pt, sz) for pt, sz in parts if ctx.old(pt, 24) and not stays(pt)]
        went = []
        for pt, sz in sorted(may, key=lambda x: -x[1]) if total - sum(s for _, s in may) <= cap else []:
            if total <= cap:
                break
            ctx.gone(pt, f'agent folder over {int(cap / 2 ** 20)} MB')
            total -= sz
            went.append(osp.basename(pt))
        if went and not ctx.dry_run:
            log.write_log('calls', 'cleanup-agent-dir', {'path': ad, 'gone': went})
        if not ctx.dry_run and total > cap:
            ctx.actions.append({'mb': 0, 'why': f'OVER CAP agent folder {int(total / 2 ** 20)} MB > {int(cap / 2 ** 20)} MB: what is idle and not needed to go on is too little, nothing removed', 'path': ad})
    if not ctx.dry_run and peak:
        params.add_obs('cleanup.agentDirMaxMB', peak / 2 ** 20)


def cleanup_task_files(ctx):
    """Remove malformed task state files named by a CLI flag (e.g. .state/tasks/--help.json)."""
    for tf in glob.glob(osp.join(glob.escape(paths.kit_path('tasks')), '*.json')):
        if not paths.task_id_ok(osp.splitext(osp.basename(tf))[0]):
            ctx.gone(tf, 'task file of an invalid task id')


def supervise_flags_scratch(auto_fix=False):
    """Supervise hook: flag scratch and suspended orphans and an unheld kit-tests mysqld."""
    from bossy.lib import storage
    ls = storage.cleanup_scratch(dry_run=not auto_fix)
    return [flag('INFO' if auto_fix else 'WATCH', f'auto-fixed: {l}' if auto_fix else l, 'Nothing to do.' if auto_fix else "The server's sweep or bossy.py cleanup stops it.") for l in ls]
