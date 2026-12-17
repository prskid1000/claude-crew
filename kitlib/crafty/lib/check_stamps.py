"""Check builds, stamps, Maven main skip, Java incremental, CI runs, run digest (port of crafty/lib/check_stamps.py).
Per-run state lives in the check context `ck` (crafty.lib.container_tests): ck['state'] = {src_key, main_skip, java_inc}, ck['cmd'] =
the command the step runs, ck['step'] = the step name ($s); the check's shared variables.
Usage: import from crafty.lib.check / gate (no CLI). Exit codes: none (library); exit_ci_runs raises SystemExit(0).
Sections: L15-45 check builds · L48-130 check stamps · L133-209 main skip · L212-300 java incremental · L303-319 ci runs ·
  L322-367 run digest
"""
import contextlib, json, os, os.path as osp, re

from _kit import paths, proc
from _kit.jsonio import read_json, read_text, write_atomic
from _kit import clock, host, params


# ---- check builds: a clean tree's build, keyed by its tree (envy deploys of the same code stage its artifact)
def _git(d, *a, inp=None):
    r = proc.git(d, *a, input=inp)
    return r.code, r.out


def _top(d):
    rc, o = _git(d, 'rev-parse', '--show-toplevel')
    return o.strip() if rc == 0 else ''


def hash12(s):
    """Hash12: MD5 upper hex, 12 chars."""
    return paths.hash_text(s, 'MD5')[:12]


def save_check_build(d, cmd, start, ck=None):
    """Save-CheckBuild: <check-builds>/<tree>.json for a clean tree."""
    save_main_key(ck)
    top = _top(d)
    if not top or _git(top, 'status', '--porcelain')[1].strip():
        return
    tree = _git(top, 'rev-parse', 'HEAD^{tree}')[1].strip()
    if tree:
        write_atomic(osp.join(paths.kit_path('check-builds', create=True), f'{tree}.json'), json.dumps({
            'tree': tree, 'dir': d, 'rel': osp.relpath(d, top).replace('\\', '/'), 'cmd': cmd, 'start': paths.kit_stamp('stored', start), 'at': paths.kit_stamp()}, indent=2))


def check_log(d, step):
    """Get-CheckLog: a step's log per dir, step and run."""
    return osp.join(paths.kit_path('check-logs', create=True), f'{paths.hash_text(d.lower(), "MD5")[:12]}-{step}-{os.getpid()}.log')


# ---- check stamps: per module dir, step + command -> the source key of its last run
DOC_RX = r'^(?!(.*/)?(src|resources|assets|tests?|fixtures)/).*\.(md|adoc|rst)$'


def source_key(d, skip=''):
    """Get-CheckSourceKey: index blobs + changed / untracked content (docs and skip aside); None on a dirty submodule or git failure."""
    top = _top(d)
    if not top:
        return None
    doc = f'{DOC_RX}|{skip}' if skip else DOC_RX
    rc, o = _git(top, 'ls-files', '-s')
    if rc:
        return None
    idx = [l for l in o.splitlines() if not re.search(doc, (l.split('\t', 1) + [''])[1])]
    rc, o = _git(top, '-c', 'core.quotePath=false', 'status', '--porcelain', '--untracked-files=all')
    if rc:
        return None
    chg = sorted({x for x in (re.sub(r'\\(["\\])', r'\1', re.sub(r'^"|"$', '', re.sub(r'^.* -> ', '', l[3:]))) for l in o.splitlines() if len(l) > 3) if not re.search(doc, x)})
    if any(osp.isdir(osp.join(top, x)) for x in chg):
        return None
    files = [x for x in chg if osp.isfile(osp.join(top, x))]
    blobs = []
    if files:
        rc, o = _git(top, 'hash-object', '--stdin-paths', inp='\n'.join(files) + '\n')
        blobs = o.split()
        if rc or len(blobs) != len(files):
            return None
    return paths.hash_text('\n'.join(idx + ['--'] + chg + ['--'] + blobs), 'SHA1').lower()


def stamp_file(d):
    return osp.join(paths.kit_path('check-stamps', create=True), f"{paths.hash_text(osp.abspath(d).rstrip(chr(92) + '/').lower(), 'MD5')[:16]}.json")


def read_stamps(d):
    h = read_json(stamp_file(d))
    return h if isinstance(h, dict) else {}


