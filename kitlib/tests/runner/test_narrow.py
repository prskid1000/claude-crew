"""narrow.py: which tests an edit can affect (plan), what each test ran and read (Deps), the notes after a run (merge).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area narrow. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, os.path as osp, shutil, subprocess, sys

import pytest

import narrow
from conftest import SRC, clean_env
from helpers import git, write_tree

T, LIB = 'kitlib/tests/core/test_a.py', 'kitlib/_kit/lib.py'
ONE, TWO = 'core/test_a.py::test_one[x]', 'core/test_a.py::test_two'


class Trees(narrow.Trees):
    """Two trees given as {file: text}."""

    def __init__(self, was, now):
        super().__init__()
        self.t = {'was': was, 'now': now}

    def git(self, *a):
        if a[0] == 'show':
            t, f = a[1].split(':', 1)
            return self.t[t].get(f)
        x, y = self.t[a[-2]], self.t[a[-1]]
        return ''.join(f"{'A' if f not in x else 'D' if f not in y else 'M'}\t{f}\n" for f in sorted({*x, *y}) if x.get(f) != y.get(f))


BASE = {T: 'def help():\n    pass\n\n\n@mark.p("x")\ndef test_one(a):\n    f()\n\n\ndef test_two():\n    g()\n',
        LIB: '"""lib\nSections: L1-9 all\n"""\nK = 1\n\n\ndef f():\n    return 1\n\n\ndef g():\n    return 2\n\n\ndef top():\n    return 3\n',
        'kitlib/tests/conftest.py': 'x = 1\n', 'kitlib/tests/core/test_b.py': 'def test_b():\n    pass\n', 'kitlib/_kit/far.py': 'def z():\n    pass\n', 'a.json': '{}', 'b.md': 'b'}


def store(one='P', **row):
    rec = {'ids': [ONE, TWO], 'base': [f'{LIB}#top', f'{LIB}#'], 'loaded': [LIB],
           'tests': {ONE: {'r': one, 'tree': 'was', 'on': [f'{LIB}#f'], **row}, TWO: {'r': 'P', 'tree': 'was', 'on': [f'{LIB}#g', 'a.json', '!']}}}
    return {'key': 'k', 'areas': {'a': rec}}


def pick(change, st=None, key='k'):
    """The tests that run after change {file: (old text, new text) | new text | None}, in run order; or why the whole area does."""
    now = dict(BASE)
    for f, c in change.items():
        now[f] = now[f].replace(*c) if isinstance(c, tuple) else c
    now = {f: c for f, c in now.items() if c is not None}
    plans, why, flaky = narrow.plan(st or store(), key, {'a': [T]}, 'now', Trees(BASE, now))
    if 'a' in why:
        return why['a']
    assert set(plans['a']['skip']) <= {ONE, TWO}
    return [i.split('::')[1] for i in (ONE, TWO) if i not in plans['a']['skip']]


def test_only_the_tests_a_change_can_affect_run():
    assert 'every test' in pick({LIB: ('return 1', 'return 9')})   # test_two starts a process: any kit file may count
    assert pick({T: ('    g()', '    g(1)')}) == ['test_two']   # its own test function
    assert pick({T: ('def test_two', 'def test_new():\n    pass\n\n\ndef test_two')}) == []   # only the new one: the notes do not know it
    assert pick({LIB: ('L1-9', 'L1-12'), T: ('    f()', '    f()  # why')}) == ['test_two']   # a map line and a comment run nothing
    assert pick({'kitlib/tests/core/test_b.py': ('pass', 'raise')}) == []   # another area's test
    plans, _, _ = narrow.plan(store('F'), 'k', {'a': [T]}, 'now', Trees(BASE, {**BASE, T: BASE[T].replace('    f()', '    f(2)')}))
    assert plans['a'] == {'skip': [TWO], 'first': [ONE], 'left': 1}


@pytest.mark.parametrize('change, why', [
    ({'kitlib/tests/conftest.py': 'x = 2\n'}, 'conftest.py changed'),
    ({T: ('    pass', '    return')}, 'more than test functions'),   # a helper of the test file
    ({T: ('def test_two', 'def test_new():\n    test_one(1)\n\n\ndef test_two')}, 'KEEP'),
    ({LIB: ('K = 1', 'K = 2')}, 'module-level'),
    ({LIB: ('def top', 'def new():\n    pass\n\n\ndef top')}, 'new is new or removed'),
    ({LIB: ('return 3', 'return 4')}, 'runs at import'),
    ({'a.json': '{"x": 1}'}, 'a.json is read'),
    ({'kitlib/_kit/new.py': ''}, 'new.py is new or removed'),
    ({'kitlib/_kit/far.py': None}, 'far.py is new or removed'),
    ({LIB: 'def f(:'}, 'module-level'),   # no parse
])
def test_an_unknown_effect_runs_the_whole_area(change, why):
    got = pick(change)
    assert (got == [] if why == 'KEEP' else isinstance(got, str) and why in got), got


def test_no_pass_stands_without_matching_notes_or_after_an_unexplained_fail():
    edit = {'b.md': 'c'}
    assert 'no notes' in pick(edit, key='other') and 'no notes' in pick(edit, {'key': 'k', 'areas': {}}) and 'no notes' in pick(edit, key='')
    assert 'failed and nothing it runs changed' in pick(edit, store('F'))   # a pass now would be a flaky one
    assert pick(edit) == ['test_two'] and 'every test' in pick(edit, store(flaky=True))  # a flaky pass is never kept
    gone = Trees(BASE, BASE)
    gone.files = lambda a, b: None
    assert 'gone' in narrow.plan(store(), 'k', {'a': [T]}, 'now', gone)[1]['a']


def test_merge_keeps_standing_passes_and_drops_what_has_no_result(tmp_path):
    def rows(*r):
        (tmp_path / 'deps-1.jsonl').write_text('\n'.join(map(json.dumps, r)) + '\n{"torn', encoding='utf-8')
    ids, end = {'ids': [TWO, ONE]}, {'file': 'core/test_a.py', 'base': ['m'], 'loaded': []}
    new = {'t': TWO, 'r': 'P', 'on': ['x']}
    plans = {'a': {'skip': [ONE]}}
    go = lambda p=plans, flaky={}: narrow.merge(store(), 'k', str(tmp_path), {'a': [T]}, p, 'now', flaky)
    rows(ids, new, end)
    st, green = go()
    a = st['areas']['a']
    assert green == ['a'] and a['tests'][ONE]['tree'] == 'was' and a['tests'][TWO] == {'r': 'P', 'tree': 'now', 'on': ['x']} and {'m', f'{LIB}#top'} <= set(a['base'])
    assert go(flaky={'a': [TWO]})[0]['areas']['a']['tests'][TWO]['flaky'] is True
    st, green = go({})   # a whole run that ended after test_two: test_one has no result and no old pass
    assert green == [] and list(st['areas']['a']['tests']) == [TWO] and st['areas']['a']['base'] == ['m']
    rows(ids, {**new, 'r': 'F'}, end)
    assert go()[1] == []
    rows(ids, new)   # the worker died: no end row
    assert go() == ({'key': 'k', 'areas': {}}, [])


@pytest.mark.real   # a child pytest: the notes of a real run
def test_notes_of_a_real_run(tmp_path):
    kit = tmp_path / '.claude'
    write_tree(kit, {
        'kitlib/_kit/__init__.py': '', 'data.json': '{}', 'kitlib/tests/pytest.ini': '[pytest]\n',
        'kitlib/_kit/m.py': 'import json\n_C = {}\n\n\ndef deep():\n    return 1\n\n\ndef cached():\n    if 1 not in _C:\n        _C[1] = deep()\n    return _C[1]\n\n\n'
                            'def reads(p):\n    with open(p) as fh:\n        return json.load(fh)\n\n\ndef made():\n    return 5\n',
        'kitlib/tests/conftest.py': 'import os\nfrom narrow import Deps, select\n\n\ndef pytest_configure(config):\n    config.pluginmanager.register(Deps(os.environ["DEPS"]))\n\n\n'
                                    'def pytest_collection_modifyitems(config, items):\n    select(config, items)\n',
        'kitlib/tests/core/test_a.py': 'import os, subprocess, sys\nimport pytest\nfrom _kit import m\n\n\n@pytest.fixture(scope="module")\ndef shared():\n    return m.made()\n\n\n'
                                       'def test_first():\n    assert m.cached() == 1\n\n\ndef test_later():\n    assert m.cached() == 1\n\n\n'
                                       f'def test_file():\n    assert m.reads({str(kit / "data.json")!r}) == {{}}\n\n\n'
                                       'def test_child():\n    subprocess.run([sys.executable, "-c", ""], check=True)\n\n\n'
                                       'def test_s1(shared):\n    assert shared\n\n\ndef test_s2(request):\n    assert request.getfixturevalue("shared")\n\n\ndef test_bad():\n    assert m.deep() == 2\n'})
    shutil.copyfile(osp.join(SRC, 'kitlib', 'tests', 'narrow.py'), kit / 'kitlib' / 'tests' / 'narrow.py')
    git(kit, 'init', '-q')
    env = clean_env(str(tmp_path / 'h'), {'PYTHONPATH': os.pathsep.join([str(kit / 'kitlib'), str(kit / 'kitlib' / 'tests')])})

    def run(name, **extra):
        (tmp_path / name).mkdir()
        r = subprocess.run([sys.executable, '-X', 'utf8', '-m', 'pytest', '-q', str(kit / 'kitlib' / 'tests')], cwd=kit, env={**env, 'DEPS': str(tmp_path / name), **extra},
                           capture_output=True, text=True, timeout=100)
        st, _ = narrow.merge({}, 'k', str(tmp_path / name), {'a': [T]}, {}, 't1', {})
        assert st['areas'], r.stdout + r.stderr
        return {i.split('::')[1]: x for i, x in st['areas']['a']['tests'].items()}, r
    on, r = run('one')
    has = lambda t, *what: all(w in on[t]['on'] for w in what)
    lib = 'kitlib/_kit/m.py#'
    assert has('test_first', lib + 'cached', lib + 'deep') and has('test_later', lib + 'cached', lib + 'deep')   # the cache was filled by test_first
    assert has('test_file', 'data.json', lib + 'reads') and has('test_child', '!') and not has('test_file', '!')
    assert has('test_s1', lib + 'made') and has('test_s2', lib + 'made') and not has('test_later', lib + 'made')   # one shared fixture, both users
    assert on['test_bad']['r'] == 'F' and on['test_first']['r'] == 'P' and T not in on['test_bad']['on'], r.stdout   # pytest printing the source is no read
    (tmp_path / 'plan.json').write_text(json.dumps({'skip': ['core/test_a.py::test_first'], 'first': ['core/test_a.py::test_bad']}), encoding='utf-8')
    on, r = run('two', KIT_TESTS_NARROW=str(tmp_path / 'plan.json'))
    assert list(on)[0] == 'test_bad' and 'test_first' not in on and len(on) == 6
