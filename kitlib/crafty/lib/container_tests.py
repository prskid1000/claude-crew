"""Maven reactor walk, container-engine check and Java incremental compile.
Shared with envy lane builds (envy.lib.shared_builds: pom_info, reactor_*, java_inc_*) and crafty check steps.
Check-step functions take `ck`: the check context dict {dir, tests, all_tests, show, force, repo() -> {top, conf}, changed() -> [paths],
state: {main_skip, java_inc}}.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); exit_container_local raises SystemExit(0) (NOT RUN; 5 where no pipeline runs them).
Sections: L18-244 poms · L247-305 reactor · L308-408 engine · L411-787 java incremental
"""
import contextlib, datetime as dt, fnmatch, hashlib, importlib, json, os, re, time
import os.path as osp
import xml.etree.ElementTree as ET

from _kit import params, paths, proc
from _kit.jsonio import read_json, write_atomic
from _kit.os_ import agent_id
from _kit.proc import run_exe, which


# ---- poms: reactor walk shared with envy lane builds
def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _kid(el, name):
    if el is None:
        return None
    return next((c for c in el if _local(c.tag) == name), None)


def _kids(el, outer, name):
    o = _kid(el, outer)
    return [] if o is None else [c for c in o if _local(c.tag) == name]


def _txt(el, name):
    c = _kid(el, name)
    return (c.text or '').strip() if c is not None and c.text else ''


def pom_info(pom):
    """Parse pom.xml into {dir, key, g, a, v, pk, deps, mods}, or None when unreadable."""
    try:
        x = ET.parse(pom).getroot()
    except (OSError, ET.ParseError):
        return None
    if _local(x.tag) != 'project':
        return None
    par = _kid(x, 'parent')
    deps = [f"{_txt(d, 'groupId')}|{_txt(d, 'artifactId')}" for d in _kids(x, 'dependencies', 'dependency')]
    mods = [(m.text or '').strip() for m in _kids(x, 'modules', 'module') if (m.text or '').strip()]
    return {'dir': osp.dirname(pom), 'key': _txt(x, 'artifactId'), 'g': _txt(x, 'groupId') or _txt(par, 'groupId'),
            'a': _txt(x, 'artifactId'), 'v': _txt(x, 'version') or _txt(par, 'version'), 'pk': _txt(x, 'packaging'), 'deps': deps, 'mods': mods}


def tests_ran(d, since):
    """A surefire / failsafe report of d or a module below it, written since (a time.time())."""
    todo = [d]
    while todo:   # flow: a reactor's module tree
        x = todo.pop()
        for p in (osp.join(x, 'target', r) for r in ('surefire-reports', 'failsafe-reports')):
            if osp.isdir(p) and any(e.name.startswith('TEST-') and e.stat().st_mtime >= since for e in os.scandir(p)):
                return True
        todo += [osp.join(x, m) for m in (pom_info(osp.join(x, 'pom.xml')) or {}).get('mods', [])]
    return False


def classes_not_run(d, since, names):
    """The plain class names of names that no fresh surefire / failsafe report of d or a module below it is for."""
    todo, ran = [d], set()
    while todo:   # flow: a reactor's module tree
        x = todo.pop()
        for p in (osp.join(x, 'target', r) for r in ('surefire-reports', 'failsafe-reports')):
            for e in os.scandir(p) if osp.isdir(p) else []:
                if e.name.startswith('TEST-') and e.name.endswith('.xml') and e.stat().st_mtime >= since:
                    ran.add(e.name[5:-4].split('$')[0])
                    ran |= {c.split('$')[0] for c in re.findall(r'classname="([^"]+)"', _read(e.path) or '')}   # a suite's one report
        todo += [osp.join(x, m) for m in (pom_info(osp.join(x, 'pom.xml')) or {}).get('mods', [])]
    plain = [n.split('#')[0] for n in names if re.fullmatch(r'[A-Za-z_][\w.]*(#.*)?', n) and not n.endswith('.java')]
    return [n for n in plain if not any(r == n or r.endswith('.' + n) for r in ran)]


def tag_rx(groups):
    return r'@(?:[\w.]+\.)?Tag\s*\(\s*(?:value\s*=\s*)?"(?:%s)"\s*\)' % '|'.join(map(re.escape, groups))


def skipped_by_design(d, name, cmd):
    """An abstract base class, or one whose tag the command leaves out, has no report of its own."""
    leaf = name.rsplit('.', 1)[-1]
    groups = [g for m in re.findall(r'-DexcludedGroups=([^\s"]+)', cmd) for g in m.split(',')]
    for f in proc.git(d, 'ls-files', '-co', '--exclude-standard', '--', f'*{leaf}.java', f'*{leaf}.kt').out.splitlines():
        if osp.splitext(osp.basename(f))[0] == leaf:
            text = _read(osp.join(d, f)) or ''
            if re.search(rf'(?m)^[^\n*/"]*\babstract\s+(?:\w+\s+)*class\s+{leaf}\b', text):
                return True
            hits = list(re.finditer(tag_rx(groups), text)) if groups else []
            cls = re.search(rf'\bclass\s+{leaf}\b', text)
            if hits and (cls and hits[0].start() < cls.start() or len(hits) >= len(re.findall(r'@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b', text))):
                return True   # the class's tag, or every test's
    return False


def _read(f):
    try:
        with open(f, encoding='utf-8', errors='replace') as h:
            return h.read()
    except OSError:
        return ''


