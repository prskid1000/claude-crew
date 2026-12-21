"""envy lane standard: lane standard checks, port clashes, lane worktrees, dep links, sparse shared files, doctor, baseline.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L16-359 small helpers · L362-438 lane standard · L441-797 lane worktrees · L800-937 doctor · L940-1074 baseline"""
import contextlib, datetime, fnmatch, glob, io, json, os, re, shutil, stat, subprocess
import os.path as osp

from _kit import config as kc, log, paths, proc
from _kit.config import to_list as _as_list
from envy.lib import config, state, code, db, procs, shared_builds, db_presets, kitlib

IS_WIN = os.name == 'nt'
TREE_STOPPED = set()   # services a train's sync stopped (they hold the env worktree's files open)
resolve_env_alias = config.resolve_env_alias


# ---- small helpers: git, path normalization, links, and naming helpers
def _git(d, *args, timeout=300):
    return proc.git(d, *args, timeout=timeout)


def _first_line(ex):
    return str(ex).split('\n')[0]


def _norm(p):
    return osp.normcase(osp.abspath(str(p))).rstrip('\\/')


def _same(a, b):
    return bool(a) and bool(b) and _norm(a) == _norm(b)


def _rooted(p):
    return bool(re.match(r'^([A-Za-z]:|[\\/])', str(p)))


def _dt(v):
    d = datetime.datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    return d if d.tzinfo else d.astimezone()


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _lines(x):
    if x is None:
        return []
    return [x] if isinstance(x, str) else [str(y) for y in x if y is not None]


def _iget(d, k):   # former-shell hashtables look keys up case-insensitively
    if not isinstance(d, dict):
        return None
    if k in d:
        return d[k]
    return next((v for n, v in d.items() if str(n).lower() == str(k).lower()), None)


def _kitbag_naming(argv):
    """Run `kitbag.py naming <argv>` and return its trimmed last output line."""
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(kc.conf().kit, 'kitlib', 'bossy', 'kitbag.py'), 'naming', *argv], 60)
    o = [x for x in (r.out + '\n' + r.err).splitlines()]
    if r.code:
        raise RuntimeError(f"kitbag.py naming {' '.join(argv)}: {' '.join(o)}")
    return ([x for x in r.out.splitlines()] or [''])[-1].strip()


def _new_kit_name(kind, topic='', cap=12):
    """Allocate a new slug name via `kitbag.py naming next name <kind>`."""
    nid = _kitbag_naming(['next', 'name', kind, topic, '--cap', str(cap)])
    if not re.match(f'^{re.escape(kind)}(?:-[a-z0-9]+)*$', nid, re.I):
        raise RuntimeError(f"kitbag.py naming next name {kind} gave '{nid}'")
    return nid


def _new_kit_id(kind, number=False):
    """Allocate a new sequential id via `kitbag.py naming next id <kind>` (or numeric suffix if number=True)."""
    nid = _kitbag_naming(['next', 'id', kind])
    if not re.match(f'^{re.escape(kind)}-[1-9]\\d*$', nid, re.I):
        raise RuntimeError(f"kitbag.py naming next id {kind} gave '{nid}'")
    return nid[len(kind) + 1:] if number else nid


def _repo_conf(repo, key, default):
    """Look up config field key on repo entry in kit.local.json repos[] (falling back to default)."""
    n = str(repo).split('/')[-1]
    for r in kc.value('repos', []) or []:
        v = r.get(key)
        if (r.get('name') in (n, repo) or n in (r.get('aliases') or [])) and v not in (None, '', []):
            return v
    return default


def _commit_env():
    """Return commit.env overrides + precommitStrict env var without modifying os.environ."""
    vars_ = {str(k): str(v) for k, v in (kc.setting('commit.env', None) or {}).items()}
    cfg = kc.setting('commit.precommitStrict', None) or {}
    want = not (cfg and cfg.get('on') is False)
    var = str(cfg.get('env') or 'PRECOMMIT_STRICT')
    miss = []
    for n in [x for x in _as_list(cfg.get('needs')) if x]:
        t = str(n.get('tool') or '')
        if not t:
            continue
        na = [str(a).replace('{kit}', kc.conf().kit) for a in _as_list(n.get('args')) if a is not None] or ['--version']
        if proc.run_exe(t, na, 60).code:
            miss.append(t)
    if want and not miss:
        vars_[var] = '1'
    return vars_


def _get_lane_busy(e, st):
    """Return comma-separated reason string if lane e is busy (services up, leases, holds, train, queued), else ''."""
    sv = st.get('services') or {}
    up = [n for n, v in sv.items() if (v or {}).get('status') in ('up', 'starting', 'waiting') and (not v.get('pid') or proc.pid_alive(v['pid'], v.get('pstart')))]
    out = []
    if up:
        out.append(f"up: {', '.join(up)}")
    if st.get('leases'):
        out.append(f"{len(st['leases'])} lease(s)")
    if st.get('holds'):
        out.append(f"{len(st['holds'])} hold(s)")
    if st.get('train'):
        out.append('a train')
    if [q for q in st.get('requests') or [] if q and q.get('status') in ('queued', 'in-train')]:
        out.append('queued requests')
    return ', '.join(out)


def _move_lane_worktree(e, co, busy=''):
    """Migrate a lane's legacy worktree path and branch name to the current pool naming scheme."""
    ow, nw = kitlib.lane_worktree(e, co, old=True), kitlib.lane_worktree(e, co, new=True)
    rl = osp.basename(str(co).rstrip('\\/'))
    lr = kitlib.lane_row(e)
    ob = f"lane/{lr['bird']}" if lr else f'localenv/{e}'
    nb = kitlib.lane_branch(e)
    on_old = lambda d: _git(d, 'branch', '--show-current').out.strip() == ob
    if osp.exists(osp.join(ow, '.git')):
        if osp.exists(nw):
            return f'kept [{e}] {rl}: {ow} and {nw} both exist'
        if busy:
            return f'kept [{e}] {rl}: in use ({busy}), retried next sweep'
        mv = _git(co, 'worktree', 'move', ow, nw)
        if mv.code:
            return f"kept [{e}] {rl}: {((mv.out + chr(10) + mv.err).strip().splitlines() or [''])[-1]}"
        if not on_old(nw):
            return f'moved [{e}] {rl}: {nw}'
        bm = _git(nw, 'branch', '-M', ob, nb)
        return f"moved [{e}] {rl}: {nw}" + (f"; branch kept: {((bm.out + chr(10) + bm.err).strip().splitlines() or [''])[-1]}" if bm.code else f' on {nb}')
    if osp.exists(osp.join(nw, '.git')) and on_old(nw):
        if busy:
            return f'kept [{e}] {rl}: in use ({busy}), retried next sweep'
        bm = _git(nw, 'branch', '-M', ob, nb)
        return f"kept [{e}] {rl}: {((bm.out + chr(10) + bm.err).strip().splitlines() or [''])[-1]}" if bm.code else f'renamed [{e}] {rl}: {ob} -> {nb}'
    return None


def _is_link(p):
    try:
        return osp.islink(p) or bool(getattr(os.lstat(p), 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))
    except OSError:
        return False


