"""wake: the coordinator's one event wait and the Stop / SubagentStop hooks that check a wait has a waker (skills/crew/SKILL.md "Waits").
Usage: bossy.py wake wait [-MaxMinutes 55] [-Agent coordinator] [-GraceSec 90]   (run in the background; rerun after each return)
       bossy.py stop-wait [-Event stop|subagent]   (hook JSON on stdin)
wake wait prints one line per new wake row (kitlib/_kit/wake.py: a wait verb ended, a board msg, a decide ask or answer): 'WAKE <agent> <source>
rc=<n> <text>: <relay>'; a board msg to the reader carries its text and is marked seen (board inbox skips it). Skipped: a row whose agent's transcript moved after it (the native notice woke it), a left agent, a workflow agent.
A relay is due -GraceSec after its row (an agent's note, report or `landed` to another agent: 5 min), the reader's own row at once. With the next ring or the wait's end only:
a `progress` message, a `note` or `report` to the coordinator, an agent's message within -GraceSec of its own open decision it names (the decide-ask rings), and a clean `landed`
(no LEFT: or HELD:) unless the agent that boarded it shows no activity for 5 min. Never rings: a message read in the inbox, a decision answered or read by this session's
`decide show`, also after a re-arm, and a supervise `rule` to an agent (its next call shows it).
The coordinator's burst is one print: supervise.wakeQuietSec after its last event, supervise.wakeMaxSec after its first at most; a red or rollback message prints it at once.
The coordinator's wait ends when its session's transcript is still for -MaxMinutes (its cache lives 1 h), an agent's -MaxMinutes after its start. One wait per reader: a second exits 3; one whose session died ends unprinted.
Only the coordinator's wait relays other agents' rows; an agent's wait (-Agent <you>, refused without it) returns its own.
stop-wait blocks a stop once (stop_hook_active ends it): H1 the main session while board agents are live and no `wake wait` of its own runs; H2 a
subagent whose last message says it waits while none of its background tasks runs; H3 one whose only running tasks are spawned agents. No background_tasks in the input: allowed.
Exit codes: 0 printed (stop-wait: allowed, or a block printed as hook JSON) · 2 usage · 3 this reader's wait already runs · 4 no event within -MaxMinutes (rerun).

Sections: L26-331 wait · L334-393 stop-wait"""
import contextlib, functools, glob, json, os, re, sys, time
import os.path as osp
from typing import Literal

from _kit import cli, decisions, jsonio, locks, paths, proc, wake as wk
from bossy.lib import board, util


# ---- wait: the coordinator's relay of wake rows

def _read(f, off):
    """Rows after byte off -> (rows, new offset)."""
    rows = []
    try:
        with open(f, 'rb') as fh:
            fh.seek(off)
            data = fh.read()
    except OSError:
        return rows, off
    cut = data.rfind(b'\n') + 1   # a half-written last line waits for its end
    for ln in data[:cut].splitlines():
        try:
            rows.append(json.loads(ln))
        except ValueError:
            pass
    return rows, off + cut


def _read_keys(me):
    """Keys of me's board messages read in the inbox or shown already. A file that cannot be read now names none: its rows ring, none is lost."""
    from _kit.leases import msg_key
    from bossy.lib.supervise_report import inbox_file
    f, shown = inbox_file(me), set()
    with contextlib.suppress(OSError), open(osp.splitext(f)[0] + '.pushed', encoding='utf-8') as fh:   # board inbox or join may drop it any time
        shown = set(fh.read().splitlines())
    return shown | {msg_key(m) for m in jsonio.read_jsonl(f) if m.get('read')}


def _whole(r):
    """True: r's line carries the whole board message, so board inbox skips it once shown."""
    return r.get('source') == 'board-msg' and r.get('key') and len(r.get('text') or '') < 300


