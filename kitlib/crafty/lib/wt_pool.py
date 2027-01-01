"""Worktree slots per repo and lane branch upkeep (port of crafty/lib/wt_pool.py, in progress: slots + lanes first).
Lane functions run inside envy (envy.py lanes -Migrate / -Sync: its env names, repos, state file and Sync-Repo via envy.lib).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); assert_slot_own raises SystemExit(1) on a foreign slot.
Sections: L19-26 git · L29-73 slots · L76-158 worktrees · L161-489 lanes · L492-706 names · L709-806 helpers ·
  L809-1317 branches · L1320-1357 sweep · L1360-1450 pool · L1453-1507 progress · L1510-1525 moved
"""
import contextlib, importlib, json, os, re, sys, threading
import os.path as osp
from concurrent.futures import ThreadPoolExecutor

from _kit import clock, config, host, leases, os_, params, paths, status
from _kit.config import BIRDS, bird_name   # noqa: F401  (envy kitlib re-exports both from here)
from _kit.jsonio import read_json, read_state, read_text, write_atomic
from _kit.leases import slot_file
from _kit.locks import locked
from _kit.proc import behind, git, run_exe


# ---- git: one call, its lines
def _lines(r):
    return [x for x in (r.out or '').splitlines() if x.strip()] if r.code == 0 else []


def _last(r):
    ls = [x for x in ((r.out or '') + '\n' + (r.err or '')).splitlines() if x.strip()]
    return ls[-1] if ls else ''


# ---- slots: wt-slots/<leaf>.json leases; a slot = a worktree whose git dir holds claude-slot
def read_slot_lease(f):
    """the lease dict, None when missing or broken."""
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
    """a foreign slot -> '<verb> refused: <why>' on stderr, exit 1."""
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


def quiet_rows():
    """Board rows no longer live (past board.rowHours, a sweep's guess `crashed`, audit recover's `leftBy`) whose session process still runs
    (an open row of unknown process too): an agent waiting on a long run beats nothing. A row that left, finished or was taken over holds nothing: every agent of a session shares its process."""
    live = {str(r.get('session')) for r in live_rows() if r.get('session')}
    return [r for r in status.read_json_files(paths.kit_path('board')) if (r.get('status') != 'left' or r.get('crashed') or r.get('leftBy')) and not r.get('finished')
            and not r.get('takenOverBy') and str(r.get('session')) not in live and (leases.holder_alive(r) or not r.get('holderPid') and r.get('status') != 'left')]


def live_claims(rows=None):
    """[(lowercase claimed folder, board row)]: worktrees and checkpoint dirs since their join of rows (default: the live ones)."""
    claimed = []
    for r in live_rows() if rows is None else rows:
        ds =list(r.get('worktrees') or [])
        if r.get('agent') and r.get('joined'):
            j = clock.parse(r['joined'], naive=True)
            for s in (read_state(paths.checkpoint_file(r['agent'], str(r.get('run') or ''))) or {}).get('steps') or []:
                at = clock.parse(s.get('at'), naive=True) if isinstance(s, dict) else None
                if at and j and s.get('dir') and at >= j:
                    ds.append(s['dir'])
        claimed += [(osp.abspath(str(x)).rstrip('\\/').lower(), r) for x in ds if re.match(r'^([A-Za-z]:)?[\\/]', str(x))]
    return claimed


def path_key(p, cmd=False):
    """One form for path matches (held tests, held_by): forward slashes, lower case; a path is made absolute first, a command line kept as is."""
    return (str(p) if cmd else osp.abspath(str(p)).rstrip('\\/')).replace('\\', '/').lower()


