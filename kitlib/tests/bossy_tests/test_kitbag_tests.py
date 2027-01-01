"""kitbag_tests.py: the history's stability judge, rotation and stable tier; lint checks TEST-REAL (a spawning test carries
@pytest.mark.real), NAME-TESTPREFIX (kitlib/tests mirrors kitlib, tests named test_<unit>_<behaviour>, no test_* helper, no stale
EXTENDED / ESSENTIAL area), TEST-BUGNAME (no test named for one bug); the gap check skips doc lines, covers a unit moved unchanged and a verb a test runs.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-tests. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import importlib
import json
import os

from helpers import kit_import_path, save_git_repo, write_tree

kit_import_path('bossy')
t = importlib.import_module('kitbag').plugin('tests')   # as lint loads it: with kitbag.py's names

NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
ago = lambda d: NOW - datetime.timedelta(days=d)


def test_history_judge_and_stem_classify_runs():
    w = {'runs': 3, 'days': 2}
    assert t.judge([], w, NOW) == ('young', [])
    assert t.judge([(ago(1), 'a', True), (ago(0.5), 'a', False), (ago(0), 'b', True)], w, NOW)[0] == 'flaky'
    assert t.judge([(ago(3), 'a', True), (ago(2), 'b', True), (ago(0), 'c', False)], w, NOW)[0] == 'failing'
    assert t.judge([(ago(3), 'a', False), (ago(2), 'b', True), (ago(0), 'c', True)], w, NOW)[0] == 'active'
    assert t.judge([(ago(1), 'a', True), (ago(0), 'b', True)], w, NOW)[0] == 'young'
    assert t.judge([(ago(1), 'a', True), (ago(0.5), 'b', True), (ago(0), 'c', True)], w, NOW)[0] == 'young'   # under stableDays of history
    state, win = t.judge([(ago(9), 'a', False), (ago(3), 'b', True), (ago(2), 'c', True), (ago(0), 'd', True)], w, NOW)
    assert state == 'stable' and len(win) == 3   # the old failure left the window
    for n in (1, 2, 3, 4):   # red False (the key never failed) only saves the search
        clean = [(ago(n - i), 'a', True) for i in range(n)]
        assert t.judge(clean, w, NOW, False)[0] == t.judge(clean, w, NOW)[0]
    assert t.stem('Expect x (3 of 4)') == 'Expect x' and t.stem('Expect x (cut at 200') == 'Expect x' and t.stem('(only)') == '(only)'
    assert t.check_id('a', 'Expect X (1)') == t.check_id('a', 'expect  x (2)')


def test_history_rotate_ages_rows_and_carries_names(tmp_path):
    p = tmp_path / 'history.jsonl'
    w = {'daysCeil': 10, 'runsCeil': 1}
    rows = [{'at': ago(30).isoformat(), 'a': 'x', 'c': 'id1:5', 'n': {'id1': 'one'}}, {'at': ago(20).isoformat(), 'a': 'y', 'c': 'id2:4'},
            {'at': ago(0).isoformat(), 'a': 'x', 'c': 'id1:3'}]
    keep = t.rotate(str(p), rows, w, NOW)
    assert keep == [{'at': ago(20).isoformat(), 'a': 'y'}, {'at': ago(0).isoformat(), 'a': 'x', 'c': 'id1:3', 'n': {'id1': 'one'}}]
    assert [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] == keep and not list(tmp_path.glob('*.tmp'))
    assert t.rotate(str(p), keep, w, NOW) is keep   # nothing aged out: no rewrite


def test_history_stats_tiers_stable_areas_only(tmp_path, monkeypatch):
    """The tier: stable, names a code file, not kept (a guard test); a flaky area stays out."""
    kb = importlib.import_module('kitbag')
    tp = kb.plugin('tests')
    (tmp_path / 'kitlib' / 'tests' / 'a_tests').mkdir(parents=True)
    for name, body in (('foo', 'def test_foo_runs():\n    """foo.py"""\n'), ('bar', 'def test_bar_guard():\n    """foo.py"""\n'),
                       ('baz', 'def test_baz_runs():\n    """foo.py"""\n')):
        (tmp_path / 'kitlib' / 'tests' / 'a_tests' / f'test_{name}.py').write_text(body, encoding='utf-8')
    monkeypatch.setattr(tp, 'kit_files', lambda kit: ['kitlib/foo.py'])
    monkeypatch.setattr(tp, 'main_clone', lambda kit: str(tmp_path))
    monkeypatch.setattr(tp, 'policy', lambda *a, **k: {'on': False})   # its config read spawns git
    w = tp.window()
    n, span = w['runs'] + 1, w['days'] + 1
    rows = [{'at': ago(span * (n - i) / n).isoformat(), 'tr': f't{i}', 'a': a, 's': 1} for i in range(n) for a in ('foo', 'bar', 'baz')]
    rows += [{'at': ago(0.1).isoformat(), 'tr': f't{n - 1}', 'a': 'baz', 'x': 1}]
    s = tp.stats(str(tmp_path), rows, NOW)
    few = tp.stats(str(tmp_path), rows, NOW, days=False)
    assert few == {k: v for k, v in s.items() if k not in ('byDay', 'week')} and 'byDay' in s   # the pick's tier needs no day table
    assert s['tier'] == ['foo'] and s['kept'] == {'bar': 'holds a guard test'} and [f['area'] for f in s['fix']] == ['baz']
    nm = {'i1': 'Check (1 of 2)', 'i2': 'Check (2 of 2)'}   # two recorded ids, one check per area
    rows = [{'at': ago(span * (n - i) / n).isoformat(), 'tr': f't{max(i, 1)}', 'a': a, 'c': f'i{i % 2 + 1}:' + ('10' if i else '9000!'), 'n': nm}
            for i in range(n) for a in ('foo', 'bar')]
    s = tp.stats(str(tmp_path), rows, NOW)   # the oldest run (failed, 900 s) is outside the window, the mean and the 7 days
    assert s['checks']['stable'] == {'n': 2, 's': 2.0} and s['flaky7'] == {'areas': [], 'checks': []}
    s = tp.stats(str(tmp_path), rows + [{'at': ago(0).isoformat(), 'tr': 'new', 'a': 'foo', 'c': 'i1:10!'}], NOW)
    assert [(f['area'], f['check']) for f in s['fix']] == [('foo', 'Check')]


def test_history_by_day_groups_runs_by_local_day():
    """Each run counts on its own local day (midnight opens a day); a crashed area without a failed check is one failure, one with
    its failed check no second one; the class table is as of the day's end."""
    mid = datetime.datetime.combine(NOW.astimezone().date(), datetime.time()).astimezone()
    before, now = mid - datetime.timedelta(microseconds=1), mid + datetime.timedelta(hours=5)
    by_a = {'foo': [(mid - datetime.timedelta(days=9), 't1', False, 60), (before, 't1', True, 60), (mid, 't1', False, 120)],
            'bar': [(before, 't1', False, None), (mid, 't2', True, 30)]}
    by_c = {'c1': [(before, 't1', True, 1.0), (mid, 't1', False, 1.0)]}
    out, week = t.by_day(by_a, by_c, {'runs': 2, 'days': 2}, now, {'c1': 'foo'})
    y, d = (x.date().isoformat() for x in (before, mid))
    short = lambda r: [r[k] for k in ('runs', 'areas', 'min', 'failed', 'flaky', 'slow')]
    assert list(out) == [y, d]   # the run of 9 days ago and days without a run: no row
    assert short(out[y]) == [1, 2, 1.0, 1, 0, [['foo', 1.0], ['bar', 0.0]]]   # failed: area bar
    assert short(out[d]) == [1, 2, 2.5, 1, 1, [['foo', 2.0], ['bar', 0.5]]]   # failed: check c1 alone; foo passed and failed on t1
    assert short(week) == [2, 4, 3.5, 2, 1, [['foo', 3.0], ['bar', 0.5]]]
    assert out[y]['cls']['checks']['young']['n'] == 1 and out[d]['cls']['checks']['flaky'] == {'n': 1, 's': 1.0}
    assert t.by_day({}, {}, {'runs': 2, 'days': 2}, now)[0] == {}


