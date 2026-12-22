"""Outcomes (port of bossy/lib/outcomes.py): result signals for the learning loop: per-task outcome rows (.state/outcomes.jsonl,
one row per state change), their summary (learny prep digest, dashboard Delivery band), retro due, signal groups,
collisions, decision records, run end, decision loops, launch tasks, the param verb body, CI-raised tasks, planned areas, QA days.
Standing rules live in decide_rules.py, the learny step and the issue ledger in learny.py (both re-exported here).
Usage: library of bossy.py verbs: param (param_verb), launch -Done / -Self / -Tasks / -Check (complete_launch_done, launch_task_steps,
launch_tasks_verb, test_launch_tasks), board leave (leave_miss, leave_check), track (track_add_per_task, add_area_subtask_track,
planned_areas, ci_task, close_ci_task); hooks (hooks.py): supervise_flags_outcomes, supervise_flags_area_tasks, close_finished_runs_rows.
Exit codes: verb bodies return 0 ok · 1 problem · 2 usage (printed lines first, as the ps1).
Sections: L23-155 helpers · L158-440 outcomes · L443-955 summary · L958-993 retro due · L996-1026 collisions ·
  L1029-1121 decisions · L1124-1292 run end · L1295-1818 decision loops · L1821-1926 params · L1929-2019 ci tasks ·
  L2022-2086 planned · L2089-2134 qa · L2137-2237 step results · L2240-2265 moved
"""
import contextlib, datetime, functools, glob, importlib, json, math, os, re, sys, time
import os.path as osp

from _kit import config, fmt, host, jsonio, locks, log, markdown, os_, params, paths, proc
from _kit.clock import stored as _stamp
from _kit.config import uniq as _uniq
from _kit.fmt import value_text as _s
from bossy.lib import util
from bossy.lib.util import parse_at

# ---- helpers: time, parsing, cross-area calls
MIN = datetime.datetime(1970, 1, 2, tzinfo=datetime.timezone.utc)   # [datetime]::MinValue (a log read from the start)
UTC = datetime.timezone.utc


def _at(v):
    return util.parse_at(v)


def _aware(v):
    """A stats cutoff -> aware datetime (naive = local), None for none / datetime.min (usage.stats_cutoff)."""
    if not isinstance(v, datetime.datetime) or v.replace(tzinfo=None) <= MIN.replace(tzinfo=None):
        return None
    return v if v.tzinfo else v.astimezone()


def _warn(msg):
    print(f'WARNING: {msg}', file=sys.stderr)


def _out(lines):
    for x in lines if isinstance(lines, (list, tuple)) else [lines]:
        if x is not None:
            print(x)


