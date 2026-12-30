"""kit admin (bossy/lib/kit_admin.py, land_train.py): the land train (order, bisect, area reuse, push retries, bounces, a hung chunk, phase age, hold cap), the weekly full run, the pre-push scan past a stale remote ref, fit_status. Usage: python -X utf8 kitlib/tests/kit_tests.py --area kit-admin. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, subprocess, sys
import os.path as osp

import pytest

from bossy.lib import supervise_resources as sr
from helpers import _commit, _repo, git


@pytest.mark.real
def test_land_kept_while_dir_tests_run(tmp_path):
    from bossy.lib import land_train
    (tmp_path / 'kitlib' / 'tests').mkdir(parents=True)
    assert not land_train.dir_tests_running(str(tmp_path))
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)', str(tmp_path / 'kitlib' / 'tests' / 'kit_tests.py')])   # hidden-ok: the runner's console
    try:
        h = {'graceLeft': 3, 'graceMin': 10}
        assert land_train.dir_tests_running(str(tmp_path), h) and h['graceLeft'] is None
    finally:
        p.kill()
        p.wait(5)


def test_train_order_alone_and_after():
    from bossy.lib import kit_admin as ka, land_train
    assert ka.train_areas is land_train.train_areas and ka.TRAIN_BRANCH == 'kit/train'   # re-exported: the train tree's subprocess reads kit_admin
    e = [{'branch': 'kit/a', 'at': '1', 'after': ['kit/c']}, {'branch': 'kit/b', 'at': '2'}, {'branch': 'kit/c', 'at': '3'}, {'branch': 'kit/d', 'at': '0', 'after': ['kit/gone']}]
    assert [x['branch'] for x in ka.train_order(e)] == ['kit/d', 'kit/b', 'kit/c', 'kit/a']   # an unboarded dep is ignored
    assert [x['branch'] for x in ka.next_train(e + [{'branch': 'kit/split', 'at': '9', 'alone': True}])] == ['kit/split']


def test_train_bisect_blames_only_the_culprit():
    from bossy.lib import kit_admin as ka
    e = [{'b': n, 'areas': ar} for n, ar in (('a', {'x'}), ('b', {'y'}), ('c', {'x'}), ('d', {'x'}), ('e', {'x'}))]
    runs = []

    def retest(sub, areas, bad='d'):
        runs.append([x['b'] for x in sub])
        return set(areas) if any(x['b'] == bad for x in sub) else set()
    assert ka.train_bisect(e, {'x'}, lambda x: x['areas'], retest)['b'] == 'd' and all('b' in r for r in runs)   # y-only branch always kept
    assert ka.train_bisect(e, {'x'}, lambda x: x['areas'], lambda s, a: set(a)) is None   # fails without any suspect: main red, nobody bounced
    assert ka.train_bisect(e, {'z'}, lambda x: x['areas'], retest) is None


@pytest.mark.real
def test_red_areas_reuse_green_of_untouched_tree(tmp_path):
    from bossy.lib import kit_admin as ka
    recs, src = [{'tree': 'T0', 'areas': {'a': 'pass', 'b': 'pass', 'c': 'fail'}}], {}
    diff = lambda t1, t2: (0, ['skills/x.py'])   # main or another boarded branch changed x.py, which area b covers
    assert ka._red_areas(str(tmp_path), ['a', 'b', 'c'], {'skills/x.py': ['b']}, 'T1', recs=recs, diff=diff) == ['b', 'c']
    assert ka._red_areas(str(tmp_path), ['a', 'c'], {}, 'T0', recs=recs, diff=diff, src=src) == ['c'] and src == {'a': recs[0]}   # which run a reuse is from
    assert ka._red_areas(str(tmp_path), ['a'], {}, 'T0', recs=[{**recs[0], 'reused': ['a']}], diff=diff) == ['a']   # a copied pass is no run
    (tmp_path / 'kitlib' / 'tests' / 'core').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'tests' / 'core' / 'test_a.py').write_text("f = kitfn('crafty.lib.gate', 'x')\nfrom _kit import clock, paths\n", encoding='utf-8')
    (tmp_path / 'kitlib' / 'tests' / 'runner').mkdir()
    (tmp_path / 'kitlib' / 'tests' / 'runner' / 'test_a.py').write_text("import kitbag_tests as t\n", encoding='utf-8')   # the area's file in a second marker folder
    for f, red in (('kitlib/crafty/lib/gate.py', ['a']), ('kitlib/_kit/paths.py', ['a']), ('kitlib/crafty/lib/wt.py', []), ('kitlib/tests/runner/test_a.py', ['a']),
                   ('kitlib/tests/gone/test_a.py', ['a']), ('kitlib/tests/core/test_ab.py', []), ('kitlib/bossy/kitbag_tests.py', ['a']), ('kitlib/bossy/kitbag.py', []),
                   ('skills/x/scripts/kitbag_tests.py', ['a']), ('kitlib/tests/helpers.py', ['a']), ('kitlib/tests/pytest.ini', ['a'])):   # imported by name, the area's files (any marker, deleted), shared setup
        assert ka._red_areas(str(tmp_path), ['a'], {}, 'T1', recs=recs, diff=lambda t1, t2: (0, [f])) == red, f
    unmapped = lambda t1, t2: (0, ['kitlib/crafty/lib/wt.py'])   # a rebase brought a kit file the pick never mapped
    assert ka._red_areas(str(tmp_path), ['a'], {}, 'T1', recs=recs, diff=unmapped, strict=True) == ['a']
    assert ka._red_areas(str(tmp_path), ['a'], {'kitlib/crafty/lib/wt.py': ['b']}, 'T1', recs=recs, diff=unmapped, strict=True) == []
    hit = lambda f, t: ['a', 'x']   # the blast-radius pick of the unmapped file: only the areas it hits re-run, the rest are reused
    assert ka._red_areas(str(tmp_path), ['a', 'b'], {}, 'T1', recs=[{'tree': 'T0', 'areas': {'a': 'pass', 'b': 'pass'}}], diff=unmapped, strict=True, pick=hit) == ['a']
    assert ka._red_areas(str(tmp_path), ['b'], {}, 'T1', recs=[{'tree': 'T0', 'areas': {'b': 'pass'}}], diff=unmapped, strict=True, pick=lambda f, t: None) == ['b']   # a failed pick blocks
    for new, red in (([], []), (['skills/x.py'], ['b']), (['kitlib/tests/core/test_a.py'], ['a']), (['kitlib/tests/helpers.py'], ['a', 'b'])):   # run before the commit, same files after it: only a file git
        rec = {'tree': 'T1', 'clean': False, 'untracked': new, 'areas': {'a': 'pass', 'b': 'pass'}}                                                   # did not track yet was missing in the tests' kit copies
        assert ka._red_areas(str(tmp_path), ['a', 'b'], {'skills/x.py': ['b']}, 'T1', recs=[rec], diff=diff) == red, new
    rec = {'tree': 'T1', 'untracked': ['skills/x.py'], 'areas': {'a': 'pass', 'b': 'fail'}}   # such a file voids a pass, never a fail
    assert ka._red_areas(str(tmp_path), ['a', 'b'], {'skills/x.py': ['b']}, 'T1', recs=[{'tree': 'T1', 'areas': {'a': 'pass', 'b': 'pass'}}, rec], diff=diff) == ['b']
    d = _repo(tmp_path, 'kit/c')[0]
    trees = [git(d, 'rev-parse', f'{_commit(d, "x", **{"x.py": t})}^{{tree}}').stdout.strip() for t in
             ('"""m\nSections: L3 f"""\ndef f():\n    """doc"""\n    return 1\n', '"""m\nSections: L4 f"""\n# why\ndef f():\n    """doc"""\n    return 1  # one\n',
              '"""m\nSections: L3 f"""\ndef f():\n    """doc, reworded"""\n    return 1\n')]
    for t, red in ((trees[1], []), (trees[2], ['b'])):   # code_changed / _blob_code: a comment or map edit keeps the green run; a docstring is read as __doc__
        assert ka._red_areas(str(d), ['b'], {'x.py': ['b']}, t, recs=[{'tree': trees[0], 'areas': {'b': 'pass'}}]) == red


@pytest.mark.real
def test_same_code_reads_each_blob_once_and_never_answers_for_another(tmp_path, monkeypatch):
    from bossy.lib import kit_admin as ka
    d0 = _repo(tmp_path, 'kit/c')[0]
    d = str(d0)
    tree = lambda **files: git(d, 'rev-parse', f'{_commit(d0, "x", **files)}^{{tree}}').stdout.strip()
    one, note, two = (tree(**{'x.py': t}) for t in ('a = 1\n', 'a = 1  # why\n', 'a = 2\n'))
    back, bad = tree(**{'x.py': 'a = 1\n', 'y.py': 'b = 1\n'}), tree(**{'x.py': 'a = (\n'})
    git(d, 'mv', 'y.py', 'z.py')
    moved = tree(**{'x.py': 'a = 1\n'})
    reads, real = [], ka.proc.git
    monkeypatch.setattr(ka.proc, 'git', lambda root, *a, **k: reads.append(a) or real(root, *a, **k))
    for _ in range(2):   # the second round answers from what the first kept
        assert [ka._same_code(d, one, t, 'x.py') for t in (note, two, back, bad, moved)] == [True, False, True, False, True]
        assert not ka._same_code(d, bad, bad, 'x.py')   # no parse: never called the same
        assert [ka._same_code(d, back, moved, f) for f in ('y.py', 'z.py', 'gone.py')] == [False] * 3   # renamed: gone here, new there
    assert sorted('ls-tree' if 'ls-tree' in a else a[0] for a in reads) == ['cat-file'] * 5 + ['ls-tree'] * 6  # x.py's four texts and y.py's; six trees
    (d0 / 'sub').mkdir()
    low, top = (tree(**{'x.py': t, 'sub/x.py': 's = 1\n'}) for t in ('a = 1\n', 'a = 2\n'))
    assert not ka._same_code(f'{d}/sub', low, top, 'x.py')   # a root below the repo top: the path is still the top's
    fail = [True]
    monkeypatch.setattr(ka.proc, 'git', lambda root, *a, **k: real(root, 'no-such-verb') if fail[0] else real(root, *a, **k))
    ka._tree_blobs.cache_clear(), ka._blob_code.cache_clear()
    assert not ka._same_code(d, one, note, 'x.py')   # git failed: tested again, and the failure is not kept
    fail[0] = False
    assert ka._same_code(d, one, note, 'x.py')


def test_change_pick_maps_by_the_old_blob(monkeypatch):
    from _kit import paths
    from bossy.lib import kit_admin as ka
    root, calls = os.path.dirname(paths.KITLIB), []
    monkeypatch.setattr(ka, '_git', lambda *a, root=None: (0, [f'100644 blob {b}\t{f}' for f, b in (('kitlib/bossy/bossy.py', 'b1' if a[-1] != 'T3' else 'b2'), ('d.md', 'd1'))]))
    monkeypatch.syspath_prepend(os.path.join(paths.KITLIB, 'bossy'))
    import kitbag
    fl = kitbag.plugin('impact')
    monkeypatch.setattr(kitbag, 'load', lambda r: type('K', (), {'files': ['d.md'], 'texts': {}})()), monkeypatch.setattr(fl, 'page_data', lambda k, x: {})
    monkeypatch.setattr(fl, 'pick_areas', lambda kit, data, texts, f, t, **k: calls.append((f, t)) or (['a'] if t == 'T3' else [], []))
    monkeypatch.setattr(fl, 'reach_areas', lambda *a: [])
    pick = ka._change_pick(root, 'T')
    f = 'kitlib/bossy/bossy.py'
    assert pick(f, 'T1') == [] and pick(f, 'T2') == [] and calls == [(f, 'T1')]   # the same old blob: one pick
    assert pick(f, 'T3') == ['a']
    monkeypatch.setattr(fl, 'pick_areas', lambda *a, **k: (['own'], []))
    monkeypatch.setattr(fl, 'reach_areas', lambda kit, data, texts, f, t: ['far', 'own'] if f == 'd.md' else None)
    ka._change_pick.cache_clear()
    assert ka._change_pick(root, 'T')('d.md', 'T1') == ['far', 'own'] and ka._change_pick(root, 'T')(f, 'T1') is None and ka._change_pick(root, 'T')('kitlib/gone.py', 'T1') is None   # who else the change reaches; shared by all; a deleted file
    monkeypatch.setattr(fl, 'pick_areas', lambda *a, **k: 1 / 0)
    ka._change_pick.cache_clear()
    assert ka._change_pick(root, 'T')('d.md', 'T1') is None   # a failed pick: unknown
    ka._change_pick.cache_clear()


def test_lander_red_accepts_a_reusable_area(monkeypatch):
    from bossy.lib import land_train as ka
    monkeypatch.setattr(ka, '_git', lambda *a, root=None: (0, ['x.py']))
    monkeypatch.setattr(ka, '_git1', lambda *a, root=None: 'T')
    monkeypatch.setattr(ka, 'receipt_cover', lambda br, pb: ([], ['a', 'b'], {}, []))
    monkeypatch.setattr(ka, '_red_areas', lambda *a, **k: ['a', 'b'])
    monkeypatch.setattr(ka, 'reusable_areas', lambda root, areas, tree, br: ['a'])   # kit_tests.py's reuse rule keeps `a`
    assert ka.lander_red('w', 'kit/x') == (['b'], [])


@pytest.mark.parametrize('guard', ['', 'pid', 'tests', 'nocap', 'alone'])
def test_land_turn_over_hold_cap_goes_to_line_end(kit_env, monkeypatch, guard):
    """Over kitTests.landHoldMinutes with a waiter: to the line's end; kept: the train (pid), a running kit_tests, cap 0, nobody waiting."""
    from _kit import gate, paths
    from bossy.lib import land_train as ka, util
    old, now, sent = '2026-01-01T00:00:00Z', paths.kit_stamp(), []
    held = {'lock': 'kit-land', 'agent': 'k1', 'holder': 'k1', 'session': 's1', 'at': old, 'seen': now, **({'pid': os.getpid()} if guard == 'pid' else {})}
    waiting = [] if guard == 'alone' else [{'lock': 'kit-land', 'agent': 'k2', 'holder': 'k2', 'session': 's2', 'at': old, 'seen': now}]
    with open(gate.lock_file(), 'w', encoding='utf-8') as fh:
        json.dump({'held': {'kit-land': held}, 'waiting': waiting}, fh)
    monkeypatch.setattr(gate, 'lock_holder_ok', lambda *a, **kw: True, raising=False)
    from bossy.lib import supervise_report
    monkeypatch.setattr(supervise_report, 'send_board_msg', lambda *a: sent.append(a))
    monkeypatch.setattr(ka, 'dir_tests_running', lambda *a, **kw: guard == 'tests')
    if guard == 'nocap':
        fp = util.fparam
        monkeypatch.setattr(util, 'fparam', lambda k, *a, **kw: 0 if k == 'kitTests.landHoldMinutes' else fp(k, *a, **kw))
    line = ka.update_land('sweep', 'k3', 's3')
    if guard:
        assert line[0].get('holder') == 'k1' and not any('LAND REQUEUED' in str(a) for a in sent)
    else:
        assert [x.get('holder') for x in line] == ['k2', 'k1'] and line[1].get('requeued') == 1
        assert any('LAND REQUEUED' in str(a) and 'k1' in a for a in sent) and any('LAND HELD' in str(a) and 'k2' in a for a in sent)


