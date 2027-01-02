"""A parent task's delivery status, triage and subtask Items checklists, all script-built (port of bossy/lib/task_rollup.py).
  bossy.py track rollup -Task <parent> [-From <brief dir | item table .md>[;<another>]]   -From stores the run's triage (item table +
    agents) in the parent's task state; then rebuilds and writes what changed; a task without subtasks: its Items only
  track run calls track_rollup_hook: every parent with a not-done tracked subtask or a stored triage; run -Task: only that task and its parent
  bossy.py track rollup -Status (-Task <parent> | -All) [-Apply]   parent status = its least advanced open subtask (dry run unless -Apply)
  bossy.py track forget-item -Task <id> -Item <code>[,<code>]   items deleted on the tracker stay deleted (task state itemsDropped)
  bossy.py track links [-Task <id> | -Since 7d] [-Apply]   a task's tracked MRs as one line of its description's links block (dry run unless -Apply)
  bossy.py track markers [-Task <id>] [-Apply]   old kit markers shown as text -> the tracker's hidden form
Reads: task state, the git host (mr.get / mr.url; merged MRs cached for good), the deploy log, the tracker. Writes only on a diff:
the parent description between <!-- kit:delivery --> / <!-- kit:triage --> markers, the parent's and each subtask's "Items"
checklist (crafty task_items), one comment per milestone. No read while nothing local changed and track.rollupMinutes has not passed.
Usage: imported by bossy.py track (area bossy calls task_rollup / status_sweep / forget_items / track_drop / task_mr_links /
task_markers) and the track_rollup hook. Exit codes: 0 ok · 1 -From not found or no item table in it · 2 usage (cli.stop).
Sections: L28-57 helpers · L60-116 triage · L119-239 render · L242-513 rollup · L516-639 items · L642-733 mrlinks ·
  L736-775 markers · L778-971 close
"""
import datetime, json, os, re
import os.path as osp

from _kit import adapters, cli, config, host, jsonio, markdown, paths, tracker
from _kit.fmt import first_line, text_of as _ps
from bossy.lib import util
from bossy.lib.track import proj_path

ITEMS_SIG_V = 'prune1'   # crafty task-items $KitItemsSigV: in every Items signature


# ---- helpers: other areas' functions, refs, hashes
def track_refs(mrs):
    """Extract canonical MR ref strings tracked on a task."""
    from bossy.lib import track
    return list(dict.fromkeys(track.norm_ref(m) for m in (mrs or []) if m))


def rollup_hash(text):
    return paths.hash_text(text, 'SHA1')


when = util.parse_at   # an aware datetime, else None


def _mr_get(ref):
    m = re.fullmatch(r'(?P<r>[^!]+)!(?P<i>\d+)', str(ref))
    pp = proj_path(m['r']) if m else None
    if not pp:
        return None, None, None
    try:
        return host.invoke('mr.get', {'repo': pp, 'n': m['i']}), pp, m['i']
    except Exception:
        return None, pp, m['i']


def _mr_url(pp, iid):
    try:
        return str(host.invoke('mr.url', {'repo': pp, 'n': iid}) or '')
    except Exception:
        return ''


# ---- triage: the brief's item table (columns ID, Area or Owner area; Sev, Decision, Decision id, Ports, Title or the last column) + agents
def read_triage(frm):
    """Read and merge triage entries across `;`-delimited source specs -> `{source, rows, agents}`."""
    parts = [p.strip() for p in str(frm).split(';') if p.strip()]
    if len(parts) == 1:
        frm = parts[0]
    if len(parts) > 1:
        al = [read_triage(p) for p in parts]
        return {'source': ' + '.join(a['source'] for a in al if a['source']), 'rows': [r for a in al for r in a['rows']], 'agents': [g for a in al for g in a['agents']]}
    d = frm if osp.isdir(frm) else osp.dirname(frm)
    mds = [frm] if osp.isfile(frm) else sorted(osp.join(d, f) for f in os.listdir(d) if f.endswith('.md') and osp.isfile(osp.join(d, f))) if osp.isdir(d) else []

    def col(h, rx):
        return next((x for x in h if re.search(rx, x)), None)
    rows, source = [], ''
    for f in mds:
        for tb in markdown.parse_tables(jsonio.read_text(f)):
            h = tb['head']
            cid, car = col(h, r'^id$'), col(h, r'^((owner\s+)?area|agent)$')
            if not cid or not car:
                continue
            csev, cdec, cdid, cpo = col(h, r'^sev'), col(h, r'^decision$'), col(h, r'^decision.?id$'), col(h, r'^ports\b')
            cti = col(h, r'^(title|summary|name)$') or col(h, r'reason|fix|why') or h[-1]
            rows = [{'id': r[cid], 'sev': r[csev] if csev else '', 'decision': r[cdec] if cdec and r[cdec] else 'fix', 'area': r[car], 'decisionId': r[cdid] if cdid else '',
                     'title': r[cti] + (f' (ports {r[cpo]})' if cpo and r[cpo] else '')} for r in tb['rows'] if r[cid]]
            source = osp.basename(f)
            break
        if rows:
            break
    by_id = {}   # agents of every .json (launch args, a rollup map {id, task}): one per id, the one naming a task wins
    for f in sorted(os.listdir(d)) if osp.isdir(d) else []:
        if not f.endswith('.json'):
            continue
        o = jsonio.read_json(osp.join(d, f))
        for a in (o.get('agents') or []) if isinstance(o, dict) else []:
            if isinstance(a, dict) and a.get('id') and (str(a['id']) not in by_id or (a.get('task') and not by_id[str(a['id'])].get('task'))):
                by_id[str(a['id'])] = a
    names = {}
    for rp in config.value('repos', []) or []:
        for nm in [rp.get('name')] + list(rp.get('aliases') or []):
            if nm:
                names[str(nm)] = str(rp.get('name'))
    agents = []
    for i, a in enumerate(by_id.values()):
        txt = f"{a.get('area') or ''} {a.get('note') or ''}"
        m = re.search(r'(?i)\btask\s+(?P<t>(?=[\w-]*\d)[\w-]+)', txt)
        tid = str(a['task']) if a.get('task') else m['t'] if m else ''
        repo = str(a['repo']) if a.get('repo') else next((names[k] for k in sorted(names, key=len, reverse=True) if re.search(rf'(?<![\w-]){re.escape(k)}(?![\w-])', txt, re.I)), '')
        agents.append({'area': str(a['id']), 'task': tid, 'repo': repo or '', 'order': i})
    return {'source': source, 'rows': rows, 'agents': agents}


def to_triage(t):
    """ConvertTo-KitTriage: state JSON back to the triage shape."""
    if not t:
        return None
    return {'source': str(t.get('source') or ''), 'rows': [r for r in (t.get('rows') or []) if r], 'agents': [a for a in (t.get('agents') or []) if a]}


# ---- render: the data of formats/delivery.json and triage.json (kitbag.py doc), the marker splice
SEV_ORDER = ['critical', 'high', 'medium', 'low']


def sev_rank(sev):
    s = str(sev or '').strip().lower()
    return SEV_ORDER.index(s) if s in SEV_ORDER else 9


