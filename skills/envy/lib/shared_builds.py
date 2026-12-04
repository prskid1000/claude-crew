"""envy shared builds (envy/lib/shared_builds.py L5-498): shared builds, java incremental, lane pick, start room, thin artifacts, lane priority (+ the envy verb priority), static server, restore plan.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L20 small helpers · L137 private _kit stand-ins · L267 shared builds · L552 java incremental · L689 lane pick ·
  L782 start room · L900 thin artifacts · L1006 lane priority · L1131 static server · L1171 restore plan"""
import datetime, glob, hashlib, importlib, json, os, platform, re, shutil, sys, time
import os.path as osp
import xml.etree.ElementTree as ET

from _kit import adapters, jsonio, log, paths, proc
from _kit import config as kc
from envy.lib import config, state, code, db, procs, daemon, cleanup, verbs, db_engines, db_presets, lane_standard, tenant_models, tenant_schema  # noqa: F401
from envy.lib import kitlib

GB = 1 << 30
MB = 1 << 20
_MVN = re.compile(r'\b(mvn|mvnw|mvnd)\b', re.I)
JAVA_INC_FULL = False   # $script:JavaIncFull: the daemon sets it for a person's refresh


# ---- small helpers: former-shell semantics
def _s(v):
    """"$v": '' for null, True / False for bools."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'True' if v else 'False'
    return str(v)


def _list(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _num(x):
    """former-shell number text: 5 not 5.0."""
    if x is None:
        return ''
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _round(x):
    """[int]: banker's rounding like .NET."""
    return int(round(float(x)))


def _now():
    return datetime.datetime.now().astimezone()