def test_lint_test_real_flags_unmarked_spawning_tests():
    """TEST-REAL (owner 2026-12-04): run / git_kit / mysqld args or an entry() call without @pytest.mark.real; pytestmark covers a module;
    the lint's wide scan adds kit copies, subprocess / proc.git calls and one fixture or helper level (conftest's and helpers.py's too)."""
    src = ('import pytest\ndef test_a(run):\n    pass\n@pytest.mark.real\ndef test_b(run):\n    pass\ndef test_c(x):\n    entry(x)\n'
           'def test_d(kit_env, fake_exe):\n    pass\ndef test_e(git_kit, mysqld):\n    pass\n')
    assert t.unmarked_real_tests(src) == {'test_a': 2, 'test_c': 7, 'test_e': 11}
    assert t.unmarked_real_tests('import pytest\npytestmark = [pytest.mark.real]\n' + src) == {} and t.unmarked_real_tests('def (') == {}
    more = ('async def test_f(run):\n    pass\nclass TestG:\n    def test_h(self, run):\n        pass\n@pytest.mark.real\nclass TestI:\n'
            '    def test_j(self, run):\n        pass\n')
    assert t.unmarked_real_tests(more) == {'test_f': 1, 'test_h': 4}
    wide = ('@pytest.fixture\ndef waiver(run):\n    pass\ndef test_k(waiver):\n    pass\ndef test_l(kit):\n    pass\n'
            'def test_m():\n    subprocess.run(["git"])\ndef test_n():\n    proc.git(".", "status")\ndef test_o():\n    slot_git(1)\n'
            'def test_p(kit_env):\n    pass\ndef test_q(git_tree):\n    pass\ndef test_r():\n    def run(x):\n        return x\n    run(1)\n'
            'from helpers import slot_git\ndef test_y(module_git_kit):\n    pass\n')
    assert t.unmarked_real_tests(wide) == {}
    assert t.unmarked_real_tests(wide, True, {'git_tree'}, {'slot_git', 'run'}) == {
        'test_k': 4, 'test_l': 6, 'test_m': 8, 'test_n': 10, 'test_o': 12, 'test_q': 16, 'test_y': 23}   # test_r's run is its own fake
    assert t.unmarked_real_tests('import subprocess as sp\nfrom os import system as sh\ndef test_s():\n    sp.run([])\ndef test_t():\n    sh("x")\n', True) == {
        'test_s': 3, 'test_t': 5}   # an import alias spawns as its target
    smokes = ('import pytest\n@pytest.mark.smoke\n@pytest.mark.real\ndef test_u():\n    pass\n@pytest.mark.smoke\ndef test_v():\n    pass\n'
              'class TestW:\n    @pytest.mark.smoke\n    @pytest.mark.real\n    def test_x(self):\n        pass\n')
    assert t.bad_smokes(smokes) == {'test_v': 7, 'test_x': 12}   # a smoke is a module-level real test


