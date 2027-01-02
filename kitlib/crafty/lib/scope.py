"""crafty scope: evaluate brief area globs (agents[].paths) against changed diffs;
-Mrs: each MR's files and OUT-OF-AREA; none: one WATCH line for MRs merged outside their logged area.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); the verb returns 0.

Sections: L19-24 scope_outside · L27-31 _mr_call · L34-40 _files_of · L43-137 scope"""
import datetime as dt, json, re, time
import os.path as osp

from _kit import cli, clock, decisions, host as khost, params, status
from _kit.config import split_list
from _kit import jsonio
from _kit.jsonio import read_json, write_atomic
from _kit.log import read_log, write_log
from _kit.paths import glob_rx, kit_path, kit_stamp

TEST_PATH_RX = re.compile(r'(?i)(^|/)(tests?|__tests__|specs?|cypress|e2e|fixtures?)/|[._-](test|spec|cy)\.\w+$|Tests?\.\w+$|(^|/)test_[^/]+\.py$')


def scope_outside(files, globs):
    """Files outside every glob; no globs: no area, nothing outside."""
    rx = [re.compile(glob_rx(g)) for g in globs or [] if str(g).strip()]
    if not rx:
        return []
    return [f for f in files if f and not any(r.search(f) for r in rx)]


def _mr_call(verb, rn, iid):
    try:
        return khost.invoke(verb, {'repo': khost.host_project(rn, raw=True), 'n': iid})
    except Exception:
        return None


def _files_of(m):
    rn, _, iid = m.partition('!')
    ch = _mr_call('mr.changes', rn, iid) or {}
    out = []
    for c in (ch.get('changes') if isinstance(ch, dict) else None) or []:
        out += [c.get('new_path'), c.get('old_path')]
    return list(dict.fromkeys(x for x in out if x))


