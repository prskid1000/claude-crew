"""envy config: kit.local.json localEnv loading, env/lane resolution, env/repo/service lookups, placeholders,
env vars, logs, and events. Module constants are in UPPER_SNAKE and computed on first use; siblings import
module objects (e.g. `from envy.lib import state`) to allow mutual calls at runtime.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L21-198 merge + lanes · L201-472 lookups"""
import copy, importlib, json, os, re, socket
import os.path as osp

from _kit import config as kc, log, paths, params
from envy.lib import kitlib

ADAPTER_MODULES = ('db_engines', 'db_presets', 'lane_standard', 'shared_builds', 'tenant_models', 'tenant_schema')   # the old adapters' name order
ADAPTER_KINDS = ('db-engine', 'tenant-model', 'migration', 'envy-verb')
_LE = None
ENV_ALIAS = {}
ENV_KEYS_RAW = []
_STACKS = {}
_LAN_IP = None


# ---- merge + lanes: config merging and per-lane resolution
def merge_cfg(base, over):
    """Deep-merge config values: dicts merge recursively, named-item lists merge by name ([] clears), scalars overwrite."""
    if base is None:
        return over
    if over is None:
        return base
    if isinstance(base, dict) and isinstance(over, dict):
        o = dict(base)
        for k, v in over.items():
            o[k] = merge_cfg(o.get(k), v)
        return o
    named = lambda l: isinstance(l, list) and l and all(isinstance(x, dict) and x.get('name') for x in l)
    if named(base) and named(over):
        by = {}
        for x in base + over:
            by[str(x['name'])] = merge_cfg(by.get(str(x['name'])), x)
        return list(by.values())
    return over


def resolve_env_cfg(n, seen=()):
    """Resolve config for env n by merging localEnv.defaults -> extends chain -> env n's keys."""
    if n in seen:
        raise RuntimeError(f"localEnv.envs.{n}.extends loops ({' -> '.join(list(seen) + [n])})")
    own = (_LE.get('envs') or {}).get(n)
    if not own:
        raise RuntimeError(f"localEnv.envs.{seen[-1] if seen else ''}.extends names '{n}', which is no env")
    base = resolve_env_cfg(str(own['extends']), tuple(seen) + (n,)) if own.get('extends') else _LE.get('defaults')
    mine = {k: v for k, v in own.items() if k != 'extends'}
    return merge_cfg(copy.deepcopy(base), copy.deepcopy(mine))


def update_cfg_text(o, fix):
    """Recursively rewrite every string inside nested dict/list o using fix(str)."""
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, str):
                o[k] = fix(v)
            else:
                update_cfg_text(v, fix)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, str):
                o[i] = fix(v)
            else:
                update_cfg_text(v, fix)


def _int(v, d=0):
    try:
        return int(float(str(v)))
    except (TypeError, ValueError):
        return d


def get_lane_cfg(base, g, k, over):
    """Build config for lane k of env g: shift ports by (k-1)*portStep, merge overrides, and expand lane/port placeholders."""
    c = copy.deepcopy(base)
    off = (k - 1) * _int(((base.get('lanes') or {}).get('portStep')) or 100)
    for s in [s for s in (c.get('services') or []) if s and not (s.get('external') and not s.get('start'))]:
        for pk in ('port', 'debugPort'):
            if s.get(pk):
                s[pk] = _int(s[pk]) + off
    own = {x.get('name') for x in ((over or {}).get('services') or []) if x and isinstance(x.get('init'), dict) and (x['init'].get('cmd') or x['init'].get('donor'))}   # own copy source, not a timeout-only override
    for s in [s for s in (c.get('services') or []) if s and isinstance(s.get('init'), dict) and k > 1 and s.get('name') not in own]:
        s['init']['inherited'] = True   # lane 1's init (its copy source), no lane override: get_svc_config_error
    if over:
        c = merge_cfg(c, copy.deepcopy({x: y for x, y in over.items() if x != 'extends'}))
    mp, ports = {}, {}
    for s in [s for s in (c.get('services') or []) if s and s.get('name')]:
        b = next((x for x in (base.get('services') or []) if x and x.get('name') == s['name']), None) or {}
        if s.get('port'):
            ports[str(s['name'])] = str(s['port'])
        for pk in ('port', 'debugPort'):
            if b.get(pk) and s.get(pk) and str(b[pk]) != str(s[pk]):
                mp[str(b[pk])] = str(s[pk])
    lane, bird = (str(k) if k > 1 else ''), kitlib.bird_name(k).lower()

    def fix(t):
        t = re.sub(r'\{port:([\w.-]+)\}', lambda m: ports.get(m.group(1), m.group(0)), t.replace('{lane}', lane).replace('{bird}', bird))
        if mp:
            t = re.sub(r'(?<=:)\d{2,5}(?!\d)', lambda m: mp.get(m.group(0), m.group(0)), t)
        return t
    update_cfg_text(c, fix)
    db = c.get('db') if isinstance(c.get('db'), dict) else None
    if db and db.get('port') and str(db['port']) in mp:
        db['port'] = int(mp[str(db['port'])])
    c['group'], c['lane'] = g, k
    return c


