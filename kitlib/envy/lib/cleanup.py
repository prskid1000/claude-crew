"""envy cleanup: remove unused worktrees, logs, runs, old releases, and dataRoots orphans (test_readonly_sql also lives here).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L15-205 base"""
import glob, json, os, re, shutil, time
import os.path as osp

from _kit import config as kc, paths, proc
from envy.lib import config, state, code, db, procs, daemon, verbs, shared_builds, db_engines, db_presets, lane_standard, \
    tenant_models, tenant_schema

MB = 1024 ** 2
_KNOWN = r'^(loop|train(-\w+)?|db|smoke|migrations|seed|restore|tenant)$'   # no <env>-events.jsonl: events = kitlog stream env


# ---- base: shared helpers of this module
def _full(p):
    return osp.abspath(str(p)).rstrip('\\/')


def _ci_has(d, k):
    return isinstance(d, dict) and any(str(x).lower() == str(k).lower() and d[x] for x in d)


def get_env_orphans():
    """Env worktrees, logs, run files and cleanup.dataRoots children no configured env uses -> [{ kind, path, why, dirty }]."""
    out = []
    envs = sorted(config.env_names(), key=len, reverse=True)
    cf = kc.conf()

    def add(kind, path, why, dirty):
        out.append({'kind': kind, 'path': path, 'why': why, 'dirty': bool(dirty)})
    wts = [_full(r['wt']).lower() for n in envs for r in config.env_repos(n).values()]
    for root in cf.worktree_roots or []:
        try:
            ds = sorted((x for x in os.scandir(root) if x.is_dir()), key=lambda x: x.name)
        except (OSError, TypeError):
            ds = []
        for w in [x for x in ds if re.match(r'^(localenv|lane)-', x.name, re.I)]:
            if w.path.rstrip('\\/').lower() in wts:
                continue
            r = proc.git(w.path, 'status', '--porcelain')   # an unreadable worktree counts as dirty
            add('worktree', w.path, 'no configured env runs it', [x for x in r.out.splitlines() if x] or r.code)

    def mine(base):
        if base == 'cleanup-quick':
            return True
        for n in envs:
            if base.startswith(f'{n}-'):
                rest = re.sub(r'-build$', '', re.sub(r'^(start|aot|task)-', '', base[len(n) + 1:], flags=re.I), flags=re.I)
                return bool(re.search(_KNOWN, rest, re.I) or rest.lower() in [str(s.get('name')).lower() for s in config.env_services(n)]
                            or (re.match(f'^{re.escape(n)}-task-', base, re.I) and _ci_has(config.get_env_cfg(n).get('tasks'), rest)))
        return False
    logs = paths.kit_path('localenv-logs', create=True)
    for f in sorted((x for x in os.scandir(logs) if x.is_file()), key=lambda x: x.name) if osp.isdir(logs) else []:
        b = re.sub(r'(\.(log|prev|wrapper))+$', '', f.name, flags=re.I)
        if not mine(b) and (time.time() - f.stat().st_mtime) / 86400 >= 1:
            add('log', f.path, 'no configured env or service writes it', False)
    run = osp.join(paths.kit_path('localenv', create=True), 'run')
    ents = sorted(os.scandir(run), key=lambda x: x.name) if osp.isdir(run) else []
    for f in [x for x in ents if x.is_file() and x.name.lower().endswith('.cmd')]:
        if not mine(osp.splitext(f.name)[0]):
            add('run', f.path, 'no configured env or service runs it', False)
    for d in [x for x in ents if x.is_dir()]:
        if d.name.lower() not in [n.lower() for n in envs]:
            add('run', d.path, 'no configured env', False)
            continue
        names = [str(s.get('name')).lower() for s in config.env_services(d.name)]
        for sd in sorted((x for x in os.scandir(d.path) if x.is_dir()), key=lambda x: x.name):
            if sd.name.lower() not in names:
                add('run', sd.path, f'env {d.name} has no service {sd.name}', False)
    none = {'port': ''}
    parts = []
    for n in envs:
        for s in config.env_services(n):
            for k in ('start', 'build', 'dataDir'):
                if s.get(k):
                    parts.append(config.expand_placeholders(str(s[k]), n, s, cf.workspace, ''))
            parts += [str(v) for v in (s.get('env') or {}).values()]
    parts.append(json.dumps(config.le(), indent=2, ensure_ascii=False, default=str).replace('\\\\', '\\'))   # + every config value (db, stop, ...)
    text = '\n'.join(parts).replace('\\', '/').lower()
    for root in [x for x in (((config.le() or {}).get('cleanup') or {}).get('dataRoots') or []) if x]:   # a folder, or { dir, match }
        rp = config.expand_placeholders(str(root if isinstance(root, str) else root.get('dir')), '', none, cf.workspace, '')
        mt = str(root['match']) if not isinstance(root, str) and root.get('match') else '.'
        try:
            cs = sorted((x for x in os.scandir(rp) if x.is_dir()), key=lambda x: x.name)
        except OSError:
            cs = []
        for c in [x for x in cs if re.search(mt, x.name, re.I)]:
            if c.path.replace('\\', '/').lower() not in text:
                add('data', c.path, f'no env service names it (cleanup.dataRoots {rp})', False)
    return out


