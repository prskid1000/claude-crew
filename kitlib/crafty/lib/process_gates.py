"""Process gates, step switches, commit env, waits, API budget, deploy words (port of crafty/lib/process_gates.py).
devtools.py runs process_gate and process_docs over its own config. steps.policy.gates.<gate>: unset = pass · builtin:<name> · a command line
(payload JSON on stdin, exit 0 = pass, stdout = why). Callers: bossy decide (rec_list, word_block, format_word_pin, env_word_hint, watch_decisions: they return lines, never print).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); set-status refusals raise.
Sections: L18-79 steps · L82-175 merge order · L178-422 gate · L425-587 process docs · L590-604 waits · L607-662 api budget ·
  L665-1197 deploy words
"""
import contextlib, datetime as dt, glob, json, os, os.path as osp, re, time
from urllib.parse import unquote

from _kit import paths
from _kit.config import setting, vocab
from _kit.jsonio import read_for_write, read_json, write_atomic, write_state
from _kit.locks import locked
from _kit import clock, config, host, markdown, params, proc, status, steps


# ---- steps: step / policy switches (kitlib/bossy/steps.registry.json through _kit/steps.py)
def get_step(key, kind='', repos=(), run=None, info=False):
    """A step key's value (_kit.steps.step); info=True: {value, source, class, refused, replacement}."""
    return steps.step(key, kind, repos, run, info=info)


def mr_only(cfg=None):
    """Return True if steps.dev.merge is configured to 'mr-only' (agent merges disallowed); cfg: a caller's own config as the only layer."""
    return str(steps.step('steps.dev.merge', cfg=cfg)) == 'mr-only'


def _repo_keys(repo, cfg=None):
    """The steps.byRepo keys that name this repo (its name, path or an alias)."""
    n = _checkout_name(repo)
    rows = config.repos() if cfg is None else cfg.get('repos') or []
    row = next((r for r in rows if isinstance(r, dict) and n.lower() in [str(x).lower() for x in [r.get('name'), *(r.get('aliases') or [])]]), {})
    names = {str(x).lower() for x in [repo, n, row.get('name'), *(row.get('aliases') or [])] if x}
    al = (config.value('repoAliases', None) if cfg is None else cfg.get('repoAliases')) or {}
    names |= {str(a).lower() for a, v in al.items() if str(v).lower() in names}
    keys = dict.fromkeys(k for c in ([c for _, c in config.layers()] if cfg is None else [cfg]) for k in (c.get('steps') or {}).get('byRepo') or {})
    return [k for k in keys if str(k).lower() in names]


def repo_mr_only(repo, cfg=None):
    """'mr-only' set for this repo alone (steps.byRepo.<name or alias>); it adds the hold, an 'auto' there never lifts the general one."""
    return any(steps.step('steps.dev.merge', repos=[k], cfg=cfg) == 'mr-only' for k in _repo_keys(repo, cfg))


def repo_step(key, repo, cfg=None, team=None):
    """A gate's mode for this repo: the team's, or the repo's own (steps.byRepo) where that is stricter; modes are listed strictest first."""
    modes = (steps.registry().get(key) or {}).get('modes') or []
    got = [steps.step(key, cfg=cfg) if team is None else team, *(steps.step(key, repos=[k], cfg=cfg) for k in (_repo_keys(repo, cfg) if repo else ()))]
    return min(got, key=lambda v: modes.index(v) if v in modes else len(modes))


def some_repo_mr_only():
    """Some repo has its own 'mr-only'."""
    return any('mr-only' in str((c.get('steps') or {}).get('byRepo') or '') for _, c in config.layers())


def no_pipeline_repo(repo=''):
    """A repos[] row (repo: this one, else any) whose merge requests get no pipeline (ci.mrPipelines false) and whose local tests are the gate instead."""
    n = _checkout_name(repo).lower()
    return any((r.get('ci') or {}).get('mrPipelines') is False and 'none' not in (r.get('localTest'), r.get('checks'))
               and (not repo or n in [str(x).lower() for x in [r.get('name'), *(r.get('aliases') or [])]]) for r in config.repos())


def merge_held(repo, cfg=None):
    """The one merge-hold check (devtools merge, host mr.merge, /buildy CONFIG held): mr-only, for the repo too, or holdMerge true / a repo / a list."""
    if mr_only(cfg) or repo_mr_only(repo, cfg):
        return True
    h = setting('holdMerge', None) if cfg is None else cfg.get('holdMerge')
    if isinstance(h, bool):
        return h
    from _kit.config import conf
    al = (getattr(conf(), 'repo_aliases', None) if cfg is None else cfg.get('repoAliases')) or {}
    b = '/' + str(repo).lower().strip('/')
    for x in (h if isinstance(h, list) else [h] if h else []):
        a = '/' + str(al.get(str(x)) or x).lower().strip('/')
        if a != '/' and b.endswith(a):
            return True
    return False


