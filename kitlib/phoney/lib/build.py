"""phoney build: build the lane APK (-Local: the local-env APK) through the memory gate and stamp apk/app.json.
Gradle kinds: JDK 17/21 picked, apk/<name>.apk + apk/<name>-<commit>.apk; a buildCmd kind (app-kinds presets; ios: a .app folder): its app.artifact.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L30-285 base"""
import contextlib, datetime, glob, hashlib, os, re, shutil, time
import os.path as osp

from _kit import cli
from _kit.jsonio import dumps, read_text, write_atomic
from _kit.proc import behind, git, git_out
from _kit.net import split_command
from _kit.os_ import copy_file, exe_name
from _kit.params import num

from .app_kinds import app_prebuild, lane_abis
from .common import IS_MAC, IS_WIN, Throw, as_list, exe_all, gate, now_s, say, throws, warn
from .config import swarm_config

_INIT = """allprojects {
  plugins.withId('com.android.application') {
    def cands = (System.getenv('KIT_LOCAL_MANIFESTS') ?: 'src/debug/AndroidManifest.xml').split(',')
    def overlay = cands.collect { project.file(it.trim()) }.find { it.exists() }
    if (overlay) { project.android.sourceSets.release.manifest.srcFile(overlay); println "cleartext overlay: ${overlay}" }
    else { throw new GradleException("no cleartext manifest overlay (${cands.join(', ')}): set swarm.config.json app.localManifests") }
  }
}
"""


# ---- base: shared helpers of this module
def _gate_run(d, cmd):
    """Run cmd through crafty.py gate (-Dir, -WaitMinutes devices.buildWaitMinutes), print output, and return its exit code."""
    r = gate('-Dir', d, '-Cmd', cmd, '-WaitMinutes', int(num('devices.buildWaitMinutes')))
    say(*(r.out.splitlines() if r.out else []))
    return r.code


def _newest(paths, since=None, dirs=False):
    """Newest file (dirs: or folder, a .app bundle) written since t0."""
    fs = [p for p in paths if (osp.exists(p) if dirs else osp.isfile(p)) and (since is None or osp.getmtime(p) >= since)]
    return max(fs, key=osp.getmtime) if fs else None


def _java_major(h, java_exe):
    """JDK major version parsed from `java -version` under h, or None when missing."""
    if not h or not osp.exists(osp.join(h, java_exe)):
        return None
    lines, _ = exe_all(osp.join(h, java_exe), ['-version'], timeout=60)   # param-ok: hang bound
    m = re.search(r'version "(1\.)?(\d+)', lines[0]) if lines else None
    return int(m.group(2)) if m else None


def _java_home(c, java_home):
    """JAVA_HOME 24+ ignored (breaks CMake/prefab): -JavaHome, app.javaHome, a fitting JAVA_HOME, else a JDK folder."""
    java_exe = osp.join('bin', exe_name('java'))
    ok = [int(x) for x in as_list(c['app'].get('javaVersions'))] or [17, 21]
    if not java_home and c['app'].get('javaHome'):
        java_home = str(c['app']['javaHome'])
    if not java_home and _java_major(os.environ.get('JAVA_HOME'), java_exe) in ok:
        java_home = os.environ['JAVA_HOME']
    if not java_home:
        # JDK folders: Gradle / IDE downloads, Android Studio's jbr, the OS JVM folder
        home = osp.expanduser('~')
        roots = [f'{home}/.gradle/jdks', f'{home}/.jdks'] + (
            [osp.join(os.environ.get('ProgramFiles', ''), 'Android')] if IS_WIN else ['/Library/Java/JavaVirtualMachines', '/Applications'] if IS_MAC
            else ['/usr/lib/jvm', f'{home}/android-studio'])
        for r in roots:
            for n in (sorted(os.listdir(r)) if osp.isdir(r) else []):
                d = osp.join(r, n)
                if not osp.isdir(d):
                    continue
                hit = next((x for x in (f'{d}/Contents/jbr/Contents/Home', f'{d}/jbr', f'{d}/Contents/Home', d) if _java_major(x, java_exe) in ok), None)
                if hit:
                    return hit
    return java_home


def _todo(c, app_dir):
    """The file that says this checkout's packages are not installed yet: _update moved it, or the last install failed."""
    return osp.join(c['out'], f"deps-todo-{hashlib.sha256(osp.abspath(app_dir).lower().encode()).hexdigest()[:8]}.txt")