def item_kind(decision):
    d = str(decision or '')
    return 'duplicate' if re.match(r'(?i)^dup', d) else 'defer' if re.search(r'(?i)defer', d) else 'already fixed' if re.search(r'(?i)already', d) else 'fix'


def mr_named_ids(ids, mv):
    """Extract task item IDs referenced in an MR title, description, or branch name."""
    mv = mv or {}
    txt = f"{mv.get('title') or ''} {mv.get('description') or ''} {mv.get('source_branch') or ''}"
    seg = [s for s in re.split(r'[/_-]', str(mv.get('source_branch') or '')) if s]
    return [i for i in dict.fromkeys(x for x in ids if x) if re.search(rf'(?<![\w-]){re.escape(i)}(?![\w-])', txt, re.I) or i in seg]


def item_desc(desc, rows):
    """Resolve triage IDs in an Items entry to human titles (or keep raw text)."""
    hit = [r for r in rows or [] if r.get('id') and re.search(rf"(?<![\w-]){re.escape(r['id'])}(?![\w-])", desc, re.I)]
    return '; '.join(r['title'] for r in hit) if hit else desc


_PORTS = re.compile(r'\(ports\b(?:[^()]|\([^()]*(?:\)|$))*(?:\)|$)', re.I)


def sub_items(tri, area, done_ids, all_done, mrs, desc_map=None, all_=False, foreign=()):
    """Extract severity-sorted Items checklist rows for one subtask (marking merged fix items ticked)."""
    desc_map = desc_map or {}
    said = ' '.join(list(desc_map) + [_PORTS.sub('', str(v)) for v in desc_map.values()])
    pick = [r for r in tri['rows'] if all_ or (area and r.get('area') == area) or (said and r.get('area') not in foreign and re.search(rf"(?<![\w.-]){re.escape(r['id'])}(?![\w-]|\.\w)", said, re.I))]
    out = []
    for r in sorted(pick, key=lambda r: sev_rank(r.get('sev'))):
        k, t, rid = item_kind(r.get('decision')), tracker.one_line(r.get('title')), r['id']
        d = (f"{r['sev']} · " if r.get('sev') else '') + (t if k == 'fix' else f'deferred: {t}' if k == 'defer' else f"{tracker.one_line(r.get('decision'))}: {t}")
        own = [m for m in mrs if rid in (m.get('ids') or [])]
        if not own:
            ar = [a for a in desc_map if re.search(rf'(?<![\w-]){re.escape(rid)}(?![\w-])', str(desc_map[a]), re.I)]
            own = [m for m in mrs if any(a in (m.get('ids') or []) for a in ar)]
        if not own and all_done and k == 'fix':
            own = list(mrs)
        out.append({'id': rid, 'sev': str(r.get('sev') or ''), 'area': str(r.get('area') or ''), 'text': tracker.item_text(rid, d, [m.get('url') for m in own]),
                    'fix': k == 'fix', 'done': k == 'fix' and (all_done or rid in done_ids)})
    return out


def triage_data(tri):
    """ConvertTo-KitTriageData (formats/triage.json): severity x decision counts, then the items not in this wave."""
    rows, kinds = list(tri['rows']), ['fix', 'defer', 'duplicate', 'already fixed']

    def cnt(s, k):
        return sum(1 for r in rows if (s is None or r.get('sev') == s) and (k is None or item_kind(r.get('decision')) == k))

    def row(s, lab, all_):
        return {'sev': str(lab), 'fix': cnt(s, 'fix'), 'defer': cnt(s, 'defer'), 'duplicate': cnt(s, 'duplicate'), 'already': cnt(s, 'already fixed'), 'all': str(all_)}
    sevs = sorted(dict.fromkeys(r.get('sev') for r in rows), key=sev_rank)
    return {'total': len(rows), 'summary': [f'{cnt(None, k)} {k}' for k in kinds if cnt(None, k)],
            'counts': [row(s, s, cnt(s, None)) for s in sevs] + [row(None, '**Total**', f'**{len(rows)}**')],
            'out': [{'id': tracker.one_line(r['id']), 'sev': tracker.one_line(r.get('sev')), 'verdict': 'deferred' if item_kind(r.get('decision')) == 'defer' else tracker.one_line(r.get('decision')),
                     'reason': tracker.one_line(r.get('title')) + (f" (decision {r['decisionId']})" if r.get('decisionId') else '')} for r in rows if item_kind(r.get('decision')) in ('defer', 'duplicate')]}


ACRONYMS = ['api', 'ui', 'db', 'cli', 'sdk', 'ios', 'cs', 'ai', 'ml', 'etl']


def repo_label(repo):
    """Render concise table column header label for repo (shortest alias + canonical name)."""
    al = sorted((a for r in (config.value('repos', []) or []) if str(r.get('name')) == repo for a in (r.get('aliases') or []) if a), key=len)
    if not al:
        return 'Other' if repo == 'other' else repo
    a = str(al[0])
    return f"{a.upper() if a.lower() in ACRONYMS else a[:1].upper() + a[1:]} ({repo})"


def sev_counts(items):
    """Format severity counts concisely (`11C/1H`, abbreviated initials for C/H/M/L)."""
    g = {}
    for i in items:
        g.setdefault(i.get('sev'), []).append(i)
    out = []
    for s in sorted(g, key=sev_rank):
        sn = str(s or '').strip()
        out.append(f'{len(g[s])}' + (sn[:1].upper() if sev_rank(sn) < 9 else f' {tracker.one_line(sn)}' if sn else ' ?'))
    return '/'.join(out)


def delivery_data(rows, note, own=False):
    """ConvertTo-KitDeliveryData (formats/delivery.json): the summary line, then one table per repo, merge order inside."""
    unit = 'task' if own else 'subtask'
    nn, m = len(rows), sum(1 for r in rows if r['merged'])
    t, c = sum(1 for r in rows if r['inTest']), sum(1 for r in rows if r['closed'])
    undeployed = sum(1 for r in rows if r['merged'] and not r['envs'] and not r['inTest'] and not r['closed'])
    to_test = sum(1 for r in rows if r['envs'] and not r['inTest'] and not r['closed'])
    envc = {}
    for r in rows:
        for e in r['envs']:
            envc[e] = envc.get(e, 0) + 1
    nxt = (f'merge: {nn - m} {unit}(s) not merged' if nn - m else f'{undeployed} merged, not deployed' if undeployed else f'move to in test: {to_test}' if to_test else f'QA: {t} in test' if t else 'done')
    groups = {}
    for r in rows:
        groups.setdefault(r['repo'], []).append(r)
    low = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    gl = []
    for name, g in sorted(groups.items(), key=lambda kv: min(r['order'] for r in kv[1])):
        gr = sorted(g, key=lambda r: (not r['merged'], max((when(x.get('mergedAt')) or low for x in r['mrs']), default=low) if r['merged'] else low, r['order']))
        rs = []
        for r in gr:
            mr = '<br>'.join((f"[!{x['iid']}]({x['url']})" if x.get('url') else f"!{x['iid']}") + (f" {x['repo']}" if x['repo'] != name else '') + f" {x['state']}"
                             + (' · ' + ', '.join(x['envs']) if x.get('envs') else '') for x in r['mrs'])
            fx = [i for i in r['items'] if i.get('fix')]   # the task-level 'held' row (set_item_holds) has no fix key
            sv = sev_counts(fx)
            rs.append({'name': f"[{tracker.one_line((r['area'] + ' · ' if r['area'] else '') + str(r['name']))}]({r['url']})", 'status': tracker.one_line(r['status']),
                       'mrs': mr or '—', 'items': f"{sum(1 for i in fx if i['done'])}/{len(fx)}" if fx else '—', 'sev': sv or '—',
                       'ids': tracker.one_line(', '.join(i['id'] for i in fx)) if fx else '—'})
        gl.append({'label': repo_label(name), 'rows': rs})
    return {'merged': m, 'total': nn, 'inTest': t, 'closed': c, 'note': note, 'unit': unit.title(), 'envs': [f'{k} ({v})' for k, v in envc.items()], 'next': nxt, 'groups': gl}


