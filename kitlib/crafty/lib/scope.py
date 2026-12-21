"""crafty scope: evaluate brief area globs (agents[].paths) against changed diffs;
-Mrs: each MR's files and OUT-OF-AREA; none: one WATCH line for MRs merged outside their logged area.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); the verb returns 0.

Sections: L18-33 glob_rx · L36-41 scope_outside · L44-48 _mr_call · L51-57 _files_of · L60-133 scope"""
import datetime as dt, glob, json, re, time
import os.path as osp

from _kit import cli, clock, host as khost, params, status
from _kit.config import conf, split_list
from _kit.jsonio import read_json, write_atomic
from _kit.log import read_log, write_log
from _kit.paths import kit_path, kit_stamp

TEST_PATH_RX = re.compile(r'(?i)(^|/)(tests?|__tests__|specs?|cypress|e2e|fixtures?)/|[._-](test|spec|cy)\.\w+$|Tests?\.\w+$|(^|/)test_[^/]+\.py$')


def glob_rx(g):
    """** any folders, * ? in one name, {a,b} (spaces after a comma ignored), a trailing / all below -> an anchored regex."""
    g = re.sub(r'^\./', '', g.strip().replace('\\', '/'))
    if g.endswith('/'):
        g += '**'

    def part(s):
        out = []
        for t in re.split(r'(\*\*/?|\*|\?)', s):
            out.append({'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*', '?': '[^/]'}.get(t, re.escape(t)))
        return ''.join(out)
    bits = []
    for b in re.split(r'(\{[^{}]*\})', g):
        m = re.fullmatch(r'\{(.*)\}', b)
        bits.append('(?:' + '|'.join(part(x.strip()) for x in m.group(1).split(',')) + ')' if m else part(b))
    return '^' + ''.join(bits) + r'\Z'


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
    crew = ['coordinator'] + [osp.splitext(osp.basename(f))[0] for f in glob.glob(osp.join(conf().kit, 'agents', '*.md'))]
    words = [d for d in status.read_json_files(kit_path('decisions')) if d.get('gate') == 'scope' and d.get('status') == 'answered'
             and re.split(r'[-_ :]', str(d.get('by') or ''))[0] not in crew]

    def lifted(c):   # a person's scope word
        return any((d.get('item') and d['item'] in (str(c.get('branch') or ''), str(c.get('mr') or ''))) or str(c.get('mr') or '') in (d.get('mrs') or []) for d in words)
    if mrs:   # each MR's source / test files and area (the deploy plan shows them)
        rows = []
        for m in split_list(mrs):
            u = re.search(r'([^/]+)/(?:-/)?(?:merge_requests|pulls?|pull-requests|pullrequest)/(\d+)', m)
            k = f'{u.group(1)}!{u.group(2)}' if u else re.sub(r'^.*/', '', m)
            f, a = _files_of(k), areas.get(k)
            rows.append({'mr': k, 'files': len(f), 'source': [x for x in f if not TEST_PATH_RX.search(x)], 'test': len([x for x in f if TEST_PATH_RX.search(x)]),
                         'globs': list(a.get('globs') or []) if a else [],
                         'outside': scope_outside(f, a.get('globs') or []) if a and not lifted({'mr': k, 'branch': a.get('branch')}) else []})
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
    if n_probe:   # Add-KitParamElapsed: the host probes' time
        params.add_obs('scope.probeBudgetSec', time.time() - t0)
    probed = {k: v for k, v in probed.items() if (now - (clock.parse(v, naive=True) or now)).days < 1}
    write_atomic(pf, json.dumps(probed, separators=(',', ':')))
    if hits:
        print(f"WATCH OUT-OF-AREA merged: {'; '.join(hits)} | Tell the owner before any deploy of it: a revert MR, or their yes: decide record -Gate scope -Item <branch> (then supervise -Ack '<flag start, 20+ characters>' -Reason '<their yes>').")
    else:
        print('scope: no merged MR outside its area')
    return 0