def _src_key(d, ck):
    st = ck.setdefault('state', {})
    if st.get('src_key') is None:
        st['src_key'] = str(source_key(d) or '')
    return st['src_key']


def test_stamp(d, slot, force=False, ck=None):
    """Test-CheckStamp: -1 none (run it) · 0 passed (skip) · the rc it failed with (refused, its failures reprinted)."""
    ck = ck if ck is not None else {}
    slot = main_slot(slot, ck)
    key = _src_key(d, ck)
    was = read_stamps(d).get(slot) if key and not force else None
    if not was or str(was.get('key')) != key:
        return -1
    ck['state']['main_skip'] = ck['state']['java_inc'] = None   # the step does not run: nothing of it to record
    s = slot.split('|')[0]
    t = clock.parse(was.get('at'), naive=True)
    hm = t.strftime('%H:%M') if t else '?'
    if not int(was.get('rc') or 0):
        print(f'[check] {s} ok: passed on these sources at {hm}, not rerun (-Force reruns)')
        return 0
    for l in was.get('sum') or []:
        print(l)
    print(f"[check] {s} FAILED on these unchanged sources at {hm} (exit {was.get('rc')}): not rerun; full log {was.get('log')}. "
          'Change the code, or -Force after an env fix (a jar, a service, a flaky test)')
    return int(was['rc'])


def save_stamp(d, slot, rc=0, log='', sums=(), ck=None):
    """Save-CheckStamp: the newest 30 slots per dir; an edit during the run keeps nothing."""
    ck = ck if ck is not None else {}
    slot = main_slot(slot, ck)
    save_main_key(ck, rc, log)
    key = _src_key(d, ck)
    if not key:
        return
    if str(source_key(d) or '') != key:
        print('[check] sources changed during the run: result not kept; rerun when your edits are done')
        return
    h = read_stamps(d)
    h[slot] = {'key': key, 'at': paths.kit_stamp(), 'rc': rc, 'log': log, 'sum': list(sums)} if rc else {'key': key, 'at': paths.kit_stamp()}
    keep = dict(sorted(h.items(), key=lambda kv: str((kv[1] or {}).get('at')), reverse=True)[:30])
    write_atomic(stamp_file(d), json.dumps(keep, indent=2))


# ---- main skip: -Dmaven.main.skip=true when target/classes was compiled from these non-test inputs
MAIN_TEST_RX = r'(^|/)src/(test|it|integration-test)/|^(?!(.*/)?src/main/)(.*/)?(cypress|e2e)/'
JAVA_INC_FLAG = '-Dmaven.compiler.useIncrementalCompilation=false'


def main_mark(d):
    """Return comma-joined Windows file-time mtimes for maven-compiler-plugin inputFiles/createdFiles lists."""
    b = osp.join(d, 'target/maven-status/maven-compiler-plugin/compile/default-compile')
    return ','.join(str(int(osp.getmtime(f) * 10 ** 7) + 621355968000000000) for f in (osp.join(b, x) for x in ('inputFiles.lst', 'createdFiles.lst')) if osp.exists(f))


def main_skip(d, cmd, force=False, ck=None):
    """Return '-Dmaven.main.skip=true' when main sources are unchanged, else clear kit-main.key and return ''."""
    ck = ck if ck is not None else {}
    st = ck.setdefault('state', {})
    st['main_skip'] = None
    if not re.search(r'\b(mvn|mvnw|mvnd)(\.cmd)?\b', cmd) or not osp.exists(osp.join(d, 'pom.xml')):
        return ''
    if not re.search(r'(^|\s)(compile|test-compile|test|package|integration-test|verify|install|deploy|clean)(\s|$)', cmd):
        return ''
    f = osp.join(d, 'target/kit-main.key')

    def drop():
        with contextlib.suppress(OSError):
            os.remove(f)
        return ''
    if re.search(r'(^|\s)(-pl|--projects|-f|--file|clean)(\s|=|$)|maven\.main\.skip', cmd):
        return drop()
    key = source_key(d, MAIN_TEST_RX)
    if not key:
        return drop()
    flags = ','.join(sorted(m.group(0) for m in re.finditer(r'(?<=\s)(-P\s*\S+|--activate-profiles[= ]\S+|-D(maven\.compiler|java\.version)\S*)', cmd)))
    key = f"{key} {flags} {os.environ.get('JAVA_HOME', '')}".strip()
    st['main_skip'] = {'dir': d, 'file': f, 'key': key, 'skipped': False}
    was = (read_text(f) or '').splitlines()[:2] if not force and osp.isdir(osp.join(d, 'target/classes')) else []
    was += [''] * (2 - len(was))
    if was[0].strip() != key or was[1].strip() != main_mark(d):
        return drop()
    st['main_skip']['skipped'] = True
    return '-Dmaven.main.skip=true'


