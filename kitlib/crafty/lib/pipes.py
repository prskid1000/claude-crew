"""crafty pipes: wait for MR / PR pipelines and print one JSON status line.
No -Mrs: a wt worktree's open MRs of its branch, else the open MRs of tracked tasks (-Run: its wave); -Branch: a deploy branch's newest run.
Usage: crafty.py pipes [-Mrs <repo!iid|url>,...] [-MaxMinutes 8] [-UntilMerged] [-Run <run>] [-Repo <r> -Branch <b> [-Sha <sha>]] [-Findings] [-Agent <you>]
Exit codes: 0 green (-Findings: printed) · 1 a pipeline failed, canceled, a required job that did not run or a bad url
(-UntilMerged: closed too), even with others running ·
2 usage (no MR found) · 4 still running after -MaxMinutes (rerun it). How to wait: crew SKILL "Waits".
Sections: L18-266 local proof · L269-375 state · L378-460 pipes
"""
import contextlib, json, os, os.path as osp, re, shutil, sys, tempfile, time

from _kit import cli, config, host, jsonio, paths, proc, stops
from _kit import params
from crafty.lib.process_gates import wait_backoff

BUSY = ('created', 'pending', 'running', 'waiting_for_resource', 'preparing', 'scheduled', 'no-pipeline', 'unknown')


# ---- local proof: the check results that stand in for the MR pipeline (repos[].ci.mrPipelines false), by tree
def work_tree(d):
    """The tree `git add -A` would commit now (on a scratch index: the checkout's own stays); '' when git cannot say."""
    top = proc.git_out(d, 'rev-parse', '--show-toplevel')
    if not top:
        return ''
    index = osp.join(top, proc.git_out(top, 'rev-parse', '--git-path', 'index'))
    scratch = osp.join(paths.kit_path('tmp', create=True), f'proof-index-{os.getpid()}')
    env = {**os.environ, 'GIT_INDEX_FILE': scratch}
    try:
        if osp.isfile(index):
            shutil.copy2(index, scratch)   # its mtime too: a newer one hides a same-second edit
        skip = [f':(exclude,glob){g}' for g in [*(config.setting('commit.ignore', None) or []), '**/.localenv-reactor-*.xml']]   # never committed
        if proc.run_exe('git', ['-C', top, 'add', '-A', '--', '.', *skip], env=env, timeout=120).code:   # param-ok: hang bound
            return ''
        r = proc.run_exe('git', ['-C', top, 'write-tree'], env=env, timeout=60)   # param-ok: hang bound
    finally:
        with contextlib.suppress(OSError):
            os.remove(scratch)
    return r.out.strip() if r.code == 0 else ''


def _proof_file(tree):
    return osp.join(paths.kit_path('check-stamps', create=True), f'tree-{tree}.json')


# a test command check -Cmd may run: the runner is the program; no chaining, no inline code, no other checkout
RUNNER_RX = (r'(?i)^\s*(?:"[^"]*[\\/]|[^\s"]*[\\/])?(?:'
             r'(?:jest|vitest|pytest)(?:\.exe|\.cmd)?"?(?=\s|$)'
             r'|npx(?:\.cmd)?"?\s+(?:--?(?:yes|no-install|no|y)\s+)*(?:jest|vitest|mocha|ng\s+test)(?=\s|$)'
             r'|ng(?:\.cmd)?"?\s+test(?=\s|$)'
             r'|(?:yarn|pnpm|npm)(?:\.cmd)?"?\s+(?:(?:run|exec)\s+(?:--\s+)?)?(?:jest|vitest|mocha|test[\w:.-]*)(?=\s|$)'
             r'|(?:py|python[\d.]*)(?:\.exe)?"?\s+(?:-X\s+\S+\s+|-[23][\d.]*\s+|-[BEsu]\s+)*-m\s+(?:pytest|unittest)(?=\s|$)'
             r'|node(?:\.exe)?"?\s+(?:--(?!eval|print|test\b)[\w-]+(?:=\S+)?\s+)*(?:--test(?=\s|$)|"?[^\s"]*(?:node_modules[\\/](?:jest|vitest|mocha)[\\/][^\s"]*|run-specs[^\s"\\/]*|spec\.mjs)"?(?=\s|$))'   # ref-ok: runner script names
             r'|(?:mvnw?|mvnd)(?:\.cmd|\.bat)?"?(?=\s)(?=.*(?:\s|:)(?:test|verify)(?:\s|$)|.*\s-Dtest=)'
             r')(?!.*(?:[;&|<>`\r\n]|\$\(|\s(?:-f|--file|--root[dD]ir|--root|--prefix|--cwd|(?-i:-C))[\s=]*"?(?:[A-Za-z]:|[\\/]|\.\.)))')   # ref-ok: command-line flags