# ---- merge order: what a run's args, brief and contracts file state
def stated_order(ids, deps, notes, brief='', contracts=''):
    """{area: [areas whose MRs merge first]}: args dependsOn, contracts rows (the order cell's own words, else producer before consumers unless
    'independent'), a line or sentence 'Merge: a, then b, c' of bare area lists, 'merges after <area>'. An edge that closes a cycle is dropped: the earlier source wins."""
    out = {i: [] for i in ids}
    if not out:
        return out
    one = r'(?<![\w-])(?:' + '|'.join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r')(?![\w-])'
    many = rf'{one}(?:[\s,&+]+(?:and\s+)?{one})*'
    find = lambda t: re.findall(one, str(t or ''))
    bare = re.compile(r'(?i)[\s,]*(?:first,?\s+)?[\w-]+(?:(?:\s*[,&+]\s*(?:and\s+)?|\s+and\s+)[\w-]+)*(?:\s+first)?[\s,]*')

    def waits(a, b, seen=()):
        return a == b or any(waits(x, b, (*seen, a)) for x in out[a] if x not in seen)

    def add(later, first):
        for a in later:
            out[a] += [b for b in dict.fromkeys(first) if b not in out[a] and not waits(b, a)]

    def chain(text):
        """'a, then b' / 'a before b' / 'a -> b': only when every step is a bare list of names, else prose."""
        steps = re.split(r'(?i)\bthen\b|\bbefore\b|->|\u2192', re.sub(rf'(?i),?\s+(?:and\s+)?({one})\s+last\b', r' then \1', re.sub(r'\([^)]*\)', '', text)))
        before = []
        for step in steps if len(steps) > 1 and all(bare.fullmatch(s) for s in steps) else []:
            add(find(step), before)
            before += find(step)
    for i in ids:
        add([i], [d for d in deps.get(i) or [] if d in out])
    head = []
    for ln in str(contracts or '').splitlines():
        c = [x.strip() for x in re.split(r'(?<!\\)\|', ln)] if ln.startswith('|') else []
        if 'Producer' in c and 'Consumers' in c:
            head = c
        elif head and len(c) == len(head):
            order = re.sub(r'(?i)^\s*merge(?:\s+order)?\s*:\s*', '', re.sub(r'[*`]', '', next((v for h, v in zip(head, c) if h.startswith('Merge')), '')))
            prod, cons = find(c[head.index('Producer')]), find(c[head.index('Consumers')])
            add(prod, [x for m in re.finditer(rf'(?i)\bafter\s+({many})', order) for x in find(m[1])])   # the cell's words beat the producer-first default
            first = [x for m in re.finditer(rf'(?i)(?<!not )({many})\s+first\b', order) for x in find(m[1])] or (cons if re.search(r'(?i)\bconsumers?\s+first\b', order) else [])
            add([x for x in prod + cons if first and x not in first], first)
            chain(order)
            lead = next(iter(find(order)), '')   # a consumer named first, in words nobody could read: no guess
            unread = lead in cons and lead not in prod and not any(waits(p, lead) for p in prod) and not re.search(rf'(?i)\bafter\s+{one}', order) and re.search(r'(?i)\b(first|before|then)\b', order)
            if not unread and not re.search(r'(?i)\b(independent|any order|no order)\b', order):
                add([x for x in cons if x not in prod], prod)
    for t in (re.sub(r'[*`]', '', re.sub(r'(?m)^([ \t]*)\*[ \t]', r'\1- ', str(x or ''))) for x in (brief, contracts)):
        for m in re.finditer(r'(?ims)(?:^[ \t]*(?:(?:[-+]|\d+\.)[ \t]+)?|(?<=[.;\u00b7][ \t]))merge(?:\s+order)?(?:\s*\([^)]*\))?\s*:\s*(.+?)(?=\.(?:\s|\Z)|\||\n\s*\n|\n\s*(?:[-+#]|\d+\.)\s|\Z)', t):
            for clause in re.sub(r'(?i)[;,]\s*then\b', ' then ', m[1]).split(';'):
                chain(clause)
        for m in re.finditer(rf'(?i)({many})\s+merges?\s+(?:only\s+)?after\s+({many})', t):
            add(find(m[1]), find(m[2]))
    for i in ids:
        for m in re.finditer(rf'(?i)\bmerges?\s+(?:only\s+)?after\s+({many})|\bafter\s+({many})\s+(?:(?:is|are)\s+merged|merges)\b', re.sub(r'[*`]', '', str(notes.get(i) or ''))):
            add([i], find(m[1] or m[2]))
    return out


def stated_run(task):
    """(brief, {area: [its tasks]}, stated_order) of the newest run with an area on `task`; ('', {}, {}): none. A resumed run holds only its own
    areas: the newest word of each counts; the subtask a run made for an area (areaTasks) beats the task its args name."""
    from bossy.lib import outcomes
    from bossy.lib.util import norm_task
    known = outcomes.tracked_ids()

    def own(r):
        a = r['args']
        return {x['id']: outcomes.agent_tasks(x, known) or [t for t in [norm_task(a.get('task'))] if t] for x in a.get('agents') or [] if isinstance(x, dict) and x.get('id')}
    made = lambda r: {a: [t] for a, x in (r['areaTasks'] if isinstance(r.get('areaTasks'), dict) else {}).items() if (t := norm_task(x))}
    recs = [r for f in sorted(glob.glob(osp.join(paths.kit_path('launches'), '*.json')), key=osp.getmtime, reverse=True)
            if isinstance(r := read_json(f), dict) and isinstance(r.get('args'), dict) and r['args'].get('brief')]
    def text(f):
        try:
            with open(f, encoding='utf-8-sig') as h:
                return h.read()
        except OSError:
            return ''
    for r in recs:   # the resume brief of `bossy.py start` names the original: one wave, one order
        b = str(r['args']['brief'])
        for _ in range(20):   # a resume of a resume
            m = re.search(r'the original brief `([^`]+)`', text(b)) if b.endswith('.resume.md') else None
            if not m:
                break
            b = m[1]
        r['args']['brief'] = b
    brief = next((str(r['args']['brief']) for r in recs if task and any(task in ts for x in (own(r), made(r)) for ts in x.values())), '')
    tasks, sub, deps, notes, idle = {}, {}, {}, {}, set()
    for r in reversed([r for r in recs if str(r['args']['brief']) == brief]):
        tasks.update(own(r))
        sub.update(made(r))
        for a in r['args'].get('agents') or []:
            if isinstance(a, dict) and a.get('id'):
                deps[a['id']], notes[a['id']] = a.get('dependsOn') or [], a.get('note')
                (idle.add if a.get('kind') in ('spike', 'repro') else idle.discard)(a['id'])   # no code: no MR to wait for
    tasks.update(sub)
    return (brief, tasks, stated_order([i for i in tasks if i not in idle], deps, notes, text(brief), text(osp.splitext(brief)[0] + '.contracts.md'))) if brief else ('', {}, {})


# ---- gate: process gates, a bounded stdin command
def live_targets(repo, branch=None):
    """The production / critical deploy targets (deploys[].production, else deploy.productionPattern) a merge into branch ships; None: any branch."""
    from bossy.lib.deploys import no_test_rx
    row, rx = config.repo_row(_checkout_name(unquote(str(repo)))) or {}, no_test_rx()
    return list(dict.fromkeys(d['target'] for d in row.get('deploys') or [] if isinstance(d, dict) and d.get('branch') and d.get('target')
                              and (branch is None or d['branch'] == branch) and re.search(rx, d['target'], re.I)))


def any_live():
    """True when some repo has a branch whose merge deploys production / critical."""
    return any(live_targets(r.get('name')) for r in config.repos())


def live_hold(repo, iid, branch, sha=''):
    """'' when a merge of repo!iid into branch ships nothing to customers or decide check holds the owner's merge word on this MR, else the refusal."""
    envs = live_targets(repo, branch) if branch else live_targets(repo)
    if not envs:
        return ''
    ref = f"{_checkout_name(repo)}!{iid}"
    if branch:
        args = ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), 'decide', 'check', '-Gate', 'merge', '-Mrs', ref] + (['-Commit', sha] if sha else [])
        r = proc.run_exe(proc.python_exe(), args, timeout=120)   # param-ok: hang bound
        if r.code == 0:
            return ''
        if getattr(r, 'timed_out', False):
            return f'{ref}: {proc.LOOKUP_TIMED_OUT}'
    into = f"{branch} deploys {', '.join(envs)}" if branch else f"its target branch cannot be read and {_checkout_name(repo)} has deploy branches ({', '.join(envs)})"
    return (f"HELD {ref}: {into} to customers on merge, and no owner's merge word names this MR. Leave it open and report it held. The owner's yes: "
            f"bossy.py decide ask -Gate merge -Mrs {ref} -Question 'Merge {ref} into {branch or '<target>'}?' (a yes given in chat: the coordinator runs decide record), "
            f"then merge again; a release by deploy word: bossy.py deploy merge")


