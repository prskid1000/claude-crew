"""Supervise report helpers (port of crafty/lib/supervise_report.py): -Brief tables, flags, acks, anomalies and the report
file; board messages; transcript tails and the board's Doing · next; the supervise sweep; status rows. Each def names its PS function.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library). Times: naive local datetimes (_kit.status).
Sections: L18 helpers · L51 report · L131 flags · L245 board messages · L368 inbox · L388 supervise out · L437 tool what ·
  L463 tails · L515 transcripts · L623 doing · L668 sweep · L804 status rows
"""
import contextlib, datetime as dt, fnmatch, importlib, json, os, os.path as osp, re, subprocess, sys

from _kit import config, paths
from _kit import status as kst
from _kit.jsonio import locked, read_json, read_state, read_tracking, write_atomic, write_state
from _kit.markdown import format_doc, md_cell, s_
from _kit.params import add_obs as param_obs, num as pnum
from _kit.status import _ctime, _dt, _mtime, _now, cell, limit_cell
from bossy.lib.supervise_tick import flag_key, sorted_lists   # one home: Get-KitFlagKey / Get-KitSortedLists


# ---- helpers: number text, lists, minutes, optional imports
def _ps(v):
    """A number as text: 4.0 -> '4'."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return s_(v)


def _n1(x):
    return _ps(round(float(x or 0), 1))


def _l(v):
    return v if isinstance(v, list) else [] if v is None else [v]


def _mins(now, v):
    t = _dt(v)
    return (now - t).total_seconds() / 60 if t else None


def _opt(mod, fn):
    with contextlib.suppress(ImportError, AttributeError):
        return getattr(importlib.import_module(mod), fn)
    return None


def lane_text(text):
    """ConvertTo-KitLaneText (lib/wt_pool.py): shown lane names; as given until the wt-pool port has it."""
    fn = _opt('crafty.lib.wt_pool', 'lane_text')   # _kit gap: ConvertTo-KitLaneText
    return fn(text) if fn and text else text


# ---- report: -Brief, no LLM step; pure on d, so fixtures test it
def select_brief_rows(rows, now):
    """Select-KitBriefRows: a FINISHED row shows for supervise.finishedMinutes after it ended."""
    fm, now = pnum('supervise.finishedMinutes'), _now(now)
    return [r for r in rows or [] if r.get('state') != 'FINISHED' or not r.get('ended') or (_mins(now, r['ended']) or 0) <= fm]


def format_report(d):
    """Format-KitReport: formats/supervise-report.json over report_data -> lines."""
    return format_doc('supervise-report', report_data(d)).split('\n')


def report_data(d, full=False, sweep=(), next_=''):
    """ConvertTo-KitReportData: the report's data, cells cut and escaped; full: the report file's whole-cell sections."""
    rank = {'ACT': 0, 'WATCH': 1}
    fl = sorted([f for f in d.get('flags') or [] if f.get('level') != 'INFO'], key=lambda f: rank.get(f.get('level'), -1))
    fl += [{'level': 'INFO', 'what': x, 'action': ''} for x in d.get('info') or []]
    fc = lambda v: cell(limit_cell(v, 80), exact=True) if s_(v).strip() else '—'
    m = d.get('mem') or {}
    rs = sorted(d.get('resources') or [], key=lambda r: -float(r.get('gb') or 0))
    gs = 1 if len(rs) <= 4 else 2 if len(rs) <= 8 else 3
    rc = [[limit_cell(cell(r.get('name'), 9), 24), limit_cell(cell(r.get('by'), 9), 24) if r.get('by') else '', _n1(r['gb']) if r.get('gb') else ''] for r in rs]
    res = [sum((rc[j] if j < len(rc) else ['', '', ''] for j in range(i, i + gs)), []) for i in range(0, len(rc), gs)]
    total, avail = float(m.get('TotalGB') or 0), float(m.get('AvailGB') or 0)
    flags = []
    for f in fl:
        c = flag_cells(f, fill=f.get('level') != 'INFO')
        flags.append({'level': s_(f.get('level')), 'flag': fc(c['kind']), 'who': fc(c['who']), 'age': fc(c['age']), 'problem': fc(c['problem']), 'step': fc(c['action'])})
    o = {'status': kst.status_cells(d.get('rows'), d.get('at'), cap=80), 'used': _n1(total - avail), 'total': _n1(total), 'free': _n1(avail),
         'low': avail < float(d.get('keepFree') or 0), 'keepFree': _ps(d.get('keepFree')), 'flags': flags,
         'resHead': ['Resource', 'Used by', 'RAM'] * gs, 'res': res, 'shells': shell_cells(d.get('shells'))}
    if full:
        rows, dflags = d.get('rows') or [], d.get('flags') or []
        ag = lambda fin: [{'name': md_cell(r.get('name')), 'task': md_cell(r.get('task')), 'doing': md_cell(r.get('doing')), 'next': md_cell(r.get('next')),
                           'state': md_cell(f"{s_(r.get('state'))} {s_(r.get('wait'))}{s_(r.get('done'))}{s_(r.get('stopped'))}")}
                          for r in rows if (r.get('state') == 'FINISHED') == fin]
        o.update(full=True, at=_dt(d.get('at')).strftime('%Y-%m-%d %H:%M'), act=sum(f.get('level') == 'ACT' for f in dflags),
                 watch=sum(f.get('level') == 'WATCH' for f in dflags), live=sum(r.get('state') != 'FINISHED' for r in rows), next=next_,
                 versions=sorted(s_(v) for v in (d.get('versions') or {}).values()), agents=ag(False), finished=ag(True), sweep=[s_(x) for x in sweep or []],
                 allFlags=[{'level': md_cell(f.get('level')), 'flag': md_cell(f.get('what')), 'action': md_cell(f.get('action'))} for f in dflags]
                 + [{'level': 'INFO', 'flag': md_cell(x), 'action': '—'} for x in d.get('info') or [] if x],
                 resFull=[{'name': md_cell(r.get('name')), 'holder': md_cell(r.get('by')), 'gb': md_cell(_ps(r.get('gb')))} for r in d.get('resources') or []],
                 shellsFull=[{k: md_cell(_ps(s.get(k))) for k in ('pid', 'owner', 'age', 'state', 'quiet', 'dir', 'last', 'next')}
                             | {'cmd': md_cell(re.sub(r'\r?\n', r' \\n ', s_(s.get('cmd'))))} for s in d.get('shells') or []])
    return o


def shell_cells(shells):
    """Get-KitShellCells: Get-KitShellSweep rows, problems first, then oldest; cells cut and escaped."""
    cut = lambda t, n: limit_cell(cell(t, exact=True), n) if s_(t).strip() else '—'
    out = []
    for s in sorted([x for x in shells or [] if x], key=lambda x: (x.get('state') == 'running', -float(x.get('age') or 0))):
        age = float(s.get('age') or 0)
        out.append({'shell': cut(s.get('short'), 60), 'owner': cut(s.get('owner'), 40), 'age': f'{_n1(age / 60)} h' if age >= 120 else f"{_ps(s.get('age'))} min",
                    'state': s_(s.get('state')), 'next': cut(s.get('next'), 80)})
    return out


def format_shell_table(shells):
    """Format-KitShellTable: the shell rows as a markdown table (lines; none: [])."""
    c = shell_cells(shells)
    return ['| Shell | Owner | Age | State | Next |', '|---|---|---|---|---|'] + [f"| {x['shell']} | {x['owner']} | {x['age']} | {x['state']} | {x['next']} |" for x in c] if c else []


def anomalies(c, p):
    """Get-KitAnomalies: pure -> {flags: WATCH flags, state: next state}."""
    f, p = [], p or {}
    if p.get('outbox') is not None and (c.get('outbox') or 0) > int(p['outbox']):
        f.append({'level': 'WATCH', 'what': f"SILENT FAILURE: tracker outbox grew to {c.get('outbox')} write(s)", 'action': 'evidence .state/outbox.jsonl: tracker auth / network'})
    if p.get('toolErrors') is not None and (c.get('toolErrors') or 0) > int(p['toolErrors']):
        f.append({'level': 'WATCH', 'what': f"SILENT FAILURE: {c['toolErrors'] - int(p['toolErrors'])} new agent result error(s)", 'action': f"evidence {s_(c.get('errorRun'))} journal"})
    return {'flags': f, 'state': {'outbox': c.get('outbox'), 'toolErrors': c.get('toolErrors')}}


def write_supervise_report(d, sweep=(), next_=''):
    """Write-KitSuperviseReport: supervise -Brief's report file, whole cells, one table per section, shown lane names (K55)."""
    lines = [lane_text(x) for x in format_doc('supervise-report', report_data(d, full=True, sweep=sweep, next_=next_)).split('\n')]
    write_atomic(paths.kit_path('supervise-report', create=True), os.linesep.join(lines) + os.linesep)   # Set-Content: a line end per line


