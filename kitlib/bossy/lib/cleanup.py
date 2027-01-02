"""cleanup verb (bossy.py section cleanup): kit-created leftovers only, never repos or in-use; worktrees + branches through crafty wt sweep.
Usage: bossy.py cleanup [-DryRun] [-IfDue] [-Quiet] [-WorktreesOnly] [-WorktreeRoot <dirs>] [-WorktreeIdleHours 2] [-Detail]
       bossy.py cleanup -Stray <file> -Run <run that made it> [-DryRun]   # an untracked file in the kit root, moved to the runtime
       bossy.py cleanup -Server <pid> [-DryRun]                          # a finished agent's own server on a local port, stopped
Exit codes: 0 (a failed removal is listed as 'FAILED <why>') · 1 -Stray / -Server REFUSED.
Sections: L16-179 context · L182-450 leftovers"""
import contextlib, datetime, json, os, re, shutil, tempfile, types
import os.path as osp
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from _kit import clock, config, gate, jsonio, log, os_, params, paths, proc, wip, work
from bossy.lib import hooks, util


# ---- context: Size / Gone / Old of the ps1, shared with the cleanup hooks (ctx: now, dry_run, actions, gone, old, freed)


def dead_pyc(folder, drives=None):
    """The topmost folders of the bytecode cache whose source folder is on no drive (python mirrors a source path without its drive):
    removed worktrees, test and scratch trees. The rest is live, one file per source: it stays at any size (a size cap emptied it each day)."""
    drives = drives or ([f'{c}:\\' for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if osp.isdir(f'{c}:\\')] if os.name == 'nt' else ['/'])
    out, todo = [], [folder]
    while todo:
        for p in (x for x in _ls(todo.pop()) if osp.isdir(x)):
            live = any(osp.isdir(osp.join(d, osp.relpath(p, folder))) for d in drives)
            (todo if live else out).append(p)
    return out


def _unlock(fn, path, _exc):
    if fn not in (os.unlink, os.rmdir, os.remove):
        raise _exc[1] if isinstance(_exc, tuple) else _exc
    os.chmod(path, 0o700)   # git object files are read-only on Windows
    fn(path)


def _live_builds(dirs):
    """Build-cache names (crafty build_heap: slug of '<parent>-<folder>') of every folder up to three levels under dirs (no deps or build output)."""
    skip, out = {'node_modules', '.git', '__pycache__', '.runtime', '.state', 'target', 'build', 'dist'}, set()

    def walk(d, depth):
        for n in (os.listdir(d) if osp.isdir(d) and depth else []):
            p = osp.join(d, n)
            if n not in skip and osp.isdir(p):
                out.add(paths.slug(f'{osp.basename(d)}-{n}'))
                walk(p, depth - 1)
    for d in dirs:
        walk(osp.abspath(d), 3)
    return out


def orphan_builds(names, live, is_idle):
    """tmp/build/<name> caches whose checkout is gone (not in live) and idle (is_idle(name))."""
    return [n for n in names if n not in live and is_idle(n)]


def stale_caches(d, old):
    """[(path, why)] of a live checkout's build cache d that no later run reads: yarn's temp dirs and compiled specs left unused."""
    out = [(x, 'yarn temp of a build cache > 2 h') for x in _ls(d) if osp.basename(x).startswith('yarn--') and old(x, 2)]
    return out + [(y, 'compiled specs unused > 3 d') for x in _ls(d) if x.endswith('-specs') for y in _ls(x) if old(y, 72)]


def _size_used(p):
    """(bytes, last write) of a file or a whole folder."""
    size, used = 0 if osp.isdir(p) else osp.getsize(p), osp.getmtime(p)
    for root, _, files in os_.walk(p):
        for f in files:
            with contextlib.suppress(OSError):
                st = os.stat(osp.join(root, f))
                size, used = size + st.st_size, max(used, st.st_mtime)
    return size, used