def _up(d):
    p = osp.dirname(d)
    return '' if p == d else p


def reactor_poms(d):
    """Find the topmost aggregator POM above module folder d (up to git root) -> {root, all: artifactId -> pom info}."""
    root, cur, al = None, _up(d), {}
    for _ in range(int(params.num('tests.reactorDepth'))):
        if not cur:
            break
        pf = osp.join(cur, 'pom.xml')
        if osp.exists(pf) and '<modules>' in _read(pf):
            root = cur
        if osp.exists(osp.join(cur, '.git')):
            break
        cur = _up(cur)
    q = [root] if root else []
    while q and len(al) < params.num('tests.reactorMaxPoms'):
        p = pom_info(osp.join(q.pop(0), 'pom.xml'))
        if not p or al.get(p['key']):
            continue
        al[p['key']] = p
        for m in p['mods']:
            md = osp.join(p['dir'], m)
            if osp.exists(osp.join(md, 'pom.xml')):
                q.append(md)
    return {'root': root, 'all': al}


def reactor_needs(mine, al):
    """Collect transitive reactor module dependencies of mine within reactor map al."""
    need, todo = {}, list((mine or {}).get('deps') or [])
    while todo:
        dg, _, k = todo.pop(0).partition('|')
        # an outside library sharing a module's artifactId (core, api) has another literal groupId: not a reactor module
        if need.get(k) or not al.get(k) or (dg and not dg.startswith('$') and dg != al[k]['g']):
            continue
        need[k] = al[k]
        todo.extend(al[k]['deps'])
    return need


def reactor_between(need, mods):
    """Return keys of need in mods (same folder) or transitively depending on a stale module within need."""
    keep = {}

    def visit(k):
        if k in keep:
            return keep[k]
        keep[k] = False
        v = bool(mods.get(k)) and osp.normcase(osp.normpath(mods[k]['dir'])) == osp.normcase(osp.normpath(need[k]['dir']))   # a changed module's dir has other slashes
        for dk in [x.partition('|')[2] for x in need[k]['deps']]:
            if need.get(dk) and visit(dk):
                v = True
        keep[k] = bool(v)
        return keep[k]
    return [k for k in list(need) if visit(k)]


def _mtime(f):
    with contextlib.suppress(OSError):
        return os.stat(f).st_mtime
    return None


def m2_artifact(p, ext):
    """A pom_info module's artefact file in the local Maven repo (MAVEN_REPO_LOCAL, else ~/.m2/repository)."""
    repo = os.environ.get('MAVEN_REPO_LOCAL') or osp.join(osp.expanduser('~'), '.m2', 'repository')
    return osp.join(repo, *p['g'].split('.'), p['a'], p['v'], f"{p['a']}-{p['v']}.{ext}")


def reactor_stale(need, wt=''):
    """Identify need modules with no local-repo artifact or newer pom/src/main files than their artifact."""
    stale = {}
    for p in need.values():
        if not p['v'] or '$' in p['v']:
            continue   # a ${revision} version: its artefact path is unknown here
        jar = _mtime(m2_artifact(p, 'pom' if p['pk'] == 'pom' else 'jar'))
        if wt:
            ct = run_exe('git', ['-C', wt, 'log', '-1', '--format=%ct', '--', p['dir']]).out.strip()
            src = float(ct) if ct.isdigit() else None
        else:
            ts = [_mtime(osp.join(p['dir'], 'pom.xml'))]
            for r, _, fs in os.walk(osp.join(p['dir'], 'src', 'main')):
                ts += [_mtime(osp.join(r, f)) for f in fs]
            ts = [t for t in ts if t is not None]
            src = max(ts) if ts else None
        if jar is None or (src and src > jar):
            stale[p['key']] = p
    return stale


TOOL_RX = re.compile(r'((?:^|&&|\|\||;|\||\()\s*(?:call\s+)?(?:cmd(?:\.exe)?\s+/[cs]\s+)?(?:"[^"]*[\\/]|"|[^\s"&|;()]*[\\/])?)'
                     r'(mvnw|mvnd|mvn|gradlew|gradle)(\.cmd|\.bat)?"?(?=[\s)]|$)')


def add_tool_flags(cmd, flags):
    """Insert flags right after each mvn/mvnw/mvnd/gradle(w) invocation starting a command segment."""
    return TOOL_RX.sub(lambda m: f'{m.group(0)} {flags}', cmd)


