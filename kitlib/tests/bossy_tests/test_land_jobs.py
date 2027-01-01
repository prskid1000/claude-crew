"""The finish job (bossy.lib.land_jobs): what `land finish` refuses, the review gate, the chain to LANDED, stops, hold and resume, and a
fault table: the chain is killed before and after every state write and every outside effect and must end as the run nobody touched.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area land-jobs. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, subprocess, sys, threading, time, types
import os.path as osp

import pytest

import _kit
from helpers import answer, cut_runs, git, join

BR = 'kit/a'


class Kill(BaseException):
    """The step's process is gone."""


class World:
    """A throwaway kit repo with one ready branch; the tests, the train and the verbs the job calls are stand-ins with the real effect on repo and state."""
    def __init__(self, mp, main, lj, lt, crash_gate, board, sr):
        self.mp, self.main, self.lj, self.lt, self.sr = mp, str(main), lj, lt, sr
        self.at, self.kill, self.green, self.tests, self.ride = 0, 0, False, [(0, '')], ['LANDED']
        self.crash, self.rows, self.did, self.left = '', {'T1': '- [ ]'}, [], []
        self.wt = osp.join(osp.dirname(self.main), 'wt-a')
        g = self.g
        g('checkout', '-q', '-b', 'main')
        self.write(self.main, 'f.txt', 'base')
        g('push', '-q', 'origin', 'main')
        g('worktree', 'add', '-q', '-b', BR, self.wt, 'main')
        self.write(self.wt, 'a.txt', 'a')
        self.sha = git(self.wt, 'rev-parse', 'HEAD').stdout.strip()
        mp.setattr(lt, 'main_root', lambda: self.main)
        mp.setattr(lj, 'crash_hold', lambda j, once=None: self.crash)
        mp.setattr(lt, 'lander_red', lambda d, b, a=(): ([] if self.green else ['x'], []))
        mp.setattr(lt, 'land_board', self.effect('board', self.land_board))
        mp.setattr(lt, 'ensure_conductor', lambda: '')
        mp.setattr(lj, 'dir_tests_running', lambda d: False)
        mp.setattr(lj, '_kit_tests', self.effect('tests', self.kit_tests))
        mp.setattr(lj, '_kit', self.effect('verb', self.verb))
        mp.setattr(lj, '_drop_branch', self.effect('branch', self.drop_branch))
        mp.setattr(lj, '_live_clone', lambda: 'live clone current')
        mp.setattr(sr, 'send_board_msg', self.effect('msg', sr.send_board_msg))
        mp.setattr(lj, '_write', self.effect('save', lj._write))
        mp.setattr(lj, '_leave', lambda *a: self.left.append(a) or 0)
        mp.setattr(lj, '_server', lambda: 'the server runs it')
        mp.setattr(lj, 'PAUSE', 0)

    def g(self, *a, d=None):
        return git(d or self.main, *a).stdout.strip()

    def write(self, d, f, text):
        with open(osp.join(d, f), 'w', encoding='utf-8') as fh:
            fh.write(text + '\n')
        git(d, 'add', '.'), git(d, 'commit', '-qm', f'{f} {text}')

    def effect(self, name, fn):
        def run(*a, **k):
            self.tick()
            self.did.append(name)
            r = fn(*a, **k)
            self.tick()
            return r
        return run

    def tick(self):
        self.at += 1
        if self.at == self.kill:
            raise Kill

    def kit_tests(self, j):
        code, out = self.tests.pop(0) if len(self.tests) > 1 else self.tests[0]
        self.green = self.green or code == 0
        return code, out

    def land_board(self, agent, session, d, br, after, alone, sha=''):
        assert sha == self.sha and self.green
        self.lt.train_state(lambda s: s.update(boarded=[dict(branch=br, head=sha, agent=agent, session=session, dir=d, at=self.lt.paths.kit_stamp())]))
        return 0

    def train(self):
        """The conductor's turn: what is boarded lands (its commit is made again on main) or bounces."""
        for e in self.lt.riding(self.lt.train_state().get('boarded') or []):
            res = self.ride.pop(0) if len(self.ride) > 1 else self.ride[0]
            if res == 'LANDED':
                self.g('commit', '-q', '--allow-empty', '-m', 'main moved')
                self.g('cherry-pick', e['head'])
                tip = self.g('rev-parse', 'HEAD')
                self.g('push', '-q', 'origin', 'main')
                git(e['dir'], 'reset', '-q', '--keep', tip)
                self.lt.train_record('t', self.lt.util.now(), e, result='LANDED', sha=tip[:12], tip=tip)
            else:
                self.lt.train_record('t', self.lt.util.now(), e, result='BOUNCED', why=res, **({'stop': 'st-1'} if res == 'stop' else {}))

    def verb(self, *a):
        if 'todo' in a:
            if a[3] == 'show':
                return (0, f"{self.rows[a[5]]} {a[5]} · x · y") if a[5] in self.rows else (1, 'no item')
            self.rows[a[5]] = '- [x]'
            return 0, 'done'
        assert a[1:3] == ('wt', 'remove') and '-Force' not in a and '-Takeover' not in a
        d = a[a.index('-Dir') + 1]
        r = git(self.main, 'worktree', 'remove', d, check=False)   # killed after it: the branch is still there
        return r.returncode, r.stderr

    def drop_branch(self, br):
        self.g('fetch', '-q')
        ok = git(self.main, 'merge-base', '--is-ancestor', br, 'origin/main', check=False).returncode == 0
        return '' if ok and git(self.main, 'branch', '-D', br, check=False).returncode == 0 else 'not merged'

    def review(self, sha='', agent='revy-1', ck='', **k):
        from _kit import paths
        sha = sha or self.sha
        d = osp.join(paths.kit_path('agents'), agent)
        os.makedirs(d, exist_ok=True)
        f = osp.join(d, f'review-{sha}.json')
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({'role': 'revy', 'agent': agent, 'run': 'r1', 'kind': 'kit', 'sha': sha, 'verdict': 'pass', 'findings': [], 'at': paths.kit_stamp(), **k}, fh)
        run = k.get('run', 'r1').strip('-') or f'adhoc-{agent}'   # crafty checkpoint's name when no -Run
        with open(osp.join(d, f'resume-{run}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': agent, 'run': run, 'steps': [{'step': 'review', 'evidence': ck or sha}]}, fh)
        self.board_row(agent, type='revy', status='left')
        return f

    def board_row(self, agent, **k):
        from _kit import paths
        os.makedirs(paths.kit_path('board'), exist_ok=True)
        with open(osp.join(paths.kit_path('board'), f'{agent}-s.json'), 'w', encoding='utf-8') as fh:
            json.dump({'agent': agent, 'session': f'{agent}-s', **k}, fh)

    def finish(self, **k):
        return self.lj.finish(**{**dict(agent='kitty-1', session='', dir_=self.wt, sha=self.sha, review=self.review() if 'review' not in k else '', rows=['l.md:T1'], after=[]), **k})

    def go(self, turns=40):
        """The server's looks and the train's turns until nothing is open; a killed step is simply gone."""
        for _ in range(turns):
            j = self.lj.job_of(BR)
            if not j or j['status'] != 'open' or j.get('held'):
                return j
            try:
                self.lj.jobstep(j['id'])
            except Kill:
                self.kill = 0
            self.train()
        return self.lj.job_of(BR)

    def until(self, step):
        for _ in range(9):
            j = self.lj.job_of(BR)
            if j['step'] == step:
                return
            self.lj.jobstep(j['id'])
            if step != 'landing':
                self.train()
        raise AssertionError(f'never at {step}: {j}')

    def rings(self, to='coordinator'):
        return self.lj._inbox(to)

    def end(self):
        j = self.lj.job_of(BR) or {}
        return dict(status=j.get('status'), left=j.get('left'), row=self.rows['T1'], folder=osp.isdir(self.wt), branch=bool(self.g('branch', '--list', BR)),
                    landed=self.g('log', '--format=%s', 'main').splitlines().count('a.txt a'), rings=len(self.rings()))