_list = functools.partial(fmt.as_list, drop_empty=True)   # @($x | Where-Object { $_ }): a list without empties


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _fl(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _fresh(v, minutes):
    """True when stamp v is under `minutes` old (age 0 included; empty or unparsable: False)."""
    m = util.minutes_since(v)
    return m is not None and m < minutes


def _repo_name(n):
    """Map a repo alias or path to its configured repos[] name."""
    return host.repo_name(n)


def _add_obs(key, value, context='', result='ok'):
    params.add_obs(key, value, context, result)


def _json_files(name, pattern='*.json', max_age_hours=0):
    return util.read_json_files(paths.kit_path(name), pattern, max_age_hours)


def _compact(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def _cut(s, n=140, words=False):
    """Text in one line cut to n chars (words: n words) with '...'."""
    if words:
        ws = _s(s).split()
        return ' '.join(ws[:n]) + '...' if len(ws) > n else ' '.join(ws)
    s = re.sub(r'\s+', ' ', _s(s))
    return s[:n - 3] + '...' if len(s) > n else s


SIGNAL_PATH = r'(?:[\w.-]+/)+[\w.-]+\.(?:py|js|mjs|ps1|md|json)\b'
SIGNAL_VERB = r'\b[\w-]+\.(?:py|js|ps1)\s+[a-z][\w-]+'


def signal_key(text):
    """A signal's shared key: the last 3 parts of a kit path it names, else its '<script> <verb>'; '' = none."""
    t = _s(text).replace('\\', '/')
    m = re.search(SIGNAL_PATH, t)
    if m:
        return '/'.join(m.group(0).lower().split('/')[-3:])
    m = re.search(SIGNAL_VERB, t)
    return re.sub(r'\s+', ' ', m.group(0).lower()) if m else ''


def signal_groups(signals, lessons, min_=None, keyed=True):
    """Group signals: one naming the same path or script verb (signal_key) with half the word overlap joins that group whatever its
    skill; else the same skill when pairwise word overlap >= min. Each pairs with its closest lesson; at = its newest signal."""
    min_ = util.fparam('similarity.wordOverlap', None, 'group') if min_ is None else min_
    groups = []
    for s in signals:
        k, w = signal_key(s.get('text')) if keyed else '', word_set(s.get('text'))
        hit = (next((g for g in groups if g['key'] == k and any(overlap(x, w) >= min_ / 2 for x in g['words'])), None) if k else
               next((g for g in groups if not g['key'] and g['skill'] == s.get('skill') and any(overlap(x, w) >= min_ for x in g['words'])), None))
        if hit:
            hit['items'].append(s)
            hit['words'].append(w)
        else:
            groups.append({'skill': s.get('skill'), 'key': k, 'items': [s], 'words': [w]})
    out = []
    for g in groups:
        best, bs = None, 0
        sk = _uniq([_s(x.get('skill')) for x in g['items']])
        for l in [l for l in lessons if l.get('skill') in sk]:
            lw = word_set(l.get('text'))
            sc = max(overlap(x, lw) for x in g['words'])
            if sc > bs:
                bs, best = sc, l
        out.append({'skill': ','.join(sk), 'key': g['key'], 'n': len(g['items']), 'kinds': ','.join(_uniq([_s(x.get('kind')) for x in g['items']])), 'text': g['items'][0].get('text'),
                    'refs': _uniq([x.get('ref') for x in g['items'] if x.get('ref')]), 'lesson': best.get('text') if best and bs >= min_ else None, 'score': round(bs, 2),
                    'at': max(_s(x.get('at')) for x in g['items']),   # agents and runs: the queue weight (a deviation's run is its ref's first part)
                    'agents': len({_s(x.get('agent')) or _s(x.get('skill')) for x in g['items']}),
                    'runs': len({_s(x.get('run')) or (_s(x.get('ref')).split('/')[0] if x.get('source') == 'workflow' else '') for x in g['items']} - {''})})
    return out


def word_set(text):
    """Tokenize text into a normalized word set."""
    return set(markdown.word_set(text))


def overlap(a, b):
    """Return the Jaccard similarity between two word sets."""
    return markdown.overlap(a, b)


def _crew(by):
    """True when -By / an answer's `by` names a crew agent, not a person."""
    return bool(re.match(config.crew_rx(), _s(by)))


# ---- outcomes: one row per task state change; tracker-generic (task index, wave reports, launches, decisions)
OUTCOME_KEYS = ['kind', 'parent', 'area', 'agents', 'stage', 'mrs', 'qaRuns', 'qaFirstPass', 'qaFails', 'bugs', 'cameBack', 'backWhy', 'backChecks',
                'localRounds', 'reviewFix', 'decisions', 'hPromoted', 'hStart', 'hClosed', 'spend', 'doneAt', 'closedAt', 'backAt', 'startAt']


def outcome_iso(at):
    """UTC text 'yyyy-MM-ddTHH:mm:ssZ' (sorts and compares as a string); None when empty or bad."""
    t = _at(at)
    return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ') if t else None


def outcome_hours(frm, to):
    """Compute task outcome hours."""
    a, b = _at(frm), _at(to)
    return round((b - a).total_seconds() / 3600, 1) if a and b else None


def bug_name(name):
    """Return the configured bug kind prefix (default '[Bug]')."""
    from crafty.lib import task_items
    return task_items.bug_name(name)


def owner_answers():
    """Return recorded owner answers, excluding agent, standing-rule, or superseded entries."""
    last = {}
    for r in log.read_log(['decisions-log'], MIN):
        if r.get('id') and r.get('event') == 'answered':
            last[str(r['id'])] = r
    gone = [s for v in last.values() for s in _list(v.get('supersedes'))]
    return [v for v in last.values() if v.get('kind') != 'envfix' and v.get('item') != 'standing-rules' and v.get('answer') and not _crew(v.get('by'))
            and _s(v.get('source')) != 'rule' and not re.match(r'^standing rule', _s(v.get('by'))) and v.get('id') not in gone]


def _args_raw(l):
    return f"{_s(l.get('argsRaw'))}{'' if l.get('argsRaw') else _compact(l.get('args'))}"


def workflow_run_names(u=None):
    """Collect every name workflow board agents join under (launch run, transcript folder, QA runDir, and usage ids)."""
    from bossy.lib import usage
    if not u:
        try:
            u = usage.read_usage_result()
        except Exception:
            u = None
    leaf = lambda p: osp.basename(str(p).rstrip('\\/')) if p else ''
    wf = {}
    for l in _json_files('launches', 'self-*.json'):
        for n in (_s(l.get('run')), leaf(l.get('wfDir')), leaf(l.get('runDir')), leaf((l.get('args') or {}).get('runDir') if isinstance(l.get('args'), dict) else None)):
            if n:
                wf[n] = 1
    for r in _list((u or {}).get('runs') if isinstance(u, dict) else None):
        for n in [r.get('run'), r.get('id')] + _list(r.get('ids')):
            if n:
                wf[str(n)] = 1
    return wf


def outcome_context():
    """Assemble outcome context: task index, [Bug] children, goals-doc rounds, wave reports, owner answers, launches, and board spend."""
    c = {'ix': {}, 'agents': {}, 'local': {}, 'review': {}, 'bugs': {}, 'decisions': {}, 'spend': {}, 'startAt': {}, 'goals': {}}
    for x in _json_files('tasks'):
        if x.get('task'):
            c['ix'][str(x['task'])] = x
    # [Bug] tasks under a task (its count; never its came-back: owner 2026-11-26, a new defect is not the task failing)
    for x in c['ix'].values():
        sp = x.get('spec') or {}
        if x.get('parent') and (re.search(r'(?i)bug', _s(sp.get('kind'))) or bug_name(_s(sp.get('title'))) or 'bug' in _list(x.get('tags'))):
            c['bugs'].setdefault(str(x['parent']), []).append(str(x['task']))
    # local rounds = the Rows of the goals doc's Rounds table (devtools.py ROUNDS_TABLE), its newest published version
    rx = re.compile(r'(?im)^\|\s*Round\s*\|\s*Date\s*\|\s*Cases run\s*\|\s*Result\s*\|\s*Bugs found\s*\|\s*Fix commit\s*\|\s*Retest\s*\|[^\n]*\n\|[-:| ]+\|[ \t]*\n?((?:\|[^\n]*\n?)*)')
    pub = paths.kit_path('published')
    for t in c['ix']:
        pf = osp.join(pub, re.sub(r'[^\w.-]+', '_', t) + '_testing-ai.json')
        if osp.isfile(pf):
            try:
                b = _s(((jsonio.read_json(pf) or {}).get('rounds') or [{}])[-1].get('body'))
                m = rx.search(b)
                if m:
                    c['goals'][t] = len([l for l in re.split(r'\r?\n', m.group(1)) if l.strip()])
            except Exception:
                pass
    for w in _json_files('waves'):
        ag = w.get('agents') if isinstance(w.get('agents'), dict) else {}
        for name, v in ag.items():
            v = v if isinstance(v, dict) else {}
            for t in _list(v.get('done')):
                t = str(t)
                c['agents'][t] = _uniq([a for a in c['agents'].get(t, []) + [name] if a])
                c['local'][t] = c['local'].get(t, 0) + _int(v.get('localRounds'))
                c['review'][t] = c['review'].get(t, 0) + int(bool(v.get('fixedRound')))
    for d in owner_answers():
        if d.get('task'):
            c['decisions'][str(d['task'])] = c['decisions'].get(str(d['task']), 0) + 1
    ids = list(c['ix'])
    selfs = _json_files('launches', 'self-*.json')
    for l in (l for l in selfs if l.get('at') and re.search('buildy', _s(l.get('script')))):   # agent start: the first build run naming the task
        raw, la = _args_raw(l), outcome_iso(l.get('at'))
        for t in (t for t in ids if t in raw):
            if not c['startAt'].get(t) or (la and la < c['startAt'][t]):
                c['startAt'][t] = la
    for l in (l for l in selfs if _fl(l.get('spent')) > 0):   # a run's spend split over the tasks its args name
        raw = _args_raw(l)
        hit = [t for t in ids if t in raw]
        for t in hit:
            c['spend'][t] = c['spend'].get(t, 0.0) + _fl(l.get('spent')) / len(hit)
    # agents outside a workflow (owner 2026-11-27): a devy's join = the task's agent start, each row's spend split over its items' tasks
    wf_run = workflow_run_names()
    for b in _json_files('board'):
        if not (b.get('items') and b.get('joined') and _s(b.get('run')) not in wf_run and not re.search(r'[\\/]workflows[\\/]', _s(b.get('transcript')))):
            continue
        hit = [t for t in ids if t in _s(b.get('items'))]
        bj = outcome_iso(b.get('joined'))
        for t in hit:
            c['spend'][t] = c['spend'].get(t, 0.0) + _fl(b.get('spend')) / len(hit)
            if _s(b.get('type')) == 'devy' and (not c['startAt'].get(t) or (bj and bj < c['startAt'][t])):
                c['startAt'][t] = bj
    return c


def _clean(r):
    return bool(r) and _int(r.get('fail')) == 0 and _int(r.get('notTested')) == 0 and _int(r.get('pass')) > 0


def task_outcome(ix, ctx):
    """Build one task's outcome row with its standard ordered keys."""
    t = _s(ix.get('task'))
    tr = ix.get('track') or {}
    runs = _list(ix.get('envRuns'))
    last = runs[-1] if runs else None
    # came back = its own checks failed in QA (envRuns fail: pokey finalize counts own defects only), else reopened (MRs after promoted)
    own = [r for r in runs if _int(r.get('fail')) > 0]
    fails = len(own)
    why = 'qa' if fails else ('reopened' if tr.get('reopenedAt') else '')
    bugs = len(_uniq([b for b in [str(x) for x in ctx['bugs'].get(t, [])] + [_s(r.get('bug')) for r in runs] if b]))
    mrs = _list(tr.get('mrs'))
    if last:
        stage = 'failedTesting' if _int(last.get('fail')) else ('passed' if _clean(last) else 'untested')
    elif _list(tr.get('liveOn')):
        stage = 'deployed'
    elif tr.get('done'):
        stage = 'promoted'
    elif mrs:
        stage = 'review'
    else:
        stage = 'open'
    created = outcome_iso(tr.get('created'))
    starts = sorted(x for x in [ctx['startAt'].get(t), created] if x)
    return {
        'task': t, 'kind': _s((ix.get('spec') or {}).get('kind')), 'parent': _s(ix.get('parent')),
        'area': ','.join(sorted(set(_repo_name(re.split(r'[!#]', str(m))[0].split('/')[-1]) for m in mrs))),
        'agents': _list(ctx['agents'].get(t)), 'stage': stage, 'mrs': len(mrs), 'qaRuns': len(runs),
        'qaFirstPass': _clean(runs[0]) if runs else None, 'qaFails': fails, 'bugs': bugs,
        'cameBack': bool(why), 'backWhy': why, 'backChecks': ','.join(_uniq([str(i) for r in own for i in _list(r.get('failIds'))])),
        'localRounds': max(_int(ctx['local'].get(t)), _int(ctx['goals'].get(t))), 'reviewFix': _int(ctx['review'].get(t)),
        'decisions': _int(ctx['decisions'].get(t)), 'hPromoted': outcome_hours(tr.get('created'), tr.get('doneAt')) if tr.get('done') else None,
        'hStart': outcome_hours(starts[0] if starts else None, tr.get('doneAt')) if tr.get('done') else None,   # agent start -> promoted
        'hClosed': outcome_hours(tr.get('created'), last.get('at')) if stage == 'passed' else None, 'spend': int(round(_fl(ctx['spend'].get(t)))),
        'doneAt': outcome_iso(tr.get('doneAt')) if tr.get('done') else None, 'closedAt': outcome_iso(last.get('at')) if stage == 'passed' else None,
        'backAt': (sorted(x for x in [outcome_iso(tr.get('reopenedAt'))] + [outcome_iso(r.get('at')) for r in runs if _int(r.get('fail')) > 0] if x) or [None])[0],
        'startAt': (sorted(x for x in [ctx['startAt'].get(t), created] + [outcome_iso(r.get('at')) for r in runs] if x) or [None])[0],
        'seen': _stamp(_at(ix.get('updated'))) if ix.get('updated') and _at(ix.get('updated')) else None,   # the task's last change; not in the signature
    }


def read_outcome_rows():
    """Read all recorded rows from `outcomes.jsonl`."""
    f = paths.kit_path('outcomes')
    return list(jsonio.read_jsonl(f))


def _sigval(v):
    if isinstance(v, (list, tuple)):
        return ','.join(_sigval(x) for x in v)
    if isinstance(v, datetime.datetime):
        return outcome_iso(v) or ''
    return _s(v)


def _sig(o):
    return '|'.join(_sigval(o.get(k)) for k in OUTCOME_KEYS)


def update_outcomes(all_=False):
    """Update outcomes rows changed since the last sweep (or all tasks), keeping cumulative fields monotonic."""
    t0 = util.now()
    _PLAN['recs'] = None   # planned_areas re-reads launches and waves once per sweep (a long-lived process kept the first read)
    stamp_file = paths.kit_path('outcomes-sweep', create=True)
    stamp = None
    if not all_ and osp.isfile(stamp_file):
        stamp = _at((jsonio.read_text(stamp_file) or '').strip())
    if stamp:
        st = stamp.timestamp()
        fresh = lambda n, pat: sum(1 for f in glob.glob(osp.join(glob.escape(paths.kit_path(n)), pat)) if osp.isfile(f) and osp.getmtime(f) > st)
        left = sum(1 for f in glob.glob(osp.join(glob.escape(paths.kit_path('board')), '*.json')) if osp.getmtime(f) > st and re.search(r'"status":\s*"left"', jsonio.read_text(f) or ''))
        dl = paths.kit_path('decisions-log')   # owner answers and goals docs feed outcome_context too
        answers = int(osp.isfile(dl) and osp.getmtime(dl) > st)
        if not (fresh('tasks', '*.json') + fresh('waves', '*.json') + fresh('launches', 'self-*.json') + fresh('published', '*_testing-ai.json') + answers + left):
            jsonio.write_atomic(stamp_file, _stamp(t0) + '\n')
            return 0
    ctx = outcome_context()
    n = 0
    with locks.locked(paths.kit_path('outcomes', create=True)):   # supervise and learny prep: one sweep at a time, else duplicate rows
        prev = {str(r['task']): r for r in read_outcome_rows() if r.get('task')}
        for ix in ctx['ix'].values():
            row = task_outcome(ix, ctx)
            p = prev.get(row['task'])
            if p:
                for k in ('localRounds', 'reviewFix', 'decisions', 'spend'):
                    row[k] = max(_int(row[k]), _int(p.get(k)))
                row['agents'] = _uniq([a for a in _list(p.get('agents')) + _list(row['agents']) if a])
                ps = outcome_iso(p.get('startAt'))
                if ps and (not row['startAt'] or ps < row['startAt']):   # a start never moves later (its launch file ages out)
                    row['startAt'] = ps
                    if row['hStart'] is not None and row['doneAt']:   # nor do its hours shrink (13.8 h read 0.2 h, 2026-12-02)
                        row['hStart'] = max(_fl(row['hStart']), _fl(outcome_hours(row['startAt'], row['doneAt'])))
            if p and _sig(p) == _sig(row):
                continue
            log.write_log('outcomes', 'state', row)
            n += 1
    jsonio.write_atomic(stamp_file, _stamp(t0) + '\n')
    return n


def supervise_flags_outcomes(auto_fix=False, sw=None):
    """Supervise hook: sweep outcomes every 30 min (outcomes cadence) when a task, wave, or launch file changed."""
    if sw is not None and hasattr(sw, 'within') and not sw.within('outcomes'):
        return []
    out = []
    try:
        update_outcomes()
    except Exception as e:
        out.append({'level': 'WATCH', 'what': f'outcomes sweep failed: {e}', 'action': 'bossy.py learny prep reruns it; else a kitty (kind fix)'})
    return out + mr_spread_flags()


def mr_spread_flags():
    """Flag open tasks whose first MR per repo opened more than track.mrSpreadMinutes apart (cached at most 10 new lookups/sweep)."""
    cf = osp.join(paths.kit_path('cache', create=True), 'mr-opened.json')
    op = jsonio.read_json(cf, {}) if osp.isfile(cf) else {}
    op = op if isinstance(op, dict) else {}
    op['flagged'] = _list(op.get('flagged'))
    lim = util.fparam('track.mrSpreadMinutes')
    new, out = 0, []
    for o in [o for o in (jsonio.read_tracking().get('tasks') or {}).values() if o and not o.get('done') and _s(o.get('task')) not in op['flagged'] and len(_list(o.get('mrs'))) >= 2]:
        first, cut, new0 = {}, False, new
        by_repo = {}
        for r in _list(o.get('mrs')):
            if (pr := host.parse_mr_ref(str(r))):   # repo!n, repo#n or an MR / PR URL
                by_repo.setdefault(pr['repo'], []).append((str(r), pr['repo'], pr['n']))
        for ref, rp, n in [min(g, key=lambda x: int(x[2])) for g in by_repo.values()]:   # a repo's lowest iid is its first MR
            if ref not in op:
                if new >= 10:
                    cut = True
                    continue
                new += 1
                try:
                    m = host.invoke('mr.get', {'repo': rp, 'n': n})
                except Exception:
                    m = None
                if not (m or {}).get('created_at'):
                    continue
                op[ref] = outcome_iso(m['created_at'])
            ra = _at(op[ref])
            rn = rp.split('/')[-1]
            if ra and (rn not in first or ra < first[rn]):
                first[rn] = ra
        at = sorted(first.values())
        if not cut and new > new0 and len(at) >= 2:   # once per new MR open time, not every sweep
            try:
                _add_obs('track.mrSpreadMinutes', (at[-1] - at[0]).total_seconds() / 60)
            except Exception:
                pass
        if not cut and len(at) >= 2:
            sp = round((at[-1] - at[0]).total_seconds() / 60)
            if sp > lim:
                op['flagged'] = op['flagged'] + [_s(o.get('task'))]
                out.append({'level': 'WATCH', 'what': f"MR-SPREAD {_s(o.get('task'))}: its repos' first MRs opened {sp} min apart (over {_s(lim)}; {', '.join(sorted(first))})",
                            'action': 'devy opens every MR of a task together and merges each, producers first, once green (crafty ship.md); retro: why the late MR'})
    if new or op['flagged']:
        jsonio.write_atomic(cf, _compact(op))
    return out


# ---- summary: worst areas, repeat causes, most fix rounds (learny prep digest, dashboard)
OUTCOME_BUCKETS = {'r0': 'passed, 0 fix rounds', 'r1': 'passed, 1 round', 'r2': 'passed, 2 rounds', 'r3': 'passed, 3+ rounds',
                   'rna': 'passed, rounds not recorded', 'back': 'came back', 'wait': 'not tested yet'}   # the bar's segment order


def outcome_rounds(r):
    """Return True if rounds are recorded via a wave report or goals doc Rounds table."""
    return bool(_list(r.get('agents'))) or _int(r.get('localRounds')) >= 1


def outcome_bucket(r):
    """Classify a task outcome into its reporting bucket."""
    if r.get('cameBack'):
        return 'back'
    if _s(r.get('stage')) != 'passed':
        return 'wait'
    if not outcome_rounds(r):
        return 'rna'
    n = _rounds(r)
    return 'r3' if n >= 3 else f'r{n}'


def _rounds(r):
    return max(0, _int(r.get('localRounds')) - 1) + _int(r.get('reviewFix'))


def _kpi(ts):
    q = [t for t in ts if t['qa']]
    bq = [t for t in ts if t['qa'] or t['back']]
    rd = [float(t['rounds']) for t in ts if t['rounds'] is not None]
    h = [float(t['hPromoted']) for t in ts if t['hPromoted'] is not None]
    hs = [float(t['hStart']) for t in ts if t['hStart'] is not None]
    h1 = [float(t['hPromoted']) for t in ts if t['hPromoted'] is not None and t['nMr'] <= 1]
    hm = [float(t['hPromoted']) for t in ts if t['hPromoted'] is not None and t['nMr'] > 1]
    fp, bk = len([t for t in q if t['firstPass']]), len([t for t in bq if t['back']])
    return {'first': round(100 * fp / len(q)) if q else None, 'firstOf': f'{fp}/{len(q)}', 'back': round(100 * bk / len(bq)) if bq else None,
            'backOf': f'{bk}/{len(bq)}', 'firstN': len(q), 'backN': len(bq), 'rounds': fmt.lower_median(rd), 'roundsOf': len(rd), 'hours': fmt.lower_median(h),
            'hoursOf': len(h), 'start': fmt.lower_median(hs), 'startOf': len(hs), 'one': fmt.lower_median(h1), 'oneOf': len(h1), 'multi': fmt.lower_median(hm), 'multiOf': len(hm)}


# Agent performance (dashboard band, owner 2026-12-05): metric -> label, rollup, unit, better direction (+1 higher, -1 lower)
PERF_METRICS = (('first', 'First-pass rate', 'pct', '%', 1), ('rounds', 'Fix rounds per task (median)', 'median', '', -1),
                ('back', 'Came back', 'pct', '%', -1), ('cost', 'Tokens per finished task', 'mean', '', -1),
                ('promo', 'Start to promoted p50', 'median', 'h', -1), ('failed', 'Failed / stopped steps', 'pct', '%', -1),
                ('guard', 'Guard blocks per agent-hour', 'ratio', '', -1), ('owner', 'Owner corrections per day', 'count', '', -1))


def perf_value(kind, vals, ndays=1):
    """One rollup of samples: pct (0/1 -> %), median, mean, ratio ((num, den) pairs), count (per day over ndays); None when no sample."""
    if not vals:
        return None
    if kind == 'pct':
        return round(100 * sum(1 for v in vals if v) / len(vals))
    if kind == 'median':
        return fmt.lower_median(sorted(float(v) for v in vals))
    if kind == 'mean':
        return round(sum(float(v) for v in vals) / len(vals), 1)
    if kind == 'ratio':
        den = sum(float(d) for _, d in vals)
        return round(sum(float(n) for n, _ in vals) / den, 2) if den else None
    return round(len(vals) / max(1, ndays), 1)


def perf_rollup(samples, today, days=14):
    """samples {(role, metric): [(date, value)]} -> {(role, metric): {cells: [{day, v, n}] x days, now, prev, arrow}};
    arrow compares the last 7 days with the 7 before ('up' / 'down' / 'flat' / '' when either side has no sample)."""
    kinds = {m[0]: m[2] for m in PERF_METRICS}
    out = {}
    for (role, met), sm in samples.items():
        k = kinds[met]
        cells = []
        for i in range(days - 1, -1, -1):
            d = today - datetime.timedelta(days=i)
            vs = [v for x, v in sm if x == d]
            cells.append({'day': d.isoformat(), 'v': 0.0 if k == 'count' and not vs else perf_value(k, vs), 'n': len(vs)})   # a count: no event = 0
        cur = [v for x, v in sm if 0 <= (today - x).days < 7]
        pre = [v for x, v in sm if 7 <= (today - x).days < 14]
        a, b = perf_value(k, cur, 7), perf_value(k, pre, 7)
        if k == 'count':
            a, b = a or 0.0, b or 0.0
        out[(role, met)] = {'cells': cells, 'now': a, 'prev': b, 'n': len(cur),
                            'arrow': '' if a is None or b is None else 'up' if a > b else 'down' if a < b else 'flat'}
    return out


def perf_samples(tasks, signals, today, days=14):
    """The stored records -> perf_rollup samples: outcome tasks (first pass, rounds, came back, run tokens per task, start to
    promoted; rows carry area agents, not roles: 'all agents' only) and learn signals (owner corrections = rule-violation naming
    the owner, per skill). Steps and guard blocks: not recorded per role yet ('—')."""
    sm = {}

    def add(role, met, d, v):
        for r in ((role,) if role else ()) + ('all agents',):
            sm.setdefault((r, met), []).append((d, v))
    lo = today - datetime.timedelta(days=days - 1)
    for t in tasks:
        a = _at(t.get('at'))
        d = a.astimezone().date() if a else None
        if not d or d < lo or d > today:
            continue
        if t.get('qa'):
            add(None, 'first', d, bool(t.get('firstPass')))
        if t.get('qa') or t.get('back'):
            add(None, 'back', d, bool(t.get('back')))
        if t.get('rounds') is not None:
            add(None, 'rounds', d, t['rounds'])
        if t.get('done') and t.get('spend'):
            add(None, 'cost', d, t['spend'])
        if t.get('hStart') is not None:
            add(None, 'promo', d, t['hStart'])
    for s in signals:
        a = _at(s.get('at'))
        d = a.astimezone().date() if a else None
        if d and lo <= d <= today and s.get('kind') == 'rule-violation' and re.search(r'(?i)\bowner\b', _s(s.get('text'))):
            add(_s(s.get('skill')) or 'unknown', 'owner', d, 1)
    return sm


def agent_perf(tasks, now=None, days=14):
    """The Agent performance band's data: rows = roles + 'all agents', a perf_rollup per metric; signals from learning.jsonl."""
    today = (now or util.now()).astimezone().date()
    sig = list(jsonio.read_jsonl(paths.kit_path('signals')))
    ro = perf_rollup(perf_samples(tasks, sig, today, days), today, days)
    roles = sorted({r for r, _ in ro if r != 'all agents'}) + ['all agents']
    return {'roles': roles, 'rollup': ro, 'days': days}


def perf_day_rows(tasks, dk, now=None):
    """Daily series rows from agent_perf merged into existing Per day heatmap groups (Outcomes, Delivery, Usage, Kit health);
    skips metrics already shown natively (e.g. came back) and omits unrecorded series."""
    if not dk:
        return {}
    p = agent_perf(tasks, now=now, days=max(14, len(dk)))
    ro = p['rollup']

    def fv(v, unit=''):
        if v is None:
            return '—'
        v = float(v)
        s = f'{v / 1e6:.1f}M' if v >= 1e6 else f'{v / 1e3:.0f}k' if v >= 1e4 else str(int(v)) if v == int(v) else str(v)
        return f'{s}{unit}'

    def mk(grp, name, met, role, kind, unit, cls='', title=''):
        x = ro.get((role, met))
        if not x:
            return None
        by_d = {c['day']: c for c in x['cells']}
        vals = [by_d[d]['v'] if d in by_d else None for d in dk]
        if not any(v is not None for v in vals):
            return None
        num_v = [float(v) for v in vals if v is not None]
        if kind == 'pct':
            tot = f"{round(sum(num_v) / len(num_v))}%"
        elif kind == 'count':
            tot = fv(sum(num_v), unit)
        else:
            tot = fv(round(sum(num_v) / len(num_v), 1), unit)
        tips = [f"{fv(by_d[d]['v'], unit)} · n {by_d[d]['n']}" if d in by_d and by_d[d]['v'] is not None else 'no sample' for d in dk]
        return {'grp': grp, 'n': name, 'mk': f'perf-{met}-{role.replace(" ", "-")}', 'cls': cls, 'd': list(dk),
                'v': [float(v) if v is not None else None for v in vals], 'tx': [fv(v, unit) if v is not None else '' for v in vals],
                't': tot, 'title': title or f'{name} ({role}); right column: {"sum" if kind == "count" else "period avg"}', 'tips': tips}

    by_grp = {'out': [], 'mr': [], 'usage': [], 'kit': []}
    for spec in (
        ('out', 'first-pass rate', 'first', 'all agents', 'pct', '%', 'ws', 'QA first pass rate % per day; right column: average'),
        ('out', 'fix rounds (median)', 'rounds', 'all agents', 'median', '', 'fh l-watch', 'Median fix rounds per task per day'),
        ('mr', 'start to promoted p50', 'promo', 'all agents', 'median', ' h', '', 'Median hours from start to promoted per day'),
        ('usage', 'tokens per finished task', 'cost', 'all agents', 'mean', '', '', 'Mean tokens per finished task per day'),
        ('kit', 'failed / stopped steps', 'failed', 'all agents', 'pct', '%', 'fh l-act', 'Failed / stopped step rate % per day'),
        ('kit', 'guard blocks / h', 'guard', 'all agents', 'ratio', '', 'fh l-act', 'Guard blocks per agent-hour per day'),
    ):
        r = mk(*spec)
        if r:
            by_grp[r.pop('grp')].append(r)
    owner_roles = [r for r in p['roles'] if (r, 'owner') in ro and any(c['v'] for c in ro[(r, 'owner')]['cells'] if c['day'] in dk)]
    if owner_roles:
        ordered = (['all agents'] if 'all agents' in owner_roles else []) + [r for r in owner_roles if r != 'all agents']
        for i, role in enumerate(ordered):
            nm = 'owner corrections' if i == 0 else f'owner corrections · {role}'
            r = mk('kit', nm, 'owner', role, 'count', '', 'fh l-act', f'Owner corrections logged per day ({role})')
            if r:
                r.pop('grp')
                by_grp['kit'].append(r)
    return by_grp


def outcome_stats(days=None, stats_from=None):
    """Compute outcome statistics: window rows, per area/agent metrics, repeat causes, tasks, repos, KPIs, and stageDays."""
    days = int(days if days is not None else util.fparam('outcomes.days'))
    now = util.now()
    since = now - datetime.timedelta(days=days)
    sf = _aware(stats_from)
    if sf and sf > since:
        since = sf
    last, all_rows = {}, read_outcome_rows()
    for r in all_rows:
        w = r.get('seen') or r.get('at')
        if r.get('task'):
            if w and _at(w) and _at(w) >= since:
                last[str(r['task'])] = r
            else:
                last.pop(str(r['task']), None)
    # status per past day (owner 2026-11-25): the rows replayed to each day's end, the same window rule
    stage_days, as_of, ri = {}, {}, 0
    by_at = sorted([r for r in all_rows if r.get('task') and _at(r.get('at'))], key=lambda r: _at(r['at']))
    if by_at:
        today = util.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        for back in range(max(2, int(util.fparam('supervise.statsDays'))) - 1, 0, -1):
            day_end = today + datetime.timedelta(days=1 - back)
            if day_end <= _at(by_at[0]['at']) or (sf and day_end <= sf):
                continue
            while ri < len(by_at) and _at(by_at[ri]['at']) < day_end:
                as_of[str(by_at[ri]['task'])] = by_at[ri]
                ri += 1
            win_from = day_end - datetime.timedelta(days=days)
            if sf and sf > win_from:
                win_from = sf
            stage_days[(day_end - datetime.timedelta(days=1)).strftime('%Y-%m-%d')] = [
                {'id': _s(x.get('task')), 'stage': _s(x.get('stage'))} for x in as_of.values() if (_at(x.get('seen') or x.get('at')) or MIN) >= win_from]
    rows = list(last.values())
    for r in rows:   # rows written before alias names
        r['area'] = ','.join(sorted(set(_repo_name(a) for a in _s(r.get('area')).split(',') if a)))
    qa = [r for r in rows if _int(r.get('qaRuns')) > 0]
    hp = sorted(float(r['hPromoted']) for r in rows if r.get('hPromoted') is not None)
    groups = {}
    for r in rows:
        for a in [a for a in _s(r.get('area')).split(',') if a]:
            groups.setdefault(a, []).append(r)
    areas = []
    for a, g in groups.items():
        gq = [r for r in g if _int(r.get('qaRuns')) > 0]
        x = {'area': a, 'n': len(g), 'qaN': len(gq), 'firstPass': len([r for r in gq if r.get('qaFirstPass')]), 'cameBack': len([r for r in g if r.get('cameBack')]),
             'rounds': sum(_rounds(r) for r in g), 'spend': sum(_int(r.get('spend')) for r in g)}
        x['score'] = 2 * x['cameBack'] + (x['qaN'] - x['firstPass']) + x['rounds']
        areas.append(x)
    areas.sort(key=lambda x: (-x['score'], x['area'].lower()))
    ag = {}
    for r in rows:
        for a in _list(r.get('agents')):
            ag.setdefault(str(a), []).append(_rounds(r))
    agents = sorted([{'agent': a, 'tasks': len(v), 'rounds': sum(v)} for a, v in ag.items() if sum(v)], key=lambda x: (-x['rounds'], x['agent'].lower()))
    why = []
    for w in _json_files('waves'):
        if not (w.get('at') and _at(w['at']) and _at(w['at']) >= since):
            continue
        for name, v in (w.get('agents') or {}).items() if isinstance(w.get('agents'), dict) else []:
            for d in [d for d in _list((v or {}).get('deferred')) if isinstance(d, dict) and d.get('reason')]:
                why.append({'skill': 'outcome', 'kind': _s(d.get('kind')), 'text': _s(d.get('reason')), 'ref': f"{_s(w.get('run'))}/{name}"})
    causes = sorted([g for g in signal_groups(why, [], util.fparam('similarity.wordOverlap', None, 'cause'), keyed=False) if g['n'] >= 2], key=lambda g: -g['n'])
    # dashboard: one bucket per task, a stacked bar per repo, KPIs with weekly points (the task's promoted day, else its last change)
    tasks = []
    for r in rows:
        w0 = next((x for x in (r.get('doneAt'), r.get('seen'), r.get('at')) if x), None)
        sa = outcome_iso(r.get('startAt')) if r.get('startAt') else (outcome_iso(_at(r['doneAt']) - datetime.timedelta(hours=_fl(r['hStart'])))
                                                                    if r.get('doneAt') and r.get('hStart') is not None and _at(r['doneAt']) else None)   # a row from before the field
        tasks.append({'id': _s(r.get('task')), 'repos': [a for a in _s(r.get('area')).split(',') if a], 'bucket': outcome_bucket(r),
                      'rounds': _rounds(r) if outcome_rounds(r) else None, 'week': int(math.floor((now - (_at(w0) or now)).total_seconds() / 86400 / 7)),
                      'at': outcome_iso(w0), 'closedAt': outcome_iso(r.get('closedAt')), 'backAt': outcome_iso(r.get('backAt')), 'firstPass': bool(r.get('qaFirstPass')),
                      'qa': _int(r.get('qaRuns')) > 0, 'back': bool(r.get('cameBack')), 'why': _s(r.get('backWhy')), 'backChecks': _s(r.get('backChecks')),
                      'hPromoted': r.get('hPromoted'), 'hStart': r.get('hStart'), 'nMr': _int(r.get('mrs')), 'stage': _s(r.get('stage')), 'startAt': sa,
                      'spend': _int(r.get('spend')), 'done': bool(r.get('doneAt'))})
    rg = {}
    for t in tasks:
        for rp in t['repos']:
            rg.setdefault(rp, []).append(t)
    repos = sorted([{'repo': rp, 'n': len(g), 'tested': len([t for t in g if t['bucket'] != 'wait']),
                     'buckets': {k: [t['id'] for t in g if t['bucket'] == k] for k in OUTCOME_BUCKETS}} for rp, g in rg.items()], key=lambda x: (-x['n'], x['repo'].lower()))
    weeks = int(math.ceil(days / 7))
    # after a stats reset the KPIs count only tasks started since it (owner 2026-11-26); the lists and the heatmap keep every task
    kt = [t for t in tasks if t['startAt'] and _at(t['startAt']) >= sf] if sf else tasks
    return {'days': days, 'n': len(rows), 'qaN': len(qa), 'firstPass': len([r for r in qa if r.get('qaFirstPass')]), 'cameBack': len([r for r in rows if r.get('cameBack')]),
            'p50Promoted': hp[(len(hp) - 1) // 2] if hp else None, 'areas': areas, 'agents': agents, 'causes': causes, 'tasks': tasks, 'repos': repos,
            'stageDays': stage_days, 'kpi': _kpi(kt), 'kpiSince': sf, 'weekly': [_kpi([t for t in kt if t['week'] == w]) for w in range(weeks - 1, -1, -1)]}


def run_qa(run, ix):
    """Resolve a test run's QA outcome from matching env runs in the task index."""
    frm = _at(run.get('started'))
    to = _at(run.get('at'))
    to = to + datetime.timedelta(minutes=util.fparam('outcomes.runWindowMinutes')) if to else None
    hit = []
    for x in _list(ix):
        for er in _list(x.get('envRuns')):
            named = bool(run.get('qaName')) and re.match(rf"^\d{{4}}-\d\d-\d\d(-\d{{6}})?-{re.escape(_s(run.get('qaName')))}$", _s(er.get('run')))
            ea = _at(er.get('at'))
            in_win = _s(x.get('task')) in [str(t) for t in _list(run.get('tasks'))] and frm and ea and frm <= ea <= to
            if named or in_win:
                hit.append({'task': _s(x.get('task')), 'pass': _int(er.get('pass')), 'fail': _int(er.get('fail')), 'nt': _int(er.get('notTested'))})
    if not hit:
        return None
    return {'pass': sum(h['pass'] for h in hit), 'fail': sum(h['fail'] for h in hit), 'nt': sum(h['nt'] for h in hit),
            'closed': _uniq([h['task'] for h in hit if not h['fail'] and not h['nt'] and h['pass']]), 'failed': _uniq([h['task'] for h in hit if h['fail']]),
            'untested': _uniq([h['task'] for h in hit if not h['fail'] and h['nt']])}


def format_delivery_html(s, up, more=(), blocks='', clock=None, h=None):
    """Render the dashboard's Trends band (tiles, day heatmap row groups, blocks, and task list) using page helper methods `h`."""
    from bossy.lib import task_clock as tcm
    if clock is None:
        try:
            clock = tcm.task_clock(h.at)
        except Exception:
            clock = None
    if not s:
        s = {'kpi': {}, 'tasks': [], 'repos': []}   # no outcome stats yet: the rest still shows
    up = up or {}
    bk = OUTCOME_BUCKETS
    tone = {'r0': 'sage', 'r1': 'slate', 'r2': 'watch', 'r3': 'plum', 'rna': 'pale', 'back': 'act', 'wait': 'none'}
    e, n1, at = h.e, h.n1, h.at
    since = _at(s.get('kpiSince')) if s.get('kpiSince') else None
    stasks = list(s.get('tasks') or [])

    reset = f"; tasks started since the stats reset ({since.astimezone().strftime('%m-%d %H:%M')})" if since else ''

    def tile(label, v, u, sub, n, shown=''):
        few = f'; n {n} is under 5: too few to read' if n < 5 else ''
        return {'v': n1(v) if v is not None else '—', 'u': u if v is not None else None, 'l': shown or f'{label} · n {n}', 't': 'few' if n < 5 else None,
                'tip': f'{label}: {sub}{reset}{few}'}
    k = s.get('kpi') or {}
    wy_n = lambda w, ts: len([t for t in ts if t.get('back') and _s(t.get('why')) == w])

    def wy_of(ts):
        nr = wy_n('', ts)
        return f"own QA checks failed {wy_n('qa', ts)} · reopened (MRs after promoted) {wy_n('reopened', ts)}{f' · reason not recorded {nr}' if nr else ''}"
    wy_split = wy_of(stasks)
    wy_tile = wy_of([t for t in stasks if t.get('startAt') and _at(t['startAt']) >= since]) if since else wy_split
    g = lambda key: k.get(key)
    kt = [tile('QA first pass', g('first'), '%', f"{_s(g('firstOf'))} tasks QA'd clean on the first run", _int(g('firstN'))),
          tile('came back', g('back'), '%', f"{_s(g('backOf'))} tasks: {wy_tile} (a [Bug] under a task never counts)", _int(g('backN')),
               f"came back · {_s(g('backOf')).replace('/', ' of ')} {'started since reset' if since else 'tasks'}"),
          tile('median fix rounds', g('rounds'), '', f"over {_s(g('roundsOf'))} tasks with recorded rounds (a wave report, or the goals doc's Rounds table for an agent outside a workflow)", _int(g('roundsOf'))),
          tile('agent start to promoted, p50', g('start'), ' h', f"over {_s(g('startOf'))} promoted tasks (start: the first build run naming the task, else its first MR)", _int(g('startOf'))),
          tile('first MR to promoted, p50', g('hours'), ' h', f"over {_s(g('hoursOf'))} promoted tasks (first MR: the task's first track add)", _int(g('hoursOf'))),
          tile('tasks with 1 MR to promoted, p50', g('one'), ' h', f"first MR to promoted over {_s(g('oneOf'))} tasks with one MR", _int(g('oneOf'))),
          tile('tasks with 2+ MRs to promoted, p50', g('multi'), ' h', f"first MR to promoted over {_s(g('multiOf'))} tasks with 2+ MRs", _int(g('multiOf')))]
    tiles_html = re.sub(r'^<div class=tls>|</div>$', '', h.tiles(kt))
    tiles = f"<div class=tls data-mk=trend-tiles>{tiles_html}{_s(up.get('tpm'))}{_s(up.get('tiles'))}</div>{_s(up.get('ocList'))}"
    dy = _list(up.get('days'))

    def day_of(iso):
        t = _at(iso) if iso else None
        return t.astimezone().strftime('%Y-%m-%d') if t else ''
    closed, back = {}, {}
    for t in stasks:
        c = day_of(t.get('closedAt'))
        if c:
            closed.setdefault(c, []).append(t['id'])
        b = day_of(t.get('backAt'))
        if b:
            back.setdefault(b, []).append(t['id'])
    no_mr = len([t for t in stasks if not t.get('repos')])
    flight = {'open': ('in progress', ''), 'review': ('review', ''), 'promoted': ('promoted', 'ws'), 'intest': ('in test', 'fh l-watch'), 'failedTesting': ('failed testing', 'fh l-act')}
    st_of = lambda st: 'intest' if st in ('deployed', 'untested') else (st if st in flight else '')   # passed: done, not in flight
    fl = [{'id': t['id'], 'b': st_of(t.get('stage'))} for t in stasks if st_of(t.get('stage'))]
    mrs = [m for m in _list(up.get('mrs')) if m.get('ref')]
    dk = [_s(d.get('day')) for d in dy] or [(at - datetime.timedelta(days=i)).strftime('%Y-%m-%d') for i in range(6, -1, -1)]
    nd = len(dk)

    def align(r):   # a $More row's values by its own dates (d), onto this map's days
        if not r.get('d'):
            return r
        r2 = dict(r)
        ix = {str(d): i for i, d in enumerate(r['d'])}
        for fk in ('v', 'tips', 'so', 'tx', 'dt', 'sb'):
            if r.get(fk):
                r2[fk] = [r[fk][ix[d]] if d in ix and ix[d] < len(r[fk]) else None for d in dk]
        return r2
    repo_of = lambda ref: re.split(r'[!#]', str(ref))[0]
    lead_all = fmt.lower_median([float(m['lead']) for m in mrs if m.get('lead') is not None])

    def id_list(l):
        l1 = [x for x in l if x]
        return f"{', '.join(str(x) for x in l1[:8])}{f' +{len(l1) - 8}' if len(l1) > 8 else ''}"
    day_card = ''
    if nd:
        repo_rows = []
        names = _uniq([n for n in [_s(r.get('name')) for r in _list(config.value('repos', []))] + [repo_of(m['ref']) for m in mrs] if n])
        for rn in names:
            per = [[m for m in mrs if repo_of(m['ref']) == rn and _s(m.get('day')) == d] for d in dk]
            tot = sum(len(p) for p in per)
            bk_r = [{'d': day_of(t['backAt']), 'id': t['id']} for t in stasks if rn in t.get('repos', []) and t.get('backAt')]
            lr = fmt.lower_median([float(m['lead']) for m in mrs if repo_of(m['ref']) == rn and m.get('lead') is not None])
            tips = []
            for i in range(nd):
                m0 = per[i]
                lt = fmt.lower_median([float(m['lead']) for m in m0 if m.get('lead') is not None])
                b0 = [x['id'] for x in bk_r if x['d'] == dk[i]]
                ids0 = f": {id_list([m['ref'] for m in m0])}" if m0 else ''
                lt0 = f' · lead time p50 {n1(lt)} h' if lt is not None else ''
                bk0 = f' · came back: {id_list(b0)}' if b0 else ''
                tips.append(f'{len(m0)} MR(s) merged{ids0}{lt0}{bk0}')
            repo_rows.append({'n': rn, 'id': True, 'mk': f'mrs-day-{rn}', 'cls': 'fh l-mr', 't': str(tot),
                              'title': f"{rn}: {tot} MR(s) merged in {nd} days{f' · lead time p50 {n1(lr)} h (open -> merged)' if lr is not None else ''}",
                              'v': [float(len(p)) for p in per], 'tips': tips})
        day_runs = up.get('dayRuns') or {}
        runs_of = lambda d: [x.get('label') if _s(x.get('label')).strip() else x.get('run') for x in _list(day_runs.get(d) if isinstance(day_runs, dict) else None)]
        fv_of = lambda p: [f'{p}{d}' for d in dk]   # a closed / came-back cell filters the tasks, a runs cell the runs

        def sum_row(n, cls, what, lists, ft, fv):
            cs = [len([x for x in l if x]) for l in lists]
            return {'n': n, 'mk': f"{n.replace(' ', '-')}-day", 'cls': cls, 'ft': ft, 'fv': fv, 'v': [float(c) for c in cs], 't': str(sum(cs)),
                    'tips': [f"{cs[i]} {what}{f': {id_list(lists[i])} · click: list them' if cs[i] else ''}" for i in range(nd)]}
        sum_rows = [sum_row('tasks closed', '', 'closed', [closed.get(d, []) for d in dk], '#oc-tasks', fv_of('dc')),
                    sum_row('came back', 'fh l-act', 'came back', [back.get(d, []) for d in dk], '#oc-tasks', fv_of('db')),
                    sum_row('runs started', 'fh l-fixed', 'run(s) started', [runs_of(d) for d in dk], '#sec-runs', fv_of('d'))]
        # tasks by outcome (owner 2026-11-24): a row per bucket, a cell = its tasks whose last change (came back: that day) fell on the day
        t_day = lambda t: day_of(t['backAt'] if t['bucket'] == 'back' and t.get('backAt') else t.get('at'))
        ob_cls = {'back': 'fh l-act', 'wait': ''}
        repo_tx = lambda t: ', '.join(t['repos']) if t.get('repos') else 'no MR'
        ob_rows = []
        for kk in bk:
            ts = [t for t in stasks if t['bucket'] == kk]
            per = [[t for t in ts if t_day(t) == d] for d in dk]
            cnt = {}
            for t in ts:
                for x in (t['repos'] or ['no MR']):
                    cnt[x] = cnt.get(x, 0) + 1
            rc = [f'{n} {c}' for n, c in sorted(cnt.items(), key=lambda x: (-x[1], x[0].lower()))]
            per_repo = f", per repo: {', '.join(rc)}" if rc else ''
            ob_tips = [f"{len(l)} task(s): {id_list([t0['id'] + f' ({repo_tx(t0)})' for t0 in l])} · click: list them" if l else f'{len(l)} task(s)' for l in per]
            ob_rows.append({'n': bk[kk], 'sub': ' · '.join(rc), 'mk': f'tasks-{kk}-day', 'cls': ob_cls.get(kk, 'ws'), 't': str(sum(len(p) for p in per)), 'ft': '#oc-tasks', 'fv': [f'o{kk}{d}' for d in dk],
                            'title': f"{bk[kk]}: {len(ts)} task(s) in {s.get('days') or '?'} days{per_repo} · a cell: those whose last change fell on that day · 7 d: the cells' sum",
                            'v': [float(len(p)) for p in per], 'tips': ob_tips})
        # work in flight (owner 2026-11-25): a past day = its tasks at that day's end (stageDays), today = now; only today's cell filters
        sd = s.get('stageDays') if isinstance(s.get('stageDays'), dict) else {}
        f_rows = []
        for kk, (fname, fcls) in flight.items():
            ids = [x['id'] for x in fl if x['b'] == kk]
            per = [ids if i == nd - 1 else ([x.get('id') for x in _list(sd[dk[i]]) if st_of(_s(x.get('stage'))) == kk] if dk[i] in sd else None) for i in range(nd)]
            tips = []
            for i in range(nd):
                l = [x for x in (per[i] or []) if x]
                if per[i] is None:
                    tips.append('no status record')
                elif i == nd - 1:
                    tips.append(f"{len(l)} task(s) now{f': {id_list(l)} · click: list them' if l else ''}")
                else:
                    tips.append(f"{len(l)} task(s) at the day's end{f': {id_list(l)}' if l else ''}")
            f_rows.append({'n': fname, 'mk': f'flight-{kk}', 'cls': fcls, 't': str(len(ids)), 'ft': '#oc-tasks', 'fv': [f'st:{kk}' if i == nd - 1 else '' for i in range(nd)],
                           'title': f"{fname}: {len(ids)} task(s) now (right column) · a past day: its tasks at the day's end",
                           'v': [None if per[i] is None else float(len(per[i])) for i in range(nd)], 'tips': tips})
        mr_tx = [f"{r['n']} {r['t']}" for r in sorted([r for r in repo_rows if _int(r['t'])], key=lambda r: (-_int(r['t']), r['n'].lower()))]
        ck_line = tcm.clock_line(clock) if _list(clock) else ''
        mr_part = f" ({' · '.join(mr_tx)})" if mr_tx else ''
        ck_part = f' · {ck_line}' if ck_line else ''
        dl_ex = f"{len(mrs)} MRs merged{mr_part} · {sum_rows[0]['t']} tasks closed · {sum_rows[1]['t']} came-back events in {nd} d{ck_part}"
        ob_n = lambda ks: len([t for t in stasks if t['bucket'] in ks])
        kfirst = k.get('first')
        ob_ex = f"passed {ob_n(('r0', 'r1', 'r2', 'r3', 'rna'))} · came back {ob_n(('back',))} of {len(stasks)} tasks{f' ({wy_split})' if ob_n(('back',)) else ''} · not tested yet {ob_n(('wait',))}{f' · QA first pass {kfirst}%' if kfirst is not None else ''}"
        # test checks join the outcome group (owner 2026-11-26): their header's line after the outcomes', their rows under it
        more = [m for m in (more or []) if m]
        qa_h = next((m for m in more if m.get('g') == 'qa' and m.get('hd')), None)
        more = [m for m in more if not (m.get('g') == 'qa' and m.get('hd'))]
        p_grp = perf_day_rows(s.get('tasks') or [], dk, now=at)
        more_merged = []
        for idx_m, m in enumerate(more):
            more_merged.append(align(m))
            if not m.get('hd') and (idx_m + 1 == len(more) or more[idx_m + 1].get('hd')):
                cur_g = next((more[j].get('g') for j in range(idx_m, -1, -1) if more[j].get('hd')), '')
                if cur_g in ('usage', 'kit') and p_grp.get(cur_g):
                    more_merged.extend(p_grp.pop(cur_g))
        grp = lambda gname, hd, cn, ex='': {'hd': hd, 'g': gname, 'cn': cn, 'ex': ex}
        for gk_x, g_label in (('usage', 'Usage'), ('kit', 'Kit health')):
            if p_grp.get(gk_x):
                more_merged.extend([grp(gk_x, g_label, '')] + p_grp[gk_x])
        qa_ex = f" &#183; {e(_s(qa_h.get('cn')) + ' checks')} {_s(qa_h.get('ex'))}" if qa_h else ''
        pick = lambda l1, mk1, l2, mk2: [{'l': l1, 'mk': mk1}, {'l': l2, 'mk': mk2}]   # the group row's two totals per day (supervise_cards.day_pick)
        all_rows = ([dict(grp('mr', 'Delivery', '', e(dl_ex)), pick=pick('MRs merged', ['mrs-day-'], 'tasks closed', ['tasks-closed-day']))] + repo_rows + sum_rows + f_rows + p_grp.get('mr', [])
                    + [dict(grp('out', 'Outcomes and test checks' if qa_h else 'Tasks by outcome', len(stasks), f'{e(ob_ex)}{qa_ex}'),
                            pick=pick('passed', [f'tasks-{x}-day' for x in ('r0', 'r1', 'r2', 'r3', 'rna')], 'came back', ['tasks-back-day']))]
                    + ob_rows + p_grp.get('out', []) + more_merged)
        legend = h.legend(f'outlined = today · {h.split_legend()}', "a cell = that day's value, shaded by the row's peak · the right column: 7 days (sum, or as the row's tooltip says) · a group header folds its rows · a click on a task row's cell or runs started filters the tasks and runs · est. cost and tokens: a tile per type, each shaded by its own 7-day peak; a narrow cell shows the total over a bar · hover a cell for every value and its cost")
        day_card = h.fold('dl-days', 'Per day', f"{len(mrs)} MRs{f' · lead time p50 {n1(lead_all)} h' if lead_all is not None else ''}",
                          f"{h.day_heat(all_rows, dk, 'series · day')}{legend}{f'<p class=m>{no_mr} task(s) without an MR (outcome rows: no MR)</p>' if no_mr else ''}",
                          open=True, tag='h4', cls='sub st uc dlr')
    # the tasks behind a click; a task with a clock: its clock on the row, a clocked task with no outcome record lists under in progress
    ck = {_s(c.get('task')): c for c in _list(clock)}

    def ck_of(i):
        c0 = ck.pop(str(i), None)
        return tcm.format_cell(c0, True) if c0 else ''
    rows = []
    for t in stasks:
        fk = _uniq([x for x in [f'dc{day_of(t.get("closedAt"))}' if day_of(t.get('closedAt')) else '', f'db{day_of(t.get("backAt"))}' if day_of(t.get('backAt')) else '',
                                (lambda od: f"o{t['bucket']}{od}" if od else '')(day_of(t['backAt'] if t['bucket'] == 'back' and t.get('backAt') else t.get('at'))),
                                f"st:{st_of(t.get('stage'))}" if st_of(t.get('stage')) else ''] if x])
        if fk:
            why = ''
            if t.get('back'):
                why = ' · came back: ' + (f"own checks{' ' + t['backChecks'] if t.get('backChecks') else ''} failed" if t.get('why') == 'qa' else ('reopened' if t.get('why') else 'reason not recorded'))
            rows.append(f"<li data-fk='{e(' '.join(fk))}'>{h.task_a(t['id'])}<span class='chip ob-{tone[t['bucket']]}'>{e(bk[t['bucket']])}</span><span class=m>{e(', '.join(t.get('repos') or []) + why)}</span>{ck_of(t['id'])}</li>")
    for c in sorted([c for c in ck.values() if not c.get('done')], key=lambda c: -_fl(c.get('min'))):
        rows.append(f"<li data-fk='st:open'>{h.task_a(c.get('task'))}{tcm.format_cell(c, True)}</li>")
    lst = f"<div id=oc-tasks class='ftl uc'><p class=fclr hidden>Tasks: <b></b> <button type=button>Clear</button></p><ul class=otl>{''.join(rows)}</ul></div>"
    return f'{tiles}{day_card}{blocks or ""}{lst}'


def outcome_lines(days=None):
    """Build the Outcomes section lines for the learny digest."""
    days = int(days if days is not None else util.fparam('outcomes.days'))
    s = outcome_stats(days)
    if not s['n']:
        return []

    cut = lambda x: _cut(x, 120)
    p50 = f", p50 {_s(s['p50Promoted'])} h to promoted" if s['p50Promoted'] is not None else ''
    out = [f"{s['n']} task(s) in {days} d: QA first pass {s['firstPass']}/{s['qaN']}, came back {s['cameBack']} (own QA checks failed, or reopened){p50}"]
    out += [f"area {a['area']}: {a['n']} task(s), first pass {a['firstPass']}/{a['qaN']}, came back {a['cameBack']}, fix rounds {a['rounds']}" for a in [a for a in s['areas'] if a['score']][:5]]
    out += [f"agent {a['agent']}: {a['rounds']} fix round(s) over {a['tasks']} task(s)" for a in s['agents'][:5]]
    for g in s['causes'][:5]:
        refs = f" ({', '.join(_s(r) for r in g['refs'][:3])})" if g['refs'] else ''
        out.append(f"cause {g['n']}x: {cut(g['text'])}{refs}")
    return out


# ---- retro due: one rule for health, supervise and report
def retro_since():
    """Return the cutoff timestamp since the last retro."""
    m = paths.kit_path('last-retro')
    return (_at((jsonio.read_text(m) or '').strip()) or MIN) if osp.isfile(m) else MIN


def _signal_lines():
    return (jsonio.read_text(paths.kit_path('signals')) or '').splitlines()


def failed_steps(since, runs=None):
    """Failed workflow steps after since, a passed retry's first try (`retried`) too; runs: usage runs (None: the last usage result)."""
    if runs is None:
        from bossy.lib import usage
        try:
            runs = (usage.read_usage_result() or {}).get('runs')
        except Exception:   # no usage result yet: nothing counted
            runs = []
    return sum(1 for r in runs or [] for s in r.get('steps') or [] if (s.get('result') == 'fail' or s.get('retried')) and (_at(s.get('at')) or MIN) > since)


def retro_due(run_finished=False, runs=None):
    """Why a retro is due: signals, guard denies or failed steps since the last retro reach learny.dueSignals / dueDenies / dueSteps,
    or a finished run left a signal or failed step; else None."""
    since = retro_since()
    n = 0
    for l in _signal_lines():
        m = re.search(r'"at":"([^"]+)"', l)
        if '"kind":"retired"' not in l and m and (_at(m.group(1)) or MIN) > since:
            n += 1
    g = len([r for r in log.read_log(['guard'], since) if r.get('event') == 'deny'])
    f = failed_steps(since, runs)
    if n >= int(util.fparam('learny.dueSignals')) or g >= int(util.fparam('learny.dueDenies')) or f >= int(util.fparam('learny.dueSteps')) or (run_finished and (n or f)):
        return f'{n} signal(s) + {g} guard block(s) + {f} failed step(s) since the last retro'
    return None


# ---- collisions: a step result that reports a collision / halt, open until a later run delivers its area (supervise)
def test_collision(text):
    """Return False for generic fix-report phrasing ('another agent') so it does not trigger false ACT collisions."""
    return bool(re.search(r'(?i)duplicate (agent|copy|writer|instance|session)|\b(agents?|cop(y|ies)|writers?|sessions?) collid|collid\w* with (an)?other (agent|writer|session)|two (agents|writers|sessions) (on|in|editing|writing) the same|another (agent|writer|session) (is|was) (also )?(editing|writing|running) (in |on )?(the same|this|my)|(halted|stopped editing)\b.{0,60}\b(another|other|duplicate|second) (agent|writer|session)', _s(text)))


def area_key(label):
    """Normalize an agent area key (build:area-ASK-3, fix:ASK-3@2, resume:ASK-3 -> ASK-3)."""
    return re.sub(r'^area-', '', re.sub(r'@.*$', '', _s(label).split(':')[-1]))


def select_open_collisions(collisions, delivered_at):
    """no later run (created after) delivered MRs for that area."""
    return [c for c in collisions if not (delivered_at.get(area_key(c.get('label'))) and _at(delivered_at[area_key(c.get('label'))]) and _at(c.get('created'))
                                          and _at(delivered_at[area_key(c.get('label'))]) > _at(c.get('created')))]


def track_add_per_task(refs, bound):
    """Register MRs grouped by task id when track add omits -Task; emit NOTE for untagged MRs."""
    from bossy.lib import track
    task_of_mr = track.task_of_mr
    run_track = track.run_track
    by = {r: task_of_mr(r) for r in refs}
    out = []
    un = [r for r in refs if not by[r]]
    if un:
        out.append(f"NOTE: {', '.join(un)} name(s) no task in title or branch: not registered (track add -Task <id> -Mrs ...)")
    sp = {k: v for k, v in bound.items() if k not in ('Mrs', 'Task', 'Action')}
    for t in _uniq([t for t in by.values() if t]):
        out += _list(run_track('add', task=t, mrs=[r for r in refs if by[r] == t], **sp))
    return out


# ---- decisions: the Decisions checklist, scope-word branches
def agent_tasks(ag, known):
    """Every task a brief area carries: its task(s), full item ids and short item refs of known (tracked) ids."""
    ts = ag['tasks'] if isinstance(ag.get('tasks'), list) else [ag.get('tasks')]
    return _uniq([x for x in [util.norm_task(_s(ag.get('task')))] + util.item_tasks(' '.join(_s(t) for t in ts)) + util.item_tasks(_s(ag.get('items')))
                   + util.short_task_refs(_s(ag.get('items')), known) if x])


def item_task_map():
    """Map between run item and task ids across launched agent briefs and task item records."""
    rows, known = [], tracked_ids()
    for f in _json_files('launches'):
        ba = f.get('args') if f.get('args') else f
        at = f.get('areaTasks') if isinstance(f.get('areaTasks'), dict) else {}   # buildy's per-area subtask
        for ag in _list(ba.get('agents') if isinstance(ba, dict) else None):
            if not isinstance(ag, dict) or not _s(ag.get('id')):   # a launch file may list agents as plain strings
                continue
            ts, sub = agent_tasks(ag, known), [x for x in [util.norm_task(_s(at.get(ag['id'])))] if x]   # sub: only a run's proof word reads it
            if ts or sub:
                rows.append({'run': _s(ba.get('run')), 'task': util.norm_task(_s(ba.get('task'))), 'agent': _s(ag.get('id')),
                             'items': [x for x in re.split(r'[\s,;]+', _s(ag.get('items'))) if x], 'tasks': ts, 'areaTasks': sub})
    own = {}
    for x in _json_files('tasks'):
        if x.get('task'):
            for i in _list(x.get('itemIds')):
                own.setdefault(str(i), []).append({'t': _s(x['task']), 'real': bool((x.get('spec') or {}).get('title'))})
    for i, v in own.items():
        o1 = [o for o in v if o['real']]
        if len(o1) != 1:
            o1 = v
        if len(o1) == 1:
            rows.append({'run': '*', 'agent': '', 'items': [i], 'tasks': [o1[0]['t']]})
    return rows


def publish_decisions(task, link=''):
    """Update a task's Decisions checklist via task_rollup without posting a comment."""
    from _kit import decisions, tracker
    rows = _list(decisions.task_rows(task))
    if not rows:
        return f'NONE {task}: no decision records for it (decide ask / record -Task)'
    try:
        tt = tracker.get_task(task)
    except Exception:
        tt = None
    if not (tt or {}).get('name'):   # -Item A2 resolves to task A2
        return f'SKIP {task}: no readable tracker task (an item code?): nothing published'
    if not link:
        link = _s(((jsonio.read_state(paths.task_file(task)) or {}).get('decisions') or {}).get('link'))
    items = _list(decisions.decision_items(rows, link, task))
    os_.prose_check('decisions', text='\n'.join(_s(i.get('text')) for i in items))   # warnings only: the records are the facts
    from crafty.lib import task_items
    r = task_items.set_task_checklist(task, 'Decisions', items)
    jsonio.update_task_index(task, lambda x: x.update(decisions={'rows': rows, 'link': link, 'publishedAt': _stamp()}))
    ok = len([i for i in items if i.get('done') and not re.search(r' → superseded by |^plan · ', _s(i.get('text')))])
    return f"PUBLISHED decisions of {task} ({ok} in force, {len([i for i in items if not i.get('done')])} open): {_s(r) if _s(r) else 'checklist updated'}"


def _branch_of(d):
    r = proc.run_exe('git', ['-C', d, 'branch', '--show-current'], timeout=20)   # param-ok: hang bound
    return (r.out or '').strip()


def add_scope_keys(rec):
    """Add-ScopeKeys: a person's scope word names an item: the record also takes the item's area branches and their MRs (in place)."""
    if _s(rec.get('gate')) != 'scope' or _s(rec.get('source')) not in ('askuser', 'chat') or not rec.get('item') or _list(rec.get('branches')):
        return
    it = _s(rec.get('item'))
    bd = [b for b in _json_files('board') if b and (not rec.get('run') or _s(b.get('run')) == _s(rec.get('run')))]
    alive = bool(rec.get('run')) and any(_s(b.get('status')) != 'left' for b in bd)   # a run with no live agent: its names may be another run's now
    on = [b for b in bd if (alive or _s(b.get('status')) != 'left') and it in re.split(r'[\s,]+', _s(b.get('items')))]
    areas = _uniq([x for b in on for x in (_s(b.get('area')), _s(b.get('agent'))) if x])
    if not areas:
        return
    slots = [s for s in _json_files('wt-slots') if isinstance(s, dict) and not s.get('parked')]   # wt-slots/lanes.json (legacy) is a list
    foreign = [_s(s.get('path')).replace('\\', '/') for s in slots if s.get('agent') not in areas]
    br = _uniq([x for x in [s.get('branch') for s in slots if s.get('agent') in areas]
                + [_branch_of(w) for b in on if _s(b.get('status')) != 'left' for w in _list(b.get('worktrees')) if str(w).replace('\\', '/') not in foreign and osp.exists(w)] if x])
    if not br:
        return
    cut = util.now() - datetime.timedelta(days=30)   # param-ok: lookback for one run's scope-log MRs
    mrs = _uniq([x for x in _list(rec.get('mrs')) + [r.get('mr') for r in log.read_log(['scope-log'], cut) if r.get('event') == 'area' and r.get('branch') in br] if x])
    rec['branches'] = br
    rec['mrs'] = mrs


def agent_branches(agent, run=''):
    """Return an agent's active branches from its leased pool slots and checkpoint worktrees."""
    if not agent:
        return []
    ck = util.checkpoint(agent, run) or {}
    return _uniq([x for x in [s.get('branch') for s in _json_files('wt-slots') if isinstance(s, dict) and s.get('agent') == agent and not s.get('parked')]
                  + [_branch_of(w) for w in _list(ck.get('worktrees')) if osp.exists(w)] if x])


# ---- run end: a closed run's board rows and leases, launch -Done, the launch -Self SUM
def _launch_run_name(a):
    from bossy.lib import launch
    return _s(launch.launch_run_name(a))


def close_run_rows(files, rows=False, by='launch -Done'):
    """the rows of a closed run's names are left and, without rows, their leases released -> lines."""
    from _kit import status
    recs = []
    for lf in [f for f in files if f and osp.exists(f)]:
        r = jsonio.read_json(lf)
        if isinstance(r, dict):
            r['file'] = lf
            recs.append(r)

    def names_of(r):
        a = r.get('args') if isinstance(r.get('args'), dict) else {}
        return _uniq([x for x in [_s(r.get('run')), _launch_run_name(r.get('args'))] + [osp.basename(_s(p).rstrip('\\/')) for p in (r.get('runDir'), a.get('runDir')) if p] if x])
    names = _uniq([n for r in recs for n in names_of(r)])
    if not names:
        return []
    wfs = _list(status.workflow_dirs())
    dir_of = lambda r: _s(r.get('wfDir')) if r.get('wfDir') else (next((w for w in wfs if osp.basename(_s(w)) == _s(r.get('runId'))), '') if r.get('runId') else '')
    busy = []
    from bossy.lib import supervise_resources
    for l in _json_files('launches'):
        if l.get('script') and not l.get('completed') and l.get('_file') not in [r['file'] for r in recs]:
            d = dir_of(l)
            if supervise_resources.run_live(d, []) if d else util.holder_alive(l) is True:
                busy += names_of(l)
    ends = [status.workflow_last_write(d) for d in [dir_of(r) for r in recs] if d and osp.exists(d)]
    end = _at(max(ends)) + datetime.timedelta(minutes=2) if ends else None   # param-ok: clock slack
    allb = _json_files('board')
    bm = util.fparam('idle.beatMinutes')
    cut = end or util.now() - datetime.timedelta(minutes=bm)
    past = lambda t: not t or (_at(t) or MIN) <= cut
    fresh = time.time() - bm * 60   # an agent still writing its transcript works: kept
    working = lambda r: bool(_s(r.get('transcript'))) and osp.exists(_s(r.get('transcript'))) and osp.getmtime(_s(r.get('transcript'))) > fresh
    gone = [e for e in allb if e.get('status') != 'left' and _s(e.get('run')) in names and _s(e.get('run')) not in busy and _s(e.get('type')) != 'coordinator'
            and past(e.get('beat')) and (not end or past(e.get('joined'))) and not working(e)]
    if not gone:
        return []

    def leave(x):
        x.update(status='left', finished=_stamp(), closedBy=by)
        return x
    for e in gone:
        util.update_entry(e['_file'], leave)
    out = [f"board: {len(gone)} row(s) of the closed run left ({', '.join(_s(e.get('agent')) + ' [' + _s(e.get('run')) + ']' for e in gone)})"]
    if rows:
        return out
    gs = [e.get('session') for e in gone]
    ids = [ag for ag in _uniq([e.get('agent') for e in gone]) if not any(x.get('agent') == ag and x.get('status') != 'left' and x.get('session') not in gs for x in allb)]
    for e in gone:
        try:
            supervise_resources.stop_left_shells(e)
        except Exception:
            pass
    from crafty.lib import wt_pool
    if ids:
        for ag in ids:
            wt_pool.remove_pool_waits(ag)
        out += _list(supervise_resources.release_agent(ids, reason=f'run closed ({by})'))
    return out


def close_finished_runs_rows():
    """rows of runs completed in the last 2 h; rows only, no output."""
    try:
        since = util.now() - datetime.timedelta(hours=2)   # param-ok: recent-finish sweep, runs every tick
        close_run_rows([l['_file'] for l in _json_files('launches') if l.get('script') and l.get('completed') and (_at(l['completed']) or MIN) > since], rows=True, by='run finished')
    except Exception:
        pass
    return None


def leave_miss(session, agent, run, force, rows, stale_min):
    """Return `{code, text}` when board leave finds no matching row."""
    own = sorted([r for r in rows if agent and not session and r.get('agent') == agent and (not run or r.get('run') == run)], key=lambda r: _s(r.get('beat')))
    opn = [r for r in own if r.get('status') != 'left']
    if opn:
        return {'code': 1, 'text': f"board leave -Force: {agent} ({opn[-1].get('session')}) beat {int(util.minutes_since(opn[-1].get('beat')) or 0)} min ago in a live session: kept (-Force leaves a row quiet for {_s(stale_min)} min or whose session process is gone; a stopped run: bossy.py launch -Done -RunId <id> leaves its rows)"}
    if own:
        r = own[-1]
        why = next((w for w in ('crashed', 'finished', 'takenOverAt', 'paused', 'stopped') if r.get(w)), '')
        why_tx = ', ' + re.sub('At$', '', why) if why else ''
        by_tx = f" by {r['closedBy']}" if r.get('closedBy') else ''
        if r.get('crashed') and r.get('_file'):   # a resumed agent leaving its crash-marked row: board.set_crashed never revives it
            util.update_entry(r['_file'], lambda x: {**x, 'finished': paths.kit_stamp()})
        return {'code': 0, 'text': f"board leave: {agent} already left ({r.get('session')}{why_tx}{by_tx}, last beat {util.hhmm(r.get('beat'))}): nothing to do"}
    return {'code': 1, 'text': f"board leave: unknown session '{session}' (nothing left; token lost: -Agent [-Run]; a gone row: -Force)"}


def leave_check(row_file):
    """Return refusal text if board leave is attempted while a gated check is running, else None."""
    from _kit import gate
    lr = jsonio.read_json(row_file) or {}
    gl = gate.gate_ledger()
    ck = []
    for d in (gl, osp.join(gl, 'queue')):
        for gf in sorted(glob.glob(osp.join(glob.escape(d), '*.json'))) if osp.isdir(d) else []:
            g = jsonio.read_json(gf) or {}
            if isinstance(g, dict) and g.get('pid') and lr.get('agent') and _s(g.get('owner')) == _s(lr.get('agent')) and proc.pid_alive(g['pid'], g.get('start') or None):
                ck.append(g)
    if ck:
        each = '; '.join(f"{_s(g.get('kind'))} pid {g['pid']}" + (f" in {g['dir']}" if g.get('dir') else '') for g in ck)
        return (f'REFUSED board leave: your check still runs ({each}); '
                'leaving now loses its Monitor and its result. Wait for it (keep the Monitor), then leave or hand off; -Force leaves anyway')
    return None


def complete_launch_done(hit, files):
    """Finalize `launch -Done`: run stop-learn, mark launch records completed, and close run board rows (logs to stderr)."""
    say = lambda s: print(f'[launch] {s}', file=sys.stderr)
    from bossy.lib import supervise_resources
    for h in hit:
        for x in _list(supervise_resources.stop_learn(h, 'launch -Done')):
            say(x)
    for rid in _uniq([_s(h.get('runId')) for h in hit if not h.get('completed') and h.get('runId')]):   # once per run
        add_relaunch_obs(rid)
    for x in files:
        with locks.locked(x):
            r = jsonio.read_json(x) or {}
            r['completed'] = _stamp()
            jsonio.write_state(x, r)
    say(f"marked completed: {', '.join(osp.basename(f) for f in files)}")
    try:
        for x in close_run_rows(files):
            say(x)
    except Exception as ex:
        say(f'board rows not closed: {ex}')


def add_relaunch_obs(run_id):
    """Record a workflows.relaunchTries observation (max relaunches needed, or timeout when the final try yielded no result)."""
    from _kit import status
    wd = next((d for d in _list(status.workflow_dirs()) if osp.basename(_s(d)) == run_id), None) if run_id else None
    j = osp.join(_s(wd), 'journal.jsonl') if wd else ''
    if not j or not osp.isfile(j):
        return
    ev = list(jsonio.read_jsonl(j))
    got = [e.get('agentId') for e in ev if e.get('type') == 'result']
    by = {}
    for s in [e for e in ev if e.get('type') == 'started']:
        by.setdefault(re.sub(r'~retry\d+$|@redo\d*$', '', _s(s.get('label'))), []).append(s)
    n, cut = 0, False
    for b, ss in by.items():
        re_n = len([s for s in ss if re.search(r'(~retry\d+|@redo\d*)$', _s(s.get('label')))])
        n = max(n, re_n)
        if re_n and ss[-1].get('agentId') not in got:
            cut = True
    _add_obs('workflows.relaunchTries', n, '', 'timeout' if cut else 'ok')


def format_launch_lines(lines):
    """Normalize launch output lines (non-empty, stripped, printable ASCII only)."""
    out = []
    for x in lines:
        for l in re.split(r'\r?\n', _s(x)):
            l = re.sub(r'[^\x20-\x7E]', '?', l).rstrip()
            if l:
                out.append(l)
    return out


def launch_sum(lines):
    """Compute SUM as the FNV hash of every BUDGET / CONFIG / TASKS / AREA TASK line (matching JS runner hash)."""
    return f"SUM {paths.fnv(chr(10).join(l for l in lines if re.match(r'^(BUDGET|CONFIG|TASKS|AREA TASK)', l)))}"


# ---- decision loops: an area whose last report repeats a decision it reported before (supervise)
def decision_loops(events, d):
    """Collect decision-loop rows `{label, created, what, action, cols}` from a workflow run folder."""
    from _kit import status
    from crafty.lib import supervise_report as srep
    lw = _at(status.workflow_last_write(d))
    if not lw or (util.now() - lw).total_seconds() / 3600 >= 24:
        return []
    lab, by = {}, {}
    st = [e for e in events if e.get('type') == 'started']
    res = [e for e in events if e.get('type') == 'result']
    for s in st:
        lab[s.get('agentId')] = re.sub(srep.RETRY_RX, '', _s(s.get('label')))
    for r in res:
        l = lab.get(r.get('agentId'))
        if not re.match(r'^(?!ship:)[\w-]+:.', _s(l)) or (r.get('result') or {}).get('needsDecision') is None:
            continue
        by.setdefault(area_key(l), []).append({'label': l, 'result': r.get('result') or {}})
    live = [area_key(lab.get(x.get('agentId'))) for x in _list(srep.running_now(st, [r.get('agentId') for r in res]))]   # a step still runs
    created = datetime.datetime.fromtimestamp(osp.getctime(d)).astimezone()
    name = osp.basename(d.rstrip('\\/'))
    nd = lambda r: _list(r['result'].get('needsDecision'))
    out = []
    for ak, rep in by.items():
        if len(rep) < 2 or ak in live:
            continue
        seen = [_s(x.get('decisionId')) for r in rep[:-1] for x in nd(r) if _s(x.get('decisionId'))]
        again = [x for x in nd(rep[-1]) if _s(x.get('decisionId')) in seen]
        if not again:
            continue
        ids = _uniq([_s(x.get('decisionId')) for x in again])
        q = _cut(_s(again[0].get('question')).strip(), 300)
        if len([x for x in _json_files('decisions') if _s(x.get('id')) in ids and x.get('answeredAt') and (_at(x['answeredAt']) or MIN) > lw]) >= len(ids):
            continue
        n = 1 + len([r for r in rep[:-1] if ids[0] in [_s(x.get('decisionId')) for x in nd(r)]])
        out.append({'label': rep[-1]['label'], 'created': created,
                    'what': f"area {ak} of run {name} ended on decision {', '.join(ids)}, reported {n} times ({', '.join(_uniq([_s(x.get('item')) for x in again]))}): {q}",
                    'action': f'bossy.py decide list: answer {ids[0]} with the option named (decide answer -Id {ids[0]}); answered already: the answer never reached the agent. Then relaunch the area (buildy mode resume) with the answer in its resume brief.',
                    'cols': {'kind': 'DECISION LOOP', 'who': f'{ak} ({name})', 'problem': f"ended on decision {', '.join(ids)} it reported {n} times"}})
    return out


# ---- launch tasks (launch -Self / -Tasks / -Check)
PLAN_OPTS = ['A: Start — /buildy launches this plan as summarised', 'B: Change — say what; briefy reworks the plan and asks again']
PLAN_NOGO = r"(?i)\b(no|nope|nah|not|cannot|never|hold|wait|stop|pause|cancel\w*|abort|later|until|after|unless|except|yet|tomorrow|but|change|first)\b|\w+n't\b"   # a start word that holds a no


def plan_gate(a, ask=False):
    """Plan first (owner 2026-12-07): the owner's own yes on briefy's summary (<brief>.owner.md, devtools.py render wave-brief)
    before /buildy starts; a changed summary needs a new yes. -> {state: off | ok | pending | change | held | unclear | crew | areas |
    none, id, file, answer, by}; ask (launch -Check only): a missing ask is made, an answer that is no yes is asked again (gate
    plan: no standing rule answers it); without ask it only reads. The owner's start word recorded first (decide record -Gate plan
    -Item <run | its task>) passes as ok."""
    f = osp.splitext(_s(a.get('brief')))[0] + '.owner.md' if a.get('brief') else ''
    if f and not osp.isabs(f) and not osp.exists(f):   # a relative brief: from the workspace root, never the caller's cwd
        f = osp.join(osp.dirname(paths.KIT_DIR), f)
    if not f or not osp.exists(f):   # no briefy render (a bugbrief wave, an older brief): nothing to confirm
        return {'state': 'off'}
    txt, run = jsonio.read_text(f) or '', _launch_run_name(a)
    extra = [_s(x.get('id')) for x in _list(a.get('agents')) if isinstance(x, dict) and f"`{_s(x.get('id'))}`" not in txt.partition('## Areas')[2].partition('## Decisions')[0]]
    if extra:   # the yes covers the summary's areas only (a subset passes: batches)
        return {'state': 'areas', 'file': f, 'answer': ', '.join(extra)}
    item = f'{run} plan {paths.fnv(txt)}'   # the summary's hash; spaces: never read as a task id
    def kin(x):   # a person's yes on the same summary text under a run of this wave (bugfix-1215 -> bugfix-1215-ordlock): a resumed area never re-asks
        r0, _, h0 = _s(x.get('item')).partition(' plan ')
        return h0 == paths.fnv(txt) and r0 != run and (run.startswith(f'{r0}-') or r0.startswith(f'{run}-')) and yes(x)
    find = lambda: next((x for x in sorted(_json_files('decisions'), key=lambda x: (_s(x.get('at')), x.get('status') == 'pending'), reverse=True)
                         if x.get('gate') == 'plan' and not _s(x.get('answer')).startswith('superseded') and (_s(x.get('item')) == item or kin(x))), None)
    pick = lambda x, k, w: bool(re.match(rf'(?i)\s*(?:{k}\s*(?:[:.)(—-]|$)|{w}\b)', _s(x.get('answer'))))
    nogo = lambda x: re.search(PLAN_NOGO, re.sub(r"(?i)\((?:(?:standing rule|rule-|dec-|via|chat|owner \d{4}-)[^)]*|owner AskUserQuestion(?:\s+\d{4}-\d\d-\d\d)?(?:;\s*told:[^)]*)?)\)|\bowner \d{4}-\d\d-\d\d\b|\b(?:no|nothing to|without)\s+(?:more\s+)?(?:changes?|edits|notes)\b|\bowner chat \d{4}-\d\d-\d\d(?:\s+\d\d:\d\d(?:\s+[a-z]{2,4})?)?,?\s*verbatim:\s*[\"“]\s*(?:yes+|yep|yeah|ok|go|start|launch)\b(?:,?\s+but\s+(?:let'?s\s+)?(?:build|start|launch)(?:\s+it)?\s+tomorrow(?:,?\s+not\s+today)?)?(?:\s+i\s?gues+)?[\s.!]*[\"”]",
                                                 ' ', re.sub(r'(?i)\bafter\b(?!\s+(?:I|we|you|my|our|the owner)\b)' if re.match(r'(?i)\s*A\s*[:.)]\s*(?:yes\b[\s,]*)?(?:start|launch|go)\b', _s(x.get('answer'))) else r'(?!)', ' ', _s(x.get('answer')).replace('’', "'"))))   # "A: yes, start after X" = the Start option, its words are no hold; provenance and 'no changes' are no no-word
    yes = lambda x: x.get('status') == 'answered' and x.get('source') != 'rule' and not _crew(x.get('by')) and pick(x, 'A', 'start') and not nogo(x)
    o, said = find(), ''
    from bossy.lib import decide
    ids = {util.norm_task(t) for g in _list(a.get('agents')) if isinstance(g, dict) for t in [_s(g.get('task'))] + util.item_tasks(_s(g.get('items'))) if t}
    # decide record -Gate plan on a start question: the owner's word given before the summary (briefy 2026-12-10). The newest record
    # per item (the run or its tasks) decides; all must be a person's plain go newer than every answered ask of the run (a B: change
    # needs the new summary's yes); a newer no beats any yes, on either route
    wave = {run} | {r for r in (_s(x.get('item')).partition(' plan ')[0] for x in _json_files('decisions') if x.get('gate') == 'plan') if r != run and (run.startswith(f'{r}-') or r.startswith(f'{run}-'))}   # the wave's own start word counts as the area's
    mine = lambda it: it in wave or (util.norm_task(it) and re.search(r'\d', it) and (util.norm_task(it) in ids or it in run.split('-')))
    newest = {}
    for x in sorted(_json_files('decisions'), key=lambda x: _s(x.get('at'))):
        if x.get('gate') == 'plan' and not x.get('ask') and x.get('status') == 'answered' and mine(_s(x.get('item'))) and re.search(r'(?i)\b(start|launch)\b', _s(x.get('question'))):
            newest[util.norm_task(_s(x.get('item'))) or _s(x.get('item'))] = x
    go = lambda x: (x.get('source') != 'rule' and not _crew(x.get('by')) and not nogo(x)
                    and (pick(x, 'A', 'start') or re.match(r'(?i)\s*(yes|go|ok|launch|do it|do all)\b', _s(x.get('answer')))))
    last_ask = max((_s(x.get('answeredAt') or x.get('at')) for x in _json_files('decisions') if x.get('gate') == 'plan' and x.get('status') == 'answered'
                    and _s(x.get('item')).startswith(f'{run} plan ') and not _s(x.get('answer')).startswith('superseded')), default='')
    rg = next((x for x in newest.values() if _s(x.get('item')) in wave and go(x)), None)   # a go on the run clears older holds of its tasks
    newest = {k: x for k, x in newest.items() if not rg or _s(x.get('at')) >= _s(rg.get('at'))}
    nos = [x for x in newest.values() if not go(x)]
    pre = max(newest.values(), key=lambda x: _s(x.get('at'))) if newest and not nos and all(_s(x.get('at')) > last_ask for x in newest.values()) else None
    if nos and o and o.get('status') == 'answered' and max(_s(x.get('at')) for x in nos) > _s(o.get('answeredAt') or o.get('at')):
        n = max(nos, key=lambda x: _s(x.get('at')))
        return {'file': f, 'id': n.get('id'), 'answer': _s(n.get('answer')), 'by': _s(n.get('by')), 'why': '', 'state': 'held', 'item': _s(n.get('item'))}
    if pre:
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            for old in [x for x in _json_files('decisions') if ask and x.get('gate') == 'plan' and x.get('status') == 'pending' and _s(x.get('item')).startswith(f'{run} plan ')]:
                decide.decide('answer', id_=old['id'], answer=f"superseded: the owner's start word {pre.get('id')}", by='briefy')
        return {'file': f, 'id': pre.get('id'), 'answer': _s(pre.get('answer')), 'by': _s(pre.get('by')), 'why': '', 'state': 'ok'}
    if ask and (not o or (o.get('status') == 'answered' and not yes(o))):
        import contextlib, io
        head = re.search(r'^\*\*Result:\*\* (.*?)\n\n', txt, re.M | re.S)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            for old in [x for x in _json_files('decisions') if x.get('gate') == 'plan' and x.get('status') == 'pending' and _s(x.get('item')).startswith(f'{run} plan ')]:
                decide.decide('answer', id_=old['id'], answer='superseded: the plan summary changed', by='briefy')   # one open ask per run
            decide.decide('ask', run=run, agent='briefy', item=item, gate='plan', recommend='A', options=list(PLAN_OPTS), question='Start this plan?',
                                                 context=f"today: briefy planned {' '.join(head.group(1).split()) if head else 'the wave'}; summary {f}")
        o, said = find(), buf.getvalue().strip()
    g = {'file': f, 'id': (o or {}).get('id'), 'answer': _s((o or {}).get('answer')), 'by': _s((o or {}).get('by')), 'why': said}
    if not o or o.get('status') != 'answered':
        if o:   # why the earlier answer of this summary was not taken (each refusal opens a new ask)
            pv = next((x for x in sorted(_json_files('decisions'), key=lambda x: _s(x.get('at')), reverse=True) if x.get('gate') == 'plan' and _s(x.get('item')) == item
                       and x.get('status') == 'answered' and not _s(x.get('answer')).startswith('superseded')), None)
            if pv and not yes(pv):
                m = nogo(pv)
                g['prev'] = f"{pv.get('id')} ('{' '.join(_s(pv.get('answer')).split())[:60]}') was not taken: " + (
                    'a standing rule answered' if pv.get('source') == 'rule' else f"answered by {_s(pv.get('by'))}, no person" if _crew(pv.get('by'))
                    else 'B (Change)' if pick(pv, 'B', 'change') else 'neither A (Start) nor B' if not pick(pv, 'A', 'start') else f"hold word '{m.group(0)}'")
        return {**g, 'state': 'pending' if o else 'none'}
    if o.get('source') == 'rule' or _crew(g['by']):
        return {**g, 'state': 'crew'}
    return {**g, 'state': 'ok' if yes(o) else 'change' if pick(o, 'B', 'change') else 'unclear'}


def plan_refusal(g):
    """The 'TASKS REFUSED plan' line of a plan gate state ('' when off / ok)."""
    chk = 'bossy.py launch -Check -ArgsFile <args> (prints the summary, opens the ask)'
    say = {'none': f"no plan ask yet{' (' + g['why'] + ')' if g.get('why') else ''}: {chk}",
           'areas': f"area {g.get('answer')} is not in the summary the owner confirms ({g.get('file')}): devtools.py render wave-brief, then {chk}",
           'unclear': f"{g.get('id')} answered '{g.get('answer')}': neither A (Start) nor B (Change): {chk}, then decide answer -Answer 'A' or 'B: <words>'",
           'pending':f"DECISION {g.get('id')} pending: show the owner {g.get('file')} in chat, word for word, ask Start / Change (bossy E4), then decide answer -Id {g.get('id')}{' (new ask: ' + g['prev'] + ')' if g.get('prev') else ''}",
           'crew': f"{g.get('id')} answered by {g.get('by')}, no person: only the owner's own answer starts a plan: {chk}",
           'held': f"the owner's hold {g.get('id')} ('{g.get('answer')}') is newer than the summary yes: on the owner's go, decide record -Gate plan -Item {g.get('item')} (or the run) -Question 'Start {g.get('item')}?' -Answer '<their words>'",
           'change': f"the owner asked a change ({g.get('id')}: {g.get('answer')}): briefy kind rule-change with those words, then {chk}"}
    return f"TASKS REFUSED plan: {say[g['state']]}" if g['state'] in say else ''


def plan_flags(records):
    """supervise: a live /buildy run whose plan summary has no owner yes (changed mid-run, or launched by resume) -> WATCH rows."""
    out = []
    for r in records:
        a = r.get('args')
        if not isinstance(a, dict) or not _s(r.get('script')).lower().endswith('buildy.js') or r.get('completed'):
            continue
        try:
            g = plan_gate(a)
        except Exception:   # an unreadable brief never stops supervise
            continue
        if g['state'] in ('none', 'change', 'held', 'crew', 'unclear', 'areas'):   # pending: its DECISION flag asks already
            run = _launch_run_name(a)
            out.append({'what': f"run {run}: the plan summary {g['file']} has no owner yes ({g['state']}{': ' + g['id'] if g.get('id') else ''}): briefy decisions the owner never saw may be building",
                        'action': f"Show the owner {g['file']} in chat, then bossy.py launch -Check -ArgsFile {g['file'][:-len('.owner.md')]}.args.json (opens the ask again); decide answer its id.",
                        'cols': {'kind': 'PLAN UNSEEN', 'who': run, 'problem': 'plan summary not confirmed by the owner'}})
            break
    return out


def test_launch_tasks(a, file='', run_name=''):
    """Validate launch tasks and return `(lines, exit_code)` with one 'TASKS REFUSED' line per gap."""
    from _kit import tracker
    if file:
        a = jsonio.read_json(file)
        if not isinstance(a, dict):
            return ['usage: launch -Check -ArgsFile <buildy args .json>'], 2
    mode_bad = [f"TASKS REFUSED args: mode '{a['mode']}': buildy.js takes feature, bugfix or resume (re-render: devtools.py render wave-brief)"] if a.get('mode') and _s(a['mode']) not in ('feature', 'bugfix', 'resume') else []
    ids = _uniq([x for x in [util.norm_task(t) for g in _list(a.get('agents')) if isinstance(g, dict) for t in [_s(g.get('task'))] + util.item_tasks(_s(g.get('items')))] if x])[:20]
    bd = osp.dirname(_s(a.get('brief'))) if a.get('brief') else ''
    par, read, out = {}, 0, []
    from bossy.lib import task_rollup
    from crafty.lib import task_items
    for i in ids:
        try:
            t = tracker.get_task(i)
        except Exception:
            t = None
        if not (t or {}).get('name'):
            continue
        read += 1
        p = _s(t.get('parent'))
        il = task_items.items_label()
        gap = [g for g in _list(task_items.task_text_gaps(t['name'], t.get('description'), subtask=True, bug=task_items.bug_task(t))) if p or g in ('a description', il)]   # the owner's own task: Items only
        if (jsonio.read_state(paths.task_file(i)) or {}).get('itemsSig'):   # a kit checklist
            gap = [g for g in gap if g != il]
        if gap:
            lg = task_items.resolve_legacy_gap(i, t, gap, file)
            if lg.get('line'):
                out.append(lg['line'])
            gap, t = _list(lg.get('gap')), lg.get('t') or t
        if gap:
            out.append(f"TASKS REFUSED {i}: its description lacks {', '.join(gap)} (templates.md task-description): "
                       + (f"crafty.py tracker update {i} -Spec <json> (crafty.py 'task spec')" if p else f"crafty.py tracker scope -Task {i} -Add '**{il}:** <ids>' (the owner's text stays)"))
        elif not file:
            try:
                out += _list(task_rollup.update_task_items(i, t))
            except Exception as ex:
                out.append(f'ITEMS {i} failed: {str(ex).splitlines()[0] if str(ex) else ""}')
        if not p or p in par or tracker.qa_bug(t):   # a QA [Bug] child gives its parent no delivery section (owner 2026-12-18)
            continue
        try:
            pt = tracker.get_task(p)
        except Exception:
            pt = None
        par[p] = 1
        if not (pt or {}).get('name') or '<!-- kit:delivery -->' in _s(pt.get('description')):
            continue
        if not file and bd and _list((task_rollup.read_triage(bd) or {}).get('rows')):
            task_rollup.task_rollup(task=p, frm=bd, quiet=True)
            tracker.clear_memo(p)
            if '<!-- kit:delivery -->' in _s((tracker.get_task(p) or {}).get('description')):
                continue
        out.append(f'TASKS REFUSED {i}: parent {p} has no delivery section: bossy.py track rollup -Task {p} -From <brief dir with an item table (ID, Area columns)>')
    if ids and not read:
        out.append(f'TASKS UNKNOWN: none of {len(ids)} item task(s) read from the tracker: not checked')
    from bossy.lib import sessions
    claims = sessions.task_claims(run_name or _launch_run_name(a)) or {}   # any session's live run: one run per task
    out = [f'TASKS REFUSED {i}: {claims[i]} works on it now: add the work to that run (bossy E8), never launch it twice' for i in ids if claims.get(i)] + out + mode_bad
    nospec = [i for i in ids if not (jsonio.read_state(paths.task_file(i)) or {}).get('specKey')]   # a flag, never a refusal; one line for all
    out += [f"NO SPEC {', '.join(nospec)}: built from the acceptance lines and the owner decisions only (briefy spec write <id>; reviewer and gate then have no S-ids)"] if nospec else []
    if not file:
        return out, 0   # launch -Self: launch_task_steps adds the plan gate (read-only, fail closed)
    pg = plan_gate(a, ask=True)   # -Check (the coordinator / briefy): the block the owner reads, the ask, the gate's state
    if pg['state'] != 'off':
        out = [f"OWNER SUMMARY {pg['file']} (relay to the owner in chat, word for word):", *(jsonio.read_text(pg['file']) or '').splitlines(),
               f"PLAN {pg['state']}: {pg.get('id')}{' answered ' + pg['answer'] + ' by ' + pg['by'] if pg['state'] == 'ok' else ''}"] + out + [x for x in [plan_refusal(pg)] if x]
    if any(l.startswith('TASKS REFUSED') for l in out):
        return out, 1
    return out + [f"TASKS ok: {len(_list(a.get('agents')))} area(s)"], 0


def launch_task_steps(a, run_name, rec_file, verify=False):
    """Execute the launch task check (except on resume) and create area subtasks when nothing is refused; verify: no status write."""
    tk = []
    if _s(a.get('mode')) != 'resume':
        try:
            tk = test_launch_tasks(a, run_name=run_name)[0]
        except Exception as ex:
            tk = [f'TASKS UNKNOWN: {ex}']
    try:   # resume too: an approved plan stays ok, an older brief has no summary (off)
        pr = plan_refusal(plan_gate(a))
    except Exception as ex:   # fail closed: no launch on an unread gate
        pr = f'TASKS REFUSED plan: gate check failed ({ex}): bossy.py launch -Check -ArgsFile <args>'
    tk += [pr] if pr else []
    if not any(re.match('^TASKS REFUSED', l) for l in tk):
        try:
            tk += new_area_tasks(a, run_name, rec_file)
        except Exception as ex:
            tk.append(f'AREA TASKS UNKNOWN: {ex}')
        tk += [] if verify else start_failed_tasks(a, run_name)
    return tk


def tracked_ids():
    """Tracked task ids (no MR-ref keys): the ids a short item ref may name."""
    return [k for k in jsonio.read_tracking()['tasks'] if util.norm_task(k) == k and not re.search(r'!|\s', k)]


def start_failed_tasks(a, run_name):
    """A launch starts the fix round of every failedTesting task its areas carry: -> inProgress (owner 2026-12-09)."""
    from _kit import tracker
    known, out, bad = tracked_ids(), [], {}
    for t in _uniq([t for g in _list(a.get('agents')) if isinstance(g, dict) for t in agent_tasks(g, known)]):
        try:
            if tracker.status_is(_s((tracker.get_task(t) or {}).get('status')), 'failedTesting'):
                r = _s(tracker.set_status(t, 'inProgress', f'failed testing, fix round {run_name}'))
                out.append(f'FIX ROUND {t}: ' + (r[9:] if r.startswith('SKIPPED') else 'failed testing -> in progress'))
        except Exception as ex:
            bad[t] = (str(ex).splitlines() or [''])[0]
    if bad:   # one line: 15 item ids the tracker refused printed 15 long API errors (launch -Self, 2026-12-16)
        first = next(iter(bad.values()))
        out.append(f"FIX ROUND {', '.join(bad)}: status not set: {first[:200] + '...' if len(first) > 200 else first}")
    return out


def _set_area_task(t, mapping):
    def ch(x):
        am = dict(x['areaTasks']) if isinstance(x.get('areaTasks'), dict) else {}
        am.update(mapping)
        x['areaTasks'] = am
    jsonio.update_task_index(t, ch)


def _link_area_spec(parent, gid, sid, g):
    """An area subtask gets the parent's spec (and the area's specIds, the wave brief's agents[].specIds): the rule list and the S-id gates read the task's own index."""
    sk = (jsonio.read_state(paths.task_file(parent)) or {}).get('specKey')
    raw = g.get('specIds')
    ids = [x for x in (re.split(r'[,\s]+', raw) if isinstance(raw, str) else [_s(v) for v in _list(raw)]) if x]
    if not sk:
        return ''
    if not ids:   # linking all rules would make this area answer for the other areas' S-ids
        return f'AREA SPEC {gid} {sid} NOT LINKED: no specIds in the brief (agents[].specIds)'
    cur = jsonio.read_state(paths.task_file(sid)) or {}
    if cur.get('specKey') == sk and list(cur.get('specIds') or []) == ids:
        return ''
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'devtools.py'), 'spec', 'link', sid, sk, '--ids', ','.join(ids)], timeout=120)   # param-ok: hang bound
    last = (((r.out or '') + (r.err or '')).strip().splitlines() or ['linked'])[-1]
    return f"AREA SPEC {gid} {sid}{' FAILED' if r.code else ''}: {last}"


