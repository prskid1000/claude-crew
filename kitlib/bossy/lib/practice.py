"""practice: the practice miner (plan P3). Owner turns and person events (practice_capture.read) -> candidates by cheap rules: one object
and its `when` context, repeated >= decide.minMatches times on >= MIN_DAYS days; probes compare a rule with practice (agrees | differs |
too little data); scope, roles and load come from the evidence. propose(): at most ASK_MAX new ones a day become standing rules (gate
practice) that join the one batched decide ask (outcomes.standing_rules); apply(): an approved one becomes a note in its layer (a probe:
its setting); a rejected one stays in the standing-rules store and is never asked again; an applied one that practice corrects again is
asked again; an agent's `learn -Kind observed` signal backs a candidate, never makes one. board(): the dashboard's "Rules vs practice" rows.
No model; the deploy probe's ci.runs reads are its only network calls; prints nothing.
Usage: from bossy.lib import practice; practice.prep(dry_run) -> the retro prep step's lines; practice.board() -> rows · python -X utf8 practice.py [--json] (a dry mine)
Exit codes: 0 ok · 2 usage.
Sections: L20-39 setup · L42-91 backfill · L94-182 mine · L185-220 probes · L223-276 propose · L279-355 apply · L358-385 prep ·
  L388-421 board"""
import glob, json, re, sys, time
import os.path as osp

KITLIB = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
if KITLIB not in sys.path:
    sys.path.insert(0, KITLIB)
from bossy.lib import practice_capture as pc   # noqa: E402

# ---- setup: limits (owner plan 2026-12-10), words
WINDOW_DAYS = 30   # param-ok: the event store's span (practice_capture CAP_BYTES holds 30+ days)
MIN_DAYS = 2       # param-ok: owner plan: a candidate is seen on 2+ days; a one-off never
ASK_MAX = 5        # param-ok: owner 2026-12-10: one batched ask a day, at most 5 items
CLAIM_SEC = 600    # param-ok: an apply claim older than this is a crashed one
GENERIC = 0.02    # param-ok: a word in more than 2% of the turns says nothing about one practice
STATUS = r"\b(progress|status|update|eta|how long|how far|are you (doing|working)|what'?s (left|pending|happening)|where are we|done yet|any news)\b"
COND = r"\b(urgent|asap|hotfix|critical|blocker|client|customer|bug|feature|today|tonight|priority)\b"   # the `when` of a pattern
ROLES = (('opsy', r'\b(deploy\w*|release|rollback|pipelines?)\b'), ('checky', r'\b(test\w*|qa|verify|screens?)\b'),
         ('devy', r'\b(mrs?|merge\w*|branch\w*|code|commit\w*|review\w*)\b'), ('kitty', r'\b(kit|hooks?|guard|scripts?)\b'))
KIND_ROLES = {'merge': ['devy'], 'push': ['devy'], 'pipeline': ['opsy'], 'tracker.status': ['devy', 'checky'], 'env.restart': ['kitty']}
LEVEL = {'user': 'user', 'machine': 'machine', 'org': 'org', 'project': 'org', 'kit': 'kit'}


def _day(at):
    return str(at)[:10]


def _t(at):
    return pc._t(at)


# ---- backfill: the owner's turns of the transcripts before capture started (once; a marker row)
def backfill(now=None, dirs=None):
    """Owner turns older than the oldest stored event, within WINDOW_DAYS, from this kit's transcripts (no workflow or headless
    session, no sidechain, no injected text) -> events rows 'b': 1, then one marker row; -> rows added, or None when done before."""
    from bossy.lib import session_history as sh
    now = now or time.time()
    ev = pc.read('events')
    if any('backfill' in (r.get('t') or []) for r in ev):
        return None
    lo, hi, rows = now - WINDOW_DAYS * 86400, min([_t(r.get('at')) for r in ev] or [now]), []
    for d in sh.project_dirs() if dirs is None else dirs:
        for f in sorted(glob.glob(osp.join(glob.escape(d), '*.jsonl'))):
            if osp.getmtime(f) < lo:
                continue
            rows += _turns(f, lo, hi)
    prior = []
    for at, text in sorted(rows):
        r = pc.turn_row(text, prior[-30:])
        r.update(at=at, b=1)
        prior.append(r)
        pc.append('events', r)
    pc.append('events', {'at': _stamp(), 't': ['backfill'], 'b': len(prior)})
    return len(prior)


