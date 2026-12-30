"""Worktree pool upkeep verbs: repo sync, `wt pool`, `wt sweep` (moved from wt_pool.py; wt_pool re-exports the names).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L21-273 sync · L276-407 pool verb · L410-691 sweep verb"""
import contextlib, itertools, json, os, re, sys
import os.path as osp

from _kit import clock, host, params, paths, status
from _kit.jsonio import read_state, write_atomic
from _kit.leases import slot_file
from _kit.locks import locked
from _kit.proc import git, kit_cmd, run_exe
from crafty.lib.wt_pool import (
    NoWorktreeList, _conf, _full, _last, _lines, _mtime, add_wt_root, branch_verdict, checkout_name, delete_branch,
    dep_link_defaults, dep_stores, eol_git, format_dep_store, keep_branch_rx, once, path_key, pool_size, read_slot_lease, repo_dirs,
    resolve_wt_repo, save_branch_backup, set_meta, slot_leaf, slot_name, slots, test_slot_dir, use_pool_total,
    worktrees, wt_dirty, wt_held_test,
)
from crafty.lib.wt_lease import _dump, _task_items


# ---- sync: every pooled repo (wt pool; supervise every sync.everyMinutes): fetch, fast-forward branches strictly behind, prune lane
# branches no worktree holds and gone-upstream merged ones; diverged or dirty: listed only; free clean slots detached at origin/<target>
def pool_usage(repo, size, default, slot_list, now=None, shrunk=False):
    """warm = p90 of pool.sampleDays + 1 (under a day: the most held, <= default); slots unleased over pool.shrinkWindowMonths
    beyond that window's peak + warm -> drop (one a day) -> {warm, target, drop[, held]}."""
    import datetime as dt
    from _kit.jsonio import write_state
    rk, f = checkout_name(repo), paths.kit_path('pool-usage', create=True)
    now = now or clock.now(naive=True)
    res = {'warm': default, 'target': default, 'drop': []}
    stamp = paths.kit_stamp('stored', now)
    with locked(f):
        st = read_state(f) or {}
        if shrunk:
            if (st.get('repos') or {}).get(rk):
                st['repos'][rk]['shrunk'] = stamp
                write_state(f, st)
            return res
        st.setdefault('repos', {})
        u = st['repos'].setdefault(rk, {'samples': [], 'used': {}, 'shrunk': ''})
        u.setdefault('used', {})
        held = [s for s in slot_list if read_slot_lease(s['file'])]
        for s in held:
            u['used'][str(s['n'])] = stamp
        for s in slot_list:   # first seen: counts as used now
            u['used'].setdefault(str(s['n']), stamp)
        months = int(params.num('pool.shrinkWindowMonths'))
        sample_cut = now - dt.timedelta(days=float(params.num('pool.sampleDays')))
        mm = now.month - max(1, months)
        win_cut = now.replace(year=now.year + (mm - 1) // 12, month=(mm - 1) % 12 + 1, day=min(now.day, 28))
        pt = lambda v: clock.parse(v, naive=True) or dt.datetime.min
        u['samples'] = [x for x in u.get('samples') or [] if x and pt(x[0]) > sample_cut] + [[stamp, len(held)]]
        pk = {k: int(v) for k, v in sorted((u.get('peaks') or {}).items()) if isinstance(u.get('peaks'), dict) and pt(k) >= win_cut.replace(hour=0, minute=0, second=0, microsecond=0)}
        day = now.strftime('%Y-%m-%d')
        pk[day] = max(pk.get(day, 0), len(held))
        u['peaks'] = pk
        u['peaksSince'] = u.get('peaksSince') or day   # since: when the data began
        vals = sorted(int(x[1]) for x in u['samples'])
        if vals and min(pt(x[0]) for x in u['samples']) <= now - dt.timedelta(days=1):
            import math
            res['target'] = res['warm'] = min(size, vals[min(len(vals) - 1, math.ceil(0.9 * len(vals)) - 1)] + 1)
        elif vals:   # under a day of data: spares up to the most held yet (writes 12-21: 2 unused ~0.7 GB checkouts per new repo)
            res['target'] = res['warm'] = min(default, max(vals))
        keep = max(pk.values()) + res['warm']
        covered = months > 0 and pt(u['peaksSince']) <= win_cut.replace(hour=0, minute=0, second=0, microsecond=0)
        if covered and len(slot_list) > keep and not (u.get('shrunk') and pt(u['shrunk']) > now - dt.timedelta(days=1)):
            res['drop'] = [s['n'] for s in sorted(slot_list, key=lambda s: -s['n']) if not read_slot_lease(s['file']) and pt(u['used'].get(str(s['n']))) < win_cut]
        u['target'] = res['target']
        res['held'] = len(held)
        write_state(f, st)
    params.add_obs('pool.size', res['held'], rk)   # slots held at once (each sync): the pool's peak demand
    return res


def _wt_remove_cli(d):
    """crafty.py wt remove -Dir <d> in its own process -> run_exe result."""
    return run_exe(sys.executable, ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'crafty.py'), 'wt', 'remove', '-Dir', d], 120)


