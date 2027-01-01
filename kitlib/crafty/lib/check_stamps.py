"""Check builds, stamps, Maven main skip, Java incremental, CI runs, run digest (port of crafty/lib/check_stamps.py).
Per-run state lives in the check context `ck` (crafty.lib.container_tests): ck['state'] = {src_key, main_skip, java_inc}, ck['cmd'] =
the command the step runs, ck['step'] = the step name ($s); the check's shared variables.
Usage: import from crafty.lib.check / gate (no CLI). Exit codes: none (library); exit_ci_runs raises SystemExit(0), 5 where no pipeline runs it.
Sections: L15-45 check builds · L48-132 check stamps · L135-220 main skip · L223-313 java incremental · L316-336 ci runs ·
  L339-386 run digest
"""
import contextlib, json, os, os.path as osp, re

from _kit import cli, paths, proc
from _kit.jsonio import read_json, read_text, write_atomic
from _kit import clock, host, params


# ---- check builds: a clean tree's build, keyed by its tree (envy deploys of the same code stage its artifact)
def git_rc(d, *a, inp=None):
    r = proc.git(d, '-c', 'core.quotepath=false', *a, input=inp)   # a name with an umlaut as it is
    return r.code, r.out


def git_top(d):
    rc, o = git_rc(d, 'rev-parse', '--show-toplevel')
    return o.strip() if rc == 0 else ''


def hash12(s):
    """Hash12: MD5 upper hex, 12 chars."""
    return paths.hash_text(s, 'MD5', 12)


def save_check_build(d, cmd, start, ck=None):
    """Save-CheckBuild: <check-builds>/<tree>.json for a clean tree."""
    save_main_key(ck)
    top = git_top(d)
    if not top or git_rc(top, 'status', '--porcelain')[1].strip():
        return
    tree = git_rc(top, 'rev-parse', 'HEAD^{tree}')[1].strip()
    if tree:
        write_atomic(osp.join(paths.kit_path('check-builds', create=True), f'{tree}.json'), json.dumps({
            'tree': tree, 'dir': d, 'rel': osp.relpath(d, top).replace('\\', '/'), 'cmd': cmd, 'start': paths.kit_stamp('stored', start), 'at': paths.kit_stamp()}, indent=2))


def check_log(d, step):
    """Get-CheckLog: a step's log per dir, step and run."""
    return osp.join(paths.kit_path('check-logs', create=True), f'{hash12(d.lower())}-{step}-{os.getpid()}.log')


# ---- check stamps: per module dir, step + command -> the source key of its last run
DOC_RX = r'^(?!(.*/)?(src|resources|assets|tests?|fixtures)/).*\.(md|adoc|rst)$'


def source_key(d, skip=''):
    """Get-CheckSourceKey: index blobs + changed / untracked content (skip and, outside a kit checkout, docs aside); None on a dirty submodule or git failure."""
    top = git_top(d)
    if not top:
        return None
    kit = osp.isfile(osp.join(top, 'kitlib/crafty/crafty.py'))   # skill and agent texts are what a kit test reads
    doc = '|'.join(x for x in ('' if kit else DOC_RX, skip) if x) or r'(?!)'
    rc, o = git_rc(top, 'ls-files', '-s')
    if rc:
        return None
    idx = [l for l in o.splitlines() if not re.search(doc, (l.split('\t', 1) + [''])[1])]
    rc, o = git_rc(top, '-c', 'core.quotePath=false', 'status', '--porcelain', '--untracked-files=all')
    if rc:
        return None
    chg = sorted({x for x in (re.sub(r'\\(["\\])', r'\1', re.sub(r'^"|"$', '', re.sub(r'^.* -> ', '', l[3:]))) for l in o.splitlines() if len(l) > 3) if not re.search(doc, x)})
    if any(osp.isdir(osp.join(top, x)) for x in chg):
        return None
    files = [x for x in chg if osp.isfile(osp.join(top, x))]
    blobs = []
    if files:
        rc, o = git_rc(top, 'hash-object', '--stdin-paths', inp='\n'.join(files) + '\n')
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
        ck['state']['src_key'] = None   # the next step reads the new sources' key, never this one's old pass
        print('[check] sources changed during the run: result not kept; rerun when your edits are done')
        return
    h = read_stamps(d)
    h[slot] = {'key': key, 'at': paths.kit_stamp(), 'rc': rc, 'log': log, 'sum': list(sums)} if rc else {'key': key, 'at': paths.kit_stamp()}
    keep = dict(sorted(h.items(), key=lambda kv: str((kv[1] or {}).get('at')), reverse=True)[:30])
    write_atomic(stamp_file(d), json.dumps(keep, indent=2))


