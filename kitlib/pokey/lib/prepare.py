"""pokey prepare: create a test-only run directory from a job (run.json, lead-notes.md skeleton, Left out); -RunDir: name it;
-Wait: detached once per job text. Usage: verb `prepare` (pokey.py VERBS). Last line RUN <summary JSON: runDir, file, counts>.
Exit codes: 0 ok · 1 crash · 2 usage · 4 WAITING (-Wait: run it again).
Sections: L15-130 guide doc · L133-516 deploy rows · L519-558 wait"""
import json, os, os.path as osp, re, shutil, subprocess, sys, time

from _kit import cli, paths
from _kit.jsonio import dumps, read_json, read_state, read_text, write_atomic
from pokey.lib.common import mem

POKEY_PY = osp.join(paths.KITLIB, 'pokey', 'pokey.py')
JOB_KEYS = {'runFolder', 'target', 'name', 'kitDir', 'runSettings', 'lists', 'statuses', 'tasks', 'exclude', 'all', 'mine', 'assignee'}


# ---- guide doc: the process docs entry qa.guideDoc (unset: the first); none = the task text guides
def guide_doc_spec():
    """Get-QaGuideDocSpec -> {key, label, rx, legacy} | None."""
    from _kit.config import setting
    from pokey.lib.common import process_docs
    docs = process_docs()
    want = str(setting('qa.guideDoc', '') or '')
    from _kit.steps import off_under
    want = '' if want in off_under('steps.docs.') else want   # its docs step is off: the first required doc, else the task text
    keys = [d['key'] for d in docs]
    at = keys.index(want) if want in keys else (-1 if want else next((i for i, d in enumerate(docs) if d['required']), None))
    if at is None:   # no required doc (steps.docs.* off): the task text guides
        return None
    if at < 0:
        raise RuntimeError(f"qa.guideDoc '{want}' is not a process docs key ({', '.join(keys)})")
    d = docs[at]
    legacy = {'testing-doc': 'human', 'testing-ai': 'ai'}.get(d['key']) if d['key'].lower().startswith('testing-') else ['human', 'ai'][min(at, 1)]
    return {'key': d['key'], 'label': d['label'], 'rx': d['linkRx'], 'legacy': legacy}


def guide_doc_url(description, track, spec):
    """Get-QaGuideDocUrl: a '<label>: [x](url)' line in the task text, else the tracking file's docs.<key> (older: docs.human / docs.ai)."""
    if not spec:
        return None
    m = re.search(rf"(?im)(?:{spec['rx']}):\*{{0,2}}\s*\[[^\]]*\]\((?P<u>https?://[^)\s]+)\)", description or '')
    if m:
        return m.group('u')
    docs = (track or {}).get('docs') if isinstance(track, dict) else None
    v = (mem(docs, spec['key']) or mem(docs, spec['legacy'])) if docs else None
    return str(v) if v else None


def task_mrs(description, track):
    """The task's MRs: tracking file first, else MR links in its text."""
    from _kit.host import MR_SEG_RX, mr_url_parts
    mrs = [x for x in (((track or {}).get('track') or {}).get('mrs') or []) if x]
    if not mrs:
        mrs = list(dict.fromkeys(f"{mu['repo'].split('/')[-1]}!{mu['n']}" for u in re.findall(rf'(?i)https?://\S+?/{MR_SEG_RX}/\d+', description or '')
                                 if (mu := mr_url_parts(u))))
    return mrs


def left_out_cleared(tid, reason, task=None):
    """True when a run's saved left-out reason ('no MRs' / 'no "<doc>" link') no longer holds on the live task (the run.json snapshot is old)."""
    why = str(reason or '')
    if not re.match(r'^(no MRs|no ".*" link)', why, re.I):
        return False
    from _kit import tracker
    task = (tracker.get_task(str(tid)) if task is None else task) or {}
    if not task.get('name'):
        return False
    if tracker.status_is(str(task.get('status') or ''), 'closed'):
        return True   # nothing left to test
    trk = read_json(paths.task_file(tid))
    trk = trk if isinstance(trk, dict) else None
    desc = str(task.get('description') or '')
    if not task_mrs(desc, trk):
        return False
    spec = guide_doc_spec()
    return not spec or bool(guide_doc_url(desc, trk, spec))