def _dt(v):
    """[datetime]$v as an aware time (None when unparsable)."""
    if isinstance(v, datetime.datetime):
        return v if v.tzinfo else v.astimezone()
    try:
        t = datetime.datetime.fromisoformat(str(v).strip().replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.astimezone()


def _mtime(f):
    return datetime.datetime.fromtimestamp(osp.getmtime(f), datetime.timezone.utc)


def _uniq(xs, ci=False):
    seen, out = set(), []
    for x in xs:
        k = x.lower() if ci and isinstance(x, str) else x
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def _ci_in(x, seq):
    x = _s(x).lower()
    return any(_s(y).lower() == x for y in seq)


def _rel(base, p):
    """[IO.Path]::GetRelativePath with / (another drive: the path itself)."""
    try:
        return osp.relpath(p, base).replace('\\', '/')
    except ValueError:
        return str(p).replace('\\', '/')


def _same(a, b):
    return osp.normcase(osp.normpath(a)) == osp.normcase(osp.normpath(b))


def _git(wt, *args):
    """git -C <wt> ... 2>$null: output lines ([] on a failure)."""
    r = proc.git(wt, *args)
    return [l.rstrip('\r') for l in r.out.split('\n')] if r.code == 0 and r.out else []


def _git1(wt, *args):
    return (_git(wt, *args) or [''])[0].strip()


def _hash(text, alg='sha1'):
    """Get-KitHash: hex of the UTF-8 bytes (callers lower it)."""
    return hashlib.new(alg, text.encode('utf-8')).hexdigest().upper()


def _compress(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def _wt_of(e, s):
    return (config.env_repos(e).get(config.repo_of(e, s)) or {}).get('wt')


def _is_git(wt):
    return bool(wt) and osp.exists(osp.join(wt, '.git'))


def _builds_of(st, name):
    b = st.get('builds')
    return [x for x in _list(b.get(name) if isinstance(b, dict) else None) if x]


def _ct(fn):
    """crafty/lib/container_tests.py functions (area crafty: crafty.lib.container_tests)."""
    try:
        m = importlib.import_module('crafty.lib.container_tests')
    except ModuleNotFoundError as ex:
        raise RuntimeError(f'crafty.lib.container_tests.{fn} is not ported yet (crafty/lib/container_tests.py)') from ex
    return getattr(m, fn)


# ---- private _kit stand-ins: area core
def _copy_file(src, dst, peers=()):
    """Copy-KitFile: same -> 'same'; a hard link to a same-content peer -> 'linked'; else 'copied'."""
    ln, memo = osp.getsize(src), {}

    def sha(f):
        h = hashlib.sha1()
        with open(f, 'rb') as fh:
            for b in iter(lambda: fh.read(1 << 20), b''):
                h.update(b)
        return h.hexdigest()

    def eq(f):
        if 'h' not in memo:
            memo['h'] = sha(src)
        return sha(f) == memo['h']
    if osp.isfile(dst):
        if osp.getsize(dst) == ln and eq(dst):
            return 'same'
        os.remove(dst)
    for p in [p for p in peers if p and not _same(p, dst) and osp.isfile(p) and osp.getsize(p) == ln]:
        if not eq(p):
            continue
        try:
            os.link(p, dst)
            return 'linked'
        except OSError:
            pass
    shutil.copy2(src, dst)
    return 'copied'


def _sys_mem():
    """Get-SysMem -> {TotalGB, AvailGB, FreeGB, CacheGB, CommitGB} (FreeGB: free pages where known, else AvailGB)."""
    import psutil
    vm = psutil.virtual_memory()
    total, avail, free = vm.total / GB, vm.available / GB, getattr(vm, 'free', vm.available) / GB
    cache = commit = 0.0
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        class PI(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in ('CommitTotal', 'CommitLimit', 'CommitPeak', 'PhysicalTotal', 'PhysicalAvailable',
                                                                                 'SystemCache', 'KernelTotal', 'KernelPaged', 'KernelNonpaged', 'PageSize')] + \
                       [(n, wintypes.DWORD) for n in ('HandleCount', 'ProcessCount', 'ThreadCount')]
        pi = PI()
        pi.cb = ctypes.sizeof(PI)
        if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            cache, commit = pi.SystemCache * pi.PageSize / GB, pi.CommitTotal * pi.PageSize / GB
    elif osp.exists('/proc/meminfo'):
        with open('/proc/meminfo') as fh:
            m = {k: float(v.split()[0]) for k, _, v in (l.partition(':') for l in fh) if v.strip()}
        commit = m.get('Committed_AS', 0) / MB
    return {'TotalGB': round(total, 1), 'AvailGB': round(avail, 1), 'FreeGB': round(free, 1), 'CacheGB': round(cache, 1), 'CommitGB': round(commit, 1)}


def _gate_avail_gb(m):
    """Get-GateAvailGB: half the file cache counts; commit over gate.commitRatio x RAM is used."""
    return round(float(m['AvailGB']) + 0.5 * float(m['CacheGB']) - max(0.0, float(m['CommitGB']) - float(kitlib.param('gate.commitRatio') or 0) * float(m['TotalGB'])), 1)


def _gate_start_ok(left, keep_free, waited_min, total_gb):
    """Test-GateStart: after 20 min waiting, a start needs only a hard floor."""
    return left >= keep_free or (waited_min >= 20 and left >= max(3.0, total_gb * 0.05))


def _sys_procs():
    """Get-SysProcs -NoCommandLine -> [{Name, WorkingSet}]."""
    import psutil
    out = []
    for p in psutil.process_iter(['name', 'memory_info']):
        mi = p.info.get('memory_info')
        out.append({'Name': p.info.get('name') or '', 'WorkingSet': float(mi.rss) if mi else 0.0})
    return out


def _read_params(strict=False):
    """Read-KitParams: the param state (strict: a broken file raises)."""
    f = paths.kit_path('param-state')
    if strict and not osp.exists(f):
        return {}
    try:
        s = json.loads(jsonio.read_text(f) or 'null')
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError) as ex:
        if strict:
            raise RuntimeError(f'param state {f} unreadable: {ex}')
        return {}


def _param_state():
    """Get-KitParamState: params-hot.json while its src matches the param state, else the state itself."""
    f = paths.kit_path('param-state')
    try:
        st = os.stat(f)
    except OSError:
        return {}
    src = f'{st.st_mtime_ns // 100 + 621355968000000000}|{st.st_size}'
    hot = jsonio.read_json(osp.join(paths.kit_path('cache'), 'params-hot.json'), None)
    if isinstance(hot, dict) and hot.get('src') == src:
        return hot
    return _read_params()


def _high_agents():
    """Get-KitHighAgents: params priority (until ahead) + live board agents of priorityRuns."""
    s, now = _param_state(), _now()
    p, r = s.get('priority'), s.get('priorityRuns')
    runs = [k for k in (r if isinstance(r, dict) else {}) if (_dt(r[k]) or now) > now]
    out = [k for k in (p if isinstance(p, dict) else {}) if (_dt((p[k] or {}).get('until')) or now) > now]
    if runs:
        out += [_s(b.get('agent')) for b in kitlib.read_json_files(paths.kit_path('board')) if _s(b.get('run')) in runs and _s(b.get('status')) != 'left']
    return _uniq(out)


def _add_param_obs(key, value, context='', result='ok', default=0.0):
    """Add-KitParamObs (no sampling, load or wake tags): a params obs line; never raises."""
    try:
        sp = kitlib.param_spec(key)
        if not sp or sp.get('how') == 'config' or _s(kc.setting('params.learning', 'on')) == 'off':
            return
        if default <= 0 and sp.get('default'):
            default = float(sp['default'])
        log.write_log('params', 'obs', {'at': paths.kit_stamp(), 'key': key, 'ctx': context, 'v': round(float(value), 3), 'r': result, 'd': default, 'w': 1,
                                        'host': os.environ.get('COMPUTERNAME') or platform.node()})
    except Exception:
        pass


# ---- shared builds: shared builds
BUILD_KEYS, SHARED_STAGE, CHECK_BUILD = {}, {}, {}


def _flags(c):
    return ' '.join(sorted([t for t in _s(c).split() if re.match(r'^-[PD]', t, re.I) and not re.match(r'^-D(skipTests|maven\.test\.skip)\b', t, re.I)], key=str.lower))


def find_check_build(e, s):
    """Find-CheckBuild: a crafty.py check build of this tree, service folder and -P / -D flags, its jar unchanged since -> {path, t}."""
    sc = s.get('shareCheckBuild')
    env_n = len(s['env']) if isinstance(s.get('env'), dict) else (0 if not s.get('env') else 1)
    on = sc is True or (sc is None and re.search(r'\b(mvn|mvnw|mvnd)\b.*\bpackage\b', _s(s.get('build')), re.I) and not _s(s.get('prepare')) and not env_n)
    if not on or s.get('static') or not s.get('artifact') or s.get('classpathFile'):   # classpathFile: only an env build writes the classpath file
        return None
    wt = _wt_of(e, s)
    if not _is_git(wt):
        return None
    tree = _git1(wt, 'rev-parse', 'HEAD^{tree}')
    if not tree:
        return None
    rec = jsonio.read_json(osp.join(paths.kit_path('check-builds'), f'{tree}.json'), None)
    if not isinstance(rec, dict):
        return None
    if _s(rec.get('rel')).rstrip('/') != _rel(wt, config.svc_dir(e, s)).rstrip('/'):
        return None
    if _flags(s.get('build')) != _flags(rec.get('cmd')):
        return None
    excl = str(s['artifactExclude']) if s.get('artifactExclude') else 'original|sources|javadoc|plain'
    fs = [f for f in glob.glob(osp.join(_s(rec.get('dir')), _s(s.get('artifact')))) if osp.isfile(f) and not re.search(excl, osp.basename(f), re.I)]
    if not fs:
        return None
    f = max(fs, key=osp.getmtime)
    t, st, at = _mtime(f), _dt(rec.get('start')), _dt(rec.get('at'))
    if st and at and st <= t <= at + datetime.timedelta(seconds=5):   # rebuilt since: not that build
        return {'path': osp.abspath(f), 't': t}
    return None


def build_key(e, s):
    """BuildKey: SHA1 of the inputs hash + build config (+ the lane unless shareBuild); None when off."""
    sb = s.get('shareBuild') is True
    if not (sb or config.opt('reuseBuilds', False)) or not s.get('build') or not s.get('repo') or not (s.get('artifact') or s.get('static')):
        return None
    wt = _wt_of(e, s)
    if not _is_git(wt):
        return None
    n = 0
    while sb and n < 10 and _s(_git1(wt, 'log', '-1', '--format=%s', f'HEAD~{n}')).lower().startswith('localenv prepare'):   # lane paths only ({cache}, {env}, {dir}, {wt})
        n += 1
    tree = get_inputs_hash(wt, f'HEAD~{n}', get_svc_inputs(e, s))
    if not tree:
        return None
    rc = s.get('reactor')
    cfg = {'tree': tree, 'dir': _s(s.get('dir')), 'build': _s(s.get('build')), 'artifact': _s(s.get('artifact')), 'static': _s(s.get('static')),
           'unpack': _s(s.get('unpack')), 'prepare': _s(s.get('prepare')), 'reactor': list(rc) if isinstance(rc, list) else [rc], 'env': s.get('env')}
    if not sb:
        cfg['lane'] = e
    if s.get('classpathFile'):   # only when set: switched-off keys stay as they were
        cfg['classpathFile'] = _s(s['classpathFile'])
    return _hash(_compress(cfg)).lower()


def get_svc_inputs(e, s):
    """Get-SvcInputs: services[].inputs, else a Maven module's top folder + its in-repo deps, else ['.']."""
    if s.get('inputs'):
        return [(_s(x).replace('\\', '/').strip('/') or '.') for x in _list(s['inputs'])]
    rel, d = _s(s.get('dir')).replace('\\', '/').strip('/'), config.svc_dir(e, s)
    pom = osp.join(d, 'pom.xml')
    me = _ct('pom_info')(pom) if rel and rel != '.' and osp.exists(pom) else None
    if not me:
        return ['.']
    wt = _wt_of(e, s)
    deps = [_rel(wt, x['dir']) for x in _ct('reactor_needs')(me, _ct('reactor_poms')(d)['all']).values()]
    return _uniq([rel.split('/')[0]] + [x for x in deps if not x.startswith('..')])


def get_inputs_hash(wt, rev, paths_):
    """Get-InputsHash: a hash of the paths at rev (+ the root's files); None: no such commit."""
    tree = _git1(wt, 'rev-parse', '-q', '--verify', f'{rev}^{{tree}}')
    if not tree:
        return None
    if '.' in paths_:
        return tree
    ids = [f"{p}={_git1(wt, 'rev-parse', '-q', '--verify', f'{tree}:{p}')}" for p in sorted(_uniq(paths_, ci=True), key=str.lower)]
    if not [x for x in ids if not x.endswith('=')]:   # a typo never pins the key
        kitlib.warn(f"services[].inputs {', '.join(paths_)}: no such path at {rev} - keyed by the whole tree")
        return tree
    parts = ids + [l for l in _git(wt, 'ls-tree', tree) if re.match(r'^\d+ blob ', l)]
    return _hash('\n'.join(parts)).lower()


def get_same_inputs(e, rn, st):
    """Get-SameInputs: managed services of repo rn whose live release was built from the same inputs + build config."""
    out = []
    for s in [s for s in config.env_services(e) if config.managed(s) and s.get('repo') and config.repo_of(e, s) == rn]:
        live = _s(((st.get('services') or {}).get(s['name']) or {}).get('artifact'))
        if not test_release_artifact(s, live):
            continue
        try:
            k = build_key(e, s)
        except Exception:
            k = None
        if not k:
            continue
        if [b for b in _builds_of(st, s['name']) if b.get('key') == k and _s(b.get('path')) == live]:
            out.append(s['name'])
    return out


def get_seed_down_hint(e):
    """Get-SeedDownHint: started managed services not healthy -> the hint, else ''."""
    st = state.read_state(e)
    sv = st['services']
    down = [_s(s.get('name')) for s in config.env_services(e)
            if config.managed(s) and _s((sv.get(_s(s.get('name'))) or {}).get('status')).lower() not in ('', 'down', 'stopped') and not procs.healthy(e, s)]
    if down:
        return f"; {', '.join(down)} not up yet ({', '.join(_s((sv.get(n) or {}).get('status')) for n in down)}): re-run seed when envy.py status shows it up"
    return ''


def get_train_pin_base(st, rn, want_keys, live_keys, kinds):
    """Get-TrainPinBase: the live target commit a train keeps a repo on, else ''."""
    rel = st.get('release') or {}
    lv = (rel.get('repos') or {}).get(rn) or {}
    if int(rel.get('n') or 0) > 0 and lv.get('targetSha') and 'refresh' not in _list(kinds) and '|'.join(_list(want_keys)) == '|'.join(_list(live_keys)):
        return _s(lv['targetSha'])
    return ''


def find_shared_build(e, s, key):
    """Find-SharedBuild -> {lane, dir, path} of a recorded copy with this key (this lane first), else None."""
    lanes = [e] + ([l for l in config.lane_names(e) if l != e] if s.get('shareBuild') is True else [])
    for l in lanes:
        try:
            st = state.read_state(l)
            hits = [b for b in _builds_of(st, s['name']) if b.get('key') == key and b.get('path') and osp.exists(_s(b['path']))]
        except Exception:
            continue
        if hits:
            return {'lane': l, 'dir': _s(hits[-1].get('dir')), 'path': _s(hits[-1].get('path'))}
    return None


def copy_staged_file(src, to):
    """Copy-StagedFile: a hard link to the same file staged in any lane's release, else a copy."""
    name = osp.basename(src)
    run = osp.join(paths.kit_path('localenv'), 'run')
    peers = [f for pat in (osp.join(run, '*', '*', '*', name), osp.join(run, '*', '*', '*', 'lib', name)) for f in glob.glob(pat) if osp.isfile(f)]
    _copy_file(src, osp.join(to, name), peers)


def _pom_project(pom):
    """[xml] pom project root with namespaces stripped (None when unreadable)."""
    try:
        r = ET.parse(pom).getroot()
    except (ET.ParseError, OSError):
        return None
    for el in r.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return r


def _txt(el, tag):
    c = el.find(tag) if el is not None else None
    return (c.text or '').strip() if c is not None and c.text else ''


def get_pom_parents(pom):
    """Get-PomParents: groupId:artifactId of each parent found on disk (relativePath, default ../pom.xml)."""
    out = []
    for _ in range(8):
        if not osp.exists(pom):
            break
        x = _pom_project(pom)
        p = x.find('parent') if x is not None else None
        if p is None:
            break
        out.append(f"{_txt(p, 'groupId')}:{_txt(p, 'artifactId')}")
        pom = osp.join(osp.dirname(pom), _txt(p, 'relativePath') or '../pom.xml')
        if osp.isdir(pom):
            pom = osp.join(pom, 'pom.xml')
    return out


def _child_dirs(pattern):
    """Get-ChildItem <pattern> -Directory: wildcard matches, or a folder's sub folders."""
    if glob.has_magic(pattern):
        return [d for d in glob.glob(pattern) if osp.isdir(d)]
    return [osp.join(pattern, n) for n in sorted(os.listdir(pattern)) if osp.isdir(osp.join(pattern, n))] if osp.isdir(pattern) else []


def get_reactor_modules(e, s):
    """Get-ReactorModules -> {wt, me, use, skip}: services[].reactor modules in the service's parent chain."""
    wt = _wt_of(e, s)
    me = _rel(wt, config.svc_dir(e, s))
    chain = get_pom_parents(osp.join(wt, me, 'pom.xml'))
    use, skip = [], []
    for d in [d for r in _list(s.get('reactor')) for d in _child_dirs(osp.join(wt, _s(r))) if osp.exists(osp.join(d, 'pom.xml'))]:
        rel = _rel(wt, osp.abspath(d))
        mp = (get_pom_parents(osp.join(d, 'pom.xml')) or [None])[0]
        (use if mp and _ci_in(mp, chain) else skip).append(rel)
    return {'wt': wt, 'me': me, 'use': _uniq(use + [me], ci=True), 'skip': skip}


def write_reactor(e, s):
    """Write-Reactor: the {reactor} build flags."""
    rm = get_reactor_modules(e, s)
    if rm['skip']:
        print(f"[{e}] {s['name']} reactor: from the local repository, not built (parent outside {rm['me']}'s chain): {', '.join(rm['skip'])}")
    return write_reactor_pom(rm['wt'], s['name'], rm['me'], rm['use'])


def write_reactor_pom(wt, name, me, mods):
    """Write-ReactorPom: <wt>/.localenv-reactor-<name>.xml -> '-f "<file>" -pl <me> -am'."""
    f = osp.join(wt, f'.localenv-reactor-{name}.xml')
    body = ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>localenv</groupId>'
            f'<artifactId>reactor-{name}</artifactId><version>0</version><packaging>pom</packaging><modules>'
            + ''.join(f'<module>{m}</module>' for m in mods) + '</modules></project>')
    with open(f, 'w', encoding='utf-8', newline='') as fh:
        fh.write(body + os.linesep)
    return f'-f "{f}" -pl {me} -am'