COUNT_RX = (r'^\s*Tests:?\s+(?=.*\b(?:total|passed|failed|skipped|todo)\b)(?:.*?\b(\d+) passed)?',   # jest, vitest
            r'\b(\d+) passed, \d+ failed, \d+ skipped',   # node-spec
            r'^(?:=+ )?(?:(\d+) passed\b)?[^\n]*\bin [\d.]+s\b',   # pytest
            r'^Ran (\d+) tests? in ', r'Executed (\d+) of \d+', r'^(?:#|\u2139) pass (\d+)', r'^\s*(\d+) passing\b')
MVN_RX = r'^(?:\[\w+\]\s+)?Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)(?:, Flakes: \d+)?\s*$'


def test_count(text):
    """The tests the runner's summary says passed (the largest summary); 0: it says none ran or some failed; None: no summary this reads."""
    text = re.sub(r'\x1b\[[0-9;]*m', '', text or '')
    found = [int(m.group(1) or 0) for rx in COUNT_RX for m in re.finditer(rx, text, re.M)
             if not (rx.startswith(r'^(?:=+') and not re.search(r'passed|skipped|deselected|no tests ran', m.group(0)))]
    mvn = [tuple(map(int, x)) for x in re.findall(MVN_RX, text, re.M)]
    if any(f or e for _, f, e, _ in mvn):
        return 0   # failures the build ignored
    found += [n - s for n, _, _, s in mvn]
    oks = re.findall(r'^ok\s+\S.*$', text, re.M)   # go: one line a package
    if oks and all('[no tests to run]' in x for x in oks):
        return 0
    if not found:
        return 0 if re.search(r'^\s*No test(?:s| files) found|^No tests were found', text, re.M | re.I) else None
    skipped = max([int(x) for x in re.findall(r'^OK \((?:[^)\n]*, )?skipped=(\d+)', text, re.M)] or [0])   # unittest counts them as run
    return max(found) - skipped


def stack_family(d):
    """The first word of the stack `check` runs for d ('' when none): a proof of a folder above counts only for the same one."""
    from crafty.lib.stack import find_stack
    with contextlib.suppress(LookupError, FileNotFoundError):
        return re.split(r'\W', str((find_stack(d)[0] or {}).get('stack') or ''))[0]
    return ''


def record_proof(d, tree, step, needs_build, **run):
    """A passed check step (compile / typecheck / build, or test) of module dir d on this tree, a row per module; run: what -Cmd ran, what was left out."""
    at = proc.git(d, 'rev-parse', '--show-prefix')
    if at.code:
        print(f'[check] git rev-parse gave no answer in {d}: no merge proof recorded, run it again')
        return
    h = jsonio.read_json(_proof_file(tree), None) or {}
    row = h.setdefault('modules', {}).setdefault(at.out.strip().strip('/') or '.', {})
    row.update({'stack': stack_family(d), 'test' if step == 'test' else 'build': {'dir': d, 'step': step, 'at': paths.kit_stamp(), **run}, 'needs_build': needs_build or bool(row.get('needs_build'))})
    jsonio.write_atomic(_proof_file(tree), json.dumps(h, indent=2))


# what get_stack reads in a folder
MARKER_RX = (r'(?i)^(?:pom\.xml|package\.json|angular\.json|tsconfig[\w.]*\.json|requirements[\w.-]*\.txt|pyproject\.toml|setup\.(?:py|cfg)|tox\.ini|pytest\.ini|manage\.py|Pipfile'
             r'|(?:build|settings)\.gradle(?:\.kts)?|.*\.(?:sln|\w+proj)|go\.mod|Cargo\.toml|CMakeLists\.txt|Makefile|\.claude-stack\.json)$')


