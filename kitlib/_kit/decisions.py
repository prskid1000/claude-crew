"""Decision texts and payloads: bossy decide, ask payloads, task decision rows. Texts render through the
document engine (kitlib/bossy/kitbag_docs.py render, in process; _kit.decisions._doc ran `kitbag.py doc batch`).
Each def names its old function.
Sections: L11 texts · L80 rows
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import datetime, re

from .markdown import letters, md_cell, s_


# ---- texts: choices, request and list texts
def _doc(kind, data):
    """Format-KitDoc (crafty lib/process_gates.py): one formats/<kind>.json text."""
    import os.path as osp, sys
    from .paths import KITLIB
    d = osp.join(KITLIB, 'bossy')
    if d not in sys.path:
        sys.path.append(d)
    import kitbag   # its plugin() binds kitbag's names (KIT_DIR, ...) into kitbag_docs, as devtools.py does
    return kitbag.plugin('docs').render(kind, data, 'markdown')


def choices(options, recommend=''):
    """Get-KitDecisionChoices: "A: <label> — <trade-off>" -> [{key, label, description, recommended}]."""
    out = []
    for o in [options] if isinstance(options, str) else options or []:
        m = re.match(r'^\s*(\w+)\s*[:)]\s*(.*)$', s_(o))
        k, t = (m.group(1), m.group(2)) if m else ('', s_(o))
        p = re.split(r'\s+[—–]\s+', t, maxsplit=1) + ['']
        out.append({'key': k, 'label': p[0].strip(), 'description': p[1].strip(),
                    'recommended': bool(k and re.match(rf'^\s*{re.escape(k)}\b', s_(recommend), re.I))})
    return out


def order(d):
    """Get-KitDecisionOrder: a decision's choices, recommended first (a v1 record holds "A: ..." strings)."""
    ch = []
    for o in d.get('options') or []:
        ch += choices([o], d.get('recommend')) if isinstance(o, str) else [o]
    return [c for c in ch if c.get('recommended')] + [c for c in ch if not c.get('recommended')]


def decision_text(d):
    """Format-KitDecision: formats/decision-request.json (contracts note, the fallback for a CLI with no question tool)."""
    return _doc('decision-request', request_data(d))


def _false(b):
    return b is False or (isinstance(b, str) and b.lower() == 'false') or (type(b) is int and b == 0)


def request_data(d):
    """ConvertTo-KitDecisionRequestData."""
    return {'id': s_(d.get('id')), 'agent': s_(d.get('agent')), 'item': s_(d.get('item')), 'task': s_(d.get('task')),
            'mrs': [s_(x) for x in (d.get('mrs') if isinstance(d.get('mrs'), list) else [d.get('mrs')]) if x], 'question': s_(d.get('question')),
            'fyi': _false(d.get('blocking')), 'recommend': s_(d.get('recommend')),
            'options': [{'key': md_cell(f"{s_(c.get('key'))}{' (recommended)' if c.get('recommended') else ''}"), 'label': md_cell(c.get('label')),
                         'tradeoff': md_cell(c.get('description'))} for c in order(d)]}


def fyi_list(decisions):
    """Format-KitFyiList: numbered so the owner answers "1 A, 2 B"; None when empty."""
    return decision_list(decisions, 'fyi') if decisions else None


def decision_list(decisions, style=''):
    """Format-KitDecisionList: decide list (log) and the FYI list (formats/decision-list.json)."""
    return _doc('decision-list', decision_list_data(decisions, style))


def decision_list_data(decisions, style=''):
    """ConvertTo-KitDecisionListData."""
    out = []
    for n, d in enumerate(decisions or [], 1):
        out.append({'n': n, 'state': s_(d.get('status')).upper(), **{k: s_(d.get(k)) for k in ('id', 'run', 'agent', 'item', 'task', 'question', 'recommend', 'answer', 'rationale')},
                    'options': [{'key': s_(c.get('key')), 'label': s_(c.get('label')), 'recommended': bool(c.get('recommended'))} for c in order(d)]})
    return {'style': style, 'decisions': out}