# ---- main skip: -Dmaven.main.skip=true when target/classes was compiled from these non-test inputs
MAIN_TEST_RX = r'(^|/)src/(test|it|integration-test)/|^(?!(.*/)?src/main/)(.*/)?(cypress|e2e)/'
JAVA_INC_FLAG = '-Dmaven.compiler.useIncrementalCompilation=false'
MVN_GOALS = 'compile|test-compile|test|package|integration-test|verify|install|deploy'   # goals that compile main
MVN_OWN_SET = r'(^|\s)(-pl|--projects|-f|--file|clean)(\s|=|$)'   # the command picks its own modules or cleans: no skip


def main_mark(d):
    """Return comma-joined Windows file-time mtimes for maven-compiler-plugin inputFiles/createdFiles lists."""
    b = osp.join(d, 'target/maven-status/maven-compiler-plugin/compile/default-compile')
    return ','.join(str(paths.file_ticks(f)) for f in (osp.join(b, x) for x in ('inputFiles.lst', 'createdFiles.lst')) if osp.exists(f))


def main_skip(d, cmd, force=False, ck=None):
    """Return '-Dmaven.main.skip=true' when main sources are unchanged, else clear kit-main.stamp and return ''."""
    ck = ck if ck is not None else {}
    st = ck.setdefault('state', {})
    st['main_skip'] = None
    if not re.search(r'\b(mvn|mvnw|mvnd)(\.cmd)?\b', cmd) or not osp.exists(osp.join(d, 'pom.xml')):
        return ''
    if not re.search(rf'(^|\s)({MVN_GOALS}|clean)(\s|$)', cmd):
        return ''
    f = osp.join(d, 'target/kit-main.stamp')
    with contextlib.suppress(OSError):   # its old name: a *.key file counts as a private key
        os.replace(osp.join(d, 'target/kit-main.key'), f)

    def drop():
        with contextlib.suppress(OSError):
            os.remove(f)
        return ''
    if re.search(rf'{MVN_OWN_SET}|maven\.main\.skip', cmd):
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


def _own_tests_failed(log, artifact):
    """True when Maven stopped in this module's test goal: its classes were compiled (a red test in a reactor made every next run a clean full compile)."""
    return bool(log) and bool(re.search(rf'Failed to execute goal \S*maven-(?:surefire|failsafe)-plugin:\S+ [^\n]*?on project {re.escape(artifact)}:', read_text(log) or ''))


def save_main_key(ck=None, rc=0, log=''):
    """a run that compiled main records key + mark; edits during a skipped step drop it."""
    st = (ck or {}).setdefault('state', {}) if ck is not None else {}
    m, ji = st.get('main_skip'), st.get('java_inc')
    st['main_skip'] = st['java_inc'] = None
    if not m and not ji:
        return
    compiled = not rc or _has_tests_run(log)
    now = str(source_key((m or ji)['dir'], MAIN_TEST_RX) or '')
    if ji:   # a reactor's 'Tests run' may be a dependency's suite
        built = not rc or _own_tests_failed(log, ji['reactor']) if ji.get('reactor') else compiled
        save_java_inc(ji, rc, log, bool(built and now and now == ji.get('srcKey')))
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
    write_atomic(m['file'], f"{m['key']}\n{main_mark(m['dir'])}\n")   # UTF-8: a non-ASCII JAVA_HOME in the key still matches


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
    top = git_top(d)
    return host.repo_conf(osp.basename(top.rstrip('\\/')), 'javaIncremental', None) if top else None


def java_inc_deps(d):
    """Compute MD5 hash of local-repo artifact sizes and mtimes for transitive reactor dependencies of d."""
    from crafty.lib import container_tests as ct
    rp, mine = ct.reactor_poms(d), ct.pom_info(osp.join(d, 'pom.xml'))
    if not rp.get('root') or not mine:
        return ''
    needs = ct.reactor_needs(mine, rp['all'])
    rows = []
    for n in sorted((needs.values() if isinstance(needs, dict) else needs), key=lambda x: x['key']):
        if not n.get('v') or '$' in n['v']:
            continue
        f = ct.m2_artifact(n, 'jar')
        rows.append(f"{n['a']}|" + (f'{osp.getsize(f)}|{paths.file_ticks(f)}' if osp.exists(f) else ''))
    return paths.hash_text('\n'.join(rows), 'MD5') if rows else ''