def leave_known_bugs(cmd, d, groups, names=()):
    """(Maven test cmd without the tests tagged as known bugs (repos[].ci.knownBugGroups), the line that says how many): the project's CI leaves them out
    too, with the groups its pom.xml already leaves out. names: the classes that run. Another tool: unchanged, ''."""
    groups = [str(g) for g in (groups if isinstance(groups, list) else [groups]) if g]
    if not groups or not re.search(r'\bmvn[wd]?\b', cmd):
        return cmd, ''
    rx = tag_rx(groups)
    stems = [re.sub(r'(?i)\.(java|kt)$', '', re.split(r'[/\\]', str(x).split('#')[0])[-1]).rsplit('.', 1)[-1] for x in names]
    n = 0
    r = proc.git(d, 'grep', '-l', '--untracked', '-F', '-e', 'Tag', '--', '*Test*.java', '*IT.java', '*Test*.kt', '*IT.kt')
    unsure = r.code not in (0, 1)   # 1: no match
    for f in r.out.splitlines() if r.code == 0 else []:
        if stems and not any(fnmatch.fnmatch(osp.splitext(osp.basename(f))[0], s) for s in stems):
            continue
        text = _read(osp.join(d, f)) or ''
        hits, cls = list(re.finditer(rx, text)), re.search(r'(?m)^[^\n*/"]*\bclass\s+\w', text)
        whole = cls and any(m.start() < cls.start() for m in hits)   # a tag on the class: each of its tests
        unsure = unsure or bool(re.search(r'@(?:[\w.]+\.)?Tag\s*\(\s*(?:value\s*=\s*)?[^\s"v)]', text))   # a constant: its value is not read
        unsure = unsure or bool(hits and not whole and re.search(r'@Nested\b', text))   # a tag on an inner class: its tests are not counted
        n += len(re.findall(r'@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b', text)) if whole else len(hits)
    more = f"-DexcludedGroups={','.join(groups)}"
    if '-DexcludedGroups=' in cmd:
        cmd = re.sub(r'-DexcludedGroups=([^\s"]+)', lambda m: f"{more},{m[1]}", cmd)
    else:   # the flag replaces the nearest pom's own property: keep its groups
        own = []
        for p in paths.walk_up(d, proc.git_out(d, 'rev-parse', '--show-toplevel') or d):
            with contextlib.suppress(OSError, ET.ParseError):
                x = ET.parse(osp.join(p, 'pom.xml')).getroot().find('{*}properties/{*}excludedGroups')
                if x is not None:
                    own = [y.strip() for y in (x.text or '').split(',')]
                    break
        cmd = add_tool_flags(cmd, ','.join(dict.fromkeys([more, *(x for x in own if re.fullmatch(r'[\w.-]+', x) and x not in groups)])))
    many = f'{"at least " if unsure else ""}{n} test(s)' if n else 'tests (how many: a tag is a constant or git grep gave no answer)' if unsure else ''
    return cmd, f"{many} tagged as known bugs ({', '.join(groups)}: repos[].ci.knownBugGroups) left out; -KnownBugs runs them" if many else ''


# ---- reactor: a Maven test step's cmd + '-f <aggregator> -pl :<module> -am' over the stale reactor deps and those between
def _stamps(fn):
    """Return stamp/incremental helper function from crafty.lib.check_stamps, or None if unavailable."""
    with contextlib.suppress(ImportError, AttributeError):
        return getattr(importlib.import_module('crafty.lib.check_stamps'), fn)
    return None


def add_reactor_test_flags(cmd, ck):
    """Rewrite Maven test command to build stale reactor dependencies in one reactor without installing."""
    stt = ck.setdefault('state', {})
    stt['main_skip'] = stt['java_inc'] = None   # armed per step: a non-Maven step records nothing
    d = ck['dir']
    me = osp.join(d, 'pom.xml')
    if ck.get('show') or not re.search(r'\b(mvn|mvnw|mvnd)\b', cmd) or not osp.exists(me):
        return cmd

    def inc():
        f = _stamps('java_inc_check')
        return f(d, cmd, force=bool(ck.get('force')), ck=ck) if f else cmd

    def plain():
        f = _stamps('main_skip')
        ms = f(d, cmd, force=bool(ck.get('force')), ck=ck) if f else None
        if ms:
            print(f'[check] main sources unchanged since target/classes was compiled: {ms} (no recompile; -Force compiles)')
            return add_tool_flags(cmd, ms)
        return inc()
    rp = reactor_poms(d)
    root = rp['root']
    mine = pom_info(me) if root else None
    if not mine:
        return plain()
    need = reactor_needs(mine, rp['all'])
    stale = reactor_stale(need)
    if not stale:
        return plain()
    for old in ('kit-main.stamp', 'kit-main.key'):   # this run compiles main: check-stamps main skip (.key: its old name, main_skip takes it over)
        with contextlib.suppress(OSError):
            os.remove(osp.join(d, 'target', old))
    stale_rel = ', '.join(sorted(osp.relpath(p['dir'], root).replace('\\', '/') for p in stale.values()))
    if re.search(r'(^|\s)(-pl|--projects|-f|--file)(\s|=|$)', cmd):
        print(f'[check] reactor module(s) newer than their local-repo artefact: {stale_rel}; the test command has its own -pl / -f, '
              'so the tests see the stale local-repo jars: add them to its -pl with -am')
        return cmd
    out = osp.join(root, 'target')
    os.makedirs(out, exist_ok=True)
    f = osp.join(out, f"crafty-reactor-{mine['a']}.xml")
    use = sorted({osp.relpath(x, out).replace('\\', '/') for x in [need[k]['dir'] for k in reactor_between(need, stale)] + [mine['dir']]})
    with open(f, 'w', encoding='utf-8', newline='\r\n' if os.name == 'nt' else '\n') as h:
        h.write('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>crafty</groupId>'
                f"<artifactId>reactor-{mine['a']}</artifactId><version>0</version><packaging>pom</packaging><modules>"
                + ''.join(f'<module>{u}</module>' for u in use) + '</modules></project>\n')
    nf = '' if re.search(r'-D(it\.)?test=\S', cmd) else '; no test filter: their own suites run too'
    print(f'[check] reactor module(s) newer than their local-repo artefact: {stale_rel}: built in one reactor with the tests, never installed{nf}')
    ic = inc()
    if stt.get('java_inc'):
        stt['java_inc']['reactor'] = mine['a']   # another module's exit code or tests say nothing of this one's compile
    return add_tool_flags(ic, f'-f "{f}" -pl :{mine["a"]} -am -Dsurefire.failIfNoSpecifiedTests=false -Dit.failIfNoSpecifiedTests=false')