def le():
    """Return cached localEnv config with envs resolved per lane (None when localEnv is unset)."""
    global _LE, ENV_KEYS_RAW
    if _LE is not None:
        return _LE or None
    _LE = copy.deepcopy(kc.value('localEnv', None)) or {}
    if not _LE.get('envs'):
        return _LE or None
    res = {n: resolve_env_cfg(n) for n in _LE['envs']}
    bird_ids = str(kc.setting('localEnv.laneIds', '')) == 'bird'
    ENV_ALIAS.clear()
    ENV_KEYS_RAW = list(res)
    lm, lanes = {}, {}
    for r in kitlib.lane_map():
        lm[f"{r['env']}|{r['k']}"] = r['id']
        lanes[r['id']] = True
    for n in res:
        for k in range(1, max(1, _int((res[n].get('lanes') or {}).get('max'))) + 1):
            if k > 1:
                lanes[f'{n}{k}'] = True
            lanes[f'{n}-{kitlib.bird_name(k).lower()}'] = True
    envs = {}
    for n in [x for x in res if x not in lanes]:
        for k in range(1, max(1, _int((res[n].get('lanes') or {}).get('max'))) + 1):
            old = f'{n}{k}' if k > 1 else n
            bd = f'{n}-{kitlib.bird_name(k).lower()}'
            ln = lm.get(f'{n}|{k}', old) if lm else (bd if bird_ids else old)
            for a in (old, bd):
                if a != ln and (bird_ids or lm):
                    ENV_ALIAS[a] = ln
            ov = next((x for x in (_LE['envs'].get(y) for y in (ln, bd, old) if y != n) if x), None)   # lane 1's old id is the env itself
            envs[ln] = get_lane_cfg(res[n], n, k, ov)
    _LE['envs'] = envs
    for e in envs.values():   # a static service runs from a staged copy of its built files, like an artifact
        for s in [s for s in (e.get('services') or []) if s and s.get('static') and not s.get('artifact')]:
            s['artifact'] = str(s['static'])
    return _LE


def opt(k, default):
    """Opt: localEnv.<k>, else default."""
    v = kc.setting(f'localEnv.{k}', None)
    return default if v is None else v


_CONST = {
    'LEASE_MIN': lambda: _int(params.param('localEnv.leaseMinutes')),
    'MAX_LEASE_MIN': lambda: _int(params.param('localEnv.maxLeaseMinutes')),
    'TRAIN_STALL_MIN': lambda: float(params.param('localEnv.trainStallMinutes') or 0),
    'LEASE_IDLE_MIN': lambda: float(opt('leaseIdleMinutes', params.param('idle.graceMinutes', 10))),
    'CPU_MAX': lambda: _int(params.param('localEnv.cpuMaxPct')),
    'CPU_WAIT_MIN': lambda: float(params.param('localEnv.cpuWaitMinutes') or 0),
    'ROOM_WAIT_MIN': lambda: _int(params.param('localEnv.roomWaitMinutes')),
    'IDLE_ON': lambda: str(opt('idle.enabled', True)) != 'False',
    'IDLE_MIN_M': lambda: params.num('localEnv.idle.minMinutes'),
    'IDLE_MAX_M': lambda: params.num('localEnv.idle.maxMinutes'),
    'LOOP_EXIT_M': lambda: params.num('localEnv.loopExitMinutes'),
    'LOG_MAX_MB': lambda: params.num('localEnv.logMaxMB'),
    'KEEP_RELEASES': lambda: _int(params.param('localEnv.keepReleases')),
    'READY_PATTERN': lambda: str(opt('readyPattern', r'(?i)\bStarted \S+ in [\d.]+ seconds|Application startup complete|Server running at|Compiled successfully|ready in [\d.]+ ?m?s|Now listening on|Listening on')),
    'MIG_PATTERN': lambda: str(opt('migrationPattern', r'(?i)^(?!.*\.(md|txt|rst|adoc)$)(.*/)?(db/)?(changelog|migrations?|migrate|liquibase|flyway|alembic)(/|\.)')),
    'OOM_PATTERN': lambda: 'JavaScript heap out of memory|Reached heap limit',
    'FAIL_PATTERN': lambda: str(opt('failPattern', 'APPLICATION FAILED TO START|Application run failed|EADDRINUSE|Address already in use|Port \\d+ is already in use|Failed to bind to|Unhandled exception. System\\.|Traceback \\(most recent call last\\)|panic: |Error: Cannot find module|'
                                     + 'JavaScript heap out of memory|Reached heap limit' + '|java\\.lang\\.OutOfMemoryError')),
}