# ---- rollup: read (throttled), build, write on a diff
def deploy_index():
    """Build MR ref -> [{env, at}] index from deploy audit log record events."""
    ix, f = {}, paths.kit_path('deploy-log')
    for d in jsonio.read_jsonl(f):
        if d.get('event') != 'record' or not d.get('target'):
            continue
        for ref in d.get('mrs') or []:
            ix.setdefault(str(ref), []).append({'env': str(d['target']), 'at': when(d.get('at'))})
    return ix


def rollup_local_sig(ro, subs, tracking):
    """Compute cache signature over parent subtasks' local state to skip unchanged tracker reads."""
    lf = paths.kit_path('deploy-log')
    parts = []
    from bossy.lib import outcomes
    for s in sorted(subs):
        tr = tracking.get(s) or {}
        pl = ','.join(outcomes.planned_areas(s, tr.get('planReleased')) or []) if tr else ''   # holds and undelivered areas untick items
        parts.append(f"{s}={','.join(tr.get('mrs') or [])}/{_ps(tr.get('done'))}/{_ps(tr.get('holdPromotion'))}/{pl}/{','.join(tr.get('liveOn') or [])}")
    parts.append(str(osp.getsize(lf)) if osp.exists(lf) else '')
    parts.append(json.dumps(ro.get('triage'), separators=(',', ':')) if ro.get('triage') is not None else '')
    return rollup_hash('|'.join(parts))


def items_checklist(task, items):
    """Update Items checklist state on tracker task."""
    from crafty.lib import task_items
    return task_items.set_task_checklist(task, task_items.items_label(), items, prune=True)


def _rollup(x):
    if not isinstance(x.get('rollup'), dict):
        x['rollup'] = {}
    return x['rollup']


def write_sections(task, parts):
    """Set the kit's sections {kind: text} in the task's text as it reads now: an edit a person made while the rollup ran stays."""
    tracker.clear_memo(task)
    t = tracker.get_task(task) or {}
    if not t.get('name'):
        raise RuntimeError('its text cannot be read, nothing written')
    nd = str(t.get('description') or '').replace('\r\n', '\n')
    for k, v in parts.items():
        nd = tracker.set_desc_section(nd, k, v, 'delivery' if k == 'triage' else '')
    tracker.set_description(task, nd)


