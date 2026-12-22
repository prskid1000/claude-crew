"""Worktree slots per repo and lane branch upkeep (port of crafty/lib/wt_pool.py, in progress: slots + lanes first).
Lane functions run inside envy (envy.py lanes -Migrate / -Sync: its env names, repos, state file and Sync-Repo via envy.lib).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); assert_slot_own raises SystemExit(1) on a foreign slot.
Sections: L18-25 git · L28-77 slots · L80-128 worktrees · L131-450 lanes · L453-662 names · L665-752 helpers ·
  L755-1210 branches · L1213-1243 sweep · L1246-1375 pool · L1378-1753 lease · L1756-1887 release · L1890-2130 sync ·
  L2133-2246 pool verb · L2249-2481 sweep verb · L2484-2537 progress
"""
import contextlib, importlib, itertools, json, os, re, sys
import os.path as osp

from _kit import clock, host, leases, os_, params, paths, status
from _kit.config import BIRDS, bird_name   # noqa: F401  (envy kitlib re-exports both from here)
from _kit.jsonio import read_json, read_state, write_atomic
from _kit.locks import locked
from _kit.proc import git, kit_cmd, run_exe


# ---- git: one call, its lines
def _lines(r):
    return [x for x in (r.out or '').splitlines() if x.strip()] if r.code == 0 else []


def _last(r):
    ls = [x for x in ((r.out or '') + '\n' + (r.err or '')).splitlines() if x.strip()]
    return ls[-1] if ls else ''


# ---- slots: wt-slots/<leaf>.json leases; a slot = a worktree whose git dir holds claude-slot
def slot_file(leaf):
    """Return path to a slot's lease file."""
    return osp.join(paths.kit_path('wt-slots', create=True), f'{leaf}.json')


def read_slot_lease(f):
    """Read-KitSlotLease: the lease dict, None when missing or broken."""
    o = read_json(f) if osp.exists(f) else None
    return o if isinstance(o, dict) else None


def _gitdir(d):
    gf = osp.join(d, '.git')
    if not osp.isfile(gf):
        return ''
    with open(gf, encoding='utf-8', errors='replace') as h:
        gd = re.sub(r'^gitdir:\s*', '', h.readline()).strip()
    return gd if not gd or osp.isabs(gd) else osp.join(d, gd)


def test_slot_dir(d):
    """Return True if worktree dir contains a claude-slot metadata file."""
    gd = _gitdir(d)
    return bool(gd and osp.exists(osp.join(gd, 'claude-slot')))


def slot_foreign(d, agent=''):
    """Return reason if pooled slot d is leased to another agent, else '' (owned, free, non-slot, or no agent ID)."""
    agent = agent or next((v for v in (os.environ.get('KIT_AGENT'), os.environ.get('CLAUDE_AGENT')) if (v or '').strip()), '')
    if not d or not agent:
        return ''
    top = git(d, 'rev-parse', '--show-toplevel').out.strip()
    if not top or not test_slot_dir(top):
        return ''
    l = read_slot_lease(slot_file(osp.basename(osp.abspath(top).rstrip('\\/'))))
    if not l or not str(l.get('agent') or '') or str(l['agent']) == agent:
        return ''
    top = osp.normpath(top)
    return (f"{top} is pool slot {l.get('slot', '')}, leased to {l['agent']} ({'live' if leases.live(l) else 'no live holder yet'}) on {l.get('branch', '')} "
            f"since {l.get('since', '')}; your lease of it ended (wt release, a round's end). Lease your own: crafty.py wt lease -Repo "
            f"{osp.basename(str(l.get('repo') or ''))} -Branch <your branch> -Agent {agent}, then work in the worktree it prints")


def assert_slot_own(d, agent, verb):
    """Assert-KitSlotOwn: a foreign slot -> '<verb> refused: <why>' on stderr, exit 1."""
    why = slot_foreign(d, agent)
    if why:
        print(f'{verb} refused: {why}', file=sys.stderr)
        raise SystemExit(1)


# ---- worktrees: held by a live board agent or a running process
def live_rows():
    """Board rows not left, beat within board.rowHours."""
    now, hours = clock.now(naive=True), float(params.param('board.rowHours') or 0)
    return [r for r in status.read_json_files(paths.kit_path('board')) if r.get('status') != 'left'
            and (bt := clock.parse(r.get('beat'), naive=True)) and (now - bt).total_seconds() / 3600 < hours]


def live_claims():
    """[(lowercase claimed folder, board row)]: live rows' worktrees and checkpoint dirs since their join."""
    claimed = []
    for r in live_rows():
        ds =list(r.get('worktrees') or [])
        if r.get('agent') and r.get('joined'):
            j = clock.parse(r['joined'], naive=True)
            for s in (read_state(paths.checkpoint_file(r['agent'], str(r.get('run') or ''))) or {}).get('steps') or []:
                at = clock.parse(s.get('at'), naive=True) if isinstance(s, dict) else None
                if at and j and s.get('dir') and at >= j:
                    ds.append(s['dir'])
        claimed += [(osp.abspath(str(x)).rstrip('\\/').lower(), r) for x in ds if re.match(r'^([A-Za-z]:)?[\\/]', str(x))]
    return claimed


def wt_held_test():
    """Classify open test worktree path owner: 'a board agent', 'a running process', or ''."""
    claimed = [c for c, _ in live_claims()]
    cmds = [p['CommandLine'].replace('/', '\\').lower() for p in os_.sys_procs() if p.get('Id') != os.getpid() and p.get('CommandLine')]

    def held(p):
        lp = p.lower()
        return 'a board agent' if lp in claimed else 'a running process' if any(lp in c for c in cmds) else ''
    return held


def save_branch_backup(repo, branch, dry_run=False):
    """Save-KitBranchBackup: commits on no remote kept as tag backup/<branch>-<sha> -> {n, tag, err}."""
    c = git(repo, 'rev-list', '--count', f'refs/heads/{branch}', '--not', '--remotes')
    if c.code or not c.out.strip():
        return {'n': 0, 'tag': '', 'err': 'rev-list failed: commits unknown'}
    n = int(c.out.split()[0])
    if not n:
        return {'n': 0, 'tag': '', 'err': ''}
    sha = git(repo, 'rev-parse', '--short=8', f'refs/heads/{branch}').out.strip()
    tag, err = f"backup/{branch.replace('/', '-')}-{sha}", ''
    if not dry_run and git(repo, 'rev-parse', '-q', '--verify', f'refs/tags/{tag}').code:
        o = git(repo, 'tag', tag, f'refs/heads/{branch}')
        if o.code:
            err = f'tag {tag} failed: {_last(o)}'
    return {'n': n, 'tag': tag, 'err': err}


# ---- lanes: envy.py lanes -Migrate / -Sync (run inside envy: envy.lib config, state, code)
def _envy():
    import importlib
    return tuple(importlib.import_module(f'envy.lib.{m}') for m in ('config', 'state', 'code', 'kitlib'))


def _when(d):
    return isinstance(d, dict) and d or {}


def test_kit_rebased_copy(d, sha, mr_sha):
    """Return True if every non-merge commit ahead of MR target has a matching subject commit on MR source."""
    def norm(s):
        return re.sub(r'(\s+[^\w\s(\[]\S*)+$', '', s).strip()
    r = git(d, 'log', '--no-merges', '--format=%s', f'{mr_sha}..{sha}')
    mine = [norm(x) for x in _lines(r)]
    if r.code or not mine:
        return False
    theirs = {norm(x) for x in _lines(git(d, 'log', '--no-merges', '--format=%s', f'{sha}..{mr_sha}'))}
    return all(m in theirs for m in mine)


def lane_busy(e, st):
    """Get-LaneBusy: why a lane is in use ('' = idle)."""
    from _kit.proc import pid_alive
    st = _when(st)
    sv = _when(st.get('services'))
    up = [k for k, v in sv.items() if isinstance(v, dict) and v.get('status') in ('up', 'starting', 'waiting')
          and (not v.get('pid') or pid_alive(int(v['pid']), v.get('pstart')))]
    out = [f"up: {', '.join(up)}"] if up else []
    if st.get('leases'):
        out.append(f"{len(st['leases'])} lease(s)")
    if st.get('holds'):
        out.append(f"{len(st['holds'])} hold(s)")
    if st.get('train'):
        out.append('a train')
    if any(isinstance(q, dict) and q.get('status') in ('queued', 'in-train') for q in st.get('requests') or []):
        out.append('queued requests')
    return ', '.join(out)


def move_lane_worktree(e, co, busy=''):
    """Move-LaneWorktree: a lane's old names -> lane-<slug>-<repo>, lane/<slug>; -> 'moved / renamed ...' | 'kept ...: <why>' | None."""
    kl = _envy()[3]
    ow, nw, rl = kl.lane_worktree(e, co, old=True), kl.lane_worktree(e, co, new=True), osp.basename(str(co).rstrip('\\/'))
    lr = kl.lane_row(e)
    ob, nb = (f"lane/{lr['bird']}" if lr else f'localenv/{e}'), kl.lane_branch(e)

    def on_old(d):
        return git(d, 'branch', '--show-current').out.strip() == ob
    if osp.exists(osp.join(ow, '.git')):
        if osp.exists(nw):
            return f'kept [{e}] {rl}: {ow} and {nw} both exist'
        if busy:
            return f'kept [{e}] {rl}: in use ({busy}), retried next sweep'
        mv = git(co, 'worktree', 'move', ow, nw)
        if mv.code:
            return f'kept [{e}] {rl}: {_last(mv)}'
        if not on_old(nw):
            return f'moved [{e}] {rl}: {nw}'
        bm = git(nw, 'branch', '-M', ob, nb)
        return f'moved [{e}] {rl}: {nw}' + (f'; branch kept: {_last(bm)}' if bm.code else f' on {nb}')
    if osp.exists(osp.join(nw, '.git')) and on_old(nw):   # moved, the branch not renamed
        if busy:
            return f'kept [{e}] {rl}: in use ({busy}), retried next sweep'
        bm = git(nw, 'branch', '-M', ob, nb)
        return f'kept [{e}] {rl}: {_last(bm)}' if bm.code else f'renamed [{e}] {rl}: {ob} -> {nb}'
    return None


@contextlib.contextmanager
def _state_locked(sm, f):
    """Execute fn under a file lock on state_file while setting envy state-lock bypass flag."""
    with locked(f):
        was = getattr(sm, '_STATE_LOCKED', False)
        sm._STATE_LOCKED = True
        try:
            yield
        finally:
            sm._STATE_LOCKED = was


_BUILD_OUT = re.compile(r'(^!! |/)(target|node_modules|build|dist|out|bin|obj|\.gradle|\.angular|\.idea|\.vscode|__pycache__|\.venv)/?$')