def left_out_fix(tid, why):
    """Get-QaLeftOutFix: a left-out task's fix route; '' = nothing to fix (not live / waits on / other product: a person's deploy word)."""
    for rx, fix in ((r'^no MRs', f'devy (track): link its MRs: bossy.py track add -Task {tid} -Mrs <repo>!<iid>'),
                    (r'^no ".*" link', f'devy (finish): write the human testing doc and link it on {tid} (crafty ship.md finish)'),
                    (r'^not readable', f'coordinator: check the task id {tid} in the tracker'),
                    (r'^(no )?qa\.targets', f"kitty: a qa.targets rule for {tid}'s repos (kit.local.json)")):
        if re.search(rx, why or '', re.I):
            return fix
    return ''


def copy_guide(kept, dest):
    """Copy-QaGuide: the kept testing doc's head + its newest '## <env> run <date>' / '## Round <n> — <date>' section without its
    '### Evidence index'; older runs only named (a 1494-line guide filled testers' context)."""
    gl = (read_text(kept) or '').splitlines()
    rx = re.compile(r'^## (?!#).*\b(?:run|round \d+\W+)\s*(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)', re.I)
    runs = [(i, m.group(1)) for i, ln in enumerate(gl) if (m := rx.search(ln))]
    if not runs:
        shutil.copyfile(kept, dest)
        return
    at = max(runs, key=lambda r: r[1])[0]
    end = next((i for i in range(at + 1, len(gl)) if re.match(r'^## (?!#)', gl[i])), len(gl))
    sec = gl[at:end]
    ev = next((i for i, ln in enumerate(sec) if re.match(r'^###\s+Evidence index', ln, re.I)), None)
    ev_n = 0
    if ev is not None:
        ev_end = next((i for i in range(ev + 1, len(sec)) if re.match(r'^#{2,3} ', sec[i])), len(sec))
        ev_n = len([x for x in sec[ev:ev_end] if re.match(r'^\|\s*\[', x)])
        sec = sec[:ev] + sec[ev_end:]
    older = len(runs) - 1
    cut = ' and '.join(x for x in (f'older runs ({older})' if older else '', f"the newest run's evidence index ({ev_n} files)" if ev_n else '') if x)
    body = gl[:runs[0][0]] + sec + (['', f'> Not copied: {cut}. In {kept} (read a range when a retest needs one)'] if cut else [])
    _write_lines(dest, '\n'.join(body))


def add_guide_map(path, min_lines=150, cap=40):
    """A guide over `min_lines` gets a 'Sections: L<a>-<b> <title> · ...' line under its title: testers read ranges, not 30k tokens."""
    gl = (read_text(path) or '').splitlines()
    if len(gl) <= min_lines or any(x.startswith('Sections:') for x in gl[:4]):
        return
    hd = [i for i, ln in enumerate(gl) if i and re.match(r'^#{2,3} \S', ln)] or [i for i, ln in enumerate(gl) if i and re.match(r'^[A-Za-z][^|#]{0,60}:\s*$', ln)]
    if not hd:
        return
    sh = 2   # the map line + a blank line shift every range
    sec = ' · '.join(f"L{i + 1 + sh}-{(hd[k + 1] if k + 1 < len(hd) else len(gl)) + sh} {gl[i].lstrip('# ').rstrip(':')[:30]}" for k, i in enumerate(hd[:cap]))
    if len(hd) > cap:
        sec += f' · L{hd[cap] + 1 + sh}-{len(gl) + sh} (rest)'
    _write_lines(path, '\n'.join([gl[0], f'Sections: {sec}', '', *gl[1:]]))


def _write_lines(path, text):
    """Set-Content -Encoding utf8: no BOM, a closing newline."""
    with open(path, 'w', encoding='utf-8', newline='') as h:
        h.write(text + '\n')


# ---- deploy rows: deployed-checks rows -> not live / local parts / another product
PROBE = {}   # one deployed Probe per prepare: a process per task re-asked the host for every deploy branch (6 tasks: 32 s fresh, 5 s shared)
DEPLOYS = {}   # deploy-log records, read once per prepare (deploy_records)


def deployed_rows(mrs, target):
    """`pokey.py deployed` rows in-process -> [{mr, state, detail, ...}]; the run's shared Probe answers each branch, CI run and MR once."""
    from pokey.lib import deployed as dp
    p = PROBE.get('p') or PROBE.setdefault('p', dp.Probe())
    rows = [x for x in dp.deployed_rows(mrs, target, probe=p) if isinstance(x, dict)]
    p.memo = {k: v for k, v in p.memo.items() if v is not None}   # a failed host / ssh answer is asked again for the next task
    return rows