def find_marker_dir(wt, frm, marks):
    """Find-MarkerDir: the folder holding one of marks, from frm up to the worktree; else None."""
    top, d = str(wt).rstrip('\\/'), str(frm).rstrip('\\/')
    while d and len(d) >= len(top):
        if [m for m in _list(marks) if osp.isfile(osp.join(d, m))]:
            return d
        nd = osp.dirname(d)
        if nd == d:
            break
        d = nd
    return None


def get_layer_reactor_flags(e, s, cmd):
    """Get-LayerReactorFlags: in-repo deps changed by layers or stale built in one reactor (Maven) / --include-build (Gradle); else ''."""
    if re.search(r'(^|\s)(-pl|--projects|-f|--file|--include-build)(\s|=|$)', cmd or '', re.I):
        return ''
    wt = _wt_of(e, s)
    if not _is_git(wt):
        return ''
    n = 0
    while n < 50 and _git1(wt, 'log', '-1', '--format=%s', f'HEAD~{n}').lower().startswith('localenv '):   # layer merges + prepare commits on the target
        n += 1
    changed = [osp.normpath(osp.dirname(osp.join(wt, l))) for l in _git(wt, '-c', 'core.quotepath=off', 'diff', '--name-only', f'HEAD~{n}', 'HEAD') if l] if n else []
    svc = osp.normpath(str(config.svc_dir(e, s)).rstrip('\\/'))
    if _MVN.search(cmd) and osp.exists(osp.join(svc, 'pom.xml')):
        pom_info = _ct('pom_info')
        mods = {}
        for d in _uniq(changed):
            md = find_marker_dir(wt, d, ['pom.xml'])
            p = pom_info(osp.join(md, 'pom.xml')) if md and not _same(md, svc) else None
            if p:
                mods[p['key']] = p
        al = _ct('reactor_poms')(svc)['all']
        for k in mods:   # a module no aggregator lists
            if not al.get(k):
                al[k] = mods[k]
        need = _ct('reactor_needs')(pom_info(osp.join(svc, 'pom.xml')), al)
        stale = _ct('reactor_stale')(need, wt)
        for k in stale:
            if not mods.get(k):
                mods[k] = stale[k]
        if not mods:
            return ''
        use = sorted([_rel(wt, need[k]['dir']) for k in _ct('reactor_between')(need, mods)], key=str.lower)
        if not use:
            return ''
        me = _rel(wt, svc)
        print(f"[{e}] {s['name']}: in-repo deps {', '.join(use)} (changed by its layers or newer than their local-repo jar): built in one reactor with it, not taken from the local repository")
        return write_reactor_pom(wt, s['name'], me, use + [me])
    if re.search(r'\bgradlew?\b', cmd, re.I):
        sm, sep = ['settings.gradle', 'settings.gradle.kts'], os.sep
        inc = _uniq([x for x in (find_marker_dir(wt, d, sm) for d in _uniq(changed))
                     if x and not (svc + sep).lower().startswith((x + sep).lower())])   # the service's own build or one enclosing it: not included
        if inc:
            print(f"[{e}] {s['name']}: layers change build(s) {', '.join(osp.relpath(x, wt) for x in inc)}: included (--include-build)")
            return ' '.join(f'--include-build "{x}"' for x in inc)
    return ''


# ---- java incremental: java incremental
def get_java_inc_conf(e, s):
    """Get-JavaIncConf: services[].javaIncremental, else its repo's repos[].javaIncremental."""
    if s.get('javaIncremental') is not None:
        return s['javaIncremental']
    return ((config.env_repos(e).get(config.repo_of(e, s)) or {}).get('cfg') or {}).get('javaIncremental')