def update_parent_rollup(parent, force=False, trk=None):
    """Update parent task rollup status and return `'ROLLUP <id>: ...'` or None. trk: the tracked tasks a caller of many parents read once."""
    ix = jsonio.read_state(paths.task_file(parent)) or {}
    ro = ix['rollup'] if isinstance(ix.get('rollup'), dict) else {}
    trk = jsonio.read_tracking()['tasks'] if trk is None else trk
    known = [s for s in ro.get('subtasks') or [] if s]
    sig0 = rollup_local_sig(ro, known or [parent], trk)
    mins = util.fparam('track.rollupMinutes', 30)
    if ro.get('parentClosed') and ro.get('allClosed'):   # closed with every subtask closed: once a day; a change here (localSig) reads at once
        mins = max(mins, 1440)
    elif not known and (trk.get(parent) or {}).get('done'):   # finished, no subtasks: a hand edit is seen within 4 periods
        mins *= 4
    fresh = ro.get('readAt') and (util.minutes_since(ro['readAt']) or 1e9) < mins
    if not force and fresh and ro.get('localSig') == sig0:
        return None   # open or closed: the tracker read once per rollupMinutes

    def stamp_read():   # a failed or empty read waits too
        jsonio.update_task_index(parent, lambda x: _rollup(x).update(readAt=paths.kit_stamp(), localSig=sig0))
    from crafty.lib import task_items
    tracker.clear_memo(parent)
    if task_items.sync_tracker_parent(parent_id=parent, reopen=bool(ro.get('closedByRollup'))):   # status follows the open subtasks (never a group's); it reads the parent fresh
        tracker.clear_memo(parent)
    pt = tracker.get_task(parent)   # the sync's own read, unless it wrote
    if not (pt or {}).get('name'):
        stamp_read()
        return f'ROLLUP {parent}: tracker read failed, nothing written'
    kept = ''
    if task_items.group_parent(pt.get('name')):
        kept = 'a category group, not a feature'
    elif pt.get('parent') and not pt.get('subtasks') and [s for s in known if s != parent] and '<!-- kit:delivery -->' in str(pt.get('description') or '') \
            and task_items.group_parent((tracker.get_task(str(pt['parent'])) or {}).get('name')):
        kept = 'its recorded subtasks sit under a category group now: its delivery section stays'
    if kept:
        stamp_read()
        return f'ROLLUP {parent}: {kept}: nothing written' if force else None
    if ro.get('parentClosed') and tracker.status_is(pt.get('status'), 'closed'):
        if not force:   # still closed: final, but a subtask closed after it still ticks its Items line
            stamp_read()
            done = all(tracker.status_is(s.get('status'), 'closed') for s in pt.get('subtasks') or [])
            jsonio.update_task_index(parent, lambda x: _rollup(x).update(allClosed=done))
            co = {a['task']: a['area'] for a in (to_triage(ro.get('triage')) or {'agents': []})['agents'] if a.get('task')}
            try:
                pio = task_items.update_parent_items(parent, pt, co)
            except Exception as e:
                pio = f'parent items FAILED: {first_line(e)}'
            return f'ROLLUP {parent}: {pio}' if pio else None
    elif ro.get('parentClosed'):   # a person reopened it: never re-closed until a subtask reopens
        jsonio.update_task_index(parent, lambda x: _rollup(x).update(parentClosed=False, closeHold='reopened'))
        ro['parentClosed'], ro['closeHold'] = False, 'reopened'
    tri = to_triage(ro.get('triage')) or {'source': '', 'rows': [], 'agents': []}
    area_of = {a['task']: a for a in tri['agents'] if a.get('task')}
    subs = [s for s in pt.get('subtasks') or [] if s.get('id')]
    leaf = not subs   # no subtasks + an item table: its own Items checklist only
    if leaf and not tri['rows'] and not [m for m in (trk.get(parent) or {}).get('mrs') or [] if m]:
        stamp_read()
        return f'ROLLUP {parent}: no subtasks and no stored item table (-From): nothing to write'
    if leaf:
        subs = [{'id': parent, 'name': pt.get('name'), 'url': pt.get('url'), 'status': pt.get('status')}]
    mc = dict(ro['mrs']) if isinstance(ro.get('mrs'), dict) else {}
    dep, all_ids, did = deploy_index(), [r['id'] for r in tri['rows']], []
    rows = []
    from bossy.lib import track
    for sb in subs:
        ag = area_of.get(sb['id']) or {}
        sx = jsonio.read_state(paths.task_file(sb['id']))
        refs = track_refs((trk.get(sb['id']) or {}).get('mrs'))
        if not refs and ag.get('repo'):
            try:
                refs = track.find_task_mrs(sb['id'], [ag['repo']])
                if refs is None:
                    stamp_read()
                    return f"ROLLUP {parent}: the MRs of {sb['id']} were not read, nothing written"
            except NotImplementedError:
                pass
        mrs = []
        for ref in refs:
            m = re.fullmatch(r'(?P<r>[^!]+)!(?P<i>\d+)', str(ref))
            if not m:
                continue
            repo, iid, c, mv, pp = m['r'], m['i'], mc.get(str(ref)), None, proj_path(m['r'])
            if not c or c.get('state') != 'merged':   # merged is final: never fetched again; a closed one can be reopened
                mv, pp, _ = _mr_get(ref)
                if not (mv or {}).get('state') and c:
                    mv = None   # a failed read keeps what is known
            if (mv or {}).get('state') or not c:
                st = {'merged': 'merged', 'opened': 'open', 'closed': 'closed'}.get(str((mv or {}).get('state')), c.get('state') if c else 'unknown')
                ma = when((mv or {}).get('merged_at'))
                c = {'state': st, 'url': _mr_url(pp, iid) if pp else '', 'mergedAt': paths.kit_stamp('stored', ma) if ma else '',
                     'ids': mr_named_ids(all_ids + list((sx or {}).get('itemIds') or []), mv)}
                mc[str(ref)] = c
            if c.get('state') == 'closed':
                continue
            dl = dep.get(str(ref)) or []
            mrs.append({'ref': str(ref), 'repo': repo, 'iid': iid, 'url': c.get('url'), 'state': c.get('state'), 'mergedAt': c.get('mergedAt'), 'ids': list(c.get('ids') or []),
                        'envs': list(dict.fromkeys(x['env'] for x in dl)), 'deployedAt': [x['at'] for x in dl]})
        low = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        mrs = sorted((x for x in mrs if x['state'] == 'merged'), key=lambda x: when(x['mergedAt']) or low) + sorted((x for x in mrs if x['state'] != 'merged'), key=lambda x: int(x['iid']))
        merged = bool(mrs) and all(x['state'] == 'merged' for x in mrs)
        envs = [e for e in mrs[0]['envs'] if all(e in x['envs'] for x in mrs)] if merged else []
        envs = list(dict.fromkeys(envs + [str(e) for e in (trk.get(sb['id']) or {}).get('liveOn') or []])) if merged else []   # seen live, with or without a deploy record
        sx = sx or {}
        if tri['rows'] and (force or 'itemDesc' not in sx):   # its own Items words: read once (-Force: again)
            try:
                stk = pt if leaf else tracker.get_task(sb['id'])
            except Exception:
                stk = None
            if (stk or {}).get('name'):
                di0 = desc_items(stk.get('description'))
                sx['itemDesc'] = {e['id']: e['text'] for e in di0}
                if di0:
                    sx['itemIds'] = [e['id'] for e in di0]
                dsc, dids = sx['itemDesc'], list(sx.get('itemIds') or [])
                jsonio.update_task_index(sb['id'], lambda x: x.update(itemDesc=dsc, itemIds=dids))
        dmap = sx['itemDesc'] if isinstance(sx.get('itemDesc'), dict) else {}
        mids = [i for x in mrs if x['state'] == 'merged' for i in x['ids']]
        fa = [str(a['area']) for a in tri['agents'] if a.get('task') and str(a['task']) != sb['id']]
        items = sub_items(tri, str(ag.get('area') or ''), mids, merged, mrs, dmap, foreign=fa)
        if leaf and not items:
            items = sub_items(tri, '', mids, merged, mrs, dmap, all_=True)
        if items:   # the task's own Items ids (areas) share the checklist
            tid = [i['id'] for i in items]
            for di in (i for i in sx.get('itemIds') or [] if i and i not in tid):
                nm = [x for x in mrs if di in x['ids']]
                urls = [x['url'] for x in nm] if nm else [x['url'] for x in mrs] if merged else None
                items.append({'id': di, 'sev': '', 'text': tracker.item_text(di, item_desc(str((sx.get('itemDesc') or {}).get(di) or ''), tri['rows']), urls), 'fix': False,
                              'done': merged or (bool(nm) and all(x['state'] == 'merged' for x in nm))})
            items = [i for i in items if i['id'] not in (sx.get('itemsDropped') or [])]   # track forget-item: stays removed
            hd = task_items.item_holds(sb['id'], [{'id': i['id'], 'area': i.get('area'), 'desc': i['text']} for i in items], trk)
            for it in items:
                nm = [x for x in mrs if it['id'] in x['ids']]
                if any(x['state'] != 'merged' for x in nm):   # a fix-round MR re-opens it until merged
                    it['done'] = False
                    if any(x['state'] == 'merged' for x in nm) and it['id'] not in hd:
                        hd[it['id']] = f'fix round {len(nm)}'
            items = list(task_items.set_item_holds(items, hd))
            hn = task_items.held_note(hd)
            isig = rollup_hash('\n'.join([ITEMS_SIG_V] + [f"{i['text']}|{i['done']}" for i in items]))
            if isig != str(sx.get('itemsSig') or ''):
                try:
                    items_checklist(sb['id'], items)
                    jsonio.update_task_index(sb['id'], lambda x: x.update(itemsSig=isig, itemsFrom='triage', heldNote=hn))
                    did.append(f"items {sb['id']}")
                except Exception as e:
                    did.append(f"items {sb['id']} FAILED: {first_line(e)}")
        rows.append({'id': sb['id'], 'name': sb.get('name'), 'url': sb.get('url'), 'status': sb.get('status'), 'area': str(ag.get('area') or ''),
                     'order': int(ag['order']) if ag else 999, 'repo': ag.get('repo') or (mrs[0]['repo'] if mrs else 'other'), 'mrs': mrs, 'merged': merged,
                     'envs': envs, 'items': items, 'inTest': tracker.status_is(sb.get('status'), 'inTest'), 'closed': tracker.status_is(sb.get('status'), 'closed')})
    pc = {} if leaf else parent_close(parent, pt, rows, ro)
    if pc.get('did'):
        did.append(pc['did'])
    due, new, dk, ms = {}, [], [], [m for m in ro.get('milestones') or [] if m]
    if not leaf:   # the milestones due: rendered in the same engine call as the sections, posted after the description write
        kit = [r for r in rows if r['area'] or r['id'] in trk]
        nk = len(kit)
        if nk and all(r['merged'] for r in kit):
            due['merged'] = {'event': 'merged', 'n': nk}
        for en in dict.fromkeys(e for r in kit for e in r['envs']):
            if all(en in r['envs'] for r in kit):
                due[f'deployed:{en}'] = {'event': 'deployed', 'n': nk, 'env': str(en)}
        if nk and all(r['closed'] for r in kit):
            due['closed'] = {'event': 'closed', 'n': nk}
        if pc.get('comment'):   # one comment for the close
            due.pop('closed', None)
            if 'parent-closed' not in ms:
                due['parent-closed'] = pc['comment']
        if ro.get('sections') and not ro.get('liveSeen'):   # written before liveOn counted: what is live already is no news
            ms += [k for k in due if k.startswith('deployed:') and k not in ms]
        new = [k for k in due if k not in ms]
        dk = [k for k in new if isinstance(due[k], dict)]
    jobs = [{'kind': 'delivery', 'data': delivery_data(rows, pc.get('note', ''), leaf)}]
    if tri['rows'] and not leaf:
        jobs.append({'kind': 'triage', 'data': triage_data(tri)})
    jobs += [{'kind': 'milestone', 'data': due[k]} for k in dk]
    tx = markdown.format_doc(many=jobs)   # one engine call: delivery (+ triage, milestones)
    want, m0 = {}, len(jobs) - len(dk)
    for i, j in enumerate(jobs):
        if i >= m0:
            due[dk[i - m0]] = tx[i]
        else:
            want[j['kind']] = tx[i]
    sec = dict(ro['sections']) if isinstance(ro.get('sections'), dict) else {}
    nd = str(pt.get('description') or '')
    changed = [k for k, v in want.items() if sec.get(k) != rollup_hash(v) or f'<!-- kit:{k} -->' not in nd]
    if changed:
        sec.update({k: rollup_hash(want[k]) for k in changed})
        try:
            write_sections(parent, {k: want[k] for k in changed})
            did.append(f"description ({', '.join(changed)})")
        except Exception as e:
            did.append(f'description FAILED: {first_line(e)}')
            for k in changed:
                sec.pop(k, None)
    if leaf:
        jsonio.update_task_index(parent, lambda x: _rollup(x).update(mrs=mc, sections=sec, readAt=paths.kit_stamp(), localSig=sig0))
        return f"ROLLUP {parent}: {' · '.join(did) if did else 'no change'} (no subtasks: its own MRs and Items)"
    code_of = {k: str(a.get('area')) for k, a in area_of.items()}   # the parent's Items, one per subtask, after the description write
    try:
        pio = task_items.update_parent_items(parent, pt, code_of)
    except Exception as e:
        pio = f'parent items FAILED: {first_line(e)}'
    if pio:
        did.append(str(pio))
    for k in new:
        try:
            tracker.add_comment(parent, due[k])
            ms.append(k)
            did.append(f'milestone {k}')
        except Exception as e:
            did.append(f'milestone {k} FAILED: {first_line(e)}')
    sub_ids = [s['id'] for s in subs]

    def fin(x):
        r = _rollup(x)
        r.update(subtasks=sub_ids, mrs=mc, sections=sec, milestones=list(ms), liveSeen=True, readAt=paths.kit_stamp())
        for ok in ('closeAsk', 'closeActed'):
            r.pop(ok, None)
        r['closedByRollup'] = bool(pc.get('byRollup'))
        r['parentClosed'] = pc.get('note') == 'parent closed' and (not pc.get('comment') or 'parent-closed' in ms)   # a failed close comment: posted next run
    jsonio.update_task_index(parent, fin)
    sig1 = rollup_local_sig((jsonio.read_state(paths.task_file(parent)) or {}).get('rollup') or {}, sub_ids, trk)
    jsonio.update_task_index(parent, lambda x: _rollup(x).__setitem__('localSig', sig1))
    return f"ROLLUP {parent}: {' · '.join(did)}" if did else None