def split_live_parts(dep):
    """Split deploy status rows into blocking notLive entries and NO-TARGET MRs eligible for local fallback."""
    not_live = [r for r in dep if not re.match(r'^(DEPLOYED|N/A|MANUAL)', str(r.get('state') or ''), re.I)]
    no_tgt = [r for r in not_live if str(r.get('state') or '').upper() == 'NO-TARGET']
    if no_tgt and len(no_tgt) == len(not_live) and [r for r in dep if re.match(r'^DEPLOYED', str(r.get('state') or ''), re.I)]:
        return {'notLive': [], 'local': [str(r.get('mr') or '') for r in no_tgt]}
    return {'notLive': not_live, 'local': []}


def waits_on_not_live(tid, tk, target, dep_fn=deployed_rows):
    """Return prerequisite task IDs whose MRs are not yet live on target, or with no known MR and no closed or live status (keeps task untested, never failedTesting)."""
    from _kit import tracker
    from pokey.lib.common import task_waits_on
    out = []
    for w in task_waits_on(tid, tk):
        wm = [x for x in (((read_state(paths.task_file(w)) or {}).get('track') or {}).get('mrs') or []) if x]
        if split_live_parts(dep_fn(wm, target))['notLive'] if wm else not _live_status(tracker, w):
            out.append(w)
    return out


def _live_status(tracker, tid):
    """The task is closed or already deployed by its status; not read: False."""
    try:
        return tracker.status_is(str((tracker.get_task(tid) or {}).get('status') or ''), ['promoted', 'inTest', 'closed'])
    except Exception:
        return False


def deploy_records():
    """deploy-log record events (deploys.py record), read once per prepare or results saved."""
    from _kit.clock import parse as parse_time
    from _kit.log import read_log
    if 'r' not in DEPLOYS:
        DEPLOYS['r'] = [o for o in read_log(['deploy-log'], parse_time('1970-01-02T00:00:00+00:00')) if o.get('event') == 'record']
    return DEPLOYS['r']


def last_deploy(mrs, target, records):
    """The newest deploy-log record time of any of mrs ('repo!12' refs, a list or a comma list) on target; none: None."""
    from _kit.clock import parse as parse_time
    leaf = lambda v: re.sub(r'^.*/(?=[\w.-]+!\d+$)', '', str(v or '').strip())
    refs = lambda vs: {leaf(v) for m in vs for v in re.split(r'[,\s]+', str(m)) if v}
    own = refs(mrs if isinstance(mrs, list) else [mrs])
    return max((t for o in records if str(o.get('target') or '') == target and (t := parse_time(o.get('at')))
                and own & refs([*(o.get('mrs') or []), *(o.get('batch') or [])])), default=None)


def tested_on_deploy(tid, mrs, target, records):
    """The task's newest complete published result on target (task index envRuns: no NOT_TESTED, no PENDING) after last_deploy of its
    MRs there; an MR without a record (its deploy unproven, maybe a newer fix) or none newer: None. A rerun selection leaves it out (dec-stopped)."""
    from _kit.clock import parse as parse_time
    deps = [last_deploy(m, target, records) for m in mrs]
    dep = max(deps) if deps and all(deps) else None
    runs = [(t, e) for e in (read_state(paths.task_file(tid)) or {}).get('envRuns') or [] if isinstance(e, dict) and str(e.get('env') or '') == target
            and not int(e.get('notTested') or 0) and not int(e.get('pending') or 0) and (t := parse_time(e.get('tested') or e.get('at')))]   # tested: before a later publish
    t, e = max(runs, key=lambda x: x[0], default=(None, None))
    return e if dep and t and t > dep else None


def deploy_group(name):
    """A qa.targets group the settings document for deployed envs (qa.targets.<name>, not local): its items may resolve by deployment."""
    rows = osp.join(osp.dirname(paths.KITLIB), 'skills', 'crafty', 'references', 'settings-keys.md')   # a config key's row (kitbag settings keys)
    return name != 'local' and f'| `qa.targets.{name}` |' in (read_text(rows) or '')


def live_target(mrs, targets, dep_fn=None):
    """The first target where every MR is live (DEPLOYED / N/A / MANUAL, one DEPLOYED, not all N/A for another target); none: ''."""
    for t in targets:
        dep = (dep_fn or deployed_rows)(mrs, t)
        if not other_target(dep) and not split_live_parts(dep)['notLive'] and any(re.match(r'^DEPLOYED', str(r.get('state') or ''), re.I) for r in dep):
            return t
    return ''


