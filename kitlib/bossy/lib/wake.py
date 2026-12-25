"""wake: the coordinator's one event wait and the Stop / SubagentStop hooks that check a wait has a waker (skills/crew/SKILL.md "Waits").
Usage: bossy.py wake wait [-MaxMinutes 55] [-Agent coordinator] [-GraceSec 90] [-Loop]   (run in the background; rerun after each return)
       bossy.py stop-wait [-Event stop|subagent]   (hook JSON on stdin)
wake wait prints one line per new wake row (kitlib/_kit/wake.py: a wait verb ended, a board msg, a decide ask or answer): 'WAKE <agent> <source>
rc=<n> <text>: <relay>'; a board msg to the reader carries its text and is marked seen (board inbox skips it). Skipped: a row whose agent's transcript moved after it (the native notice woke it), a left agent, a workflow agent.
A relay is due -GraceSec after its row, the reader's own row at once. A `progress` message, or a `note` or `report` to the coordinator, ends no wait: it prints with the next one's end (-Loop: with the next ring only);
so does an agent's message within -GraceSec of its own open decision it names (the decide-ask rings) and a `landed` of an agent that leaves within -GraceSec (its final report rings).
Never rings: a message read in the inbox, a decision answered or read by this session's `decide show`, also after a re-arm.
-Loop (the coordinator's Monitor, timeout_ms 1800000): goes on after each event, prints nothing without one and ends itself before the Monitor would. A burst is one
print: supervise.wakeQuietSec after its last event, supervise.wakeMaxSec after its first at most; a red or rollback message prints it at once.
Only the coordinator's wait relays other agents' rows; an agent's wait (-Agent <you>) returns its own.
stop-wait blocks a stop once (stop_hook_active ends it): H1 the main session while board agents are live and no `wake wait` runs (shell or Monitor); H2 a
subagent whose last message says it waits while none of its background tasks runs; H3 one whose only running tasks are spawned agents. No background_tasks in the input: allowed.
Exit codes: 0 printed (stop-wait: allowed, or a block printed as hook JSON) · 2 usage · 4 no event within -MaxMinutes (rerun; -Loop: 0).

Sections: L25-218 wait · L221-279 stop-wait"""
import contextlib, functools, glob, json, os, re, sys, time
import os.path as osp
from typing import Literal

from _kit import cli, jsonio, paths, wake as wk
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


LOOP_MIN = 29   # a Monitor lives 30 min at most: a loop it had to kill could live on unseen and take the next one's rows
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
        """The reader's own row: 'ring' | 'seen' (read, or answered) | 'quiet' (another ring brings its news: shown with the next one) | 'hold' (not known yet)."""
        text, src = str(r.get('text') or ''), r.get('source')
        if src == 'decide-ask':
            i = text.split(' ', 1)[0]
            return 'seen' if i in self.shown or self.dec(i).get('status') not in (None, 'pending') else 'ring'
        if src != 'board-msg':
            return 'ring'
        if r.get('key') in self.read:
            return 'seen'
        m = MSG.match(text)
        if self.me != 'coordinator' or not m:
            return 'ring'
        frm, kind = m.groups()
        age = time.time() - float(r.get('ts') or 0)
        if kind == 'landed':   # an agent of this session that ends now itself: its final report's notice says it (a workflow agent reports to its workflow)
            sid = os.environ.get('CLAUDE_CODE_SESSION_ID')
            last = max((e for e in self.live if sid and e.get('agent') == frm and e.get('callerSession') == sid), key=lambda e: str(e.get('joined') or ''), default=None)
            if not last or re.search(r'[\\/]workflows[\\/]', str(last.get('transcript') or '')) or any(last.get(k) for k in ('closedBy', 'crashed', 'takenOverBy', 'stopped', 'paused')):
                return 'ring'
            return 'quiet' if last.get('status') == 'left' else 'hold' if age < grace_sec else 'ring'
        if kind in ('question', 'blocked', 'handoff'):   # sent with its own open ask: the decision rings; later it is new news
            asked = [str(o.get('agent') or '') for o in map(self.dec, DEC.findall(text)) if o.get('status') == 'pending'
                     and (at := util.parse_at(o.get('at'))) and float(r.get('ts') or 0) - at.timestamp() < grace_sec]
            if any(a and (a == frm or a.startswith(f'{frm}-') or frm.startswith(f'{a}-')) for a in asked):
                return 'quiet'
        return 'ring'


