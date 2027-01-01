"""pokey targets: QA lanes, targets.local.json, local-env lane targets, user recipes and templates, and login pairs.
Usage: import from pokey.lib modules (no CLI). Exit codes: none (library).
Sections: L14-32 lanes · L35-140 targets file · L143-263 lane targets · L266-317 recipes ·
  L320-373 login pairs (parity.json login)"""
import copy, fnmatch, json, os, os.path as osp, re, secrets
from urllib.parse import urlsplit

from _kit import paths
from _kit.config import conf, setting
from _kit.jsonio import read_json, write_atomic
from pokey.lib.common import bird_name, mem, resolve_secret_ref, secret_op


# ---- lanes: qa.lanes { <lane>: { kind, parallel, followUp, devices } }; unset = one lane web (kind web)
def qa_lanes():
    """Return configured QA lanes {name: {name, kind}} in config order (defaults to single web lane)."""
    cfg, o = setting('qa.lanes', None), {}
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            o[k] = {'name': k, 'kind': str((v or {}).get('kind') or k) if isinstance(v, dict) else k}
    return o or {'web': {'name': 'web', 'kind': 'web'}}


def resolve_qa_lane(name):
    """Resolve-QaLane: a lane name or a configured lane's kind -> its lane; unknown -> ValueError naming the lanes."""
    ls = qa_lanes()
    if name in ls:
        return ls[name]
    hit = next((v for v in ls.values() if v['kind'] == name), None)
    if hit:
        return hit
    raise ValueError(f"unknown lane '{name}': configured lanes (kit.local.json qa.lanes) are {', '.join(ls)}")


# ---- targets file: this kit's targets.local.json, else the one next to kit.local.json
def targets_file():
    """Get-TargetsFile."""
    f = osp.join(paths.SKILLS, 'pokey', 'targets.local.json')
    if osp.isfile(f):
        return f
    alt = osp.join(osp.dirname(osp.dirname(osp.dirname(conf().config_file))), 'skills', 'pokey', 'targets.local.json')
    return alt if osp.isfile(alt) else f


def pokey_targets():
    """Get-PokeyTargets -> {file, data}; a missing file raises."""
    f = targets_file()
    if not osp.isfile(f):
        raise RuntimeError(f'Missing {f} - run bossy.py setup -WriteLocal, then fill it in')
    return {'file': f, 'data': read_json(f, {}) or {}}


def save_targets(f, data):
    """Write the logins file whole (callers hold locks.locked(f))."""
    write_atomic(f, json.dumps(data, indent=2, ensure_ascii=False))


def production_target(target, t):
    """Test-ProductionTarget: targets.<t>.production, else deploy.productionPattern on the name."""
    if isinstance(t, dict) and t.get('production') is not None:
        return bool(t['production'])
    rx = str(setting('deploy.productionPattern', '') or '')
    return bool(rx and re.search(rx, target, re.I))


TEST_WORDS = ('staging', 'stage', 'test', 'dev', 'demo', 'qa', 'uat', 'localhost')   # a host's name says: no production
HOSTING = ('amazonaws.com', 'on.aws', 'cloudfront.net', 'azurewebsites.net', 'web.app', 'firebaseapp.com', 'netlify.app', 'vercel.app', 'github.io', 'gitlab.io')   # shared by strangers: the host alone
LOOPBACK = ('localhost', '*.localhost', '127.0.0.1', '[::1]')


def host_of(url):
    """The host name of a URL as a browser spells it (lower case, no final dot, xn--), '' without one or when Python spells it otherwise."""
    h = (urlsplit(str(url or '')).hostname or '').lower().rstrip('.')
    try:
        a = h if h.isascii() else h.encode('idna').decode()
        return a if h.isascii() or a.encode().decode('idna') == h else ''
    except UnicodeError:
        return ''