# ---- flags: cells, keys, acks
def flag_cells(f, fill=False):
    """Get-KitFlagCells: no producer kind: an upper-case lead is the kind, an id-like '<subject>:' the who; fill: kind = first word, who = coordinator."""
    kind, problem, who, what = f.get('kind'), f.get('problem'), f.get('who'), s_(f.get('what'))
    m = None if kind else re.match(r'^([A-Z]{3,}(?:[ -](?:[A-Z]{3,}|MR|PR))*):?\s+(.+)$', what)
    if m:
        kind = m.group(1)
        if not problem:
            problem = m.group(2)
            w = None if who else re.match(r'^([^\s:]*\d[^\s:]*):\s+(.+)$', problem)
            if w:
                who, problem = w.group(1), w.group(2)
    if fill and not kind:
        k = re.search(r'[A-Za-z][\w-]*', what)
        kind = k.group(0).upper() if k else kind
    if fill and not s_(who).strip() and f.get('level') in ('ACT', 'WATCH'):
        who = 'coordinator'
    return {'kind': kind, 'who': who, 'age': f.get('age'), 'problem': problem or f.get('what'), 'action': f.get('next') or f.get('action')}


def ack_text(text, no_sort=False):
    """ConvertTo-KitAckText: -Ack text pasted from the -Brief table, normalised (wraps, escapes, counts, shown lane names)."""
    t = s_(lane_text(s_(text))).lower()
    t = t if no_sort else sorted_lists(t)
    return re.sub('[\\s\\\\|…·\'"`]', '', re.sub(r'\b\d+\b', '#', t))


def ack_wholes(flag, no_sort=False):
    """Get-KitAckWholes: the flag's whole line, its cells, its kind + who."""
    c = flag_cells(flag)
    k, w = s_(c['kind']), s_(c['who'])
    out = [ack_text(s_(flag.get('what')), no_sort), ack_text(f"{k} {w} {s_(c['problem'])}", no_sort), ack_text(f'{k} {w}', no_sort) if c['kind'] and c['who'] else '']
    return [x for x in out if x]


def acked(flag, keys):
    """Test-KitAcked: a key matches a whole or (12+ chars) is part of the line or cells; sorted, then as typed."""
    for ns in (False, True):
        c = flag_cells(flag)
        w, cells = ack_text(s_(flag.get('what')), ns), ack_text(f"{s_(c['kind'])} {s_(c['who'])} {s_(c['problem'])}", ns)
        wh = ack_wholes(flag, ns)
        if any(k and (k in wh or (len(k) >= 12 and (k in w or k in cells))) for k in (ack_text(x, ns) for x in keys or [])):
            return True
    return False


def ack_whole(ack):
    """Test-KitAckWhole: a short -Ack is allowed when it is a last-round flag's whole text or its kind + who."""
    s0, a = read_json(paths.kit_path('supervise-state')), ack_text(ack)
    return bool(a and any(f and a in ack_wholes(f) for f in (s0 or {}).get('lastFlags') or [] if isinstance(f, dict)))


def ack_ref(reason):
    """Test-KitAckRef: the reason names a recorded decision id or an MR some task tracks."""
    for m in re.finditer(r'\b(?:(?:dec|envfix)-[a-z0-9]+(?:-[a-z0-9]+)*|d-\d{8,}-[\w-]+)\b', s_(reason)):
        if osp.exists(osp.join(paths.kit_path('decisions'), m.group(0) + '.json')):
            return True
    named = [f"{m.group('r')}!{m.group('n')}" for m in re.finditer(r'(?P<r>[\w.-]+)(?:!|/-/merge_requests/|/pulls?/)(?P<n>\d+)', s_(reason))]
    if not named:
        return False
    tasks = ((read_tracking() or {}).get('tasks') or {}).values()
    return any(mr and s_(mr).split('/')[-1] in named for t in tasks if isinstance(t, dict) for mr in _l(t.get('mrs')))


def select_flags(flags, acks, now):
    """Select-KitFlags: one flag per key; an acknowledged one hides supervise.ackHideHours (ackNeeds: a ref'd ack, ackRefHours)."""
    now, acks = _now(now), acks or {}
    ack_h, ref_h = pnum('supervise.ackHideHours'), pnum('supervise.ackRefHours')
    hours = lambda k: (_mins(now, (acks[k] or {}).get('at')) or float('inf')) / 60
    live = [k for k in acks if hours(k) < ack_h]
    seen, keep, hid = set(), [], 0
    for f in flags or []:
        k = flag_key(f.get('what', ''))
        if k in seen:
            continue
        seen.add(k)
        fk = [x for x in live if ack_ref((acks[x] or {}).get('reason')) and hours(x) < ref_h] if f.get('ackNeeds') else live
        if f.get('level') != 'INFO' and fk and acked(f, fk):
            hid += 1
            continue
        keep.append(f)
    if hid:
        keep.append({'level': 'INFO', 'what': f'{hid} acknowledged flag(s) hidden (supervise -Ack, 24 h)', 'action': 'Nothing to do.'})
    return keep


def add_flag_ack(ack, reason=''):
    """Add-KitFlagAck: store an ack (refs flags: the refs as known) in supervise-state -> the 2-line result text (REFUSED: 1 line)."""
    sf0, k0 = paths.kit_path('supervise-state', create=True), flag_key(ack)
    cut90 = lambda f: s_(f.get('what'))[:90]
    with locked(sf0):
        s0 = read_json(sf0)
        s0 = s0 if isinstance(s0, dict) else {}
        s0['acks'] = s0.get('acks') or {}
        hit = [f for f in s0.get('lastFlags') or [] if isinstance(f, dict) and acked(f, [k0])]
        refs = [r for f in hit for r in _l(f.get('refs')) if r]
        need = [f for f in hit if f.get('ackNeeds')]
        if need and not ack_ref(reason):
            return (f"REFUSED: no fix MR linked ({' · '.join(cut90(f) for f in need)}): link it (the flag's track route / track add), or -Reason naming "
                    'a decision id (d-...) or the fix MR (repo!n): hides 2 h')
        if refs:
            s0['known'] = s0.get('known') or {}
            for r in refs:
                s0['known'][r] = paths.kit_stamp()
        if not hit or any(not [x for x in _l(f.get('refs')) if x] for f in hit):
            s0['acks'][k0] = {'at': paths.kit_stamp(), 'reason': reason}
        write_atomic(sf0, json.dumps(s0, indent=2, ensure_ascii=False))
    head = (f"known from now on (they no longer flag; a new one does): {' · '.join(refs[:5])}{f' +{len(refs) - 5}' if len(refs) > 5 else ''}" if refs
            else f"acknowledged for {'2 h (no fix MR linked)' if need else '24 h'}: {k0}") + (f' ({reason})' if reason else '')
    tail = (f"hides {len(hit)} flag(s) of the last round: {' · '.join(cut90(f) for f in hit)}" if hit
            else 'matches no flag of the last round: check the text (any later flag containing it hides)')
    return f'{head}\n{tail}'


# ---- board messages: one jsonl per agent; unread ones as lines, then marked read; read ones kept a day
LAST_MSG_TO = {'to': ''}   # $script:KitMsgTo: the resolved target of the last send_board_msg


def inbox_file(agent):
    """Get-InboxFile: board/inbox/<agent>.jsonl."""
    return osp.join(paths.kit_path('board', create=True), 'inbox', re.sub(r'[^\w.-]', '_', s_(agent).lower()) + '.jsonl')