def new_area_tasks(a, run_name, rec_file):
    """Create one subtask per area once when 2+ areas share a task, printing 'AREA TASK <area> <id>' and updating area-tasks.json."""
    from _kit import tracker
    by = {}
    for g in [g for g in _list(a.get('agents')) if isinstance(g, dict) and g.get('id')]:
        t = util.norm_task(_s(g.get('task') or a.get('task')))
        if t:
            by.setdefault(t, []).append(g)
    bd = osp.dirname(_s(a.get('brief'))) if a.get('brief') else ''
    from bossy.lib import task_rollup
    rows = _list((task_rollup.read_triage(bd) or {}).get('rows')) if bd else []
    rc = {}
    brief = _s(a.get('brief'))
    if brief and osp.exists(brief):
        tables = task_rollup.md_tables(jsonio.read_text(brief) or '')
        for tb in tables:
            if 'agent' in tb.get('head', []) and 'repos' in tb.get('head', []):
                for r in tb.get('rows', []):
                    rc[_s(r.get('agent'))] = ', '.join(x.split('@')[0] for x in re.split(r'[,\s]+', _s(r.get('repos'))) if x.split('@')[0])
    mp, out = {}, []
    from crafty.lib import task_items
    for t, gs in by.items():
        if len(gs) < 2:
            continue
        pt = tracker.get_task(t) or {}
        if not pt.get('name'):
            out.append(f'AREA TASKS UNKNOWN {t}: not read from the tracker')
            continue
        known = (jsonio.read_state(paths.task_file(t)) or {}).get('areaTasks') or {}
        nk = task_items.name_kind(_s(pt.get('name')))
        nm = nk.get('rest', '')
        kind = 'Bug' if task_items.bug_task(pt) else nk.get('kind')
        h1 = ''
        if brief and osp.exists(brief):   # "# Wave brief: <name> <id>, <date>"
            head = next((l for l in (jsonio.read_text(brief) or '').splitlines()[:3] if re.match(r'^#\s', l)), '')
            h1 = re.sub(r',?\s*\d{4}-\d{2}-\d{2}\s*$', '', re.sub(re.escape(t), '', re.sub(r'^#\s*(?:[\w -]*brief:\s*)?', '', head), flags=re.I))
        prod = re.split(r' [—-] ', nm, 1)[0].strip() if re.search(r' [—-] ', nm) else (h1.strip() if h1.strip() else re.sub(r'\s*\([^)]*\)\s*$', '', nm).strip())
        url = _s(pt.get('url')) or tracker.url(t)
        for g in gs:
            gid = _s(g.get('id'))
            sid = _s(known.get(gid)) if isinstance(known, dict) else ''
            if sid:
                try:
                    nm2 = _s((tracker.get_task(sid) or {}).get('name'))
                except Exception:
                    nm2 = ''
                if nm2:
                    mp[gid] = sid
                    out.append(f'AREA TASK {gid} {sid} (kept)')
                    continue
            area = re.split(r'[,;(]', _s(g.get('area')))[0].strip()
            if len(area) > 60:
                area = area[:60].strip()
            its = [x for x in re.split(r'[,\s]+', _s(g.get('items'))) if x]
            rp = rc.get(gid, '')
            ttl = f"{prod} — {gid} {area}{f' ({rp})' if rp else ''}"
            fnd = find_area_task(pt, gid, ttl)   # the index lost it: reuse, never a second subtask
            if fnd:
                mp[gid] = fnd
                out.append(f'AREA TASK {gid} {fnd} (found)')
                _set_area_task(t, {gid: fnd})
                continue
            spec = {'kind': kind, 'title': ttl, 'parent': t, 'code': gid, 'assignee': _s((_list(pt.get('assignees')) or [''])[0]), 'newTask': f'area {gid} of run {run_name}',
                    'problem': f"Area {gid} of {url}: {_s(g.get('area'))}", 'goal': f"Deliver items {', '.join(its)} (area {gid}) of the parent task.",
                    'items': [{'code': i, 'desc': next((_s(r.get('title')) for r in rows if _s(r.get('id')) == i), '') or area} for i in its],
                    'acceptance': [f"Items {', '.join(its)} meet the parent task's acceptance, tested on the local env."], 'links': [url], 'proseOk': 'rendered from the brief'}
            sf2 = osp.join(paths.kit_path('tmp', create=True), f'area-task-{gid}-{os.getpid()}.json')
            with open(sf2, 'w', encoding='utf-8') as fh:
                json.dump(spec, fh, ensure_ascii=False, indent=2)
            j, o = None, ''
            for _try in (1, 2):
                r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'crafty', 'crafty.py'), 'tracker', 'create', '-Spec', sf2, '-Force'], timeout=300)   # param-ok: hang bound
                o = (r.out or '') + (r.err or '')
                try:
                    j = json.loads(o[o.index('{'):])
                except ValueError:
                    j = None
                if not (j or {}).get('id'):
                    fnd = find_area_task(pt, gid, ttl)
                    if fnd:   # it landed, its output did not
                        j = {'id': fnd, 'url': tracker.url(fnd)}
                if (j or {}).get('id') or not re.search(r'HTTP 4\d\d', o) or 'checklist' in o:
                    break
            if osp.exists(sf2):
                os.remove(sf2)
            if not (j or {}).get('id'):
                out.append(f"AREA TASK {gid} FAILED: {([l for l in o.split(chr(10)) if l.strip()] or [''])[-1]}")
                continue
            mp[gid] = _s(j['id'])
            out.append(f"AREA TASK {gid} {j['id']} {_s(j.get('url'))}")
            _set_area_task(t, {gid: _s(j['id'])})   # kept at once: a killed run's rerun reuses it
        _set_area_task(t, dict(mp))
        out += [x for g in gs if mp.get(_s(g.get('id'))) for x in [_link_area_spec(t, _s(g.get('id')), mp[_s(g.get('id'))], g)] if x]
    if not mp:
        return out
    if bd and osp.isdir(bd):
        jsonio.write_atomic(osp.join(bd, 'area-tasks.json'), json.dumps({'agents': [{'id': k, 'task': v} for k, v in mp.items()]}, ensure_ascii=False, indent=2))
    if rec_file and osp.exists(rec_file):
        r = jsonio.read_state(rec_file) or {}
        r['areaTasks'] = mp
        jsonio.write_state(rec_file, r)
    return out