def wt_held_test():
    """Classify open test worktree path owner: 'a board agent', 'work the crash ask keeps', 'a running process', or ''."""
    from bossy.lib import crash
    kept = crash.kept()
    asked = {path_key(c) for c, _ in live_claims([r for r in status.read_json_files(paths.kit_path('board')) if r.get('file') and osp.normcase(osp.abspath(r['file'])) in kept])} if kept else set()
    claimed = {path_key(c) for c, _ in live_claims() + live_claims(quiet_rows())}
    cmds = [path_key(p['CommandLine'], cmd=True) for p in os_.sys_procs() if p.get('Id') != os.getpid() and p.get('CommandLine')]

    def held(p):
        lp = path_key(p)
        return 'a board agent' if lp in claimed else 'work the crash ask keeps' if lp in asked else 'a running process' if any(lp in c for c in cmds) else ''
    return held


def save_branch_backup(repo, branch, dry_run=False):
    """commits on no remote kept as tag backup/<branch>-<sha> -> {n, tag, err}."""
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


def delete_branch(repo, branch, tip):
    """Delete a local branch only while it is still at tip, the sha its verdict was made on (check and delete are one git step) -> '' | why it stays."""
    ref = f'refs/heads/{branch}'
    if not tip:   # update-ref reads an empty old sha as "any"
        return 'its tip is unknown'
    use = git(repo, 'fetch', '-q', '--dry-run', '--no-tags', '--no-auto-maintenance', '--no-recurse-submodules', '.', f'{ref}:{ref}')   # writes nothing; git refuses a branch checked out, in a paused rebase or bisect: update-ref does not
    r = use if use.code else git(repo, 'update-ref', '--no-deref', '-d', ref, tip)   # no-deref: an alias goes, never the branch it names
    if r.code:
        return f'not deleted: {_last(r)}'
    if f'branch {ref}' in _lines(git(repo, 'worktree', 'list', '--porcelain')):   # checked out between the two steps: put back, unless it has a new commit by now
        b = git(repo, 'update-ref', ref, tip, '0' * len(tip))
        if b.code and git(repo, 'rev-parse', '-q', '--verify', ref).code:
            return f'checked out meanwhile, its name could not be put back: git update-ref {ref} {tip}'
        return 'not deleted: checked out meanwhile'
    git(repo, 'config', '--remove-section', f'branch.{branch}')   # as git branch -D does
    return ''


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
            tip = git(co, 'rev-parse', '-q', '--verify', f'refs/heads/{b}').out.strip()
            bk = save_branch_backup(co, b)
            if bk['err']:
                out.append(f"kept {rl} {b}: {bk['err']}")
                continue
            why = delete_branch(co, b, tip)
            out.append(f'kept {rl} {b}: {why}' if why else f'deleted {rl} {b}' + (f' (worktree {wd} removed)' if wd else '')
                       + (f" ({bk['n']} commit(s) kept as tag {bk['tag']})" if bk['n'] else ''))
        if lanes_only:
            continue
        for ln in _lines(git(co, 'for-each-ref', '--format=%(refname:short)|%(objectname)|%(upstream:track)', 'refs/heads')):
            b, tip, tr = ln.split('|', 2)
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
            why = delete_branch(co, b, tip)
            out.append(f'kept {rl} {b}: {why}' if why else f'deleted {rl} {b} ({kind}, every commit on origin)')
    return out


def eol_git(repo):
    """git args for the kit's own checkouts of a repos[].eol 'lf' repo (owner 2026-12-26): files land as stored; no config is written, the repo stays as it is."""
    lf = str(host.repo_conf(checkout_name(repo), 'eol', '') or '').lower() == 'lf'
    return ['-c', 'core.autocrlf=false', '-c', 'core.eol=lf'] if lf else []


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
    if not dry_run:   # the network first, outside every lock: lanes share their checkouts, so each is fetched once, side by side
        cos = dict.fromkeys(str((r.get('cfg') or {}).get('checkout') or '') for e in cfg.env_names() for r in cfg.env_repos(e).values())
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda co: git(co, 'fetch', '-q', 'origin', timeout=300), [c for c in cos if osp.exists(osp.join(c, '.git'))]))   # param-ok: hang bound
    for e in cfg.env_names():
        sf = sm.state_file(e)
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
                elif (st := git(d, 'status', '--porcelain', '--untracked-files=no')).code:
                    out.append(f'kept [{e}] {rl}: git gave no status of {d}: run it again')
                    row['kept'] = NO_STATUS
                elif _lines(st):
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
                row['behind'] = behind(d, f"origin/{r['target']}") or 0
                rows.append(row)
            if not dry_run and json.dumps(st, sort_keys=True, default=str) != was:
                write_atomic(sf, json.dumps(st, indent=2, default=str))   # the layers that stayed, written only when changed
    if not dry_run:
        write_atomic(lane_sync_file(), json.dumps(rows, indent=2))
    return out