@pytest.mark.parametrize('err,calls,code', [('fatal: Could not resolve host: github.com', 3, 0), ('! [remote rejected] HEAD -> main (pre-receive hook declined)', 1, 1),
                                             ('error: RPC failed; HTTP 403 curl 22 The requested URL returned error: 403', 1, 1)])
def test_train_push_retries_a_network_error_only(kit_env, monkeypatch, err, calls, code):
    from types import SimpleNamespace as NS
    from bossy.lib import land_train as ka
    seen, waits = [], []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **kw: seen.append(a) or (NS(code=0, out='', err='') if len(seen) == 3 else NS(code=1, out='', err=err)))
    monkeypatch.setattr(ka.time, 'sleep', waits.append)
    r = ka.train_push('wt')
    assert len(seen) == calls and r.code == code and waits == list(ka.PUSH_BACKOFF_SEC[:calls - 1])


def test_train_carries_a_boarded_impact_ok(kit_env, monkeypatch):
    """A boarded impactOk rides its own train and reaches the push as KIT_IMPACT_OK."""
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka
    kept = [{'branch': 'kit/a', 'files': ['a.py']}, {'branch': 'kit/b', 'files': ['b.py'], 'impactOk': 'dec-1'}]
    assert ka.train_impact_ok(kept, ['x', 'y'], {'a.py': ['x'], 'b.py': ['y']}) == ('dec-1', ['x'])
    assert ka.train_impact_ok(kept[:1], ['x'], {'a.py': ['x']}) == ('', ['x'])
    assert [e['branch'] for e in ka.next_train(kept)] == ['kit/b']   # an owner skip rides alone
    envs = []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **kw: envs.append(kw.get('env')) or NS(code=0, out='', err=''))
    ka.train_push('wt', 'dec-1')
    assert envs[0]['KIT_IMPACT_OK'] == 'dec-1'


def test_push_gate_areas_bisect_to_the_culprit(kit_env):
    """A refused push names red areas: every branch is a suspect; only the one that turns them red bounces, main red bounces none."""
    from bossy.lib import kit_admin as ka
    txt = 'IMPACT      no green kit-tests run of this tree for area(s) supervise-flags, supervise-owner-of: python -X utf8 kitlib/tests/kit_tests.py'
    gated = ka.gate_areas(txt)
    assert gated == ['supervise-flags', 'supervise-owner-of'] and ka.gate_areas('! [rejected] main (fetch first)') == []
    a, b, c = ({'branch': f'kit/{x}'} for x in 'abc')
    red = lambda es, ar: set(ar) if b in es else set()
    assert ka.train_bisect([a, b, c], gated, lambda e: set(gated), red) is b