def _turns(f, lo, hi):
    out, first = [], True
    with open(f, encoding='utf-8', errors='replace') as h:
        for ln in h:
            if '"type":"user"' not in ln or '"tool_result"' in ln or '"isMeta":true' in ln or '"isSidechain":true' in ln or '"isCompactSummary":true' in ln:
                continue
            try:
                j = json.loads(ln)
            except ValueError:
                continue
            c = (j.get('message') or {}).get('content')
            c = ' '.join(x.get('text') or '' for x in c if isinstance(x, dict) and x.get('type') == 'text') if isinstance(c, list) else str(c or '')
            c = re.sub(r'\s+', ' ', c).strip()
            if first and (c.startswith('[Workflow harness') or str(j.get('entrypoint') or '').startswith('sdk')):
                return []   # a workflow step or headless run: an agent's prompt, never the owner's
            first = first and not c
            at = str(j.get('timestamp') or '')
            if c and lo <= _t(at) < hi and not re.search(pc.SKIP, c) and not c.startswith('[Request interrupted'):
                out.append((at, c))
    return out


def _stamp():
    from _kit import paths
    return paths.kit_stamp()


# ---- mine: owner turns -> status-ask and instruction candidates; person events -> practice candidates
def _clean(text):
    """Links, pasted-image markers and ids out: what is left is the owner's words."""
    return ' '.join(re.sub(r'https?://\S+|\[Image #\d+\]|' + pc.IDS, ' ', str(text or '')).split())


def _words(text, generic=()):
    from bossy.lib import outcomes
    return {w for w in outcomes.topic_words(_clean(text)) if not re.fullmatch(COND, w) and len(w) > 2 and w not in generic}


def _roles(text):
    low = str(text).lower()
    return [r for r, rx in ROLES if re.search(rx, low)] or ['bossy']


def _cand(kind, key, text, rows, scope, roles, words=(), when=(), **x):
    days = sorted({_day(r.get('at')) for r in rows})
    return {'kind': kind, 'key': key, 'text': text, 'n': len(rows), 'days': len(days), 'last': days[-1] if days else '', 'scope': scope,
            'roles': roles, 'when': list(when), 'words': sorted(words), 'ev': [str(r.get('at'))[:16] for r in rows[-5:]], **x}


def _enough(rows, least):
    return len(rows) >= least and len({_day(r.get('at')) for r in rows}) >= MIN_DAYS