def over_cap(bd, skip, cap, now, done=()):
    """[path] to drop so that each checkout's cache under bd (not in skip) holds at most cap bytes (0: no cap): its entries, least recently written
    first; one written in the last 24 h stays. A compiled-specs folder counts per set; done paths (going already) are neither counted nor listed."""
    out = []
    for d in (d for d in _ls(bd) if cap and osp.basename(d) not in skip):
        rows = []
        for x in (y for e in _ls(d) for y in (_ls(e) if e.endswith('-specs') else [e]) if y not in done):
            with contextlib.suppress(OSError):
                size, used = _size_used(x)
                rows.append((used, size, x))
        total = sum(r[1] for r in rows)
        for used, size, x in sorted(rows):
            if total <= cap or used > now - 86400:
                break
            out.append(x)
            total -= size
    return out


def running_builds():
    """tmp/build names of the checkouts a build of the gate ledger runs in right now."""
    out = set()
    for f in (p for p in _ls(gate.gate_ledger()) if p.endswith('.json')):
        e = jsonio.read_json(f)
        if isinstance(e, dict) and e.get('dir') and proc.pid_alive(e.get('pid'), e.get('start')):
            a = osp.abspath(e['dir'])
            out.add(paths.slug(f'{osp.basename(osp.dirname(a))}-{osp.basename(a)}'))
    return out


def _ctx(dry_run):
    ctx = types.SimpleNamespace(now=util.now(), dry_run=dry_run, actions=[], freed=0)

    def gone(path, why):
        if not osp.lexists(path):
            return
        sz = os_.tree_size(path)
        if not dry_run:
            try:
                shutil.rmtree(path, onerror=_unlock) if osp.isdir(path) and not osp.islink(path) else os.remove(path)
            except OSError as e:
                ctx.actions.append({'mb': 0, 'why': f'FAILED {why}', 'path': f'{path}: {e}'})
                return
        ctx.freed += sz
        ctx.actions.append({'mb': sz / 2 ** 20, 'why': why, 'path': path})

    def old(path, hours):
        """A folder's age = its newest file's."""
        cut = ctx.now.timestamp() - hours * 3600
        t = osp.getmtime(path)
        if osp.isdir(path) and t < cut:
            for root, _, files in os_.walk(path):
                for f in files:
                    try:
                        t = max(t, osp.getmtime(osp.join(root, f)))
                    except OSError:
                        pass
        return t < cut
    ctx.gone, ctx.old, ctx.size = gone, old, os_.tree_size
    return ctx


def root_strays(kit, local_only=()):
    """Untracked, not git-ignored files directly in the kit root, never a kit.local.json localOnly path."""
    import fnmatch
    g = proc.run_exe('git', ['-C', kit, 'ls-files', '--others', '--exclude-standard'], timeout=60)   # param-ok: hang bound
    lo = [str(p).replace('\\', '/').strip('/') for p in local_only]
    return [osp.join(kit, n) for n in (x.strip('"') for x in (g.out or '').splitlines() if not g.code and '/' not in x)
            if osp.isfile(osp.join(kit, n)) and not any(n == p or fnmatch.fnmatch(n, p) for p in lo)]


def _ls(d):
    return [osp.join(d, n) for n in os.listdir(d)] if osp.isdir(d) else []


MEDIA = ('shots', 'evidence', 'scripts')


def qa_run_parts(r, skip=()):
    """One walk of a QA run: (bytes, media folders not in skip, their bytes, published: a report.md anywhere)."""
    total, media, mb, pub = 0, [], 0, False
    under = lambda root, ds: any(osp.join(root, '').startswith(osp.join(m, '')) for m in ds)
    for root, dirs, files in os_.walk(r):
        pub, in_media = pub or 'report.md' in files, under(root, media)
        for n in files if not under(root, skip) else []:   # already going: counted nowhere
            with contextlib.suppress(OSError):
                sz = osp.getsize(osp.join(root, n))
                total += sz
                if in_media:
                    mb += sz
        media += [osp.join(root, d) for d in dirs if d in MEDIA and osp.join(root, d) not in skip]
    return total, media, mb, pub