def _frozen_install(app_dir, todo):
    """A react-native dependency change (named in todo): frozen install (pnpm, yarn 1 / 2+, bun, npm) in the package.json folder."""
    d = osp.abspath(app_dir)
    while d and not osp.isfile(osp.join(d, 'package.json')):
        up = osp.dirname(d)
        d = '' if up == d else up
    say(f"dependencies changed ({read_text(todo)}): installing in {d}")
    has = lambda n: osp.exists(osp.join(d, n))
    ic = ('pnpm install --frozen-lockfile' if has('pnpm-lock.yaml') else
          ('yarn install --immutable' if has('.yarnrc.yml') else 'yarn install --frozen-lockfile') if has('yarn.lock') else
          'bun install --frozen-lockfile' if has('bun.lockb') or has('bun.lock') else 'npm ci')
    argv = split_command(ic, {})   # argv: a config string is never evaluated
    lines, code = exe_all(argv[0], argv[1:], timeout=3600, cwd=d or None)   # param-ok: hang bound
    say(*lines[-2:])
    if code:   # a build on the old packages would pass and crash on the phone
        raise Throw(f"{ic} failed (exit {code}) in {d}: {' | '.join(lines[-5:])}")
    os.remove(todo)


def _fetch(app_dir, branch):
    """git fetch origin <branch>; a failed one is said: what follows compares with an old origin/<branch>."""
    r = git(app_dir, 'fetch', '-q', 'origin', branch, timeout=300)   # param-ok: hang bound
    if r.code:
        warn(f'cannot fetch origin/{branch} ({(r.err or "").strip()[-200:]}): the last fetched one is used')


def _update(c, app_dir, branch, dirty):
    """Test the branch as merged: fast-forward to origin/<branch> (a dirty checkout builds as it is)."""
    before = git_out(app_dir, 'rev-parse', 'HEAD')
    _fetch(app_dir, branch)
    if dirty:
        warn(f'checkout has uncommitted changes: not updating; building {branch} as it is')
        return
    n = behind(app_dir, f'origin/{branch}')
    if n is None:
        warn(f'cannot compare {branch} with origin/{branch}: building the local branch')
    if not n:
        return
    if git(app_dir, 'merge', '-q', '--ff-only', f'origin/{branch}').code:
        warn(f'cannot fast-forward {branch} to origin/{branch} (local commits?): building the local branch')
        return
    say(f"updated {branch} {before[:9]} -> {git_out(app_dir, 'rev-parse', '--short', 'HEAD')}")
    diff = git(app_dir, 'diff', '--name-only', before, 'HEAD').out.splitlines()
    changed = [x for x in diff if re.search(r'(^|/)(yarn\.lock|package-lock\.json|package\.json|pnpm-lock\.yaml|bun\.lockb?)$', x)]
    if changed and c['app'].get('kind') == 'react-native':
        write_atomic(_todo(c, app_dir), ', '.join(changed))


def _gradle(c, app_dir, android, gw, task, build_args, java_home, local, log, t0):
    """The Gradle build: JDK, the -Local cleartext overlay, the gated gradlew run; -> this run's APK."""
    jh = _java_home(c, java_home)
    if jh:
        os.environ['JAVA_HOME'] = jh
    say(f"Using Java: {os.environ.get('JAVA_HOME', '')}")
    os.environ['SENTRY_DISABLE_AUTO_UPLOAD'] = 'true'
    if c['app'].get('kind') == 'react-native':
        os.environ['NODE_ENV'] = 'production'
    if local:   # JS-bundled, non-debuggable
        init = osp.join(c['out'], 'local-cleartext.init.gradle')
        write_atomic(init, _INIT)
        os.environ['KIT_LOCAL_MANIFESTS'] = ','.join(map(str, as_list(c['app'].get('localManifests'))))
        build_args = f'{build_args} -I "{init}"'
    # --no-daemon: a daemon kept the gate's inherited pipe open, so build waited 14 min past BUILD SUCCESSFUL (2026-12-10)
    rc = _gate_run(android, f"{gw} {task} {build_args} \"-Dorg.gradle.java.home={os.environ.get('JAVA_HOME', '').rstrip(chr(92))}\" --no-daemon --console=plain > \"{log}\" 2>&1")
    say(*[x for x in (read_text(log) or '').splitlines() if re.search('BUILD|FAILURE|error:', x, re.I)][-15:])
    if rc != 0:
        raise Throw(f'Gradle build failed (exit {rc}) - see {log}')
    # only this run's APK (never stale)
    ag = str(c['app'].get('apkGlob') or '')
    apk_root = osp.join(android, (ag.split('/build/outputs/')[0] + '/build/outputs/apk') if '/build/outputs/' in ag else 'app/build/outputs/apk')
    apk = _newest(glob.glob(osp.join(apk_root, '**', '*.apk'), recursive=True), t0)
    if not apk and task == c['app'].get('buildTask') and ag:   # UP-TO-DATE builds keep the old file
        apk = _newest(glob.glob(osp.join(android, ag)))
    if not apk:
        raise Throw(f"no APK built under {apk_root} (app module not 'app'? set app.apkGlob)")
    return apk