@pytest.fixture
def w(kit_env, origin_clone, monkeypatch):
    from bossy.lib import board, crash_gate, land_jobs, land_train, supervise_report
    _, d = origin_clone()
    return World(monkeypatch, d, land_jobs, land_train, crash_gate, board, supervise_report)


DONE = dict(status='done', left=[], row='- [x]', folder=False, branch=False, landed=1, rings=1)


def test_the_chain_ends_landed_and_rings_once(w):
    assert w.finish() == 0 and len(w.left) == 1   # its agent left the board: only the job goes on
    assert w.finish() == 0 and w.did.count('tests') == 0   # the same sha again: the same job
    j = w.go()
    assert w.end() == DONE, j
    text = w.rings()[0]['text']
    assert text.startswith(f"LANDED {BR} {j['landed'][:12]}: live clone current, worktree gone, rows T1") and '(kitty-1, job ' in text
    assert w.did.count('tests') == 1 and w.did.count('board') == 1


@pytest.mark.slow
@pytest.mark.real
def test_a_kill_anywhere_ends_as_no_kill(w, kit_env, origin_clone, monkeypatch, tmp_path_factory):
    """Every point: before and after each save and each outside effect. n grows until the chain ends with its kill unused."""
    import shutil
    from _kit import paths
    for n in range(1, 200):
        base = tmp_path_factory.mktemp('fault')
        rt = base / '.claude'
        shutil.copytree(kit_env, rt, ignore=shutil.ignore_patterns('.runtime', '.state'))
        with monkeypatch.context() as mp:
            mp.setattr(paths, 'KIT_DIR', str(rt))
            o, d = base / 'o.git', base / 'main'
            git(base, 'init', '-q', '--bare', str(o)), git(base, 'clone', '-q', str(o), str(d))
            git(d, 'config', 'user.name', 'T'), git(d, 'config', 'user.email', 't@example.com')
            x = World(mp, d, w.lj, w.lt, None, None, w.sr)
            x.finish()
            x.at, x.kill = 0, n
            j = x.go()
            unused = x.kill
            assert x.end() == DONE, (n, x.did, j)
        if unused:
            break
    assert n > 30   # the table reached every step


@pytest.mark.parametrize('what', ['moved', 'dirty', 'untracked', 'gone', 'review'])
def test_a_changed_branch_stops_before_it_boards(w, what):
    f = w.review()
    w.finish(review=f)
    if what == 'moved':
        w.write(w.wt, 'b.txt', 'b')
    elif what in ('dirty', 'untracked'):
        with open(osp.join(w.wt, 'a.txt' if what == 'dirty' else 'new.txt'), 'w', encoding='utf-8') as fh:
            fh.write('x')
    elif what == 'gone':
        w.g('worktree', 'remove', '--force', w.wt)
    else:
        w.review(verdict='fail')
    j = w.go()
    assert (j['status'], 'board' in w.did, len(w.rings()), w.rows['T1']) == ('stopped', False, 1, '- [ ]')
    assert w.rings()[0]['text'].startswith(f'JOB STOPPED {BR} at tests: ') and 'kitty-1' in w.rings()[0]['text']


@pytest.mark.parametrize('call', ['rev-parse', 'status'])
def test_one_late_git_answer_is_tried_again(w, monkeypatch, call):
    w.finish()
    git_, late = w.lt._git, [1]
    monkeypatch.setattr(w.lt, '_git', lambda *a, **k: (-1, []) if a[0] == call and k.get('root') == w.wt and late and late.pop() else git_(*a, **k))
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    j = w.lj.job_of(BR)
    assert (j['status'], j['step'], j['fails'], late) == ('open', 'tests', 1, [])
    assert w.go()['status'] == 'done'


def test_waiting_here_is_calm_while_another_process_has_the_job(w, monkeypatch):
    w.finish()
    slept, codes = [], [3, 3, 0]

    def step(*a, **k):
        code = codes.pop(0)
        if not code:
            w.lj._put(w.lj.job_of(BR), status='done', landed='x')
        return type('R', (), {'code': code})
    monkeypatch.setattr(w.lj, 'PAUSE', 60)
    monkeypatch.setattr(w.lj.time, 'sleep', slept.append)
    monkeypatch.setattr(w.lj.proc, 'run_exe', step)
    assert w.lj._run_here(BR) == 0 and [s for s in slept if s >= 15] == [15, 15]


@pytest.mark.parametrize('tests, runs, ends', [
    ([], 0, 'done'),   # green receipts
    ([(1, 'FAIL one\nFAIL two')], 1, 'stopped'),   # red: at once, with its lines
    ([(2, 'no pick')], 1, 'stopped'),
    ([(3, 'QUEUED-SKIP'), (0, '')], 2, 'done'),   # a queue that ran out: once more
    ([(3, 'QUEUED-SKIP')], 2, 'stopped'),
    ([(5, 'TREE-MOVED'), (0, '')], 2, 'done')])
def test_what_a_test_run_does_to_the_job(w, tests, runs, ends):
    w.tests, w.green = tests, not tests
    w.finish()
    j = w.go()
    assert (j['status'], w.did.count('tests'), len(w.rings())) == (ends, runs, 1)
    if ends == 'stopped':
        assert tests[0][1].splitlines()[0] in w.rings()[0]['text'] and osp.isdir(w.wt) and w.rows['T1'] == '- [ ]'


def test_a_bounce(w):
    """By his stop: boarded again; by a red area: stopped, and a finish of the next sha goes on."""
    w.ride = ['stop', 'area(s) x fail']
    w.finish()
    assert w.go()['status'] == 'stopped' and w.did.count('board') == 2 and len(w.rings()) == 1 and 'area(s) x fail' in w.rings()[0]['text']
    w.write(w.wt, 'b.txt', 'b')
    w.sha, w.ride = w.g('rev-parse', 'HEAD', d=w.wt), ['stop', 'LANDED']
    w.g('push', '-q', 'origin', f'{w.sha}~1:main'), w.g('pull', '-q')
    assert w.finish() == 0 and w.go()['status'] == 'done' and w.did.count('board') == 4 and len(w.rings()) == 2