def _link_target(p):
    try:
        x = os.readlink(p)
    except OSError:
        return ''
    x = re.sub(r'^(\\\\\?\\|\\\?\?\\)', '', x)
    if not _rooted(x):
        x = osp.abspath(osp.join(osp.dirname(p), x))
    return x.rstrip('\\/')


def _new_dir_link(path, target):
    """Create a directory junction (Windows) or symlink (POSIX) from path -> target."""
    if os.name == 'nt':
        r = proc.run_exe('cmd', ['/c', 'mklink', '/J', path, target], 60)
        if r.code:
            raise RuntimeError(f'New-DirLink: mklink /J {path} -> {target} failed ({r.code})')
    else:
        os.symlink(target, path, target_is_directory=True)


def _remove_dir_link(path):
    """Remove directory junction (Windows rmdir) or symlink without deleting target contents."""
    if IS_WIN:
        proc.run_exe('cmd', ['/c', 'rmdir', path], 60)
    else:
        try:
            os.remove(str(path).rstrip('/'))
        except OSError:
            pass


def _get_dir_links(d, depth=4):
    """Walk directory d up to depth levels (not following links) and return paths of directory links."""
    out = []
    def walk(p, lvl):
        try:
            items = list(os.scandir(p))
        except OSError:
            return
        for i in items:
            if _is_link(i.path):
                if osp.isdir(i.path):
                    out.append(i.path)
            elif i.is_dir(follow_symlinks=False) and lvl < depth:
                walk(i.path, lvl + 1)
    walk(d, 0)
    return out


def _remove_node_modules(path):
    """Remove a node_modules directory link or symlink/junction farm safely (refuses real directories)."""
    if not osp.lexists(path):
        return
    if _is_link(path):
        _remove_dir_link(path)
        return
    unlink = (lambda x: os.rmdir(x)) if IS_WIN else _remove_dir_link
    kids = [osp.join(path, n) for n in os.listdir(path)]
    for c in kids:
        if osp.isdir(c) and not _is_link(c):
            if not osp.basename(c).startswith('@'):
                raise RuntimeError(f'Remove-NodeModules: {c} is a real folder - {path} is not a link farm, nothing deleted')
            real = next((osp.join(c, g) for g in os.listdir(c) if not _is_link(osp.join(c, g))), None)
            if real:
                raise RuntimeError(f'Remove-NodeModules: {real} is not a link - {path} is not a link farm, nothing deleted')
    for c in kids:
        if _is_link(c):
            unlink(c)
        elif osp.isdir(c):
            for g in [osp.join(c, x) for x in os.listdir(c)]:
                if not _is_link(g):
                    raise RuntimeError(f'Remove-NodeModules: {g} is not a link, not deleted')
                unlink(g)
            os.rmdir(c)
        else:
            os.remove(c)
    os.rmdir(path)


def _set_node_modules(to, frm, src_root, wt_root):
    """Link node_modules whole or mirror a workspace link farm; return True if updated."""
    to, frm, src_root, wt_root = (osp.abspath(x).rstrip('\\/') for x in (to, frm, src_root, wt_root))
    in_src = lambda x: x.lower().startswith(src_root.lower() + os.sep) or x.lower().startswith(src_root.lower() + '/')
    ls = lambda d: [osp.join(d, n) for n in os.listdir(d)] if osp.isdir(d) else []
    entries = ls(frm)
    ws = []
    for en in entries:
        if _is_link(en) and in_src(_link_target(en)):
            ws.append(en)
        elif osp.basename(en).startswith('@') and not _is_link(en) and osp.isdir(en):
            ws += [x for x in ls(en) if _is_link(x) and in_src(_link_target(x))]
    exists = osp.lexists(to)
    if not ws:
        if exists and _is_link(to) and _link_target(to) == frm:
            return False
        if exists:
            _remove_node_modules(to)
        _new_dir_link(to, frm)
        return True
    marker, want = osp.join(to, '.kit-farm.json'), f'{frm}|{wt_root}'
    if exists and not _is_link(to) and osp.exists(marker) and open(marker, encoding='utf-8').read().strip() == want:
        return False
    if exists:
        _remove_node_modules(to)
    os.makedirs(to, exist_ok=True)
    def add(en, dest):
        if _is_link(en):
            x = _link_target(en)
            if in_src(x):
                m = wt_root + x[len(src_root):]
                if osp.exists(m):
                    x = m
            _new_dir_link(dest, x)
        elif osp.isdir(en):
            _new_dir_link(dest, en)
        else:
            shutil.copy2(en, dest)
    for en in entries:
        dest = osp.join(to, osp.basename(en))
        if osp.basename(en).startswith('@') and not _is_link(en) and osp.isdir(en):
            os.makedirs(dest, exist_ok=True)
            for c in ls(en):
                add(c, osp.join(dest, osp.basename(c)))
        else:
            add(en, dest)
    with open(marker, 'w', encoding='utf-8') as fh:
        fh.write(want + '\n')
    return True


def _dep_stores(links=False):
    """Enumerate dependency stores (configured paths and _deps-* directories), optionally scanning active worktree links."""
    st = {}
    key = lambda p: str(p).replace('\\', '/').rstrip('/').lower()
    repos = kc.value('repos', []) or []
    def add(p, ref):
        k = key(p)
        if k not in st:
            st[k] = {'path': str(p).replace('\\', '/').rstrip('/'), 'exists': osp.isdir(p), 'refs': [], 'links': []}
        if ref:
            st[k]['refs'].append(ref)
    for rc in repos:
        if rc.get('linkFrom'):
            add(rc['linkFrom'], f"repos[{rc.get('name')}].linkFrom")
        for t, v in (rc.get('linkFromByTarget') or {}).items():
            for p in [x for x in _as_list(v) if x]:
                add(p, f"repos[{rc.get('name')}].linkFromByTarget.{t}")
    roots = sorted({key(r) for r in [osp.dirname(s['path']) for s in st.values()] + list(kc.conf().worktree_roots) if r and osp.isdir(r)})
    for par in roots:
        for d in sorted(glob.glob(osp.join(par, '_deps-*'))):
            if osp.isdir(d):
                add(d, '')
    if links:
        def hit(tgt, l):
            tk, n = key(tgt), 0
            if tk:
                for s in list(st):
                    if tk == s or tk.startswith(s + '/'):
                        st[s]['links'].append(str(l).replace('\\', '/'))
                        n += 1
            return n
        for g in [paths.common_dir(str(r.get('checkout'))) for r in repos if r.get('checkout') and osp.exists(osp.join(str(r['checkout']), '.git'))]:
            if not g:
                continue
            lfs = [osp.join(g, 'worktrees', w, 'claude-links') for w in (os.listdir(osp.join(g, 'worktrees')) if osp.isdir(osp.join(g, 'worktrees')) else [])] + [osp.join(g, 'claude-links')]
            for lf in [x for x in lfs if osp.exists(x)]:
                for l in [x.strip() for x in open(lf, encoding='utf-8', errors='replace') if x.strip()]:
                    if not osp.lexists(l):
                        continue
                    if _is_link(l):
                        hit(_link_target(l), l)
                    elif osp.isdir(l):
                        for c in [osp.join(l, n) for n in os.listdir(l)]:
                            if _is_link(c) and hit(_link_target(c), l):
                                break
    return list(st.values())