def _has_tests_run(log):
    return bool(log) and bool(re.search(r'Tests run: \d', read_text(log) or ''))


def save_main_key(ck=None, rc=0, log=''):
    """Save-KitMainKey: a run that compiled main records key + mark; edits during a skipped step drop it."""
    st = (ck or {}).setdefault('state', {}) if ck is not None else {}
    m, ji = st.get('main_skip'), st.get('java_inc')
    st['main_skip'] = st['java_inc'] = None
    if not m and not ji:
        return
    compiled = not rc or _has_tests_run(log)
    now = str(source_key((m or ji)['dir'], MAIN_TEST_RX) or '')
    if ji:   # a reactor's 'Tests run' may be a dependency's suite
        save_java_inc(ji, rc, log, bool((not rc if ji.get('reactor') else compiled) and now and now == ji.get('srcKey')))
    if not m:
        return
    same = bool(now) and m['key'].startswith(now)
    if m['skipped']:
        if not same:
            with contextlib.suppress(OSError):
                os.remove(m['file'])
            print('[check] main sources changed while this step ran without a main compile: its result is of the old classes; rerun')
        return
    if not compiled or not same or not osp.isdir(osp.join(m['dir'], 'target/classes')):
        return
    with open(m['file'], 'w', encoding='ascii', errors='replace', newline='\r\n' if os.name == 'nt' else '\n') as h:
        h.write(f"{m['key']}\n{main_mark(m['dir'])}\n")


def main_slot(slot, ck=None):
    """Normalize stamp slot key by stripping injected skip/incremental flags from ck['cmd']."""
    c = str((ck or {}).get('cmd') or '')
    plain = c.replace(' -Dmaven.main.skip=true', '').replace(f' {JAVA_INC_FLAG}', '')
    return f"{slot.split('|')[0]}|{hash12(plain)}" if slot and plain != c else slot


# ---- java incremental: repos[].javaIncremental: a Maven step whose main sources changed compiles them and their dependants only
def java_inc_conf(d, ck=None):
    """repos[].javaIncremental of d's repo: check_repo's entry (a pool slot's folder is no repo name: every slot compiled the whole module), else by folder."""
    rf = (ck or {}).get('repo')
    conf = ((rf() if callable(rf) else rf) or {}).get('conf') or {}
    if conf.get('javaIncremental') is not None:
        return conf['javaIncremental']
    top = _top(d)
    return host.repo_conf(osp.basename(top.rstrip('\\/')), 'javaIncremental', None) if top else None


def java_inc_deps(d):
    """Compute MD5 hash of local-repo artifact sizes and mtimes for transitive reactor dependencies of d."""
    from crafty.lib import container_tests as ct
    rp, mine = ct.reactor_poms(d), ct.pom_info(osp.join(d, 'pom.xml'))
    if not rp.get('root') or not mine:
        return ''
    repo = os.environ.get('MAVEN_REPO_LOCAL') or osp.join(osp.expanduser('~'), '.m2/repository')
    needs = ct.reactor_needs(mine, rp['all'])
    rows = []
    for n in sorted((needs.values() if isinstance(needs, dict) else needs), key=lambda x: x['key']):
        if not n.get('v') or '$' in n['v']:
            continue
        f = osp.join(repo, n['g'].replace('.', '/'), n['a'], n['v'], f"{n['a']}-{n['v']}.jar")
        rows.append(f"{n['a']}|" + (f'{osp.getsize(f)}|{int(osp.getmtime(f) * 10 ** 7) + 621355968000000000}' if osp.exists(f) else ''))
    return paths.hash_text('\n'.join(rows), 'MD5') if rows else ''


