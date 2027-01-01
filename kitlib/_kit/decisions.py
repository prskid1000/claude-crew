"""Decision texts and payloads: bossy decide, ask payloads, task decision rows. Texts render through the
document engine (_kit/docs.py render, in process).
Each def names its old function.
Sections: L12-73 texts · L76-120 caller · L123-224 rows
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime, re

from .clock import net_ticks, parse
from .markdown import letters, md_cell, s_


# ---- texts: choices, request and list texts
def _doc(kind, data):
    """one formats/<kind>.json text."""
    from .docs import render
    return render(kind, data, 'markdown')


def choices(options, recommend=''):
    """Parse decision choices ('A: <label> — <trade-off>') into [{key, label, description, recommended}]."""
    out = []
    for o in [options] if isinstance(options, str) else options or []:
        m = re.match(r'^\s*(\w+)\s*[:)]\s*(.*)$', s_(o))
        k, t = (m.group(1), m.group(2)) if m else ('', s_(o))
        p = re.split(r'\s+[—–]\s+', t, maxsplit=1) + ['']
        out.append({'key': k, 'label': p[0].strip(), 'description': p[1].strip(),
                    'recommended': bool(k and re.match(rf'^\s*{re.escape(k)}\b', s_(recommend), re.I))})
    return out


def order(d):
    """Return ordered decision choices with recommended choice first (handling v1 string entries)."""
    ch = []
    for o in d.get('options') or []:
        ch += choices([o], d.get('recommend')) if isinstance(o, str) else [o]
    return [c for c in ch if c.get('recommended')] + [c for c in ch if not c.get('recommended')]


def decision_text(d):
    """formats/decision-request.json (contracts note, the fallback for a CLI with no question tool)."""
    return _doc('decision-request', request_data(d))


def _false(b):
    return b is False or (isinstance(b, str) and b.lower() == 'false') or (type(b) is int and b == 0)


def request_data(d):
    """the data formats/decision-request.json renders for one ask."""
    return {'id': s_(d.get('id')), 'agent': s_(d.get('agent')), 'item': s_(d.get('item')), 'task': s_(d.get('task')),
            'mrs': [s_(x) for x in (d.get('mrs') if isinstance(d.get('mrs'), list) else [d.get('mrs')]) if x], 'question': s_(d.get('question')),
            'fyi': _false(d.get('blocking')), 'recommend': s_(d.get('recommend')),
            'options': [{'key': md_cell(f"{s_(c.get('key'))}{' (recommended)' if c.get('recommended') else ''}"), 'label': md_cell(c.get('label')),
                         'tradeoff': md_cell(c.get('description'))} for c in order(d)]}


def fyi_list(decisions):
    """numbered so the owner answers "1 A, 2 B"; None when empty."""
    return decision_list(decisions, 'fyi') if decisions else None


def decision_list(decisions, style=''):
    """decide list (log) and the FYI list (formats/decision-list.json)."""
    return _doc('decision-list', decision_list_data(decisions, style))


def decision_list_data(decisions, style=''):
    """the data formats/decision-list.json renders: one numbered row per decision."""
    out = []
    for n, d in enumerate(decisions or [], 1):
        out.append({'n': n, 'state': s_(d.get('status')).upper(), **{k: s_(d.get(k)) for k in ('id', 'run', 'agent', 'item', 'task', 'question', 'recommend', 'answer', 'rationale')},
                    'options': [{'key': s_(c.get('key')), 'label': s_(c.get('label')), 'recommended': bool(c.get('recommended'))} for c in order(d)]})
    return {'style': style, 'decisions': out}


# ---- caller: who runs a decide verb, and whether a record is a written-down answer
def caller():
    """{session, agent} of the tool call that runs this, read from the transcript the guard names in it (guard.caller_export): agent '' = the
    main session, session 'unknown' = the guard named none (a person's own shell, a dashboard, a script started by a script)."""
    import os
    p = os.environ.get('KIT_TRANSCRIPT', '').replace('\\', '/')
    m = re.search(r'([^/]+)/subagents/(?:[^/]+/)*(agent-[^/]+)\.jsonl$', p) or re.search(r'([^/]+)()\.jsonl$', p)
    return {'session': m[1], 'agent': m[2]} if m else {'session': 'unknown', 'agent': ''}


def crew_why(verb):
    """'' or why this call may not write down a person's word: a crew agent runs it (kit review 2026-12-30: any agent could record the owner's yes)."""
    if not (a := caller()['agent']):
        return ''
    return (f"REFUSED {verb}: {a} is a crew agent; a person's word is written down by the main session, which heard it. Need one: decide ask, or "
            'board msg -To coordinator with the words and where they were said; it passes you the id')


def _last_line(d, kit=None, whole=False):
    """The newest answered / withdrawn line of d's id in the decisions log ({}: none)."""
    from .jsonio import read_jsonl
    from .paths import kit_path
    at = parse(d.get('answeredAt'), naive=True)
    since = {'since': (at - datetime.timedelta(days=1)).astimezone()} if at and not whole else {}
    return next((l for l in reversed(list(read_jsonl(kit_path('decisions-log', kit=kit), contains=s_(d.get('id')) or None, **since))) if l.get('id') == d.get('id') and l.get('event') in ('answered', 'withdrawn')), {})


def logged_answer(d, kit=None):
    """The answer the log holds for d's id ('' : none): what the person said when the file was changed by hand."""
    return str(_last_line(d, kit, whole=True).get('answer') or '')


def unlogged(d, kit=None):
    """True: no decide verb wrote this answer (every one of them logs it), so the file was made or changed by hand; the newest line of its id counts,
    so a withdrawn yes stays withdrawn. kit: the clone whose log it is (a kit worktree has its own)."""
    from .log import mask
    same = ('answer', 'item', 'gate', 'by', 'mrs', 'answeredAt', 'ask', 'question', 'options', 'files', 'source', 'branches', 'task', 'kind', 'list', 'commit', 'supersedes', 'noGate')   # what was asked too: a yes for one file is none for another
    want = mask({k: d.get(k) for k in same})
    last = _last_line(d, kit)
    return last.get('event') != 'answered' or any((last.get(k) or None) not in (want[k] or None, d.get(k) or None) for k in same)   # an older line was masked by older rules


def no_word(d, kit=None):
    """True: this answer is no person's word, whoever its by names: a fixer's ENV-FIX note, or a file no verb wrote."""
    return d.get('kind') == 'envfix' or unlogged(d, kit)


# ---- rows: decision records, task decisions, checklist items, ask payloads
def records(d=None, bad=None):
    """The decision records (<state>/decisions/*.json, or folder d), oldest write first; a broken file skipped (its path added to the list bad)."""
    import os
    import os.path as osp
    from .jsonio import read_json
    from .paths import file_ticks, kit_path
    d = d or kit_path('decisions')
    fs = sorted((osp.join(d, f) for f in os.listdir(d) if f.endswith('.json')), key=lambda f: file_ticks(f) or 0) if osp.isdir(d) else []   # removed since the listing: 0
    got = [(f, read_json(f)) for f in fs]
    if bad is not None:
        bad += [f for f, o in got if not isinstance(o, dict) and osp.exists(f) and not isinstance(read_json(f), dict)]   # read again: it was being written
    return [o for _, o in got if isinstance(o, dict)]


def task_rows(task):
    """Collect live and logged decision rows for task_id (newest state wins)."""
    from .jsonio import read_state
    from .log import ALL, read_log
    from .paths import kit_stamp, task_file
    rows, files = {}, records()
    for r in (((read_state(task_file(task)) or {}).get('decisions') or {}).get('rows') or []):
        if isinstance(r, dict) and r.get('id'):
            rows[s_(r['id'])] = r
    for d in list(read_log(['decisions-log'], ALL)) + files:
        if not (d.get('id') and d.get('question')) or d.get('kind') == 'envfix' or (s_(d.get('task')).lower() != s_(task).lower() and s_(d.get('item')).lower() != s_(task).lower()):
            continue
        at = d.get('answeredAt') or d.get('at')
        if isinstance(at, datetime.datetime):
            at = kit_stamp('stored', at)
        rows[s_(d['id'])] = {'id': s_(d['id']), 'at': s_(at), 'question': s_(d.get('ask') or d.get('question')), 'answer': s_(d.get('answer')),
                             'by': s_(d.get('by')), 'status': s_(d.get('status')), 'supersedes': [x for x in (d.get('supersedes') or []) if x]}
    live = {s_(f.get('id')).lower() for f in files}   # a pending row whose record expired unanswered is no open question
    return sorted((r for r in rows.values() if r.get('status') != 'pending' or s_(r.get('id')).lower() in live), key=lambda r: net_ticks(r.get('at')))


def decision_items(rows, link='', task=''):
    """[{text, done}] (formats/decision-item.json); None when there are none."""
    its = decision_data(rows, link, task)
    if not its:
        return None
    return [{'text': _doc('decision-item', x), 'done': x['state'] != 'open'} for x in its]


def decision_data(rows, link='', task=''):
    """templates.md decisions items (open | answered | superseded by an answer to the same question)."""
    rows = rows or []
    ans = [r for r in rows if r.get('status') == 'answered' and r.get('answer')]
    tk, sup = {s_(r.get('id')): net_ticks(r.get('at')) for r in ans}, {}
    for r in ans:
        ids = {s_(x).lower() for x in (r.get('supersedes') or [])}
        ids |= {m.group(1).lower() for m in re.finditer(r'(?i)\bsupersedes\s+((?:dec|envfix)-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{14}-[\w-]+)', s_(r.get('answer')))}
        for o in ans:
            if tk[s_(o.get('id'))] < tk[s_(r.get('id'))] and (s_(o.get('id')).lower() in ids or letters(o.get('question')) == letters(r.get('question'))):
                sup[s_(o.get('id'))] = r.get('id')
    tails = [s_(r.get('id')).split('-')[-1].lower() for r in rows]
    dup = {t for t in tails if tails.count(t) > 1}

    def sid(i):
        m = re.match(r'^(?:dec|envfix)-(.+)$', s_(i), re.I)
        if m:
            return m.group(1)
        p = s_(i).split('-')
        return '-'.join(p[-2:]) if p[-1].lower() in dup else p[-1]

    def day(r):
        t = parse(r.get('at'))
        return t.strftime('%m-%d') if t else ''

    def q(r):
        t = re.sub(r'\s*\(' + re.escape(s_(task)) + r'\)', '', s_(r.get('question')), flags=re.I).strip()
        m = re.match(r'^(.{4,}?\?)(\s|$)', t)
        return m.group(1) if m else t

    def a(r):
        t = re.sub(r'\s*\([\w ]+,? \d{4}-\d\d-\d\d(?: \d\d:\d\d)?\)', '', s_(r.get('answer')), flags=re.I)
        return re.sub(r'\([\w ]+,? \d{4}-\d\d-\d\d(?: \d\d:\d\d)?;\s*', '(', t, flags=re.I).strip()

    out = []
    for r in rows:
        if not (r.get('status') == 'pending' or (r.get('status') == 'answered' and r.get('answer'))):
            continue
        f, hop = sup.get(s_(r.get('id'))), 0
        while s_(f) in sup and hop < 20:
            f, hop = sup[s_(f)], hop + 1
        out.append({'id': s_(sid(r.get('id'))), 'question': q(r), 'state': 'open' if r.get('status') == 'pending' else 'superseded' if f else 'answered',
                    'day': day(r), 'newer': s_(sid(f)) if f else '', 'answer': a(r), 'by': s_(r.get('by')) or 'owner'})
    if link:
        out.append({'state': 'plan', 'link': link})
    return out


def ask_payload(decisions, max_=4):
    """blocking decisions as ONE native question call (4 questions, 2-4 options, header <= 12 chars)."""
    ds = [d for d in decisions or [] if len(order(d)) >= 2 and not d.get('units')][:max_]   # units: the crash ask, bossy.py start -Ask prints it
    qs = []
    for d in ds:
        h = s_(d.get('item')) or 'Decision'
        qs.append({'question': d.get('question'), 'header': h[:12], 'multiSelect': False,
                   'options': [{'label': re.sub(r'^: ', '', f"{s_(c.get('key'))}: {s_(c.get('label'))}{' (Recommended)' if c.get('recommended') else ''}"),
                                'description': c.get('description')} for c in order(d)[:4]]})
    return {'ids': [d.get('id') for d in ds], 'questions': qs}