def _dep_stores_unnamed():
    """Return existing dependency stores not referenced by any configured linkFrom/linkFromByTarget."""
    un = lambda x: [s for s in x if s['exists'] and not s['refs']]
    return un(_dep_stores(links=True)) if un(_dep_stores()) else []


def _format_dep_store(s):
    """Format human-readable diagnostic summary of dependency store s."""
    t = f"{s['path']}: " + ('' if s['exists'] else 'MISSING on disk; ')
    t += f"named by {', '.join(s['refs'])}" if s['refs'] else 'no repos[].linkFrom / linkFromByTarget names it'
    t += f"; {len(s['links'])} worktree link(s) into it"
    if s['links']:
        t += f" ({', '.join(s['links'][:2])}{', ...' if len(s['links']) > 2 else ''})"
    return t + (': in use' if s['refs'] or s['links'] else ': a true orphan')


# ---- lane standard: doctor rows, port clashes, env aliases
def get_lane_path_args(text):
    """Extract data and log directory path arguments from a service command line."""
    return [{'key': m.group(1).lower(), 'path': m.group(2).replace('\\', '/').rstrip('/')}
            for m in re.finditer(r'(path\.data|path\.logs|datadir|data[-_]dir|log[-_]dir|log-error|defaults-file)[= ]\s*"?([^\s"]+)', str(text or ''), re.I)]


def get_lane_standard_rows(e):
    """Check lane service naming and isolated path isolation standards (localEnv.laneStandard) for env e."""
    sys_drive = os.environ.get('SystemDrive', '')   # Windows only: POSIX data paths have no system drive rule
    lvl = str(config.opt('laneStandard', 'WARN'))
    out = []
    row = lambda t: out.append({'level': lvl, 'what': f'lane standard: {t}'})
    names = config.env_names()
    raw = list(config.ENV_KEYS_RAW)
    first = names[0] if names else None
    if str(kc.setting('localEnv.laneIds', '')).lower() == 'bird' and e == first:
        for k in raw:
            m = re.match(r'^(?P<b>.+?)\d+$', k)
            if m and m.group('b') in raw:
                row(f'old lane id envs.{k}: rename the key to <product>-<bird> (localEnv.laneIds bird)')
    lm = kitlib.lane_map()
    if lm and e == first:   # laneIds "nn": override keys under their lane-<nn> id; an env's lanes stay inside its block of 10
        for r in [r for r in lm if r['k'] > 1]:
            for k in [x for x in (r['old'], r['bird']) if x in raw]:
                row(f"old lane id envs.{k}: rename the key to {r['id']} (localEnv.laneIds nn; lib/mysql_base_move.py -Config -Ids nn)")
        groups = {}
        for r in lm:
            groups.setdefault(r['env'], []).append(r)
        for g, rs in groups.items():
            if len(rs) > 9 and len(groups) > 1:
                row(f'env {g}: {len(rs)} lanes, laneIds nn allows 9 per env with 2+ envs (its ids would reach the next env\'s)')
    known = {'port', 'debugport', 'dir', 'wt', 'env', 'lane', 'bird', 'kit', 'workspace', 'artifact', 'javaargs', 'lanip', 'aot', 'aotfile', 'cache', 'reactor', 'tenant', 'mark', 'source', 'template', 'out'}
    for s in config.env_services(e):
        if s.get('external') and not s.get('start') and s.get('port'):
            row(f"service {s.get('name')} :{s['port']} of {e} is external (always on, shared by lanes and products): give it a start (+ init) per lane, data under the kit")
        cmds = [x for x in (s.get('start'), (s.get('init') or {}).get('cmd') if isinstance(s.get('init'), dict) else None, s.get('prepare')) if x]
        # a {token} no envy verb expands stays literal (the retired sandbox {suffix}: search ran on C:/.../rdata{suffix} folders)
        env_vals = [str(v) for v in (s.get('env') or {}).values()] if isinstance(s.get('env'), dict) else []
        txt = ' '.join([str(x) for x in cmds + _as_list(s.get('health')) + env_vals if x is not None])
        seen = []
        for m in re.finditer(r'(?<!\$)\{([A-Za-z]\w*)(?::[\w.-]+)?\}', txt):
            ph = m.group(1)
            if ph not in seen and ph.lower() not in known:
                seen.append(ph)
                out.append({'level': 'WARN', 'what': f"service {s.get('name')} of {e}: {{{ph}}} is no envy placeholder, it stays literal text (reference.md Lanes, Config)"})
        for a in [a for c in cmds for a in get_lane_path_args(str(c))]:
            if a['key'] != 'defaults-file' and sys_drive and a['path'].lower().startswith(f'{sys_drive}/'.lower()):
                row(f"service {s.get('name')} of {e} keeps {a['key']} on the system drive {sys_drive} ({a['path']}): move it under the lane's folder (.state/localenv/lanes)")
        # one data path per lane and product: another env running the same service on the same path shares its data
        for a in [a for a in get_lane_path_args(str(s.get('start') or '')) if a['key'] in ('path.data', 'datadir', 'data-dir', 'data_dir')]:
            for o in [n for n in names if n != e]:
                os_ = next((x for x in config.env_services(o) if x.get('name') == s.get('name') and x.get('start')), None)
                if os_ and [b for b in get_lane_path_args(str(os_['start'])) if b['key'] == a['key'] and b['path'].lower() == a['path'].lower()]:
                    row(f"service {s.get('name')} of {e} shares {a['key']} {a['path']} with {o}: one folder per lane (use {{lane}} and the env name)")
    return out


def test_port_clash():
    """Report ports claimed by multiple envs/services (shared unstarted external services allowed)."""
    by = {}
    envs = (config.le() or {}).get('envs') or {}
    for n in config.env_names():
        for s in [s for s in ((envs.get(n) or {}).get('services') or []) if s and s.get('port')]:
            pps = [{'p': s['port'], 'w': f"{n}/{s.get('name')}", 'x': bool(s.get('external')), 'c': str(s.get('start') or '')}]
            if s.get('debugPort'):
                pps.append({'p': s['debugPort'], 'w': f"{n}/{s.get('name')} (debug)", 'x': False, 'c': ''})
            for pp in pps:
                by.setdefault(str(pp['p']), []).append({'who': pp['w'], 'external': pp['x'], 'start': pp['c']})
    out = []
    for port, u in by.items():
        if len(u) < 2:
            continue
        # one external service shared by several envs (same start or none) is fine
        if [x for x in u if not x['external']] or len({x['start'] for x in u}) > 1:
            out.append(f"port {port} is claimed by {', '.join(x['who'] for x in u)}")
    return out


# ---- lane worktrees: a lane repo's worktree and its dependency links
def stop_tree_holders(e, r):
    """Stop services running out of env worktree r['wt'] before syncing so Windows file locks clear."""
    st = state.read_state(e)
    for s in [s for s in config.env_services(e) if s.get('repo') and not s.get('artifact') and config.managed(s) and config.repo_of(e, s) == r['name']]:
        x = st['services'].get(s.get('name')) or {}
        if not (x.get('status') == 'up' or state.owned(x)):
            continue
        print(f"[{e}] {s.get('name')} runs from {r['wt']}: stopped for the sync, restarts with the release")
        procs.stop_svc(e, s, 'sync: frees the env worktree')
        TREE_STOPPED.add(s.get('name'))


