"""learn -Fixed -Ref (bossy.lib.learn): marks signals fixed, learny prep lists the unfixed friction / failure rest; a fixed text seen again is a regression;
kitbag.py doc stale (its prep signal): reference docs citing files the repo lacks.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area learn-signals. Exit codes: pytest's (0 pass, 1 a test failed)."""
import os.path as osp

import pytest

from helpers import git


def test_fixed_ref_marks_signals_and_tidy_lists_the_rest(kit_env, monkeypatch, capsys):
    from bossy.lib import board, learn, outcomes
    assert learn.learn(skill='watchy', kind='surprise', text='x') == 0 and '(watchy/friction)' in capsys.readouterr().out   # a guessed kind is recorded as the real one
    assert learn.learn(skill='watchy', kind='sink', text='x') == 0 and '(watchy/cost)' in capsys.readouterr().out
    for word in ('gotcha', 'trap', 'fix', 'finding', 'gap'):
        assert learn.learn(skill='watchy', kind=word, text='x') == 0 and '(watchy/friction)' in capsys.readouterr().out, word
    assert learn.cli.run_verb('x.py', 'v', learn.learn, ['-Skill', 'x', '-Kind', 'decision', '-Text', 'y']) == 2 and 'note save' in capsys.readouterr().err
    rows, log = [], learn.log.write_log
    monkeypatch.setattr(learn.log, 'write_log', lambda s, ev, row=None, *a, **k: rows.append((s, ev, row)) if s == 'calls' else log(s, ev, row, *a, **k))
    for fn, words, why in ((learn.learn, ['-Skill', 'x', '-Kind', 'bogus', '-Text', 'y'], "-Kind 'bogus' is not a kind"),
                           (board.board, ['msg', '-From', 'a', '-To', 'b', '-Text', 'y', '-Kind', 'bogus'], "-Kind 'bogus' unknown"), (board.board, ['msg', '-From', 'a', '-To', 'b'], 'missing -Text')):
        assert learn.cli.run_verb('x.py', 'v', fn, words) == 2 and why in capsys.readouterr().err
        assert [why in r['error'] for s, ev, r in rows[-1:] if ev == 'end'] == [True]   # the call log says why
    tick = iter(range(1, 1000))   # distinct stamps: wall-clock signals can land in one millisecond
    monkeypatch.setattr(learn.log, 'kit_stamp', lambda *a, **k: f'2026-12-05T10:00:00.{next(tick):03d}Z')
    f = learn.paths.kit_path('signals', create=True)
    for k, t in (('friction', 'land slot lapsed while waiting'), ('failure', 'wt lease crashed on a new branch'), ('win', 'fast land')):
        learn.learn(skill='kitty', kind=k, text=t)
    assert learn.learn(skill='kitty', fixed='slot lapsed', ref='abc123') == 0
    assert learn.learn(skill='kitty', fixed='slot lapsed', ref='abc123') == 1   # already fixed: nothing open holds it
    sig = learn._signals(f)
    new = [s for s in sig if s.get('kind') != 'retired']
    assert [v for v in outcomes.settled_signals(new, sig).values()] == [('land slot lapsed while waiting', 'fixed abc123')]   # fixed later: no judge needed
    td = learn.paths.kit_path('agents', create=True) + '/kitty'
    learn.jsonio.write_atomic(td + '/kit-x.md', '# Kit to-do\n\n- [ ] x-p1 · wt lease crashed on a new branch · g-0000000a\n')
    assert len(outcomes.settled_signals(new, sig)) == 1   # words like an open to-do item's close nothing: its g-id does (still_closed)
    assert outcomes.regressions([s for s in sig if s.get('kind') != 'retired'], sig) == []   # its own pre-fix signal is no regression
    learn.learn(skill='kitty', kind='friction', text='land slot lapsed while waiting again')
    sig = learn._signals(f)
    assert len(outcomes.regressions([s for s in sig if s.get('text', '').endswith('again')], sig)) == 1
    learn.learn(skill='kitty', kind='friction', text='wt lease crashed')
    assert learn.learn(skill='kitty', fixed='crashed', ref='def456') == 1   # two open signals hold it: listed, none retired
    assert len(learn._signals(f)) == len(sig) + 1
    assert learn.learn(skill='kitty', fixed='wt lease crashed', ref='def456') == 0   # the exact text wins over the longer one
    assert [s['text'] for s in learn._signals(f)[-1:]] == ['wt lease crashed']
    learn.learn(skill='kitty', kind='friction', text='wt lease crashed')   # it came back after the fix
    assert learn.learn(skill='kitty', fixed='wt lease crashed', ref='aaa999') == 0
    # retro due: a few signals are not enough alone; learny.dueSteps failed steps or a finished run with one are
    st = lambda n: [{'steps': [{'result': 'fail', 'at': '2026-12-05T10:00'}] * n}]
    assert outcomes.retro_due(runs=st(9)) is None and outcomes.retro_due(run_finished=True, runs=[])
    assert '10 failed step(s)' in outcomes.retro_due(runs=st(10))