# ---- engine: a container engine answers before Testcontainers tests (a configured runtime is leased)
def exit_container_local(only_container, ck):
    """Skip a container-dependent module step when changed files match no tests.containerWhen globs: exit 0 (CI runs it), 5 in a repo whose merge requests get no pipeline."""
    from _kit.config import setting
    from _kit.paths import glob_rx
    from crafty.lib.pipes import mr_ci_off
    cw = setting('tests.containerWhen', None)
    if ck.get('force') or ck.get('show') or not cw:
        return
    repo = ck['repo']() if callable(ck.get('repo')) else (ck.get('repo') or {})
    top = repo.get('top')
    if not top:
        return
    name = (repo.get('conf') or {}).get('name') or osp.basename(str(top))
    key = f"{name}/{osp.relpath(ck['dir'], top).replace(chr(92), '/')}".rstrip('/.')
    globs = []
    for k, v in (cw.items() if isinstance(cw, dict) else []):
        if re.search(glob_rx(k), key, re.I):
            globs += v if isinstance(v, list) else [v]
    if not globs:
        return
    rxs = [re.compile(glob_rx(g), re.I) for g in globs]
    changed = ck['changed']() if callable(ck.get('changed')) else (ck.get('changed') or [])
    hit = [r for r in (osp.relpath(f, top).replace('\\', '/') for f in changed) if any(x.search(r) for x in rxs)]
    if hit:
        print(f'[check] container tests run here: the diff touches persistence ({hit[0]})')
        return
    no_ci = mr_ci_off(name)
    if not only_container:
        print(f"[check] container tests named with unit tests: no persistence change (tests.containerWhen '{key}'): name the unit tests alone"
              + ('' if no_ci else ', CI runs the rest'))
        return
    if ck.get('named'):   # the call names them (a brief, a failing test); -Touched's own picks stay with CI
        print(f"[check] container tests run here: -Tests names them ({ck['named']})")
        return
    print(f"[check] NOT RUN: container / integration tests {'and no pipeline runs them (repos[].ci.mrPipelines false)' if no_ci else 'left to CI'}: the diff touches no persistence path (tests.containerWhen '{key}'). "
          'Not a pass: a brief, decision or failing test that names them -> -Tests <them> runs them here (the engine is leased and started)')
    raise SystemExit(5 if no_ci else 0)


def _src_named(roots, n):
    exts = ('.java', '.kt', '.py', '.ts', '.js', '.go', '.cs')
    for r in roots:
        for dp, _, fs in os.walk(r):
            for f in fs:
                if any(fnmatch.fnmatch(f, p) for e in exts for p in (f'{n}{e}', f'{n}.*{e}')):
                    return osp.join(dp, f)
    return None


def test_docker_for_container_tests(ck):
    """Test-DockerForContainerTests: 0 = no container test or an engine answers; 4 = none answers."""
    from _kit.config import setting
    d = ck['dir']
    names = [re.split(r'\.', t.split('#')[0])[-1] for t in re.split(r'[,\s]+', ck.get('tests') or '') if t]
    need = any(re.search(r'(Container|IT)(Test)?$', n) for n in names)
    if not need:
        bfs = [osp.join(d, f) for f in ('pom.xml', 'build.gradle', 'build.gradle.kts', 'package.json', 'pyproject.toml', 'requirements.txt', 'go.mod')]
        with contextlib.suppress(OSError):
            bfs += sorted(osp.join(d, f) for f in os.listdir(d) if f.lower().endswith('.csproj') and osp.isfile(osp.join(d, f)))
        bf = next((f for f in bfs if osp.exists(f)), None)
        if bf and 'testcontainers' in _read(bf).lower():
            if ck.get('all_tests') and not names:
                need = True
            else:
                roots = [osp.join(d, r) for r in ('src/test', 'src/integrationTest', 'test', 'tests', '__tests__') if osp.exists(osp.join(d, r))]
                for n in names:
                    src = _src_named(roots, n)
                    if src and re.search(r'(?i)@Testcontainers|@Container\b|testcontainers|extends\s+\w*Container\w*Test\b', _read(src)):
                        need = True
                        break
    if not need:
        return 0
    exit_container_local(bool(names) and not any(not re.search(r'(Container|IT)(Test)?$', n) for n in names), ck)   # -AllTests: the unit tests run
    why = 'neither docker nor podman is on PATH'
    use_rt = None
    with contextlib.suppress(ImportError, AttributeError):
        use_rt = importlib.import_module('crafty.lib.runtimes').use_runtime
    for x in ('docker', 'podman'):
        if use_rt and setting(f'runtimes.{x}.isUp', ''):   # a configured runtime: leased (started when down)
            try:
                u = str(use_rt(x, agent_id('main')))
            except Exception as ex:   # noqa: BLE001 (the ps1 catch prints the error text)
                u = str(ex)
            if re.search(r': (running|started)', u):
                print(f'[check] container tests: {u} (release when done: crafty.py runtime release -Name {x})')
                return 0
            why = u
            continue
        if not which(x):
            continue
        r = run_exe(x, ['info'], 5)
        if not r.code:
            print(f'[check] container tests: {x} is running')
            return 0
        why = f"{x} info failed: {next((ln for ln in (r.err or '').split(chr(10)) if ln.strip()), '')}"
    print(f'[check] container tests need a container engine, and none answers ({why}).')
    print("[check] Start it: crafty.py runtime use -Name <docker|podman> (a kit.local.json runtimes entry: leases and starts it; an owner click it "
          "waits on is a hold, never left to CI), else Docker Desktop (docker desktop start) / podman machine start / colima start; re-run once "
          "'<engine> info' answers. A test failing on a down engine is no code failure.")
    return 4


