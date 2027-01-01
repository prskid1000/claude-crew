"""crafty gate: run heavy commands through the machine-wide memory gate.
Queue tickets, learned need per kind|project, heap caps (crafty.lib.build_heap), backfill, peak sampling, history.
Usage: crafty.py gate [-Cmd] "<command>" [-Dir <dir>] [-WaitMinutes n] [-KeepFreeGB n] [-NeedGB n [-NeedKey <param>]] [-MaxParallel n] [-Log <file>]
Exit codes: the command's code · 2 refused (whole e2e suite, a quoted part cmd.exe would run) · 3 no start in time or a STOP.
Sections: L20-83 kinds · L86-222 helpers · L225-532 run
"""
import contextlib, datetime as dt, json, math, os, os.path as osp, re, subprocess, time

from _kit import paths
from _kit.jsonio import read_json, read_text, write_atomic
from _kit.log import claim_holds
from crafty.lib import build_heap
from crafty.lib.check_stamps import cut_line
from crafty.lib.stack_presets import tsc_no_output
from _kit import clock, status

IS_WIN = os.name == 'nt'


# ---- kinds: command regex -> kind; its starting GB until 2 runs are learned: gate.kindGB.<kind>
def gate_kinds():
    """Ordered mapping of gate command kind names to detection regexes (first match wins)."""
    return {
        'emulator': r'^exit 0 #emulator',
        'android-build': r'gradlew.*\b(assemble|bundle)',
        'android-test': r'gradlew.*\btest|connectedAndroidTest|lintDebug',
        'gradle': r'gradle(w|w\.bat)?\b',
        'rn-bundle': r'export:embed|react-native bundle|expo export',
        'typecheck': r'^\s*((npx|yarn|pnpm)\s+(exec\s+)?)?(vue-)?tsc\b[^&|;]*' + re.escape(tsc_no_output()) + r'|^\s*node\s.*\bts-errors\.js\b',   # before e2e
        'cypress': r'cypress',
        'e2e': r'playwright|\b(npm|yarn|pnpm|bun)\s+(run\s+)?e2e\b',
        'docker': r'\bdocker(\.exe)?"?\s+(compose\s+(-\S+(\s+(?!-)\S+)?\s+)*)?(build|run|up|buildx\s+build)\b|\bdocker-compose(\.exe)?\s+(-\S+(\s+(?!-)\S+)?\s+)*(build|run|up)\b',
        'ng-test': r'\bng test\b|\bkarma\b',
        'web-build': r'ng build|next build|vite build|webpack|npm run build|yarn build|pnpm (run )?build|bun run build',
        'maven-test': r'^(?!.*-D(skipTests|maven\.test\.skip)\b).*\b(mvn|mvnd|mvnw(\.cmd)?)\b.*\b(test|verify|package|install)\b',
        'maven': r'\b(mvn|mvnd|mvnw(\.cmd)?)\b',
        'dotnet': r'msbuild|dotnet (build|test|publish)',
        'rust': r'cargo (build|test|clippy|check)',
        'native': r'cmake --build|\bmake\b',
        'js-test': r'jest|vitest',
        'tsc-lint': r'\btsc\b|eslint',
        'local-ai': r'video\.py"? transcribe\b',
        'python': r'pytest|mypy|ruff|compileall|-m unittest\b|\btest_\w*\.py\b',
        'go': r'go (build|test|vet)',
    }


def gate_kind(c, d=''):
    """Classify command string c into a gate kind (resolving npm/yarn/pnpm/bun script bodies from dir d)."""
    sb = ''
    m = re.match(r'^\s*(npm|yarn|pnpm|bun)\s+(run\s+)?([\w:.-]+)', c) if d else None
    if m:
        with contextlib.suppress(Exception):
            sb = str(((read_json(osp.join(d, 'package.json'), {}) or {}).get('scripts') or {}).get(m.group(3)) or '')
    if re.search(r'(?i)cypress\s+run', sb):
        return 'cypress'
    for t in (x for x in (c, sb) if x):
        for k, rx in gate_kinds().items():
            if re.search(rx, t, re.I):
                return k
    return 'other'