def _urgent(r):
    """A red or rollback message (a crash, a stopped run or train, a deploy fault): no batch waits."""
    m = MSG.match(str(r.get('text') or '')) if r.get('source') == 'board-msg' else None
    return bool(m) and m.group(2) in ('red', 'rollback')


def wake(action: Literal['wait'] = 'wait', *, max_minutes: float = 55, agent='coordinator', grace_sec: float = 90, loop=False):
    """bossy.py wake wait: the first new wake rows, one WAKE line each; loop: every new row until the time is up, a burst as one print."""
    if not loop:
        return _round(max_minutes, agent, grace_sec)
    end = time.monotonic() + min(max_minutes, LOOP_MIN) * 60
    while True:
        _round(max(0, end - time.monotonic()) / 60, agent, grace_sec, loop=True)
        if time.monotonic() >= end:
            return 0


def _round(max_minutes, agent, grace_sec, loop=False):
    """One wait: until the first new rows (loop: until their burst is over) or the end of max_minutes -> 0 / 4. loop: no line when nothing came."""
    from _kit.os_ import wait_change
    d, me = wk.wake_dir(), agent or 'coordinator'
    calm, most = (util.param('supervise.wakeQuietSec'), util.param('supervise.wakeMaxSec')) if loop else (0, 0)
    cf = osp.join(d, f'.seen-{me}.json')
    seen = jsonio.read_json(cf)
    files = lambda: sorted(glob.glob(osp.join(d, '*.jsonl')))
    if not isinstance(seen, dict):   # the first wait: history is not replayed
        seen = {'offsets': {osp.basename(f): osp.getsize(f) for f in files()}, 'pending': []}
        jsonio.write_atomic(cf, jsonio.compact(seen))   # kept even when this wait is killed: later rows are not skipped
    offs, pending = seen.get('offsets') or {}, list(seen.get('pending') or [])
    due, came, shown, sid = [], {}, set(), os.environ.get('CLAUDE_CODE_SESSION_ID', '')

    def ready():
        """due = the (row, line) pairs that ring, judged again at each look: what the reader saw meanwhile rings no more. True: print them now."""
        fs = files()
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
        now, look = time.time(), _Look(me, shown)
        due.clear()
        for r in list(pending):
            own = r.get('agent') == me
            if own and not r.get('quiet'):
                what = look.own(r, grace_sec)
                if what == 'quiet':
                    r['quiet'] = True
            elif own:
                continue
            else:   # quiet: progress for an idle agent, it reads it at its next call
                what = 'seen' if r.get('quiet') else 'ring' if now - float(r.get('ts') or 0) >= grace_sec else 'hold'
            line = _line(r, me, look.live if not own else []) if what == 'ring' else ''
            if line:
                due.append((r, line))
                came.setdefault(id(r), now)
            elif what in ('seen', 'ring'):
                pending.remove(r)
        at = [came[id(r)] for r, _ in due]
        return bool(due) and (any(_urgent(r) for r, _ in due) or now >= min(max(at) + calm, min(at) + most))
    wait_change(ready, [d], max_minutes * 60, min(grace_sec, 10), backstop=min(grace_sec, 10), names=False)
    lines = [ln for _, ln in due] or ([] if loop else [f'WAKE none within {max_minutes:g} min: rerun bossy.py wake wait'])
    held = [r for r in pending if r.get('quiet')] if lines else []   # a loop that ends with no ring keeps them: alone they would ring
    read = _read_keys(me) if held else ()
    with_it = [(r, _line(r, me, [])) for r in held if r.get('key') not in read]
    if lines:   # one print = one notification; before the state drops the rows
        _show([*lines, *(ln for _, ln in with_it)], [r for r, _ in [*due, *with_it]], me)
    gone = {id(r) for r in [*held, *(r for r, _ in due)]}
    jsonio.write_atomic(cf, jsonio.compact({'offsets': offs, 'pending': [r for r in pending if id(r) not in gone]}))
    return 0 if due else 4


# ---- stop-wait: Stop (H1) and SubagentStop (H2) hooks
H1 = ('agents are live and no `bossy.py wake wait` runs: start `bossy.py wake wait -Loop` as one Monitor (timeout_ms 1800000), '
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
    if j.get('agent_type') or os.environ.get('CLAUDE_CODE_ENTRYPOINT', 'cli').startswith('sdk') or any('wake wait' in str(t.get('command') or '') for t in run):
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
