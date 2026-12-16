"""Process gates, step switches, commit env, waits, API budget, deploy words (port of crafty/lib/process_gates.py).
devtools.py process_gate is the python twin of process_gate. steps.policy.gates.<gate>: unset = pass · builtin:<name> · a command line
(payload JSON on stdin, exit 0 = pass, stdout = why). Callers: crafty gate (keep_free_gb), bossy decide (rec_list, word_block,
format_word_pin, env_word_hint, watch_decisions: they return lines, never print).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); set-status refusals raise.
Sections: L16-61 steps · L64-257 gate · L260-420 process docs · L423-443 waits · L446-496 api budget · L499-649 deploy words
"""
import contextlib, datetime as dt, glob, importlib.util, json, os, os.path as osp, re, subprocess, time

from _kit import paths
from _kit.config import setting, vocab
from _kit.jsonio import locked, read_json, write_atomic
from _kit import clock, host, markdown, params, status


# ---- steps: step / policy switches (kitlib/bossy/steps.registry.json; kitbag.py step_resolve: the same vectors)
_KB = []


def _kitbag():
    if not _KB:
        sp = importlib.util.spec_from_file_location('kitbag_steps', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'))
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _KB.append(m)
    return _KB[0]


def step_registry():
    return ((read_json(osp.join(paths.KITLIB, 'bossy', 'steps.registry.json'), {}) or {}).get('steps')) or {}


def get_step(key, kind='', repos=(), run=None, info=False):
    """Read a steps setting for this kit; when info=True, return {value, source, class, refused, replacement}."""
    from _kit.config import effective, layers
    ly = dict(layers())
    r = _kitbag().step_resolve(key, step_registry(), effective(), {'kind': kind, 'repos': list(repos or []), 'run': run,
                                                                   'org': ly.get('org') or None, 'user': ly.get('user') or None})
    return r if info else (r or {}).get('value')


def mr_only():
    """Return True if steps.buildy.merge is configured to 'mr-only' (agent merges disallowed)."""
    return str(get_step('steps.buildy.merge')) == 'mr-only'


def merge_held(repo):
    """Return True if merges are held (mr-only or matching holdMerge bool/repo list)."""
    if mr_only():
        return True
    h = setting('holdMerge', None)
    if isinstance(h, bool):
        return h
    from _kit.config import conf
    al = getattr(conf(), 'repo_aliases', None) or {}
    b = f'/{repo}'.lower()
    for x in (h if isinstance(h, list) else [h] if h else []):
        a = '/' + str(al.get(str(x)) or x).lower()
        if a != '/' and b.endswith(a):
            return True
    return False


# ---- gate: process gates, a bounded stdin command
def assert_merge_allowed(a):
    """Assert-KitMergeAllowed: mr.merge under mr-only raises, except a deploy MR (branches read from the host)."""
    dm = a.pop('deployMr', None)
    if not mr_only():
        return
    from _kit import host
    g = None
    if dm:
        q = {'repo': a.get('repo'), 'n': a.get('n')}
        if a.get('type'):
            q['type'] = a['type']
        g = host.invoke('mr.get', q, no_memo=True)
    if not (g and host.deploy_mr(str(a.get('repo')), str(g.get('source_branch')), str(g.get('target_branch')))):
        raise RuntimeError(f"githost: {a.get('repo')}!{a.get('n')} not merged: MR only (steps.buildy.merge), a person merges it")


def stdin_exe(exe, args, text, timeout_sec=120):
    """Execute exe feeding stdin text and returning {code, out, err} (127 missing, -1 timeout)."""
    from _kit.proc import which
    p = which(exe)
    if not p:
        return {'code': 127, 'out': '', 'err': f'{exe} is not on PATH'}
    try:
        r = subprocess.run([p, *map(str, args)], input=text, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        return {'code': -1, 'out': '', 'err': f'{exe} timed out after {timeout_sec} s'}
    return {'code': r.returncode, 'out': r.stdout.rstrip(), 'err': r.stderr.rstrip()}


def _checkout_name(repo):
    return re.split(r'[\\/]', str(repo).rstrip('\\/'))[-1]


def commit_style(repo, message):
    """Validate commit subject against repos[].commitStyle, returning '' or refusal reason."""
    cs = str(host.repo_conf(_checkout_name(repo), 'commitStyle', '') or '')
    sj = re.split(r'\r?\n', str(message))[0]
    if not cs or re.match(r'^(wip|chore\(wip\))[:(]', str(message)):
        return ''
    try:
        return '' if re.search(cs, sj) else f"subject '{sj}' misses repos[].commitStyle '{cs}' (-ProseOk does not pass it)"
    except re.error:
        return f"repos[].commitStyle '{cs}' is no valid regex: fix kit.local.json"


def commitlint_why(d, message):
    """The repo's own commitlint (a config + node_modules/.bin/commitlint in d) on the message: '' or its type-enum finding (no tool: '')."""
    from _kit.proc import run_exe
    if re.match(r'^(wip|chore\(wip\))[:(]', str(message)) or not (glob.glob(osp.join(d, 'commitlint.config.*')) + glob.glob(osp.join(d, '.commitlintrc*'))):
        return ''
    exe = osp.join(d, 'node_modules', '.bin', 'commitlint.cmd' if os.name == 'nt' else 'commitlint')
    r = run_exe(exe, [], timeout=60, cwd=d, stdin=str(message)) if osp.isfile(exe) else None   # param-ok: hang bound
    if not r or r.code <= 0 or r.code == 127:   # missing tool or a timeout: the repo's commit-msg hook stays the gate
        return ''
    why = [' '.join(x.split()) for x in f'{r.out}\n{r.err}'.splitlines() if re.match(r'^\s*✖.*\[type-enum\]', x)]   # the module prefix only
    return f"the repo's commitlint rejects the subject's type ({why[0]}): use a type its type-enum lists" if why else ''   # a crashed tool (bad config): no finding


def commit_marker(repo, d, code):
    """Check repos[].commitMarker requirement on commit message, returning 0 or 1 (stderr on failure)."""
    import sys
    mk = str(host.repo_conf(_checkout_name(repo), 'commitMarker', '') or '')
    if code or not mk:
        return code
    msg = subprocess.run(['git', '-C', d, 'log', '-1', '--format=%B'], capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
    if mk in msg:
        return 0
    print(f"commit made, but its message lacks repos[].commitMarker '{mk}': the repo's commit hook did not run or add it, and CI fails a head without it. "
          f"Fix the hook setup (core.hooksPath, its _ folder and deps), then git -C {d} commit --amend --no-edit (the hook runs again); never type the marker, never push this head", file=sys.stderr)
    return 1


def set_commit_env():
    """Apply commit.env and precommitStrict env vars to os.environ, returning prior values for restore."""
    vars_ = {str(k): str(v) for k, v in (setting('commit.env', None) or {}).items()}
    st = precommit_strict()
    if st['on']:
        vars_[st['var']] = '1'
    elif st['missing']:   # a repo hook strict by default fails on a missing tool (tidy-24: semgrep, pmd): skipped, said once
        import sys
        vars_[st['var']] = '0'
        print(f"precommit: {', '.join(m['tool'] for m in st['missing'])} not installed: {st['var']}=0, the hook skips them (health ACT names the install)", file=sys.stderr)
    prev = {}
    for n, v in vars_.items():
        prev[n] = os.environ.get(n)
        os.environ[n] = v
    return prev


def restore_commit_env(prev):
    """Restore os.environ variables captured by set_commit_env()."""
    for n, v in (prev or {}).items():
        if v is None:
            os.environ.pop(n, None)
        else:
            os.environ[n] = v


def precommit_strict(refresh=False):
    """Return {on, var, missing [{tool, install, why}], want} for precommit strict checks, cached 6 h in cache/precommit-strict.json."""
    from _kit.proc import run_exe
    cfg = setting('commit.precommitStrict', None) or {}
    want = cfg.get('on') is not False
    var = str(cfg.get('env') or 'PRECOMMIT_STRICT')
    needs = [n for n in cfg.get('needs') or [] if n]
    key = f"{want}|{var}|{json.dumps(needs, separators=(',', ':'))}"
    cf = osp.join(paths.kit_path('cache', create=True), 'precommit-strict.json')
    c = read_json(cf)
    if not refresh and isinstance(c, dict) and c.get('key') == key and c.get('at') and time.time() - float(c['at']) < 6 * 3600:
        miss = [m for m in c.get('missing') or [] if m]
    else:
        miss = []
        for n in needs:
            t = str(n.get('tool') or '')
            if not t:
                continue
            na = [str(x).replace('{kit}', paths.KIT_DIR) for x in n.get('args') or [] if x is not None] or ['--version']
            r = run_exe(t, na, timeout=60)   # param-ok: hang bound
            if r.code:
                miss.append({'tool': t, 'install': str(n.get('install') or ''), 'why': (f'{r.err} {r.out}'.strip().splitlines() or [''])[0]})
        write_atomic(cf, json.dumps({'key': key, 'at': time.time(), 'on': want and not miss, 'var': var, 'missing': miss}, separators=(',', ':')))
    return {'on': want and not miss, 'var': var, 'missing': miss, 'want': want}


def precommit_strict_line(refresh=False):
    """'' or the one ACT text (health, supervise)."""
    st = precommit_strict(refresh)
    if not (st['want'] and st['missing']):
        return ''
    what = ' · '.join(f"{m['tool']} does not run ({m['why']}); install: {m['install']}" for m in st['missing'])
    return f"PRECOMMIT-STRICT off: {what}: agent commits run the repo hooks without {st['var']}=1 until it runs (health re-checks)"


def health_lines_precommit_strict():
    l = precommit_strict_line(True)
    return [f'ACT {l}'] if l else []


def supervise_flags_precommit_strict(auto_fix=False):
    l = precommit_strict_line()
    return [{'level': 'ACT', 'what': l, 'action': 'the owner installs the tool(s) named; the next health turns strict on (commit.precommitStrict)'}] if l else []


def process_gate(gate, payload=None):
    """Run process gate with payload -> {ok, why, how} respecting steps.policy.<gate> (block | warn | off)."""
    if gate not in ('promote', 'merge', 'finish', 'bugFix', 'mrBody'):
        raise ValueError(f'process gate {gate}: not one of promote, merge, finish, bugFix, mrBody')
    pol = get_step(f'steps.policy.{gate}')
    if pol == 'off':
        return {'ok': True, 'why': f'steps.policy.{gate} off', 'how': 'off'}
    r = _process_gate_run(gate, payload or {})
    if not r['ok'] and pol == 'warn':
        r.update(ok=True, why=f"WARN (steps.policy.{gate} warn): {r['why']}")
    return r


def _process_gate_run(gate, payload):
    from _kit import adapters
    how = str(setting(f'steps.policy.gates.{gate}', '') or '').strip()

    def res(ok, why):
        return {'ok': bool(ok), 'why': str(why or '').strip(), 'how': how or 'none'}
    if not how:
        return res(True, '')
    m = re.match(r'^builtin:([\w-]+)$', how)
    if m:
        ad = adapters.ADAPTERS.get('process-gate', {}).get(m.group(1))
        if not (ad and gate in ad):
            return res(False, f'steps.policy.gates.{gate} = {how}: no such built-in for this gate (built-ins: kitlib/crafty/parity.json process-gate)')
        r = ad[gate](payload, gate)
        return res(r.get('ok'), r.get('why'))
    from _kit.net import split_command
    t = list(split_command(how, {}))
    r = stdin_exe(t[0], t[1:], json.dumps({**payload, 'gate': gate}, separators=(',', ':'), default=str))
    return res(r['code'] == 0, r['out'] if r['out'].strip() or r['code'] == 0 else f"steps.policy.gates.{gate} hook exit {r['code']}: {r['err']}")


def _testing_docs_promote(a, _verb=None):
    from _kit.config import conf
    if getattr(conf(), 'tracker_type', '') == 'none' and os.environ.get('KIT_DOC_GATE') != '1':
        return {'ok': True}   # no tracker: nothing to read (KIT_DOC_GATE=1: tests)
    if not [d for d in process_docs() if d['required']]:
        return {'ok': True}   # no doc required (steps.docs.*): nothing to link
    l = task_doc_link(str(a.get('task') or ''))
    need = ' and '.join(f"'{d['label']}:'" for d in process_docs() if d['required'])
    why = (f"task id not readable: {a.get('task')} (a kit key or a wrong id? pass the tracker's native id)" if l is None
           else '' if l else f'its description lacks {need} links (devtools.py finish writes them)')
    return {'ok': l is True, 'why': why}


with contextlib.suppress(Exception):
    from _kit import adapters as _ad
    _ad.register('process-gate', 'testingDocs', {'promote': _testing_docs_promote})


# ---- process docs: testing docs (process.docs, else vocab.json), bug-run args, QA run gaps
def process_docs():
    """Return normalized process.docs list (defaulting to vocab.json docs; required defaults true)."""
    from _kit.config import effective, testing_docs_off
    p = (effective() or {}).get('process') or {}
    d, off = p['docs'] if isinstance(p, dict) and 'docs' in p else (vocab() or {}).get('docs'), testing_docs_off(effective() or {})
    return [{'key': str(x['key']), 'label': str(x['label']), 'mrLabel': str(x.get('mrLabel') or x['label']),
             'linkRx': str(x.get('linkRx') or re.escape(str(x['label']))), 'headerRx': str(x.get('headerRx') or ''), 'required': x.get('required') is not False}
            for x in d or [] if isinstance(x, dict) and x.get('key') and x.get('label') and x['key'] not in off]


def doc_label_rx():
    l = [re.escape(d['label']) for d in process_docs()]
    return rf"(?i)^\W{{0,3}}(?:{'|'.join(l)})\W{{0,3}}:" if l else ''


def task_doc_link(task):
    """Verify whether all required process docs are linked in task description -> True / False / None."""
    from _kit import tracker
    try:
        tt = tracker.get_task(task)
    except Exception:
        return None
    if not tt or not tt.get('name'):
        return None
    d = str(tt.get('description') or '')
    return not any(not re.search(rf"(?im)^\W{{0,3}}{re.escape(x['label'])}\W{{0,3}}:[ \t*_]*[^\s*_]", d) for x in process_docs() if x['required'])


def bug_wf_args(brief, run_name, agent, items, area, mandate, complex_, kit_dir):
    """Get-BugWfArgs: this request's mandate only; the models.build tier unless complex."""
    import sys
    if not mandate:
        print("WARNING: no -Mandate: replace the placeholder with the owner's words of this request (agents drop items for later chat messages without them)", file=sys.stderr)
    a = {'id': agent, 'items': items, 'area': str(area)[:160]}
    if complex_:
        a['complex'] = True
    return {'brief': brief, 'run': run_name, 'mode': 'bugfix', 'kitDir': str(kit_dir).replace('\\', '/'),
            'mandate': list(mandate) if mandate else ["<the owner's words of this request, verbatim>"], 'agents': [a]}


def qa_run_gap(run_dir):
    """Identify tested QA run items lacking report.md."""
    items = [e for e in sorted(os.listdir(run_dir)) if osp.isfile(osp.join(run_dir, e, 'results.json'))] if osp.isdir(run_dir) else []
    if not items:
        return ', no item tested'
    miss = [e for e in items if not osp.isfile(osp.join(run_dir, e, 'report.md'))]
    return f", no report: {', '.join(miss)}" if miss else ''


def update_qa_parents(change):
    """Update cache/qa-parents.json under lock via change(q), pruning entries past qa.parentsKeepDays."""
    qf = osp.join(paths.kit_path('cache', create=True), 'qa-parents.json')
    with locked(qf):
        q = read_json(qf) or {}
        change(q)
        keep = params.num('qa.parentsKeepDays')
        for k in list(q):
            t = clock.parse((q[k] or {}).get('at'), naive=True)
            if not t or (clock.now(naive=True) - t).days > keep:
                q.pop(k)
        write_atomic(qf, json.dumps(q, separators=(',', ':')))
    return q


def add_qa_parent(parent, at=None):
    """Record parent task timestamp in cache/qa-parents.json if newer than stored entry."""
    at = at or clock.now(naive=True)

    def ch(q):
        o = q.get(parent) or {}
        t = clock.parse(o.get('at'), naive=True)
        if not o or not t or t < at:
            q[parent] = {'at': paths.kit_stamp('stored', at), 'seen': o.get('seen')}
    if parent:
        update_qa_parents(ch)


def qa_run_files(name, since_days=0):
    """Discover qa-runs/<run>/run.json and <run>/<code>/finalize.json files at expected depths."""
    root = paths.kit_path('qa-runs')
    if not osp.isdir(root):
        return []
    pat = osp.join(root, '*', name) if name == 'run.json' else osp.join(root, '*', '*', name)
    since = time.time() - since_days * 86400 if since_days else 0
    return [f for f in glob.glob(pat) if osp.getmtime(f) > since]


QA_BUGS = {}   # supervise reads it (sec_qa_bugs)


def start_supervise_prefetch_qa_bugs():
    """Start background prefetch of active QA parent tasks and their subtasks for qa_bug_subtasks."""
    from _kit import net
    from_now = clock.now(naive=True)
    q_recent, q_older = params.num('qa.bugsRecentDays'), params.num('qa.bugsOlderHours')
    recent = []
    for rf in qa_run_files('run.json', q_recent):
        j = read_json(rf)
        if isinstance(j, dict):
            recent.append({'dir': osp.dirname(rf), 'j': j})

    def ch(q):
        for r in recent:
            qp = str(((r['j'].get('tracker') or {}).get('parent')) or '')
            qt = dt.datetime.fromtimestamp(osp.getmtime(r['dir']))
            t = clock.parse((q.get(qp) or {}).get('at'), naive=True)
            if qp and (not q.get(qp) or not t or t < qt):
                q[qp] = {'at': paths.kit_stamp('stored', qt), 'seen': (q.get(qp) or {}).get('seen')}
    idx = update_qa_parents(ch)
    parents = []
    for k, o in idx.items():
        at, seen = clock.parse(o.get('at'), naive=True), clock.parse(o.get('seen'), naive=True)
        if (at and (from_now - at).total_seconds() / 86400 <= q_recent) or not seen or (from_now - seen).total_seconds() / 3600 >= q_older:
            parents.append(k)
    QA_BUGS.update(recent=recent, parents=parents, views={}, pending=list(parents))
    _fill_views()
    return QA_BUGS


QA_VIEW_PARALLEL = 4   # 11-43 views at once made each take 18-37 s and starved the sweep's later sections


def _fill_views(force=''):
    """Start the pending parents' `tracker view` children, at most QA_VIEW_PARALLEL running (the asked parent always starts)."""
    from _kit import net
    views, pend = QA_BUGS.setdefault('views', {}), QA_BUGS.setdefault('pending', [])
    run = sum(1 for v in views.values() if v and v['p'].poll() is None)
    for p in list(pend):
        if run >= QA_VIEW_PARALLEL and p != force:
            continue
        pend.remove(p)
        with contextlib.suppress(Exception):
            views[p] = net.start_exe(_python(), ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'crafty.py'), 'tracker', 'view', p])
            run += 1


def _python():
    from _kit.proc import python_exe
    return python_exe()


def qa_bug_subtasks(parent, wait_sec=20):
    """Return prefetched subtasks for QA parent task tid (None: not read this beat)."""
    from _kit import net, tracker
    _fill_views(parent)
    v = (QA_BUGS.get('views') or {}).get(parent)
    if v:
        r = net.receive_exe(v, wait_sec)
        if getattr(r, 'timed_out', False):
            return None
        if not r.code:
            with contextlib.suppress(Exception):
                return list(json.loads(r.out).get('subtasks') or [])
    try:
        return list((tracker.get_task(parent) or {}).get('subtasks') or [])
    except Exception:
        return None


format_doc = markdown.format_doc   # Format-KitDoc as tracker.hook('format_doc') (add_ask_bug: tracker bug, pokey QA bugs)


# ---- waits: poll backoff, file-change wake, kit log lines, the memory floor
def keep_free_gb():
    """Return gate keep-free RAM floor in GB (shared by crafty gate and pokey seat capacity)."""
    if os.environ.get('CLAUDE_GATE_KEEP_FREE_GB'):
        return float(os.environ['CLAUDE_GATE_KEEP_FREE_GB'])
    from _kit import gate
    return float(setting('gate.keepFreeGB', max(6, round(float((gate.sys_mem() or {}).get('TotalGB') or 0) * 0.15))))


def wait_backoff(state, seen, base, end):
    """Exponentially back off sleep interval up to poll.maxSec when seen is unchanged, bounded by end epoch seconds."""
    if state.get('wait') and seen != state.get('seen'):
        if state.get('since'):
            params.add_obs('poll.maxSec', time.time() - state['since'])
        state['since'] = time.time()
    elif not state.get('since'):
        state['since'] = time.time()
    state['wait'] = base if seen != state.get('seen') or not state.get('wait') else min(params.num('poll.maxSec'), 2 * state['wait'])
    state['seen'] = seen
    end = end.timestamp() if isinstance(end, dt.datetime) else float(end)
    time.sleep(int(max(1.0, min(state['wait'], end - time.time() + 1))))


# ---- api budget: host / ci / tracker calls of one supervise beat (KIT_API_LEDGER lines "<kind> <verb> <who>", _kit.adapters.invoke)
def start_api_beat():
    """An empty ledger + a beat name for shared host answers (deployed.py memo); memo folders over 1 h old go -> the ledger path."""
    import shutil
    ld = osp.join(paths.kit_path('cache', create=True), f'supervise-api-{os.getpid()}.txt')
    for old in glob.glob(osp.join(glob.escape(osp.dirname(ld)), 'supervise-api-*.txt')):
        if osp.getmtime(old) < time.time() - 3600:
            with contextlib.suppress(OSError):
                os.remove(old)
    with open(ld, 'w', encoding='utf-8'):
        pass   # exists = the beat is on (adapters.add_api_call)
    os.environ['KIT_API_LEDGER'] = ld
    os.environ['KIT_API_BEAT'] = f'{os.getpid()}-{time.time_ns() // 100}'
    for d in glob.glob(osp.join(paths.kit_path('cache'), 'api-memo', '*')):
        if osp.isdir(d) and osp.getmtime(d) < time.time() - 3600:
            shutil.rmtree(d, ignore_errors=True)
    return ld


def api_calls():
    """This beat's ledger lines so far ([] outside a beat)."""
    from _kit.jsonio import read_text
    ld = os.environ.get('KIT_API_LEDGER')
    return [l for l in (read_text(ld) or '').splitlines() if l] if ld else []


def api_room():
    """Calls left under supervise.apiCallsPerBeat this beat (no beat: the whole cap); a loop of live calls stops at 0."""
    return max(0, int(params.num('supervise.apiCallsPerBeat')) - len(api_calls()))


def api_beat_flag():
    """End the beat: ledger and memo dropped; over supervise.apiCallsPerBeat -> one WATCH naming the top 3 callers, else None."""
    import shutil
    calls = api_calls()
    with contextlib.suppress(OSError):
        os.remove(os.environ.pop('KIT_API_LEDGER', ''))
    if os.environ.get('KIT_API_BEAT'):
        shutil.rmtree(osp.join(paths.kit_path('cache'), 'api-memo', os.environ.pop('KIT_API_BEAT')), ignore_errors=True)
    params.add_obs('supervise.apiCallsPerBeat', len(calls))
    cap = params.num('supervise.apiCallsPerBeat')
    if len(calls) <= cap:
        return None
    by = {}
    for c in calls:
        p = (c.split(' ', 2) + ['', ''])
        k = f'{p[2]} ({p[1]})'   # the verb too: the WATCH names what to cache
        by[k] = by.get(k, 0) + 1
    top = [f'{k} {n}' for k, n in sorted(by.items(), key=lambda x: -x[1])[:3]]
    return {'level': 'WATCH', 'what': f"API budget: {len(calls)} host / tracker adapter verbs this beat (supervise.apiCallsPerBeat {cap:g}): {', '.join(top)}",
            'action': 'Cache or back off the top caller (kitty kind fix); raise the cap in kit.local.json only for a real need.'}


# ---- deploy words: single use, pins (decide check, deploy holds / merge / run / schedule)
def used_words(since=None):
    """Map used decision record IDs to the agent that consumed them."""
    from _kit import log
    u = {}
    t = since if isinstance(since, dt.datetime) else dt.datetime.fromtimestamp(since) if since else dt.datetime(2000, 1, 1)
    for l in log.read_log(['decisions-log'], t):
        if l.get('event') == 'used' and l.get('id'):
            u[str(l['id'])] = str(l.get('usedBy') or '')
    for f in status.read_json_files(paths.kit_path('decisions')):
        if f.get('usedAt') and f.get('id'):
            u[str(f['id'])] = str(f.get('usedBy') or '')
    return u


def pin_ref(r):
    """ConvertTo-KitPinRef: an MR ref, URL or group/repo!n -> repo!n."""
    with contextlib.suppress(Exception):
        from bossy.lib.util import mr_ref
        return mr_ref(r)
    return re.sub(r'^[\w./-]+/(?=[\w.-]+!\d+$)', '', str(r).strip())


def deploy_word_pin(d):
    """Parse commit/MR/exclusion pins from a deploy decision word text into {commit, mrs, not, pinned, full}."""
    ans, sha = str(d.get('answer') or ''), str(d.get('commit') or '').strip().lower()
    rx = r'(?:https?://\S+?/-/merge_requests/\d+|https?://\S+?/pull/\d+|[\w./-]*![0-9]+)'
    if not sha:
        m = re.search(r'(?i)\b(?:pinned\s+(?:at|to)|pin|commit|sha|head)\s+((?=[0-9a-f]*\d)[0-9a-f]{7,40})\b', ans)
        if m:
            sha = m.group(1).lower()
    inn = [pin_ref(str(x)) for x in d.get('mrs') or [] if x]
    out = []

    def refs(s):
        return [pin_ref(m.group(0)) for m in re.finditer(rx, s)]
    for cl in re.split(r'[;\r\n,]|\bbut\b', ans):
        if not refs(cl):
            continue
        ng = re.search(r'(?i)\b(not included|excluded?|left out|skipped|excluding|except|without|leave out|skip|do not deploy|not)\b(?!\s+(wait|urgent|now)\b)', cl)
        if not ng:
            inn += refs(cl)
        elif re.fullmatch(r'(?i)not included|excluded?|left out|skipped', ng.group(0)):
            out += refs(cl)
        else:
            inn += refs(cl[:ng.start()])
            out += refs(cl[ng.start():])
    pd = bool(sha or inn or out)
    full = (not pd and bool(re.search(r'(?i)^\W*(yes\W+)?(deploy\s+\S+\s+)?full\W*$|\bfull\s+deploy', ans))
            and not re.search(r"(?i)\b(not|no|never|don'?t|without|skip|except)\b(\W+\w+){0,3}?\W+full\b", ans))
    return {'commit': sha, 'mrs': list(dict.fromkeys(inn)), 'not': list(dict.fromkeys(out)), 'pinned': pd, 'full': full}


def watch_decisions(d, max_minutes):
    """Watch-KitDecisions -> lines: an ACT per new blocking ask / ENV-FIX (from 30 min back) until min(max, 29) min."""
    from _kit.os_ import wait_change
    seen, frm, out = set(), time.time() - 1800, []

    def scan():   # each new or changed record file in d wakes it
        for f in sorted(glob.glob(osp.join(d, '*.json'))):
            n = osp.basename(f)
            if n in seen or osp.getmtime(f) <= frm:
                continue
            x = read_json(f)
            if not isinstance(x, dict):
                continue   # a half-written file: next round
            seen.add(n)
            if x.get('status') != 'pending' or (x.get('kind') != 'envfix' and x.get('blocking') is False):
                continue
            who = f"({x.get('run')}/{x.get('agent')}, item {x.get('item')}): {x.get('question')}"
            out.append(f"ACT ENV-FIX {x.get('id')} {who} -> fix it, then decide answer -Id {x.get('id')} -By coordinator -Answer 'done: <what>'" if x.get('kind') == 'envfix'
                       else f"ACT DECISION {x.get('id')} {who} -> ONE AskUserQuestion from decide list -Ask -Json, then decide answer per pick")
        return out
    wait_change(scan, [d], min(max_minutes, 29) * 60, 5)
    return out


def rec_list(d):
    """Strip '<gate>-' prefix from a decision word item and extract MR refs -> {list, refs}."""
    l = [x.strip() for x in re.sub('^' + re.escape(str(d.get('gate') or '')) + '-', '', str(d.get('item') or '')).split(',') if x.strip()]
    return {'list': l, 'refs': [pin_ref(x) for x in l if re.search(r'!\d+$', x)]}


def env_word_hint(answered, since):
    """Format hint lines when an env-scoped decision word matches without an MR pin -> lines."""
    ew = [a for a in answered or [] if a.get('gate') == 'deploy' and not a.get('mrs') and a.get('item')
          and (clock.parse(a.get('answeredAt'), naive=True) or dt.datetime.min) >= dt.datetime.fromtimestamp(since)]
    words = ', '.join(f"{a.get('id')} (deploy {a.get('item')})" for a in ew)
    return [f'env word {words}: add -Item <env>'] if ew else []


DEPLOY_SESSION_HOURS = 12   # a deploy word's session ends at deploy record, a rollback word or this age


def deploy_session_open(d, items):
    """A used deploy word still serves its own deploy: the asked envs are the ones it was first used for (every target of
    their schedule, any run id), with no deploy record or rollback word for them since and under DEPLOY_SESSION_HOURS."""
    from _kit import log
    want = [str(x).lower() for x in items or [] if x]
    envs = [str(x).lower() for x in (d.get('usedFor') or rec_list(d)['list'])]
    at = clock.parse(d.get('usedAt'), naive=True) if d.get('usedAt') else None
    if d.get('gate') != 'deploy' or not at or not want or [x for x in want if x not in envs] or (dt.datetime.now() - at).total_seconds() > DEPLOY_SESSION_HOURS * 3600:
        return False
    if [l for l in log.read_log(['deploy-log'], at) if l.get('event') == 'record' and str(l.get('target') or '').lower() in want]:
        return False
    return not [f for f in status.read_json_files(paths.kit_path('decisions')) if f.get('gate') == 'rollback' and f.get('status') == 'answered'
                and [x for x in rec_list(f)['list'] if x.lower() in want] and (clock.parse(f.get('answeredAt'), naive=True) or dt.datetime.min) > at]


def word_block(d, want_mrs, commit, since, agent, items=None):
    """Return reason an otherwise matching decision word cannot apply (session mismatch or MR/commit outside pin), else ''."""
    ub = used_words(since).get(str(d.get('id')))
    if d.get('usedAt') and not ub:
        ub = str(d.get('usedBy') or '')
    own = bool(agent) and agent not in ('unknown', 'guard') and ub == agent and any(
        str(b.get('agent')) == agent and b.get('status') != 'left' for b in status.read_json_files(paths.kit_path('board')))
    if (d.get('usedAt') or ub is not None) and not own and not deploy_session_open(d, items):
        return f"{d.get('id')} already used" + (f" by {d.get('usedBy')} at {d.get('usedAt')}" if d.get('usedAt') else '')
    pn = deploy_word_pin(d)
    po = [m for m in want_mrs or [] if not deploy_pin_covers(pn, m)]
    c = str(commit or '').lower()
    if po or (c and pn['commit'] and (len(c) < 7 or not (c.startswith(pn['commit']) or pn['commit'].startswith(c)))):
        pin = ', '.join(x for x in [pn['commit'], *pn['mrs']] if x)
        return f"{d.get('id')} pinned ({pin}), not {', '.join(x for x in [*po, commit] if x)}"
    return ''


def format_word_pin(d):
    """Format-KitWordPin: the WORD line's pin part."""
    pn = deploy_word_pin(d)
    if pn['pinned']:
        nt = f"; not {', '.join(pn['not'])}" if pn['not'] else ''
        return f" | pin: {', '.join(x for x in [pn['commit'], *pn['mrs']] if x)}{nt} only"
    return ' | mode: full' if pn['full'] else ''


def deploy_pin_covers(pin, mr):
    """Return True if MR ref appears in a deploy word pin list (matching '!12' across repos)."""
    def cn(x):
        with contextlib.suppress(Exception):
            from bossy.lib.deploys import canon_mr
            return canon_mr(x)
        return x
    m = cn(pin_ref(mr))

    def hit(r):
        c = cn(str(r))
        return c == m or (c.startswith('!') and m.endswith(c))
    if any(hit(x) for x in pin.get('not') or []):
        return False
    return not pin.get('mrs') or any(hit(x) for x in pin['mrs'])
