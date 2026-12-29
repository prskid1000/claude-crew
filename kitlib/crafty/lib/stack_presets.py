"""Stack presets (lib/stack_presets.py): crafty stack's detectors. core (Maven, Gradle, Angular, Node, Python) always first, then
presets (Android Gradle, .NET SDK / legacy MSBuild, Go, Rust, CMake, Make; stack.presets names which run). detect(a): a = {dir, commands
(filled in place), deps} -> the stack name or None. A local module registers more with adapters.register('stack', <name>, {'detect': fn}).
Usage: import from crafty.lib.stack (no CLI). Exit codes: none (library).
Sections: L18-134 helpers · L137-262 core · L265-341 presets"""
import fnmatch, json, os, re, shutil, subprocess, sys
import os.path as osp

from _kit import adapters
from _kit.config import setting, vocab
from _kit.paths import KIT_DIR, KITLIB, walk_up
from _kit.jsonio import read_json
from _kit.proc import python_exe

WIN = sys.platform == 'win32'


# ---- helpers: wrapper lookup, text read, package-manager detection, and tool command helpers
def tsc_no_output():
    """vocab.json tscNoOutput: the tsc flag that skips emitting (unset: no typecheck command); the gate's typecheck kind uses it too."""
    return str(vocab().get('tscNoOutput') or '')


def wrapper(d, name, win_ext, fallback):
    """Resolve local wrapper binary under d (handling Windows extension variants) or return fallback."""
    if WIN:
        if osp.exists(osp.join(d, f'{name}.{win_ext}')):
            return f'.\\{name}.{win_ext}'
    elif osp.exists(osp.join(d, name)):
        return f'./{name}'
    return fallback


def _files(d):
    try:
        return [n for n in os.listdir(d) if osp.isfile(osp.join(d, n))]
    except OSError:
        return []


def has(d, *patterns):
    """A file in d (not below) matches a wildcard (case-insensitive, like Get-ChildItem -Filter on Windows)."""
    names = [n.lower() for n in _files(d)]
    return any(fnmatch.filter(names, p.lower()) for p in patterns)


def find_below(d, depth, names=None, exts=None, limit=0):
    """Get-ChildItem -Recurse -Depth <depth> -Include: files named / ending so, d and up to depth folders below."""
    out, base = [], d.rstrip('\\/').count(os.sep)
    for root, dirs, files in os.walk(d):
        if root.rstrip('\\/').count(os.sep) - base >= depth:
            dirs[:] = []
        for f in files:
            fl = f.lower()
            if (names and fl in names) or (exts and fl.endswith(exts)):
                out.append(osp.join(root, f))
                if limit and len(out) >= limit:
                    return out
    return out


def read_text(f):
    """Read UTF-8 file text with error replacement, returning '' on OSError."""
    try:
        with open(f, encoding='utf-8', errors='replace') as h:
            return h.read()
    except OSError:
        return ''


def node_pm(d):
    """Detect package manager command ('npm', 'yarn', 'pnpm', or 'bun') for JS project directory d."""
    from _kit.proc import run_exe
    top = run_exe('git', ['-C', d, 'rev-parse', '--show-toplevel'], timeout=20).out.strip()   # param-ok: hang bound
    for x in walk_up(d, top or d):   # no git root: d alone
        if osp.exists(osp.join(x, 'pnpm-lock.yaml')):
            return 'pnpm'
        if osp.exists(osp.join(x, 'yarn.lock')):
            return 'yarn'
        if osp.exists(osp.join(x, 'bun.lockb')) or osp.exists(osp.join(x, 'bun.lock')):
            return 'bun'
        if osp.exists(osp.join(x, 'package-lock.json')):
            break
    return 'npm'


def node_run(pm, script, arg_text):
    """Format package manager run invocation for script and optional argument string."""
    a = f' {arg_text}' if arg_text else ''
    if pm == 'npm':
        return f"npm {'run ' if script != 'test' else ''}{script}{' --' + a if a else ''}"
    return f'yarn {script}{a}' if pm == 'yarn' else f'{pm} run {script}{a}'