def __getattr__(name):
    if name in _CONST:
        v = _CONST[name]()
        globals()[name] = v
        return v
    raise AttributeError(name)


def load_adapters():
    """Adapters in name order: import each envy.lib adapter module once (they register their kinds)."""
    from _kit import adapters
    for m in ADAPTER_MODULES:
        try:
            importlib.import_module(f'envy.lib.{m}')
        except ModuleNotFoundError as e:
            if e.name != f'envy.lib.{m}':
                raise
    for k in ADAPTER_KINDS:
        adapters.ADAPTERS.setdefault(k, {})


# ---- lookups: lookups
def now():
    return paths.kit_stamp()


def env_names():
    L = le()
    return list((L or {}).get('envs') or {})


def resolve_env_alias(n):
    """Resolve deprecated lane id alias n via ENV_ALIAS with a warning, else return n."""
    L = le() or {}
    if n and n in ENV_ALIAS and not (L.get('envs') or {}).get(n):
        kitlib.warn(f"old lane id '{n}': use {ENV_ALIAS[n]} (accepted for now)")
        return ENV_ALIAS[n]
    return n


def get_env_cfg(e):
    """Return resolved config dict for env e (accepting ENV_ALIAS fallback), or raise on unknown env."""
    envs = (le() or {}).get('envs') or {}
    c = envs.get(e) or envs.get(resolve_env_alias(e))
    if not c:
        raise RuntimeError(f"unknown env '{e}' (configured: {', '.join(env_names())})")
    return c


def lane_names(e):
    g = get_env_cfg(e).get('group')
    return [n for n in env_names() if (le()['envs'][n]).get('group') == g]


def get_repo_cfg(name):
    """Look up repo entry in kit.local.json repos[] by name or alias (stripping @ref suffix)."""
    name = str(name).split('@', 1)[0]
    r = next((r for r in (kc.value('repos', []) or []) if r.get('name') == name or name in (r.get('aliases') or [])), None)
    if not r:
        raise RuntimeError(f"repo '{name}' is not in kit.local.json repos[] (name or alias)")
    return r


def env_services(e):
    return [s for s in (get_env_cfg(e).get('services') or []) if s]


def svc(e, n):
    s = next((s for s in env_services(e) if s.get('name') == n), None)
    if not s:
        raise RuntimeError(f"env {e} has no service '{n}' ({', '.join(str(x.get('name')) for x in env_services(e))})")
    return s


def managed(s):
    return not (s.get('external') and not s.get('start'))


def _items(e):
    t = get_env_cfg(e).get('tasks')
    return env_services(e) + (list(t.values()) if isinstance(t, dict) else [])


def env_repos(e):
    """EnvRepos: env-repo key -> {name, cfg, target, wt, live[, branch, wtName]} (ordered)."""
    mp = {}
    for s in [s for s in _items(e) if s.get('repo')]:
        rk = repo_of(e, s)
        if rk in mp:
            continue
        r = get_repo_cfg(s['repo'])
        t = str(s.get('target') or r.get('target') or '')
        mp[rk] = {'name': rk, 'cfg': r, 'target': t, 'wt': kitlib.lane_worktree(e, r.get('checkout', '')), 'live': False}
        if rk != r['name']:   # a second target of the repo: its own lane worktree and branch
            ts = re.sub(r'[^\w.-]+', '-', t).lower()
            leaf = osp.basename(str(r.get('checkout', '')).rstrip('\\/'))
            mp[rk]['wt'] = osp.join(kc.conf().worktree_roots[0], f'lane-{kitlib.lane_slug(e)}-{ts}-{leaf}')
            mp[rk]['branch'] = f'{kitlib.lane_branch(e)}-{ts}'
            mp[rk]['wtName'] = f'lane-{kitlib.lane_slug(e)}-{ts}'
    for s in [s for s in env_services(e) if s.get('repo') and not s.get('artifact')]:
        mp[repo_of(e, s)]['live'] = True
    return mp


