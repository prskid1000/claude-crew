"""kitlib/crafty/guard_client.py read_rule: whole re-reads of one file are noted one read before usage.context.rereadWatch and denied
from it (the offset after the last seen line); Reads with a limit pass, open-ended ones count per offset (1 = whole); a whole Read of a file with a Sections: map gets a one-line hint;
every secret-store file and a SQL client with a typed password or a remote host denied; guard paths and row counts; an unchanged image: one more look with limit: 1, then denied; base tools off on the desktop client (guard_scripts.base_mode); a fetched file json-read in the same call; py-truncate and py-anchor (a read file cut at a literal it lacks); rule open-file skips quoted data; a held repo's raw merge; the client's repeat counter; a Markdown WebFetch: the file route once.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-read. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json
import os
import time

import pytest

from helpers import kit_import_path

kit_import_path('crafty')
import guard_client  # noqa: E402


class Denied(Exception):
    pass


def crafty(kit, *a):
    from helpers import entry
    return entry(kit, 'crafty', *a)


@pytest.mark.real
def test_guard_deploy_branch(module_kit, tmp_path):   # a push to a deploy branch (moved from test_crafty.py: its token cap)
    from helpers import git, set_json
    od, cfg = tmp_path / 'ondeploy', os.path.join(module_kit, 'skills', 'crafty', 'kit.local.json')
    git(tmp_path, 'init', '-q', '-b', 'stage/app', str(od))
    set_json(cfg, {'repos': [{'name': 'app', 'target': 'main', 'deploys': [{'target': 'st', 'branch': 'stage/app'}, {'target': 'trunk', 'branch': 'main'}]}]})
    try:
        cmds = ['git push origin HEAD:stage/app', 'git -C x push -u origin HEAD:refs/heads/stage/app', f'git -C "{od}" push origin HEAD', f'git -C "{od}" push',
                'git push origin HEAD:deploy/st-202611101200', 'git push origin HEAD:main', f'git -C "{od}/push/x" status', 'git commit -m "never git push origin HEAD:stage/app"']
        got = [str('is a deploy branch' in crafty(module_kit, 'guard', '-Json', json.dumps({'tool_name': 'Bash', 'cwd': str(od), 'tool_input': {'command': c}})).out)
               for c in cmds]
    finally:
        os.remove(cfg)
    assert ' '.join(got) == 'True True True True False False False False'


def test_warm_rule_waits_are_background_commands(monkeypatch, tmp_path):   # warm_rule: a one-shot Monitor denied in every session, a stream passes; no re-arm advice
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    monkeypatch.setattr(guard_client, 'param', lambda k: 270 if k == 'guard.warmSec' else 120)
    monkeypatch.setattr(guard_client, 'in_workflow', lambda sub, tp=None: False)
    for cmd in ('python bossy.py land status', "until grep -q EXIT= o.txt; do sleep 20; done", 'python crafty.py pipes -Mrs a!1', 'python D:/k/phoney.py acquire -Lane a'):
        with pytest.raises(Denied, match='one-shot wait.*run_in_background true') as e:
            guard_client.warm_rule('Monitor', {'command': cmd, 'timeout_ms': 60000}, None)   # the coordinator too
        assert 're-arm' not in str(e.value)
    assert guard_client.warm_rule('Monitor', {'command': 'tail -f app.log | grep --line-buffered ERROR', 'timeout_ms': 60000}, 'a1') is None
    with pytest.raises(Denied, match='a Monitor is no wait.*timeout_ms <= 270000') as e:
        guard_client.warm_rule('Monitor', {'command': 'tail -f app.log', 'timeout_ms': 1800000}, 'a1')
    assert 're-arm' not in str(e.value)
    monkeypatch.setattr(guard_client, 'HOOK', {'agent_type': 'opsy'})   # a 1 h cache agent (cacheTtl: 1h): a stream up to Monitor's 30 min
    monkeypatch.setattr(guard_client, 'KIT', str(tmp_path))
    (tmp_path / 'agents').mkdir()
    (tmp_path / 'agents' / 'opsy.md').write_text('---\nname: opsy\nexperimental:\n  cacheTtl: 1h\n---\nbody', encoding='utf-8')
    assert guard_client.warm_rule('Monitor', {'command': 'tail -f app.log', 'timeout_ms': 1800000}, 'a1') is None
    with pytest.raises(Denied, match='timeout_ms <= 1800000'):
        guard_client.warm_rule('Monitor', {'command': 'tail -f app.log', 'timeout_ms': 3600000}, 'a1')
    from crafty.lib import guard_basetools as gb   # G1 poll loops, G2 long foreground commands (check_base_tools): the deny names the background one-shot
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: False)
    bt = lambda c, **ti: (gb.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'tool_input': ti, 'cwd': str(tmp_path)}}) or '')
    assert 'bossy.py land wait -Branch' in bt('until bossy.py land status | grep -q LANDED; do sleep 20; done')
    assert 'bossy.py land wait' in bt("timeout 3300 bash -c 'until bossy.py land status | grep -q x; do sleep 20; done'", run_in_background=True)   # a verb exists
    assert not bt("timeout 3300 bash -c 'until curl -sf h; do sleep 20; done'", run_in_background=True)   # no verb: the crew form
    assert not bt("timeout 25 bash -c 'until curl -sf h; do sleep 1; done'") and not bt('until test -f o; do sleep 2; done', timeout=20000)   # <= guard.sleepMaxSec
    assert bt("timeout 5 git fetch; bash -c 'until test -f x; do sleep 5; done'") and bt('timeout 5 git fetch && python kit_tests.py --area x')   # another statement's timeout
    assert not bt('git commit -m "while true; do sleep 5; done"') and not bt("timeout 3300 bash -c 'until test -f pipeline.log; do sleep 20; done'", run_in_background=True)
    assert 'run_in_background true' in bt("timeout 90 bash -c 'until grep -q EXIT= o.txt; do sleep 2; done'")
    assert not bt('python kitbag.py state todo add t.md G3 "wait with phoney.py acquire -Lane a"') and bt("bash -c 'python phoney.py acquire -Lane a'")   # quoted prose passes
    for c in ('python -X utf8 kitlib/tests/kit_tests.py --area x', './gradlew build', 'python crafty.py pipes -Mrs a!1 -MaxMinutes 55', 'python phoney.py acquire -Lane a',
              'cd "D:/k" && python kit_tests.py --area x -k "a b"', '"C:/Program Files/py/python.exe" kit_tests.py --area x', 'cmd /C "python crafty.py check -Repo x"',
              'pwsh -command "python crafty.py check -Repo x"', "bash -c  'python kit_tests.py --area x'", 'eval "python kit_tests.py --area x"',   # ref-ok: guard inputs
              'OUT="$(python kit_tests.py --area x)"', 'echo "`./gradlew build`"'):   # a quoted command word, script or substitution still runs
        assert 'run_in_background true and no timeout' in bt(c) and not bt(c, run_in_background=True), c
    assert not bt('git commit -m "run kit_tests.py once"') and not bt('python kit_tests.py --help') and not bt('python kitbag.py flow --impact kitlib/tests/kit_tests.py')
    assert not bt('git diff -- a.py kitlib/tests/kit_tests.py') and not bt('python -m py_compile a.py kitlib/tests/kit_tests.py')   # a path after another .py runs nothing
    assert not bt('python kit_tests.py --ask-full') and not bt('python crafty.py check -h') and bt("bash -c 'python kit_tests.py --area x'") and not bt('python kit_tests.py --area x', timeout=20000)
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)   # a workflow step: foreground slices of the verb
    assert not bt("timeout 90 bash -c 'until grep -q EXIT= o.txt; do sleep 2; done'") and not bt('python kit_tests.py --area x')


def test_whole_reread_noted_then_denied_ranged_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'param', lambda k: 3 if k == 'usage.context.rereadWatch' else 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    f = tmp_path / 'run.log'
    f.write_text('a\nb\n', encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(f)}, 'w1') is None
    f.write_text('a\nb\nc\nd\n', encoding='utf-8')
    note = guard_client.read_rule({'file_path': str(f)}, 'w1')
    assert 'whole Read 2' in note and 'offset 5' in note
    f.write_text('a\nb\nc\nd\ne\n', encoding='utf-8')
    with pytest.raises(Denied, match=r'whole Read 3 .*offset 5 \(the lines after your last read; 5 now\)'):
        guard_client.read_rule({'file_path': str(f)}, 'w1')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 5}, 'w1') is None   # a range is never counted
    assert guard_client.read_rule({'file_path': str(f)}, 'w2') is None   # another agent's count is its own
    monkeypatch.setattr(guard_client, 'param', lambda k: 1.2 if k == 'usage.context.rereadWatch' else 0)
    assert 'whole Read 2' in guard_client.read_rule({'file_path': str(f)}, 'w2')   # a low learned value: still a note, never a deny before the 3rd
    monkeypatch.setattr(guard_client, 'param', lambda k: 3 if k == 'usage.context.rereadWatch' else 0)
    f = tmp_path / 'b1.output'   # open-ended reads count per offset
    f.write_text('a\nb\nc\n', encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 1}, 'w1') is None
    assert 'whole Read 2' in guard_client.read_rule({'file_path': str(f)}, 'w1')   # offset 1, no limit = whole
    for _ in range(2):
        guard_client.read_rule({'file_path': str(f), 'offset': 3}, 'w1')
    with pytest.raises(Denied, match=r'Read from line 3 3 .*offset 4 '):
        guard_client.read_rule({'file_path': str(f), 'offset': 3}, 'w1')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 3, 'limit': 1}, 'w1') is None   # a limit: never counted


def test_unchanged_image_one_more_look_with_limit(tmp_path, monkeypatch):
    """An unchanged image allows one more Read with limit: 1, then denies; a new capture resets the count."""
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    shot = tmp_path / 's.png'
    shot.write_bytes(b'png')
    assert guard_client.read_rule({'file_path': str(shot)}, 'w1') is None
    with pytest.raises(Denied, match='limit: 1, once'):
        guard_client.read_rule({'file_path': str(shot)}, 'w1')
    assert guard_client.read_rule({'file_path': str(shot), 'limit': 1}, 'w1') is None   # the denied read is not counted
    with pytest.raises(Denied, match='2x'):
        guard_client.read_rule({'file_path': str(shot), 'limit': 1}, 'w1')
    shot.write_bytes(b'png2')
    guard_client.os.utime(shot, (1, 1))   # a new capture under the same name: a new image
    assert guard_client.read_rule({'file_path': str(shot)}, 'w1') is None
    shot2 = tmp_path / 's2.png'
    shot2.write_bytes(b'png')
    view = tmp_path / 'cache' / 'shot-view' / (guard_client.hashlib.sha1(guard_client.osp.abspath(shot2).lower().encode('utf-8')).hexdigest()[:10] + '-s2.jpg')
    view.parent.mkdir(parents=True)
    view.write_bytes(b'jpg')   # its smaller copy exists: the Read runs on it, no deny
    assert str(view) in guard_client.read_rule({'file_path': str(shot2)}, 'w1')
    assert guard_client.REWRITE == {'file_path': str(view)}
    with pytest.raises(Denied, match='already read this screen'):   # the same unchanged screen again: counted, then denied
        guard_client.read_rule({'file_path': str(shot2)}, 'w1')
    out = guard_client.json.loads(guard_client.read_out({'tool_input': {'file_path': str(shot2), 'x': 1}}, 'note'))['hookSpecificOutput']   # what the hook prints
    assert out['permissionDecision'] == 'allow' and out['updatedInput'] == {'file_path': str(view), 'x': 1}
    guard_client.REWRITE.clear()
    assert 'updatedInput' not in guard_client.json.loads(guard_client.read_out({'tool_input': {'file_path': 'a.txt'}}, 'note'))['hookSpecificOutput']


def test_secret_store_files_denied(tmp_path, monkeypatch):
    """targets.local.json and every secrets.<store>.paths file: denied in any folder; a sibling passes."""
    import kit_config
    monkeypatch.setattr(guard_client, 'param', lambda k: 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: {'secrets': {'store': 'Vault', 'vault': {'paths': ['org\\keys.local.json']}}})
    tl = str(tmp_path / 'skills' / 'pokey' / 'targets.local.json')
    for f in (tl, tl + '.', tl + ' ', tl + '::$DATA', str(tmp_path / 'org' / 'KEYS.local.json')):   # Windows opens each alias as the file
        with pytest.raises(Denied, match='holds test logins'):
            guard_client.read_rule({'file_path': f}, '')
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: {'secrets': {'file': {'paths': '../keys.json'}}})   # a string; next to the kit
    with pytest.raises(Denied, match='holds test logins'):
        guard_client.read_rule({'file_path': os.path.join(os.path.dirname(guard_client.KIT), 'keys.json')}, '')
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: (_ for _ in ()).throw(ValueError('bad layer')))   # unreadable settings
    with pytest.raises(Denied, match='holds test logins'):
        guard_client.read_rule({'file_path': tl}, '')
    for f in (tmp_path / 'org' / 'notes.json', tmp_path / 'xorg' / 'keys.local.json'):   # a sibling; a folder tail, never a name tail
        f.parent.mkdir()
        f.write_text('{}', encoding='utf-8')
        assert guard_client.read_rule({'file_path': str(f)}, '') is None


def test_whole_read_of_a_mapped_doc_hints_ranges(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_client, 'param', lambda k: 0)
    doc = tmp_path / 'ref.md'
    doc.write_text('# T\nSections: L3 A · L40 B\n' + 'x\n' * 50, encoding='utf-8')
    assert 'Sections: map' in guard_client.read_rule({'file_path': str(doc)}, 'w1')
    assert 'Sections: map' in guard_client.read_rule({'file_path': str(doc), 'offset': 1}, 'w1')   # offset 1, no limit: whole
    assert guard_client.read_rule({'file_path': str(doc), 'limit': 40}, 'w1') is None   # the map read itself
    doc.write_text('# T\n' + 'x\n' * 50, encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(doc)}, 'w1') is None   # no map: no hint


def test_json_read_is_sized_at_three_bytes_a_token(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_client, 'param', lambda k: 8000 if k == 'usage.context.bigResultTokens' else 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    row = '{"a": "' + 'x' * 40 + '"},\n'
    for name in ('a.json', 'a.txt'):
        (tmp_path / name).write_text(row * 450, encoding='utf-8')   # ~22 KB: 8.0k tokens as JSON, 6.4k as text
    with pytest.raises(Denied, match='kitbag.py shape'):   # a JSON names its cheap route: the tree, then a key or range
        guard_client.read_rule({'file_path': str(tmp_path / 'a.json')}, '')
    assert guard_client.read_rule({'file_path': str(tmp_path / 'a.txt')}, '') is None
    (tmp_path / 'b.txt').write_text('a\n' * 5 + 'y' * 40000 + '\n' + 'a\n' * 30, encoding='utf-8')   # a range holding one 40 KB line: sized whole
    with pytest.raises(Denied, match=r'lines 1-36 .*limit 5 or less; line 6 alone is over the cap'):   # the exact fit, the long line named
        guard_client.read_rule({'file_path': str(tmp_path / 'b.txt'), 'limit': 36}, '')
    with pytest.raises(Denied, match=r'\): line 6 alone is over the cap'):
        guard_client.read_rule({'file_path': str(tmp_path / 'b.txt'), 'offset': 6, 'limit': 1}, '')
    assert guard_client.read_rule({'file_path': str(tmp_path / 'b.txt'), 'offset': 7, 'limit': 30}, '') is None


def test_sql_rows_times_columns_over_the_big_result_line_is_hinted(monkeypatch):
    monkeypatch.setattr(guard_client, 'param', lambda k: {'usage.context.bigResultTokens': 8000, 'guard.sqlMaxRows': 200}.get(k, 0))
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    assert 'fewer columns' in guard_client.sql_rule({'query': 'SELECT a, b, c, d, e, f, g FROM t LIMIT 200'})   # 1400 cells x 8 tokens
    assert guard_client.sql_rule({'query': 'SELECT a, b FROM t LIMIT 200'}) is None
    with pytest.raises(Denied, match='without LIMIT'):
        guard_client.sql_rule({'query': 'SELECT a, b FROM t'})
    assert guard_client.sql_rule({'query': 'SELECT count(*) n, sum(EXISTS(SELECT 1 FROM d WHERE d.p = p.id)) k FROM p'}) is None   # aggregates only: one row
    assert guard_client.sql_rule({'query': 'SELECT COALESCE(SUM(x),0) t, ROUND(AVG(y),2) FROM p'}) is None   # a wrapped aggregate
    with pytest.raises(Denied, match='without LIMIT'):
        guard_client.sql_rule({'query': 'SELECT (SELECT max(x) FROM d) v FROM p'})
    with pytest.raises(Denied, match="SHOW DATABASES LIKE"):
        guard_client.sql_rule({'sql': 'SHOW DATABASES'})
    assert guard_client.sql_rule({'sql': "SHOW DATABASES LIKE '%fast%'"}) is None


def test_runtime_glob_size(tmp_path, monkeypatch):   # usage -Context: a Glob over the runtime work tree was 6-11k tokens a call
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    rt = str(tmp_path / 'rt')
    monkeypatch.setenv('CLAUDE_RUNTIME', rt)
    assert guard_client.cache_dir() == os.path.join(rt, 'cache')   # the guard's cache follows CLAUDE_RUNTIME (guard_server.py's rule)
    for ti in ({'pattern': '**/*bugs*.json', 'path': f'{rt}/work'}, {'pattern': '*', 'path': f'{rt}/work'}, {'pattern': '**/T2/**/*', 'path': rt},
               {'pattern': '**/*', 'path': str(tmp_path / 'src')}, {'pattern': '**/*', 'path': f'{rt}/work/agents'}, {'pattern': 'rt/work/**/*.json'}):
        assert guard_client.glob_rule(ti, str(tmp_path)) is None   # a small folder lists whole, name-less too
    for n in range(guard_client.glob_max_hits()):   # a named Glob still matching 60+ runtime files: in, at, or recursive from above the tree
        (tmp_path / 'rt' / 'work' / 'agents' / f'a{n % 3}').mkdir(parents=True, exist_ok=True)
        (tmp_path / 'rt' / 'work' / 'agents' / f'a{n % 3}' / f'mr-{n}.json').write_text('{}')
    (tmp_path / 'rt' / 'cache' / 'glob-index.json').unlink()   # the name index (10 min) was built empty above
    (tmp_path / 'rt' / 'work' / 'agents' / 'a1' / 'x' / 'y').mkdir(parents=True)   # 4 deep: walked live
    for n in range(guard_client.glob_max_hits()):
        (tmp_path / 'rt' / 'work' / 'agents' / 'a1' / 'x' / 'y' / f'r{n}.txt').write_text('')
    for ti in ([{'pattern': '**/mr*.json', 'path': f'{rt}/work/agents'}, {'pattern': '**/mr-*.{json,md}'}, {'pattern': '*/*.json', 'path': f'{rt}/work/agents'},
               {'pattern': '**/{mr,xx}-*.{json,md}', 'path': f'{rt}/work/agents'}, {'pattern': '**/r*.txt', 'path': f'{rt}/work/agents/a1/x'}]
              + ([{'pattern': '**/mr*.json', 'path': f'{rt}/Work/Agents'}] if os.name == 'nt' else [])):
        with pytest.raises(Denied, match=r'matches 60\+ runtime files \(most under '):
            guard_client.glob_rule(ti, str(tmp_path))
    for ti in ({'pattern': '**/*', 'path': f'{rt}/work/agents'}, {'pattern': f'{rt}/**/*.{{md,json}}'}):
        with pytest.raises(Denied, match='that count is the overview'):
            guard_client.glob_rule(ti, str(tmp_path))
    assert guard_client.glob_rule({'pattern': '**/mr-1.json', 'path': rt}, str(tmp_path)) is None
    assert guard_client.glob_rule({'pattern': 'src*/**/mr*.json'}, str(tmp_path)) is None   # from above, a lead that never enters the tree
    with pytest.raises(Denied, match=r'matches 60\+ runtime files'):
        guard_client.glob_rule({'pattern': 'r*/w**/agents/**/mr*.json'}, str(tmp_path))   # ** inside a name is *: the lead still enters the tree
    assert guard_client.glob_rule({'pattern': '*.json', 'path': f'{rt}/work/agents/a1'}, str(tmp_path)) is None   # 20 files
    idx_file, old = tmp_path / 'rt' / 'cache' / 'glob-index.json', time.time() - 5   # files made after the index: on or below the Glob's path
    for new, name, ti in (('work/new-run', 'q', {'pattern': '*.json', 'path': f'{rt}/work/new-run'}), ('work/agents/a2', 'z', {'pattern': '**/z*.json', 'path': rt})):
        os.utime(idx_file, (old, old))
        (tmp_path / 'rt' / new).mkdir(exist_ok=True)
        for n in range(guard_client.glob_max_hits()):
            (tmp_path / 'rt' / new / f'{name}{n}.json').write_text('{}')
        with pytest.raises(Denied, match=r'matches 60\+'):
            guard_client.glob_rule(ti, str(tmp_path))
    monkeypatch.setattr(guard_client, '_runtime_hits', lambda *a: None)   # a walk out of time with a 60+ bound: refused; a small bound: no walk
    with pytest.raises(Denied, match=r'up to 60\+'):
        guard_client.glob_rule({'pattern': '*/mr-*.json', 'path': f'{rt}/work/agents'}, str(tmp_path))
    assert guard_client.glob_rule({'pattern': '**/q1.json', 'path': f'{rt}/work'}, str(tmp_path)) is None
    for r in ('ra', 'rb'):   # a workspace root above several repos (usage -Context 12-21: 7-9k tokens): Glob in one repo
        (tmp_path / 'ws' / r / '.git').mkdir(parents=True)
    monkeypatch.setattr(guard_client, '_in_repo', lambda f: os.path.exists(os.path.join(f, '.git')))   # the test's own temp may sit in a repo
    with pytest.raises(Denied, match=r'walks 2 repos.*path .*ws/ra'):
        guard_client.glob_rule({'pattern': '**/*.ts', 'path': str(tmp_path / 'ws')}, str(tmp_path))
    assert guard_client.glob_rule({'pattern': '**/*.ts', 'path': str(tmp_path / 'ws' / 'ra')}, '') is None   # in a repo
    assert guard_client.glob_rule({'pattern': '*/README.md', 'path': str(tmp_path / 'ws')}, '') is None   # one level: no walk
    assert guard_client.glob_rule({'pattern': '**/README.md', 'path': str(tmp_path / 'ws')}, '') is None   # an exact name: one path a repo


def test_grep_content_cap(monkeypatch):   # ctxcut 12-22: content lines past 60 were 18M token-calls in 2 days
    ws = guard_client.osp.dirname(guard_client.KIT)
    g = lambda ti: guard_client.grep_rule({'tool_input': dict(ti, path=ti.get('path', f'{ws}/repo'))})
    assert guard_client.json.loads(g({'pattern': 'x', 'output_mode': 'content'}))['hookSpecificOutput']['updatedInput']['head_limit'] == 60
    assert g({'pattern': 'x', 'output_mode': 'content', 'head_limit': 0}) == g({'pattern': 'x'}) == ''   # its own limit, or not content
    assert g({'pattern': 'x', 'output_mode': 'content', 'path': f'{ws}/x/skills/pokey/targets.local.json'}) == ''   # a secret: its deny rule stays
    assert g({'pattern': 'x', 'output_mode': 'content', 'path': guard_client.osp.dirname(ws) + '/elsewhere'}) == ''   # outside: its prompt stays
    monkeypatch.setattr(guard_client, 'param', lambda k: 0)
    assert g({'pattern': 'x', 'output_mode': 'content'}) == ''   # guard.grepMaxLines 0: off


def test_markdown_webfetch_file_route_once(tmp_path, monkeypatch):   # usage -Context 12-22: .md docs pages came back whole, 6-12k tokens, prompt ignored
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    f = lambda url, at='', s='s1': guard_client.fetch_rule({'session_id': s, 'agent_type': at, 'tool_input': {'url': url, 'prompt': 'the hooks section'}})
    d = 'https://code.claude.com/docs'
    with pytest.raises(Denied, match=r'curl -s https://code\.claude\.com/docs/en/hooks\.md -o <dir>/hooks\.md'):
        f(f'{d}/en/hooks.md')
    assert f(f'{d}/en/hooks.md') is None   # the same ask again passes
    with pytest.raises(Denied):
        f(f'{d}/llms.txt', 'rechy')   # a kit agent with Bash
    assert not any(f(u, at) for u, at in ((f'{d}/en/hooks', ''), (f'{d}/x.md', 'claude-code-guide'), (f'{d}/x.md', 'no/such'),
                                           ('https://github.com/o/r/blob/main/README.md', '')))   # HTML, no Bash, a bad type, a host that runs the prompt
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: '')
    assert f(f'{d}/en/other.md') is None   # no read log: never a deny that cannot turn into a pass


def test_shell_read_hint_names_the_read_file(tmp_path, monkeypatch):   # guard log 2026-12-21: hints named a sed script and /dev/null as the file
    from crafty.lib import guard_basetools as gb, guard_scripts as gs
    rd = [gs.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}}) or '' for c in (
        "sed -n '3,5p;9,10p' q/a.py", "sed -n '/^R/,/^E/p' q/d.sh", 'cat 2>/dev/null q/x.md', 'cat > /dev/null <<< ""', 'S=$(sed -n 1p q/d.sh)', 'S=$(cat q/x.md); echo "$S"')]
    assert 'q/a.py" offset 3 limit 3' in rd[0] and 'Grep pattern "^R"' in rd[1] and 'q/x.md"' in rd[2] and not rd[3] and not rd[4] and 'q/x.md"' in rd[5]   # a redirect, a capture: no read; a printed capture is one
    vr = [gs.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}}) or '' for c in (
        'W=D:/w; cat $W/a.py', 'W=D:/w; cd $W; cat a.py', 'for F in a b; do cat "$F"; done', 'git log --oneline origin/main..$S', "git log --format='%h..%s' -- a/../b",
        "python - <<'E'\ns=open(p).read().replace('a','b')\n" + 'x=1\n' * 9 + "open(p,'w').write(s)\nE")]
    assert 'Read file_path "D:/w/a.py"' in vr[0] and '"D:/w/a.py"' in vr[1] and 'file_path "$F"' in vr[2] and not vr[3] and 'a count or a range' in vr[4]   # $VAR set in the call: its value
    assert 'use Edit' in vr[5]   # a scripted read-replace-write: the Edit tool
    run = lambda c, mode='bypassPermissions': gs.check_base_tools({'raw': c, 'rw': '', 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'permission_mode': mode}}) or ''
    real_int = gs._int
    monkeypatch.setattr(gb, '_int', lambda k: 5400 if k == 'usage.context.bigResultTokens' else real_int(k))   # the cap follows the big-result line: 200 lines
    gd = [run(c) for c in ('cd r && git diff origin/main...HEAD;', "git show a -- '*.ts'; git status", 'git diff a...b # all')] + [run('git diff a...b', 'default')]
    assert gd[0]['rewrite'] == 'cd r && git diff origin/main...HEAD | head -n 200' and 'first 200 lines shown' in gd[0]['why']   # the last statement only: capped
    assert all('rewrite' not in x and 'note' in x for x in gd[1:])   # not last, a comment, a prompting mode: the hint alone
    nf = run('git -C r diff a...b -- x.py y.ts')   # named files: capped, no up-front hint
    assert nf['rewrite'] == 'git -C r diff a...b -- x.py y.ts | head -n 200' and 'sed -n 201,400p' in nf['why']
    assert not run('git -C r diff a...b -- x.py', 'default')   # named files outside bypass mode: untouched
    lim = [run('git diff a...b | ' + t) for t in ('head -n 50', 'tail -200', 'sed -n 1,200p', 'grep x', 'head -n 300', 'cat', 'tail -n +2', 'head -n -5')]
    assert [bool(x) for x in lim] == [False] * 4 + [True] * 4, lim   # CTX-2: a limiter counts when it keeps <= the cap's lines
    wp = run('git -C r show a -- x.py | sed -n 15,300p')   # a pipe past the cap: capped (revy 12-22: 5.6-7.1k-token results), a note outside bypass mode
    assert wp['rewrite'] == 'git -C r show a -- x.py | sed -n 15,300p | head -n 200' and 'sed -n 201,400p' in wp['why'] and not run('git diff a...b | git apply')   # a consumer pipe: untouched
    assert 'more than 200 lines' in run('git -C r diff a...b -- x.py | head -n 300', 'default')['note']
    assert not any(run('git -C r diff a...b -- x.py ' + t) for t in ('| grep x', '| head -n 50', '--stat | cat', '| sed -n 1,200p'))   # harmless pipes: none
    monkeypatch.setattr(gb, 'in_workflow', lambda hook: True)   # a workflow step: its wait slice, its sleeps within its own wait hint's bound
    wait, out = "timeout 90 bash -c 'until grep -q EXIT= \"T/tasks/b1.output\"; do sleep 2; done'", 'T/tasks/b1.output'   # guard log 12-21: 14 wait + tail denied
    wt = [run(c) for c in (f'{wait}; tail -c 300 "{out}"', f'{wait}; tail -n +1 {out}', f'tail -n 5 {out}', f'{wait}; tail -n 5 q/x.log',
                           f'{wait}; tail -n 4000 {out}', f'tail -n 5 {out} # sleep')]
    assert not wt[0] and all('base-tool read' in x for x in wt[1:])   # the whole file, no wait, another file, too many lines: Read
    sl = [run(c) for c in ('sleep 60', 'sleep 200', 'sleep 60; sleep 60')]
    assert not sl[0] and 'base-tool monitor' in sl[1] and 'base-tool monitor' in sl[2]


def test_heavy_kit_pytest_names_the_area(monkeypatch):   # guard log 12-21: 40 kit pytest runs got the product gate hint
    gd = importlib.import_module('crafty.lib.guard')
    monkeypatch.setattr(gd, 'write_log', lambda *a, **k: None)

    def deny(cmd, cwd='D:/r/app'):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': cwd})
        g.raw = g.cmd = cmd   # run() sets them
        try:
            g.check_heavy()
        except gd._Done as e:
            return str(e.out)
        return ''
    assert '--area guard-pyread' in deny('python -m pytest kitlib/tests/crafty_tests/test_guard_pyread.py -k pkg')
    assert '--area guard-read' in deny('python -m pytest crafty_tests/test_guard_read.py', 'D:/w/.kit-worktrees/k-.claude/kitlib/tests')   # the kit cwd
    assert 'memory gate' in deny('python -m pytest tests/test_orders.py')   # a product run keeps the gate hint


def test_fetch_json_read_in_the_same_call(tmp_path):   # faults 2026-12-19: curl -o an HTML page, then json.load
    from crafty.lib import guard_scripts as gs
    run = lambda cmd: gs.check_script_faults({'raw': cmd, 'rw': cmd, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}})
    get = 'curl -o j.json u; wc j.json; python -c "import json;json.load(open(\'j.json\'))"'
    assert [bool(run(get.replace(a, b))) for a, b in (('', ''), ('-o', '>'), ('curl', 'pokey.py api'), ('wc', 'kitbag.py shape'), ('-o j.json u', '-o /dev/null u; cp x j.json'),
                                                       ('-o j', '-o aj'), ('curl -o', 'wget -o'))] == [True] * 3 + [False] * 4
    kit = 'crafty.py tracker view 1 --json > j.json; python -c "import json;print(json.load(open(\'j.json\')).get(\'a\'))"'   # faults 2026-12-21: assignees are names
    assert [bool(run(kit.replace(a, b))) for a, b in (('', ''), ('--json', '-Json'), (".get('a')", '[0]'), ('--json ', ''), ('j.json;', 'j.json; kitbag.py shape j.json;'),
                                                       (".get('a'))\"", ")\"; for x in a; do echo $x; done"))] == [True] * 3 + [False] * 3   # only the code reading j.json counts


def test_truncating_write_one_liner_denied(tmp_path):
    """py-truncate: open(p,'wb').write(x) in -c / heredoc; py-anchor: s.index('<absent>'); a parse cut at t.find('<absent>')."""
    from crafty.lib import guard_scripts as gs
    bad = ["open(p,'wb').write(t.replace(a, b))", "open(os.path.join(d, 'v.py'), 'wb').write(x)", "open(p, mode='w+b').write(x)"]
    ok = ["t = open(p).read()", "with open(p, 'wb') as fh: fh.write(new)", "open(p, 'ab').write(x)", "open(p, 'rb').read()"]
    assert all('py-truncate' in (gs.py_truncating_write(c) or '') for c in bad) and not any(gs.py_truncating_write(c) for c in ok)
    sf = lambda raw: gs.check_script_faults({'raw': raw, 'hook': {'tool_name': 'Bash'}}) or ''
    assert 'py-truncate' in sf(f'python -X utf8 -c "{bad[0]}"') and 'py-truncate' in sf(f"python -X utf8 - <<'EOF'\n{bad[0]}\nEOF")
    assert 'py-truncate' not in sf(f'python -X utf8 kitlib/crafty/crafty.py wt commit -Message "guard: denies {bad[0]}"')   # a message quoting it is data
    (tmp_path / 'a.py').write_bytes(b'import os\r\n')
    assert 'CRLF' in sf(f"""cd {tmp_path.as_posix()} && python -c "p='a.py'; s=open(p,newline='').read(); s.index('os\\n')\"""")
    s, d = "s=open('a.py'%s).read()\n", str(tmp_path)
    assert 'py-anchor' in gs.py_anchor_miss(s % ",'rb'" + "s.rindex(b'z')", d)
    assert not any(gs.py_anchor_miss(s % a + b, d) for a, b in (('', "s.index('os\\n')"), ('', "open('./a.py','a'); t=open('a.py').read(); t.index('z')"), ('', "'z' in s and s.index('z')"), ('', "if 1: s.index('z')"),
                                                                (",newline='\\n'", "s.index('os\\r\\n')"), ('', '1+' * 3000 + "'z'.index('z')")))
    (tmp_path / 'i.json').write_text('{\n  "agents": [1]\n}')   # faults 2026-12-21: indented JSON, find gives -1, the parse reads its last character
    cut = "import json, sys\nt=open(sys.argv[1]).read()\n"
    assert 'gives -1' in gs.py_anchor_miss(cut + "i=t.find('{\"agents\"')\nd=json.JSONDecoder().raw_decode(t[i:])[0]", d, ['i.json'])
    assert 'gives -1' in gs.py_anchor_miss(cut + "print(json.loads(t[t.find('{\"x\"'):]))", d, ['i.json'])
    assert not any(gs.py_anchor_miss(cut + c, d, ['i.json']) for c in ("print(json.loads(t[t.find('{'):]))", "i=t.find('{\"x\"')\nif i < 0: i = 0\nd=json.loads(t[i:])",
                                                                    "i=t.find('{\"x\"')\nassert i >= 0\nd=json.loads(t[i:])", "i=t.find('{\"x\"')\nif len(sys.argv) > 2: print(json.loads(t[i:]))"))


