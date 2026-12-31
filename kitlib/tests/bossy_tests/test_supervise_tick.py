"""Supervise routing (server sweeps, heartbeat reads), ACT wake state, waiter, land-queue reap guard (area supervise).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-tick. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, subprocess, sys, time
import os.path as osp

import tempfile

import pytest

from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_shells as shells
from bossy.lib import supervise_tick as tk


def test_routing_server_sweeps_heartbeat_reads(kit_env, monkeypatch):
    """Owner 2026-12-07: -Collect (the server) runs the sweep; the session's heartbeat runs no section."""
    from bossy.lib import supervise as sv
    calls = []
    monkeypatch.setattr(sv, 'server_sweep', lambda json_=False: calls.append('server') or 0)
    monkeypatch.setattr(sv, 'heartbeat', lambda brief=False, json_=False, full=False: calls.append(('beat', brief)) or 0)
    assert sv.supervise(collect=True) == 0 and sv.supervise(brief=True) == 0 and sv.supervise() == 0
    assert calls == ['server', ('beat', True), ('beat', False)]


def test_heartbeat_reads_the_server_sweep_and_restarts_a_late_one(kit_env, monkeypatch, capsys):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'sweep', lambda *a, **k: pytest.fail('the heartbeat ran a sweep'))
    monkeypatch.setattr(sv, 'ensure_server', lambda: 'RESTARTED: its last sweep is 30 min old')
    owner = [act('DECISION dec-a-2, dec-b-6 (blocking, oldest 9 min): x?', 'DECISION'), act('DECISION dec-c-1 (blocking, oldest 9 min): y?', 'DECISION'),
             act('DECISION dec-j-2, dec-k-9 (blocking, oldest 70 min; 1 more next): z?', 'DECISION'),   # its named ids answered, one more waits
             act('SETTINGS OVERRIDE: steps.dev.merge auto in your user layer', 'SETTINGS')]   # answered between sweeps: only dec-c-1 stays open
    stuck = [dict(act(f'STUCK {a} (checky) ({r}): no progress', 'STUCK'), run=r, session=s) for a, r, s in
             (('t1', 'qa-9', 's1'), ('t2', 'qa-9', 's2'), ('t5', 'qa-5', None), ('t6', 'testy-hm', None), ('t8', 'qa-8', None))]
    bd = sv.paths.kit_path('board', create=True)   # board rows: s1 left since the sweep, s2 of the same run still open
    for s, st in (('s1', 'left'), ('s2', 'working')):
        with open(osp.join(bd, f'{s}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'session': s, 'run': 'qa-9', 'status': st}, fh)
    ld = sv.paths.kit_path('launches', create=True)   # steps: launch -Done after the sweep closed qa-5 (runDir) and a testy-hm; another testy-hm runs
    for n, (rn, rd, done) in enumerate((('testy-rm', 'D:/x/qa-runs/qa-5', '2026-12-07T08:05:00Z'), ('testy-hm', '', '2026-12-07T08:05:00Z'), ('testy-hm', '', None),
                                         ('testy-ab', 'D:/x/qa-runs/qa-8', '2026-12-07T07:55:00Z'))):   # qa-8 closed before the sweep: kept
        with open(osp.join(ld, f'self-testy-{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': rn, 'runDir': rd, 'completed': done}, fh)
    monkeypatch.setattr(sv, 'last_report', lambda: {'at': '2026-12-07T08:00:00Z', 'flags': [act('HANDOFF devy-1 (r1) 20 min ago, no fresh agent yet')] + owner + stuck})
    monkeypatch.setattr(sv, 'pending_decisions', lambda: [{'id': 'dec-c-1', 'question': 'ship c-1?'}, {'id': 'dec-q-3', 'question': 'ship q-3?'}])
    from bossy.lib import kit_admin
    monkeypatch.setattr(kit_admin, 'supervise_flags_settings', lambda auto_fix=False: [])
    monkeypatch.setattr(sv, 'dash_shell_path', lambda: '')
    assert sv.heartbeat(brief=True) == 0
    o = capsys.readouterr()
    assert o.out.startswith('SERVER RESTARTED: its last sweep is 30 min old') and 'HANDOFF' in o.out and 'NEXT=' in o.err
    assert 'ship c-1? / ship q-3?' in o.out and 'dec-a-2' not in o.out and 'dec-j-2' not in o.out and 'more next' not in o.out and 'SETTINGS OVERRIDE' not in o.out
    assert 't2 (checky)' in o.out and 't6 (checky)' in o.out and 't8 (checky)' in o.out and 't1 (checky)' not in o.out and 't5 (checky)' not in o.out
    assert sv.jsonio.read_json(sv.state_file())['coordAt']   # health OVERDUE reads the coordinator's mark
    from bossy.lib import supervise_report as srep
    srep.add_flag_ack('DECISION dec-c-1, dec-q-3', 'owner asked')   # a rebuilt line keeps the sweep's ack filter
    assert sv.heartbeat(brief=True) == 0 and 'ship c-1?' not in capsys.readouterr().out
    monkeypatch.setattr(sv, 'dash_shell_path', lambda: 'D:/x/supervise-report.html')   # html mode: the ACT · / WATCH · lines
    assert sv.heartbeat(brief=True) == 0 and sv.heartbeat(brief=True) == 0   # the same lines again: heads only, the cron prompt not repeated; -Full: whole
    capsys.readouterr()
    assert sv.heartbeat(brief=True) == 0
    o = capsys.readouterr()
    assert '(unchanged since ' in o.out and 'supervise -Brief -Full prints them whole' in o.out and 'HEARTBEAT_PROMPT=' not in o.err and 'HEARTBEAT_PROMPT unchanged' in o.err
    from bossy.lib import wake
    monkeypatch.setattr(wake, 'health_lines_wake', lambda: ['no wait runs'])   # the safety beat says what the box cannot: nobody listens
    assert sv.heartbeat(brief=True) == 0 and 'ACT · LISTENER: no wait runs' in capsys.readouterr().out
    monkeypatch.setattr(wake, 'health_lines_wake', lambda: None)
    sv.forget_brief()   # SessionStart (a compacted context): whole again, like -Full
    for k in ({}, {'full': True}):
        assert sv.heartbeat(brief=True, **k) == 0
        o = capsys.readouterr()
        assert '(unchanged since ' not in o.out and 'HEARTBEAT_PROMPT=' in o.err
    ls, seen = sv.brief_repeats(['ACT · A · x -> fix it', 'ACT · B · y -> fix it', 'report: u'], {}, '10:00')
    assert ls == ['ACT · A · x -> fix it', 'ACT · B · y -> the fix above', 'report: u'] and set(seen.values()) == {'10:00'}
    assert sv.supervise(ack='') == 2 and "-Ack '<flag start>'" in capsys.readouterr().out   # a bare -Ack names the form, no report (learn 2026-12-22)


@pytest.mark.real
def test_server_sweep_fixes_unless_paused(kit_env, monkeypatch, capsys):
    from bossy.lib import supervise as sv
    from bossy.lib import supervise_report as srep
    got = []

    def fake(**k):
        got.append(k['auto_fix'])
        s = sv.Sweep(time.time(), {}, k['auto_fix'])
        s.lines, s.wake, s.next_line = ['sweep: 1 s'], [], ''
        return s
    monkeypatch.setattr(sv, 'sweep', fake)
    monkeypatch.setattr(srep, 'write_supervise_report', lambda *a: None)
    pd = sv.paths.kit_path('pauses', create=True)
    assert sv.server_sweep() == 0
    for i, kind in enumerate(('kit', 'product')):   # a kind kit pause stops fixes as a product one does (real pause files)
        with open(osp.join(pd, f'p{i}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'run': '*', 'kind': kind, 'state': 'paused', 'at': '2026-12-07T08:00:00Z', 'reason': f'{kind} pause'}, fh)
        assert sv.server_sweep() == 0
        os.remove(osp.join(pd, f'p{i}.json'))
    assert got == [True, False, False] and 'stopped (kit pause): flags only, no fixes' in capsys.readouterr().out
    lk = osp.join(sv.paths.kit_path('cache', create=True), 'supervise-sweep.lock')   # an orphaned sweep child: another process (POSIX locks are per process)
    kid = subprocess.Popen([sys.executable, '-c', 'import sys; sys.path[:0] = [sys.argv[2]]; from _kit import locks; locks.try_hold(sys.argv[1]); print(1, flush=True); sys.stdin.read()',
                            lk, sv.paths.KITLIB], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert kid.stdout.readline().strip() == '1'
        assert sv.server_sweep() == 3 and capsys.readouterr().out.strip() == 'skipped: another sweep runs' and len(got) == 3
    finally:
        kid.stdin.close()
        kid.wait(10)


def test_mac_sweep_lock_removed_after_and_stale_taken(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv.sys, 'platform', 'darwin')
    monkeypatch.setattr(sv, '_server_sweep', lambda j: 0)
    lk = osp.join(sv.paths.kit_path('cache', create=True), 'supervise-sweep.lock')
    assert sv.server_sweep() == 0 and not osp.exists(lk)
    open(lk, 'w').close()
    os.utime(lk, (time.time() - 1000,) * 2)   # a crashed sweep's file: stale after 900 s
    assert sv.server_sweep() == 0 and not osp.exists(lk)
    open(lk, 'w').close()
    assert sv.server_sweep() == 3 and osp.exists(lk)


def test_sweep_reads_its_state_under_the_lock(kit_env, monkeypatch):
    """An unlocked read during another process's replace comes back empty (Windows): the state would be written over, the acks lost."""
    import contextlib
    from bossy.lib import supervise as sv
    held, reads = [], []

    @contextlib.contextmanager
    def locked(f, *a, **k):
        held.append(f)
        yield
        held.remove(f)
    real = sv.jsonio.read_json
    monkeypatch.setattr(sv.locks, 'locked', locked)
    monkeypatch.setattr(sv.jsonio, 'read_json', lambda f, *a: reads.append(f in held) or real(f, *a) if f == sv.state_file() else real(f, *a))
    monkeypatch.setattr(sv, '_beat', lambda sw, fix: None)
    sv.sweep(write=False)
    assert len(reads) >= 2 and all(reads)


def test_ram_cleanup_timeout_flags(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    from _kit import proc
    sw = sv.Sweep(time.time(), {}, True, 'server')
    sw.pct, sw.stale = 99, []
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(sw, 'bounded', lambda skill, a: [])
    monkeypatch.setattr(sv.proc, 'run_exe', lambda *a, **k: proc.ExeResult(-1, '', '', timed_out=True))
    import _kit.tracker as ktr
    from bossy.lib import kit_admin
    monkeypatch.setattr(ktr, 'flush_outbox', lambda: [])
    monkeypatch.setattr(kit_admin, 'weekly_tests', lambda idle: [])
    sv.sec_tracker_checks(sw)
    assert [f['what'] for f in sw.flags if f['level'] == 'WATCH'] == ['RAM 99%: bossy.py cleanup timed out']


def test_no_check_of_a_sweep_waits_for_its_child(kit_env, monkeypatch):
    """12-26: `track run` ran inside the sweep once its learned cost was under half the time left: 167 and 214 s, the flags were skipped."""
    from types import SimpleNamespace
    from _kit import proc, tracker
    from bossy.lib import kit_admin, supervise as sv, supervise_report
    started = []

    def spawn(argv, stdout=None, **k):
        started.append(' '.join(argv[4:6]))
        stdout.write(b'LAG T1\n')
        return SimpleNamespace(pid=999999999)
    monkeypatch.setattr(proc, 'spawn_hidden', spawn)
    monkeypatch.setattr(proc, 'run_exe', lambda *a, **k: pytest.fail(f'the sweep waited for {a}'))
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(tracker, 'flush_outbox', lambda: ['QUEUED comment T1 since 10:00: the tracker refused the login (HTTP 401): kept'])
    monkeypatch.setattr(kit_admin, 'weekly_tests', lambda idle: [])
    said = []
    monkeypatch.setattr(sv, 'track_flag', lambda sw, l: said.append(l))
    for n in (0, 1):   # the second round reads what the first one started
        sw = sv.Sweep(time.time(), {'sweep': {'v': 2, 'cost': {'bossy.py track run': 1, 'bossy.py cleanup -IfDue': 1}}}, True, 'server')
        sv.sec_tracker_checks(sw)
        assert said == ['LAG T1'] * n
        assert [f['level'] for f in sw.flags if 'refused the login' in f['what']] == ['ACT']   # a person logs in: never only an INFO line
    assert started.count('track run') == started.count('cleanup -IfDue') == 2
    monkeypatch.setattr(supervise_report, 'background_call', lambda name, *a, **k: [f'WATCH background {name} hung 31 min: stopped, started again'])
    sv.sec_tracker_checks(sw)   # a hung job is said, not dropped
    hung = ' '.join(f['what'] for f in sw.flags if f['level'] == 'WATCH')
    assert 'bossy.py track run hung' in hung and 'bossy.py cleanup -IfDue hung' in hung and said == ['LAG T1']


def test_sweep_state_write_keeps_a_beat_and_an_ack_made_during_it(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'next_beat', lambda sw: (15, 'base'))
    monkeypatch.setattr(sv, 'sec_dashboard', lambda sw: sw.state.update(pageAt='x'))
    old = {'coordAt': '2026-12-07T08:00:00Z', 'acks': {}}
    sw = sv.Sweep(time.time(), dict(old), True, 'server')
    with open(sv.state_file(), 'w', encoding='utf-8') as fh:   # the heartbeat and an -Ack wrote while the sweep ran
        json.dump({'coordAt': sv.paths.kit_stamp(), 'acks': {'disk 9': {'at': sv.paths.kit_stamp()}}, 'briefSeen': {'session': 's'}}, fh)
    sv._finish(sw, sw.state, sw.now, True)
    st = sv.jsonio.read_json(sv.state_file())
    assert st['coordAt'] != old['coordAt'] and 'disk 9' in st['acks'] and st['report'] and st['briefSeen'] == {'session': 's'}


@pytest.mark.parametrize('writer', ['sweep', 'beat', 'ack', 'session start'])
@pytest.mark.parametrize('copy', [True, False])
def test_no_writer_loses_a_broken_state_file(kit_env, monkeypatch, capsys, writer, copy):
    from bossy.lib import supervise as sv, supervise_report as srep
    monkeypatch.setattr(sv, 'next_beat', lambda sw: (15, 'base'))
    monkeypatch.setattr(sv, 'sec_dashboard', lambda sw: sw.state.update(pageAt='x', name='a\ud800'))   # a lone surrogate is saved too
    monkeypatch.setattr(sv, 'ensure_server', lambda: 'UP x')
    raw, f = '{"acks": {"disk 9"', sv.state_file()
    with open(f, 'w', encoding='utf-8') as fh:
        fh.write(raw)
    if not copy:
        os.mkdir(f + '.bad')
    sw = sv.Sweep(time.time(), {}, True, 'server')
    said = {'sweep': lambda: sv._finish(sw, sw.state, sw.now, True), 'beat': lambda: sv.heartbeat(brief=True), 'ack': lambda: srep.add_flag_ack('disk 9 is nearly full today'), 'session start': sv.forget_brief}[writer]()
    now = sv.jsonio.read_text(f)
    assert (now if not copy or writer == 'session start' else sv.jsonio.read_text(f + '.bad')) == raw
    if copy and writer != 'session start':
        assert sv.jsonio.read_json(f)[{'sweep': 'report', 'beat': 'coordAt', 'ack': 'acks'}[writer]]
        assert writer != 'sweep' or sv.jsonio.read_json(f)['name'] == 'a\ud800'
    assert writer != 'ack' or said.startswith('REFUSED') != copy


def act(what, kind=''):
    return {'level': 'ACT', 'what': what, 'action': 'do it', **({'kind': kind} if kind else {})}


def test_coordinator_act_wakes_twice_then_red(kit_env):
    st = {}
    assert len(tk.update_acts(st, [act('step failed: run r1 step build:A')], 0, {'workflows'})) == 1
    assert len(tk.update_acts(st, [act('step failed: run r1 step build:A')], 300, {'workflows'})) == 1
    f = act('step failed: run r1 step build:A')
    assert tk.update_acts(st, [f], 600, {'workflows'}) == [] and f['red'] is True
    assert tk.update_acts(st, [], 900, {'workflows'}) == [] and st['wake'] == {}   # gone -> dropped


def test_owner_act_rechecked_every_n_hours(kit_env):
    st, d = {}, act('DECISION dec-1 (blocking, oldest 3 min): ship?', 'DECISION')
    assert len(tk.update_acts(st, [d], 0, {'decisions'}, owner_recheck_hours=2)) == 1
    assert tk.update_acts(st, [dict(d)], 3600, {'decisions'}, owner_recheck_hours=2) == []
    assert len(tk.update_acts(st, [dict(d)], 7300, {'decisions'}, owner_recheck_hours=2)) == 1
    assert not st['wake'][tk.flag_key(d['what'])]['red']


def test_watch_never_wakes_and_unrun_section_keeps_act(kit_env):
    st = {}
    assert tk.update_acts(st, [{'level': 'WATCH', 'what': 'x', 'action': 'y'}], 0, {'board'}) == []
    tk.update_acts(st, [act('kit tests failed: 3 checks')], 0, {'kit tests'}, {tk.flag_key('kit tests failed: 3 checks'): 'kit tests'})
    assert tk.update_acts(st, [], 300, {'board'}) == [] and len(st['wake']) == 1   # heavy section did not run: kept
    tk.update_acts(st, [], 600, {'kit tests'})
    assert st['wake'] == {}


@pytest.mark.parametrize('lost', ['no time', 'crash', 'inner check', 'hook crash', 'late hook crash'])
def test_open_alarms_of_a_part_that_did_not_run_stay_in_the_report(kit_env, monkeypatch, lost):
    """N234: skipped or crashed, a section's open ACTs stay shown, marked with their last check, neither woken nor rung as new; decisions are read in every sweep."""
    from bossy.lib import supervise
    mode, now0, hooks_run = {}, 1790000000.0, supervise.hooks.run
    monkeypatch.setattr(supervise.hooks, 'targets', lambda p: [('dead', (lambda: 1 / 0) if lost == 'hook crash' else lambda: (x + 1 for x in 'a'))])   # late: in a generator's body, a TypeError

    def flags(sw):
        if mode.get('crash'):
            raise RuntimeError('host down')
        if mode.get('inner') and not sw.within('deploy plan'):
            return
        if mode.get('hook'):
            hooks_run('flags', sweep=sw)
        for x in mode['texts']:
            sw.flag('ACT', x, 'rebase it', kind='CONFLICT', who='devy-1')
    monkeypatch.setattr(supervise, 'SECTIONS', [('board', lambda sw: sw.flag('ACT', 'board says so', 'look')), ('flags', flags),
                                                ('decisions', lambda sw: sw.flag('ACT', 'DECISION dec-1: ship?', 'answer it', kind='DECISION'))])
    monkeypatch.setattr(supervise, 'next_beat', lambda sw: (20, 'test'))
    monkeypatch.setattr(supervise.hooks, 'run', lambda *a, **k: [])
    state, seen = {}, []
    for n, (cut, texts) in enumerate(((False, ['conflict in web!4', 'conflict in web!5']), (True, []), (True, []), (True, []), (False, ['conflict in web!4']))):
        now = now0 + 1800 * n
        mode.update(texts=texts, crash=cut and lost == 'crash', inner=cut and lost == 'inner check', hook=cut and 'hook' in lost)
        sw = supervise.Sweep(now, state)
        sw.cost, sw.starved = {'deploy plan': 9999}, []
        within = sw.within
        monkeypatch.setattr(sw, 'within', lambda name, w=within, c=cut: (sw.skipped.append(name) if name in ('flags', 'decisions') else w(name)) if c and lost == 'no time' else w(name))
        supervise._beat(sw, False)
        supervise._acks(sw)
        supervise._finish(sw, state, now, False)
        rang = tk.rings(state, sw.flags, now, lambda f: False)
        acts = {f['what']: f for f in sw.flags if f['level'] == 'ACT'}
        seen.append((sorted(w for w in acts if 'conflict' in w), 'DECISION dec-1: ship?' in acts, [x for x in sw.wake if 'conflict' in x and cut], [k for k, _ in rang if 'conflict' in k and n]))
        if cut:
            f = acts['conflict in web!4']
            assert (f['kind'], f['who'], f['red']) == ('CONFLICT', 'devy-1', False)
            assert f['action'] == f"from the check of {supervise.util.hhmm(tk.stored(now0))}, not checked again since: rebase it"
    both = ['conflict in web!4', 'conflict in web!5']
    state['wake'].update(old={'what': 'conflict in web!9', 'section': 'flags'}, off={'what': 'x', 'section': 'dropped part'})   # stored by older code; its section is gone
    assert not list(tk.kept_acts(state, {'flags'}, sw.flags))
    supervise._finish(sw, state, now + 60, False)
    assert not {'old', 'off'} & {*state['wake']}
    clock = [{'what': f'T1 {x}', 'section': 'flags', 'row': {'kind': 'TASK CLOCK', 'who': 'T1'}} for x in ('in review', 'building')]   # newest first
    assert [f['what'] for f in tk.kept_acts({'wake': dict(enumerate(clock))}, {'flags'}, [])] == ['T1 in review']
    assert seen == [(both, True, [], [])] + [(both, True, [], [])] * 3 + [(both[:1], True, [], [])], seen   # its part ran again: the settled one goes


def test_flag_key_sorts_lists_and_numbers():
    assert tk.flag_key('DECISION b, a (12 min)') == tk.flag_key('decision a, b (7 min)')
    assert tk.flag_key('slot wait 0.1 min, tree 7d0b40289, idle 5m') == tk.flag_key('slot wait 12.3 min, tree f0f9ac71, idle 2h')
    assert tk.flag_key('AREA TASK 9qtestk8a1h') != tk.flag_key('AREA TASK 9qtestk8a1z')


@pytest.mark.parametrize('text, other', [('STUCK devy-1: no tool call for {} min', 'devy-2'), ('CONFLICT web-app!172: {} files', 'web-app!173'), ('conflicts on !172 ({}%)', '!173'),
                                         ('DECISION dec-crash-261230120034808 (oldest {} h)', 'dec-crash-261230120034809'), ('SHELL pid 4410 of devy: quiet {} min', 'pid 4411')])
def test_a_number_that_names_a_thing_makes_two_alarms(text, other):
    """N36: two agents or MRs that differ in a number were one alarm: the second not shown, and an ack of one hid both; a grown count stays the same alarm."""
    from bossy.lib import supervise_report as srep
    name = re.search(r'(web-app)?!172|devy-1|dec-\S+|pid 4410', text)[0]
    a, grown, b = (dict(act(t), kind='', who='') for t in (text.format(5), text.format(40), text.format(5).replace(name, other)))
    key = tk.flag_key(a['what'])
    assert tk.flag_key(grown['what']) == key and tk.ring_key(grown) == tk.ring_key(a) != tk.ring_key(b)
    assert [f['what'] for f in srep.select_flags([a, grown, b], {}, None)] == [a['what'], b['what']]
    assert srep.acked(a, [key]) and srep.acked(grown, [key]) and not srep.acked(b, [key])


def test_no_check_after_the_board_marks_a_waiting_agent(kit_env, monkeypatch):
    """N37: an older loop marked each quiet agent crashed after 2 h, also one sec_board had just kept (it waits on its own job)."""
    from bossy.lib import board, kit_admin, supervise as sv
    from _kit import tracker
    row = osp.join(board.board_dir(), 'w1.json')
    with open(row, 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'devy-w', 'session': 'w1', 'run': 'r', 'status': 'working', 'beat': tk.stored(time.time() - 3 * 3600)}, fh)
    sw = sv.Sweep(time.time(), {}, True, 'server')
    sw.pct, sw.stale = 10, [dict(json.load(open(row, encoding='utf-8')), _file=row)]
    monkeypatch.setattr(sv, 'tracking', lambda: {})
    monkeypatch.setattr(sw, 'bounded', lambda skill, a: [])
    monkeypatch.setattr(tracker, 'flush_outbox', lambda: [])
    monkeypatch.setattr(kit_admin, 'weekly_tests', lambda idle: [])
    monkeypatch.setattr(sv, 'mark_left', lambda e, *a, **k: pytest.fail(f"marked {e['agent']}"))
    sv.sec_tracker_checks(sw)
    sw.pct = 99   # the clean-up at high memory names what it could not remove
    monkeypatch.setattr(sv.proc, 'kit_cmd', lambda *a, **k: sv.proc.ExeResult(0, 'freed 1 MB\nFAILED old folder: W:/x: in use\n', ''))
    sv.sec_tracker_checks(sw)
    assert [f['level'] for f in sw.flags if 'cleanup: ' in f['what']] == ['INFO', 'WATCH']


def test_a_new_red_item_rings_the_box_once(kit_env, monkeypatch, capsys):
    """Owner 2026-12-30: the server's sweep puts each new ACT into the coordinator's box, whatever its text counts, across restarts; not while its fix is under way."""
    from bossy.lib import board, land_jobs, supervise as sv, wake
    monkeypatch.setattr(sv, '_run', lambda *a, **k: None)
    monkeypatch.setattr(land_jobs, 'jobs', lambda *s: [{'branch': 'kit/b', 'agent': 'kitty-b'}])
    row = osp.join(board.board_dir(), 's1.json')
    clock = [time.time() - 86400]

    def beat(*flags, wait=True, minutes=10):
        clock[0] += 60 * minutes
        sw = sv.Sweep(clock[0], {})
        sw.flags = [dict(f) for f in flags]
        sv._finish(sw, sv.jsonio.read_json(sv.state_file(), {}) or {}, clock[0], True)   # each time from the file, as after a restart
        capsys.readouterr()
        if wait:
            wake.wake(max_minutes=0)
        return [ln.replace('WAKE coordinator sweep ', '') for ln in capsys.readouterr().out.splitlines() if not ln.startswith('WAKE none')]
    old, ram = act('old news'), act('RAM 91% used')
    orphan = dict(act('ORPHAN: slot X (f/a), idle 5 min', 'ORPHAN'), who='slot X', gate={'agent': 'devy-a', 'branch': 'f/a'})
    late = dict(act('TASK CLOCK t1: now build 3 min (devy-a)', 'TASK CLOCK'), who='devy-a (r), task t1', gate={'agent': 'devy-a', 'run': 'r'})
    with open(row, 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'devy-a', 'session': 's1', 'status': 'working'}, fh)
    assert beat(old) == []   # open before this code ran: told already
    watch = {'level': 'WATCH', 'what': 'w', 'action': 'x'}
    landing = dict(orphan, who='slot B', gate={'branch': 'kit/b'})
    assert beat(old, ram, act('disk C: 3.5 GB free'), orphan, late, landing, watch) == ['RAM 91% used -> do it', 'disk C: 3.5 GB free -> do it']   # one ring; a live agent or a landing has the rest
    assert beat(old, act('RAM 97% used'), act('disk C: 2 GB free')) == []   # a changed number is the same item
    os.remove(row)   # the agent is gone: its items are news now, whatever their text says next
    assert len(beat(orphan, late)) == 2
    assert beat(dict(orphan, what='ORPHAN: slot X (f/a), idle 15 min: wip pushed'), dict(late, what='TASK CLOCK t1: now review 9 min (devy-a)')) == []
    assert beat(act('DECISION dec-1: ship?', 'DECISION'), act('JOB STOPPED kit/c at tests', 'JOB STOPPED')) == []   # their own scripts rang them
    assert beat(act('gone soon'), wait=False) == []   # no wait runs: the row waits, none is lost
    assert beat() == ['gone soon -> do it']
    assert [beat(*f, wait=False) for f in [[act('fixed at once')]] + [[]] * 7] == [[]] * 8 and beat() == []   # gone an hour before a wait printed it
    assert beat(act('RAM 91% used')) == ['RAM 91% used -> do it']   # back after more than an hour: new
    assert beat(act('RAM 91% used'), minutes=480) == beat(act('RAM 91% used')) == []   # the server was down for a night
    for a, b in (('STALLED: checky-143 waits 5 min', 'STALLED: checky-150 waits 5 min'), ('JOB LATE kit/fix-2: 40 min', 'JOB LATE kit/fix-3: 40 min'),
                 ('ATTENTION web/app!10369 opened', 'ATTENTION web/app!10365 opened'), ('HANDOFF devy-3 (wave) 5 min', 'HANDOFF devy-4 (wave) 5 min')):
        assert len(beat(act(a))) == len(beat(act(a), act(b))) == 1 and beat(act(a.replace('5 min', '9 min')), act(b)) == []   # a numbered name is another item, a count is not


def test_reap_guard_land_queue(kit_env):
    st = {'held': {'kit-land': {'agent': 'kitty-7', 'session': 's7'}}, 'waiting': [{'lock': 'kit-land', 'agent': 'kitty-8', 'session': 's8', 'at': '2026-12-04T01:00:00Z'}]}
    land = sr.land_agents(st)
    assert not sr.reap_ok({'name': 'kitty-7'}, land) and not sr.reap_ok({'name': 'x', 'session': 's8'}, land)
    assert sr.reap_ok({'name': 'devy-1'}, land)
    assert not sr.reap_ok({'name': 'devy-1'}, land, pid=os.getpid(), made='2001-01-01T00:00:00Z')   # PID reuse: another start
    # a subagent's shell (name 'kitty', no session) working in the land holder's or a live board row's worktree stays
    st['held']['kit-land']['dir'] = 'D:\\wt\\kitty-7'
    keep = sr.held_dirs([{'status': 'working', 'worktrees': ['D:/wt/devy-2']}, {'status': 'left', 'worktrees': ['D:/wt/old']}], st)
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/kitty-7 && python -X utf8 kitlib/tests/kit_tests.py', dirs=keep)
    assert not sr.reap_ok({'name': 'kitty'}, land, cmd='python D:/wt/devy-2/kitlib/tests/kit_tests.py', dirs=keep)
    for c in ("cd '/d/wt/kitty-7' && python kitlib/tests/kit_tests.py", 'cd /d/wt/kitty-7;python x.py', 'x=$(cd /d/wt/kitty-7&&pwd)',
              'a >/d/wt/kitty-7/log', 'pushd /D/WT/KITTY-7>nul'):
        assert not sr.reap_ok({'name': 'kitty'}, land, cmd=c, dirs=keep), c
    assert sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/kitty-70 && python x.py', dirs=keep)
    assert sr.reap_ok({'name': 'kitty'}, land, cmd='cd /d/wt/old && python x.py', dirs=keep)


def test_leave_stops_only_own_shells(kit_env, tmp_path, monkeypatch):
    import datetime
    tx, other = str(tmp_path / 'p' / 'agent-a1.jsonl'), str(tmp_path / 'p' / 'agent-b2.jsonl')
    now = datetime.datetime.now(datetime.timezone.utc)
    cli = {'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'}
    sh = lambda pid, cmd, age=0: {'pid': pid, 'ppid': 1, 'name': 'bash.exe', 'cmd': f"bash -c eval '{cmd}'", 'created': now - datetime.timedelta(minutes=age)}
    procs = [cli, sh(11, 'python own.py'), sh(12, 'cd /d/wt/land-1 && python kitlib/tests/kit_tests.py'), sh(13, 'python D:/wt/devy-2/x.py'),
             sh(14, 'python before.py', age=30), sh(15, 'python theirs.py')]
    hits = {str(p): {'file': tx, 'bg': True} for p in (11, 12, 13, 14)} | {'15': {'file': other, 'bg': True}}
    me = {'agent': 'kitty-9', 'session': 's9', 'transcript': tx, 'joined': (now - datetime.timedelta(minutes=10)).isoformat()}
    board = [dict(me, status='left'), {'agent': 'devy-2', 'session': 's2', 'status': 'working', 'transcript': other, 'worktrees': ['D:/wt/devy-2']}]
    land = {'held': {'kit-land': {'agent': 'kitty-1', 'session': 's1', 'dir': 'D:\\wt\\land-1'}}}
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    killed = []
    sr.stop_left_shells(me, procs=procs, hits=hits, kill=lambda pid, tree: killed.append(pid), board=board, land_state=land)
    assert killed == [11]   # land holder's dir, another row's worktree, older than the join, another transcript: kept
    killed.clear()
    board.append({'agent': 'kitty-10', 'session': 's10', 'status': 'working', 'transcript': tx})   # a shared transcript
    sr.stop_left_shells(me, procs=procs, hits=hits, kill=lambda pid, tree: killed.append(pid), board=board, land_state=land)
    assert killed == [] and sr.stop_left_shells(dict(me, session=''), procs=procs, hits=hits, kill=lambda pid, tree: killed.append(pid), board=[]) == []
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: made is None)   # pid 11 reused since its start
    assert sr.stop_left_shells(me, procs=procs, hits=hits, kill=lambda pid, tree: killed.append(pid), board=board[:2], land_state=land) == [] and killed == []
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    monkeypatch.setattr(shells, '_transcript_root', lambda kind: {'dir': str(tmp_path / 'p')})   # tx is the coordinator's transcript
    assert sr.stop_left_shells(me, procs=procs, hits=hits, kill=lambda pid, tree: killed.append(pid), board=board[:2], land_state=land) == [] and killed == []


def test_a_live_row_owns_its_transcripts_shells(kit_env, tmp_path):
    """Two rows of one transcript, the later one left: the shells belong to the row still there (two land waits were killed)."""
    tx = str(tmp_path / 'p' / 'agent-a1.jsonl')
    row = lambda who, at, status: {'agent': who, 'transcript': tx, 'joined': f'2026-12-25T{at}:00Z', 'status': status}   # noqa: E731
    a, b = row('kitty-2', '10:00', 'working'), row('prof-2', '11:00', 'left')
    for board, want in (([a, b], ('kitty-2', False)), ([b, a], ('kitty-2', False)), ([dict(a, status='left'), b], ('prof-2', True))):
        o = shells.shell_owner(tx, board)
        assert (o['name'], o['finished']) == want


def test_leave_shell_by_holder_process_and_unshared_command(kit_env, monkeypatch):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    tx = 'D:/p/s/agent-a1.jsonl'
    procs = [{'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'}, {'pid': 2, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude'},
             {'pid': 11, 'ppid': 1, 'name': 'bash.exe', 'cmd': "bash -c 'python x.py'", 'created': now}]
    me = {'agent': 'kitty-9', 'session': 's9', 'transcript': tx, 'joined': (now - datetime.timedelta(minutes=5)).isoformat()}
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    monkeypatch.setattr(shells, '_transcript_root', lambda kind: {'dir': 'D:/p'})
    go = lambda e, h: (lambda k: (sr.stop_left_shells(e, procs=procs, hits={'11': h}, kill=lambda pid, tree: k.append(pid), board=[]), k)[1])([])  # noqa: E731
    assert go(dict(me, holderPid=1), {'file': tx, 'bg': True}) == [11]   # child of its holder: stopped
    assert go(dict(me, holderPid=2), {'file': tx, 'bg': True}) == []     # another agent process's shell
    assert go(dict(me, holderPid=1), {'file': tx, 'bg': True, 'shared': True}) == []   # same command in another transcript
    assert go(dict(me, holderPid=77), {'file': tx, 'bg': True}) == [11]   # holder is no agent CLI: transcript match decides


def test_shell_transcripts_flag_a_shared_command(kit_env, tmp_path, monkeypatch):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    line = lambda: json.dumps({'timestamp': now.isoformat().replace('+00:00', 'Z'), 'message': {'content': [  # noqa: E731
        {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'python -X utf8 long_job.py --all', 'run_in_background': True}}]}})
    monkeypatch.setattr(shells, '_transcript_root', lambda kind: {'dir': str(tmp_path), 'filter': '*.jsonl'})
    (tmp_path / 'a.jsonl').write_text(line() + '\n', encoding='utf-8')
    want = {'11': {'cmd': 'python -X utf8 long_job.py --all', 'created': now}}
    assert sr.find_shell_transcripts(want)['11']['shared'] is False
    (tmp_path / 'b.jsonl').write_text(line() + '\n', encoding='utf-8')
    assert sr.find_shell_transcripts(want)['11']['shared'] is True
    # the sweep: the finished owner's shell goes, the same command in a second transcript is nobody's to kill
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': 'devy-1' if tx else 'unknown', 'finished': bool(tx), 'coordinator': False, 'live': False, 'last': now - datetime.timedelta(hours=2)})
    monkeypatch.setattr(sr.proc, 'pid_alive', lambda pid, made=None: True)
    old = now - datetime.timedelta(hours=3)
    procs = [{'pid': 1, 'ppid': 0, 'name': 'claude.exe', 'cmd': 'claude', 'created': old}, {'pid': 11, 'ppid': 1, 'name': 'bash.exe', 'cmd': "bash -c eval 'python long_job.py'", 'created': old, 'cpu': 0.0}]
    killed = []
    key = f'11@{shells._iso(old)}'
    for shared, st in ((True, {}), (False, {}), (True, {'tx': 'D:/p/a.jsonl', 'bg': True}), (False, {'tx': 'D:/p/a.jsonl', 'bg': True})):   # st: stored before the mark was kept
        monkeypatch.setattr(shells, 'find_shell_transcripts', lambda want, shared=shared: {k: {'file': 'D:/p/a.jsonl', 'bg': True, 'shared': shared} for k in want})
        r = shells.shell_sweep({'shells': {key: st}} if st else {}, now, auto_fix=True, procs=procs, sampler=lambda pids: {}, gap_seconds=0, kill=lambda pid, tree: killed.append((shared, bool(st), pid)))
        assert not any('taskkill' in f['action'] for f in r['flags'])
    assert killed == [(False, False, 11), (False, True, 11)]
    monkeypatch.setattr(shells, 'reap_ok', lambda *a: False)   # it works in a held worktree: no kill, and the line says so
    r = shells.shell_sweep({}, now, auto_fix=True, procs=procs, sampler=lambda pids: {}, gap_seconds=0, kill=lambda *a: killed.append(a))
    assert len(killed) == 2 and [f['action'] for f in r['flags']] == ['no kill: it works in a worktree a live agent or a landing holds']
    monkeypatch.setattr(shells, 'find_shell_transcripts', lambda want: {k: {'file': 'D:/p/a.jsonl', 'bg': True, 'shared': True} for k in want})
    busy = [procs[0], {**procs[1], 'cmd': f"bash -c eval 'cd {(tmp_path / 'gone').as_posix()} && python long_job.py'"},   # busy, its folder gone, no proven owner: nobody to message
            {'pid': 12, 'ppid': 11, 'name': 'python.exe', 'cmd': 'python long_job.py', 'created': old, 'cpu': 5.0}]
    r = shells.shell_sweep({}, now, auto_fix=True, procs=busy, sampler=lambda pids: {}, gap_seconds=0, kill=lambda *a: killed.append(a))
    assert len(killed) == 2 and [f['action'] for f in r['flags']] == ['its owner is not proven: leave it']


def test_os_beat_reregisters_a_moved_tick_script(kit_env, monkeypatch):
    from _kit import jsonio
    from bossy.lib import os_timer as ot
    tp = ot.beat_args(5)['script']
    old = tp.replace(osp.join('kitlib', 'bossy', 'tick.py'), osp.join('skills', 'bossy', 'tick.py'))
    assert ot.stale_script(f'conhost --headless "py" -X utf8 "{old}"', tp) and not ot.stale_script(f'"py" -X utf8 "{tp}"', tp)
    assert not ot.stale_script('', tp)   # no command known: left alone
    from bossy.lib import scheduler_windows as sw
    csv_row = '"PC","\\x","12/22/2026 8:05:15 AM","Bereit","Nur interaktiv","12/22/2026 8:00:16 AM","0","N/A","conhost --headless "py" -X"'
    monkeypatch.setattr(ot, 'sched_cmd', lambda exe, args=(), stdin=None: {'code': 0, 'out': csv_row if 'CSV' in args else
                                                                             f'<Command>conhost</Command><Arguments>&quot;py&quot; &quot;{old}&quot;</Arguments>'})
    st = sw.status({'name': 'x'})
    assert st['command'] == f'conhost "py" "{old}"' and st['state'] == 'Bereit' and st['lastResult'] == '0' and st['lastRun'].minute == 0   # by column, no label
    jsonio.write_state(ot.beat_file(), {'installed': True, 'gate': 'tick-py', 'lastTick': ot.paths.kit_stamp('stored', ot.util.now() - ot.datetime.timedelta(minutes=20))})
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'windows')
    monkeypatch.setattr(ot.adapters, 'invoke', lambda *a: {'installed': True, 'state': 'Ready', 'command': ''})
    assert 'stale' in ot.os_beat_health()   # no minutes stored: osTimerTickMinutes (5) -> stale after 12 min, not heartbeatMinutes' 242
    jsonio.write_state(ot.beat_file(), {'installed': True, 'gate': 'tick-py', 'minutes': 5, 'lastTick': '2026-01-01T00:00:00Z'})
    monkeypatch.setattr(ot, 'adapter_name', lambda: 'windows')
    monkeypatch.setattr(ot, '_is_worktree', lambda: False)
    monkeypatch.setattr(ot.adapters, 'invoke', lambda *a: {'installed': True, 'state': 'Ready', 'command': f'"py" "{old}"'})
    seen = []
    monkeypatch.setattr(ot, 'set_beat', lambda on, m=0: seen.append(on) or 'installed: x')
    assert 'moved tick.py' in ot.os_beat_health() and seen == [True]


def test_sweep_skipped_sections_go_first_next_round(kit_env):
    from bossy.lib import supervise as sv
    st = {'sweep': {'v': 2, 'cost': {'stats': 30, 'tags': 5, 'storage': 15}, 'starved': []}}
    sw = sv.Sweep(time.time(), st, budget=40)
    sw.deadline = time.time() + 20
    assert not sw.within('stats') and sw.within('tags') and sw.within('board')   # stats' 30 s does not fit
    sw.deadline = time.time() - 1
    assert not sw.within('scope') and not sw.within('board')
    st['sweep'] = sw.learn()
    assert st['sweep']['starved'] == ['stats', 'scope', 'board']
    sw = sv.Sweep(time.time(), st, budget=40)
    sw.deadline = time.time() + 25
    assert not sw.within('storage') and sw.within('tags')   # 15 s + the starved reserve min(12.5, 30) > 25; 5 + 12.5 fits
    sw.cur, sw.deadline = 'tags', time.time() + 1
    assert sw.within('tags')   # a step inside the running section: time left is enough
    sw.cur = ''
    sw.deadline = time.time() - 5
    assert sw.within('stats') and sw.within('board')   # starved: up to 10 s past the deadline
    sw.ran.update({'stats': 10.0, 'board': 1.0})
    nx = sw.learn()
    assert nx['starved'] == ['storage', 'scope'] and nx['cost']['stats'] == 24.0   # scope not reached: kept
    order = [n for n, _ in sv.due_sections(['flags', 'retro', 'practice', 'orphans'])]   # what they read comes before them
    assert order[:8] == ['workflows', 'board', 'status rows', 'memory', 'guards', 'flags', 'retro', 'storage'] and order[-1] == 'practice'
    assert sv.due_sections([]) == sv.SECTIONS and sorted(order) == sorted(n for n, _ in sv.SECTIONS)


def test_dashboard_page_outside_budget(kit_env, monkeypatch):
    from bossy.lib import supervise as sv
    monkeypatch.setattr(sv, 'SECTIONS', [])
    monkeypatch.setattr(sv, 'sec_dashboard', lambda s: s.state.__setitem__('pageAt', sv.stored(s.now)))
    sw = sv.sweep(budget=0)   # budget spent before the page: written every sweep
    assert 'dashboard data' in sw.ran and sw.state['pageAt']

    def boom(s):
        raise OSError('disk full')
    monkeypatch.setattr(sv, 'sec_dashboard', boom)
    sw = sv.sweep(budget=0)
    assert 'dashboard data' in sw.learn()['starved'] and any(f['what'].startswith('dashboard data section failed') for f in sw.flags)
    from _kit import log
    hit = [r for r in log.read_log(['calls']) or [] if r.get('event') == 'section-failed']
    assert hit and hit[-1]['section'] == 'dashboard data' and 'in boom' in hit[-1]['stack']   # the WATCH's "calls log has the stack" holds


def test_sweep_calls_process_scanner_once(kit_env, monkeypatch):
    import types
    import psutil
    from _kit import os_
    from bossy.lib import supervise as sv, supervise_resources as sr, supervise_stats as sstats
    scans, got = [], {}
    fake_p = types.SimpleNamespace(info={'pid': 7, 'ppid': 1, 'name': 'node.exe', 'cmdline': ['node.exe', 'app.js'],
                                         'exe': 'node.exe', 'create_time': 1700000000.0, 'memory_info': types.SimpleNamespace(rss=1024, private=512),
                                         'cpu_times': types.SimpleNamespace(user=1.0, system=0.5)})
    monkeypatch.setattr(psutil, 'process_iter', lambda *a, **kw: scans.append(1) or [fake_p])
    monkeypatch.setattr(os_, '_nt_procs', lambda: {7: {'ppid': 1, 'name': 'node.exe', 'ws': 1024, 'private': 512, 'start': 133444736000000000, 'cpu': 1.5}})

    def readers(s):   # _run turns an exception into a flag: collect here, assert after the sweep
        got.update(r=sr.sweep_procs(), s=sstats.sweep_procs(), o=os_.sys_procs())
        got['f'] = sr.sweep_procs(fresh=True)

    monkeypatch.setattr(sv, 'SECTIONS', [('readers', readers)])
    monkeypatch.setattr(sv, 'sec_dashboard', lambda s: None)
    sv.sweep(write=False)
    assert len(scans) == 2 and os_.PROC_MEMO is None   # three readers share one scan, fresh=True rescans; cleared after sweep
    r, st = got['r'][0], got['s'][0]
    assert set(r) == {'pid', 'ppid', 'name', 'cmd', 'created', 'ws', 'cpu'} and r['created'].tzinfo is not None and r['cpu'] == 1.5
    assert set(st) == {'Id', 'ParentId', 'Name', 'CommandLine', 'Created', 'Cpu', 'WorkingSet'} and st['Created'].tzinfo is None
    assert st['Name'] == 'node' and st['WorkingSet'] == 1024 and len(got['o']) == 1 and len(got['f']) == 1
    sv.sweep(write=False)
    assert len(scans) == 4   # never cached across sweeps


def test_a_hook_that_does_not_load_is_named_and_the_others_run(tmp_path, monkeypatch, capsys):   # hooks.run: a sweep check never vanishes silently
    import types
    from bossy.lib import hooks
    (tmp_path / 'half_written.py').write_text('def f(:\n', encoding='utf-8')
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(hooks.HOOKS, 'x', ['no_such_module:f', 'half_written:f', 'json:no_such_name', 'os:getcwd'])
    assert hooks.run('x') == [os.getcwd()]
    err = capsys.readouterr().err
    assert all(f'hook {t}: ' in err for t in ('no_such_module:f', 'half_written:f', 'json:no_such_name'))
    got = []
    monkeypatch.setitem(hooks.HOOKS, 'x', ['no_such_module:f', 'builtins:divmod', 'os:getcwd'])   # not loaded, raises, runs
    assert hooks.run('x', sweep=types.SimpleNamespace(phase=lambda t: None, flag=lambda *a: got.append(a))) == [os.getcwd()]
    assert [(a[0], a[1].split()[2]) for a in got] == [('WATCH', 'no_such_module:f'), ('WATCH', 'builtins:divmod')]


def _family():
    """Two agents under one CLI: 11 -> 21 -> 31 is a1's, 12 -> 22 is b2's; 23: a1's with its shell gone; 40: the owner's program."""
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    row = lambda pid, ppid, name, cmd: {'pid': pid, 'ppid': ppid, 'name': name, 'cmd': cmd, 'created': now}  # noqa: E731
    return [row(1, 0, 'claude.exe', 'claude'), row(11, 1, 'bash.exe', "bash -c eval 'python D:/w/compare.py --all'"), row(12, 1, 'bash.exe', "bash -c eval 'python D:/w/other.py --all'"),
            row(21, 11, 'python.exe', 'python D:/w/compare.py --all'), row(31, 21, 'python.exe', 'python --multiprocessing-fork x'), row(22, 12, 'python.exe', 'python D:/w/other.py --all'),
            row(23, 999, 'python.exe', f"python {sr.paths.kit_path('agents')}/revy-9/loop.py"), row(24, 11, 'java.exe', 'java -jar build.jar'), row(25, 11, 'qemu-system-x86_64.exe', 'qemu-system-x86_64.exe -port 5554'), row(40, 998, 'python.exe', 'python D:/owner/model.py')]


SNAP = shells._snap   # the real look: the fixture below turns it off


def test_a_process_is_read_while_it_lives():
    me, up = SNAP(os.getpid())[:2]
    assert (me['pid'], me['cwd'], up['pid']) == (os.getpid(), os.getcwd(), me['ppid']) and me['cmd'] and me['created']
    assert SNAP(2 ** 31 - 2) == []
    assert [shells._script_path({'name': 'python.exe', 'cmd': c}) for c in ('python D:/w/a.py -x', 'python a.py', 'python -c 1')] == ['D:/w/a.py', '', '']


@pytest.fixture(autouse=True)
def made_up_workspace(monkeypatch):
    """The memory lines' made-up processes: D:/w is their workspace, and no real process is looked up for them."""
    real = shells._roots
    monkeypatch.setattr(shells, '_roots', lambda: real() | {'d:/w/'})
    monkeypatch.setattr(shells, '_snap', lambda pid: [])


def test_a_big_process_is_named_once_to_its_agent(kit_env, monkeypatch):
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': tx, 'coordinator': False, 'live': True})
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    monkeypatch.setattr(shells, '_marked', lambda pid: False)
    sent, gb = [], 2 ** 30
    big = [(31, 'python.exe', 49 * gb, 's'), (21, 'python.exe', 5 * gb, 's'), (22, 'python.exe', 6 * gb, 's'), (23, 'python.exe', 9 * gb, 's'), (24, 'java.exe', 9 * gb, 's'), (11, 'node.exe', 9 * gb, 's'), (25, 'qemu-system-x86_64.exe', 9 * gb, 's'), (40, 'python.exe', 9 * gb, 's')]
    hits = {p: {'file': f, 'cmd': c, 'at': _family()[0]['created'].isoformat(), 'shared': f == 'b2'} for p, f, c in (
        (31, 'a1', 'python D:/w/compare.py --all'), (21, 'a1', 'python D:/w/compare.py --all'), (22, 'b2', 'python D:/w/other.py --all'), (40, 'a1', 'wc -l D:/owner/model.py'))}
    go = lambda: shells.name_big(big, 4, procs=_family(), hits=hits, send=lambda *a: sent.append((a[1], a[2])))  # noqa: E731
    lines = go()
    assert [to for to, _ in sent] == ['a1', 'coordinator', 'revy-9', 'coordinator', 'coordinator']   # an owner in doubt: the coordinator alone
    assert 'python.exe pid 31 holds 49.0 GB (compare.py)' in lines[0] and 'also over it: pid 21' in lines[0] and 'Its agent ends it' in lines[0]
    assert '(loop.py)' in lines[1] and all('the coordinator checks' in x and 'agent ends' not in x for x in lines[1:]) and not re.search(r'pid (11|24|25|40)', ' '.join(lines))   # node, a build's java, a phone lane, the owner's program
    assert go() == [] and len(sent) == 5


OWN = [(12, 1, 'bash.exe', "bash -c eval 'python D:/w/loop.py --all'"), (500, 12, 'python.exe', 'python D:/w/loop.py --all')]
ORPHAN = [(500, 900, 'python.exe', 'python D:/w/loop.py --all')]
GONE = 'python D:/w/loop.py --all --left'
CASES = [   # what runs (started 300 s ago, or as given), when A's call came (s ago) and what it was, B's call, whose the line says it is ('': not known, None: no line), proven
    ('own shell', OWN, (301, 'python D:/w/loop.py --all'), None, 'a', True),
    ('own, in the guard wrapper', [(12, 1, 'bash.exe', 'bash -c eval \'{ python D:/w/loop.py --all\n} | tee "D:/k/inline-1.txt" | awk "NR < 200 { print } END { a very long tail of the wrapper }"\''), OWN[1]],
     (301, 'python D:/w/loop.py --all'), None, 'a', True),
    ('own, unbuffered by the guard', [(12, 1, 'bash.exe', "bash -c eval 'cd D:/w && PYTHONUNBUFFERED=1 timeout 600 python loop_all.py --all'"), (500, 12, 'python.exe', 'python loop_all.py --all')],
     (301, 'cd D:/w && timeout 600 python loop_all.py --all'), None, 'a', True),
    ('own, an escaped quote', [(12, 1, 'bash.exe', """bash -c eval 'python -c "x = \\"abc\\"; import loop_module_all"'"""), (500, 12, 'python.exe', 'python -c x')],
     (301, 'python -c "x = \\"abc\\"; import loop_module_all"'), None, 'a', True),
    ('its agent left', [(12, 1, 'bash.exe', f"bash -c eval '{GONE}'"), (500, 12, 'python.exe', GONE)], (301, GONE), None, 'a', False),
    ('an orphan with its code from stdin', [(500, 900, 'python.exe', 'python -')], (301, 'python - <<PY'), None, '', False),
    ('under timeout in a loop, its path in a variable', ORPHAN, (301, 'F=D:/w; for i in 1; do timeout 600 python $F/loop.py --all; done'), None, '', False),
    ('under timeout, long after the call', [(12, 1, 'bash.exe', "bash -c eval 'timeout 600 python \"D:/w/loop.py\" --out \"D:/w/o.txt\"'", 300), (490, 900, 'timeout.exe', 'timeout.exe 600 python D:/w/loop.py --out D:/w/o.txt', 100),
                                            (500, 490, 'python.exe', 'python D:/w/loop.py --out D:/w/o.txt', 100)], (301, 'timeout 600 python "D:/w/loop.py" --out "D:/w/o.txt"'), None, 'a', False),
    ('under a nested shell', [(12, 1, 'bash.exe', "bash -c eval 'bash -c \"python D:/w/loop.py --all\"'"), (490, 900, 'bash.exe', 'bash.exe -c "python D:/w/loop.py --all"'), (500, 490, 'python.exe', 'python D:/w/loop.py --all')],
     (301, 'bash -c "python D:/w/loop.py --all"'), None, 'a', False),
    ('under timeout in two live shells', [*((n, 1, 'bash.exe', "bash -c eval 'timeout 600 python D:/w/loop.py --all'", 300) for n in (12, 13)), (490, 900, 'timeout.exe', 'timeout.exe 600 python D:/w/loop.py --all', 100),
                                          (500, 490, 'python.exe', 'python D:/w/loop.py --all', 100)], (301, 'timeout 600 python D:/w/loop.py --all'), (301, 'timeout 600 python D:/w/loop.py --all'), '', False),
    ('own orphan, code on the command line', [(500, 900, 'python.exe', 'python -c "import loop_module; loop_module.go()"')], (301, 'python -c "import loop_module; loop_module.go()"'), None, 'a', False),
    ("the owner's, read by a live shell", [(12, 1, 'bash.exe', "bash -c eval 'wc -l D:/w/loop.py --all; sleep 900'"), *ORPHAN], (301, 'wc -l D:/w/loop.py --all; sleep 900'), None, None, False),
    ('two ran it', OWN, (301, 'python D:/w/loop.py --all'), (302, 'python D:/w/loop.py --all'), '', False),
    ('called after its start', OWN, (290, 'python D:/w/loop.py --all'), None, '', False),
    ('its call in no transcript, a work folder', [(12, 1, 'bash.exe', "bash -c eval 'python {work}/revy-9/loop.py'"), (500, 12, 'python.exe', 'python {work}/revy-9/loop.py')], (301, 'git status'), None, 'revy-9', False),
    ('own orphan', ORPHAN, (301, 'cd D:/w && nohup python D:/w/loop.py --all &'), None, 'a', False),
    ("the owner's, only read", ORPHAN, (301, 'wc -l D:/w/loop.py --all'), None, None, False),
    ("the owner's, only written", ORPHAN, (301, 'echo "python D:/w/loop.py --all"'), None, None, False)]


@pytest.mark.parametrize('rows, mine, other, who, sure', [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_a_line_names_the_agent_whose_call_ran_it(kit_env, monkeypatch, tmp_path, rows, mine, other, who, sure):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    ago = lambda s: now - datetime.timedelta(seconds=s)  # noqa: E731
    for name, call in (('a', mine), ('b', other)):
        msg = call and {'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': call[1]}}]}}
        recs = [{'timestamp': ago(call[0]).isoformat().replace('+00:00', 'Z'), **msg}] if call else [{'type': 'api-request-blob', 'message': {'content': [
            {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': mine[1]}}]}}]   # an untimed copy is no call
        (tmp_path / f'{name}.jsonl').write_text(''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in recs), encoding='utf-8')
    monkeypatch.setattr(shells, '_transcript_root', lambda kind: {'dir': str(tmp_path), 'filter': '*.jsonl'})
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': osp.basename(tx)[0], 'coordinator': False, 'live': mine[1] != GONE})
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    monkeypatch.setattr(shells, '_marked', lambda pid: '$F' in mine[1] or '<<' in mine[1])
    work = str(sr.paths.kit_path('agents')).replace(os.sep, '/')
    procs = [dict(zip(('pid', 'ppid', 'name', 'cmd', 'created'), (*r[:3], r[3].replace('{work}', work), ago(s)))) for r, s in [((1, 0, 'claude.exe', 'claude'), 9999), *((r, (*r, 300)[4]) for r in rows)]]
    lines = shells.name_big([(500, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=procs, send=lambda *a: None)
    assert [x.split(':')[0] for x in lines] == ([] if who is None else [f"MEMORY of {who or 'an agent not known'}"])
    assert not lines or ('Its agent ends it' in lines[0], 'the coordinator checks' in lines[0]) == (sure, not sure)


@pytest.mark.parametrize('windows', [1, 2])
def test_two_open_windows_leave_the_coordinators_process_in_doubt(kit_env, monkeypatch, windows):
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': 'coordinator', 'coordinator': True})
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    for n in range(windows):
        with open(osp.join(sr.paths.kit_path('live-sessions', create=True), f's{n}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'session': f's{n}'}, fh)
    hit = {'file': 'c', 'cmd': 'python D:/w/compare.py --all', 'at': _family()[0]['created'].isoformat()}
    line, = shells.name_big([(21, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=_family(), hits={21: hit}, send=lambda *a: None)
    assert ('Its agent ends it' in line) == (windows == 1)


@pytest.mark.parametrize('body', ['python - <<PY\nd = { 1: 2 }\n' + 'x = 1\n' * 24 + 'PY', 'echo ' + '{ a' * 8000, 'echo ' + '{ a ' * 8000 + '\n} | tee "out.txt"'], ids=['one brace', 'many', 'many and a tee'])
def test_a_long_text_with_braces_is_read_at_once(body):
    t = time.perf_counter()
    assert shells._own_text(f"bash -c eval '{body}'") == body and time.perf_counter() - t < 1   # was: twice the time per line


def test_a_line_shows_no_secret_that_looks_like_a_script(kit_env, monkeypatch):
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': 'a1', 'coordinator': False, 'live': True})
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    made_up = ['https://bob:Zq7.sh@host.example/x', 'https://host.example/hook/Zq7.js', '"https://host.example/my files/Zq7.js"', '"https://host.example/hook/"$(id -u)/Zq7.js',
               'bob:Zq7.py@host.example/x', 'Zq7.sh:pw@host.example', '--jwt eyJhbGciOi.eyJzdWIi.sh', '--token="Zq7.sh"', '-m tool --password Zq7.sh', '-m tool -p Zq7.sh', '--auth Zq7.sh D:/w/loop.py',
               """-c "import requests; requests.get(urljoin('https://host.example/hook/', 'Zq7.js'))" """, r'-m tool "{\"url\":\"https:\/\/host.example\/hook\/Zq7.js\"}"']
    shown = {'D:/w/loop.py --all': 'loop.py', '"D:\\my files\\loop.py" --all': 'loop.py', '-u loop.py': 'loop.py', "'./a/loop.mjs'": 'loop.mjs',   # ref-ok: made-up command lines
             'D:/w/k=1/loop.py -p Zq7.sh': 'loop.py', 'D:/w/.pnpm/vite@5.0.0/bin/vite.js --port 3': 'vite.js', '@scope/cli/bin/ng.js serve': 'ng.js',
             '-X utf8 D:/w/loop.py https://bob:Zq7.sh@host.example/x': 'loop.py', '-ExecutionPolicy Bypass -File D:/w/loop.ps1 --token Zq7.sh': 'loop.ps1'}   # ref-ok: made-up command lines
    wrong = []
    for i, (args, want) in enumerate([*((a, 'arguments not shown') for a in made_up), *shown.items()]):
        procs = [_family()[0], _family()[1], dict(_family()[3], cmd=f'python.exe {args}')]
        hits = {21: {'file': 'a1', 'cmd': 'python D:/w/compare.py --all', 'at': _family()[0]['created'].isoformat()}}
        line, = shells.name_big([(21, 'python.exe', 5 * 2 ** 30, f's{i}')], 4, procs=procs, hits=hits, send=lambda *a: None)
        wrong += [args] if f'({want})' not in line else []
    assert wrong == []
    procs = [_family()[0], _family()[1], dict(_family()[3], name='timeout.exe', cmd='timeout.exe 600 python D:/w/loop.py -p Zq7.sh'), dict(_family()[4], cmd='python.exe D:/w/loop.py -p Zq7.sh')]
    line, = shells.name_big([(31, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=procs, hits={31: hits[21]}, send=lambda *a: None)
    assert '(loop.py)' in line   # below a wrapper
    assert shells.own_script({'name': 'powershell.exe', 'cmd': 'powershell.exe "Connect-It -Password Zq7 -File run.ps1"'}) == ''   # ref-ok: a command as its first argument


@pytest.mark.parametrize('known', [True, False])
def test_a_line_shows_no_arguments(kit_env, monkeypatch, known):
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': 'a1', 'coordinator': False, 'live': True})
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    monkeypatch.setattr(shells, '_marked', lambda pid: True)
    base, call = _family(), 'PGPASSWORD=typed tool --word=$W --all-of-it'
    procs = [base[0], dict(base[1], cmd=f"bash -c eval '{call}'"), dict(base[3], ppid=11 if known else 999, name='tool.exe', cmd='tool.exe --word=expanded.ts --all-of-it')]
    hits = {21: {'file': 'a1', 'cmd': call, 'at': base[0]['created'].isoformat()}} if known else {}
    line, = shells.name_big([(21, 'tool.exe', 5 * 2 ** 30, 's')], 4, procs=procs, hits=hits, send=lambda *a: None)
    assert 'expanded' not in line and 'typed' not in line and '(arguments not shown)' in line and ('Its agent ends it' in line) == known


FILM = 'python D:/Media/.claude/kitlib/film.py'
PLACES = [   # the process's command line, its cwd, its shell's CLI cwd ('' = no CLI above: an orphan), placed outside
    ('script path', FILM, '', '', True), ('working folder', 'python film.py', 'D:/Media', '', True), ('parent chain', 'python -', '', 'D:/Media', True),
    ('our CLI above', FILM, 'D:/Media', 'D:/w', False), ('our folder', FILM, 'D:/w/a', '', False), ('nothing known', 'python film.py', '', '', False),
    ('our path in the command', 'python film.py --out D:/w/a','D:/Media', 'D:/Media', False), ('CLI folder not known', 'python film.py', 'D:/Media', '?', False),
    ('temp folder', 'python film.py', 'TEMP', '', False),('tmp script, folder not known', 'python /tmp/film.py', '', '', False)]


@pytest.mark.parametrize('cmd, cwd, cli, outside', [c[1:] for c in PLACES], ids=[c[0] for c in PLACES])
def test_a_process_proven_outside_the_workspace_wakes_nobody(kit_env, monkeypatch, cmd, cwd, cli, outside):
    monkeypatch.setattr(shells, '_cwd', lambda pid: {1: cli.strip('?'), 500: tempfile.gettempdir() if cwd == 'TEMP' else cwd}.get(pid, ''))
    monkeypatch.setattr(shells, '_marked', lambda pid: True)
    base = _family()[0]
    under = [base, dict(base, pid=12, ppid=1, name='bash.exe', cmd="bash -c eval 'x'")] if cli else []
    procs = [*under, dict(base, pid=500, ppid=12 if cli else 900, name='python.exe', cmd=cmd)]
    sent = []
    lines = shells.name_big([(500, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=procs, hits={}, send=lambda *a: sent.append(a))
    assert (lines, sent) == ([], []) if outside else lines[0].startswith('MEMORY of an agent not known')


@pytest.mark.parametrize('case', ['our live shell', 'our transcript', 'our transcript, sub-folder', 'another call ran it'])
def test_an_orphan_of_ours_that_left_the_workspace_still_wakes(kit_env, monkeypatch, case):
    base, cmd = _family()[0], 'python D:/Media/big.py'
    monkeypatch.setattr(shells, '_cwd', lambda pid: {1: 'D:/w', 500: 'D:/Media', 12: 'D:/Media'}.get(pid, ''))
    monkeypatch.setattr(shells, '_marked', lambda pid: True)
    monkeypatch.setattr(shells, 'shell_owner', lambda tx, board: {'name': 'a1', 'coordinator': False, 'live': True})
    procs, hits = [dict(base, pid=500, ppid=900, name='python.exe', cmd=cmd)], {}
    if case == 'our live shell':   # Git Bash's timeout cut the parent link: the CLI is above the shell only
        procs += [base, dict(base, pid=12, ppid=1, name='bash.exe', cmd=f"bash -c eval 'timeout 900 {cmd}'")]
    elif case.startswith('our transcript'):
        from _kit import config
        tx = osp.join(config.claude_project_dir(sr.paths.main_clone()) + ('-sub' if 'sub' in case else ''), 's.jsonl')
        monkeypatch.setattr(shells, '_snap', lambda pid: [dict(procs[0], cwd='D:/Media', tx=tx)])
    else:   # a call two transcripts ran: whose it is is not proven
        hits = {500: {'file': 'a1', 'cmd': cmd, 'at': base['created'].isoformat(), 'shared': True}}
    lines = shells.name_big([(500, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=procs, hits=hits, send=lambda *a: None)
    assert [x.split(':')[0] for x in lines] == ['MEMORY of an agent not known']


def test_every_folder_an_agent_works_in_is_a_root(kit_env, monkeypatch):
    import types
    from _kit import config
    conf = types.SimpleNamespace(workspace='D:/a', repos_root='D:/b', worktree_roots=['D:/c', 'D:/d'], claude_project_dir='D:/e')
    with monkeypatch.context() as mp:   # conftest clears conf's cache after the test
        mp.setattr(config, 'conf', lambda kit=None: conf)
        assert {f'd:/{n}/' for n in 'abcde'} <= shells._roots()


def test_an_unplaced_script_wakes_once_then_counts_and_an_ended_one_is_recorded(kit_env, monkeypatch):
    monkeypatch.setattr(shells, '_cwd', lambda pid: '')
    monkeypatch.setattr(shells, '_marked', lambda pid: True)
    row = lambda pid: {'pid': pid, 'ppid': 900, 'name': 'python.exe', 'cmd': 'python words.py', 'created': _family()[0]['created'], 'cwd': ''}
    monkeypatch.setattr(shells, '_snap', lambda pid: [row(pid), dict(row(900), ppid=0, name='bash.exe', cmd='bash -c words')])
    kinds = []
    go = lambda pid: shells.name_big([(pid, 'python.exe', 5 * 2 ** 30, 's')], 4, procs=[], hits={}, send=lambda *a: kinds.append(a[3]))   # it ended before the full look
    assert '(words.py)' in go(500)[0] and '2 times since' in go(501)[0] and '3 times since' in go(502)[0]
    assert kinds == ['rule', 'report', 'report']   # a report rings nobody
    later = time.time() + shells.AGAIN_SEC + 1
    with monkeypatch.context() as mp:
        mp.setattr(shells.time, 'time', lambda: later)
        go(503)
    assert kinds[-1] == 'rule'   # a day on: it wakes again
    from _kit import jsonio, log
    seen = next(o for o in jsonio.read_jsonl(log.log_file('calls')) if o.get('event') == 'mem-big')
    assert (seen['program'], seen['script'], seen['ppid'], seen['parent']) == ('python.exe', 'words.py', 900, 'bash.exe')
    assert 'bash -c words' not in json.dumps(seen)   # no other argument: it may hold a secret


@pytest.mark.parametrize('pct, wakes', [(95, True), (50, False)])
def test_low_free_memory_of_the_machine_still_wakes(kit_env, monkeypatch, pct, wakes):
    import types
    from bossy.lib import hooks, supervise
    monkeypatch.setattr(hooks, 'run', lambda *a, **k: [])
    flags = []
    supervise.sec_guards(types.SimpleNamespace(pct=pct, mem={}, auto_fix=False, phase=lambda t: None, add=lambda x: None, flag=lambda *a: flags.append(a[0])))
    assert flags == (['ACT'] if wakes else [])


def test_the_agent_mark_is_read_from_the_process(monkeypatch):
    import psutil, types
    envs = {7: {'CLAUDECODE': '1'}, 8: {'PATH': 'x'}, 10: {'MSYSTEM': 'MINGW64', 'PATH': 'x'}, 11: {'MSYSTEM': 'MINGW64', 'HOME': 'x'}}   # 9 has ended; 10: Git Bash's own sort
    monkeypatch.setattr(psutil, 'Process', lambda pid: types.SimpleNamespace(environ=lambda: envs[pid]))
    assert [shells._marked(pid) for pid in (7, 8, 9, 10, 11)] == [True, False, False, True, False]


def test_started_by_reads_the_shell_or_the_orphans_own_arguments(kit_env, monkeypatch):
    monkeypatch.setattr(shells, 'find_shell_transcripts', lambda want: want)
    procs = _family()
    got = {k: v['cmd'] for k, v in shells.started_by([31, 23, 40], procs + [dict(procs[3], pid=50, ppid=1)]).items()}
    assert got[31] == 'python D:/w/compare.py --all' and got[23].endswith('loop.py') and got[40] == 'D:/owner/model.py'
    assert not shells.started_by([50], procs + [dict(procs[3], pid=50, ppid=1)])   # the CLI's own server: no agent's


@pytest.mark.parametrize('native', [True, False])
def test_private_rows_hold_this_process(monkeypatch, native):
    import psutil
    from _kit import os_
    if not native:
        monkeypatch.setattr(os_, 'IS_WINDOWS', False)
    row, again = (next(r for r in os_.private_rows() if r[0] == os.getpid()) for _ in range(2))
    assert row[3] and row[3] == again[3]   # the start tells a reused pid
    m = psutil.Process().memory_info()
    assert row[1].lower().startswith('python') and abs(row[2] - getattr(m, 'private', m.rss)) < 64 * 2 ** 20
