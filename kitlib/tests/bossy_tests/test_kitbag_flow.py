"""kitbag flow (bossy/kitbag_flow.py, kitbag_impact.py): the impact pick (edited lines of a moved file, the shared prelude, hub names),
pure renames, the linked model's issue codes, impact(), the split plugins' re-exports.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-flow. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp

import pytest

from conftest import SRC
from helpers import git


@pytest.mark.real
def test_impact_pick_counts_only_edited_lines_of_a_moved_file(tmp_path, kitbag):
    """kitbag_impact diff_u0: a renamed file, or one copied behind a forwarder at its old path, changes only its edited lines."""
    fl, r = kitbag.plugin('impact'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    body = ''.join(f'line {i} of a body long enough to stay similar\n' for i in range(40))
    for n in ('a.py', 'b.py'):
        (tmp_path / n).write_text(body, encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'lib').mkdir()
    g('mv', 'a.py', 'lib/a.py')
    (tmp_path / 'lib' / 'b.py').write_text(body.replace('line 7 of', 'line seven of'), encoding='utf-8')
    (tmp_path / 'b.py').write_text('forwarder\n', encoding='utf-8')
    g('add', '-A')
    assert fl.renamed_from(r, mb, 'lib/a.py') == 'a.py' and fl.hunk_lines(r, mb, 'lib/a.py') == []
    assert fl.renamed_from(r, mb, 'lib/b.py') == 'b.py' and fl.hunk_lines(r, mb, 'lib/b.py') == [8]


def test_prelude_picks_the_areas_of_every_workflow_carrying_it(monkeypatch, kitbag):
    """A change to the shared prelude picks the areas of every workflow that bundles it."""
    fl, sc = kitbag.plugin('impact'), kitbag.plugin('scaffold')
    monkeypatch.setattr(sc, 'bundle_sources', lambda kit, files=None: {'workflows/b.js': ['workflows/b/p1-m.js'], 'workflows/t.js': []})
    orig, by = fl.pick_areas, {'workflows/b.js': ['buildy', 'shared'], 'workflows/t.js': ['tidy']}
    monkeypatch.setattr(fl, 'pick_areas', lambda kit, data, texts, path, mb, r=None, stable=None, cover=True:
                        orig(kit, data, texts, path, mb, r, stable, cover) if path == sc.SHARED else (by[path], [f'{path}: x']))
    areas, why = fl.pick_areas(SRC, {}, {}, sc.SHARED, 'HEAD')
    assert areas == ['buildy', 'shared', 'tidy'] and why[0] == f'{sc.SHARED}: shared by 2 workflow(s)'


def test_hub_pick_skips_nested_helpers_and_short_names_unless_alone(monkeypatch, kitbag):
    """pick_areas over kitTests.maxAreas: a changed line names its outermost function, never a nested helper; a name under 5
    characters counts only when no other changed part names an area."""
    fl, f = kitbag.plugin('impact'), 'kitlib/x/js_tdz.py'
    monkeypatch.setattr(fl, 'kit_param', lambda k: 2)
    monkeypatch.setattr(fl, 'pointer_edit', lambda *a: None)
    monkeypatch.setattr(fl, 'hunk_lines', lambda *a: [3, 21])
    nodes = [['check_tdz()', 'fn', 0, 1, 0, '', 10], ['walk()', 'fn', 0, 2, 0, '', 5], ['run()', 'fn', 0, 20, 0, '', 25]]
    t = lambda *src: {f: '', **{f'kitlib/tests/core/test_{n}.py': s for n, s in zip(('alpha', 'beta', 'gamma'), src)}}
    pick = lambda texts: fl.pick_areas(SRC, {'nodes': nodes, 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': ['alpha', 'beta', 'gamma']}, cover=False)[0]
    assert pick(t('walk(x)\n', 'run(y)\n', 'check_tdz(z)\n')) == ['gamma']
    assert pick(t('walk(x)\n', 'run(y)\n', '')) == ['beta']
    assert pick(t('walk(x)\n', 'run(y)\n', "[py, 'js_tdz.py', 'selftest']\n")) == ['beta', 'gamma']   # the file's own selftest rides any change


def test_a_changed_file_brings_its_own_areas_on_every_path(monkeypatch, kitbag):
    """The area named after a code file, else those loading it, join the pick, a hub's and a coverage pick too; a file only its
    callers' areas reach is named (NO OWN AREA)."""
    fl, own = kitbag.plugin('impact'), 'kitlib/_kit/vendors/host_zed.py'
    monkeypatch.setattr(fl, 'kit_param', lambda k: 2)
    monkeypatch.setattr(fl, 'pointer_edit', lambda *a: None)
    monkeypatch.setattr(fl, 'hunk_lines', lambda *a: [])
    tests = {'core/test_host_zed.py': "kit_conf({'gitHostType': 'zed'})\n", 'core/test_dot.py': "kitfn('_kit.net', 'get')\n", 'bossy_tests/test_many.py': 'from _kit import (fmt,\n    net)\n',
             'crafty_tests/test_net.py': "x = 'net'\n", 'core/test_p.py': "im = kitbag.plugin('zed')\n"}
    tests.update({'core/test_host_zed_topic.py': '', 'demo_tests/test_tool_run.py': ''})   # test_<module>_<topic>.py; a skill's script
    texts = {**{f: '' for f in (own, 'kitlib/_kit/host.py', 'skills/demo/scripts/tool.py', 'kitlib/_kit/net.py', 'kitlib/_kit/lone.py', 'kitlib/bossy/kitbag_zed.py')}, **{f'kitlib/tests/{f}': t for f, t in tests.items()}}

    def pick(f, graph):
        return fl.pick_areas(SRC, {'nodes': [], 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': graph}, stable=set())
    zed = ['host-zed', 'host-zed-topic']
    assert pick(own, ['p'])[0] == [*zed, 'p'] and pick(own, ['p', 'dot', 'many'])[0] == zed   # few areas; a hub whose diff names none
    assert pick('skills/demo/scripts/tool.py', [])[0] == ['tool-run'] and fl.topic_areas(texts, 'kitlib/_kit/host.py') == []   # host_zed is the longer module name
    assert pick('kitlib/_kit/net.py', [])[0] == ['dot', 'many'] and pick('kitlib/bossy/kitbag_zed.py', [])[0] == ['p']   # crafty's test_net is another package's
    monkeypatch.setattr(fl, 'cover_pick', lambda *a: (['p'], ['x: coverage']))
    assert pick(own, ['p'])[0] == [*zed, 'p']
    areas, why = pick('kitlib/_kit/lone.py', ['p'])
    line = next(w for w in why if w.startswith('NO OWN AREA kitlib/_kit/lone.py'))
    assert areas == ['p'] and line.endswith(': p') and fl.WHY_ACT.match(line) and not any('NO OWN AREA' in w for w in pick(own, ['p'])[1])


def test_a_shared_file_picks_every_area_that_loads_it(monkeypatch, kitbag):
    """More areas load it than kitTests.maxAreas: they were left out, and a fault in run_exe or write_log (planted 2026-12-24) kept its pick green."""
    im, tests = kitbag.plugin('impact'), kitbag.plugin('tests')
    monkeypatch.setattr(im, 'pointer_edit', lambda *a: None), monkeypatch.setattr(im, 'hunk_lines', lambda *a: [])
    texts = {f: im.read(osp.join(SRC, f)) for f in tests.kit_files(SRC) if f.startswith(('kitlib/_kit/', 'kitlib/tests/'))}
    for f, red in (('kitlib/_kit/proc.py', {'tracker', 'clock-fmt-locks', 'host', 'work'}), ('kitlib/_kit/log.py', {'deploys'})):
        got = im.pick_areas(SRC, {'nodes': [], 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': []}, stable=set())[0]
        assert red <= set(got) and len(im.own_areas(texts, f)) > int(im.kit_param('kitTests.maxAreas')), (f, red - set(got))


def test_an_older_coverage_map_adds_areas_and_leaves_out_none(monkeypatch, kitbag):
    im, f = kitbag.plugin('impact'), 'kitlib/crafty/lib/zed.py'
    monkeypatch.setattr(im, 'pointer_edit', lambda *a: None)
    monkeypatch.setattr(im, 'cover_pick', lambda *a: (['ran'], ['x: coverage']))
    pick = lambda: im.pick_areas(SRC, {'nodes': [], 'files': [{'id': f}], 'edges': []}, {f: '', 'kitlib/tests/core/test_other.py': ''}, f, 'HEAD', {'areas': ['graph']}, stable=set())[0]
    for late, want in ((set(), ['ran']), ({'removed'}, ['ran']), ({'other'}, ['graph', 'ran'])):   # one area not run since is enough
        monkeypatch.setattr(im, 'load_map', lambda *a, late=late: {'late': late})
        assert pick() == want


def test_a_hub_more_areas_ran_than_the_cap_fills_its_pick_from_them(monkeypatch, kitbag):
    """27 areas ran adapters.py's changed function and the pick was the 2 whose text names it (2026-12-25)."""
    im, f = kitbag.plugin('impact'), 'kitlib/_kit/zed.py'
    for n, v in (('pointer_edit', lambda *a: None), ('hunk_lines', lambda *a: [3]), ('kit_param', lambda k: 3), ('guard_areas', lambda k: {'guard'}),
                 ('load_map', lambda *a: {'by': {f + '#go': range(5)}, 'area': dict(enumerate(('big', 'guard', 'names', 'small', 'uses')))})):
        monkeypatch.setattr(im, n, v)
    text = {'big': 'x' * 90, 'guard': 'y' * 50, 'names': f, 'small': '', 'uses': 'go(1)'}
    texts = {f: '', **{f'kitlib/tests/core/test_{a}.py': t for a, t in text.items()}}
    data = {'nodes': [['go()', 'fn', 0, 1, 0, '', 10]], 'files': [{'id': f}], 'edges': [], 'issues': [], 'cycles': []}
    got, why = im.cover_pick(SRC, data, texts, f, 'HEAD', 3, ['names', 'guard'])
    assert len(got) == 3 and 'names' in got and 'big' not in got and any('5 areas ran its changed parts' in w for w in why), got
    for tier in (set(), {'graphy'}):   # the caller's graph and tier, never the live ones
        assert ('graphy' in im.cover_pick(SRC, data, texts, f, 'HEAD', 3, ['names'], {'areas': ['graphy']}, tier)[0]) == (not tier)


def test_a_new_test_file_picks_the_area_list_check_too(kitbag):
    """Only kit-tests-runner sees an area no set lists: a new one landed green and turned main red (2026-12-24)."""
    fl, runner = kitbag.plugin('impact'), 'kitlib/tests/runner/test_kit_tests_runner.py'
    new, old = 'kitlib/tests/core/test_zz_new.py', 'kitlib/tests/bossy_tests/test_kitbag_flow.py'
    texts = {runner: '', new: '', old: ''}
    pick = lambda f: fl.pick_areas(SRC, {'nodes': [], 'files': [{'id': f}], 'edges': []}, texts, f, 'HEAD', {'areas': []}, stable=set())[0]
    assert pick(new) == ['kit-tests-runner', 'zz-new'] and pick(old) == ['kitbag-flow']


def test_a_reuse_counts_every_area_a_change_can_reach(monkeypatch, kitbag):
    """reach_areas (the reuse key): shared code and config touch every area; else callers, who ran the part and, uncaptured, who is two calls away."""
    fl, f, cfg = kitbag.plugin('impact'), 'kitlib/crafty/lib/zed.py', 'kitlib/crafty/kit.example.json'
    texts = {**{f'kitlib/tests/core/test_{a}.py': 'import hub\n' for a in ('near', 'r1', 'r2', 'far', 'new')}, f: '', 'kitlib/crafty/hub.py': '', **{f'kitlib/tests/core/test_h{i}.py': 'import hub\n' for i in range(2)}, 'kitlib/_kit/net.py': "P = 'kit.example.json'\n",
             'kitlib/_kit/vendors/v.py': '', cfg: '{}', 'kitlib/crafty/other.json': '{}'}
    m = {'by': {f + '#f': {1}, f + '#g': {2}}, 'area': {1: 'r1', 2: 'r2', 3: 'far', 4: 'near'}, 'tree': 'M', 'trees': {'far': 'M'}}
    since = [0, 'kitlib/tests/core/test_r1.py\nkitlib/tests/helpers.py\n']   # git's test files changed since the map's tree
    monkeypatch.setattr(fl, 'git', lambda kit, *a: (*since, '') if a == ('diff', '--name-only', 'M', '--', 'kitlib/tests') else (1, '', ''))
    monkeypatch.setattr(fl, 'kit_param', lambda k: 4)
    monkeypatch.setattr(fl, 'load_map', lambda *a: m)
    monkeypatch.setattr(fl, 'impact', lambda data, p, depth, texts: {'areas': ['near'] + ['far', 'new'] * (depth > 1)})
    reach = lambda p: fl.reach_areas(SRC, {}, texts, p, 'T')
    for units, want in (({f + '#f': 1}, ['near', 'new', 'r1']), ({f + '#h': 1}, ['near', 'new', 'r1', 'r2'])):   # new: never captured; a part the map lacks: any part
        monkeypatch.setattr(fl, 'changed_units', lambda *a, u=units: u)
        assert reach(f) == want
    m['late'] = {'far'}   # its row is from an older map that lost hits: no proof it never ran the file
    assert reach(f) == ['far', 'near', 'new', 'r1', 'r2']
    del m['late']
    for since[:] in ([0, 'kitlib/tests/core/test_far.py\n'], [128, '']):   # its test file is not the one the map saw; the map's tree is gone
        assert reach(f) == ['far', 'near', 'new', 'r1', 'r2'], since
    since[:] = [0, '']
    for t, more in (({'far': 'M'}, []), ({'far': 'M0'}, ['far']), (None, ['far'])):   # its rows' own tree counts, never the map's
        m['trees'] = t
        assert reach(f) == [*more, 'near', 'new', 'r1', 'r2'], t
    del m['trees']
    assert reach('kitlib/_kit/vendors/v.py') == reach('kitlib/crafty/other.json') == ['far', 'near', 'new']   # the map never saw the file
    texts = {**texts, 'kitlib/tests/core/test_far.py': '@pytest.mark.real\n'}   # it may start a child process, which the map does not trace
    assert reach(f) == ['far', 'near', 'new', 'r1', 'r2']
    assert [reach(x) for x in ('kitlib/_kit/net.py', 'kitlib/_kit/gone.py', cfg, 'kitlib/crafty/hub.py')] == [None] * 4 and reach('README.md') == []
    # N656: a file the tests load (an import, or a script they start) counts only for those; a real area that cannot load it keeps its green run
    texts = {**texts, 'kitlib/crafty/run.py': 'from lib import zed\n', 'kitlib/tests/core/test_r2.py': "RUN = ['run.py']\n"}
    m['trees'] = dict.fromkeys(('far', 'near', 'r1', 'r2'), 'M')
    assert reach(f) == ['new', 'r1', 'r2']   # far is real, but nothing of it loads zed
    assert fl._loads(texts)['kitlib/crafty/run.py'][0] == {f} and fl.load_readers(texts, 'kitlib/crafty/adapters/x.py') is None   # picked by name at run time: unknown
    for named in ("T = 'lib.zed:fn'\n", "importorskip('zed')\n"):   # a hook table's module:function, a bare module name
        assert fl.load_readers({**texts, 'kitlib/tests/core/test_h0.py': named}, f) == {'r2', 'h0'}, named
    m['by'][f + '#g'].add(3)   # the map saw far run another part of the file: nothing else says so
    monkeypatch.setattr(fl, 'changed_units', lambda *a: {f + '#f': 1})
    assert reach(f) == ['far', 'new', 'r1', 'r2']
    m['by'][f + '#g'].discard(3)
    monkeypatch.setattr(fl, 'changed_units', lambda *a: {f + '#h': 1})
    texts = {**texts, 'kitlib/tests/core/test_near.py': "kitfn('crafty.lib.zed')\n"}
    assert reach(f) == ['near', 'new', 'r1', 'r2']
    texts = {**texts, 'kitlib/tests/helpers.py': 'from lib import zed\n'}   # shared setup loads it: every real area can
    assert reach(f) == ['far', 'near', 'new', 'r1', 'r2']


def test_a_brace_in_a_js_regex_ends_no_function_later(kitbag):
    """spans_of: a change below such a function is not counted as its own (learny.js argsOf reached to the end of the file)."""
    src = ['const a = (s) => { if (!/^[{[]/.test(s)) return {}; return 1 }', 'const b = 2 / 1', 'function c() {', ' return { x: 4 / 2 }', '}', 'd()']
    spans = lambda *a: kitbag.plugin('flow').spans_of(list(a), 'js')
    assert spans(*src) == [(0, 0, 'a'), (2, 4, 'c')]
    for ln in (' const u = `x=/${b / 2}`', " const v = 'a' / 2; if (y) { z = 4 / 2 }"):   # a template, a division: no regex
        assert spans('function c() {', ln, ' return 1', '}', 'd()')[0] == (0, 3, 'c'), ln


def test_parse_cache_appends_the_changed_files_and_heals(tmp_path, kitbag):
    fl, f = kitbag.plugin('flow'), str(tmp_path / 'm.json')
    big = {f'f{i}': {'h': str(i), 'p': {'parts': ['x' * 50], 'refs': []}} for i in range(40)}
    fl.write_parses(f, big, big, fl.read_parses(f)[1])
    got, room = fl.read_parses(f)
    assert got == big and room > 0
    first = open(f, 'rb').read()
    new = {**{k: v for k, v in big.items() if k != 'f1'}, 'f2': {'h': 'n', 'p': {'parts': ['\u2028'], 'refs': []}}}
    fl.write_parses(f, new, {'f2': new['f2'], 'f1': None}, room)
    raw = open(f, 'rb').read()
    assert raw.startswith(first) and len(raw) - len(first) < 250 and fl.read_parses(f)[0] == new
    with open(f, 'ab') as fh:
        fh.write(b'{"v":"old","files":{"f3":null}}\n')   # an older kit's process
    assert fl.read_parses(f)[0] == new
    fl.write_parses(f, new, big, fl.read_parses(f)[1])   # more than half of line 1: written whole again
    assert open(f, 'rb').read().count(b'\n') == 1 and fl.read_parses(f)[0] == new
    with open(f, 'ab') as fh:
        fh.write(b'{"f3": {"h')   # a cut append
    assert fl.read_parses(f) == ({}, 0)


def test_impact_print_counts_per_file_and_keeps_what_the_author_acts_on(capsys, kitbag):
    """print_impact: a file's callers are counted per file (rows in the report file), a part's few are rows; of the reasons only WARN, GAP and RENAME print."""
    im = kitbag.plugin('impact')
    row = lambda f, n: {'depth': 1, 'kind': 'fn', 'label': f'g{n}()', 'file': f, 'line': n, 'edge': 'calls', 'via': 'x'}
    r = {'query': 'a.py', 'matched': 'file', 'depth': 1, 'seeds': [{}], 'files': ['a.py'], 'upstream': [row('b.py', 1), row('b.py', 2), row('c.py', 3)], 'downstream': [],
         'tests': [], 'areas': [], 'why': ['a.py: 2 area(s) name it', 'WARN a.py: no area'], 'broken': [], 'unreachable': [], 'unhandled': [], 'cycles': []}
    rep = kitbag.Report('impact-t')
    assert im.print_impact(r, rep) == 0
    out = capsys.readouterr().out
    assert ': 3: b.py 2, c.py 1' in out and 'g1()' not in out and 'WARN a.py: no area' in out and 'area(s) name it' not in out and 'broken chains' not in out
    assert any('g1()' in x for x in rep.kept) and any('area(s) name it' in x for x in rep.kept)
    im.print_impact(dict(r, matched='name', broken=[{'code': 'GAP', 'text': 't'}]), kitbag.Report('impact-t'))
    out = capsys.readouterr().out
    assert 'g1() (b.py:1) calls' in out and 'broken chains: 1\n  GAP t' in out
    many = [row(f'{c}.py', 1) for c in 'abcde']
    im.print_impact(dict(r, upstream=many, downstream=many), kitbag.Report('impact-t'))
    up, down = capsys.readouterr().out.split('downstream')
    assert 'e.py 1' in up and 'c.py 1, + 2 file(s)' in down   # every caller, the first callees


def _linked(fl, texts, parts, refs):
    from types import SimpleNamespace as NS
    k = NS(files=list(texts), fileset=set(texts), texts=texts, skills=[], agents={}, workflows={}, dir=SRC)
    parsed = {f: {'parts': parts.get(f, []), 'refs': refs.get(f, [])} for f in texts}
    return fl.link(k, parsed, [('FLOW-MODEL', 'kitlib/x/a.py', 'parse failed')])


def test_flow_issue_codes_from_linked_parts(kitbag):
    """link: NO-BOUND (a loop with no bound), UNRESOLVED (a state store the kit lacks; 'runtime' is built in), UNHANDLED (an outcome nothing branches on; a `== 'v'` anywhere handles it), DEAD-END (a
    workflow decision whose outcomes all lead nowhere), GAP (a named cycle's missing hop), a parser problem passed through; a
    `flow: <reason>` marker at the source line makes one deliberate (listed, not counted)."""
    fl, a, w = kitbag.plugin('flow'), 'kitlib/x/a.py', 'workflows/w.js'
    texts = {a: "def go():\n    while True:   # flow: polls until killed\n        pass\ndef seen(v):\n    return v == 'kept'\n", w: 'x\n'}
    parts = {a: [(f'{a}#go', 'go()', 'fn', 1, ''), (f'{a}#chk', 'check', 'decision', 4, '')], w: [(f'{w}#ask', 'ask', 'decision', 1, '')]}
    refs = {a: [('nobound', f'{a}#go', 'go()', f'{a}:2'), ('enum', f'{a}#chk', ['zork', 'kept']), ('state', f'{a}#chk', 'no-such-store', 'r', 5),
                ('state', f'{a}#chk', 'runtime', 'r', 5)],
            w: [('enum', f'{w}#ask', ['lost'])]}
    d = _linked(fl, texts, parts, refs)
    got = [(i['code'], i['text']) for i in d['issues']]
    assert [t for c, t in got if c == 'UNRESOLVED'] == [f'state no-such-store: no such command/step ({a}:5)']   # the built-in runtime store resolves
    assert ('UNHANDLED', f'check outcome zork: nothing branches on it ({a}:4)') in got and not [t for c, t in got if 'kept' in t]
    assert ('DEAD-END', f'ask: outcomes lost lead nowhere ({w}:1)') in got and ('FLOW-MODEL', f'{a}: parse failed') in got
    assert any(c == 'GAP' and 'cycle "heartbeat"' in t for c, t in got)
    import re   # the heartbeat timer is the doc line naming its setting, never another '30 min' row
    from types import SimpleNamespace as NS
    timers = []
    rec = NS(part=lambda *x: timers.append(x) or x[0], ref=lambda *x: None)
    for line in ('Heartbeat every `supervise.heartbeatMinutes`: bossy.py supervise.', 'Flush the cache every 30 min.'):
        fl.doc_control(rec, 'ROUTER.md#E1', line, 1)
    beat = fl.NAMED[0][1][0][1]
    assert [bool(re.search(beat, x[1])) for x in timers if x[2] == 'timer'] == [True, False]
    N = {'t': ['', 'every supervise.heartbeatMinutes', 'timer'], 'e1': ['', 'E1', 'row'], 's': ['', 'bossy.py supervise', 'cmd'],
         'a': ['', 'ACT x', 'outcome'], 'x1': ['', 'x1', 'doc'], 'x2': ['', 'x2', 'doc'], 'x3': ['', 'x3', 'doc']}
    run = lambda *es: fl.named_cycles(N, {i: (a, b, 'next', '', '') for i, (a, b) in enumerate(es)}, [])[0]['gaps']
    ring = [('s', 'a'), ('a', 'e1'), ('e1', 't')]   # the timer's hop to supervise: 3 edges at most, never a detour through shared docs
    assert run(('t', 'e1'), ('e1', 's'), *ring) == [] and run(('t', 'x1'), ('x1', 'x2'), ('x2', 'x3'), ('x3', 's'), *ring) != []
    assert 'NO-BOUND' not in {c for c, _ in got} and [x['deliberate'] for x in d['deliberate'] if x['code'] == 'NO-BOUND'] == ['polls until killed']


def test_flow_impact_walks_callers_and_callees_to_the_tests(kitbag):
    """impact: seeds by file, exact name or substring; callers up and callees down to depth (containment never walked); a test file
    reached is a test, its area picked; an issue on a touched node is broken; a seed nothing reaches is unreachable."""
    fl = kitbag.plugin('impact')
    files = ['kitlib/x/a.py', 'kitlib/x/b.py', 'kitlib/x/c.py', 'kitlib/tests/core/test_a.py']
    nodes = [['a()', 'fn', 0, 1, 0, 'kitlib/x/a.py#a'], ['b()', 'fn', 1, 5, 0, 'kitlib/x/b.py#b'], ['c()', 'fn', 2, 9, 0, 'kitlib/x/c.py#c'],
             ['test_a_runs()', 'fn', 3, 2, 0, 'kitlib/tests/core/test_a.py#test_a_runs'], ['lone()', 'fn', 0, 9, 0, 'kitlib/x/a.py#lone']]
    data = {'nodes': nodes, 'files': [{'id': f} for f in files], 'cycles': [], 'issues': [{'code': 'UNRESOLVED', 'node': 1, 'text': 'b()'}],
            'edges': [[1, 0, 'calls', 'b calls a'], [2, 1, 'calls', 'c calls b'], [3, 0, 'calls', 'test'], [0, 4, 'has', '']]}
    r = fl.impact(data, 'a()', depth=1)
    assert r['matched'] == 'name' and [u['label'] for u in r['upstream']] == ['b()', 'test_a_runs()'] and r['downstream'] == []
    assert r['tests'] == ['kitlib/tests/core/test_a.py'] and r['areas'] == ['a'] and r['broken'] == [{'code': 'UNRESOLVED', 'text': 'b()'}]
    assert [u['label'] for u in fl.impact(data, 'a()')['upstream']] == ['b()', 'test_a_runs()', 'c()']   # depth 2
    assert fl.impact(data, 'a.py')['matched'] == 'file' and [s['label'] for s in fl.impact(data, 'a.py')['seeds']] == ['a()', 'lone()']
    lone = fl.impact(data, 'lon')
    assert lone['matched'] == 'substring' and [u['label'] for u in lone['unreachable']] == ['lone()']


@pytest.mark.real
def test_gap_counts_a_pure_function_rename_as_renamed(tmp_path, kitbag):
    """kitbag_impact diff_renames / rename_lines: a def renamed with the same signature and its call sites are rename lines (no new
    test asked); a line that also changes logic, or a def whose signature changed, is not."""
    fl, r = kitbag.plugin('impact'), str(tmp_path)
    g = lambda *a: git(r, *a).stdout
    (tmp_path / 'm.py').write_text('def invoke_shell(cmd, log=None):\n    return cmd\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.invoke_shell("a")\ny = m.invoke_shell("b") + 1\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    mb = g('rev-parse', 'HEAD').strip()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd\n\n\ndef kept(a, b=0):\n    return a\n', encoding='utf-8')
    (tmp_path / 'c.py').write_text('import m\nx = m.run_shell("a")\ny = m.run_shell("b") + 2\nz = "m:invoke_shell_x"\n', encoding='utf-8')
    rn = fl.diff_renames(r, mb, ['m.py', 'c.py'])
    assert rn == {'invoke_shell': 'run_shell'}   # keep -> kept changed its signature: not a rename
    assert fl.rename_lines(fl.diff_u0(r, mb, 'm.py'), rn) == {1}
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), rn) == {2}   # line 3 also changes + 1 -> + 2
    assert fl.rename_lines(fl.diff_u0(r, mb, 'c.py'), {}) == set()
    (tmp_path / 'm.py').write_text('def run_shell(cmd, log=None):\n    return cmd + 1\n\n\ndef keep(a):\n    return a\n', encoding='utf-8')
    assert fl.diff_renames(r, mb, ['m.py']) == {}   # same signature, new body: new logic under a new name, no rename



def test_flow_split_plugins_reexport(kitbag):
    """The plugin split: old plugin('flow' | 'tests' | 'admin').<name> callers reach the kitbag_impact, kitbag_cost and
    kitbag_faults names; the cost renderer is an asset file next to its plugin."""
    import os.path as osp
    for old, mods in (('flow', ('impact',)), ('tests', ('impact',)), ('admin', ('cost', 'faults'))):
        o = kitbag.plugin(old)
        for m in mods:
            assert all(getattr(o, n) is getattr(kitbag.plugin(m), n) for n in o._MOVED[m]), (old, m)
    assert osp.isfile(kitbag.plugin('cost').COST_MJS)


def test_diff_gap_counts_changed_lines_no_check_runs_or_names(tmp_path, monkeypatch, kitbag):
    """diff_gap (the untested-code check): a changed function is covered when the map ran it, named when a test names it, else a gap."""
    fl = kitbag.plugin('impact')
    f = 'kitlib/crafty/lib/zed.py'
    (tmp_path / 'kitlib/crafty/lib').mkdir(parents=True)
    (tmp_path / f).write_text('def ran():\n    return 1\n\n\ndef named():\n    return 2\n\n\ndef bare():\n    return 3\n', encoding='utf-8')
    for name, fake in (('load_map', lambda *a: {'by': {f + '#ran': {1}}}), ('diff_renames', lambda *a: {}), ('renamed_from', lambda *a: ''), ('diff_u0', lambda *a: ''),
                       ('git', lambda *a: (1, '', '')), ('changed_units', lambda *a: {f + '#ran': 2, f + '#named': 2, f + '#bare': 2}), ('inbound', lambda data: {})):
        monkeypatch.setattr(fl, name, fake)
    got = fl.diff_gap(str(tmp_path), {'nodes': [], 'files': [], '_inn': {}}, {'kitlib/tests/core/test_a.py': 'y = named()\n'}, [f, 'README.md', 'kitlib/tests/core/test_a.py'], '')
    assert (got['lines'], got['covered'], got['named'], got['gap'], got['units'], got['pct']) == (6, 2, 2, 2, [f + '#bare'], 66.7)