def test_installed_package_version_read(tmp_path, monkeypatch):   # faults 12-04..12-21: playwright.__version__ x6 (py-attr)
    from crafty.lib import guard_scripts as gs
    for name, init in (('vno_x3', ''), ('vhas_x3', '__version__ = "1"\n')):
        (tmp_path / 's' / name).mkdir(parents=True)
        (tmp_path / 's' / name / '__init__.py').write_text(init)
    monkeypatch.syspath_prepend(str(tmp_path / 's'))
    ver = lambda c, raw='': (gs.py_file_read(c, str(tmp_path), raw) or {}).get('deny') or ''
    assert "m.version('vno_x3')" in ver('import vno_x3; vno_x3.__version__') and 'no __version__' in ver('from vno_x3 import __version__')
    assert ver('import vhas_x3; vhas_x3.__version__') == ver('import vno_x3; vno_x3.__version__', 'venv/bin/activate; python') == ''
    (tmp_path / 'vnd' / 'vno_x3').mkdir(parents=True)   # its own sys.path holds a copy that defines one; a try; PYTHONPATH
    (tmp_path / 'vnd' / 'vno_x3' / '__init__.py').write_text('__version__ = "2"\n')
    assert ver(f"import sys; sys.path.insert(0, {str(tmp_path / 'vnd')!r}); import vno_x3; vno_x3.__version__") == ''
    assert ver('import vno_x3\ntry:\n    vno_x3.__version__\nexcept AttributeError:\n    pass') == ver('import vno_x3; vno_x3.__version__', 'PYTHONPATH=src python -c') == ''


