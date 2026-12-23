"""units: an agent that works from its work record (_kit.work.TYPES): it takes the unit when it joins the board and gets its place printed; what a
cut left (last words, files read or edited, messages) comes from the ended agent's transcript once, at the takeover.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); take raises work.Held: another agent has the unit.
Sections: L21-85 transcript · L88-240 facts · L243-340 take · L343-413 place · L416-467 go on"""
import html, json, os, re
import os.path as osp

from _kit import clock, decisions, jsonio, log, paths, proc, work
from bossy.lib import util

CHARS = 8000   # printed at a join: about 2,000 tokens
ORDER = 3500   # characters of the order the record keeps; a longer one: its transcript has the rest
FILES = 20
TOLD = 1500   # characters kept of one message; an older one prints 400
RESULT = 3500   # characters kept of a subagent's result; the rest: its transcript
FACTS = 4000   # printed of what the ended agent had started, beside CHARS
OLDER = '(older ones)'
START = '(started by its unit key)'


# ---- transcript: what the ended agent was told, touched and said
def _texts(m):
    c = m.get('content')
    return [c] if isinstance(c, str) else [str(x.get('text') or '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text']


def _said(r):
    """A person's or the coordinator's words in a user row: no hook text, tool result, command or reminder."""
    if r.get('type') != 'user' or r.get('isMeta'):
        return ''
    t = '\n'.join(_texts(r.get('message') or {}))
    t = re.sub(r'(?s)<system-reminder>.*?</system-reminder>|<(command-\w+|skill-format|local-command\w*)>.*?</\1>', '', t).strip()
    return '' if t.startswith(('<task-notification', '[Request interrupted', 'KIT STOP')) else t


def _touch(files, f, a, b, edited=False):
    """Note a read (lines a to b, 0: to its end) or an edit of f, newest last; an edit names no lines: the range read before it stays."""
    old = files.pop(f, None)
    files[f] = [*(old[:2] if old and edited else [a, b]), bool(old and old[2]) or edited]


def _shell_reads(cmd):
    """[(file, first line, last line)] a shell command reads with `sed -n a,bp` or `cat`: a bypass-mode agent reads code this way."""
    cd = re.search(r'(?:^|[;&]\s*)cd +["\']?([^\s;&"\']+)', cmd)
    hits = [(m[3], int(m[1]), int(m[2])) for m in re.finditer(r"\bsed -n +['\"]?(\d+),(\d+)p['\"]? +([^\s;|&<>]+)", cmd)] + [(m[1], 1, 0) for m in re.finditer(r'(?:^|[;&]\s*)cat +([^\s;|&<>-][^\s;|&<>]*)', cmd)]
    path = lambda f: f if re.match(r'[A-Za-z]:|/', f) or not cd else f'{cd[1].rstrip("/")}/{f}'
    return [(path(f.strip('"\'').replace('\\', '/')), a, b) for f, a, b in hits]


def digest(tx):
    """{order, told, files, last, ran, agents, jobs} of a transcript; {} when it cannot be read. files: path -> [first line, last line, edited], newest last;
    agents: the subagents it started; jobs: its background commands with no end told."""
    out, use = {'order': '', 'told': [], 'files': {}, 'last': '', 'ran': [], 'agents': {}, 'jobs': {}}, {}
    if not tx or not osp.isfile(tx):
        return {}
    for r in jsonio.read_jsonl(tx):
        if t := _said(r):
            if out['order']:
                out['told'].append((str(r.get('timestamp') or ''), t))
            elif m := re.search(r'Work unit \S+#\d+-[0-9a-f]{8}\. First call: [^\n]*? next step\.', t):   # a start line: its order is in the record, words added to it are new
                out['order'] = START
                rest = (t[:m.start()] + t[m.end():]).strip()
                out['told'] += [(str(r.get('timestamp') or ''), rest)] if rest else []
            else:
                out['order'] = t
        _follow(r, use, out['agents'], out['jobs'])
        if r.get('type') != 'assistant':
            continue
        m = r.get('message') or {}
        out['last'] = next((t.strip() for t in reversed(_texts(m)) if t.strip()), '') or out['last']
        for x in m.get('content') if isinstance(m.get('content'), list) else []:
            i = x.get('input') if isinstance(x, dict) and x.get('type') == 'tool_use' else None
            if not isinstance(i, dict):
                continue
            use[x.get('id')] = (x.get('name'), i)
            f = str(i.get('file_path') or '').replace('\\', '/')
            if f and x.get('name') in ('Read', 'Edit', 'Write'):
                a, n = (int(i.get(k)) if str(i.get(k)).isdigit() else v for k, v in (('offset', 1), ('limit', 0)))
                _touch(out['files'], f, a, a + n - 1 if n else 0, x['name'] != 'Read')
            elif i.get('command'):
                for f, a, b in _shell_reads(str(i['command'])):
                    _touch(out['files'], f, a, b)
                out['ran'].append(log.redact(str(i['command']).replace('\n', ' '))[:200])
    out['ran'] = out['ran'][-2:]
    return out


# ---- facts: what the ended agent had started, for the one that goes on
AGAIN = re.compile(r'kit_tests\.py|\bpytest\b|\b(?:mvn|gradle|npm|npx|node|tsc|eslint|ruff)\b|\blint\b|py_compile|\bsleep\b|\b(?:wake|land|decide|pipes|tracker) wait\b|--impact|\bgit (?:-C \S+ )?(?:status|log|diff|fetch|show)\b|\bwt commit\b')
ASK = re.compile(r'\b(?:deploy\w*|merge(?!-base)|push|rollback|roll-back|promote|restart|migrat\w*|publish|finalize|ssh|scp|kubectl|helm|terraform)\b|\bland (?!wait|status)\w|\bwt land\b|-X ?(?:POST|PUT|PATCH|DELETE)\b', re.I)


def _notes(r):
    """The task notifications of a transcript row: [(task id, summary, result)]; one that a tool result only quotes is none."""
    a = r.get('attachment') or {}
    t = '\n'.join(_texts(r.get('message') or {})) if r.get('type') == 'user' else str(a.get('prompt') or '') if a.get('type') == 'queued_command' else ''
    out = []
    for n in re.findall(r'(?s)<task-notification>(.*?)</task-notification>', t):
        g = lambda k: html.unescape((re.search(rf'(?s)<{k}>(.*)</{k}>', n) or ['', ''])[1])
        out.append((g('task-id'), g('summary'), g('result')))
    return out


def _follow(r, use, agents, jobs):
    """Keep what a row says of the subagents and background commands (use: tool call id -> (tool, input)): started, result, ended."""
    at, c = str(r.get('timestamp') or ''), (r.get('message') or {}).get('content')
    for x in c if isinstance(c, list) and r.get('type') == 'user' else []:
        name, i = use.get(x.get('tool_use_id'), ('', {})) if isinstance(x, dict) and x.get('type') == 'tool_result' else ('', {})
        t = '\n'.join(_texts({'content': x.get('content')})) if name else ''
        if name == 'Agent':
            m = re.search(r'agentId: (\w+)', t)
            agents[m[1] if m else x['tool_use_id']] = {'what': f"{i.get('subagent_type') or 'agent'} \"{str(i.get('description') or '')[:80]}\"", 'at': at, 'result': '' if t.startswith('Async agent launched') else t}
        elif name == 'TaskStop':
            jobs.pop(str(i.get('task_id') or i.get('shell_id') or ''), None)
        elif name == 'Bash' and (m := re.search(r'(?s)background (?:with ID: |\(ID: )(\w+).*?written to: (.+?\.output)', t)):
            jobs[m[1]] = {'cmd': str(i.get('command') or '').replace('\n', ' '), 'at': at, 'out': m[2].replace('\\', '/')}
    for k, summary, result in _notes(r):
        jobs.pop(k, None)
        if k in agents and 'waiting on its own background work' not in summary:
            agents[k].update(result=result, at=at)


def _last_words(tx):
    """(time, text) of a subagent's last message when its turn has ended, else ('', '')."""
    out = ('', '')
    for r in jsonio.read_jsonl(tx) if osp.isfile(tx) else []:
        if r.get('type') == 'assistant':
            m = r.get('message') or {}
            out = (str(r.get('timestamp') or ''), '\n'.join(_texts(m)).strip()) if m.get('stop_reason') == 'end_turn' else ('', '')
    return out


def _started(rec, dig, tx):
    """The record's subagents (newest 3) and background commands with no end seen (newest 4), masked before they are cut: those of the ended agent after those told before."""
    agents, jobs = {**(rec.get('agents') or {})}, {k: v for k, v in (rec.get('jobs') or {}).items() if not _ended(v['out'])}
    for k, a in (dig.get('agents') or {}).items():
        t = osp.join(osp.dirname(tx), f'agent-{k}.jsonl').replace('\\', '/')
        if not a['result'] and (late := _last_words(t))[1]:   # it ended after the cut: nobody was told
            a.update(at=late[0], result=late[1])
        full = log.redact(a['result'])
        agents[k] = {**a, 'result': full[:RESULT], 'cut': len(full) > RESULT, 'tx': t if osp.isfile(t) else tx}
    for k, j in (dig.get('jobs') or {}).items():
        jobs[k] = {**j, 'cmd': log.redact(j['cmd'])[:200], 'ask': bool(ASK.search(j['cmd'])) or not AGAIN.search(j['cmd'])}
    return dict(list(agents.items())[-3:]), dict(list(jobs.items())[-4:])


def _ended(out):
    """How a background command ended by its output file: 'exit <n>', 'killed', or '' (no end seen)."""
    try:
        with open(out, 'rb') as fh:
            fh.seek(max(0, osp.getsize(out) - 60))
            m = re.search(r'\[(?:exited with code (-?\d+)|(killed))\]\s*$', fh.read().decode('utf-8', 'replace'))
    except OSError:
        return ''
    return m and (f'exit {m[1]}' if m[1] else 'killed') or ''


def fact_lines(rec, commit=''):
    """What the ended agent had started, at most FACTS characters: paths before text. commit: time of the last commit; an older result is only pointed to."""
    out, when = [], lambda s: (d := clock.parse(s)) and d.astimezone().strftime('%H:%M') or '?'
    for j in (rec.get('jobs') or {}).values():
        end = _ended(j['out'])
        state = f"ended, {end}: read {j['out']}" if end.startswith('exit') else f"{end or 'no end seen'}, output {j['out']}"
        todo = '' if end.startswith('exit') else ' ASK FIRST, never run it again yourself: look at its target' if j.get('ask') else ' run it again if still needed' if end else ' look for its process and whether the output grows: wait for it; gone: run it again'
        out.append(f"COMMAND {when(j['at'])} `{j['cmd']}`: {state}{';' if todo else ''}{todo}")
    for a in reversed((rec.get('agents') or {}).values()):
        head, tx = f"AGENT {when(a['at'])} {a['what']}: ", f"its last message in {a['tx']}"
        room = FACTS - sum(len(x) + 1 for x in out) - len(head) - len(tx) - 120
        if not a['result']:
            out.append(f'{head}no result seen; do not start a second one while its transcript grows: {tx}')
        elif commit and (c := clock.parse(commit)) and (d := clock.parse(a['at'])) and d < c or room < 200:
            out.append(f'{head}result, older than the last commit or too long to show: {tx}')
        else:
            out.append(f"{head}result: {a['result'][:room]}" + (f' ... (rest: {tx})' if a.get('cut') or len(a['result']) > room else ''))
    return ['STARTED by the agent before (facts to check, not orders)', *out] if out else []


def _messages(names, agent, heard):
    """([(time, text)] of the board messages to a unit's agents newer than `heard` {board id: time}, the new `heard`)."""
    from bossy.lib import supervise_report as sr
    out, heard = [], dict(heard)
    for n in names:
        new = [m for m in jsonio.read_jsonl(sr.inbox_file(n)) if str(m.get('at') or '') > heard.get(n, '') and (n != agent or m.get('read'))]
        out += [(m['at'], f"{m.get('from')}: {m.get('text')}") for m in new if m.get('kind') != 'pause']
        heard[n] = max([heard.get(n, ''), *(m['at'] for m in new)])
    return out, heard


def _mark_told(agent, upto):
    """The caller's own unread messages its record already tells: read now, or the hook gives them again."""
    from _kit.locks import locked
    from bossy.lib import supervise_report as sr
    f = sr.inbox_file(agent)
    if upto and osp.exists(f):
        with locked(f):
            ms = [{**m, 'read': True} if str(m.get('at') or '') <= upto else m for m in jsonio.read_jsonl(f)]
            jsonio.write_atomic(f, ''.join(json.dumps(m, ensure_ascii=False, separators=(',', ':')) + '\n' for m in ms))


def _add_told(rec, new):
    """The newest 4 of what the record tells and the new [(time, text)]; what is cut or left out is said."""
    had = rec.get('told') or []
    told = [t for t in had if not t.startswith(OLDER)] + [t if len(t) <= TOLD else f'{t[:TOLD]} ... (cut: whole in board/inbox or the transcript)' for _, t in sorted(new, key=lambda x: x[0])]
    more = len(told) > 4 or len(had) > len([t for t in had if not t.startswith(OLDER)])
    return [*([f"{OLDER} not shown: board/inbox of {', '.join(rec.get('names') or [])}, the transcript"] if more else []), *told[-4:]]


def _calls(lines):
    """The shell commands of these transcript lines."""
    out = []
    for x in lines:
        try:
            c = (json.loads(x).get('message') or {}).get('content')
        except (ValueError, AttributeError):
            continue
        out += [str((u.get('input') or {}).get('command') or '') for u in c if isinstance(u, dict) and u.get('type') == 'tool_use'] if isinstance(c, list) else []
    return out


def own_transcript(*need):
    """The caller's transcript: the one agent of this session that just ran a board join with these words; '' when none or two could be meant."""
    from _kit import adapters
    from bossy.lib import supervise_report as sr
    r, sid = adapters.invoke('transcript', 'claude', 'root') or {}, os.environ.get('CLAUDE_CODE_SESSION_ID', '')
    if not r.get('dir') or not sid:
        return ''
    since, hit = util.now().timestamp() - 120, []   # param-ok: the join call itself was just written
    for d, _, names in os.walk(osp.join(r['dir'], sid, 'subagents')):
        for f in (osp.join(d, n) for n in names if re.fullmatch(r'agent-.*\.jsonl', n)):
            if osp.getmtime(f) > since and any(all(w.lower() in c.lower() for w in ('board join', *need)) for c in _calls(sr._tail_lines(f, 40))):
                hit.append(f)
    return hit[0] if len(hit) == 1 else ''


def _tx_of(last):
    """The transcript of a claim's agent: noted at its join, on its board row, or found by its SESSION line."""
    if last.get('transcript') and osp.isfile(last['transcript']):
        return last['transcript']
    from bossy.lib import supervise_report as sr
    return str(work.row(last.get('agent')).get('transcript') or '') or (sr.find_transcript(f"(pass -Session {last['agent']} to beat", 'agent-*.jsonl') if last.get('agent') else '') or ''


# ---- take: board join takes the unit
def open_for(key):
    """The unit a join names, for its board fields: Held or KeyError when it cannot be taken."""
    unit, role, n, token = work.parse_key(key)
    rec = work.read(unit)
    if not rec:
        raise KeyError(f'no work unit {unit}')
    if rec.get('done') and not n:
        raise KeyError(f'{unit} is finished ({rec["done"][:16]})')
    return rec


def handed(hos):
    """The unit of the newest of these handoffs, for the agent that goes on under another id: open, its claim ended, no other start line out; '' when none."""
    for h in sorted(hos, key=lambda h: str(h.get('beat') or ''), reverse=True)[:1]:
        rec = unit_of(h) if h.get('unit') else {}
        last, c = rec.get('last') or {}, (rec.get('claims') or {}).get('work') or {}
        if rec and not rec.get('done') and last.get('agent') == h.get('session') and c.get('state') == 'ended':
            return rec['unit']
    return ''


def adopt(ho, key):
    """The finished parts of a handoff's unit, put before those of the unit `key` whose agent goes on with it (it had its own before it took the handoff)."""
    if not (old := handed([ho])) or not key:
        return
    try:
        was = work.read(old) or {}
        with work.change(key) as rec:
            have = {(x.get('part'), x.get('proof')) for x in rec.get('parts') or []}
            rec['parts'] = [*[x for x in was.get('parts') or [] if (x.get('part'), x.get('proof')) not in have], *(rec.get('parts') or [])]
            rec['now'] = {**{k: v for k, v in (was.get('now') or {}).items() if k == 'next'}, **(rec.get('now') or {})}
    except (work.Held, work.Lost, KeyError, OSError, ValueError, RuntimeError) as e:
        print(f'work record of {old} not carried over: {e}')


def take(key, agent, tok, a, old=''):
    """Take the unit `key` (a start line's, or the bare unit) for board session tok; no key: the agent's own, else `old` (a handoff's), else a new one -> (record, key).
    The board has just decided that this agent may have its id, so an own unit is taken from a claim that never ended."""
    sid, own = os.environ.get('CLAUDE_CODE_SESSION_ID', ''), not key
    unit = work.parse_key(key)[0] if key else re.sub(r'[^\w.-]', '-', agent) + '.kit'
    was = work.read(unit) or {}
    if own:
        k = 1
        if hit := next((r for r in work.open_units(skip_lost=True) if (r.get('last') or {}).get('name') == agent and str(r.get('run') or '') == a['run'] and r.get('type') == a['type']), None):
            unit, was = hit['unit'], hit   # its open unit, whatever its number
            old = ''
        elif old:   # the handoff's unit goes on: its finished parts stay, its tasks stay beside the new ones
            unit, was = old, work.read(old) or {}
            a['items'] = list(dict.fromkeys([*[x for x in str(was.get('items') or '').split(',') if x], *a['items']]))
        while not old and was and not was.get('done') and (str(was.get('run') or '') != a['run'] or work.alive(was['claims'].get('work')) and (was.get('last') or {}).get('name') not in (None, '', agent)):   # another run's work, or another agent went on with it
            k += 1
            unit = re.sub(r'(?:~\d+)?\.kit$', f'-{k}.kit', unit) if k == 2 else re.sub(r'-\d+\.kit$', f'-{k}.kit', unit)
            was = work.read(unit) or {}
        fields = {'type': a['type'], 'run': a['run'], 'subject': a['subject'], 'area': a['area'], 'items': ','.join(a['items']), 'tasks': util.item_tasks(','.join(a['items'])), 'kind': 'kit'}
        if was.get('done'):   # its id came back for new work: nothing of the finished one stays
            fields.update(parts=[], now={}, place={}, files={}, told=[], names=[], order='', folded=0, last={}, agents={}, jobs={})
            was = {}
        last = was.get('last') or {}
        if last.get('agent') != tok:
            key = work.reserve_unit(unit, takeover=True, **{k: v for k, v in fields.items() if v or k not in was})
        else:
            key = unit
    rec, key = work.join_unit(key, agent=tok, session=sid, name=agent)
    before = rec['from'] if 'from' in rec else was.get('last') or {}   # from: a join before this one was cut before it had read these words
    if 'from' not in rec and before.get('agent') == tok:   # a second join of the same agent (its context was cut)
        return rec, key
    dig, tx = digest(_tx_of(before)) if before else {}, own_transcript(*([a['unit']] if a['unit'] else ['-Type ' + a['type'], a['run']]))
    mine = digest(tx).get('order', '').replace(START, '') if tx and own else ''
    with work.change(key) as rec:
        msgs, rec['heard'] = _messages({x for x in [*(rec.get('names') or []), before.get('name') or agent] if x}, agent, rec.get('heard') or {})
        if before:
            files = {**(rec.get('files') or {}), **dig.get('files', {})}
            rec['files'] = dict(list(files.items())[-FILES:])
            rec['told'] = _add_told(rec, [*(dig.get('told') or []), *msgs])
            rec['agents'], rec['jobs'] = _started(rec, dig, _tx_of(before))
            rec['now'] = {**(rec.get('now') or {}), **({'last': log.redact(dig['last'])[-600:]} if dig.get('last') else {}), **({'ran': dig['ran']} if dig.get('ran') else {})}
        if mine and rec.get('order') and mine[:ORDER] != rec['order']:   # its id came back with a new order: the old one stays readable
            rec['told'] = [*(rec.get('told') or []), f"(order before) {rec['order'][:600]}"]
        if mine or not rec.get('order'):
            rec['orderAt'] = tx if mine else _tx_of(before) if before else ''
        rec['order'] = (mine or rec.get('order') or dig.get('order', '').replace(START, ''))[:ORDER]
        if tx:
            rec['claims']['work']['transcript'] = tx
        rec['names'] = list(dict.fromkeys([*(rec.get('names') or []), before.get('name'), agent]))
        rec['names'] = [x for x in rec['names'] if x][-6:]
        at = osp.normcase(osp.abspath((rec.get('place') or {}).get('worktree') or '.'))
        rec['trees'] = [w for w in work.row(before.get('agent')).get('worktrees') or [] if osp.isdir(w) and osp.normcase(osp.abspath(w)) != at]
        if (wt := (rec.get('place') or {}).get('worktree')) and osp.isdir(wt) and (h := proc.git_out(wt, 'log', '-1', '--format=%h %aI %s')):
            rec['place']['head'] = h[:200]
        rec['last'] = dict(rec['claims']['work'])
        rec.pop('from', None)
    _mark_told(agent, rec['heard'].get(agent, ''))
    if before.get('agent'):
        f = osp.join(paths.kit_path('board'), f"{before['agent']}.json")
        if osp.exists(f):
            util.update_entry(f, lambda x: {**x, 'status': 'left', 'takenOverBy': tok, 'takenOverAt': paths.kit_stamp(), **({'continuedBy': tok} if x.get('handoffBrief') else {})})
    return rec, key


# ---- place: the at most 2,000 tokens a join prints
def hunks(d):
    """{file: [(first, last)]} of the uncommitted lines in worktree d (an untracked file: no range), and '+a -b'."""
    out, plus, minus, cur = {}, 0, 0, None
    for x in str(proc.git(d, 'status', '--porcelain', '-uall').out or '').splitlines():
        out.setdefault(x[3:].strip('"').split(' -> ')[-1], [])
    for x in str(proc.git(d, 'diff', 'HEAD', '-U0', '--no-color').out or '').splitlines():
        if x.startswith('+++ '):
            cur = x[6:] if x.startswith('+++ b/') else None
        elif cur and (m := re.match(r'@@ -\S+ \+(\d+)(?:,(\d+))? @@', x)):
            a, n = int(m[1]), int(m[2] or 1)
            out.setdefault(cur, []).append((a, a + max(n, 1) - 1))
        elif not x.startswith('--- '):
            plus, minus = plus + x.startswith('+'), minus + x.startswith('-')
    return out, f'+{plus} -{minus}'


def _span(rs):
    return ','.join(f'{a}-{b}' if b > a else str(a) for a, b in rs[:6]) + (f' +{len(rs) - 6}' if len(rs) > 6 else '')


def _decided(rec):
    names = set(rec.get('names') or [])
    return [o for o in decisions.records() if o.get('agent') in names and (not rec.get('run') or o.get('run') in ('', None, rec['run'])) and o.get('status') in ('pending', 'answered')][-6:]


def place_lines(rec, key):
    """The unit as its next agent needs it: what it is, done, half done, what to read first, decided, next, and the uncommitted diff when it fits."""
    p, now, last = rec.get('place') or {}, rec.get('now') or {}, rec['claims']['work']
    d = p.get('worktree') or ''
    there = bool(d) and osp.isdir(d)
    git = lambda *a: str(proc.git(d, *a).out or '').strip()
    out = [f"UNIT {key} ({rec.get('type')}, work): {rec.get('subject') or rec.get('run')}; " + (f"place: {d}, branch {git('branch', '--show-current') or p.get('branch')} @ {git('rev-parse', '--short', 'HEAD')} (yours, claimed)" if there
           else f"place: {d} is GONE: crafty.py wt new on its branch {p.get('branch')}" if d else 'no worktree yet')]
    parts = [x for x in rec.get('parts') or [] if (x.get('role') or 'work') == 'work']
    if parts:
        out.append('DONE (never again) ' + ' · '.join(' '.join(str(x[k]) for k in ('part', 'proof', 'result') if x.get(k))[:140] for x in parts[-12:]) + (f" · {rec['folded']} older" if rec.get('folded') else ''))
    sha, when, title = [*str(p.get('head') or '').split(' ', 2), '', '', ''][:3]   # its author time: a rebase keeps it
    if sha and not any(str(x.get('proof') or '')[:7] == sha[:7] for x in parts):
        out.append(f'LAST COMMIT {sha} {title}')
    dirty, size = hunks(d) if there else ({}, '')
    if dirty:
        out.append(f"HALF not committed ({len(dirty)} file(s), {size}): " + ' · '.join(f'{f}:{_span(r)}' if r else f for f, r in list(dirty.items())[:12]))
    for w in rec.get('trees') or []:
        if osp.isdir(w):
            out.append(f"ALSO yours: {w}, branch {proc.git_out(w, 'branch', '--show-current')}, {len(hunks(w)[0])} file(s) not committed")
    if now.get('half'):
        out.append(f"NOTE {now['half'][:400]}")
    base = d.replace('\\', '/').rstrip('/') + '/'
    seen = [(f.removeprefix(base), r) for f, r in reversed(list((rec.get('files') or {}).items()))]
    if seen:
        out.append('FILES the agent before had, newest first: ' + ' · '.join(f"{f}{f':{r[0]}-{r[1]}' if r[1] else ''}{' (edited)' if r[2] else ''}" for f, r in seen[:12]))
    for o in _decided(rec):
        out.append(f"{'DECIDED' if o['status'] == 'answered' else 'WAITS'} {o.get('id')}: {str(o.get('question') or '')[:120]}{' -> ' + str(o.get('answer'))[:160] if o['status'] == 'answered' else ''}")
    told = rec.get('told') or []
    out += [f'TOLD {t[:400]}{" ..." if len(t) > 400 else ""}' for t in told[:-1]] + [f"TOLD {'' if t.startswith('(order before)') else 'last, newer than the order: '}{t}" for t in told[-1:]]
    if now.get('doing'):
        out.append(f"UNDER WAY when it ended: {now['doing']}. Look at git log first: not there and no process of it runs: the same call again")
    if now.get('ran'):
        out.append('RAN last ' + ' · '.join(now['ran']))
    if now.get('last'):
        out.append(f"SAID last {now['last']}")
    out.append(f"NEXT {now.get('next') or 'go on after the last DONE part'}")
    if rec.get('order'):
        room = max(600, CHARS - len('\n'.join(out)) - 200)
        out.insert(1, f"ORDER {rec['order'][:room]}" + (f" ... (whole: the first message of {rec.get('orderAt') or 'its transcript'})" if len(rec['order']) > room or len(rec['order']) >= ORDER else ''))
    out[-1:-1] = fact_lines(rec, when)   # after the order got its room, before NEXT
    if dirty:
        diff = git('diff', 'HEAD', '-U1', '--no-color')
        out.append(f'DIFF\n{diff}' if diff and len('\n'.join(out)) + len(diff) < CHARS else f'DIFF git -C {d} diff HEAD')
    return out


# ---- go on: the start line of a unit
def unit_of(b):
    """The record of a board row's unit, {} when it has none (the row's agent works from its checkpoint)."""
    try:
        return (work.read(work.parse_key(b['unit'])[0]) if (b or {}).get('unit') else None) or {}
    except (work.Lost, ValueError, OSError):
        return {}


def state(b):
    """{done, unit} of a row whose agent works from its record (done: finished, or another agent went on with it), else its checkpoint, or {}."""
    if rec := unit_of(b):
        return {'done': bool(rec.get('done')) or (rec.get('last') or {}).get('agent') != b.get('session') or landed(b), 'unit': rec['unit']}
    return util.checkpoint(b.get('agent'), str(b.get('run') or '')) or {}


def is_open(b):
    """The row's unit is unfinished and no other agent went on with it (unreadable: open). Only its agent's own leave closes it: what a sweep sees is a guess."""
    if not (b or {}).get('unit'):
        return False
    try:
        rec = work.read(work.parse_key(b['unit'])[0]) or {}
    except (work.Lost, ValueError, OSError):
        return True
    return bool(rec) and not rec.get('done') and (rec.get('last') or {}).get('agent') == b.get('session')


def landed(b):
    """Its unit is open, but it landed, its agent said `checkpoint -Step done` after that (a landing sets another next step: the order may
    have more) and no worktree of it is left: only the leave is missing."""
    rec = unit_of(b)
    parts = [x.get('part') for x in rec.get('parts') or []]
    after = parts[len(parts) - parts[::-1].index('LANDED'):] if 'LANDED' in parts else ['']
    return (rec.get('now') or {}).get('next') == 'none' and set(after) <= {'worktree removed', 'done'} and is_open(b) \
        and not any(osp.isdir(w) for w in [*(b.get('worktrees') or []), (rec.get('place') or {}).get('worktree') or ''] if w)


def prompt(unit):
    """Reserve the unit for the agent about to start -> its whole prompt. A key printed before and not used is void."""
    return f"Work unit {work.reserve_unit(unit, takeover=True)}. First call: bossy.py board join -Unit <that key>; it prints your order, place and next step."


def rows(board):
    """The board rows with those of open units the board has lost put back, so a crash asks about them too."""
    have, out = {b.get('session') for b in board}, []
    for rec in work.open_units(skip_lost=True):
        last = rec.get('last') or {}
        if rec.get('type') in work.TYPES and last.get('agent') and last['agent'] not in have and ((rec.get('claims') or {}).get('work') or {}).get('state') != 'ended':
            out.append({'agent': last.get('name'), 'session': last['agent'], 'type': rec['type'], 'run': rec.get('run') or '', 'subject': rec.get('subject'), 'items': rec.get('items'), 'area': rec.get('area'),
                        'status': 'left' if not work.alive(last) else 'working', 'beat': rec.get('updated'), 'unit': f"{rec['unit']}#{last['n']}-{last['token']}",
                        **({'crashed': last.get('at')} if not work.alive(last) else {'holderPid': last.get('pid'), 'holderStart': last.get('start')})})
    return board + out