def sync_repo(repo, dry_run=False):
    """one repo's pool sync -> {repo, at, ff, diverged, dirty, pruned, warmed, maint, err[, warm, shrunk, maintLock]}; written to wt-slots/sync/<repo>.json."""
    import time
    from _kit.leases import new_lease
    from _kit.proc import pid_start
    rl = osp.basename(_full(repo))
    r = {'repo': rl, 'at': paths.kit_stamp(), 'ff': [], 'diverged': [], 'dirty': [], 'pruned': [], 'warmed': [], 'maint': False, 'err': ''}
    fh = git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'FETCH_HEAD').out.strip() if dry_run else ''
    fresh = bool(dry_run and fh and osp.exists(fh) and (time.time() - _mtime(fh)) / 60 < params.num('pool.fetchFreshMinutes'))   # a preview reuses a fetch
    if not fresh:
        fo = git(repo, 'fetch', '-q', '--prune', 'origin')
        if fo.code:
            r['err'] = f'fetch failed: {_last(fo)}'
            if not dry_run:
                _save_sync(r)
            return r
    tgt = str(host.repo_conf(checkout_name(repo), 'target', '') or '') or re.sub(r'^origin/', '', git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip())
    keep_rx, at, busy = keep_branch_rx(repo), {}, {}   # busy: a leased slot or a rebase in progress
    try:
        leased, trees = [s['path'].replace('\\', '/').lower() for s in slots(repo) if read_slot_lease(s['file'])], worktrees(repo)
    except NoWorktreeList as e:   # this repo waits for the next sync, the others go on
        r['err'] = str(e)
        if not dry_run:
            _save_sync(r)
        return r
    for w in trees:
        wb = w['branch']
        if not wb:   # a rebase shows detached
            hn = git(w['path'], 'rev-parse', '--git-path', 'rebase-merge/head-name').out.strip()
            hp = hn if not hn or osp.isabs(hn) else osp.join(w['path'], hn)
            if hn and osp.exists(hp):
                with open(hp, encoding='utf-8', errors='replace') as h:
                    wb = re.sub(r'^refs/heads/', '', h.readline().strip())
                busy[wb] = 'rebase in progress'
        if wb:
            at[wb] = w['path']
            if w['path'].replace('\\', '/').lower() in leased:
                busy[wb] = 'leased slot'
    for ln in _lines(git(repo, 'for-each-ref', '--format=%(refname:short)|%(objectname)|%(upstream:short)|%(upstream:track)', 'refs/heads')):
        b, tip, u, tr = ln.split('|', 3)
        wd = at.get(b)
        if b.startswith(('lane/', 'localenv/')):   # a lane's branch = target + test merges, rebuilt at its next build
            if not wd:
                bk = save_branch_backup(repo, b, dry_run)
                if bk['err']:
                    r['diverged'].append(f"{b} kept: {bk['err']}")
                    continue
                why = '' if dry_run else delete_branch(repo, b, tip)
                if why:
                    r['diverged'].append(f'{b} kept: {why}')
                    continue
                r['pruned'].append(f"{b} (lane branch, no worktree" + (f"; {bk['n']} commit(s) on no remote kept as tag {bk['tag']}" if bk['n'] else '') + ')')
            continue
        if not u:
            continue
        if tr == '[gone]':
            if not wd and not re.search(keep_rx, b, re.I) and tgt and not git(repo, 'merge-base', '--is-ancestor', tip, f'origin/{tgt}').code:
                why = '' if dry_run else delete_branch(repo, b, tip)
                r['diverged' if why else 'pruned'].append(f'{b} kept: {why}' if why else f'{b} (upstream gone, merged into {tgt})')
            continue
        m = re.search(r'behind (\d+)', tr)
        bh = int(m.group(1)) if m else 0
        if not bh:
            continue
        if 'ahead' in tr:
            r['diverged'].append(f'{b} {tr}')
            continue
        if busy.get(b):   # never under a live agent
            r['dirty'].append(f'{b} behind {bh} ({busy[b]})')
            continue
        if wd:
            if _lines(git(wd, 'status', '--porcelain', '--untracked-files=no')):
                r['dirty'].append(f'{b} behind {bh} ({wd})')
                continue
            if not dry_run and git(wd, 'merge', '-q', '--ff-only', f'refs/remotes/{u}').code:
                r['diverged'].append(f'{b} ff failed')
                continue
        elif not dry_run:
            if git(repo, 'fetch', '-q', '--no-tags', '--no-write-fetch-head', '--no-auto-maintenance', '--no-recurse-submodules', '.', f'refs/remotes/{u}:refs/heads/{b}').code:   # not update-ref: a lease may have checked b out since
                r['diverged'].append(f'{b} update failed')
                continue
        r['ff'].append(f'{b} +{bh}')
    size = pool_size(repo)
    pw = host.repo_conf(checkout_name(repo), 'poolWarm', None)
    warm = min(size, int(pw if pw is not None else params.num('pool.warm')))
    sdir = paths.kit_path('wt-slots', create=True)
    pl = osp.join(sdir, f'{rl}.pool')
    if size > 0 and not dry_run:   # the learned warm count; a slot unleased for pool.shrinkWindowMonths may go (wt remove: links first)
        pu = pool_usage(repo, size, warm, slots(repo))
        warm = pu['warm']
        r['warm'] = f"{warm} of {len(slots(repo))} (learned {pu['target']})"
        for dn in pu['drop']:   # the first safe candidate: checked and reserved under the pool lock, removed outside it
            ds = next((s for s in slots(repo) if s['n'] == dn), None)
            if not ds or not tgt:
                continue
            with locked(pl):
                ok = not (read_slot_lease(ds['file']) or git(ds['path'], 'branch', '--show-current').out.strip() or wt_dirty(ds['path'])) \
                    and not git(ds['path'], 'merge-base', '--is-ancestor', 'HEAD', f'origin/{tgt}').code
                if ok:
                    write_atomic(ds['file'], _dump({'slot': ds['name'], 'n': ds['n'], 'repo': repo, 'creating': True, **new_lease('wt-sync')}))
            if not ok:
                continue
            rm = None
            try:
                with contextlib.suppress(OSError):
                    os.remove(osp.join(ds['gitDir'], 'claude-slot'))   # no slot any more: wt remove refuses slots
                rm = _wt_remove_cli(ds['path'])
                if rm.code and osp.exists(ds['path']):
                    set_meta(ds['path'], 'slot', ds['n'])
            finally:
                with contextlib.suppress(OSError):
                    os.remove(ds['file'])
            r['shrunk'] = [ds['name'] + (' (remove failed)' if rm is None or rm.code else '')]
            if rm is not None and not rm.code:
                pool_usage(repo, size, warm, [], shrunk=True)
            break
    if size > 0 and tgt and not dry_run:
        tsha = git(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{tgt}').out.strip()
        for s in slots(repo):   # idle: at the target, no stale branch; the lock per slot
            try:
                with open(osp.join(s['gitDir'], 'HEAD'), encoding='utf-8', errors='replace') as h:
                    if tsha and h.read().strip() == tsha:
                        continue   # detached at the target already: no git
            except OSError:
                pass
            with locked(pl):
                if not read_slot_lease(s['file']) and not git(s['path'], 'branch', '--show-current').out.strip() and not _lines(git(s['path'], 'status', '--porcelain', '--untracked-files=no')):
                    if git(s['path'], 'merge-base', '--is-ancestor', 'HEAD', f'origin/{tgt}').code:
                        r['dirty'].append(f"{s['name']} holds commits on no branch")   # never strand commits
                    else:
                        git(s['path'], *eol_git(repo), 'checkout', '-q', '--detach', f'origin/{tgt}')
        for _ in range(size):   # one warm slot at a time: reserved under the lock (a creating lease), made outside it
            mk = None
            with locked(pl):
                ss = slots(repo)
                by_n = {s['n'] for s in ss}
                if len([s for s in ss if not read_slot_lease(s['file'])]) < warm:
                    n = next((n for n in range(1, size + 1) if n not in by_n and not osp.exists(slot_file(slot_leaf(n, rl)))), None)
                    if n:
                        lf = slot_file(slot_leaf(n, rl))
                        lease = {'slot': slot_name(n, rl), 'n': n, 'repo': repo, 'creating': True, 'maker': os.getpid(), 'makerStart': pid_start(os.getpid()), **new_lease('wt-sync')}
                        if not use_pool_total(repo, lambda: write_atomic(lf, _dump(lease))):
                            mk = {'n': n, 'lf': lf, 'p': osp.join((_conf().worktree_roots or [''])[0], slot_leaf(n, rl))}
            if not mk:
                break
            try:
                if osp.exists(mk['p']):
                    r['err'] = f"{mk['p']} exists but is no slot"
                    break
                add_wt_root(osp.dirname(mk['p']))
                if git(repo, *eol_git(repo), 'worktree', 'add', '-q', '--detach', mk['p'], f'origin/{tgt}').code:
                    r['err'] = f"warm slot {mk['n']} failed"
                    break
                set_meta(mk['p'], 'slot', mk['n'])
                r['warmed'].append(slot_name(mk['n'], rl))
            finally:
                with contextlib.suppress(OSError):
                    os.remove(mk['lf'])
    # the gc kit git skips: at most once a sync, only with no slot of this repo leased (maintenance.auto=false in the repo, gc only
    # here); a maintenance.lock a dead run left (> 12 h) is removed; Windows git cannot detach: its own hidden process
    if not dry_run:
        if git(repo, 'config', '--local', '--get', 'maintenance.auto').out.strip() != 'false':
            git(repo, 'config', '--local', 'maintenance.auto', 'false')
        ml = osp.join(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip(), 'objects', 'maintenance.lock')
        if osp.exists(ml) and _mtime(ml) < time.time() - 12 * 3600:
            with contextlib.suppress(OSError):
                os.remove(ml)
            r['maintLock'] = 'stale lock removed'
        if not leased:
            if os.name == 'nt':
                import subprocess
                try:
                    from _kit.proc import spawn_hidden
                    spawn_hidden(['git', '-C', _full(repo), 'maintenance', 'run', '--auto', '--quiet'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                    r['maint'] = True
                except OSError:
                    r['maint'] = False
            else:
                r['maint'] = git(repo, 'maintenance', 'run', '--auto', '--quiet', '--detach').code == 0
    if not dry_run:
        _save_sync(r)
    return r


def _save_sync(r):
    sd = osp.join(paths.kit_path('wt-slots', create=True), 'sync')
    os.makedirs(sd, exist_ok=True)
    write_atomic(osp.join(sd, f"{r['repo']}.json"), json.dumps(r, indent=2, ensure_ascii=False))


def repo_sync_state():
    """Return last mirror/sync state per repo displayed in the dashboard Branches tile."""
    return status.read_json_files(osp.join(paths.kit_path('wt-slots', create=True), 'sync'))


# ---- pool verb: wt pool [-Migrate | -Sync] [-Json]
def _new_name(prefix, leaf, d, cap):
    fn = getattr(_task_items(), 'new_name', None)
    if not fn:
        raise NotImplementedError('crafty.lib.task_items.new_name is not ported yet')
    return fn(prefix, leaf, d, cap=cap)


def _capture(fn, *a, **kw):
    """Execute fn while capturing stdout lines into a list."""
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a, **kw)
    return [x for x in buf.getvalue().splitlines() if x.strip()]


def wt_pool(o):
    """Manage pooled worktree slots (-Migrate and -Sync) across configured pooled repos."""
    from crafty.lib import wt as W
    repos = [resolve_wt_repo(o.repo)] if o.repo else [d for d in repo_dirs() if pool_size(d) > 0]
    if o.migrate:
        holder_of = wt_held_test()
        for rp in repos:
            bctx, keep_rx = {}, keep_branch_rx(rp)
            try:
                trees = worktrees(rp)[1:]   # the first is the main checkout
            except NoWorktreeList as e:
                print(f'keep  {osp.basename(_full(rp))}: {e}')
                continue
            for w in trees:
                d = w['path']
                if not osp.exists(d) or test_slot_dir(d):
                    continue
                label = d + (f" ({w['branch']})" if w['branch'] else '')
                from _kit.os_ import _is_link
                dedicated = 'protected or env branch' if w['branch'] and re.search(keep_rx, w['branch'], re.I) else 'deploy merge' if osp.basename(d).lower().startswith('deploymerge-') \
                    else 'a dependency store' if not w['branch'] and any(osp.exists(osp.join(d, x['dir'])) and not _is_link(osp.join(d, x['dir'])) for x in dep_link_defaults()) else ''
                if dedicated:
                    print(f'dedicated  {label}: {dedicated}')
                    continue
                who = holder_of(d)
                if who:
                    print(f'keep  {label}: held by {who}')
                    continue
                dt_ = wt_dirty(d)
                bv = branch_verdict(rp, w['branch'], bctx, idle_hours=0, ignore_checkout=True) if w['branch'] else None
                if dt_:   # a merged branch whose only leftovers are edits of tracked files: saved as a patch, then discarded
                    if not (bv and bv['delete']) or any(not re.match(r'^( M|M |MM) ', x) for x in dt_):
                        print(f'keep  {label}: uncommitted files')
                        continue
                    if o.dry_run:
                        print(f"would go  {label}: {bv['why']}; {len(dt_)} edited file(s) saved as a patch first")
                        continue
                    pd = osp.join(paths.kit_path('wt-slots', create=True), 'patches')
                    os.makedirs(pd, exist_ok=True)
                    pf = osp.join(pd, f"{_new_name('patch', osp.basename(d), pd, 40)}.patch")   # patch-<slot leaf>, a tie -2
                    if git(d, 'diff', 'HEAD', '--binary', f'--output={pf}').code or not osp.exists(pf) or not osp.getsize(pf):
                        print(f'keep  {label}: uncommitted files (patch failed)')
                        continue
                    if git(d, 'checkout', '-q', 'HEAD', '--', '.').code:
                        print(f'keep  {label}: uncommitted files (reset failed; patch {pf})')
                        continue
                    print(f'patched  {label}: {len(dt_)} edited file(s) saved to {pf}')
                if w['branch']:
                    if not bv['delete']:
                        print(f"keep  {label}: {bv['why']}")
                        continue
                    gw = bv['why']
                elif not git(d, 'for-each-ref', '--contains', w['head'], '--count=1', '--format=%(refname)', 'refs/remotes/origin').out.strip():
                    print(f'keep  {label}: detached HEAD on no remote branch')
                    continue
                else:
                    gw = 'detached HEAD on the host'
                if o.dry_run:
                    print(f'would go  {label}: {gw}')
                    continue
                try:
                    ro = _capture(W.wt, 'remove', dir=d) or ['']
                except Exception as e:
                    ro = [f'FAILED: {e}']
                print(f'gone  {label}: {gw}; {ro[-1]}')
        return
    for rp in repos:   # plain pool: what a sync would do; -Sync (supervise): does it
        try:
            sy = sync_repo(rp, dry_run=not o.sync or o.dry_run)
        except NoWorktreeList as e:   # a list that failed half way: the next sync goes on
            sy = {'repo': osp.basename(_full(rp)), 'at': paths.kit_stamp(), **dict.fromkeys(('ff', 'diverged', 'dirty', 'pruned', 'warmed'), ()), 'maint': False, 'err': str(e)}
            if o.sync and not o.dry_run:
                _save_sync(sy)
        if not o.json:
            print(f"sync {sy['repo']}: {len(sy['ff'])} fast-forwarded, {len(sy['diverged'])} diverged, {len(sy['dirty'])} dirty, {len(sy['pruned'])} pruned, "
                  f"{len(sy['warmed'])} warm slot(s) made" + (f"; {sy['err']}" if sy['err'] else ''))
            for x in [*sy['diverged'], *sy['dirty']]:
                print(f'  kept: {x}')
    from _kit.config import value
    if o.sync and not o.dry_run and value('localEnv', None) and osp.exists(osp.join(paths.KITLIB, 'envy')):   # idle lanes rebuilt on their target
        ls = kit_cmd('envy', 'lanes', '-Sync', timeout=600)   # param-ok: hang bound
        if not o.json:
            for x in (ls.out or '').splitlines():
                if re.match(r'^(synced|kept) ', x):
                    print(x)
    rows, unread = [], {}
    for rp in repos:
        size = pool_size(rp)
        try:
            found = slots(rp)
        except NoWorktreeList as e:
            unread[osp.basename(_full(rp))] = str(e)
            continue
        for s in found:
            lo = read_slot_lease(s['file']) or {}
            rows.append({'slot': s['name'], 'repo': osp.basename(_full(rp)), 'size': size, 'path': s['path'], 'branch': s['branch'] or f"detached {str(s['head'])[:8]}",
                         'state': 'free' if not lo else 'parked' if lo.get('parked') else 'creating' if lo.get('creating') else 'leased',
                         'agent': str(lo.get('agent') or ''), 'since': str(lo.get('since') or ''), 'why': str(lo.get('parkedWhy') or '')})
    import time
    wd, fresh = osp.join(paths.kit_path('wt-slots', create=True), 'wait'), params.num('supervise.waitFreshMinutes')
    waiting = [x for x in (read_slot_lease(osp.join(wd, n)) for n in (sorted(os.listdir(wd)) if osp.isdir(wd) else [])
                           if n.endswith('.json') and (time.time() - _mtime(osp.join(wd, n))) / 60 < fresh) if x]
    if o.json:
        print(json.dumps({'slots': rows, 'waiting': waiting, **({'unread': unread} if unread else {})}, separators=(',', ':'), ensure_ascii=False, default=str))
        return
    for rp in repos:
        mine = [x for x in rows if x['repo'] == osp.basename(_full(rp))]
        if why := unread.get(osp.basename(_full(rp))):
            print(f'pool {osp.basename(_full(rp))}: not read: {why}')
            continue
        print(f"pool {osp.basename(_full(rp))}: {len(mine)}/{pool_size(rp)} slots, {len([x for x in mine if x['state'] == 'free'])} free")
    for x in rows:
        print(f"  {x['slot']:<22} {x['state']:<8} {x['branch']:<40} " + (f"{x['agent']} since {x['since']}" + (f": {x['why']}" if x['why'] else '') if x['agent'] else ''))
    for x in waiting:
        print(f"  waiting: {x.get('agent')} for {x.get('repo')} ({x.get('branch')}) since {x.get('since')}")


# ---- sweep verb: worktree-root folders and local branches of every repo (wt sweep, cleanup); nothing unpushed, dirty or held goes
def _walk_files(d, depth=None):
    """Files under d, links never followed (depth: PS -Depth, levels below d)."""
    from _kit.os_ import _is_link
    base = d.rstrip('\\/').count(os.sep)
    for root, dirs, fs in os.walk(d):
        dirs[:] = [x for x in dirs if not _is_link(osp.join(root, x)) and (depth is None or root.count(os.sep) - base < depth)]
        for n in fs:
            p = osp.join(root, n)
            if not _is_link(p):
                yield p


def leftover_verdict(d, repo_list):
    """Evaluate leftover unregistered worktree dir -> {delete, why} when only runtime/ignored/git-object files remain."""
    from _kit.paths import common_dir
    dk = d.replace('\\', '/').rstrip('/')
    ds = next((s for s in dep_stores() if s['path'] == dk), None)
    if ds and not ds['refs']:
        ds = next((s for s in dep_stores(links=True) if s['path'] == dk and s['links']), None)
    if ds:   # a dependency store in use is no leftover
        return {'delete': False, 'why': f'a dependency store ({format_dep_store(ds)})'}
    rds = list(repo_list) + [osp.dirname(str(common_dir(_conf().kit) or '').rstrip('\\/'))]
    leaf = osp.basename(_full(d)).lower()
    repo = next((x for x in rds if x and (leaf.endswith(f'-{osp.basename(_full(x)).lower()}') or leaf == osp.basename(_full(x)).lower())), None)
    files = list(itertools.islice(_walk_files(d), 501))   # a stray node_modules holds 100k+ files: stop at the cap (audit recover took 2 min on one)
    if len(files) > 500:
        return {'delete': False, 'why': 'over 500 files: check by hand'}
    rtl, stl = f"{osp.basename(paths.runtime_dir())}/", f"{paths.MAP['stateDir'].strip('/')}/"   # a worktree's own runtime and state: its runs'
    left = []
    for f in files:
        rel = osp.relpath(f, d).replace('\\', '/')
        if rel.startswith((rtl, stl)):
            continue
        if repo and '.local.' not in osp.basename(f).lower():
            if git(repo, 'check-ignore', '-q', '--no-index', '--', rel).code == 0:
                continue
            h = git(repo, 'hash-object', f'--path={rel}', '--', f).out.strip()
            if h and git(repo, 'cat-file', '-e', f'{h}^{{blob}}').code == 0:
                continue
        left.append(rel)
    if left:
        return {'delete': False, 'why': f"{len(left)} file(s) in no git: {', '.join(left[:3])}"}
    return {'delete': True, 'why': f'{len(files)} file(s): runtime, ignored or in git' if files else 'empty skeleton (links only)'}


def remove_leftover(d):
    """Delete leftover worktree dir after unlinking directory junctions/symlinks safely."""
    import shutil
    from _kit.os_ import _is_link
    for root, dirs, fs in os.walk(d):
        for n in list(dirs) + fs:
            p = osp.join(root, n)
            if _is_link(p):
                if n in dirs:
                    dirs.remove(n)
                (os.rmdir if osp.isdir(p) else os.remove)(p)
    if any(_is_link(osp.join(r, n)) for r, ds_, fs in os.walk(d) for n in ds_ + fs):
        raise RuntimeError(f'links left in {d}: not removed')
    try:
        shutil.rmtree(d)
    except PermissionError as e:   # WinError 32 while a hung push ran (tidy-23): name the holder, kill nothing
        raise RuntimeError(f'{d} is in use: {held_by(d) or "no process names it on its command line"}; '
                           f'remove it again once that ends ({e})') from e


def held_by(d):
    """'<name> pid <n>, ...' of the processes whose command line names folder d (a git push, a build); '' when none."""
    from _kit.os_ import sys_procs
    key = path_key(d)
    hit = [p for p in sys_procs() if key in path_key(p.get('CommandLine') or '', cmd=True) and p.get('Id') != os.getpid()]
    return ', '.join(f"{p.get('Name')} pid {p.get('Id')}" for p in hit[:5])


def _tree_bytes(p):
    return sum(os.path.getsize(f) for f in _walk_files(p) if osp.exists(f))


def _side_by_side(f, items, workers=8):
    """[f(x) for x in items], in that order, on threads: a sweep waits for git and the host, one answer at a time took 80 s for 11 repos."""
    from concurrent.futures import ThreadPoolExecutor
    items = list(items)
    if workers < 2 or len(items) < 2:
        return [f(x) for x in items]
    with ThreadPoolExecutor(min(workers, len(items))) as pool:
        return list(pool.map(f, items))


def _host_workers(repos):
    """Threads for host reads: 1 with two GitLab hosts (host.merged_mrs names the host in one environment variable), else 8."""
    names = {f"{o['host']}{o['port']}" for o in _side_by_side(host.origin, repos) if o and o['host']}
    return 1 if sum((host.host_type() if n == host.git_host() else host.host_kind(n)) == 'gitlab' for n in names) > 1 else 8


def kit_sweep(roots, idle_hours=None, dry_run=False):
    """Sweep stale unregistered worktrees and merged branches -> {actions [{bytes, why, path}], kept, notes}; idle_hours default: cleanup.worktreeIdleHours.
    Looks run side by side; removals one by one, each after a second look."""
    idle_hours = float(params.num('cleanup.worktreeIdleHours') or 2) if idle_hours is None else idle_hours   # a bad pin (0) never drops the age guard
    import datetime as dt
    from _kit.host import git_fetch
    from _kit.os_ import _is_link
    now, wt_days = clock.now(naive=True), float(params.num('cleanup.worktreeDays'))   # gone branch / uncommitted: idle this long
    actions, kept, notes, roots = [], [], [], [osp.normpath(r) for r in roots if r]   # PS FullName: native separators

    def act(b, why, path):
        actions.append({'bytes': int(b), 'why': why, 'path': path})

    def cat(w):   # one action group per reason
        return re.sub(r'^merged into \S+', 'merged', re.sub(r' \(.*$', '', re.sub(r'^(upstream) \S+ (gone).*', r'\1 \2, tip on the host', w)))
    ctx, reg, unread = {}, {}, {}

    def listed(rp):
        try:
            return worktrees(rp)
        except NoWorktreeList as e:
            unread[rp] = str(e)

    def add_repos(rps):
        rps = [rp for rp in dict.fromkeys(rps) if rp and rp not in ctx and rp not in unread]
        for rp, wts in zip(rps, _side_by_side(listed, rps)):
            if wts is None:
                notes.append(f'{rp}: not swept, no worktree list: {unread[rp]}')
                continue
            ctx[rp] = {}
            for x in wts:
                reg[x['path'].lower()] = rp
    add_repos(repo_dirs())
    ftime = lambda p: dt.datetime.fromtimestamp(_mtime(p))
    for root in roots:   # a loose file in a root is an agent's scratch: gone once idle
        for n in (sorted(os.listdir(root)) if osp.isdir(root) else []):
            lf = osp.join(root, n)
            if not osp.isfile(lf):
                continue
            idle_f = (now - ftime(lf)).total_seconds() / 3600
            if idle_f < idle_hours:
                kept.append(f'{lf}: loose file in a worktree root, changed {int(idle_f * 60)} min ago')
                continue
            act(osp.getsize(lf), 'loose file in a worktree root (only worktrees live there)', lf)
            if not dry_run:
                try:
                    os.remove(lf)
                except OSError as e:
                    act(0, 'FAILED loose file', f'{lf}: {e}')
    dirs = [osp.join(root, n) for root in roots for n in (sorted(os.listdir(root)) if osp.isdir(root) else [])]
    dirs = [d for d in dirs if osp.isdir(d) and not test_slot_dir(d)]   # pool slots stay (wt release frees them; supervise reaps their leases)
    reg_key = lambda d: d.replace('\\', '/').lower()
    for d in dirs:
        if reg_key(d) not in reg and osp.exists(osp.join(d, '.git')):   # a submodule's common dir is no checkout
            add_repos([re.sub(r'^worktree ', '', (_lines(git(d, 'worktree', 'list', '--porcelain')) or [''])[0])])
    holder_of = wt_held_test()   # before the first git child names a worktree on its command line
    store = {rp: str(paths.common_dir(rp) or rp).lower() for rp in ctx}
    one = {store[rp]: rp for rp in reversed(list(ctx))}   # one fetch per git store, a failed one never asked again
    got = dict(zip(one, _side_by_side(git_fetch, one.values())))
    fetched = {rp: got[store[rp]] for rp in ctx}
    workers = _host_workers(ctx)

    def look(d):
        """One folder of a worktree root, read only -> {keep: line, note, go: why, br}; {} = nothing to say."""
        nf = [f for f in _walk_files(d, depth=3) if not re.search(r'[\\/](node_modules|\.git|target|build)[\\/]', f)]
        newest = max((ftime(f) for f in nf), default=None)
        idle_h = (now - (newest or ftime(d))).total_seconds() / 3600   # no file (a skeleton): the folder's own time
        old = idle_h >= 24 * wt_days
        who = holder_of(d)
        if who:
            return {'keep': f'{d}: held by {who}'}
        rp = reg.get(reg_key(d))
        if not rp and unread:
            return {'keep': f"{d}: no worktree list of {', '.join(unread)}"}
        if not rp and osp.exists(osp.join(d, '.git')) and not git(d, 'rev-parse', '--git-dir').code:
            return {'keep': f'{d}: a live worktree, its repo gave no list'}
        if not rp:   # no repo lists it: a remove git half did (junctions + files)
            if idle_h < idle_hours:
                return {'keep': f'{d}: no repo lists it, changed {int(idle_h * 60)} min ago'}
            lv = leftover_verdict(d, list(ctx))
            if not lv['delete']:
                return {'keep': f"{d}: no repo lists it; {lv['why']}",
                        'note': f"folder {d}: no worktree or slot, {lv['why']}: kept (move what you need, then delete it)"}
            return {'go': lv['why'], 'leftover': True}
        br = git(d, 'rev-parse', '--abbrev-ref', 'HEAD').out.strip()
        br = '' if br == 'HEAD' else br
        if br and re.search(once(ctx[rp], 'keep', lambda: keep_branch_rx(rp)), br, re.I):   # env / default worktrees: their owners'
            return {}
        st = git(d, 'status', '--porcelain')
        if st.code:   # unknown is never clean
            return {'keep': d + (f' ({br})' if br else '') + ': git status failed'}
        if _lines(st):
            return {'keep': d + (f' ({br})' if br else '') + ': uncommitted files',
                    'note': f'worktree {d} ({br}): uncommitted files, idle {int(idle_h / 24)} d: kept (never deleted; commit or remove it by hand)' if old else ''}
        if osp.basename(d).lower().startswith('deploymerge-') and not old:   # the next merge resets it (deploy_merge.deploy_reusable): a new one rewrites 0.6 GB
            return {'keep': f'{d} ({br}): deploy merge worktree, reused by the next merge (idle {int(idle_h)} h of {wt_days:g} d)'}
        if idle_h < idle_hours:
            return {'keep': f'{d} ({br}): active, changed {int(idle_h * 60)} min ago'}
        if not fetched[rp]:
            return {'keep': f'{d}: git fetch failed'}
        if br:
            bv = branch_verdict(rp, br, ctx[rp], idle_hours=0, ignore_checkout=True)
            if bv['delete'] and (idle_h >= 24 or not bv['why'].lower().startswith('local copy')):
                return {'go': bv['why'], 'br': br}
            if old and re.search(r'upstream \S+ gone', bv['why'], re.I):
                return {'go': f"upstream gone, idle {wt_days:g} d+ (branch kept: {bv['why']})", 'br': br}
            return {'keep': f"{d} ({br}): {bv['why']}"}
        hd = git(d, 'rev-parse', 'HEAD').out.strip()
        dep = [x['dir'] for x in dep_link_defaults() if osp.exists(osp.join(d, x['dir'])) and not _is_link(osp.join(d, x['dir'])) and not osp.exists(osp.join(d, x['dir'], '.kit-farm.json'))]
        if dep:
            return {'keep': f"{d}: detached, its own {' + '.join(dep)} install (a dependency store)"}
        if idle_h >= 24 and git(d, 'for-each-ref', '--contains', hd, '--count=1', '--format=%(refname)', 'refs/remotes/origin').out.strip():
            return {'go': 'detached HEAD on the host'}
        return {'keep': f'{d}: detached: HEAD on no remote branch, or idle < 24 h'}

    fresh = lambda rp: ctx[rp].update(out=None, refs=None, merged=None)
    looks = _side_by_side(look, dirs, workers)
    for d, r in zip(dirs, looks):
        rp = reg.get(reg_key(d))
        size = _tree_bytes(d) if r.get('go') else 0   # before the second look: a big tree takes seconds
        if r.get('go') and not dry_run:   # what changed while the others were looked at stays
            if rp:
                host.FETCHED.clear()   # else git_fetch answers from its 10 min memo
                fetched[rp] = git_fetch(rp)
                fresh(rp)
            now, holder_of = clock.now(naive=True), wt_held_test()
            r = look(d)
        kept += [r['keep']] if r.get('keep') else []
        notes += [r['note']] if r.get('note') else []
        if not r.get('go'):
            continue
        why, br = r['go'], r.get('br')
        if r.get('leftover'):
            act(size, 'leftover folder no repo lists (links unlinked, never followed)', f'{d} ({why})')
            if not dry_run:
                try:
                    remove_leftover(d)
                except Exception as e:
                    act(0, 'FAILED leftover folder', f'{d}: {e}')
            continue
        act(size, f'worktree: {cat(why)} (clean, idle, no holder)', d + (f' ({br})' if br else '') + f': {why}')
        if not dry_run and osp.exists(d):
            with contextlib.suppress(Exception):
                from crafty.lib import wt as W
                _capture(W.wt, 'remove', dir=d)
            if osp.exists(d):
                act(0, 'FAILED worktree remove', d)
    heads = lambda rp: _lines(git(rp, 'for-each-ref', '--format=%(refname:short)', 'refs/heads'))

    def records(rp):
        r = git(rp, 'worktree', 'prune', '-n', '-v')
        return [x for x in f"{r.out or ''}\n{r.err or ''}".splitlines() if x.strip()]
    pruned = dict(zip(ctx, _side_by_side(records, ctx)))
    for rp in ctx:
        if pruned[rp] and not dry_run:
            git(rp, 'worktree', 'prune')
        fresh(rp)
    brs = dict(zip(ctx, _side_by_side(lambda rp: heads(rp) if fetched[rp] else [], ctx)))
    judge = lambda x: branch_verdict(x[0], x[1], ctx[x[0]], idle_hours=max(1, idle_hours))
    turns = itertools.zip_longest(*([(rp, b) for b in brs[rp]] for rp in ctx))   # repos in turn: in repo order every thread waits for one repo's MR refs
    asks = [x for t in turns for x in t if x]
    verdicts = dict(zip(asks, _side_by_side(judge, asks, workers)))
    tally = {}
    for rp in ctx:
        leaf, dels, kept_n = osp.basename(_full(rp)), 0, 0
        if pruned[rp]:
            act(0, 'worktree record of a missing folder pruned', f'{len(pruned[rp])} in {leaf}')
        if not fetched[rp]:
            notes.append(f'git fetch failed in {rp}: its branches not swept')
        for b in brs[rp]:
            bv = verdicts[rp, b]
            if bv['delete'] and not dry_run:
                fresh(rp)
                bv = judge((rp, b))
                why = bv['delete'] and delete_branch(rp, b, bv['tip'])
                if why:
                    bv = {**bv, 'delete': False, 'why': why}
            if bv['delete']:
                dels += 1
                act(0, f"local branch: {cat(bv['why'])}", f"{b} in {leaf}: {bv['why']}")
            elif not re.match(r'^(protected|checked out)', bv['why'], re.I):
                kept_n += 1
                kept.append(f"{b} in {leaf}: {bv['why']}")
        tally[rp] = {'removable': dels if dry_run else 0, 'kept': kept_n}
    counts = _side_by_side(lambda rp: {'repo': osp.basename(_full(rp)), 'branches': len(heads(rp)), 'worktrees': max(0, len(listed(rp) or ()) - 1), **tally[rp]}, ctx)
    write_atomic(paths.kit_path('repo-sweep', create=True), json.dumps({'at': paths.kit_stamp('stored', now), 'dryRun': bool(dry_run), 'repos': counts}, indent=2),
                 volatile=r'"at":\s*"[^"]*"')
    return {'actions': actions, 'kept': kept, 'notes': notes}