def test_desktop_client_without_grep_glob_tools(monkeypatch):   # the desktop Code tab has no Grep / Glob: grep and find stay allowed
    from crafty.lib import guard_basetools as gb, guard_scripts as gs
    monkeypatch.delenv('KIT_GUARD_BASETOOLS', raising=False)
    cfg = {}
    monkeypatch.setattr(gb, 'setting', lambda k, d=None: cfg.get(k, d))
    monkeypatch.setenv('CLAUDE_CODE_ENTRYPOINT', 'claude-desktop')
    assert (gs.base_mode('grep'), gs.base_mode('glob'), gs.base_mode('read')) == ('off', 'off', 'on')
    cfg['guard.baseTools.grep'] = 'on'
    assert gs.base_mode('grep') == 'on'
    monkeypatch.setenv('CLAUDE_CODE_ENTRYPOINT', 'cli')
    assert gs.base_mode('glob') == 'on'


def test_gws_download_without_output_denied():
    """gws files export / delete / alt=media without -o writes download.<ext> into the cwd: denied; -o, --help, --dry-run and quoted text pass."""
    from crafty.lib import guard as gd

    def denied(cmd):
        try:
            gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': 'D:/w'}).run()
        except gd._Done as e:
            return 'gws: add' in str(e.out)
        return False
    deny = ['gws drive files export --params x', 'gws drive files get --params \'{"fileId":"1","alt":"media"}\'', 'gws.cmd drive files export --params x']
    allow = ['gws drive files export -o D:/w/a.txt', 'gws drive files export --help', 'gws drive files delete --params y --dry-run',
             'gws drive files export --params \'{"q":"a&b"}\' -o out.txt', 'git commit -m "gws drive files export fix"']
    assert [c for c in deny if not denied(c)] == [] and [c for c in allow if denied(c)] == []