def test_which_landing_is_this_jobs(w):
    """Another sha's landing of the branch is not; its own is read from git once the train no longer keeps the result."""
    w.finish()
    e = dict(branch=BR, head='0' * 40, agent='kitty-1', session='', dir=w.wt)
    w.lt.train_record('t', w.lt.util.now(), e, result='LANDED', sha='0' * 12, tip='0' * 40)
    for _ in range(3):
        w.lj.jobstep(w.lj.job_of(BR)['id'])
    j = w.lj.job_of(BR)
    assert (j['step'], j['landed'], w.rows['T1']) == ('landing', '', '- [ ]')
    w.train()
    w.lt.train_state(lambda s: s.update(trains=[]))
    good = open(w.lt.train_file(), encoding='utf-8').read()
    open(w.lt.train_file(), 'w', encoding='utf-8').write('{"boarded": [')   # cut by a power loss: kept, never just replaced
    w.lt.train_state(lambda s: s.update(trains=[]))
    assert open(w.lt.train_file() + '.bad', encoding='utf-8').read() == '{"boarded": ['
    open(w.lt.train_file(), 'w', encoding='utf-8').write(good)
    assert w.go()['status'] == 'done' and w.end() == DONE


@pytest.mark.parametrize('who', ['stop', 'crash'])
@pytest.mark.parametrize('step', ['tests', 'landing', 'rows'])
def test_the_owner_holds_the_job_and_it_goes_on(w, who, step):
    from _kit import stops
    w.finish()
    w.until(step)
    if who == 'stop':
        s = stops.add_stop('task', 'T-9', branches=[BR])
    else:
        w.crash = 'the crash ask c1 is open'
    did = list(w.did)
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    j = w.lj.job_of(BR)
    assert j['held'] and j['step'] == step and w.rows['T1'] == '- [ ]' and osp.isdir(w.wt)
    assert [x for x in w.did[len(did):] if x not in ('save', 'msg')] == []
    assert len(w.rings()) == (1 if step == 'rows' else 0)   # landed: he hears it at once, the rest is held
    if who == 'stop':
        stops.clear_stops([s['id']])
    w.crash = ''
    w.lj.jobstep(j['id'])
    assert w.go()['status'] == 'done' and len(w.rings()) == 1


def test_a_clean_up_that_fails_is_named_and_the_rest_runs(w):
    w.finish()
    w.until('rows')
    w.write(w.wt, 'late.txt', 'late')
    j = w.go()
    assert j['status'] == 'done' and osp.isdir(w.wt) and w.rows['T1'] == '- [x]'
    assert 'LEFT: worktree: ' in w.rings()[0]['text'] and len(w.rings()) == 1


@pytest.mark.parametrize('gone', [True, False])
def test_the_ring_names_a_kept_branch_only_when_it_is_there(w, monkeypatch, gone):
    """The wt remove of a killed step still runs and deletes the branch between this step's look and its own try."""
    def drop(br):
        if gone:
            w.g('branch', '-D', br)
        return 'no such branch' if gone else 'not merged'
    monkeypatch.setattr(w.lj, '_drop_branch', drop)
    w.finish()
    w.go()
    assert ('branch kept' in w.rings()[0]['text']) is not gone


@pytest.mark.real
def test_an_older_version_on_main_is_not_this_sha(w):
    """Same subject and files, other content: the finish takes the old one off the train, and the old one on main proves nothing for the new sha."""
    w.write(w.main, 'other.txt', 'main moved')
    w.g('push', '-q', 'origin', 'main')
    w.finish()
    w.until('landing')
    old = w.sha
    with open(osp.join(w.wt, 'a.txt'), 'w', encoding='utf-8') as fh:
        fh.write('a FIXED\n')
    git(w.wt, 'commit', '-qa', '--amend', '--no-edit')
    w.sha = w.g('rev-parse', 'HEAD', d=w.wt)
    live = dict(pid=os.getpid(), start=w.lj.proc.pid_start(os.getpid()), branches=[BR])
    w.lt.train_state(lambda s: s.update(run=live))
    assert w.finish() == 1 and w.lj.job_of(BR)['sha'] == old   # the running train carries the old one
    w.lt.train_state(lambda s: s.pop('run'))
    assert w.finish() == 0 and not w.lt.train_state()['boarded']
    w.g('cherry-pick', old), w.g('push', '-q', 'origin', 'main')   # a train that had read its list before
    w.until('landing')
    assert not w.lt.on_main(dict(head=w.sha), w.main) and not w.lt.drop_landed()
    w.lt.train_state(lambda s: s.update(boarded=[]))
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    j = w.lj.job_of(BR)
    assert (j['landed'], w.rows['T1'], osp.isdir(w.wt), w.rings()) == ('', '- [ ]', True, [])


@pytest.mark.real
@pytest.mark.parametrize('one, two, landed', [
    (('two', 'TWO'), ('two', 'TWO'), True),
    (('two', 'TWO'), ('two', 'TWO FIXED'), False),
    (('two', 'TWO'), ('two\n', ''), False),
    (('two', 'TWO'), ('two\n', 'TWO\r\n'), False),
    (('two', 'TWO'), ('two\nthree\nfour\n', 'TWO\nthree\nfour'), False),
    (('two', 'check\ntwo'), ('four', 'check\nfour'), False),   # the same line at its right place
    (('two', 'TWO'), 'mode', False),
    (('two', 'TWO'), 'also', True)])   # a binary file and a moved one beside it
