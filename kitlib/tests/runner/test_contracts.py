"""The fakes' contracts (kitlib/tests/contracts.py): recorded real outputs keep them and say where and when they were recorded; the github
adapter on those recordings (fake gh) answers the git-host / ci contracts; fake_host, fake_tracker and fake_exe refuse an answer that
breaks one; the `real` tests run the same checks on the live gh, the live github adapter and the local tracker.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area contracts. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re, shutil, subprocess

import pytest

import contracts
from _kit import adapters
from conftest import FakeMiss
from helpers import OFFLINE

ADAPTER_CALLS = [   # (contract, host verb, args) on the recorded PR #1 and run (recorded.json)
    ('git-host mr.get', 'mr.get', {'n': 1}), ('git-host mr.list', 'mr.list', {'state': 'merged', 'per_page': 1}),
    ('git-host mr.changes', 'mr.changes', {'n': 1}), ('git-host repo.commit', 'repo.commit', {'ref': 'main'}),
    ('ci runs', 'ci.runs', {'ref': 'main', 'per_page': 1}), ('git-host repo.base', 'repo.base', {}), ('git-host repo.compare', 'repo.compare', {}),
    ('ci jobs', 'ci.jobs', {})]


def _recorded_gh(args, stdin):
    """fake gh: the recorded answer of the CLI contract the call falls under (a call without one: exit 1)."""
    name = contracts.cli_contract('gh', args)
    rec = contracts.recorded()
    return (0, json.dumps(rec[name]['value']), '') if name in rec else (1, '', f'no recording for {" ".join(args)}')


def _invoke(verb, args, repo):
    from _kit import host
    a = {'repo': repo, **args}
    if verb in ('repo.base', 'repo.compare'):
        pr = host.invoke('mr.get', {'repo': repo, 'n': 1}, no_memo=True) or {}
        a.update({'a': pr.get('target_branch'), 'b': pr.get('sha'), 'from': pr.get('target_branch'), 'to': pr.get('sha')})
    if verb == 'ci.jobs':
        a['id'] = (host.invoke('ci.runs', {'repo': repo, 'ref': 'main', 'per_page': 1}, no_memo=True) or [{}])[0].get('id')
    return host.invoke(verb, a, no_memo=True)


def test_recorded_fixtures_say_where_and_when_and_keep_their_contract():
    rec = contracts.recorded()
    assert len(rec) >= 7
    for name, r in rec.items():
        assert r['source'].startswith('gh api ') and datetime.date.fromisoformat(r['recorded']), name
        assert contracts.check(name, r['value']) == [], name


@pytest.mark.parametrize('name,verb,args', ADAPTER_CALLS, ids=[c[0] for c in ADAPTER_CALLS])
def test_github_adapter_on_recorded_answers_keeps_contract(kit_conf, fake_exe, name, verb, args):
    kit_conf({'gitHostType': 'github'})
    fake_exe('gh', _recorded_gh)
    v = _invoke(verb, args, 'o/r')
    assert v and contracts.check(name, v) == []


def test_a_field_that_differs_fails_loudly(fake_host, fake_tracker, fake_exe):
    from _kit import adapters, host
    mr = contracts.recorded('gh pulls/<n>')
    fake_host.answers['mr.get'] = {'iid': '1', 'state': 'opened', 'source_branch': 'f/x', 'target_branch': 'main', 'web_url': 'u'}
    with pytest.raises(FakeMiss, match=r"git-host mr.get.iid: str '1', the contract says int"):
        host.invoke('mr.get', {'repo': 'o/r', 'n': 1}, no_memo=True)
    fake_tracker.answers['view'] = {'id': 'T1', 'status': 'open'}
    with pytest.raises(FakeMiss, match='tracker view.name: missing'):
        adapters.invoke('tracker', 'fake', 'view', {'id': 'T1'})
    fake_host.misses.clear()
    fake_tracker.misses.clear()
    assert contracts.check('gh pulls/<n>', {**mr, 'head': {'ref': 'f/x'}}) == ['gh pulls/<n>.head.sha: missing (the real answer carries it)']
    assert contracts.check('ci runs', [{'id': 1, 'status': 'green'}]) == ["ci runs[0].status: 'green' is not one of " + '|'.join(contracts.CI_WORDS)]


def _gh_ready():
    slug = contracts.origin_slug()
    if not slug or not shutil.which('gh'):
        pytest.skip('never here: the kit origin is not on github.com or gh is missing')
    if subprocess.run([shutil.which('gh'), 'auth', 'status'], capture_output=True).returncode:   # a network that is down reads "token is invalid" there
        r = subprocess.run([shutil.which('gh'), 'api', 'rate_limit'], capture_output=True, text=True, encoding='utf-8', errors='replace')
        if r.returncode:
            pytest.skip('gh is not logged in (never logged in by a test)' if re.search(r'HTTP 401|gh auth login', r.stdout + r.stderr) else
                        f'{OFFLINE}github: {(r.stderr.strip().splitlines() or ["no reason given"])[0]}')
    return slug


def _live(call):
    """call()'s answer; github gone in the middle: a skip that fails no area."""
    from _kit import host, net
    try:
        v, why = call(), host.LAST_ERROR
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        v, why = None, 'timed out' if isinstance(e, subprocess.TimeoutExpired) else str(e)
        if not net.transient(why):
            raise
    if not v and net.transient(why or ''):
        pytest.skip(f'{OFFLINE}github: {why}')
    return v