def _tree_files(worktree, sha):
    """{folder: [(blob, name)]} of the commit's files (one git call); None: git gave no answer."""
    r, out = proc.git(worktree, '-c', 'core.quotePath=false', 'ls-tree', '-r', '--full-tree', sha), {}
    if r.code:
        return None
    for ln in r.out.splitlines():
        meta, _, f = ln.partition('\t')
        if ' blob ' in meta:
            out.setdefault(osp.dirname(f), []).append((meta.split()[2], osp.basename(f)))
    return out


def module_at(worktree, sha, d, tree=None):
    """(folder, stack family) `check` finds for the folder d with sha checked out, read from git: ('', '') no stack above it, (d, '') git gave no answer."""
    from crafty.lib.stack import get_stack
    parts = [x for x in d.split('/') if x != '.' and x]
    tree = tree if tree is not None else _tree_files(worktree, sha)
    if tree is None:
        return '/'.join(parts) or '.', ''
    for n in range(len(parts), -1, -1):
        d = '/'.join(parts[:n])
        marks = [(b, f) for b, f in tree.get(d, []) if re.search(MARKER_RX, f)]
        if not marks:
            continue
        with tempfile.TemporaryDirectory(dir=paths.kit_path('tmp', create=True)) as tmp:   # arch-ok: inside the kit's own tmp
            for blob, f in marks:
                b = proc.git(worktree, 'cat-file', 'blob', blob)
                if b.code:
                    return d or '.', ''
                with open(osp.join(tmp, f), 'w', encoding='utf-8') as h:
                    h.write(b.out)
            pre = f'{d}/' if d else ''   # the Android preset looks for a manifest below the folder
            for x in [x for x, fs in tree.items() if f'{x}/'.startswith(pre) and x != d and any(f.lower() == 'androidmanifest.xml' for _, f in fs)]:
                os.makedirs(osp.join(tmp, x[len(pre):]), exist_ok=True)
                open(osp.join(tmp, x[len(pre):], 'AndroidManifest.xml'), 'w').close()
            try:
                hit = get_stack(tmp)
            except LookupError:   # find_stack stops here too
                return '', ''
            if hit:
                return d or '.', re.split(r'\W', str(hit['stack'] or ''))[0]
    return '', ''


def _other_tree(worktree, sha):
    """The checkout does not hold the commit's files: its folders say nothing about the commit's modules."""
    return bool(sha) and proc.git_out(worktree, 'rev-parse', 'HEAD^{tree}') != proc.git_out(worktree, 'rev-parse', f'{sha}^{{tree}}')


def changed_modules(worktree, files, sha=''):
    """The folders (from the repo's top) whose stack `check` runs for these files, docs aside; read from the commit sha when the checkout holds another one."""
    from crafty.lib.check_stamps import DOC_RX
    from crafty.lib.stack import find_stack
    dirs, out = {osp.dirname(f) for f in files if not re.search(DOC_RX, f)}, set()
    if _other_tree(worktree, sha):
        tree = _tree_files(worktree, sha)   # once: a folder each took 20 s for 60 folders
        return sorted({m for d in dirs if (m := module_at(worktree, sha, d, tree)[0])})
    for d in dirs:
        while d and not osp.isdir(osp.join(worktree, d)):   # deleted with its files
            d = osp.dirname(d)
        with contextlib.suppress(LookupError, FileNotFoundError):   # no stack above it: nothing to run
            hit = find_stack(osp.join(worktree, d))[0]
            out |= {osp.relpath(hit['dir'], osp.abspath(worktree)).replace('\\', '/')} if hit else set()
    return sorted(x for x in out if not x.startswith('..'))


def proof_missing(worktree, sha, module=''):
    """What the commit sha still lacks: [] = a passed test and, where the stack has one, a passed build recorded for its tree, of this
    module or a folder above it with the same stack (none named: of any)."""
    tree = proc.git_out(worktree, 'rev-parse', f'{sha}^{{tree}}') if sha else ''
    h = (jsonio.read_json(_proof_file(tree), None) or {}) if tree else {}
    mine = '' if not module else module_at(worktree, sha, module)[1] if _other_tree(worktree, sha) else stack_family(osp.join(worktree, module))
    want = module.lower()
    rows = [r for k, r in (h.get('modules') or {}).items() if not module or k.lower() == want
            or mine and r.get('stack') == mine and (k == '.' or want.startswith(f'{k}/'.lower()))]
    return [w for w, ok in (('build', any(r.get('build') or r.get('needs_build') is False for r in rows)), ('targeted tests', any(r.get('test') for r in rows))) if not ok]