def test_open_file_skips_quoted_data_in_a_python_call():
    """rule open-file treats quoted -Patch JSON and open('x.json') inside $(...) as data; a real file argument is still caught."""
    gd = importlib.import_module('crafty.lib.guard')
    g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': '.'})
    k = "python -X utf8 'D:/k/kitlib/pokey/pokey.py' results patch -RunDir 'D:/k/qa' -Code T6 -Patch "
    p1 = k + """'{"observed":"page'\\''s POST answered; code: block.ts submit() reloads; documents-list.ts loads on sign-in"}' 2>&1 | tail -20"""
    p2 = k + '''"$(python -X utf8 -c "import sys;sys.stdout.write(open('D:/k/qa/T9/patch-T9.json',encoding='utf8').read())")" 2>&1 | tail -20'''
    p3 = p2.replace(",encoding='utf8'", '')
    for c in (p1, p2, p3):
        assert g.open_doc(c, 'Bash') is None and g.find_runs_file(c, 'Bash', '.') is None, c
    for c in ('grep -n "open(" a.py ; notes/a.md "x"', 'grep "f(" a && notes/a.md "x"'):   # an argument never spans a command separator
        assert g.find_runs_file(c, 'Bash', '.') == 'notes/a.md', c
    assert g.open_doc('. ./build.conf && make', 'Bash') is None   # a sourced config runs, it opens no app
    assert g.open_doc('x; documents-list.ts', 'Bash') == 'script' and g.find_runs_file('notes/a.md', 'Bash', '.') == 'notes/a.md'   # still caught
    assert 'git push --force' in gd.strip_data("echo a\\\\'b c' ; git push --force origin 'x'", True)   # \\ is one literal backslash
    assert 'Remove-Item' in gd.strip_data("Set-Location C:\\'Program Files' ; Remove-Item 'z'")   # ref-ok: a PowerShell command text; no backslash escape there