def assert_merge_allowed(a):
    """mr.merge raises on a live deploy branch with no owner's word, and under mr-only; a deploy MR (deploy merge checked its word) passes both."""
    dm = a.pop('deployMr', None)
    from _kit import host, stops
    repo = unquote(str(a.get('repo') or ''))
    if not dm and (why := standing_no(repo, a.get('n'), _branch_of(repo, a.get('n')))):   # each branch: his no holds where nothing goes live too
        raise stops.Stopped(f"HELD {a.get('repo')}!{a.get('n')}: {why}")
    if not dm and (any_live() or some_repo_mr_only() or setting('holdMerge', None)):   # a numeric id hides a held repo too
        known = config.repo_row(_checkout_name(repo))
        if not known or live_targets(repo):
            q = {k: a[k] for k in ('repo', 'n', 'type') if a.get(k)}
            m = host.invoke('mr.get', q, no_memo=True) or {}
            if not known:   # a numeric id or another spelling: the MR's URL names the repo
                u = host.mr_url_parts(str(m.get('web_url') or ''))
                if not u and re.fullmatch(r'\d*|[:{].*|.*\$.*', repo):
                    raise stops.Stopped(f"HELD {repo}!{a.get('n')}: its repo cannot be read while some branches deploy to customers on merge or some repos hold merges: name it <group>/<repo>")
                repo = u['repo'] if u else repo
            if why := live_hold(repo, a.get('n'), str(m.get('target_branch') or ''), str(a.get('sha') or '')):
                raise stops.Stopped(why)
    if not dm and not mr_only() and not repo_mr_only(repo) and merge_held(repo):
        raise stops.Stopped(f"HELD {repo}!{a.get('n')}: held (holdMerge): a person merges it")
    if not mr_only() and not repo_mr_only(repo):
        return
    g = None
    if dm:
        q = {'repo': a.get('repo'), 'n': a.get('n')}
        if a.get('type'):
            q['type'] = a['type']
        g = host.invoke('mr.get', q, no_memo=True)
    if not (g and host.deploy_mr(str(a.get('repo')), str(g.get('source_branch')), str(g.get('target_branch')))):
        raise RuntimeError(f"githost: {a.get('repo')}!{a.get('n')} not merged: MR only (steps.dev.merge), a person merges it")


def _checkout_name(repo):
    return re.sub(r'\.git$', '', re.split(r'[\\/:]', str(repo).rstrip('\\/'))[-1], flags=re.I)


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


def format_subject(subject):
    """subject in commitFormat, the shape `wt commit -Spec` renders for a product repo (owner 2026-12-26: it passes the checker)."""
    from _kit.config import setting
    parts = re.split(r'\{(\w+)\}', str(setting('commitFormat') or ''))
    rx = ''.join(re.escape(x) if not i % 2 else r'\S(?:.*\S)?' if x == 'change' else r'\S+' for i, x in enumerate(parts))
    return len(parts) > 1 and bool(re.fullmatch(rx, subject))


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
    from _kit.proc import git
    msg = git(d, 'log', '-1', '--format=%B').out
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
        print(f"precommit: {', '.join(m['tool'] for m in st['missing'])} not installed: skipped ({st['var']}=0)", file=sys.stderr)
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
        miss, late = [], False
        for n in needs:
            t = str(n.get('tool') or '')
            if not t:
                continue
            na = [str(x).replace('{kit}', paths.KIT_DIR) for x in n.get('args') or [] if x is not None] or ['--version']
            r = run_exe(t, na, timeout=60)   # param-ok: hang bound
            late = late or bool(r.timed_out)
            if r.code:
                miss.append({'tool': t, 'install': str(n.get('install') or ''), 'why': (f'{r.err} {r.out}'.strip().splitlines() or [''])[0]})
        if not late:   # asked again next time: one late answer must not turn the strict check off for hours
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


def process_gate(gate, payload=None, mode=None, how=None, builtins=None):
    """Run process gate with payload -> {ok, why, how} respecting steps.dev.gate.<gate> (block | warn | off). A caller with its own config
    (devtools.py) passes its mode, its steps.policy.gates.<gate> and its builtins {name: {gate: fn(payload) -> (ok, why)}}."""
    if gate not in ('promote', 'merge', 'finish', 'bugFix', 'mrBody'):
        raise ValueError(f'process gate {gate}: not one of promote, merge, finish, bugFix, mrBody')
    pol = mode or steps.step_gate(f'steps.dev.gate.{gate}')
    if pol == 'off':
        return {'ok': True, 'why': f'steps.dev.gate.{gate} off', 'how': 'off'}
    r = _process_gate_run(gate, payload or {}, how, builtins)
    if not r['ok'] and pol == 'warn':
        r.update(ok=True, why=f"WARN (steps.dev.gate.{gate} warn): {r['why']}")
    return r


def _process_gate_run(gate, payload, how, builtins):
    from _kit import adapters
    how = str(setting(f'steps.policy.gates.{gate}', '') if how is None else how).strip()

    def res(ok, why):
        return {'ok': bool(ok), 'why': str(why or '').strip(), 'how': how or 'none'}
    if not how:
        return res(True, '')
    m = re.match(r'^builtin:([\w-]+)$', how)
    if m:
        fn = ((adapters.ADAPTERS.get('process-gate', {}) if builtins is None else builtins).get(m.group(1)) or {}).get(gate)
        if not fn:
            return res(False, f'steps.policy.gates.{gate} = {how}: no such built-in for this gate (built-ins: kitlib/crafty/parity.json process-gate)')
        if builtins is not None:
            return res(*fn(payload))
        r = fn(payload, gate)
        return res(r.get('ok'), r.get('why'))
    from _kit.proc import run_exe, which
    t = [a or b or c for a, b, c in re.findall(r'"([^"]*)"|\'([^\']*)\'|(\S+)', how)]   # not split_command: it empties a literal {name}
    sent = json.dumps({**{k: v for k, v in payload.items() if not callable(v)}, 'gate': gate}, separators=(',', ':'), default=str)
    r = run_exe(which(t[0]) or t[0], t[1:], timeout=120, stdin=sent)   # param-ok: hang bound
    return res(r.code == 0, r.out if r.out.strip() or r.code == 0 else f"steps.policy.gates.{gate} hook exit {r.code}: {r.err.strip()[:300]}")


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
def process_docs(with_off=False, cfg=None):
    """Return normalized process.docs list (an empty list = none; unset: vocab.json docs; required defaults true); with_off: docs a steps.docs
    switch turns off too; cfg: a caller's own config."""
    from _kit.config import effective
    cfg = (effective() or {}) if cfg is None else cfg
    p = cfg.get('process') or {}
    d, off = p['docs'] if isinstance(p, dict) and 'docs' in p else (vocab() or {}).get('docs'), steps.off_under('steps.docs.', cfg=cfg)
    return [{'key': str(x['key']), 'label': str(x['label']), 'mrLabel': str(x.get('mrLabel') or x['label']),
             'linkRx': str(x.get('linkRx') or re.escape(str(x['label']))), 'headerRx': str(x.get('headerRx') or ''), 'required': x.get('required') is not False,
             'columns': [str(c) for c in x.get('columns') or []], 'urlOnly': bool(x.get('urlOnly'))}
            for x in d or [] if isinstance(x, dict) and x.get('key') and x.get('label') and (with_off or x['key'] not in off)]