def other_target(dep):
    """Return True when all deploy rows are N/A and at least one explicitly cites another target ('n/a for <t>')."""
    rows = [r for r in dep or [] if r]
    return bool(rows) and all(str(r.get('state') or '').upper() == 'N/A' for r in rows) and any(
        str(r.get('detail') or '').lower().startswith('n/a for ') for r in rows)


# ---- prepare
def _cell(text):
    return re.sub(r'\s+', ' ', str(text or '')).replace('|', '\\|')


def run_line(run_dir, run):
    """The RUN line: counts + the run.json path; the run stays in that file (a step Reads it), never in stdout."""
    return 'RUN ' + json.dumps({'runDir': run_dir, 'file': osp.join(run_dir, 'run.json').replace('\\', '/'), 'itemCount': len(run.get('items') or []),
                                'leftOut': len(run.get('left') or [])}, ensure_ascii=False, separators=(',', ':'))


def prepare(*, job='', run_dir='', wait: int = -1):
    """Create or inspect a test run directory for -Job / -RunDir, emitting last line run_line()."""
    if run_dir:
        rf = osp.join(run_dir, 'run.json')
        if not osp.exists(rf):
            raise RuntimeError(f'no run.json in {run_dir}')
        print(run_line(run_dir, json.loads(read_text(rf))))
        return 0
    if not job:
        cli.stop('usage: pokey.py prepare -Job <job JSON | file> [-Wait <s>] | -RunDir <run>')
    job_file = osp.isfile(job)
    job_base = f"{job}.{paths.hash_text((read_text(job) or '').strip())[:8].lower()}" if job_file else ''
    if wait >= 0:
        line = wait_prepare(job, job_base, wait)
        print(line)
        return 4 if line.startswith('WAITING ') else 0
    for line in _prepare(job, job_file, job_base):
        print(line)
        sys.stdout.flush()
    return 0