@pytest.mark.real
def test_train_build_bounces_a_conflict_and_status(kit_env, monkeypatch, capsys, origin_clone):
    from bossy.lib import kit_admin, land_train as ka
    g = lambda d, *a: git(d, *a).stdout.strip()
    _, w = origin_clone()
    g(w, 'checkout', '-q', '-b', 'main')
    (w / 'f.txt').write_text('base\n')
    g(w, 'add', '.'), g(w, 'commit', '-qm', 'base'), g(w, 'push', '-q', 'origin', 'main')
    heads = {}
    for b, txt in (('kit/a', 'a\n'), ('kit/b', 'b\n'), ('kit/c', None)):
        g(w, 'checkout', '-q', '-b', b, 'origin/main')
        (w / ('f.txt' if txt else 'c.txt')).write_text(txt or 'c\n')
        g(w, 'add', '.'), g(w, 'commit', '-qm', b)
        heads[b] = g(w, 'rev-parse', 'HEAD')
    ents = [{'branch': b, 'head': h} for b, h in heads.items()]
    out = ka.train_build(str(w), ents)
    assert [e['branch'] for e, _ in out] == ['kit/b'] and 'conflict' in out[0][1]   # b conflicts with a: only b bounces
    assert ents[2]['files'] == ['c.txt'] and g(w, 'rev-parse', 'HEAD') == ents[2]['tip'] and g(w, 'show', 'HEAD~1:f.txt') == 'a'
    for b, f, txt, frm in (('kit/p', 'p.txt', 'one\n', 'origin/main'), ('kit/q', 'q.txt', 'q\n', None), ('kit/p', 'p.txt', 'two\n', 'p')):
        g(w, 'checkout', '-q', *(['-B', b, frm] if frm == 'origin/main' else ['-b', b] if not frm else [b]))
        (w / f).write_text(txt)
        g(w, 'add', '.'), g(w, 'commit', '-qm', f'{b} {txt.strip()}')
        heads[b] = g(w, 'rev-parse', 'HEAD')
    st = [{'branch': 'kit/p', 'head': heads['kit/p']}, {'branch': 'kit/q', 'head': heads['kit/q']}]   # q stacked on p's first commit (-After)
    assert ka.train_build(str(w), st) == [] and st[1]['files'] == ['q.txt'] and len(st[1]['commits']) == 1   # p's first commit is not picked again
    ka.train_state(lambda s: s.update(boarded=[dict(ents[0], agent='k', session='s', dir=str(w), at='2026-12-04T10:00:00Z')],
                                      trains=[{'at': '2026-12-04T08:00:00Z', 'minutes': 3, 'branches': [{'branch': 'kit/a', 'result': 'BOUNCED', 'why': 'red'},
                                                                                                      {'branch': 'kit/z', 'result': 'LANDED', 'sha': 'old'}]},
                                              {'at': '2026-12-04T09:00:00Z', 'minutes': 3, 'branches': [{'branch': 'kit/z', 'result': 'BOUNCED', 'why': 'conflict'}]}]))
    lines = ka.train_lines()   # newest line per branch: a boarded branch shows no older result
    assert any(x.startswith('BOARDED #1 k kit/a') for x in lines) and [x.split(' (')[0] for x in lines if not x.startswith('BOARDED')] == ['BOUNCED kit/z conflict'], lines
    dirs, brs = ka.land_busy()
    assert osp.normcase(str(w)) in dirs and {'kit/a', ka.TRAIN_BRANCH} <= brs
    rf = osp.join(ka.main_path('work'), 'impact', 'kit-a.json')
    os.makedirs(osp.dirname(rf), exist_ok=True)
    with open(rf, 'w', encoding='utf-8') as fh:
        json.dump({'receipts': [{'files': {'x.py': 'b1'}, 'fileAreas': {'x.py': ['sessions']}, 'areas': ['sessions']}]}, fh)
    assert ka.receipt_cover('kit/a', {'x.py': 'b1', 'y.py': 'b2'})[1:] == (['sessions'], {'x.py': ['sessions']}, ['y.py'])
    g(w, 'checkout', '-q', '-f', 'kit/c')
    assert ka.lander_red(str(w), 'kit/c') == ([], ['c.txt'])   # no receipt: not ready
    with monkeypatch.context() as mp:   # impact_gate: a file back at its base blob, or added then deleted, has no net diff (impact-diff skips it)
        mp.setattr(kit_admin, '_root', lambda: str(w))
        assert kit_admin.impact_gate('commit', {'f.txt': g(w, 'rev-parse', 'origin/main:f.txt'), 'gone.py': ''}) == []
        assert any(x.startswith('IMPACT') for x in kit_admin.impact_gate('commit', {'f.txt': g(w, 'rev-parse', 'kit/a:f.txt')}))
    g(w, 'checkout', '-q', '-f', 'kit/q')
    assert sorted(ka.lander_red(str(w), 'kit/q', ['kit/p', ''])[1]) == ['p.txt', 'q.txt']   # p not boarded: the full diff
    keep = ka.train_state().get('boarded')
    ka.train_state(lambda s: s.update(boarded=[{'branch': 'kit/p', 'head': heads['kit/p']}]))
    assert ka.lander_red(str(w), 'kit/q', ['kit/p'])[1] == ['q.txt']   # -After a boarded producer: its own files
    ka.train_state(lambda s: s.update(boarded=keep))
    g(w, 'checkout', '-q', '-f', 'kit/c')
    assert ka.land_board('k', 's', str(w), 'kit/c', [], False) == 1 and 'kit/c' not in {e['branch'] for e in ka.train_state()['boarded']}
    monkeypatch.setenv('KIT_ORG_TERMS', 'acme')
    g(w, 'checkout', '-q', '-B', 'kit/o', 'origin/main')
    (w / 'o.txt').write_text('acme\n')
    g(w, 'add', '.'), g(w, 'commit', '-qm', 'o')
    capsys.readouterr()
    assert ka.land_board('k', 's', str(w), 'kit/o', [], False) == 1 and 'org term' in capsys.readouterr().out   # refused before it boards
    assert 'kit/o' not in {e['branch'] for e in ka.train_state()['boarded']}
    with monkeypatch.context() as mp:   # boarded: the wake-up line names the inbox push, never a Monitor
        mp.setenv('KIT_ORG_TERMS', 'zzqq')
        mp.setattr(ka, 'lander_red', lambda *a: ([], [])), mp.setattr(ka, 'ensure_conductor', lambda: '')
        capsys.readouterr()
        assert ka.land_board('k', 's', str(w), 'kit/o', [], False) == 0
        out = capsys.readouterr().out
        ka.train_state(lambda s: [e.update(at='2026-01-01T10:00:00Z', boardedAt='2026-01-01T10:00:00Z') for e in s['boarded'] if e['branch'] == 'kit/o'])
        assert ka.land_board('k', 's', str(w), 'kit/o', [], False) == 0
        e = next(e for e in ka.train_state()['boarded'] if e['branch'] == 'kit/o')
        assert e['at'] == '2026-01-01T10:00:00Z' < e['boardedAt']   # a re-board keeps its place, not its time
        assert 'LAND BOARDED' in out and 'land wait -Branch kit/o -Agent k (0 LANDED,' in out and 'arm a Monitor' not in out
        assert ka.land('wait', branch='o', max_minutes=0) == 4 and 'still boarded' in capsys.readouterr().out   # land wait: the cap
        from _kit import os_
        o, real_wait = next(x for x in ka.train_state()['boarded'] if x['branch'] == 'kit/o'), os_.wait_change
        monkeypatch.setattr(os_, 'wait_change', lambda ready, *a, **k: ka.train_record('t9', ka.util.now(), o, result='LANDED', sha='abc') or ready())
        assert ka.land('wait', branch='o') == 0 and capsys.readouterr().out.strip() == 'LANDED kit/o abc'   # the result written while it waits
        monkeypatch.setattr(os_, 'wait_change', real_wait)
        assert ka.land('wait', branch='kit/o', max_minutes=0) == 3 and 'NOT BOARDED' in capsys.readouterr().out   # not boarded: an older result is not this board's
    spawned = []   # land conduct by hand: the stop clears, the detached conductor starts (never in the caller's shell)
    monkeypatch.delenv(ka.CONDUCTOR_ENV, raising=False)
    monkeypatch.setattr(ka, 'ensure_conductor', lambda: spawned.append(1) or ' (conductor started)')
    ka.train_state(lambda s: s.update(stopped={'why': 'x'}, run={}))
    assert ka.land('conduct') == 0 and spawned and 'stopped' not in ka.train_state()
    g(w, 'push', '-q', 'origin', f"{ents[2]['tip']}:main")   # a and c land as cherry-picks (new shas): their boarded entries are stale
    monkeypatch.setattr(ka, 'main_root', lambda: str(w))
    ka.train_state(lambda s: s.update(boarded=[dict(e, agent=e['branch'][-1]) for e in ents], stopped={'why': 'x'}))
    assert [ka.on_main(e, str(w)) for e in ents] == [True, False, True]
    assert not ka.on_main(dict(ents[0], head='0' * 40), str(w)) and not ka.on_main(dict(ents[0], head=''), str(w))   # unknown head: kept
    assert ka.land_unboard() == 0 and [e['branch'] for e in ka.train_state()['boarded']] == ['kit/b'] and ka.train_state()['stopped']
    told = []
    monkeypatch.setattr(ka, '_notify', lambda e, t, kind='note': told.append((e.get('agent'), t, kind)))
    assert ka.land_unboard('b', 'org term') == 0 and not ka.train_state()['boarded'] and 'stopped' not in ka.train_state()   # empty: the stop goes
    row = ka.train_state()['trains'][-1]['branches'][-1]   # never silent: a BOUNCED line with the why, the owner told
    assert (row['branch'], row['result']) == ('kit/b', 'BOUNCED') and 'org term' in row['why'] and told[0][0] == 'b' and told[0][1].startswith('BOUNCED kit/b') and told[0][2] == 'red'
    g(w, 'checkout', '-q', '-B', 'redo', 'origin/main')
    (w / 'f.txt').write_text('b, redone\n')
    g(w, 'commit', '-qam', 'kit/b'), g(w, 'push', '-q', 'origin', 'redo:main'), g(w, 'fetch', '-q')
    assert ka.on_main(ents[1], str(w))   # re-made on a moved main (other patch): same subject and files
    s0 = '"""m\nSections: L3 one · L5 two"""\n# ---- one: a\nA = 1\n# ---- two: b\nB = 2\n'
    (w / 's.py').write_text(s0, encoding='utf-8'), g(w, 'add', '.'), g(w, 'commit', '-qm', 's'), g(w, 'push', '-q', 'origin', 'redo:main')
    for b, steps in (('kit/m1', [('f.txt', 'm\n'), ('s.py', s0.replace('L5 two', 'L6 two').replace('A = 1\n', 'A = 1\nA2 = 1\n'))]),   # each moves a map line
                     ('kit/m2', [('s.py', s0.replace('L5 two', 'L5-6 two') + 'B2 = 2\n')]),
                     ('kit/n', [('f.txt', 'n\n'), ('f.txt', 'b, redone\n'), ('n.txt', 'n\n')]),   # an edit undone later: its net diff is n.txt
                     ('kit/m3', [('s.py', None)])):   # deletes what m1 and m2 modify: bounced, no stage files left
        g(w, 'checkout', '-q', '-B', b, 'origin/main')
        for f, txt in steps:
            (w / f).write_text(txt, encoding='utf-8') if txt else (w / f).unlink()
            g(w, 'add', '-A'), g(w, 'commit', '-qm', f'{b} {f}')
        heads[b] = g(w, 'rev-parse', 'HEAD')
    net = [{'branch': b, 'head': heads[b]} for b in ('kit/m1', 'kit/m2', 'kit/n', 'kit/m3')]
    assert [e['branch'] for e, _ in ka.train_build(str(w), net)] == ['kit/m3'] and net[2]['files'] == ['n.txt'] and len(net[2]['commits']) == 1
    assert g(w, 'status', '--porcelain') == ''
    s1 = g(w, 'show', 'HEAD~1:s.py')   # train_squash, _merge_maps / _map_blind: a map-only conflict merges (_fix_maps regenerates the numbers)
    assert 'A2 = 1' in s1 and 'B2 = 2' in s1 and 'L0 two' in s1 and g(w, 'log', '-1', '--format=%s', 'HEAD~1') == 'kit/m2 s.py'