def browser_net(t, targets):
    """What a browser check of target t may not reach: {block, allow} host globs, allow wins. A build carries the API address it was
    made for, so a production build on a lane would call production. Blocked: the whole domain of each production host (repos[].deploys[].health,
    a production target's web and api), but t's own hosts and those known or named as test hosts. A local target reaches this machine only
    while no production host is known, or a production one cannot be read (a deploy's health empty; 'none: <why>' = it has none);
    a remote one of its own domain only its own and test hosts then."""
    own = {h for h in (host_of(t.get('web')), host_of(t.get('api'))) if h}
    prod, test, unknown = set(), set(), False
    for n, x in (targets or {}).items():
        if isinstance(x, dict):
            (prod if production_target(n, x) else test).update(host_of(x.get(k)) for k in ('web', 'api'))
            unknown |= production_target(n, x) and any(x.get(k) and not host_of(x.get(k)) for k in ('web', 'api'))
    for r in setting('repos') or []:
        for d in r.get('deploys') or []:
            u = d.get('health')
            u = u.get('url') if isinstance(u, dict) else u
            live = production_target(str(d.get('target') or ''), d)
            (prod if live else test).add(host_of(u))
            unknown |= live and not host_of(u) and not re.match(r'none\b', str(u or ''))
    near = {h for h in own if not is_loopback(h) and (unknown or h in prod - test and any(production_target(w, None) for w in h.split('.')[0].split('-')))}   # the real production of its own domain may not be known
    prod -= test | own | {''}   # one address for both: a test env uses it today
    domains, block = set(), set()
    for h in prod | near:
        h = re.sub(r'\{\w+\}', '*', h)   # {tenant}: any
        d = '.'.join(h.split('.')[-3 if re.search(r'\.(com?|org|net|gov|ac)\.\w\w$', h) else -2:])   # the registered domain, however deep the host
        if re.fullmatch(r'[\d.]+', h) or any(h.endswith('.' + x) for x in HOSTING):
            block.add(h)
        else:
            domains.add(d)
    block |= domains | {f'*.{d}' for d in domains}
    seg = lambda hs: {w for h in hs for w in h.split('.')[0].split('-')}   # noqa: E731
    live = any(isinstance(x, dict) and production_target(n, x) and own & {host_of(x.get('web')), host_of(x.get('api'))} for n, x in (targets or {}).items())
    words = set(TEST_WORDS) | {w for w in seg(own) - seg(prod) if live and production_target(w, None)}   # a production-like target's own other hosts
    allow = {g for d in domains for w in words for g in (f'{w}.{d}', f'{w}-*.{d}', f'*-{w}.{d}', f'*-{w}-*.{d}', f'*.{w}.{d}')} | test - {''}
    allow = {g for g in allow if not any(fnmatch.fnmatchcase(h, g) for h in prod)}
    if own and all(is_loopback(h) for h in own):
        block = block | {'*'} if unknown or not block else block
        allow |= set(LOOPBACK)
    return {'block': sorted(block), 'allow': sorted(allow | own) if block else []}


def is_loopback(host):
    return host == '::1' or any(fnmatch.fnmatchcase(host, g) for g in LOOPBACK)


def net_refused(net, url):
    """browser_net's answer for one URL: True = never requested."""
    h = host_of(url).rstrip('.')
    hit = lambda globs: any(fnmatch.fnmatchcase(h, g) for g in globs)   # noqa: E731
    return bool(h and hit(net['block']) and not hit(net['allow']))


def seat_data(run):
    """data_created lines for the seat logins `pokey user create -Seat -Run <run>` made (targets.local.json created), [] when none or no file."""
    try:
        tg = pokey_targets()['data'].get('targets') or {}
    except RuntimeError:
        return []
    return [f"seat login {n} created on {tn}, tenant {c.get('tenant')}, role {c.get('role')}" for tn, t in tg.items() if isinstance(t, dict)
            for n, c in (t.get('created') or {}).items() if isinstance(c, dict) and c.get('seat') and c.get('run') == run]


# ---- lane targets: '<target>-<bird>' = that lane of a local env (envy envs -Json), cached by config + envy times
def envy_lanes():
    """Return [{env, group, lane, ports}] from `envy envs -Json`, cached by config/envy mtimes."""
    from pokey.lib.common import kit_cmd
    envy = osp.join(paths.KITLIB, 'envy', 'envy.py')
    if not osp.isfile(envy):
        return []
    cf = osp.join(paths.kit_path('cache', create=True), 'envy-envs.json')
    cfg = conf().config_file
    ck = f"{int(osp.getmtime(cfg) * 1e7) if osp.isfile(cfg) else ''}|{int(osp.getmtime(envy) * 1e7)}"
    c0 = read_json(cf)
    if isinstance(c0, dict) and c0.get('key') == ck:
        return list(c0.get('lanes') or [])
    code, out = kit_cmd('envy', 'envs', '-Json', timeout=60)   # param-ok: hang bound
    try:
        l0 = json.loads('\n'.join(out))
        l0 = l0 if isinstance(l0, list) else [l0]
    except ValueError:
        l0 = []
    if l0:
        write_atomic(cf, json.dumps({'key': ck, 'lanes': l0}, indent=2))
    return l0


def _port_hit(urls, ports):
    return [(k, v) for k, v in (ports or {}).items() if re.search(f':{v}(?!\\d)', urls)]


def target_local_env(name):
    """Get-TargetLocalEnv: the local env a target runs on ('' = a deployed env)."""
    return local_env_of(mem((read_json(targets_file(), {}) or {}).get('targets'), name))


