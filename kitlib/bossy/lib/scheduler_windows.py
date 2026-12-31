"""scheduler_windows: adapter scheduler/windows of the OS heartbeat (os_timer.py; lib/os_timer.py used ScheduledTasks): Task Scheduler through
schtasks.exe + a task XML: this user while logged on; conhost --headless (no console flash); runs on battery, catches up after sleep, one instance.
Usage: os_timer imports it (registers itself). Exit codes: none (library).

Sections: L13-15 _cmd · L18-31 task_xml · L34-45 install · L48-53 uninstall · L56-68 status · L71-76 names · L79-95 run"""
import contextlib, csv, datetime, io, os, os.path as osp, re, time
from xml.sax.saxutils import escape, unescape

from _kit import adapters, paths
from bossy.lib import util


def _cmd(args):
    from bossy.lib import os_timer
    return os_timer.sched_cmd('schtasks', args)   # tests replace sched_cmd: no real scheduling


def task_xml(a):
    """Render Windows Task Scheduler XML definition for scheduled beat execution."""
    start = (datetime.datetime.now() + datetime.timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%S')
    lim = a['minutes']   # a tick only checks the dashboard server: it never outlives its interval
    con = osp.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'conhost.exe')
    return f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>claude-crew: tick.py keeps the dashboard server up (supervise.osTimer)</Description></RegistrationInfo>
  <Triggers><TimeTrigger><StartBoundary>{start}</StartBoundary><Enabled>true</Enabled><Repetition><Interval>PT{a['minutes']}M</Interval></Repetition></TimeTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT{lim}M</ExecutionTimeLimit><Enabled>true</Enabled></Settings>
  <Actions Context="Author"><Exec><Command>{escape(con)}</Command><Arguments>{escape(f'--headless "{a["exe"]}" {a["tick"]}')}</Arguments></Exec></Actions>
</Task>'''


def install(a, verb=None):
    """Install or update Windows Task Scheduler beat task via schtasks /Create."""
    f = osp.join(paths.kit_path('tmp', create=True), f"{a['name']}.xml")
    with open(f, 'w', encoding='utf-16') as fh:
        fh.write(task_xml(a))
    try:
        r = _cmd(['/Create', '/F', '/TN', a['name'], '/XML', f])
    finally:
        with contextlib.suppress(OSError):
            os.remove(f)
    if r['code']:
        raise RuntimeError(f"task create exit {r['code']}: {r['out']}")


def uninstall(a, verb=None):
    """Delete Windows Task Scheduler beat task if present."""
    if _cmd(['/Query', '/TN', a['name']])['code'] == 0:
        r = _cmd(['/Delete', '/F', '/TN', a['name']])
        if r['code']:
            raise RuntimeError(f"task delete exit {r['code']}: {r['out']}")


def status(a, verb=None):
    """Query status, schedule state, and last run result of Windows scheduled task."""
    r = _cmd(['/Query', '/TN', a['name'], '/V', '/FO', 'CSV', '/NH'])
    if r['code']:
        return {'installed': False}
    # CSV columns by position (labels are localized): host, name, next run, status, logon mode, last run, last result
    row = (next(csv.reader(io.StringIO(r['out'].strip())), None) or []) + [''] * 7
    xml = _cmd(['/Query', '/TN', a['name'], '/XML'])['out']
    m = re.search(r'<Interval>PT(?:(\d+)H)?(?:(\d+)M)?</Interval>', xml)
    last = util.parse_at(row[5])
    cmd = ' '.join(unescape(x, {'&quot;': '"', '&apos;': "'"}) for x in re.findall(r'<(?:Command|Arguments)>(.*?)</(?:Command|Arguments)>', xml, re.S))   # the XML: no localized label
    return {'installed': True, 'state': row[3], 'lastRun': last if last and last.year > 2000 else None, 'lastRunText': row[5], 'lastResult': row[6] or None,
            'nextRun': util.parse_at(row[2]), 'every': 60 * int(m.group(1) or 0) + int(m.group(2) or 0) if m else None, 'command': cmd}


def names(a, verb=None):
    """Every task's name (the folder's root backslash off)."""
    r = _cmd(['/Query', '/FO', 'CSV', '/NH'])
    if r['code']:
        raise RuntimeError(f"task list exit {r['code']}: {r['out']}")
    return [x[0].lstrip('\\') for x in csv.reader(io.StringIO(r['out'])) if x]


def run(a, verb=None):
    """Start the task now -> '' once it ended with 0 and tick.py wrote a fresh good result, else what went wrong."""
    from bossy.lib import os_timer
    t0 = util.now() - datetime.timedelta(seconds=1)   # a stored stamp may show whole seconds
    before = status(a).get('lastRunText')   # the text, not the date: day-first or month-first is the user's setting
    r = _cmd(['/Run', '/TN', a['name']])
    if r['code']:
        return f"task run exit {r['code']}: {r['out']}"
    st, tk, end = {}, {}, time.time() + 40   # param-ok: hang bound (a tick takes seconds)
    while time.time() < end:
        st, tk = status(a), os_timer.read_beat()
        at = util.parse_at(tk.get('lastTick'))
        fresh = at and at >= t0 and os_timer.TICK_OK.match(str(tk.get('result') or ''))   # conhost ends with 0 whatever tick.py returned
        if st.get('lastResult') == '0' and st.get('lastRunText') != before and fresh:   # never run: 267011; running: 267009
            return ''
        time.sleep(1)
    return f"last result {st.get('lastResult')}, last tick {tk.get('lastTick')} {tk.get('result')} after 40 s"


adapters.register('scheduler', 'windows', {'install': install, 'uninstall': uninstall, 'status': status, 'run': run, 'names': names})
