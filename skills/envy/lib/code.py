"""envy code (envy.py L478-763): env worktrees + layers, migration sets and tools, slices, builds, shared builds staging, releases, AOT.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L11 base · L28 helpers · L142 code · L178 migrations · L183 migration tool · L512 shared builds"""
import datetime, glob, importlib, json, os, re, shutil, subprocess, time
import os.path as osp

from _kit import adapters, config as kc, host, log, paths, proc
from envy.lib import config, kitlib, state


# ---- base: shared helpers of this module
class _Lazy:
    """A sibling module imported on first use (siblings not written yet must not break this import)."""
    def __init__(self, n):
        self._n = n

    def __getattr__(self, a):
        return getattr(importlib.import_module('envy.lib.' + self._n), a)


db, procs, shared_builds, db_presets, lane_standard, tenant_models = (_Lazy(n) for n in ('db', 'procs', 'shared_builds', 'db_presets', 'lane_standard', 'tenant_models'))

KILLED = ''   # $script:Killed: why the kit stopped the last gated build ('' = not stopped); the daemon reads it
_MIG_FILE_RE = r'(^|/)((deploy|revert)/[^/]+|\d+[_.-][^/]*)\.sql$|(^|/)versions/\w+\.py$'
_MIG_LOADED = set()


# ---- helpers: helpers
def _arr(x):
    """@(x): None -> [], a list / tuple -> list, else [x]."""
    if x is None:
        return []
    return list(x) if isinstance(x, (list, tuple)) else [x]


def _git(d, *args, timeout=600):
    return proc.git(d, *args, timeout=timeout)


def _lines(t):
    return [x for x in re.split(r'\r?\n', t or '') if x != '']


def _sb(name):
    """lib/shared_builds.py $script:BuildKeys / SharedStage / CheckBuild (shared_builds.BUILD_KEYS ...), made on first use."""
    m = importlib.import_module('envy.lib.shared_builds')
    d = getattr(m, name, None)
    if d is None:
        d = {}
        setattr(m, name, d)
    return d


def _shell_tail(n):
    return ' | '.join(_arr(getattr(db, 'SHELL_OUT', None))[-n:])