def test_guard_paths_and_row_counts(monkeypatch):
    """One resolve for the guard's path rules: Git Bash /d/x only on Windows; a 1ek count keeps its mantissa (5e4 = 50000); a SQL
    client with a typed password or a remote host is denied (_sql_cli), the local env, a prompt and quoted text pass."""
    gd, gl = importlib.import_module('crafty.lib.guard'), importlib.import_module('crafty.lib.guard_localenv')
    monkeypatch.setenv('KIT_GUARD_OS', 'linux')
    assert gd.resolve('/d/x', '') == gd._full('/d/x') and gd.resolve('a$b', '/') is None
    monkeypatch.setenv('KIT_GUARD_OS', 'windows')
    assert gd.drive_path('/d/x') == 'd:/x' and gd.drive_path('/d') == 'd:/'
    assert 'data.maxRows' in gl.check_large_writes({'raw': 'python -c "c.executemany(q, [(i,) for i in range(int(5e4))])"'})
    sq = lambda c: gl.check_secrets({'raw': c, 'config': {'localEnv': {'envs': {'e': {'db': {'host': 'lane'}}}}}}) or ''
    for c in ("mysql -uro -p'pw' -e 'SELECT 1'", 'MYSQL_PWD=x mysql -h 127.0.0.1', 'cd x && "C:/My SQL/mysql.exe" -h db.prod.example.com',
              'psql postgresql://u:pw@db/app', 'sqlcmd -S stage,1433 -U sa', 'timeout 30 mysqldump --host=10.1.2.3 app',
              'winpty mysql -h db.prod', 'kubectl exec -it a -- mysql -pX', 'bash -c "cd x; mysql -h db.prod"', 'mariadb-dump -h db.prod app',
              'psql "host=db.prod dbname=app"', 'PGHOST=db.prod psql', "$env:MYSQL_PWD='x'; mysql", 'mysqlsh --uri ro@db.prod:3306'):
        assert 'remote databases are queried only through' in sq(c), c
    for c in ('mysql -h 127.0.0.1 -P 3307 -u root -p', 'mysql -h lane', 'psql -h localhost -p5432 -U me', 'sqlcmd -S . -h -1',
              'git commit -m "deny mysql -h prod -px"', "git commit -F - <<'EOF'\nmysql -h db.prod\nEOF", 'sqlcmd -S .\\SQLEXPRESS -E',
              "mysql -h 127.0.0.1 -e 'SELECT@@version'", 'rg MYSQL_PWD= envy; mysql --version', 'MYSQL_PWD="" mysql -h ::1',
              'mysql --login-path=e -e "SELECT 1"', 'mysql --login-path=prod -h 127.0.0.1'):   # a local env's saved login; a typed local host wins
        assert not sq(c), c
    for c in ('mysql --login-path=prod -e "SELECT 1"', 'mysql --ho=db.prod -u ro', 'mysql --pass=x -h 127.0.0.1'):   # mysql option prefixes (KA8-sql2)
        assert sq(c), c