def local_env_of(t, any_lane=False):
    """The local env target t (its dict) runs on: lane 1 (any_lane: any lane) of an env serves its web or api port; '' = a deployed env."""
    urls = f"{mem(t, 'web') or ''} {mem(t, 'api') or ''}"
    if not urls.strip():
        return ''
    one = next((x for x in envy_lanes() if (any_lane or x.get('lane') == 1) and _port_hit(urls, x.get('ports'))), None)
    return str((one or {}).get('env') or '')


def lane_base(targets, name):
    """Get-LaneBase: '<target>-<bird>' / '<target><k>' -> {base, k} when that base target exists, else None."""
    m = re.match(r'^(?P<b>.+)-(?P<bd>[a-z]+)$', name)
    bk = next((i for i in range(1, 41) if m and bird_name(i).lower() == m.group('bd').lower()), 0)
    if bk:
        tb, k = m.group('b'), bk
    else:
        m = re.match(r'^(?P<b>.+?)(?P<k>\d+)$', name)
        if not m:
            return None
        tb, k = m.group('b'), int(m.group('k'))
    return {'base': tb, 'k': k} if mem(targets, tb) else None


def env_target(targets, name):
    """Get-EnvTarget: an env, group or lane name -> the target whose URLs hit that group's lane-1 ports, else None."""
    lanes, n = envy_lanes(), name.lower()
    grp = list(dict.fromkeys(str(x.get('group')) for x in lanes if n in (str(x.get('env')), str(x.get('group')), f"{x.get('group')}-local")))
    m = re.match(r'^lane-0*(\d+)$', n)
    if not grp and m:
        grp = list(dict.fromkeys(str(x.get('group')) for x in lanes if x.get('lane') == int(m.group(1))))
    if len(grp) != 1:
        return None
    one = next((x for x in lanes if str(x.get('group')) == grp[0] and x.get('lane') == 1), None)
    if not one:
        return None
    for tn, tv in (targets or {}).items():
        if _port_hit(f"{mem(tv, 'web') or ''} {mem(tv, 'api') or ''}", one.get('ports')):
            return tn
    return None


def lane_target(targets, name):
    """Get-LaneTarget: the base target with its lane-1 URL ports moved to lane k's, else None."""
    if not osp.isfile(osp.join(paths.KITLIB, 'envy', 'envy.py')):
        return None
    lb = lane_base(targets, name)
    if not lb:
        return None
    base = mem(targets, lb['base'])
    if lb['k'] == 1:
        return base
    urls = f"{base.get('web') or ''} {base.get('api') or ''}"
    lanes = envy_lanes()
    for g in (x for x in lanes if x.get('lane') == 1):
        one = _port_hit(urls, g.get('ports'))
        lk = next((x for x in lanes if x.get('group') == g.get('group') and x.get('lane') == lb['k']), None)
        if not one or not lk:
            continue
        t = copy.deepcopy(base)
        for f in ('web', 'api'):
            if t.get(f):
                for pn, pv in one:
                    t[f] = re.sub(f':{pv}(?!\\d)', f":{mem(lk.get('ports'), pn)}", str(t[f]))
        return t
    return None


def resolve_target(targets, name):
    """Resolve-PokeyTarget: an entry with its own URLs as is; a lane name = the base target on that lane's ports with the base's
    logins plus a logins-only lane entry's own (they win on a clash)."""
    own = mem(targets, name)
    if own and (mem(own, 'api') or mem(own, 'web')):
        return own
    lt = lane_target(targets, name)
    if not lt:
        return own
    lt = copy.deepcopy(lt)
    if own:
        for k in ('defaultUser', 'defaultTenant'):
            if mem(own, k) is not None:
                lt[k] = mem(own, k)
    for k in ('users', 'created', 'userAuth'):
        mg = {}
        for src in (lt.get(k), mem(own, k) if own else None):
            if isinstance(src, dict):
                mg.update(src)
        lt[k] = mg
    return lt


# ---- recipes: kit.local.json qa.userRecipes, their steps and templates
USER_STEP_KEYS = ('find', 'create', 'deactivate', 'reset', 'kinds')


def user_recipe(target):
    """Get-UserRecipe: the recipe whose targets regex matches the target (+ name); none -> raises."""
    for k, v in (setting('qa.userRecipes', None) or {}).items():
        if isinstance(v, dict) and v.get('targets') and re.search(str(v['targets']), target, re.I):
            return {**copy.deepcopy(v), 'name': k}
    raise RuntimeError(f"no kit.local.json qa.userRecipes entry matches target '{target}' (each: targets regex, find, create, deactivate, reset, "
                       'roles, app; skills/crafty/references/configuration.md)')


def user_steps(rc, role, step):
    """Get-UserSteps: roles.<r>.<step> over the recipe's."""
    rr = (rc.get('roles') or {}).get(role) if role else None
    return rr[step] if isinstance(rr, dict) and step in rr else rc.get(step)