def restart_tree_stopped(e, new_repos=(), new_release=0, keep=()):
    """Restart services previously stopped by stop_tree_holders (excluding keep repos handled by release switch-over)."""
    out = []
    for n in list(TREE_STOPPED):
        s = config.svc(e, n)
        x = state.read_state(e)['services'].get(n) or {}
        if config.repo_of(e, s) in keep and not s.get('hot'):
            continue
        TREE_STOPPED.discard(n)
        if x.get('status') == 'up' or state.owned(x):
            continue
        rel = new_release if new_release and config.repo_of(e, s) in new_repos else int(x.get('release') or 0)
        try:
            out += _lines(procs.start_svc(e, s, rel, None))
        except Exception as ex:
            out.append(f'[{e}] {n} did not come back after the sync: {_first_line(ex)} (starts at its next lease)')
    return out


def ensure_worktree(e, r):
    """Create or migrate env repo r's worktree to the current naming layout, moving dead folders aside."""
    co = (r.get('cfg') or {}).get('checkout', '')
    old = kitlib.lane_worktree(e, co, old=True)
    if _same(r['wt'], old) and not osp.exists(osp.join(r['wt'], '.git')):   # lanes -Migrate moved it since EnvRepos
        r['wt'] = kitlib.lane_worktree(e, co, new=True)
    if osp.exists(osp.join(r['wt'], '.git')) and _same(r['wt'], old):   # old names: moved once the lane is idle (a service may run from it)
        up = len([v for v in state.read_state(e)['services'].values() if (v or {}).get('status') in ('up', 'starting')])
        mv = _move_lane_worktree(e, co, f'{up} service(s) up' if up else '')
        if str(mv or '').startswith('moved'):
            r['wt'] = kitlib.lane_worktree(e, co, new=True)
        if mv:
            print(mv)
        return
    if test_lane_worktree(r['wt']):
        return
    if osp.lexists(r['wt']):   # a plain folder or a dead .git link: moved aside (cleanup sweep judges it), made again below
        if not test_dead_lane_dir(r['wt']):
            top = _git(r['wt'], 'rev-parse', '--show-toplevel')
            raise RuntimeError(f"[{e}] {r['wt']} has a live .git but is not its own git worktree (toplevel: {(top.out + top.err).strip()}): check it by hand (never moved)")
        aside = f"{r['wt']}.stale-{_new_kit_id('stale', number=True)}"
        shutil.move(r['wt'], aside)
        _git(co, 'worktree', 'prune')
        kitlib.warn(f"[{e}] {r['wt']} was not its own git worktree: moved to {aside}")
    print(f"[{e}] creating worktree {r['wt']} ({r['name']} @ {r.get('target')})")
    _git(co, 'branch', '-D', f'localenv/{e}')   # old names, no worktree: test merges only
    wb = r.get('branch') or kitlib.lane_branch(e)
    wn = r.get('wtName') or f'lane-{kitlib.lane_slug(e)}'
    env = dict(os.environ, KIT_NO_INBOX='1')
    res = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(kc.conf().kit, 'kitlib', 'crafty', 'crafty.py'), 'wt', 'new', '-Repo', co, '-Branch', wb,
                                '-Target', r.get('target') or '', '-Name', wn], 3600, env=env)
    out = [x for x in (res.out + '\n' + res.err).splitlines() if x.strip()]
    for x in out:
        print(f'  {x}')
    # a failed wt new (a missing dep source) surfaced here, not as Sync-Repo's "toplevel: )"
    if not test_lane_worktree(r['wt']):
        raise RuntimeError(f"[{e}] lane worktree {r['wt']} ({r['name']} @ {r.get('target')}) not created: {out[-1] if out else f'wt new exit {res.code}, no output'}")


def test_lane_worktree(d):
    """Return True if d is the top-level directory of its own git worktree."""
    if not d or not osp.isdir(d):
        return False
    top = _git(d, 'rev-parse', '--show-toplevel').out.strip()
    return bool(top) and _same(top, d)


def resolve_lane_keep_both(e, r, d, files, hooks_dir):
    """Resolve conflicts that only touch configured appendOnly files by keeping both sides and committing."""
    files = [str(f) for f in (files or [])]
    if not files:
        return False
    globs = [str(g) for g in _as_list(_repo_conf(r['name'], 'appendOnly', [])) if g]
    tool = code.get_mig_tool(e)
    for f in files:
        rel = f.replace('\\', '/')
        # both sides present (no modify / delete), conflict markers in the file (no binary conflict)
        lu = [x for x in _git(d, 'ls-files', '-u', '--', f).out.splitlines() if re.match(r'^\d+ \S+ [23]\t', x)]
        try:
            txt = open(osp.join(d, f), encoding='utf-8', errors='replace').read()
        except OSError:
            txt = ''
        if len(lu) != 2 or not re.search(r'(?m)^<<<<<<< ', txt):
            return False
        if not ([g for g in globs if fnmatch.fnmatchcase(rel.lower(), g.replace('\\', '/').lower())]
                or (code.test_mig_verb(tool, 'appendOnly') and code.mig_verb(tool, 'appendOnly', {'file': osp.join(d, f)}))):
            return False
    kb = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(kc.conf().kit, 'kitlib', 'crafty', 'devtools.py'), 'keepboth', *[osp.join(d, f) for f in files]], 300)
    if kb.code:
        return False
    for f in files:
        if re.search(r'(?m)^(<<<<<<<|>>>>>>>) ', open(osp.join(d, f), encoding='utf-8', errors='replace').read()):
            return False
    _git(d, 'add', '--', *files)
    env = dict(os.environ, **_commit_env())
    c = proc.run_exe('git', ['-C', d, '-c', f'core.hooksPath={hooks_dir}', '-c', 'user.name=localenv', '-c', 'user.email=localenv@localhost', 'commit', '-q', '--no-edit'], 300, env=env)
    return not c.code


def test_dead_lane_dir(d):
    """Return True if d has no .git entry or points to a removed worktree gitdir."""
    g = osp.join(d, '.git')
    if not osp.lexists(g):
        return True
    if osp.isdir(g):
        return False
    try:
        with open(g, encoding='utf-8', errors='replace') as fh:
            gd = re.sub(r'^gitdir:\s*', '', fh.readline()).strip()
    except OSError:
        gd = ''
    return not (gd and osp.exists(gd if _rooted(gd) else osp.join(d, gd)))


def get_lane_dep_sources(r):
    """Return configured dependency source paths (linkFromByTarget, linkFrom, or checkout)."""
    c = r.get('cfg') or {}
    lfbt = c.get('linkFromByTarget') or {}
    if lfbt and lfbt.get(r.get('target')):
        v = lfbt[r.get('target')]
    elif c.get('linkFrom') and r.get('target') == c.get('target'):
        v = c['linkFrom']
    else:
        v = c.get('checkout')
    return [str(x) for x in _as_list(v)]