# ---- items: every built task's own "Items" checklist from its description's Items list
def desc_item_ids(text):
    return [e['id'] for e in desc_items(text)]


ID_RX = r'^(?P<id>[A-Za-z]+-?\d[\w-]*)(?![\w-])'


def desc_items(text):
    """Parse markdown Items checklist lines into [{id, text}] entries."""
    ls = re.split(r'\r?\n', str(text or ''))
    from crafty.lib import task_items
    try:
        labels = list(task_items.items_label(all_=True))
    except NotImplementedError:
        labels = []
    lb = '|'.join(re.escape(x) for x in dict.fromkeys(labels + ['Items', 'Bugs']))   # + the defaults: older descriptions
    o = []
    for i, ln in enumerate(ls):
        m = re.match(rf'(?i)^\W{{0,6}}(?:{lb})\b[^:]*:\W*(?P<l>.*)$', ln)
        if not m:
            continue
        for seg in m['l'].split(' · '):   # a piece on ',' / ';' only when every part starts with an id
            cs = [c for c in (re.sub(r'[`*]', '', x).strip() for x in re.split(r'[,;]', seg)) if c]
            if len(cs) > 1 and re.match(ID_RX + r'\s*(\([^)]*\))?$', cs[0]) and all(re.match(ID_RX, c) for c in cs):
                o += cs
            else:
                o.append(seg)
        for j in range(i + 1, len(ls)):
            b = re.match(r'^\s*[-*]\s+(\[.\]\s*)?(?P<b>.+)$', ls[j])
            if not b:
                break
            o.append(b['b'])
        break
    seen, out = set(), []   # a **Label:** piece is the next field
    for x in (x for x in o if not re.match(r'^\s*\*\*[^*]+:\*\*', x)):
        t = re.sub(r'\\(?=[_*])', '', re.sub(r'[`*]', '', x)).strip()
        m = re.match(ID_RX, t)
        iid = m['id'] if m else re.sub(r'\s*[(:].*$', '', t.split(' · ')[0]).strip()
        r = re.sub(r'^[\s·:,–—-]+', '', t[min(len(t), t.find(iid) + len(iid)):])
        pm = re.match(r'^\((?P<p>[^)]*)\)\s*:?\s*(?P<q>.*)$', r)
        if pm:
            r = ': '.join(v for v in (pm['p'], pm['q']) if v)
        if iid and iid not in seen:
            seen.add(iid)
            out.append({'id': iid, 'text': r.strip()})
    return out


def items_reopen(x):
    """Return True if a completed Items list reopens due to a hold, unread MR, or open fix-round MR."""
    c = x['itemsMrs'] if isinstance(x.get('itemsMrs'), dict) else {}
    o = x['itemsOpenMrs'] if isinstance(x.get('itemsOpenMrs'), dict) else {}
    tr = x.get('track') or {}
    return bool(tr.get('holdPromotion') or any(r not in c and r not in o for r in track_refs(tr.get('mrs'))) or any(v for v in o.values()))