def get_java_inc_off_warn(e, s, rows=None):
    """Get-JavaIncOffWarn: a Maven service with it off whose builds of the last 7 d rewrote the module -> the WARN text, else None."""
    if not _MVN.search(_s(s.get('build'))) or get_java_inc_conf(e, s):
        return None
    if rows is None:
        rows = list(log.read_log(['env'], _now() - datetime.timedelta(days=7)))
    fb = [r for r in rows if r.get('env') == e and r.get('event') == 'build' and r.get('service') == s.get('name') and _int(r.get('files')) >= 2000]   # TODO-PARAM (fixed default)
    if len(fb) >= 3:
        return (f"{s['name']}: {len(fb)} builds in 7 d rewrote {_round(sum(_int(r.get('files')) for r in fb) / len(fb))} files each "
                '(the whole module recompiled): set repos[].javaIncremental (reference.md)')
    return None


def _int(v):
    try:
        return _round(v)
    except (TypeError, ValueError):
        return 0


def get_java_inc_plan(e, s, d, cmd):
    """Get-JavaIncPlan: the plan of crafty's java_inc_plan, or None (off, not Maven); JAVA_INC_FULL (a person's refresh): a clean full build."""
    jc = get_java_inc_conf(e, s)
    if not jc or not _MVN.search(cmd or '') or not osp.exists(osp.join(d, 'pom.xml')):
        return None
    wt = _wt_of(e, s)
    rec = None
    if not JAVA_INC_FULL:
        ji = state.read_state(e).get('javaInc')
        rec = ji.get(s['name']) if isinstance(ji, dict) else None
    deps = get_java_deps_print(e, s, wt) if isinstance(rec, dict) and rec.get('deps') else ''
    return _ct('java_inc_plan')(wt, d, cmd, _ct('java_inc_opts')({'javaIncremental': jc}), rec, deps)


def get_java_deps_print(e, s, wt, save=False):
    """Get-JavaDepsPrint: MD5 (upper hex) of path|size|ticks of the jars outside the worktree a classpathFile lists; '' when none."""
    keep = osp.join(paths.kit_path('localenv', create=True), 'run', e, s['name'], 'javainc-deps.txt')
    if save:
        cp = osp.join(config.svc_dir(e, s), s['classpathFile']) if s.get('classpathFile') else None
        if not cp or not osp.exists(cp):
            return ''
        with open(cp, encoding='utf-8-sig') as fh:
            jars = [j.strip() for j in fh.read().split(os.pathsep)]
        jars = [j for j in jars if j and not j.lower().startswith(str(wt).lower())]
        os.makedirs(osp.dirname(keep), exist_ok=True)
        with open(keep, 'w', encoding='utf-8', newline='') as fh:
            fh.write(''.join(j + os.linesep for j in jars))
    elif osp.exists(keep):
        with open(keep, encoding='utf-8-sig') as fh:
            jars = fh.read().splitlines()
    else:
        return ''

    def row(j):
        try:
            st = os.stat(j)
            return f'{j}|{st.st_size}|{st.st_mtime_ns // 100 + 621355968000000000}' if osp.isfile(j) else f'{j}|'
        except OSError:
            return f'{j}|'
    return hashlib.md5('\n'.join(row(j) for j in jars).encode('utf-8')).hexdigest().upper()


def step_java_inc(e, s, p, bc, logf):
    """Step-JavaInc: after a run of plan p, the next command (failed incremental -> full; verify -> full + compare); None when done."""
    if p.get('phase') == 1 and p.get('mode') != 'full' and not bc:
        _ct('merge_java_index')(p)
    if p.get('phase') == 1 and p.get('mode') != 'full' and (bc or p.get('mode') == 'verify'):
        p['phase'] = 2
        if not bc:   # before the clean
            p['sums'] = _ct('java_inc_sums')(p['dir'])
        _ct('reset_java_inc_status')(p['dir'])
        if bc:
            err = []
            try:
                with open(logf, encoding='utf-8', errors='replace') as fh:
                    err = [l.rstrip('\r\n') for l in fh if re.search(r'\berror\b', l, re.I)][:2]
            except OSError:
                pass
            p['mode'], p['why'] = 'fallback', f"incremental failed (exit {bc}): {' | '.join(err)}"
            print(f"[{e}] {s['name']}: incremental compile failed: a full build")
        else:
            print(f"[{e}] {s['name']}: verify: a full build to compare")
        return p.get('base')
    if p.get('mode') == 'verify' and not bc:
        now, was = _ct('java_inc_sums')(p['dir']), p.get('sums') or {}
        diff = [k for k in _uniq(list(was) + list(now)) if was.get(k) != now.get(k)]
        p['diff'] = len(diff)
        if diff:
            print(f"[{e}] {s['name']}: verify MISMATCH: {len(diff)} file(s) differ from the full build (kept the full one)")
            config.event(e, 'java-incremental-mismatch', {'service': s['name'], 'files': len(diff), 'sample': diff[:5], 'why': p.get('why')})
    if not bc:
        try:
            os.remove(osp.join(p['dir'], 'target', 'javainc-full.pending'))
        except OSError:
            pass
        src = _list(p.get('src'))
        dirty = _uniq([x for x in _git(p['wt'], '-c', 'core.quotepath=off', 'diff', '--name-only', 'HEAD', '--', *src)
                       + _git(p['wt'], '-c', 'core.quotepath=off', 'ls-files', '--others', '--exclude-standard', '--', *src) if re.search(r'\.java$', x, re.I)])   # untracked too: deleted later, its class must go
        rec = {'sha': p.get('head'), 'n': (int(p.get('n') or 0) + 1) if p.get('mode') == 'incremental' else 0, 'at': config.now(), 'dirty': dirty,
               'deps': get_java_deps_print(e, s, p['wt'], save=True)}
        name = s['name']

        def ch(x):
            if not isinstance(x.get('javaInc'), dict):
                x['javaInc'] = {}
            x['javaInc'][name] = rec
        state.update_state(e, ch)
    return None


def get_build_writes(d, since):
    """Get-BuildWrites: {files, mb} a build wrote under <d>/target since; None when no target or the walk fails."""
    root = osp.join(d, 'target')
    if not osp.isdir(root):
        return None
    try:   # a measure never fails a build (a folder gone mid-walk)
        t = (_dt(since) or _now()).timestamp() - 1   # file times tick coarser than Get-Date
        n, b = 0, 0
        for dp, _, fs in os.walk(root):
            for f in fs:
                st = os.stat(osp.join(dp, f))
                if st.st_mtime >= t:
                    n += 1
                    b += st.st_size
        return {'files': n, 'mb': round(b / MB, 1)}
    except OSError:
        return None


# ---- lane pick: lane pick
def _lease_agents(st):
    return [(l.get('agent') if isinstance(l, dict) and l.get('agent') else k.split('/')[0]) for k, l in st['leases'].items()]


def get_lane_load(n):
    """Get-LaneLoad -> {env, agents, leased, up, train}."""
    st = state.read_state(n)
    who = (_lease_agents(st) + list(st['holds'])
           + [x.get('agent') for r in st['release']['repos'].values() for x in _list((r or {}).get('layers')) if x]
           + [r.get('agent') for r in st['requests'] if r.get('kind') == 'deploy' and r.get('status') in ('queued', 'in-train')])
    return {'env': n, 'agents': _uniq([w for w in who if w]), 'leased': _uniq([w for w in _lease_agents(st) if w]),
            'up': len([v for v in st['services'].values() if (v or {}).get('status') == 'up']), 'train': bool(st.get('train'))}