def get_lane_worktree_rows(e, fix=False, repos=None):
    """Collect doctor rows for missing dep sources or broken lane worktree folders (recreating when fix=True and idle)."""
    out = []
    if repos is None:
        try:
            repos = list(config.env_repos(e).values())
        except Exception as ex:
            return [{'level': 'FAIL', 'what': f'lane repos: {_first_line(ex)}'}]
    for r in repos:
        ok = test_lane_worktree(r['wt'])
        miss = [m for m in get_lane_dep_sources(r) if not osp.exists(m)]
        for m in miss:
            out.append({'level': 'WARN' if ok else 'FAIL', 'what': f"{r['name']} @ {r.get('target')}: dependency source {m} is missing (kit.local.json repos[].linkFromByTarget): create it, else no new lane worktree"})
        if ok or not osp.lexists(r['wt']):   # not made yet: the next refresh makes it
            continue
        what = f"lane worktree {r['wt']} ({r['name']} @ {r.get('target')}) is not its own git worktree"
        if not test_dead_lane_dir(r['wt']):
            out.append({'level': 'FAIL', 'what': f'{what}, its .git is live: check it by hand'})
            continue
        busy = _get_lane_busy(e, state.read_state(e)) if fix else ''
        if fix and not miss and not busy:
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    ensure_worktree(e, r)
                    sync_dep_links(e, r)
                out.append({'level': 'OK', 'what': f'fixed: {what}; made again'})
            except Exception as ex:
                out.append({'level': 'FAIL', 'what': f'-Fix: {_first_line(ex)}'})
            continue
        tail = 'the missing dependency source blocks remaking it' if miss else (f'-Fix waits: lane in use ({busy})' if busy else f'refresh or envy.py doctor -Env {e} -Fix remakes it')
        out.append({'level': 'WARN', 'what': f'{what}: {tail}'})
    return out


def sync_dep_links(e, r):
    """Sync-DepLinks: each package's node_modules linked from its dep source; .venv links pointed at the first source."""
    srcs = get_lane_dep_sources(r)
    for s in srcs:
        if not osp.exists(s):
            kitlib.warn(f"[{e}] dependency source {s} for {r['name']} @ {r.get('target')} does not exist")
            return
    srcs, note = [osp.abspath(s) for s in srcs], ''
    if not _same(srcs[0], (r.get('cfg') or {}).get('checkout')):   # stores only: the branch's lockfile picks one, not the target's name
        srcs, note = kitlib.match_dep_store(r['wt'], srcs)
    if note:
        print(f"[{e}] {r['name']}: {note}")
    for pj in [x for x in _git(r['wt'], 'ls-files', '--', 'package.json', '*/package.json').out.splitlines() if x and 'node_modules/' not in x]:
        rel = osp.dirname(pj) or '.'
        src = next((s for s in srcs if osp.exists(osp.join(s, rel, 'node_modules'))), srcs[0])
        frm, to = osp.join(src, rel, 'node_modules'), osp.join(r['wt'], rel, 'node_modules')
        if osp.exists(frm) and _set_node_modules(to, frm, src, r['wt']):
            print(f"[{e}] {r['name']}: {osp.join(rel, 'node_modules')} linked from {src}")
    for l in [l for l in _get_dir_links(r['wt'], 4) if osp.basename(l) == '.venv']:
        rel = osp.relpath(l, r['wt'])
        want = osp.join(srcs[0], rel)
        if not osp.exists(want) or _link_target(l).rstrip('\\/') == want.rstrip('\\/'):
            continue
        _remove_dir_link(l)
        _new_dir_link(l, want)
        print(f"[{e}] {r['name']}: {rel} now links {want}")


# services[].sharedFiles (owner 2026-12-01, disk wear F): tracked read-only files kept out of the checkout, hard-linked per blob
def get_lane_shared_files(e, r):
    """Return worktree-relative sharedFiles configured on repo r's services (skipping outside paths/globs)."""
    out = []
    for s in [s for s in config.env_services(e) if s.get('sharedFiles') and s.get('repo') and config.repo_of(e, s) == r['name']]:
        for f in _as_list(s['sharedFiles']):
            p = osp.join(config.svc_dir(e, s), str(f))
            try:
                rp = osp.relpath(p, r['wt']).replace('\\', '/')
            except ValueError:   # another drive: GetRelativePath gives the full path
                rp = osp.abspath(p).replace('\\', '/')
            if re.match(r'^\.\.(/|$)', rp) or re.search(r'[*?\[\]!#]', rp):
                kitlib.warn(f"[{e}] {s.get('name')}: sharedFiles '{f}' skipped (outside the worktree or a pattern character)")
                continue
            if rp not in out:
                out.append(rp)
    return out


def remove_lane_file(lf):
    """Make a read-only shared hard-link file writable and delete it."""
    if osp.lexists(lf):
        os.chmod(lf, stat.S_IWRITE | stat.S_IREAD)
        os.remove(lf)


def set_lane_sparse(e, r):
    """Update git sparse-checkout exclusions for repo r so sharedFiles are omitted before worktree reset."""
    want, d = get_lane_shared_files(e, r), r['wt']
    on = _git(d, 'config', '--worktree', '--get', 'core.sparseCheckout').out.strip() == 'true'
    if not want:
        if on:
            try:
                for sk in [x for x in _git(d, 'ls-files', '-t').out.splitlines() if x.startswith('S ')]:
                    remove_lane_file(osp.join(d, sk[2:]))   # linked copies: git checks them out again
            except Exception as ex:
                kitlib.warn(f"[{e}] {r['name']}: shared files off next sync (a file is in use: {ex})")
                return
            code.g(d, 'sparse-checkout', 'disable')
            print(f"[{e}] {r['name']}: shared files off: full checkout")
        return
    pat = ['/*'] + [f'!/{w}' for w in want]
    pf = _git(d, 'rev-parse', '--git-path', 'info/sparse-checkout').out.strip()
    if not re.match(r'^([A-Za-z]:)?[\\/]', pf):
        pf = osp.join(d, pf)
    if on and osp.exists(pf) and '\n'.join(x for x in open(pf, encoding='utf-8', errors='replace').read().splitlines() if x) == '\n'.join(pat):
        return
    try:
        for w in want:
            remove_lane_file(osp.join(d, w))   # git keeps a file outside the patterns
    except Exception as ex:
        kitlib.warn(f"[{e}] {r['name']}: shared files from the next sync (a file is in use: {ex})")
        return
    code.g(d, 'sparse-checkout', 'set', '--no-cone', *pat)
    code.g(d, 'config', '--worktree', 'sparse.expectFilesOutsideOfPatterns', 'true')
    print(f"[{e}] {r['name']}: shared read-only copies for {', '.join(want)}")