def update_task_items(task, t=None, force=False, trk=None):
    """Tick a task's Items checklist against its MRs -> `'items <id>: n/m done'` or None. trk: as update_parent_rollup's; its own track is read here."""
    x = jsonio.read_state(paths.task_file(task)) or {}
    if x.get('itemsFrom') in ('triage', 'subtasks') or (x.get('itemsFinal') and not force and not items_reopen(x)):
        return None
    dsc = {e['id']: e['text'] for e in desc_items(t.get('description'))} if t else dict(x['itemDesc']) if isinstance(x.get('itemDesc'), dict) else {}
    dropped = x.get('itemsDropped') or []
    ids = [i for i in (desc_item_ids(t.get('description')) if t else x.get('itemIds') or []) if i and i not in dropped]
    trk = jsonio.read_tracking()['tasks'] if trk is None else dict(trk, **{task: x['track'] if isinstance(x.get('track'), dict) else {}})
    tr = trk.get(task) or {}
    if not ids and [d for d in dropped if d]:
        return None   # every item forgotten: no MRs line either
    one = not ids or ids == ['MRs']
    if one:
        if not tr.get('mrs'):
            return None
        ids = ['MRs']
        if (t or {}).get('name'):
            dsc['MRs'] = t['name']
    mc = dict(x['itemsMrs']) if isinstance(x.get('itemsMrs'), dict) else {}
    om = dict(x['itemsOpenMrs']) if isinstance(x.get('itemsOpenMrs'), dict) else {}   # open MRs: the ids they name (fix rounds)
    named, all_urls = {}, []
    ago = util.minutes_since(x.get('itemsReadAt'))   # None: missing or unparsable -> read again
    look = ago is None or ago >= util.fparam('track.rollupMinutes', 30)
    refs = track_refs(tr.get('mrs'))
    for ref in refs:
        if (look or force or ref not in om) and ref not in mc and re.fullmatch(r'[^!]+!\d+', ref):   # merged MRs only, each read once
            mv, _, _ = _mr_get(ref)
            st = str((mv or {}).get('state') or '')
            if st == 'merged':
                mc[ref] = mr_named_ids(ids, mv)
                om.pop(ref, None)
            elif st == 'opened':
                om[ref] = mr_named_ids(ids, mv)
            elif st:
                om[ref] = []   # closed: names nothing, read again on the next look
        m = re.fullmatch(r'(?P<r>[^!]+)!(?P<i>\d+)', ref)
        pp = proj_path(m['r']) if m else None
        u = _mr_url(pp, m['i']) if pp else ''
        if pp:
            all_urls.append(u)
        for y in (['MRs'] if one else mc.get(ref) or []):
            if y:
                named[y] = [v for v in (named.get(y) or []) + [u] if v]
    all_in = one and bool(refs) and all(r in mc for r in refs)   # the one MRs item: resolved once every MR merged
    items = [{'id': i, 'desc': str(dsc.get(i) or ''), 'text': tracker.item_text(i, dsc.get(i), named[i] if named.get(i) else all_urls if tr.get('done') or all_in else None),
              'done': bool(tr.get('done') or all_in or (not one and i in named))} for i in ids]
    from crafty.lib import task_items
    hd = {} if one else task_items.item_holds(task, items, trk)
    for it in items:
        no = sum(1 for k in om if it['id'] in (om[k] or []))
        if no:
            it['done'] = False
            nmg = sum(1 for k in mc if it['id'] in (mc[k] or []))
            if nmg and it['id'] not in hd:
                hd[it['id']] = f'fix round {nmg + no}'
    items = list(task_items.set_item_holds(items, hd))
    hn = task_items.held_note(hd)
    sig = rollup_hash('\n'.join([ITEMS_SIG_V] + [f"{i['text']}|{i['done']}" for i in items]))
    if look or force:
        jsonio.update_task_index(task, lambda y: y.update(itemsReadAt=paths.kit_stamp(), itemsMrs=mc, itemsOpenMrs=om))
    if sig == str(x.get('itemsSig') or ''):
        return None
    items_checklist(task, items)
    fin = all(i['done'] for i in items)
    jsonio.update_task_index(task, lambda y: y.update(itemsSig=sig, itemsFrom='desc', itemIds=ids, itemDesc=dsc, itemsMrs=mc, itemsFinal=fin, heldNote=hn))
    return f"items {task}: {sum(1 for i in items if i['done'])}/{len(items)} done"


# ---- mrlinks: a task's tracked MRs on the task itself, any tracker
def task_mr_line(refs):
    """Format the `**MRs:** <links>` summary line using the configured MR term."""
    w = str((config.vocab().get('mrWord') or {}).get(host.host_kind() or '') or 'MR')
    ls = [x for x in (host.format_mr_link(str(r)) for r in refs if r) if x]
    return f"**{w}s:** {' · '.join(ls)}" if ls else None


def update_task_mr_links(task, dry_run=False):
    """Update task MR backlinks on the tracker and return a summary line or ''."""
    refs = track_refs((jsonio.read_tracking()['tasks'].get(task) or {}).get('mrs'))
    if not refs:
        return ''
    tracker.clear_memo(task)
    t = tracker.get_task(task)
    if not (t or {}).get('name'):
        return f'MRLINKS {task}: tracker read failed, nothing written'
    d = str(t.get('description') or '').replace('\r\n', '\n')
    ln = task_mr_line(refs)
    if '<!-- kit:mrs -->' in d and f'\n{ln}\n' in d:
        return ''   # already there (a tracker re-renders the rest)
    nd = tracker.set_desc_section(d, 'mrs', ln)
    if nd == d:
        return ''
    if dry_run:
        return f"MRLINKS {task}: would link {', '.join(refs)}"
    try:
        tracker.set_description(task, nd, resolved=True)
        return f"MRLINKS {task}: {', '.join(refs)}"
    except Exception as e:
        return f'MRLINKS {task}: FAILED {first_line(e)}'


def task_mr_links(task='', since='7d', apply=False):
    """Ensure tracked tasks have MR Links blocks synced (or dry-run check when not -Apply; -Task too: dec-kit-ask-2)."""
    if task:
        r = update_task_mr_links(task, dry_run=not apply)
        return [r] + (['track links: dry run; -Apply writes'] if 'would link' in r else [])
    since = since or '7d'
    frm = cli.since(since, util.now())
    out, cnt = [], 0
    for tid, o in jsonio.read_tracking()['tasks'].items():   # the key is the task id
        if not [x for x in o.get('mrs') or [] if x]:
            continue
        ats = sorted((t for t in (when(o.get(k)) for k in ('created', 'reopenedAt', 'doneAt', 'mergedSeenAt')) if t), reverse=True)
        if not ats or ats[0] < frm:
            continue
        r = update_task_mr_links(str(tid), dry_run=not apply)
        if r:
            out.append(r)
            cnt += 1
    out.append(f"track links: {cnt} task(s) {'linked' if apply else 'to link (dry run; -Apply writes)'} since {since}")
    return out