def qa_runs_over_cap(runs, cap_bytes, held, is_idle):
    """Runs whose media go so the QA run folders fit cap_bytes: published before unpublished, oldest first; never a held
    (held(name): a live board row or open launch) or fresh (is_idle false) run. runs = [(path, mtime, bytes, media bytes, published)]."""
    total, out = sum(r[2] for r in runs), []
    for p, _, _, media, _ in sorted(runs, key=lambda r: (not r[4], r[1])):
        if total <= cap_bytes:
            break
        if media and is_idle(p) and not held(osp.basename(p)):
            total -= media
            out.append(p)
    return out


# ---- leftovers: one stray file or one server, each moved or stopped only when every check passes
def _run_start(run):
    """Epoch seconds the run began: qa-runs/<run>/run.json started, else its first board join; 0 unknown."""
    stamps = [(jsonio.read_json(osp.join(paths.kit_path('qa-runs'), run, 'run.json')) or {}).get('started')]
    stamps += [r.get('joined') for r in util.read_json_files(paths.kit_path('board')) if r.get('run') == run]
    for s in stamps:
        if t := clock.parse(s) if s else None:
            return t.timestamp()
    return 0


def stray_problem(file, run):
    """'' = this file may leave the kit root: directly in it, a plain file git neither tracks nor ignores, made after the run began."""
    f, root = osp.abspath(file), osp.abspath(paths.KIT_DIR)
    if osp.normcase(osp.dirname(f)) != osp.normcase(root) or not osp.isfile(f) or osp.islink(f):
        return f'not a plain file directly in the kit root {root}'
    r = proc.git(root, 'ls-files', '--others', '--exclude-standard', '--', osp.basename(f))
    if r.code or r.out.strip() != osp.basename(f):
        return 'tracked, ignored or unknown to git: only an untracked file goes'
    if not run or not (t0 := _run_start(run)):
        return f"-Run {run or '<run>'}: name the run that made it (a qa-runs folder or a board run)"
    st = os.stat(f)
    if min(getattr(st, 'st_birthtime', st.st_mtime), st.st_mtime) < t0:
        return f'older than run {run}: not its file'
    return ''


def _agent_busy(who, born):
    """'' = there is a record that agent `who` finished, and none that it still works."""
    if any((jsonio.read_json(p) or {}).get('agent') == who for p in _ls(osp.join(paths.kit_path('qa-seats'), 'seats'))):
        return f'{who} holds a test seat'
    rows = [r for r in util.read_json_files(paths.kit_path('board')) if r.get('agent') == who]
    alive = lambda r: util.holder_alive(r if r.get('holderPid') else {**r, 'holderPid': r.get('pid'), 'holderStart': r.get('pidStart')})
    if any(r.get('status') != 'left' and alive(r) is not False for r in rows):   # None = unknown: kept
        return f'{who} is live on the board, or its state is unknown'
    if m := re.fullmatch(r'[\w-]+:([\w-]+)@([\w.-]+)', who):   # a test run's tester: its item was closed after the server started
        d = osp.join(paths.kit_path('qa-runs'), m[2], m[1])
        if any(osp.isfile(p) and osp.getmtime(p) > born for p in (osp.join(d, n) for n in ('finalize.json', 'held.json'))):
            return ''
    return '' if rows else f'no record that {who} finished'