def java_inc_check(d, cmd, force=False, ck=None):
    """Return step command augmented with Java incremental compilation flags when eligible."""
    from crafty.lib import container_tests as ct
    ck = ck if ck is not None else {}
    st = ck.setdefault('state', {})
    st['java_inc'] = None
    if (not re.search(rf'(^|\s)({MVN_GOALS})(\s|$)', cmd)
            or re.search(rf'{MVN_OWN_SET}|maven\.(main\.skip|compiler\.useIncremental)', cmd)):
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
    top, f = git_top(d), osp.join(d, 'target/kit-javainc.json')
    rec = None if force else read_json(f)
    mark = osp.join(d, 'target/javainc-full.pending')
    if force and osp.exists(mark):   # emptied, not removed: a stopped run's compile is no baseline for a forced clean one,
        write_atomic(mark, '')       # and a -Force stopped before its clean still owes one
    o, deps = ct.java_inc_opts({'javaIncremental': jc}), java_inc_deps(d)
    p = ct.java_inc_plan(top, d, cmd, o, rec, deps, with_tests=True)
    if p.get('mode') == 'verify':   # no second build to compare in a step: a full one
        ct.reset_java_inc_status(d, tests=True)
        p.update(mode='full', cmd=cmd, why=f"compile {o.get('fullEvery')} since the last full one")
    ms = st.get('main_skip')
    p.update(file=f, deps=deps, srcKey=ms['key'].split(' ')[0] if ms else str(source_key(d, MAIN_TEST_RX) or ''))
    st['java_inc'] = p
    if p['mode'] == 'full':
        write_atomic(osp.join(d, 'target/javainc-full.pending'), json.dumps(ct.java_inc_pending_record(top, d, p['head'], deps)))
    why = '-Force' if force and p['mode'] == 'full' else p.get('why')
    tail = (' (a clean compile of the module)' if p['mode'] == 'full'
            else '; a stale class shows (NoSuchMethodError, NoClassDefFoundError, an error outside your change): -Force compiles clean')
    print(f"[check] java {p['mode']}: {why}{tail}")
    return p['cmd']


def save_java_inc(p, rc, log, good):
    """a good compile is the next baseline; a failed incremental one says the way out."""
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
    try:
        dirty = ct.java_inc_dirty(p['wt'], roots)
        sums = ct.java_inc_record_sums(p['wt'], dirty)
    except ct.GitFailed:   # what this build compiled is unknown: no baseline, the next one is full
        with contextlib.suppress(OSError):
            os.remove(p['file'])
        return
    write_atomic(p['file'], json.dumps({'sha': p.get('head'), 'n': int(p.get('n') or 0) + 1 if p.get('mode') == 'incremental' else 0, 'at': paths.kit_stamp(),
                                        'dirty': dirty, 'sums': sums, 'deps': p.get('deps')}, indent=2))


# ---- ci runs: tests.ciRuns = "<repo>/<module>" globs whose MR pipeline runs the full build + suite
def exit_ci_runs(ck, step, touched=False):
    """the step left to CI -> SystemExit(0); 5 (not run) in a repo whose merge requests get no pipeline: nobody runs it."""
    from _kit.config import setting
    from crafty.lib.pipes import mr_ci_off
    if ck.get('force') or ck.get('show') or not (step == 'build' or (step == 'test' and ck.get('all_tests') and not ck.get('tests') and not touched)):
        return
    repo = ck['repo']() if callable(ck.get('repo')) else (ck.get('repo') or {})
    top = repo.get('top')
    if not top:
        return
    name = (repo.get('conf') or {}).get('name') or osp.basename(str(top))
    key = f"{name}/{osp.relpath(ck['dir'], top).replace(chr(92), '/')}".rstrip('/.')
    for g in [x for x in setting('tests.ciRuns', []) or [] if x]:
        if re.search(paths.glob_rx(g), key):
            if mr_ci_off(name):
                print(f"[check] NOT RUN: {step} of {key}: tests.ciRuns '{g}' leaves it to CI, but this repo's merge requests get no pipeline (repos[].ci.mrPipelines false). "
                      'Not a pass: check + -Step test -Tests <names> -Touched prove the change; -Force runs it here')
                raise SystemExit(5)
            print(f"[check] {step} left to CI: {key} matches tests.ciRuns '{g}'; before a push: check + -Step test -Tests <names> -Touched; -Force runs it here")
            raise SystemExit(0)