def parent_doc_links(task):
    """A parent lacking process.docs links whose every tracked MR is tracked on a subtask that has them all: one line per
    missing required doc with those subtasks' links, on top of its description (was never promoted: no testing-doc link) -> a line or ''."""
    from crafty.lib import process_gates as pg
    trk = jsonio.read_tracking()['tasks']
    need = set(track_refs((trk.get(task) or {}).get('mrs')))
    t = tracker.get_task(task, fresh=True) or {}
    st = jsonio.read_state(paths.task_file(task)) or {}
    subs = [s for s in (st.get('rollup') or {}).get('subtasks') or [] if s] or [str(s['id']) for s in t.get('subtasks') or [] if s.get('id')]
    docs = [d['label'] for d in pg.process_docs() if d['required']]
    if not (need and subs and docs and t.get('name')) or st.get('spec'):   # a spec-rendered task: devtools.py finish writes its links
        return ''
    links, covered, used = {}, set(), []
    for s in subs:
        refs = set(track_refs((trk.get(s) or {}).get('mrs'))) & need
        sd = str((tracker.get_task(s) or {}).get('description') or '') if refs else ''
        vals = [re.search(rf"(?im)^\W{{0,3}}{re.escape(lb)}\W{{0,3}}:[ \t*_]*([^\s*_].*)$", sd) for lb in docs]
        if not refs or not all(vals):
            continue
        covered |= refs
        used.append(s)
        for lb, v in zip(docs, vals):
            u = re.search(r'https?://[^\s)\]]+', v.group(1))
            links.setdefault(lb, []).append(f'[{s}]({u.group(0)})' if u else f'{s}: {v.group(1).strip()}')
    d = str(t.get('description') or '').replace('\r\n', '\n')
    lack = [lb for lb in docs if not re.search(rf"(?im)^\W{{0,3}}{re.escape(lb)}\W{{0,3}}:[ \t*_]*[^\s*_]", d)]   # its own links stay
    if need - covered or not lack:
        return ''
    for lb in lack:   # an empty old line goes
        d = re.sub(rf"(?im)^[^\S\n]*[^\w\s]{{0,3}}{re.escape(lb)}\W{{0,3}}:[^\n]*(?:\n|$)", '', d)
    nd = ''.join(f"**{lb}:** {' · '.join(links[lb])}\n\n" for lb in lack) + d.lstrip()
    try:
        tracker.set_description(task, nd, resolved=True)
    except Exception as e:
        return f'DOCLINKS {task}: FAILED {first_line(e)}'
    tracker.clear_memo(task)
    return f"DOCLINKS {task}: its MRs are on subtasks with testing docs: linked {', '.join(used)}"


# ---- markers: old kit markers a tracker shows as text (\<!-- kit:x -->) -> its own form
def update_task_markers(task, dry_run=False):
    """Synchronize parity/marker fields onto tracker task descriptions."""
    tracker.clear_memo(task)
    try:
        t = tracker.get_task(task)
    except Exception:
        t = None
    if not (t or {}).get('name'):
        return f'MARKERS {task}: tracker read failed, nothing written'   # a deleted task (404) must not end the sweep
    raw = str(t['descriptionRaw'] if t.get('descriptionRaw') is not None else t.get('description') or '')
    old = len(re.findall(r'<!-- /?kit:', raw))
    tt = config.conf().tracker_type
    if not old or not adapters.has_cap('tracker', tt, 'linkMarkers'):
        return ''
    if dry_run:
        return f'MARKERS {task}: would rewrite {old} marker(s)'
    try:
        tracker.clear_memo(task)
        adapters.invoke('tracker', tt, 'describe', {'id': task, 'text': tracker.to_markers(raw)})   # the stored text, markers swapped
        tracker.clear_memo(task)   # the next read sees the new text, not the cached view
        return f'MARKERS {task}: rewritten'
    except Exception as e:
        return f'MARKERS {task}: FAILED {first_line(e)}'


def task_markers(task='', apply=False):
    """Synchronize tracker description markers across tracked tasks (`bossy.py track markers`)."""
    ids = [task] if task else sorted(jsonio.read_tracking()['tasks'])
    out, cnt, bad = [], 0, 0
    for i in ids:
        r = update_task_markers(str(i), dry_run=not apply)
        if r:
            out.append(r)
            if re.search('FAILED|read failed', r):
                bad += 1
            else:
                cnt += 1
    out.append(f"track markers: {cnt} task(s) {'rewritten' if apply else 'to rewrite (dry run; -Apply writes)'} of {len(ids)}" + (f', {bad} failed' if bad else ''))
    return out


# ---- close: every subtask closed -> the rollup closes the parent; one comment links the subtasks
def parent_close(parent, pt, rows, ro):
    """Auto-close an eligible parent task after rollup and return `{note, did?, byRollup?, comment?}`."""
    def txt():   # milestone data: rendered when posted
        return {'event': 'parent-closed', 'n': len(rows), 'subtasks': [f"[{tracker.one_line(str(r['name']))}]({r['url']})" if r.get('url') else f"{tracker.one_line(str(r['name']))} ({r['id']})" for r in rows]}
    if tracker.status_is(str(pt.get('status')), 'closed'):
        return {'note': 'parent closed', 'byRollup': True, 'comment': txt()} if ro.get('closedByRollup') else {'note': 'parent closed'}
    own = [m for m in ((jsonio.read_state(paths.task_file(parent)) or {}).get('track') or {}).get('mrs') or [] if m]
    if own:   # its own MRs close only by testing: a closed child (fixed, folded, duplicate) is no delivery of them (2026-12-18)
        return {'note': f"parent: its own MRs {', '.join(own)} close by testing"}
    if not rows or any(not r['closed'] for r in rows):
        if ro.get('closeHold'):
            jsonio.update_task_index(parent, lambda y: _rollup(y).__setitem__('closeHold', ''))
        return {'note': ''}
    if ro.get('closeHold'):
        return {'note': 'parent reopened: closed again once a subtask reopens and closes'}
    try:
        sr = tracker.set_status(parent, 'closed')
    except Exception as e:
        return {'note': 'parent: close failed, retried next run', 'did': f'parent close FAILED: {first_line(e)}'}
    sk = [s for s in (sr if isinstance(sr, list) else [sr]) if str(s).startswith('SKIPPED')]
    if sk:
        return {'note': 'parent: close skipped, retried next run', 'did': f'parent close {sk[0]}'}
    return {'note': 'parent closed', 'did': 'parent closed', 'byRollup': True, 'comment': txt()}


# ---- verb and hook (bossy.py track calls these; each returns its output lines)
def rollup_checks(parent, source, agent, rows):
    """bugbrief: the bug's checks (id, title) as the parent's item table, so /buildy finds a delivery section; merges with stored rows; False = nothing to do."""
    from crafty.lib import task_items
    pt = (tracker.get_task(parent) or {}) if parent else {}
    if not parent or '<!-- kit:delivery -->' in str(pt.get('description') or '') or task_items.group_parent(pt.get('name')):
        return False
    new = [{'id': str(i), 'sev': '', 'decision': 'fix', 'area': agent, 'decisionId': '', 'title': str(t)} for i, t in rows]

    def put(x):
        old = _rollup(x).get('triage') or {}
        keep = [r for r in old.get('rows') or [] if r.get('id') not in {n['id'] for n in new}]
        ag = [a for a in old.get('agents') or [] if a.get('area') != agent] + [{'area': agent, 'task': '', 'repo': '', 'order': len(old.get('agents') or [])}]
        _rollup(x)['triage'] = {'source': source, 'rows': keep + new, 'agents': ag}
    jsonio.update_task_index(parent, put)
    update_parent_rollup(parent, force=True)
    tracker.clear_memo(parent)
    return True