def _board_rows(days):
    d, cut = paths.kit_path('board'), dt.datetime.now().timestamp() - days * 86400
    out = []
    for n in os.listdir(d) if osp.isdir(d) else []:
        f = osp.join(d, n)
        if n.lower().endswith('.json') and osp.isfile(f) and osp.getmtime(f) > cut:
            o = read_json(f)
            if isinstance(o, dict):
                out.append(o)
    return out


def msg_target(to):
    """Resolve-KitMsgTarget: an agent with no live row -> the one live row of its run, area and type; else as addressed."""
    rows = [r for r in _board_rows(2) if r.get('agent')]
    if any(s_(r['agent']) == to and r.get('status') != 'left' for r in rows):
        return to
    was = sorted([r for r in rows if s_(r['agent']) == to and r.get('run') and r.get('area')], key=lambda r: s_(r.get('beat')))
    if not was:
        return to
    sig = lambda r: f"{s_(r.get('run'))}|{s_(r.get('area'))}|{s_(r.get('type'))}"
    live = [r for r in rows if r.get('status') != 'left' and s_(r['agent']) != to and sig(r) == sig(was[-1])]
    return s_(live[0]['agent']) if len(live) == 1 else to


def send_board_msg(frm, to, text, kind='note', ref=''):
    """Send-BoardMsg: append one message row to the target's inbox (LAST_MSG_TO['to'] = the resolved target)."""
    asked, to = to, msg_target(to)
    LAST_MSG_TO['to'] = to
    f = inbox_file(to)
    os.makedirs(osp.dirname(f), exist_ok=True)
    row = {'at': paths.kit_stamp(), 'from': frm, 'to': to, 'kind': kind, 'text': text, 'ref': ref, 'read': False}
    if asked != to:
        row['addressed'] = asked
    with locked(f), open(f, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')


def _msg_key(x):
    # ctx_hook.py's key: <at ms>|<from>|<FNV-1a 32 over the text's UTF-16 units>
    h, b = 2166136261, s_(x.get('text')).encode('utf-16-le')
    for i in range(0, len(b), 2):
        h = ((h ^ (b[i] | b[i + 1] << 8)) * 16777619) % 4294967296
    at = _dt(x.get('at'))
    return f"{int(at.astimezone().timestamp() * 1000)}|{s_(x.get('from'))}|{h:08x}"


def read_inbox_new(agent, all_=False):
    """Read-KitInboxNew: the unread messages as lines ('HH:mm from X [kind]: text (ref r)'), then marked read; all_: the read ones too."""
    if not agent:
        return []
    f = inbox_file(agent)
    if not osp.exists(f):
        return []
    pf, out = osp.splitext(f)[0] + '.pushed', []
    with locked(f):
        m = []
        with open(f, encoding='utf-8-sig') as fh:
            for ln in fh:
                with contextlib.suppress(ValueError):
                    o = json.loads(ln)
                    if o:
                        m.append(o)
        new = [x for x in m if all_ or not x.get('read')]
        pk = []
        if not all_ and osp.exists(pf):
            with open(pf, encoding='utf-8-sig') as fh:
                pk = fh.read().splitlines()
            with contextlib.suppress(OSError):
                os.remove(pf)
        for x in new:
            k = ''
            with contextlib.suppress(Exception):
                k = _msg_key(x)
            if pk and k in pk:   # ctx_hook.py already put it in the agent's context
                continue
            kd = f" [{x['kind']}]" if x.get('kind') and x['kind'] != 'note' else ''
            rf = f" (ref {x['ref']})" if x.get('ref') else ''
            out.append(f"{_dt(x.get('at')).strftime('%H:%M')} from {s_(x.get('from'))}{kd}: {s_(x.get('text'))}{rf}")
        cut = dt.datetime.now() - dt.timedelta(days=1)
        if any(not x.get('read') for x in new):
            keep = [dict(x, read=True) for x in m if not x.get('read') or ((_dt(x.get('at')) or cut) > cut)]
            write_atomic(f, '\n'.join(json.dumps(x, ensure_ascii=False, separators=(',', ':')) for x in keep) + '\n')
    return out


def board_agent(agent):
    """Test-KitBoardAgent: the agent has a live board row written within a day."""
    return any(s_(r.get('agent')) == agent and r.get('status') != 'left' for r in _board_rows(1))


def show_verb_inbox(verb_args):
    """Show-KitVerbInbox: the caller's own unread messages on stderr (-Agent when it is KIT_AGENT / CLAUDE_AGENT or neither is set)."""
    args = [s_(a) for a in verb_args or []]
    lo = [a.lower() for a in args]
    if os.environ.get('KIT_NO_INBOX') or '-read' in lo or (lo[:1] and lo[0] in ('release', 'sweep')):
        return
    env_ids = [x for x in (os.environ.get('KIT_AGENT'), os.environ.get('CLAUDE_AGENT')) if s_(x).strip()]
    ai = lo.index('-agent') if '-agent' in lo else -1
    arg_id = args[ai + 1] if 0 <= ai < len(lo) - 1 else ''
    own = []
    for x in ([arg_id] if arg_id and (not env_ids or arg_id.lower() in [e.lower() for e in env_ids]) else []) + env_ids:
        if s_(x).strip() and x not in own:
            own.append(x)
    for o in own:
        if o != os.environ.get('CLAUDE_AGENT') and not board_agent(o):
            continue
        msgs = []
        with contextlib.suppress(Exception):
            msgs = read_inbox_new(o)
        for m in msgs:
            print(f'[inbox] MESSAGE for {o} (do what it says): {m}', file=sys.stderr, flush=True)


# ---- inbox: board messages printed by the gate
def _board(fn):
    for mod in ('_kit.board', 'bossy.lib.board'):
        with contextlib.suppress(ImportError, AttributeError):
            return getattr(importlib.import_module(mod), fn)
    return globals().get(fn)   # this module ports them (board_agent, read_inbox_new)


def show_gate_inbox(owner):
    """Show-KitGateInbox: an agent's new board messages, printed by its gated build."""
    is_agent, inbox = _board('board_agent'), _board('read_inbox_new')
    if not os.environ.get('CLAUDE_AGENT') and not (is_agent and is_agent(owner)):
        return
    msgs = []
    with contextlib.suppress(Exception):
        msgs = list(inbox(owner)) if inbox else []
    for m in msgs:
        print(f'[gate] MESSAGE for {owner} (follow it for this and every later build): {m}', flush=True)


# ---- supervise out: -Brief stdout (supervise.output): html = link, ACT / WATCH / fix lines, counts; chat = tables; both
def format_supervise_out(d, shown, path=''):
    """Format-KitSuperviseOut -> lines: at most supervise.briefLines (every ACT, then WATCH; past it one WATCH line per kind)."""
    o = s_(config.setting('supervise.output', 'html')).strip().lower() if path else 'chat'
    o = o if o in ('chat', 'both') else 'html'
    out = format_report(shown) if o != 'html' else []
    if o == 'chat':
        return out
    dl = _opt('bossy.lib.supervise_resources', 'dash_link')   # _kit gap: Get-KitDashLink (the served dashboard): none -> ''
    lk = lambda f: s_(dl(f)) if dl else ''
    flags = d.get('flags') or []
    out.append(f"report: {lk(path)} (updated {_dt(d.get('at')).strftime('%H:%M')}) · detail: {lk('supervise-report.json')}")
    one = lambda v: re.sub(r'\s+', ' ', s_(v)).strip()

    def ln(f):
        c = flag_cells(f)
        act = f' -> {one(c["action"])}' if s_(c['action']).strip() else ''
        return f"{s_(f.get('level'))} · {' · '.join(one(x) for x in (c['kind'], c['who'], c['problem']) if s_(x).strip())}{act}"
    acts = [f for f in flags if f.get('level') == 'ACT']
    ws = [f for f in flags if f.get('level') == 'WATCH']
    fx = [re.sub(r'^auto-fixed:\s*', '', s_(f.get('what')), flags=re.I) for f in flags if f.get('level') == 'INFO' and s_(f.get('what')).lower().startswith('auto-fixed:')]
    with contextlib.suppress(Exception):
        param_obs('supervise.briefLines', 2 + int(bool(fx)) + len(acts) + len(ws))   # the lines this brief needs uncut
    out += [ln(f) for f in acts]
    room = int(pnum('supervise.briefLines')) - 2 - int(bool(fx)) - len(acts)
    if len(ws) <= room:
        out += [ln(f) for f in ws]
    else:
        gs = {}
        for f in ws:
            gs.setdefault(s_(flag_cells(f)['kind']), []).append(f)
        gs = list(gs.values())
        for n, g in enumerate(gs):
            if n >= max(1, room) - 1 and n < len(gs) - 1:
                out.append(f'WATCH · {sum(len(x) for x in gs[n:])} more in {len(gs) - n} kind(s): the report')
                break
            wh = []
            for f in g[1:]:
                w = flag_cells(f)['who']
                if w and w not in wh:
                    wh.append(w)
            out.append(ln(g[0]) + (f" (+{len(g) - 1} more{': ' + ', '.join(s_(w) for w in wh) if wh else ''})" if len(g) > 1 else ''))
    if fx:
        out.append(f"FIXED · {' · '.join(fx)}")
    out += [f"INFO · {s_(f.get('what'))} -> {s_(f.get('action'))}" for f in flags if s_(f.get('kind')).lower() == 'model override']
    out.append(f"{sum(r.get('state') != 'FINISHED' for r in d.get('rows') or [])} agent(s) active · {len(acts)} ACT · {len(ws)} WATCH")
    return out


# ---- tool what: what a tool call works on (board "Doing")
def _pt(p):
    ps = [x for x in re.split(r'[\\/]', str(p)) if x]
    return f"{ps[-1]} · {'/'.join(ps[:-1][-2:])}" if len(ps) > 1 else str(p)


def tool_what(u):
    """Get-KitToolWhat: its description, else a file + folder tail, a workflow / skill name, a search pattern, the command (masked, 160)."""
    from _kit.log import mask
    i, n = (u or {}).get('input') or {}, (u or {}).get('name') or ''
    if str(i.get('description') or '').strip():
        w = str(i['description'])
    elif i.get('file_path') or i.get('notebook_path'):
        w = f"{n} {_pt(str(i.get('file_path') or '') + str(i.get('notebook_path') or ''))}"
    elif i.get('scriptPath'):
        w = f"{n} {osp.splitext(osp.basename(str(i['scriptPath'])))[0]}"
    elif i.get('skill'):
        w = f"{n} {i['skill']}"
    elif i.get('pattern'):
        w = f"{n} {i['pattern']}" + (f" in {_pt(i['path'])}" if i.get('path') else '')
    else:
        w = str(i.get('command') or '')
    w = mask(re.sub(r'\s+', ' ', w).strip())   # masked before the cut: a command can hold a secret
    return w[:159] + '…' if len(w) > 160 else w


# ---- tails: a transcript's parsed tail, cached per file by size + write time (claude only)
_TAILS = {'cache': None, 'dirty': False}


def tail_cached(kind, f):
    """Get-KitTailCached -> the transcript adapter's last dict | None."""
    from _kit import adapters
    if kind != 'claude' or not f:
        return adapters.invoke('transcript', kind, 'last', {'file': f}) if f else None
    if _TAILS['cache'] is None:
        c = read_json(paths.kit_path('transcript-tails'))
        _TAILS['cache'] = c if isinstance(c, dict) else {}
    if not osp.isfile(f):
        return None
    full = osp.abspath(f)
    st = os.stat(full)
    sig = f'{st.st_size}|{int(st.st_mtime * 10 ** 7) + 621355968000000000}'
    c = _TAILS['cache'].get(full)
    if c and str(c.get('sig')) == sig:
        import datetime as dt
        s = {'file': full, 'at': dt.datetime.fromtimestamp(st.st_mtime), 'tool': str(c.get('tool') or ''), 'what': str(c.get('what') or ''),
             'say': str(c.get('say') or ''), 'ended': bool(c.get('ended')), 'killed': False, 'version': str(c.get('version') or ''), 'outs': list(c.get('outs') or [])}
        for o in s['outs']:
            if osp.exists(o) and dt.datetime.fromtimestamp(osp.getmtime(o)) > s['at']:
                s['at'] = dt.datetime.fromtimestamp(osp.getmtime(o))
        return s
    s = adapters.invoke('transcript', 'claude', 'last', {'file': f})
    if not s:
        return None
    _TAILS['cache'][full] = {'sig': sig, 'tool': s.get('tool'), 'what': s.get('what'), 'say': s.get('say'), 'ended': bool(s.get('ended')),
                             'version': s.get('version'), 'outs': list(s.get('outs') or []), 'seen': paths.kit_stamp()}
    _TAILS['dirty'] = True
    return s


def save_tail_cache():
    """Save-KitTailCache: a day unseen or a gone file dropped; written only when changed."""
    if not _TAILS['dirty'] or _TAILS['cache'] is None:
        return
    import datetime as dt
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    for k in list(_TAILS['cache']):
        seen = None
        with contextlib.suppress(Exception):
            seen = dt.datetime.fromisoformat(str(_TAILS['cache'][k].get('seen')).replace('Z', '+00:00'))
        if not seen or seen < old or not osp.exists(k):
            _TAILS['cache'].pop(k)
    with contextlib.suppress(Exception):
        write_atomic(paths.kit_path('transcript-tails', create=True), json.dumps(_TAILS['cache'], separators=(',', ':')))
        _TAILS['dirty'] = False


# ---- transcripts: which transcript holds a join line (board rows without one)
_JOIN_RX = re.compile(r'\(pass -Session (\S+) to beat', re.I)
_TX_SESS, _PERSIST = {}, {}


class _ISet(set):
    """HashSet OrdinalIgnoreCase: members stored and looked up lower-case."""
    def add(self, x):
        super().add(s_(x).lower())

    def __contains__(self, x):
        return super().__contains__(s_(x).lower())


def _text(f):
    try:
        with open(f, encoding='utf-8', errors='replace') as fh:
            return fh.read()
    except OSError:
        return ''


def _tail_lines(f, n=2):
    # Get-Content -Tail: read back from the end until n line ends
    try:
        with open(f, 'rb') as fh:
            fh.seek(0, 2)
            end = pos = fh.tell()
            buf = b''
            while pos > 0 and buf.rstrip(b'\r\n').count(b'\n') < n:
                pos = max(0, pos - 65536)
                fh.seek(pos)
                buf = fh.read(end - pos)
        return buf.decode('utf-8', 'replace').splitlines()[-n:]
    except OSError:
        return []


def find_transcript(marker, filter_='*.jsonl', root=''):
    """Find-KitTranscript: the newest transcript (24 h; this session's first) holding the marker -> path | None."""
    from _kit import adapters
    root = root or ((adapters.invoke('transcript', 'claude', 'root') or {}).get('dir') or '')
    sid, cut, fs = os.environ.get('CLAUDE_CODE_SESSION_ID', ''), dt.datetime.now().timestamp() - 86400, []
    for d, _, names in os.walk(root) if root and osp.isdir(root) else []:
        fs += [osp.join(d, n) for n in names if fnmatch.fnmatch(n.lower(), filter_.lower()) and osp.getmtime(osp.join(d, n)) > cut]
    for f in sorted(fs, key=lambda p: (not sid or sid.lower() not in p.lower(), -osp.getmtime(p))):
        if transcript_marker(f, marker):
            return f
    return None


def transcript_marker(file, marker):
    """Test-KitTranscriptMarker: the marker in the transcript, or (a join line) in a persisted tool output it names."""
    m = re.match(r'^\(pass -Session (\S+) to beat$', marker, re.I)
    if m:
        return m.group(1) in transcript_sessions(file)
    return marker.lower() in _text(file).lower()


def find_caller_session(verb='board leave', rows=None):
    """Find-KitCallerSession: a bare board verb's caller = this session's one transcript (2 min) whose tail runs verb -> its board row's session."""
    from _kit import adapters
    r = adapters.invoke('transcript', 'claude', 'root') or {}
    sid = os.environ.get('CLAUDE_CODE_SESSION_ID', '')
    if not r.get('dir') or not sid:
        return None
    rows = kst.read_json_files(paths.kit_path('board')) if rows is None else rows
    sd, since = osp.join(r['dir'], sid), dt.datetime.now().timestamp() - 120
    cand = [sd + '.jsonl'] + [osp.join(d, n) for d, _, ns in os.walk(osp.join(sd, 'subagents')) for n in ns if fnmatch.fnmatch(n.lower(), 'agent-*.jsonl')]
    tx = [f for f in cand if osp.isfile(f) and osp.getmtime(f) > since and verb.lower() in ' '.join(_tail_lines(f)).lower()]
    if len(tx) != 1:   # none, or two callers at once: never guess
        return None
    named = transcript_sessions(tx[0])   # one read, not one per board row
    hit = [x for x in rows if not x.get('takenOverBy') and x.get('session') and (s_(x.get('transcript')).lower() == tx[0].lower() or x['session'] in named)]
    return hit[0]['session'] if len(hit) == 1 else None


def transcript_sessions(file):
    """Get-KitTranscriptSessions: every session a transcript's join lines name (its text + the persisted outputs it names); memo per file + size + time."""
    try:
        st = os.stat(file)
        mk = f'{file}|{st.st_size}|{st.st_mtime_ns}'
    except OSError:
        mk = f'{file}||'
    if mk in _TX_SESS:
        return _TX_SESS[mk]
    s, text = _ISet(), _text(file)
    for x in _JOIN_RX.findall(text):
        s.add(x)
    m = re.match(r'^(.*?)[\\/]subagents[\\/]', file)
    trd = osp.join(m.group(1) if m else re.sub(r'\.jsonl$', '', file, flags=re.I), 'tool-results')
    if osp.isdir(trd):
        low, cut = text.lower(), dt.datetime.now().timestamp() - 86400
        for n in os.listdir(trd):
            p = osp.join(trd, n)
            if not n.lower().endswith('.txt') or not osp.isfile(p) or osp.getmtime(p) <= cut:
                continue
            k = f'{p}|{osp.getmtime(p)}'
            if k not in _PERSIST:   # each persisted output read once
                _PERSIST[k] = _JOIN_RX.findall(_text(p))
            new = [x for x in _PERSIST[k] if x not in s]
            if new and (f'tool-results\\\\{n}'.lower() in low or f'tool-results/{n}'.lower() in low):
                for x in new:
                    s.add(x)
    _TX_SESS[mk] = s
    return s


# ---- doing: the board's Doing · next (no agent reports it)
def format_doing(t, step_now=''):
    """Format-KitDoing: '<phase / checkpoint step> · <what now>' (the newest tool call's description or file, else its text)."""
    t = t or {}
    tool, what, say = s_(t.get('tool')), s_(t.get('what')), s_(t.get('say'))
    now0 = (what if what.startswith(f'{tool} ') else f'{tool}: {what}') if what else f'{tool}: {say}' if say else tool
    return ' · '.join(x for x in (s_(step_now), now0) if x.strip())


def checkpoint_now(agent, run=''):
    """Get-KitCheckpointNow: the agent's checkpoint of this run -> {step (last step, round, item, short evidence), next} | None."""
    from _kit.log import mask
    c = None
    with contextlib.suppress(Exception):
        c = read_state(paths.checkpoint_file(agent, run))
    steps = _l((c or {}).get('steps'))
    if not c or not steps or (run and s_(c.get('run')) != run) or c.get('done'):
        return None
    last = steps[-1]
    rd = sum(s_(x.get('step')) == s_(last.get('step')) for x in steps if isinstance(x, dict))
    ev = s_(last.get('evidence'))
    parts = [s_(last.get('step')) + (f' round {rd}' if rd > 1 else ''), s_(last.get('item')), ev if len(ev) <= 40 else '']
    return {'step': mask(' · '.join(x for x in parts if x.strip())), 'next': mask(s_(c.get('next')))}


_PHASES = {}


def next_phase(script, phase):
    """Get-KitNextPhase: the phase after phase in the workflow script's meta.phases titles (read once per process) | None."""
    if not script or not phase:
        return None
    if script not in _PHASES:
        pf = script if osp.exists(script) else osp.join(paths.KIT_DIR, 'workflows', osp.basename(script))
        try:
            with open(pf, encoding='utf-8') as fh:
                head = '\n'.join(fh.readline().rstrip('\r\n') for _ in range(40))
            _PHASES[script] = re.findall(r"(?m)^\s*\{\s*title: '([^']+)'", head)
        except OSError:
            _PHASES[script] = []
    ps = _PHASES[script]
    i = ps.index(phase) if phase in ps else -1
    return ps[i + 1] if 0 <= i < len(ps) - 1 else None


# ---- sweep: sections by learned cost, starved first, promotion always; slow calls in the background
def new_sweep(deadline, state):
    """New-KitSweep: the sweep context; a section runs when its cost fits the time left (supervise.sectionMinutes caps its cadence)."""
    sw = state.get('sweep') if isinstance(state.get('sweep'), dict) else {}
    cost = sw.get('cost') if isinstance(sw.get('cost'), dict) and sw.get('v') == 2 else {}   # v2: costs exclude ungated work
    for k in [k for k in cost if re.match(r'^\S+\.ps1(\s+\S+){3}', k)]:   # old per-job keys in a saved state  # ref-ok: reads keys the old entries wrote
        cost.pop(k)
    every = {'cleanup': 30, 'deploy checks': 10, 'stale layers': 15, 'outcomes': 30, 'repo sync': pnum('sync.everyMinutes')}   # one-shot sections only
    cf = config.setting('supervise.sectionMinutes', None)
    for k, v in (cf.items() if isinstance(cf, dict) else []):
        with contextlib.suppress(TypeError, ValueError):
            every[k] = float(v)
    return {'deadline': _dt(deadline), 'cost': cost, 'starved': [x for x in _l(sw.get('starved')) if x], 'last': sw.get('last') if isinstance(sw.get('last'), dict) else {},
            'every': every, 'always': ['tracker checks'], 'ran': {}, 'cur': None, 't': None, 'skipped': [], 'timedOut': []}


def _charge(sw, now):
    if sw['cur']:
        sw['ran'][sw['cur']] = float(sw['ran'].get(sw['cur']) or 0) + (now - sw['t']).total_seconds()


def start_sweep_phase(sw, name, now=None):
    """Start-KitSweepPhase: an ungated phase (~name): reported, never charged to the prior section."""
    now = _now(now)
    _charge(sw, now)
    sw['cur'], sw['t'] = f'~{name}', now


def sweep_ok(sw, name, now=None):
    """Test-KitSweep: True when the section runs now (always · starved: up to 10 s past the deadline · else its cost + starved reserve fits)."""
    now = _now(now)
    _charge(sw, now)
    sw['cur'] = None
    if name not in sw['ran'] and sw['last'].get(name) and (_mins(now, sw['last'][name]) or 0) < float(sw['every'].get(name) or 0):
        return False
    left = (sw['deadline'] - now).total_seconds()
    hold = min(0.5 * left, sum(float(sw['cost'].get(x) or 0) for x in sw['starved'] if x != name and x not in sw['ran']))   # starved reserve at most half
    c = float(sw['cost'].get(name) or 0)
    go = True if name in sw['always'] else (left + 10 >= min(c, 5)) if name in sw['starved'] else (left > 0 and left >= c + hold)
    if go:
        sw['cur'], sw['t'] = name, now
    elif name not in sw['skipped']:
        sw['skipped'].append(name)
    return go


def complete_sweep(sw, state, now=None):
    """Complete-KitSweep: stores costs (EWMA 0.3) and the starved list, logs calls sweep -> the 'slowest: ...' line."""
    now = _now(now)
    _charge(sw, now)
    sw['cur'] = None
    for n in [k for k in sw['ran'] if not k.startswith('~')]:
        c = sw['cost'].get(n)
        sw['cost'][n] = round(0.7 * float(c) + 0.3 * sw['ran'][n] if c is not None else sw['ran'][n], 2)
        if sw['every'].get(n):
            sw['last'][n] = paths.kit_stamp('stored', now.astimezone(dt.timezone.utc))
    state['sweep'] = {'v': 2, 'cost': sw['cost'], 'last': sw['last'], 'starved': [x for x in sw['skipped'] if x not in sw['ran']]}
    by = sorted(sw['ran'].items(), key=lambda kv: -kv[1])
    from _kit.log import write_log
    write_log('calls', 'sweep', {'secs': {k: round(v, 1) for k, v in by if v >= 0.5}, 'skipped': state['sweep']['starved'], 'timedOut': list(sw['timedOut'])})
    return f"slowest: {', '.join(f'{k} {v:.1f} s' for k, v in by[:5])}"   # ~ = ungated phase


def _entry_argv(script, a):
    """A kit entry's command line: through this python."""
    from _kit.proc import python_exe
    return [python_exe(), '-X', 'utf8', script, *a]


def sweep_call(sw, name, script, a, background=False, job='', detached=False):
    """Invoke-KitSweepCall: inline within the time left; background over half of it, or detached: last finished result now -> lines."""
    from _kit.proc import run_exe
    left, c = max(5, int((sw['deadline'] - dt.datetime.now()).total_seconds())), sw['cost'].get(name)
    if not detached and (not background or c is None or float(c) <= left / 2):
        t0 = dt.datetime.now()
        argv = _entry_argv(script, [s_(x) for x in a or []])
        r = run_exe(argv[0], argv[1:], timeout=left)
        s, to = (dt.datetime.now() - t0).total_seconds(), bool(getattr(r, 'timed_out', False))
        sw['cost'][name] = round(max(2 * s, float(c or 0)) if to else 0.7 * float(c) + 0.3 * s if c is not None else s, 2)   # cut short: at least 2x what it got
        if to:
            sw['timedOut'].append(name)
        return [x for x in re.split(r'\r?\n', s_(getattr(r, 'out', ''))) if x]

    def on_sec(s):
        sw['cost'][name] = round(0.7 * float(sw['cost'].get(name) or 0) + 0.3 * s, 2)
    return list(background_call(job or name, script, a, on_sec, float(c or 0)))


def sweep_mode(a):
    """Get-KitSweepMode: detached = last result now, a fresh run behind; background = inline under half the time left; else inline."""
    v = ' '.join(s_(x) for x in (a or [])[:2]).lower()
    if v in ('deploy plan', 'deployed -mrs', 'deploy intest', 'budget -usage', 'report -run', 'tracker statuses', 'scope', 'wt pool'):
        return 'detached'
    return 'background' if v in ('track run', 'budget -run') else 'inline'


def background_call(name, script, a, on_seconds=None, cost=0.0):
    """Invoke-KitBackground: the last finished result's lines (+ WATCH lines: hung past max(10 x cost, 30 min) = stopped, failed); a fresh run started."""
    from _kit.proc import kill_tree, pid_alive, pid_start
    sl = paths.slug(name)
    if len(sl) > 100:   # stay within MAX_PATH
        sl = sl[:80] + '-' + paths.hash_text(sl, 'SHA1')[:12]
    base = osp.join(paths.kit_path('background', create=True), sl)
    out = []
    with locked(base + '.json'):
        run = read_json(base + '.json')
        run = run if isinstance(run, dict) else None
        busy = bool(run and pid_alive(run.get('pid'), run.get('start') or None))
        age = _mins(dt.datetime.now(), (run or {}).get('at')) or 0
        if busy and age > max(30.0, 10 * cost / 60):
            kill_tree(int(run['pid']))   # the launcher, its job and the job's children
            busy, out = False, [f'WATCH background {name} hung {int(age)} min: stopped, started again']
        elif run and not busy and not osp.exists(base + '.out'):
            out = [f'WATCH background {name} ended without output (launch failed): started again']
        elif run and not busy:
            rd = lambda p: [x for x in _text(p).splitlines() if x] if osp.exists(p) else []
            out, er = rd(base + '.out'), rd(base + '.err')
            if not out and er:
                out = [f'WATCH background {name} failed: {er[0]}']
            if not run.get('read') and on_seconds:
                on_seconds((dt.datetime.fromtimestamp(osp.getmtime(base + '.out')) - _dt(run.get('at'))).total_seconds())
            run['read'] = True
            write_atomic(base + '.json', json.dumps(run, separators=(',', ':')))
        if not busy:
            for x in ('.out', '.err'):
                with contextlib.suppress(OSError):
                    os.remove(base + x)
            # _kit gap: Start-Process -RedirectStandardOutput/-Error (os_.start_detached has one log): own files, no inherited stdout
            with open(base + '.out', 'wb') as fo, open(base + '.err', 'wb') as fe:
                fl = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
                p = subprocess.Popen(_entry_argv(script, [s_(x) for x in a or []]), stdin=subprocess.DEVNULL,
                                     stdout=fo, stderr=fe, creationflags=fl, start_new_session=os.name != 'nt', close_fds=True)
            write_atomic(base + '.json', json.dumps({'pid': p.pid, 'start': pid_start(p.pid), 'at': paths.kit_stamp()}, separators=(',', ':')))
    return out


# ---- status rows: one row per board agent, workflow run and uncovered running step (supervise, board show)
TX_VERSIONS = {}    # $script:KitTxVersions: transcript versions seen by the last status_rows
STATUS_WAITS = []   # _kit gap: Get-KitStatusWait* (adapter wait hooks: build gate, phone lanes): callables -> [{agent, why, at, next}]


def _tok(n):
    n = float(n or 0)
    return f'{_n1(n / 1e6)}M' if n >= 1e6 else f'{int(n / 1e3 + 0.5)}k'


def _first(xs):
    return next((x for x in xs if x), None)


def _meta_type(tf):
    o = read_json(re.sub(r'\.jsonl$', '.meta.json', tf))
    return s_(o.get('agentType')) if isinstance(o, dict) else ''


def status_rows(now=None, session=''):
    """Get-KitStatusRows: board entries, workflow runs (2 h after last write, 48 h unfinished), running steps no entry covers -> rows (set_status_state)."""
    from _kit.gate import gpu_state
    from _kit.leases import holder_alive, pause_at, pause_covers
    now, stuck, rows = _now(now), pnum('supervise.stuckMinutes'), []
    TX_VERSIONS.clear()
    progress_at = _opt('crafty.lib.wt_pool', 'agent_progress_at')   # _kit gap: Get-KitAgentProgressAt (lib/wt_pool.py): none -> the step's start

    def last(tool, file):
        t = tail_cached(kst.transcript_kind(tool), file) if file else None
        if t and t.get('version'):
            TX_VERSIONS[s_(t['version']).split(' ')[0]] = t['version']
        return t
    latest = lambda ts: max([d for d in (_dt(x) for x in ts) if d], default=None)
    outcome = lambda st: s_((((st or {}).get('result') or {}) if isinstance((st or {}).get('result'), dict) else {}).get('summary')) or 'done'
    err_of = lambda st: ((st or {}).get('result') or {}).get('error') if isinstance((st or {}).get('result'), dict) else None
    waits = {}

    def put(k, why, at, nx):
        waits.setdefault(k, {'why': why, 'at': at, 'next': nx})
    for d in [x for x in kst.read_json_files(paths.kit_path('decisions')) if x.get('status') == 'pending']:
        e = d.get('kind') == 'envfix'
        put(f"{s_(d.get('run'))}/{s_(d.get('agent'))}", f"{'env fix' if e else 'decision'} {s_(d.get('id'))}", d.get('at'),
            f"{'coordinator fixes the env' if e else 'owner answers'}, then decide answer -Id {s_(d.get('id'))}")
    for g in _l((gpu_state() or {}).get('waiting')):
        put(f"/{s_(g.get('holder'))}", f"GPU, held by {s_(g.get('heldBy'))}", g.get('at'), 'the GPU frees')
    for h in STATUS_WAITS:
        for w in h() or []:
            put(f"/{s_(w.get('agent'))}", w.get('why'), w.get('at'), w.get('next'))
    pauses = [p for p in kst.read_json_files(paths.kit_path('pauses')) if p.get('state') == 'paused']

    def wait_of(run, names):
        for n in names:
            for k in (f'{run}/{n}', f'/{n}'):
                if waits.get(k):
                    return waits[k]
        p = _first(p for p in pauses if run and pause_covers(p, run))
        return {'why': f"owner pause: {s_(p.get('reason'))}", 'at': p.get('at'), 'next': f'bossy.py resume -Run {run}'} if p else None
    # a board transcript in a workflow folder maps its folder id to the run
    recent = [e for e in kst.read_json_files(paths.kit_path('board'), '*.json', 6)
              if not e.get('takenOverBy') and _mins(now, e.get('beat')) is not None and _mins(now, e['beat']) / 60 < (2 if e.get('status') == 'left' else 6)]
    run_of = {}
    for e in recent:
        m = re.search(r'[\\/]workflows[\\/]([^\\/]+)[\\/]agent-', s_(e.get('transcript')), re.I)
        if m and e.get('run'):
            run_of[m.group(1)] = e['run']
    launch = kst.read_json_files(paths.kit_path('launches'))
    steps, any_run, run_steps = {}, {}, []
    wf_idle, wf_nostep = pnum('supervise.workflowIdleMinutes'), pnum('supervise.workflowNoStepMinutes')
    for w in kst.recent_workflow_dirs(session):   # oldest first: a relaunch's steps win
        j, wn = osp.join(w, 'journal.jsonl'), osp.basename(w)
        if not osp.isfile(j):
            continue
        ev = []
        for ln in _text(j).splitlines():
            with contextlib.suppress(ValueError):
                ev.append(json.loads(ln))
        ev = [x for x in ev if isinstance(x, dict)]
        jt = _mtime(j)
        rec = kst.workflow_records(w, ev, launch)
        lr = [x for x in rec if x.get('runId') or x.get('wfDir')]
        started = [x for x in ev if x.get('type') == 'started']
        res = {x.get('agentId'): x for x in ev if x.get('type') == 'result'}
        running = kst.journal_running(started, list(res))
        seen = [jt]
        paused = any(x.get('paused') and not x.get('completed') for x in rec)
        idle = _mins(now, jt) or 0
        fin = not paused and (any(x.get('type') in ('finished', 'completed', 'done') for x in ev) or any(x.get('completed') for x in rec)
                              or (bool(started) and not running and idle >= wf_idle) or (not started and idle >= wf_nostep))
        gone = kst.workflow_stop(w, rec) if not fin else None
        live = not fin and not gone   # ended runs have no running steps
        if idle / 60 >= (48 if live else 2):
            continue
        run = _first([x.get('run') for x in lr] + [run_of.get(wn), wn])
        if not lr:
            lr = [x for x in rec + [l for l in launch if l.get('run') == run and l.get('cap')] if x]   # its self record: script, tokens spent, cap
        script0 = s_(_first(x.get('script') for x in lr))
        for s in started:
            r0 = res.get(s.get('agentId'))
            st = {'label': s_(s.get('label')), 'run': run, 'result': r0.get('result') if r0 else None, 'tf': osp.join(w, f"agent-{s_(s.get('agentId'))}.jsonl"),
                  'tx': None, 'covered': False, 'jt': jt, 'phase': s_(s.get('phase')), 'script': script0}
            if live and any(s is x for x in running):
                st['tx'] = last('claude', st['tf'])
                seen.append((st['tx'] or {}).get('at'))
                run_steps.append(st)
                st['created'], st['type'] = _ctime(st['tf']), _meta_type(st['tf'])
                for n in kst.label_names(st['label']):   # one running step of a name: its agent, whatever run it joined the board under
                    any_run[n] = False if n in any_run and any_run[n] is not st else st
            for n in kst.label_names(st['label']):   # latest step wins, running first; ?/ = run name unknown
                for k in [f'{run}/{n}'] + ([f'?/{n}'] if s_(run).lower().startswith('wf_') else []):
                    if not ((steps.get(k) or {}).get('tx') and not st['tx']):
                        steps[k] = st
        errs = sum(1 for x in res.values() if isinstance(x.get('result'), dict) and x['result'].get('error'))
        spent, cap = _first(x.get('spent') for x in lr), _first(x.get('cap') for x in lr)
        rs_now = [x for x in run_steps if x['tf'].startswith(w)]
        cw = [x for x in (wait_of(run, kst.label_names(y['label'])) for y in rs_now) if x]   # every running step waits = the run waits
        ph_now = []
        for x in rs_now:
            if x['phase'] and x['phase'] not in ph_now:
                ph_now.append(x['phase'])
        if paused:
            wp = {'why': 'owner pause', 'at': pause_at([x.get('paused') for x in lr]), 'next': f'bossy.py resume -Run {run}'}
        elif not running:
            wp = wait_of(run, [])
        elif len(cw) == len(running):
            wp = {'why': f"{s_(cw[0]['why'])}{f', {len(cw)} steps' if len(cw) > 1 else ''}", 'at': sorted((x['at'] for x in cw), key=s_)[0], 'next': cw[0]['next']}
        else:
            wp = None
        wp = wp or {}
        prev = _first(r for r in rows if r.get('name') == f'{run} (workflow)')   # one row per run: never a live one by an ended one
        if prev:
            if int(prev.get('left') or 0) and not live:
                continue
            rows.remove(prev)
        leaf = s_(_first(osp.basename(s_(x.get('script'))) for x in lr if x.get('script')))
        tk = f" · {_tok(spent)} tokens{f' of {_tok(cap)}' if cap else ''}" if spent else ''
        nx = None
        if live and ph_now:
            np = next_phase(s_(_first(x['script'] for x in rs_now)), ph_now[-1])
            nx = f'next: {np}' if np else None
        rows.append(kst.set_status_state({
            'name': f'{run} (workflow)', 'run': run, 'left': len(running) if live else 0, 'task': f'{leaf} {wn} · steps {len(res)}/{len(started)}{tk}',
            'stopped': gone, 'done': f"{len(res)}/{len(started)} steps{f', {errs} error(s)' if errs else ''}" if fin else None,
            'wait': wp.get('why'), 'waitAt': wp.get('at'), 'waitNext': wp.get('next'), 'last': latest(seen), 'started': _ctime(w), 'ended': jt,
            'doing': ' · '.join(x for x in (', '.join(ph_now), ', '.join(x['label'] for x in rs_now)) if x) if live and rs_now else None, 'next': nx}, now, stuck))
    # a running step of the same name is that agent now
    trk = (read_tracking() or {}).get('tasks') or {}
    tx_cache, by_tx = {}, {}
    tx_left, tx_retry = pnum('supervise.transcriptLeftMinutes'), pnum('supervise.transcriptRetryMinutes')
    ge = lambda a, b: bool(_dt(a) and _dt(b) and _dt(a) >= _dt(b))
    lt = lambda a, b: bool(_dt(a) and _dt(b) and _dt(a) < _dt(b))

    def tx_of(e):
        # an Agent-tool subagent: the transcript with its join line, kept; a left one: one scan after it left; a miss: retry after transcriptRetryMinutes
        left, try_ = e.get('status') == 'left', e.get('txTry')
        if (e.get('transcript') or not e.get('session') or (left and ((try_ and ge(try_, e.get('beat'))) or (_mins(now, e.get('beat') or e.get('joined')) or 0) > tx_left))
                or (try_ and (_mins(now, try_) or 0) < tx_retry and not (left and lt(try_, e.get('beat'))))):
            return s_(e.get('transcript'))
        k, mk, joined = kst.transcript_kind(e.get('tool')), f"(pass -Session {s_(e.get('session'))} to beat", _dt(e.get('joined'))
        if k not in tx_cache:
            tx_cache[k] = kst.live_transcripts(now, 360, k)
        find = lambda fs: _first(f for f in fs if joined and _mtime(f) and _mtime(f) >= joined and transcript_marker(f, mk))
        hit = find(tx_cache[k])
        if not hit and k == 'claude':   # a workflow agent that joined by hand: its step transcript
            if 'wf' not in tx_cache:
                tx_cache['wf'] = [osp.join(d, n) for d in kst.recent_workflow_dirs() for n in sorted(os.listdir(d)) if fnmatch.fnmatch(n.lower(), 'agent-*.jsonl')]
            hit = find(tx_cache['wf'])
        with contextlib.suppress(Exception), locked(e['file']):
            x = read_state(e['file'])
            if x:
                if hit:
                    x['transcript'] = hit
                else:
                    x['txTry'] = paths.kit_stamp('stored', now.astimezone(dt.timezone.utc))
                write_state(e['file'], x)
        return hit
    groups = {}
    for e in recent:
        groups.setdefault(f"{s_(e.get('run'))}/{s_(e.get('agent'))}", []).append(e)
    latest_e = [sorted(g, key=lambda x: _dt(x.get('joined')) or dt.datetime.min)[-1] for g in groups.values()]   # a re-join replaces its older entry
    for e in sorted(latest_e, key=lambda x: not x.get('type')):   # typed first
        agent, run, left = s_(e.get('agent')), e.get('run'), e.get('status') == 'left'
        joined, beat = _dt(e.get('joined')), _dt(e.get('beat'))
        one = dt.timedelta(minutes=1)
        sq = steps.get(f'?/{agent}')
        st = _first([steps.get(f'{s_(run)}/{agent}'), sq if sq and (sq['tx'] or ge(sq['jt'], joined)) else None])   # an unnamed run's ended step never matches a newer entry
        sa = any_run.get(agent)
        same = bool(sa and not left and sa.get('type') and sa['type'] == e.get('type') and sa.get('created') and joined)
        if not st and same and not e.get('crashed') and joined >= sa['created'] - one:
            st = sa   # testy testers join under the run folder, the launch is select-<target>
        sup = sa if not st and same and joined < sa['created'] - one and beat and beat <= sa['created'] + one else None   # an older attempt (a retest): superseded
        m = re.match(r'^(?P<b>.+)-\d+$', agent)
        ar = re.sub(r'^area-', '', s_(e.get('area') or (m.group('b') if m else agent)), flags=re.I)
        sr = _first([steps.get(f'{s_(run)}/{ar}'), steps.get(f'{s_(run)}/area-{ar}')]) if not (st or sup) and not left and ar else None   # N3: the area's running step
        if sr and sr['tx'] and sr.get('created'):
            if joined and joined < sr['created'] - one and beat and beat <= sr['created'] + one:
                sup = sr
            else:
                st = sr
        dup_of = None   # a quiet "<agent>-<n>" row whose run's base agent beats: a stale pre-pause copy, never STUCK
        if not st and not left and m and (_mins(now, e.get('beat')) or 0) >= stuck:
            bn = m.group('b')
            if any(r.get('agent') == bn and r.get('run') == run and r.get('status') != 'left' and (_mins(now, r.get('beat')) or 0) < stuck for r in recent):
                dup_of = bn
        if st:
            st['covered'] = True
        on = bool(st and st['tx'])
        if st and st['tf'] and st is not sr and not e.get('transcript') and e.get('file') and not left:   # board spend, lease grace and shell owners read it
            with contextlib.suppress(Exception), locked(e['file']):
                x = read_state(e['file'])
                if x and not x.get('transcript'):
                    x['transcript'] = st['tf']
                    write_state(e['file'], x)
        crash = e.get('crashed') if e.get('crashed') and (left or not (beat and lt(e['crashed'], beat))) else None   # a beat after the mark: it lives
        if on:
            t = st['tx']
        else:
            tx = tx_of(e)
            t = last(e.get('tool'), tx or (st['tf'] if st else None))
        t = t or {}
        if e.get('paused') and not on:
            w = {'why': 'owner pause', 'at': e['paused'], 'next': f'bossy.py resume -Run {s_(run)}'}
        else:
            w = wait_of(run, [agent])
        if not w and re.match(r'^wait', s_(e.get('status')), re.I) and (_mins(now, e.get('beat')) or 0) < stuck:
            w = {'why': s_(e.get('status')), 'at': e.get('beat'), 'next': ''}   # its own words while it beats
        w = w or {}
        tn = None
        for i in re.split(r'[,\s]+', s_(e.get('items'))):
            o = trk.get(i) if i and trk else None
            if o and not o.get('done'):
                held = f" (held: {o['holdPromotion']})" if o.get('holdPromotion') else ''
                tn = f"track {i}: {len(_l(o.get('mrs')))} MR(s) until promoted{held}"
                break
        ck = checkpoint_now(agent, s_(run)) if not left else None
        ph = st['phase'] if on else ''
        np_on = next_phase(st['script'], st['phase']) if on else None
        dup_key = f"{agent}|{s_(t.get('file'))}"
        twin = by_tx.get(dup_key) if t.get('file') else None
        if twin:   # joined twice: one row, live wins
            if not re.match(r'^(FIN|STOP)', s_(twin.get('state')), re.I) or left:
                continue
            rows.remove(twin)
        if crash and not on:
            stopped = 'crashed'
        elif sup or dup_of:
            stopped = None
        elif not left and holder_alive(e) is False:
            stopped = 'session gone'
        elif err_of(st):
            stopped = f'error: {err_of(st)}'
        else:
            stopped = 'killed' if t.get('killed') else None
        if on:
            done = ''
        elif sup:
            done = f"superseded by {sup['label']}"
        elif dup_of:
            done = f'stale duplicate of {dup_of} (it beats)'
        elif e.get('handoffBrief'):
            done = 'handoff'
        elif (left and not e.get('paused')) or (st and st.get('result') and joined and st['jt'] and joined <= st['jt']):
            done = outcome(st)
        else:
            done = 'turn complete' if t.get('ended') else None
        cc = e.get('ctxCheck') if isinstance(e.get('ctxCheck'), dict) else None
        budget = None
        if e.get('handoff'):
            by = f" ({e['capBy']})" if e.get('capBy') else ''
            cx = f" · context check {s_(cc.get('decision'))} at {_tok(cc.get('ctx'))}" if cc else ''
            budget = f"handoff at {_tok(e['handoff'])}{by}{cx}"
        status = s_(e.get('status'))
        if e.get('handoffBrief'):
            nxt = f"a fresh {s_(e.get('type'))} from {osp.basename(s_(e['handoffBrief']))}"
        elif tn:
            nxt = tn
        elif status.lower() not in ('working', 'left'):
            nxt = status
        elif ck and ck['next'] and ck['next'] != 'none':
            nxt = f"next: {ck['next']}"
        else:
            nxt = f'next: {np_on}' if np_on else None
        prog = progress_at(e, st) if progress_at else (st or {}).get('created')
        rows.append(kst.set_status_state({
            'name': f"{agent} ({s_(e.get('type'))})", 'area': e.get('area'), 'run': run, 'session': e.get('session'), 'tx': t.get('file'),
            'task': ' · '.join(x for x in (st['label'] if on else '', s_(e.get('items')), s_(run)) if x), 'stopped': stopped, 'done': done,
            'wait': w.get('why'), 'waitAt': w.get('at'), 'waitNext': w.get('next'), 'last': latest([e.get('beat'), t.get('at'), prog]),
            'doing': format_doing(t, ' · '.join(x for x in (ph, (ck or {}).get('step')) if x)), 'started': e.get('joined'), 'ended': crash or e.get('beat'),
            'budget': budget, 'next': nxt}, now, stuck))
        by_tx[dup_key] = rows[-1]
    for st in [x for x in run_steps if not x['covered']]:
        w = wait_of(st['run'], kst.label_names(st['label'])) or {}
        ty, np = _meta_type(st['tf']), next_phase(st['script'], st['phase'])
        rows.append(kst.set_status_state({
            'name': f"{st['label'].split(':', 1)[-1].split('@')[0]} ({ty or 'step'})", 'run': st['run'], 'task': f"{st['label']} · {s_(st['run'])}",
            'wait': w.get('why'), 'waitAt': w.get('at'), 'waitNext': w.get('next'), 'last': st['tx']['at'] if st['tx'] else st['jt'],
            'doing': format_doing(st['tx'], st['phase']), 'started': _ctime(st['tf']), 'next': f'next: {np}' if np else ''}, now, stuck))
    save_tail_cache()
    return rows