def _prepare(job, job_file, job_base):
    from _kit import tracker
    from _kit.config import conf, setting, value
    from _kit.status import limit_words
    from _kit.markdown import format_doc
    from pokey.lib.common import kit_cmd, naming_next
    from pokey.lib.targets import pokey_targets, resolve_target, target_local_env
    jb = json.loads(read_text(job) if job_file else job)
    PROBE.clear()
    DEPLOYS.clear()
    if not isinstance(jb, dict) or not (jb.get('runFolder') and jb.get('target')):
        raise RuntimeError('prepare: the job needs runFolder and target')
    if bad := sorted(set(jb) - JOB_KEYS):   # an unread key (a mistyped select) never widens to every deployed task
        raise RuntimeError(f"prepare: unknown job key(s) {', '.join(bad)}: name tasks as tasks: [ids]; nothing created")
    nz = lambda v: [x for x in (v if isinstance(v, list) else [v]) if x]
    if isinstance(jb.get('tasks'), str):   # 'a, b': two task ids
        jb['tasks'] = re.split(r'[\s,]+', jb['tasks'])
    if 'tasks' in jb and not nz(jb['tasks']):
        raise RuntimeError('prepare: tasks names no task id: name ids, or drop tasks for a status sweep; nothing created')
    if nz(jb.get('tasks')) and not [t for t in nz(jb['tasks']) if (tracker.get_task(str(t)) or {}).get('name')]:
        raise RuntimeError(f"prepare: none of the named tasks {', '.join(map(str, nz(jb['tasks'])))} is readable in the tracker: nothing selected, nothing created")
    given = []   # the run names made here
    new_run_id = lambda kind: given.append(kind) or naming_next(kind, str(jb.get('name') or ''))
    target = str(jb['target'])
    tlist, by_deploy = pokey_targets()['data'].get('targets') or {}, []   # a missing logins file: refused here, nothing created
    if not setting(f'qa.targets.{target}', None) and not resolve_target(tlist, target):   # testy-17: group 'test' made every MR NO-TARGET
        by_deploy = [t for t in tlist if deploy_group(target) and resolve_target(tlist, t) and not target_local_env(t)]
        if not by_deploy:
            raise RuntimeError(f"prepare: target '{target}' is no targets.local.json entry and no qa.targets.{target} group: name an env, or add the group (kit.local.json); nothing created")
    # <testy-id> -> testy-<name words>; a date placeholder or a leading '-': the testy run name, never a date
    def run_folder():
        d = str(jb['runFolder'])
        if m := re.search(r'<(?P<k>[a-z]+)-id>', d, re.I):
            d = re.sub(r'<[a-z]+-id>', new_run_id(m.group('k')).replace('\\', '\\\\'), d, flags=re.I)
        if re.search(r'<[yMdHms][^<>]*>', d, re.I):
            d = re.sub(r'-(?=$|[\\/])', '', re.sub(r'(?:<[yMdHms][^<>]*>[-_]?)+', lambda _: f"{new_run_id('testy')}-", d, flags=re.I))
        if not osp.isabs(d):
            d = osp.join(osp.dirname(conf().kit), d)   # from the workspace root, never this cwd
        if osp.basename(d.rstrip('\\/')).startswith('-'):
            d = osp.join(osp.dirname(d.rstrip('\\/')), new_run_id('testy') + osp.basename(d.rstrip('\\/')))
        return d
    used = lambda p: osp.isdir(p) and any(fs for _, _, fs in os.walk(p))
    d = run_folder()
    while given and len(given) < 200 and used(d):   # the name list knows no folder made under a typed name: the next number
        d = run_folder()
    if used(d):
        raise RuntimeError(f'prepare: {d} exists with files: pass another name, or launch with {{ runDir }}')
    os.makedirs(osp.join(d, 'guides'), exist_ok=True)
    d = osp.abspath(d).replace('\\', '/')
    lists = nz(jb.get('lists')) or nz(value('trackerLists', [])) or ['']
    sts = nz(jb.get('statuses')) or [x for x in ('inTest', 'promoted', 'review', 'inProgress') if not tracker.status_off(x)][:1]
    ids = nz(jb.get('tasks'))
    cand, n_tracked = _candidates(jb, lists, sts, nz)
    n_list = len(cand) - n_tracked
    # mine: on for a sweep nobody narrowed (tracker.mineOnly); named tasks, lists, assignee or all widen it; explicit mine wins
    mine_on = False if jb.get('all') else bool(jb['mine']) if jb.get('mine') is not None else tracker.mine_only() and not ids and not nz(jb.get('lists'))
    owner = [x for x in (tracker.person(str(jb['assignee'])) if jb.get('assignee') else tracker.me() if mine_on else []) if x]
    if (mine_on or jb.get('assignee')) and not owner:
        raise RuntimeError("prepare: the tracker's login user is unknown (tracker.owner in kit.local.json), so 'mine' selects nothing: name tasks, or pass all")
    job_t = {'target': target, 'rules': setting(f'qa.targets.{target}', None), 'by_deploy': by_deploy, 'local': None}
    g_spec = guide_doc_spec()
    items, left, by_doc = [], [], {}
    for tid in list(cand):
        tk = tracker.get_task(tid) or {}
        nm = str(tk.get('name') or '')
        if nm and owner and not tracker.assigned(tk.get('assignees'), owner):
            continue
        it, doc, why = _item_for(tid, tk, nm, cand[tid], job_t, g_spec) if nm else (None, '', 'not readable in the tracker')
        if why:
            left.append({'id': tid, 'name': nm, 'reason': why, 'fix': left_out_fix(tid, why)})
            continue
        share = (doc, it.get('target'), it.get('localEnv'))
        if share in by_doc:   # tasks sharing a doc and its environment = one item
            by_doc[share]['subtasks'].append(it['subtasks'][0])
            continue
        it['code'] = f'T{len(items) + 1}'
        _add_guide(it, f"{d}/guides/{it['code']}.md", tk, doc, g_spec)
        items.append(it)
        by_doc[share] = it
    # 5. run.json + lead-notes.md; title: 25 words at most
    rs = jb.get('runSettings') if isinstance(jb.get('runSettings'), dict) else {}
    run = {'name': str(jb.get('name') or ''), 'label': _run_label(items), 'started': paths.kit_stamp(),
           'title': limit_words(f"{target}: {'; '.join(i['title'] for i in items)}", 25, f'+{len(items)}-items'), 'target': target,
           'kitDir': str(jb.get('kitDir') or ''), 'runDir': d, 'mandate': nz(rs.get('mandate')), 'tracker': {**(rs.get('tracker') if isinstance(rs.get('tracker'), dict) else {}), 'list': str(lists[0])}, 'items': items, 'left': left}
    for k in rs:
        if k and k not in run:
            run[k] = rs[k]
    write_atomic(f'{d}/run.json', dumps(run))
    write_atomic(f'{d}/lead-notes.md', format_doc('lead-notes', {
        'name': osp.basename(d), 'in': len(items), 'out': len(left), 'of': len(cand), 'statuses': ' / '.join(map(str, sts)), 'target': target,
        'lists': str(n_list), 'offList': str(n_tracked),
        'items': [{'item': f"{i['code']} {_cell(i['title'])}", 'state': f"envy.py status -Env {i['localEnv']}: every MR commit running?" if i.get('localEnv') else 'to check'} for i in items],
        'left': [{'task': f"{x['id']} {_cell(x['name'])}", 'reason': _cell(x['reason'])} for x in left]}))
    yield f'prepared {d}: {len(items)} item(s), {len(left)} left out of {len(cand)} (lists {n_list}, tracked off-list {n_tracked})'
    lfx = [x for x in left if x['fix']]
    for x in lfx:
        yield f"LEFT-OUT {x['id']}: {x['reason']} -> {x['fix']}"
    if lfx:   # the coordinator acts at once (bossy E6)
        msg = f"LEFT-OUT {len(lfx)} task(s) of {osp.basename(d)}: " + ' · '.join(f"{x['id']} {x['reason']} -> {x['fix']}" for x in lfx)
        try:
            kit_cmd('bossy', 'board', 'msg', '-Agent', osp.basename(d), '-To', 'coordinator', '-Kind', 'blocked', '-Text', msg[:1900], timeout=120)   # param-ok: hang bound
        except Exception:
            pass
    line = run_line(d, run)
    if job_file:
        write_atomic(f'{job_base}.run', line)
    yield line