def lane_migrate(lanes_only=False, dry_run=False):
    """Migrate idle lane worktrees to current names and prune stray localenv/*, [gone], and backup branches -> output lines."""
    cfg, sm, _, kl = _envy()
    out, repos, lanes = [], {}, list(cfg.env_names())
    for e in lanes:
        for r in list(cfg.env_repos(e).values()):
            co = str((r.get('cfg') or {}).get('checkout') or '')
            if not osp.exists(osp.join(co, '.git')):
                continue
            repos.setdefault(co, str(r.get('target') or ''))
            if dry_run:
                ow, busy = kl.lane_worktree(e, co, old=True), lane_busy(e, sm.read_state(e))
                if osp.exists(osp.join(ow, '.git')):
                    out.append(f"plan [{e}] {osp.basename(co)}: {ow} -> {kl.lane_worktree(e, co, new=True)}, {kl.lane_branch(e)}" + (f' (in use: {busy})' if busy else ''))
                continue
            with _state_locked(sm, sm.state_file(e)):   # no build starts mid-move
                m = move_lane_worktree(e, co, lane_busy(e, sm.read_state(e)))
            if m:
                out.append(m)
    held = wt_held_test()
    for co, tg in repos.items():
        rl = osp.basename(co)
        if not lanes_only:
            git(co, 'fetch', '-q', '--prune', 'origin', timeout=300)   # param-ok: hang bound
        wts, wp = {}, ''
        for ln in _lines(git(co, 'worktree', 'list', '--porcelain')):
            if ln.startswith('worktree '):
                wp = ln[9:]
            elif ln.startswith('branch refs/heads/'):
                wts[ln[18:]] = wp

        def off_remote(b):
            c = git(co, 'rev-list', '--count', f'refs/heads/{b}', '--not', '--remotes')
            return -1 if c.code or not c.out.strip() else int(c.out.split()[0])   # -1: unknown, kept
        for b in _lines(git(co, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/localenv')):
            wd = wts.get(b)
            if re.sub(r'^localenv/', '', b) in lanes:
                continue   # a configured lane's own: moved above when idle
            if wd:
                ign = [x for x in _lines(git(wd, 'status', '--porcelain', '--ignored')) if x.startswith('!! ') and not _BUILD_OUT.search(x)]
                why = ('uncommitted changes' if [x for x in _lines(git(wd, 'status', '--porcelain')) if not x.startswith('!!')] else
                       f"ignored files ({', '.join(x[3:] for x in ign[:3])})" if ign else held(osp.abspath(wd).rstrip('\\/')))
                if why:
                    out.append(f'kept {rl} {b}: {wd} has {why}')
                    continue
            if dry_run:
                bk = save_branch_backup(co, b, dry_run=True)
                out.append(f'plan {rl} {b}: ' + (f'remove worktree {wd}, ' if wd else '') + (f"tag {bk['tag']} ({bk['n']} commit(s) on no remote), " if bk['n'] else '') + 'delete')
                continue
            if wd:
                o = git(co, 'worktree', 'remove', wd)
                if o.code:
                    out.append(f'kept {rl} {b}: {_last(o)}')
                    continue
            bk = save_branch_backup(co, b)
            if bk['err']:
                out.append(f"kept {rl} {b}: {bk['err']}")
                continue
            o = git(co, 'branch', '-D', b)
            out.append(f'kept {rl} {b}: {_last(o)}' if o.code else f'deleted {rl} {b}' + (f' (worktree {wd} removed)' if wd else '')
                       + (f" ({bk['n']} commit(s) kept as tag {bk['tag']})" if bk['n'] else ''))
        if lanes_only:
            continue
        for ln in _lines(git(co, 'for-each-ref', '--format=%(refname:short)|%(upstream:track)', 'refs/heads')):
            b, _, tr = ln.partition('|')
            if wts.get(b) or b.startswith('localenv/') or b.startswith('lane/'):
                continue
            kind = 'upstream gone' if tr == '[gone]' else 'backup' if re.search(r'(^|[/_-])backup([/_-]|$)', b) else None
            if not kind:
                continue
            n, merged = off_remote(b), bool(tg) and git(co, 'merge-base', '--is-ancestor', f'refs/heads/{b}', f'origin/{tg}').code == 0
            if n and not merged:
                out.append(f'kept {rl} {b}: {kind}, ' + ('commits unknown (rev-list failed)' if n < 0 else f'{n} commit(s) on no remote'))
                continue
            if dry_run:
                out.append(f'plan {rl} {b}: delete ({kind}, every commit on origin)')
                continue
            o = git(co, 'branch', '-D', b)
            out.append(f'kept {rl} {b}: {_last(o)}' if o.code else f'deleted {rl} {b} ({kind}, every commit on origin)')
    return out


def set_index_format(d, fmt):
    """Apply repos[].indexFormat ('v4' | 'split' | 'v4+split' | '') once per worktree using gitdir marker."""
    gd = git(d, 'rev-parse', '--path-format=absolute', '--git-dir').out.strip()
    if not gd:
        return
    mf = osp.join(gd, 'claude-index')
    have = ''
    if osp.exists(mf):
        with open(mf, encoding='utf-8', errors='replace') as h:
            have = h.read().strip()
    if have == fmt:
        return
    ia = (['--index-version=4'] if 'v4' in fmt else ['--index-version=2'] if 'v4' in have else []) + \
         (['--split-index'] if 'split' in fmt else ['--no-split-index'] if 'split' in have else [])
    for one in ia:   # one call each: a version change with --split-index writes no shared index
        if git(d, 'update-index', *one.split('=')).code:
            if one == '--split-index' and 'v4' in fmt:
                write_atomic(mf, 'v4\n')
            return
    if fmt:
        write_atomic(mf, f'{fmt}\n')
    else:
        with contextlib.suppress(OSError):
            os.remove(mf)


def lane_sync_key(d, target, layers, prepare=''):
    """Compute lane sync fingerprint from origin/<target> SHA, open layer SHAs, and prepare command hash."""
    ts = git(d, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{target}').out.strip()
    if not ts:
        return ''

    def tip(b):
        for rf in (f'refs/heads/{b}', f'refs/remotes/origin/{b}'):
            x = git(d, 'rev-parse', '-q', '--verify', f'{rf}^{{commit}}').out.strip()
            if x:
                return x
        return ''
    parts = [ts] + [f"{l.get('branch', '')}={l.get('sha') or tip(l.get('branch', ''))}" for l in layers or [] if isinstance(l, dict)]
    if prepare:
        parts.append(f"prepare={paths.hash_text(prepare, 'MD5')[:12]}")
    return ';'.join(parts)


def lane_sync_file():
    """Return path to wt-slots/lanes/lanes.json sync state file."""
    d = osp.join(paths.kit_path('wt-slots', create=True), 'lanes')
    os.makedirs(d, exist_ok=True)
    return osp.join(d, 'lanes.json')


def _rev(d, ref='HEAD'):
    return git(d, 'rev-parse', ref).out.strip()


def lane_resync(dry_run=False):
    """Rebuild every idle lane x repo to origin/<target> + open layers + prepare commands -> output lines."""
    cfg, sm, code, _ = _envy()
    from _kit.paths import kit_stamp
    out, rows = [], []
    for e in cfg.env_names():
        sf = sm.state_file(e)
        if not dry_run:   # the network outside the lock
            for co in dict.fromkeys(str((r.get('cfg') or {}).get('checkout') or '') for r in cfg.env_repos(e).values()):
                if osp.exists(osp.join(co, '.git')):
                    git(co, 'fetch', '-q', 'origin', timeout=300)   # param-ok: hang bound
        merged_why, st0 = {}, sm.read_state(e)
        if not lane_busy(e, st0):   # a busy lane is kept anyway: no host calls
            for r in cfg.env_repos(e).values():
                if not osp.exists(osp.join(str(r.get('wt') or ''), '.git')):
                    continue
                rs0 = _when(_when(_when(st0.get('release')).get('repos')).get(r['name']))
                for l in [x for x in rs0.get('layers') or [] if isinstance(x, dict) and x.get('sha')]:
                    mw = code.get_merged_why(r['wt'], l['branch'], str(l['sha']), r['target'], f"origin/{r['target']}")
                    if mw:
                        merged_why[f"{r['name']}|{l['branch']}|{l['sha']}"] = mw
        with _state_locked(sm, sf):   # held for the whole lane: no build starts mid-sync
            st = sm.read_state(e)
            busy, was = lane_busy(e, st), json.dumps(st, sort_keys=True, default=str)
            for r in cfg.env_repos(e).values():
                d, rl = r.get('wt'), r['name']
                if not d or not osp.exists(osp.join(d, '.git')):
                    continue
                br = git(d, 'branch', '--show-current').out.strip()
                if br.startswith('lane/'):
                    git(d, 'config', '--unset', f'branch.{br}.merge')
                    git(d, 'config', '--unset', f'branch.{br}.remote')
                rs = _when(_when(st.get('release')).get('repos')).get(rl)
                old = _rev(d)
                if not busy and not dry_run:
                    set_index_format(d, str((r.get('cfg') or {}).get('indexFormat') or ''))

                def mk(l):
                    return f"{rl}|{l.get('branch')}|{l.get('sha')}"
                layers = [l for l in (rs or {}).get('layers') or [] if l]
                ly = [l for l in layers if not merged_why.get(mk(l))]
                pre = [f"{l.get('branch')} ({merged_why[mk(l)]})" for l in layers if merged_why.get(mk(l))]   # merged: dropped, never re-merged
                row = {'lane': e, 'repo': rl, 'head': old, 'base': '', 'behind': 0, 'merges': len(ly), 'at': kit_stamp(), 'kept': ''}
                pc = '\n'.join(str(s['prepare']) for s in cfg.env_services(e) if s.get('prepare') and s.get('repo') and cfg.repo_of(e, s) == rl)
                sk = None if busy or dry_run else lane_sync_key(d, r['target'], ly, pc)
                if busy:
                    out.append(f'kept [{e}] {rl}: in use ({busy})')
                    row['kept'] = busy
                elif _lines(git(d, 'status', '--porcelain', '--untracked-files=no')):
                    out.append(f'kept [{e}] {rl}: uncommitted edits in {d} (a sync never discards them)')
                    row['kept'] = 'uncommitted edits'
                elif dry_run:
                    out.append(f"plan [{e}] {rl}: origin/{r['target']} + {len(ly)} layer(s)" + (f"; drop {', '.join(pre)}" if pre else ''))
                elif sk and ((rs and str(rs.get('syncKey') or '') == sk and str(rs.get('syncHead') or '') == old) or (not ly and not pc and sk == old)):
                    out.append(f"same [{e}] {rl}: origin/{r['target']} and its layers unchanged since the last sync")
                    row['base'], row['kept'] = sk.split(';')[0], str((rs or {}).get('syncKept') or '')
                else:
                    snap = json.dumps(rs.get('layers')) if rs else None   # Sync-Repo writes each kept layer's sha: put back on a conflict
                    res: dict = {}
                    try:
                        res = dict(code.sync_repo(e, r, ly, no_fetch=True, keep_running=True) or {})
                    except Exception as ex:   # noqa: BLE001 (the ps1 catch keeps the lane as it was)
                        res = {'err': str(ex)}
                    drops: list = [x for x in res.get('dropped') or [] if isinstance(x, dict)]
                    bad = [x for x in drops if str(x.get('why') or '').startswith('conflicts') or 'gone' in str(x.get('why') or '')]
                    if res.get('err') or bad:
                        git(d, 'reset', '-q', '--hard', old)
                        try:
                            code.lane_standard.sync_dep_links(e, r)   # links follow the restored lockfile
                        except Exception as ex:   # noqa: BLE001 (the lane stays as it was; the next deploy relinks)
                            _warn(f'[{e}] {rl}: dependency relink after the rollback failed: {ex}')
                        if rs:
                            rs['layers'] = json.loads(snap) if snap else []
                        row['kept'] = 'conflict'
                        out.append(f"kept [{e}] {rl}: " + (res['err'] if res.get('err') else
                                   f"layer {', '.join(str((x.get('layer') or {}).get('branch')) for x in bad)} {bad[0].get('why')}") + ' (left as it was)')
                        if rs and not res.get('err'):
                            rs.update(syncKey=sk, syncHead=old, syncKept='conflict')
                    else:
                        kept: list = [k for k in res.get('kept') or [] if isinstance(k, dict)]
                        if rs:
                            rs.update(layers=kept, syncHead=_rev(d), syncKept='')   # targetSha stays the built one: the next train builds the move
                            rs['syncKey'] = '' if res.get('prepareFailed') else lane_sync_key(d, r['target'], kept, pc)
                        ts = str(res.get('targetSha') or '')
                        row['base'], row['merges'] = ts, len(kept)
                        gone = pre + [f"{(x.get('layer') or {}).get('branch')} ({x.get('why')})" for x in drops]
                        cfg.event(e, 'lane-resync', {'repo': rl, 'base': res.get('targetSha'), 'kept': [k.get('branch') for k in kept], 'dropped': gone})
                        out.append(f"synced [{e}] {rl}: origin/{r['target']} @ {ts[:8]}" + (f' + {len(kept)} layer(s) re-merged' if kept else '')
                                   + (f"; dropped {', '.join(gone)}" if gone else ''))
                row['head'] = _rev(d)
                bh = git(d, 'rev-list', '--count', f"HEAD..origin/{r['target']}").out.strip()
                row['behind'] = int(bh) if bh.isdigit() else 0
                rows.append(row)
            if not dry_run and json.dumps(st, sort_keys=True, default=str) != was:
                write_atomic(sf, json.dumps(st, indent=2, default=str))   # the layers that stayed, written only when changed
    if not dry_run:
        write_atomic(lane_sync_file(), json.dumps(rows, indent=2))
    return out


# ---- names: slots, lanes (map, alias, id, shown text) and build owners


def _nn():
    from _kit.config import setting
    return str(setting('localEnv.laneIds', '') or '') == 'nn'


def _nn2(n):
    """laneIds nn: the org's chosen two-digit slot ids (the first scheme, kept for existing folders)."""
    return str(n).zfill(2)


def slot_leaf(n, rl):
    """Return folder name <bird>-<repo> (or slot-<nn>-<repo> under laneIds='nn') for a pool slot."""
    return f'slot-{_nn2(n)}-{rl}' if _nn() else f'{bird_name(n)}-{rl}'.lower()


def slot_name(n, rl):
    """Return human-readable pool slot display name (<repo>·<Bird> or <repo>·slot-<nn>)."""
    return f'{rl}·slot-{_nn2(n)}' if _nn() else f'{rl}·{bird_name(n)}'


def _envs():
    from _kit.config import setting
    return setting('localEnv.envs', None) or None


def _lane_scheme():
    from _kit.config import setting
    return str(setting('localEnv.laneIds', '') or '')


def _birds_lower():
    return [bird_name(i).lower() for i in range(1, 41)]


def _lanes_max(envs, n):
    from _kit.config import lanes_max, setting
    return lanes_max(envs, n, setting('localEnv.defaults', None), unset=0)   # extends and defaults, as envy's le() resolves them


def lane_map():
    """Build laneIds='nn' slot mapping [{id, env, k, old, bird}] from configured base envs."""
    envs = _envs()
    if _lane_scheme() != 'nn' or not envs:
        return []
    names, bn = list(envs), _birds_lower()
    def derived(n):
        m, m2 = re.match(r'^(?P<b>.+?)\d+$', n), re.match(r'^(?P<b>.+)-(?P<d>[a-z]+)$', n)
        return bool((m and m.group('b') in names) or (m2 and m2.group('d') in bn and m2.group('b') in names) or re.match(r'^lane-\d{2,}$', n))
    base = [n for n in names if not derived(n)]
    mx = {e: max(1, _lanes_max(envs, e)) for e in base}
    big = [e for e in base if mx[e] > 9]
    if len(base) > 1 and big:   # lane-<10i+k> would repeat the next base env's ids
        raise ValueError(f'localEnv.envs.{big[0]}.lanes.max is {mx[big[0]]}: with laneIds nn and several base envs each takes at most 9')
    return [{'id': 'lane-%02d' % ((10 * i if len(base) > 1 else 0) + k), 'env': e, 'k': k, 'old': f'{e}{k}' if k > 1 else e, 'bird': f'{e}-{bn[k - 1]}'}
            for i, e in enumerate(base) for k in range(1, mx[e] + 1)]


def lane_row(lane):
    """Look up lane_map row by lane id, else return None."""
    return next((r for r in lane_map() if r['id'] == lane), None)


def pool_label(kind, name):
    """Format pool label <env>·<Bird> from env/lane name, preserving shortest env base."""
    if kind != 'env':
        return name
    lr = lane_row(name)
    if lr:
        return f"{lr['env']}·{bird_name(lr['k'])}"
    m = re.match(r'^(?P<p>.+)-(?P<b>[a-z]+)$', name)
    if _lane_scheme() == 'bird' and m:
        for i in range(1, 41):
            if bird_name(i).lower() == m.group('b').lower():
                return f"{m.group('p')}·{bird_name(i)}"
    for e in sorted(_envs() or [], key=len):
        m = re.match(f'^{re.escape(e)}(?P<k>\\d*)$', name)
        if m:
            return f"{e}·{bird_name(int(m.group('k')) if m.group('k') else 1)}"
    return name


def lane_slug(lane):
    """Normalize lane identifier into slug form (<nn> or <env>-<bird>)."""
    return lane[5:] if lane_row(lane) else re.sub(r'[·\s]+', '-', pool_label('env', lane)).lower()


def lane_branch(lane):
    """Return canonical lane git branch name `lane/<slug>`."""
    return f'lane/{lane_slug(lane)}'


def lane_names():
    """Return configured lane identifier list across active scheme (nn, bird, or indexed fallback)."""
    envs = _envs()
    if not envs:
        return []
    lm = lane_map()
    if lm:
        return [r['id'] for r in lm]
    out = []
    if _lane_scheme() == 'bird':
        bn = _birds_lower()
        for n in envs:
            m = re.match(r'^(?P<b>.+?)\d+$', n)
            if m and m.group('b') in envs and int(n[len(m.group('b')):]) <= max(1, _lanes_max(envs, m.group('b'))):
                continue   # <base><k> is a lane only within its base's lanes.max (envy le())
            m2 = re.match(r'^.+-(?P<b>[a-z]+)$', n)
            out += [n] if m2 and m2.group('b') in bn else [f'{n}-{bn[i - 1]}' for i in range(1, max(1, _lanes_max(envs, n)) + 1)]
    else:
        for n in envs:
            m = re.match(r'^(?P<b>.+?)\d+$', n)
            if m and m.group('b') in envs and int(n[len(m.group('b')):]) <= _lanes_max(envs, m.group('b')):
                continue   # a lane override of its base: the base lists it (envy le())
            out += [n] + [f'{n}{i}' for i in range(2, _lanes_max(envs, n) + 1)]
    return list(dict.fromkeys(out))


_LANE_AL = {}


def lane_alias():
    """Normalize legacy lane aliases (<env>, <env><k>, <env>-<bird>) to the current lane naming scheme."""
    from _kit.config import setting
    key = json.dumps([_lane_scheme(), _envs(), setting('pool.names', None)], default=str)   # unsorted: env order sets lane-<nn> ids
    if key not in _LANE_AL:   # one build per config: a dashboard render calls lane_id ~3,600 times (was ~1 s)
        _LANE_AL.clear()
        _LANE_AL[key] = lane_alias_build()
    return dict(_LANE_AL[key])


def lane_alias_build():
    """lane_alias uncached: the alias map from the current config."""
    al = {}
    for r in lane_map():
        al[r['old']], al[r['bird']] = r['id'], r['id']
    if _lane_scheme() != 'bird':
        return al
    for l in lane_names():
        m = re.match(r'^(?P<p>.+)-(?P<b>[a-z]+)$', l)
        if m:
            i = next((i for i in range(1, 41) if bird_name(i).lower() == m.group('b').lower()), 0)
            if i:
                al[f"{m.group('p')}{i}" if i > 1 else m.group('p')] = l
    return al


def lane_id(name):
    """ConvertTo-KitLaneId: a record's resource name (<lane> · <service>, lane <lane>, <lane>) with an old lane id -> today's id."""
    al = {k.lower(): v for k, v in lane_alias().items()}   # a PS hashtable: keys case-insensitive
    m = re.match(r'^(?P<pre>lane )?(?P<id>[^\s·]+)(?P<rest> · .*)?$', str(name or ''), re.I)
    if al and m and m.group('id').lower() in al:
        return f"{m.group('pre') or ''}{al[m.group('id').lower()]}{m.group('rest') or ''}"
    return name


_LANE_RX = {}


def lane_text(text):
    """ConvertTo-KitLaneText: shown text with pool labels for lane ids (<env><k> as a word; a base env or lane-<nn> before ' · ' or after
    'env ' / 'lane '); state and logs keep the ids. kitbag.py ui-check LANE-ID."""
    if not text:
        return text
    al = lane_alias()
    key = json.dumps([_lane_scheme(), _envs(), al], default=str)
    if key not in _LANE_RX:
        dot = r'(?:·|&#0*183;|&middot;|(?i:&#x0*b7;))'
        rows = []
        for l in sorted(dict.fromkeys(lane_names() + list(al)), key=len, reverse=True):
            lb = pool_label('env', al.get(l, l))
            if lb == l:
                continue
            q = re.escape(l)   # the id first, its left context as a lookbehind after it: a literal prefix keeps sub fast on MB pages (6.9 MB dashboard: 2.7 s -> 0.03 s)
            if re.search(r'\d$', l) and not re.match(r'^lane-\d', l):
                rx = rf'{q}(?<![\w·./\-]{q})(?![\w·./\-])'
            else:
                ph = rf'(?<!phone {q})' if re.match(r'^lane-\d', l) else ''
                rx = rf'{q}(?:(?<![\w·./\-]{q}){ph}(?= {dot} )|(?<=\benv {q})(?![\w·./\-]|{dot})|(?<=\blane {q})(?![\w·./\-]|{dot}))'
            rows.append((re.compile(rx), lb.replace('\\', r'\\')))   # .NET Regex.Replace: case-sensitive
        _LANE_RX.clear()
        _LANE_RX[key] = rows
    for rx, lb in _LANE_RX[key]:
        text = rx.sub(lb, text)
    return text


def from_lane_label(name):
    """ConvertFrom-KitLaneLabel: a shown lane name (shop·Kestrel, shop-kestrel, any case) or an older id (nn: shop2, shop-kestrel) -> its id."""
    n = str(name or '').lower()
    for l in lane_names():
        if n in (pool_label('env', l).lower(), lane_slug(l).lower()):
            return l
    return next((r['id'] for r in lane_map() if n in (r['old'].lower(), r['bird'].lower())), name)


def build_owner(leaf, repo, top):
    """Attribute a build worktree path to its slot lease holder, lane label, or folder prefix."""
    tn = str(top or '').replace('\\', '/').rstrip('/')
    if tn:
        for s in status.read_json_files(paths.kit_path('wt-slots')):
            if isinstance(s, dict) and s.get('slot') and s.get('agent') and not s.get('parked') and str(s.get('path') or '').replace('\\', '/').rstrip('/').lower() == tn.lower():
                return str(s['agent'])
    o = leaf[:len(leaf) - len(repo) - 1] if repo and len(leaf) > len(repo) + 1 and leaf.lower().endswith(f'-{repo}'.lower()) else leaf.split('-')[0]
    m = re.match(r'^lane-(.+)$', o)
    if not m:
        return o
    return f"lane {pool_label('env', from_lane_label(m.group(1)))}"


# ---- helpers: wt refusals, git metadata files, and repo directory lookups
class WtError(Exception):
    """A failure inside a wt verb: crafty wt prints 'Wt FAILED: <msg>', exit 1."""


def g(d, *a, timeout=120):
    """G: git or WtError 'git <args>: <output>'."""
    r = git(d, *a, timeout=timeout)
    if r.code:
        raise WtError(f"git -C {d} {' '.join(a)}: {((r.out or '') + ' ' + (r.err or '')).strip()}")
    return r.out or ''


def branch_line(repo, branch, lines):
    """The line an existing branch was cut from: the one fewest commits apart (either side); '' = a new branch or a tie."""
    ref = next((r for r in (f'refs/remotes/origin/{branch}', f'refs/heads/{branch}') if git(repo, 'rev-parse', '--verify', '-q', r).code == 0), '')
    if not ref and git(repo, 'ls-remote', '--exit-code', '--heads', 'origin', f'refs/heads/{branch}').code == 0:
        git(repo, 'fetch', '-q', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}')
        ref = f'refs/remotes/origin/{branch}'
    if not ref:
        return ''
    git(repo, 'fetch', '-q', 'origin', *lines)
    ahead = {}
    for ln in lines:
        r = git(repo, 'rev-list', '--count', f'refs/remotes/origin/{ln}...{ref}')   # both sides: a line holding another (rm/x on main) ties on ..
        if r.code == 0 and (r.out or '').strip().isdigit():
            ahead[ln] = int(r.out.strip())
    best = sorted(ahead.items(), key=lambda x: x[1])
    return best[0][0] if len(best) == len(lines) > 1 and best[0][1] < best[1][1] else ''


def git_dir(d):
    """GitDir: the worktree's own git dir, absolute."""
    gd = git(d, 'rev-parse', '--git-dir').out.strip()
    return gd if not gd or osp.isabs(gd) else osp.join(d, gd)


def meta(d, k):
    """Meta <d> <k>: <git dir>/claude-<k> lines ([] when missing)."""
    f = osp.join(git_dir(d), f'claude-{k}')
    if not osp.exists(f):
        return []
    with open(f, encoding='utf-8', errors='replace') as h:
        return h.read().splitlines()


def set_meta(d, k, v):
    """Meta <d> <k> <v>."""
    write_atomic(osp.join(git_dir(d), f'claude-{k}'), f'{v}\n')


def _full(p):
    return osp.abspath(str(p)).rstrip('\\/')


def _same(a, b):
    return bool(a) and bool(b) and osp.normcase(_full(a)) == osp.normcase(_full(b))


def _origin_name(d):
    u = git(d, 'remote', 'get-url', 'origin').out.strip()
    return re.split(r'[/:\\]', re.sub(r'\.git$', '', u))[-1] if u else ''


def _warn(msg):
    print(f'WARNING: {msg}', file=sys.stderr)


def _setting(k, d=None):
    from _kit.config import setting
    return setting(k, d)


def _repos():
    from _kit.config import value
    return [r for r in value('repos', []) or [] if isinstance(r, dict)]


def _conf():
    from _kit.config import conf
    return conf()


def _mtime(p):
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0.0


# ---- branches: wt helpers (sync, commit, remove), branch verdicts, dependency links
def sync_generated(d, t, head0, mrs=''):
    """Sync-Generated: repos[].regenerate on a generated-only rebase conflict -> 'regenerated ...' | the refusal | ''."""
    from _kit.host import merged_mrs
    from _kit.net import split_command
    gen = [x for x in host.repo_conf(_origin_name(d), 'regenerate', []) or [] if isinstance(x, dict)]
    if not gen:
        return ''
    import fnmatch
    taken, gd, last = [], git_dir(d), ''

    def like(f, p):
        return fnmatch.fnmatch(f, str(p))
    for _ in range(1000):   # one round per rebased commit; the same commit twice stops it (sig)
        if not (osp.exists(osp.join(gd, 'rebase-merge')) or osp.exists(osp.join(gd, 'rebase-apply'))):
            break
        u = _lines(git(d, '-c', 'core.quotepath=false', 'diff', '--name-only', '--diff-filter=U'))
        other = [f for f in u if not any(like(f, x.get('path')) for x in gen)]
        sig = f"{git(d, 'rev-parse', '-q', '--verify', 'REBASE_HEAD').out.strip()}|{'|'.join(u)}"
        if sig == last:
            other = u
        if not u or other:
            return f"not only generated files conflict ({', '.join(other)})" + (f"; took the target's {', '.join(taken)}: after the rebase run repos[].regenerate run" if taken else '')
        last = sig
        for f in u:   # rebase: ours = target; none = target deleted it
            if git(d, 'checkout', '-q', '--ours', '--', f).code:
                git(d, 'rm', '-q', '--', f)
            else:
                git(d, 'add', '--', f)
        taken = list(dict.fromkeys(taken + u))
        step = 'continue' if git(d, 'diff', '--cached', '--quiet').code else 'skip'   # only generated changes
        git(d, '-c', 'core.editor=true', 'rebase', f'--{step}')
    if not taken:
        return 'the rebase stopped without a conflict'
    mr = re.split(r'[!/#]', mrs)[-1] if mrs else ''
    if not mrs:
        with contextlib.suppress(Exception):
            mr = str((merged_mrs(d, g(d, 'rev-parse', '--abbrev-ref', 'HEAD').strip(), t, 'opened') or [{}])[0].get('iid') or '')
    runs = list(dict.fromkeys(c for x in gen if any(like(f, x.get('path')) for f in taken) for c in (x.get('run') if isinstance(x.get('run'), list) else [x.get('run')])
                              if c and (mr or '{mr}' not in str(c))))
    for c in runs:
        tok = split_command(c, {'mr': mr, 'target': t})
        r = run_exe(tok[0], tok[1:], 900, cwd=d)
        if r.code:
            git(d, 'reset', '-q', '--hard', head0)
            git(d, 'rebase', f'origin/{t}')
            return f"regenerate failed (exit {r.code}): {c}\n" + '\n'.join(f'{r.err or ""}{r.out or ""}'.strip().split('\n')[-5:])
    own = g(d, 'rev-list', '--count', f'origin/{t}..HEAD').strip() != '0'   # none: every commit only changed generated files
    git(d, 'add', '-A', '--', *taken)
    if git(d, 'diff', '--cached', '--quiet').code:
        if own:
            g(d, 'commit', '-q', '--amend', '--no-edit')
        else:
            g(d, 'commit', '-q', '-m', f"chore: regenerate {', '.join(taken)}")
            own = True
    br = g(d, 'rev-parse', '--abbrev-ref', 'HEAD').strip()
    pushed = ''
    if not git(d, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{br}').code and br != t and own:
        g(d, 'push', '-q', '--force-with-lease', 'origin', f'HEAD:refs/heads/{br}')
        pushed = f'; pushed {br}: run devtools.py merge again'
    return f"regenerated {', '.join(taken)} (target's copy + {len(runs)} command(s)" + ('' if mr else ', no MR yet: {mr} commands skipped') + f'){pushed}'


def _is_task_id(name):
    """A slashless name that is the tracker's task-id form (tracker.task_tag_rx, the rx branch naming uses)."""
    from _kit import tracker
    try:
        return '/' not in name and bool(re.fullmatch(tracker.task_tag_rx().replace('(?<id>', '(?P<id>'), name))
    except re.error:
        return False


def keep_branch_rx(repo):
    """Build regex matching protected branches (lanes, main lines, deploy branches, origin/HEAD)."""
    from _kit.host import main_lines, protected_branches
    name = _origin_name(repo)
    lanes = [x for l in lane_names() for x in (f'localenv/{l}', lane_branch(l), f'{lane_branch(l)}-*')]
    oh = re.sub(r'^origin/', '', git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip())
    allb = list(protected_branches() or []) + lanes + list(main_lines(name) or []) + [str(x.get('branch') or '') for x in host.repo_conf(name, 'deploys', []) or [] if isinstance(x, dict)] + [oh]
    return '^(' + '|'.join(re.escape(str(x)).replace(r'\*', '.+') for x in dict.fromkeys(b for b in allb if b)) + ')$'


def branch_verdict(repo, branch, ctx, idle_hours=2.0, ignore_checkout=False):
    """Decide whether a local branch can be pruned -> {branch, delete, why} using cached repo refs and MR state."""
    import time
    from _kit.host import merged_mrs

    def v(go, why):
        return {'branch': branch, 'delete': bool(go), 'why': why}
    if not ctx.get('keep'):
        ctx['keep'] = keep_branch_rx(repo)
    if ctx.get('out') is None:
        ctx['out'] = {w['branch']: w['path'] for w in worktrees(repo) if w['branch']}
    if ctx.get('bases') is None:
        tg = host.repo_conf(_origin_name(repo), 'target', '')
        bs = [git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip(), f'origin/{tg}' if tg else '']
        ctx['bases'] = list(dict.fromkeys(b for b in bs if b and git(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/{b}').out.strip()))
    if re.search(ctx['keep'], branch):
        return v(False, 'protected (default, target or deploy branch)')
    if not ignore_checkout and ctx['out'].get(branch):
        return v(False, f"checked out in {ctx['out'][branch]}")
    if ctx.get('refs') is None:
        ctx['refs'] = {}
        for l in _lines(git(repo, 'for-each-ref', '--format=%(refname)%09%(objectname)%09%(upstream:short)%09%(upstream:track)', 'refs/heads')):
            n, _, rest = l.partition('\t')
            ctx['refs'][n[11:]] = rest
    tip, up, track = (str(ctx['refs'].get(branch) or '').split('\t') + ['', '', ''])[:3]
    if not tip:
        return v(False, 'no such branch')
    m = re.search(r'@\{(\d+)\}', git(repo, 'reflog', 'show', '-1', '--format=%gd', '--date=unix', f'refs/heads/{branch}').out)
    t = m.group(1) if m else git(repo, 'log', '-1', '--format=%ct', tip).out.strip()   # last move, not commit time
    if t and idle_hours > 0:
        age = (time.time() - int(t)) / 3600
        if age < idle_hours:
            return v(False, f'moved {round(age * 60)} min ago')
    if ctx.get('merged') is None:
        ctx['merged'] = {b: _lines(git(repo, 'for-each-ref', f'--merged=refs/remotes/{b}', '--format=%(refname)', 'refs/heads')) for b in ctx['bases']}
    for b in ctx['bases']:
        if f'refs/heads/{branch}' in ctx['merged'][b]:
            return v(True, f'merged into {b}')
    # a wip snapshot (origin/wip/*) holds unmerged work, never a push: release deleted a handoff's only copy (tidy-24)
    on = next((x for x in _lines(git(repo, 'for-each-ref', '--contains', tip, '--format=%(refname:short)', 'refs/remotes/origin')) if not x.startswith('origin/wip/')), '')
    if not on:   # MR / PR refs keep pushed work after its branch is deleted
        if ctx.get('mrRefs') is None:
            ctx['mrRefs'] = {}
            r = git(repo, 'ls-remote', 'origin', 'refs/merge-requests/*/head', 'refs/pull/*/head', timeout=30)   # param-ok: hang bound
            for l in (r.out or '').split('\n') if not r.code else []:
                s, _, ref = l.strip().partition('\t') if '\t' in l else l.strip().partition(' ')
                if ref.strip():
                    ctx['mrRefs'][s] = ref.strip()
        on = ctx['mrRefs'].get(tip, '')
    mi = re.match(r'^(?:mr|pr)[-_]?(\d+)$', branch)
    iid = mi.group(1) if mi else ''
    if not on and re.match(r'^(lane|localenv)/', branch):
        own = [x for x in _lines(git(repo, 'log', '--format=%s', tip, '--not', '--remotes=origin')) if not re.match(r'^localenv (layer|prepare) ', x)]
        return v(not own, f'dead lane, {len(own)} commit(s) beyond its test merges' if own else 'dead lane: only local test merges')
    if not on:   # squash-merged: the tip inside a merged MR's head, or a rebased copy of it
        for mm in (merged_mrs(repo, '', '', 'merged', iid) if iid else merged_mrs(repo, branch)) or []:
            sha = str(mm.get('sha') or '')
            if not sha:
                continue
            if sha == tip:
                ok = True
            else:
                if git(repo, 'cat-file', '-e', f'{sha}^{{commit}}').code:
                    git(repo, 'fetch', '-q', 'origin', sha)
                ok = git(repo, 'merge-base', '--is-ancestor', tip, sha).code == 0 or test_kit_rebased_copy(repo, tip, sha)
            if ok:
                return v(True, f"MR merged, tip in its head ({f'!{iid}' if iid else sha[:8]})")
        n = git(repo, 'rev-list', '--count', tip, '--not', '--exclude=origin/wip/*', '--remotes=origin').out.strip()
        return v(False, f'{n} commit(s) on no remote branch or MR' + (f' (upstream {up} gone)' if track == '[gone]' else ''))
    if track == '[gone]':
        return v(True, f'upstream {up} gone, tip on the host ({on})')
    if (up and re.sub(r'^origin/', '', up) == branch) or git(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{branch}').out.strip():
        if tip in [str(x.get('sha') or '') for x in merged_mrs(repo, branch) or []]:
            return v(True, 'MR merged at its tip')
        return v(False, f'open: origin/{branch} not merged')
    return v(True, f'local copy, its commits are on the host ({on})')


def _exclude_add(common, rels):
    ex = osp.join(common, 'info', 'exclude')
    os.makedirs(osp.dirname(ex), exist_ok=True)
    have = open(ex, encoding='utf-8', errors='replace').read().splitlines() if osp.exists(ex) else []
    add = [r for r in rels if r not in have]
    if add:
        with open(ex, 'a', encoding='utf-8') as h:
            h.write(''.join(f'{r}\n' for r in add))


def add_wt_root(rt):
    """Add-WtRoot: the worktree root exists, git-excluded in an outer repo."""
    os.makedirs(rt, exist_ok=True)
    r = git(rt, 'rev-parse', '--show-toplevel')
    if r.code or not r.out.strip():
        return
    outer, full = _full(r.out.strip()), _full(rt)
    rel = full[len(outer):].lstrip('\\/').replace('\\', '/')
    if full.lower().startswith(outer.lower()) and rel and git(outer, 'check-ignore', '-q', rel + '/').code:   # already ignored (a test root under .runtime/): no exclude line
        _exclude_add(git(outer, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip(), ['/' + rel + '/'])


def resolve_wt_repo(rr):
    """Resolve-WtRepo: a path, else repos[].checkout, else <reposRoot>/<name>."""
    if not osp.exists(rr):
        c = _conf()
        hit = next((x for x in (host.repo_conf(rr, 'checkout', None), osp.join(c.repos_root, rr)) if x and osp.exists(x)), None)
        if not hit:
            raise WtError(f'no repo {rr} (not a folder, no kit.local.json repos[] checkout, not under {c.repos_root}): pass the checkout path')
        rr = hit
    return _full(rr)


def wt_sync_skip(d, t):
    """Get-WtSyncSkip: the target touched none of this branch's files -> the skip line, else ''."""
    from crafty.lib.process_gates import get_step
    th = git(d, 'diff', '--name-only', f'HEAD...origin/{t}')
    mine = _lines(git(d, 'diff', '--name-only', f'origin/{t}...HEAD'))
    theirs = _lines(th)
    if th.code or not theirs or str(get_step('steps.dev.precheck.BEHIND')) != 'off' or str(host.repo_conf(_origin_name(d), 'mergeMethod', '') or '') == 'ff' \
            or any(x in mine for x in theirs):
        return ''
    return f"rebase skipped: origin/{t} changed {len(theirs)} file(s), none of this branch's: merge as is"


def wt_repo_conf(rp):
    """Get-WtRepoConf: the repos[] entry whose checkout is rp."""
    return next((x for x in _repos() if x.get('checkout') and osp.exists(str(x['checkout'])) and _same(x['checkout'], rp)), None)


def hooks_dir(rc):
    """Get-WtHooksDir: repos[].hooksPath, default .husky."""
    return str((rc or {}).get('hooksPath') or '.husky')


def copy_hook_dirs(path, sources, hd='.husky'):
    """Copy-HookDirs: each source's <hooksDir>/_ (3 levels, no node_modules) into the worktree when missing."""
    import shutil
    for hs in dict.fromkeys(_full(s) for s in sources if s and osp.exists(s)):
        for root, dirs, _f in os.walk(hs):
            depth = root[len(hs):].count(os.sep)
            if 'node_modules' in root or depth > 3:
                dirs[:] = []
                continue
            if '_' in dirs and osp.basename(root) == osp.basename(hd):
                to = osp.join(path, osp.join(root, '_')[len(hs):].lstrip('\\/'))
                if not osp.exists(to):
                    shutil.copytree(osp.join(root, '_'), to)


def dep_source(rp, tg):
    """Get-WtDepSource: linkFromByTarget.<t> / linkFrom, else the worktree on a feature target; a missing one: WtError."""
    from _kit.host import main_lines
    rc = wt_repo_conf(rp)
    if not rc:
        return []
    lb = rc.get('linkFromByTarget') or {}
    cand = lb.get(tg) if isinstance(lb, dict) and lb.get(tg) else rc.get('linkFrom') if rc.get('linkFrom') and tg == rc.get('target') else []
    cand = [str(x) for x in (cand if isinstance(cand, list) else [cand]) if x]
    if not cand and tg and tg not in (main_lines(rc.get('name')) or []):
        at = ''
        for l in _lines(git(rp, 'worktree', 'list', '--porcelain')):
            if l.startswith('worktree '):
                at = l[9:]
            elif l == f'branch refs/heads/{tg}':
                cand = [at]
                break
    for c in cand:
        if not osp.exists(c):
            raise WtError(f'kit.local.json dep source {c} ({osp.basename(rp)}, target {tg}) is missing: create it (git worktree add --detach <path> origin/{tg} + frozen-lockfile install) or fix kit.local.json')
    return cand


def dep_stores(links=False):
    """Inspect configured repos[].linkFrom / linkFromByTarget and _deps-* stores -> [{path, exists, refs, links}]."""
    from _kit.os_ import _is_link, _link_target
    from _kit.paths import common_dir
    st: dict = {}

    def key(p):
        return str(p).replace('\\', '/').rstrip('/').lower()

    def add(p, ref):
        k = key(p)
        if k not in st:
            st[k] = {'path': str(p).replace('\\', '/').rstrip('/'), 'exists': osp.isdir(p), 'refs': [], 'links': []}
        if ref:
            st[k]['refs'].append(ref)
    for rc in _repos():
        if rc.get('linkFrom'):
            add(rc['linkFrom'], f"repos[{rc.get('name')}].linkFrom")
        for t, ps in (rc.get('linkFromByTarget') or {}).items():
            for p in (ps if isinstance(ps, list) else [ps]):
                if p:
                    add(p, f"repos[{rc.get('name')}].linkFromByTarget.{t}")
    roots = sorted({key(x) for x in [osp.dirname(s['path']) for s in st.values()] + list(_conf().worktree_roots) if x and osp.isdir(x)})
    for par in roots:
        for n in sorted(os.listdir(par)):
            if n.startswith('_deps-') and osp.isdir(osp.join(par, n)):
                add(osp.join(par, n), '')
    if links:
        def hit(tgt, l):
            n, tk = 0, key(tgt)
            for s in list(st):
                if tk and (tk == s or tk.startswith(f'{s}/')):
                    st[s]['links'].append(str(l).replace('\\', '/'))
                    n += 1
            return n
        for rc in _repos():
            co = str(rc.get('checkout') or '')
            gd = common_dir(co) if co and osp.exists(osp.join(co, '.git')) else None
            if not gd:
                continue
            wd = osp.join(gd, 'worktrees')
            lfs = [osp.join(wd, n, 'claude-links') for n in (os.listdir(wd) if osp.isdir(wd) else [])] + [osp.join(gd, 'claude-links')]
            for lf in [x for x in lfs if osp.exists(x)]:
                for l in [x for x in open(lf, encoding='utf-8', errors='replace').read().splitlines() if x]:
                    if not osp.lexists(l):
                        continue
                    if _is_link(l):
                        hit(_link_target(l), l)
                    else:   # a real node_modules of per-package links (set_node_modules)
                        for c in (osp.join(l, n) for n in (os.listdir(l) if osp.isdir(l) else [])):
                            if _is_link(c) and hit(_link_target(c), l):
                                break
    return list(st.values())


def dep_stores_unnamed():
    """Discover dependency store folders on disk not matched by config alongside their active links."""
    un = [x for x in dep_stores() if x['exists'] and not x['refs']]
    return [x for x in dep_stores(links=True) if x['exists'] and not x['refs']] if un else []


def format_dep_store(s):
    """Format-KitDepStore: one line per store."""
    ls = s['links']
    return (f"{s['path']}: " + ('' if s['exists'] else 'MISSING on disk; ') + (f"named by {', '.join(s['refs'])}" if s['refs'] else 'no repos[].linkFrom / linkFromByTarget names it')
            + f'; {len(ls)} worktree link(s) into it' + (f" ({', '.join(ls[:2])}{', ...' if len(ls) > 2 else ''})" if ls else '')
            + (': in use' if s['refs'] or ls else ': a true orphan'))


def dep_hash(pkg):
    """DepHash: dependencies + devDependencies as name@version;..."""
    p = read_json(pkg)
    if not isinstance(p, dict):
        return ''
    return ';'.join(f'{k}@{v}' for sec in ('dependencies', 'devDependencies') if isinstance(p.get(sec), dict) for k, v in sorted(p[sec].items()))


DEP_LOCKS, _DEP_PRINTS = ('yarn.lock', 'package-lock.json', 'pnpm-lock.yaml', 'bun.lock'), {}


def dep_print(d):
    """DepPrint: the root lockfile's sha1 (line ends normalised), else the root package.json's deps; '' when neither."""
    import hashlib
    for n in DEP_LOCKS:
        f = osp.join(d, n)
        if osp.isfile(f):
            st = os.stat(f)
            k = (osp.normcase(osp.abspath(f)), st.st_mtime_ns, st.st_size)
            if k not in _DEP_PRINTS:   # a lockfile is MBs: hash it once per change
                with open(f, 'rb') as fh:
                    body = fh.read().replace(b'\r\n', b'\n')
                _DEP_PRINTS[k] = f'{n}:{hashlib.sha1(body).hexdigest()}'
            return _DEP_PRINTS[k]
    h = dep_hash(osp.join(d, 'package.json'))
    return f"package.json:{hashlib.sha1(h.encode()).hexdigest()}" if h else ''


def _dep_lines(d, lock):
    """The lockfile's distinct lines (package.json: its name@version deps) -> a set, for the nearest-store score."""
    if lock == 'package.json':
        return set(dep_hash(osp.join(d, lock)).split(';')) - {''}
    try:
        with open(osp.join(d, lock), 'rb') as fh:
            return {x.strip() for x in fh.read().splitlines()} - {b''}
    except OSError:
        return set()


def match_dep_store(wt, srcs):
    """Match-DepStore: srcs with the store whose dependency files match wt's first (exact, else the most shared lockfile lines;
    named stores, then _deps-* beside them) -> (srcs, note)."""
    srcs, want = [str(x) for x in srcs or [] if x], dep_print(wt)
    if not srcs or not want:
        return srcs, ''
    k = lambda p: osp.normcase(osp.abspath(p)).rstrip('\\/')
    mine, lock = {k(s) for s in srcs}, want.split(':')[0]
    pars = dict.fromkeys(osp.dirname(osp.abspath(s).rstrip('\\/')) for s in srcs)
    cands = [s for s in srcs + [osp.join(p, n) for p in pars if osp.isdir(p) for n in sorted(os.listdir(p)) if n.startswith('_deps-') and k(osp.join(p, n)) not in mine]
             if osp.isdir(s)]   # an unnamed store only when no named one matches
    hit, note = next((s for s in cands if dep_print(s) == want), None), ''
    if not hit:   # a branch a few packages off its store: the nearest install beats the first named one
        have = _dep_lines(wt, lock)
        score = {s: len(have & _dep_lines(s, lock)) for s in cands}
        hit = max(cands, key=score.get, default=None)   # ties: the first, named before unnamed
        if not hit or not score[hit]:
            return srcs, f"no dependency store matches {wt}'s {lock}: linked {srcs[0]} (make one: crafty configuration.md \"Dependency stores\")"
        note = (f"no dependency store matches {wt}'s {lock} exactly: linked the nearest, {hit} ({score[hit]} of {len(have)} lines shared; "
                'reinstall it or make one: crafty configuration.md "Dependency stores")')
    if k(hit) == k(srcs[0]):
        return srcs, note
    return [hit, *(s for s in srcs if k(s) != k(hit))], note or f"dependency store {hit} matches {wt}'s {lock}: linked first"


def stale_deps_note(nm):
    """Get-StaleDepsNote: a lock file newer than the install -> the warning, else ''."""
    import datetime as dt
    at = max((osp.join(nm, x) for x in ('.yarn-integrity', '.package-lock.json', '.modules.yaml') if osp.lexists(osp.join(nm, x))), key=_mtime, default=nm if osp.lexists(nm) else '')
    if not at:
        return ''
    new = [osp.join(osp.dirname(nm), x) for x in ('yarn.lock', 'package-lock.json', 'pnpm-lock.yaml', 'package.json')]
    new = [x for x in new if osp.exists(x) and _mtime(x) > _mtime(at) + 60]
    if not new:
        return ''
    f = lambda t: dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M')
    return (f'{nm} was installed {f(_mtime(at))}, before {osp.basename(new[0])} changed ({f(_mtime(new[0]))}): packages added since are missing; '
            'reinstall that source (frozen lockfile), then link')


def dep_link_defaults():
    """Get-DepLinkDefaults: linkDefaults [{markers, dir}]; unset = node_modules + .venv ([] = link nothing)."""
    l = _setting('linkDefaults', None)
    if isinstance(l, list):
        return [x for x in l if isinstance(x, dict) and x.get('dir') and x.get('markers')]
    return [{'markers': ['package.json'], 'dir': 'node_modules'}, {'markers': ['pyproject.toml', 'requirements.txt'], 'dir': '.venv'}]


def add_dep_links(path, srcs, target):
    """Add-DepLinks: per package folder a link from the first source that has it -> the links made."""
    from _kit.os_ import dir_link, set_node_modules
    srcs = [srcs] if isinstance(srcs, str) else list(srcs)
    made, ld = [], dep_link_defaults()

    def pick(sub):
        return next((s for s in srcs if osp.exists(osp.join(s, sub))), srcs[0])
    for e in [x for x in ld if x['dir'] != 'node_modules']:
        for mk in [x for x in _lines(git(path, 'ls-files', '--', *[y for m in e['markers'] for y in (m, f'*/{m}')])) if 'node_modules/' not in x]:
            rel = osp.dirname(mk) or '.'
            src = pick(osp.join(rel, e['dir']))
            fr, to = osp.normpath(osp.join(src, rel, e['dir'])), osp.normpath(osp.join(path, rel, e['dir']))
            if osp.exists(fr) and not osp.exists(to):
                dir_link(to, fr)
                made.append(to)
    if not any(x['dir'] == 'node_modules' for x in ld):
        return made
    for pj in [x for x in _lines(git(path, 'ls-files', '--', 'package.json', '*/package.json')) if 'node_modules/' not in x]:
        rel = osp.dirname(pj) or '.'
        src = pick(osp.join(rel, 'node_modules'))
        fr, to = osp.normpath(osp.join(src, rel, 'node_modules')), osp.normpath(osp.join(path, rel, 'node_modules'))
        if osp.exists(fr) and not osp.exists(to):
            set_node_modules(to, fr, src, path)
            made.append(to)
            if dep_hash(osp.join(path, pj)) != dep_hash(osp.join(src, pj)):
                _warn(f'{pj} deps differ from {src}: linked node_modules may be wrong.' + (f' Use -LinkFrom <a {target} checkout with matching installs>.' if target else ''))
            old = stale_deps_note(fr)
            if old:
                _warn(old)
    return made


def _st_path(line):
    return line[3:].strip('"')


def wt_dirty(d):
    """Get-WtDirty: porcelain status minus the worktree's own links and untracked test-run output."""
    from crafty.lib.stack_presets import test_runners
    mine = [osp.relpath(x, d).replace('\\', '/') for x in meta(d, 'links') if x]
    ig = _setting('commit.ignore', None)
    ig = ig if ig is not None else [r.get('ignore') for r in test_runners() or [] if isinstance(r, dict)]
    spec = [f':(glob){x}' for y in (ig if isinstance(ig, list) else [ig]) for x in (y if isinstance(y, list) else [y]) if x]
    out_u = _lines(git(d, 'ls-files', '-o', '--exclude-standard', '--', *spec)) if spec else []
    st = _lines(git(d, 'status', '--porcelain', *(['--untracked-files=all'] if out_u else [])))
    return [x for x in st if _st_path(x).rstrip('/') not in mine and not (x.startswith('??') and _st_path(x) in out_u)]


# ---- sweep: repos and their worktrees (the rest of the sweep: see the handoff)
def repo_dirs():
    """List primary git checkouts across repos[].checkout, reposRoot, and the kit itself."""
    from _kit.paths import common_dir
    c, seen, out = _conf(), set(), []
    cand = [str(r.get('checkout') or '') for r in _repos()]
    if c.repos_root and osp.isdir(c.repos_root) and osp.exists(c.config_file or ''):
        cand += [osp.join(c.repos_root, n) for n in sorted(os.listdir(c.repos_root)) if osp.exists(osp.join(c.repos_root, n, '.git'))]
    for d in [x for x in cand + [c.kit] if x and osp.isdir(x)]:
        gd = str(common_dir(_full(d)) or '').strip().lower()
        if gd and gd not in seen:
            seen.add(gd)
            out.append(_full(d))
    return out


def worktrees(repo):
    """Return git worktrees for repo as [{path, branch, head}] with forward slashes."""
    out, cur = [], None
    for l in (git(repo, 'worktree', 'list', '--porcelain').out or '').splitlines() + ['']:
        if l.startswith('worktree '):
            cur = {'path': l[9:].replace('\\', '/'), 'branch': '', 'head': ''}
        elif not l.strip():
            if cur:
                out.append(cur)
            cur = None
        elif cur and l.startswith('branch refs/heads/'):
            cur['branch'] = l[18:]
        elif cur and l.startswith('HEAD '):
            cur['head'] = l[5:]
    return out


# ---- pool: pool size, slots, waits, lease rows
def checkout_name(repo):
    """Resolve configured repo display name for checkout directory d (repos[] match, origin leaf, or folder)."""
    for x in _repos():
        if x.get('name') and x.get('checkout') and osp.exists(str(x['checkout'])) and _same(x['checkout'], repo):
            return str(x['name'])
    return _origin_name(repo) or osp.basename(_full(repo))


def pool_size(repo):
    """Return pool slot capacity for repo (repos[].poolSize, pool.size, or 0 for the kit itself)."""
    if _same(repo, _conf().kit):
        return 0
    n = host.repo_conf(checkout_name(repo), 'poolSize', None)
    return int(n) if n is not None else int(params.num('pool.size', None, checkout_name(repo)))


def slots(repo):
    """List pooled worktree slots under repo marked by <gitDir>/claude-slot ordered by slot n."""
    rl, out = osp.basename(_full(repo)), []
    for w in worktrees(repo):
        gd = _gitdir(w['path'])
        sf = osp.join(gd, 'claude-slot') if gd else ''
        if not sf or not osp.exists(sf):
            continue
        with open(sf, encoding='utf-8', errors='replace') as h:
            n = int((h.readline() or '0').strip() or 0)
        out.append({'n': n, 'name': slot_name(n, rl), 'path': w['path'], 'branch': w['branch'], 'head': w['head'], 'gitDir': gd,
                    'file': slot_file(osp.basename(w['path'].rstrip('/')))})
    return sorted(out, key=lambda s: s['n'])


def _lease_alive(o):
    from _kit.proc import pid_alive
    return leases.live(o) or bool(o.get('maker') and pid_alive(int(o['maker']), o.get('makerStart')))


def use_pool_total(repo, reserve):
    """Use-KitPoolTotal: pool.total room -> reserve() under the total.pool lock, ''; else the wait reason."""
    t = int(params.num('pool.total'))
    if t < 1:
        reserve()
        return ''
    with locked(osp.join(paths.kit_path('wt-slots', create=True), 'total.pool')):
        used = 0
        cos = dict.fromkeys(_full(x) for x in [str(r['checkout']) for r in _repos() if r.get('checkout') and osp.exists(str(r['checkout']))] + [repo] if x)
        for co in cos:
            crl, cs = osp.basename(co), slots(co)
            have, cps = {s['n'] for s in cs}, pool_size(co)
            used += len(cs) + sum(1 for n in range(1, cps + 1) if n not in have and (lambda o: bool(o and o.get('creating') and _lease_alive(o)))(read_slot_lease(slot_file(slot_leaf(n, crl)))))
        if used < t:
            reserve()
            return ''
        return f'pool.total {t} reached (all repos; slots are permanent: a free slot of this repo or a higher pool.total)'


def remove_pool_waits(agent):
    """Remove queued wt lease waits held by agent and return cleaned slot names."""
    wd, out = osp.join(paths.kit_path('wt-slots', create=True), 'wait'), []
    for n in sorted(os.listdir(wd)) if osp.isdir(wd) else []:
        f = osp.join(wd, n)
        if n.endswith('.json') and agent and str((read_slot_lease(f) or {}).get('agent') or '') == agent:
            with contextlib.suppress(OSError):
                os.remove(f)
            out.append(n[:-5])
    return out


def pool_waiter_gone(agent, since):
    """Return True if an agent holding a queued pool wait has disappeared from the board."""
    rows = [r for r in status.read_json_files(paths.kit_path('board')) if agent and str(r.get('agent') or '') == agent]
    s = clock.parse(since, naive=True) or clock.parse('0001-01-01', naive=True)
    return not any(str(r.get('status') or '') != 'left' for r in rows) and any((clock.parse(r.get('beat'), naive=True) or s) >= s and r.get('beat') for r in rows)


def move_slot_lease(l):
    """Move-KitSlotLease: a dead holder's slot lease moves to the live agent whose board row lists the slot -> True."""
    from _kit.leases import write_lease_log
    from _kit.proc import pid_alive
    from _kit.status import last_activity
    if not (l.get('slot') and l.get('path')) or l.get('parked') or l.get('creating'):
        return False
    mp, now, beat = _full(l['path']), clock.now(naive=True), params.num('idle.beatMinutes')

    def alive(r):
        if r.get('pid') and pid_alive(int(r['pid']), r.get('pidStart')):
            return True
        a = last_activity(str(r.get('transcript') or ''), r, str(r.get('tool') or ''))
        return bool(a and (now - a).total_seconds() / 60 < beat)
    row = next((r for r in status.read_json_files(paths.kit_path('board')) if r.get('agent') and str(r.get('status') or '') != 'left'
                and not (str(r.get('agent')) == str(l.get('agent') or '') and str(r.get('session') or '') == str(l.get('session') or ''))
                and any(x and _same(x, mp) for x in r.get('worktrees') or []) and alive(r)), None)
    if not row:
        return False
    write_lease_log('reclaim', 'slot', str(l['slot']), l, f"reclaim: moved to {row['agent']}, whose board row lists the slot ({l.get('agent')} has no live holder)")
    l.update(agent=str(row['agent']), session=str(row.get('session') or ''), run=str(row.get('run') or ''))
    for k in ('pid', 'pidStart', 'holderPid', 'holderStart', 'holder'):
        l[k] = row.get(k)
    l.update(at=paths.kit_stamp(), seen=paths.kit_stamp('stored', now), graceLeft=None, graceMin=None, released=None)
    f = slot_file(osp.basename(mp))
    if osp.exists(f):
        write_atomic(f, json.dumps(l, indent=2, default=str))
    write_lease_log('acquire', 'slot', str(l['slot']), l)
    return True


def lease_session(agent, verb):
    """Resolve-KitLeaseSession: the caller's board session, else the one live row named agent or <role>-agent."""
    rows = [r for r in status.read_json_files(paths.kit_path('board')) if str(r.get('status') or '') != 'left' and r.get('session')]
    with contextlib.suppress(Exception):
        s = importlib.import_module('crafty.lib.supervise_report').find_caller_session(verb, rows)
        if s:
            return str(s)
    by = [r for r in rows if agent and (str(r.get('agent')) == agent or str(r.get('agent')).endswith(f'-{agent}'))]
    return str(by[0]['session']) if len(by) == 1 else ''


def live_lease_row(l):
    """Look up live board row matching lease session ID, else None."""
    if not str(l.get('session') or ''):
        return None
    r = read_json(osp.join(paths.kit_path('board'), f"{l['session']}.json"))
    return r if isinstance(r, dict) and str(r.get('status') or '') != 'left' and not r.get('takenOverBy') and leases.holder_alive(r) is not False else None


def slot_board_holder(l):
    """Return live board row holding slot l within board.rowHours, else None."""
    r = live_lease_row(l) if l.get('slot') else None
    b = clock.parse((r or {}).get('beat') or (r or {}).get('joined'), naive=True)
    return r if b and (clock.now(naive=True) - b).total_seconds() / 3600 < params.num('board.rowHours') else None


# ---- lease: wt lease / pool slot allocation (o = parsed wt CLI namespace)
def branch_refs(repo):
    """The local branches and what origin has now (a stale origin/<x> ref is not trusted), as refnames."""
    return _lines(git(repo, 'for-each-ref', '--format=%(refname)', 'refs/heads')) + [x.split('\t')[-1] for x in _lines(git(repo, 'ls-remote', '--heads', 'origin'))]


def new_branch_clash(repo, branch, refnames=None):
    """ref_name_clash against branch_refs."""
    return ref_name_clash(branch, branch_refs(repo) if refnames is None else refnames)


def ref_name_prefix(branch, refnames):
    """A name that starts exactly one existing branch (a cut-off copy of it) -> that branch, else ''."""
    if not re.match(r'[^/]+/(?:[A-Z]+-[a-z0-9]+|[a-z0-9]+)-', branch):   # the cut keeps <type>/ and the whole task tag: a stub never takes another's branch
        return ''
    hit = {n for n in (re.sub(r'^refs/(?:heads|remotes/origin)/', '', r) for r in refnames) if n.startswith(branch) and n != branch and not n.startswith(branch + '/')}
    return next(iter(hit)) if len(hit) == 1 else ''


def ref_name_clash(branch, refnames):
    """A new branch name that is a parent or a child path of an existing branch (`fix` vs `fix/x`) -> that branch, else ''."""
    have = {re.sub(r'^refs/(?:heads|remotes/origin)/', '', r) for r in refnames}
    parts = branch.split('/')
    return next((n for n in sorted(have) if n.startswith(branch + '/') or n in {'/'.join(parts[:i]) for i in range(1, len(parts))}), '')


def prior_named_override(task):
    """Return override reason when prior-work check found only sibling launch-named tasks, else ''."""
    import time
    np = (read_state(paths.task_file(task)) or {}).get('prior') or {} if task else {}
    nf = [f for f in np.get('found') or [] if f and f.get('kind') not in ('', None, 'doc', 'qa')]
    at = clock.parse(np.get('at'), naive=True)
    if not nf or any(f.get('kind') != 'task' for f in nf) or not at or (clock.now(naive=True) - at).total_seconds() / 3600 >= params.num('prior.validHours'):
        return ''
    ld = paths.kit_path('launches')
    for n in sorted(os.listdir(ld)) if osp.isdir(ld) else []:
        f = osp.join(ld, n)
        if n.endswith('.json') and _mtime(f) > time.time() - 14 * 86400:
            na = (read_json(f) or {}).get('areaTasks')
            if isinstance(na, dict) and task in [str(v) for v in na.values()]:
                return f"launch-named {task}: only like-titled tasks ({', '.join(str(x.get('ref')) for x in nf)})"
    return ''


def _task_items():
    try:
        return importlib.import_module('crafty.lib.task_items')
    except ImportError as e:
        raise NotImplementedError('crafty.lib.task_items (task_branch, test_task_branch) is not ported yet') from e


def _dump(o):
    return json.dumps(o, indent=2, default=str)


def _prior_gate(o, repo, what, claim_it=True):
    """wt new / lease's prior-work gate + the task index claim (Assert-KitPrior, Update-KitTaskIndex)."""
    from _kit.jsonio import update_task_index
    from _kit.tracker import assert_prior, task_tag_rx
    tx = task_tag_rx()
    m = re.search(tx, o.branch) if tx else None
    tk = o.task or (m.group('id') if m and 'id' in m.groupdict() else '')
    assert_prior(tk, repo, f'{what} {o.branch}', o.override or prior_named_override(tk), o.branch)
    if tk and claim_it:
        def claim(x):
            if x.get('prior'):
                x['prior']['claimed'] = list(dict.fromkeys([c for c in (x['prior'].get('claimed') or []) + [o.branch] if c]))
        update_task_index(tk, claim)
    return tk


def wt_lease(o):
    """Lease a pooled worktree slot for o.branch (queuing fairly when busy) and return summary lines."""
    import uuid
    from _kit import log as klog
    from _kit.host import resolve_target
    from _kit.leases import new_lease, update_lease, write_lease_log
    from _kit.net import poll_wait
    from _kit.proc import holder, pid_alive, pid_start
    from crafty.lib import wt as W
    if not o.agent:
        o.agent = str((klog.who() or {}).get('agent') or '')
    if str(o.branch or '').strip().lower() in ('unknown', 'none', 'null', '-', 'head'):   # a placeholder (HEAD too) is no branch: the current branch, the re-lease default or the missing-arg error follows
        o.branch = ''
    if not (o.repo and o.branch):
        here = o.dir or os.getcwd()
        top = git(here, 'rev-parse', '--show-toplevel').out.strip()
        cdir = git(here, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip()
        if top and cdir and not _same(top, osp.dirname(cdir)):   # a linked worktree, never the main checkout's branch
            wt_repo = osp.dirname(cdir)
            o.repo = o.repo or wt_repo
            if not o.branch and _same(resolve_wt_repo(o.repo), wt_repo):
                o.branch = git(here, 'branch', '--show-current').out.strip()
    if not o.branch and o.agent and o.repo:   # a re-lease: this agent's newest branch on this repo
        try:
            rl_last = osp.basename(resolve_wt_repo(o.repo))
        except WtError:
            rl_last = ''
        if rl_last:
            lf, last = klog.log_file('leases'), ''
            for ln in (open(lf, encoding='utf-8', errors='replace').read().splitlines() if osp.exists(lf) else []):
                if '"kind":"slot"' in ln and '"event":"acquire"' in ln:
                    with contextlib.suppress(ValueError):
                        x = json.loads(ln)
                        if x.get('agent') == o.agent and x.get('branch') and str(x.get('name') or '').startswith(f'{rl_last}·'):
                            last = str(x['branch'])
            o.branch = last
            if o.branch and not git(resolve_wt_repo(o.repo), 'for-each-ref', '--count=1', f'refs/heads/{o.branch}', f'refs/remotes/origin/{o.branch}').out.strip():
                o.branch = ''   # merged and deleted: no default
            if o.branch:
                print(f'default:  -Branch {o.branch} (your last lease on {rl_last}; pass -Branch for another)')
    if not o.branch and o.task:
        o.branch = _task_items().task_branch(o.task)
        print(f'branch:   {o.branch} (kitbag.py naming make branch)')
    elif o.task:
        _task_items().test_task_branch(o.task, o.branch)
    miss = sorted(k for k, v in {'-Repo': o.repo, '-Branch': o.branch, '-Agent': o.agent}.items() if not v)
    if miss:
        raise WtError(f"lease needs {' '.join(miss)}: wt lease -Repo <repo> -Branch <branch> -Agent <id> (-Agent: -Session <board session> or KIT_AGENT; -Repo / -Branch: run it in the linked worktree or pass -Dir <it>)")
    o.session = o.session or lease_session(o.agent, 'wt lease')
    repo = resolve_wt_repo(o.repo)
    rl, size = osp.basename(repo), pool_size(repo)
    if size < 1:
        raise WtError(f'wt lease: {checkout_name(repo)} has no pool (repos[].poolSize 0, or the kit itself): wt new')
    if not o.target:
        o.target = resolve_target(checkout_name(repo), list(o.paths or [])) or re.sub(r'^origin/', '', git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip())
        ts = host.repo_conf(checkout_name(repo), 'targets', []) or []
        lines = sorted({str(t.get('branch')) for t in (ts if isinstance(ts, list) else [ts]) if isinstance(t, dict) and t.get('branch')} | ({o.target} if ts else set()))
        if len(lines) > 1 and not o.paths and (own := branch_line(repo, o.branch, sorted(lines))):   # learny-11: an HM branch on main leased against the RM line
            o.target = own
            print(f"target:   {own} (the line {o.branch} was cut from; this repo has lines {', '.join(lines)}: -Target <line> overrides)")
        elif len(lines) > 1 and not o.paths:   # a two-line repo with no -Paths: the config default may not be this change's line
            print(f"target:   {o.target} (repos[].target; this repo has lines {', '.join(lines)}: -Target <line> or -Paths <files> picks yours)")
    if not o.target:
        raise WtError('wt lease: no target (repos[].target, origin/HEAD): pass -Target')
    g(repo, 'fetch', '-q', 'origin', o.target)
    remote_branch = git(repo, 'ls-remote', '--heads', 'origin', f'refs/heads/{o.branch}').out.strip()
    local_branch = git(repo, 'show-ref', '--verify', '--quiet', f'refs/heads/{o.branch}').code == 0
    if not local_branch and not remote_branch:   # a new branch: its name must not clash with a ref path, then wt new's prior-work gate
        refs = branch_refs(repo)
        clash = new_branch_clash(repo, o.branch, refs)
        if clash:
            raise WtError(f"wt lease: branch '{o.branch}' clashes with the existing branch '{clash}' (git cannot hold both: a branch name is a path): pass the full branch name (-Branch <kind>/<task>-<slug>) or -Task")
        ti = _task_items()   # tidy-24: -Branch last made a throwaway branch
        taskless = re.fullmatch(r'[a-z]+/[a-z0-9]+(?:-[a-z0-9]+)+', o.branch)   # <type>/<kebab words>: a branch with no task
        bad = ti._kb().plugin('naming').name_problem('branch', o.branch) if ti.naming_on() and not (o.override or taskless) else ''
        full = ref_name_prefix(o.branch, refs) if bad else ''
        if full:   # kitty-fix-18: a cut-off copy of an existing branch (its MR open) is that branch, leased as is
            print(f"branch:   {full} (the one existing branch '{o.branch}' starts: leased as is)")
            o.branch, bad = full, ''
            remote_branch = git(repo, 'ls-remote', '--heads', 'origin', f'refs/heads/{o.branch}').out.strip()
            local_branch = git(repo, 'show-ref', '--verify', '--quiet', f'refs/heads/{o.branch}').code == 0
        if bad:
            try:
                good = ti.task_branch(o.task) if o.task else ''   # learny-14: the error names a valid branch for the item
            except (RuntimeError, OSError, LookupError):   # a tracker or auth failure: no hint; a coding error still surfaces
                good = ''
            raise WtError(f"wt lease: new branch '{o.branch}' is off the naming standard ({bad}): -Task <id> names it, no -Branch re-leases your last one; "
                          + (f"valid name: {good}; " if good else '')
                          + (f"here {o.branch} is a task id: wt lease -Task {o.branch} (no -Branch) makes the standard name; " if _is_task_id(o.branch) else '')
                          + "a branch outside it on purpose: -Override '<why>'")
        try:
            if not full:
                _prior_gate(o, repo, 'wt lease', claim_it=not o.dry_run)
        except RuntimeError as e:
            raise WtError(str(e)) from None
    if o.dry_run:   # a preview: no wait file, slot lease, switch or branch (kitty 2026-12-10: -DryRun took a real slot)
        ss = slots(repo)
        held = [s for s in ss if (sl := read_slot_lease(s['file'])) and leases.live(sl)]
        on = next((s['name'] for s in ss if s['branch'] == o.branch), '')
        how = 'local branch' if local_branch else 'from origin' if remote_branch else f'new, from origin/{o.target}'
        print(f'dry run:  would lease {o.branch} ({how}) on {checkout_name(repo)}: {len(held)}/{size} slot(s) held' + (f'; {on} has it' if on else ''))
        return
    sdir = paths.kit_path('wt-slots', create=True)
    wdir = osp.join(sdir, 'wait')
    os.makedirs(wdir, exist_ok=True)
    pool_lock, wf, since = osp.join(sdir, f'{rl}.pool'), osp.join(wdir, f'{paths.slug(o.agent)}-{rl}.json'), paths.kit_stamp()
    slot_root = o.root or (_conf().worktree_roots or [''])[0]
    import time
    deadline, got, told, wfull = time.time() + o.wait_minutes * 60, None, False, {'total': ''}
    tok = uuid.uuid4().hex

    def own_wait():
        return str((read_slot_lease(wf) or {}).get('token') or '') == tok
    write_atomic(wf, json.dumps({'agent': o.agent, 'repo': rl, 'branch': o.branch, 'since': since, 'token': tok, 'pid': os.getpid()}, separators=(',', ':')))

    def poll():
        with locked(pool_lock):
            if osp.exists(wf):
                os.utime(wf)   # heartbeat: 3 min untouched = a dead waiter
            wfull['total'] = ''
            if not own_wait():
                return None
            ss = slots(repo)
            by_n = {s['n']: s for s in ss}
            ls = {s['n']: read_slot_lease(s['file']) for s in ss}
            reserved = []
            for n in range(1, size + 1):
                if n in by_n:
                    continue
                rf = slot_file(slot_leaf(n, rl))
                ro = read_slot_lease(rf)
                if ro and ro.get('creating') and leases.live(ro):
                    reserved.append(n)
                elif ro:
                    with contextlib.suppress(OSError):
                        os.remove(rf)
            mine = next((s for s in ss if ls[s['n']] and not ls[s['n']].get('parked') and ls[s['n']].get('agent') == o.agent and ls[s['n']].get('branch') == o.branch), None)
            if mine:   # already ours: a successor takes the session and the holder
                mo, nh = ls[mine['n']], holder()
                if ((o.session and str(mo.get('session') or '') != o.session) or str(mo.get('holderPid') or '') != str(nh.get('holderPid') or '')) \
                        and not live_lease_row(mo) and not (mo.get('holderPid') and pid_alive(int(mo['holderPid']), mo.get('holderStart'))):
                    if o.session:
                        mo['session'] = o.session
                    mo.update(nh)
                    mo.update(pid=None, pidStart=None, graceLeft=None, graceMin=None, released=None, at=paths.kit_stamp())
                    write_atomic(mine['file'], _dump(mo))
                    write_lease_log('acquire', 'slot', str(mo.get('slot')), mo)
                return mine
            pick = next((s for s in ss if s['branch'] == o.branch), None)   # a resume, handoff or fix round
            if pick:
                lo = ls[pick['n']]
                if lo and not lo.get('parked') and update_lease(lo):
                    if str(lo.get('agent')) == o.agent:
                        return pick   # moved to us just now (move_slot_lease)
                    raise WtError(f"wt lease: {o.branch} is checked out in {pick['name']} ({pick['path']}), leased by {lo.get('agent')}: two agents never share a slot; board msg -To {lo.get('agent')} -Text '<message>' or wait for its release")
            if not pick:
                for s in ss:   # holder gone past the grace + clean: freed here
                    lo = ls[s['n']]
                    if not lo or lo.get('parked') or lo.get('creating'):
                        continue
                    s0 = str(lo.get('seen') or '')
                    if update_lease(lo):
                        if str(lo.get('seen') or '') != s0:
                            write_atomic(s['file'], _dump(lo))
                        continue
                    if wt_dirty(s['path']):
                        continue
                    if s['branch']:
                        git(s['path'], 'switch', '-q', '--detach')
                        set_meta(s['path'], 'lastbranch', s['branch'])
                        s['branch'] = ''
                    os.remove(s['file'])
                    ls[s['n']] = None
                    write_lease_log('release', 'slot', s['name'], lo, f"reclaim: no live holder for {lo.get('graceMin')} min")
                free = [s for s in ss if not ls[s['n']]]
                room = max(0, size - len(ss) - len(reserved))
                fresh = params.num('supervise.waitFreshMinutes')
                ahead = []
                for n in os.listdir(wdir):
                    f = osp.join(wdir, n)
                    if n.endswith(f'-{rl}.json') and not _same(f, wf) and (time.time() - _mtime(f)) / 60 < fresh:
                        x = read_slot_lease(f)
                        if x and x.get('repo') == rl and (clock.parse(x.get('since'), naive=True) or clock.now(naive=True)) < (clock.parse(since, naive=True) or clock.now(naive=True)):
                            ahead.append(x)
                if len(ahead) >= len(free) + room:
                    return None   # fair: older waiters first
                for s in [s for s in free if ''.join(meta(s['path'], 'lastbranch')).strip() == o.branch] + free:
                    if not wt_dirty(s['path']):
                        pick = s
                        break
                if not pick:
                    if not room:
                        return None
                    n = next(n for n in range(1, size + 1) if n not in by_n and n not in reserved)
                    sl = slot_leaf(n, rl)
                    pick = {'n': n, 'name': slot_name(n, rl), 'path': osp.join(slot_root, sl), 'branch': '', 'head': '', 'new': True, 'file': slot_file(sl)}
            lease = {'slot': pick['name'], 'n': pick['n'], 'repo': repo, 'path': pick['path'], 'branch': o.branch, 'since': paths.kit_stamp(), **new_lease(o.agent, o.session)}
            if pick.get('new'):
                lease.update(creating=True, maker=os.getpid(), makerStart=pid_start(os.getpid()))
                wfull['total'] = use_pool_total(repo, lambda: write_atomic(pick['file'], _dump(lease)))
                if wfull['total']:
                    return None
            else:
                write_atomic(pick['file'], _dump(lease))
            write_lease_log('acquire', 'slot', pick['name'], {**lease, 'at': since})   # since = when it began to wait
            return pick
    try:
        while not got:
            got = poll()
            if not got:
                if not own_wait():
                    raise WtError(f'wt lease cancelled: the {rl} wait of {o.agent} was removed (board leave / handoff) or replaced by a newer lease')
                if pool_waiter_gone(o.agent, since):
                    raise WtError(f'wt lease stopped: {o.agent} left the board (no live row): its successor leases fresh')
                wwhy = wfull['total'] or f'all {size} leased'
                if time.time() > deadline:
                    raise WtError(f'no {rl} slot free within {o.wait_minutes} min ({wwhy}: wt pool shows the holders)')
                if not told:
                    print(f'{rl} lease waits: {wwhy}; waiting for a release (fair queue) ...', flush=True)
                    told = True
                poll_wait(20)
    finally:
        if own_wait():
            with contextlib.suppress(OSError):
                os.remove(wf)
    p, cur, h0 = got['path'], '', ''
    dep_out = []
    try:
        if got.get('new'):
            if osp.exists(p):
                raise WtError(f'wt lease: {p} exists but is no slot (a half-made slot or an old worktree): wt remove -Dir {p} -Force, then lease again')
            add_wt_root(osp.dirname(p))
            g(repo, 'worktree', 'add', '-q', '--detach', p, f'origin/{o.target}')
            set_meta(p, 'slot', got['n'])
            print(f"new slot {got['name']} (pool {len(slots(repo))}/{size}): {p}")
        else:
            cur, h0 = git(p, 'branch', '--show-current').out.strip(), git(p, 'rev-parse', 'HEAD').out.strip()
        if cur != o.branch:
            if cur:
                git(p, 'switch', '-q', '--detach')
            at = ''
            if local_branch and h0:   # already on the branch's commit, no worktree has it: HEAD re-pointed (no index rewrite)
                sg, cg = git_dir(p), git(p, 'rev-parse', '--path-format=absolute', '--git-common-dir').out.strip()
                import glob as _glob
                op = any(osp.exists(osp.join(sg, x)) for x in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply', 'BISECT_LOG')) or any(
                    open(f, encoding='utf-8', errors='replace').read().strip() == f'refs/heads/{o.branch}'
                    for f in _glob.glob(osp.join(cg, 'rebase-*', 'head-name')) + _glob.glob(osp.join(cg, 'worktrees', '*', 'rebase-*', 'head-name')))
                if not op:
                    at = git(p, 'for-each-ref', '--format=%(objectname) %(worktreepath)', f'refs/heads/{o.branch}').out.strip()
            if at and at == h0:
                sw = git(p, 'symbolic-ref', '-m', f'checkout: moving from {h0} to {o.branch}', 'HEAD', f'refs/heads/{o.branch}')
            elif local_branch:
                sw = git(p, 'switch', '-q', o.branch)
            elif remote_branch:
                g(repo, 'fetch', '-q', 'origin', o.branch)
                sw = git(p, 'switch', '-q', '-c', o.branch, '--track', f'origin/{o.branch}')
            else:
                sw = git(p, 'switch', '-q', '--no-track', '-c', o.branch, f'origin/{o.target}')
            if sw.code:
                said = ' '.join(f'{sw.out or ""} {sw.err or ""}'.split())
                m = re.search(r"already (?:checked out|used by worktree) at '(?P<w>[^']+)'", said)
                raise WtError(f"wt lease: git switch {o.branch} failed in {got['name']}: {said}" + (f" -> it is checked out in {m.group('w')} (an older worktree): work there, or wt remove it first" if m else ''))
        set_meta(p, 'target', o.target)
        set_index_format(p, str(host.repo_conf(checkout_name(repo), 'indexFormat', '') or ''))
        scf = osp.join(git_dir(p), 'claude-scope')
        if o.scope:
            from _kit.config import split_list
            set_meta(p, 'scope', '\n'.join(split_list(o.scope, r',(?![^{}]*\})')))
        elif osp.exists(scf):
            os.remove(scf)
        dep_out = W.set_wt_deps(p, repo, o.target, o.link_from)
        lo = read_slot_lease(got['file'])
        if lo:
            for k in ('creating', 'maker', 'makerStart'):
                lo.pop(k, None)
            lo['branch'] = o.branch
            write_atomic(got['file'], _dump(lo))
        wp = paths.kit_path('wip-patches', create=True)
        pre = re.sub(r'[^\w.-]', '_', o.branch) + '~'
        for n in sorted(os.listdir(wp)):
            if n.startswith(pre) and n.endswith('.patch'):
                print(f'WIP patch of {o.branch}: git -C {p} apply --3way {osp.join(wp, n)}, then delete it (saved when hooks refused the WIP commit)')
    except Exception as err:
        with locked(pool_lock):
            lo = read_slot_lease(got['file'])
            if lo and lo.get('agent') == o.agent:   # dirty (a resumed parked slot): parked again, never orphaned
                if osp.exists(got['path']) and wt_dirty(got['path']):
                    lo.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=f'lease failed, files kept: {err}'[:300])
                    write_atomic(got['file'], _dump(lo))
                else:
                    os.remove(got['file'])
                write_lease_log('release', 'slot', got['name'], lo, f'lease failed: {err}')
        raise
    print(f'worktree: {p}')
    print(f"slot:     {got['name']} (leased by {o.agent}; done: wt release -Agent {o.agent})")
    how = ' (already here)' if cur == o.branch else ' (local branch, as is)' if local_branch else ' (from origin)' if remote_branch else f' (new, from origin/{o.target})'
    print(f'branch:   {o.branch}{how}')
    if o.scope:
        print(f'area:     {o.scope} (wt commit, devtools.py mr / merge refuse files outside)')
    if h0:
        gone = len(_lines(git(p, 'diff', '--name-only', '--diff-filter=D', h0, 'HEAD')))
        print(f"files:    {len(_lines(git(p, 'diff', '--name-only', h0, 'HEAD')))} changed by the switch, not {len(_lines(git(p, 'ls-files')))} written by a fresh worktree"
              + (f'; {gone} deleted: their build outputs may linger in ignored folders' if gone else ''))
    for x in dep_out:
        print(x)


# ---- release: wt release
def save_wip_patch(path, branch, refused):
    """Save-WtWipPatch: the staged work -> <wip-patches>/<branch>~<head>[-n].patch, tree back to HEAD -> (reason the slot stays parked | '', patch)."""
    hd = git(path, 'rev-parse', '--short=12', 'HEAD').out.strip()
    base = osp.join(paths.kit_path('wip-patches', create=True), f"{re.sub(r'[^\w.-]', '_', branch)}~{hd}")
    pf = f'{base}.patch'
    for tie in range(2, 10000):
        if not osp.exists(pf):
            break
        pf = f'{base}-{tie}.patch'
    if git(path, 'diff', '--cached', '--binary', f'--output={pf}').code or not osp.exists(pf) or not osp.getsize(pf):
        git(path, 'reset', '-q')
        with contextlib.suppress(OSError):
            os.remove(pf)
        return f'{refused}; patch not written', ''
    if git(path, 'apply', '--check', '-R', '--cached', pf).code:
        git(path, 'reset', '-q')
        return f'{refused}; patch {pf} does not reverse-apply: files kept', ''
    git(path, 'reset', '-q', '--hard', 'HEAD')
    return '', pf


def _st_target(line):
    return _st_path(line).split(' -> ')[-1]


def _secret_named(leaf, sk):
    from _kit.host import secret_named   # words off: a code file named *token* still rides the WIP commit
    return secret_named(leaf, words=False) or bool(sk and re.search(sk, leaf, re.I) and re.search(r'\.(json|ya?ml|propert[i]es)$', leaf, re.I))


def delete_branch_if_safe(rp, br):
    """branch_verdict, then the branch and its origin wip snapshot (kept when it holds files not on the tip) -> (deleted, why, wip line)."""
    from crafty.lib.checkpoint import remove_wip_snapshot
    bv = branch_verdict(rp, br, {}, idle_hours=0)
    if not bv['delete']:
        return False, bv['why'], ''
    tip = git(rp, 'rev-parse', '-q', '--verify', f'refs/heads/{br}').out.strip()
    git(rp, 'branch', '-D', br)
    return True, bv['why'], remove_wip_snapshot(rp, br, 'merged', tip) or ''


def wt_release(o):
    """Release agent's leased pool slot(s) (preserving dirty changes via WIP commit or patch) and return summary lines."""
    import fnmatch
    from _kit import log as klog
    from _kit.leases import write_lease_log
    from crafty.lib.process_gates import restore_commit_env, set_commit_env
    if not (o.agent or o.dir):
        raise WtError('release needs -Agent <id> or -Dir <slot>')
    want = _full(o.dir).replace('\\', '/').lower() if o.dir else ''
    sd, held = paths.kit_path('wt-slots', create=True), []
    for n in sorted(os.listdir(sd)):
        f = osp.join(sd, n)
        x = read_slot_lease(f) if n.endswith('.json') and osp.isfile(f) else None
        if not x or not x.get('slot'):
            continue
        if (str(x.get('path') or '').replace('\\', '/').rstrip('/').lower() == want) if want else (
                x.get('agent') == o.agent and not x.get('parked') and (not o.repo or osp.basename(_full(str(x.get('repo') or ''))) == osp.basename(_full(o.repo)))):
            held.append((f, x))
    if not held:
        print(f'{o.dir}: no lease' if o.dir else f'no slot held by {o.agent}')
        return
    me, keep = o.session or lease_session('', 'release'), []   # the caller only: a name match proves nothing here
    repos = sorted({osp.basename(_full(str(x.get('repo') or ''))) for _, x in held})
    if not (o.dir or me or o.force or o.reason) and len(held) > 1:   # a shared id without a session freed another agent's slot (2026-12-08); -Reason: the kit's own cleanup
        raise WtError(f"{o.agent} holds {len(held)} slots ({', '.join(repos)}) and no session proves which are yours: release each with -Dir "
                      f"{' | '.join(str(x.get('path')) for _, x in held[:4])} (-Session <yours>, or -Force for all)")
    for f, x in held:
        hr = live_lease_row(x)
        if hr and not o.force and (str(hr.get('session') or '') != me if me else str(hr.get('agent') or '') != o.agent):   # no caller session: only the holder by name
            print(f"KEPT {x['slot']}: leased by live session {hr.get('session')} ({hr.get('agent')}); its leave releases it (board msg -To {hr.get('agent')} -Text '<message>'; -Session <yours> when it is yours)")
            continue
        keep.append((f, x))
    why = o.reason or 'released'
    restore = [str(p).lower() for p in (_setting('pool.wipRestore', []) or []) if p]
    sk = str(klog.LOG.get('secretKey') or '')
    for lf, x in keep:
        p, slot = str(x.get('path') or ''), str(x['slot'])
        if not osp.exists(p):
            os.remove(lf)
            write_lease_log('release', 'slot', slot, x, f'{why} (folder gone)')
            print(f'released {slot}: its folder is gone')
            continue
        br, dirty = git(p, 'branch', '--show-current').out.strip(), wt_dirty(p)
        # pool.wipRestore: tracked files a test run rewrites (fixtures, reports) are restored, never WIP-committed (retro 1709)
        gen = [d for d in dirty if 'M' in d[:2] and any(fnmatch.fnmatchcase(_st_target(d).lower(), r) for r in restore)]
        for d in gen:
            git(p, 'checkout', '-q', 'HEAD', '--', _st_target(d))
        if gen:
            dirty = wt_dirty(p)
        dirty = [y for d in dirty for y in ([f'?? {u}' for u in _lines(git(p, '-c', 'core.quotepath=off', 'ls-files', '-o', '--exclude-standard', '--', _st_path(d)))]
                                            if d.startswith('??') and d.rstrip('"').endswith('/') else [d])]   # an untracked folder: its files
        secret = [d for d in dirty if d.startswith('??') and _secret_named(osp.basename(_st_path(d)), sk)]
        if secret:
            print(f"{slot}: kept untracked {', '.join(_st_path(d) for d in secret)} (secret-named, never committed): move it out of {p}")
            dirty = [d for d in dirty if d not in secret]
        if dirty:   # never lost: a WIP commit on its branch (hooks run), else a patch file, else parked for that branch
            said, wpf = 'uncommitted files on a detached HEAD', ''
            if br:
                git(p, 'add', '-A', '--', *[_st_target(d) for d in dirty])
                cev = set_commit_env()
                try:
                    r = git(p, 'commit', '-q', '-m', f'wip: {slot} released with uncommitted work ({why})')
                finally:
                    restore_commit_env(cev)
                said, wpf = save_wip_patch(p, br, f"WIP commit refused (exit {r.code}) {' '.join(((r.out or '') + chr(10) + (r.err or '')).split(chr(10)))}".strip()) if r.code else ('', '')
            if said:
                pw = f'uncommitted files: {said}'
                x.update(parked=True, parkedAt=paths.kit_stamp(), parkedWhy=pw[:300])
                write_atomic(lf, _dump(x))
                write_lease_log('release', 'slot', slot, x, f'{why} (parked)')
                print(f"PARKED {slot} ({p}): {said}; wt lease -Branch {br or '<branch>'} -Repo {osp.basename(_full(str(x.get('repo') or '')))} -Agent <id> resumes it, nobody else gets it")
                continue
            print(f'{slot}: uncommitted work ' + (f'saved to {wpf} (hooks refused the WIP commit; wt lease -Branch {br} prints how to apply it)' if wpf else f'committed on {br} as a WIP commit'))
        if br:   # HEAD stays: no file written
            git(p, 'switch', '-q', '--detach')
            set_meta(p, 'lastbranch', br)
        scf = osp.join(git_dir(p), 'claude-scope')
        if osp.exists(scf):
            os.remove(scf)
        bn = ''
        if br:   # a kept branch keeps its wip snapshot (an orphan's rescue)
            try:
                gone, bw, sn = delete_branch_if_safe(str(x.get('repo') or ''), br)
                bn = f'; branch {br} deleted ({bw})' + (f'; {sn}' if sn else '') if gone else f'; branch {br} kept ({bw})'
            except Exception:
                bn = f'; branch {br} kept'
        set_meta(p, 'released', paths.kit_stamp())   # pool.evictIdleMinutes counts from it
        os.remove(lf)
        write_lease_log('release', 'slot', slot, x, o.reason or '')
        print(f'released {slot} ({p}){bn}')


# ---- sync: every pooled repo (wt pool; supervise every sync.everyMinutes): fetch, fast-forward branches strictly behind, prune lane
# branches no worktree holds and gone-upstream merged ones; diverged or dirty: listed only; free clean slots detached at origin/<target>
def pool_usage(repo, size, default, slot_list, now=None, shrunk=False):
    """Update-KitPoolUsage (K40, rule-data-driven): warm = p90 of pool.sampleDays + 1 (under a day: the most held, <= default); slots unleased over pool.shrinkWindowMonths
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
    """Sync-KitRepo -> {repo, at, ff, diverged, dirty, pruned, warmed, maint, err[, warm, shrunk, maintLock]}; written to wt-slots/sync/<repo>.json."""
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
            return r
    tgt = str(host.repo_conf(checkout_name(repo), 'target', '') or '') or re.sub(r'^origin/', '', git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip())
    keep_rx, at, busy = keep_branch_rx(repo), {}, {}   # busy: a leased slot or a rebase in progress
    leased = [s['path'].replace('\\', '/').lower() for s in slots(repo) if read_slot_lease(s['file'])]
    for w in worktrees(repo):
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
    for ln in _lines(git(repo, 'for-each-ref', '--format=%(refname:short)|%(upstream:short)|%(upstream:track)', 'refs/heads')):
        b, u, tr = (ln.split('|', 2) + ['', ''])[:3]
        wd = at.get(b)
        if b.startswith(('lane/', 'localenv/')):   # a lane's branch = target + test merges, rebuilt at its next build
            if not wd:
                bk = save_branch_backup(repo, b, dry_run)
                if bk['err']:
                    r['diverged'].append(f"{b} kept: {bk['err']}")
                    continue
                if not dry_run:
                    git(repo, 'branch', '-D', b)
                r['pruned'].append(f"{b} (lane branch, no worktree" + (f"; {bk['n']} commit(s) on no remote kept as tag {bk['tag']}" if bk['n'] else '') + ')')
            continue
        if not u:
            continue
        if tr == '[gone]':
            if not wd and not re.search(keep_rx, b, re.I) and tgt and not git(repo, 'merge-base', '--is-ancestor', f'refs/heads/{b}', f'origin/{tgt}').code:
                if not dry_run:
                    git(repo, 'branch', '-D', b)
                r['pruned'].append(f'{b} (upstream gone, merged into {tgt})')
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
            old = git(repo, 'rev-parse', f'refs/heads/{b}').out.strip()
            if git(repo, 'update-ref', f'refs/heads/{b}', f'refs/remotes/{u}', old).code:
                r['diverged'].append(f'{b} update failed')
                continue
        r['ff'].append(f'{b} +{bh}')
    size = pool_size(repo)
    pw = host.repo_conf(checkout_name(repo), 'poolWarm', None)
    warm = min(size, int(pw if pw is not None else params.num('pool.warm')))
    sdir = paths.kit_path('wt-slots', create=True)
    pl = osp.join(sdir, f'{rl}.pool')
    if size > 0 and not dry_run:   # K40: the learned warm count; a slot unleased for pool.shrinkWindowMonths may go (wt remove: links first)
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
                        git(s['path'], 'checkout', '-q', '--detach', f'origin/{tgt}')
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
                if git(repo, 'worktree', 'add', '-q', '--detach', mk['p'], f'origin/{tgt}').code:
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
        sd = osp.join(sdir, 'sync')
        os.makedirs(sd, exist_ok=True)
        write_atomic(osp.join(sd, f'{rl}.json'), json.dumps(r, indent=2, ensure_ascii=False))
    return r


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
        held_by = wt_held_test()
        for rp in repos:
            bctx, keep_rx = {}, keep_branch_rx(rp)
            for w in worktrees(rp)[1:]:   # the first is the main checkout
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
                who = held_by(d.replace('/', '\\'))
                if who:
                    print(f'keep  {label}: held by {who}')
                    continue
                dt_ = wt_dirty(d)
                bv = branch_verdict(rp, w['branch'], bctx, idle_hours=0, ignore_checkout=True) if w['branch'] else None
                if dt_:   # a merged branch whose only leftovers are edits of tracked files: saved as a patch, then discarded (K38)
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
        sy = sync_repo(rp, dry_run=not o.sync or o.dry_run)
        if not o.json:
            print(f"sync {sy['repo']}: {len(sy['ff'])} fast-forwarded, {len(sy['diverged'])} diverged, {len(sy['dirty'])} dirty, {len(sy['pruned'])} pruned, "
                  f"{len(sy['warmed'])} warm slot(s) made" + (f"; {sy['err']}" if sy['err'] else ''))
            for x in sy['diverged'] + sy['dirty']:
                print(f'  kept: {x}')
    from _kit.config import value
    if o.sync and not o.dry_run and value('localEnv', None) and osp.exists(osp.join(paths.KITLIB, 'envy')):   # idle lanes rebuilt on their target
        ls = kit_cmd('envy', 'lanes', '-Sync', timeout=600)   # param-ok: hang bound
        if not o.json:
            for x in (ls.out or '').splitlines():
                if re.match(r'^(synced|kept) ', x):
                    print(x)
    rows = []
    for rp in repos:
        size = pool_size(rp)
        for s in slots(rp):
            lo = read_slot_lease(s['file']) or {}
            rows.append({'slot': s['name'], 'repo': osp.basename(_full(rp)), 'size': size, 'path': s['path'], 'branch': s['branch'] or f"detached {str(s['head'])[:8]}",
                         'state': 'free' if not lo else 'parked' if lo.get('parked') else 'creating' if lo.get('creating') else 'leased',
                         'agent': str(lo.get('agent') or ''), 'since': str(lo.get('since') or ''), 'why': str(lo.get('parkedWhy') or '')})
    import time
    wd, fresh = osp.join(paths.kit_path('wt-slots', create=True), 'wait'), params.num('supervise.waitFreshMinutes')
    waiting = [x for x in (read_slot_lease(osp.join(wd, n)) for n in (sorted(os.listdir(wd)) if osp.isdir(wd) else [])
                           if n.endswith('.json') and (time.time() - _mtime(osp.join(wd, n))) / 60 < fresh) if x]
    if o.json:
        print(json.dumps({'slots': rows, 'waiting': waiting}, separators=(',', ':'), ensure_ascii=False, default=str))
        return
    for rp in repos:
        mine = [x for x in rows if x['repo'] == osp.basename(_full(rp))]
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
    key = osp.normcase(osp.abspath(d)).replace('\\', '/')
    hit = [p for p in sys_procs() if key in osp.normcase(str(p.get('CommandLine') or '')).replace('\\', '/') and p.get('Id') != os.getpid()]
    return ', '.join(f"{p.get('Name')} pid {p.get('Id')}" for p in hit[:5])


def _tree_bytes(p):
    return sum(os.path.getsize(f) for f in _walk_files(p) if osp.exists(f))


def kit_sweep(roots, idle_hours=2.0, dry_run=False):
    """Sweep stale unregistered worktrees and merged branches -> {actions [{bytes, why, path}], kept, notes}."""
    import datetime as dt
    from _kit.host import git_fetch
    from _kit.os_ import _is_link
    now, wt_days = clock.now(naive=True), float(params.num('cleanup.worktreeDays'))   # gone branch / uncommitted: idle this long
    actions, kept, notes, roots = [], [], [], [osp.normpath(r) for r in roots if r]   # PS FullName: native separators

    def act(b, why, path):
        actions.append({'bytes': int(b), 'why': why, 'path': path})

    def keep(what, why):
        kept.append(f'{what}: {why}')

    def cat(w):   # one action group per reason
        return re.sub(r'^merged into \S+', 'merged', re.sub(r' \(.*$', '', re.sub(r'^(upstream) \S+ (gone).*', r'\1 \2, tip on the host', w)))
    held_by = wt_held_test()
    ctx, reg = {}, {}

    def add_repo(rp):
        if rp and rp not in ctx:
            ctx[rp] = {}
            for x in worktrees(rp):
                reg[x['path'].lower()] = rp
    for rp in repo_dirs():
        add_repo(rp)
    ftime = lambda p: dt.datetime.fromtimestamp(_mtime(p))
    for root in roots:   # a loose file in a root is an agent's scratch: gone once idle
        for n in (sorted(os.listdir(root)) if osp.isdir(root) else []):
            lf = osp.join(root, n)
            if not osp.isfile(lf):
                continue
            idle_f = (now - ftime(lf)).total_seconds() / 3600
            if idle_f < idle_hours:
                keep(lf, f'loose file in a worktree root, changed {int(idle_f * 60)} min ago')
                continue
            act(osp.getsize(lf), 'loose file in a worktree root (only worktrees live there)', lf)
            if not dry_run:
                try:
                    os.remove(lf)
                except OSError as e:
                    act(0, 'FAILED loose file', f'{lf}: {e}')
    for root in roots:
        for name in (sorted(os.listdir(root)) if osp.isdir(root) else []):
            d = osp.join(root, name)
            if not osp.isdir(d):
                continue
            key = d.replace('\\', '/').lower()
            if test_slot_dir(d):   # pool slots stay (wt release frees them; supervise reaps their leases)
                continue
            if key not in reg and osp.exists(osp.join(d, '.git')):   # a submodule's common dir is no checkout
                add_repo(re.sub(r'^worktree ', '', (_lines(git(d, 'worktree', 'list', '--porcelain')) or [''])[0]))
            nf = [f for f in _walk_files(d, depth=3) if not re.search(r'[\\/](node_modules|\.git|target|build)[\\/]', f)]
            newest = max((ftime(f) for f in nf), default=None)
            idle_h = (now - (newest or ftime(d))).total_seconds() / 3600   # no file (a skeleton): the folder's own time
            old = idle_h >= 24 * wt_days
            who = held_by(d)
            if who:
                keep(d, f'held by {who}')
                continue
            rp = reg.get(key)
            if not rp:   # no repo lists it: a remove git half did (junctions + files)
                if idle_h < idle_hours:
                    keep(d, f'no repo lists it, changed {int(idle_h * 60)} min ago')
                    continue
                lv = leftover_verdict(d, list(ctx))
                if not lv['delete']:
                    keep(d, f"no repo lists it; {lv['why']}")
                    notes.append(f"folder {d}: no worktree or slot, {lv['why']}: kept (move what you need, then delete it)")
                    continue
                act(_tree_bytes(d), 'leftover folder no repo lists (links unlinked, never followed)', f"{d} ({lv['why']})")
                if not dry_run:
                    try:
                        remove_leftover(d)
                    except Exception as e:
                        act(0, 'FAILED leftover folder', f'{d}: {e}')
                continue
            br = git(d, 'rev-parse', '--abbrev-ref', 'HEAD').out.strip()
            br = '' if br == 'HEAD' else br
            if not ctx[rp].get('keep'):
                ctx[rp]['keep'] = keep_branch_rx(rp)
            if br and re.search(ctx[rp]['keep'], br, re.I):   # env / default worktrees: their owners'
                continue
            if _lines(git(d, 'status', '--porcelain')):
                keep(d + (f' ({br})' if br else ''), 'uncommitted files')
                if old:
                    notes.append(f'worktree {d} ({br}): uncommitted files, idle {int(idle_h / 24)} d: kept (never deleted; commit or remove it by hand)')
                continue
            if name.lower().startswith('deploymerge-') and not old:   # the next merge resets it (deploy_merge.deploy_reusable): a new one rewrites 0.6 GB
                keep(f'{d} ({br})', f'deploy merge worktree, reused by the next merge (idle {int(idle_h)} h of {wt_days:g} d)')
                continue
            if idle_h < idle_hours:
                keep(f'{d} ({br})', f'active, changed {int(idle_h * 60)} min ago')
                continue
            if not git_fetch(d):
                keep(d, 'git fetch failed')
                continue
            if br:
                bv = branch_verdict(rp, br, ctx[rp], idle_hours=0, ignore_checkout=True)
                if bv['delete'] and (idle_h >= 24 or not bv['why'].lower().startswith('local copy')):
                    why = bv['why']
                elif old and re.search(r'upstream \S+ gone', bv['why'], re.I):
                    why = f"upstream gone, idle {wt_days:g} d+ (branch kept: {bv['why']})"
                else:
                    keep(f'{d} ({br})', bv['why'])
                    why = None
            else:
                hd = git(d, 'rev-parse', 'HEAD').out.strip()
                dep = [x['dir'] for x in dep_link_defaults() if osp.exists(osp.join(d, x['dir'])) and not _is_link(osp.join(d, x['dir'])) and not osp.exists(osp.join(d, x['dir'], '.kit-farm.json'))]
                if dep:
                    keep(d, f"detached, its own {' + '.join(dep)} install (a dependency store)")
                    why = None
                elif idle_h >= 24 and git(d, 'for-each-ref', '--contains', hd, '--count=1', '--format=%(refname)', 'refs/remotes/origin').out.strip():
                    why = 'detached HEAD on the host'
                else:
                    keep(d, 'detached: HEAD on no remote branch, or idle < 24 h')
                    why = None
            if not why:
                continue
            act(_tree_bytes(d), f'worktree: {cat(why)} (clean, idle, no holder)', d + (f' ({br})' if br else '') + f': {why}')
            if not dry_run and osp.exists(d):
                with contextlib.suppress(Exception):
                    from crafty.lib import wt as W
                    _capture(W.wt, 'remove', dir=d)
                if osp.exists(d):
                    act(0, 'FAILED worktree remove', d)
    counts = []
    for rp in list(ctx):
        leaf = osp.basename(_full(rp))
        pr = [x for x in ((lambda r: (r.out or '') + '\n' + (r.err or ''))(git(rp, 'worktree', 'prune', '-n', '-v'))).splitlines() if x.strip()]
        if pr:
            act(0, 'worktree record of a missing folder pruned', f'{len(pr)} in {leaf}')
            if not dry_run:
                git(rp, 'worktree', 'prune')
        ctx[rp].update(out=None, refs=None, merged=None)
        dels, kept_n = 0, 0
        brs = _lines(git(rp, 'for-each-ref', '--format=%(refname:short)', 'refs/heads'))
        if not git_fetch(rp):
            notes.append(f'git fetch failed in {rp}: its branches not swept')
            brs = []
        for b in brs:
            bv = branch_verdict(rp, b, ctx[rp], idle_hours=max(1, idle_hours))
            if bv['delete']:
                dels += 1
                act(0, f"local branch: {cat(bv['why'])}", f"{b} in {leaf}: {bv['why']}")
                if not dry_run:
                    git(rp, 'branch', '-D', b)
            elif not re.match(r'^(protected|checked out)', bv['why'], re.I):
                kept_n += 1
                keep(f'{b} in {leaf}', bv['why'])
        counts.append({'repo': leaf, 'branches': len(_lines(git(rp, 'for-each-ref', '--format=%(refname:short)', 'refs/heads'))),
                       'worktrees': max(0, len(worktrees(rp)) - 1), 'removable': dels if dry_run else 0, 'kept': kept_n})
    write_atomic(paths.kit_path('repo-sweep', create=True), json.dumps({'at': paths.kit_stamp('stored', now), 'dryRun': bool(dry_run), 'repos': counts}, indent=2),
                 volatile=r'"at":\s*"[^"]*"')
    return {'actions': actions, 'kept': kept, 'notes': notes}


# ---- progress: an agent's last progress (_kit.status rows)
def agent_progress_at(entry, step, now=None):
    """Return newest activity timestamp across step start, agent worktrees, QA runs, and work dir."""
    import datetime as dt
    from _kit.leases import live_cached
    if not entry or entry.get('status') == 'left':
        return (step or {}).get('created')
    now = now or clock.now(naive=True)

    def calc():
        fresh = now - dt.timedelta(minutes=float(params.num('supervise.stuckMinutes')))
        ft = lambda p: dt.datetime.fromtimestamp(_mtime(p))

        def newest(d, top=False):
            best, n = None, 0
            if not d or not osp.isdir(d):
                return None
            for root, _, fs in os.walk(d):
                for x in fs:
                    t = ft(osp.join(root, x))
                    best = t if not best or t > best else best
                    n += 1
                    if t > fresh or n >= 5000:
                        return best
                if top:
                    break
            return best
        wts = list(dict.fromkeys(str(w) for w in list(entry.get('worktrees') or []) + [x['path'] for x in status.read_json_files(paths.kit_path('wt-slots'))
                                                                                     if isinstance(x, dict) and x.get('agent') == entry.get('agent') and x.get('path')] if w and osp.exists(osp.join(str(w), '.git'))))
        at = [clock.parse((step or {}).get('created'), naive=True)]
        for w in wts:
            parts, skip = (git('', '--no-optional-locks', '-C', w, 'status', '--porcelain', '-z', '--untracked-files=all', timeout=60).out or '').split('\0')[:400], False   # param-ok: hang bound
            for f in parts:
                if skip or len(f) < 4:
                    skip = False
                    continue
                skip = f[0] in 'RC'   # a rename's next entry is its old path
                p = osp.join(w, f[3:])
                if osp.isfile(p):
                    at.append(ft(p))
            hl = git(w, 'rev-parse', '--path-format=absolute', '--git-path', 'logs/HEAD').out.strip()
            if hl and osp.isfile(hl):   # a commit or checkout
                at.append(ft(hl))
        rd = osp.join(paths.kit_path('qa-runs'), str(entry['run'])) if entry.get('run') else ''
        its = [x for x in re.split(r'[,\s]+', str(entry.get('items') or '')) if x]
        if rd and its:   # a sibling's item never counts
            at += [newest(osp.join(rd, i)) for i in its]
        elif rd:
            at.append(newest(rd, top=True))
        if entry.get('agent'):
            at.append(newest(osp.join(paths.kit_path('agents'), str(entry['agent']))))
        at = sorted(x for x in at if x)
        return at[-1] if at else None
    return live_cached(f"prog:{entry.get('run')}/{entry.get('agent')}", calc)