def mine(now=None, least=None, topic=None):
    """-> candidates (dicts: kind chat | status | person, key, text, n, days, scope, roles, when, words, ev), most evidence first."""
    from bossy.lib import outcomes, util
    now = now or time.time()
    least = int(util.fparam('decide.minMatches')) if least is None else least
    topic = util.fparam('similarity.wordOverlap', None, 'topic') if topic is None else topic
    lo = now - WINDOW_DAYS * 86400
    ev = sorted((r for r in pc.read('events') if _t(r.get('at')) >= lo and 'backfill' not in (r.get('t') or [])), key=lambda r: str(r.get('at')))
    out = []
    st = [r for r in ev if re.search(STATUS, str(r.get('x', '')).lower()) and ('question' in r.get('t', []) or 'repeat-ask' in r.get('t', []))]
    if _enough(st, least):   # the owner keeps asking where things are: the coordinator could say it first
        out.append(_cand('status', 'status:push', 'Post a one-line status per item when it changes, before the owner asks for progress', st, 'user', ['bossy']))
    groups, df, wdays = [], {}, {}
    for r in ev:
        for w in _words(r.get('x')):
            df[w] = df.get(w, 0) + 1
            wdays.setdefault(w, set()).add(_day(r.get('at')))
    ndays = len({_day(r.get('at')) for r in ev})
    generic = {w for w, n in df.items() if len(ev) * GENERIC >= least and n > GENERIC * len(ev) and len(wdays[w]) * 2 > ndays}   # "fix", "check": most days, not one repeated instruction
    for r in ev:
        if not {'correction', 'override', 'instruction'} & set(r.get('t') or []) or r in st:
            continue
        w = _words(r.get('x'), generic)
        if len(w) < 2:
            continue
        g = next((g for g in groups if len(g['w'] & w) >= 2 and outcomes.overlap(g['w'], w) >= topic), None)
        if g:
            g['rows'].append(r)
            g['all'].append(w)
        else:
            groups.append({'w': w, 'rows': [r], 'all': [w]})
    for g in groups:
        if not _enough(g['rows'], least):
            continue
        rows = g['rows']
        cond = {}
        for r in rows:
            for c in set(re.findall(COND, str(r.get('x', '')).lower())):
                cond[c] = cond.get(c, 0) + 1
        when = sorted(c for c, n in cond.items() if n * 2 >= len(rows))
        core = {w for w in g['w'] if sum(w in a for a in g['all']) * 2 >= len(rows)}   # the words most turns share
        rep = min(rows, key=lambda r: len(_clean(r.get('x'))))   # the plainest wording
        out.append(_cand('chat', 'chat:' + ','.join(sorted(core)[:6]), ' '.join(_clean(rep.get('x')).split()[:25]), rows, 'user', _roles(' '.join(r.get('x', '') for r in rows)),
                         core, when, tags=sorted({t for r in rows for t in r.get('t') or []})))
    world = [r for r in pc.read('world') if _t(r.get('at')) >= lo]
    by = {}
    for r in world:
        repo = re.split(r'[!#:]', pc._norm(r.get('id', '')))[0]
        by.setdefault((r.get('k'), repo, r.get('st') or '', bool(r.get('redo'))), []).append(r)
    for (k, repo, st_, redo), rows in by.items():
        if not _enough(rows, least):
            continue
        what = f"{k}{' to ' + st_ if st_ else ''} on {repo or 'its repo'}"
        text = (f'A person redid the kit\'s {what} {len(rows)}x: the kit step is wrong or missing' if redo
                else f'People do {what} by hand {len(rows)}x: the kit could offer it')
        out.append(_cand('person', f'person:{k}:{repo}:{st_}:{int(redo)}', text, rows, 'kit' if redo else 'machine' if k == 'env.restart' else 'org',
                         KIND_ROLES.get(k, ['bossy']), _words(f"{str(k).replace('.', ' ')} {st_} {repo}")))   # observed backing matches the action, not the template
    obs = [(s, _words(s.get('text'))) for s in pc.read('observed') if _t(s.get('at')) >= lo]
    for c in out:   # plan C4: an agent's `learn -Kind observed` backs a candidate, never makes one alone
        hit = [s for s, w in obs if len(set(c['words']) & w) >= 2]   # a template text (status) has no words: never backed
        if hit:
            c.update(obs=len(hit), ev=c['ev'] + [f"{s.get('skill')} saw: {str(s.get('text'))[:100]}" for s in hit[-2:]])
    return sorted(out, key=lambda c: (-c['days'], -c['n']))


# ---- probes: rules vs practice (agrees | differs | too little data)
SEEN_MODE = {'together': 'parallel', 'producer first': 'auto'}   # deploy_schedule.EXPECT read backwards


def probes(targets=None):
    """-> [{probe, target, state, seen, expect, mode, line}]: each deploy target's producer / consumer start shape vs deploy.schedule.mode."""
    from bossy.lib import deploy_schedule as ds, deploys
    if targets is None:
        targets = sorted({str(d.get('target')) for rp in deploys._repos() for d in deploys._ls(rp.get('deploys')) if d.get('target')})
    out = []
    for t in targets:
        try:
            out += [dict(p, probe='deploy shape', target=t) for p in ds.patterns(t)]
        except Exception as e:   # noqa: BLE001 (a host fault: this probe says so, the rest run)
            out.append({'probe': 'deploy shape', 'target': t, 'state': 'too little data', 'line': f'probe failed: {str(e)[:120]}'})
    return out