def _candidates(jb, lists, sts, nz):
    """1. candidates: lists x statuses, plus tasks, minus exclude -> ({task id: its list}, tracked tasks a list sweep missed)."""
    from _kit import tracker
    from _kit.clock import now, parse as parse_time
    from _kit.jsonio import read_tracking
    from _kit.params import param
    ids, st_pick = nz(jb.get('tasks')), nz(jb.get('statuses'))
    is_st = lambda s, x: tracker.status_is(str(s or ''), x) or str(s or '').lower() == str(x).lower()
    cand = {}
    if ids:   # named tasks: exactly those plus their subtasks (in statuses when given, else open ones)
        for tid in ids:
            cand[str(tid)] = ''
            for sub in ((tracker.get_task(str(tid)) or {}).get('subtasks') or []):
                if sub.get('id') and (any(is_st(sub.get('status'), x) for x in st_pick) if st_pick else not tracker.status_is(str(sub.get('status') or ''), 'closed')):
                    cand[str(sub['id'])] = ''
    else:
        for ls in lists:
            for st in sts:
                for row in tracker.get_tasks(str(ls), str(st)) or []:
                    if row.get('id'):
                        cand[str(row['id'])] = str(ls)
    n_tracked = 0   # tracked tasks a list sweep misses, merged within deploy.doneLookbackDays, live status in a selected role
    if not ids and not nz(jb.get('lists')):
        lb = float(param('deploy.doneLookbackDays') or 0)
        for o in (read_tracking().get('tasks') or {}).values():
            at = parse_time(o.get('doneAt')) if isinstance(o, dict) else None
            if not (at and o.get('task') and o.get('done')) or str(o['task']) in cand or (now() - at).total_seconds() / 86400 > lb:
                continue
            try:
                lt = tracker.get_task(str(o['task']))
            except Exception:
                lt = None
            if lt and any(is_st(lt.get('status'), x) for x in sts):
                cand[str(o['task'])] = ''
                n_tracked += 1
    for tid in nz(jb.get('exclude')):
        cand.pop(str(tid), None)
    return cand, n_tracked