def task_rollup(task='', frm='', quiet=False, status=False, all_=False, apply=False):
    """Compute and optionally write parent rollup summaries (`bossy.py track rollup`)."""
    if status:
        return status_sweep(task, all_, apply)
    if not task:
        cli.stop('usage: bossy.py track rollup -Task <parent> [-From <brief dir | item table .md>] | -Status (-Task <parent> | -All) [-Apply]', 2)
    out = []
    if frm:
        gone = [p.strip() for p in str(frm).split(';') if p.strip() and not osp.exists(p.strip())]
        if gone:   # a missing file would scan its folder's other docs
            cli.stop(f"REFUSED track rollup: -From {', '.join(gone)} not found; pass the brief dir or its item table .md", 1)
        tri = read_triage(frm)
        if not tri['rows']:
            cli.stop(f'track rollup: no item table with ID and Area columns in {frm}', 1)
        jsonio.update_task_index(task, lambda x: _rollup(x).__setitem__('triage', tri))
        out.append(f"track rollup: {len(tri['rows'])} item(s), {len(tri['agents'])} area(s) from {tri['source']} stored on {task}")
    o = update_parent_rollup(task, force=True)
    if o:
        out.append(o)
    elif not quiet:
        out.append(f'ROLLUP {task}: no change')
    return out


def find_parents(apply, cap=0, open_only=False, with_qa=False, only=None):
    """{parent: 1} of tracked tasks: the stored `parent`, else the tracker's; a QA [Bug] child's parent (`parentQa`) gets no
    delivery / triage (owner 2026-12-18), only with_qa (the status sweep) names it. apply stores what it read; cap > 0 bounds
    tracker reads; open_only skips done tasks; only: these tasks. A `parent` stored without `parentQa` predates the QA check: read again."""
    parents, look = {}, 0
    for t in (t for t in jsonio.read_tracking()['tasks'].values() if t.get('task') and not (open_only and t.get('done')) and (only is None or t['task'] in only)):
        x = jsonio.read_state(paths.task_file(t['task']))
        if x and 'parentQa' in x:
            for k in ('parent', 'parentQa') if with_qa else ('parent',):
                if x.get(k):
                    parents[str(x[k])] = 1
            continue
        look += 1
        if cap and look > cap:
            continue
        try:
            tk = tracker.get_task(t['task'])
        except Exception:
            tk = None
        if not (tk or {}).get('name'):
            continue
        raw = str(tk.get('parent') or '')
        q = raw if tracker.qa_bug(tk) else ''
        p = '' if q else raw
        if apply:
            jsonio.update_task_index(t['task'], lambda y, p=p, q=q: y.update(parent=p, parentQa=q))
        for v in (p, q if with_qa else ''):
            if v:
                parents[v] = 1
    return parents


def status_sweep(task='', all_=False, apply=False):
    """Roll up parent task statuses from open subtasks (-Apply writes updates)."""
    if not task and not all_:
        cli.stop('usage: bossy.py track rollup -Status (-Task <parent> | -All) [-Apply]', 2)
    parents = {task: 1} if task else {}
    if all_:
        td = paths.kit_path('tasks')
        for f in sorted(os.listdir(td)) if osp.isdir(td) else []:
            if not f.endswith('.json'):
                continue
            x = jsonio.read_state(osp.join(td, f)) or {}
            if x.get('task') and isinstance(x.get('rollup'), dict):
                parents[str(x['task'])] = 1
            for k in ('parent', 'parentQa'):
                if x.get(k):
                    parents[str(x[k])] = 1
        parents.update(find_parents(apply, with_qa=True))
    out, cnt = [], 0
    from crafty.lib import task_items
    for p in list(parents):
        o = task_items.sync_tracker_parent(parent_id=p, reopen=True, dry_run=not apply)
        if o:
            cnt += 1
            out.append(f"{'SET' if apply else 'WOULD SET'} {o}")
    out.append(f"track rollup -Status: {len(parents)} parent(s) read, {cnt} {'changed' if apply else 'to change (dry run: add -Apply)'}")
    return out


def track_drop(task, entry, reason, force=False):
    """Remove task from tracking store while keeping its `.state/tasks/<id>.json` history (`track remove`)."""
    use = ("usage: bossy.py track remove -Task <id> -Mrs '<repo>!<iid>[,...]' [-Reason '<why>'] | -Task <id> -Reason '<why>' [-Force] "
           '(the whole entry; -Force: it holds MRs)')
    if not task or not reason:
        cli.stop(use)
    if not entry:
        cli.stop(f'track: remove: {task} is not tracked', 1)
    has = [m for m in entry.get('mrs') or [] if m]
    if has and not force:
        cli.stop(f"remove: {task} holds {', '.join(has)}: -Mrs names the ones to take off, -Force drops the entry with them. {use}")
    jsonio.update_tracking(lambda a: a['tasks'].pop(task, None))
    return f"removed {task} from tracking ({reason})" + (f": with {', '.join(has)}" if has else '') + '; its task index stays; track add re-adds it'


def forget_items(task, item):
    """Exclude intentionally removed checklist items from Items, spec, and keyword matching."""
    codes = list(dict.fromkeys(c for x in (item if isinstance(item, (list, tuple)) else [item]) for c in re.split(r'[,\s]+', str(x or '')) if c))
    if not task or not codes:
        cli.stop('usage: bossy.py track forget-item -Task <id> -Item <code>[,<code>...]', 2)

    def ch(x):
        x['itemsDropped'] = list(dict.fromkeys(c for c in list(x.get('itemsDropped') or []) + codes if c))
        x['itemsSig'], x['itemsFinal'] = '', False
        if x.get('itemIds'):
            x['itemIds'] = [i for i in x['itemIds'] if i not in codes]
        if isinstance(x.get('itemDesc'), dict):
            for c in codes:
                x['itemDesc'].pop(c, None)
        if isinstance(x.get('spec'), dict) and x['spec'].get('items'):
            from crafty.lib.tracker_verb import task_text
            x.setdefault('specText', task_text(x['spec']))   # the text now live, with the item
            x['spec']['items'] = [i for i in x['spec']['items'] if str(i.get('code')) not in codes]
    jsonio.update_task_index(task, ch)
    return f"track forget-item {task}: {', '.join(codes)} dropped; the next rollup (track rollup -Task <parent>) writes its Items without them"


def track_rollup_hook(quiet=False, only=None):
    """Hook syncing parent rollups and task Items during `track run`. only: these tasks and their parents (run -Task: an agent waits); None: all (the sweep)."""
    parents, out, trk = {}, [], jsonio.read_tracking()['tasks']   # once per loop, not per task: 36 of a run's 95 s
    td = paths.kit_path('tasks')
    for f in [osp.basename(paths.task_file(t)) for t in only] if only is not None else sorted(os.listdir(td)) if osp.isdir(td) else []:
        if not f.endswith('.json'):
            continue
        x = jsonio.read_state(osp.join(td, f)) or {}
        if x.get('task') and isinstance(x.get('rollup'), dict):
            parents[str(x['task'])] = 1
        if x.get('task') and x.get('itemsFrom') == 'desc' and (not x.get('itemsFinal') or items_reopen(x)):
            try:
                o = update_task_items(str(x['task']), trk=trk)
            except Exception as e:
                o = f"ITEMS {x['task']} failed: {first_line(e)}"
            if o and not quiet:
                out.append(o)
    parents.update(find_parents(True, cap=int(util.fparam('track.parentLookups')), open_only=only is None, only=only))
    trk = jsonio.read_tracking()['tasks']
    for p in list(parents):
        try:
            o = update_parent_rollup(p, trk=trk)
        except Exception as e:
            o = f'ROLLUP {p} failed: {first_line(e)}'
        if o and not quiet:
            out.append(o)
    return out