def failed_tests(text):
    """The failed tests a Python runner names (pytest's FAILED / ERROR rows, a script runner's FAILED rows), sorted; None when its rows do not
    account for its counts, or it stopped early: nobody can compare them then."""
    text = re.sub(r'\x1b\[[0-9;]*m', '', text or '')
    if re.search(r'stopping after \d+ failures|^!+ .*(?:Interrupted|KeyboardInterrupt)', text, re.M):
        return None
    names, total, last = set(), 0, 0
    parts = text.split('short test summary info')
    red = r'^(?:=+ |FAILED )?(?:\d+ [a-z ]+, )*([1-9]\d*) (?:failed|errors?)\b'   # a run's own count line
    plain = parts[1:] and re.search(red, parts[0], re.M)
    for part in parts if plain else parts[1:] or parts:   # one part per pytest session; before the first header: a run without one
        rows = set()   # a test that fails and errors in its teardown has two rows and counts twice
        for kind, row in re.findall(r'^\s*(FAILED|ERROR) (\S*\.py\b.*?)\s*$', part, re.M):
            cuts = [row[:m.start()] for m in re.finditer(' - ', row)] + [row]
            rows.add((kind, next((n for n in cuts if n.count('[') == n.count(']')), row).strip()))   # a parameter may hold ' - ' too
        said = [sum(map(int, re.findall(r'\b(\d+) (?:failed|errors?)\b', x))) for x in part.splitlines()
                if not re.match(r'\s*(?:(?:FAILED|ERROR|XFAIL|XPASS) \S*\.py\b|SKIPPED \[)', x) and re.search(r'\b\d+ (?:passed|failed|errors?)\b', x)]
        if not said or said[0] > len(rows):
            return None
        names, total, last = names | {n for _, n in rows}, total + len(rows), said[-1]
        if any(sum(map(int, re.findall(r'\b(\d+) (?:failed|errors?)\b', x))) > total for x in part.splitlines() if re.match(red, x)):   # a later run without the header, its failures not named
            return None
    return sorted(names) if 0 < last <= total else None


def record_full(app, tree, cmd, failed, why=''):
    """A finished full suite of one app (repos[].ci.fullTests dir) on this tree, red too: failed names what fails. None: a run that does not count
    and why, for merge to say; never over one that does."""
    h = jsonio.read_json(_proof_file(tree), None) or {}
    was = h.setdefault('full', {}).get(app) or {}
    if failed is None and was.get('cmd') == cmd and isinstance(was.get('failed'), list):
        return
    h['full'][app] = {'at': paths.kit_stamp(), 'cmd': cmd, 'failed': failed, **({'why': why} if why else {})}
    jsonio.write_atomic(_proof_file(tree), json.dumps(h, indent=2))


def full_rows(row, files=None):
    """The repos[] row's ci.fullTests [{dir, cmd, paths?, env?}] whose app these files change (none given: all)."""
    from crafty.lib.scope import scope_outside
    rows = [{**x, 'dir': osp.normpath(str(x['dir']).strip('/')).replace('\\', '/')} for x in ((row or {}).get('ci') or {}).get('fullTests') or [] if isinstance(x, dict) and x.get('dir') and x.get('cmd')]
    return [x for x in rows if not files or x['dir'] == '.' or len(scope_outside(files, [f"{x['dir']}/**", *(x.get('paths') or [])])) < len(files)]