def _item_for(tid, tk, nm, in_list, job_t, g_spec):
    """2-4: one readable task -> (run item, its guide doc, '') or (None, '', why it is left out).
    job_t: {target, rules (qa.targets.<target>), by_deploy (deployed targets of a rule-less group), local (the target's env, cached)}."""
    from _kit.host import host_project, invoke
    from pokey.lib.targets import qa_lanes, target_local_env
    target, tgt_rules, by_deploy = job_t['target'], job_t['rules'], job_t['by_deploy']
    # 2. MRs (tracking, else MR links in the description) and the human testing doc
    trk = read_json(paths.task_file(tid))
    trk = trk if isinstance(trk, dict) else None
    mrs = task_mrs(str(tk.get('description') or ''), trk)
    doc = guide_doc_url(str(tk.get('description') or ''), trk, g_spec)
    if not mrs:
        return None, '', 'no MRs (tracking or task links)'
    if g_spec and not doc:
        return None, '', f'no "{g_spec["label"]}:" link'
    doc = doc or f'task:{tid}'   # no guide doc configured: the task text is the guide
    # 3. target: the job's target names a targets.local.json entry, else the first qa.targets rule that matches
    it = {'code': '', 'title': nm, 'guideFile': '', 'lane': next(iter(qa_lanes())), 'subtasks': [{'id': tid, 'name': nm, 'mrs': ', '.join(mrs), 'status': str(tk.get('status') or '')}]}
    if tgt_rules:
        repo_names = [x.split('!')[0] for x in mrs]
        got, cut = {}, []

        def mr_paths():   # asked once; a cut or unread list cannot prove a path is absent (K68s)
            if 'p' not in got:
                got['p'] = []
                for x in mrs:
                    r0 = x.split('!')
                    ch = invoke('mr.changes', {'repo': host_project(r0[0], raw=True), 'n': r0[1]}) or {'overflow': True}   # None: not read
                    if ch.get('overflow') or len(ch.get('changes') or []) >= 100:
                        cut.append(x)
                    got['p'] += [str(c.get('new_path') or '') for c in ch.get('changes') or []]
            return got['p']
        hit = cut_rule = None
        for rule in (tgt_rules if isinstance(tgt_rules, list) else [tgt_rules]):
            if ((not rule.get('lists') or in_list.lower() in [str(x).lower() for x in rule['lists']]) and
                    (not rule.get('repos') or [r for r in repo_names if r.lower() in [str(x).lower() for x in rule['repos']]]) and
                    (not rule.get('nameRegex') or re.search(rule['nameRegex'], nm, re.I))):
                if not rule.get('pathRegex') or [p for p in mr_paths() if re.search(rule['pathRegex'], p, re.I)]:
                    hit = rule
                    break
                if cut:
                    cut_rule = rule
                    break
        if cut_rule:
            return None, '', (f"qa.targets.{target} rule -> {cut_rule.get('target')}: {', '.join(cut)} changes list cut by the host or not read, pathRegex unprovable "
                              "(name the task's target in the job)")
        if not hit:
            return None, '', f'no qa.targets.{target} rule matches'
        it['target'] = str(hit.get('target') or '')
        if hit.get('localEnv'):
            it['localEnv'] = str(hit['localEnv'])
    elif by_deploy:   # a documented group with no rules: the first deployed target holding every MR
        it['target'] = live_target(mrs, by_deploy)
        if not it['target']:
            return None, '', f"not live on any of {', '.join(by_deploy)} (qa.targets.{target} has no rules: the deployed targets were tried)"
    else:
        it['target'] = target
        if job_t['local'] is None:
            job_t['local'] = target_local_env(target) or ''
        if job_t['local']:
            it['localEnv'] = job_t['local']   # a local target: envy deploys what is missing (lead)
    if it.get('localEnv'):
        return it, doc, ''
    # 4. live: every MR deployed on the target (N/A, MANUAL count as in; all N/A for this target: left out)
    dep = deployed_rows(mrs, it['target'])
    if other_target(dep):
        return None, '', f"other product / target: {', '.join(mrs)} N/A on {it['target']} (no change for it)"
    lp = split_live_parts(dep)
    if lp['local']:
        it['localParts'] = lp['local']
    if lp['notLive']:
        return None, '', f"not live on {it['target']}: " + ', '.join(f"{r.get('mr')} {r.get('state')}" for r in lp['notLive'])
    if wo := waits_on_not_live(tid, tk, it['target']):
        return None, '', f"waits on {', '.join(wo)}: not deployed on {it['target']} yet, or no known MR (untested, not failedTesting)"
    leaf = lambda v: str(v or '').split('/')[-1]
    away = {leaf(r.get('mr')) for r in dep if str(r.get('state') or '').upper() == 'N/A'}   # never deployed here: no record to ask for
    if done := tested_on_deploy(tid, [m for m in mrs if leaf(m) not in away], it['target'], deploy_records()):
        return None, '', (f"tested on this deploy: {done.get('run')} {done.get('code')}, pass {done.get('pass')} fail {done.get('fail')} ({done.get('at')}); "
                          'to test again: pokey.py retest')
    return it, doc, ''