# ---- rows: task decisions, checklist items, ask payloads
def task_rows(task):
    """Get-KitTaskDecisionRows: one task's decisions: the last publish, the log, live records (newest state wins)."""
    from .jsonio import read_state
    from .log import read_log
    from .paths import kit_path, kit_stamp, task_file
    from .status import read_json_files
    rows, files = {}, read_json_files(kit_path('decisions'))
    for r in (((read_state(task_file(task)) or {}).get('decisions') or {}).get('rows') or []):
        if isinstance(r, dict) and r.get('id'):
            rows[s_(r['id'])] = r
    for d in list(read_log(['decisions-log'], datetime.datetime(2000, 1, 1))) + files:
        if not (d.get('id') and d.get('question')) or d.get('kind') == 'envfix' or (s_(d.get('task')).lower() != s_(task).lower() and s_(d.get('item')).lower() != s_(task).lower()):
            continue
        at = d.get('answeredAt') or d.get('at')
        if isinstance(at, datetime.datetime):
            at = kit_stamp('stored', at)
        rows[s_(d['id'])] = {'id': s_(d['id']), 'at': s_(at), 'question': s_(d.get('ask') or d.get('question')), 'answer': s_(d.get('answer')),
                             'by': s_(d.get('by')), 'status': s_(d.get('status')), 'supersedes': [x for x in (d.get('supersedes') or []) if x]}
    live = {s_(f.get('id')).lower() for f in files}   # a pending row whose record expired unanswered is no open question
    return sorted((r for r in rows.values() if r.get('status') != 'pending' or s_(r.get('id')).lower() in live), key=lambda r: utc_ticks(r.get('at')))


def _dto(at):
    """[datetimeoffset]"$At": aware datetime (no offset: local)."""
    if isinstance(at, datetime.datetime):
        return at if at.tzinfo else at.astimezone()
    t = datetime.datetime.fromisoformat(s_(at).strip().replace('Z', '+00:00'))
    return t if t.tzinfo else t.astimezone()


def utc_ticks(at):
    """Get-KitUtcTicks: .NET UtcTicks of a time (0 when unreadable)."""
    try:
        t = _dto(at).astimezone(datetime.timezone.utc).replace(tzinfo=None)
        dl = t - datetime.datetime(1, 1, 1)
        return (dl.days * 86400 + dl.seconds) * 10 ** 7 + dl.microseconds * 10
    except (ValueError, TypeError, OverflowError):
        return 0


def decision_items(rows, link='', task=''):
    """Format-KitDecisionItems: [{text, done}] (formats/decision-item.json); None when there are none."""
    its = decision_data(rows, link, task)
    if not its:
        return None
    return [{'text': _doc('decision-item', x), 'done': x['state'] != 'open'} for x in its]


def decision_data(rows, link='', task=''):
    """ConvertTo-KitDecisionData: templates.md decisions items (open | answered | superseded by an answer to the same question)."""
    rows = rows or []
    ans = [r for r in rows if r.get('status') == 'answered' and r.get('answer')]
    tk, sup = {s_(r.get('id')): utc_ticks(r.get('at')) for r in ans}, {}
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
        try:
            return _dto(r.get('at')).strftime('%m-%d')
        except (ValueError, TypeError):
            return ''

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
    """ConvertTo-KitAskPayload: blocking decisions as ONE native question call (4 questions, 2-4 options, header <= 12 chars)."""
    ds = [d for d in decisions or [] if len(order(d)) >= 2][:max_]
    qs = []
    for d in ds:
        h = s_(d.get('item')) or 'Decision'
        qs.append({'question': d.get('question'), 'header': h[:12], 'multiSelect': False,
                   'options': [{'label': re.sub(r'^: ', '', f"{s_(c.get('key'))}: {s_(c.get('label'))}{' (Recommended)' if c.get('recommended') else ''}"),
                                'description': c.get('description')} for c in order(d)[:4]]})
    return {'ids': [d.get('id') for d in ds], 'questions': qs}