def ts_project(d):
    """A references-only tsconfig.json type-checks nothing."""
    t = read_text(osp.join(d, 'tsconfig.json'))
    if osp.exists(osp.join(d, 'tsconfig.app.json')) and re.search(r'"references"\s*:\s*\[\s*\{', t) and re.search(r'"files"\s*:\s*\[\s*\]', t):
        return 'tsconfig.app.json'
    return None


def node_spec_cmd():
    """tests.fallbackRunner (TS, no runner): unset / none = no test step, spec = spec.py, else a command with {tests}."""
    f = str(setting('tests.fallbackRunner', '') or '').strip()
    if not f or f == 'none':
        return None
    return f'"{python_exe()}" -X utf8 "{osp.join(KIT_DIR, "kitlib", "crafty", "spec.py")}" {{tests}}' if f == 'spec' else f   # never a python.bat shim


def test_runners():
    """kit.local.json tests.runners, else vocab.json testRunners [{name, deps, files, cmd, wholeSuiteRx, specGlobs, ignore}]."""
    r = setting('tests.runners', None)
    return [x for x in (r if r else vocab().get('testRunners') or []) if x]


def node_tools(d):
    """List installed build/test dependencies declared in d/package.json."""
    pkg = read_json(osp.join(d, 'package.json'), {}) or {}
    deps = [k for s in ('dependencies', 'devDependencies') for k in (pkg.get(s) or {})]
    scripts = list((pkg.get('scripts') or {}).keys())
    jest_cfg = next((f for f in ('jest-unit.config.json', 'jest.config.js', 'jest.config.ts', 'jest.config.json', 'jest.config.cjs', 'jest.config.mjs')   # ref-ok: a product repo's jest config name
                     if osp.exists(osp.join(d, f))), None)
    e2e = next((r.get('cmd') for r in test_runners() if any(x and x in deps for x in r.get('deps') or []) or (r.get('files') and has(d, *r['files']))), None)
    return {'deps': deps, 'scripts': scripts, 'ts': osp.exists(osp.join(d, 'tsconfig.json')), 'jest': 'jest' in deps or bool(jest_cfg), 'jest_cfg': jest_cfg,
            'vitest': 'vitest' in deps, 'eslint': 'eslint' in deps or has(d, 'eslint.config.*', '.eslintrc*'), 'e2e': e2e}


def jest_cmd(n):
    return 'npx jest ' + (f"--config {n['jest_cfg']} " if n['jest_cfg'] else '') + '{tests} --no-watchman --forceExit'


def _android(d):
    return bool(find_below(d, 3, names={'androidmanifest.xml'}, limit=1))