def probe_cands(pr):
    """A differing probe -> a candidate (scope org, opsy): the setting deploy.schedule.mode when no other target agrees with the mode
    (one key for all targets), else a note on that target's practice."""
    out, agree = [], [p for p in pr if p.get('state') == 'agrees']
    for p in pr:
        val = SEEN_MODE.get(p.get('seen'))
        if p.get('state') != 'differs' or not p.get('seen'):
            continue
        c = {'kind': 'probe', 'n': len(p.get('offsets') or []), 'days': MIN_DAYS, 'scope': 'org', 'roles': ['opsy'], 'when': [], 'words': [],
             'ev': [p.get('line', '')[:160]], 'last': ''}
        if val and val != p.get('mode') and not agree:
            out.append(dict(c, key=f"probe:{p['probe']}:{val}", text=f"Deploys start {p['seen']} in practice: set deploy.schedule.mode {val} (now {p.get('mode')})",
                            setting={'key': 'deploy.schedule.mode', 'value': val}))
        else:
            k = p.get('counts') or {}
            out.append(dict(c, key=f"probe:{p['probe']}:{p['target']}:{p['seen']}", text=f"Deploys to {p['target']} start {p['seen']} in practice "
                            f"({k.get(p['seen'], '?')} of {c['n']}), unlike mode {p.get('mode')}: plan them that way there"))
    return out


# ---- propose: new candidates -> proposed standing rules (gate practice), at most ASK_MAX a day; drift re-opens an applied one
def _known(c, prac, topic):
    from bossy.lib import outcomes
    return any(r.get('key') == c['key'] or (c['kind'] == 'chat' and r.get('kind') == 'chat' and outcomes.overlap(set(r.get('words') or []), set(c['words'])) >= topic)
               for r in prac)


def drift(rules, now=None, topic=None):
    """Applied chat rules that 2+ later owner corrections contradict (their words overlap) -> their ids."""
    from bossy.lib import outcomes, util
    topic = util.fparam('similarity.wordOverlap', None, 'topic') if topic is None else topic
    cor = [r for r in pc.read('events') if 'correction' in (r.get('t') or [])]
    out = []
    for r in rules:
        if r.get('gate') != 'practice' or r.get('status') != 'approved' or r.get('kind') != 'chat':
            continue
        hits = [e for e in cor if str(e.get('at')) > str(r.get('approvedAt')) and outcomes.overlap(set(r.get('words') or []), _words(e.get('x'))) >= topic]
        if len(hits) >= MIN_DAYS:
            out.append(r['id'])
    return out


def propose(cands, now=None, topic=None):
    """-> (ids added, ids re-opened): unknown candidates (any status: a rejected one never comes back) become proposed rules, none when
    a practice rule was proposed today, at most ASK_MAX; drifting applied rules go back to proposed ("still right?")."""
    from _kit import jsonio, paths
    from bossy.lib import outcomes, util
    topic = util.fparam('similarity.wordOverlap', None, 'topic') if topic is None else topic
    today = time.strftime('%Y-%m-%d', time.localtime(now or time.time()))
    f = paths.kit_path('standing-rules', create=True)
    with jsonio.locked(f):
        rules = outcomes.read_standing_rules()
        prac = [r for r in rules if r.get('gate') == 'practice']
        back = drift(rules, now, topic)
        for r in rules:
            if r.get('id') in back:
                r.update(status='proposed', askId='', drift=int(r.get('drift') or 0) + 1, text=re.sub(r'^(Still right\? )?', 'Still right? ', r.get('text', '')))
        added = []
        if not any(_local_day(r.get('proposedAt')) == today for r in prac):
            for c in [c for c in cands if not _known(c, prac, topic)][:ASK_MAX]:
                r = {'id': outcomes._new_name('rule', c['text'], 20), 'status': 'proposed', 'gate': 'practice', 'question': '', 'answer': '', 'text': c['text'],
                     'evidence': c['ev'], 'words': c['words'], 'auto': False, 'proposedAt': _stamp(), 'askId': '', 'src': 'practice',
                     **{k: c[k] for k in ('key', 'kind', 'scope', 'roles', 'when', 'n', 'days') if k in c}, **({'setting': c['setting']} if c.get('setting') else {})}
                rules.append(r)
                prac.append(r)
                added.append(r['id'])
        if added or back:
            outcomes.save_standing_rules(rules)
    return added, back


def _local_day(at):
    t = _t(at)
    return time.strftime('%Y-%m-%d', time.localtime(t)) if t else ''


# ---- apply: an approved practice rule -> a note in its layer (start when every role has room, else find), a probe -> its setting
def _set(key, value, level, decision):
    from _kit import proc
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(KITLIB, 'bossy', 'kitbag.py'), 'settings', 'set', key, str(value), '--level', level]
                     + (['--decision', decision] if decision else []), timeout=120)   # param-ok: hang bound
    return r.code, (r.out or r.err or '').strip().splitlines()[-1:] or ['']