# ---- java incremental: the changed-sources compile shared by envy lane builds and check steps (check_stamps)
def java_inc_opts(s):
    """Get-JavaIncOpts: repos[].javaIncremental (true or an object) -> {fullEvery, maxFiles, fullWhen, alwaysWith, mergeIndex}."""
    o = (s or {}).get('javaIncremental') if isinstance(s, dict) else getattr(s, 'javaIncremental', None)
    o = o if isinstance(o, dict) else {}
    return {'fullEvery': int(o.get('fullEvery') or 10), 'maxFiles': int(o.get('maxFiles') or 2000), 'fullWhen': str(o.get('fullWhen') or ''),
            'alwaysWith': str(o['alwaysWith'] if o.get('alwaysWith') is not None else '@Mapper([^A-Za-z0-9_]|$)'),
            'mergeIndex': str(o['mergeIndex'] if o.get('mergeIndex') is not None else 'entity/index')}


def java_index_snap(root):
    """Get-JavaIndexSnap: file name -> {text, t} of an index folder."""
    h = {}
    if osp.isdir(root):
        for e in os.scandir(root):
            if e.is_file():
                h[e.name] = {'text': _read(e.path), 't': e.stat().st_mtime_ns}
    return h


def merge_java_index(p):
    """Merge-JavaIndex: the processor wrote only what this compile saw; merge back the old entries of types it did not see."""
    idx = p.get('idx')
    if not idx or not osp.exists(idx):
        return
    now, snap = java_index_snap(idx), p.get('snap') or {}
    wrote = [k for k in now if not snap.get(k) or snap[k]['t'] != now[k]['t']]
    wrote_l = {w.lower() for w in wrote}
    seen = {t for w in wrote if w.startswith('.') for t in now[w]['text'].split()}
    fq = {str(x).lower() for x in p.get('fqns') or []}
    for name in list(snap):
        f, old = osp.join(idx, name), snap[name]['text']
        if name.startswith('.'):
            keep = list(dict.fromkeys([t for t in old.split() if t not in seen] + (now[name]['text'].split() if name.lower() in wrote_l else [])))
            txt = ''.join(f'{t} ' for t in sorted(keep))
            if not keep:
                with contextlib.suppress(OSError):
                    os.remove(f)
            elif txt != (now.get(name) or {}).get('text', ''):
                with open(f, 'w', encoding='utf-8', newline='') as h:
                    h.write(txt)
        elif name.lower() not in wrote_l and old.strip().lower() in fq:
            with contextlib.suppress(OSError):
                os.remove(f)


class GitFailed(Exception):
    """git gave no answer: unknown is not "nothing changed"."""


def _git_lines(wt, *a):
    r = run_exe('git', ['-C', wt, '-c', 'core.quotepath=off', *a], 120)
    if r.code and not (r.code == 1 and a[0] == 'grep'):   # grep's 1: no match
        raise GitFailed(f"git {a[0]}: {(r.err or '').strip()[:200] or 'no answer'}")
    return [x for x in r.out.splitlines() if x]


def java_inc_dirty(wt, roots):
    """The uncommitted Java sources under roots."""
    return list(dict.fromkeys(x for x in _git_lines(wt, 'diff', '--name-only', 'HEAD', '--', *roots) + _git_lines(wt, 'ls-files', '--others', '--exclude-standard', '--', *roots)
                              if x.endswith('.java')))


def _leaf(f):
    return osp.splitext(osp.basename(f))[0]


def java_dependants(wt, src, changed, always, cls, io=None, base=None):
    """Get-JavaDependants: changed sources + every source naming one, a subclass (transitively), its metamodel, a class-file user, alwaysWith."""
    from _kit.paths import kit_path
    base = base or src
    names, hier = {_leaf(c) for c in changed}, list(changed)
    pf = osp.join(kit_path('localenv', create=True), f'javainc-{os.getpid()}.txt')
    w = '[^A-Za-z0-9_$]'

    def grep(pat, how):
        with open(pf, 'w', encoding='utf-8', newline='') as h:
            h.write('\n'.join(pat) + '\n')
        return _git_lines(wt, 'grep', '-l', *how, '-f', pf, '--', src)
    try:
        todo = list(names)
        for _ in range(10):
            if not todo:
                break
            tx = re.compile(f"(extends|implements)[^{{]*{w}({'|'.join(re.escape(t) for t in todo)})({w}|$)")
            sub = []
            for f in grep(todo, ['-w', '-F']):
                if tx.search(_read(osp.join(wt, f))) and _leaf(f) not in names:
                    names.add(_leaf(f))
                    sub.append(f)
            hier += sub
            todo = [_leaf(f) for f in sub]
        if io is not None:
            io['hier'] = list(hier)
        out = list(changed) + grep(list(names) + [f'{n}_' for n in names], ['-w', '-F'])
        if cls and osp.exists(cls):
            ints = [re.escape(re.sub(r'\.java$', '', h[len(src if h.startswith(f'{src}/') else base) + 1:])) for h in hier]
            rx = re.compile(f"({'|'.join(ints)})_?(?![A-Za-z0-9_])")
            for dp, _, fs in os.walk(cls):
                for fn in fs:
                    if not fn.endswith('.class'):
                        continue
                    fp = osp.join(dp, fn)
                    with open(fp, 'rb') as h:
                        if rx.search(h.read().decode('latin-1')):
                            sf = f'{src}/' + re.sub(r'(\$.*)?\.class$', '', osp.relpath(fp, cls).replace('\\', '/')) + '.java'
                            if osp.exists(osp.join(wt, sf)):
                                out.append(sf)   # processor output (XImpl, X_) has no source: its source regenerates it
        if always:
            out += grep([always], ['-E'])
        return list(dict.fromkeys(out))
    finally:
        with contextlib.suppress(OSError):
            os.remove(pf)