def select_lane(e, agent, k, action, id_, pinned=''):
    """Select-Lane: -Lane k; else the lane the agent uses; else (deploy / use / task) the least busy warm lane."""
    names = config.lane_names(e)
    if k:
        if k > len(names):
            raise RuntimeError(f'-Lane {k}: {names[0]} has {len(names)} lane(s) (localEnv.envs.{names[0]}.lanes.max)')
        return names[k - 1]
    loads = [get_lane_load(n) for n in names]
    high = _high_agents()
    hi = agent in high   # lane priority: others keep off a high agent's lane, a cold one opens for it at once
    if id_:   # wait -Id: the lane holding that request
        for n in names:
            if [r for r in state.read_state(n)['requests'] if r.get('id') == id_]:
                return n
    mine = next((l for l in loads if agent in l['agents'] and (not pinned or l['env'] == pinned)), None)
    if mine:   # a named lane: never another
        return mine['env']
    if action not in ('deploy', 'use', 'task'):
        return pinned or e
    # owner 2026-11-17: a warm lane (services up or a train) first, even shared; a cold one only past the queue wait
    room = _gate_avail_gb(_sys_mem()) - procs.keep_free_gb()

    def fits(n):
        return sum(float(procs.need_gb(n, s) or 0) for s in config.env_services(n) if config.managed(s)) <= room
    warm = [l for l in loads if l['up'] or l['train']] or [loads[0]]   # all cold: lane 1
    if pinned:
        best = next((l for l in loads if l['env'] == pinned), None)
    else:
        best = sorted(warm, key=lambda l: (len(l['agents']) + int(l['train']) + (0 if hi else 2 * len([a for a in l['agents'] if a in high])), -l['up'], names.index(l['env'])))[0]
    why = 'the lane -Env names' if pinned else 'warm lane, free'
    taken = [a for a in (best or {}).get('leased', []) if a != agent]
    if pinned and not (action == 'deploy' and taken):   # no pick: the lanePick reason stays
        return pinned
    free = sorted([l for l in loads if not [a for a in l['leased'] if a != agent] and not l['train'] and (l['up'] or fits(l['env']))],
                  key=lambda l: (-int(agent in l['agents']), -int(l['up'] > 0), len(l['agents']), names.index(l['env'])))   # warm first
    if action == 'deploy' and taken and free:
        why = f"{best['env']} leased by {', '.join(taken)}: a free lane instead of waiting for that lease" + (f"; later calls: -Env {free[0]['env']}" if pinned else '')
        best = free[0]
    elif pinned:
        pass
    elif len(best['agents']) + int(best['train']):
        wait = _round(min(get_lane_wait_min(l['env']) for l in warm))
        after = 0.0 if hi else float(kitlib.param('localEnv.lanes.openAfterMinutes') or 0)
        warm_envs = [l['env'] for l in warm]
        cold = next((l for l in loads if l['env'] not in warm_envs and fits(l['env'])), None)
        if wait < after:
            why = f'warm lanes busy, shared: queue wait {wait} min < lanes.openAfterMinutes {_num(after)}'
        elif not cold:
            why = f'warm lanes busy, shared: queue wait {wait} min, no cold lane with room'
        else:
            why = f'cold lane opened: warm lanes busy, queue wait {wait} min >= lanes.openAfterMinutes {_num(after)}'
        if cold and wait >= after:
            best = cold
    pick = {'at': config.now(), 'env': best['env'], 'agent': agent, 'why': why}
    state.update_state(names[0], lambda x: x.__setitem__('lanePick', pick))
    ls = ', '.join(f"{l['env']} {len(l['agents'])} agent(s)" + ('' if (l['up'] or l['train']) else ' cold') for l in loads)
    print(f"[{best['env']}] lane {names.index(best['env']) + 1} of {names[0]}: {why} ({ls}); later calls with -Env {names[0]} stay on it")
    return best['env']


def get_lane_wait_min(n):
    """Get-LaneWaitMin: minutes the lane's oldest queued request has waited (0: none)."""
    now = _now()
    ats = [_dt(r.get('at')) for r in state.read_state(n)['requests'] if r.get('status') == 'queued' and r.get('at')]
    return _round(max([(now - t).total_seconds() / 60 for t in ats if t] + [0]))


def get_lanes_open(e):
    """Get-LanesOpen -> {open, of, lanes, why}; None for a single lane."""
    names = config.lane_names(e)
    if len(names) < 2:
        return None
    op = [n for n in names if (lambda l: l['up'] or l['train'])(get_lane_load(n))]
    p = state.read_state(names[0]).get('lanePick')
    why = f"{_dt(p.get('at')).astimezone().strftime('%H:%M')} {p.get('agent')} -> {p.get('env')}: {p.get('why')}" if p and _dt(p.get('at')) else 'no pick yet'
    return {'open': len(op), 'of': len(names), 'lanes': op, 'why': why}


# ---- start room: start room
def start_cost_sec(e, s):
    """StartCostSec: the slowest measured start (s), 120 until one is measured."""
    xs = [x for x in _list((procs.get_local_env_history() or {}).get(f"{e}/{s['name']}/startSec")) if x]
    return float(max(float(x) for x in xs)) if xs else 120.0


def start_queue_dir():
    d = osp.join(paths.kit_path('localenv', create=True), 'start-queue')
    os.makedirs(d, exist_ok=True)
    return d


def get_start_queue_head():
    """Get-StartQueueHead: a high lane's start first, then shortest predicted (aged), then oldest."""
    now = _now()
    ts = [t for t in kitlib.read_json_files(start_queue_dir()) if proc.pid_alive(t.get('pid'), t.get('pstart'))]
    old = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    ts.sort(key=lambda t: (-int(bool(t.get('high'))), float(t.get('cost') or 0) - (now - (_dt(t.get('since')) or now)).total_seconds(), _dt(t.get('since')) or old))
    return ts[0] if ts else None


def wait_room(e, s):
    """Wait-Room: a start waits for RAM (keep-free) and, past cpuMaxPct, its turn in the machine-wide CPU queue; raises after roomWaitMinutes."""
    name = s['name']
    need, keep, cost = procs.need_gb(e, s), procs.keep_free_gb(), start_cost_sec(e, s)
    small = cost <= float(kitlib.param('localEnv.cpuSmallStartSec') or 0)
    room_min, cpu_max, cpu_wait = config.ROOM_WAIT_MIN, config.CPU_MAX, config.CPU_WAIT_MIN
    t0 = _now()
    until, said = t0 + datetime.timedelta(minutes=room_min), t0 - datetime.timedelta(minutes=5)
    o = {'marked': False, 'room': False, 'cpu0': None, 'tk': None, 'by': 'room'}
    pid = os.getpid()
    try:
        while True:
            m = _sys_mem()
            cpu = 0 if small else procs.get_sys_cpu()   # a small start (localEnv.cpuSmallStartSec) never waits for CPU
            avail = _gate_avail_gb(m)
            ram_ok = _gate_start_ok(avail - need, keep, (_now() - t0).total_seconds() / 60, m['TotalGB'])
            cpu_ok = cpu is None or cpu < cpu_max
            if ram_ok and cpu_ok:
                if o['cpu0']:   # a busy CPU that calmed down: how long it stayed busy
                    _add_param_obs('localEnv.cpuWaitMinutes', (_now() - o['cpu0']).total_seconds() / 60)
                o['room'] = True
                return
            fr = 'CPU' if ram_ok else 'RAM'
            if ram_ok:   # CPU only delays: cpuWaitMinutes of busy CPU in a row, then it starts
                o['cpu0'] = o['cpu0'] or _now()
            else:
                o['cpu0'] = None
            if not o['cpu0'] and o['tk']:   # waiting for RAM: out of the CPU queue
                _rm(o['tk'])
                o['tk'] = None
            if o['cpu0'] and not o['tk']:
                o['tk'] = osp.join(start_queue_dir(), f'{pid}-{name}.json')
                jsonio.write_atomic(o['tk'], _compress({'pid': pid, 'pstart': _s(proc.pid_start(pid)), 'env': e, 'service': name, 'cost': cost,
                                                        'high': test_lane_high(e), 'since': paths.kit_stamp('stored', o['cpu0'])}))
            head = get_start_queue_head() if o['tk'] else None
            mine = not head or (_s(head.get('pid')) == str(pid) and head.get('service') == name)
            last_f = osp.join(start_queue_dir(), 'last.admit')
            last = jsonio.read_json(last_f, None)
            spaced = not isinstance(last, dict) or (_now() - (_dt(last.get('at')) or t0)).total_seconds() >= min(60.0, float(last.get('cost') or 0))   # busy CPU: one big start at a time
            if o['cpu0'] and mine and spaced and (_now() - o['cpu0']).total_seconds() / 60 >= cpu_wait:
                jsonio.write_atomic(last_f, _compress({'at': paths.kit_stamp(), 'cost': cost}))
                _add_param_obs('localEnv.cpuWaitMinutes', (_now() - o['cpu0']).total_seconds() / 60, '', 'timeout')
                print(f"{_now().strftime('%H:%M:%S')} [{e}] CPU {_num(cpu)}% for {_num(cpu_wait)} min (localEnv.cpuWaitMinutes), first in the CPU queue "
                      f"(start ~{_round(cost)} s): starting {name} anyway")
                o['room'], o['by'] = True, 'cpu-queue'
                return
            eta = o['cpu0'] + datetime.timedelta(minutes=cpu_wait) if o['cpu0'] else until
            if o['marked'] != fr:
                w = {'status': 'waiting', 'waitFor': fr, 'waitPid': pid, 'waitStart': proc.pid_start(pid), 'waitSince': paths.kit_stamp('stored', t0),
                     'waitUntil': paths.kit_stamp('stored', eta)}
                state.update_state(e, lambda x: x['services'].setdefault(name, {}).update(w))
                o['marked'] = fr
            if not ram_ok and _now() > until:
                by = {}
                for p in _sys_procs():
                    by[p['Name']] = by.get(p['Name'], 0.0) + p['WorkingSet']
                top = sorted(((n, round(v / GB, 1)) for n, v in by.items()), key=lambda x: -x[1])[:6]
                state.update_state(e, lambda x: x['services'].setdefault(name, {}).update({'status': 'failed', 'why': 'no room to start'}))
                o['marked'] = ''
                raise RuntimeError(f"[{e}] no room to start {name} after {room_min} min: needs {_num(need)} GB + keep-free {_num(keep)} GB, available {_num(avail)} GB. "
                                   f"Biggest: {', '.join(f'{n} {_num(g)}G' for n, g in top)}")
            if (_now() - said).total_seconds() >= 60:
                if o['cpu0'] and not mine:
                    st_ = f"behind {head.get('env')}/{head.get('service')} in the CPU queue"
                else:
                    st_ = 'starts' if o['cpu0'] else 'gives up'
                print(f"{_now().strftime('%H:%M:%S')} [{e}] waiting for {fr} to start {name}: RAM avail {_num(avail)} GB (need {_num(need)} + keep {_num(keep)}; "
                      f"after 20 min a 5% floor), CPU {_num(cpu)}% (max {cpu_max}%); {st_} by {eta.astimezone().strftime('%H:%M')}")
                said = _now()
            time.sleep(10)
    finally:
        if o['tk']:
            _rm(o['tk'])
        ws = int((_now() - t0).total_seconds())
        if ws >= 10:   # wait per start, timestamped (kitlog at)
            config.event(e, 'start-wait', {'service': name, 'sec': ws, 'for': 'CPU' if o['cpu0'] else 'RAM', 'cost': _round(cost), 'started': o['room'], 'by': o['by']})
        if o['marked']:
            ok = o['room']

            def ch(x):   # room got: still claimed while it waits for the start lock
                v = x['services'].get(name)
                if isinstance(v, dict) and v.get('status') == 'waiting':
                    if ok:
                        v['waitFor'] = 'lock'
                    else:
                        v['status'] = 'down'
            state.update_state(e, ch)