# ---- core: Maven, Gradle (not Android), Angular, Node, Python
def detect_core(a, _verb='detect'):
    """Detect a core stack (Maven, Gradle (not Android), Angular, Node, Python) and fill commands / deps."""
    d, c, s = a['dir'], a['commands'], None
    if osp.exists(osp.join(d, 'pom.xml')):
        s = 'java-maven'
        mvn = wrapper(d, 'mvnw', 'cmd', 'mvn')
        # build.mavenOffline true: -o (no repo lock fights between parallel builds)
        off = '-o ' if re.match(r'^(true|1|yes)$', str(setting('build.mavenOffline', False)), re.I) and osp.isdir(osp.join(osp.expanduser('~'), '.m2', 'repository')) else ''
        c['compile'] = f'{mvn} {off}-q compile'
        c['test'] = f'{mvn} {off}-q test -Dtest={{tests}} -DfailIfNoTests=false -Dsurefire.failIfNoSpecifiedTests=false'
        c['build'] = f'{mvn} {off}-q package -DskipTests'
        if re.search('spring-boot', read_text(osp.join(d, 'pom.xml')), re.I):
            c['build'] += ' -Dspring-boot.repackage.skip=true'
            c['run'] = f'{mvn} {off}spring-boot:run'
    elif has(d, 'build.gradle', 'build.gradle.kts', 'settings.gradle*'):
        if _android(d):   # Android: the presets adapter names it
            return None
        gw = wrapper(d, 'gradlew', 'bat', 'gradle')
        s = 'gradle'
        c['compile'] = f'{gw} classes -q'
        c['test'] = f'{gw} test --tests {{tests}}'
        c['build'] = f'{gw} assemble'
        txt = ' '.join(read_text(osp.join(d, n)) for n in _files(d) if fnmatch.fnmatch(n.lower(), 'build.gradle*'))
        c['run'] = f'{gw} bootRun' if re.search(r'org\.springframework\.boot', txt, re.I) else f'{gw} run'
    elif osp.exists(osp.join(d, 'angular.json')):
        s, n = 'angular', node_tools(d)
        a['deps'] = ['node_modules']
        tsc = 'tsconfig.app.json' if osp.exists(osp.join(d, 'tsconfig.app.json')) else 'tsconfig.json'
        if tsc_no_output():
            c['typecheck'] = f'npx tsc -p {tsc} {tsc_no_output()}'
        c['build'] = 'npx ng build --configuration production'
        ng_test = None
        try:
            with open(osp.join(d, 'angular.json'), encoding='utf-8-sig') as h:
                aj = json.load(h)
            projs = list((aj.get('projects') or {}).values())
            bt = next((b for b in ((p.get('architect') or {}).get('build') or (p.get('targets') or {}).get('build') for p in projs) if b), None)
            if bt and 'production' not in (bt.get('configurations') or {}):
                c['build'] = 'npx ng build'
            t = next((x for x in ((p.get('architect') or {}).get('test') or (p.get('targets') or {}).get('test') for p in projs) if x), None)
            if t:
                ng_test = str(t.get('builder') or '')
        except Exception:
            ng_test = 'karma'
        if ng_test and re.search('karma', ng_test, re.I):
            c['test'] = 'npx ng test --watch=false --browsers=ChromeHeadless --include {tests}'
        elif ng_test:
            c['test'] = 'npx ng test --watch=false --include {tests}'
        else:
            c['test'] = node_spec_cmd()
        if n['jest'] and not re.search('jest', ng_test or '', re.I) and (n['jest_cfg'] or not re.search('karma', ng_test or '', re.I)):   # its specs import jest: ng / node-spec cannot run them
            c['test'] = jest_cmd(n)
        if n['eslint']:
            c['lint'] = 'npx eslint {files}'
        c['e2e'] = n['e2e']
        c['run'] = 'npx ng serve --host 127.0.0.1 --port {port}'   # localhost = ::1 on Windows: envy's IPv4 check never saw it up
    elif osp.exists(osp.join(d, 'package.json')):
        n = node_tools(d)
        a['deps'] = ['node_modules']
        dp = n['deps']
        s = 'react-native' if 'react-native' in dp else 'node-next' if 'next' in dp else 'node-react' if 'react' in dp else 'node'
        pm = node_pm(d)
        if n['ts'] and tsc_no_output():
            tp = ts_project(d)
            c['typecheck'] = f'npx tsc -p {tp} {tsc_no_output()}' if tp else f'npx tsc {tsc_no_output()}'
        if n['vitest']:
            c['test'] = 'npx vitest run {tests}'
        elif n['jest']:
            c['test'] = jest_cmd(n)
        elif 'test' in n['scripts']:
            c['test'] = node_run(pm, 'test', '{tests}')
        elif n['ts'] and s != 'react-native':
            c['test'] = node_spec_cmd()
        if n['eslint']:
            c['lint'] = 'npx eslint {files}'
        c['e2e'] = n['e2e']
        if s != 'react-native' and 'build' in n['scripts']:
            c['build'] = node_run(pm, 'build', '')
        agw = wrapper(osp.join(d, 'android'), 'gradlew', 'bat', None)
        if s == 'react-native' and agw:
            c['build'] = f'cd android && {agw} assembleRelease'
        if s == 'react-native':
            c['run'] = 'npx expo start --port {port}' if 'expo' in dp else 'npx react-native start --port {port}'
        else:
            c['run'] = node_run(pm, 'dev', '') if 'dev' in n['scripts'] else node_run(pm, 'start', '') if 'start' in n['scripts'] else None
    elif has(d, 'pyproject.toml', 'requirements*.txt', 'setup.py', 'Pipfile'):
        s = 'python'
        a['deps'] = ['.venv']
        if WIN and osp.exists(osp.join(d, '.venv', 'Scripts', 'python.exe')):
            py = '.venv\\Scripts\\python.exe'
        elif not WIN and osp.exists(osp.join(d, '.venv', 'bin', 'python')):
            py = '.venv/bin/python'
        else:
            py = 'python' if WIN or not shutil.which('python3') else 'python3'
        c['compile'] = (f'{py} -m compileall -q -x "[\\\\/](\\.venv|venv|node_modules|\\.git)[\\\\/]" {{files}}'   # + undefined names: a NameError compileall misses
                        f' && {py} "{osp.join(KITLIB, "crafty", "lib", "py_names.py")}" {{files}}')
        cfg = ' '.join(read_text(osp.join(d, f)) for f in ('pyproject.toml', 'setup.cfg', 'tox.ini'))
        have = None
        exe = osp.join(d, py) if py.startswith('.venv') else shutil.which(py)
        if exe and osp.exists(exe):
            try:
                r = subprocess.run([exe, '-c', "import importlib.util as u; print(' '.join(m for m in ('ruff','flake8','pytest') if u.find_spec(m)))"],   # param-ok: hang bound
                                   capture_output=True, text=True, timeout=60)
                have = r.stdout.strip() if r.returncode == 0 else None
            except Exception:
                have = None
        ruff_cfg = has(d, 'ruff.toml', '.ruff.toml') or bool(re.search(r'\[tool\.ruff', cfg, re.I))
        flake_cfg = has(d, '.flake8') or bool(re.search(r'\[flake8\]', cfg, re.I))
        pytest_cfg = has(d, 'pytest.ini', 'conftest.py') or bool(re.search(r'\[tool\.pytest|\[pytest\]|\[tool:pytest\]', cfg, re.I))
        if have is None:
            c['lint'] = f'{py} -m flake8 {{files}}' if flake_cfg and not ruff_cfg else f'{py} -m ruff check {{files}}'
            c['test'] = f'{py} -m pytest {{tests}} -q'
        else:
            c['lint'] = (f'{py} -m ruff check {{files}}' if 'ruff' in have and (ruff_cfg or not (flake_cfg and 'flake8' in have))
                         else f'{py} -m flake8 {{files}}' if 'flake8' in have else None)
            c['test'] = f'{py} -m pytest {{tests}} -q' if 'pytest' in have or pytest_cfg else f'{py} -m unittest {{tests}}'
        if osp.exists(osp.join(d, 'manage.py')):
            c['run'] = f'{py} manage.py runserver {{port}}'
        if has(d, 'mypy.ini') or re.search(r'\[tool\.mypy\]', read_text(osp.join(d, 'pyproject.toml')), re.I):
            c['typecheck'] = f'{py} -m mypy {{files}}'
    return s