@cli.aliases(task=['Item'])
@throws('Build')
def build(*, app_dir: str = None, task='', build_args: str = None, java_home='', no_update: bool = False, local: bool = False, shared: bool = False,
          any_branch: bool = False):
    """Build and publish the lane APK (-AppDir, -Task/-Item, -BuildArgs, -JavaHome, -NoUpdate, -Local, -Shared, -AnyBranch)."""
    c = swarm_config()
    app = c['app']
    app_dir_given = app_dir is not None
    app_dir = app_dir or str(app.get('appDir') or '')
    task = task or str(app.get('buildTask') or '')
    gw = 'gradlew.bat' if IS_WIN else 'gradlew'   # the gate runs .\gradlew.bat or ./gradlew
    cmd = str(app.get('buildCmd') or '')   # a non-Gradle kind or a custom command: no Gradle / Java steps
    if build_args is None:   # -BuildArgs given (install's all-ABI fallback): as passed
        build_args = str(app.get('buildArgs') or '')
        if app.get('kind') == 'react-native' and not cmd and 'reactNativeArchitectures' not in build_args:
            abis = lane_abis(c)
            if abis:
                build_args = f"{build_args} -PreactNativeArchitectures={','.join(abis)}".strip()
                say(f"lane ABIs only: {', '.join(abis)}")
    if not cmd:
        app_prebuild(app_dir, gw)   # Expo apps generate android/
    if cmd:
        android = app_dir
    elif osp.exists(osp.join(app_dir, 'android', gw)):
        android = osp.join(app_dir, 'android')
    elif osp.exists(osp.join(app_dir, gw)):
        android = app_dir
    else:
        raise Throw(f"no {gw} in {app_dir} or {osp.join(app_dir, 'android')} (an Expo app: lib/app_kinds.py runs its prebuild)")

    branch = git_out(app_dir, 'rev-parse', '--abbrev-ref', 'HEAD')
    dirty = len([x for x in git(app_dir, 'status', '--porcelain', '--', '.').out.splitlines() if x])
    if shared and dirty and not local:
        raise Throw(f'{app_dir} has {dirty} uncommitted change(s): -Shared publishes only committed code; commit or move them away, then build again')
    # app.apk feeds every lane: refuse a stale or other branch
    publishes = not local and (not app_dir_given or shared)
    if publishes and not any_branch and branch != 'HEAD':
        if git_out(app_dir, 'for-each-ref', '--format=%(upstream:track)', f'refs/heads/{branch}') == '[gone]':
            raise Throw(f"{app_dir} is on '{branch}', gone from origin (merged): the lane app would miss newer merges. Switch it, or build a worktree with -AppDir <wt> -Shared (-AnyBranch overrides)")
    if not no_update and branch != 'HEAD':
        _update(c, app_dir, branch, dirty)
    if osp.exists(_todo(c, app_dir)):   # -NoUpdate too; after the update: it may bring the repaired lockfile
        _frozen_install(app_dir, _todo(c, app_dir))
    if publishes and not any_branch and app.get('branch'):
        _fetch(app_dir, str(app['branch']))
        if git(app_dir, 'merge-base', '--is-ancestor', f"origin/{app['branch']}", 'HEAD').code:
            raise Throw(f"{app_dir} ('{branch}') lacks origin/{app['branch']} (app.branch): the lane app would miss merged fixes. Switch it, or build a worktree with -AppDir <wt> -Shared (-AnyBranch overrides)")
    commit = git_out(app_dir, 'rev-parse', '--short', 'HEAD')
    say(f"Building {app.get('kind') if cmd else task} from {branch} @ {commit}{f' (+{dirty} uncommitted changes)' if dirty else ''} ...")

    log = osp.join(c['out'], f'build-{time.strftime("%Y%m%d-%H%M%S")}-{os.getpid()}.log')   # one per run: two builds at once
    for old in glob.glob(osp.join(c['out'], 'build*.log')):
        with contextlib.suppress(OSError):
            if time.time() - osp.getmtime(old) > 7 * 86400:
                os.remove(old)
    t0, t0d = time.time() - 1, datetime.datetime.now()   # 1 s slack: file times round down on some file systems
    if cmd:
        # -Local: the cleartext overlay is a Gradle init script; a non-Gradle build gets app.localBuildCmd or is refused
        if local:
            if not str(app.get('localBuildCmd') or '').strip():
                raise Throw(f"build -Local: app.kind {app.get('kind')} / app.buildCmd builds without the cleartext overlay: set swarm.config.json app.localBuildCmd (a build that allows http to the local env)")
            cmd = str(app['localBuildCmd'])
        line = (cmd.replace('{gw}', gw if IS_WIN else './' + gw).replace('{scheme}', str(app.get('scheme') or ''))   # localBuildCmd too
                .replace('{tfm}', str(app.get('tfm') or 'net9.0-android')))
        rc = _gate_run(app_dir, f'{line} {build_args} > "{log}" 2>&1')
        if rc:
            say(*(read_text(log) or '').splitlines()[-15:])
            raise Throw(f'build failed (exit {rc}) - see {log}')
        apk = _newest(glob.glob(osp.join(app_dir, str(app.get('artifact') or ''))), t0, dirs=c['kind'] == 'ios')
        if not apk:
            raise Throw(f"this build left no app.artifact {app.get('artifact')} under {app_dir}")
    else:
        apk = _gradle(c, app_dir, android, gw, task, build_args, java_home, local, log, t0)
    _publish(c, apk, app_dir, task, branch, commit, dirty, local, shared, t0d)
    return 0