def doc_label_rx():
    l = [re.escape(d['label']) for d in process_docs()]
    return rf"(?i)^\W{{0,3}}(?:{'|'.join(l)})\W{{0,3}}:" if l else ''


def task_doc_link(task):
    """Verify whether all required process docs are linked in task description -> True / False / None."""
    from _kit import tracker
    try:
        tt = tracker.get_task(task) if tracker.is_task_id(task) else None   # an item with no task: no lookup
    except Exception:
        return None
    if not tt or not tt.get('name'):
        return None
    d = str(tt.get('description') or '')
    return not any(not re.search(rf"(?im)^\W{{0,3}}{re.escape(x['label'])}\W{{0,3}}:[ \t*_]*[^\s*_]", d) for x in process_docs() if x['required'])


def bug_wf_args(brief, run_name, agent, items, area, mandate, complex_, kit_dir, paths_=None):
    """Get-BugWfArgs: this request's mandate only; the models.build tier unless complex; paths_: the area globs (precheck SCOPE)."""
    import sys
    if not mandate:
        print("WARNING: no -Mandate: replace the placeholder with the owner's words of this request (agents drop items for later chat messages without them)", file=sys.stderr)
    a = {'id': agent, 'items': items, 'area': str(area)[:160], **({'paths': list(paths_)} if paths_ else {})}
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
        q = read_for_write(qf)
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
            views[p] = net.start_exe(_python(), ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'crafty.py'), 'tracker', 'view', '-Full', p])   # parses subtasks: the full dict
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


format_doc = markdown.format_doc   # as tracker.hook('format_doc') (add_ask_bug: tracker bug, pokey QA bugs)


# ---- waits: poll backoff, file-change wake, kit log lines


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


API_TOP = []   # the last beat's top callers ('<who> (<verb>) <n>')


def api_beat_flag():
    """End the beat: ledger and memo dropped; over supervise.apiCallsPerBeat -> one WATCH naming the top 3 callers, else None."""
    import shutil
    calls = api_calls()
    ld = os.environ.pop('KIT_API_LEDGER', '')
    if os.environ.get('KIT_API_BEAT'):
        shutil.rmtree(osp.join(paths.kit_path('cache'), 'api-memo', os.environ.pop('KIT_API_BEAT')), ignore_errors=True)
    params.add_obs('supervise.apiCallsPerBeat', len(calls))
    cap = params.num('supervise.apiCallsPerBeat')
    with contextlib.suppress(OSError):   # over the cap: its ledger stays, to name who read which MR
        os.replace(ld, osp.join(osp.dirname(ld), 'api-over-budget.txt')) if len(calls) > cap else os.remove(ld)
    by = {}
    for c in calls:
        p = (c.split('\t')[0].split(' ', 2) + ['', ''])
        k = f'{p[2]} ({p[1]})'   # the verb too: the WATCH names what to cache
        by[k] = by.get(k, 0) + 1
    API_TOP[:] = [f'{k} {n}' for k, n in sorted(by.items(), key=lambda x: -x[1])[:6]]   # the calls log's sweep line: every beat measurable
    if len(calls) <= cap:
        return None
    top = API_TOP[:3]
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
    """an MR ref, URL or group/repo!n -> repo!n."""
    with contextlib.suppress(Exception):
        from bossy.lib.util import mr_ref
        return mr_ref(r)
    return re.sub(r'^[\w./-]+/(?=[\w.-]+!\d+$)', '', str(r).strip())


def deploy_word_pin(d):
    """Parse commit/MR/exclusion pins from a deploy decision word text into {commit, mrs, not, pinned, full}."""
    ans, sha = str(d.get('answer') or ''), str(d.get('commit') or '').strip().lower()
    rx = rf'(?i)https?://\S+?/{host.MR_SEG_RX}/\d+|[\w./-]*![0-9]+'
    if not sha:
        m = re.search(r'(?i)\b(?:pinned\s+(?:at|to)|pin|commit|sha|head)\s+((?=[0-9a-f]*\d)[0-9a-f]{7,40})\b', ans)
        if m:
            sha = m.group(1).lower()
    inn = [pin_ref(str(x)) for x in d.get('mrs') or [] if x]
    out = []

    def refs(s):
        return [pin_ref(m.group(0)) for m in re.finditer(rx, s)]
    for cl in re.split(r'[;\r\n,]|\bbut\b', re.sub(r'(?i)\b(all|any|every\w*|anything) but\b', r'\1 except', ans)):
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
    """lines: an ACT per new blocking ask / ENV-FIX (from 30 min back) until min(max, 29) min."""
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
                       else f"ACT DECISION {x.get('id')} {who} -> ONE AskUserQuestion from decide list -Ask -Json, then decide answer -Source askuser per pick")
        return out
    wait_change(scan, [d], min(max_minutes, 29) * 60, 5)
    return out


def rec_list(d):
    """Strip '<gate>-' prefix (any case) from a decision word item and extract MR refs -> {list, refs}."""
    l = [x.strip() for x in re.sub('(?i)^' + re.escape(str(d.get('gate') or '')) + '-', '', str(d.get('item') or '')).split(',') if x.strip()]
    return {'list': l, 'refs': [pin_ref(x) for x in l if re.search(rf'(?i)(!|/{host.MR_SEG_RX}/)\d+$', x)]}


def env_word_hint(answered, since):
    """Format hint lines when an env-scoped decision word matches without an MR pin -> lines."""
    ew = [a for a in answered or [] if a.get('gate') == 'deploy' and not a.get('mrs') and a.get('item')
          and (clock.parse(a.get('answeredAt'), naive=True) or dt.datetime.min) >= dt.datetime.fromtimestamp(since)]
    words = ', '.join(f"{a.get('id')} (deploy {a.get('item')})" for a in ew)
    return [f'env word {words}: add -Item <env>'] if ew else []


def _env_tokens(s):
    same = {'prod': 'production', 'stage': 'staging', 'stg': 'staging'}
    return {same.get(p, p) for p in re.split(r'[^a-z0-9]+', s) if p}


def deploy_covers(item, target):
    """A deploy answer's item names <target>: the target itself, a repo (name, alias) that deploys to it, or a group (staging, mcpmagic-staging, all)."""
    x, t = str(item or '').strip().lower(), str(target or '').strip().lower()
    rows = [(r, str(d.get('target')).lower()) for r in config.repos() for d in r.get('deploys') or [] if isinstance(d, dict) and d.get('target')]
    if not x or not t or x == t:
        return bool(x) and x == t
    if x in [n for _, n in rows]:   # another target's own name is no group
        return False
    rp = config.repo_row(x)
    return x in ('all', '*') or (rp is not None and t in [n for r, n in rows if r is rp or r.get('name') == rp.get('name')]) or bool(_env_tokens(x)) and _env_tokens(x) <= _env_tokens(t)