def expand(value, vars_):
    """Expand-UserTemplate: '{x}' alone -> x's value (lists, objects too); '{x}' in text -> its text; unknown names stay."""
    if isinstance(value, dict):
        return {k: expand(v, vars_) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(x, vars_) for x in value]
    if not isinstance(value, str):
        return value
    m = re.fullmatch(r'\{(\w+)\}', value)
    if m and m.group(1) in vars_:
        return vars_[m.group(1)]
    return re.sub(r'\{(\w+)\}', lambda x: _text(vars_[x.group(1)]) if x.group(1) in vars_ else x.group(0), value)


def _text(v):
    return '' if v is None else ('True' if v is True else 'False' if v is False else str(v))


def dotted(obj, path):
    """Get-DottedValue: a dotted path into dicts, None on a miss."""
    for k in str(path).split('.'):
        obj = obj.get(k) if isinstance(obj, dict) else None
    return obj


def new_test_password(length=20):
    """New-TestPassword: 20+ characters, each class once (upper, lower, digit, one of - _ .), a letter first."""
    sets = ['ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnopqrstuvwxyz', '23456789', '-_.']
    pool = ''.join(sets)
    chars = [secrets.choice(s) for s in sets] + [secrets.choice(pool) for _ in range(len(sets), length)]
    secrets.SystemRandom().shuffle(chars)
    first = next(i for i, c in enumerate(chars) if c.isalpha())
    return chars[first] + ''.join(chars[:first] + chars[first + 1:])


# ---- login pairs (parity.json login): api and app read a target user the same way; web: browser
def _exact(d, k):
    return d.get(k) if isinstance(d, dict) else None


def login_row(t, as_, find=_exact):
    """The web login's lookup -> (profile or {}, login, password ref, totp seed ref): users.<as_>, else users.<x> for a profile secret
    targets/<t>/<x>/password. find: exact keys (the web login), mem (login_pair: case ignored)."""
    pf = find(find(t, 'profiles'), as_) or {}
    pu = re.match(r'^targets/[^/]+/([^/]+)/password$', str(pf.get('secret') or ''))
    users = find(t, 'users') or {}
    user0, pass0, otp = (list(users.get(as_) or (pu and users.get(pu.group(1))) or []) + [None, None, None])[:3]
    return pf, pf.get('login') or user0, f"secret:{pf['secret']}" if pf.get('secret') and not pu else pass0, otp


def login_pair(t, as_, rows=None):
    """Resolve login pair {u: [login, password], pf: profile | None; rows adds otp: totp seed ref}, preferring profiles.<as_> over users.<as_>.
    rows (default: t runs on a local env, owner dec-totp-user) reads a profile's user row as the web login does; a deployed env keeps the profile's store secret."""
    pf = mem(mem(t, 'profiles'), as_)
    if pf and (local_env_of(t, any_lane=True) if rows is None else rows):
        _, user, pw, otp = login_row(t, as_, mem)
        pw = pw or (f"secret:{pf['secret']}" if pf.get('secret') else None)   # no row password: the store secret
        return {'u': [str(user or as_), resolve_secret_ref(pw) if pw else None], 'pf': pf, 'otp': otp}
    if pf:
        return {'u': [str(pf.get('login') or as_), secret_op('get', str(pf['secret'])) if pf.get('secret') else None], 'pf': pf}
    u = mem(mem(t, 'users'), as_)
    u = u if isinstance(u, list) else ([] if u is None else [u])
    return {'u': [resolve_secret_ref(x) for x in u], 'pf': None}


def login_tenant(t, as_, given=''):
    """A login's tenant: given, else userAuth.<as_> (a profile's auth), created.<as_>, the profile's fields, defaultTenant (api.call's chain)."""
    pf = mem(mem(t, 'profiles'), as_)
    ua = pf.get('auth') if isinstance(pf, dict) and pf.get('auth') else mem(mem(t, 'userAuth'), as_)
    for v in (given, mem(ua, 'tenant'), mem(mem(mem(t, 'created'), as_), 'tenant'), mem(mem(pf, 'fields'), 'tenant'), mem(t, 'defaultTenant')):
        if str(v or ''):
            return str(v)
    return ''


def api_user(t):
    """Resolve-ApiUser: target defaultUser, api.defaultUser, the target's only (non-seat) user; '' none; None several unchosen."""
    names = [n for n in (mem(t, 'users') or {}) if not (mem(mem(t, 'created'), n) or {}).get('seat')]
    for d in (str(mem(t, 'defaultUser') or ''), str(setting('api.defaultUser', '') or '')):
        if d:
            return d
    if len(names) == 1:
        return names[0]
    return '' if not names else None


def env_pins():
    """KIT_QA_TARGETS: the targets a QA run pins."""
    return [x for x in re.split(r'[,\s]+', os.environ.get('KIT_QA_TARGETS', '')) if x]