def has_containers(d):
    """Test-GateContainers: testcontainers in the module's build files (their RAM sits outside the process tree)."""
    fs = [osp.join(d, f) for f in ('build.gradle', 'build.gradle.kts', 'gradle/libs.versions.toml', 'pyproject.toml', 'requirements.txt',
                                   'requirements-dev.txt', 'package.json') if osp.isfile(osp.join(d, f))]
    for root, dirs, files in os.walk(d):
        dirs[:] = [] if root[len(d):].count(os.sep) >= 2 else [x for x in dirs if x not in ('node_modules', '.git', 'target', 'build')]   # per test gate: never a dependency tree
        if 'pom.xml' in files:
            fs.append(osp.join(root, 'pom.xml'))
    return any('testcontainers' in (read_text(f) or '') for f in fs)


def container_gb():
    """Get-GateContainerGB: RAM of running containers (docker stats); None when the engine is down."""
    from _kit.proc import run_exe
    r = run_exe('docker', ['stats', '--no-stream', '--format', '{{.MemUsage}}'], timeout=15)   # param-ok: hang bound
    if r.code != 0:
        return None
    u = {'B': 1, 'KIB': 1024, 'MIB': 1024 ** 2, 'GIB': 1024 ** 3, 'KB': 1e3, 'MB': 1e6, 'GB': 1e9}
    s = sum(float(m.group(1)) * u[m.group(2).upper()] for m in (re.match(r'^\s*([\d.]+)\s*([KMG]i?B|B)\b', l, re.I) for l in str(r.out).splitlines()) if m)
    return s / 1024 ** 3


# ---- helpers: stop, history, queue, state
def stop_of(agent, d):
    """the open stop that covers a live board agent (by name or a worktree holding d)."""
    from _kit import leases, stops
    ps = stops.open_holds()
    if not ps:
        return None
    full = osp.abspath(d).rstrip('\\/') if d else ''
    me = next((b for b in status.read_json_files(paths.kit_path('board')) if b.get('status') != 'left' and (b.get('agent') == agent or (full and any(
        claim_holds(w, full) for w in b.get('worktrees') or [])))), None)
    if not me:
        return None
    return next((p for p in ps if leases.pause_covers(p, me.get('run'), me.get('agent'))), None)


def hist_cmd(cmd, d):
    """Get-GateHistCmd: relative (worktree paths differ per agent), 120 chars."""
    c, full = cmd, osp.abspath(d).rstrip('\\/')
    for x in dict.fromkeys([full, full.replace('\\', '/')]):
        c = re.sub(re.escape(x) + r'''(?=[\\/\s"']|$)''', '.', c, flags=re.I)
    return c[:120]


def add_mem_sample(free):
    """one line a minute at most."""
    with contextlib.suppress(Exception):
        f = paths.kit_path('mem-samples', create=True)
        if not osp.exists(f) or time.time() - osp.getmtime(f) >= 60:
            with open(f, 'a', encoding='utf-8') as h:
                h.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{round(free, 1)}\n")