def test_lint_test_bugname_flags_tests_named_or_described_for_one_bug():
    """TEST-BUGNAME: a regression / issue / id / date name, or a docstring led by an incident date or run id; a feature
    word (fix round, bug report) or an 'owner <date>' spec citation passes."""
    src = ('def test_regression_lane():\n    pass\ndef test_issue_412_seed():\n    pass\ndef test_fix_round_keeps_verdict():\n    pass\n'
           'def test_bug_report_marks_frame():\n    pass\ndef test_a_b():\n    """2026-12-08: x printed y."""\n'
           'def test_c_d():\n    """faults 2026-12-08: KeyError."""\ndef test_e_f():\n    """kitty-fix-15: refused."""\n'
           'def test_g_h():\n    """owner 2026-12-04: logic tests fake."""\ndef test_http_404_maps_to_none():\n    pass\n'
           'def test_tracker_issue_create():\n    pass\ndef test_i_j():\n    """utf-8: decoded."""\ndef test_k_l():\n    """S-1: rule."""\n'
           'def test_m_n():\n    """Regression: x."""\ndef test_cap_2048_rows():\n    pass\ndef test_seed_2026_12_08():\n    pass\n')
    assert t.bug_named_tests(src) == {'test_regression_lane': 1, 'test_issue_412_seed': 3, 'test_a_b': 9, 'test_c_d': 11, 'test_e_f': 13,
                                      'test_m_n': 25, 'test_seed_2026_12_08': 29}
    assert t.bug_named_tests('def (') == {}