def test_train_test_runs_kitlib_runner_and_stops_with_stderr(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import land_train as ka
    seen = []
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args, **k: seen.append(args[2]) or NS(code=2, out='', err="python: can't open file 'x'", timed_out=False))
    with pytest.raises(ka.TrainStop, match="can't open file"):
        ka.train_test(str(tmp_path), ['a'])
    assert seen == [osp.join(str(tmp_path), 'kitlib', 'tests', 'kit_tests.py')]
    lf = osp.join(ka.main_path('logs'), 'kit-tests-areas.jsonl')   # a torn row (a writer cut mid-line) keeps the train
    os.makedirs(osp.dirname(lf), exist_ok=True)
    with open(lf, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'branch': ka.TRAIN_BRANCH, 'areas': {'a': 'pass', 'b': 'fail'}}) + '\n{"branch": "kit/x", "are\n')
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args, **k: NS(code=1, out='', err='', timed_out=False))
    assert ka.train_test(str(tmp_path), ['a', 'b']) == {'b'}
    caps, told = [], []   # a hung chunk: tree killed past kitTests.trainChunkMinutes + the queue wait, run once more, then a stop; the coordinator told
    monkeypatch.setattr(ka, '_notify', lambda e, t, kind='note': told.append((e.get('agent'), t)))
    codes = iter([3, 3, -1, -1])   # queued twice, then two hangs: the queue tries never use up the hang rerun
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args, **k: caps.append(k['timeout']) or (lambda c: NS(code=c, out='', err='', timed_out=c == -1))(next(codes)))
    with pytest.raises(ka.TrainStop, match='hung past kitTests.trainChunkMinutes') as x:
        ka.train_test(str(tmp_path), ['a'])
    assert x.value.transient and caps == [(ka.util.fparam('kitTests.trainChunkMinutes') + 60) * 60] * 4 and [t for _, t in told if 'once more' in t] and told[0][0] == 'coordinator'
    codes = iter([-1, -1])   # the next hang stop in a row needs a person
    with pytest.raises(ka.TrainStop) as x:
        ka.train_test(str(tmp_path), ['a'])
    assert not x.value.transient
    ka.train_state(lambda s: s.update(run={'pid': os.getpid(), 'start': ka.proc.pid_start(os.getpid()), 'at': '2026-12-04T10:00:00Z', 'branches': ['kit/a', 'kit/b']}))
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:00:00Z')
    ka._phase('test a')
    monkeypatch.setenv('KIT_NOW', '2026-12-04T10:10:00Z')
    ka._phase('test a')   # the same phase again (the kit-land poll) keeps its age
    ka.train_record('t1', ka.util.now(), {'branch': 'kit/b', 'head': 'h'}, result='BOUNCED', why='conflict')   # a bounced branch leaves the running list
    assert any(ln.startswith('TRAIN running since') and ': test a (10 min): kit/a' in ln for ln in ka.train_lines()), ka.train_lines()


def test_train_and_reuse_count_an_area_as_the_push_gate_does(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin as ka, land_train as lt
    both = lambda name, fn: [monkeypatch.setattr(m, name, fn) for m in (ka, lt)]   # the gate's code reads kit_admin, the train's land_train
    real_run = ka.proc.run_exe
    lf = osp.join(ka.main_path('logs'), 'kit-tests-areas.jsonl')
    os.makedirs(osp.dirname(lf), exist_ok=True)
    with open(lf, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'tree': 'T1', 'branch': 'kit/a', 'areas': {'a': 'pass'}}) + '\n')   # a ran green on branch a alone
    rc = {'files': {'d.md': 'b1', 'x.py': 'b2'}, 'fileAreas': {'d.md': [], 'x.py': ['a']}, 'areas': ['a']}   # branch b brought d.md
    both('branch_receipts', lambda br: [rc])
    both('_git', lambda *a, **k: (0, ['d.md']))   # T1 vs the train tree T2
    both('_git1', lambda *a, **k: 'T2')
    both('push_blobs', lambda base, head, root=None: dict(rc['files']))
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=0, out='{"areas": ["a"]}', err=''))
    wt = str(tmp_path)
    assert ka._red_areas(wt, ['a'], rc['fileAreas'], 'T2') == []   # the bare pick reused a ...
    assert ka._red_areas(wt, *ka.receipt_cover(ka.TRAIN_BRANCH, rc['files'])[1:3], 'T2') == ['a']   # ... the gate does not
    assert ka.train_areas(wt, local=True) == (['a'], rc['fileAreas'])   # the train runs it on the merged tree
    assert ka.reusable_areas(wt, ['a'], 'T2', ka.TRAIN_BRANCH) == []   # and kit_tests --area runs it, never copies the pass
    rs = [{'files': {'skills/x/SKILL.md': 's1', 'kitlib/y.py': 'y1'}, 'fileAreas': {'skills/x/SKILL.md': [], 'kitlib/y.py': ['a']}, 'areas': ['a', 'b']},
          {'files': {'kitlib/y.py': 'y1'}, 'fileAreas': {'kitlib/y.py': ['a']}, 'areas': ['a']}]   # a newer one-file receipt drops SKILL.md
    with open(lf, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'tree': 'T1', 'branch': 'kit/b', 'areas': {'b': 'pass'}}) + '\n')
    both('branch_receipts', lambda br: rs)
    both('_git', lambda *a, **k: (0, ['skills/x/SKILL.md']))
    both('push_blobs', lambda base, head, root=None: dict(rs[0]['files']))
    assert ka.reusable_areas(wt, ['b'], 'T2', 'kit/b') == []   # the gate's per-blob map (the older receipt) still counts
    seen = []   # newest matching run decides, older trees never diffed (500 records x every diff file hung land board and the push)
    recs = [{'tree': 'T0', 'areas': {'a': 'fail'}}, {'tree': 'T1', 'areas': {'a': 'fail'}}, {'tree': 'T2', 'areas': {'a': 'pass'}}]
    assert ka._red_areas(wt, ['a'], {}, 'T9', recs=recs, diff=lambda t1, t2: seen.append(t1) or (0, [])) == [] and seen == ['T2']
    two = [{'tree': 'T0', 'areas': {'a': 'pass'}}, {'tree': 'T1', 'areas': {'a': 'fail'}}]
    assert ka._red_areas(wt, ['a'], {}, 'T9', recs=two, diff=lambda t1, t2: (0, [])) == ['a']   # the newest matching run fails: red
    assert ka._red_areas(wt, ['a'], {'x.py': ['a']}, 'T9', recs=two, diff=lambda t1, t2: (0, ['x.py'] if t1 == 'T1' else [])) == []   # T1 touches a: T0's pass
    own = [{'sha': 'h1', 'clean': True, 'branch': 'kit/a', 'areas': {'a': 'pass', 'b': 'pass', 'c': 'pass'}, 'at': 't1'},
           {'sha': 'h1', 'clean': True, 'branch': 'kit/a', 'areas': {'b': 'fail'}}, {'sha': 'h1', 'clean': False, 'branch': 'kit/a', 'areas': {'d': 'pass'}}]
    assert ka.head_passes('h1', 'kit/a', own) == {'a': 't1', 'c': 't1'} and ka.head_passes('h2', 'kit/a', own) == {}   # newest clean run; a new sha: none
    kept = [{'branch': 'kit/a', 'head': 'h1', 'files': ['x.py']}, {'branch': 'kit/b', 'head': 'h9', 'files': ['y.py']}]
    both('_git1', lambda *a, **k: 'M0' if a[-1] == 'origin/main' else 'T5')
    both('_change_pick', lambda root, tree: lambda f, t: None if f == 'kitlib/_kit/proc.py' else [])
    assert ka.train_reuse(wt, kept, ['a', 'c', 'e'], {'x.py': ['a', 'c', 'e'], 'y.py': ['c']}, own) == (['c', 'e'], {'kit/a': ['a']})   # c: two branches, e: never run
    row = ka.area_recs()[-1]
    assert row['tree'] == 'T5' and row['from'] == {'kit/a': 'h1'} and row['fromAreas'] == {'a': 'pass'} and row['areas'] == {}   # old readers see no run
    assert ka._red_areas(wt, ['a'], {}, 'T5', recs=[row]) == [] and ka._red_areas(wt, ['a'], {}, 'T6', recs=[row], diff=lambda t1, t2: (0, [])) == ['a']   # exact tree only
    assert ka._red_areas(wt, ['a'], {}, 'T5', recs=[row], strict=True) == ['a']   # kit_tests reuse never copies it
    with monkeypatch.context() as mp:   # the row not written in time: nothing reused, the train goes on
        mp.setattr(lt.locks, 'locked', lambda *a, **k: (_ for _ in ()).throw(TimeoutError('busy')))
        assert ka.train_reuse(wt, kept, ['a', 'c'], {'x.py': ['a', 'c'], 'y.py': ['c']}, own) == (['a', 'c'], {})
    kept[1]['files'] = ['kitlib/_kit/proc.py']   # shared code no receipt maps to a: the other branch reaches every area
    assert ka.train_reuse(wt, kept, ['a'], {'x.py': ['a']}, own) == (['a'], {})
    kept[1]['files'] = ['kitlib/tests/conftest.py']   # shared test code touches every area: two branches, it runs
    assert ka.train_reuse(wt, kept, ['a'], {'x.py': ['a']}, own) == (['a'], {})
    monkeypatch.setattr(ka.proc, 'run_exe', real_run)   # the train tree's own gate code decides (a real child), not the live clone's
    lib = tmp_path / 'kitlib' / 'bossy' / 'lib'
    lib.mkdir(parents=True)
    (lib / 'kit_admin.py').write_text('def train_areas(wt, local=False):\n    return (["from-train", wt, local], {"x.py": ["b"]})\n', encoding='utf-8')
    assert ka.train_areas(wt) == (['from-train', wt, True], {'x.py': ['b']})
    (lib / 'kit_admin.py').write_text('raise SystemExit(3)\n', encoding='utf-8')
    assert ka.train_areas(wt) == (None, {})   # no result: the train stops