# ---- names: slots, lanes (map, alias, id, shown text) and build owners


def _nn():
    return _lane_scheme() == 'nn'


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
    return config.setting('localEnv.envs', None) or None


def _lane_scheme():
    return str(config.setting('localEnv.laneIds', '') or '')


def _birds_lower():
    return [bird_name(i).lower() for i in range(1, 41)]


def _bird_index(b):
    """Lane number of a bird name (case ignored); 0 for none."""
    return next((i for i, x in enumerate(_birds_lower(), 1) if x == b.lower()), 0)


def _lanes_max(envs, n):
    from _kit.config import lanes_max
    return lanes_max(envs, n, config.setting('localEnv.defaults', None), unset=0)   # extends and defaults, as envy's le() resolves them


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
    return [{'id': 'lane-%02d' % ((10 * i if len(base) > 1 else 0) + k), 'env': e, 'k': k, 'old': f'{e}{k}' if k > 1 else e, 'bird': f'{e}-{bird_name(k).lower()}'}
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
        if i := _bird_index(m.group('b')):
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
            out += [n] if m2 and m2.group('b') in bn else [f'{n}-{bird_name(i).lower()}' for i in range(1, max(1, _lanes_max(envs, n)) + 1)]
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
    key = json.dumps([_lane_scheme(), _envs(), config.setting('pool.names', None)], default=str)   # unsorted: env order sets lane-<nn> ids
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
            if i := _bird_index(m.group('b')):
                al[f"{m.group('p')}{i}" if i > 1 else m.group('p')] = l
    return al


def lane_id(name):
    """a record's resource name (<lane> · <service>, lane <lane>, <lane>) with an old lane id -> today's id."""
    al = {k.lower(): v for k, v in lane_alias().items()}   # a PS hashtable: keys case-insensitive
    m = re.match(r'^(?P<pre>lane )?(?P<id>[^\s·]+)(?P<rest> · .*)?$', str(name or ''), re.I)
    if al and m and m.group('id').lower() in al:
        return f"{m.group('pre') or ''}{al[m.group('id').lower()]}{m.group('rest') or ''}"
    return name


_LANE_RX = {}


def lane_text(text):
    """shown text with pool labels for lane ids (<env><k> as a word; a base env or lane-<nn> before ' · ' or after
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
    """a shown lane name (shop·Kestrel, shop-kestrel, any case) or an older id (nn: shop2, shop-kestrel) -> its id."""
    n = str(name or '').lower()
    for l in lane_names():
        if n in (pool_label('env', l).lower(), lane_slug(l).lower()):
            return l
    return next((r['id'] for r in lane_map() if n in (r['old'].lower(), r['bird'].lower())), name)


def build_owner(leaf, repo, top):
    """Attribute a build worktree path to its slot lease holder, lane label, or folder prefix."""
    tn = str(top or '').replace('\\', '/').rstrip('/').lower()
    o = leaf[:len(leaf) - len(repo) - 1] if repo and len(leaf) > len(repo) + 1 and leaf.lower().endswith(f'-{repo}'.lower()) else leaf.split('-')[0]
    if tn:
        rows = {str(s.get('path') or '').replace('\\', '/').rstrip('/').lower(): s for s in status.read_json_files(paths.kit_path('wt-slots'))
                if isinstance(s, dict) and s.get('slot') and s.get('agent') and not s.get('parked')}
        held = {p: str(s['agent']) for p, s in rows.items()}
        if tn in held:
            return held[tn]
        mates = {a for p, a in held.items()   # the slot's other repo (<slot>-<repo> exactly), held by one agent
                 if repo and leaf.lower().endswith(f'-{repo}'.lower()) and p == f"{osp.dirname(tn)}/{o}-{re.split(r'[\\/]', str(rows[p].get('repo') or ''))[-1]}".lower()}
        if len(mates) == 1:
            return mates.pop()
    m = re.match(r'^lane-(.+)$', o)
    if not m:
        return o
    return f"lane {pool_label('env', from_lane_label(m.group(1)))}"


# ---- helpers: wt refusals, git metadata files, and repo directory lookups
class WtError(Exception):
    """A failure inside a wt verb: crafty wt prints 'Wt FAILED: <msg>', exit 1."""


class NoWorktreeList(WtError):
    """git gave no worktree list for one repo (a lock, a timeout): never read as "none", never a stop for the other repos."""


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
    gd = _gitdir(d) or git(d, 'rev-parse', '--git-dir').out.strip()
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


def del_meta(d, k):
    """Drop <git dir>/claude-<k> (missing: nothing to do)."""
    with contextlib.suppress(OSError):
        os.remove(osp.join(git_dir(d), f'claude-{k}'))


def rebase_stopped(gd):
    """True while a rebase (merge or apply backend) is stopped in git dir gd."""
    return any(osp.exists(osp.join(gd, x)) for x in ('rebase-merge', 'rebase-apply'))


def _full(p):
    return osp.abspath(str(p)).rstrip('\\/')


def _same(a, b):
    return bool(a) and bool(b) and osp.normcase(_full(a)) == osp.normcase(_full(b))


def _origin_name(d):
    u = git(d, 'remote', 'get-url', 'origin').out.strip()
    return re.split(r'[/:\\]', re.sub(r'\.git$', '', u))[-1] if u else ''


def _warn(msg):
    print(f'WARNING: {msg}', file=sys.stderr)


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
        if not rebase_stopped(gd):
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
            if (co := git(d, 'checkout', '-q', '--ours', '--', f)).code:
                stages = git(d, 'ls-files', '-u', '--', f)
                if stages.code or any(x.split()[2:3] == ['2'] for x in _lines(stages)):   # the target has a version: never deleted
                    return f"git could not take the target's {f}: {_last(co)}"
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
        from _kit import stops
        r = stops.push(d, '-q', '--force-with-lease', '--force-if-includes', 'origin', f'HEAD:refs/heads/{br}', branch=br)
        if r.code:
            raise WtError(f'push {br} failed: {(r.err or r.out).strip()[-300:]}')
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


def once(ctx, key, f):
    """ctx[key], made by f() when it is None: once, whole, also when several threads ask."""
    if ctx.get(key) is None:
        with ctx.setdefault('lock', threading.RLock()):
            if ctx.get(key) is None:
                ctx[key] = f()
    return ctx[key]


def branch_verdict(repo, branch, ctx, idle_hours=None, ignore_checkout=False):
    """Decide whether a local branch can be pruned -> {branch, tip (the sha judged), delete, why} using cached repo refs and MR state; idle_hours default: cleanup.worktreeIdleHours."""
    import time
    from _kit.host import merged_mrs
    idle_hours = float(params.num('cleanup.worktreeIdleHours') or 2) if idle_hours is None else idle_hours   # a bad pin (0) never drops the age guard

    tip = ''

    def v(go, why):
        return {'branch': branch, 'tip': tip, 'delete': bool(go), 'why': why}

    def bases():
        tg = host.repo_conf(_origin_name(repo), 'target', '')
        bs = [git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD').out.strip(), f'origin/{tg}' if tg else '']
        return list(dict.fromkeys(b for b in bs if b and git(repo, 'rev-parse', '-q', '--verify', f'refs/remotes/{b}').out.strip()))

    def refs():
        rows = (l.partition('\t') for l in _lines(git(repo, 'for-each-ref', '--format=%(refname)%09%(objectname)%09%(upstream:short)%09%(upstream:track)', 'refs/heads')))
        return {n[11:]: rest for n, _, rest in rows}

    def mr_refs():
        r = git(repo, 'ls-remote', 'origin', 'refs/merge-requests/*/head', 'refs/pull/*/head', timeout=30)   # param-ok: hang bound
        rows = (l.strip().partition('\t' if '\t' in l else ' ') for l in ((r.out or '').split('\n') if not r.code else []))
        return {sha: ref.strip() for sha, _, ref in rows if ref.strip()}
    once(ctx, 'keep', lambda: keep_branch_rx(repo))
    try:
        once(ctx, 'out', lambda: {w['branch']: w['path'] for w in worktrees(repo) if w['branch']})
    except NoWorktreeList as e:
        return v(False, f'no worktree list: {e}')
    once(ctx, 'bases', bases)
    if re.search(ctx['keep'], branch, re.I):   # case ignored, as the sweep and pool checks of keep_branch_rx
        return v(False, 'protected (default, target or deploy branch)')
    if not ignore_checkout and ctx['out'].get(branch):
        return v(False, f"checked out in {ctx['out'][branch]}")
    once(ctx, 'refs', refs)
    tip, up, track = (str(ctx['refs'].get(branch) or '').split('\t') + ['', '', ''])[:3]
    if not tip:
        return v(False, 'no such branch')
    m = re.search(r'@\{(\d+)\}', git(repo, 'reflog', 'show', '-1', '--format=%gd', '--date=unix', f'refs/heads/{branch}').out)
    t = m.group(1) if m else git(repo, 'log', '-1', '--format=%ct', tip).out.strip()   # last move, not commit time
    if t and idle_hours > 0:
        age = (time.time() - int(t)) / 3600
        if age < idle_hours:
            return v(False, f'moved {round(age * 60)} min ago')
    once(ctx, 'merged', lambda: {b: _lines(git(repo, 'for-each-ref', f'--merged=refs/remotes/{b}', '--format=%(refname)', 'refs/heads')) for b in ctx['bases']})
    for b in ctx['bases']:
        if f'refs/heads/{branch}' in ctx['merged'][b]:
            return v(True, f'merged into {b}')
    # a wip snapshot (origin/wip/*) holds unmerged work, never a push: release deleted a handoff's only copy (tidy-24)
    on = next((x for x in _lines(git(repo, 'for-each-ref', '--contains', tip, '--format=%(refname:short)', 'refs/remotes/origin')) if not x.startswith('origin/wip/')), '')
    if not on:   # MR / PR refs keep pushed work after its branch is deleted
        on = once(ctx, 'mrRefs', mr_refs).get(tip, '')
    mi = re.match(r'^(?:mr|pr)[-_]?(\d+)$', branch)
    iid = mi.group(1) if mi else ''
    if not on and re.match(r'^(lane|localenv)/', branch):
        lg = git(repo, 'log', '--format=%s', tip, '--not', '--remotes=origin')
        if lg.code:
            return v(False, 'git gave no commit list')
        own = [x for x in _lines(lg) if not re.match(r'^localenv (layer|prepare) ', x)]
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
                    with ctx['lock']:   # two fetches into one git store can refuse each other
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
    have = (read_text(ex) or '').splitlines()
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
    """Resolve-WtRepo: a path (absolute or with a separator), else repos[].checkout, else <reposRoot>/<name>."""
    if not ((osp.isabs(rr) or rr in ('.', '..') or '/' in rr or '\\' in rr) and osp.exists(rr)):   # a bare name never resolves against the cwd (-Repo org leased the kit's org folder and queued)
        c = _conf()
        hit = next((x for x in (host.repo_conf(rr, 'checkout', None), osp.join(c.repos_root or '', rr) if c.repos_root else '') if x and osp.exists(x)), None)
        if not hit:
            names = ', '.join(sorted(str(x.get('name')) for x in _repos() if x.get('name'))) or 'none'
            raise WtError(f'no repo {rr}: not a configured repo ({names}), not under reposRoot {c.repos_root}: pass one of them or a checkout path')
        rr = hit
    return _full(rr)


def wt_sync_skip(d, t):
    """Get-WtSyncSkip: the target touched none of this branch's files -> the skip line, else ''."""
    from crafty.lib.process_gates import repo_step
    th = git(d, 'diff', '--name-only', f'HEAD...origin/{t}')
    mine = _lines(git(d, 'diff', '--name-only', f'origin/{t}...HEAD'))
    theirs = _lines(th)
    if th.code or not theirs or str(repo_step('steps.dev.precheck.BEHIND', _origin_name(d))) != 'off' or str(host.repo_conf(_origin_name(d), 'mergeMethod', '') or '') == 'ff' \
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
                for l in [x for x in (read_text(lf) or '').splitlines() if x]:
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
    """one line per store."""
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
    new = [osp.join(osp.dirname(nm), x) for x in (*DEP_LOCKS, 'package.json')]
    new = [x for x in new if osp.exists(x) and _mtime(x) > _mtime(at) + 60]
    if not new:
        return ''
    f = lambda t: dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M')
    return (f'{nm} was installed {f(_mtime(at))}, before {osp.basename(new[0])} changed ({f(_mtime(new[0]))}): packages added since are missing; '
            'reinstall that source (frozen lockfile), then link')


def dep_link_defaults():
    """Get-DepLinkDefaults: linkDefaults [{markers, dir}]; unset = node_modules + .venv ([] = link nothing)."""
    l = config.setting('linkDefaults', None)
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
        mf = osp.join(to, '.kit-farm.json')
        own = osp.isfile(mf) and (read_text(mf) or '').split('|')[0].strip() == osp.abspath(fr)   # this store's farm: gets the packages installed since
        if osp.exists(fr) and (not osp.exists(to) or own) and set_node_modules(to, fr, src, path):
            made.append(to)
            if dep_hash(osp.join(path, pj)) != dep_hash(osp.join(src, pj)):
                _warn(f'{pj} deps differ from {src}: linked node_modules may be wrong.' + (f' Use -LinkFrom <a {target} checkout with matching installs>.' if target else ''))
            old = stale_deps_note(fr)
            if old:
                _warn(old)
    return made


def _st_path(line):
    return line[3:].strip('"')


NO_STATUS = 'git gave no status'
OPEN_OPS = (('rebase-merge', 'rebase'), ('rebase-apply', 'rebase'), ('MERGE_HEAD', 'merge'), ('CHERRY_PICK_HEAD', 'cherry-pick'), ('REVERT_HEAD', 'revert'))


def open_op(d):
    """(what, branch) of a rebase, merge, cherry-pick or revert stopped half-way in d ('' = none; branch: a rebase's own)."""
    gd = git_dir(d)
    x, what = next(((x, w) for x, w in OPEN_OPS if gd and osp.exists(osp.join(gd, x))), ('', ''))
    br = (read_text(osp.join(gd, x, 'head-name')) or '').strip() if what == 'rebase' else ''
    return what, br.removeprefix('refs/heads/') if br.startswith('refs/heads/') else ''


def keep_tip(d, name):
    """A detached HEAD whose commits no branch, tag or remote ref holds: kept as refs/kit/tips/<name>-<sha> -> the line to print ('' = nothing lost).
    WtError when git cannot say."""
    if not git(d, 'symbolic-ref', '-q', 'HEAD').code:   # on a branch, born or not: no loose commit
        return ''
    n = g(d, 'rev-list', '--count', 'HEAD', '--not', '--branches', '--remotes', '--tags', '--glob=refs/kit/tips/*').strip()
    if n == '0':
        return ''
    sha = g(d, 'rev-parse', 'HEAD').strip()
    ref = f"refs/kit/tips/{re.sub(r'[^A-Za-z0-9-]', '-', name)}-{sha[:12]}"
    g(d, 'update-ref', ref, sha)
    return f'{name}: {n} commit(s) on no branch kept as {ref}: git branch <name> {ref}'


def wt_dirty(d):
    """Get-WtDirty: porcelain status minus the worktree's own links and untracked test-run output. A line '!! <why>' = not free either:
    git gave no status, or an open rebase / merge."""
    from crafty.lib.stack_presets import test_runners
    mine = [osp.relpath(x, d).replace('\\', '/') for x in meta(d, 'links') if x]
    ig = config.setting('commit.ignore', None)
    ig = ig if ig is not None else [r.get('ignore') for r in test_runners() or [] if isinstance(r, dict)]
    spec = [f':(glob){x}' for y in (ig if isinstance(ig, list) else [ig]) for x in (y if isinstance(y, list) else [y]) if x]
    out_u = _lines(git(d, '-c', 'core.quotepath=false', 'ls-files', '-o', '--exclude-standard', '--', *spec)) if spec else []
    r, (op, _) = git(d, '-c', 'core.quotepath=false', 'status', '--porcelain', *(['--untracked-files=all'] if out_u else [])), open_op(d)
    if r.code:
        return [f"!! {NO_STATUS} ({' '.join((r.err or r.out or '').split())[:160]})"]
    return ([f'!! open {op}'] if op else []) + [x for x in _lines(r) if _st_path(x).rstrip('/') not in mine and not (x.startswith('??') and _st_path(x) in out_u)]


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
    """Return git worktrees for repo as [{path, branch, head}] with forward slashes; NoWorktreeList when git gives none."""
    if not osp.isdir(repo):
        return []
    r = git(repo, 'worktree', 'list', '--porcelain', timeout=120)   # param-ok: hang bound
    if r.code:
        if 'not a git repository' in (r.err or '').lower() and not osp.exists(osp.join(repo, '.git')):
            return []
        raise NoWorktreeList(f"git -C {repo} worktree list: {((r.out or '') + ' ' + (r.err or '')).strip()}")
    out, cur = [], None
    for l in (r.out or '').splitlines() + ['']:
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
    """pool.total room -> reserve() under the total.pool lock, ''; else the wait reason."""
    t = int(params.num('pool.total'))
    if t < 1:
        reserve()
        return ''
    with locked(osp.join(paths.kit_path('wt-slots', create=True), 'total.pool')):
        used = 0
        cos = dict.fromkeys(_full(x) for x in [str(r['checkout']) for r in _repos() if r.get('checkout') and osp.exists(str(r['checkout']))] + [repo] if x)
        for co in cos:
            crl = osp.basename(co)
            try:
                cs = slots(co)
            except NoWorktreeList:   # another repo: its whole size counts
                if _same(co, _full(repo)):
                    raise
                used += pool_size(co)
                continue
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


def lease_session(agent, verb):
    """the caller's board session, else the one live row named agent or <role>-agent."""
    rows = [r for r in status.read_json_files(paths.kit_path('board')) if str(r.get('status') or '') != 'left' and r.get('session')]
    with contextlib.suppress(Exception):
        s = importlib.import_module('crafty.lib.supervise_report').find_caller_session(verb, rows)
        if s:
            return str(s)
    by = [r for r in rows if agent and (str(r.get('agent')) == agent or str(r.get('agent')).endswith(f'-{agent}'))]
    return str(by[0]['session']) if len(by) == 1 else ''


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
            gd = git_dir(w)
            hl = osp.join(gd, 'logs', 'HEAD') if gd else ''   # git gave no answer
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


# ---- moved: verbs now in wt_lease.py and wt_sync.py, loaded on first use (no import cycle)
_MOVED = {
    'crafty.lib.wt_lease': ('_dump', '_prior_gate', '_task_items', 'branch_of_task', 'branch_refs', 'delete_branch_if_safe', 'new_branch_clash',
                            'own_carry', 'prior_named_override', 'ref_name_clash', 'ref_name_prefix', 'save_wip_patch', 'wt_lease',
                            'wt_release'),
    'crafty.lib.wt_sync': ('_capture', '_new_name', '_walk_files', 'held_by', 'kit_sweep', 'leftover_verdict', 'pool_usage',
                           'remove_leftover', 'repo_sync_state', 'sync_repo', 'wt_pool'),
}


def __getattr__(name):
    """old `wt_pool.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