def _rm(f):
    try:
        os.remove(f)
    except OSError:
        pass


# ---- thin artifacts: thin artifacts
def java_args_file(artifact):
    """JavaArgsFile: <release>/java.args."""
    if artifact:
        return osp.join(artifact if osp.isdir(artifact) else osp.dirname(artifact), 'java.args')
    return None


def test_release_artifact(s, a):
    """Test-ReleaseArtifact: its artifact, and with classpathFile its java.args."""
    return bool(a and osp.exists(a) and not (s.get('classpathFile') and not osp.exists(java_args_file(a))))


def write_java_args(e, s, frm, to, art):
    """Write-JavaArgs: classpath.txt (own module jars copied to lib/) and java.args (-cp "<artifact>;<libraries>")."""
    cpf = osp.join(to, 'classpath.txt')
    sep = os.pathsep
    if frm:   # a shared stage brings the other lane's classpath.txt; java.args is always rewritten for this release's artifact
        if not osp.isfile(frm):
            raise RuntimeError(f"[{e}] {s['name']}: no classpath file {frm} after the build (services[].classpathFile: the build writes it, e.g. Maven "
                               f"dependency:build-classpath -Dmdep.outputFile={_s(s.get('classpathFile'))})")
        wt = _wt_of(e, s) if s.get('repo') else ''
        lib_dir = osp.join(to, 'lib')
        entries = []
        with open(frm, encoding='utf-8-sig') as fh:
            raw = fh.read().strip()
        for p in [p for p in raw.split(sep) if p]:
            rel = _rel(wt, p) if wt else '..'
            if not (rel.startswith('..') or osp.isabs(rel)):   # a reactor module's jar in the worktree: the next build rewrites (or cannot, while locked) it
                if not osp.isfile(p):
                    raise RuntimeError(f"[{e}] {s['name']}: classpath entry {p} is not a jar (build to package so modules resolve to their jars)")
                os.makedirs(lib_dir, exist_ok=True)
                copy_staged_file(p, lib_dir)
                entries.append(f'lib/{osp.basename(p)}')
            else:
                entries.append(p)
        _rm(cpf)
        with open(cpf, 'w', encoding='utf-8', newline='') as fh:
            fh.write(sep.join(entries))
    elif not osp.exists(cpf):
        raise RuntimeError(f"[{e}] {s['name']}: the shared release has no classpath.txt (staged before services[].classpathFile was set): deploy again")
    with open(cpf, encoding='utf-8-sig') as fh:
        libs = [x for x in fh.read().strip().split(sep) if x]
    cp = sep.join(x.replace('\\', '/') for x in [art] + [x if osp.isabs(x) else osp.join(to, x) for x in libs])
    ja = java_args_file(art)
    _rm(ja)   # a hard link from a shared stage is never written in place
    with open(ja, 'w', encoding='utf-8', newline='') as fh:   # java @argfile: quoted, forward slashes (a backslash escapes in quotes)
        fh.write(f'-cp "{cp}"')


def release_dir_of(root, art):
    """ReleaseDirOf: the release folder under root holding art; None outside it."""
    if not art:
        return None
    try:
        rel = osp.relpath(art, root)
    except ValueError:
        return None
    if rel.startswith('..'):
        return None
    return osp.join(root, re.split(r'[\\/]', rel)[0])


def remove_old_releases(e, s, root, dry_run=False):
    """Remove-OldReleases -> the release folders past keepReleases that no service runs from (removed; dry_run: listed only)."""
    in_use = [osp.normcase(x) for x in (release_dir_of(root, _s((v or {}).get('artifact'))) for v in state.read_state(e)['services'].values()) if x]
    dirs = sorted([osp.join(root, n) for n in os.listdir(root) if osp.isdir(osp.join(root, n)) and not n.startswith('_')], key=osp.getmtime, reverse=True)
    old = [d for d in dirs[config.KEEP_RELEASES:] if osp.normcase(d) not in in_use]
    if dry_run:
        return old
    for d in old:
        shutil.rmtree(d, ignore_errors=True)
    store = osp.join(root, '_lib')
    if not osp.exists(store):
        return old
    refs = set()
    for n in os.listdir(root):
        mf = osp.join(root, n, '.libs.json')
        if not n.startswith('_') and osp.isdir(osp.join(root, n)) and osp.exists(mf):
            refs.update(_s(v) for v in ((jsonio.read_json(mf, {}) or {}).values()))
    for f in os.listdir(store):   # no release links it
        if osp.isfile(osp.join(store, f)) and osp.splitext(f)[0] not in refs:
            _rm(osp.join(store, f))
    return old


def lane_env(e, item):
    """LaneEnv: env vars with no agent owner (a high train's builds: KIT_PRIORITY high)."""
    v = config.env_vars(e, item)
    v['CLAUDE_AGENT'] = ''
    if test_lane_high(e, train=True):
        v['KIT_PRIORITY'] = 'high'
    return v


def set_killed_build(why, kept, is_new, reqs, cur, rn, results):
    """Set-KilledBuild: new layers and drops fail with 'deploy again', the live release stays."""
    m = f'{why}: not your branch, deploy again'
    for l in [l for l in _list(kept) if is_new(l)]:
        if l.get('request'):
            results[l['request']] = {'outcome': 'failed', 'message': m}
    br = _list(((cur or {}).get(rn) or {}).get('branch'))
    for q in [q for q in _list(reqs) if q.get('kind') == 'drop' and q.get('branch') in br]:
        results[q['id']] = {'outcome': 'failed', 'message': m}