def area_subtask(task, area=''):
    """Return the area subtask id for a task and area (or '' when none exists)."""
    am = (jsonio.read_state(paths.task_file(task)) or {}).get('areaTasks')
    if not am:
        return ''
    if not area and os.environ.get('CLAUDE_AGENT'):
        rows = sorted([b for b in _json_files('board') if b.get('agent') == os.environ['CLAUDE_AGENT']], key=lambda b: _s(b.get('joined')), reverse=True)
        area = _s(rows[0].get('area')) if rows else ''
    sid = _s(am.get(area)) if area and isinstance(am, dict) else ''
    return sid if sid and sid != task else ''


def add_area_subtask_track(task, area, refs, bound):
    """Propagate an item's tracked MRs to its area subtask so items tick and promote together."""
    sub = area_subtask(task, area)
    if not sub:
        return []
    ax = {'task': sub, 'mrs': ','.join(refs), 'quiet': bool(bound.get('Quiet')), 'detail': bool(bound.get('Detail'))}
    for pk in ('OnMerged', 'HoldPromotion'):
        if pk in bound:
            ax[pk[0].lower() + pk[1:]] = bound[pk]
    from crafty.lib import task_items
    try:
        task_items.resolve_tracker_id(sub)
        err = ''
    except Exception as ex:
        err = str(ex)
    if err:
        return [f'WARNING area subtask {sub} not tracked (the item is): {err}']
    from bossy.lib import track
    return _list(track.run_track('add', **ax))