def remove_java_classes(wt, d, src, files, generated=False, roots=('target/classes', 'target/generated-sources/annotations')):
    """Remove-JavaClasses: the classes of these sources (X.class, X$*.class); generated: X_, XImpl too."""
    for f in files:
        pkg, x = osp.dirname(f[len(src) + 1:]), _leaf(f)
        pats = [f'{x}.class', f'{x}$*.class'] + ([f'{x}_.class', f'{x}_$*.class', f'{x}Impl.class', f'{x}_.java', f'{x}Impl.java'] if generated else [])
        for r in [osp.join(d, rt, pkg) for rt in ([roots] if isinstance(roots, str) else roots)]:
            if not osp.isdir(r):
                continue
            for e in os.scandir(r):
                if e.is_file() and any(fnmatch.fnmatch(e.name, pt) for pt in pats):
                    with contextlib.suppress(OSError):
                        os.remove(e.path)


def reset_java_inc_status(d, tests=False):
    """Reset-JavaIncStatus: a full run = a clean compile (no recorded inputs, no class or processor file left)."""
    import shutil
    if osp.exists(osp.join(d, 'target')):
        with open(osp.join(d, 'target', 'javainc-full.pending'), 'w'):
            pass   # a good build removes it
    mcp = osp.join(d, 'target', 'maven-status', 'maven-compiler-plugin')
    for x in [osp.join(mcp, 'compile'), osp.join(d, 'target', 'generated-sources', 'annotations')] + ([osp.join(mcp, 'testCompile')] if tests else []):
        shutil.rmtree(x, ignore_errors=True)
    for c in [osp.join(d, 'target', 'classes')] + ([osp.join(d, 'target', 'test-classes')] if tests else []):
        for dp, _, fs in os.walk(c):
            for f in fs:
                if f.endswith('.class'):
                    with contextlib.suppress(OSError):
                        os.remove(osp.join(dp, f))


def java_inc_sums(d):
    """Get-JavaIncSums: relative path -> MD5 (upper hex) of every class file and processor resource (not .java)."""
    h = {}
    for r in ('target/classes', 'target/generated-sources/annotations'):
        root = osp.join(d, r)
        for dp, _, fs in os.walk(root):
            for f in fs:
                ext = osp.splitext(f)[1].lower()
                if (r == 'target/classes' and ext != '.class') or ext == '.java':
                    continue
                fp = osp.join(dp, f)
                with open(fp, 'rb') as fh:
                    h[f'{r}/{osp.relpath(fp, root)}'] = hashlib.md5(fh.read()).hexdigest().upper()
    return h


def java_inc_scope(wt, d):
    """Get-JavaIncScope: repo-relative folders whose files feed module d's compile; None = every path counts."""
    rp, mine = reactor_poms(d), pom_info(osp.join(d, 'pom.xml'))
    if not rp['root'] or not mine:
        return None
    return [osp.relpath(x, wt).replace('\\', '/') for x in [d] + [p['dir'] for p in reactor_needs(mine, rp['all']).values()]]


def _touch(wt, fs):
    t = dt.datetime.now().timestamp()
    for f in dict.fromkeys(fs):
        with contextlib.suppress(OSError):
            os.utime(osp.join(wt, f), (t, t))


BUILD_IN_RX = re.compile(r'(^|/)(pom\.xml|lombok\.config|\.mvn/.+|src/main/(?!resources/|java/).+)$')   # a change compiles the module clean


def java_inc_record_sums(wt, dirty):
    """A good build's record `sums`: blob hash (or '-' when deleted) of its uncommitted sources and of every uncommitted build input
    in the repo (root pom, .mvn too), so the next plan counts only a real change (crafty check and envy lane builds both)."""
    g = lambda *a: _git_lines(wt, *a)
    ins = [x for x in dict.fromkeys(g('diff', '--name-only', 'HEAD') + g('ls-files', '--others', '--exclude-standard')) if BUILD_IN_RX.search(x)]
    every = list(dict.fromkeys(list(dirty) + ins))
    live = [x for x in every if osp.exists(osp.join(wt, x))]
    sums = {x: '-' for x in every if x not in live}
    hs = g('hash-object', '--no-filters', '--', *live) if live else []
    if len(hs) == len(live):
        sums.update(zip(live, hs))
    return sums