def test_raw_merge_on_a_held_repo_denied(monkeypatch):
    """holdMerge (a repo list) holds a raw glab mr merge and a REST merge of that repo, KIT_NO_TASK too; another repo passes."""
    import types
    gd = importlib.import_module('crafty.lib.guard')
    pg = importlib.import_module('crafty.lib.process_gates')
    monkeypatch.setattr(pg, 'mr_only', lambda cfg=None: False)
    monkeypatch.setattr(pg, 'setting', lambda k, d=None: ['web'] if k == 'holdMerge' else d)

    def why(cmd):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': ''})
        g.raw, g.cmd, g.here, g.conf = cmd, gd.strip_data(cmd), '', types.SimpleNamespace(tracker_type='none', tracker_tag='')
        g.host_clis, g.hc_exe, g.hc_noun = [{'exe': 'glab', 'noun': 'mr'}], 'glab', 'mr'
        try:
            g.check_merges()
        except gd._Done as e:
            return str(e.out)
        return ''
    for c in ('glab mr merge 12 -R grp/web', 'KIT_NO_TASK=x glab mr merge 12 -R grp/web', 'glab api -X PUT projects/grp%2Fweb/merge_requests/12/merge',
              'glab mr merge 12', 'glab api -X PUT projects/:id/merge_requests/12/merge', 'gh api -X PUT repos/{owner}/{repo}/pulls/12/merge'):   # no readable repo: held too
        assert 'holdMerge' in why(c), c
    for c in ('glab mr merge 12 -R grp/api', 'glab api projects/grp%2Fweb/merge_requests/12/merge -X GET'):
        assert why(c) == '', c