def full_missing(worktree, sha, target, rows):
    """[(app, what is missing, commit to run it on)] for these ci.fullTests rows on exactly this commit: no full run of it, or a test that fails there
    and not in the full run of the commit it branched from. Nothing known is never a pass."""
    def runs(c):
        tree = proc.git_out(worktree, 'rev-parse', f'{c}^{{tree}}') if c else ''
        return ((jsonio.read_json(_proof_file(tree), None) or {}) if tree else {}).get('full') or {}
    base, out = proc.git_out(worktree, 'merge-base', sha, f'origin/{target}') if sha and target else '', []

    def got(c, x):   # the failed tests, None without a run that counts; why it does not
        r = runs(c).get(x['dir']) or {}
        if r.get('cmd') == x['cmd'] and isinstance(r.get('failed'), list):
            return r['failed'], ''
        return None, f"the full test run of {r.get('at')} does not count: {r.get('why') or 'the config names another command now'}" if r else ''
    for x in rows:
        app = x['dir']
        mine, why = got(sha, x)
        old, base_why = got(base, x) if mine else (None, '')
        if mine is None:
            out.append((app, why or 'no full test run', sha))
        elif mine and old is None:
            out.append((app, f"{len(mine)} failed test(s) ({', '.join(mine[:3])}) and no full run of the commit it branched from to compare" + (f' ({base_why})' if base_why else ''), base))
        elif new := [n for n in mine if n not in old]:
            out.append((app, f"{len(new)} test(s) fail that pass without this change: {', '.join(new[:10])}", ''))
    return out


def full_asked(repo):
    """repos[].ci.fullTests is set for this repo (its name or an alias)."""
    p = '/' + str(repo).lower().strip('/')
    return any(full_rows(r) for r in config.value('repos', []) or [] if isinstance(r, dict) and any(p.endswith('/' + str(x).lower().strip('/')) for x in [r.get('name'), *(r.get('aliases') or [])] if x))


def main_lines(row):
    """The main lines of a repos[] row: target and targets[].branch."""
    return [x for x in [(row or {}).get('target'), *(t.get('branch') for t in (row or {}).get('targets') or [] if isinstance(t, dict))] if x]


def mr_ci_off(repo):
    """repos[].ci.mrPipelines false for this repo (its name or an alias)."""
    n = str(repo).split('/')[-1].lower()
    return any(isinstance(r, dict) and (r.get('ci') or {}).get('mrPipelines') is False and n in [str(x).lower() for x in [r.get('name'), *(r.get('aliases') or [])]]
               for r in config.value('repos', []) or [])


# ---- state: one MR (or branch:<repo>@<branch>) -> {mr, status[, job, reason, infra, error]}
def startable(row, job):
    """The kit starts a manual job by itself only when it is a unit test job (owner 2026-12-26): named unit-test.., and no deploy, publish or release job nor a deploys[].job."""
    n = str(job).lower()
    deploys = [str(d.get('job')).lower() for d in (row or {}).get('deploys') or [] if isinstance(d, dict) and d.get('job')]
    return bool(re.fullmatch(r'unit[-_]?tests?([-_:][a-z0-9]+)*', n)) and not re.search(r'deploy|release|publish|rollback', n) and n not in deploys


def required_jobs(row, mr, ask):
    """[{job, status}] of the repos[] row's ci.requiredJobs [{job, paths}] that are not green on an MR into a main line whose diff touches the paths
    (an unread or cut diff: all). A manual unit test job is started (startable), any other stays manual. ask(verb, **args): the host call. The host calls a pipeline green while such a job never ran."""
    from crafty.lib.scope import scope_outside
    rows = [x for x in ((row or {}).get('ci') or {}).get('requiredJobs') or [] if isinstance(x, dict) and x.get('job')]
    lines = main_lines(row)
    if not rows or lines and mr.get('target_branch') not in lines:
        return []
    ch = ask('mr.changes')
    ch = ch if isinstance(ch, dict) else {}
    files = sorted({p for c in ch.get('changes') or [] for p in (c.get('new_path'), c.get('old_path')) if p})
    due = [x for x in rows if not files or ch.get('overflow') or not x.get('paths') or len(scope_outside(files, x['paths'])) < len(files)]
    pid = (mr.get('head_pipeline') or {}).get('id')
    jobs = ask('ci.jobs', id=pid) if due and pid else None
    out = []
    for x in due:
        j = next((j for j in jobs if isinstance(j, dict) and j.get('name') == x['job']), {}) if isinstance(jobs, list) else None
        st = 'unknown' if j is None else host.ci_word(j.get('status')) if j else 'missing'
        if st == 'manual' and startable(row, x['job']):
            try:
                r = ask('ci.play', id=j.get('id'))
            except stops.Stopped as e:   # the owner's stop holds this start: the job stays manual, the MRs after it go on
                r = print(f"required CI job {x['job']} not started: {e}", file=sys.stderr)
            if isinstance(r, dict) and r.get('id'):
                st = 'pending'
                print(f"started the required CI job {x['job']} (manual, repos[].ci.requiredJobs)", file=sys.stderr)
        if st != 'success':
            out.append({'job': x['job'], 'status': st})
    return out