@pytest.mark.real
@pytest.mark.parametrize('answers,said', [
    ([(1, ''), (1, 'error connecting to api.github.com')], 'not reachable now: github: error connecting'), ([(1, ''), (1, 'HTTP 401: Bad credentials')], 'gh is not logged in'),
    ([(1, ''), (0, '')], None), ([(0, '')], None)])
def test_a_github_without_an_answer_fails_no_area(monkeypatch, answers, said):
    import types
    from _kit import host
    from helpers import runs_again
    monkeypatch.setattr(contracts, 'origin_slug', lambda: 'o/r')
    monkeypatch.setattr(shutil, 'which', lambda n: n)
    left = list(answers)
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: types.SimpleNamespace(returncode=(x := left.pop(0))[0], stdout='', stderr=x[1]))
    if not said:
        assert _gh_ready() == 'o/r' and not left
    else:
        with pytest.raises(pytest.skip.Exception, match=said) as e:
            _gh_ready()
        assert runs_again(str(e.value)) == ('logged in' in said)
    monkeypatch.setattr(host, 'LAST_ERROR', 'HTTP 502')
    with pytest.raises(pytest.skip.Exception, match=OFFLINE):
        _live(lambda: None)
    monkeypatch.setattr(host, 'LAST_ERROR', 'HTTP 404: Not Found')
    assert _live(lambda: None) is None
    with pytest.raises(RuntimeError, match='404'):
        _live(lambda: (_ for _ in ()).throw(RuntimeError('gh api x: exit 1: HTTP 404')))


@pytest.mark.smoke
@pytest.mark.real   # the live gh answers keep the CLI contracts the fake gh answers are held to
def test_real_gh_keeps_cli_contracts():
    slug = _gh_ready()
    calls = _live(lambda: contracts.real_calls(slug))
    assert {n for n, _, _ in calls} >= {'gh pulls?', 'gh commits/<ref>', 'gh actions/runs?'}
    assert [b for n, _, ans in calls for b in contracts.check(n, ans)] == []


@pytest.mark.smoke
@pytest.mark.real   # the live github adapter keeps the git-host / ci contracts the fakes are held to
@pytest.mark.parametrize('name,verb,args', ADAPTER_CALLS, ids=[c[0] for c in ADAPTER_CALLS])
def test_real_github_adapter_keeps_contract(kit_conf, name, verb, args):
    slug = _gh_ready()
    kit_conf({'gitHostType': 'github'})
    v = _live(lambda: _invoke(verb, args, slug))
    from _kit import host, net
    assert not hasattr(net.run_exe, 'kit_real'), 'a fake gh of an earlier test answered (conftest.py real_exe)'
    assert v, f'{verb}: no answer: {host.LAST_ERROR}'
    assert contracts.check(name, v) == []