# ---- run digest: what a gated run prints (crafty gate -Log, check)
DIGEST_NOISE = r'(?i)\b(Failures|failed): 0\b.*\bErrors?: 0\b|^\s*\[WARN(ING)?\]|^\s*●\s+Console\b'
FAIL_CMP = r'(?i)(\.(java|kt|scala|cs|ts|tsx|py|go|rs)[:(\[]\s*\d+.*\b(error|cannot find symbol|does not exist|incompatible)\b|^e: \S+\.kts?\b|\berror (TS|CS)\d+\b|COMPILATION ERROR|\bSyntaxError\b|\bcannot find symbol\b)'
FAIL_TEST = r'(?i)(Tests run:.*(Failures: [1-9]|Errors: [1-9])|<<< (FAIL|ERROR)|^\s*(FAIL|FAILED|not ok)\b|^\s*●|AssertionError|\bexpected\b.*\b(but|to (be|equal))\b|(?-i:^E\s))'
FAIL_ANY = r'(?i)\b(error|errors|fail(ed|ure|ures|ing)?|exception|assert\w*|traceback|panic|fatal|expected|not ok)\b|^\s*[✗×✖]|(?-i:^E\s)'

FAIL_END = FAIL_ANY + r'|^\s*[\w.]*(Error|Exception)\b|\bKilled\b|\bnot met\b|\bcore dumped\b'   # in the last 10 lines: the cause can stand after the first error


def cut_line(x):
    """A line for the screen: its first 200 characters."""
    x = str(x)
    return x[:200] + ' …' if len(x) > 200 else x


def run_digest(path, code):
    """digest lines: a short log whole; else (failed) the failing tests / errors, the first error and the 8 lines after it, the failure lines of the last 10, the path; the last 10 only when no line names an error."""
    ls = (read_text(path) or '').splitlines()
    cap = int(params.num('check.printLines'))
    if len(ls) <= min(cap, int(params.num('check.wholeLines'))):
        return [cut_line(l) for l in ls]
    tail, out, first = 10, (run_failures(ls) if code else []), -1
    if code:   # supervise 2026-12-09: agents pasted whole failure digests; the first error explains the rest
        hit = [i for i, l in enumerate(ls) if (re.search(FAIL_CMP, l) or re.search(FAIL_TEST, l)) and not re.search(DIGEST_NOISE, l)]
        hit = hit or [i for i, l in enumerate(ls) if re.search(FAIL_ANY, l) and not re.search(DIGEST_NOISE + r'|\bWARN(ING)?\b', l)]
        if hit:
            first = hit[0]
            blk = [l for l in ls[first:first + max(1, min(9, cap - len(out) - 2))] if l.strip()]
            out += ['[gate] first error:'] + [f'  {cut_line(l)}' for l in blk]
    if first < 0:
        out += [cut_line(l) for l in ls[-tail:]]
    else:
        out += [cut_line(l) for l in ls[-tail:] if re.search(FAIL_END, l) and not re.search(DIGEST_NOISE, l) and f'  {cut_line(l)}' not in out]
    fl = f'the first error at line {first + 1}' if first >= 0 else f'the last {tail} shown'
    out.append(f'[gate] {len(ls)} lines, {fl}; the full log: {path} (read a range: never the whole file)')
    return out


def write_run_digest(path, code):
    """prints run_digest."""
    cli.put(run_digest(path, code))


def run_failures(lines):
    """Extract '[gate] first failures:' header and up to 8 compile/test failure lines from step output."""
    got = [l for l in lines if re.search(FAIL_CMP, l)] + [l for l in lines if re.search(FAIL_TEST, l) and not re.search(FAIL_CMP, l) and not re.search(DIGEST_NOISE, l)]
    got = list(dict.fromkeys(cut_line(l.strip()) for l in got))[:8]
    return ['[gate] first failures:'] + [f'  {g}' for g in got] if got else []