def server_problem(pid):
    """'' = this process may be stopped: a finished agent's shell started it, it works under the runtime work folder (a run's or an agent's
    folder: never a kit service in the kit root or a lane service in a repo), listens on loopback only and has no other agent's child."""
    import psutil
    try:
        me = psutil.Process()
        if pid in [me.pid, *(p.pid for p in me.parents())]:
            return 'this process or one above it'
        p = psutil.Process(pid)
        who, cwd, born = p.environ().get('CLAUDE_AGENT', ''), p.cwd(), p.create_time()
        ips = [c.laddr.ip for c in p.net_connections('inet') if c.status == psutil.CONN_LISTEN]
        kids = p.children(recursive=True)
        others = {c.environ().get('CLAUDE_AGENT', '') for c in kids} - {'', who}
        adb = any(q.name().lower() in ('adb', 'adb.exe') for q in [p, *kids])
    except psutil.Error as e:
        return f'not running or not readable ({type(e).__name__})'
    if adb:   # it keeps the CLAUDE_AGENT and folder of whichever shell first called adb
        return 'the adb server: every phone lane uses it'
    if not who:
        return "no agent's shell started it (no CLAUDE_AGENT): the owner's processes are never stopped"
    if not ips or any(ip != '::1' and not ip.startswith('127.') for ip in ips):
        return f"not a local-port server (listens on {', '.join(sorted(set(ips))) or 'nothing'})"
    if not (osp.normcase(cwd) + os.sep).startswith(osp.normcase(osp.abspath(paths.kit_path('work'))) + os.sep):
        return f'works in {cwd}, not under the runtime work folder'
    if others:
        return f"it has a child of {', '.join(sorted(others))}"
    return _agent_busy(who, born)


def leftover(stray='', server=0, run='', dry_run=False):
    """cleanup -Stray / -Server: check, then move the file under work/stray or stop the process tree; 1 refused."""
    start = '' if stray else proc.pid_start(server)   # read before the checks: a reused pid is never stopped
    why = stray_problem(stray, run) if stray else server_problem(server)
    if not (why or stray or proc.pid_alive(server, start)):
        why = 'it ended or its pid was reused while it was checked'
    if why:
        print(f"REFUSED cleanup {f'-Stray {stray}' if stray else f'-Server {server}'}: {why}")
        return 1
    if stray:
        to = osp.join(paths.kit_path('work'), 'stray', f'{paths.kit_stamp("file")}-{osp.basename(stray)}')
        if not dry_run:
            os.makedirs(osp.dirname(to), exist_ok=True)
            shutil.move(osp.abspath(stray), to)
        print(f"{'would move' if dry_run else 'moved'} {osp.abspath(stray)} -> {to}")
    else:
        if not dry_run:
            proc.kill_tree(server)
        print(f"{'would stop' if dry_run else 'stopped'} pid {server} and its children")
    return 0


# ---- verb
def cleanup(*, dry_run=False, if_due=False, quiet=False, worktrees_only=False, worktree_root: Optional[list] = None, worktree_idle_hours: Optional[float] = None,
            detail=False, stray='', server: int = 0, run=''):
    """Clean stale temp artifacts, idle worktrees, logs, and temporary files; -Stray / -Server: that one leftover only (leftover)."""
    if stray or server:
        return leftover(stray, server, run, dry_run)
    memo = os_.PROC_MEMO
    os_.PROC_MEMO = {} if memo is None and dry_run else memo   # a dry run's hooks share one process scan; a real run stops processes
    try:
        return _cleanup(dry_run, if_due, quiet, worktrees_only, worktree_root, worktree_idle_hours, detail)
    finally:
        os_.PROC_MEMO = memo