def repo_of(e, s):
    """RepoOf: the repo name, or <repo>@<target> for a second target in the env."""
    if not s or not s.get('repo'):
        return None
    r = get_repo_cfg(s['repo'])
    t = str(s.get('target') or r.get('target') or '')
    first = next((x for x in _items(e) if x.get('repo') and get_repo_cfg(x['repo'])['name'] == r['name']), {})
    t0 = str(first.get('target') or r.get('target') or '')
    return r['name'] if t == t0 else f"{r['name']}@{t}"


def svc_dir(e, s):
    if not s.get('repo'):
        return s.get('dir') or kc.conf().workspace
    wt = env_repos(e)[repo_of(e, s)]['wt']
    return osp.join(wt, s['dir']) if s.get('dir') else wt


def closure(e, names):
    out, todo = [], list(names)
    while todo:
        n = todo.pop(0)
        if n in out:
            continue
        out.append(n)
        s = next((x for x in env_services(e) if x.get('name') == n), None) or {}
        todo += [d for d in (s.get('dependsOn') or []) if d]
    return out


def dependents(e, names):
    return [s['name'] for s in env_services(e) if [x for x in closure(e, [s.get('name')]) if x != s.get('name') and x in names]]


def lan_ip():
    """LanIp: the first non-link-local IPv4 (_kit/os_.py ipv4), else 127.0.0.1."""
    global _LAN_IP
    if not _LAN_IP:
        ips = []
        try:
            ips = [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
        except OSError:
            pass
        _LAN_IP = next((ip for ip in ips if not re.match(r'^(169\.254|127\.)', ip)), '127.0.0.1')
    return _LAN_IP


def expand_placeholders(t, e, s, d, artifact):
    """Expand-Placeholders: {aot} {javaArgs} {cache} {port} {debugPort} {dir} {wt} {env} {lane} {kit} {workspace} {artifact} {lanIp}."""
    from envy.lib import code, shared_builds
    if not t:
        return t
    s = s or {}
    wt = env_repos(e)[repo_of(e, s)]['wt'] if s.get('repo') else ''
    if '{aot}' in t:   # the AOT cache once a training run wrote it (services[].aotUse, default: the JDK 24+ option)
        af = code.aot_file(artifact)
        t = t.replace('{aot}', str(s.get('aotUse') or '-XX:AOTCache="{aotFile}"').replace('{aotFile}', af) if af and osp.exists(af) else '')
    if artifact and '{javaArgs}' in t:
        ja = shared_builds.java_args_file(artifact)
        if not osp.exists(ja):
            raise RuntimeError(f"[{e}] {s.get('name')}: no java.args next to {artifact} (staged before services[].classpathFile was set): deploy again")
        t = t.replace('{javaArgs}', ja)
    if '{cache}' in t:
        t = t.replace('{cache}', osp.join(paths.kit_path('cache', create=True), f"localenv/{e}-{s.get('name')}"))
    k = get_env_cfg(e).get('lane') if '{lane}' in t else 0   # cleanup passes e='' (no env): only {lane} needs one
    cf = kc.conf()
    return (t.replace('{port}', str(s.get('port') or '')).replace('{debugPort}', str(s.get('debugPort') or '')).replace('{dir}', d or '')
            .replace('{wt}', wt).replace('{env}', e).replace('{lane}', str(k) if '{lane}' in t and _int(k) > 1 else '')
            .replace('{kit}', cf.kit).replace('{workspace}', cf.workspace).replace('{artifact}', str(artifact or ''))
            .replace('{lanIp}', lan_ip() if '{lanIp}' in t else ''))


def stack_of(d):
    """StackOf: crafty.py stack -Dir <d> -Json (cached per dir)."""
    from _kit import proc
    if d not in _STACKS:
        _STACKS[d] = None
        if osp.isabs(d) and osp.exists(d):
            r = proc.kit_cmd('crafty', 'stack', '-Dir', d, '-Json', timeout=120)   # param-ok: hang bound
            try:
                _STACKS[d] = json.loads(r.out)
            except ValueError:
                pass
    return _STACKS[d]


def start_cmd(e, s, artifact):
    """Build expanded shell command to start service s in env e (using start, static server, or stack commands.run)."""
    from envy.lib import shared_builds
    d = svc_dir(e, s)
    if s.get('start'):
        c = str(s['start'])
    elif s.get('static'):
        c = f'node "{shared_builds.static_server()}" "{{artifact}}" {{port}}'
    else:
        c = ((stack_of(d) or {}).get('commands') or {}).get('run')
    if s.get('static') and not s.get('start') and s.get('routes'):   # services[].routes: a file the static server reads
        rf = osp.join(paths.kit_path('localenv', create=True), f"run/{e}/{s['name']}/routes.json")
        os.makedirs(osp.dirname(rf), exist_ok=True)
        with open(rf, 'w', encoding='utf-8') as fh:
            json.dump(list(s['routes']), fh, indent=2)
        c += f' :: "{rf}"'
    if not c:
        raise RuntimeError(f"service {e}/{s.get('name')}: no start command (set services[].start, or commands.run in a .claude-stack.json in {d})")
    return expand_placeholders(c, e, s, d, artifact)


def env_vars(e, item):
    """Collect env vars from <group>.env, <lane>.env (or envFile), env config, and item env, expanding placeholders."""
    item = item or {}
    v = {}
    c = get_env_cfg(e)
    fs = [str(c['envFile'])] if c.get('envFile') else [osp.join(paths.kit_path('localenv-env'), f'{x}.env') for x in dict.fromkeys([str(c.get('group')), e])]
    for f in [f for f in fs if osp.exists(f)]:
        with open(f, encoding='utf-8-sig') as fh:
            for ln in fh.read().splitlines():
                if re.match(r'^\s*(#|$)', ln):
                    continue
                m = re.match(r'^\s*(export\s+)?([A-Za-z_][\w.]*)\s*=\s*(.*?)\s*$', ln)
                if m:
                    v[m.group(2)] = re.sub(r"^'(.*)'$", r'\1', re.sub(r'^"(.*)"$', r'\1', m.group(3)))
    for src in [x for x in (c.get('env'), item.get('env')) if x]:
        for k, x in src.items():
            v[k] = '' if x is None else (str(x).lower() if isinstance(x, bool) else str(x))
    d = svc_dir(e, item) if item.get('repo') or item.get('dir') else kc.conf().workspace
    for k in list(v):
        v[k] = expand_placeholders(v[k], e, item, d, '')
    return v


def set_env_var(k, v):
    """Set process env var k to str(v), or unset it when v is None or ''."""
    if v is None or str(v) == '':
        os.environ.pop(k, None)
    else:
        os.environ[k] = str(v)


def clear_empty_env():
    for k in [k for k, v in os.environ.items() if v == '']:
        set_env_var(k, '')


class with_env:
    """With-Env: vars set for the block, the old values back after."""
    def __init__(self, vs):
        self.vs, self.old = vs, {}

    def __enter__(self):
        for k, v in self.vs.items():
            self.old[k] = os.environ.get(k)
            set_env_var(k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            set_env_var(k, v)


def log_file(e, n):
    return osp.join(paths.kit_path('localenv-logs', create=True), f'{e}-{n}.log')


def save_fail_log(lg, release):
    """Save-FailLog: a failed start's log kept (last 3 per service) -> '<Cause: line. >Log: <kept>'."""
    import glob, shutil
    tag = paths.slug(release if release else f'fail-{int(__import__("time").time())}')
    keep = re.sub(r'\.log$', f'.fail-{tag}.log', lg)
    t = []
    try:
        with open(lg, encoding='utf-8', errors='replace') as fh:
            t = fh.read().splitlines()[-2000:]
        shutil.copyfile(lg, keep)
    except OSError:
        pass
    stem = osp.splitext(osp.basename(lg))[0]
    for f in sorted(glob.glob(osp.join(osp.dirname(lg), f'{glob.escape(stem)}.fail-*.log')), key=osp.getmtime, reverse=True)[3:]:
        try:
            os.remove(f)
        except OSError:
            pass
    c = next((x for x in reversed(t) if re.match(r'^\s*Caused by:', x)), None) or next((x for x in t if re.search(r'\bERROR\b|Exception', x)), None)
    return (f'Cause: {c.strip()}. ' if c else '') + f'Log: {keep}'


def event(e, kind, data=None):
    """Event: kitlog stream env, kind + data + env."""
    data = dict(data or {})
    data['env'] = e
    log.write_log('env', kind, data)