def median_sec(secs):
    s = sorted(secs)
    return -1 if len(s) < 2 else s[len(s) // 2]


def small_build(need, med):
    return 0 <= med <= 120 and need <= 2


def need_estimate(default, peaks, total_gb, same=()):
    if len(peaks) < 2:
        return default
    from _kit.params import num
    top = build_heap.top_peak(peaks, same)
    return round(min(total_gb * num('gate.needMaxShare'), max(num('gate.needMinGB'), top * num('gate.needMargin'))), 1)


def backfill_mode(head_need, head_waited, need, room, small, small_running):
    """Get-BackfillMode: '' | 'backfill' (head does not fit yet) | 'small' (head waited gate.longWaitMinutes: one small build at a time)."""
    if head_need <= room or need > room:
        return ''
    from _kit.params import num
    if head_waited < num('gate.longWaitMinutes'):
        return 'backfill'
    return 'small' if small and small_running == 0 else ''


def top_users(snap):
    by, procs = {}, (snap or {}).get('procs') or {}
    for pid, n in ((snap or {}).get('names') or {}).items():
        by[n] = by.get(n, 0) + float(procs.get(pid) or 0) / 1024 ** 3
    return ', '.join(f'{n} {gb:,.1f} GB' for n, gb in sorted(by.items(), key=lambda x: -x[1])[:5])


# text bash and cmd.exe read alike, an allow list (reviews walked nine quoting forms past a list of what to refuse); _WORDS: shell words and || .. && cmd.exe reads its own way
_ALIKE = re.compile(r"""(?:[^'"`\\#$^;\n]|;(?=\s|$)|"(?:[^"`\\$\n]|\\(?!["`$])|\$(?![\w@*#!$({\[-]))*"|'[^'";&|<>^\n]*'|\\\\|\\(?![\\'"`;&|<>#$\n])|\$(?!['"\w@*#!$({\[-])|(?<=[^\s;&|()<>])#)*""")
_WORDS = re.compile(r"""(?:^|[;&|(])\s*(?::|(?:!|coproc|time(?!\s+/)|\{|\[\[|do|then|else|case|while|until|function|export|unset|exec|eval|source|\.|trap|command|builtin|set(?=\s+[-+])|mkdir(?=\s+-))(?=\s)|[A-Za-z_]\w*\+?=|cd\s*(?=[;&|)]|$)|(?:cd|pushd)\s+(?:'|"?(?:/(?![dD]\s)|~|-)|[^;&|]*(?<![<>])&(?!&)\s*\S)|\(\(|[^\s;&|()<>]+\s*\(\s*\))|\|\|[^;]*&&|[<>]\(|[<>]&?\s*(?:'|"?[/~])"""
                    r"""|\((?:.*?[\s;&|(])?(?:cd|pushd)\s.*\)[^;&|]*(?:(?:;|(?<![<>])&)\s*\S|\|\|)""")   # the last: cmd.exe keeps a cd made inside ( )


def cmd_escapes(c):
    """The rest of a command from where cmd.exe may read it other than the caller's shell, so quoted text could run on this machine; '' = alike, or nothing there to split it."""
    if not ('\n' in c or c.count('"') % 2 or re.search('[;&|<>^]', c)):
        return ''
    if rest := c[_ALIKE.match(c).end():]:
        return rest
    m = _WORDS.search(re.sub(r'"[^"]*"|\'[^\']*\'', lambda q: q.group()[:2].ljust(len(q.group()), 'Q'), c))   # its start stays: cd "$T"
    return c[m.start():] if m else ''


def cmd_separators(c):
    """ConvertTo-CmdSeparators: cmd.exe has no ';' -> ' & ' outside quotes; its cd changes the drive only with /d."""
    c = re.sub(r"""\"[^"]*"|'[^']*'|((?:^|[;&|(])\s*cd\s+)(?="?[A-Za-z]:)""", lambda m: m[1] + '/d ' if m[1] else m[0], c)
    out, in_q, i = [], False, 0
    while i < len(c):
        ch = c[i]
        if ch == '"':
            in_q = not in_q
        elif not in_q and ch == ';' and (i + 1 >= len(c) or c[i + 1].isspace()):
            while i + 1 < len(c) and c[i + 1].isspace():
                i += 1
            head = ''.join(out).rstrip()
            out = [head] + ([' & '] if i + 1 < len(c) and head else [])
            i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def rewrite_cmd(cmd):
    """Runner tweaks: ./gradlew, mvnd, --maxWorkers=2, pytest -n 2."""
    cmd = re.sub(r'(^|&&\s*|&\s*|\|\|\s*)(?<!\.[\\/])(gradlew(\.bat)?|mvnw(\.cmd)?)(?=\s|$)', lambda m: m.group(1) + ('.\\' if IS_WIN else './') + m.group(2), cmd)
    from _kit.proc import which
    if re.match(r'^(\.[\\/]mvnw(\.cmd)?|mvn)\s', cmd) and which('mvnd'):
        cmd = re.sub(r'^(\.[\\/]mvnw(\.cmd)?|mvn)\s', 'mvnd ', cmd)

    def wk(rx):
        return re.sub(rx, lambda m: m.group(0) + ' --maxWorkers=2', cmd, count=1) if re.search(rx, cmd) else f'{cmd} --maxWorkers=2'
    if re.search(r'(?<![\w.-])jest(?=["\s]|$)', cmd) and not re.search(r'maxWorkers|runInBand|\s-i(\s|$)', cmd):
        cmd = wk(r'(?<![\w./-])jest(?=\s|$)')
    if re.search(r'\bvitest\b', cmd) and not re.search(r'maxWorkers|maxThreads', cmd):
        cmd = wk(r'(?<![\w./-])vitest(\s+(run|watch))?(?=\s|$)')
    if re.search(r'\bpytest\b', cmd) and re.search(r'\s-n\s+auto', cmd):
        cmd = re.sub(r'\s-n\s+auto', ' -n 2', cmd)
    return cmd


def _say(s):
    print(s, flush=True)


@contextlib.contextmanager
def _mutex(G, timeout=60):
    """Lock-Gate: the machine-wide gate mutex -> True held, False not taken within timeout (an abandoned one is ours)."""
    cm = G.gate_mutex(timeout)
    try:
        cm.__enter__()
    except TimeoutError:
        yield False
        return
    try:
        yield True
    finally:
        cm.__exit__(None, None, None)


# ---- run: queue, start, sample, learn
def recent_starts(events):
    """owner -> builds of the last half hour that count for its place in the queue: a run over within a minute does not."""
    out = {}
    for x in events:
        o = x.get('owner')
        if x.get('event') == 'start':
            out[o] = out.get(o, 0) + 1
        elif x.get('event') == 'end' and (x.get('sec') or 0) < 60 and out.get(o):
            out[o] -= 1
    return out


def gate(cmd, *, dir='', wait_minutes: int = -1, keep_free_gb: float = -1.0, need_gb: float = 0.0, need_key='', max_parallel: int = 0, log=''):
    """Invoke-Gate."""
    from _kit import gate as G, log as klog, leases, os_, params
    from _kit.proc import git_out, pid_alive, pid_start
    d = dir or os.getcwd()
    log = osp.abspath(osp.join(d, log)) if log else ''   # where the command, run in d, writes it
    wait_learned = wait_minutes < 0
    if wait_learned:
        wait_minutes = params.num('gate.waitMinutes')
    keep_cfg = keep_free_gb < 0
    if keep_cfg:
        keep_free_gb = G.keep_free_gb()
    os.environ['DOTNET_CLI_TELEMETRY_OPTOUT'] = '1'
    if not os.environ.get('CYPRESS_coverage') and re.search(r'\bcypress\b', cmd) and not re.search(r'nyc|check-coverage|coverage:', cmd):
        os.environ['CYPRESS_coverage'] = 'false'   # owner 2026-12-01: agents' Cypress runs write no coverage/
    from crafty.lib.stack_presets import test_runners
    if any(r.get('wholeSuiteRx') and re.search(r['wholeSuiteRx'], cmd) for r in test_runners() if isinstance(r, dict)) and os.environ.get('KIT_E2E_ALL') != '1':
        _say(f'[gate] refused: {cut_line(cmd)} runs the whole e2e suite: use crafty.py check -Dir <module> -Step e2e (the diff\'s specs; whole suite: -AllTests on the owner\'s word)')
        return 2
    if IS_WIN:
        # 2026-12-24: the sed of a docker run ... sh -c '...; find ...' ran in the live kit
        cmd = cmd.strip()
        if inner := cmd_escapes(cmd):
            _say(f'[gate] refused: cmd.exe may run or drop part of this, read otherwise than your shell does: {cut_line(inner)}: '
                 'Write the quoted part to a .sh file and run it (docker run ... sh /<mount>/x.sh), a python -c text to a .py file, or -Cmd "bash <file>" -NeedGB <n>')
            if log:   # an older run's log is no result of this one
                with contextlib.suppress(OSError):
                    os.remove(log)
            return 2
        semi = cmd_separators(cmd)
        if semi != cmd:
            _say(f"[gate] for cmd.exe: running {cut_line(semi)}")
            cmd = semi
    cmd = rewrite_cmd(cmd)

    ledger = G.gate_ledger()
    os.makedirs(ledger, exist_ok=True)
    hist_file = osp.join(ledger, 'history.json')
    kind = gate_kind(cmd, d)
    gk = kind if kind in gate_kinds() else 'other'
    default = build_heap.kind_gb(gk)
    ctr = kind == 'docker' or ((re.search(r'test|cypress|e2e|dotnet|^go$', kind) or (kind == 'python' and re.search(r'pytest|unittest|\btest_', cmd))) and has_containers(d))
    if ctr and kind != 'docker':
        default += 2   # until learned: a DB + a search engine
    project = osp.basename(osp.abspath(d))
    top = git_out(d, 'rev-parse', '--show-toplevel')
    repo_name = ''
    if top:
        first = (git_out(d, 'worktree', 'list', '--porcelain').splitlines() or [''])[0]
        main = re.sub(r'^worktree\s+', '', first)
        repo_name = osp.basename(main) if main else osp.basename(top)
        rel = osp.relpath(osp.abspath(d), osp.abspath(top)).replace('\\', '/')
        project = repo_name if rel == '.' else f'{repo_name}/{rel}'
    from _kit import host
    for k, v in (host.repo_conf(repo_name, 'env') or {}).items():   # repos[].env; a value the caller set stays
        os.environ.setdefault(k, str(v))
    hist_key = f'{kind}|{project}'
    hist = read_json(hist_file, {}) or {}
    samples = [x for x in hist.get(hist_key) or [] if x]
    if kind == 'cypress' and len(samples) < 2:
        samples += [x for x in hist.get(f'e2e|{project}') or [] if x and 'cypress' in str(x.get('cmd'))]
    peaks = [float(x.get('gb') or 0) for x in samples]
    secs = sorted(float(x.get('sec') or 0) for x in samples)
    kind_secs = secs if len(secs) >= 2 else [float(x['sec']) for k, v in hist.items() if k.startswith(f'{kind}|') for x in v or [] if x and x.get('sec') is not None]
    med = median_sec(kind_secs)
    total = float((G.sys_mem() or {}).get('TotalGB') or 0)
    me = hist_cmd(cmd, d)   # before set_gate_heap edits cmd
    same = [float(x.get('gb') or 0) for x in samples if x.get('cmd') == me]
    estimate = need_estimate(default, peaks, total, same)
    need = need_gb if need_gb > 0 else min(total * params.num('gate.needMaxShare'), params.num('gate.needGB', estimate, hist_key))

    heap = heap_floor = 0
    heap_tool = None
    h = build_heap.gate_heap(kind, peaks, need_gb, need, same)
    if h:
        heap, heap_floor, need, heap_tool = h['heap'], h['floor'], h['need'], h['tool']

    owner_root = osp.basename(top) if top else osp.basename(osp.abspath(d))
    from crafty.lib import wt_pool
    owner = os_.agent_id() or wt_pool.build_owner(owner_root, repo_name if top else '', top)
    with contextlib.suppress(ImportError):
        from crafty.lib.supervise_report import show_gate_inbox
        show_gate_inbox(owner)
    heap_base = heap
    queue_dir = osp.join(ledger, 'queue')
    os.makedirs(queue_dir, exist_ok=True)
    pid = os.getpid()
    my_ticket = osp.join(queue_dir, f'{pid}.json')
    gtk = G.gate_ticket(kind, cmd, med)
    my_start = pid_start(pid)

    def write_ticket():
        write_atomic(my_ticket, json.dumps({'pid': pid, 'start': my_start, 'owner': owner, 'kind': kind, 'need': need, 'dir': d, **gtk}, separators=(',', ':')))

    def get_queue():
        q = []
        for f in sorted(os.listdir(queue_dir)):
            if not f.endswith('.json'):
                continue
            t = read_json(osp.join(queue_dir, f))
            if not isinstance(t, dict):
                continue
            if not pid_alive(int(t.get('pid') or 0), t.get('start')):   # gone, or a pid reused after a reboot
                with contextlib.suppress(OSError):
                    os.remove(osp.join(queue_dir, f))
                continue
            q.append(t)
        recent = recent_starts(klog.read_log(['builds'], clock.now(naive=True) - dt.timedelta(minutes=30)))   # param-ok: recent-build lookback
        return list(G.gate_order(q, recent, clock.now(naive=True)))

    def get_state():
        snap = os_.proc_snap()
        promised, running, backfills = 0.0, 0, 0
        for f in os.listdir(ledger):
            if not f.endswith('.json') or f == 'history.json':
                continue
            e = read_json(osp.join(ledger, f))
            if not isinstance(e, dict):
                continue
            if int(e.get('pid') or 0) not in snap['procs'] or not pid_alive(int(e['pid']), e.get('start')):
                with contextlib.suppress(OSError):
                    os.remove(osp.join(ledger, f))
                continue
            running += 1
            backfills += 1 if e.get('backfill') else 0
            promised += max(0.0, float(e.get('need') or 0) - os_.tree_gb(int(e['pid']), snap))
        mem = G.sys_mem() or {}
        return {'avail': G.gate_avail_gb(mem, keep_free_gb), 'ram': G.ram_avail_gb(mem), 'mem': mem, 'total': float(mem.get('TotalGB') or 0), 'promised': round(promised, 1), 'running': running, 'backfills': backfills, 'snap': snap}

    deadline, queued_at = time.time() + wait_minutes * 60, time.time()
    learned = f' (learned from {len(peaks)} runs)' if need_gb <= 0 and len(peaks) >= 2 else ''
    usual = f' usually ~{math.ceil(median_sec(secs) / 60)} min,' if len(secs) >= 2 else ''
    _say(f'[gate] {kind} needs ~{need} GB{learned},{usual} keep {keep_free_gb} GB free: {cut_line(cmd)}')   # a touched-spec list made an 11k-char line
    proc = entry = None
    waits, small_fill, reserved, wait_sec, build_lease = 0, False, need, 0, None
    since = clock.parse(gtk.get('since'), naive=True) or clock.now(naive=True)
    write_ticket()
    try:
        while time.time() < deadline:   # write-ok: the ticket is rewritten only when the heap changes
            pz = stop_of(owner, d)
            if pz:
                _say(f"[gate] STOP ({pz.get('reason')}): not started; this step is not done: end your turn, status stopped")
                return 3
            with _mutex(G) as got:
                if not got:
                    continue
                if keep_cfg:
                    keep_free_gb = G.keep_free_gb()
                s = get_state()
                queue = get_queue()
                if heap_base > 0 and need_gb <= 0 and len(queue) >= 2:
                    share = math.floor((s['avail'] - s['promised'] - keep_free_gb) / len(queue) - 0.5)
                    h2 = min(heap_base, max(heap_floor, share))
                    if h2 != heap:
                        _say(f'[gate] {len(queue)} builds queued, ~{share} GB each: heap {heap} GB -> {h2} GB (floor {heap_floor}, ceiling {heap_base})')
                        if len(peaks) < 2:
                            need = h2 + 0.5
                        heap = h2
                        write_ticket()
                left = s['avail'] - s['promised'] - need
                pids = [int(x.get('pid') or 0) for x in queue]
                pos = pids.index(pid) if pid in pids else -1
                head = queue[0] if queue else None
                my_turn = pos <= 0
                small_fill = False
                if not my_turn and head:
                    room = s['avail'] - s['promised'] - keep_free_gb
                    head_waited = (clock.now(naive=True) - (clock.parse(head.get('since'), naive=True) or clock.now(naive=True))).total_seconds() / 60
                    mode = backfill_mode(float(head.get('need') or 0), head_waited, need, room, small_build(need, med), s['backfills'])
                    if mode == 'backfill':
                        my_turn = True
                        _say(f"[gate] backfilling ahead of {head.get('owner')} (its {head.get('need')} GB doesn't fit yet)")
                    elif mode == 'small':
                        my_turn = small_fill = True
                        _say(f"[gate] small build (~{int(med)} s, {need} GB) backfilling ahead of {head.get('owner')} (waited {int(head_waited)} min, needs {head.get('need')} GB)")
                dh = G.disk_hold()
                if not my_turn:
                    waits += 1
                    add_mem_sample(s['ram'])
                    if waits % 3 == 1:
                        _say(f"[gate] queued #{pos + 1} of {len(queue)} (owner {owner}); next: {head.get('owner')} {head.get('kind')}; ~{G.gate_ahead(queue, pos)} min ahead"
                             + (f'; {G.hold_text(dh)}' if dh else ''))
                else:
                    if heap > 0 and left < keep_free_gb and need_gb <= 0:
                        room = math.floor(s['avail'] - s['promised'] - keep_free_gb - 0.5)
                        if heap_floor <= room < heap:
                            _say(f'[gate] memory tight: heap {heap} GB -> {room} GB')
                            need = max(heap_floor + 0.5, min(need, room + 0.5))
                            heap = room
                            left = s['avail'] - s['promised'] - need
                    waited = (clock.now(naive=True) - since).total_seconds()
                    if not dh and G.commit_ok(s['mem'], need + s['promised'], keep_free_gb) and G.gate_start_ok(left, keep_free_gb, waited / 60, s['total']) and (max_parallel <= 0 or s['running'] < max_parallel):
                        if heap > 0:
                            cmd = build_heap.set_gate_heap(heap_tool, heap, cmd)
                        reserved = need   # an OOM near this = failure
                        cap = f'; heap cap {heap} GB' if heap > 0 else ''
                        _say(f"[gate] starting: {s['avail']} GB available, {s['promised']} GB promised to {s['running']} running -> ~{round(left, 1)} GB left{cap}; queued {int(waited)} s")
                        build_heap.set_gate_temp(cmd, d)
                        run_cmd = f'({cmd}) > "{log}" 2>&1' if log else cmd   # /s + outer quotes: a leading quoted path survives
                        if os.name == 'nt':
                            proc = subprocess.Popen(f'cmd.exe /s /c "{run_cmd}"', cwd=d)
                        else:
                            proc = subprocess.Popen(['/bin/sh', '-c', run_cmd], cwd=d)
                        with contextlib.suppress(OSError):
                            os.remove(my_ticket)
                        wait_sec = int(time.time() - queued_at)
                        klog.write_log('builds', 'start', {'owner': owner, 'kind': kind, 'project': project, 'needGB': need, 'waitSec': wait_sec, 'availGB': s['avail'], 'running': s['running']})
                        entry = osp.join(ledger, f'{proc.pid}.json')
                        write_atomic(entry, json.dumps({'pid': proc.pid, 'start': pid_start(proc.pid), 'gate': pid, 'owner': owner, 'need': need, 'kind': kind, 'cmd': cmd,
                                                        'dir': d, 'started': paths.kit_stamp(), 'backfill': small_fill}, indent=2))
                        build_lease = {'agent': owner, 'at': paths.kit_stamp()}
                        leases.write_lease_log('acquire', 'build', f'{kind} {osp.basename(d)}', build_lease)
                        break
                    waits += 1
                    add_mem_sample(s['ram'])
                    # the limit that holds it is the one named: RAM left, Windows' free commit, or the number of builds at once
                    held = f'would leave {round(left, 1)} GB (< {keep_free_gb})' if left < keep_free_gb else \
                        'the free commit is too small' if not G.commit_ok(s['mem'], need + s['promised'], keep_free_gb) else f'{s["running"]} build(s) at once is the limit'
                    why = 'disk' if dh else 'mem' if left < keep_free_gb or not G.commit_ok(s['mem'], need + s['promised'], keep_free_gb) else 'parallel'
                    if gtk.get('wait') != why:   # envy stops idle services for a memory wait only
                        gtk['wait'] = why
                        write_ticket()
                    msg = f"[gate] waiting: {s['avail']} GB available{G.commit_low(s['mem'], need + s['promised'])}, {s['promised']} GB promised to {s['running']} running -> {held}"
                    if dh:
                        msg = f'[gate] waiting: {G.hold_text(dh)}'
                    if waits % 15 == 1:
                        msg += f". Biggest users: {top_users(s['snap'])}"
                    _say(msg)
            if waits == 1:   # owner 2026-12-08: a queued check never idles its agent
                _say(f"[gate] not started yet: go on with every step that does not need this result (other items, docs, MR text, tracker, review fixes); "
                     f"come back to this output{f' or {log}' if log else ''} at a step boundary; wait only when nothing independent is left")
            time.sleep(params.num('gate.queuePollSec'))
    finally:
        with contextlib.suppress(OSError):
            os.remove(my_ticket)
    if not proc:
        if wait_learned:
            params.add_obs('gate.waitMinutes', wait_minutes, '', 'timeout', 90)
        _say(f'[gate] could not start within {wait_minutes:g} min')
        return 3
    t0, peak, ctr_peak, tick, code, why = time.monotonic(), 0.0, 0.0, 0, 1, ''
    c0 = container_gb() if ctr else None
    try:
        max_h = params.num('gate.maxHours')
        while proc.poll() is None and time.monotonic() - t0 < max_h * 3600:
            with contextlib.suppress(Exception):
                peak = max(peak, float(os_.tree_gb(proc.pid)))
            if c0 is not None and tick % 3 == 2:
                cn = container_gb()
                if cn is not None:
                    ctr_peak = max(ctr_peak, cn - c0)
            tick += 1
            with contextlib.suppress(subprocess.TimeoutExpired):   # not sleep: a 0.2 s command ended 5 s late
                proc.wait(timeout=params.num('gate.peakPollSec'))
        code = proc.wait()
        if c0 is not None:
            cn = container_gb()   # compose up -d: its containers outlive the command
            if cn is not None:
                ctr_peak = max(ctr_peak, cn - c0)
        peak += ctr_peak
    finally:
        if entry and osp.exists(entry):   # supervise -AutoFix marks the build it stops
            why = str((read_json(entry, {}) or {}).get('reclaimed') or '')
        with contextlib.suppress(OSError):
            os.remove(entry)
        leases.write_lease_log('release', 'build', f'{kind} {osp.basename(d)}', build_lease, why or f'ended, exit {code}')
    sec = time.monotonic() - t0
    if why:
        _say(f'[gate] stopped by the kit: {why} (exit {code})')   # a killed build teaches neither time nor peak
    if kind != 'emulator' and not why:
        params.add_obs('gate.waitMinutes', sec / 60, '', 'ok', 90)
        with contextlib.suppress(Exception):
            params.add_elapsed('gate.maxHours', sec)
    klog.write_log('builds', 'end', {'owner': owner, 'kind': kind, 'project': project, 'code': code, 'sec': int(sec), 'peakGB': round(peak, 2), 'ctrGB': round(ctr_peak, 2), 'waitSec': wait_sec})
    if peak > 0.2 and kind != 'emulator' and not why:
        if need_gb <= 0:   # oom: exit 137 / 134 near its reservation
            res = 'ok' if code == 0 else 'oom' if code in (134, 137) and peak >= 0.9 * reserved else 'fail'
            params.add_obs('gate.needGB', peak, hist_key, res, estimate)
            params.add_obs(f'gate.kindGB.{kind}', peak, '', res)
        elif need_key:   # a caller-set need: the caller's own key learns the measured peak
            params.add_obs(need_key, peak, '', 'ok' if code == 0 else 'fail')
        with contextlib.suppress(Exception), _mutex(G) as got:   # concurrent ends; never reset an unreadable file
            if got:
                txt = read_text(hist_file) if osp.exists(hist_file) else ''
                h = json.loads(txt) if (txt or '').strip() else {}
                if isinstance(h, dict):
                    h[hist_key] = ([x for x in h.get(hist_key) or [] if x] + [{'gb': round(peak, 2), 'sec': int(sec), 'ok': code == 0, 'at': paths.kit_stamp(), 'code': code,
                                                                              'wait': wait_sec, 'ctr': round(ctr_peak, 2), 'cmd': me}])[-10:]
                    with open(hist_file + '.tmp', 'w', encoding='utf-8') as f:
                        json.dump(h, f, indent=2)
                    os.replace(hist_file + '.tmp', hist_file)
    if log:
        from crafty.lib.check_stamps import write_run_digest
        write_run_digest(log, code)
    return code