def _gate(d, cmd, on_line=None):
    """& $KitCmd.dev gate -Dir d -Cmd cmd *>&1 (crafty.py): each output line to on_line -> exit code."""
    p = subprocess.Popen([proc.python_exe(), '-X', 'utf8', osp.join(paths.SKILLS, 'crafty', 'crafty.py'), 'gate', '-Dir', d, '-Cmd', cmd], creationflags=proc.fg_flags(),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace')
    for ln in p.stdout:
        if on_line:
            on_line(ln.rstrip('\r\n'))
    return p.wait()


def _add_tool_flags(cmd, flags):
    """Add-ToolFlags (crafty/lib/container_tests.py): flags after every mvn / mvnw / mvnd / gradle(w) that starts a command step."""
    rx = (r'((?:^|&&|\|\||;|\||\()\s*(?:call\s+)?(?:cmd(?:\.exe)?\s+/[cs]\s+)?(?:"[^"]*[\\/]|"|[^\s"&|;()]*[\\/])?)'
          r'(mvnw|mvnd|mvn|gradlew|gradle)(\.cmd|\.bat)?"?(?=[\s)]|$)')
    return re.sub(rx, lambda m: f'{m.group(0)} {flags}', cmd)


def _param_elapsed(key, t0, failed=False, context=''):
    """Add-KitParamElapsed (_kit.params): a timing observation (params obs) unless it failed short of the timeout; never raises."""
    try:
        u = {'ms': 1000, 's': 1, 'min': 1 / 60, 'h': 1 / 3600}.get(str((kitlib.param_spec(key) or {}).get('unit')))
        if not u:
            return
        v = (time.monotonic() - t0) * u
        to = v >= 0.9 * float(kitlib.param(key, None, context) or 0)
        sp = kitlib.param_spec(key) or {}
        if (failed and not to) or sp.get('how') == 'config' or str(kc.setting('params.learning', 'on')) == 'off':
            return
        log.write_log('params', 'obs', {'at': paths.kit_stamp(), 'key': key, 'ctx': context, 'v': round(v, 3), 'r': 'timeout' if to else 'ok',
                                        'd': float(sp.get('default') or 0), 'w': 1, 'host': os.environ.get('COMPUTERNAME', '')})
    except Exception:
        pass


def _set_commit_env():
    """Set-KitCommitEnv (crafty/lib/process_gates.py): commit.env vars + the precommitStrict variable -> the earlier values."""
    vs = {str(k): str(v) for k, v in (kc.setting('commit.env', None) or {}).items()}
    ps = kc.setting('commit.precommitStrict', None)
    ps = ps if isinstance(ps, dict) else {}
    if ps.get('on') is not False:
        miss = [n for n in (ps.get('needs') or []) if n and n.get('tool')
                and proc.run_exe(n['tool'], [str(a).replace('{kit}', kc.conf().kit) for a in (n.get('args') or ['--version'])], 60).code]
        if not miss:
            vs[str(ps.get('env') or 'PRECOMMIT_STRICT')] = '1'
    prev = {}
    for k, v in vs.items():
        prev[k] = os.environ.get(k)
        os.environ[k] = v
    return prev


def _restore_commit_env(prev):
    for k, v in prev.items():
        config.set_env_var(k, v)


def _merged_mrs(d, branch, target):
    """Get-MergedMrs: merged MRs of branch into target through the git host adapter (_kit.host)."""
    url = _git(d, 'remote', 'get-url', 'origin', timeout=30).out.strip()
    m = re.match(r'^(?:https?://(?:[^@/]+@)?(?P<host>[^/]+)/|[^@]+@(?P<host2>[^:]+):)(?P<path>.+?)(?:\.git)?/?$', url)
    if not m:
        return []
    hn = m.group('host') or m.group('host2')
    pth = re.sub(r'^v3/', '', m.group('path').replace('/_git/', '/'))
    typ = host.host_kind(hn)
    if typ == 'gitlab':
        os.environ['GITLAB_HOST'] = hn
    q = {'repo': pth, 'type': typ, 'source_branch': branch, 'state': 'merged', 'per_page': 20}
    if target:
        q['target_branch'] = target
    return [x for x in _arr(host.invoke('mr.list', q)) if x and (not target or x.get('target_branch') == target)]


def _rebased_copy(d, sha, mr_sha):
    """Test-KitRebasedCopy (crafty/lib/wt_pool.py): each own non-merge commit has a same-subject commit on the MR's side."""
    norm = lambda s: re.sub(r'(\s+[^\w\s(\[][^\s]*)+$', '', s).strip()
    r = _git(d, 'log', '--no-merges', '--format=%s', f'{mr_sha}..{sha}', timeout=60)
    mine = [norm(x) for x in _lines(r.out)]
    if r.code or not mine:
        return False
    theirs = [norm(x) for x in _lines(_git(d, 'log', '--no-merges', '--format=%s', f'{sha}..{mr_sha}', timeout=60).out)]
    return not [x for x in mine if x not in theirs]


# ---- code: worktrees, layers, builds
def g(d, *args):
    """G: git -C d args; a failure raises with its output."""
    r = _git(d, *args)
    o = ' '.join(_lines(r.out) + _lines(r.err))
    if r.code:
        raise RuntimeError(f"git {' '.join(map(str, args))} in {d} : {o}")
    return r.out


def no_hooks_dir():
    """NoHooksDir: local-only merges, never pushed."""
    d = osp.join(paths.kit_path('localenv', create=True), '.no-hooks')
    os.makedirs(d, exist_ok=True)
    return d


def resolve_ref(d, b):
    for ref in (f'refs/heads/{b}', f'refs/remotes/origin/{b}'):
        r = _git(d, 'rev-parse', '-q', '--verify', f'{ref}^{{commit}}', timeout=60)
        if r.code == 0 and r.out.strip():
            return r.out.strip()
    _git(d, 'fetch', '-q', 'origin', b)
    r = _git(d, 'rev-parse', '-q', '--verify', f'refs/remotes/origin/{b}^{{commit}}', timeout=60)
    if r.code == 0 and r.out.strip():
        return r.out.strip()
    return None


def has_migrations(checkout, target, sha):
    r = _git(checkout, 'diff', '--name-only', f'origin/{target}...{sha}')
    if r.code:
        return True
    return any(re.search(_MIG_FILE_RE, f, re.I) or re.search(config.MIG_PATTERN, f, re.I) for f in _lines(r.out))


# ---- migrations: a layer or a target change with migrations changes the shared DB; its release mark keeps what its DDL destroys
def mig_root(e):
    return osp.join(paths.kit_path('localenv', create=True), f'slices/{e}')


# ---- migration tool: kind migration; crafty.lib.<tool>
def _load_mig(tool):
    if tool and tool != 'none' and tool not in _MIG_LOADED:
        _MIG_LOADED.add(tool)
        try:
            importlib.import_module('crafty.lib.' + tool)
        except ImportError:
            pass   # no such tool module: its verbs are missing ("no tool")


def get_mig_tool(e):
    dbc = config.get_env_cfg(e).get('db') or {}
    t = (dbc.get('migrations') or {}).get('tool') or kc.setting('migrations.tool', None)
    if not t and dbc.get('rollback'):
        rb = str(dbc['rollback']).lower()
        _load_mig(rb)
        if adapters.ADAPTERS.get('migration', {}).get(rb):
            t = dbc['rollback']
    return str(t).lower() if t else 'none'


def test_mig_verb(tool, verb):
    _load_mig(tool)
    ad = adapters.ADAPTERS.get('migration', {}).get(tool)
    return bool(ad and callable(ad.get(verb)))


def invoke_mig_verb(tool, verb, a):
    if not test_mig_verb(tool, verb):
        raise RuntimeError(f'migration {tool}: verb {verb} not implemented')
    return adapters.invoke('migration', tool, verb, a)


def get_registry_scope(e):
    """The tenant registry's scope (tenants.registry.schema or tenants.schema): tagged first, rolled back last."""
    t = config.get_env_cfg(e).get('tenants') or {}
    if t.get('registry'):
        t = t['registry']
    return str(t['schema']) if isinstance(t, dict) and t.get('schema') else None


def resolve_mig_sets(e):
    """db.migrations.sets (paths relative to the repo's service folder), else the tool's discover verb."""
    tool = get_mig_tool(e)
    cfg = (config.get_env_cfg(e).get('db') or {}).get('migrations') or {}
    reg = get_registry_scope(e)
    dirs = []
    for s in [s for s in config.env_services(e) if s.get('repo')]:
        try:
            x = {'repo': config.repo_of(e, s), 'dir': config.svc_dir(e, s)}
        except Exception:
            continue
        if x['dir']:
            dirs.append(x)
    sets = [s for s in _arr(cfg.get('sets')) if s]
    hist = None   # scopes holding the tool's history table: a registry row without schema or history is none
    if sets and tool != 'none' and test_mig_verb(tool, 'historyScopes'):
        try:
            hist = _arr(invoke_mig_verb(tool, 'historyScopes', {'e': e}))
        except Exception:
            hist = None
    if not sets:
        if tool == 'none' or not test_mig_verb(tool, 'discover'):
            return []
        return _arr(invoke_mig_verb(tool, 'discover', {'e': e, 'dirs': dirs, 'registry': reg}))
    out = []
    for s in sets:
        rel = str(s.get('changelog') or s.get('dir') or '')
        cand = [x for x in dirs if not s.get('repo') or x['repo'] == s['repo']]
        b = next((x for x in cand if rel and osp.exists(osp.join(x['dir'], rel))), None) or (cand[0] if cand else None)   # not checked out yet: the first
        full = lambda x: osp.abspath(osp.join(b['dir'], str(x))) if x and b else None
        sc = [str(x) for x in _arr(s.get('schemas')) if x]
        if s.get('schemasQuery'):
            sc += [r[0] for r in _arr(db_presets.invoke_db_sql(e, str(s['schemasQuery'])))]
        sc = list(dict.fromkeys(x for x in sc if x and (hist is None or x in hist)))
        out.append({'name': str(s.get('name') or ''), 'tool': str(s['tool']).lower() if s.get('tool') else tool, 'repo': b['repo'] if b else None,
                    'base': b['dir'] if b else None, 'changelog': full(s.get('changelog')), 'dir': full(s.get('dir')), 'searchPath': full(s.get('searchPath')),
                    'schemas': sc, 'registry': bool(s.get('registry') or (reg and reg in sc)), 'ambiguous': [], 'masters': []})
    return out


def get_ordered_mig_sets(e, rollback=False):
    """Sets in run order: the registry's set and scope first (tag), last with rollback; several masters without sets refuse."""
    sets = resolve_mig_sets(e)
    amb = [s for s in sets if _arr(s.get('ambiguous'))]
    if amb:
        raise RuntimeError(f"several migration masters ({', '.join(str(a) for s in amb for a in _arr(s['ambiguous']))}) and no db.migrations.sets: "
                           'refused (one set per master: name, changelog, schemas | schemasQuery)')
    reg = get_registry_scope(e)
    o = [s for s in sets if s.get('registry')] + [s for s in sets if not s.get('registry')]
    for s in o:
        x = [c for c in _arr(s.get('schemas')) if c == reg] + [c for c in _arr(s.get('schemas')) if c != reg]
        if rollback:
            x.reverse()
        s['schemas'] = x
    if rollback:
        o.reverse()
    return o


def test_mig_tool_rollback(e):
    """db.rollback names the tool (or "tool"): its tag before a release's migrations, its rollback on restore -UseToolRollback."""
    rb = str((config.get_env_cfg(e).get('db') or {}).get('rollback') or '').lower()
    t = get_mig_tool(e)
    return bool(rb and t != 'none' and rb in ('tool', t) and test_mig_verb(t, 'tag'))


def invoke_mig_tag_rollback(e, verb, tag):
    try:
        sets = get_ordered_mig_sets(e, rollback=(verb == 'rollback'))
    except Exception as ex:
        return str(ex)
    if not sets:
        return f'no migration set (db.migrations.tool {get_mig_tool(e)})'
    done = []
    for s in sets:
        try:
            err = invoke_mig_verb(s['tool'], verb, {'e': e, 'set': s, 'tag': tag})
        except Exception as ex:
            err = str(ex)
        if err:
            return f"{err}{'; PARTLY: already done on set(s) ' + ', '.join(done) if done else ''}"
        done.append(s['name'])
    return None


def get_mig_touched(e, rn, base, head):
    """Tables / columns the migrations between base and head of repo rn change: db.migrateSql, else each set's pendingSql, else
    every table the changed migration files name."""
    r = config.env_repos(e)[rn]
    dbc = config.get_env_cfg(e).get('db') or {}
    files, via = [], []
    s = next((x for x in config.env_services(e) if x.get('repo') and config.repo_of(e, x) == rn), None)
    d = config.svc_dir(e, s) if s else r['wt']
    sets = [x for x in resolve_mig_sets(e) if not x.get('repo') or x['repo'] == rn] if not dbc.get('migrateSql') and get_mig_tool(e) != 'none' else []
    if [x for x in sets if _arr(x.get('ambiguous'))]:
        raise RuntimeError(f"several migration masters ({', '.join(str(a) for x in sets for a in _arr(x.get('ambiguous')))}) in {rn} and no "
                           'db.migrations.sets: the touched tables are unknown')
    if dbc.get('migrateSql'):
        f = osp.join(mig_root(e), f'pending-{rn}.sql')
        os.makedirs(osp.dirname(f), exist_ok=True)
        c = db.invoke_shell(f"{config.expand_placeholders(str(dbc['migrateSql']), e, s if s else {'port': ''}, d, '')} > \"{f}\"",
                            config.log_file(e, 'migrations'), config.env_vars(e, {}), 600)
        if not c and osp.exists(f):
            files, via = [f], ['db.migrateSql']
    else:
        for ms in [x for x in sets if _arr(x.get('schemas')) and test_mig_verb(x['tool'], 'pendingSql')]:   # the set's first scope (the others run the same changelog)
            f = osp.join(mig_root(e), f"pending-{rn}-{paths.slug(ms['name'])}.sql")
            os.makedirs(osp.dirname(f), exist_ok=True)
            try:
                err = invoke_mig_verb(ms['tool'], 'pendingSql', {'e': e, 'set': ms, 'out': f})
            except Exception as ex:
                err = str(ex)
            if not err and osp.exists(f) and osp.getsize(f):
                files.append(f)
                via.append(f"{ms['tool']} update-sql{' (' + ms['name'] + ')' if ms['name'] != 'default' else ''}")
    if not files:
        set_dirs = []
        for x in [x for x in sets if x.get('dir') and r['wt']]:
            try:
                rel = osp.relpath(x['dir'], r['wt']).replace('\\', '/').rstrip('/') + '/'
            except ValueError:
                continue
            if not rel.startswith('../'):
                set_dirs.append(rel)
        dr = _git(r['wt'], 'diff', '--name-only', f'{base}...{head}')
        for f0 in _lines(dr.out):
            if re.search(config.MIG_PATTERN, f0, re.I) or re.search(_MIG_FILE_RE, f0, re.I) or any(f0.startswith(x) for x in set_dirs):
                p = osp.join(r['wt'], f0)
                if osp.exists(p):
                    files.append(p)
        via = [f'{len(files)} migration file(s)']
    if not files:
        return {'items': [], 'unknown': True, 'via': 'nothing found'}
    j = db_presets.invoke_db_fb(e, 'touched', ['--files', ','.join(files)])
    items = _arr((j or {}).get('items'))
    return {'items': items, 'unknown': not items, 'via': ', '.join(via)}


def reset_edited_checksums(e, env_repos, cur, new_layers):
    """The tool's resetEdited verb: a rebuilt layer edited an applied migration unit -> notes."""
    tool = get_mig_tool(e)
    if test_mig_verb(tool, 'resetEdited'):
        return _arr(invoke_mig_verb(tool, 'resetEdited', {'e': e, 'envRepos': env_repos, 'cur': cur, 'newLayers': new_layers}))
    return []


def invoke_restore_after(e, mark, migrations=False):
    """restore.after: derived state outside the DB, after a restore and before a release with migrations (unless onMigrations false) -> lines."""
    out = []
    c = config.get_env_cfg(e)
    if [x for x in _arr((c.get('tenants') or {}).get('links')) if x]:   # a tenant reset since the mark leaves admin rows pointing at no row
        try:
            out += [str(x) for x in _arr(tenant_models.invoke_tenant_model(e, 'orphans', {'noMark': True}))]
        except Exception as ex:
            out.append(f"tenant orphans: FAILED {str(ex).split(chr(10))[0]}")
    for h in [h for h in _arr((c.get('restore') or {}).get('after')) if h and h.get('cmd') and not (migrations and h.get('onMigrations') is False)]:
        code_ = db.invoke_shell(config.expand_placeholders(str(h['cmd']).replace('{mark}', mark), e, {'port': ''}, kc.conf().workspace, ''),
                                config.log_file(e, 'restore'), config.env_vars(e, {}), 1800)
        so = _arr(getattr(db, 'SHELL_OUT', None))
        if code_:
            out.append(f"restore.after {h.get('name')}: FAILED ({db.get_shell_why(code_)}): {_shell_tail(2)}")
        else:
            out.append(f"restore.after {h.get('name')}: ok{': ' + _shell_tail(2) if so else ''}")
    return out


def save_slices(e, mark, by_repo):
    """Before a release's migrations run: the slices of every touched table in every env schema -> the mark's slices."""
    items = [i for v in by_repo.values() for i in _arr(v.get('items')) if i]
    unknown = [k for k in by_repo if by_repo[k].get('unknown')]
    d = osp.join(mig_root(e), mark)
    shutil.rmtree(d, ignore_errors=True)
    schemas = _arr(db.env_schemas(e))
    spec = [{'schema': s, 'table': i['table'], 'kind': i.get('kind'), 'columns': _arr(i.get('columns'))} for s in schemas for i in items]
    res = {'dir': d, 'bytes': 0, 'unknown': unknown, 'tables': list(dict.fromkeys(i['table'] for i in items)), 'objects': True}
    os.makedirs(d, exist_ok=True)
    sf = osp.join(d, 'spec.json')
    with open(sf, 'w', encoding='utf-8') as fh:
        json.dump(spec, fh, indent=2, ensure_ascii=False)
    j = db_presets.invoke_db_fb(e, 'slice', ['--spec', sf, '--out', d, '--objects', ','.join(schemas)], fail=True)   # + view / routine / trigger / event definitions
    res['bytes'] = int(j.get('bytes') or 0)
    res['noPk'] = _arr(j.get('noPk'))

    def ch(x):
        for m in _arr(x.get('marks')):
            if m and m.get('name') == mark:
                m['slices'] = res
    state.update_state(e, ch)
    return res


def remove_mark_slices(e, names):
    for n in names or []:
        if n:
            shutil.rmtree(osp.join(mig_root(e), n), ignore_errors=True)


def get_merged_why(d, branch, sha, target, tref, no_host=False):
    """Layer in the target: ancestry, else a merged host MR at / past it or rebased; no_host: ancestry."""
    if _git(d, 'merge-base', '--is-ancestor', sha, tref).code == 0:
        return f'merged into {target}'
    if no_host or tref != f'origin/{target}':
        return None

    def hit(m):
        ms = m.get('sha')
        if not ms:
            return False
        if ms == sha:
            return True
        if _git(d, 'cat-file', '-e', f'{ms}^{{commit}}', timeout=60).code:
            _git(d, 'fetch', '-q', 'origin', ms)
        return _git(d, 'merge-base', '--is-ancestor', sha, ms).code == 0 or _rebased_copy(d, sha, ms)
    try:
        mr = next((m for m in _merged_mrs(d, branch, target) if hit(m)), None)
    except Exception:
        mr = None
    return f"merged into {target} (MR {mr.get('iid')})" if mr else None


def sync_repo(e, r, layers, no_fetch=False, base=None, keep_running=False):
    """Sync-Repo: base = a target commit (restore), else origin/<target>; keep_running: no train restart (lane resync)."""
    lane_standard.ensure_worktree(e, r)
    lane_standard.sync_dep_links(e, r)
    d = r['wt']
    if not lane_standard.test_lane_worktree(d):
        raise RuntimeError(f'[{e}] {d} is not its own git worktree: not reset (envy.py doctor -Env {e} -Fix)')
    if not keep_running:
        lane_standard.stop_tree_holders(e, r)
    dirty = _lines(_git(d, 'status', '--porcelain', '--untracked-files=no').out)
    if dirty:
        print(f'[{e}] {d} had {len(dirty)} uncommitted edits: discarded (the env worktree is never edited by hand)')
        g(d, 'reset', '-q', '--hard', 'HEAD')
    lane_standard.set_lane_sparse(e, r)   # services[].sharedFiles: out of the checkout before the target reset writes them
    if not no_fetch:
        g(d, 'fetch', '-q', 'origin', r['target'])
    tref = base if base else f"origin/{r['target']}"
    g(d, 'reset', '-q', '--hard', tref)
    base_sha = _git(d, 'rev-parse', 'HEAD', timeout=60).out.strip()
    kept, dropped, pf, nh = [], [], [], no_hooks_dir()
    for l in layers or []:
        sha = l['sha'] if l.get('sha') and _git(d, 'cat-file', '-e', f"{l['sha']}^{{commit}}", timeout=60).code == 0 else resolve_ref(d, l.get('branch'))
        if not sha:
            dropped.append({'layer': l, 'why': 'branch and commit gone'})
            continue
        mw = get_merged_why(d, l.get('branch'), sha, r['target'], tref, no_host=no_fetch)
        if mw:
            dropped.append({'layer': l, 'why': mw})
            continue
        mr = _git(d, '-c', f'core.hooksPath={nh}', '-c', 'user.name=localenv', '-c', 'user.email=localenv@localhost', 'merge', '-q', '--no-ff', '--no-edit',
                  '-m', f"localenv layer {l.get('branch')} ({l.get('agent')})", sha)
        if mr.code:
            files = _lines(_git(d, 'diff', '--name-only', '--diff-filter=U', timeout=60).out)
            if lane_standard.resolve_lane_keep_both(e, r, d, files, nh):
                print(f"[{e}] {l.get('branch')}: append-only conflict in {', '.join(files)}: both sides kept")
                l['sha'] = sha
                kept.append(l)
                continue
            _git(d, 'merge', '--abort', timeout=60)
            _git(d, 'reset', '-q', '--hard', 'HEAD', timeout=120)
            out = ' '.join(_lines(mr.out) + _lines(mr.err))
            dropped.append({'layer': l, 'why': f"conflicts with {r['target']} + earlier layers: {', '.join(files[:8])}{out if not files else ''}", 'files': files})
            continue
        l['sha'] = sha
        kept.append(l)
    lane_standard.sync_lane_shared(e, r)   # before prepare: it may read them
    # services[].prepare: a local-only edit of the env worktree after every sync: committed on localenv/<env>, never pushed
    for s in [s for s in config.env_services(e) if s.get('prepare') and s.get('repo') and config.repo_of(e, s) == r['name']]:
        sd = config.svc_dir(e, s)
        cd = f'cd /d "{sd}"' if os.name == 'nt' else f'cd "{sd}"'
        t0 = time.monotonic()
        c = db.invoke_shell(f"{cd} && {config.expand_placeholders(str(s['prepare']), e, s, sd, '')}", config.log_file(e, f"{s['name']}-build"),
                            config.env_vars(e, s), int(float(kitlib.param('localEnv.prepareTimeoutSec') or 0)))
        _param_elapsed('localEnv.prepareTimeoutSec', t0, failed=bool(c))
        if c:
            pf.append(str(s['name']))
            kitlib.warn(f"[{e}] {s['name']} prepare failed ({db.get_shell_why(c)}): {_shell_tail(2)}")
            continue
        if _lines(_git(d, 'status', '--porcelain', '--untracked-files=no').out):
            cev = _set_commit_env()
            try:
                g(d, '-c', f'core.hooksPath={nh}', '-c', 'user.name=localenv', '-c', 'user.email=localenv@localhost', 'commit', '-q', '-a', '-m',
                  f"localenv prepare {s['name']} (local only)")
            finally:
                _restore_commit_env(cev)
    return {'kept': kept, 'dropped': dropped, 'targetSha': base_sha, 'prepareFailed': pf}   # prepareFailed: lanes -Sync stores no sync key, so it runs again


# ---- shared builds: a recorded copy of the same code + build config is staged, no build (reuseBuilds: own lane; shareBuild: any)
def build_repo(e, rn):
    """Build-Repo: every built service of repo rn -> None, or the failure text ('killed: ...' when the kit stopped it)."""
    global KILLED
    KILLED = ''
    bkeys, sstage, cbuild = _sb('BUILD_KEYS'), _sb('SHARED_STAGE'), _sb('CHECK_BUILD')
    for s in [s for s in config.env_services(e) if s.get('build') and config.repo_of(e, s) == rn]:
        n = s['name']
        sstage.pop(n, None)
        bkeys[n] = key = shared_builds.build_key(e, s)
        cbuild.pop(n, None)
        cb = shared_builds.find_check_build(e, s)
        if cb:
            print(f"[{e}] {n}: a check built the same code ({cb['path']}): staged, no build")
            cbuild[n] = cb
            config.event(e, 'build-check', {'service': n, 'repo': rn, 'from': cb['path']})
            continue
        hit = shared_builds.find_shared_build(e, s, key) if key else None
        if hit:
            print(f"[{e}] {n}: lane {hit.get('lane')} built the same code: its copy is staged, no build")
            sstage[n] = hit
            config.event(e, 'build-shared', {'service': n, 'repo': rn, 'from': hit.get('lane'), 'key': key})
            continue
        d = config.svc_dir(e, s)
        cmd = config.expand_placeholders(str(s['build']), e, s, d, '')
        if re.search(r'\{reactor\}', cmd):
            cmd = cmd.replace('{reactor}', shared_builds.write_reactor(e, s))
        else:
            lr = shared_builds.get_layer_reactor_flags(e, s, cmd)
            if lr:
                cmd = _add_tool_flags(cmd, lr)
        t0, m0 = datetime.datetime.now(), time.monotonic()
        ji = shared_builds.get_java_inc_plan(e, s, d, cmd)   # services[].javaIncremental (lib/shared_builds.py)
        if ji:
            cmd = ji['cmd']
            print(f"[{e}] {n}: java {ji.get('mode')} ({ji.get('why')})")
        lg = config.log_file(e, f'{n}-build')
        run, bc = cmd, 0

        def on_line(ln):
            global KILLED
            if re.search(r'^\[gate\] (starting|waiting.*Biggest|stopped by the kit|PAUSE)', ln, re.I):
                m = re.search(r'kit: (.+?) \(exit|\] (PAUSE.+)', ln, re.I)
                if m:
                    KILLED = (m.group(1) or '') + (m.group(2) or '')
                print(f'  {ln}')
            elif ln.startswith('gate FAILED'):   # the gate crashed before the build ran: its line is the failure tail
                print(f'  {ln}')
                with open(lg, 'a', encoding='utf-8') as fh:
                    fh.write(ln + '\n')
        while run:   # javaIncremental: a failed incremental run -> a full one; a verify run -> a full one to compare
            print(f'[{e}] building {n}: {run}')
            try:
                os.remove(lg)
            except OSError:
                pass
            with config.with_env(shared_builds.lane_env(e, s)):
                bc = _gate(d, f'{run} > "{lg}" 2>&1', on_line)
            run = shared_builds.step_java_inc(e, s, ji, bc, lg) if ji and not KILLED else None
        ev = {'service': n, 'repo': rn, 'ok': not bc, 'code': bc, 'sec': int(time.monotonic() - m0),
              'sha': _git(config.env_repos(e)[rn]['wt'], 'rev-parse', '--short', 'HEAD', timeout=60).out.strip()}
        if re.search(r'\b(mvn|mvnw|mvnd)\b', cmd, re.I):   # churn per lane (javaIncremental trial)
            w = shared_builds.get_build_writes(d, t0)
            if w:
                ev['files'], ev['mb'] = w.get('files'), w.get('mb')
        if ji:
            ev['java'], ev['javaWhy'], ev['touched'] = ji.get('mode'), ji.get('why'), ji.get('touched')
            if ji.get('diff') is not None:
                ev['verifyDiff'] = ji['diff']
        config.event(e, 'build', ev)   # durations feed the learned parameters
        if bc and KILLED:
            return f'killed: {n}: {KILLED}'
        if bc:
            try:
                with open(lg, encoding='utf-8', errors='replace') as fh:
                    lines = [x for x in fh.read().splitlines() if not re.search(r'^\[gate\]|^WARNING:', x, re.I)]
            except OSError:
                lines = []
            errs = [x for x in lines if re.search(r'(?i)\berror\b|failed|exception|cannot find|not found', x)][:10]
            return f"{n} (exit {bc}): {chr(10).join(errs if errs else lines[-12:])}"
    return None


def stage_artifacts(e, rn, tag):
    """A release = a runnable copy per service (the worktree builds on while it serves) -> {service: artifact path}."""
    out, cp_used = {}, []
    bkeys, sstage, cbuild = _sb('BUILD_KEYS'), _sb('SHARED_STAGE'), _sb('CHECK_BUILD')
    for s in [s for s in config.env_services(e) if (s.get('artifact') or s.get('static')) and config.repo_of(e, s) == rn]:
        n = s['name']
        d = config.svc_dir(e, s)
        t0 = time.monotonic()
        to = osp.join(paths.kit_path('localenv', create=True), f'run/{e}/{n}/{tag}')
        parent = osp.dirname(to)
        live = [shared_builds.release_dir_of(parent, str(v.get('artifact') or '')) for v in state.read_state(e)['services'].values() if isinstance(v, dict)]
        live.append((sstage.get(n) or {}).get('dir'))
        live = {osp.normcase(str(x)) for x in live if x}
        i = 2
        while osp.normcase(to) in live:   # a running copy or the one staged from is never replaced
            to = osp.join(paths.kit_path('localenv'), f'run/{e}/{n}/{tag}-{i}')
            i += 1
        shutil.rmtree(to, ignore_errors=True)
        os.makedirs(to, exist_ok=True)
        bk, sh = bkeys.pop(n, None), sstage.pop(n, None)   # one build, one stage
        shared, sh_lane = bool(sh), None
        for _ in range(3):   # pruned meanwhile: the next
            if not sh:
                break
            try:
                if not osp.exists(sh['path']):
                    raise RuntimeError('gone')
                add_release_files(sh['dir'], to, release=True)
                rel = osp.relpath(sh['path'], sh['dir'])
                out[n] = to if rel == '.' else osp.join(to, rel)
                sh_lane = sh.get('lane')
                break
            except Exception:
                _clear_dir(to)
                sh = shared_builds.find_shared_build(e, s, bk)
        if out.get(n):
            pass
        elif shared:
            raise RuntimeError(f'[{e}] {n}: the recorded copies of this build are gone since the build step (pruned): deploy again (it builds then)')
        elif s.get('static'):
            src = osp.join(d, s['static'])
            if not osp.isdir(src):
                raise RuntimeError(f'[{e}] {n}: no built files in {src} after the build (static)')
            add_release_files(src, to)
            out[n] = to
        else:
            excl = str(s['artifactExclude']) if s.get('artifactExclude') else 'original|sources|javadoc|plain'
            cbf = cbuild.pop(n, None)   # a check's artifact is copied: its worktree keeps it
            if cbf and not (osp.exists(cbf['path']) and osp.getmtime(cbf['path']) == cbf.get('t')):
                raise RuntimeError(f"[{e}] {n}: the check build {cbf['path']} is gone or rebuilt since the build step: deploy again (it builds then)")
            if cbf:
                f = cbf['path']
            else:
                fs = [x for x in glob.glob(osp.join(d, s['artifact'])) if osp.isfile(x) and not re.search(excl, osp.basename(x), re.I)]
                f = max(fs, key=osp.getmtime) if fs else None
            if not f:
                raise RuntimeError(f"[{e}] {n}: no artifact matches {s['artifact']} in {d} after the build")
            out[n] = None
            if s.get('unpack'):   # a failed unpack: the plain artifact goes live, the event says why
                try:
                    out[n] = expand_artifact(e, s, f, to)
                except Exception as ex:
                    why = str(ex).split('\n')[0]
                    print(f'[{e}] {n}: {why} - staged the plain artifact instead')
                    config.event(e, 'unpack-fallback', {'service': n, 'tag': tag, 'why': why})
                    _clear_dir(to)
            if not out[n]:
                if not cbf and config.opt('stageLinks', True) and not [x for x in config.env_services(e) if x.get('name') != n
                                                                         and str(x.get('artifact') or '') == s['artifact'] and config.svc_dir(e, x) == d]:
                    shutil.move(f, osp.join(to, osp.basename(f)))
                else:
                    shared_builds.copy_staged_file(f, to)
                out[n] = osp.join(to, osp.basename(f))
        if s.get('classpathFile') and not s.get('static'):   # consumed: never a stale one staged
            cp_src = None if shared else osp.join(d, s['classpathFile'])
            shared_builds.write_java_args(e, s, cp_src, to, out[n])
            if cp_src:
                cp_used.append(cp_src)
        bo = out[n]
        if bk:
            def ch(x):
                if not isinstance(x.get('builds'), dict):
                    x['builds'] = {}
                x['builds'][n] = ([b for b in _arr(x['builds'].get(n)) if b and b.get('key') != bk] + [{'key': bk, 'dir': to, 'path': bo, 'at': config.now()}])[-3:]
            state.update_state(e, ch)
        config.event(e, 'stage', {'service': n, 'tag': tag, 'sec': round(time.monotonic() - t0, 1), 'unpacked': bool(s.get('unpack')), 'shared': sh_lane})
        shared_builds.remove_old_releases(e, s, osp.dirname(to))
    for f in dict.fromkeys(cp_used):   # after every service sharing it staged
        try:
            os.remove(f)
        except OSError:
            pass
    return out


def _clear_dir(d):
    """Get-ChildItem d -Force | Remove-Item -Recurse -Force."""
    for x in glob.glob(osp.join(glob.escape(d), '*')) + glob.glob(osp.join(glob.escape(d), '.*')):
        try:
            shutil.rmtree(x) if osp.isdir(x) and not osp.islink(x) else os.remove(x)
        except OSError:
            pass


def add_release_files(frm, to, release=False, move=False):
    """localEnv.stageLinks: a release links, never copies (_kit/os_.py linkfiles); off: copies, no AOT cache."""
    if config.opt('stageLinks', True):
        from _kit import os_
        os_.link_files(frm, to, release=release, move=move)
        return
    os.makedirs(to, exist_ok=True)
    for x in os.listdir(frm):
        if x == 'app.aot':
            continue
        src, dst = osp.join(frm, x), osp.join(to, x)
        if osp.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)