def required_open(repo, mr, type_=''):
    """required_jobs by the kit's config, asked in this process."""
    rq = {'repo': repo, 'n': mr.get('iid'), **({'type': type_} if type_ else {})}
    n = str(repo).split('/')[-1].lower()
    row = next((r for r in config.value('repos', []) or [] if isinstance(r, dict) and n in [str(x).lower() for x in [r.get('name'), *(r.get('aliases') or [])]]), {})
    return required_jobs(row, mr, lambda verb, **a: host.invoke(verb, {**rq, **a}, no_memo=verb != 'mr.changes'))


def pipe_failure(o, rq, pid, name=''):
    """Attach failed job name (name: that job) and last 8 error lines from its trace when pipeline status is failed."""
    if o.get('status') == 'failed' and pid:
        job = next((j for j in host.invoke('ci.jobs', {**rq, 'id': pid}) or [] if 'failed' in (str(j.get('status')), str(j.get('state'))) and name in ('', j.get('name'))), None)
        if job:
            o['job'], o['reason'], o['infra'] = job.get('name'), str(job.get('failure_reason') or job.get('reason') or ''), job.get('reason') == 'infra'
            trace = [re.sub(r'^\S+Z \d+O ', '', re.sub(r'\x1b\[[0-9;]*m', '', x)) for x in str(host.invoke('ci.log', {**rq, 'id': job.get('id')}) or '').split('\n')]
            o['error'] = '\n'.join([x for x in trace if re.search(r'(?i)error|fail|invalid|exception|\[ERROR\]', x)][-8:])
    return o


def pipe_state(url, sha='', until_merged=False, no_mr_ci=(), mr_ci=()):
    """State: the host's word normalised (a deploy branch: its deploy job's word, `post` = the pipeline's own); no head pipeline -> no-ci (no CI config) or no-pipeline (may start)."""
    m = re.match(r'^branch:(.+)@([^@]+)$', str(url))
    if m:
        rq = {'repo': host.host_project(m[1], raw=True)}
        runs = host.invoke('ci.runs', {**rq, 'ref': m[2], 'per_page': 10 if sha else 1}, no_memo=True)
        if runs is None:   # not read is not "no pipeline"
            return {'mr': url, 'status': 'unknown'}
        bp = next((r for r in runs if r and (not sha or str(r.get('sha') or '').startswith(sha))), None)
        if not bp:
            return {'mr': url, 'status': 'no-pipeline'}
        o = {'mr': url, 'status': str(bp.get('state') or '')}
        pat = next((str(d.get('job')) for r in (config.value('repos', []) or []) if isinstance(r, dict) and m[1].lower() in [str(n).lower() for n in [r.get('name')] + list(r.get('aliases') or [])]
                    for d in r.get('deploys') or [] if isinstance(d, dict) and d.get('branch') == m[2] and d.get('job')), '')
        if pat and o['status'] != 'success':   # a deploy branch is done when its deploy job is: post-deploy tests (e2e) never gate record / verify
            n = host._downs()
            jobs = host.invoke('ci.jobs', {**rq, 'id': bp.get('id')}, no_memo=True)
            if jobs is None and host._downs() != n:   # lost on the network; a CI without a job list: the pipeline decides
                return {'mr': url, 'status': 'unknown'}
            js = host.deploy_job(jobs or [], pat)[0]
            if js == 'none':
                print(f"pipes: deploy job {pat} not in the run of {m[2]} (yet): waiting for the whole pipeline until it shows", file=sys.stderr)
            if js == 'success' or (js == 'failed' and o['status'] in BUSY):
                o.update(status=js, **({'post': o['status']} if js == 'success' else {}))
        return pipe_failure(o, rq, bp.get('id'))
    u = host.mr_url_parts(url)
    if not u:
        return {'mr': url, 'status': 'bad-url'}
    if u['type'] == 'gitlab' and (h := re.match(r'^https?://([^/]+)/', str(url))):
        os.environ['GITLAB_HOST'] = h[1]   # else glab asks gitlab.com
    mr = host.invoke('mr.get', u, no_memo=True)
    if not mr:
        return {'mr': url, 'status': 'unknown'}
    if mr.get('state') == 'merged' or (until_merged and mr.get('state') == 'closed'):
        return {'mr': url, 'status': mr['state']}
    p = mr.get('head_pipeline')
    if not p or p.get('status') == 'unknown':
        named = lambda ns: any(f"/{u['repo']}".lower().endswith(f'/{x}') for x in ns)
        no_ci = named(no_mr_ci) or not p and not named(mr_ci) and host.invoke('ci.config', {'repo': u['repo'], 'ref': mr.get('target_branch'), 'type': u['type']}) is False
        return {'mr': url, 'status': 'no-ci' if no_ci else 'unknown' if p else 'no-pipeline'}
    o, name = {'mr': url, 'status': p.get('status')}, ''
    if o['status'] not in ('failed', 'canceled') and (gaps := required_open(u['repo'], mr, u['type'])):
        red = next((g for g in gaps if g['status'] in ('failed', 'canceled')), None)
        o['required'] = [f"{g['job']} {g['status']}" for g in gaps]
        if red:
            o['status'], name = red['status'], red['job']
        elif o['status'] in ('success', 'manual', 'skipped'):   # started or running: busy; else a person starts it
            o['status'] = 'manual' if all(g['status'] in ('manual', 'missing', 'skipped') for g in gaps) else 'running'
    return pipe_failure(o, {'repo': u['repo'], 'type': u['type']}, p.get('id'), name)