# ---- lane priority: lane priority
def get_priority_agents(run):
    """Get-PriorityAgents: the area ids of the run's launch record + its live board rows."""
    ids = [_s(a.get('id')) for r in kitlib.read_json_files(paths.kit_path('launches'), 'self-*.json') if _s(r.get('run')) == run
           for a in _list((r.get('args') or {}).get('agents')) if isinstance(a, dict) and a.get('id')]
    ids += [_s(b.get('agent')) for b in kitlib.read_json_files(paths.kit_path('board')) if _s(b.get('run')) == run and _s(b.get('status')) != 'left']
    return _uniq([i for i in ids if i])


def set_lane_priority(level, agents, run):
    """Set-LanePriority: params.json priority { agent: {run, until} } (72 h) and priorityRuns { run: until }."""
    f = paths.kit_path('param-state', create=True)
    now = _now()
    with jsonio.locked(f):
        s = _read_params(strict=True)
        if not isinstance(s.get('priority'), dict):
            s['priority'] = {}
        for pk in list(s['priority']):   # ended ones go
            if (_dt((s['priority'][pk] or {}).get('until')) or now) <= now:
                s['priority'].pop(pk)
        until = paths.kit_stamp('stored', now + datetime.timedelta(hours=72))   # TODO-PARAM (fixed default)
        for pa in agents:
            if level == 'high':
                s['priority'][pa] = {'run': run, 'until': until}
            else:
                s['priority'].pop(pa, None)
        if not isinstance(s.get('priorityRuns'), dict):   # the run itself: agents that join it later are high too
            s['priorityRuns'] = {}
        for pk in list(s['priorityRuns']):
            if (_dt(s['priorityRuns'][pk]) or now) <= now:
                s['priorityRuns'].pop(pk)
        if run:
            if level == 'high':
                s['priorityRuns'][run] = until
            else:
                s['priorityRuns'].pop(run, None)
        jsonio.write_atomic(f, _compress(s))


def test_lane_high(e, train=False):
    """Test-LaneHigh: a high agent has an open request there or (not train) a lease."""
    st = state.read_state(e)
    who = [r.get('agent') for r in st['requests'] if r.get('status') in ('queued', 'in-train')] + ([] if train else _lease_agents(st))
    high = _high_agents()
    return any(_s(w) in high for w in who)


def get_lease_wait_min(e):
    """Get-LeaseWaitMin -> (idle holders' minutes, a running check's minutes, note)."""
    if test_lane_high(e, train=True):
        return 0, config.LEASE_MIN, ', high priority'
    return config.LEASE_MIN, config.MAX_LEASE_MIN, ''


def test_lease_busy(e, key):
    """Test-LeaseBusy: its check runs, or its lease is new / saw client traffic within localEnv.leaseBusyMinutes."""
    if kitlib.agent_busy(key.split('/')[0]):
        return True
    l = state.read_state(e)['leases'].get(key) or {}
    used = [t for t in (_dt(x) for x in (l.get('lastTraffic'), l.get('at')) if x) if t]
    return bool(used) and (_now() - max(used)).total_seconds() / 60 < float(kitlib.param('localEnv.leaseBusyMinutes') or 0)


def _late(x):
    return [r for r in x['requests'] if r.get('status') == 'queued' and r.get('kind') in ('deploy', 'drop', 'refresh')]


def test_late_requests(e):
    """Test-LateRequests: deploys, drops or refreshes queued during the train's lease wait."""
    return bool(_late(state.read_state(e)))


def join_late_requests(e, tid):
    """Join-LateRequests: those requests join train tid (in-train) -> True when any joined."""
    o = {'ids': []}

    def ch(x):
        if not x.get('train') or x['train'].get('id') != tid:
            return
        late = _late(x)
        if not late:
            return
        for lr in late:
            lr['status'] = 'in-train'
        x['train']['requests'] = _list(x['train'].get('requests')) + [r.get('id') for r in late]
        o['ids'] = [r.get('id') for r in late]
    state.update_state(e, ch)
    if o['ids']:
        config.event(e, 'train-join', {'id': tid, 'requests': o['ids']})
        print(f"[{e}] train {tid} : {len(o['ids'])} request(s) queued during the lease wait join it")
    return bool(o['ids'])


def _priority_verb(a, verb):
    """envy.py priority high | normal -Run <run> | -Agent <id,..> (no op: the list); a: {op, name, agent} (the verb's -Op, -Name, -Agent)."""
    op, name = _s(a.get('op')), _s(a.get('name'))
    if op in ('high', 'normal'):
        ca = os.environ.get('CLAUDE_AGENT')
        if ca:
            raise RuntimeError(f"priority {op}: the coordinator sets it on the owner's word, never an agent ({ca})")
        pa = get_priority_agents(name) if name else [x for x in kc.split_list([a.get('agent', state.AGENT)]) if x != 'main']
        if not pa:
            raise RuntimeError(f'priority {op} needs -Run <run>' + (f' ({name} has no launch record with areas and no live board row)' if name else '') + ' or -Agent <id,..>')
        set_lane_priority(op, pa, name)
        print(f"priority {op}: {', '.join(pa)}" + (' for 72 h: first in the build gate and the start queue; their train tells holders at once (a running check: '
                                                   'leaseMinutes); a cold lane opens without the queue wait' if op == 'high' else ''))
        return
    pr = _read_params().get('priority')
    pr = pr if isinstance(pr, dict) else {}
    rows = sorted(_high_agents(), key=str.lower)
    if not rows:
        print('priority: no high agent (envy.py priority high -Run <run>)')
        return
    for pa in rows:
        r = pr.get(pa) or {}
        if r.get('run'):
            u = _dt(r.get('until'))
            print(f"high {pa} (run {r['run']}) until {u.astimezone().strftime('%m-%d %H:%M') if u else ''}")
        else:
            print(f'high {pa} (joined a high run)')


adapters.register('envy-verb', 'priority', {'ops': ['high', 'normal', 'list'], 'run': _priority_verb})


# ---- static server: services[].static (no start command); services[].routes (first match): rewrite or cmd
_STATIC_JS = r'''import http from 'node:http'; import fs from 'node:fs'; import path from 'node:path'; import { exec } from 'node:child_process';
const [root, port, host = '::', routesFile] = process.argv.slice(2); const base = path.resolve(root);
const routes = routesFile ? JSON.parse(fs.readFileSync(routesFile, 'utf8').replace(/^@BOM@/, '')).map((r) => ({ ...r, re: new RegExp(r.match) })) : [];
const fill = (t, m) => t.replace(/\$(\d)/g, (_, i) => m[+i] ?? ''); const cache = new Map();
const run = (res, r, m, p) => {   // captures reach a shell: path characters only
  if (m.slice(1).some((v) => v !== undefined && (!/^[\w.\/-]*$/.test(v) || v.includes('..')))) { res.writeHead(400); return res.end(); }
  const reply = (buf) => { res.writeHead(200, { 'Content-Type': r.type || types[path.extname(p).toLowerCase()] || 'application/octet-stream', 'Cache-Control': 'no-cache' }); res.end(buf); };
  const hit = cache.get(p); if (hit && Date.now() - hit.at < (r.cacheSeconds || 0) * 1000) return reply(hit.buf);
  exec(fill(r.cmd, m), { encoding: 'buffer', maxBuffer: 64 << 20, timeout: (r.timeoutSec || 30) * 1000, windowsHide: true }, (err, out) => { if (err) { res.writeHead(404); return res.end(); } cache.set(p, { buf: out, at: Date.now() }); reply(out); });
};
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.map': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp', '.ico': 'image/x-icon', '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.txt': 'text/plain', '.wasm': 'application/wasm', '.webmanifest': 'application/manifest+json' };   // ref-ok: the .mjs MIME type of served apps
const send = (res, code, f) => fs.readFile(f, (err, buf) => { if (err) { res.writeHead(404); return res.end(); } const x = path.extname(f).toLowerCase(); res.writeHead(code, { 'Content-Type': types[x] || 'application/octet-stream', 'Cache-Control': x === '.html' ? 'no-cache' : 'max-age=3600' }); res.end(buf); });
const srv = http.createServer((req, res) => {
  let p; try { p = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { res.writeHead(400); return res.end(); }
  if (p.includes('\0')) { res.writeHead(400); return res.end(); }
  for (const r of routes) { const m = r.re.exec(p); if (!m) continue; if (r.cmd) return run(res, r, m, p); p = fill(r.rewrite ?? p, m) || '/'; break; }
  const f = path.join(base, p); if (f !== base && !f.startsWith(base + path.sep)) { res.writeHead(403); return res.end(); }
  fs.stat(f, (err, st) => { if (!err && st.isFile()) return send(res, 200, f); if (!err && st.isDirectory()) return send(res, 200, path.join(f, 'index.html'));
    if (path.extname(p)) { res.writeHead(404); return res.end(); } send(res, 200, path.join(base, 'index.html')); });
});
const up = (h) => srv.listen(+port, h, () => console.log(`Listening on ${h}:${port} (${base})`));
srv.on('error', (e) => { if (e.code === 'EAFNOSUPPORT' && host === '::') { up('0.0.0.0'); } else { throw e; } }); up(host);'''.replace('@BOM@', chr(92) + 'uFEFF').replace('\n', '\r\n')   # CRLF: the old script here-string's endings (no rewrite flip-flop)