def _show(lines, rows, me):
    """Print, then mark the rows shown (ctx_hook's .pushed keys): a cut between the two repeats a line, never loses one."""
    print('\n'.join(lines), flush=True)
    if keys := [r['key'] for r in rows if r.get('agent') == me and _whole(r)]:
        from bossy.lib.supervise_report import inbox_file
        with open(osp.splitext(inbox_file(me))[0] + '.pushed', 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(''.join(f'{k}\n' for k in keys))
    for r in rows:   # a second wait, or one after a cut here, does not ring the ask again
        if r.get('source') == 'decide-ask' and r.get('agent') == me:
            wk.post(me, 'decide-seen', None, f"{str(r.get('text')).split(' ', 1)[0]} {os.environ.get('CLAUDE_CODE_SESSION_ID', '')}", quiet=True)


def _line(r, me, live):
    """A row -> its WAKE line, '' when no relay is due."""
    ag, src, rc, text = str(r.get('agent') or ''), r.get('source') or '?', r.get('rc'), r.get('text') or ''
    what = f"{src}{'' if rc is None else f' rc={rc}'}{f' {text}' if text else ''}"
    if ag == me:
        whole = _whole(r)
        return f"WAKE {me} {what}: bossy.py board inbox -Agent {me}" if src == 'board-msg' and not whole else f'WAKE {me} {what}'
    what = what.split(': ', 1)[0] if src == 'board-msg' else what   # a relay names the sender only: the agent's hook shows the message
    mine = sorted((e for e in live if e.get('agent') == ag and e.get('status') != 'left'), key=lambda e: str(e.get('joined') or ''))   # as send_to
    if not mine:
        return ''
    tr = str(mine[-1].get('transcript') or '')
    try:
        if tr and osp.getmtime(tr) > float(r.get('ts') or 0):
            return ''
    except OSError:
        pass
    relay = board.send_to(ag, rows_=live)
    return '' if relay.startswith(('bossy.py board msg', 'NOT NOW')) else f'WAKE {ag} {what}: {relay} "WAKE: {what}; read its output, then go on"'


NEWS = 300   # param-ok: seconds; news an active agent already knows waits this long for it, and a row unread that long means no wait works
NOW = ('question', 'blocked', 'red', 'rollback', 'handoff', 'dispute', 'hold', 'pause')   # an ask or a failure is relayed after -GraceSec
GONE = ('closedBy', 'crashed', 'takenOverBy', 'stopped', 'paused')
MSG = re.compile(r'from (.+?)(?: \[(\w+)\])?: ')
DEC = re.compile(r'\b(?:dec|envfix)-[\w-]*\w')


class _Look:
    """What one look at the due rows reads, each at most once: the inbox, the board, the decisions."""
    def __init__(self, me, shown):
        self.me, self.shown, self.decs = me, shown, {}   # shown: decisions this session read (decide-seen rows, ctx_hook)

    @functools.cached_property
    def read(self):
        return _read_keys(self.me)

    @functools.cached_property
    def live(self):
        return board.rows()

    def dec(self, i):
        if i not in self.decs:
            self.decs[i] = jsonio.read_state(osp.join(paths.kit_path('decisions'), f'{i}.json')) or {}
        return self.decs[i]

    def own(self, r, grace_sec):
        """The reader's own row: 'ring' | 'seen' (read, or answered) | 'quiet' (another ring brings its news: shown with the next one) | 'soon' (the same, but it
        may still ring alone) | 'hold' (not known yet)."""
        text, src = str(r.get('text') or ''), r.get('source')
        if src == 'decide-ask':
            i = text.split(' ', 1)[0]
            return 'seen' if i in self.shown or self.dec(i).get('status') not in (None, 'pending') else 'ring'
        if src == 'sweep':   # a red item: gone an hour before a wait printed it -> no news
            rung = (jsonio.read_json(paths.kit_path('supervise-state')) or {}).get('rung')
            return 'seen' if isinstance(rung, dict) and r.get('key') not in rung else 'ring'
        if src != 'board-msg':
            return 'ring'
        if r.get('key') in self.read:
            return 'seen'
        m = MSG.match(text)
        if self.me != 'coordinator' or not m:
            return 'ring'
        frm, kind = m.groups()
        age = time.time() - float(r.get('ts') or 0)
        if clean_landing(text):
            return self.landing(frm, text, age)
        if kind == 'landed':   # an agent of this session that ends now itself: its final report's notice says it (a workflow agent reports to its workflow)
            sid = os.environ.get('CLAUDE_CODE_SESSION_ID')
            last = max((e for e in self.live if sid and e.get('agent') == frm and e.get('callerSession') == sid), key=lambda e: str(e.get('joined') or ''), default=None)
            if not last or re.search(r'[\\/]workflows[\\/]', str(last.get('transcript') or '')) or any(last.get(k) for k in GONE):
                return 'ring'
            return 'quiet' if last.get('status') == 'left' else 'hold' if age < grace_sec else 'ring'
        if kind in ('question', 'blocked', 'handoff'):   # sent with its own open ask: the decision rings; later it is new news
            asked = [str(o.get('agent') or '') for o in map(self.dec, DEC.findall(text)) if o.get('status') == 'pending'
                     and (at := util.parse_at(o.get('at'))) and float(r.get('ts') or 0) - at.timestamp() < grace_sec]
            if any(a and (a == frm or a.startswith(f'{frm}-') or frm.startswith(f'{a}-')) for a in asked):
                return 'quiet'
        return 'ring'

    def landing(self, frm, text, age):
        """A clean landing: 'quiet' when the agent that boarded it left as planned, 'ring' when it crashed or shows no activity for NEWS s, else 'soon'."""
        from bossy.lib import sessions
        by, ses = re.search(r'\(([\w.-]+), job ', text), re.search(r' -Session ([\w.-]+)', text)   # land_jobs, land_train; else the sender itself
        e = max((e for e in self.live if (e.get('session') == ses[1] if ses else e.get('agent') == (by[1] if by else frm))), key=lambda e: str(e.get('joined') or ''), default={})
        if any(e.get(k) for k in GONE):
            return 'ring'
        if e.get('status') == 'left':
            return 'quiet'
        at = sessions.last_activity(str(e.get('transcript') or ''), e)
        return 'ring' if min(age, time.time() - at.timestamp() if at else age) >= NEWS else 'soon'

    def relay(self, r, grace_sec):
        """Another agent's row: 'ring' (relay it if the agent is still idle) | 'hold' (not yet) | 'seen' (its next call shows it, no relay)."""
        m = MSG.match(str(r.get('text') or '')) if r.get('source') == 'board-msg' else None
        frm, kind = m.groups() if m else ('', None)
        if r.get('quiet') or (frm, kind) == ('supervise', 'rule'):
            return 'seen'
        slow = m and kind not in NOW and frm != 'coordinator' and (kind == 'landed' or any(e.get('agent') == frm for e in self.live))
        return 'ring' if time.time() - float(r.get('ts') or 0) >= (max(NEWS, grace_sec) if slow else grace_sec) else 'hold'


def clean_landing(text):
    """True: a `landed` message with nothing LEFT or HELD (a text cut at 300 characters may hide one: not clean)."""
    m = MSG.match(text)
    return bool(m) and m[2] == 'landed' and len(text) < 300 and not re.search(r'\b(?:LEFT|HELD)\b', text)


def _urgent(r):
    """A red or rollback message (a crash, a stopped run or train, a deploy fault): no batch waits."""
    m = MSG.match(str(r.get('text') or '')) if r.get('source') == 'board-msg' else None
    return bool(m) and m.group(2) in ('red', 'rollback')


def _transcript():
    """This session's own transcript ('' unknown): its last write is the last use of the prompt cache."""
    from _kit import adapters
    sid = os.environ.get('CLAUDE_CODE_SESSION_ID', '')
    root = (adapters.invoke('transcript', 'claude', 'root') or {}).get('dir') if sid else ''
    f = osp.join(root, f'{sid}.jsonl') if root else ''
    return f if not f or osp.isfile(f) else next(iter(glob.glob(osp.join(glob.escape(osp.dirname(root)), '*', f'{sid}.jsonl'))), f)   # a session started in another folder


def _host():
    """The process this wait serves (Claude Code), {} unknown."""
    try:
        return proc.holder() or {}
    except ImportError:   # no psutil
        return {}


def _mtime(f):
    try:
        return osp.getmtime(f)
    except OSError:
        return 0.0


def _lock(me):
    """The lock file of a reader's one wait; its .json names the holder."""
    return osp.join(wk.wake_dir(), f'.wait-{me}.lock')


def wake(action: Literal['wait'] = 'wait', *, max_minutes: float = 55, agent='coordinator', grace_sec: float = 90):
    """bossy.py wake wait: the first new wake rows, one WAKE line each, the coordinator's burst as one print."""
    me = 'coordinator' if str(agent or '').lower() in ('', 'coordinator') else agent   # Windows: both spellings are one file
    if me == 'coordinator' and (by := decisions.caller()['agent']):   # it would take the main session's wakes
        raise cli.Stop(f'wake wait: {by} is a subagent, and only the main session waits as the coordinator: add -Agent <your board name>')
    fh = locks.os_hold(_lock(me))   # the OS frees it when its holder dies: no takeover by age
    if not fh:
        w = jsonio.read_json(_lock(me) + '.json') or {}
        if w.get('holderPid') and not proc.pid_alive(w['holderPid'], w.get('holderStart')):
            print(f"WAKE the wait of a dead session (pid {w.get('pid') or '?'}) ends within 10 s: rerun bossy.py wake wait then")
            return 3
        print(f"WAKE wait already runs (pid {w.get('pid') or '?'}, since {w.get('at') or '?'}): leave it, start no second one; if no background command of yours is it, stop that pid, then rerun")
        return 3
    with fh:
        jsonio.write_atomic(_lock(me) + '.json', jsonio.compact({'pid': os.getpid(), 'at': paths.kit_stamp(), **_host()}))
        return _round(max_minutes, me, grace_sec)


def _intake(offs, pending, shown, me, sid):
    """Rows written since offs join pending (the coordinator: every agent's); a decision this session read joins shown."""
    fs = sorted(glob.glob(osp.join(wk.wake_dir(), '*.jsonl')))
    for n in set(offs) - {osp.basename(f) for f in fs}:   # dropped by cleanup
        offs.pop(n)
    for f in fs:   # a file new since the last wait: read from its start
        rows, offs[osp.basename(f)] = _read(f, int(offs.get(osp.basename(f)) or 0))
        for r in rows:
            if r.get('source') == 'decide-seen':
                i, _, by = str(r.get('text') or '').partition(' ')
                shown.update([i] if not sid or by == sid else [])
            elif me == 'coordinator' or r.get('agent') == me:
                pending.append(r)


def unread(me='coordinator'):
    """Rows that had to ring NEWS s ago and no wait printed (none runs, or it hangs): the sweep's flag. Reads only."""
    seen = jsonio.read_json(osp.join(wk.wake_dir(), f'.seen-{me}.json'))
    if not isinstance(seen, dict):   # no wait ran yet
        return []
    pending, shown = list(seen.get('pending') or []), set()
    _intake(dict(seen.get('offsets') or {}), pending, shown, me, '')
    look = _Look(me, shown)
    return [r for r in pending if r.get('agent') == me and not r.get('quiet') and time.time() - float(r.get('ts') or 0) >= NEWS
            and not clean_landing(str(r.get('text') or '')) and look.own(r, 90) == 'ring']


def health_lines_wake():
    """SessionStart: a wait ends with its session; the next one starts here, also with no agent live (one that never waited: no line)."""
    from bossy.lib import sessions
    if os.environ.get('CLAUDE_CODE_ENTRYPOINT', 'cli').startswith('sdk'):   # a -p / SDK run coordinates nothing (as H1)
        return None
    if not osp.isfile(osp.join(wk.wake_dir(), '.seen-coordinator.json')) or sessions.beat_holder():
        return None
    if fh := locks.os_hold(_lock('coordinator')):
        fh.close()
    else:   # held: by a wait whose session lives, or by one that ends within 10 s
        w = jsonio.read_json(_lock('coordinator') + '.json') or {}
        if not w.get('holderPid') or proc.pid_alive(w['holderPid'], w.get('holderStart')):
            return None
    return ['no `bossy.py wake wait` runs: start it in the background (skills/bossy/SKILL.md E1)']


def _round(max_minutes, me, grace_sec):
    """One wait: until the first new rows (the coordinator: until their burst is over) or the end of max_minutes -> 0 / 4."""
    from _kit.os_ import wait_change
    d, main = wk.wake_dir(), me == 'coordinator'
    calm, most = (util.param('supervise.wakeQuietSec'), util.param('supervise.wakeMaxSec')) if main else (0, 0)
    cf = osp.join(d, f'.seen-{me}.json')
    seen = jsonio.read_json(cf)
    if not isinstance(seen, dict):   # the first wait: history is not replayed
        seen = {'offsets': {osp.basename(f): osp.getsize(f) for f in glob.glob(osp.join(d, '*.jsonl'))}, 'pending': []}
        jsonio.write_atomic(cf, jsonio.compact(seen))   # kept even when this wait is killed: later rows are not skipped
    offs, pending = seen.get('offsets') or {}, list(seen.get('pending') or [])
    due, came, shown, sid = [], {}, set(), os.environ.get('CLAUDE_CODE_SESSION_ID', '')
    start, tx, host = time.time(), _transcript() if main and max_minutes else '', _host() if max_minutes else {}
    lost = lambda: bool(host.get('holderPid')) and not proc.pid_alive(host['holderPid'], host.get('holderStart'))

    def ready():
        """due = the (row, line) pairs that ring, judged again at each look: what the reader saw meanwhile rings no more. True: print them now."""
        if lost():   # its session died: nobody reads this print
            return True
        _intake(offs, pending, shown, me, sid)
        now, look, turned = time.time(), _Look(me, shown), False
        due.clear()
        for r in list(pending):
            own = r.get('agent') == me
            if own and r.get('quiet'):
                continue
            what = look.own(r, grace_sec) if own else look.relay(r, grace_sec)
            r.pop('soon', None)
            if what in ('quiet', 'soon'):
                r[what], turned = True, turned or what == 'quiet'
            line = _line(r, me, look.live if not own else []) if what == 'ring' else ''
            if line:
                due.append((r, line))
                t = float(r.get('ts') or now)
                came.setdefault(id(r), now if t >= start else min(now, t if own else t + grace_sec))   # written while no wait ran: its quiet time ran too
            elif what in ('seen', 'ring'):
                pending.remove(r)
        if turned:   # the sweep reads this file (unread): a row held on purpose is no unread one
            jsonio.write_atomic(cf, jsonio.compact({'offsets': offs, 'pending': pending}))
        at = [came[id(r)] for r, _ in due]
        return bool(due) and (any(_urgent(r) for r, _ in due) or now >= min(max(at) + calm, min(at) + most))
    end = lambda: max(start, _mtime(tx)) + max_minutes * 60
    while not wait_change(ready, [d], max(0, end() - time.time()), min(grace_sec, 10), backstop=min(grace_sec, 10), names=False) and time.time() < end():
        pass   # the session worked meanwhile: its cache lives on
    if lost():   # nothing printed or taken: the next session's wait brings every row
        return 4
    lines = [ln for _, ln in due] or [f'WAKE none within {max_minutes:g} min: rerun bossy.py wake wait']
    held = [r for r in pending if r.get('quiet') or r.get('soon')]
    read = _read_keys(me) if held else ()
    with_it = [(r, _line(r, me, [])) for r in held if r.get('key') not in read]
    # one print = one notification; before the state drops the rows
    _show([*lines, *(ln for _, ln in with_it)], [r for r, _ in [*due, *with_it]], me)
    gone = {id(r) for r in [*held, *(r for r, _ in due)]}
    jsonio.write_atomic(cf, jsonio.compact({'offsets': offs, 'pending': [r for r in pending if id(r) not in gone]}))
    return 0 if due else 4


# ---- stop-wait: Stop (H1) and SubagentStop (H2) hooks
H1 = ('agents are live and no `bossy.py wake wait` runs: start it in the background (run_in_background true, no timeout), '
      'then end your turn (skills/bossy/SKILL.md E1)')
H2 = ('your wait has no waker: none of your background commands runs. Run the kit wait verb, or another command in the background (its exit wakes you), '
      'or board msg -Kind question what you need, then end your turn (skills/crew/SKILL.md "Waits")')
H3 = ('your spawned agent still runs and its end notice reaches only a turn a background command keeps live: start '
      '`bossy.py wake wait -Agent <you> -MaxMinutes 55` (run_in_background), end your turn, stop it (TaskStop) on the notice; '
      'your report needs nothing from the agent: TaskStop it by the id your Agent call returned, never another task (skills/crew/SKILL.md "Waits")')
# toolUseResult's own keys (shell, Monitor, Agent), or a shell result's first words (a workflow agent's transcript has no toolUseResult): the task id
# background_tasks shows; a quoted one is escaped
OWN_ID = re.compile(r'(?:"(?:backgroundTaskId|taskId|agentId)"\s*:\s*"|"content"\s*:\s*"Command [^"\\]{0,90}?\bID: )([\w-]+)')


def _own_ids(path):
    """Task ids the subagent's transcript started; None: no transcript to read."""
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return set(OWN_ID.findall(fh.read()))
    except (OSError, TypeError):
        return None


OWN_WAIT = re.compile(r'\bwake\s+wait\b(?![^;|&\n]*\s-Agent\s+(?!coordinator\b))')   # the session's task list holds its agents' waits too
WAIT_SAID = re.compile(r"(?im)^WAITING: |\b(i.ll wait|i am waiting|waiting (for|on) \w+|until it (finishes|exits|lands)|(exit|notice) wakes? me|wakes? me)\b")


def stop_verdict(j, event, live=None, holder=None):
    """Hook input -> the block reason, '' to allow. live: the board's active rows; holder: another session holding the heartbeat (None: read)."""
    bt = j.get('background_tasks')
    if j.get('stop_hook_active') or not isinstance(bt, list):
        return ''
    run = [t for t in bt if isinstance(t, dict) and str(t.get('status') or 'running').lower() in ('running', 'pending')]
    if event == 'subagent':   # a final report (JSON) or a step runner never waits; only the message's end says what comes next
        m, me = str(j.get('last_assistant_message') or '').strip(), j.get('agent_type')
        # the tasks are the parent session's (hooks doc "SubagentStop input"): keep the ones this agent started, never its own row
        own = _own_ids(j.get('agent_transcript_path'))
        run = [t for t in run if (own is None or t.get('id') in own) and not ((j.get('agent_id') and t.get('id') == j.get('agent_id')) or (me and t.get('agent_type') == me))]
        if run and me != 'steppy' and all('agent' in str(t.get('type') or '').lower() for t in run):
            return H3   # only spawned agents (revy) run: no shell to wake it
        return H2 if not run and not m.startswith(('{', '[')) and j.get('agent_type') != 'steppy' and WAIT_SAID.search(m[-300:]) else ''
    if j.get('agent_type') or os.environ.get('CLAUDE_CODE_ENTRYPOINT', 'cli').startswith('sdk') or any(OWN_WAIT.search(str(t.get('command') or '')) for t in run):
        return ''   # a subagent, a -p / SDK run (local model steps) or an armed wait
    if not (board.active() if live is None else live):
        return ''
    if holder is None:
        from bossy.lib import sessions
        holder = sessions.beat_holder() or ''
    return '' if holder else H1   # another session coordinates: this one is not the coordinator


@cli.quiet
def stop_wait(event: Literal['stop', 'subagent'] = 'stop'):
    """bossy.py stop-wait: the Stop / SubagentStop hook (settings.json)."""
    try:
        j = json.loads(sys.stdin.read() or '{}') if not sys.stdin.isatty() else {}
    except ValueError:
        return 0
    if why := stop_verdict(j if isinstance(j, dict) else {}, event):
        print(json.dumps({'decision': 'block', 'reason': why}))
    return 0