def expand_artifact(e, s, file, to):
    """services[].unpack: unpacks {artifact} into {out}: a runnable file of its type + libraries -> its path."""
    tmp = osp.join(osp.dirname(to), '_unpack')
    shutil.rmtree(tmp, ignore_errors=True)
    t0 = time.monotonic()
    c = db.invoke_shell(config.expand_placeholders(str(s['unpack']), e, s, config.svc_dir(e, s), file).replace('{out}', tmp),
                        config.log_file(e, f"{s['name']}-build"), config.env_vars(e, s), int(float(kitlib.param('localEnv.buildTimeoutSec') or 0)))
    _param_elapsed('localEnv.buildTimeoutSec', t0, failed=bool(c))
    if c:
        raise RuntimeError(f"[{e}] {s['name']}: unpack failed ({db.get_shell_why(c)}): {_shell_tail(3)}")
    add_release_files(tmp, to, move=True)
    shutil.rmtree(tmp, ignore_errors=True)
    ext = osp.splitext(file)[1]
    run = next((osp.join(to, x) for x in sorted(os.listdir(to)) if osp.isfile(osp.join(to, x)) and osp.splitext(x)[1].lower() == ext.lower()), None)
    if not run:
        raise RuntimeError(f"[{e}] {s['name']}: unpack left no {ext} file in {to}")
    return osp.abspath(run)