def supervise_flags_area_tasks(auto_fix=False):
    """Supervise hook: raise ACT for any open area subtask whose parent's tracked MRs have all merged."""
    tr = jsonio.read_tracking()
    tasks = tr.get('tasks') or {}
    out = []
    for p in [p for p in tasks.values() if p.get('done') and _fresh(p.get('doneAt'), 14 * 1440)]:
        am = (jsonio.read_state(paths.task_file(p['task'])) or {}).get('areaTasks')
        if not am:
            continue
        for an, sid in am.items():
            sid = _s(sid)
            if not sid or sid == p['task'] or tasks.get(sid):
                continue
            mine = [m for m in area_mrs(an) if m in _list(p.get('mrs'))]   # only an area a run delivered, its own MRs
            if not mine:
                continue
            out.append({'level': 'ACT', 'what': f"AREA TASK {sid} (area {an} of {p['task']}) open: its area's MRs merged, the subtask never tracked", 'kind': 'AREA TASK', 'who': 'tracker',
                        'action': f"python -X utf8 {osp.join(paths.KITLIB, 'bossy', 'bossy.py')} track add -Task {p['task']} -Area {an} -Mrs '{','.join(mine)}' (the subtask gets the MRs: Items tick, it promotes)",
                        'problem': f'area subtask {sid} not tracked', 'next': f"track add -Task {p['task']} -Area {an}"})
    return out