WORD_ASKS = {'deploy': r'(?i)\b(deploy|releas|ship|roll ?out|go live)', 'merge': r'(?i)\bmerge\b[^?]{0,60}(!\d|\bMRs?\b)|\bmerge (it|them|now)\b', 'rollback': r'(?i)\broll(ing)? ?back'}


def word_answers(recs, gate, keep=''):
    """Every person's answer for a word gate (deploy, merge = premerge, rollback): recs + the ones whose file aged out (decisions-log, deploy.wordsDays
    back); an ask stored with no gate counts by its question (keep: or by its id). An agent's answer stays only when it is a no."""
    from _kit import log
    from bossy.lib.decide import _negative
    gates = ('merge', 'premerge') if gate in ('merge', 'premerge') else (gate,)
    filed, aged = {(r.get('id'), k) for r in recs if r.get('status') != 'pending' and (_negative(r) or not re.search(config.crew_rx(), str(r.get('by') or ''))) for k in (r.get('answeredAt'), (r.get('question'), r.get('item')))}, {}
    last = {}   # an aged-out id is given again; the same question on the same item = its answer corrected
    for l in log.read_log(['decisions-log'], dt.datetime.now() - dt.timedelta(days=params.num('deploy.wordsDays'))):
        if l.get('event') in ('answered', 'withdrawn'):
            last[l.get('id')] = l
        if l.get('event') == 'withdrawn':
            aged = {k: r for k, r in aged.items() if k[0] != l.get('id') or l.get('answeredAt', k[1]) != k[1]}
        elif l.get('event') == 'answered' and not {(l.get('id'), l.get('answeredAt')), (l.get('id'), (l.get('question'), l.get('item')))} & filed:
            aged[(l.get('id'), l.get('answeredAt'))] = {**l, 'status': 'answered'}
    out = []
    for r in [*recs, *aged.values()]:
        if r.get('kind') == 'envfix' or r.get('status') != 'answered':
            continue
        crew = re.search(config.crew_rx(), str(r.get('by') or ''))
        if not r.get('gate') and (keep and str(r.get('id')).lower() == str(keep).lower() or not crew and re.search(WORD_ASKS[gates[0]], str(r.get('question') or ''))):
            r = {**r, 'gate': gate, 'noGate': True, 'item': re.sub('^scope-', '', str(r.get('item') or ''))}   # 'scope-web!7': the MR
        l = last.get(r.get('id')) or {}
        if l.get('event') == 'answered' and not _negative(r) and _negative(n := {**r, 'answer': l.get('answer')}):   # changed by hand: the log's No holds
            r = n
        if r.get('gate') in gates and (not crew or _negative(r)):
            out.append(r)
    return out


def _at(r):
    return clock.parse(r.get('answeredAt'), naive=True) or dt.datetime.max


def _open_unclear(r, kind):
    """An unclear answer nobody confirmed and no start used (a used one already serves its deploy); an ask with no gate may be about anything: only its no counts."""
    return kind == 'unclear' and not r.get('noGate') and r.get('source') != 'rule' and not r.get('usedAt') and str(r.get('id')) not in used_words(_at(r) if r.get('answeredAt') else None)


def _no_text(r, neg):
    return (f"{r.get('id')} answered {neg} (\"{str(r.get('answer'))[:60]}\") for {r.get('item')}: a hold, never a word; it outranks older words and "
            f"deploy.triggers auto until a newer yes or decide withdraw -Id {r.get('id')}")


def deploy_no(recs, bad, wants, after=None, gate='deploy'):
    """THE rule of every deploy route (merge, run, pick, auto, scheduled, resumed), asked by decide check: why no older yes nor the auto word may
    deploy <wants>: a person's no, hold or wait for the env, its repo or its group given at or after <after> (None: any standing one), an answer
    neither yes nor no that no later yes confirms, or an unreadable record, which may be a no. recs, bad: decisions.records (word_answers)."""
    from bossy.lib.decide import confirm_text, word_kind
    if bad:
        return f"unreadable decision record {', '.join(sorted(bad))}: it may be a no; restore it (its row in decisions-log) or delete it"
    names = [t for w in wants for t in [w, *(str(d.get('target')) for d in (config.repo_row(w) or {}).get('deploys') or [] if isinstance(d, dict) and d.get('target'))]]
    rs = [(r, word_kind(r)) for r in word_answers(recs, gate)]

    def hits(r):
        return {t for x in rec_list(r)['list'] or re.findall(r'[\w-]+', str(r.get('question') or '')) for t in names if (deploy_covers(x, t) if r.get('item') else x.lower() == t.lower())}
    unclear = ''
    for r, k in rs:
        if k == 'yes' or (after and _at(r) < after) or not (mine := hits(r)):
            continue
        if k != 'unclear':
            return _no_text(r, k)
        if not [1 for y, ky in rs if ky == 'yes' and _at(y) > _at(r) and hits(y) >= mine] and _open_unclear(r, k):
            unclear = confirm_text(r)
    return unclear


def _merge_answers(recs, asked):
    """[(record, word_kind)] of the merge questions on asked (MR, task, branch), its repo or all."""
    from bossy.lib.decide import item_keys, word_kind

    def names(xs):
        return [x for v in xs if v for x in config.split_list([str(v)])]
    keys = item_keys(names(asked))
    keys |= {k.split('!')[0].split('/')[-1] for k in keys if re.search(r'!\d+$', k)} | {'all', '*'}
    return [(r, word_kind(r)) for r in word_answers(recs, 'merge') if item_keys(names([r.get('item'), *(r.get('mrs') or []), *(r.get('branches') or [])]), {}) & keys]


def _is_no(r, kind, ref=''):
    """A clear no: the answer itself, or a yes that leaves this MR out ('all, not web!7')."""
    return kind in ('no', 'noAll', 'wait') or bool(ref) and pin_ref(ref).lower() in [str(x).lower() for x in deploy_word_pin(r)['not']]


def standing_no(repo, iid, branch=''):
    """'' or why no route merges repo!iid, live target or not: the newest clear answer to a merge question on it, its task, its branch, its repo or all is a no."""
    from _kit import decisions
    ref, bad = f'{_checkout_name(repo)}!{iid}', []
    rs = _merge_answers(decisions.records(bad=bad), [ref, branch])
    if bad:
        return f"unreadable decision record {', '.join(sorted(bad))}: it may be a no; restore it (its row in decisions-log) or delete it"
    yes = max((_at(r) for r, k in rs if k == 'yes' and not _is_no(r, k, ref)), default=dt.datetime.min)
    no = max(((_at(r), str(r.get('id')), r, k) for r, k in rs if _is_no(r, k, ref) and _at(r) >= yes), key=lambda x: x[:2], default=None)
    return _no_text(no[2], no[3] if no[3] != 'yes' else 'no') if no else ''