def _size(p):
    if osp.isfile(p):
        return osp.getsize(p)
    t = 0
    for d, _, fs in os.walk(p):
        for f in fs:
            try:
                t += osp.getsize(osp.join(d, f))
            except OSError:
                pass
    return t


def _line(verb, b, p, why):
    return f'  {verb} {b / MB:>9,.1f} MB  {p} ({why})'


def _glob(pat):
    """Expand wildcard path including hidden entries (Python 3.11+ include_hidden)."""
    try:
        return glob.glob(pat, include_hidden=True)
    except TypeError:   # Python < 3.11
        return glob.glob(pat)


def env_cleanup(quick=False, dry_run=False):
    """Clean unused env assets and print one line per removed/kept entry plus the total summary."""
    verb = 'would remove' if dry_run else 'removed'
    cf = kc.conf()
    freed = [0]

    def gone(p, why):
        b = _size(p)
        if not dry_run:
            try:
                if osp.isdir(p) and not osp.islink(p):
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            except OSError as ex:
                print(f'  FAILED {p} : {ex}')
                return
        freed[0] += b
        print(_line(verb, b, p, why))
    for o in get_env_orphans():
        if o['kind'] == 'worktree':
            if o['dirty']:
                print(f"  KEPT {o['path']}: uncommitted files (never deleted; commit or remove by hand)")
                continue
            b = _size(o['path'])
            if not dry_run:
                rm = proc.kit_cmd('crafty', 'wt', 'remove', '-Dir', o['path'], timeout=600)   # param-ok: hang bound
                if rm.code:   # refused (a live agent's claim, a locked file): kept, never counted as freed
                    print(f"  KEPT {o['path']}: {' '.join((rm.err or rm.out or '').split())[:160]}")
                    continue
            freed[0] += b
            print(_line(verb, b, o['path'], f"worktree: {o['why']}"))
            continue
        gone(o['path'], o['why'])
    if quick:
        for n in config.env_names():
            for s in [s for s in config.env_services(n) if s.get('artifact')]:
                root = osp.join(paths.kit_path('localenv', create=True), f"run/{n}/{s['name']}")
                if not osp.exists(root):
                    continue
                for p in list(shared_builds.remove_old_releases(n, s, root, dry_run=True) or []):
                    gone(p, f'old release (keepReleases {config.KEEP_RELEASES})')
                if not dry_run:
                    shared_builds.remove_old_releases(n, s, root)   # the second call prunes the library store
        # never what a service runs from or writes: its release, folder and dataDir while up or starting
        in_use = []
        for n in config.env_names():
            st = state.read_state(n)
            for k, x in list((st.get('services') or {}).items()):
                x = x or {}
                if x.get('artifact'):
                    in_use.append(shared_builds.release_dir_of(osp.join(paths.kit_path('localenv'), f'run/{n}'), str(x['artifact'])))
                if x.get('status') in ('up', 'starting'):
                    sv = next((s for s in config.env_services(n) if s.get('name') == k), None)
                    if sv:
                        if sv.get('repo') or sv.get('dir'):
                            try:
                                in_use.append(config.svc_dir(n, sv))
                            except Exception:
                                pass
                        if sv.get('dataDir'):
                            in_use.append(config.expand_placeholders(str(sv['dataDir']), n, sv, cf.workspace, ''))
        in_use = [_full(x) for x in in_use if x]
        for q in [x for x in (((config.le() or {}).get('cleanup') or {}).get('quick') or []) if x]:
            for g in [x for x in (q.get('paths') or []) if x]:
                pat = config.expand_placeholders(str(g), '', {'port': ''}, cf.workspace, '')
                for i in [_full(x) for x in _glob(pat)]:
                    if q.get('olderThanDays') and (time.time() - osp.getmtime(i)) / 86400 < float(q['olderThanDays']):
                        continue
                    if [u for u in in_use if i.lower() == u.lower() or u.startswith(i + os.sep) or i.startswith(u + os.sep)]:
                        print(f'  KEPT {i}: a service runs from it')
                        continue
                    gone(i, f"quick: {q.get('name')}")
            if q.get('cmd'):
                if dry_run:
                    print(f"  would run ({q.get('name')}): {q['cmd']}")
                else:
                    rc = db.run_shell(config.expand_placeholders(str(q['cmd']), '', {'port': ''}, cf.workspace, ''), config.log_file('cleanup', 'quick'), None, 600)
                    print(f"  ran ({q.get('name')}): {f'FAILED ({db.get_shell_why(rc)})' if rc else 'ok'}")
    mb = round(freed[0] / MB, 1)
    print(f"localenv cleanup{' -Quick' if quick else ''}: {verb} {int(mb) if mb.is_integer() else mb} MB{' (dry run)' if dry_run else ''}")


def test_read_only_sql(q):
    return bool(re.search(r'^\s*(select|show|describe|desc|explain|with|pragma)\b|^\s*db\.\w+\.(find|findOne|count\w*|aggregate|distinct)\(', q, re.I)) \
        and not re.search(r'["`]|;\s*\S', q) \
        and not re.search(r'\b(insert|update|delete|drop|alter|create|truncate|replace|merge|grant|revoke|rename|call|exec|execute|set|load|copy|attach|into|out)\b|\.(insert|update|delete|drop|remove)\w*\(', q, re.I)