def test_a_hand_boarded_version_two_is_not_landed_by_version_one(w, one, two, landed):
    """Version one is on main, made again beside a moved line and a renumbered map (no equal patch): the same change is dropped as landed, a corrected one stays boarded."""
    def put(d, text, title, extra=''):
        with open(osp.join(d, 'm.txt'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(text)
        if extra == 'also':
            with open(osp.join(d, 'i.bin'), 'wb') as fh:
                fh.write(bytes(range(256)))
            git(d, 'mv', 'old.txt', 'new.txt')
        git(d, '-c', 'core.autocrlf=false', 'add', 'm.txt', *(['i.bin'] if extra == 'also' else []))   # no other file: its checkout may hold CRLF
        if extra == 'mode':
            git(d, 'update-index', '--chmod=+x', 'm.txt')
        git(d, 'commit', '-qm', title)
        return w.g('rev-parse', 'HEAD', d=d)
    text = lambda n, one='one': f'Sections: L1-{n} a ·\n  L{n + 1}-{n + 9} b\n{one}\nmid\ntwo\nthree\nfour\n'
    w.write(w.main, 'old.txt', 'old')
    git(w.main, 'add', 'old.txt')
    put(w.main, text(5), 'base')
    w.g('push', '-q', 'origin', 'main')
    git(w.wt, 'reset', '-q', '--hard', 'main')
    extra = two if isinstance(two, str) else ''
    head = put(w.wt, text(6).replace(*(one if extra else two)), 'fix: two', extra)
    put(w.main, text(7, 'one moved'), 'other')
    on = put(w.main, text(8, 'one moved').replace(*one), 'fix: two', 'also' if extra == 'also' else '')
    w.g('push', '-q', 'origin', 'main')
    w.lt.train_state(lambda s: s.update(boarded=[dict(branch=BR, head=head, agent='kitty-h', session='h', dir=w.wt, at=w.lt.paths.kit_stamp())]))
    assert [e['head'] for e in w.lt.drop_landed()] == ([head] if landed else [])
    rows = [x for t in w.lt.train_state().get('trains') or [] for x in t['branches']]
    assert [x['why'] for x in rows] == ([f'already on origin/main as {on[:12]}'] if landed else [])


@pytest.mark.real
@pytest.mark.parametrize('two', ['if a:\n        b()\nc()\n', 'if a:\n    b()\r\nc()\n', 'merge', ''])
def test_a_fix_git_cherry_does_not_see_is_not_landed(w, two):
    """git cherry finds each commit on main: it ignores whitespace, line ends and what a merge commit changes. '' = the same work: landed."""
    def put(d, text, *how):
        with open(osp.join(d, 'm.txt'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(text)
        git(d, '-c', 'core.autocrlf=false', 'add', 'm.txt')
        git(d, 'commit', '-q', *how)
    one = 'if a:\n    b()\nc()\n'
    put(w.main, 'if a:\nb()\nc()\n', '-m', 'base')
    w.g('push', '-q', 'origin', 'main')
    git(w.wt, 'reset', '-q', '--hard', 'main')
    put(w.wt, one if two in ('merge', '') else two, '-m', 'fix: two')
    if two == 'merge':
        git(w.wt, 'merge', '-q', '--no-ff', '--no-commit', w.g('commit-tree', '-p', 'main', '-m', 'side', 'HEAD^{tree}', d=w.wt))
        put(w.wt, one.replace('c()', 'd()'), '-m', 'Merge side')
    put(w.main, one, '-m', 'fix: two, reworded')
    w.g('push', '-q', 'origin', 'main')
    e = {'head': w.g('rev-parse', 'HEAD', d=w.wt)}
    assert {x[0] for x in w.g('cherry', 'origin/main', e['head']).splitlines()} == {'-'}
    assert [bool(w.lt.on_main(e, w.main, exact=x)) for x in (False, True)] == [not two] * 2


@pytest.mark.parametrize('read', [True, False])   # False: the train landed it, the job has not looked yet
def test_a_landed_job_is_not_replaced(w, capsys, read):
    w.finish()
    w.until('rows' if read else 'landing')
    if not read:
        w.train()
    w.write(w.wt, 'b.txt', 'b')
    w.sha = w.g('rev-parse', 'HEAD', d=w.wt)
    assert w.finish() == 1 and 'still cleans up' in capsys.readouterr().out


@pytest.mark.parametrize('ride, ends', [('LANDED', 'done'), ('red', 'stopped')])
def test_a_branch_boarded_by_hand(w, ride, ends):
    """The job boards nothing of its own; a landing before its tests step counts."""
    w.green, w.ride = True, [ride]
    w.land_board('kitty-1', '', w.wt, BR, [], False, sha=w.sha)
    w.finish()
    if ends == 'done':
        w.train()
    assert w.go()['status'] == ends and w.did.count('board') == 0 and len(w.rings()) == 1


@pytest.mark.parametrize('cut', [True, False])
def test_what_is_left_after_a_held_landing_rings_too(w, monkeypatch, cut):
    """cut: killed after the held LANDED went out, before the job wrote that it did; else he read it and a day passed."""
    w.finish()
    w.until('worktree')
    w.write(w.wt, 'late.txt', 'late')
    w.crash, keep = 'the crash ask c1', w.lj._put

    def put(j, **k):
        if 'rung' in k:
            raise Kill
        return keep(j, **k)
    if cut:
        monkeypatch.setattr(w.lj, '_put', put)
        with pytest.raises(Kill):
            w.lj.jobstep(w.lj.job_of(BR)['id'])
        monkeypatch.setattr(w.lj, '_put', keep)
    else:
        w.lj.jobstep(w.lj.job_of(BR)['id'])
        os.remove(w.sr.inbox_file('coordinator'))
    w.crash = ''
    if not cut:
        w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert w.go()['left'] and [('LEFT: worktree' in r['text']) for r in w.rings()] == ([False, True] if cut else [True])


def test_landed_and_held_at_the_ring_step_is_said_at_once(w):
    w.finish()
    w.until('ring')
    w.crash = 'the crash ask c1'
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert len(w.rings()) == 1 and 'HELD' not in w.rings()[0]['text']
    w.crash = ''
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert w.go()['status'] == 'done' and len(w.rings()) == 1


def test_a_rerun_after_a_kill_before_the_leave_leaves(w, monkeypatch):
    keep = w.lj._leave
    w.board_row('kitty-1', type='kitty', status='working')
    monkeypatch.setattr(w.lj, '_leave', lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        w.finish(session='kitty-1-s')
    monkeypatch.setattr(w.lj, '_leave', keep)
    assert w.finish(session='kitty-1-s') == 0 and len(w.left) == 1
    w.board_row('kitty-1', type='kitty', status='left')
    assert w.finish(session='kitty-1-s') == 0 and len(w.left) == 1


REFUSED = {
    'sha': dict(sha='1' * 40), 'short sha': dict(sha='abc'), 'row': dict(rows=['l.md:NONE']), 'row shape': dict(rows=['T1']), 'no review': dict(review='')}


@pytest.mark.parametrize('case', REFUSED)
def test_finish_refuses(w, case, capsys):
    assert w.finish(**REFUSED[case]) == 1 and not w.lj.job_of(BR) and not w.left
    assert 'LAND FINISH REFUSED' in capsys.readouterr().out


def test_bare_finish_prints_its_flags(capsys):
    from _kit import cli
    from bossy.lib import land_train
    assert not land_train.land('finish') and '-Review <file>' in capsys.readouterr().out   # kit-admin asks for it: no fault
    for some in (dict(agent='kitty-1'), dict(wait=True)):
        with pytest.raises(cli.Stop):
            land_train.land('finish', **some)


@pytest.mark.parametrize('ok, k', [
    (True, {}), (True, dict(run='')), (True, dict(run='-')), (False, dict(verdict='fail')), (False, dict(kind='plan')), (False, dict(sha='2' * 40)), (False, dict(role='kitty')),
    (False, dict(findings=[{'severity': 'blocking'}])), (True, dict(findings=[{'severity': 'nit'}])), (False, dict(agent='kitty-1')), (False, dict(ck='3' * 40))])
def test_the_review_gate(w, ok, k):
    f = w.review(**{x: v for x, v in k.items() if x != 'sha'})
    if 'sha' in k:
        d = json.load(open(f, encoding='utf-8'))
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump({**d, **k}, fh)
    assert (w.lj.review_problem(f, w.sha, 'kitty-1') == '') is ok


def test_whose_review_counts(w):
    """The same reviewer's next review of another sha stops no job; a later fail of another one, a copy of the file and a reviewer the board does not know do."""
    f = w.review(at='2026-01-01T10:00:00Z')
    w.finish(review=f)
    w.review(sha='4' * 40)
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert w.lj.job_of(BR)['step'] == 'board'
    w.review(at='2026-01-01T10:00:00Z')
    w.review(agent='revy-2', verdict='fail', at='2026-01-01T11:00:00Z')
    assert 'revy-2' in w.lj.review_problem(f, w.sha, 'kitty-1')
    own = osp.join(osp.dirname(w.main), 'copy.json')
    with open(f, encoding='utf-8') as fh, open(own, 'w', encoding='utf-8') as to:
        to.write(fh.read())
    assert 'folder' in w.lj.review_problem(own, w.sha, 'kitty-1')
    w.review(agent='revy-2', at='2026-01-01T11:00:00Z')
    from _kit import paths
    os.remove(osp.join(paths.kit_path('board'), 'revy-1-s.json'))
    assert 'no revy' in w.lj.review_problem(f, w.sha, 'kitty-1') and not w.lj.review_problem(f, w.sha, 'kitty-1', handover=False)


def test_who_hears_and_what_the_sweep_names(w, monkeypatch):
    """The train is silent only for an open job of this very head; the sweep names a late, a held and a stopped job, and drops one whose branch git says is gone."""
    w.finish()
    e = dict(branch=BR, head=w.sha)
    assert w.lj.owns(e) and not w.lj.owns({**e, 'head': '0' * 40}) and not w.lj.owns({'agent': 'coordinator'})
    assert BR in w.lt.land_busy()[1]
    flags = lambda: [(f['kind'], f['level']) for f in w.lj.supervise_flags_jobs()]
    j = w.lj.job_of(BR)
    assert flags() == [] and w.lj.status_lines() == [f'JOB {BR} open at tests (0 min)']   # not in the line yet, named all the same
    w.lj._put(j, since='2026-01-01T10:00:00Z')
    assert [k for k, _ in flags()] == ['JOB LATE']
    w.lj._put(j, held='the crash ask c1 is open')
    assert flags() == [('JOB HELD', 'INFO')]
    w.lj._put(j, held='crash gate failed (KeyError: x)')   # no question is open: nobody's word ends it
    assert flags() == [('JOB HELD', 'ACT')]
    w.lj._put(j, held='')
    w.until('landing')
    w.crash = 'the crash ask c1 is not answered'   # boarded, and the train leaves it out
    j = w.lj.job_of(BR)
    w.lj._put(j, since='2026-01-01T10:00:00Z')
    assert [k for k, _ in flags()] == ['JOB HELD'] and any('waits for the crash answer' in x for x in w.lt.train_lines())
    w.crash = ''
    w.lj._put(j, status='stopped', stopped='tests: x')
    assert w.lj.status_lines()[0].startswith(f'JOB {BR} STOPPED at tests: x (')
    assert w.lj.drop(BR) == 1 and w.lj.job_of(BR)   # boarded: off the train first
    w.lt.train_state(lambda s: s.update(boarded=[]))
    assert flags() == [('JOB STOPPED', 'ACT')]
    assert not w.lj.owns(e) and BR in w.lt.land_busy()[1]   # the stopped job alone keeps its branch
    assert w.lj.drop(BR) == 0 and not w.lj.job_of(BR) and BR not in w.lt.land_busy()[1]
    assert w.finish() == 0
    w.lj._put(w.lj.job_of(BR), status='stopped', stopped='tests: x')
    git_, code = w.lt._git, [128]
    monkeypatch.setattr(w.lt, '_git', lambda *a, **k: (code[0], []) if a[0] == 'rev-parse' else git_(*a, **k))
    assert [k for k, _ in flags()] == ['JOB STOPPED'] and w.lj.job_of(BR)   # a failed git call
    code[0] = 1   # git's own word: no such branch
    assert flags() == [] and not w.lj.job_of(BR)


def test_one_process_has_a_job_and_the_look_starts_only_what_can_move(w, monkeypatch):
    w.finish()
    j, got = w.lj.job_of(BR), []
    monkeypatch.setattr(w.lj, '_spawn', lambda j: got.append(j['id']))
    live, gone = (osp.join(w.lj.folder(), f'{n}.lock') for n in (j['id'], 'gone'))
    for f in (live, gone):
        open(f, 'w', encoding='utf-8').close()
    w.lj.kick()
    assert got == [j['id']] and osp.exists(live) and not osp.exists(gone)   # only a lock no job has goes
    with w.lj._mine(j['id']) as ok:
        assert ok
        w.lj.kick()
        t = []
        th = threading.Thread(target=lambda: t.append(w.lj.jobstep(j['id'])))
        th.start(), th.join()
        assert t == [3] and got == [j['id']]   # a second server: neither starts nor runs it
    for _ in range(2):
        w.lj.jobstep(j['id'])
    w.lj.kick()
    assert got == [j['id']]   # on the train: nothing to do until it has a result
    w.train()
    w.lj.kick()
    assert got == [j['id']] * 2


def test_a_step_starts_without_its_starters_words(monkeypatch):
    """The server has the environment of whoever started it: an owner's skip or a test setting there is nobody's answer for this job."""
    from bossy.lib import land_jobs
    for k in ('KIT_IMPACT_OK', 'KIT_DECISION', 'KIT_PARAM_X', 'KIT_TESTS_WIDE', 'KIT_RUN', 'KIT_AGENT', 'KIT_TRANSCRIPT', 'CLAUDE_AGENT', 'CLAUDECODE'):
        monkeypatch.setenv(k, '1')
    e = land_jobs.step_env()
    assert not [k for k in e if k.startswith(('KIT_PARAM_', 'KIT_IMPACT', 'KIT_DECISION', 'KIT_RUN', 'KIT_AGENT', 'KIT_TRANSCRIPT', 'CLAUDE_AGENT', 'CLAUDECODE', 'KIT_TESTS_WIDE'))] and e.get('PATH')


@pytest.mark.real
def test_a_killed_process_frees_the_job(tmp_path):
    """The OS lock of a process that was killed for real."""
    from _kit import locks
    f = str(tmp_path / 'j.lock')
    code = f"import sys,time; sys.path.insert(0, {osp.dirname(osp.dirname(_kit.__file__))!r}); from _kit import locks; h = locks.os_hold({f!r}); print(bool(h), flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', code], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == 'True' and locks.os_hold(f) is None
    finally:
        p.kill(), p.wait()
    h = locks.os_hold(f)
    assert h
    h.close()


@pytest.mark.real
def test_a_step_outlives_the_server_that_started_it(tmp_path):
    """The starter is killed for real while the step's process works: the step ends its work."""
    out = tmp_path / 'done.txt'
    step = f"import os, time; time.sleep(1.5); open({str(out)!r}, 'w').write(str(os.environ.get('KIT_IMPACT_OK')))"
    code = (f"import sys, time; sys.path.insert(0, {osp.dirname(osp.dirname(_kit.__file__))!r}); from bossy.lib import land_jobs as lj; "
            f"lj._argv = lambda j: ['-c', {step!r}]; lj._spawn({{'id': 'x'}}); print('up', flush=True); time.sleep(60)")
    p = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', code], stdout=subprocess.PIPE, text=True, env={**os.environ, 'KIT_IMPACT_OK': 'dec-1'})
    try:
        assert p.stdout.readline().strip() == 'up' and not out.exists()
    finally:
        p.kill(), p.wait()
    for _ in range(100):
        if out.exists() and out.read_text():
            break
        time.sleep(0.1)
    assert out.read_text() == 'None'   # and without its starter's words


def test_the_server_thread_looks_again_after_a_fault(w, kitbag, monkeypatch):
    s, srv, looks = kitbag.plugin('serve'), types.SimpleNamespace(done=False), []

    def kick():
        looks.append(1)
        srv.done = len(looks) == 3
        if len(looks) < 3:
            raise OSError('state unreadable')
    monkeypatch.setattr(w.lj, 'kick', kick)
    s.land_watch(srv, every=0)
    with open(osp.join(s.kit_path('cache'), 'dash-jobs.err'), encoding='utf-8') as fh:
        assert len(looks) == 3 and fh.read().count('state unreadable') == 1


def test_a_real_crash_ask_holds_jobs_and_what_was_boarded_before_it(desk, capsys, monkeypatch):
    """Other work is cut: the job of an agent that ended normally waits all the same, and a branch boarded before; one boarded or handed over since goes on,
    however long the ask stays open."""
    from bossy.lib import board, land_jobs, land_train
    old = join(capsys, type_='kitty', agent='kitty-e', run='re', items=['abc12341'])[2]
    board.board('leave', session=old)
    cut = join(capsys, type_='kitty', agent='kitty-c', run='rc', items=['abc12342'])[2]
    j = dict(agent='kitty-e', run='re', dir=desk.wt, branch='kit/e', at=land_jobs.paths.kit_stamp())
    rows = [dict(branch='kit/e', session=old, at=land_jobs.paths.kit_stamp()), dict(branch='kit/c', session=cut, at=land_jobs.paths.kit_stamp())]
    assert land_jobs.crash_hold(j) == '' and land_train.riding(rows) == rows
    cut_runs(desk)
    new = join(capsys, type_='kitty', agent='kitty-n', run='rn', items=['abc12343'])[2]
    rows.append(dict(branch='kit/n', session=new, at=land_jobs.paths.kit_stamp()))
    assert 'is not answered' in land_jobs.crash_hold(j) and [e['branch'] for e in land_train.riding(rows)] == ['kit/n']
    late = lambda agent, run, n: dict(agent=agent, run=run, dir=f'{desk.wt}-{n}', branch=f'kit/{n}', at=land_jobs.paths.kit_stamp())
    assert land_jobs.crash_hold(late('kitty-n', 'rn', 'n')) == '' == land_jobs.crash_hold(late('kitty-x', 'rx', 'x'))   # new work, also when no record names its agent any more
    assert 'cut by the crash' in land_jobs.crash_hold(late('kitty-c', 'rc', 'c2'))   # the cut work itself, however late
    answer()
    assert land_jobs.crash_hold(j) == '' and land_train.riding(rows) == rows
    monkeypatch.setattr('bossy.lib.crash_gate.look', lambda once: 1 / 0)
    assert 'crash gate failed' in land_jobs.crash_hold(j)


def test_the_train_after_a_crash(w, monkeypatch):
    """An open ask: what was boarded before it waits, with what is built on it; a living agent's branch boarded since rides."""
    rows = [dict(branch='kit/old', at='2026-01-01T10:00:00Z'), dict(branch='kit/on-old', at='2026-01-01T12:00:00Z', after=['kit/old']), dict(branch='kit/new', at='2026-01-01T12:00:00Z')]
    monkeypatch.setattr(w.lj, 'crash_time', lambda once: None)
    assert w.lt.riding(rows) == rows
    monkeypatch.setattr(w.lj, 'crash_time', lambda once: w.lt.util.parse_at('2026-01-01T11:00:00Z'))
    again = [dict(branch='kit/again', at='2026-01-01T10:00:00Z', boardedAt='2026-01-01T12:00:00Z')]   # boarded again since: it kept its place
    assert w.lt.riding(again) == again
    assert [e['branch'] for e in w.lt.riding(rows)] == ['kit/new']


def test_the_tests_of_a_landing_go_first_in_the_slot_queue(tmp_path, monkeypatch):
    from bossy.lib import land_jobs as lj
    seen = []
    monkeypatch.delenv('KIT_TESTS_LANDING', raising=False)   # a landing job's own test run has it
    monkeypatch.setattr(lj.proc, 'run_exe', lambda *a, **k: seen.append(k['env'].get('KIT_TESTS_LANDING')) or types.SimpleNamespace(out='', err='', code=0, rc=0))
    monkeypatch.setattr(lj, 'tests_log', lambda b: str(tmp_path / 'log'))
    lj._kit_tests({'dir': 'x', 'branch': 'b'})
    assert seen == ['1'] and 'KIT_TESTS_LANDING' not in os.environ


def test_land_take_needs_the_board_session(kit_env):
    """board_session_refusal: land take / board -Session is the agent's live board SESSION; no live board row: no check."""
    from _kit import paths
    from bossy.lib import kit_admin as ka
    with open(osp.join(paths.kit_path('board', create=True), 'k9.json'), 'w', encoding='utf-8') as fh:
        json.dump({'agent': 'k9', 'session': 'k9-abc12345', 'status': 'working'}, fh)
    assert ka.board_session_refusal('k9', 'k9-abc12345') == '' and ka.board_session_refusal('k8', 's1') == ''
    assert 'pass -Session k9-abc12345' in ka.board_session_refusal('k9', 's21720')


def test_land_log_row_without_queue_entry_is_gone(kit_env):
    """A land acquire row whose agent left the lock state (land release found nothing) is stale, not a live hold."""
    from _kit import gate, leases, paths
    from bossy.lib import supervise_resources as sr
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {}, 'waiting': []}, fh)
    leases.write_lease_log('acquire', 'land', 'kit-land', {'agent': 'k1', 'session': 's1', 'at': paths.kit_stamp()})
    row = next(r for r in sr.resource_rows() if r['key'] == 'land|kit-land')
    assert row['agents'] == ['k1'] and sr.land_log_gone(row, sr.land_line(sr.lock_state())) == ['k1']
    assert sr.land_log_gone(row, [{'agent': 'k1'}]) == []


def test_a_slot_log_row_no_slot_file_holds_is_closed(kit_env, monkeypatch):
    """An acquire row of a slot that has no slot file (a repro script wrote it to the live log) is closed by the sweep, never flagged; a held slot's stays."""
    from _kit import jsonio, leases, paths
    from bossy.lib import supervise_flags as sf
    old = '2026-01-01T00:00:00Z'
    now = sf.util.parse_at('2026-01-01T09:00:00Z')
    monkeypatch.setattr(sf.util, 'now', lambda: now)
    jsonio.write_atomic(leases.slot_file('kestrel-web'), json.dumps({'slot': 'web·Kestrel', 'agent': 'devy-a', 'path': 'D:/w/kestrel-web', 'parked': True, 'parkedAt': old}))
    rows = [{'key': f'slot|{n}', 'resource': f'slot {n}', 'agents': [a], 'holder': a, 'quiet': 400} for n, a in (('good·Falcon', 'devy-x'), ('web·Kestrel', 'devy-a'))]
    monkeypatch.setattr(sf, 'resource_rows', lambda *a: rows)
    jsonio.write_atomic(osp.join(paths.kit_path('cache', create=True), 'idle-holders.json'), json.dumps({r['resource']: old for r in rows}))
    closed = []
    monkeypatch.setattr(leases, 'write_lease_log', lambda *a: closed.append(a[:4]))
    said = [f['what'] for f in sf.supervise_guard_resources(auto_fix=True) if 'what' in f and ('Falcon' in f['what'] or 'Kestrel held' in f['what'])]
    assert closed == [('release', 'slot', 'good·Falcon', {'agent': 'devy-x'})]
    assert len(said) == 2 and 'closed slot good·Falcon' in said[0] and 'slot web·Kestrel held by devy-a' in said[1], said


@pytest.mark.parametrize('call', ['rev-parse', 'rev-list', 'diff-tree', 'check-ignore', 'diff', 'ls-tree'])
def test_a_push_is_blocked_when_git_does_not_list_it(kit_env, monkeypatch, capsys, call):
    """N605: a failed or hung git gave an empty list, so the push gate had nothing to check and passed."""
    import io, sys
    from bossy.lib import kit_admin as ka
    said = {'rev-parse': 'main', 'rev-list': 'c1', 'diff-tree': 'a.py', 'diff': 'a.py'}
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (-1, []) if call in a else (0, [v for n, v in said.items() if n in a][:1]))
    monkeypatch.setattr(ka, 'impact_gate', lambda *a: [])
    monkeypatch.setattr(ka, 'commit_secrets', lambda *a: [])
    monkeypatch.setattr(ka.notes, 'push_terms', lambda: [])
    monkeypatch.setattr(ka.stops, 'stops', lambda *a: [])
    push = lambda: monkeypatch.setattr(sys, 'stdin', io.StringIO(f"refs/heads/main {'1' * 40} refs/heads/main {'2' * 40}\n")) or ka.prepush('origin')
    assert push() == 1 and f'git {call} exit -1' in capsys.readouterr().out
    call = 'none'
    assert push() == 0


@pytest.mark.parametrize('call', ['--abbrev-ref', 'for-each-ref'])
def test_the_impact_gate_of_a_push_needs_the_branch(monkeypatch, call):
    from bossy.lib import kit_admin as ka
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (-1, []) if call in a else (1, []) if a[0] == 'merge-base' else (0, ['HEAD']))
    with pytest.raises(ka.GitUnread):
        ka.impact_gate('push', {'a.py': 'b1'}, 'tree', 'c1')


@pytest.mark.parametrize('code, hits', [(-1, []), (0, ['ORG TERM    commit c1 was not searched for org terms (git show exit -1): push again'])])
def test_a_branch_git_did_not_list_does_not_board(kit_env, monkeypatch, capsys, code, hits):
    from bossy.lib import land_train as lt
    monkeypatch.setattr(lt, '_git', lambda *a, **k: (code, []) if a[0] == 'rev-list' else (0, []))
    monkeypatch.setattr(lt, '_git1', lambda *a, **k: 'c0')
    monkeypatch.setattr(lt.notes, 'commit_org_terms', lambda *a, **k: hits)
    assert lt.land_board('k', 's', 'd', 'kit/a', [], False) == 1
    out = capsys.readouterr().out
    assert 'git did not answer' in out and 'reword' not in out


def test_finish_refuses_a_merge_commit_before_any_test(w, capsys):
    w.g('checkout', '-q', '-b', 'side', 'main', d=w.wt)
    w.write(w.wt, 'b.txt', 'b')
    w.g('checkout', '-q', BR, d=w.wt)
    w.g('merge', '-q', '--no-ff', '--no-edit', 'side', d=w.wt)
    w.sha = w.g('rev-parse', 'HEAD', d=w.wt)
    assert w.finish() == 1 and w.lt.MERGED in capsys.readouterr().out and not w.lj.job_of(BR) and 'tests' not in w.did


def test_drop_ends_a_job_whose_tests_run(w, monkeypatch, capsys):
    """N622: the job's own agent or the coordinator, while the test step runs; anybody else is refused."""
    said = []

    def kit_tests(j):
        said.extend([w.lj.drop(BR, 'devy-9'), w.lj.drop(BR, j['agent'])])
        return 1, 'killed'
    monkeypatch.setattr(w.lj, '_kit_tests', kit_tests)
    assert w.finish() == 0
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert said == [1, 0] and not w.lj.job_of(BR) and osp.isdir(w.wt) and not w.rings()


def test_a_drop_during_the_red_check_does_not_board(w, monkeypatch):
    said = []

    def red(d, b, a=()):
        said.append(w.lj.drop(BR, w.lj.job_of(BR)['agent']))
        return [], []
    assert w.finish() == 0
    monkeypatch.setattr(w.lt, 'lander_red', red)
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert said == [0] and not w.lj.job_of(BR) and 'board' not in w.did


@pytest.mark.parametrize('at', ['hold', 'crash'])
def test_a_drop_ends_the_job_also_when_the_step_is_held_or_raises(w, monkeypatch, at):
    def act(*a):
        w.lj.drop(BR, w.lj.job_of(BR)['agent'])
        if at == 'crash':
            raise OSError('x')
        return 'stopped by the owner'
    assert w.finish() == 0
    monkeypatch.setattr(w.lj, '_held' if at == 'hold' else '_kit_tests', act)
    w.lj.jobstep(w.lj.job_of(BR)['id'])
    assert not w.lj.job_of(BR) and 'board' not in w.did


def test_a_conductor_whose_place_is_gone_takes_it_again(kit_env, monkeypatch):
    """N57."""
    from bossy.lib import land_train as lt
    calls, lines, rides = [], [[], [{'session': f'{lt.TRAIN_AGENT}-{os.getpid()}'}]], [[{'branch': 'kit/a'}], []]
    monkeypatch.setattr(lt, 'update_land', lambda verb, *a, **k: calls.append(verb) or (lines.pop(0) if verb == 'status' else []))
    monkeypatch.setattr(lt, 'drop_landed', lambda: [])
    monkeypatch.setattr(lt, 'riding', lambda b: rides.pop(0))
    monkeypatch.setattr(lt, 'next_train', lambda b: b)
    monkeypatch.setattr(lt, 'train_dir', lambda: 'x')
    monkeypatch.setattr(lt, 'run_train', lambda train: True)
    assert lt.conduct() == 0 and calls == ['take', 'status', 'take', 'status', 'release']


@pytest.mark.real
def test_land_board_refuses_a_merge_and_an_unreviewed_head(kit_env, origin_clone, monkeypatch, capsys):
    """N491, N657: no kit review of this sha, no boarding (as land finish); a reviewed head boards, on a stopped train too."""
    from bossy.lib import land_train as lt
    _, d = origin_clone(seed=True)
    g = lambda *a: git(d, *a).stdout.strip()
    g('checkout', '-q', '-b', 'kit/a'), g('commit', '-q', '--allow-empty', '-m', 'one')
    monkeypatch.setattr(lt, 'main_root', lambda: str(d))
    monkeypatch.setattr(lt, 'lander_red', lambda *a: ([], []))
    monkeypatch.setattr(lt, 'ensure_conductor', lambda: '')
    lt.train_state(lambda s: s.update(stopped={'why': 'x'}))
    assert lt.land_board('kitty-1', '', str(d), 'kit/a', [], False) == 1 and not lt.train_state().get('boarded')
    assert 'no kit review' in capsys.readouterr().out
    head, rd = g('rev-parse', 'HEAD'), osp.join(lt.main_path('agents'), 'revy-1')
    os.makedirs(rd, exist_ok=True)
    with open(osp.join(rd, f'review-{head}.json'), 'w', encoding='utf-8') as fh:
        json.dump(dict(role='revy', agent='revy-1', kind='kit', sha=head, verdict='pass', findings=[], at='2026-01-01T10:00:00Z'), fh)
    assert lt.land_board('kitty-1', '', str(d), 'kit/a', [], False) == 3
    assert 'STOPPED train' in capsys.readouterr().out
    g('checkout', '-q', '-b', 'side', 'HEAD~1'), g('commit', '-q', '--allow-empty', '-m', 'two')
    g('checkout', '-q', 'kit/a'), g('merge', '-q', '--no-ff', '--no-edit', 'side')
    assert lt.land_board('kitty-1', '', str(d), 'kit/a', [], False) == 1 and lt.MERGED in capsys.readouterr().out


@pytest.mark.real
def test_the_stop_mark_ends_the_test_run(w, monkeypatch):
    os.makedirs(w.lj.folder(), exist_ok=True)
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    w.lj._write(w.lj._stop_mark('j1'), {})
    done = threading.Event()
    monkeypatch.setattr(done, 'wait', lambda t: child.poll() is not None)
    w.lj._stoppable({'id': 'j1'}, done)
    assert child.wait(20) is not None


def test_a_lost_pick_and_a_conductor_that_never_starts(kit_env, tmp_path, monkeypatch):
    """N231: a pick that crashed or said nothing is unknown, never 'no areas'. N447: a failed spawn is no 'train resumed'."""
    from types import SimpleNamespace as NS
    from bossy.lib import land_train as lt
    r = lambda out, cut=False: NS(timed_out=cut, out=out, err='')
    assert lt.transient(r('Empty reply from server')) and lt.transient(r('', True)) and not lt.transient(r('gitleaks timed out after 60 s'))
    for code, out in ((1, '{"areas": []}'), (0, ''), (0, '{}')):
        monkeypatch.setattr(lt.proc, 'run_exe', lambda *a, **k: NS(code=code, out=out, err=''))
        assert lt.train_areas(str(tmp_path), local=True)[0] is None
    monkeypatch.delenv('KIT_TESTS_SNAPSHOT', raising=False)
    monkeypatch.setattr(lt, 'riding', lambda b: b)
    monkeypatch.setattr(lt.proc, 'spawn_hidden', lambda *a, **k: (_ for _ in ()).throw(OSError('no')))
    lt.train_state(lambda s: s.update(boarded=[{'branch': 'kit/a'}]))
    assert lt.ensure_conductor() == ''
    assert 'NOT started' in lt.train_state()['stopped']['why'] and lt.train_state()['stopped']['transient']


@pytest.mark.real
@pytest.mark.parametrize('case,moved', [('unchanged', True), ('new commit', False), ('edited', False)])
def test_the_authors_branch_follows_only_while_he_added_nothing(kit_env, origin_clone, case, moved):
    from bossy.lib import land_train as lt
    _, d = origin_clone(seed=True)
    g = lambda *a: git(d, *a).stdout.strip()
    (d / 'a').write_text('a\n'), g('add', 'a'), g('commit', '-qm', 'a')
    head = g('rev-parse', 'HEAD')
    g('commit', '-q', '--allow-empty', '-m', 'landed')
    tip = g('rev-parse', 'HEAD')
    g('reset', '-q', '--hard', head)
    if case == 'new commit':
        g('commit', '-q', '--allow-empty', '-m', 'newer')
    if case == 'edited':
        (d / 'a').write_text('mine\n')
    lt.follow_landed({'dir': str(d), 'head': head, 'tip': tip})
    assert (g('rev-parse', 'HEAD') == tip) is moved
    lt.follow_landed({'dir': str(d / 'gone'), 'head': head, 'tip': tip})


@pytest.mark.real
def test_work_reverted_on_main_is_not_landed(kit_env, origin_clone):
    """N628."""
    from bossy.lib import land_train as lt
    _, d = origin_clone(seed=True)
    g = lambda *a: git(d, *a).stdout.strip()
    g('checkout', '-q', '-b', 'kit/a'), (d / 'a').write_text('a\n'), g('add', 'a'), g('commit', '-qm', 'add a')
    e = {'head': g('rev-parse', 'HEAD')}
    g('checkout', '-q', 'main'), g('commit', '-q', '--allow-empty', '-m', 'moved'), g('cherry-pick', e['head']), g('push', '-q', 'origin', 'main')
    assert lt.on_main(e, str(d))
    g('revert', '--no-edit', 'HEAD'), g('push', '-q', 'origin', 'main')
    assert not lt.on_main(e, str(d)) and not lt.on_main(e, str(d), exact=True)
    for there in (True, False):   # Reapply "add a", then a revert of that
        g('revert', '--no-edit', 'HEAD'), g('push', '-q', 'origin', 'main')
        assert bool(lt.on_main(e, str(d))) is there
    g('checkout', '-q', '-b', 'kit/c', 'main'), (d / 'c').write_text('c\n'), g('add', 'c'), g('commit', '-qm', 'add c'), g('revert', '--no-edit', 'HEAD')
    c, one = {'head': g('rev-parse', 'HEAD')}, g('rev-parse', 'HEAD~1')   # a branch that holds its own revert
    g('checkout', '-q', 'main'), g('cherry-pick', one, c['head']), g('push', '-q', 'origin', 'main')
    assert lt.on_main(c, str(d))
    g('checkout', '-q', '-b', 'kit/b', 'main'), g('revert', '--no-edit', 'HEAD')   # a branch whose own commit is a revert
    e = {'head': g('rev-parse', 'HEAD')}
    g('checkout', '-q', 'main'), g('commit', '-q', '--allow-empty', '-m', 'moved again'), g('cherry-pick', e['head']), g('push', '-q', 'origin', 'main')
    assert lt.on_main(e, str(d))


@pytest.mark.parametrize('branch', ['main', 'HEAD', 'fix/x'])
def test_a_push_from_any_branch_is_gated(kit_env, monkeypatch, branch):
    """N181."""
    from bossy.lib import kit_admin as ka
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (0, [branch]) if '--abbrev-ref' in a else (0, []) if a[0] == 'for-each-ref' else (1, []))
    monkeypatch.setattr(ka, 'land_gate', lambda br: None)
    assert any(x.startswith('IMPACT') for x in ka.impact_gate('push', {'x.py': 'b'}, 't', 'a' * 40))
    assert ka.impact_gate('commit', {'x.py': 'b'}) == []


def test_a_slow_start_is_not_started_again(monkeypatch):
    import contextlib, os
    from bossy.lib import land_jobs as lj
    started = []
    monkeypatch.setattr(lj, 'jobs', lambda *a: [{'id': 'j1', 'step': 'tests', 'held': ''}] if a == ('open',) else [])
    monkeypatch.setattr(lj, '_mine', lambda i: contextlib.nullcontext(True))
    monkeypatch.setattr(lj, '_spawn', lambda j: started.append(j['id']) or os.getpid())
    monkeypatch.setattr(lj, '_STARTED', {})
    lj.kick()
    lj.kick()
    assert started == ['j1']
    lj._STARTED['j1'] = (os.getpid(), 0)   # 90 s gone
    lj.kick()
    assert started == ['j1', 'j1']