def java_inc_pending_record(wt, d, head, deps):
    """The baseline a full compile of today's sources will leave, kept in the pending mark while the run is on."""
    at, roots = time.time(), java_inc_scope(wt, d) or ['.']
    try:
        dirty = java_inc_dirty(wt, roots)
        return {'sha': head, 'n': 0, 'at': at, 'dirty': dirty, 'sums': java_inc_record_sums(wt, dirty), 'deps': deps}
    except GitFailed:
        return {}   # no sha: a stopped run resumes from nothing


def java_inc_resume(wt, d):
    """The record of a full run stopped after its compile (a test report of its time proves it); None on any doubt: compile clean."""
    rec = read_json(osp.join(d, 'target', 'javainc-full.pending')) or {}
    if not rec.get('sha') or not rec.get('at') or not tests_ran(d, rec['at']):
        return None
    since = rec['at'] - 2   # clock slack: one file too many only compiles it again

    def newer(f):
        with contextlib.suppress(OSError):
            return osp.getmtime(f) >= since
        return False
    try:
        files = _git_lines(wt, 'ls-files', '--cached', '--others', '--exclude-standard')
    except GitFailed:
        return None
    if not files:
        return None
    edited = [f for f in files if (f.endswith('.java') or BUILD_IN_RX.search(f)) and newer(osp.join(wt, f))]
    if any(BUILD_IN_RX.search(f) for f in edited):
        return None
    for kind, src, gen in (('classes', 'main', 'generated-sources'), ('test-classes', 'test', 'generated-test-sources')):
        top, made = osp.join(d, 'target', kind), {}
        for x, _, fs in os.walk(osp.join(d, 'target', gen)):   # walked once: a lookup per class is cheap
            for f in fs:
                made.setdefault(f, []).append(osp.join(x, f))
        for x, _, fs in os.walk(top):
            for f in fs:
                if f.endswith('.class') and '$' not in f and newer(osp.join(x, f)):   # a source added and removed again leaves its class
                    name = osp.relpath(osp.join(x, f), top)[:-6] + '.java'
                    if not osp.exists(osp.join(d, 'src', src, 'java', name)) and not any(p.endswith(os.sep + osp.normpath(name)) for p in made.get(osp.basename(name), [])):
                        return None
    return dict(rec, at=paths.kit_stamp(), dirty=list(dict.fromkeys(rec.get('dirty', []) + edited)), sums=dict(rec.get('sums') or {}, **dict.fromkeys(edited, '?')))


def java_inc_plan(wt, d, cmd, o, rec, deps, with_tests=False):
    """_java_inc_plan; git gave no answer: a full build."""
    try:
        return _java_inc_plan(wt, d, cmd, o, rec, deps, with_tests)
    except GitFailed as e:
        p = _java_inc_plan(wt, d, cmd, o, None, deps, with_tests)   # no baseline: full before any question to git
        p.update(why=str(e) if p['mode'] == 'full' else p['why'])
        return p