def _room(roles):
    from _kit import notes
    return all(not notes.start([r])[1] for r in roles)


def apply_one(r):
    """-> (applied ref, loaded): the note or setting; loaded = the role's step 0 (start) or note find (find) shows it."""
    from _kit import notes
    if r.get('setting'):
        s = r['setting']
        rc, msg = _set(s['key'], s['value'], LEVEL.get(r.get('scope'), 'org'), r.get('askId', ''))
        return (f"setting {s['key']}={s['value']}" if rc == 0 else f'setting failed: {msg[0][:120]}'), rc == 0
    roles = list(r.get('roles') or ['bossy'])
    load = 'start' if _room(roles) else 'find'   # a role at its start cap: no growth, the note loads on find
    text = re.sub(r'^Still right\? ', '', (f"When {', '.join(r['when'])}: " if r.get('when') else '') + r.get('text', ''))
    why = f"practice {r.get('kind')}: {r.get('n')}x on {r.get('days')} days; owner yes {r.get('askId') or r.get('approvedBy') or ''}".strip()
    level = LEVEL.get(r.get('scope'), 'user')
    kw = dict(roles=roles, kind='decision', load=load, source='owner', why=why)
    rc, msg = notes.save(text, level=level, **kw)
    if rc == 1 and msg.startswith('REFUSED org term'):
        level = 'org'
        rc, msg = notes.save(text, level=level, **kw)
    m = re.match(r'SIMILAR ([\w-]+)/([\w-]+)', msg)
    if m:   # merge into the near note (one fact, one note); a locked one keeps its text and this one is new
        old = notes.get(m.group(2), m.group(1))
        merged = f"{old['body'].split(chr(10))[0].rstrip('.')}; {text}" if old else text
        rc, msg = notes.save(merged, level=level, replaces=m.group(2), **kw)
        if rc:
            rc, msg = notes.save(text, level=level, new=True, **kw)
    m = re.match(r'(?:SAVED|DUPLICATE) ([\w-]+)/([\w-]+)', msg)
    if not m:
        return f'note failed: {msg[:120]}', False
    nid = m.group(2)
    loaded = all(f'[{nid}]' in notes.start_text([x]) for x in roles) if load == 'start' else any(n['id'] == nid for n in notes.find(text))
    return f'{m.group(1)}/{nid} ({load})', loaded


def apply():
    """Applies every approved practice rule not yet applied and retires the note of one the owner rejected on a recheck or revoked
    -> lines; each is claimed under the store lock first (a decide answer and a prep never both apply it); a failed one retries next prep."""
    from _kit import jsonio, notes, paths
    from bossy.lib import outcomes
    f, now = paths.kit_path('standing-rules', create=True), time.time()
    gone = lambda r: r.get('status') in ('rejected', 'revoked') and re.match(r'\w+/[\w-]+ ', str(r.get('applied') or ''))
    with jsonio.locked(f):
        rules = outcomes.read_standing_rules()
        todo = [r for r in rules if r.get('gate') == 'practice' and ((r.get('status') == 'approved' and not r.get('applied')) or gone(r))
                and now - _t(r.get('applying')) > CLAIM_SEC]
        for r in todo:
            r['applying'] = _stamp()
        if todo:
            outcomes.save_standing_rules(rules)
    done = {}
    for r in todo:
        if gone(r):   # "still right?" answered no, or revoked: its note goes (a setting stays: the owner resets it)
            lv, nid = r['applied'].split(' ')[0].split('/')
            notes.retire(nid, f"owner withdrew it ({r['id']} {r['status']})", level=lv, by='owner')
            done[r['id']] = {'applied': '', 'retired': f'{lv}/{nid}'}
            continue
        ref, ok = apply_one(r)
        done[r['id']] = {'applying': ''} if ref.startswith(('note failed', 'setting failed')) else {'applied': ref, 'loaded': ok, 'appliedAt': _stamp(), 'drift': 0}
    if todo:
        with jsonio.locked(f):
            rules = outcomes.read_standing_rules()
            for r in rules:
                if r.get('id') in done:
                    r.update(done[r['id']], applying='')
            outcomes.save_standing_rules(rules)
    return [f"{i}: {d.get('applied') or ('retired ' + d['retired'] if d.get('retired') else 'not applied yet')}" for i, d in done.items()]