def java_inc_check(d, cmd, force=False, ck=None):
    """Return step command augmented with Java incremental compilation flags when eligible."""
    from crafty.lib import container_tests as ct
    ck = ck if ck is not None else {}
    st = ck.setdefault('state', {})
    st['java_inc'] = None
    if (not re.search(r'(^|\s)(compile|test-compile|test|package|integration-test|verify|install|deploy)(\s|$)', cmd)
            or re.search(r'(^|\s)(-pl|--projects|-f|--file|clean)(\s|=|$)|maven\.(main\.skip|compiler\.useIncremental)', cmd)):
        return cmd
    jc = java_inc_conf(d, ck)
    if not jc:
        return cmd
    sn = str(ck.get('step') or '')
    sk = str(source_key(d) or '') if not force and sn else ''
    if sk:
        sts = read_stamps(d)
        if any(k.startswith(f'{sn}|') and str((v or {}).get('key')) == sk for k, v in sts.items()):
            return cmd
    top, f = _top(d), osp.join(d, 'target/kit-javainc.json')
    rec = None if force else read_json(f)
    o, deps = ct.java_inc_opts({'javaIncremental': jc}), java_inc_deps(d)
    p = ct.java_inc_plan(top, d, cmd, o, rec, deps, with_tests=True)
    if p.get('mode') == 'verify':   # no second build to compare in a step: a full one
        ct.reset_java_inc_status(d, tests=True)
        p.update(mode='full', cmd=cmd, why=f"compile {o.get('fullEvery')} since the last full one")
    ms = st.get('main_skip')
    p.update(file=f, deps=deps, srcKey=ms['key'].split(' ')[0] if ms else str(source_key(d, MAIN_TEST_RX) or ''))
    st['java_inc'] = p
    why = '-Force' if force and p['mode'] == 'full' else p.get('why')
    tail = (' (a clean compile of the module)' if p['mode'] == 'full'
            else '; a stale class shows (NoSuchMethodError, NoClassDefFoundError, an error outside your change): -Force compiles clean')
    print(f"[check] java {p['mode']}: {why}{tail}")
    return p['cmd']


def save_java_inc(p, rc, log, good):
    """Save-KitJavaInc: a good compile is the next baseline; a failed incremental one says the way out."""
    from crafty.lib import container_tests as ct
    if rc and p.get('mode') != 'full' and log:
        m = re.search(r'COMPILATION ERROR|(NoSuchMethodError|NoSuchFieldError|NoClassDefFoundError|IncompatibleClassChangeError|AbstractMethodError)', read_text(log) or '')
        if m:
            print(f'[check] after an incremental compile: {m.group(0)}: when the error is not in your change, a stale class: rerun with -Force (a clean full compile)')
    if not good:
        return
    if p.get('mode') != 'full':
        ct.merge_java_index(p)
    with contextlib.suppress(OSError):
        os.remove(osp.join(p['dir'], 'target/javainc-full.pending'))
    roots = ct.java_inc_scope(p['wt'], p['dir']) or ['.']
    roots = roots if isinstance(roots, list) else [roots]
    a = _git(p['wt'], '-c', 'core.quotepath=off', 'diff', '--name-only', 'HEAD', '--', *roots)[1].splitlines()
    b = _git(p['wt'], '-c', 'core.quotepath=off', 'ls-files', '--others', '--exclude-standard', '--', *roots)[1].splitlines()
    dirty = list(dict.fromkeys(x for x in a + b if x.endswith('.java')))
    ins = [x for x in dict.fromkeys(a + b) if ct.BUILD_IN_RX.search(x)]   # uncommitted build inputs this build used: no clean compile again
    live, sums = [x for x in dirty + ins if osp.exists(osp.join(p['wt'], x))], {x: '-' for x in dirty + ins if not osp.exists(osp.join(p['wt'], x))}
    if live:
        hs = _git(p['wt'], 'hash-object', '--no-filters', '--', *live)[1].split()
        if len(hs) == len(live):
            sums.update(zip(live, hs))
    write_atomic(p['file'], json.dumps({'sha': p.get('head'), 'n': int(p.get('n') or 0) + 1 if p.get('mode') == 'incremental' else 0, 'at': paths.kit_stamp(),
                                        'dirty': dirty, 'sums': sums, 'deps': p.get('deps')}, indent=2))


