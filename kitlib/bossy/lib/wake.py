"""wake: the coordinator's one event wait and the Stop / SubagentStop hooks that check a wait has a waker (skills/crew/SKILL.md "Waits").
Usage: bossy.py wake wait [-MaxMinutes 55] [-Agent coordinator] [-GraceSec 90] [-Loop]   (run in the background; rerun after each return)
       bossy.py stop-wait [-Event stop|subagent]   (hook JSON on stdin)
wake wait prints one line per new wake row (kitlib/_kit/wake.py: a wait verb ended, a board msg, a decide ask or answer): 'WAKE <agent> <source>
rc=<n> <text>: <relay>'; a board msg to the reader carries its text and is marked seen (board inbox skips it). Skipped: a row whose agent's transcript moved after it (the native notice woke it), a left agent, a workflow agent.
A relay is due -GraceSec after its row, the reader's own row at once. A `progress` message ends no wait: it prints with the next one's end.
-Loop (the coordinator's Monitor, timeout_ms 1800000): goes on after each event, prints nothing without one and ends itself before the Monitor would.
Only the coordinator's wait relays other agents' rows; an agent's wait (-Agent <you>) returns its own.
stop-wait -Event subagent first holds a crew agent's stop, up to HOLD_SEC, while background work of its own runs: a task's end sends the agent on, a message to it
or the time lets it stop. So a short wait sends the coordinator no 'waiting' notice. Its final JSON report is never held.
stop-wait blocks a stop once (stop_hook_active ends it; a subagent's not when the last block was a hold's end): H1 the main session while board agents are live and no `wake wait` runs (shell or Monitor); H2 a
subagent whose last message says it waits while none of its background tasks runs; H3 one whose only running tasks are spawned agents. No background_tasks in the input: allowed.
Exit codes: 0 printed (stop-wait: allowed, or a block printed as hook JSON) · 2 usage · 4 no event within -MaxMinutes (rerun; -Loop: 0).

Sections: L24-141 wait · L144-257 stop-wait"""
import contextlib, glob, json, os, re, sys, time
import os.path as osp
from typing import Literal

from _kit import cli, jsonio, paths, wake as wk
from bossy.lib import board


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


def _unread(me):
    """Keys of me's board messages neither read in the inbox nor shown yet."""
    from _kit.leases import msg_key
    from bossy.lib.supervise_report import inbox_file
    f, shown = inbox_file(me), set()
    with contextlib.suppress(OSError), open(osp.splitext(f)[0] + '.pushed', encoding='utf-8') as fh:   # board inbox or join may drop it any time
        shown = set(fh.read().splitlines())
    return {msg_key(m) for m in jsonio.read_jsonl(f) if not m.get('read')} - shown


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


def wake(action: Literal['wait'] = 'wait', *, max_minutes: float = 55, agent='coordinator', grace_sec: float = 90, loop=False):
    """bossy.py wake wait: the first new wake rows, one WAKE line each; loop: every new row until the time is up."""
    if not loop:
        return _round(max_minutes, agent, grace_sec)
    end = time.monotonic() + min(max_minutes, LOOP_MIN) * 60
    while True:
        _round(max(0, end - time.monotonic()) / 60, agent, grace_sec, quiet=True)
        if time.monotonic() >= end:
            return 0


