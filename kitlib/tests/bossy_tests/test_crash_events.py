"""crash (bossy/lib/crash.py) over time: every order of events up to a length, on four small worlds, against a record of the truth kept here; and
the orders a review found, by name. Usage: python -X utf8 kitlib/tests/kit_tests.py --area crash-events; deeper: CRASH_DEPTH=3.
Exit codes: pytest's (0 pass, 1 a test failed)."""
import contextlib, datetime, io, os, re
import os.path as osp

import pytest

from _kit import jsonio, paths, stops
from bossy.lib import board, crash, crash_gate, launch, start, util
from crafty.lib import checkpoint

DEPTH = int(os.environ.get('CRASH_DEPTH') or 2)
WORLDS = {   # name -> (run, its workflow or none, areas, [(agent, type, task)])
    'one agent': ('rx', '', [], [('devy-x', 'devy', 'abc12340')]),
    'one kitty': ('rk', '', [], [('kitty-k', 'kitty', 'abc12340')]),
    'qa run': ('qa-1', 'testy', [], [('checky-1', 'checky', 'abc12340'), ('checky-2', 'checky', 'abc12341')]),
    'areas': ('wave', 'buildy', ['api', 'devy-api'], [('devy-api', 'devy', 'abc12340'), ('devy-devy-api', 'devy', 'abc12341'), ('shippy-api', 'shippy', 'abc12340'), ('checky-9', 'checky', 'abc12349')])}