# ---- pipes: poll until none busy, the time is up or (-UntilMerged) one never merges
def _git(*a):
    return proc.git('', *a, timeout=30).out.strip()   # param-ok: hang bound


@cli.aliases(mrs=['Mr'])
def pipes(word: str = '', *, mrs: list = None, max_minutes: int = None, until_merged: bool = False, run='', repo='', branch='', sha='', findings: bool = False, agent=''):
    """Invoke-Pipes (max_minutes None = ci.waitMinutes, a -Branch wait deploy.pipelineWaitMinutes); agent: whose wake row its end writes (cli.run_verb)."""
    if word not in ('', 'wait'):   # `pipes wait` reads like tracker / land / decide wait: the same verb
        cli.stop(f"pipes: '{word}' is no pipes argument: -Mrs <repo!iid>,... (or MR urls)")
    mrs = [x for x in (mrs or []) if x]
    if branch:   # retro 1508: opsy waits on a deploy branch
        if not repo:
            cli.stop('pipes: -Branch needs -Repo <repo> (a deploy branch: its newest pipeline)')
        mrs = [f'branch:{repo}@{branch}']
    if max_minutes is None:
        max_minutes = int(params.num('deploy.pipelineWaitMinutes') if branch else params.num('ci.waitMinutes'))
    if not mrs:   # a wt worktree: its branch's open MRs; else the tracked tasks' (-Run: its)
        top = _git('rev-parse', '--show-toplevel')
        gd = _git('-C', top, 'rev-parse', '--absolute-git-dir') if top else ''
        tf = osp.join(gd, 'claude-target') if gd else ''
        target = (jsonio.read_text(tf) or '').splitlines()[0].strip() if tf and osp.isfile(tf) else ''
        if not target:
            refs = []
            for t in ((jsonio.read_tracking() or {}).get('tasks') or {}).values():
                if t.get('done') or (run and str(t.get('wave') or '') != run):
                    continue
                refs += [r for r in (t.get('mrs') or []) if re.match(r'^[\w./-]+!\d+$', str(r)) and r not in refs]
            for r in refs:
                rr, n = str(r).split('!', 1)
                a = {'repo': host.host_project(rr, raw=True), 'n': n}
                if str((host.invoke('mr.get', a) or {}).get('state') or '') == 'opened' and (url := host.invoke('mr.url', a)):
                    mrs.append(url)
            if not mrs:
                cli.stop(f"pipes: missing -Mrs (not in a crafty.py wt worktree, no open MR in tracking{f' for run {run}' if run else ''}). "
                         'Usage: pipes -Mrs <repo!iid>,... (or MR urls) [-Run <run>] [-MaxMinutes 8] [-UntilMerged]')
            print(f"pipes: -Mrs {','.join(mrs)} (open tracked MRs{f' of run {run}' if run else ''})", file=sys.stderr)
        else:
            wb = _git('-C', top, 'branch', '--show-current')
            if not wb:
                cli.stop('pipes: the worktree has a detached HEAD: pass -Mrs <repo!iid>,...')
            mrs = [m.get('web_url') for m in host.merged_mrs(top, wb, target, 'opened') or [] if m.get('source_branch') == wb and m.get('web_url')]
            if not mrs:
                cli.stop(f'pipes: no open MR for {wb} -> {target} (open it, or pass -Mrs <repo!iid>,...)')
            print(f"pipes: -Mrs {','.join(mrs)} (open MRs of {wb})", file=sys.stderr)
    lst = []
    for x in [y for m in mrs for y in re.split(r'\s*,\s*', str(m)) if y]:   # repo!iid -> its url (retro 2026-11-20)
        m = re.match(r'^([\w./-]+)[!:](\d+)$', x)
        lst.append((host.invoke('mr.url', {'repo': host.host_project(m[1], raw=True), 'n': m[2]}) or x) if m else x)
    no_mr_ci, mr_ci = ([str(n).lower() for r in (config.value('repos', []) or []) if isinstance(r, dict) and (r.get('ci') or {}).get('mrPipelines') is on
                        for n in [r.get('name')] + list(r.get('aliases') or []) if n] for on in (False, True))
    end = time.time() + max_minutes * 60
    bk, pz = {}, ''
    states = [pipe_state(u, sha, until_merged, no_mr_ci, mr_ci) for u in lst]
    while True:
        busy = [s for s in states if s['status'] in BUSY or (until_merged and s['status'] not in ('merged', 'failed', 'canceled', 'closed', 'bad-url'))]
        pq = ' '.join(f"{re.sub('^branch:', '', s['mr'])} {s['status']}" for s in states)
        if pq != pz:
            print(f"pipes {time.strftime('%H:%M:%S')} {pq}", file=sys.stderr)
            pz = pq
        if not busy or time.time() > end or (until_merged and any(s['status'] in ('failed', 'canceled', 'closed', 'bad-url') for s in states)):
            break   # one will never merge: stop now
        wait_backoff(bk, ' '.join(str(s['status']) for s in states), 30, end)
        states = [pipe_state(s['mr'], sha, until_merged, no_mr_ci, mr_ci) if s['status'] not in ('merged', 'closed', 'bad-url') else s for s in states]
    if busy and not any(s['status'] in ('failed', 'canceled', 'closed', 'bad-url') for s in states):
        print(f"pipes: still {' '.join(str(s['status']) for s in busy)} after {max_minutes} min: run it again", file=sys.stderr)
    stuck = [s for s in states if s['status'] == 'manual' and s.get('required')]   # a required job no wait starts
    if findings:   # the workflow's fix round reads these as they are
        fs = []
        for s in [s for s in states if s['status'] == 'failed']:
            jn = s.get('job') or '?'
            why = s.get('error') or (f"failure_reason {s['reason']}" if s.get('reason') else '(no error text captured)')   # a quota stop has an empty log
            fs.append({'mr': s['mr'], 'file': f'CI job {jn}', 'severity': 'blocking',
                       'problem': f"{'INFRA ' + s['reason'] + ': no code fault. ' if s.get('infra') else ''}The MR pipeline failed in job {jn}:\n{why}",
                       'fix': 'Retry the pipeline on the same sha once the CI capacity is back; no code change.' if s.get('infra') else
                       'Reproduce the failing job locally through the gate (crafty.py check), fix the cause, push, green pipeline.'})
        fs += [{'mr': s['mr'], 'file': 'CI job ' + ', '.join(s['required']), 'severity': 'blocking', 'problem': f"required CI job did not run: {', '.join(s['required'])} (repos[].ci.requiredJobs)",
                'fix': 'Start it on the head pipeline; missing: run a new pipeline.'} for s in stuck]
        print(json.dumps({'done': not busy, 'findings': fs}, separators=(',', ':'), ensure_ascii=False))
        return 0
    print(json.dumps({'done': not busy, 'mrs': states}, separators=(',', ':'), ensure_ascii=False))
    red = ('failed', 'canceled', 'bad-url') + (('closed',) if until_merged else ())
    return 1 if stuck or any(s['status'] in red for s in states) else 4 if busy else 0   # a red one wins over one still running