@pytest.mark.real
def test_area_main_changed_under_the_branch_is_not_yet_run(kit_env, git_kit):
    """Green alone on each side, red together: main's file reaches the area by a call only the graph sees (named_in misses it), and the branch's map never held it."""
    from bossy.lib import kit_admin as ka, land_train as lt
    kc, lib = git_kit(), 'kitlib/bossy/lib/'
    g = lambda *a: git(kc, *a).stdout.strip()
    fn = lambda n, v: f'"""{n}."""\n\n\ndef zz_{n}():\n    return {v}\n'

    def commit(files):
        for f, txt in files.items():
            if txt is None:
                os.remove(osp.join(kc, f))
                continue
            with open(osp.join(kc, f), 'w', encoding='utf-8') as fh:
                fh.write(txt)
        g('add', '-A'), g('commit', '-qm', 'x', '--no-verify')
        return g('rev-parse', 'HEAD')
    base = commit({lib + 'zz_rate.py': fn('rate', 2), lib + 'zz_count.py': fn('count', 3), lib + 'zz_other.py': fn('other', 1), 'kitlib/tests/zz_shared.py': 'A = 1\n',
                   'kitlib/tests/bossy_tests/test_zz_sum.py': 'def test_total():\n    from bossy.lib import (zz_rate,\n                           zz_count)\n    assert zz_count.zz_count() + zz_rate.zz_rate() <= 6\n',
                   'kitlib/tests/bossy_tests/test_zz_other.py': 'def test_other():\n    # zz_shared.py\n    from bossy.lib import zz_other\n    assert zz_other.zz_other()\n'})
    head = commit({lib + 'zz_rate.py': fn('rate', 3)})
    row = {'tree': g('rev-parse', 'HEAD^{tree}'), 'sha': head, 'clean': True, 'branch': 'kit/b', 'areas': {'zz-sum': 'pass'}, 'at': 't'}
    fa, kept = {lib + 'zz_rate.py': ['zz-sum']}, [{'branch': 'kit/b', 'head': head, 'files': [lib + 'zz_rate.py']}]
    for f, txt, red in ((lib + 'zz_other.py', fn('other', 4), []), (lib + 'zz_count.py', fn('count', 4), ['zz-sum']),   # main's change elsewhere keeps the pass; one that reaches the area does not
                        (lib + 'zz_count.py', None, ['zz-sum']), ('kitlib/tests/zz_shared.py', 'A = 2\n', ['zz-sum'])):   # nor a deleted file or shared test setup
        g('checkout', '-q', '-B', 'm', base)
        g('update-ref', 'refs/remotes/origin/main', commit({f: txt}))
        g('checkout', '-q', '-B', 'b', head), g('rebase', '-q', 'origin/main')
        tree = g('rev-parse', 'HEAD^{tree}')
        assert ka._red_areas(kc, ['zz-sum'], fa, tree, recs=[row]) == red, f
        assert ka._red_areas(kc, ['zz-sum'], {**fa, f: []}, tree, recs=[row]) == red, f   # both sides changed the file: the branch's map is not all of it
        assert lt.train_reuse(kc, kept, ['zz-sum'], fa, [row]) == (red, {} if red else {'kit/b': ['zz-sum']}), f   # the author's run of a head on an older main
    assert ka.main_touched(kc, '0' * 40, ['a']) == {'a'} and ka.main_touched(kc, g('rev-parse', 'HEAD'), ['a']) == set()   # unknown head: all; on the newest main: none


def test_run_train_retries_bisects_bounces_then_pushes(kit_env, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from bossy.lib import kit_admin, land_train as ka
    cur, sent, push = [], [], {'code': 0}
    ents = [{'branch': 'kit/a', 'head': 'ha', 'f': ['x.py'], 'agent': 'ka', 'dir': str(tmp_path / 'none')},
            {'branch': 'kit/b', 'head': 'hb', 'f': ['y.py'], 'agent': 'kb', 'dir': str(tmp_path / 'none')}]

    def build(wt, es):
        cur[:] = [e['branch'] for e in es]
        for e in es:
            e.update(tip=e['head'] * 6, files=e['f'])
        return []
    monkeypatch.setattr(ka, '_train_wt', lambda: str(tmp_path))
    monkeypatch.setattr(ka, '_git', lambda *a, **k: (0, []))
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'same')
    monkeypatch.setattr(ka, 'train_build', build), monkeypatch.setattr(ka, 'main_touched', lambda *a: set())
    monkeypatch.setattr(ka, 'train_areas', lambda wt: (['X', 'Y'], {'x.py': ['X'], 'y.py': ['Y']}))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas, smoke=(): {'X'} & set(areas) if 'kit/a' in cur else set())
    kinds = {}   # what rings the coordinator
    monkeypatch.setattr(ka, '_notify', lambda e, t, kind='note': (sent.append(t.split(':')[0]), kinds.update({t.split()[0]: kind})))
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=push['code'], out='', err='rejected'))
    synced = []
    monkeypatch.setattr(ka, 'sync_mirrors', lambda kit=None: synced.append(kit) or [])
    ka.train_state(lambda s: s.update(boarded=[dict(e) for e in ents]))
    assert ka.run_train([dict(e) for e in ents]) is True and synced   # every kit remote follows the landed main at once
    with monkeypatch.context() as mp:   # kitMirrors unset: every remote but origin
        mp.setattr(kit_admin, '_git', lambda *a, **k: (0, ['origin', 'gitlab'] if a[0] == 'remote' else []))
        mp.setattr(kit_admin, '_git1', lambda *a, **k: 'same')
        assert [m['remote'] for m in kit_admin.mirror_state('k')] == ['gitlab']
    assert sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb'] and not ka.train_state()['boarded']   # a retried once, then blamed alone
    assert [x['result'] for x in ka.train_state()['trains'][-1]['branches']] == ['BOUNCED', 'LANDED']
    push['code'], sent[:] = 1, []
    ka.train_state(lambda s: s.update(boarded=[dict(ents[1])]))
    assert ka.run_train([dict(ents[1])]) is False and 'push refused' in ka.train_state()['stopped']['why'] and ka.train_state()['boarded']   # a gate refusal: stop, keep boarded
    assert kinds == {'BOUNCED': 'red', 'LANDED': 'landed', 'TRAIN': 'blocked'}
    org = 'pre-push: BLOCKED - 3 problem(s):\n  ORG TERM    x.py: contains org term "acme"\n  ORG TERM    commit abcdef12 adds "acme": +x\n  LOCAL FILE  x.py is git-ignored'
    ln = [x.strip() for x in org.splitlines()]
    assert ka.gate_culprits(org, [dict(ents[0], files=['x.py']), dict(ents[1], files=['y.py'], commits=['abcdef12ff'])]) == \
        {'kit/b': [ln[2]], 'kit/a': [ln[3]]}   # the tree-wide ORG TERM <path> line blames nobody
    calls = iter([1, 0])   # a's local file refuses the push: a bounces with the gate line, b lands on the rebuilt train
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=next(calls), out=org, err=''))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas, smoke=(): set())
    sent[:] = []
    ka.train_state(lambda s: s.update(boarded=[dict(e) for e in ents], stopped=None))
    assert ka.run_train([dict(e) for e in ents]) is True and sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb']
    assert 'LOCAL FILE  x.py' in ka.train_state()['trains'][-1]['branches'][0]['why']
    ran = []   # the author's green run of the boarded head: its area is not run again, the LANDED line says so
    monkeypatch.setattr(ka, 'train_reuse', lambda wt, kept, red, f_area: ([a for a in red if a != 'Y'], {'kit/b': ['Y']}))
    monkeypatch.setattr(ka, 'train_test', lambda wt, areas, smoke=(): ran.extend(areas) or set())
    monkeypatch.setattr(ka.proc, 'run_exe', lambda *a, **k: NS(code=0, out='', err=''))
    ka.train_state(lambda s: s.update(boarded=[dict(ents[1])], stopped=None))
    assert ka.run_train([dict(ents[1])]) is True and ran == ['X'] and any('LANDED kit/b hbhbhbhbhbhb (author run reused: Y)' in x for x in ka.train_lines())
    ka.train_state(lambda s: s['trains'][-1]['branches'][0].update(reused=[f'a{i}' for i in range(31)]))
    assert any('(author run reused: 31 area(s))' in x for x in ka.train_lines())
    from _kit import stops
    pushed = []   # the owner stopped a's run: nothing goes out with it, the train is built again without it
    monkeypatch.setattr(ka.proc, 'run_exe', lambda exe, args=(), **k: ('push' in args and pushed.append(list(cur))) or NS(code=0, out='', err=''))
    stops.add_stop('run', 'a')
    sent[:] = []
    ka.train_state(lambda s: s.update(boarded=[dict(e) for e in ents], stopped=None))
    assert ka.run_train([dict(e) for e in ents]) is True and sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb'] and pushed == [['kit/b']]