def test_lint_name_testprefix_flags_layout_names_and_stale_areas():
    code = ['kitlib/_kit/host.py', 'kitlib/_kit/os_.py', 'kitlib/bossy/lib/board.py', 'kitlib/tests/mysqld.py', 'skills/reversy/scripts/reversy.py',
            'skills/reversy/scripts/sub/deep.py', 'skills/reversy/notes.py']   # only skills/<s>/scripts/<m>.py is a module
    tests = {'kitlib/tests/core/test_host_generic.py': 'def test_mr_list_pages():\n    pass\ndef test_caps():\n    pass\n',
             'kitlib/tests/core/test_os_timer.py': '', 'kitlib/tests/test_loose.py': '', 'kitlib/tests/reversy_tests/test_reversy.py': '',
             'kitlib/tests/reversy_tests/test_deep.py': '', 'kitlib/tests/reversy_tests/test_notes.py': '',
             'kitlib/tests/bossy_tests/test_board.py': '', 'kitlib/tests/runner/test_mysqld.py': '',
             'kitlib/tests/bossy_tests/test_usage.py': '', 'kitlib/tests/refs/test_board.py': '',
             'kitlib/tests/helpers.py': 'def test_bound():\n    pass\n'}
    got = t.prefix_problems(code + list(tests), tests, "EXTENDED = ('host-generic', 'gone')\nESSENTIAL = ('usage',\n             'lost')\n")
    assert [m.split(':')[0] for _, w, m in got if w == 'kitlib/tests/kit_tests.py'] == ["EXTENDED names area 'gone'", "ESSENTIAL names area 'lost'"]
    assert {(c, w.split(':')[0] if w.count(':') == 1 else w) for c, w, _ in got} == {
        ('NAME-TESTPREFIX', 'kitlib/tests/core/test_host_generic.py'), ('NAME-TESTPREFIX', 'kitlib/tests/bossy_tests/test_usage.py'),
        ('NAME-TESTPREFIX', 'kitlib/tests/refs/test_board.py'), ('NAME-TESTPREFIX', 'kitlib/tests/helpers.py'),
        ('NAME-TESTPREFIX', 'kitlib/tests/kit_tests.py'), ('NAME-TESTPREFIX', 'kitlib/tests/test_loose.py'),
        ('NAME-TESTPREFIX', 'kitlib/tests/reversy_tests/test_deep.py'), ('NAME-TESTPREFIX', 'kitlib/tests/reversy_tests/test_notes.py')}
    assert [w for _, w, _ in got if w.endswith(':3')] == ['kitlib/tests/core/test_host_generic.py:3']


def test_gap_skips_docstring_and_comment_lines(kitbag):
    """kitbag_tests doc_lines / doc_skip: docstring/comment edits are no code lines; deleted/commented-out code and multi-line strings stay code."""
    kt = kitbag.plugin('tests')
    doc_lines, doc_skip = kt.doc_lines, kt.doc_skip
    src = '"""Mod.\nSections: L4 a"""\nimport os\n# ---- a\ndef f(x):\n    """Why,\n    two lines."""\n    return x  # tail\ndef g(): """same line"""; return 1\n'
    assert doc_lines(src) == {1, 2, 4, 6, 7, 10}   # 9: code before the docstring; 10: the trailing empty line
    assert doc_lines('def (') == set()
    # multi-line string '#' / blank lines stay code; UTF-8 col offsets on docstring line
    s3 = 'def f():\n    "hé"  # \u2014\n    x = """\n# in string\n\n"""\n    return x\n'
    assert doc_lines(s3) == {2, 8}   # 4, 5: inside the multi-line string, so not skipped; 8: trailing empty line
    # deleting code anchored on blank line or turning code into comment is NOT skipped; deleting a docstring IS skipped
    old = 'def f(x):\n    y = 1\n\n    if x: return 0\n    return y\n'
    new_del = 'def f(x):\n    y = 1\n\n    return y\n'
    assert doc_skip(new_del, old, '@@ -4 +3,0 @@\n-    if x: return 0\n') == set()
    new_cmt = 'def f(x):\n    y = 1\n\n    # if x: return 0\n    return y\n'
    assert doc_skip(new_cmt, old, '@@ -4 +4 @@\n-    if x: return 0\n+    # if x: return 0\n') == set()
    assert doc_skip('def f():\n    return 1\n', 'def f():\n    """Old."""\n    return 1\n', '@@ -2 +1,0 @@\n-    """Old."""\n') == {1}