def _add_guide(it, gf, tk, doc, g_spec):
    """The item's guide file: the kept testing doc, else the task text (no doc configured), else a pointer to the doc."""
    tid, nm = it['subtasks'][0]['id'], it['title']
    kept = osp.join(paths.kit_path('docs'), f'{tid}_testing-doc.md')
    if osp.exists(kept):
        copy_guide(kept, gf)
    elif doc.startswith('task:'):
        _write_lines(gf, f"# Guide: {nm}\n\nNo testing doc required (process.docs, steps.docs.*): test what the task text below and its MRs ask.\n\n{tk.get('description') or ''}")
    else:
        _write_lines(gf, f"# Guide: {nm}\n\n{g_spec['label']}: {doc} (no kept copy: read the doc itself, fully, before the first check)")
    add_guide_map(gf)
    it['guideFile'] = gf
    if not doc.startswith('task:'):
        it['guideUrl'] = doc


def _run_label(items):
    """'<KEY> <short title>' (+N more items) of the first item; no key: ''."""
    from _kit.status import limit_words
    from pokey.lib.common import remove_name_key, task_key
    lk = task_key(str(items[0]['subtasks'][0]['id'])) if items else ''
    if lk and (m := re.match(r'^(?:\[[^\]]+\]\s*)?(?:[^:]{1,30}:\s*)?(?P<t>.+)$', remove_name_key(items[0]['title']))):
        return f"{lk} {limit_words(m.group('t'), 7)}" + (f' +{len(items) - 1}' if len(items) > 1 else '')
    return ''


# ---- wait: prepare runs detached once per job text; each call waits <= s for its RUN line, else WAITING
def wait_prepare(job, base, seconds):
    """Wait-QaPrepare: a slow prepare in a step's foreground gave no RUN line; an agent's background shell dies with it."""
    from _kit.params import param
    from _kit.proc import pid_alive, pid_start, python_exe, spawn_hidden
    if not base:
        cli.stop('prepare -Wait needs -Job <file>')
    out_f, pid_f, log_f = f'{base}.run', f'{base}.pid', f'{base}.log'
    if osp.exists(out_f):
        try:
            old_dir = str(json.loads(re.sub(r'^RUN ', '', read_text(out_f) or '')).get('runDir') or '')
        except (ValueError, AttributeError):
            old_dir = ''
        old = (read_json(osp.join(old_dir, 'run.json')) or {}).get('items') or [] if old_dir else []
        done = bool(old) and all(any(osp.isfile(osp.join(old_dir, str(i.get('code')), n)) for n in ('finalize.json', 'held.json')) for i in old)   # no item open: choose again
        if done or time.time() - osp.getmtime(out_f) > 7200 or not (old_dir and osp.exists(osp.join(old_dir, 'run.json'))):   # param-ok: 2 h old = another run of the job
            for f in (out_f, pid_f):   # an older run of the same job, or its folder gone: select again
                if osp.exists(f):
                    os.remove(f)

    def holder():
        lo = read_json(pid_f)
        return lo if isinstance(lo, dict) and lo.get('pid') and pid_alive(lo['pid'], lo.get('start')) else None
    if not osp.exists(out_f) and not holder():
        with open(log_f, 'w') as lo, open(log_f + '.err', 'w') as le:
            p = spawn_hidden([python_exe(), '-X', 'utf8', POKEY_PY, 'prepare', '-Job', job], stdin=subprocess.DEVNULL, stdout=lo, stderr=le,
                             close_fds=True)
        write_atomic(pid_f, json.dumps({'pid': p.pid, 'start': pid_start(p.pid)}))
    from _kit.os_ import wait_change
    held = holder()   # the RUN file's folder changes or the holder exits; returns under the cap: the step reruns it
    wait_change(lambda: osp.exists(out_f) or not holder(), [osp.dirname(osp.abspath(out_f))], min(seconds, float(param('guard.fgTimeoutMaxSec') or 120) - 30), 2,
                pids=[held['pid']] if held else ())
    if osp.exists(out_f):
        return (read_text(out_f) or '').rstrip()
    if lh := holder():
        return f"WAITING prepare still running (pid {lh['pid']}, log {log_f}): run the same command again"
    if osp.exists(pid_f):
        os.remove(pid_f)
    tail = [x for f in (log_f, log_f + '.err') for x in (read_text(f) or '').splitlines()[-3:]]
    raise RuntimeError(f"prepare stopped without a RUN line (log {log_f}): {' | '.join(tail)}")