def mark_stands(why, repo, iid, branch=''):
    """False once the answer behind a cancel mark (its text names the record) no longer holds: that no was withdrawn, or a newer clear yes covers the MR."""
    from _kit import clock, decisions
    ref, bad = f'{_checkout_name(repo)}!{iid}', []
    recs = decisions.records(bad=bad)
    r = next((x for x in recs if x.get('id') and re.search(rf"(?<![\w-]){re.escape(str(x['id']))}(?![\w-])", str(why))), None)
    if not bad and not r and 'unreadable decision record' in str(why):   # the record reads again and nobody said no
        return False
    if bad or not r:
        return True
    gone = r.get('status') == 'withdrawn'
    if gone and '(taken back)' not in str(why):   # the no itself was taken back
        return False
    since = clock.parse(r.get('withdrawnAt'), naive=True) or dt.datetime.max if gone else _at(r)
    return not any(k == 'yes' and not _is_no(x, k, ref) and (x.get('id') == r.get('id') or _at(x) > since) for x, k in _merge_answers(recs, [ref, branch]))


def take_back(ref, why):
    """A merge set to go when green (<project>!<n>) ends: marked on the kit's list first (no sweep arms it), cancelled on the host, read again
    -> what happened, '' when none was set. Not proved: the mark stays and each sweep (track run) tries again."""
    from _kit import host, jsonio
    repo, n = ref.rsplit('!', 1)
    q = {'repo': repo, 'n': n}

    def note(keep):
        def ch(t):
            am = t.setdefault('automerge', {})
            am.update({ref: {**(am[ref] if isinstance(am.get(ref), dict) else {}), 'cancel': why}}) if keep else am.pop(ref, None)
        jsonio.update_tracking(ch)

    def look():
        m = host.invoke('mr.get', q, no_memo=True)
        return m if isinstance(m, dict) else {}
    had, err, m = ref in (jsonio.read_tracking().get('automerge') or {}), '', {}
    was = ((jsonio.read_tracking().get('automerge') or {}).get(ref) or {}) if had else {}
    if isinstance(was, dict) and str(was.get('cancel') or '').endswith('(taken back)'):   # a yes taken back outlives a later no: only a newer yes ends it
        why = was['cancel']
    had and note(True)
    try:
        m = look()
        if m.get('merge_when_pipeline_succeeds') and m.get('state') != 'merged':
            had = True
            host.invoke('mr.unauto', q)
            err = host.LAST_ERROR if host.LAST_FAILED else ''
            m = look()
    except Exception as e:   # the answer is written: a host that is down never costs it
        err = f'{type(e).__name__}: {e}'
    if m.get('state') == 'merged':
        note(False)
        return f'{ref} is merged already: nothing is left to cancel'
    if not m.get('state') or m.get('merge_when_pipeline_succeeds'):
        note(True)
        return f"{ref}: its scheduled merge is NOT confirmed cancelled ({err[:200] or ('the host still has it set' if m.get('state') else 'the MR could not be read')}): cancel it on the MR now; each sweep tries again"
    had and note(False)
    return f'{ref}: its scheduled merge was cancelled' if had else ''


def end_merges(rec, was=''):
    """decide answer / record / withdraw: every merge set to go when green that this merge question covers ends with a no, a yes taken back or a yes
    that became unclear (was: its kind before) -> a line per MR."""
    from _kit import jsonio
    from bossy.lib.track import norm_ref, proj_path
    r = {**rec, 'status': 'answered'}
    kind = next((k for x, k in _merge_answers([r], ['*', rec.get('item'), *(rec.get('mrs') or []), *(rec.get('branches') or [])]) if x.get('id') == rec.get('id')), '')
    if not kind or rec.get('status') == 'withdrawn' and _is_no(r, kind):   # no merge question; a no taken back frees
        return []
    ends = _is_no(r, kind) or rec.get('status') == 'withdrawn' or kind == 'unclear' and was == 'yes'
    t = jsonio.read_tracking()
    armed = list(t.get('automerge') or {})
    short = {pin_ref(x).lower(): x for x in armed}
    named = [x for v in [rec.get('item'), *(rec.get('mrs') or []), *deploy_word_pin(r)['not']] for x in config.split_list([str(v or '')])]
    named += [m for x in named for m in ((t.get('tasks') or {}).get(x) or {}).get('mrs') or []]
    refs = list(dict.fromkeys([*armed, *(short.get(pin_ref(x).lower()) or norm_ref(x) for x in named if re.search(r'!\d+$', pin_ref(x)))]))
    out = []
    for ref in refs:
        repo, _, n = ref.rpartition('!')
        if not (full := repo if ref in armed else proj_path(repo)):
            continue
        hit = lambda b='': any(x.get('id') == rec.get('id') and (ends or _is_no(x, k, ref)) for x, k in _merge_answers([r], [f'{_checkout_name(repo)}!{n}', b]))
        try:
            on = hit() or ref in armed and '/' in f"{rec.get('item')}{rec.get('branches') or ''}" and hit(_branch_of(full, n))
        except Exception as e:   # the answer is written: the agent that waits for it is still woken
            out.append(f'{ref}: its branch could not be read ({type(e).__name__}: {str(e)[:120]}): cancel its scheduled merge on the MR if this answer covers it')
            continue
        if on:
            out += [x] if (x := take_back(f'{full}!{n}', f"{rec.get('id')}: {str(rec.get('answer') or '')[:60]}" + (' (taken back)' if rec.get('status') == 'withdrawn' else ''))) else []
    return out


def _branch_of(repo, n):
    from _kit import host
    m = host.invoke('mr.get', {'repo': repo, 'n': n})
    return str(m.get('source_branch') or '') if isinstance(m, dict) else ''


def merge_no(recs, bad, word, asked):
    """Why a newer no, or a newer answer neither yes nor no, beats this merge word: one on its MR, task or branch, on its repo, or on all."""
    from bossy.lib.decide import confirm_text
    if bad:
        return f"unreadable decision record {', '.join(sorted(bad))}: it may be a no; restore it (its row in decisions-log) or delete it"
    rs = [(r, k) for r, k in _merge_answers(recs, asked or [word.get('item'), *(word.get('mrs') or [])]) if str(r.get('id')) != str(word.get('id')) and _at(r) >= _at(word)]
    no = next(((r, k) for r, k in rs if k not in ('yes', 'unclear')), None)
    sure = [_at(r) for r, k in rs if k == 'yes']
    return _no_text(*no) if no else next((confirm_text(r) for r, k in rs if _open_unclear(r, k) and not [t for t in sure if t > _at(r)]), '')