@pytest.mark.smoke
@pytest.mark.real   # the built-in local tracker (tracker none) answers the task contracts fake_tracker is held to
def test_real_local_tracker_keeps_task_contract(kit_conf):
    from _kit import adapters, tracker
    kit_conf({'tracker': {'type': 'none'}})
    tracker.init('none')
    made = adapters.invoke('tracker', 'none', 'create', {'name': 'One', 'list': 'L1', 'description': 'd'})
    tid = made['id'] if isinstance(made, dict) else made
    v = adapters.invoke('tracker', 'none', 'view', {'id': tid})
    assert v and contracts.check('tracker view', v) == []
    lst = adapters.invoke('tracker', 'none', 'list', {'list': 'L1', 'status': v['status']})
    assert lst and contracts.check('tracker list', lst) == []


def test_fake_tracker_fixture(fake_tracker):
    fake_tracker.answers['view'] = lambda a: {'id': a['id'], 'name': 'One', 'status': 'open'}   # the task contract (kitlib/tests/contracts.py)
    assert adapters.invoke('tracker', 'fake', 'view', {'id': 'T1'})['status'] == 'open' and fake_tracker.calls[0][0] == 'view'


def test_real_local_files_refused(kit_env, tmp_path, monkeypatch):
    """The logins file and the state resolve outside the real kit; every route into a real one is refused (dummy files, the guard's root pointed at them)."""
    import conftest
    from _kit import paths
    from _kit.vendors import secret_store
    assert paths.same(secret_store.secret_file(), f'{kit_env}/skills/pokey/targets.local.json')
    assert not paths.kit_path('tasks', kit=conftest.SRC).startswith(conftest.SRC) and paths.kit_path('tasks').startswith(kit_env)
    logins, conf, src = (str(tmp_path / 'real' / n) for n in ('targets.local.json', 'kit.local.json', 'plain.json'))
    os.makedirs(tmp_path / 'real' / '.state')
    os.mkdir(tmp_path / 'real' / 'lib')
    for p in (logins, conf, src):
        with open(p, 'w', encoding='utf-8') as fh:
            fh.write('{}')
    monkeypatch.setitem(conftest._LIVE, 'roots', (os.path.normcase(str(tmp_path / 'real')) + os.sep,))
    routes = [lambda: open(logins, encoding='utf-8'), lambda: open(conf, 'a', encoding='utf-8'), lambda: open(os.fsencode(conf), 'ab'),
              lambda: shutil.copy2(src, conf), lambda: shutil.copy2(logins, src), lambda: os.replace(src, conf), lambda: os.link(src, conf + '.local.x'),
              lambda: os.truncate(conf, 0), lambda: os.remove(conf), lambda: open(tmp_path / 'real' / 'stray', 'w'), lambda: os.mkdir(tmp_path / 'real' / 't'),
              lambda: os.listdir(tmp_path / 'real' / '.state'), lambda: os.makedirs(tmp_path / 'real' / '.state', exist_ok=True)]
    for i, route in enumerate(routes):
        with pytest.raises(AssertionError, match='reached the real local file'):
            route()
        assert len(conftest._LIVE['hits']) == i + 1
    conftest._LIVE['hits'].clear()
    os.makedirs(tmp_path / 'real' / 'lib', exist_ok=True)   # a folder that is there: nothing is written
    with open(conf, encoding='utf-8') as fh:   # reading the machine config stays allowed
        assert fh.read() == '{}'


def test_fake_exe_leaves_no_late_import(fake_exe, monkeypatch):
    import sys, types
    import conftest
    from _kit import proc
    real, late = proc.run_exe.kit_real, types.ModuleType('kit_late')
    late.run_exe = proc.run_exe   # what `from _kit.proc import run_exe` binds during the test
    monkeypatch.setitem(sys.modules, 'kit_late', late)
    conftest.restore_exe(real)
    assert late.run_exe is real and proc.run_exe is real


def test_fakes_fail_closed():
    """A fake asked for a verb or path it holds no answer for raises and fails its test (owner 2026-12-04: no silent None)."""
    import pytest
    from conftest import Fake, FakeMiss
    from helpers import gitlab_shim
    f = Fake('tracker', {'view': None})
    v = f.verbs()['*']
    assert v({'id': 'T1'}, 'view') is None and not f.misses
    with pytest.raises(FakeMiss, match="no answer for verb 'edit'"):
        v({'id': 'T1'}, 'edit')
    with pytest.raises(AssertionError, match='tracker edit'):
        f.check()
    with pytest.raises(AssertionError, match='no canned answer for mr.get'):
        gitlab_shim({})('mr.get', {'repo': 'g/r', 'n': 1})