def aot_file(artifact):
    """The AOT cache of an artifact (services[].aotTrain): {aot} in the start command uses it once a training run wrote it."""
    if artifact:
        return osp.join(artifact if osp.isdir(artifact) else osp.dirname(artifact), 'app.aot')
    return None


def start_aot_train(e, s, artifact):
    """After a start that is up: one background training run per artifact (gated: RAM), never two at a time."""
    if not s.get('aotTrain') or not artifact or osp.exists(aot_file(artifact)):
        return
    x = state.read_state(e)['services'].get(s['name']) or {}
    if state.owned(x.get('aot')):
        return
    p = procs.start_pwsh(['_daemon', '-Env', e, '-Aot', s['name'], '-Artifact', artifact], osp.join(paths.SKILLS, 'envy'),
                         f"_daemon -Env {e} -Aot {s['name']}", config.log_file(e, f"aot-{s['name']}"))

    def ch(z):
        if z['services'].get(s['name']):
            z['services'][s['name']]['aot'] = state.mine(p)
    state.update_state(e, ch)


def invoke_aot_train(e, s, artifact):
    f = aot_file(artifact)
    tmp = f'{f}.tmp'
    try:
        os.remove(tmp)
    except OSError:
        pass
    cmd = config.expand_placeholders(str(s['aotTrain']), e, s, config.svc_dir(e, s), artifact).replace('{aotFile}', tmp)
    t0 = time.monotonic()
    lg = config.log_file(e, f"aot-{s['name']}")
    with open(lg, 'a', encoding='utf-8') as fh:
        fh.write(f'== {config.now()} training: {cmd}\n')
    with config.with_env(shared_builds.lane_env(e, s)):
        rc = _gate(osp.dirname(f), f'{cmd} >> "{lg}" 2>&1')
    ok = not rc and osp.exists(tmp) and osp.getsize(tmp) > 0
    if ok:
        os.replace(tmp, f)
    else:
        try:
            os.remove(tmp)
        except OSError:
            pass
    config.event(e, 'aot-train', {'service': s['name'], 'ok': bool(ok), 'sec': int(time.monotonic() - t0), 'artifact': artifact})