@cli.aliases(mrs=['Mr'])
def scope(*, mrs='', days: int = 7, json_: bool = False):
    now = clock.now(naive=True)
    logs = read_log(['scope-log'], now - dt.timedelta(days=float(params.param('scope.logDays') or 30)))
    areas, seen = {}, {}
    for x in logs:
        if x.get('event') == 'area' and x.get('mr'):
            areas[str(x['mr'])] = x
        elif x.get('event') == 'checked':
            seen[str(x.get('mr'))] = x
    from bossy.lib.kit_admin import crew_rx   # the one crew list
    from bossy.lib.decide import SCOPE_ASK_GATES, _later_scope_no, _negative, _rec_keys, asked_files, askuser_word, item_keys, scope_asked
    answered = [d for d in status.read_json_files(kit_path('decisions')) if d.get('status') == 'answered']
    words = [d for d in answered if d.get('gate') == 'scope' and not re.match(crew_rx(), str(d.get('by') or ''))]

    def covered(c):   # a person's scope word, or the owner's question-box yes naming those files; a later no of either kind beats both
        br, out, at = str(c.get('branch') or ''), c.get('outside') or [], lambda d: str(d.get('answeredAt') or '')
        tasks = jsonio.read_tracking()['tasks']
        keys = item_keys([br, c.get('mr')], tasks)   # its branch, MR and task, as decide check counts them
        hit = [d for d in words if keys & _rec_keys(d)
               and ((not (n := asked_files(d)[1]) or n & set(c.get('outside') or [])) if _negative(d) else ('files' not in d or bool(d['files']) and set(c.get('outside') or []) <= set(d['files'])))]   # a No about other files is none
        asked = [d for d in answered if scope_asked(d, br, out, tasks) and (_negative({**d, 'gate': 'scope'}) or not decisions.unlogged(d))]
        yes = max((d for d in (*(d for d in hit if not _negative(d) and not decisions.unlogged(d)), askuser_word(asked, br, out)) if d), key=at, default=None)   # the newest yes of either kind: a later no is judged below
        if yes is None or decisions.unlogged(yes):   # a file no verb wrote, as decide check says
            return False
        if any(at(d) > at(yes) and decisions.unlogged(d) and _negative({**d, 'gate': 'scope', 'answer': decisions.logged_answer(d)}) for d in [*hit, *(d for d in answered if scope_asked(d, br, out, tasks))]):   # its log says No: the file was changed by hand
            return False
        late = [d for d in answered if at(d) > at(yes) and _negative({**d, 'gate': 'scope'})]
        word = {'item': br, 'mrs': [c.get('mr')], 'answeredAt': at(yes)}
        return not _later_scope_no(late, word, out, tasks) and not any(
            str(d.get('gate') or '') in SCOPE_ASK_GATES and scope_asked(d, br, out, tasks) for d in late)

    def lifted(c):   # one word for all its files, or each file by its own (decide check)
        fs = c.get('outside') or []
        return covered(c) or len(fs) > 1 and all(covered({**c, 'outside': [f]}) for f in fs)
    if mrs:   # each MR's source / test files and area (the deploy plan shows them)
        rows, keys = [], [f'{u.group(1)}!{u.group(2)}' if (u := re.search(rf'([^/]+)/{khost.MR_SEG_RX}/(\d+)', m)) else re.sub(r'^.*/', '', m) for m in split_list(mrs)]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:   # one by one: 43 MRs took 29 of the deploy plan's 30 s
            files = list(ex.map(_files_of, keys))
        for k, f in zip(keys, files):
            a = areas.get(k)
            out = scope_outside(f, a.get('globs') or []) if a else []
            rows.append({'mr': k, 'files': len(f), 'source': [x for x in f if not TEST_PATH_RX.search(x)], 'test': len([x for x in f if TEST_PATH_RX.search(x)]),
                         'globs': list(a.get('globs') or []) if a else [],
                         'outside': out if out and not lifted({'mr': k, 'branch': a.get('branch'), 'outside': out}) else []})
        if json_:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return 0
        for r in rows:
            head = f"{r['files']} file(s), {len(r['source'])} source, {r['test']} test" if r['files'] else 'files unknown (no change list)'
            out = f" · OUT-OF-AREA: {len(r['outside'])} outside {', '.join(r['globs'])}: {', '.join(r['outside'])}" if r['outside'] else ''
            print(f"{r['mr']}: {head}{out}")
        return 0
    # post-hoc: MRs merged within -Days with a logged area, each checked once; an open MR re-asked after probeCacheMinutes, host calls cut at probeBudgetSec
    pf = osp.join(kit_path('cache', create=True), 'scope-probes.json')
    probed = read_json(pf, {})
    probed = probed if isinstance(probed, dict) else {}
    stop_at, t0, n_probe = time.time() + float(params.param('scope.probeBudgetSec') or 20), time.time(), 0
    cache_min = float(params.param('scope.probeCacheMinutes') or 30)
    since = now - dt.timedelta(days=days)
    todo = [a for a in areas.values() if (clock.parse(a.get('at'), naive=True) or dt.datetime.min) >= since]
    todo.sort(key=lambda a: clock.parse(probed.get(str(a.get('mr'))), naive=True) or dt.datetime.min)   # least recently asked first
    hits = []
    for a in todo:
        mk = str(a.get('mr'))
        c = seen.get(mk)
        if not c:
            pt = clock.parse(probed.get(mk), naive=True)
            if time.time() > stop_at or (pt and (now - pt).total_seconds() / 60 < cache_min):
                continue
            rn, _, iid = mk.partition('!')
            n_probe += 1
            m = _mr_call('mr.get', rn, iid) or {}
            st = m.get('state') if isinstance(m, dict) else None
            if st and st != 'merged':   # open or closed; unknown: next round
                probed[mk] = kit_stamp('stored', now.astimezone())
            f = _files_of(mk) if st == 'merged' else []
            if not f:
                continue
            c = {'mr': mk, 'branch': str(a.get('branch') or ''), 'globs': list(a.get('globs') or []), 'outside': scope_outside(f, a.get('globs') or []), 'mergedAt': str(m.get('merged_at') or '')}
            write_log('scope-log', 'checked', c)
        ma = clock.parse(c.get('mergedAt'), naive=True) if c.get('mergedAt') else None
        if not c.get('outside') or (ma and (now - ma).days > days) or lifted(c):
            continue
        hits.append(f"{c['mr']} ({len(c['outside'])} file(s) outside {', '.join(c.get('globs') or [])}: {', '.join(c['outside'][:4])})")
    if n_probe:   # the host probes' time
        params.add_obs('scope.probeBudgetSec', time.time() - t0)
    probed = {k: v for k, v in probed.items() if (now - (clock.parse(v, naive=True) or now)).days < 1}
    write_atomic(pf, json.dumps(probed, separators=(',', ':')))
    if hits:
        print(f"WATCH OUT-OF-AREA merged: {'; '.join(hits)} | Tell the owner before any deploy of it: a revert MR, or their yes: decide record -Gate scope -Item <branch> (then supervise -Ack '<flag start, 20+ characters>' -Reason '<their yes>').")
    else:
        print('scope: no merged MR outside its area')
    return 0