def sync_lane_shared(e, r):
    """Hard-link each sharedFile from <localenv>/shared/<blob>/ into repo worktree r (falling back to checkout on error)."""
    d = r['wt']
    root = osp.join(paths.kit_path('localenv'), 'shared')
    for w in get_lane_shared_files(e, r):
        oid = _git(d, 'rev-parse', f'HEAD:{w}').out.strip()
        if not oid:
            continue   # not in this commit
        lf = osp.join(d, w)
        if _git(d, 'cat-file', '-t', oid).out.strip() != 'blob':
            kitlib.warn(f"[{e}] {r['name']}: sharedFiles {w} is not a file: skipped")
            continue
        sd = osp.join(root, oid)
        src = osp.join(sd, osp.basename(w))
        try:
            if not osp.exists(src):
                os.makedirs(sd, exist_ok=True)
                tmp = f'{src}.{os.getpid()}.tmp'
                with open(tmp, 'wb') as fh:   # binary-safe; LFS smudge applies
                    rc = subprocess.run(['git', '-C', d, 'cat-file', '--filters', f'HEAD:{w}'], stdout=fh, stderr=subprocess.DEVNULL).returncode
                if rc:
                    with contextlib.suppress(OSError):
                        os.remove(tmp)
                    raise RuntimeError(f'blob {oid} not read (git exit {rc})')
                try:
                    os.rename(tmp, src)
                except OSError:   # another lane wrote it first
                    with contextlib.suppress(OSError):
                        os.remove(tmp)
                    if not osp.exists(src):
                        raise
            os.utime(sd, None)   # in use: kept by the prune below
            sf = os.stat(src)
            cur = os.stat(lf) if osp.exists(lf) else None
            if cur and cur.st_size == sf.st_size and cur.st_mtime == sf.st_mtime:
                continue   # already this copy
            remove_lane_file(lf)
            os.makedirs(osp.dirname(lf), exist_ok=True)
            try:
                os.link(src, lf)
            except OSError as ex:
                shutil.copy2(src, lf)
                kitlib.warn(f"[{e}] {r['name']}: {w} copied (no hard link: {ex})")
        except Exception as ex:   # this lane gets its own checkout of the file; the sync goes on
            kitlib.warn(f"[{e}] {r['name']}: {w} not shared ({ex}): checked out instead")
            try:
                if not osp.exists(lf):
                    code.g(d, 'checkout', '--ignore-skip-worktree-bits', 'HEAD', '--', w)
                    code.g(d, 'update-index', '--skip-worktree', '--', w)
            except Exception as ex2:
                kitlib.warn(f"[{e}] {r['name']}: {w} missing: {ex2}")
    if osp.isdir(root):   # a lane still linked keeps its data
        cut = _now().timestamp() - 7 * 86400
        for sd in [osp.join(root, n) for n in os.listdir(root)]:
            if osp.isdir(sd) and os.stat(sd).st_mtime < cut:
                for f in [osp.join(sd, n) for n in os.listdir(sd) if osp.isfile(osp.join(sd, n))]:
                    with contextlib.suppress(OSError):
                        os.chmod(f, stat.S_IWRITE | stat.S_IREAD)
                shutil.rmtree(sd, ignore_errors=True)
        for dp, _, fs in os.walk(root):   # every link read-only again
            for n in fs:
                f = osp.join(dp, n)
                if not n.endswith('.tmp') and os.access(f, os.W_OK):
                    with contextlib.suppress(OSError):
                        os.chmod(f, stat.S_IREAD)


def get_svc_config_error(e, s):
    """Return a config error for service s (a target without a repo; a lane k>1 whose init, not yet run, inherits lane 1's copy source while a sibling sets its own), else None."""
    if not s.get('repo') and s.get('target'):
        return f"[{e}] {s.get('name')}: config: target {s['target']} needs a repo (kit.local.json localEnv.envs.{e}.services[{s.get('name')}].repo): not started, no retry until the config changes"
    ini = s.get('init') if isinstance(s.get('init'), dict) else {}
    if ini.get('inherited') and ini.get('cmd') and not ini.get('donor') and not (ini.get('creates') and osp.exists(config.expand_placeholders(str(ini['creates']), e, s, config.svc_dir(e, s), ''))):
        c = config.get_env_cfg(e)
        sib = next((n for n, x in (config.le() or {}).get('envs', {}).items() if n != e and x.get('group') == c.get('group') and int(x.get('lane') or 1) > 1
                    and [y for y in x.get('services') or [] if y and y.get('name') == s.get('name') and isinstance(y.get('init'), dict) and not y['init'].get('inherited')]), '')
        if sib:   # its siblings copy from their own source (lane 1 after a base move); this lane would copy lane 1's source
            return f"[{e}] {s.get('name')}: config: lane {c.get('lane')} of {c.get('group')} inherits lane 1's init (lane 1's copy source) while {sib} sets its own: add kit.local.json localEnv.envs.{e}.services[{s.get('name')}].init like {sib}'s: not started, no retry until the config changes"
    return None


def resolve_svc_dir(e, s):
    """Resolve service s's start directory, creating its lane worktree and dep links on demand if needed."""
    ce = get_svc_config_error(e, s)
    if ce:
        raise RuntimeError(ce)
    d = config.svc_dir(e, s)
    if not osp.exists(d) and s.get('repo'):
        r = config.env_repos(e).get(config.repo_of(e, s))
        if r and not osp.exists(osp.join(r['wt'], '.git')):
            try:
                ensure_worktree(e, r)
            except Exception:
                if not osp.exists(osp.join(r['wt'], '.git')):
                    raise
            sync_dep_links(e, r)
            d = config.svc_dir(e, s)
    return d


# ---- doctor: what an env needs to run (doctor verb; deploy stops on a FAIL)
_DB_SKIP = re.compile(r'^(_|engine$|name$|user$|host$|uri$|jdbc$|passwordEnv$|schemasQuery$|afterRevert$|flashbackExclude$|bin$)', re.I)
_SCRIPT = re.compile(r'"([^"]+\.(?:ps1|py|sh|cmd|bat|mjs|js|exe))"|(?<![\w"\'])((?:[A-Za-z]:[\\/]|/)[^\s"\']+\.(?:ps1|py|sh|cmd|bat|mjs|js|exe))(?=[\s"\']|$)')