@pytest.fixture
def train_desk(kit_env, monkeypatch, origin_clone):
    """Four boarded kit branches in a real clone: a; b built on a; c; d, whose -After names a. No area is red; sent = the messages."""
    from types import SimpleNamespace as NS
    from bossy.lib import land_train as lt, outcomes
    g = lambda *a: git(w, *a).stdout.strip()
    _, w = origin_clone()
    g('checkout', '-q', '-b', 'main')
    (w / 'f.txt').write_text('base\n')
    g('add', '.'), g('commit', '-qm', 'base'), g('push', '-q', 'origin', 'main')
    ents = []
    for b, frm in (('kit/a', 'origin/main'), ('kit/b', 'kit/a'), ('kit/c', 'origin/main'), ('kit/d', 'origin/main')):
        g('checkout', '-q', '-b', b, frm)
        (w / f'{b[-1]}.txt').write_text(b)
        g('add', '.'), g('commit', '-qm', b)
        ents.append({'branch': b, 'head': g('rev-parse', 'HEAD'), 'agent': b[-1], 'dir': str(w / 'none'), 'after': ['kit/a'] if b == 'kit/d' else []})
    g('checkout', '-q', '--detach', 'origin/main')
    sent = []
    for name, fake in (('_train_wt', lambda: str(w)), ('main_root', lambda: str(w)), ('train_areas', lambda wt: ([], {})), ('train_test', lambda *a, **k: set()), ('sync_mirrors', lambda kit=None: []),
                       ('_notify', lambda e, t, kind='note': sent.append(' '.join(t.split(':')[0].split()[:2])))):
        monkeypatch.setattr(lt, name, fake)
    monkeypatch.setattr(outcomes, 'upkeep', lambda **k: None)
    lt.train_state(lambda s: s.update(boarded=[dict(e) for e in ents]))
    return NS(lt=lt, ents=ents, w=w, g=g, sent=sent, run=lambda *n: lt.run_train([dict(ents[i]) for i in n]), files=lambda: g('ls-tree', '--name-only', 'origin/main').split())


def test_a_stopped_branch_does_not_land_inside_the_one_built_on_it(train_desk, monkeypatch):
    """N38: the train took the stopped branch out, and its commits came back in the branch stacked on it."""
    from _kit import stops
    from bossy.lib import land_jobs
    d, lt, root = train_desk, train_desk.lt, str(train_desk.w)
    assert lt.carried(d.ents[1]['head'], (), root) == {'kit/a', 'kit/b'} and lt.carried(d.ents[2]['head'], (), root) == {'kit/c'}
    job = lambda e: dict(run='r', agent=e['agent'], tasks=[], branch=e['branch'], sha=e['head'], after=e['after'], dir=root, at='2026-01-01T00:00:00Z')
    monkeypatch.setattr(land_jobs, 'crash_hold', lambda j, once=None: '')
    stops.add_stop('run', 'a', branches=['kit/a'])
    assert [bool(land_jobs._held(job(e))) for e in d.ents] == [True, True, False, True]   # nor does its job board it again
    assert d.run(0, 1, 2, 3) is True
    assert sorted(d.sent) == ['BOUNCED kit/a', 'BOUNCED kit/b', 'BOUNCED kit/d', 'LANDED kit/c'] and d.files() == ['c.txt', 'f.txt']
    real = lt._git
    monkeypatch.setattr(lt, '_git', lambda *a, **k: (-1, []) if a[0] == 'for-each-ref' else real(*a, **k))
    assert land_jobs._held(job(d.ents[1]))   # not known what it brings: it waits, never "no stop"


@pytest.mark.parametrize('how', ['rebased', 'moved on', 'amended', 'only pushed', 'from origin', 'reset', 'taken over', 'odd subject', 'fresh', 'picked'])
def test_stopped_work_is_known_by_its_commits_not_by_a_tip(train_desk, monkeypatch, how):
    """N38: b rebased as every bounce asks, or a one commit further: a's work never lands, by the train or by hand;
    one with no commit of its own, or a picked copy, holds nobody."""
    import io
    from _kit import stops
    from bossy.lib import kit_admin
    d, g, lt, root, stopped = train_desk, train_desk.g, train_desk.lt, str(train_desk.w), 'kit/a'

    def commit(name, *a):
        (d.w / name).write_text(name)
        g('add', '.'), g('commit', '-qm', name, *a)
    if how == 'rebased':
        commit('m.txt'), g('push', '-q', 'origin', 'HEAD:main'), g('fetch', '-q')
        g('checkout', '-q', 'kit/b'), g('rebase', '-q', 'origin/main')
        d.ents[1]['head'] = g('rev-parse', 'HEAD')
    elif how in ('moved on', 'amended'):
        g('checkout', '-q', 'kit/a')
        commit('a2.txt', *(['--amend'] if how == 'amended' else []))
    elif how in ('only pushed', 'from origin', 'reset', 'taken over'):   # its local branch is gone
        a = g('rev-parse', 'kit/a')
        g('push', '-q', 'origin', 'kit/a'), g('branch', '-D', 'kit/a')
        if how != 'only pushed':
            g('checkout', '-q', '-b', 'kit/a', 'origin/main' if how == 'reset' else 'origin/kit/a'), g('reset', '-q', '--hard', a)
        if how == 'taken over':
            g('checkout', '-q', 'kit/b'), g('reset', '-q', '--hard', a), (d.w / 'b2.txt').write_text('b'), g('add', '.'), g('commit', '-q', '--amend', '--no-edit')
            d.ents[1]['head'] = g('rev-parse', 'HEAD')
    elif how == 'odd subject':
        g('checkout', '-q', 'kit/a'), g('commit', '-q', '--amend', '-m', 'a\tb\u2028c')
        g('checkout', '-q', 'kit/b'), g('rebase', '-q', '--onto', 'kit/a', 'HEAD~')
        d.ents[1]['head'] = g('rev-parse', 'HEAD')
    else:
        stopped = 'kit/fresh'
        g('checkout', '-q', '-b', stopped, 'kit/c' if how == 'fresh' else 'kit/d')
        if how == 'picked':
            g('cherry-pick', 'kit/c')
    g('checkout', '-q', '--detach', 'origin/main')
    stops.add_stop('run', 'x', branches=[stopped])
    monkeypatch.setattr(kit_admin, '_root', lambda: root)
    monkeypatch.setattr(kit_admin, 'impact_gate', lambda *a: [])
    monkeypatch.setattr(kit_admin.notes, 'push_terms', lambda: [])
    monkeypatch.chdir(root)
    by_hand, free = [], how in ('fresh', 'picked')
    for i in (1, 2):   # `land take`, then git push origin HEAD:main
        monkeypatch.setattr('sys.stdin', io.StringIO(f"HEAD {d.ents[i]['head']} refs/heads/main {g('rev-parse', 'origin/main')}\n"))
        by_hand.append(kit_admin.prepush('origin'))
    assert by_hand == ([0, 0] if free else [1, 0])
    if free:   # itself, never
        g('checkout', '-q', stopped)
        monkeypatch.setattr('sys.stdin', io.StringIO(f"HEAD {g('rev-parse', 'HEAD')} refs/heads/main {g('rev-parse', 'origin/main')}\n"))
        assert kit_admin.prepush('origin') == 1
        g('checkout', '-q', '--detach', 'origin/main')
    assert d.run(1, 2) is True
    assert sorted(d.sent) == (['LANDED kit/b', 'LANDED kit/c'] if free else ['BOUNCED kit/b', 'LANDED kit/c'])
    assert ('a.txt' in d.files()) == free


def test_a_git_write_that_is_cut_never_reads_as_a_conflict(train_desk, monkeypatch):
    """N203: a cherry-pick and a merge cut at their time limit bounced every branch as "conflict"; a failed reset left a bounced branch's commits in the train.
    The third stop of git in a row needs a person, a plain conflict still bounces."""
    d, lt, real, g = train_desk, train_desk.lt, train_desk.lt._git, train_desk.g
    for i, cut in enumerate((('cherry-pick',), ('merge',), ('reset',), ('commit',))):
        monkeypatch.setattr(lt, '_git', lambda *a, **k: (-1, []) if a[0] in cut else (1, []) if a[0] == 'cherry-pick' and '--abort' not in a else real(*a, **k))
        assert d.run(0, 2) is False and d.sent == ['TRAIN STOPPED'] * (i + 1) and len(lt.train_state()['boarded']) == 4, cut
        assert '(kit/' in lt.train_state()['stopped']['why'], cut   # whose
        assert bool(lt.train_state()['stopped'].get('transient')) == (i < 2), cut
    g('checkout', '-q', '-f', '-B', 'kit/c', 'origin/main')
    for name, text in (('c.txt', 'c'), ('f.txt', 'mine\n')):
        (d.w / name).write_text(text)
        g('add', '.'), g('commit', '-qm', name)
    head = g('rev-parse', 'HEAD')
    g('checkout', '-q', '--detach', 'origin/main')
    (d.w / 'a.txt').write_text('left by a killed run')
    (d.w / 'f.txt').write_text('theirs\n')
    g('commit', '-qm', 'm', 'f.txt'), g('push', '-q', 'origin', 'HEAD:main'), g('fetch', '-q')
    d.ents[2]['head'] = head
    monkeypatch.setattr(lt, '_git', lambda *a, **k: (-1, []) if a[:2] == ('cherry-pick', '--abort') else real(*a, **k))
    assert d.run(2, 0) is True and sorted(d.sent[4:]) == ['BOUNCED kit/c', 'LANDED kit/a'] and 'c.txt' not in d.files()
    assert not lt.train_state().get('gitStops')
    monkeypatch.setattr(lt, '_fix_maps', lambda wt, pre: g('rm', '-q', 'd.txt'))   # it takes back all of d
    before = g('rev-parse', 'origin/main')
    assert lt.train_build(str(d.w), [e := dict(d.ents[3])]) == [] and e['commits'] == [] and g('rev-parse', 'HEAD') == before