# ---- ci runs: tests.ciRuns = "<repo>/<module>" globs whose MR pipeline runs the full build + suite
def exit_ci_runs(ck, step, touched=False):
    """Exit-KitCiRuns: the step left to CI -> SystemExit(0)."""
    from _kit.config import setting
    from crafty.lib.scope import glob_rx
    if ck.get('force') or ck.get('show') or not (step == 'build' or (step == 'test' and ck.get('all_tests') and not ck.get('tests') and not touched)):
        return
    repo = ck['repo']() if callable(ck.get('repo')) else (ck.get('repo') or {})
    top = repo.get('top')
    if not top:
        return
    name = (repo.get('conf') or {}).get('name') or osp.basename(str(top))
    key = f"{name}/{osp.relpath(ck['dir'], top).replace(chr(92), '/')}".rstrip('/.')
    for g in [x for x in setting('tests.ciRuns', []) or [] if x]:
        if re.search(glob_rx(g), key):
            print(f"[check] {step} left to CI: {key} matches tests.ciRuns '{g}'; before a push: check + -Step test -Tests <names> -Touched; -Force runs it here")
            raise SystemExit(0)


# ---- run digest: what a gated run prints (crafty gate -Log, check)
DIGEST_NOISE = r'(?i)\b(Failures|failed): 0\b.*\bErrors?: 0\b|^\s*\[WARN(ING)?\]'
FAIL_CMP = r'(?i)(\.(java|kt|scala|cs|ts|tsx|py|go|rs)[:(\[]\s*\d+.*\b(error|cannot find symbol|does not exist|incompatible)\b|^e: \S+\.kts?\b|\berror (TS|CS)\d+\b|COMPILATION ERROR|\bSyntaxError\b|\bcannot find symbol\b)'
FAIL_TEST = r'(?i)(Tests run:.*(Failures: [1-9]|Errors: [1-9])|<<< (FAIL|ERROR)|^\s*(FAIL|FAILED|not ok)\b|^\s*●|AssertionError|\bexpected\b.*\b(but|to (be|equal))\b|(?-i:^E\s))'
FAIL_ANY = r'(?i)\b(error|errors|fail(ed|ure|ures|ing)?|exception|assert\w*|traceback|panic|fatal|expected|not ok)\b|^\s*[✗×✖]|(?-i:^E\s)'


def _cut(x):
    x = str(x)
    return x[:200] + ' …' if len(x) > 200 else x


def run_digest(path, code):
    """Write-KitRunDigest -> lines: a short log whole; else (failed) the failing tests / errors and the first error with context, the last 10, the path; the error block fits check.printLines (none when no room)."""
    ls = (read_text(path) or '').splitlines()
    cap = int(params.num('check.printLines'))
    if len(ls) <= min(cap, int(params.num('check.wholeLines'))):
        return [_cut(l) for l in ls] + (run_failures(ls) if code else [])
    tail, out, first = 10, (run_failures(ls) if code else []), -1
    if code:   # supervise 2026-12-09: agents pasted whole failure digests; the first error explains the rest
        body = ls[:len(ls) - tail]
        hit = [i for i, l in enumerate(body) if (re.search(FAIL_CMP, l) or re.search(FAIL_TEST, l)) and not re.search(DIGEST_NOISE, l)]
        hit = hit or [i for i, l in enumerate(body) if re.search(FAIL_ANY, l) and not re.search(DIGEST_NOISE + r'|\bWARN(ING)?\b', l)]
        room = cap - tail - len(out) - 3
        if hit and room > 0:   # the error line first: lines before it only when there is room
            first = hit[0]
            lo = max(0, first - min(2, room // 4))
            blk = list(range(lo, min(len(body), lo + room, first + 9)))
            out += ['[gate] first error:'] + [f'  {_cut(ls[i])}' for i in blk] + (['  ...'] if blk[-1] < len(body) - 1 else [])
    out += [_cut(l) for l in ls[-tail:]]
    fl = f'the first error at line {first + 1}, ' if first >= 0 else ''
    out.append(f'[gate] {len(ls)} lines, {fl}the last {tail} shown; the full log: {path} (read a range: never the whole file)')
    return out


def write_run_digest(path, code):
    """Write-KitRunDigest: prints run_digest."""
    for l in run_digest(path, code):
        print(l, flush=True)


def run_failures(lines):
    """Extract '[gate] first failures:' header and up to 8 compile/test failure lines from step output."""
    got = [l for l in lines if re.search(FAIL_CMP, l)] + [l for l in lines if re.search(FAIL_TEST, l) and not re.search(FAIL_CMP, l) and not re.search(DIGEST_NOISE, l)]
    got = list(dict.fromkeys(_cut(l.strip()) for l in got))[:8]
    return ['[gate] first failures:'] + [f'  {g}' for g in got] if got else []