def _java_inc_plan(wt, d, cmd, o, rec, deps, with_tests=False):
    """{mode incremental | verify | full, cmd, base, why, head, n, touched, ...} of module d in worktree wt."""
    rec = rec or {}
    rel = osp.relpath(d, wt).replace('\\', '/')
    src = 'src/main/java' if rel == '.' else f'{rel}/src/main/java'
    tsrc = re.sub(r'main/java$', 'test/java', src)
    p = {'base': cmd, 'cmd': cmd, 'mode': 'full', 'why': '', 'head': run_exe('git', ['-C', wt, 'rev-parse', 'HEAD']).out.strip(),
         'n': int(rec.get('n') or 0), 'phase': 1, 'dir': d, 'wt': wt, 'src': src, 'touched': 0, 'tests': 0}
    if with_tests:
        p['tsrc'] = tsrc

    def full(why):
        p.update(mode='full', cmd=cmd, why=why)
        reset_java_inc_status(d, tests=with_tests)
        return p
    cls = osp.join(d, 'target', 'classes')
    mark = osp.join(d, 'target', 'javainc-full.pending')
    if osp.exists(mark):
        done = java_inc_resume(wt, d) if with_tests else None
        if not done:
            return full('last full run unfinished')   # killed or failed before its compile ended
        rec, p['n'] = done, 0
        write_atomic(osp.join(d, 'target', 'kit-javainc.json'), json.dumps(rec, indent=2))
        os.remove(mark)
        print('[check] java: the stopped run had finished its compile: its classes are the baseline')
    if not rec.get('sha') or not osp.exists(cls) or not any(f.endswith('.class') for _, _, fs in os.walk(cls) for f in fs):
        return full('no baseline build')
    if run_exe('git', ['-C', wt, 'cat-file', '-e', f"{rec['sha']}^{{commit}}"]).code:
        return full('baseline commit gone')
    if rec.get('deps') and rec['deps'] != deps:
        return full('a dependency jar changed')   # stale mode skips Maven's own dependency check
    java, java_t, far, gone, gone_t, ins = [], [], [], [], [], []
    scope, sums = java_inc_scope(wt, d), rec.get('sums')

    def feeds(f):
        fd = osp.dirname(f).replace('\\', '/')
        return not scope or f.startswith('.mvn/') or any(s == '.' or f.startswith(f'{s}/') or not fd or f'{s}/'.startswith(f'{fd}/') for s in scope)
    for row in _git_lines(wt, 'diff', '--name-status', '--no-renames', rec['sha']):
        how, _, f = row.partition('\t')
        if not feeds(f):
            continue
        if re.search(r'(^|/)src/test/', f):
            if with_tests and f.startswith(f'{tsrc}/') and f.endswith('.java'):
                (gone_t if how == 'D' else java_t).append(f)
            continue
        if BUILD_IN_RX.search(f):
            ins.append(f)   # .proto and other generated-source inputs
            continue
        if not f.endswith('.java'):
            continue
        if not f.startswith(f'{src}/'):
            far.append(f)
            continue
        if how != 'D' or (sums or {}).get(f) != '-':   # deleted before the last good build too: no change
            (gone if how == 'D' else java).append(f)
    ins += [x for x in (sums or {}) if BUILD_IN_RX.search(x) and x not in ins and feeds(x)]   # used uncommitted, now reverted or restored
    if ins:   # an uncommitted input the last good build already used is no change (it was a full build on every check, 12-17)
        here_in = [x for x in ins if osp.exists(osp.join(wt, x))]
        now_h = dict(zip(here_in, _git_lines(wt, 'hash-object', '--no-filters', '--', *here_in) if here_in and sums else []))
        new = next((x for x in ins if (sums or {}).get(x) != now_h.get(x, '-')), None)
        if new:
            return full(f'build input changed: {new}')
    for f in [x for x in rec.get('dirty') or [] if x and x not in java and x not in java_t and x not in far]:   # last build's uncommitted edits
        here = osp.exists(osp.join(wt, f))
        if not here and (sums or {}).get(f) == '-':
            continue   # its deletion was in the last good build
        if f.startswith(f'{src}/'):
            (java if here else gone).append(f)
        elif f.startswith(f'{tsrc}/'):
            if not here:
                gone_t.append(f)
            elif with_tests:
                java_t.append(f)
        elif not re.search(r'(^|/)src/test/', f):
            far.append(f)
    if with_tests and sums is not None:   # a new untracked source in a module this one depends on is a change too
        far += [x for x in _git_lines(wt, 'ls-files', '--others', '--exclude-standard', '--', *(scope if scope is not None else ['.']))
                if x.endswith('.java') and not re.search(r'(^|/)src/test/', x) and not x.startswith(f'{src}/') and x not in far]
    had = [x for x in java + java_t + far if sums and sums.get(x) and osp.exists(osp.join(wt, x))]
    if had:   # an uncommitted edit the last build compiled is not a change
        hs = _git_lines(wt, 'hash-object', '--no-filters', '--', *had)
        if len(hs) == len(had):
            same = {had[i] for i in range(len(had)) if hs[i] == sums[had[i]]}
            java, java_t, far = [x for x in java if x not in same], [x for x in java_t if x not in same], [x for x in far if x not in same]
    if far:
        return full(f'source outside the module: {far[0]}')
    if gone_t:
        remove_java_classes(wt, d, tsrc, gone_t, roots='target/test-classes')   # a deleted test would still run from its class
    if gone:
        remove_java_classes(wt, d, src, gone, generated=True)
        return full(f'{len(gone)} deleted source(s)')
    p['mode'] = 'verify' if p['n'] + 1 >= o['fullEvery'] else 'incremental'
    p['cmd'] = add_tool_flags(cmd, '-Dmaven.compiler.useIncrementalCompilation=false')
    tc = osp.join(d, 'target', 'test-classes')
    tset = [x for x in java_dependants(wt, tsrc, java_t, '', tc) if x.startswith(f'{tsrc}/')] if java_t else []

    def touch(fs):
        _touch(wt, fs)   # stale = newer than its class
        p['tests'] = len(set(tset))

    def says():
        return f", {p['tests']} test source(s)" if p['tests'] else ''
    if not java:
        if java_t:
            remove_java_classes(wt, d, tsrc, java_t, roots='target/test-classes')
        touch(tset)
        p['why'] = f'no main source changed{says()}'
        return p
    io = {}
    st = java_dependants(wt, src, java, o['alwaysWith'], cls, io=io)
    if len(st) > o['maxFiles']:
        return full(f"{len(st)} sources to compile (maxFiles {o['maxFiles']})")
    hit = next((x for x in st if re.search(o['fullWhen'], _read(osp.join(wt, x)))), None) if o.get('fullWhen') else None
    if hit:
        return full(f'fullWhen matches {hit}')
    remove_java_classes(wt, d, src, java)
    if java_t:
        remove_java_classes(wt, d, tsrc, java_t, roots='target/test-classes')
    if o.get('mergeIndex'):
        p['idx'] = osp.join(d, f"target/generated-sources/annotations/{o['mergeIndex']}")
        p['snap'] = java_index_snap(p['idx'])
        p['fqns'] = [re.sub(r'\.java$', '', x[len(src) + 1:]).replace('/', '.') for x in st]
    if with_tests and osp.exists(osp.join(wt, tsrc)):   # tests naming a changed class or a subclass compile again
        tset += [x for x in java_dependants(wt, tsrc, io.get('hier') or [], '', tc, base=src) if x.startswith(f'{tsrc}/')]
    touch(st + tset)
    p['touched'] = len(st)
    p['why'] = f'{len(java)} changed, {len(st)} compiled{says()}'
    return p