def test_ledger_groups_judged_fixed_and_reopened(kit_env, monkeypatch):
    """Differently worded signals naming one path (a step's deviation too) form one group; the ledger keeps it open
    until learny done -Judged names it, learn -Fixed <g-id> fixes it, a later hit reopens it."""
    from bossy.lib import learn, outcomes
    t = lambda h: outcomes._at(f'2026-12-05T{h}:00Z')
    runs = [{'run': 't-1', 'steps': [{'role': 'checky', 'label': 'close:T1', 'at': '2026-12-05T10:00', 'dev': ['D:/k/skills/tool/tool.py missing -> ran kitlib/tool/tool.py']}]}]
    sig = [{'skill': 'kitty', 'text': f'{w} skills\\tool\\tool.py'} for w in ('old path in', 'prompt names', 'not found:', 'stale')] + outcomes.step_deviations(runs)
    g = outcomes.signal_groups(sig + [{'skill': 'kitty', 'text': 'land slot lapsed'}], [], 0.3)
    assert [x['n'] for x in g] == [5, 1] and g[0]['key'] == 'skills/tool/tool.py' and g[0]['skill'] == 'kitty,checky' and outcomes.signal_key('bossy.py learn -Show') == 'bossy.py learn'
    assert (g[0]['agents'], g[0]['runs']) == (2, 1)   # its queue weight: hits x agents x runs (a deviation's run from its ref)
    it = [{'src': 'signal', 'key': g[0]['key'], 'sig': g[0]['text'], 'n': 5}, {'src': 'deny', 'key': 'x', 'sig': 'x', 'n': 1}]
    rows = outcomes.ledger_merge(it, t(10))
    a, b = it[0]['id'], it[1]['id']
    assert {r['status'] for r in rows.values()} == {'open'} and a == outcomes.ledger_id('signal', 'skills/tool/tool.py')
    rj = learn.paths.kit_path('retros', create=True) + '/r-1.json'
    learn.jsonio.write_atomic(rj, f'{{"proposed": [{{"proposal": "fix the path [{a}]", "edit": "e"}}], "rejected": []}}')
    assert outcomes.run_learny('done', at='2026-12-06T10:00Z', judged=f'{rj[:-5]}-gone.json') == 1 and outcomes.retro_since() == outcomes.MIN   # no report: no stamp, its lines come back
    from bossy.lib import learny
    qf = learn.paths.kit_path('retros') + '/q.md'
    learn.jsonio.write_atomic(qf, f'# h\n- [{a}] 5x tool\n- [{b}] 1x x\n')
    learny.part_write('r-1', 'prep', qf)
    done = lambda: outcomes.run_learny('done', at='2026-12-05T10:00Z', judged=rj, prep_run='r-1')
    assert done() == 1 and outcomes.retro_since() == outcomes.MIN   # a queue group without a verdict: listed, no stamp
    assert outcomes.ledger_read()[a]['verdict'] == 'fix' and outcomes.ledger_read()[b]['status'] == 'open' and any('r-1-p1' in x for x in learny.open_todos())   # a fix verdict opens its to-do item
    q, dropped = outcomes.route_queue(['# h', '', '## S (2)', f'- [{a}] judged', f'- [{b}] open', '', '## T (1)', f'- [{a}] again'], outcomes.ledger_read())
    assert (q, dropped) == (['# h', '', '## S (2)', f'- [{b}] open'], 2)   # a judged group is not queued again; an emptied section drops
    j = learn.jsonio.read_json(rj)
    learn.jsonio.write_atomic(rj, learn.json.dumps(dict(j, rest='no repeat')))
    assert done() == 1   # rest covers single signals only, never a guard deny
    learn.jsonio.write_atomic(rj, learn.json.dumps(dict(j, rejected=[{'signal': f'[{b}]', 'why': 'w'}])))
    assert done() == 0 and outcomes.ledger_read()[b]['verdict'] == 'reject' and outcomes.retro_since() > outcomes.MIN
    soon = outcomes.util.now() + outcomes.datetime.timedelta(minutes=1)
    hit = lambda i, n: outcomes.ledger_merge([dict(it[i], n=n)], soon, True)[it[i]['id']]['status']
    assert (hit(1, 1), hit(1, 2), hit(0, 50)) == ('judged', 'open', 'judged')   # rejected: open again once its hits double; a fix: not while its to-do item is open
    assert learn.learn(fixed=a, ref='abc123') == 0 and outcomes.ledger_read()[a]['status'] == 'fixed' and learn.learn(fixed='g-00000000', ref='x') == 1
    assert done() == 0 and outcomes.ledger_read()[a]['ref'] == 'fixed abc123'   # done again after the landing keeps a shipped fix
    later = outcomes.util.now() + outcomes.datetime.timedelta(minutes=1)
    assert outcomes.ledger_merge([dict(it[0], at='2026-12-05T11:00:00Z')], later)[a]['status'] == 'fixed'   # a hit from before the fix: no regression
    assert outcomes.ledger_merge(it[:1], later)[a]['again'] == 'fixed abc123'   # hit after its fix: open again
    # closed by script: a single win, a group its lesson covers (the note bumped); a friction stays; the queue lists what hurt first
    monkeypatch.setattr(learny.notes, 'bump', lambda nid: {'my-note': 2, 'old-note': 5}[nid])
    g = lambda k, kinds, lesson=None, at='': {'src': 'signal', 'key': k, 'sig': k, 'n': 1, 'kinds': kinds, 'lesson': lesson, 'at': at}
    new = [g('w1', 'win'), g('l1', 'friction', '[my-note] do x'), g('f1', 'friction', at='2'), g('f2', 'failure', at='3'), g('l2', 'friction', '[old-note] x')]
    rows = outcomes.ledger_merge(new, soon)
    assert learny.close_known({x['id']: x for x in new}, rows) == 2 and [rows[x['id']].get('ref') for x in new] == ['a single win', 'note my-note', None, None, None]   # hit 5 of a note: the lesson does not hold
    assert [x['key'] for x in learny.single_order(new)] == ['f2', 'f1', 'l1', 'l2', 'w1']