def area_mrs(area):
    """Return normalized tracked MR refs (`repo!n`, GitLab and GitHub URLs) recorded in a wave file for an area."""
    out = []
    wd = paths.kit_path('waves')
    for f in sorted(glob.glob(osp.join(glob.escape(wd), '*.json'))) if osp.isdir(wd) else []:
        w = jsonio.read_state(f) or {}
        ag = (w.get('agents') or {}).get(area) if isinstance(w.get('agents'), dict) else None
        for m in _list((ag or {}).get('mrs') if isinstance(ag, dict) else None):
            u = _s(m.get('url')) if isinstance(m, dict) else _s(m)
            if u:
                out.append(_norm_ref(u))
    return _uniq(out)


def find_area_task(pt, id_, title):
    """an existing area subtask of pt (or its own parent) for area id_: a stored task file with spec.code id_, else a
    subtask named exactly title or carrying the area marker "— <id> " with "Area <id> of" in its text."""
    from _kit import tracker
    par = [x for x in (_s(pt.get('id')), _s(pt.get('parent'))) if x and x != '-']

    def live(s):
        try:
            return _s((tracker.get_task(s) or {}).get('name'))
        except Exception:
            return ''
    td = paths.kit_path('tasks')
    fs = sorted(glob.glob(osp.join(glob.escape(td), '*.json')), key=osp.getmtime, reverse=True) if osp.isdir(td) else []
    for f in fs:
        if f'"{id_}"' not in (jsonio.read_text(f) or ''):
            continue
        x = jsonio.read_state(f) or {}
        if _s((x.get('spec') or {}).get('code')) == id_ and _s((x.get('spec') or {}).get('parent')) == _s(pt.get('id')) and live(osp.splitext(osp.basename(f))[0]):
            return osp.splitext(osp.basename(f))[0]
    mark = f'— {id_} '
    from crafty.lib import task_items
    nk = task_items.name_kind
    for p in par:
        tracker.clear_memo(p)   # a sibling area made in this launch is not in an older read
        subs = [s for s in _list((tracker.get_task(p) or {}).get('subtasks')) if s.get('id') and _s(s['id']) != _s(pt.get('id'))]
        pu = _s(pt.get('url')) or tracker.url(_s(pt.get('id')))
        desc = lambda s: _s((tracker.get_task(s['id']) or {}).get('description'))
        hit = [s for s in subs if nk(_s(s.get('name'))).get('rest') == title and (p == _s(pt.get('id')) or f'Area {id_} of {pu}' in desc(s))]
        hit += [s for s in subs if p == _s(pt.get('id')) and mark in f"{_s(s.get('name'))} " and re.search(f'Area {re.escape(id_)} of', desc(s))]
        opn = [s for s in hit if not tracker.status_is(_s(s.get('status')), 'closed')]
        one = (opn + hit or [None])[0]
        if one:
            return _s(one['id'])
    return None