def deploy_left_out(decision, envs):
    """[(record, MR ref)] a person leaves out of envs: each MR that an answer other than a plain yes names (its item, its -Mrs or its text: 'no' on svc!5,
    'yes but not svc!5'), on the env or on no target, until a later yes names that MR or was given to a deploy list that marks it. A plain yes for the env
    does not take it back in: asked again."""
    from _kit import decisions
    from bossy.lib.decide import word_kind
    from bossy.lib.deploy_supervise import bare_go, named_list
    recs = word_answers(decisions.records(), 'deploy', decision)
    if decision and not [r for r in recs if str(r.get('id')).lower() == str(decision).lower()]:   # decide check refuses it
        return []
    every = [d.get('target') for r in config.repos() for d in r.get('deploys') or [] if isinstance(d, dict) and d.get('target')]

    def on(r, e):   # an answer that names other targets only says nothing about e
        t = [t for t in every if any(deploy_covers(x, t) for x in rec_list(r)['list'])]
        return e in t or not t

    def named(r, lst=False):
        pin = deploy_word_pin(r)   # its text and -Mrs
        text, own = str(r.get('answer') or '') if lst else '', {}   # only in a list of what goes (named_list): a bare number of a no stays any repo's
        for m in re.finditer(r'([\w./-]+)!\d+((?:(?:\s*(?:,|&|\+|\band\b))+\s*!\d+\b)+)', text):   # 'java!1, !2; web!3': !2 is java's
            for b in re.findall(r'!\d+', m[2]) if config.repo_row(left_repo(m[1] + '!0')) else []:
                own[b] = f'{m[1]}{b}' if len(re.findall(rf'(?<![\w./-]){b}\b', text)) == 1 else b
        refs = [own.get(x, x) for x in [*rec_list(r)['refs'], *pin['mrs'], *pin['not']]]
        repos = {left_repo(x) for x in refs} - {''}
        return list(dict.fromkeys(x if left_repo(x) or len(repos) != 1 else f"{min(repos)}!{str(x).split('!')[-1]}" for x in refs))   # 'release!4 and !6': its one repo

    def shown(r):   # the MRs of the deploy list a yes was given to, and the answers that list marked LEFT OUT: it ends only those, never a no said after the list
        rows = r['list'].get('rows') if isinstance(r.get('list'), dict) else None
        rows = [x for x in rows.values() if isinstance(x, dict)] if isinstance(rows, dict) else []
        return [str(x) for w in rows for x in w.get('mrs') or []], {x for w in rows for x in w.get('held') or []}
    out = []
    for e in envs:
        cur = []
        for r in sorted(recs, key=_at):
            k, (listed, held) = word_kind(r), shown(r)
            lst = k == 'unclear' and named_list(r)
            refs = named(r, lst)
            if not (refs or listed) or not on(r, e):
                continue
            if k == 'yes':
                cur = [c for c in cur if not (refs and deploy_pin_covers({'mrs': refs}, c[1]) or str(c[0].get('id')) in held and not all(deploy_pin_covers({'not': [c[1]]}, x) for x in listed))]
            elif k != 'unclear' or not bare_go(r):
                said = named({**r, 'item': '', 'mrs': []}, True) if lst else []   # only what the answer itself lists goes
                cur += [(r, x) for x in refs if not (said and deploy_pin_covers({'mrs': said}, x)) and (not left_repo(x) or deploy_covers(left_repo(x), e))]   # another product's MR is no news here
        out += [c for c in cur if c not in out]
    return out


def left_repo(ref):
    """The repos[] name of an MR ref ('' = a bare !5: any repo's)."""
    n = str(ref).split('!')[0].split('/')[-1]
    return str((config.repo_row(n) or {}).get('name') or n).lower() if n else ''


def deploy_mr_no(decision, mrs, envs):
    """Why these named MRs may not go out (deploy_left_out), '' = nothing excludes them; no -Mrs while an exclusion stands: it cannot be checked.
    What the code itself carries: deploy_merge.carries_left_out."""
    out = deploy_left_out(decision, envs)
    for m in mrs:
        if hit := next((r for r, x in out if not deploy_pin_covers({'not': [x]}, m)), None):
            return f"{hit.get('id')} (\"{str(hit.get('answer'))[:60]}\", {hit.get('item')}) leaves out {m}: a newer yes for it, or deploy without it"
    if not mrs and out:
        return f"{out[0][0].get('id')} leaves out {out[0][1]}: pass -Mrs without it, or a new word"
    return ''


def deploy_session_open(d, items, repo=''):
    """A used deploy word still serves its own deploy: the asked envs are its own, under deploy.sessionHours, with no rollback word since and the
    row (repo > env; no repo: some row of the env) not recorded since (deploy record; with -Mrs only their repos)."""
    from _kit import log
    from bossy.lib.decide import _negative
    want = [str(x).lower() for x in items or [] if x]
    envs = [str(x).lower() for x in [*(d.get('usedFor') or []), *rec_list(d)['list']]]
    at = clock.parse(d.get('usedAt'), naive=True) if d.get('usedAt') else None
    if d.get('gate') != 'deploy' or d.get('usedBy') in ('guard', 'deploy record') or not at or not want or [x for x in want if x not in envs] \
            or (dt.datetime.now() - at).total_seconds() > params.num('deploy.sessionHours') * 3600:
        return False
    if [f for f in status.read_json_files(paths.kit_path('decisions')) if f.get('gate') == 'rollback' and f.get('status') == 'answered'
            and not _negative(f) and any(deploy_covers(x, w) for x in rec_list(f)['list'] for w in want) and (clock.parse(f.get('answeredAt'), naive=True) or dt.datetime.min) > at]:
        return False
    recs = [l for l in log.read_log(['deploy-log'], at) if l.get('event') == 'record']

    def name(r):
        return str((config.repo_row(r) or {}).get('name') or r).lower()

    def half(env, rp):   # a repo with two rows in the env (branches), one of them out on this word: its record is not the other's
        keys = [f"{r.get('name')}>{env}>{x.get('branch') or ''}".lower() for r in config.repos() if name(r.get('name')) == name(rp)
                for x in r.get('deploys') or [] if isinstance(x, dict) and str(x.get('target')).lower() == env]
        out = [k for k in keys if (d.get('rows') or {}).get(k)]
        return bool(out) and len(out) < len(keys)

    def over(env, rp):
        for l in [l for l in recs if str(l.get('target') or '').lower() == env]:
            named = {name(str(m).split('!')[0].split('/')[-1]) for m in l.get('mrs') or []}
            if not rp or not named or '' in named or (name(rp) in named and not half(env, rp)):
                return True
        return False
    for env in want:
        rps = [repo] if repo else [r.get('name') for r in config.repos() if env in [str(x.get('target')).lower() for x in r.get('deploys') or [] if isinstance(x, dict)]]
        if all(over(env, rp) for rp in rps or ['']):
            return False
    return True