def _cleanup(dry_run, if_due, quiet, worktrees_only, worktree_root, worktree_idle_hours, detail):
    os_tmp = tempfile.gettempdir().rstrip('\\/')   # arch-ok: reads the OS temp (Claude's own temp, kit leftovers from before <runtime>/tmp)
    roots = config.split_list(worktree_root) if worktree_root else config.conf().worktree_roots
    mark = paths.kit_path('last-cleanup', create=True)
    if if_due and osp.exists(mark):
        m = util.minutes_since((jsonio.read_text(mark) or '').strip())
        if m is not None and m < 20 * 60:
            return 0
    ctx = _ctx(dry_run)
    gone, old, actions = ctx.gone, ctx.old, ctx.actions
    notes, kept, broke = [], [], []
    pm = paths.MAP
    idle = util.param('cleanup.worktreeIdleHours', 2) if worktree_idle_hours is None else worktree_idle_hours
    ask = lambda: util.kit_cmd('dev', ['wt', 'sweep', '-Root', ','.join(roots), '-IdleHours', str(idle), '-Json'] + (['-DryRun'] if dry_run else []))
    pool = ThreadPoolExecutor(1)
    sweep = pool.submit(ask) if dry_run else None   # beside the rest only when nothing goes: a real one removes trees the steps below walk, and the hooks stop daemons in them first
    pool.shutdown(wait=False)
    if not worktrees_only:
        for x in hooks.run('cleanup', ctx=ctx, dry_run=dry_run):   # test browsers, profiles, idle daemons (cleanup.idleDaemons)
            actions.append(x if isinstance(x, dict) else {'mb': 0, 'why': str(x), 'path': ''})
        from bossy.lib import board, crash, launch
        if not dry_run:   # what died since the last look is asked about before its records can go
            board.set_crashed()
            launch.mark_cut()
            crash.refresh()
        asked = crash.kept()   # records of units the owner was asked about: by their state, not by age
        for name, v in ((k, v) for k, v in (pm.get('keep') or {}).items() if not k.startswith('_')):   # retention: _paths.keep
            v = v if isinstance(v, list) else [v]
            n = int(v[1]) if len(v) > 1 else 0
            items = [p for p in _ls(paths.kit_path(name)) if not re.search(r'^tabs-|\.lock$', osp.basename(p))
                     and not (name == 'decisions' and osp.isfile(p) and re.search(r'"status":\s*"pending"', jsonio.read_text(p) or ''))]
            for p in sorted(items, key=osp.getmtime, reverse=True)[n:]:
                if osp.normcase(osp.abspath(p)) not in asked and old(p, float(v[0])):
                    gone(p, f'{name} > {v[0]} h')
        bd = osp.join(paths.kit_path('tmp'), 'build')   # keep.tmp checks tmp/build itself (always fresh): prune per checkout
        if osp.isdir(bd):
            live = _live_builds([config.conf().workspace, *config.conf().worktree_roots, *roots])
            running = running_builds()   # a running build's dir may sit outside the roots
            orph = set(orphan_builds(os.listdir(bd), live | running, lambda n: old(osp.join(bd, n), 2)))
            for n in orph:
                gone(osp.join(bd, n), 'build cache of a removed checkout > 2 h')
            for p in (x for d in _ls(bd) if osp.basename(d) not in orph for x in _ls(d)   # a gated test run's leftovers (TEMP = this cache): a broken kit copy in one was run from a find
                      if osp.basename(x).startswith(('pytest-of-', 'kit-tests-rt-', 'playwright-artifacts-')) and old(x, 2)):
                gone(p, 'test temp in a build cache > 2 h')
            for p, why in (x for d in _ls(bd) if osp.basename(d) not in orph for x in stale_caches(d, old)):
                gone(p, why)
            cap = float(params.num('cleanup.buildCacheMaxMB') or 0) * 2 ** 20
            done = {a.get('path') for a in actions if isinstance(a, dict)}   # a dry run lists and counts each folder once
            for p in over_cap(bd, orph, cap, ctx.now.timestamp(), done):
                if osp.relpath(p, bd).split(os.sep)[0] not in running_builds():   # asked per removal: one may have started since
                    gone(p, f'build cache over cleanup.buildCacheMaxMB ({int(cap / 2 ** 20)} MB)')
        for r in (p for p in _ls(paths.kit_path('qa-runs')) if osp.isdir(p) and old(p, 168)):   # QA run media: 7 d after report, 30 d without
            all_ = old(r, 720)
            for root, dirs, _ in os_.walk(r):
                for sd in [d for d in dirs if d in MEDIA]:
                    if all_ or osp.exists(osp.join(root, 'report.md')):
                        gone(osp.join(root, sd), 'QA run media (7 d published / 30 d)')
        cap = float(params.num('cleanup.qaRunsMaxMB') or 0) * 2 ** 20
        if cap:   # the folder still over its cap: the oldest idle runs no live board row or open launch holds lose their media
            from bossy.lib.supervise_resources import qa_run_held
            done = {a.get('path') for a in actions if isinstance(a, dict)}   # a dry run lists the 7-day pass once
            parts = {r: qa_run_parts(r, done) for r in _ls(paths.kit_path('qa-runs')) if osp.isdir(r)}
            runs = [(r, osp.getmtime(r), t, mb, pub) for r, (t, _, mb, pub) in parts.items()]
            for r in qa_runs_over_cap(runs, cap, qa_run_held, lambda p: old(p, 24)):
                for m in parts[r][1]:
                    gone(m, f'QA run media over cleanup.qaRunsMaxMB ({int(cap / 2 ** 20)} MB)')
        for p in dead_pyc(paths.kit_path('pyc')):
            gone(p, 'bytecode of a removed source folder')
        known = set()   # unnamed: root 72 h, work/ 168 h, cache/ logs/ 720 h; durable listed only
        for rel in (pm.get('runtime') or {}).values():
            s = str(rel).rstrip('/').split('/')
            known.add(s[0])
            if len(s) > 1:
                known.add(f'{s[0]}/{s[1]}')
        rt = paths.runtime_dir()
        for p in _ls(rt):
            if osp.basename(p) not in known and old(p, 72):
                gone(p, 'not in the layout (runtime root)')
        for top, h in (('work', 168), ('cache', 720), ('logs', 720)):
            for p in _ls(osp.join(rt, top)):
                if top == 'cache' and p.endswith(('.bak', '.bak.prev')):
                    if old(p, 168):
                        gone(p, 'a backup copy (it may hold logins) > 7 d')
                elif not osp.basename(p).endswith('.lock') and f'{top}/{osp.basename(p)}' not in known and old(p, h):
                    gone(p, f'not in the layout ({top}/)')
        for p in root_strays(osp.dirname(paths.KITLIB), config.value('localOnly', []) or []):   # an agent's stray file at the clone root (a download's default name)
            if old(p, 24):
                gone(p, 'untracked file at the kit root > 24 h')
        dk = {str(v).rstrip('/').split('/')[0] for v in (pm.get('durable') or {}).values()}
        odd = [osp.basename(p) for p in _ls(osp.dirname(paths.kit_path('tracking')))
               if osp.basename(p) not in dk and not re.search(r'\.(lock|bad-.*)$', osp.basename(p))]
        if odd:
            notes.append(f"durable state not in the layout (kept; move or delete by hand): {', '.join(odd)}")
        for f in (p for p in _ls(gate.gate_ledger()) if p.endswith('.json') and osp.basename(p) != 'history.json'):
            e = jsonio.read_json(f)
            if isinstance(e, dict) and not proc.pid_alive(e.get('pid'), e.get('start')):
                gone(f, 'dead gate entry')
        ct = os_.tree_size(osp.join(os_tmp, 'claude')) if dry_run and osp.isdir(osp.join(os_tmp, 'claude')) else 0
        if ct:
            notes.append(f"Claude session temp (outside the kit, not managed): {round(ct / 2 ** 20)} MB in {osp.join(os_tmp, 'claude')}")
        legacy = r'^(kit-|claude-kit-|claude-build-gate$|wfc\.js$|gradletest$|report-preview\.html$|gate-debug\.ps1$|bad-findings\.json$|audit-test$|kitshots$|tsc\d\.log$|claude-wt-selftest$)'   # ref-ok: old temp file names to sweep
        for p in _ls(os_tmp):   # legacy: kit files in the OS temp; 24 h idle
            if re.search(legacy, osp.basename(p)) and old(p, 24):
                gone(p, 'kit leftover in the OS temp (legacy)')
    # all repos' worktrees + branches: crafty wt sweep (dirty, unpushed, held stay)
    try:
        r = sweep.result() if sweep else ask()
        if '{' not in r.out:
            raise ValueError((r.out or f'exit {r.code}').splitlines()[0])
        sw = json.loads(r.out[r.out.index('{'):])
        for x in sw.get('actions') or []:
            ctx.freed += int(x.get('bytes') or 0)
            actions.append({'mb': int(x.get('bytes') or 0) / 2 ** 20, 'why': x.get('why'), 'path': x.get('path')})
        kept = list(sw.get('kept') or [])
        notes += list(sw.get('notes') or [])
    except Exception as e:
        broke.append(f'worktree sweep failed: {e}')
    from bossy.lib import storage
    if not worktrees_only:
        ln, fr = storage.log_caps(actions, dry_run, gone, os_.tree_size)   # size and age caps of logs, history and audit
        notes += list(ln or [])
        ctx.freed += int(fr or 0)
        if not dry_run and (nu := work.forget_done()):
            notes.append(f'{nu} finished work record(s) past {work.KEEP_DAYS} days removed')
        if not dry_run and (nu := wip.drop_ended()):
            notes.append(f'{nu} code snapshot(s) of ended or old work units removed')
        gone(paths.kit_path('tracking') + '.migrated', 'tracking.json.migrated: its tasks live in tasks/')
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'forget', '--purge'] + (['--dry-run'] if dry_run else []), timeout=300)   # param-ok: hang bound
        if r.code:
            broke.append(f"kitbag.py forget --purge exit {r.code}: {((r.out or '').strip().splitlines() or [''])[-1][:200]}")
        for pl in (x for x in (r.out or '').splitlines() if re.match(r'(would delete|deleted) ', x)):   # forgotten items past their kind's retention
            actions.append({'mb': 0, 'why': 'forgotten items past retention', 'path': re.sub(r'^(would delete|deleted) ', '', pl)})
    summary = f"{'[dry run] would free' if dry_run else 'freed'} {round(ctx.freed / 2 ** 20, 1)} MB in {len(actions)} action(s)"
    groups = {}
    actions[:] = [a if isinstance(a, dict) else {'mb': 0, 'why': str(a), 'path': ''} for a in actions]   # hooks append text lines (killed browser, idle daemon)
    for a in actions:
        g = groups.setdefault(str(a.get('why')), {'why': str(a.get('why')), 'n': 0, 'mb': 0.0, 'first': a.get('path')})
        g['n'] += 1
        g['mb'] += float(a.get('mb') or 0)
    groups = sorted(groups.values(), key=lambda g: -g['mb'])
    bad = broke + [f"{a['why']}: {a.get('path')}" for a in actions if str(a.get('why')).startswith('FAILED ')]
    if not dry_run:
        if not worktrees_only:   # a step that failed: due again in 2 h, not in 20 (never each round: a run takes minutes)
            jsonio.write_atomic(mark, paths.kit_stamp('stored', ctx.now - datetime.timedelta(hours=18 if broke else 0)))
        log.write_log('calls', 'cleanup', {'freedMB': round(ctx.freed / 2 ** 20, 1), 'actions': len(actions),
                                           'byWhy': [f"{g['why']}: {g['n']}, {round(g['mb'], 1)} MB" for g in groups], **({'failed': bad[:20]} if bad else {})})
    if bad and quiet:   # supervise makes this start a flag
        print(f'WATCH background cleanup: {len(bad)} failed, the first: {bad[0]}')
    if not quiet:
        print(summary)
        util.emit([f'FAILED {b}' if b in broke else b for b in bad])
        for g in groups:
            print(f"{g['mb']:9,.1f} MB {g['n']:5} x  {g['why']}  (e.g. {g['first']})")
        util.emit(notes)
        if detail:
            print('would go:' if dry_run else 'gone:')
            for a in actions:
                print(f"  {a.get('path')}")
            print(f'kept ({len(kept)}):')
            for k in kept:
                print(f'  {k}')
    return 0