def launch_tasks_verb(run='', args_file='', d=''):
    """Run launch tasks preparation, emit lines + SUM, and return the exit code."""
    if not (run and args_file):
        print('usage: launch -Tasks -Run <run> -ArgsFile <buildy args .json>')
        return 2
    from bossy.lib import launch
    raw = launch.read_args(osp.abspath(args_file))   # -Self's reader: a CRLF file hashed to another record name (2026-12-09)
    a = json.loads(raw)
    sf = launch.self_launch_file('buildy.js', run, paths.fnv(raw))
    if not osp.exists(sf):
        print(f'MISSING: no record {sf} (launch -Self first)')
        return 1
    ln = format_launch_lines(launch_task_steps(a, run, sf)) + ['TASKS DONE']
    _out(ln + [launch_sum(ln)])
    return 0


# ---- params: the bossy.py param verbs (audited in history and params-changes.jsonl)
def param_verb(action, key='', value='', context='', json_=False):
    """Execute param subcommands (`history | show | pin | unpin | approve | freeze | reset`): lines, a JSON string, or an `ERROR ...` string (the verb maps it to exit 2)."""
    st = params.read_params()
    reg = list(params.keys())
    hm = lambda t: _at(t).astimezone().strftime('%m-%d %H:%M') if t and _at(t) else ''
    if action == 'history':
        h = [x for x in _list(st.get('history')) if not key or x.get('key') == key][-30:]
        if json_:
            return _compact(h)
        return [f"{_at(x['at']).astimezone().strftime('%Y-%m-%d %H:%M')} {x.get('key')} [{x.get('ctx')}] {_s(x['from']) if x.get('from') is not None else 'default'} -> {_s(x['to']) if x.get('to') is not None else 'default'}: {_s(x.get('why'))}" for x in h]
    if action == 'show':
        rows = []
        bk = st.get('byKey') or {}
        for k in [k for k in reg if not key or k == key]:
            sp = params.spec(k)
            cs = [c for c in (bk.get(k) or {}) if not context or c == context]
            if not cs:
                rv = params.resolve(k, sp.get('default'), context, st)
                rows.append({'key': k, 'ctx': '_', 'how': sp.get('spec'), 'default': sp.get('default'), 'effective': rv[0], 'source': rv[1], 'n': 0, 'win': sp.get('win'),
                             'range': '..'.join(_s(x) for x in params.clamp(sp, _fl(sp.get('default')))) if sp.get('how') != 'config' else None,
                             'state': 'config' if sp.get('how') == 'config' else ('pinned' if _s(rv[1]).startswith('pin') else 'collecting')})
                continue
            for c in cs:
                e = bk[k][c]
                rv = params.resolve(k, e.get('d'), c if c != '_' else '', st)
                q = (st.get('queue') or {}).get(f'{k}|{c}')
                cad = e.get('cad') if isinstance(e.get('cad'), dict) else {}
                nr = sorted(x for x in [_at(e['changed']) + datetime.timedelta(days=1) if e.get('changed') and _at(e['changed']) else None, _at(e.get('hold')), _at(params.now())] if x)
                frozen = _at(e.get('frozen'))
                state = ('pinned' if _s(rv[1]).startswith('pin') or rv[1] == 'env' else 'frozen' if frozen and frozen > _at(params.now()) else 'live' if rv[1] == 'learned'
                         else 'shadow' if e.get('rec') is not None else 'default')
                bl = e.get('byLoad') if isinstance(e.get('byLoad'), dict) else {}
                rows.append({'key': k, 'ctx': c, 'how': sp.get('spec'), 'default': e.get('d'), 'learned': e.get('rec'), 'effective': rv[0], 'source': rv[1], 'n': _int(e.get('n')),
                             'conf': e.get('conf'), 'p50': e.get('p50'), 'p90': e.get('p90'), 'max': e.get('max'), 'clamp': bool(e.get('clamp')), 'win': sp.get('win'),
                             'range': '..'.join(_s(x) for x in params.clamp(sp, _fl(e['d']))) if e.get('d') else None, 'changed': e.get('changed'), 'dir': e.get('dir'),
                             'why': e.get('why'), 'note': e.get('note'), 'frozen': e.get('frozen'), 'nextRisky': nr[-1].isoformat() if nr else None,
                             'obsNeeded': max(0, 5 - _int(e.get('fresh'))),
                             'shadowLeft': max(0, math.ceil(_fl(config.setting('params.shadowDays', 14)) - ((_at(params.now()) - (_at(e.get('since')) or _at(params.now()))).total_seconds() / 86400))),
                             'cadence': cad.get('min'), 'due': cad.get('due'), 'trigger': f"queued: {','.join(_s(x) for x in _list(q.get('why')))}" if q else re.sub(r' \S+$', '', _s(cad.get('lastTrig'))),
                             'byLoad': bl, 'loadP90': ', '.join(f"{x} {_s((bl[x] or {}).get('p90'))}" for x in sorted(bl)), 'state': state})
        if json_:
            return _compact(rows)
        when = ['What learns when (a pass every 15 min; a key is evaluated when due):', '| Trigger | Effect |', '|---|---|', '| fail: timeout, OOM, short | one step to the safe side now; evaluated within 15 min |',
                '| new context or rule, drift, load bucket change, wake, reboot, deploy | evaluated within 15 min; its cadence back to 15 min |',
                '| an hour of new data, 5 new observations, its cadence due | evaluated (cadence 15 min, x2 per 3 stable passes, max 1 d) |', '| how config | never learned: its default or a kit.local.json pin |', ''] if not key else []
        out = []
        for r in rows:
            if not r['n'] and r.get('learned') is None:
                ctx = f" [{r['ctx']}]" if r['ctx'] and r['ctx'] != '_' else ''
                how = f": {_s(r['how'])}, window {_s(r['win'])} d, clamp {_s(r['range'])}" if not re.match('^config', _s(r['how'])) else ''
                out.append(f"{r['key']}{ctx}: {_s(r['effective'])} ({_s(r['source'])}; {r['state']}{how})")
            else:
                s = f"{r['key']} [{r['ctx']}]: {_s(r['effective'])} ({_s(r['source'])}); {r['state']}; default {_s(r['default'])}, learned {_s(r['learned']) if r.get('learned') is not None else '-'}"
                s += f", shadow {r['shadowLeft']} d left" if r.get('shadowLeft') else ''
                s += f"; n {r['n']} conf {_s(r['conf'])} p50 {_s(r['p50'])} p90 {_s(r['p90'])} max {_s(r['max'])}" if r['n'] else ''
                s += ' (clamped)' if r.get('clamp') else ''
                s += f"; frozen to {_at(r['frozen']).astimezone().strftime('%m-%d')}" if r.get('frozen') and _at(r['frozen']) else ''
                s += f"; last change {hm(r['changed'])} {_s(r['dir'])}: {_s(r['why'])}" if r.get('changed') else ''
                s += f"; {_s(r['note'])}" if r.get('note') else ''
                obs = f" + {r['obsNeeded']} obs" if r['obsNeeded'] else ''
                s += f"; next risky step from {hm(r['nextRisky'])}{obs}" if r.get('nextRisky') is not None else ''
                p90 = f"; p90 by load: {r['loadP90']}" if r['loadP90'] else ''
                s += f"; cadence {_s(r['cadence'])} min, due {hm(r['due'])}, trigger {_s(r['trigger'])}{p90}"
                out.append(s)
        return when + out
    if key not in reg:
        return f"ERROR unknown param '{key}' (kitlib/bossy/params.registry.json: {', '.join(reg)})"
    if action == 'pin' and not re.match(r'^-?[\d.]+$', _s(value)):
        return 'ERROR param pin <key> <number> [-Context <ctx>]'
    file = paths.kit_path('param-state', create=True)
    ck, cx = f'{key}|{context}', context or '_'
    with locks.locked(file):
        s = params.read_params(strict=True)
        for n in ('byKey', 'pins', 'approved'):
            if not s.get(n):
                s[n] = {}
        kk = s['byKey'].get(key) or {}
        es = [e for e in ([kk.get(cx)] if context else list(kk.values())) if e]   # no -Context: every context of the key
        stamp_now = _stamp(_at(params.now()))
        if action == 'pin':
            s['pins'][ck] = {'value': float(value), 'at': stamp_now}
        elif action == 'unpin':
            s['pins'].pop(ck, None)
        elif action == 'approve':
            s['approved'][ck] = stamp_now
            for e in es:
                e['ask'] = None
        elif action == 'freeze':
            for e in es:
                e['frozen'] = _stamp(_at(params.now()) + datetime.timedelta(days=3652))   # param-ok: sentinel, ~10 y = frozen
        elif action == 'reset' and s['byKey'].get(key):
            if context:
                s['byKey'][key].pop(cx, None)
            else:
                s['byKey'].pop(key, None)
        for e in es:   # an owner's verb: evaluated at the next pass
            e['evalAt'] = None
            if isinstance(e.get('cad'), dict):
                e['cad']['due'] = None
        why = f"{action} by {log.who().get('agent') or ''}"
        to = float(value) if action == 'pin' else None
        s['history'] = (_list(s.get('history')) + [{'at': stamp_now, 'key': key, 'ctx': cx, 'from': None, 'to': to, 'why': why}])[-200:]
        jsonio.write_atomic(file, _compact(s))
        params.write_change(key, cx, None, to, why, who=log.who().get('agent') or 'cli')
    return f"param {key}{f' [{context}]' if context else ''}: {action}{f' {value}' if action == 'pin' else ''} done"


# ---- ci tasks: test-only tasks a CI job raised, closed by bossy.py track run once that job passes again
def ci_word(w):
    """__CiWord: a vendor's job / run status -> success | skipped | canceled | failed | manual | scheduled | pending | running."""
    return host.ci_state(w)


def ci_task(task):
    """Return details of a CI-raised test-only task matching tracker.ciTaskPattern, or None."""
    from _kit import host, tracker
    rx = _s(config.setting('tracker.ciTaskPattern', ''))   # none = off
    if not rx:
        return None
    try:
        tt = tracker.get_task(task)
    except Exception:
        tt = None
    if not re.search(rx, _s((tt or {}).get('name'))):
        return None
    d = re.sub(r'\\(?=[_*])', '', _s(tt.get('description')))
    ju = host.invoke('ci.parseUrl', {'text': d}) or {}   # the CI adapter reads its own job / run URLs
    bm = re.search(r'(?im)^\W*Branch\W*:\W*(?P<b>[\w./-]+)', d)
    jn = ''
    if not _s(ju.get('job')):   # a pipeline link + a job name ("job `unit-test`"), no job URL
        js = re.findall(r'(?i)\bjob\s+[`\'"](?P<j>[\w.:-]{3,})[`\'"]', d)
        jn = js[-1] if js else ''
    return {'url': _s(ju.get('url')), 'job': _s(ju.get('job')), 'jobName': jn, 'run': _s(ju.get('run')), 'branch': bm.group('b') if bm else ''}


def ci_task_job(ci, mrs):
    """Return True if a newer run of the same CI job includes every merged MR commit of the repo."""
    if not ((ci.get('job') or ci.get('jobName')) and ci.get('run') and ci.get('branch')):
        return {'state': 'bad', 'why': 'its description names no Job (URL or name), Pipeline or Branch'}
    refs = []
    for m in mrs:
        pr = host.parse_mr_ref(_s(m))   # repo!n, repo#n or an MR / PR URL
        if pr and '/' in pr['repo']:   # a host API call needs 'group/repo'
            refs.append({'repo': pr['repo'], 'n': pr['n']})
    repo = next((r['repo'] for r in refs if f"/{r['repo']}/" in ci.get('url', '')), None) or (refs[0]['repo'] if refs else None)
    if not repo:
        return {'state': 'bad', 'why': 'no MR ref to find its repo'}
    name = _s(ci.get('jobName')) or next((_s(j.get('name')) for j in _list(host.invoke('ci.jobs', {'repo': repo, 'id': ci['run']})) if _s(j.get('id')) == ci['job']), '')
    if not name:
        return {'state': 'bad', 'why': f"job {ci['job']} not found in run {ci['run']} of {repo}"}
    mine = [r for r in refs if r['repo'] == repo]
    shas = []
    for x in mine:
        m = host.invoke('mr.get', {'repo': repo, 'n': x['n']}) or {}
        shas.append(next((v for v in (m.get('merge_commit_sha'), m.get('squash_commit_sha'), m.get('sha')) if v), None))
    if any(not s for s in shas) or len(shas) != len(mine):
        return {'state': 'bad', 'why': f'an MR of {repo} unreadable (no merge commit)'}
    runs = _list(host.invoke('ci.runs', {'repo': repo, 'ref': ci['branch']}))
    t0 = next((r for r in runs if _s(r.get('id')) == _s(ci['run'])), {})
    num = re.match(r'^\d+$', _s(ci['run'])) and not any(not re.match(r'^\d+$', _s(r.get('id'))) for r in runs)   # else uuids, <branch>#<n>: by created_at
    if num:
        cand = sorted([r for r in runs if int(r['id']) > int(ci['run'])], key=lambda r: int(r['id']), reverse=True)
    else:
        cand = sorted([r for r in runs if _s(r.get('id')) != _s(ci['run']) and (not t0.get('created_at') or (_at(r.get('created_at')) or MIN) > _at(t0['created_at']))],
                      key=lambda r: _s(r.get('created_at')), reverse=True)
    for run in cand:
        if any(_s((host.invoke('repo.base', {'repo': repo, 'a': s, 'b': run.get('sha')}) or {}).get('id')) != s for s in shas):   # the fix not in this commit yet
            continue
        jb = next((j for j in _list(host.invoke('ci.jobs', {'repo': repo, 'id': run.get('id')})) if j.get('name') == name), None)
        if not jb or ci_word(_s(jb.get('status'))) in ('skipped', 'manual'):   # not run there: an older run decides
            continue
        url = _s(jb.get('web_url')) or _s(jb.get('url')) or _s(ci.get('url'))
        w = ci_word(_s(jb.get('status')))
        if w == 'success':
            return {'state': 'pass', 'name': name, 'url': url}
        if w in ('failed', 'canceled'):
            return {'state': 'fail', 'why': f"CI job {name} {jb.get('status')} again on {ci['branch']} with the fix in: {url}"}
        return {'state': 'wait', 'why': f"CI job {name} {jb.get('status')} on {ci['branch']}: {url}"}
    return {'state': 'wait', 'why': f"no run of CI job {name} on {ci['branch']} with {', '.join(mrs)} in yet"}