def test_gap_counts_a_function_moved_unchanged_as_covered(monkeypatch, tmp_path, kitbag):
    """kitbag_impact moved_unit: a def moved unchanged into a part file is covered by its old path's map entry; a changed body is not."""
    kt = kitbag.plugin('impact')
    old = 'import os\ndef f(x):\n    return x + 1\n'
    monkeypatch.setattr(kt, 'git', lambda kit, *a: (0, old) if a[-1] == 'mb:a.py' else (1, ''))
    m = {'by': {'a.py#f': [0], 'a.py#g': [1]}}
    assert kt.def_source('class K:\n    def f(self):\n        return 2\n', 'K.f') == 'def f(self):\n    return 2'
    assert kt.moved_unit('k', 'mb', m, 'a_part.py', 'f', '# part\ndef f(x):\n    return x + 1\n') == 'a.py#f'
    assert kt.moved_unit('k', 'mb', m, 'a_part.py', 'f', 'def f(x):\n    return x + 2\n') == ''
    (tmp_path / 'a.py').write_text(old, encoding='utf-8')   # still defined in a.py: a copy, not a move
    assert kt.moved_unit(str(tmp_path), 'mb', m, 'a_part.py', 'f', old) == ''
    monkeypatch.setattr(kt, 'renamed_from', lambda *a: '')   # moved_as_is: no map entry, the same body at mb in a changed file
    assert kt.moved_as_is('k', 'mb', ['a.py', 'b.py'], 'b.py', 'f', '# b\ndef f(x):\n    return x + 1\n', {})
    assert not kt.moved_as_is('k', 'mb', ['a.py', 'b.py'], 'b.py', 'f', 'def f(x):\n    return x + 2\n', {})
    assert not kt.moved_as_is('k', 'mb', ['b.py'], 'b.py', 'f', old, {})   # a.py not in the diff
    assert not kt.moved_as_is(str(tmp_path), 'mb', ['a.py', 'b.py'], 'b.py', 'f', old, {})   # still defined in a.py: a copy


def test_gap_counts_a_function_a_tested_verb_runs_as_named(kitbag):
    """kitbag_tests verb_runs: a verb a test runs in a subprocess reaches fn through calls / impl, or a function naming fn as a value."""
    kt = kitbag.plugin('tests')
    nodes = [['x.py check', 'cmd', 0, 1, 0, '', 0], ['check()', 'fn', 0, 1, 0, '', 6], ['r_title()', 'fn', 0, 8, 0, '', 9], ['targets()', 'fn', 0, 11, 0, '', 12],
             ['r_body()', 'fn', 0, 14, 0, '', 15], ['idle()', 'fn', 0, 18, 0, '', 19], ['gone()', 'fn', 0, 21, 0, '', 22]]
    data = {'nodes': nodes, '_inn': {1: {0}, 2: {1}}}
    src = ('def check(c):\n    out = timed(targets, c)\n    for r in RULES:\n        r(c)\n    return out\n\n\ndef r_title(c):\n    return []\n\ndef targets(c):\n'
           '    return []\n\ndef r_body(c):\n    return []\nRULES = [r_body]\n\ndef idle(c):\n    return c  # gone is not used here\n\ndef gone(c):\n    return []\n')
    run = {'a': "sh('x.py check --json')"}
    assert kt.verb_runs(data, 0, 'r_title', src, run)   # calls upstream: check <- x.py check
    assert kt.verb_runs(data, 0, 'targets', src, run)   # no call edge: check names it as a value
    assert kt.verb_runs(data, 0, 'r_body', src, run)   # a module-level RULES = [fn]: check reads RULES
    assert not kt.verb_runs(data, 0, 'gone', src, run)   # a comment naming it is no reference
    assert not kt.verb_runs(data, 0, 'targets', src, {'a': "sh('x.py other')"})