def test_client_denies_count_repeats(tmp_path):
    """guard_client.repeat_why (both guards): the 3rd same call leads with STOP; the 5th of one rule in a row alerts the coordinator."""
    outs = [guard_client.repeat_why('kit guard: x (rule r1)', 'cmd', 's1', 'a1', str(tmp_path)) for _ in range(5)]
    assert not outs[1][0].startswith('kit guard STOP') and outs[2][0].startswith('kit guard STOP') and not outs[3][1] and 'rule r1' in outs[4][1]


def test_live_writes_keep_bash_escaped_quotes_whole():
    """check_live_writes reads a '\\'' escape as part of one quoted word; a real redirect into the live clone is denied."""
    gd = importlib.import_module('crafty.lib.guard')

    def denied(cmd, cwd):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': cwd})
        g.raw = cmd
        try:
            g.check_live_writes()
        except gd._Done:
            return True
        return False
    live = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}}).live
    if not live:
        pytest.skip('no live clone above this kit')
    patch = ("python -X utf8 kitlib/pokey/pokey.py results patch -Code T6 -Patch "
             "'{\"observed\":\"site 89'\\''s files; /about loads /media/<file>.jpg; shows '\\''not loaded'\\''\"}'")
    assert not denied(patch, live)   # '\'' keeps the quoted note one word
    assert denied('echo x > notes/zz-probe.md', live)
    assert denied("printf %s $'\\'\\'' > notes/zz-probe.md; echo 'done ok'", live)   # an ANSI-C $'..' quote ends there: the write is real