def deploy_row(decision, repo, env, branch='', names=(), claim=False, state=None, by=''):
    """'' while the word may still deploy this row, else why not: one word deploys a row once. names: what this start ships (deploy MR iids, a tag,
    'run <time>'); the same names again = the same deploy, resumed; an MR that state(iid) calls closed never went out. claim: write names down, which uses the word (by)."""
    if not decision:   # the auto word: every merge
        return ''
    f = osp.join(paths.kit_path('decisions'), f'{decision}.json')
    key, names = f'{repo}>{env}>{branch}'.lower(), [str(n) for n in names]   # branch: one repo may have two rows in one env

    def read():
        d = read_json(f)
        return (d.get('rows') or {}).get(key) or [] if isinstance(d, dict) and isinstance(d.get('rows') or {}, dict) else None
    had = read()
    if had is None:
        return f'word {decision}: its record is unreadable ({f})'
    if not (names and set(names) <= set(had)):
        out = [n for n in had if not (n.isdigit() and state and state(n) == 'closed')]
        if out:
            return (f"word {decision} already serves {repo} -> {env} ({', '.join('!' + n if n.isdigit() else n for n in out)}): one word, one deploy; "
                    "finish that one, or a new word from a person")
        if claim:
            with locked(f):
                if read() != had:
                    return f'word {decision} was taken for {repo} -> {env} by another start: run it again'
                cur = read_json(f)
                if cur.get('status') != 'answered' or cur.get('usedBy') in ('guard', 'deploy record'):
                    return f'word {decision} was withdrawn or used while this start was checked'
                use = {} if cur.get('usedAt') else {'usedAt': paths.kit_stamp(), 'usedBy': by or 'unknown', 'usedFor': [env], 'usedRow': key}
                write_state(f, {**cur, **use, 'rows': {**(cur.get('rows') or {}), key: names}}, 2)
    return ''


def deploy_row_free(decision, repo, env, branch=''):
    """Give a claimed row back: its start is known to have deployed nothing; the word is unused again when that claim was its first use."""
    f, key = osp.join(paths.kit_path('decisions'), f'{decision}.json'), f'{repo}>{env}>{branch}'.lower()
    if not decision:
        return
    with locked(f):
        if isinstance(cur := read_json(f), dict) and key in (cur.get('rows') or {}):
            rows = {k: v for k, v in cur['rows'].items() if k != key}
            drop = ('usedAt', 'usedBy', 'usedFor', 'usedRow') if cur.get('usedRow') == key and not rows else ()
            write_state(f, {**{k: v for k, v in cur.items() if k not in drop}, 'rows': rows}, 2)


def word_block(d, want_mrs, commit, since, agent, items=None, repo=''):
    """Return reason an otherwise matching decision word cannot apply (used up or MR/commit outside pin), else ''."""
    ub = used_words(since).get(str(d.get('id')))
    if d.get('usedAt') and not ub:
        ub = str(d.get('usedBy') or '')
    own = d.get('gate') not in ('deploy', 'rollback') and bool(agent) and agent not in ('unknown', 'guard') and ub == agent and any(   # a deploy: one, whoever asks
        str(b.get('agent')) == agent and b.get('status') != 'left' for b in status.read_json_files(paths.kit_path('board')))
    if (d.get('usedAt') or ub is not None) and not own and (agent == 'guard' or not deploy_session_open(d, items, repo)):
        return f"{d.get('id')} already used" + (f" by {d.get('usedBy')} at {d.get('usedAt')}" if d.get('usedAt') else '')
    pn = deploy_word_pin(d)
    po = [m for m in want_mrs or [] if not deploy_pin_covers(pn, m)]
    c = str(commit or '').lower()
    if po or (c and pn['commit'] and (len(c) < 7 or not (c.startswith(pn['commit']) or pn['commit'].startswith(c)))):
        pin = ', '.join(x for x in [pn['commit'], *pn['mrs']] if x)
        return f"{d.get('id')} pinned ({pin}), not {', '.join(x for x in [*po, commit] if x)}"
    return ''


def deploy_list_covers(d, mr):
    """False: the yes was given to a deploy list (decide record -List) that does not hold this MR. A row may name no MR for a commit (older than the
    host's newest 100): the MR's own commits decide; an MR on the deploy branch by then goes out with it; a row without commits: merged before the yes. What ships is checked by commit (deploy_merge.unlisted)."""
    rows = d['list'].get('rows') if isinstance(d.get('list'), dict) else None
    if not isinstance(rows, dict):
        return True
    mine = [r for k, r in rows.items() if isinstance(r, dict) and left_repo(mr) in ('', left_repo(f"{str(k).split('>')[0]}!0"))]
    if not mine or any(r.get('heads') == ['?'] or r.get('mrs') and deploy_pin_covers({'mrs': r['mrs']}, mr) for r in mine):
        return bool(mine)
    g, (repo, _, n) = {}, str(mr).rpartition('!')
    with contextlib.suppress(Exception):
        g = host.invoke('mr.get', {'repo': host.host_project(repo, raw=True), 'n': n}) or {}
    if not g:   # not read: only a row that names its MRs proves it is missing
        return not all(r.get('mrs') for r in mine)
    shas = {str(g[k]) for k in ('merge_commit_sha', 'squash_commit_sha', 'sha') if g.get(k)}   # the decisions log keeps a commit row as text
    at, yes = clock.parse(g.get('merged_at'), naive=True), clock.parse(d.get('answeredAt') or d.get('at'), naive=True)
    from pokey.lib.deployed import local_ancestor
    co = (config.repo_row(left_repo(mr)) or {}).get('checkout')
    sent = lambda r: len(r.get('heads') or []) > 1 and any(local_ancestor(co, s, r['heads'][1]) for s in shas)   # noqa: E731 (on the deploy branch when the list was made, not live yet: it goes out with it)
    return any(any(s in str(c) for c in r['new'] for s in shas) or sent(r) if r.get('new') else not (at and yes and at > yes) for r in mine)


def deploy_listed(d, mrs):
    """The MRs the yes' deploy list holds (deploy_list_covers), in their order."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:   # param-ok: each waits on the host; one by one 18 of a beat's 24 s (01-02)
        return [m for m, ok in zip(mrs, pool.map(lambda m: deploy_list_covers(d, str(m)), mrs)) if ok]


def format_word_pin(d, mrs=()):
    """the WORD line's pin part, and the asked MRs its deploy list does not hold."""
    on = deploy_listed(d, mrs)
    off = [str(m) for m in mrs if m not in on]
    no = f" | NOT ON ITS LIST {d['list'].get('id')}: {', '.join(off)}: a new deploy list and yes" if off else ''
    pn = deploy_word_pin(d)
    if pn['pinned']:
        nt = f"; not {', '.join(pn['not'])}" if pn['not'] else ''
        return f"{no} | pin: {', '.join(x for x in [pn['commit'], *pn['mrs']] if x)}{nt} only"
    return no + (' | mode: full' if pn['full'] else '')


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
    if any(hit(x) or (m.startswith('!') and cn(str(x)).endswith(m)) for x in pin.get('not') or []):   # a bare !12 may be the excluded svc!12
        return False
    return not pin.get('mrs') or any(hit(x) for x in pin['mrs'])