class World:
    def __init__(self, desk, monkeypatch, name):
        self.desk, self.mp, self.name = desk, monkeypatch, name
        self.run, self.wf, self.areas, self.agents = WORLDS[name]
        self.t = datetime.datetime(2026, 12, 20, 8, 0, tzinfo=datetime.timezone.utc)
        self.pid, self.log = 1, []
        self.toks, self.live, self.over, self.yes, self.lost = {}, set(), set(), set(), set()   # the truth: agent -> its board session; at work; finished or dropped; may start; its work is cut
        self.launch, self.closed, self.n, self.handed, self.covered = '', False, 0, set(), set()
        self.tick(0)
        monkeypatch.setattr(start, '_owed', lambda *a: None)
        monkeypatch.setattr(start, 'finished', lambda us, seconds: {u['key'] for u in us} if osp.exists(self.seen_done()) else set())
        if self.wf:
            self.record(self.run, {'run': self.run, 'agents': [{'id': a, 'items': f'abc1234{n} x', 'area': f'part {n}'} for n, a in enumerate(self.areas)]} if self.areas else {'runDir': f'D:/qa/{self.run}'})
        for a, _, _ in self.agents:
            self.e_join(a)

    def tick(self, minutes=1):
        self.t += datetime.timedelta(minutes=minutes)
        os.environ['KIT_NOW'] = self.t.isoformat()

    def out(self, f, *a, **k):
        with contextlib.redirect_stdout(io.StringIO()) as h:
            f(*a, **k)
        return h.getvalue()

    def record(self, run, args):
        from _kit import proc
        jsonio.write_state(osp.join(paths.kit_path('launches', create=True), f'self-{run}.json'), {'run': run, 'at': paths.kit_stamp(), **proc.holder(), 'script': f'D:/k/workflows/{self.wf}.js', 'args': args})
        launch._ARGS.clear()
        self.launch = run

    def seen_done(self):
        return osp.join(paths.KIT_DIR, 'seen-done')

    # -- snapshot
    def save(self):
        self.root, files = paths.KIT_DIR, {}
        for d, _, fs in os.walk(self.root):
            for f in fs:
                with open(osp.join(d, f), 'rb') as h:
                    files[osp.join(d, f)] = h.read()
        return files, set(self.desk.dead), self.t, dict(self.toks), *(set(x) for x in (self.live, self.over, self.yes, self.lost)), self.launch, self.closed, self.n, list(self.log), self.desk.me['pid'], set(self.handed), set(self.covered)

    def back(self, s):
        for d, _, fs in os.walk(self.root):
            for f in fs:
                if osp.join(d, f) not in s[0]:
                    os.remove(osp.join(d, f))
        for f, b in s[0].items():
            with contextlib.suppress(OSError), open(f, 'rb') as h:
                if h.read() == b:
                    continue
            os.makedirs(osp.dirname(f), exist_ok=True)
            with open(f, 'wb') as h:
                h.write(b)
        self.desk.dead.clear()
        self.desk.dead.update(s[1])
        self.t, self.toks, self.live, self.over, self.yes, self.lost, self.launch, self.closed, self.n, self.log, self.desk.me['pid'] = s[2], dict(s[3]), *(set(x) for x in s[4:8]), *s[8:11], list(s[11]), s[12]
        self.handed, self.covered = set(s[13]), set(s[14])
        launch._ARGS.clear()
        self.tick(0)

    # -- events: each says False when it cannot happen now
    def e_join(self, a=None):
        """It joins under its name: at first, on his yes, or again after it finished."""
        a = a or self.agents[0][0]
        if a in self.live or self.lost & {a} and a not in self.yes:
            return False
        _, typ, task = next(x for x in self.agents if x[0] == a)
        text = self.out(board.board, 'join', type_=typ, agent=a, run=self.run, items=[task], **({'resume': True} if a in self.toks and typ != 'kitty' else {}))
        got = re.search(r'SESSION (\S+)', text)
        assert got, (self.log, text)
        self.toks[a] = got[1]
        self.out(checkpoint.checkpoint, agent=a, run=self.run, step='build', evidence='x', next='ship')
        self.live.add(a)
        for s in (self.over, self.lost, self.yes):
            s.discard(a)

    def e_beat(self):
        """The last cut agent is resumed in its old window and beats."""
        a = self.agents[-1][0]
        if a in self.live or a not in self.lost or not osp.exists(osp.join(board.board_dir(), f'{self.toks[a]}.json')):
            return False
        self.out(board.board, 'beat', session=self.toks[a])
        self.live.add(a)
        self.lost.discard(a)
        self.yes.discard(a)

    def e_cut(self):
        self.lost |= self.live
        self.yes -= self.live | self.handed
        self.live.clear()
        self.handed.clear()
        if self.n and not self.closed:
            self.yes -= self.covered
        self.desk.crash()
        launch.mark_cut()

    def e_leave(self):
        a = self.agents[0][0]
        if a not in self.live:
            return False
        self.out(board.board, 'leave', session=self.toks[a])
        self.live.discard(a)
        self.over.add(a)

    def e_handoff(self):
        a = self.agents[-1][0]
        if a not in self.live:
            return False
        self.out(board.board, 'leave', session=self.toks[a], handoff='D:/h.md')
        self.live.discard(a)
        self.lost.add(a)
        self.yes.add(a)   # its own session goes on with it, till that dies
        self.handed.add(a)

    def _ask(self, pick):
        seen = []
        o = crash.refresh(seen)
        if not o:
            return False
        self.out(start.start, ask=o['id'])
        if not (o := crash.refresh(seen := [])):   # all of it looks finished now
            return False
        us = crash.options(o, *seen)
        pick = pick or str(us[-1]['n'])
        self.out(start.start, ask=o['id'], pick=pick)
        self.may(u for u in us if pick == 'all' or str(u['n']) == pick)

    def may(self, us):
        for u in us:
            self.yes |= {m['name'] for m in u['members']} & self.lost

    def e_all(self):
        return self._ask('all')

    def e_none(self):
        return self._ask('none')

    def e_one(self):
        return self._ask('')

    def _rest(self):
        seen = []
        crash.refresh(seen)
        return next(((a, u) for a in seen[0] for u in a['units'] if any(m['state'] in ('pending', 'left out') for m in u['members']) and u not in crash.options(a, *seen)), None)

    def e_later(self):
        """His later word for one he left out, an older or a built one, by its number."""
        if not (hit := self._rest()):
            return False
        self.out(start.start, ask=hit[0]['id'], pick=str(hit[1]['n']))
        self.may([hit[1]])

    def e_drop(self):
        if not (hit := self._rest()):
            return False
        self.out(start.start, ask=hit[0]['id'], drop=str(hit[1]['n']))
        self.over |= {m['name'] for m in hit[1]['members']}

    def e_stop(self):
        if stops.stops():
            return False
        stops.add_stop('run', self.run)

    def e_lift(self):
        if not stops.stops():
            return False
        stops.clear_stops([s['id'] for s in stops.stops()])

    def e_relaunch(self):
        """The Workflow call his yes printed is made: a new run on the old one's brief."""
        if not self.wf or self.n or not self.lost & self.yes or not any(not r.get('completed') for r in self.records()):
            return False
        took = [a for a in self.areas if f'devy-{a}' in self.yes]
        if self.areas and not took:
            return False
        self.n, self.closed = 1, False
        self.covered = {a for a, _, _ in self.agents if a in self.yes and (not self.areas or any(a in (f'devy-{x}', f'shippy-{x}') for x in took))}
        self.record(f'{self.run}-b', {'run': f'{self.run}-b', 'brief': f'D:/b/{self.run}.resume.md', **({'agents': [{'id': a, 'items': f'abc1234{self.areas.index(a)} x', 'area': 'x'} for a in took]} if took else {})})

    def e_close(self):
        """The relaunch comes to its end and is closed."""
        if not self.n or self.closed or any(util.holder_alive(r) is False for r in self.records() if r['run'] == f'{self.run}-b'):
            return False
        for r in self.records():
            if r['run'] == f'{self.run}-b' or not self.areas:
                util.update_entry(r['_file'], lambda x: {**x, 'completed': paths.kit_stamp()})
        launch._ARGS.clear()
        self.closed = True
        self.over |= self.covered & self.yes - self.live

    def records(self):
        return util.read_json_files(paths.kit_path('launches'))

    def _clean(self, *folders):
        kept = crash.kept()   # a living agent's row is young; that of one who left is not, however long its session lives
        for d in folders:
            for e in os.scandir(paths.kit_path(d, create=True)):
                if osp.normcase(osp.abspath(e.path)) not in kept and not any(self.toks[a] in e.name for a in self.live) and not (d == 'agents' and e.name in self.live):
                    for f in [osp.join(e.path, x) for x in os.listdir(e.path)] if e.is_dir() else [e.path]:
                        os.remove(f)
        launch._ARGS.clear()

    def e_cleanup(self):
        self._clean('launches', 'board', 'decisions', 'agents')

    def e_lose(self):
        """Launch records and rows lost by force, however much they are needed; not an untaken handoff's of a living session: only a cleanup removes rows, and it keeps that one."""
        if self.live or self.handed:
            return False
        for d in ('launches', 'board'):
            for r in util.read_json_files(paths.kit_path(d)):
                os.remove(r['_file'])
        launch._ARGS.clear()
        self.launch = ''

    def e_looks(self):
        """Host and tracker show all of it as finished, or no longer: named, never asked, dropped or started."""
        if osp.exists(self.seen_done()):
            os.remove(self.seen_done())
        else:
            jsonio.write_atomic(self.seen_done(), 'x')

    def e_31h(self):
        if self.live:
            return False
        self.tick(31 * 60)

    def do(self, e):
        self.tick()
        self.log.append(e)
        if getattr(self, 'e_' + e)() is False:
            return False
        self.tick()
        board.set_crashed()
        launch.mark_cut()
        crash.refresh()

    # -- what must hold
    def check(self):
        seen, bad = [], []
        o = crash.refresh(seen)
        opts = crash.options(o, *seen) if o else []
        shown = {m['name'] for u in opts for m in u['members'] if m['state'] == 'pending'}
        text = self.out(util.emit, crash.lines()) + self.out(start.start, list_=True)
        held = bool(stops.stops())
        for a, _, task in self.agents:
            gate, area = crash_gate.ask_first(a, self.run), re.sub(r'^\w+?-', '', a) if self.areas else self.run if self.wf else a   # a run without areas is named as one
            open_ = a in self.lost and a not in self.over
            if a in self.live and (a in shown and not self.closed or gate and 'whole' not in gate):
                bad.append(f'{a} works, yet it is asked about ({a in shown}) or held ({gate})')
            if open_ and not held and a not in shown and a not in text and not (re.search(rf'(?<![\w-]){re.escape(area)}(?![\w-])', text)) and not (a in self.yes and self.n and a in self.covered) and not (a in self.yes and any(r.get('handoffBrief') and util.holder_alive(r) for r in board.rows() if r['agent'] == a)):
                bad.append(f'{a} is open and nobody names it')
            if open_ and a not in self.yes and not gate:
                bad.append(f'{a} is cut, he said no yes, and its gate is free')
            if open_ and a not in self.yes and not (crash_gate.ask_first(task=task) and crash_gate.ask_first(a)):
                bad.append(f'{a} is cut, he said no yes, and its gate is free by its task {task} or its bare name')
            if open_ and a in self.yes and gate and not held and a not in self.areas:   # one name of an area and of another's agent: both wait
                bad.append(f'{a} has his yes and waits: {gate}')
        keep = self.save()
        for a, typ, task in self.agents:   # the join itself: held as long as he said no yes, but for a helper that a living relaunch brings back
            if a not in self.lost or a in self.over or held or a in self.areas:
                continue
            brought = self.areas and a == self.agents[-1][0] and self.n and not self.closed and any(r['run'] == f'{self.run}-b' and util.holder_alive(r) and not r.get('completed') for r in self.records())
            got = self.out(board.board, 'join', type_=typ, agent=a, run=self.run, items=[task], resume=typ != 'kitty')
            if ('HELD' in got) == (a in self.yes or bool(brought)):
                bad.append(f'{a} joins: his yes {a in self.yes}, brought back {bool(brought)}: {got[:200]}')
            self.back(keep)
            if a not in self.yes and not brought:
                got = self.out(board.board, 'join', type_=typ, agent='other-9', run=self.run, items=[task])
                if 'HELD' not in got:
                    bad.append(f'the work of {a} goes on as other-9 without his yes: {got[:200]}')
                self.back(keep)
        assert not bad, f'{self.name}: {" > ".join(self.log)}: {bad}\n{text}'
        for line in text.splitlines():
            m = re.match(r'(?:older|not picked after the crash|build ended, not confirmed): .*?\((\S+)(?: (\S+))?\): bossy.py start -Ask (\S+) -Pick (\d+) ', line)
            if m and not held:
                got, who = self.out(start.start, ask=m[3], pick=m[4]), m[2] or ''
                mine = {who, f'devy-{who}'} | {x['name'] for a in seen[0] if a['id'] == m[3] for u in a['units'] if str(u['n']) == m[4] for x in u['members']}
                named = set(re.findall(r'-Agent (\S+)', got)) | set(re.findall(r'Work unit (\S+?)\.kit#', got))
                assert named <= mine and ('Agent(' in got or 'Workflow(' in got or 'NOT STARTED' in got), f'{self.name}: {" > ".join(self.log)}: {line}\nstarts {named}:\n{got}'
                self.back(keep)