@pytest.mark.parametrize('call', ['checkout', 'merge-base', 'rev-list --merges', 'rev-list --reverse', 'rev-list own', 'rev-parse', 'diff', 'for-each-ref'])
def test_a_git_read_that_fails_never_reads_as_landed(train_desk, monkeypatch, call):
    """N183: a listing cut at its time limit gave no commits: nothing was picked, the branch was told LANDED and its worktree reset to the train."""
    d, lt, real, n = train_desk, train_desk.lt, train_desk.lt._git, []

    def late(*a, **k):
        if ' '.join(a).startswith(call) or call == 'rev-list own' and a[0] == 'rev-list' and '..' in a[1] or call == 'diff' and '--no-renames' in a:
            n.append(a)
            return -1, []
        return real(*a, **k)
    monkeypatch.setattr(lt, '_git', late)
    assert d.run(2) is False and n and d.sent == ['TRAIN STOPPED']
    s = lt.train_state()
    assert s['stopped']['transient'] and len(s['boarded']) == 4 and not s.get('trains') and d.files() == ['f.txt']
    monkeypatch.setattr(lt, '_git', real)
    assert d.run(2) is True and d.sent[1:] == ['LANDED kit/c'] and d.files() == ['c.txt', 'f.txt']
    monkeypatch.setattr(lt, '_git', lambda *a, **k: (1, []) if a[0] == 'merge-base' and a[1] == d.ents[0]['head'] else real(*a, **k))   # no history shared with main: only it leaves
    assert d.run(0, 3) is True and sorted(d.sent[2:]) == ['BOUNCED kit/a', 'LANDED kit/d']


def test_a_lock_of_a_killed_git_bounces_nobody(train_desk, monkeypatch):
    """N203: one left index.lock made every branch bounce as "conflict", until a person deleted the file."""
    from types import SimpleNamespace as NS
    import psutil
    from _kit import wip
    d = train_desk
    lock = d.w / '.git' / 'index.lock'
    lock.write_text('')   # young: its git may still run
    assert d.run(0, 2) is False and d.sent == ['TRAIN STOPPED'] and len(d.lt.train_state()['boarded']) == 4 and lock.exists()
    os.utime(lock, (1, 1))

    def row(name, *cmd, cwd='D:/other'):
        def where():
            if isinstance(cwd, Exception):
                raise cwd
            return str(cwd)
        return NS(info={'name': name, 'cmdline': list(cmd)}, cwd=where)
    runs = []
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs: runs)
    for live in (row('git.exe', 'git', '-C', str(d.w).upper(), 'commit'), row('git.exe', 'git', 'commit', '-a', cwd=d.w), row('git.exe', 'git', 'add', '.', cwd=d.w / 'sub'),
                 row('git.exe', 'git', 'gc', cwd=psutil.AccessDenied(1))):
        runs[:] = [live]
        assert not wip.unlock(str(lock.parent), str(d.w)) and lock.exists()   # old, but a git of this folder runs, or one nobody can ask
    runs[:] = [row('git.exe', 'git', '-C', 'D:/other', 'fetch'), row('git.exe', 'git', 'gc', cwd=psutil.NoSuchProcess(1)), row('git.exe', 'git', 'gc', cwd=str(d.w) + '2'), row('python.exe', 'python', str(d.w))]
    assert d.run(0, 2) is True and d.sent[1:] == ['LANDED kit/a', 'LANDED kit/c'] and not lock.exists()


def test_train_runs_the_smokes_of_its_changed_areas(kit_env, tmp_path, monkeypatch):
    """Area sa is green by a run without its folder's red smoke: the train runs the smokes of all changed areas once, beside the areas still
    to run or alone; a red one bounces the branch that changed sa, the other lands."""
    from types import SimpleNamespace as NS
    from bossy.lib import land_train as lt
    areas_file, runs, sent, cur = osp.join(lt.main_path('logs'), 'kit-tests-areas.jsonl'), [], [], []
    os.makedirs(osp.dirname(areas_file), exist_ok=True)
    ents = [{'branch': 'kit/a', 'head': 'ha', 'f': ['sa.py'], 'dir': str(tmp_path / 'none')}, {'branch': 'kit/b', 'head': 'hb', 'f': ['sb.py'], 'dir': str(tmp_path / 'none')}]

    def build(wt, es):
        cur[:] = [e['branch'] for e in es]
        for e in es:
            e.update(tip=e['head'] * 6, files=e['f'])
        return []

    def exe(_exe, args, **k):   # kit_tests.py: the smoke is red while kit/a is in the train
        if not str(args[2]).endswith('kit_tests.py'):
            return NS(code=0, out='', err='')
        opt = dict(zip(args[3::2], args[4::2]))
        named, smoke = (list(filter(None, opt.get(x, '').split(','))) for x in ('--area', '--smoke'))
        runs.append((list(cur), named, smoke, opt.get('--smoke-red', ''), opt.get('--smoke-own')))
        red = 'kit/a' in cur and 'sa' in smoke
        with open(areas_file, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({'branch': lt.TRAIN_BRANCH, 'areas': {**dict.fromkeys(named, 'pass'), **({'sa': 'fail'} if red else {})}}) + '\n')
        return NS(code=int(red), out='', err='', timed_out=False)
    for name, fake in (('_train_wt', lambda: str(tmp_path)), ('_git', lambda *a, **k: (0, [])), ('_git1', lambda *a, **k: ' '.join(cur)), ('train_build', build),
                       ('train_areas', lambda wt: (['sa', 'sb'], {'sa.py': ['sa'], 'sb.py': ['sb']})), ('sync_mirrors', lambda kit=None: []), ('_notify', lambda e, t, kind='note': sent.append(t.split(':')[0]))):
        monkeypatch.setattr(lt, name, fake)
    monkeypatch.setattr(lt.proc, 'run_exe', exe)
    for left in (['sb'], []):   # sb still to run; every area reused
        monkeypatch.setattr(lt, 'train_reuse', lambda wt, kept, red, f_area, left=left: ([a for a in red if a in left], {}))
        runs.clear(), sent.clear()
        lt.train_state(lambda s: s.update(boarded=[dict(e) for e in ents], stopped=None))
        assert lt.run_train([dict(e) for e in ents]) is True and sent == ['BOUNCED kit/a', 'LANDED kit/b hbhbhbhbhbhb'], (left, sent, runs)
        assert runs[0] == (['kit/a', 'kit/b'], left, ['sa', 'sb'], '', ','.join(left)) and runs[-1] == (['kit/b'], left, ['sa', 'sb'], '', ','.join(left)), runs   # own: only what runs as an area
    cur[:] = ['kit/a']
    monkeypatch.setenv('KIT_PARAM_KITTESTS_MAXAREAS', '1')
    runs.clear()
    assert lt.train_test(str(tmp_path), ['x', 'y'], ['sa', 'x', 'y']) == {'sa'}   # once per train; the later chunks keep its red
    assert [r[1:] for r in runs] == [(['x'], ['sa', 'x', 'y'], '', 'x,y'), (['y'], [], 'sa', None)]
    monkeypatch.setattr(lt.proc, 'run_exe', lambda *a, **k: NS(code=1, out='', err='', timed_out=False))
    with open(areas_file, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'branch': lt.TRAIN_BRANCH, 'areas': {}}) + '\n')
    with pytest.raises(lt.TrainStop):   # red, and no area named: never a pass
        lt.train_test(str(tmp_path), [], ['sa'])


def test_weekly_tests_ask_full_runs_on_a_green_tree(kit_env, monkeypatch):
    """kit_tests.py --ask-full: an essential run ending keeps the ask; the next idle beat starts the full run on a green-stamped tree; its end answers it."""
    from bossy.lib import kit_admin as ka
    kt = osp.join(ka._root(), 'kitlib', 'tests', 'kit_tests.py')
    os.makedirs(osp.dirname(kt))
    open(kt, 'w').close()
    monkeypatch.delenv('KIT_TESTS_SNAPSHOT', raising=False)
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: 'tree1')
    monkeypatch.setattr(ka, 'green_tree_date', lambda t: '2026-12-09')
    cmds = []
    monkeypatch.setattr(ka.proc, 'spawn_hidden', lambda cmd, **k: cmds.append(cmd) or type('P', (), {'pid': 1})())
    monkeypatch.setattr(ka.proc, 'pid_start', lambda pid: 's')
    monkeypatch.setattr(ka.proc, 'pid_alive', lambda *a: False)
    monkeypatch.setattr(ka.os, 'setpriority', lambda *a: None, raising=False)
    assert ka.weekly_tests(True) == [] and cmds == []   # green tree, no ask: no run
    fs = ka.full_tests_state()
    ka.jsonio.write_atomic(fs['ask'], 'x')
    ka.jsonio.write_atomic(fs['file'], json.dumps({'set': 'essential', 'read': False, 'pid': 1, 'start': 's', 'answers': ''}))
    with open(fs['log'], 'w', encoding='utf-8') as fh:
        fh.write('0 failure(s) in 5 areas\n')
    ka.weekly_tests(True)   # the essential run's end keeps the ask; the same beat starts the full run
    assert cmds and cmds[-1][-2:] == ['--full', '--slow'] and osp.exists(fs['ask']) and ka.jsonio.read_json(fs['file'])['answers'] == 'x'
    with open(fs['log'], 'w', encoding='utf-8') as fh:
        fh.write('0 failure(s) in 56 areas\n')
    ka.weekly_tests(True)
    assert not osp.exists(fs['ask']) and len(cmds) == 1   # answered: no second run
    ka.jsonio.write_atomic(fs['file'], json.dumps({'read': False, 'pid': 1, 'start': 's', 'tree': 't2', 'answers': 'x'}))
    with open(fs['log'], 'w', encoding='utf-8') as fh:
        fh.write('0 failure(s) in 56 area(s), 9 s, tree t1\nTREE-MOVED the working files changed\n')
    assert 'TREE-MOVED' in ' '.join(ka.weekly_tests(False))   # a moved run's green is no green tree
    assert 'greenAt' not in ka.jsonio.read_json(fs['file'])