def get_doctor(e, fix=False):
    """Run env diagnostics for env e and return list of {level, env, what} rows."""
    c = config.get_env_cfg(e)
    rows = []
    add = lambda lvl, what: rows.append({'level': lvl, 'env': e, 'what': what})
    for x in test_port_clash():
        add('FAIL', x)
    for x in get_lane_standard_rows(e) + get_lane_worktree_rows(e, fix=fix):
        add(x['level'], x['what'])
    for ds in _dep_stores_unnamed():
        add('WARN', f"dependency store {_format_dep_store(ds)} (crafty configuration.md 'Dependency stores')")
    if c.get('sandbox'):
        add('WARN', f'envs.{e}.sandbox: migration sandboxes are retired: remove the key')
    cdb = c.get('db') if isinstance(c.get('db'), dict) else {}
    for k in [k for k in ('snapshot', 'restore', 'prune', 'keepDays', 'keep') if cdb.get(k) is not None]:
        add('WARN', f'envs.{e}.db.{k} : full-DB snapshots are retired (marks + restore + seed replace them): remove the key')
    db_down = db.db_svc_down(e)   # a lane DB that starts with a lease: its checks wait for it
    if db_down:
        add('OK', f"db service {(db.db_svc(e) or {}).get('name')} is down (it starts with a lease): db checks skipped")
    elif getattr(db_presets, 'get_db_mark_doctor', None):
        xs = list(db_presets.get_db_mark_doctor(e) or []) + list(db_presets.get_db_temp_doctor(e) or [])
        for fn in ('get_db_expect_doctor', 'get_db_pool_doctor'):
            if getattr(db_presets, fn, None):
                xs += list(getattr(db_presets, fn)(e) or [])
        for x in xs:
            add(x['level'], x['what'])
    if db.marks_on(e) and not db_down:
        st0 = state.read_state(e)
        bs = [m for m in st0.get('marks') or [] if m and m.get('kind') == 'baseline']
        days = (st0.get('binlog') or {}).get('days')
        if not bs:
            add('WARN', f'no baseline mark: envy.py seed -Env {e} (a green seed marks baseline-<nnnn>)')
        elif days and (_now() - _dt(bs[-1]['at'])).total_seconds() / 86400 > float(days) - 3:   # param-ok: warn 3 d before the binlog drops the mark
            add('WARN', f"baseline mark {bs[-1].get('name')} expires with the binlog ({days} d): seed -Env {e} again")
    f = str(c['envFile']) if c.get('envFile') else osp.join(paths.kit_path('localenv-env'), f"{c.get('group')}.env")   # a lane's own file is optional
    if not osp.exists(f):
        add('FAIL' if c.get('envFile') else 'WARN', f"env file {f} is missing{'' if c.get('envFile') else ' (secrets go there)'}")
    cmds, none = {}, {'port': ''}
    ws = kc.conf().workspace
    for n, v in cdb.items():
        if isinstance(v, str) and not _DB_SKIP.match(n) and v.lower() != 'liquibase':
            cmds[f'db.{n}'] = config.expand_placeholders(v, e, none, ws, '')
    for m in [m for m in _as_list(c.get('smoke')) if m and m.get('cmd')]:
        cmds[f"smoke '{m.get('name')}'"] = config.expand_placeholders(str(m['cmd']), e, none, ws, '')
    for s in config.env_services(e):
        ce = get_svc_config_error(e, s)
        if ce:
            add('FAIL', ce)
            continue
        try:
            d = config.svc_dir(e, s)
        except Exception as ex:
            add('FAIL', f"{s.get('name')}: {_first_line(ex)}")
            continue
        for k in ('start', 'build'):
            if s.get(k):
                cmds[f"{s.get('name')}.{k}"] = config.expand_placeholders(str(s[k]), e, s, d, '')
        try:
            v = config.env_vars(e, s) or {}
        except Exception:
            v = {}
        # a missing key starts a service that fails later (e.g. a 401); NAME=value pins a safety value (e.g. outbound calls to a closed port)
        for rk in [x for x in _as_list(s.get('requiredEnv')) if x]:
            rn, _, rw = str(rk).partition('=')
            rw = rw if '=' in str(rk) else None
            rg = str(_iget(v, rn) or '').strip()
            if not rg:
                add('FAIL', f"{s.get('name')}: requiredEnv {rn} is not set (env file, envs.{e}.env or the service's env)")
            elif rw is not None and rg != rw:
                add('FAIL', f"{s.get('name')}: requiredEnv {rn} must be '{rw}' (envs.{e}.env or localEnv.defaults.env)")
        jh = _iget(v, 'JAVA_HOME') or (os.environ.get('JAVA_HOME') if re.search(r'\b(java|mvnw?|gradlew?)\b', f"{s.get('start') or ''} {s.get('build') or ''}", re.I) else None)
        if jh and not osp.exists(osp.join(jh, 'bin')):
            add('FAIL', f"{s.get('name')}: JAVA_HOME {jh} has no bin folder")
        if s.get('reactor'):
            try:
                rm = shared_builds.get_reactor_modules(e, s)
            except Exception:
                rm = None
            if rm and rm.get('skip'):
                add('WARN', f"{s.get('name')}.reactor: {', '.join(rm['skip'])} not built (their parent is outside {rm.get('me')}'s chain: Maven default plugins); they come from the local repository")
        jw = shared_builds.get_java_inc_off_warn(e, s)
        if jw:
            add('WARN', jw)
        if s.get('unpack'):
            uf = [x for x in log.read_log(['env'], _now() - datetime.timedelta(days=7)) if x.get('env') == e and x.get('event') == 'unpack-fallback' and x.get('service') == s.get('name')]   # param-ok: a week of fallbacks
            if uf:
                add('WARN', f"{s.get('name')}.unpack failed {len(uf)}x in 7 d (the plain artifact was staged): {uf[-1].get('why')}")
        if s.get('classpathFile'):   # thin jar: start reads the release's argfile
            if not re.search(r'\{javaArgs\}', str(s.get('start') or ''), re.I):
                add('WARN', f"{s.get('name')}.classpathFile is set but start has no @\"{{javaArgs}}\"")
            ra = str((state.read_state(e)['services'].get(s.get('name')) or {}).get('artifact') or '')
            if ra and osp.exists(ra) and not osp.exists(shared_builds.java_args_file(ra)):
                add('WARN', f"{s.get('name')}: the running release {osp.dirname(ra)} has no java.args (staged before classpathFile): a restart fails until the next deploy")
        if s.get('artifact') and s.get('repo'):
            if not osp.exists(d):
                add('WARN', f"{s.get('name')}: {d} does not exist yet (the first deploy / refresh creates it)")
            elif not (osp.isdir(osp.join(d, s['static'])) if s.get('static') else [x for x in glob.glob(osp.join(d, s['artifact'])) if osp.isfile(x)]):
                add('WARN', f"{s.get('name')}: nothing matches artifact {s['artifact']} in {d} yet (the next deploy / refresh builds it)")
        for u in [u for u in _as_list(s.get('health')) + [m.get('url') for m in _as_list(c.get('smoke')) if m and m.get('url') and m.get('service') == s.get('name')] if u]:
            if re.search(r'//localhost[:/]', str(u), re.I):
                add('WARN', f"{s.get('name')}: {u} uses localhost: use http://127.0.0.1:{{port}} (localhost can resolve to ::1 first)")
        if not s.get('port') or not config.managed(s):
            continue
        pp = list(procs.get_port_pids(int(s['port'])) or [])
        if not pp:
            continue
        if not procs.test_port_listening(int(s['port'])):
            add('WARN', f"{s.get('name')}: port {s['port']} listens, but not on IPv4 (127.0.0.1 or the LAN address): bind 127.0.0.1 or 0.0.0.0")
            continue
        x = state.read_state(e)['services'].get(s.get('name')) or {}
        mine = list(procs.tree_ids(int(x['pid']))) if state.owned(x) else []
        foreign = [p for p in pp if p not in mine and not state.env_process(p, e)]
        if foreign:
            add('WARN', f"{s.get('name')}: port {s['port']} held by pid {','.join(str(p) for p in foreign)}, which the env did not start: a restart there fails")
        if s.get('health') and not procs.healthy(e, s):
            add('WARN', f"{s.get('name')}: {s['health']} does not answer (< 500) while the port is up")
    # a lane worktree not made yet (a service of a newly added repo): its start or deploy makes it, so its scripts only WARN
    try:
        unmade = [osp.abspath(r['wt']).rstrip('\\/') for r in config.env_repos(e).values() if not osp.exists(osp.join(r['wt'], '.git'))]
    except Exception:
        unmade = []
    for k, cmd in cmds.items():
        for m in _SCRIPT.finditer(str(cmd)):
            path = m.group(1) or m.group(2)
            if re.search(r'[{}]', path) or not _rooted(path):
                continue
            full = osp.abspath(path).lower()
            in_unmade = [u for u in unmade if full.startswith(u.lower() + '\\') or full.startswith(u.lower() + '/')]
            if in_unmade and not osp.exists(path):
                add('WARN', f'{k}: script {path} is in a lane worktree not made yet (the first start or deploy makes it; checked again then)')
            elif not osp.exists(path):
                add('FAIL', f'{k}: script {path} does not exist')
    return rows