EVENTS = [k[2:] for k in vars(World) if k.startswith('e_') and k != 'e_cut']


@pytest.fixture
def world(desk, monkeypatch):
    monkeypatch.setenv('KIT_NOW', '2026-12-20T08:00:00+00:00')
    return lambda name: World(desk, monkeypatch, name)


def _walk(w, depth):
    if not depth:
        return 0
    here, n = w.save(), 0
    for e in ['cut', *EVENTS]:
        if w.do(e) is not False:
            w.check()
            n += 1 + _walk(w, depth - 1)
        w.back(here)
    return n


@pytest.mark.parametrize('first', ['cut', *EVENTS])
@pytest.mark.parametrize('name', WORLDS)
def test_in_every_order_all_cut_work_is_asked_or_named_and_waits_for_his_yes(world, name, first):
    w = world(name)
    w.do('cut')
    w.check()
    if w.do(first) is False:
        return
    w.check()
    _walk(w, DEPTH - 1)


ORDERS = {   # orders a review found, each once wrong
    'an old clean row ends nobody (t1)': ('one agent', 'leave join cut'),
    'a qa run whose first agent finished is asked (t2)': ('qa run', 'leave cut'),
    'a helper is asked after its areas (t3)': ('areas', 'cut none'),
    'a split relaunch leaves its picked area free (t4)': ('areas', 'cut one relaunch close'),
    'old work holds no other work (t5)': ('areas', 'cut 31h cut all'),
    'a second cut after a pick went on': ('one agent', 'cut all join cut'),
    'a kitty goes on by its start line, then a second cut': ('one kitty', 'cut all join cut'),
    'a relaunch cut before its agents joined': ('qa run', 'cut all relaunch cut'),
    'an area relaunch cut before its agents joined': ('areas', 'cut all relaunch cut'),
    'an agent with his yes named as another area': ('areas', 'cut none later join'),
    'a stop lifted': ('one kitty', 'cut all stop lift'),
    'a cleanup before the answer, a week later': ('areas', 'cut 31h cleanup 31h cleanup all'),
    'back by a beat, cut again': ('one agent', 'cut beat cut'),
    'a handoff nobody took, its session lives on past a cleanup': ('one agent', 'handoff cleanup cut all'),
    'the same of an agent once cut': ('one agent', 'cut beat handoff cleanup cut all'),
    'a handoff, the session dies, records lost': ('one agent', 'handoff cut lose all'),
    'looks finished, his word, cut again': ('one agent', 'cut looks later join cut'),
    'an area looks finished, then no longer': ('areas', 'cut looks 31h cleanup looks all')}


@pytest.mark.parametrize('order', ORDERS)
def test_a_named_order(world, order):
    name, events = ORDERS[order]
    w = world(name)
    for e in events.split():
        assert w.do(e) is not False, e
        w.check()