def _publish(c, apk, app_dir, task, branch, commit, dirty, local, shared, t0d):
    """Copy the APK (ios: the .app folder) into apk/ (a peer with the same bytes: a link, not a second 100 MB write) and stamp it."""
    apk_dir, x = c['apkDir'], osp.splitext(c['appFile'])[1]
    meta = {'branch': branch, 'commit': commit, 'appDir': app_dir, 'built': now_s()}
    took = f'Done in {round((datetime.datetime.now() - t0d).total_seconds() / 60)} min:'
    peers = [p for p in glob.glob(osp.join(apk_dir, f'*{x}')) if osp.isfile(p)]

    def put(to):
        dst = osp.join(apk_dir, to)
        if osp.isdir(apk):   # a .app bundle: replaced by a copy
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(apk, dst, symlinks=True)
        else:
            copy_file(apk, dst, peers=peers)
    safe = re.sub(r'[^\w.-]', '_', branch)
    mb = round(osp.getsize(apk) / (1 << 20)) if osp.isfile(apk) else 0
    if local:   # never the shared APK; app-local.apk only from the env's code: origin/<app.branch> or a lane branch
        own = f'app-local-{safe}-{commit}{x}'
        put(own)
        why = ''
        if dirty:
            why = f'{dirty} uncommitted change(s)'
        elif not branch.startswith('localenv/') and not branch.startswith('lane/') and c['app'].get('branch'):
            ab = str(c['app']['branch'])
            _fetch(app_dir, ab)
            if git_out(app_dir, 'rev-parse', 'HEAD') != git_out(app_dir, 'rev-parse', f'origin/{ab}'):
                why = f'{branch} is not origin/{ab} HEAD'
        if why:
            say(f'{took} {osp.join(apk_dir, own)} only (side APK, app-local{x} kept: {why}); use it: acquire -Apk {osp.join(apk_dir, own)}')
            return
        put(f'app-local{x}')
        write_atomic(osp.join(apk_dir, 'app-local.json'), dumps({**meta, 'local': True}))
        say(f"{took} {osp.join(apk_dir, 'app-local' + x)} ({branch} @ {commit}); use it: acquire -Apk local")
        return
    name = 'app' if task == c['app'].get('buildTask') else 'app-' + re.sub('^assemble', '', task, flags=re.I).lower()
    # only the configured checkout replaces app.apk
    norm = lambda p: osp.realpath(p).rstrip('\\/').lower()   # -ne in the old script: case-insensitive
    if dirty or norm(app_dir) != norm(str(c['app'].get('appDir') or '')) and not shared:
        own = f"{name}-{safe}-{commit}{'-changed' if dirty else ''}{x}"
        put(own)
        say(f'{took} apk\\{own} ({mb} MB, {branch} @ {commit})', *([f'{name}{x} kept: {dirty} uncommitted change(s) in {app_dir}, no commit names this code; commit or move them away, then build again'] if dirty else []),
            f'Side build, NOT published: install it on YOUR phone only (phoney.py install -Apk <it> -Serials <serial>{'' if dirty else '; -Shared publishes'})')
        return
    put(f'{name}{x}')
    put(f'{name}-{commit}{x}')
    if name == 'app':   # stamp: what the lanes run
        write_atomic(osp.join(apk_dir, 'app.json'), dumps(meta))
    say(f'{took} {osp.join(apk_dir, name + x)} ({mb} MB, {branch} @ {commit})')