def _round(max_minutes, agent, grace_sec, quiet=False):
    """One wait: until the first new rows or the end of max_minutes -> 0 / 4. quiet: no line when nothing came."""
    from _kit.os_ import wait_change
    d, me = wk.wake_dir(), agent or 'coordinator'
    cf = osp.join(d, f'.seen-{me}.json')
    seen = jsonio.read_json(cf)
    files = lambda: sorted(glob.glob(osp.join(d, '*.jsonl')))
    if not isinstance(seen, dict):   # the first wait: history is not replayed
        seen = {'offsets': {osp.basename(f): osp.getsize(f) for f in files()}, 'pending': []}
        jsonio.write_atomic(cf, jsonio.compact(seen))   # kept even when this wait is killed: later rows are not skipped
    offs, pending, out, rung = seen.get('offsets') or {}, list(seen.get('pending') or []), [], []

    def ready():
        fs = files()
        for n in set(offs) - {osp.basename(f) for f in fs}:   # dropped by cleanup
            offs.pop(n)
        for f in fs:   # a file new since the last wait: read from its start
            rows, offs[osp.basename(f)] = _read(f, int(offs.get(osp.basename(f)) or 0))
            pending.extend(r for r in rows if me == 'coordinator' or r.get('agent') == me)
        now, live = time.time(), None
        for r in [r for r in pending if (not r.get('quiet') if r.get('agent') == me else r.get('quiet') or now - float(r.get('ts') or 0) >= grace_sec)]:
            pending.remove(r)
            if r.get('quiet'):   # progress for an idle agent: it reads it at its next call
                continue
            live = board.rows() if live is None else live
            if ln := _line(r, me, live):
                out.append(ln)
                rung.append(r)
        return out
    wait_change(ready, [d], max_minutes * 60, min(grace_sec, 10), backstop=min(grace_sec, 10), names=False)
    if out or not quiet:
        _show(out or [f'WAKE none within {max_minutes:g} min: rerun bossy.py wake wait'], rung, me)   # before the state drops them
    held = [r for r in pending if r.get('quiet')]
    new = _unread(me) if held else ()
    for r in held:
        if r.get('key') in new:
            _show([_line(r, me, [])], [r], me)
    jsonio.write_atomic(cf, jsonio.compact({'offsets': offs, 'pending': [r for r in pending if r not in held]}))
    return 0 if out else 4


# ---- stop-wait: Stop (H1) and SubagentStop (H2) hooks
H1 = ('agents are live and no `bossy.py wake wait` runs: start `bossy.py wake wait -Loop` as one Monitor (timeout_ms 1800000), '
      'then end your turn (skills/bossy/SKILL.md E1)')
H2 = ('your wait has no waker: none of your background commands runs. Run the kit wait verb, or another command in the background (its exit wakes you), '
      'or board msg what you need, then end your turn (skills/crew/SKILL.md "Waits")')
H3 = ('your spawned agent still runs and its end notice reaches only a turn a background command keeps live: start '
      '`bossy.py wake wait -Agent <you> -MaxMinutes 55` (run_in_background), end your turn, stop it (TaskStop) on the notice; '
      'your report needs nothing from the agent: TaskStop it by the id your Agent call returned, never another task (skills/crew/SKILL.md "Waits")')
HELD = 'your background task reported or ended:'
# toolUseResult's own keys (shell, Monitor, Agent), or a shell result's first words (a workflow agent's transcript has no toolUseResult): the task id
# background_tasks shows; a quoted one is escaped
OWN_ID = re.compile(r'(?:"(?:backgroundTaskId|taskId|agentId)"\s*:\s*"|"content"\s*:\s*"Command [^"\\]{0,90}?\bID: )([\w-]+)')


LAST_IN = re.compile(r'"type":"(?:user|attachment)".*?"timestamp":"([^"]+)"')   # a row the agent got: its time
HOLD_SEC = 590   # settings.json gives the SubagentStop hook 620 s


def _own_run(j):
    """The running tasks this subagent started -> (tasks, its transcript's text; None: no transcript to read)."""
    try:
        with open(j.get('agent_transcript_path'), encoding='utf-8', errors='replace') as fh:
            tx = fh.read()
    except (OSError, TypeError):
        tx = None
    own, me = None if tx is None else set(OWN_ID.findall(tx)), j.get('agent_type')
    # the tasks are the parent session's (hooks doc "SubagentStop input"): keep the ones this agent started, never its own row
    return [t for t in _running(j) if (own is None or t.get('id') in own) and not ((j.get('agent_id') and t.get('id') == j.get('agent_id')) or (me and t.get('agent_type') == me))], tx


def _running(j):
    return [t for t in j.get('background_tasks') or [] if isinstance(t, dict) and str(t.get('status') or 'running').lower() in ('running', 'pending')]