def _cap(v):
    return v[:1].upper() + v[1:] if v else v


# ---- presets: Android Gradle, .NET, Go, Rust, CMake, Make
def detect_presets(a, _verb='detect'):
    """Detect a preset stack (Android Gradle, .NET SDK / legacy MSBuild, Go, Rust, CMake, Make) and fill commands."""
    d, c, s = a['dir'], a['commands'], None
    if has(d, 'build.gradle', 'build.gradle.kts', 'settings.gradle*') and _android(d):
        gw = wrapper(d, 'gradlew', 'bat', 'gradle')
        s = 'android-gradle'
        var = str((read_json(osp.join(d, '.claude-stack.json'), {}) or {}).get('androidVariant') or '')
        if not var:   # the first flavor + Debug
            var = 'Debug'
            for bf in find_below(d, 2, names={'build.gradle', 'build.gradle.kts'}):
                m = re.search(r'productFlavors\s*\{\s*(?:create\(\s*"|register\(\s*"|maybeCreate\(\s*")?([A-Za-z]\w*)', read_text(bf), re.S | re.I)
                if m:
                    var = _cap(m.group(1)) + 'Debug'
                    break
        else:
            var = _cap(var)
        c['compile'] = f'{gw} compile{var}Sources -q'
        c['test'] = f'{gw} test{var}UnitTest --tests {{tests}}'
        c['lint'] = f'{gw} lint{var}'
        c['build'] = f'{gw} assemble{var}'
    elif has(d, '*.sln', '*.csproj', '*.fsproj', '*.vbproj'):
        projs = find_below(d, 3, exts=('.csproj', '.fsproj', '.vbproj'), limit=50)
        if any(not re.search(r'<Project\s+Sdk=', read_text(p), re.I) for p in projs):
            s = 'dotnet-msbuild'
            msb, vst = 'msbuild', 'vstest.console.exe'   # msbuild: on PATH only in a Developer prompt
            pf = os.environ.get('ProgramFiles(x86)')
            vsw = osp.join(pf, 'Microsoft Visual Studio', 'Installer', 'vswhere.exe') if WIN and pf else None
            if vsw and osp.exists(vsw):
                def find(*q):
                    try:
                        return (subprocess.run([vsw, *q], capture_output=True, text=True, timeout=60).stdout.splitlines() or [''])[0].strip()   # param-ok: hang bound
                    except Exception:
                        return ''
                if not shutil.which('msbuild'):
                    f = find('-latest', '-products', '*', '-requires', 'Microsoft.Component.MSBuild', '-find', 'MSBuild\\**\\Bin\\MSBuild.exe')
                    msb = f'"{f}"' if f else msb
                if not shutil.which('vstest.console.exe'):
                    f = find('-latest', '-products', '*', '-find', '**\\TestPlatform\\vstest.console.exe')
                    vst = f'"{f}"' if f else vst
            c['compile'] = f'{msb} "{{sln}}" /m:2 /v:q /nologo /p:Configuration=Debug'
            c['build'] = f'{msb} "{{sln}}" /m:2 /v:q /nologo /p:Configuration=Release'
            c['test'] = f'{vst} {{tests}}'
        else:
            s = 'dotnet'
            c['compile'] = 'dotnet build "{sln}" -nologo -v q -m:2'
            c['test'] = 'dotnet test "{sln}" -nologo --filter "{tests}"'
            c['format'] = 'dotnet format "{sln}" --verify-no-changes'
            c['build'] = 'dotnet build "{sln}" -nologo -v q -c Release'
            if has(d, '*.csproj', '*.fsproj'):
                c['run'] = 'dotnet run --urls http://localhost:{port}'
        sln = [osp.join(d, n) for n in _files(d) if n.lower().endswith('.sln')] or [osp.join(d, n) for n in _files(d) if osp.splitext(n)[1].lower() in ('.csproj', '.fsproj', '.vbproj')]
        if len(sln) != 1:
            print(f'WARNING: [stack] {d}: {len(sln)} .sln / project files: {{sln}} stays unresolved; check -Dir the folder of one', file=sys.stderr)
        else:
            for k in list(c):
                if c[k]:
                    c[k] = str(c[k]).replace('{sln}', sln[0])
    elif osp.exists(osp.join(d, 'go.mod')):
        s = 'go'
        c.update(compile='go build ./...', run='go run .', test='go test ./... -run "{tests}"', lint='go vet ./...', format='gofmt -l .')
    elif osp.exists(osp.join(d, 'Cargo.toml')):
        s = 'rust'
        c.update(compile='cargo check -q', test='cargo test {tests}', lint='cargo clippy -q', build='cargo build --release', run='cargo run', format='cargo fmt --check')
    elif osp.exists(osp.join(d, 'CMakeLists.txt')):
        s = 'cmake'
        c.update(compile='cmake -S . -B build && cmake --build build -j 2', test='ctest --test-dir build -R "{tests}"')
    elif osp.exists(osp.join(d, 'Makefile')):
        s = 'make'
        c['compile'] = 'make'
        if re.search(r'(?m)^test\s*:', read_text(osp.join(d, 'Makefile'))):
            c['test'] = 'make test'
    return s


adapters.register('stack', 'core', {'detect': detect_core})
adapters.register('stack', 'presets', {'detect': detect_presets})