# ---- baseline: a clean env's DB becomes its new baseline mark in place (no copy); a new lane's init copies only a clean donor
def add_seed_baseline(e, by):
    """Add-SeedBaseline: the env's DB up with no baseline mark -> a green seed -Check marks one; its line or None."""
    if not db.marks_on(e) or [m for m in state.read_state(e).get('marks') or [] if m and m.get('kind') == 'baseline']:
        return None
    try:
        f = db.seed_file(e)
        if not osp.exists(f):
            return None
        with open(f, encoding='utf-8') as fh:
            sd = json.load(fh)
        if [i for i in sd.get('items') or [] if i and not (i.get('check') or {}).get('sql')]:
            return f'[{e}] no baseline mark: its seed has non-SQL checks (envy.py seed -Env {e} once the env is up)'
        db.SEED_BAD = False
        db.run_seed(e, check=True)
        if db.SEED_BAD:
            return f'[{e}] no baseline mark: the seed check is not green (envy.py seed -Env {e})'
        return f"[{e}] mark {db.new_mark(e, _new_kit_name('baseline', e), 'baseline')} (seed check green at the {by} start)"
    except Exception as ex:
        return f'[{e}] no baseline mark: {_first_line(ex)}'


def get_baseline_busy(e, donor=False):
    """Return reason why env e cannot act as a clean baseline due to active train/layers/leases/holds, else None."""
    st = state.read_state(e)
    if st.get('train') or [q for q in st.get('requests') or [] if q.get('status') not in ('done', 'deferred')]:
        return 'a train or request is open'
    ly = []
    for rn in list(st['release']['repos']):
        for l in state.layers(st, rn):
            b = str(l.get('branch') or '')
            if b not in ly:
                ly.append(b)
    if ly:
        return f"unmerged layer(s) {', '.join(ly)}"
    if st.get('leases'):
        return f"lease(s) of {', '.join(st['leases'])}"
    if not donor and st.get('holds'):
        return f"hold(s) of {', '.join(st['holds'])}"
    return None


def get_baseline_block(e, donor=False):
    """Return reason why env e's DB is not a clean baseline (seed, clean SQL checks, unmerged migrations), else None."""
    if not donor and not db.marks_on(e):
        return 'no marks here (db.engine)'
    busy = get_baseline_busy(e, donor=donor)
    if busy:
        return busy
    if db.db_svc_down(e):
        return 'its DB is down'
    f = db.seed_file(e)
    if not osp.exists(f):
        return f'no seed file {f}'
    with open(f, encoding='utf-8') as fh:
        sd = json.load(fh)
    cl = [x for x in _as_list(sd.get('clean')) if x and x.get('sql')]
    if not cl:
        return f'no test-data check: {f} has no clean items ({{ name, sql, expect }})'
    db.SEED_BAD = False
    db.run_seed(e, check=True)
    if db.SEED_BAD:
        return 'the seed check is not green (a cmd check needs its service up)'
    for c in cl:
        err = db.run_hook(e, 'query', {'sql': str(c['sql'])})
        if err:
            return f"clean check {c.get('name')} failed: {err}"
        v = next((str(x).strip() for x in _lines(getattr(db, 'HOOK_OUT', None)) if str(x).strip()), '')
        if not re.search(str(c['expect']) if c.get('expect') else '^0$', v, re.I):
            return f"test data left: {c.get('name')} = {v}"
    tool = code.get_mig_tool(e)
    if tool != 'none' and not code.test_mig_verb(tool, 'unmerged'):
        return f'migration tool {tool} has no unmerged verb'
    if tool != 'none':
        um = [x for x in _as_list(code.mig_verb(tool, 'unmerged', {'e': e})) if x]
        if um:
            return "applied migration(s) its changelog lacks: " + '; '.join(f"{x.get('schema')} {x.get('count')} ({', '.join(str(y) for y in _as_list(x.get('sample')))})" for x in um)
    return None


def update_baseline(e, st, checked=False):
    """Periodic chore: capture a new baseline mark when env e is clean past its previous baseline, or record hold reason."""
    if not db.marks_on(e):
        return None
    bs = [m for m in st.get('marks') or [] if m and m.get('kind') == 'baseline']
    if not bs:
        return None
    b = bs[-1]
    if int(st['release'].get('n') or 0) <= int(b.get('release') or 0) and not [m for m in st.get('marks') or [] if m and m.get('kind') != 'baseline' and _dt(m['at']) > _dt(b['at'])]:
        return None
    h = st.get('baselineHold') or {}
    deep = False
    why = None if checked else get_baseline_busy(e)
    if not why and not checked:
        if h.get('deep') and (_now() - _dt(h['at'])).total_seconds() / 60 < 60:   # param-ok: a deep check under 1 h old is reused
            return None
        deep = True
        try:
            why = get_baseline_block(e)
        except Exception as ex:
            why = f'check failed: {_first_line(ex)}'
    if why:
        if str(h.get('why') or '') != why or deep:
            hold = {'why': why, 'at': config.now(), 'deep': deep}
            state.update_state(e, lambda x: x.__setitem__('baselineHold', hold))
        if str(h.get('why') or '') != why:
            return f"baseline stays {b.get('name')}: {why}"
        return None
    s2 = state.read_state(e)
    if get_baseline_busy(e) or int(s2['release'].get('n') or 0) != int(st['release'].get('n') or 0) or len(s2.get('marks') or []) != len(st.get('marks') or []):
        return None
    n = db.new_mark(e, _new_kit_name('baseline', e), 'baseline')
    state.update_state(e, lambda x: x.pop('baselineHold', None))
    config.event(e, 'baseline', {'name': n, 'from': b.get('name'), 'release': int(st['release'].get('n') or 0)})
    return f"mark {n}: clean on release {st['release'].get('n')} (no layer, lease or hold, seed and clean checks green, no unmerged migration): the new baseline (was {b.get('name')})"


def assert_init_donor(e, s, copied=False, marker=''):
    """Verify services[].init.donor is a clean baseline before/after copying, cleaning marker and raising if not."""
    init = s.get('init') if isinstance(s.get('init'), dict) else {}
    d = str(init.get('donor') or '')
    if not d:
        return []
    why = get_baseline_block(d, donor=True)
    if why and copied:
        if marker and osp.isfile(marker):
            os.remove(marker)
        elif marker and osp.exists(marker):
            shutil.move(marker, marker.rstrip('\\/') + '.tainted')
        raise RuntimeError(f"[{e}] {s.get('name')}: init failed: donor {d} was used during the copy ({why}): remove the copied data, then start again once {d} is clean")
    if why:
        raise RuntimeError(f"[{e}] {s.get('name')}: init refused: donor {d} is no clean baseline ({why}): retry once it is (envy.py up -Env {d} -Services <its db> keeps it up without a lease), or name another init.donor")
    if not copied:
        return [f'[{d}] {k}' for k in _lines(update_baseline(d, state.read_state(d), checked=True))]
    return []