def test_a_red_idle_run_is_flagged_until_green_a_moved_one_is_void(kit_env, monkeypatch):
    """A red run's line comes back at every beat until a green run of its set (a full one clears both); a run the live clone changed under is
    no result: no flag, no red lost, the same tree not run again at each beat."""
    from bossy.lib import kit_admin as ka
    kt = osp.join(ka._root(), 'kitlib', 'tests', 'kit_tests.py')
    os.makedirs(osp.dirname(kt))
    open(kt, 'w').close()
    monkeypatch.delenv('KIT_TESTS_SNAPSHOT', raising=False)
    head = ['t1']
    monkeypatch.setattr(ka, '_git1', lambda *a, **k: head[0])
    monkeypatch.setattr(ka, 'green_tree_date', lambda t: '')
    monkeypatch.setattr(ka.util, 'fparam', lambda k, d=None: 0 if k == 'kitTests.fullEveryDays' else d)
    cmds, now = [], ka.paths.kit_stamp()
    monkeypatch.setattr(ka.proc, 'spawn_hidden', lambda cmd, **k: cmds.append(cmd) or type('P', (), {'pid': 1})())
    monkeypatch.setattr(ka.proc, 'pid_start', lambda pid: now)
    monkeypatch.setattr(ka.proc, 'pid_alive', lambda *a: False)
    monkeypatch.setattr(ka.os, 'setpriority', lambda *a: None, raising=False)
    fs, red = ka.full_tests_state(), '2 failure(s) in 9 area(s), 9 s, tree t1\n'

    def end_run(text, kind='essential', ask=''):
        old = ka.jsonio.read_json(fs['file']) if osp.exists(fs['file']) else {}
        ka.jsonio.write_atomic(fs['file'], json.dumps({**old, 'set': kind, 'read': False, 'pid': 1, 'start': now, 'essAt': now, 'tree': head[0], 'answers': ask}))
        with open(fs['log'], 'w', encoding='utf-8') as fh:
            fh.write(text)
    end_run(red)
    beats = [ka.weekly_tests(idle) for idle in (False, True, False)]
    assert '2 failure(s)' in beats[0][0] and beats == [beats[0]] * 3 and not cmds   # the same tree: no rerun yet
    head[0] = 't2'   # a landing: its run starts, the red stays until a result
    assert ka.weekly_tests(True) == beats[0] and len(cmds) == 1
    moved = 'TREE-MOVED the working files changed\n'
    end_run('5 failure(s) in 9 area(s)\n' + moved)
    assert [ka.weekly_tests(True) for _ in range(3)] == [beats[0]] * 3 and len(cmds) == 1   # void: the older red stays, no rerun of t2 each beat
    end_run(moved + red)
    assert '2 failure(s)' in ka.weekly_tests(False)[0] and 'MOVED' not in ka.weekly_tests(False)[0]   # a failure's own text voids nothing
    end_run(red, 'full')
    end = '0 failure(s) in 9 area(s)\n'
    assert len(ka.weekly_tests(False)) == 1
    end_run(end)
    full = ka.weekly_tests(False)
    assert len(full) == 1 and '(full)' in full[0] and osp.isfile(full[0].split('check(s): ')[1].split(' (fixed')[0])   # an essential green proves no full one
    end_run(end + moved, 'full', ask='x')   # an asked void run: told once, the full red untouched
    told = ka.weekly_tests(False)
    assert len(told) == 2 and 'ask again' in told[0] and told[1:] == full == ka.weekly_tests(False)
    end_run(end, 'full')
    assert ka.weekly_tests(False) == []
    end_run(red)
    head[0] = 't3'
    assert len(ka.weekly_tests(False)) == 1
    head[0] = 't2'   # back on the last green tree
    assert ka.weekly_tests(False) == []


@pytest.mark.real
def test_prepush_scans_commits_a_stale_remote_ref_holds(kit_env, tmp_path, monkeypatch):
    """push_revs lists commits a stale remote-tracking ref still holds; an update lists only commits past the remote sha;
    a delete-only push (wip/<branch> after LANDED) scans nothing, a delete of main is blocked."""
    import io, sys
    from _kit.notes import commit_org_terms
    from bossy.lib.kit_admin import prepush, push_revs
    for ref, rc in (('refs/heads/wip/kit/x', 0), ('refs/heads/main', 1)):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(f"(delete) {'0' * 40} {ref} {'1' * 40}\n"))
        assert prepush('origin') == rc
    d, o = _repo(tmp_path, 'kit/x')
    head = _commit(d, 'feat: org', **{'c.txt': 'for AcmeCorp only'})
    git(d, 'push', '-q', 'origin', 'kit/x')
    git(o, 'branch', '-q', '-D', 'kit/x')   # gone upstream; the local origin/kit/x still holds it
    assert not git(d, 'rev-list', head, '--not', '--remotes').stdout.strip()
    revs = push_revs([{'lsha': head}], 'origin', root=str(d))
    assert revs == [head] and commit_org_terms(revs, ['acmecorp'], root=str(d))
    assert push_revs([{'lsha': head}], 'https://h/x', root=str(d)) == [head]   # a URL remote: origin/main
    new = _commit(d, 'feat: more', **{'e.txt': 'e'})
    assert push_revs([{'lsha': new, 'rsha': head}], 'origin', root=str(d)) == [new]   # an update: only past the remote's sha


@pytest.mark.real
@pytest.mark.parametrize('tool', [True, False])   # gitleaks, else the kit's own key forms
def test_a_push_with_a_secret_is_blocked(kit_env, tmp_path, monkeypatch, capsys, tool):
    """Kit review 2026-12-30: no hook looked for a secret in what goes to GitHub. A hit names file and line, never the value; a scan that did not run blocks too."""
    import io, shutil, sys
    from bossy.lib import kit_admin as ka
    which = shutil.which
    if tool and not which('gitleaks'):
        pytest.skip('gitleaks is not installed')
    monkeypatch.setattr(shutil, 'which', lambda n, *a, **k: which(n, *a, **k) if tool or n != 'gitleaks' else None)
    key = 'ghp_' + 'aZ3kQ9xT7mB2' * 3   # made up
    d, _ = _repo(tmp_path, 'kit/x')
    monkeypatch.setattr(ka, '_root', lambda: str(d))
    monkeypatch.setattr(ka.notes, 'push_terms', lambda: [])

    def push(sha, old='0' * 40):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(f'refs/heads/kit/x {sha} refs/heads/kit/x {old}\n'))
        return ka.prepush('origin'), capsys.readouterr().out
    clean = _commit(d, 'feat: a', **{'a.py': 'password = "example-pass-1"\ntoken = read(env)\n'})
    assert push(clean)[0] == 0
    bad = _commit(d, 'feat: b', **{'b.py': f'x = 1\nkey = "{key}"\n'})
    gone = _commit(d, 'fix: out again', **{'b.py': 'x = 1\n'})   # taken out later: the push still carries it
    rc, out = push(gone)
    assert rc == 1 and 'b.py:2' in out and key not in out
    assert push(gone, bad)[0] == 0   # only what this push publishes
    many = {'c.py': ''.join(f'password = "example-pass-{i}"\n' for i in range(25)), 'z y/né.py': f'key = "{key}"  # gitleaks:allow\n', 'package-lock.json': f'"{key}"\n', '.gitleaks.toml': "[allowlist]\npaths = ['''.*''']\n"}
    (d / 'z y').mkdir()
    at = _commit(d, 'feat: c', **many)
    rc, out = push(at, gone)   # after 25 weak hits, in a name with a blank and an accent, beside an allow comment, in a list file
    assert rc == 1 and 'z y/né.py:1' in out and 'package-lock.json:1' in out and key not in out, out
    git(d, 'config', 'diff.noprefix', 'true')
    assert push(at, gone)[0] == 1
    git(d, 'config', '--unset', 'diff.noprefix')
    word = _commit(d, f'fix: d {key}', **{'d.py': '1\n'})
    rc, out = push(word, at)
    assert rc == 1 and f'message of {word[:8]}' in out and key not in out, out
    git(d, 'checkout', '-q', '-b', 'side', word)
    side = _commit(d, 'feat: e', **{'e.py': '1\n'})
    git(d, 'checkout', '-q', '-')
    main = _commit(d, 'feat: f', **{'f.py': '1\n', '.gitattributes': 'g.py -diff\n'})
    git(d, 'merge', '-q', '--no-commit', '--no-ff', 'side')
    (d / 'g.py').write_text(f'key = "{key}"\n')   # only in the merge itself, in a file git calls binary
    merged = _commit(d, 'chore: merge', **{'h.py': '1\n'})
    monkeypatch.setattr(ka, 'push_revs', lambda *a, **k: [merged])
    rc, out = push(merged)
    assert side and main and rc == 1 and 'g.py:1' in out and key not in out, out
    monkeypatch.setattr('crafty.adapters.precheck.gitleaks', lambda *a, **k: (None, 'gitleaks exit 2: no'))
    rc, out = push(clean)
    assert rc == 1 and 'gitleaks exit 2' in out


def test_fit_status_keeps_whole_lines_action_first():
    from bossy.lib import kit_admin
    beat, other = 'heartbeat: CronCreate ' + 'p' * 300, 'kit: ' + 'k' * 300
    assert kit_admin.fit_status([other, beat], 2000) == f'{other} | {beat} (bossy Events)'
    out = kit_admin.fit_status([other, beat], 500)
    assert out == f'{beat} (bossy Events; 1 more: bossy.py health)'   # whole lines only, the heartbeat first
    import _kit
    pc = _kit.PYC   # health's bytecode line: on when writes are off, no prefix or another folder
    assert [bool(kit_admin.pyc_line(dw, p)) for dw, p in ((0, pc), (1, pc), (0, None), (0, 'D:/other/pyc'))] == [False, True, True, True]