def test_tests_audit_expects_duplicates_dead_refs(tmp_path, kitbag):
    """tests audit: expects keeps asserts inside test functions only; duplicates pairs one long condition under like names (digits
    ignored, a repeat in one test counts once); dead_refs lists SRC paths and kitfn functions the kit no longer has."""
    kt = kitbag.plugin('tests')
    assert kt.essential_areas(dict.fromkeys('abc', ''), "EXTENDED = ('a', 'b')\n") == ['c']
    cond = "out['state'] == 'merged' and out['by'] == 'bot'"
    texts = {'a': ("assert False\n" f"def test_merge_1():\n    assert {cond}\n    assert {cond}\n"
                   "def test_short():\n    assert ok\nx = 1\n    assert stray\n"),
             'b': f"def test_merge_2():\n    t = '''\nrow\n'''\n    assert   {cond}\n",
             'c': (f"def test_other():\n    assert {cond}\n"
                   "P = osp.join(SRC, 'skills', 'zz', 'gone.py')\nQ = osp.join(SRC, 'skills', 'zz', 'here.py')\n"
                   "R = osp.join(SRC, 'skills', 'zz', 'x.local.json')\n" "S = osp.join(SRC, 'kitlib', 'zz', 'gone.py')\n"
                   "f = kitfn('zz', 'alive')\ng = kitfn('zz', 'deleted')\n")}
    got = list(kt.expects(texts))
    assert [(a, n, name) for a, n, name, _ in got if a == 'a'] == [('a', 3, 'test_merge_1'), ('a', 4, 'test_merge_1'), ('a', 6, 'test_short')], got
    assert got[-1][3] == cond and ('b', 5, 'test_merge_2', cond) in got   # a column-0 string line stays in its test
    assert kt.duplicates(texts) == [{'where': ['a:3', 'b:5'], 'name': 'test merge #', 'cond': cond}]
    write_tree(tmp_path, {'skills/zz/here.py': "def alive():\n    pass\n"})
    save_git_repo(tmp_path, 'seed')   # dead_refs lists the kit's tracked files
    assert kt.dead_refs(str(tmp_path), texts) == {'c': {'paths': ['kitlib/zz/gone.py', 'skills/zz/gone.py'], 'functions': ['zz.deleted']}}


def test_a_file_named_nul_is_junk_never_a_crash(tmp_path, kitbag, monkeypatch):
    """load and kit_files: Git Bash's `&> nul` makes a real file of that name; Windows reads its full path as the null device, so relpath raised in cost, lint and flow."""
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'x.md').write_text('x', encoding='utf-8')
    made = [('\\\\?\\' if os.name == 'nt' else '') + os.path.join(str(tmp_path), *p) for p in (['nul'], ['a', 'nul'])]
    try:
        for f in made:
            open(f, 'w').close()
        k, ts = kitbag.load(str(tmp_path)), kitbag.plugin('tests')
        assert k.all == ['a/x.md'] and sorted(f for f, _ in k.junk) == ['a/nul', 'nul'] and 'Git Bash' in k.junk[0][1]
        monkeypatch.setattr(ts, 'git', lambda *a, **kw: (1, '', ''))   # no git: the walk
        assert sorted(ts.kit_files(str(tmp_path))) == ['a/nul', 'a/x.md', 'nul']
    finally:
        for f in made:   # pytest's own cleanup cannot name them
            if os.path.exists(f):
                os.remove(f)