def static_server():
    """StaticServer: <localenv>/run/static-server.mjs (rewritten when it differs) -> its path."""   # ref-ok: a node ES module
    f = osp.join(paths.kit_path('localenv', create=True), 'run', 'static-server.mjs')   # ref-ok: a node ES module the local env serves with
    try:
        with open(f, encoding='utf-8-sig', newline='') as fh:
            same = fh.read() == _STATIC_JS
    except OSError:
        same = False
    if not same:
        os.makedirs(osp.dirname(f), exist_ok=True)
        with open(f, 'w', encoding='utf-8', newline='') as fh:
            fh.write(_STATIC_JS)
    return f


# ---- restore plan: envy Invoke-RestoreDb / restore use it
def _before(a, b):
    return db_presets.test_db_pos_before(a, b)


def _pos_key(p):
    return tuple(db_presets.db_pos_key(p))


def get_restore_plan(e, m, schemas, tag=''):
    """Get-RestorePlan: the row flashback plan + structure steps (mark slices), drops, renames, objects, fallbacks (read-only)."""
    if db.snap_on(e):
        return db_presets.get_snap_restore_plan(e, m, schemas)
    st = state.read_state(e)
    to = db_presets.get_db_pos(e)
    p = db_presets.invoke_db_flashback(e, m['pos'], to, schemas, _list(st.get('undone')))
    ddl = [d for d in _list(p.get('ddl')) if d]
    p.update(to=to, steps=[], drops=[], objects=[], objectDrops=[])
    p['renames'] = sorted([d for d in ddl if d.get('kind') == 'rename'], key=lambda d: _pos_key(d.get('at')), reverse=True)
    p['fallback'] = [x for x in _list(p.get('fallback')) if x]
    p['warnings'] = _list(p.get('warnings'))
    later = sorted([k for k in _list(st.get('marks')) if k and k.get('slices') and not _before(k.get('pos'), m['pos'])], key=lambda k: _pos_key(k.get('pos')))
    first = {}
    for d in [d for d in ddl if d.get('table') and d.get('kind') != 'object']:
        first.setdefault(f"{d.get('schema')}.{d.get('table')}", d)
    # views / routines / triggers / events changed after the mark: back to the oldest later mark's definitions, else dropped when created after it
    obj_first = {}
    for d in [d for d in ddl if d.get('kind') == 'object' and not _s(d.get('table')).lower().startswith('kit_cg_')]:
        obj_first.setdefault(f"{d.get('object')}:{d.get('schema')}.{d.get('table')}", d)
    # a schema dropped after the mark (then created again) changed all its tables and objects then, with no per-object DDL
    db_at = {}
    for d in [d for d in ddl if d.get('kind') == 'database' and re.match(r'^\s*(/\*.*?\*/\s*)?DROP\s', _s(d.get('sql')), re.I)]:
        db_at.setdefault(d.get('schema'), d)

    def by_db(d):
        x = db_at.get(d.get('schema'))
        return x if x and _before(x.get('at'), d.get('at')) else None
    obj_by = {}
    for k, d in obj_first.items():
        x = by_db(d)
        at = x.get('at') if x else d.get('at')
        mk = next((l for l in later if (l['slices'] or {}).get('objects') and not _before(at, l.get('pos'))), None)
        if mk:
            obj_by.setdefault(mk['name'], {'mark': mk['name'], 'dir': mk['slices'].get('dir'), 'names': []})['names'].append(k)
        elif x:
            p['warnings'].append(f"{k} : its schema was dropped / created after the mark ({x.get('at')}), no mark kept its definition: left as it is now")
        elif d.get('op') == 'CREATE' and not re.match(r'^\s*CREATE\s+OR\s+REPLACE', _s(d.get('sql')), re.I):
            p['objectDrops'].append(k)
        else:
            p['warnings'].append(f"{k} : changed after the mark ({d.get('op')} at {d.get('at')}) and no mark kept its definition: left as it is now")
    p['objects'] = list(obj_by.values())
    cover = {}
    for k, d in first.items():
        tb = k.split('.', 1)[1]
        x = by_db(d)
        if x:
            d = x
        mk = next((l for l in later if _ci_in(tb, _list(l['slices'].get('tables'))) and not _before(d.get('at'), l.get('pos'))), None)   # the oldest mark kept before that DDL
        if mk:
            cover[k] = mk['name']
            continue
        if d.get('kind') == 'create':
            p['drops'].append(k)
            continue
        if [r for r in p['renames'] if r.get('to') == k]:   # renamed into place: renamed back
            continue
        why = [f"{l['name']}: the migrations' tables were not found" for l in later if not _before(d.get('at'), l.get('pos')) and _list(l['slices'].get('unknown'))]
        p['fallback'] = [f for f in p['fallback'] if f.get('table') != k] + [
            {'table': k, 'why': f"structure changed after the mark ({d.get('kind')} at {d.get('at')}) and no mark kept its slice" + (f" ({'; '.join(why)})" if why else '') + ': it keeps today\'s structure'}]
    for mk in sorted(later, key=lambda l: _pos_key(l.get('pos')), reverse=True):   # newest first: each step = the structure at that mark
        tabs = []
        for k in sorted(cover, key=str.lower):
            if not _ci_in(k.split('.', 1)[1], _list(mk['slices'].get('tables'))):
                continue
            if [d for d in ddl if f"{d.get('schema')}.{d.get('table')}".lower() == k.lower() and not _before(d.get('at'), mk.get('pos'))]:
                tabs.append(k)
        if tabs:
            p['steps'].append({'mark': mk['name'], 'dir': mk['slices'].get('dir'), 'tables': tabs})
    p['bytes'] = sum(int(l['slices'].get('bytes') or 0) for l in later)
    return p


def restore_plan_text(p):
    """RestorePlanText: the plan as lines."""
    tables = p.get('tables') or {}
    t = [f"  {k} : {_s(tables[k].get('insert'))} insert(s) -> delete, {_s(tables[k].get('update'))} update(s) -> back, {_s(tables[k].get('delete'))} delete(s) -> back in"
         for k in sorted(tables, key=str.lower)]
    head = [f"snapshot: {p['snapshot']}" if p.get('snapshot') else f"rows: {_s(p.get('statements'))} change(s) undone in {len(tables)} table(s)"]
    return (head + t
            + [f"structure: {r.get('to')} renamed back to {r.get('schema')}.{r.get('table')}" for r in _list(p.get('renames'))]
            + [f"structure: {', '.join(_list(x.get('tables')))} back to mark {x.get('mark')} (its CREATE text + slices)" for x in _list(p.get('steps'))]
            + [f'structure: {x} dropped (created after the mark)' for x in _list(p.get('drops'))]
            + [f"objects: {', '.join(_list(x.get('names')))} back to mark {x.get('mark')}" for x in _list(p.get('objects'))]
            + [f'objects: {x} dropped (created after the mark)' for x in _list(p.get('objectDrops'))]
            + [f"FALLBACK {x.get('table')} : {x.get('why')} -> seed" for x in _list(p.get('fallback'))]
            + [f'WARN {x}' for x in _list(p.get('warnings'))] + [f'REFUSED {x}' for x in _list(p.get('refused'))])