# ---- prep: the retro prep step (counts; every candidate goes to the digest's sidecar)
def probe_word(p):
    return f"{p.get('target')} {p.get('state')}"


def prep(dry_run=False, targets=None):
    """-> (count line, detail lines): backfill once, apply approved, mine, probe, propose (not on a dry run)."""
    added_bf = None if dry_run else backfill()
    applied = [] if dry_run else apply()
    cands = mine()
    pr = probes(targets)
    cands += probe_cands(pr)
    new, back = ([], []) if dry_run else propose(cands)
    if not dry_run:   # the dashboard's probe rows (board): written only when they change
        from _kit import jsonio
        keep = ('target', 'state', 'seen', 'expect', 'mode', 'counts', 'offsets')
        jsonio.write_atomic(_probe_file(), jsonio.dumps([{k: p.get(k) for k in keep} for p in pr]))
    from bossy.lib import outcomes
    rules = [r for r in outcomes.read_standing_rules() if r.get('gate') == 'practice']
    st = lambda s: len([r for r in rules if r.get('status') == s])
    ev, wo = pc.read('events'), pc.read('world')
    head = (f"practice: {len(ev)} owner turn(s){f' ({added_bf} backfilled)' if added_bf else ''}, {len(wo)} person event(s); {len(cands)} candidate(s), "
            f"{len(new)} new to the ask, {st('proposed')} proposed, {st('approved')} approved, {st('rejected')} rejected; "
            f"probes {', '.join(probe_word(p) for p in pr) or 'none'}")
    det = ([f"WATCH practice drift {i}: corrected again since it was applied; asked again" for i in back]
           + [f"{c['kind']} {c['n']}x/{c['days']}d [{c['scope']}; {','.join(c['roles'])}{'; when ' + ','.join(c['when']) if c.get('when') else ''}] {c['text']}" for c in cands]
           + [p.get('line', '') for p in pr if p.get('line')] + [f'applied {x}' for x in applied])
    return head, det


# ---- board: the dashboard's "Rules vs practice" rows (no network: the last prep's probes, the standing-rules store)
def _probe_file():
    from _kit import paths
    return osp.join(paths.kit_path('practice', create=True), 'probes.json')


def board():
    """-> [{rule, practice, state}]: each probe of the last prep (agrees | differs | too little data), then each practice rule
    (proposed | approved | applied | drifted | rejected | revoked), differing ones first."""
    from _kit import jsonio
    from bossy.lib import outcomes
    out = []
    pr = jsonio.read_json(_probe_file(), [])
    for p in (x for x in (pr if isinstance(pr, list) else []) if isinstance(x, dict)):   # a garbled file never hides the rule rows
        k = p.get('counts') if isinstance(p.get('counts'), dict) else {}
        n = len(p.get('offsets')) if isinstance(p.get('offsets'), list) else 0
        out.append({'rule': f"{p.get('target')}: deploy.schedule.mode {p.get('mode')} ({p.get('expect')})",
                    'practice': f"{k.get(p.get('seen'), 0)} of {n} start(s) {p.get('seen')}" if p.get('seen') else f'{n} paired start(s)', 'state': p.get('state') or ''})
    for r in outcomes.read_standing_rules():
        if r.get('gate') != 'practice':
            continue
        st = 'drifted' if r.get('drift') and r.get('status') == 'proposed' else 'applied' if r.get('status') == 'approved' and r.get('applied') else r.get('status') or ''
        out.append({'rule': re.sub(r'^Still right\? ', '', str(r.get('text') or '')), 'state': st,
                    'practice': f"{r.get('n')}x on {r.get('days')} day(s)" + (f", corrected {r['drift']}x after it applied" if r.get('drift') else '')})
    first = ('differs', 'drifted', 'proposed')
    return sorted(out, key=lambda x: first.index(x['state']) if x['state'] in first else len(first))


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['--json']):
        print('usage: python -X utf8 practice.py [--json]   (a dry mine: candidates and probes, nothing written)')
        sys.exit(2)
    h, d = prep(dry_run=True)
    print(json.dumps({'head': h, 'lines': d}, ensure_ascii=False, indent=1) if sys.argv[1:] else '\n'.join([h] + d))