@pytest.mark.real
def test_doc_stale_lists_citations_missing_from_the_repo(kitbag, tmp_path, monkeypatch, capsys):
    """doc stale: a reference doc's backticked file or class that no repo file is named after and no file's text names is STALE; a
    sibling doc, a placeholder, a library class the code names and a doc without the header pass; no checkout: SKIP; exit 0."""
    from _kit import config, host
    dc, repo, docs = kitbag.plugin('docs'), tmp_path / 'shop-api', tmp_path / 'org' / 'projects' / 'shop' / 'api'
    git(tmp_path, 'init', '-q', str(repo))
    (repo / 'src').mkdir()
    (repo / 'src' / 'OrderService.java').write_text('import java.math.BigDecimal;\nclass OrderService {}\n', encoding='utf-8')
    git(repo, 'add', '-A')
    docs.mkdir(parents=True)
    (docs / '01-a.md').write_text('# A\nOrg reference (Shop API, `shop-api/src`): the code wins.\n`OrderService` `OrderService.java` `BigDecimal` `PaymentGateway`'
                                  ' `RefundHandler.java` `02-b.md` `FooBarService` `<Xxx>Service`\n', encoding='utf-8')
    (docs / '02-b.md').write_text('# B\n`Missing.java`\n', encoding='utf-8')
    monkeypatch.setattr(config, 'org_dir', lambda kit=None: str(tmp_path / 'org'))
    monkeypatch.setattr(host, 'repo_conf', lambda n, k='', d=None: str(repo) if (n, k) == ('shop-api', 'checkout') else d)
    rel = 'projects/shop/api'
    assert dc.stale_refs() == [f'STALE {rel}/01-a.md: PaymentGateway', f'STALE {rel}/01-a.md: RefundHandler.java']
    assert dc.stale_refs([str(docs)], 'nope') == [f'SKIP {rel}/01-a.md: repo nope has no checkout (repos[].checkout, reposRoot)',
                                                  f'SKIP {rel}/02-b.md: repo nope has no checkout (repos[].checkout, reposRoot)']
    assert dc.cmd_doc(['stale']) == 0 and capsys.readouterr().out.endswith('doc stale: 2 stale citation(s)\n')