def close_ci_task(task, ci, mrs):
    """its job passed: closed + ONE QA comment (qa-result, edited in place) linking the passing job."""
    from _kit import host, tracker
    cj = ci_task_job(ci, mrs)
    if cj['state'] != 'pass':
        return {'state': cj['state'], 'why': f"CI task not closed: {cj['why']}"}
    try:
        if _s(tracker.set_status(task, 'closed')).startswith('SKIPPED'):
            return {'state': 'wait', 'why': 'CI task not closed: it follows its open subtasks'}
    except Exception as ex:
        return {'state': 'error', 'why': f"could not set status 'closed' (retried next run): {ex}"}
    try:   # formats/status-comment.json
        tracker.set_comment(task, 'qa-result', markdown.format_doc('status-comment', {'event': 'ci-pass', 'job': _s(cj['name']), 'branch': _s(ci['branch']),
                                                                                      'mrs': [_s(host.format_mr_link(m)) for m in mrs], 'url': _s(cj['url'])}))
    except Exception as ex:
        _warn(f'QA comment of {task} not written: {ex}')
    return {'state': 'closed', 'why': f"all {len(mrs)} MRs merged, CI job {cj['name']} passed on {ci['branch']} -> closed"}


# ---- planned: launched areas (track.planHours) no wave lists done
_PLAN = {'recs': None, 'done': {}, 'stale': {}}


def _norm_ref(r):
    from bossy.lib import track
    return track.norm_ref(r)


def planned_areas(task_id, since=None, merged=False):
    """Return planned area ids launched for a task not yet listed done; when merged=True, treat permanently left agents as delivered and record stale areas."""
    task_id = util.norm_task(task_id)
    _PLAN['stale'] = {}

    def area_gone(pr, i):
        if not merged:
            return False
        rows = [b for b in _json_files('board') if b.get('run') == pr.get('run') and b.get('agent') in (i, f'devy-{i}')]   # devy joins as devy-<area>
        live = [b for b in rows if b.get('status') not in ('left', 'crashed') and util.holder_alive(b) is not False]
        if not live and any(b.get('status') == 'left' and not (b.get('handoffBrief') or b.get('crashed') or b.get('paused') or b.get('takenOverBy')) for b in rows):
            return True
        if not live and pr.get('completed'):
            _PLAN['stale'][i] = _s(pr.get('run'))
        return False
    if _PLAN['recs'] is None:
        ph = util.fparam('track.planHours')
        _PLAN['recs'] = [r for r in _json_files('launches', 'self-*.json') if _fresh(r.get('at'), ph * 60)]
        _PLAN['done'] = {}
        starts = sorted(_at(r['at']) for r in _PLAN['recs'] if _at(r['at']))
        wd = paths.kit_path('waves')
        if starts and osp.isdir(wd):   # waves written since the oldest launch
            for wf in glob.glob(osp.join(glob.escape(wd), '*.json')):
                if osp.getmtime(wf) < starts[0].timestamp():
                    continue
                wr = jsonio.read_json(wf) or {}
                for an, av in (wr.get('agents') or {}).items() if isinstance(wr.get('agents'), dict) else []:
                    av = av if isinstance(av, dict) else {}
                    if _list(av.get('done')):
                        for wm in _list(av.get('mrs')):
                            _PLAN['done'][f"{an}|{_norm_ref(_s(wm.get('url') if isinstance(wm, dict) else wm))}"] = 1
                    for dk in [x for x in re.split(r'[,\s]+', ' '.join(_s(x) for x in _list(av.get('done')))) if x]:
                        _PLAN['done'][f'{an}|{util.norm_task(dk)}'] = 1
    out = []
    tr_mrs = None
    for pr in _PLAN['recs']:
        if since and (_at(pr.get('at')) or MIN) <= (_at(since) or MIN):
            continue
        a = pr.get('args') if isinstance(pr.get('args'), dict) else {}
        for pa in [x for x in _list(a.get('agents')) if isinstance(x, dict) and x.get('id') and x.get('items')]:
            pid = _s(pa['id'])
            pat = util.norm_task(_s((pr.get('areaTasks') or {}).get(pid)) if isinstance(pr.get('areaTasks'), dict) else '')   # an area subtask: its area counts as planned
            if pat and pat == task_id:
                if tr_mrs is None:
                    tr_mrs = _list(((jsonio.read_tracking().get('tasks') or {}).get(task_id) or {}).get('mrs'))
                if not any(_PLAN['done'].get(f'{pid}|{_norm_ref(m)}') for m in tr_mrs) and not area_gone(pr, pid):   # delivered: a wave lists it done with one of its MRs
                    out.append(pid)
                continue
            if task_id in [util.norm_task(x) for x in re.split(r'[,\s]+', _s(pa.get('items')))] and not _PLAN['done'].get(f'{pid}|{task_id}') and not area_gone(pr, pid):
                out.append(pid)
    return _uniq(out)


def plan_stale():
    """Return the stale area-to-run map populated by the most recent `planned_areas(merged=True)` call."""
    return dict(_PLAN['stale'])


# ---- qa: checks per day from the QA runs' results.json (7 days): PASS / FAIL / NOT_TESTED / OUT_OF_SCOPE, NOT_TESTED causes
QA_CAUSES = ['env-data', 'phone-only', 'tool-down', 'no-mail-sandbox', 'undeployed']   # testy.js CHECKS_SCHEMA cause; anything else: other


def qa_days(now=None, days=7, stats_from=None):
    """Aggregate QA daily pass/fail/nt/oos counts and failure causes."""
    now = (now or util.now()).astimezone()
    frm = now.replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=days - 1)
    stats_from = _aware(stats_from)
    if stats_from and stats_from > frm:
        frm = stats_from
    by_day = {(now - datetime.timedelta(days=i)).strftime('%Y-%m-%d'): {} for i in range(days - 1, -1, -1)}
    causes = {c: 0 for c in QA_CAUSES + ['other']}
    qd = paths.kit_path('qa-runs')
    # <qa-runs>/<run>/<item>/results.json, dated by its own at (a retest rewrites it), else its last write
    for f in sorted(glob.glob(osp.join(glob.escape(qd), '*', '*', 'results.json')) + glob.glob(osp.join(glob.escape(qd), '*', 'results.json'))) if osp.isdir(qd) else []:
        if osp.getmtime(f) < frm.timestamp():
            continue
        res = jsonio.read_json(f)
        if not isinstance(res, dict):
            continue
        rt = datetime.datetime.fromtimestamp(osp.getmtime(f)).astimezone()
        if res.get('at') and _at(res['at']):
            rt = _at(res['at']).astimezone()
        if rt < frm:
            continue
        dk = rt.strftime('%Y-%m-%d')
        run = re.split(r'[\\/]', osp.relpath(f, qd))[0]   # run-level results.json too
        if dk not in by_day:
            continue
        r = by_day[dk].setdefault(run, {'run': run, 'items': 0, 'pass': 0, 'fail': 0, 'nt': 0, 'oos': 0})
        r['items'] += 1
        for c in _list(res.get('checks')):
            v = _s(c.get('result'))
            if v.startswith('PASS'):
                r['pass'] += 1
            elif v == 'FAIL':
                r['fail'] += 1
            elif v == 'OUT_OF_SCOPE':
                r['oos'] += 1
            elif v == 'NOT_TESTED':
                r['nt'] += 1
                causes[_s(c.get('cause')) if _s(c.get('cause')) in QA_CAUSES else 'other'] += 1
    sm = lambda rs, k: sum(x[k] for x in rs)
    return {'days': [{'day': d, 'pass': sm(list(rs.values()), 'pass'), 'fail': sm(list(rs.values()), 'fail'), 'nt': sm(list(rs.values()), 'nt'), 'oos': sm(list(rs.values()), 'oos'),
                      'runs': list(rs.values())} for d, rs in by_day.items()], 'causes': causes}


# ---- step results: a workflow step's outcome, a failed agent's last words, launch groups and resumed-run merges (moved from usage.py)
def step_empty(r):
    """Return True if a step result contains no fields besides `ok` or only blank values."""
    if not isinstance(r, dict):
        return False
    return not [k for k, v in r.items() if k != 'ok' and v is not None and (not isinstance(v, str) or v.strip())]


# ok=false, no error and no error line is no failed step (owner 2026-12-09): a wait slice (decide PENDING, a new ask, envy / pokey
# WAITING), or, on its own step type, a probe's 'no' (decide check NO-WORD; release: every line 'no lease held') or a success (RECORDED)
STEP_FAIL_LINE = r'(?m)\b(FAILED|ERROR|REFUSED|MISMATCH|MISSING|Traceback)\b|^\s*error\b'
STEP_NOT_FAILED = (('wait', None, r'(?m)^\s*(PENDING \S+|DECISION \S+ pending\b|WAITING\b)'),
                   ('wait', ('none-word',), r'(?m)^\s*NO-WORD id \S+ .*: no answered record'),   # the cited decision is still open
                   ('wait', ('spike',), r'(?i)\A(?:[^\n]*(?:(?<!not )\banswered\b|\b(?:owner|decide|decision)\b[^\n]*\bdec-[\w-]+)[^\n]*(?:\n|\Z))+\s*\Z'),   # buildy spike: every open one waits on a decide id
                   ('pass', ('none-word',), r'(?m)^\s*NO-WORD (?!id\b)'),   # NO-WORD id <id> answered otherwise: refused, a real failure
                   ('pass', ('release',), r'\A(\s*[\w.-]+: no lease held\b[^\n]*(\n|\Z))+\s*\Z'),
                   ('wait', ('record-args',), r'(?m)^\s*LIVE (?:BEHIND )?\S+'),   # the live clone lags: deferred, relaunch once it is pulled (no runs live), no failure
                   ('pass', ('record-args', 'rule-waiver'), r'(?m)^\s*RECORDED \S+'))


def step_outcome(r, typ=''):
    """Return a workflow step's result from its structured output: wait | pass | fail | empty. typ: the step type (label head)."""
    out, typ = str(r.get('output') or ''), re.sub(r'-(retry|verify)$', '', str(typ))
    if r.get('ok') is False and not r.get('error') and not re.search(STEP_FAIL_LINE, out):
        hit = next((k for k, types, rx in STEP_NOT_FAILED if (not types or typ in types) and re.search(rx, out)), '')
        if hit:
            return hit
    return 'fail' if r.get('error') or r.get('ok') is False else 'empty' if step_empty(r) else 'pass'


def failed_end(f, tail=65536):
    """A failed agent's last words from its transcript tail (the harness's error, e.g. 'Not logged in', or a person's interrupt); ''."""
    try:
        with open(f, 'rb') as fh:
            fh.seek(max(0, os.path.getsize(f) - tail))
            lines = fh.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return ''
    for ln in reversed(lines):
        with contextlib.suppress(ValueError, AttributeError, TypeError):
            d = json.loads(ln)
            if d.get('type') not in ('assistant', 'user'):   # api-request-blob rows hold the system prompt
                continue
            c = (d.get('message') or {}).get('content')
            t = c if isinstance(c, str) else ' '.join(str(x.get('text') or '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')
            if t.strip():
                return re.sub(r'\s+', ' ', t).strip()
    return ''


def launch_keys(launch, run, fnv, wc):
    """Launch-record files of a folder known by its RECORDED line: same run and fnv, written by 30 min after the folder was made (a later
    same-args launch rewrites the file: no longer this folder's)."""
    return [str(x['_file']) for x in launch if x.get('_file') and str(x.get('fnv')).lower() == str(fnv).lower() and str(x.get('run')).lower() == str(run).lower()
            and (parse_at(x.get('at')) or wc) <= wc + datetime.timedelta(minutes=30)]


def run_launches(runs):
    """Workflow folders -> one list per launch (owner 2026-12-18: a run name is reused across launches): by start, a folder joins a group
    of its name only when it shares a launch record (`_lk`) or resumes it (`_rs`: the `.resume.md` brief's stem, a folder id or the run
    name: its group, else the name's last); keys popped."""
    by_name, out = {}, []
    for r in sorted(runs, key=lambda r: str(r['started'])):
        lk, stem = set(r.pop('_lk', None) or []), paths.slug(str(r.pop('_rs', '') or '')).lower()
        gs = by_name.setdefault(str(r['run']), [])
        hit = next((g for g in gs if lk & g[0]), None) or (stem and (next((g for g in gs if stem in {paths.slug(x['id']).lower() for x in g[1]}), None) or (gs or [None])[-1]))
        if hit:
            hit[0] |= lk
            hit[1].append(r)
            continue
        gs.append([lk, [r]])
        out.append(gs[-1][1])
    return out


def retried_ok(rs):
    """A failed try whose retry or later round of the same step passed is no failed step (owner 2026-12-09): result pass (a later
    wait round only: wait), `retried` its error."""
    base = lambda s: re.sub(r'-retry(?=$|[:@~])|~(retry|wait)\d*|@(redo\d*|up)\b', '', str(s.get('label') or ''))
    for i, s in enumerate(rs):
        later = {x.get('result') for x in rs[i + 1:] if base(x) == base(s)}
        if s.get('result') == 'fail' and later & {'pass', 'wait'}:   # a later wait round: still waiting, no pass claimed
            s['result'], s['retried'], s['err'] = 'pass' if 'pass' in later else 'wait', str(s.get('err') or 'fail'), ''
    return rs


def merge_folders(g):
    """One run = one row: a resumed run's workflow folders (oldest first) merge; a retry that passed in a later folder clears the failure."""
    from bossy.lib.usage import _f, _i, _roles_line, _with_split
    if len(g) == 1:
        return g[0]
    nw, ss = g[-1], retried_ok([s for r in g for s in r['steps']])
    sum_of = lambda p: int(sum(_f(r.get(p)) for r in g))
    mx = lambda p: sorted(str(r.get(p) or '') for r in g)[-1]
    cs0 = [r['cost'] for r in g if r.get('cost') is not None]
    return _with_split({'run': nw['run'], 'id': nw['id'], 'ids': [r['id'] for r in g], 'resumed': len(g) - 1, 'label': nw['label'], 'topic': nw['topic'], 'mandate': nw['mandate'],
                        'qaName': nw['qaName'], 'tasks': list(dict.fromkeys(t for r in g for t in r['tasks'] if t)), 'mrAll': list(dict.fromkeys(m for r in g for m in r['mrAll'] if m)),
                        'kind': nw['kind'], 'started': g[0]['started'], 'status': nw['status'], 'state': nw['state'], 'lastAt': mx('lastAt'),
                        'cap': max(_i(r.get('cap')) for r in g), 'spent': max(_i(r.get('spent')) for r in g), 'tok': sum_of('tok'), 'cost': round(sum(cs0), 2) if cs0 else None,
                        'wall': sum_of('wall'), 'roles': _roles_line(ss), 'done': sum_of('done'), 'total': sum_of('total'),
                        'merged': len({m for s in ss for m in s.get('mrs') or [] if m}), 'items': max(_i(r.get('items')) for r in g), 'loop': sum_of('loop'), 'at': mx('at'), 'steps': ss}, ss)


# ---- moved: standing rules now in decide_rules.py, the learny step and the issue ledger in learny.py, loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.decide_rules': (
        'LOCAL_WAIVER_RX', 'RULE_NEVER_GATES', '_NEVER_RX', '_decide_ask', '_new_name', '_q', 'ask_gap', 'choice_words',
        'decision_patterns', 'env_blame_gap', 'find_standing_rule', 'format_rules_ask', 'local_waiver_rules',
        'person_id', 'read_standing_rules', 'rule_never_rx', 'rule_never_word', 'rule_sensitive', 'same_choice',
        'save_standing_rules', 'set_standing_rule_answer', 'standing_rule_answer', 'standing_rules',
        'standing_rules_data', 'to_word_set', 'topic_words'
    ),
    'bossy.lib.learny': (
        'JUDGE_AREAS', 'JUDGE_SECTION', 'LEDGER_ID', 'LEDGER_VERDICT', 'SETTINGS_AUDIT_T', '_capture', '_drop_empty',
        '_fault_admin', '_mr_repo', '_owned_class', '_step_sig', '_upkeep_file', 'digest_file', 'digest_part',
        'judge_area', 'judge_split', 'last_digest_sections', 'learny_route', 'ledger_fix', 'ledger_id', 'ledger_judge',
        'ledger_merge', 'ledger_read', 'ledger_write', 'live_clone_lag', 'orphan_qa_items', 'rank_weight',
        'regressions', 'route_queue', 'run_learny', 'stale_line', 'step_deviations', 'step_failure_groups',
        'unfixed_signals', 'upkeep', 'upkeep_due'
    ),
}


def __getattr__(name):
    """old `outcomes.<name>` callers of the moved names keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