def _final(j):
    """A final report (JSON) or a step runner: it never waits."""
    return j.get('agent_type') == 'steppy' or str(j.get('last_assistant_message') or '').strip().startswith(('{', '[', '```'))


def hold(j, seconds=HOLD_SEC):
    """A crew agent stops while its own work runs: wait here -> the block reason once a task ended, '' for a message or a TaskStop to it, the time, or nothing to wait for.
    The session's transcript says both: Claude Code queues each task's end there, a SendMessage names the agent's id."""
    main, me, ag = j.get('transcript_path'), str(j.get('agent_type') or ''), str(j.get('agent_id') or '')
    tr = str(j.get('agent_transcript_path') or '').replace('\\', '/')
    if _final(j) or '/workflows/' in tr or not (main and ag and re.fullmatch(r'[\w-]+', me) and osp.isfile(osp.join(paths.KIT_DIR, 'agents', me + '.md'))):
        return ''
    run, tx = _own_run(j)
    if tx is None or not run or not osp.isfile(main):
        return ''
    at, got, mine = max(0, osp.getsize(main) - 2 ** 20), {}, set(OWN_ID.findall(tx)) - {ag}   # mine: an ended one is not in run, its notice may be unread
    since = (LAST_IN.findall(tx) or [time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(time.time() - 5))])[-1]   # events up to the last row it got are read

    def ready():
        nonlocal at
        with open(main, 'rb') as fh:
            fh.seek(at)
            data = fh.read()
        cut = data.rfind(b'\n') + 1
        at += cut
        for ln in data[:cut].decode('utf-8', 'replace').splitlines():
            if not (when := re.search(r'"timestamp":"([^"]+)"', ln)) or when[1] <= since:
                continue
            if '"queue-operation"' in ln and '"enqueue"' in ln and (hit := mine & set(re.findall(r'<task-id>([\w-]+)</task-id>', ln))):
                got['end'] = hit.pop()
            elif ('"name":"SendMessage"' in ln and f'"to":"{ag}"' in ln) or ('"name":"TaskStop"' in ln and f'"task_id":"{ag}"' in ln):
                got['msg'] = True
        return bool(got)
    from _kit.os_ import wait_change
    wait_change(ready, [osp.dirname(main)], seconds, 2, backstop=10, names=False, min_gap=1)
    if 'msg' in got or 'end' not in got:
        return ''
    t = next((t for t in run if str(t.get('id')) == got['end']), {})
    return f"{HELD} {got['end']} ({str(t.get('description') or t.get('command') or t.get('agent_type') or '')[:80]}): read its result and go on"


WAIT_SAID = re.compile(r"(?i)\b(i.ll wait|i am waiting|waiting (for|on) \w+|until it (finishes|exits|lands)|(exit|notice) wakes? me|wakes? me)\b")


def stop_verdict(j, event, live=None, holder=None):
    """Hook input -> the block reason, '' to allow. live: the board's active rows; holder: another session holding the heartbeat (None: read)."""
    if not isinstance(j.get('background_tasks'), list) or (j.get('stop_hook_active') and event != 'subagent'):
        return ''
    if event == 'subagent':   # only the message's end says what comes next
        m, (run, tx) = str(j.get('last_assistant_message') or '').strip(), _own_run(j)
        why = ''
        if run and j.get('agent_type') != 'steppy' and all('agent' in str(t.get('type') or '').lower() for t in run):
            why = H3   # only spawned agents (revy) run: no shell to wake it
        elif not run and not _final(j) and WAIT_SAID.search(m[-300:]):
            why = H2
        at = lambda s: (tx or '').rfind('Stop hook feedback:\\n' + s[:40])
        told = j.get('stop_hook_active') and at(HELD) <= max(at(H2), at(H3))   # active after a hold's end too: that said nothing of this
        return '' if told else why
    run = _running(j)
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
    j = j if isinstance(j, dict) else {}
    if why := (event == 'subagent' and hold(j)) or stop_verdict(j, event):
        print(json.dumps({'decision': 'block', 'reason': why}))
    return 0
