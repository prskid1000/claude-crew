"""kitlib/_kit shared core: config layers, paths, state io, kitlog, the CLI flag parser.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area config. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os, re, time
import os.path as osp
from typing import Literal

import pytest

from _kit import cli, config, jsonio, locks, log, paths, private_files


def test_merge_named_lists_and_locks(kit_env, tmp_path):
    org = {'a': {'x': 1, 'y': 2}, 'repos': [{'name': 'r1', 'ci': 'gl'}], 'tracker': {'owner': 'o'}, '_locks': {'a.x': 'org says'}}
    os.makedirs(tmp_path / 'org')
    (tmp_path / 'org' / 'kit.org.json').write_text(json.dumps(org), encoding='utf-8')
    (tmp_path / '.claude' / 'skills' / 'crafty' / 'kit.local.json').write_text(json.dumps({'a': {'x': 9, 'z': 3}, 'repos': [{'name': 'r1', 'dir': 'd'}, {'name': 'r2'}]}), encoding='utf-8')
    config.reload()
    assert config.setting('a.x') == 1 and config.setting('a.z') == 3 and config.setting('a.y') == 2   # org lock wins, rest merges
    assert config.value('repos') == [{'name': 'r1', 'ci': 'gl', 'dir': 'd'}, {'name': 'r2'}]
    assert config.setting('tracker.owner', 'none') == 'none'   # person-keyed: never from the org layer
    assert config.setting('missing.key', 5) == 5 and config.conf().tracker_type == 'none'


def test_config_accessors_over_layers(kit_env, tmp_path, monkeypatch):
    os.makedirs(tmp_path / 'org')
    co = str(tmp_path / 'web')
    (tmp_path / 'org' / 'kit.org.json').write_text(json.dumps({'repos': [{'name': 'web', 'aliases': ['front'], 'checkout': co}],
                                                               'tracker': {'type': 'Jira'}}), encoding='utf-8')
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'repos': [{'name': 'api', 'checkout': str(tmp_path / 'backend')}, {'name': 'front'}], 'repoAliases': {'ui': 'web'}, 'kitBranch': 'trunk', 'reports': {'type': 'HTML'}}))
    config.reload()
    assert [r['name'] for r in config.repos()] == ['web', 'api', 'front'] and config.repo_row('FRONT')['name'] == 'front'   # a name beats an alias
    assert config.repo_row('ui')['name'] == 'web' and config.repo_row(osp.join(co, 'src', 'a.js'))['name'] == 'web' and config.repo_row(co + '2') is None
    assert config.repo_row('') is None and config.repo_row('nope') is None and config.repo_row('Backend')['name'] == 'api'   # a checkout folder's name
    assert config.kit_branch() == 'trunk' and config.tracker_type() == 'jira' and config.report_type() == 'html' == config.conf().report_type
    monkeypatch.setenv('KIT_TRACKER_TYPE', 'Linear')
    assert config.tracker_type() == 'linear' and config.claude_project_dir() == config.conf().claude_project_dir
    assert config.example()['_manifest'] == config.manifest() and 'devy' in config.manifest()['agents']
    import re
    assert re.match(config.crew_rx(), 'Devy-B-168') and not re.match(config.crew_rx(), 'devyani') and not re.match(config.crew_rx(), 'standing rule x')
    assert re.match(config.crew_rx(rule=True), 'standing rule x') and config.example(str(tmp_path / 'none')) == {}


def test_setting_empty_values_give_default(kit_env):
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'s': '', 'l': [], 'z': 0, 'f': False}))
    config.reload()
    assert config.setting('s', 'd') == 'd' and config.setting('l', ['d']) == ['d'] and config.setting('z', 7) == 0 and config.setting('f', True) is False


def test_map_setting_merges_over_kit_default(kit_env):
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'budget': {'prices': {'fable-5-2': [8, 40, 0.2, 10], 'opus-5-5': [5, 25, 0.5, 6]}}}))
    config.reload()
    kit = {'opus-5-5': [4, 20, 0.2, 5], 'haiku-5-5': [0.1, 0.5, 0.01, 0.125]}
    assert config.setting('budget.prices', kit) == {'opus-5-5': [5, 25, 0.5, 6], 'haiku-5-5': [0.1, 0.5, 0.01, 0.125], 'fable-5-2': [8, 40, 0.2, 10]}
    assert kit == {'opus-5-5': [4, 20, 0.2, 5], 'haiku-5-5': [0.1, 0.5, 0.01, 0.125]}   # the caller's default is not changed
    assert config.setting('budget.none', kit) == kit and config.setting('budget.prices') == {'fable-5-2': [8, 40, 0.2, 10], 'opus-5-5': [5, 25, 0.5, 6]}
    from bossy.lib import usage
    old, usage._PRICES[0] = usage._PRICES[0], kit
    try:   # the kit's haiku price stays under a machine layer that names only fable + opus; a local model costs 0
        assert usage.usage_cost_split([1e6, 0, 0, 0, 0], 'claude-haiku-5-5') == [0.1, 0, 0, 0]
        assert usage.usage_cost_split([1e6, 1e6, 0, 0, 0], 'local/qwen3') == [0.0, 0.0, 0.0, 0.0]
    finally:
        usage._PRICES[0] = old


def test_deploy_trigger_target_key_beats_global(kit_env):
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'deploy': {'trigger': 'ask', 'triggers': {'py': 'auto', 'mc-prod': 'auto', 'svc': 'auto'}},
                             'repos': [{'name': 'svc', 'deploys': [{'target': 'solo'}, {'target': 'shared'}]},
                                       {'name': 'web', 'deploys': [{'target': 'rm-staging'}, {'target': 'shared'}]}]}))
    config.reload()
    got = {t: config.deploy_trigger(t) for t in ('py-staging', 'mc-prod', 'solo', 'shared', 'rm-staging', 'mc-staging')}
    assert got == {'py-staging': 'auto', 'mc-prod': 'auto', 'solo': 'auto', 'shared': 'ask', 'rm-staging': 'ask', 'mc-staging': 'ask'}, got


def test_step_leaf_keys_read_old_names_locks_and_pins(kit_env, monkeypatch, tmp_path, kitbag):
    from _kit import steps
    kb, lay = kitbag, tmp_path / 'layer.json'

    def migrated(layer):   # kitbag.py migrate: an old name -> its leaf; an aliasMap / several leaves -> each leaf's mapped value
        lay.write_text(json.dumps(layer), encoding='utf-8')
        return kb.rename_keys(str(lay)), json.loads(lay.read_text(encoding='utf-8'))
    moved, got = migrated({'docs': {'testingDocs': 'ai', 'diagram': 'x'}, 'steps': {'docs': {'goals': 'on'}}})
    assert got == {'docs': {'diagram': 'x'}, 'steps': {'docs': {'goals': 'on', 'testing-doc': 'off'}}} and moved[0][0] == 'docs.testingDocs', got
    assert migrated({'docs': {'testingDocs': 'none'}})[1] == {'steps': {'docs': {'testing-doc': 'off', 'testing-ai': 'off', 'goals': 'off'}}}
    tags = {'naming': {'tags': {'kind': ['feature', 'bug'], 'repo': {'api-code': 'api'}}}}
    assert migrated(tags) == ([], tags)   # an old name that also holds data (a tag list, a repo map): never moved
    (tmp_path / 'kitlib' / 'bossy').mkdir(parents=True, exist_ok=True)   # a family row (one *, kinds {default: [names]}): one leaf per name
    (tmp_path / 'kitlib' / 'bossy' / 'steps.registry.json').write_text(json.dumps({'steps': {'docs.*.code': {'kinds': {'none': ['task'], 'block': ['spec']}, 'class': 'a'}}}), encoding='utf-8')
    assert steps.registry(str(tmp_path)) == {'docs.task.code': {'class': 'a', 'default': 'none'}, 'docs.spec.code': {'class': 'a', 'default': 'block'}}
    cat = kb.plugin('settings').catalog(osp.dirname(osp.dirname(osp.dirname(osp.abspath(steps.__file__)))))   # the code's own kit: the settings catalog lists the leaves, never the family key
    assert cat['docs.spec.code']['default'] == 'block' and 'docs.*.code' not in cat
    from bossy.lib import launch as usage   # a legacy launch arg is a run pin: class b off needs args.stepsDecision
    w, wd = usage.workflow_steps({'verify': False}, 'testy.js'), usage.workflow_steps({'verify': False, 'stepsDecision': 'd1'}, 'testy.js')
    assert w['refused'] and w['_']['steps.test.verify'] == 'on' and wd['_']['steps.test.verify'] == 'off', (w, wd)
    reg = {'steps.dev.local': {'alias': 'steps.policy.precheck.LOOP', 'class': 'b', 'default': 'block', 'modes': ['block', 'warn', 'off']},
           'steps.dev.reviewPerson': {'alias': 'steps.buildy.flow', 'aliasMap': {'has:review:person': 'on', '*': 'off'}, 'class': 'a', 'default': 'off', 'modes': ['on', 'off']}}
    org = {'steps': {'policy': {'precheck': {'LOOP': 'off'}}, 'buildy': {'flow': ['code', 'review', 'review:person']}}, '_locks': {'steps.policy.precheck.LOOP': 'org'}}
    r = lambda k, m=None, run=None: steps.resolve(k, reg, m or {}, {'org': org, 'run': run})
    assert r('steps.dev.local')['value'] == 'off' and r('steps.dev.reviewPerson')['value'] == 'on'   # an org layer keeps the old names
    assert r('steps.dev.local', {'steps': {'dev': {'local': 'block'}}})['value'] == 'off'   # a lock on the old name holds the new key
    assert r('steps.dev.reviewPerson', run={'steps': {'steps.dev.reviewPerson': 'off'}})['value'] == 'off'   # class a: a run pin
    pin = steps.resolve('steps.dev.local', reg, {}, {'run': {'steps': {'steps.dev.local': 'off'}}})
    assert pin['refused'] and pin['value'] == 'block'   # class b: a launch arg without its decision never turns it off
    monkeypatch.setattr(steps, 'registry', lambda kit=None: reg)
    assert steps.step_gate('steps.dev.local', cfg={}) == 'block' and steps.step_gate('steps.dev.reviewPerson', cfg={}) == 'off'
    assert not steps.step_on('steps.no.such', cfg={}) and steps.step_on('steps.dev.local', cfg={'steps': {'dev': {'local': 'warn'}}})
    assert steps.off_under('steps.dev.', cfg={'steps': {'dev': {'reviewPerson': 'off'}}}) == ('reviewPerson',)   # a family's skipped leaves
    assert migrated({'steps': {'buildy': {'flow': ['code', 'review:person']}, 'policy': {'precheck': {'LOOP': 'off'}}}})[1] == \
        {'steps': {'dev': {'local': 'off', 'reviewPerson': 'on'}}}
    monkeypatch.setattr(steps, 'registry', lambda kit=None: {'steps.dev.merge': {'alias': 'steps.buildy.merge', 'class': 'b', 'default': 'auto', 'modes': ['mr-only', 'auto']}})
    from crafty.lib.process_gates import merge_held   # the one hold check (devtools merge, host merge, /buildy CONFIG holdMerge)
    assert [merge_held('grp/web', c) for c in ({'holdMerge': ['web']}, {'holdMerge': 'api'}, {'holdMerge': True}, {'steps': {'buildy': {'merge': 'mr-only'}}}, {})] == [True, False, True, True, False]
    one = lambda v, **k: {'repos': [{'name': 'web', 'aliases': ['w']}], 'steps': {'byRepo': {'w': {'steps.dev.merge': v}}, **k}}
    assert merge_held('grp/web', one('mr-only')) and not merge_held('grp/api', one('mr-only'))   # one repo's own value, by its alias
    for k in ('Web', 'site'):   # as typed: another case, a repoAliases name
        assert merge_held('grp/web', {'repos': [{'name': 'web'}], 'repoAliases': {'site': 'web'}, 'steps': {'byRepo': {k: {'steps.dev.merge': 'mr-only'}}}}), k
    assert merge_held('grp/web', one('auto', dev={'merge': 'mr-only'}))   # a repo's 'auto' never lifts the general hold
    (tmp_path / 'org').mkdir(exist_ok=True)   # an org lock on the old name holds a passed config's new key too (devtools merge route)
    (tmp_path / 'org' / 'kit.org.json').write_text(json.dumps({'steps': {'buildy': {'merge': 'mr-only'}}, '_locks': {'steps.buildy.merge': 'org'}}), encoding='utf-8')
    assert merge_held('grp/web', {'steps': {'dev': {'merge': 'auto'}}})


def test_as_list_host_group_and_none_safe_reads(kit_env, monkeypatch):
    from _kit import leases, params, tracker
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write(json.dumps({'trackerRepos': 'one-repo', 'protectedBranches': [], 'worktreeRoots': ['W1'], 'gitHostGroup': 'grp', 'docs': {'testingDocs': 'human'}}))
    config.reload()
    from crafty.lib import process_gates
    from pokey.lib import common
    from _kit.steps import off_under
    assert [d['key'] for d in process_gates.process_docs()] == [d['key'] for d in common.process_docs()] == ['testing-doc', 'spec']   # human: no AI doc
    assert [off_under('steps.docs.', cfg={'docs': {'testingDocs': v}}) for v in ('both', 'ai', 'odd', None, 'none')] == [(), ('testing-doc',), (), (), ('testing-doc', 'testing-ai', 'goals')]   # the legacy key: an alias
    assert off_under('steps.docs.', cfg={'steps': {'docs': {'testing-doc': 'off', 'testing-ai': 'off'}}}) == ('testing-doc', 'testing-ai')   # each docs step switched on its own
    assert off_under('steps.docs.', cfg={'docs': {'testingDocs': 'ai'}, 'steps': {'docs': {'testing-doc': 'on', 'goals': 'off'}}}) == ('goals',)   # the step key beats the alias
    from pokey.lib import prepare
    eff0, config.effective = config.effective, lambda *a: {'steps': {'docs': {'testing-doc': 'off', 'testing-ai': 'off'}}}
    try:
        assert [d['key'] for d in common.process_docs()] == ['spec'] and prepare.guide_doc_spec() is None   # no required doc: testy's guide is the task text
        from crafty.lib.tracker_verb import task_data   # a doc link set by hand still renders when its step is off
        assert 'https://d/t' in [d['url'] for d in task_data({'docs': {'spec': 'https://d/s', 'testing-doc': 'https://d/t'}})['docs']]
    finally:
        config.effective = eff0
    assert config.as_list('trackerRepos') == ['one-repo'] and config.as_list('protectedBranches', ['d']) == ['d'] and config.as_list('nope') == []
    c = config.conf()   # @(Get-KitValue ...): a str stays one item, [] gives the default
    assert c.tracker_repos == ['one-repo'] and c.protected_branches == [] and 'W1' in c.worktree_roots
    assert c.git_host_group == 'grp' and not hasattr(c, 'gitlab_group')
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        fh.write('[1, 2]')   # a config that is not an object reads as {}
    config.reload()
    assert config.effective() == {} and config.value('x', 3) == 3
    f = tracker.hook('no_such_hook')   # format_doc is ported (crafty.lib.process_gates): an unknown name is the falsy stub
    with pytest.raises(NotImplementedError, match='no_such_hook'):
        f('bug-section', {})
    assert tracker.hook('format_doc')
    assert not f and tracker.hook('new_name')('desc', '', str(kit_env)) and tracker.hook('bug_name')('x') == '[Bug] x'   # ported Format-KitBugName
    assert params._dt('not a time') is None and params._days(params.now(), None) == float('inf')
    assert leases._minutes(leases._now(), leases._dt('garbage')) == float('inf')
    assert params.rec({'how': 'quantile', 'min': 0, 'k': 1.5, 'q': 0.95, 'up': 0.25}, [], 10, params.now()) is None   # min 0, no values


def test_split_list():
    assert config.split_list(['a,b c', "'x y',\"z\""]) == ['a', 'b', 'c', 'x y', 'z']
    assert config.to_list(('a', None, ''), drop_blank=True) == ['a'] and config.to_list('', drop_blank=True) == [] and config.to_list('') == ['']


def test_dig_bird_name_loads_or_text(kit_env):
    """The shared helpers that replaced per-module copies (naming lint NAME-DUP-HELPER)."""
    from _kit.config import bird_name, cfg_at, dig
    from _kit.jsonio import loads_or_text
    assert dig({'a': {'b': 1}}, 'a', 'b') == 1 and dig({'a': 1}, 'a', 'b') is None and dig(None, 'a') is None and dig({'x': 3}) == {'x': 3}
    assert cfg_at({'a': {'b': [2]}}, 'a.b') == [2]
    assert bird_name(1) == 'Falcon' and bird_name(0) == 'Bird0' and bird_name(99) == 'Bird99'
    assert loads_or_text('{"a": 1}') == {'a': 1} and loads_or_text('plain') == 'plain' and loads_or_text('2') == 2


def test_uniq_keeps_first_seen():
    """First-seen order; ci folds string case; an unhashable item (a dict) is compared by ==."""
    assert config.uniq(['b', 'a', 'b', 'A']) == ['b', 'a', 'A'] and config.uniq(['b', 'a', 'B', 'A'], ci=True) == ['b', 'a']
    assert config.uniq([{'k': 1}, 'x', {'k': 1}, {'k': 2}]) == [{'k': 1}, 'x', {'k': 2}]


def test_paths_and_runtime(kit_env, monkeypatch):
    assert paths.kit_path('tasks').startswith(osp.join(kit_env, '.state'))
    assert paths.kit_path('runtime') == osp.join(kit_env, '.runtime')
    monkeypatch.setenv('CLAUDE_RUNTIME', '.claude/rt')   # '<kit name>/..': from the workspace
    assert paths.runtime_dir() == osp.normpath(osp.join(osp.dirname(kit_env), '.claude', 'rt'))
    unknown = 'no-such-' + 'name'
    with pytest.raises(KeyError):
        paths.kit_path(unknown)
    assert paths.slug('Hello World/x') == 'hello-world-x' and paths.kit_stamp('day', __import__('datetime').datetime(2026, 1, 2, tzinfo=__import__('datetime').timezone.utc)) == '20260102'


def test_state_roundtrip_and_lock(kit_env):
    f = osp.join(kit_env, '.state', 's.json')
    first = jsonio.write_state(f, {'k': 1})
    s = jsonio.read_state(f)
    assert s['k'] == 1 and s['schemaVersion'] == 1 and s['holder']['pid'] == os.getpid()
    os.utime(f, (1, 1))
    assert jsonio.write_state(f, dict(jsonio.read_state(f), updated='later'))['updated'] == first['updated'] and os.stat(f).st_mtime == 1
    assert jsonio.write_state(f, {'k': 2})['k'] == 2 and jsonio.read_state(f)['k'] == 2 and os.stat(f).st_mtime > 1
    with locks.locked(f):
        assert locks.lock_held(f) is True
    assert locks.lock_held(f) is False
    x = jsonio.update_task_index('T-1', lambda x: x.update(track={'mrs': ['r!1']}))
    assert x['track'] == {'mrs': ['r!1']} and x['docs'] == {} and jsonio.read_state(paths.task_file('T-1'))['task'] == 'T-1'
    with pytest.raises(ValueError):
        jsonio.update_task_index('-Task', lambda x: None)


def test_mask_hides_a_value_by_its_name_and_keeps_the_rest():
    v = 'Zq7made-up'
    for form in ('PGPASSWORD=~ psql', 'MYSQL_PWD=~ mysql', 'AWS_SECRET_ACCESS_KEY=~ x', "$env:DB_PASSWORD = '~'", 'DB_PASSWORD=a,~ x', "os.environ['DB_PASSWORD'] = '~'",
                 'tool --password ~ -x', 'tool -Password ~', 'tool --db-password "a ~"', 'tool --api-key ~', 'mysql -uroot -p~ shop', "mysql -u root -p '~' shop",
                 'sshpass -p ~ ssh h', 'tool -u bob:~ x', 'tool --user "bob:a ~" x', 'redis://:~@host/0', 'https://bob:a/~@host/x', 'curl -H "Authorization: Bearer ~"',
                 'db_password: ~', '{"newPassword":"~"}', r'{\"db_password\": \"~ b\"}', 'clientSecret: ~', 'password=[redacted] DB_PASSWORD=~', 'tool --auth ~', '_auth=~', 'API_TOKENS: ~', 'credentials=~', 'auth_check: PGPASSWORD=~', 'tool -u bob@x.com:~ x', 'tool -u bob+x:~', 'tool -u "$U":~', 'tool -u bob:/~', 'docker exec app tool -u bob:~ h', 'docker compose exec -T tool -u bob:~ h', 'tool -u bob://~ h',
                 'mysql -uroot -p/~', 'mysql -e "' + 'x' * 2100 + '" -p~', 'tool --password -~', 'tool --password ./~', 'tool --password            ~', 'x //bob:~@h/x',
                 'https://bob:p@~@h/x', 'crafty.py env set -File .env -Key COLOR -Value ~', 'crafty.py env set -Value "a ~" -Key COLOR', 'crafty.py env set -Key COLOR -v:~', 'env set -Key COLOR "-Value:~"', "env set -Key COLOR '-Value' ~", 'env set -Key COLOR -Value a\\;~',
                 'crafty.py env set -Key COLOR -Value a ~ -File .env', r'{\"command\": \"env set -Key COLOR -Value \\\"a ~\\\"\"}', 'PRIVATE_KEY=" ' + 'x' * 600 + ' ~"', 'tool -uubuntu:~ h',
                 'mysql -port-~', 'curl -H "Cookie: sid=1; b=~" h', '{"Cookie":"sid=~"}', 'Set-Cookie: a=~; Path=/', 'git push x; curl -u bob:~ h', 'curl https://git.h/sort -u bob:~',
                 "login('bob', '~')", "fill('#password', '~')", "type(page, 'password', '~')",
                 "page.locator('#password').fill('~')", r'fill(\"#pw\", \"~\")', "fill('input[name=\"password\"]', '~')", 'By.id("password")).sendKeys("~")', "locator('#password').nth(0).fill('~')", 'Cookie: a=1; b="~"',
                 "curl -G -d 'sort asc' -u bob:~ h", 'git push -u bob:~', 'sort <(curl -u bob:~ h)', "curl -H 'X: git push now' -u bob:~ h", 'env set COLOR -Val ~', 'env set A \\\n -Value ~', 'env set A \\\r\n -Value ~'):
        said = log.mask(form.replace('~', v))
        assert v not in said and '[redacted]' in said, form
    assert log.mask('DB_PASSWORD=x psql -h h') == 'DB_PASSWORD=[redacted] psql -h h' and log.mask({'db_pwd': v, 'auth': v}) == {'db_pwd': '[redacted]', 'auth': '[redacted]'}
    assert log.mask(['tool', '--password', v, '-x', '--no-password', 'a']) == ['tool', '--password', '[redacted]', '-x', '--no-password', 'a']
    assert not [x for x in ('password=>madeup', "'token'=>madeup", 'password' + ' ' * 9 + '=>madeup', 'password\n=>madeup', 'password=>=madeup', 'password=>~madeup', 'password\n=>"a"madeup', "token \n=>'a'madeup", 'auth=>--password madeup', 'client_secret=>--password madeup', '{"client_secret":"use madeup then crafty.py env set -Key A -Value x"}', "DB_PASSWORD='use madeup then env set -Key A -Value x'", 'curl -u "bob:use madeup then env set -Key A -Value x" h',
                         'tool --token "use madeup then env set -Key A -Value x"', "PRIVATE_KEY='a\nmadeup\nenv set -Key A -Value x'", 'set PASS=root&&mysql -uroot -pmadeup db', '["--password","mysql"] -pmadeup', 'curl -u localhost:71935madeup h', 'curl -ubud:/madeup h', "rg 'password => ' a; DB_PASSWORD='madeup' x", "curl -u 'bob:madeup' h | rg 'auth=>' a",
                         "curl -H Cookie:a=1 -u 'bob:madeup' h", "Cookie: a=1; client_secret='madeup'", "Cookie: a=1 mysql -p'madeup'", 'Cookie: a=1; passphrase="madeup"}', "login('bob', 'b1 client_secret=\"madeup\"')", 'Cookie: a="madeup", b="madeup"') if 'madeup' in log.mask(x)]   # a plain word too
    assert log.mask('{"Cookie":"sid=abc==","Host":"h1"}') == '{"Cookie":"[redacted]","Host":"h1"}'
    for each in (log.mask, log.redact):   # log lines, kept evidence
        assert [each(['--password', x + v])[1] for x in (';', '<', '\n')] == ['[redacted]'] * 3
        assert each(['--password', v, '--auth', 'basic', '-token', 'true']) == ['--password', '[redacted]', '--auth', 'basic', '-token', 'true']
        assert each(['crafty.py', 'env', 'set', '-Key', 'C', '-Value', v])[-1] == '[redacted]'
    assert log.mask({'key': f'tool --password {v} --run'}) == {'key': 'tool --password [redacted] --run'}
    for given in (['-Value', v], ['-Value', 'a', v], ['-v:' + v], ['-Value', '-' + v], ['-Value', '-f=' + v], ['-Value', '--file', v], ['-Value', '-k:a\n' + v], [v], ['-Vlaue=' + v], ['-Value', '-key', v], ['-Value', '-key:' + v], ['-Key', 'COLOR=' + v], ['-Key:COLOR=' + v], ['-Key', 'COLOR:' + v]):   # the calls line of the verb itself
        said = cli.call_args(cli.safe_tokens(private_files.env_, ['set', '-Key', 'COLOR', *given, '-File', '.env']))
        assert v not in said and said.startswith('set -Key COLOR ') and said.endswith('-File .env'), said
    for given in ("'-Value:a;~'", "-Value 'it'\\'' ~'", "-Value 'it''s;~'", '-Value a --file ~', '-Value a -f=~', '-Value $\'a;~\'', '-Value a" ~"', '-Value a\\ -b~', '-Value -key ~', '-Value\n~', '-Vlaue=~', '~', '`\n -Value ~', '\\\n -Value ~', '"-Value:a -b ~"'):   # env set: any other word than its known options
        for form in ('env set -File .env -Key COLOR GIVEN', "crafty.py env set GIVEN -File 'D:/R&D/.env' -Key COLOR", 'crafty.py env -Do set -Key COLOR GIVEN', "crafty.py env 'set' -Key COLOR GIVEN", 'crafty.py env -Key COLOR GIVEN set'):
            said = log.mask(form.replace('GIVEN', given.replace('~', v)))
            assert v not in said and '[redacted]' in said and log.mask(said) == said, (form, given)
    for form in ('env set -File .env COLOR=~', 'crafty.py env set -File .env COLOR ~', 'env set -File .env -Key COLOR:~', 'env set -File .env -Key "COLOR=~"', 'crafty.py env set -File D:/R&D/.env -Key C -Value ~', 'crafty.py env set -Key COLOR; -Value ~',
                 '["crafty.py", "env", "-Do", "set", "-Key", "C", "-Value", "~"]', 'crafty.py env set -File ' + 'x/' * 400 + '.env -Key C -Value ~'):
        assert v not in log.mask(form.replace('~', v)), form
    assert v not in log.mask(f'["env","set","-Key","COLOR","-Value","{v}"]')
    assert log.mask('env set -Key COLOR -Value x -File .env') == 'env set -Key COLOR -Value [redacted]'
    for same in ('env show -File .env -Key COLOR', 'crafty.py env show -File .env -Key COLOR && ls', 'env set -File .env -Key COLOR -FromStore a-b && ls -la', 'bash -c "env set -File .env -Key COLOR -FromFile b.env"; ls', 'the env set by the hook is read once',
                 'source .env\nset -euo pipefail\ncurl -k https://h/x', "rg 'env set' kitlib | grep -v tests", 'env set -File D:/x/.env -Key COLOR -FromStore a-b', 'tokens: 1200', 'max_tokens=5 token usage', '--max-tokens 1200', 'tokens: 812k/1M', 'tokens: {used}', 'test_token: 3 passed', 'should_hide_token: 12ms', 'token_in=1200 token_out=300', 'tokens=812k->900k', 'tokens=high', 'auth=ok',
                 'docker exec mysql mkdir -p data', 'docker run mysql -p 127.0.0.1:3306:3306', 'pytest tests/mysql -p no:cacheprovider', 'mysql -p shop', 'mysql -port 3307',
                 'tool -u redis://localhost:6379/0', 'tool -u https://h/x', 'token_sha=7d3ff5b', 'secret_findings: 3', 'tool --token\nnext line', 'tokenizer=cl100k', 'secrets: see the vault', '--auth basic', '"cache_read_input_tokens": 1200', 'author: Bob', 'auth check',
                 'auth: ok', 'gh auth status', 'tests/test_secret.py::test_token PASSED', 'test_db_password: PASSED', 'TestSecret::test_x', 'lib/secret_store.py:12: x',
                 'sha 7d3ff5bdd0aa11bb22cc33dd44ee55ff66778899', 'OLDPWD=/d/x', 'SECRET_FILE=/run/x', 'docker run --name mysql -p 3306:3306 -u 10:10 x',
                 'mkdir -p a/b', 'python -u D:/x/y.py', 'git -C D:/x push -u origin a:b', 'tool -menu a:b', '["password","email"]', '["--password","--run"]', 'the cookie: see the header', 'mysql -port 3307 x', 'date -u +%H:%M:%S', 'http://localhost:3000/@scope/pkg',
                 "fill('#user', 'bob')", "login('bob', '/home2')", "login('bob', 'step 2')","type(page, 'name', 'bob')", "locator('#password').click()",
                 'With the env set, run docker compose -f x.yml up and check the page', 'env set in .env, then pytest -k smoke passes', 'crafty env files: use cp -f a b, then the rest'):
        assert log.mask(same) == same


def test_mask_hides_a_password_after_a_short_name_in_a_sentence_and_in_a_form_record():
    v = 'Zq7made-up'
    for form in ('pw: ~', 'DB_PASS=~ x', 'dbPass: ~', 'tool --pass ~ -x', "--pw '~'", 'the password is ~', 'the password is: `~`', 'password ~ works', 'pass = "a\\"~"', 'pw=madeup1,~',
                 'password => ~', "'password' => '~'", 'pw=>"a ~"', 'token => `~`', '["--password","~"]', "['tool', '--pass', '~']", r'[\"--api-key\", \"~\"]',
                 'curl -su bob:~ h', 'curl -sSu "bob:a ~" h', "curl 'h?a=1&b=2' -ku 'bob:~'", 'curl -s \\\n -su bob:~ h', 'curl -su bob:$(env set -Value ~) h', 'curl -su bob:"~" h', r'curl -su \"bob:~\" h', r'curl -su "bob:Zq7\"~" h', 'pw: Zq7"~', "--pass Zq7'~", 'pw: up9(~', 'pw: up9(~)', 'password => ~(', '--pass up9(~', 'password is up9(~', r'"echo \u0027pw: ~\u0027"', '\x1b[32mpw: ~', "curl -F 'f=@a.png;type=image/png' -su bob:~ h", 'curl -su :~ h', "'password'            => '~'", '**pw:** ~', '`password` is ~', '{"name":"Password (min 8)","value":"~"}', r'curl -su bob:Pa\&~ h', '["--password",\n  "~"]', r'{"args": "[\"--pass\",\n  \"~\"]"}', "curl -H 'Content-Type: a/b; charset=utf-8' -su bob:~ h", r'curl -su DOM\bob:~ h', 'curl -s `\r\n -su bob:~ h',
                 json.dumps({'fields': [{'value': '~', 'name': 'password'}]}, indent=2), '{"name":"Password (required)","value":"~"}', '{"name":"password","rules":{"min":8},"value":"~"}',
                 '{"name":"password","value":"~"}', '{"value": "a\\"~", "type": "text", "label": "New password *"}', r'{\"name\":\"DB_PASSWORD\",\"value\":\"~\"}', "{name: 'password', value: '~'}",
                 '{"selector":"input[name=\\"password\\"]","value":"~"}', '{"name":"password","value":"a, ~'):
        for each in (log.mask, log.redact):
            said = each(form.replace('~', v))
            assert v not in said and '[redacted]' in said and each(said) == said, (form, said)
            for text in (json.dumps({'cmd': 'x\n' + form.replace('~', v)}), json.dumps({'cmd': 'x\t' + form.replace('~', v)})):   # a log line in a log line
                assert v not in each(text), text
        assert v not in each('{"name":"Password:","value":"~"}'.replace('~', v))
        for form in ('pw: Welcome.1!', 'pw: abc123!', '--pass John.2024!', 'password is P@ssw0rd.1', 'password => $ecret#12', 'pw: #Winter24!', '{"name":"password","value":"~Winter24!"}'):
            assert '[redacted]' in each(form.replace('=>', 'is')), form
    for each in (log.mask, log.redact):
        for n in ('password', 'Password field', '#password', 'DB_PASSWORD', 'pass'):
            for x in (v, ';' + v, 'made up', ')&' + v):
                assert each({'fields': [{'value': x, 'name': n}]}) == {'fields': [{'value': '[redacted]', 'name': n}]}, (n, x)
        assert v not in str(each({'Key': 'DB_PASSWORD', 'Value': v})) and v not in each('{"name":"password","value":"' + 'x ' * 2100 + v + '"}')
        for form in ('pass: ~!', 'the password is ~!.', 'password => ~!', 'password ~!', 'password is Up!~', 'password Up#~', 'the password is Ab~', 'password => Ab~'):
            assert '20931' not in each(form.replace('~', 'Madeup20931')), form
        for x in (['tool', '--pass', v], ['tool', '--pw', v], {'pw': v}, {'dbPass': v}, {'name': 'DB_PASS', 'value': v}, {'name': 'userPass', 'value': v}):
            assert v not in str(each(x)), x
        for same in ({'name': 'pass', 'value': 12}, {'name': 'pass', 'value': '12 of 14'}, {'name': 'input_tokens', 'value': 1200}, {'name': 'email', 'value': 'bob'}, {'label': 'Forgot password', 'value': True}, {'name': 'password', 'value': ''}, {'name': 'SECRET_FILE', 'value': '/run/x'}):
            assert each(same) == same
    for same in ('U21 PASS test_x1', 'pass: 12/12', 'pass=3 fail=0', 'pass: T3-login', 'bypass=Zq7made-up', 'compass: Zq7made-up', 'the password is wrong', 'password field #pw1 is empty',
                 '["--password","--run2"]', 'pw = page.locator("#pw1")', 'the token is 7d3ff5bdd0aa', 'pass --set essential1', 'password $DB_PW1', 'pass=$PASS1', 'curl -s h:80/a1', 'tar -xzu a:b1', 'curl -fsu https://h/x',
                 '{"name":"email","value":"bob1"},{"name":"password","type":"x"}', '--no-pass Zq7made-up', 'the token `run_x a1 --B c`', 'pwd 2>&1|tail', "pass: 'all 12 of the tests are green!'", 'token Row9table12', 'pass: 3,Alpha,Beta!', 'pass: TC_T3-12-login-works', 'curl h && docker run -itu 1000:1000 img', 'pw: v1.40.0-beta', 'pw: 1280x720', 'pw: D:/a1/b', 'pw: 2026-12-24T10:00', 'pass: repo!123', 'pass: total=Row12', '--pass -Xabc1 y', 'pw: .env.local1', 'pw: ./a1/b', 'pass: Report1.MD', '--- PASS: TestSha256Sum (0.00s)', 'pass: Test1_should_X', 'pass: kit_tests.py::Test1a', 'run pw tests/a1/b', 'pw chromium-1200', 'password step2 of 3'):
        assert log.mask(same) == same
    assert log.mask('token => token.id1').endswith(' token.id1') and log.mask("rg 'password => ' a1b2c3!").endswith("' a1b2c3!")


def test_every_mask_pattern_compiles():
    """They compile at their first use, and write_log hides a failure: a broken one shows here."""
    from _kit import log
    rx = [x for x in vars(log).values() if isinstance(x, log._Rx)] + [r[0] for r in log._MASKS + log._LATE]
    assert len(rx) > 30 and all(x.pattern for x in rx)


def test_mask_time_grows_with_the_length_only():
    import time
    t = time.process_time()   # not the wall: other runs share the machine
    for part in ('a', 'tokens=1,,,,,,x', 'tokens:', 'auth_x:', 'token_url=', 'OLDPWD=', 'token', 'a-', 'mysql -px ', '://a:', "--token '", 'env set ', 'env set -k a\n', "fill('#pw", "login('a', ", 'pw: ', 'pass=', "pw: 'a1 ", 'password => ', '"--password","', 'curl -s ', '{"name":"password","value":"', '"value":'):
        log.mask(part * (32000 // len(part)) + '@')
    log.mask({'name': 'password' + '()' * 24 + 'x', 'value': 'a'})
    assert time.process_time() - t < 4   # 'a' alone took over 2 s when a rule tried every start


def test_write_log_masks_and_carries_verb(kit_env, monkeypatch, kitbag):
    monkeypatch.setitem(log.CALL, 'script', 'crafty.py')
    monkeypatch.setitem(log.CALL, 'verb', 'dir')
    log.write_log('calls', 'start', {'token': 's3cret', 'args': 'x'}, {'agent': 'a1', 'run': '', 'task': ''})
    rows = log.read_log(['calls'])
    assert len(rows) and rows[-1]['stream'] == 'calls'   # a list, not a generator
    cls = kitbag.plugin('faults').fault_class
    err = "TypeError: object of type 'generator' has no len()"
    assert cls('python - <<E\nlog.read_log()', err)[0] == 'py-generator' and cls('python - x', err)[0] != 'py-generator'   # own generators are no log fault
    assert rows and rows[-1]['agent'] == 'a1' and rows[-1]['verb'] == 'dir' and rows[-1]['token'] == '[redacted]'
    for given in (['-Value', '-made-up'], ['-Value=made-up'], ['--Value=made-up'], ['-Value', '-made-up\n'], ['made-up'], ['-Vlaue=made-up']):
        assert cli.run_verb('crafty.py', 'env', private_files.env_, ['set', *given, '-Key', 'COLOR']) == 2
    assert 'made-up' not in json.dumps(list(log.read_log(['calls'])))   # nor in the error of a refused call
    from crafty import guard_client as gc
    from crafty.lib import guard
    guard.deny_hook({'session_id': 's-2'}, 'Bash', 'no', 'x ' * 900 + '-Password "' + 'a ' * 700 + 'made-up" y')   # the log keeps both ends: the cut takes the name away
    for k, x in {'HOOK': {'session_id': 's-2', 'tool_input': {'command': 'tool --password made-up'}}, '_exit': lambda *a: None, 'KIT': str(kit_env)}.items():
        monkeypatch.setattr(gc, k, x)
    gc.deny('no')
    denied = [r['cmd'] for r in log.read_log(['guard'], 6)]   # a number: the last n hours
    assert len(denied) == 2 and all('[redacted]' in r and 'made-up' not in r for r in denied), denied
    kept = {'password': '', 'n': 7, 'to': 'a@example.com'}   # evidence stays readable
    assert log.redact([{**kept, 'token': 's3cret'}]) == [{**kept, 'token': '[redacted]'}]
    import threading
    f = osp.join(str(kit_env), 'torn.jsonl')   # writers at once: each line lands whole (calls.jsonl had torn lines)
    put = lambda w: [log.append_line(f, (json.dumps({'w': w, 'i': i, 'pad': 'x' * (i * 37 % 900)}) + '\n').encode()) for i in range(150)]
    ts = [threading.Thread(target=put, args=(w,)) for w in range(6)]
    [t.start() for t in ts] + [t.join() for t in ts]
    with open(f, encoding='utf-8') as fh:
        assert len([json.loads(ln) for ln in fh]) == 900


def test_read_jsonl_member_compact(kit_env):
    import datetime
    f = osp.join(str(kit_env), 'j.jsonl')
    with open(f, 'w', encoding='utf-8') as fh:   # a torn line, a list, an old row, a row without at
        fh.write('{"at":"2026-12-01T00:00:00Z","k":"old"}\n{"at":"2026-12-09T08:00:00.1234567Z","k":"new"}\n{"at":"2026-12-0\n[1]\n{"k":"no at"}\n')
    assert [o['k'] for o in jsonio.read_jsonl(f)] == ['old', 'new', 'no at'] and list(jsonio.read_jsonl(f + '.none')) == []
    assert [o['k'] for o in jsonio.read_jsonl(f, since=datetime.datetime(2026, 12, 5, tzinfo=datetime.timezone.utc))] == ['new']
    assert [o['k'] for o in jsonio.read_jsonl(f, contains='old', since=log.ALL)] == ['old']
    with pytest.raises(ValueError, match='no time'):   # an unread since never reads every row
        list(jsonio.read_jsonl(f, since='soon'))
    assert jsonio.member({'Name': 1}, 'name') == 1 and jsonio.member({'a': 1, 'A': 2}, 'A') == 2 and jsonio.member(None, 'x', 0) == 0
    assert jsonio.compact({'a': [1, 'é'], 't': datetime.date(2026, 1, 2)}) == '{"a":[1,"é"],"t":"2026-01-02"}'
    assert jsonio.compact({'a': 'x\ud83d'}).encode('utf-8') == b'{"a":"x\\ud83d"}'   # half an emoji, cut at a length: the write must not fail


def _verb(sub: Literal['join', 'show'] = 'show', *, agent='', run='', claims: bool = False, mrs: list = None, n: int = 1, run_dir=''):
    return {'sub': sub, 'agent': agent, 'run': run, 'claims': claims, 'mrs': mrs, 'n': n, 'run_dir': run_dir}


def test_cli_parse_powershell_style():
    a, k = cli.parse(_verb, ['join', '-agent', 'a1', '-Run', '-hm-1121', '-Cl', '-Mrs', 'r!1,r!2', '-N:3'], 'board')
    assert a == ['join'] and k == {'agent': 'a1', 'run': '-hm-1121', 'claims': True, 'mrs': ['r!1', 'r!2'], 'n': 3}
    _, k = cli.parse(_verb, ['-Agent', 'two', 'words', '-Claims:$false'], 'board')
    assert k == {'agent': 'two words', 'claims': False}
    for bad, why in ((['-Agnet', 'x'], r'unknown or ambiguous.*valid:.* -RunDir\b'), (['--agent', 'x'], 'unknown option'), (['nope'], 'does not belong to the set'),
                     (['show', 'kitty-2'], r"argument 'kitty-2': name it \(valid:.* -Agent\b")):
        with pytest.raises(cli.Stop, match=why):
            cli.parse(_verb, bad, 'board')


def test_cli_missing_mandatory_and_exit_codes(kit_env, capsys):
    def need(*, agent):
        return 0
    assert cli.run_verb('x.py', 'need', need, []) == 2 and 'missing -Agent.' in capsys.readouterr().err   # former-shell flag names
    def boom():
        raise RuntimeError('bad')
    assert cli.run_verb('x.py', 'boom', boom, []) == 1 and 'boom FAILED: RuntimeError: bad' in capsys.readouterr().err
    assert cli.dispatch('x.py', {'v': 'pending:core'}, ['v'], 'usage') == 2 and 'porter area core' in capsys.readouterr().err
    ends = [r for r in log.read_log(['calls']) if r.get('event') == 'end']
    assert [r['rc'] for r in ends] == [2, 1]


@pytest.mark.smoke
@pytest.mark.real
def test_entry_runs_ported_and_pending(run, kit, capsys):
    r = run('crafty', 'dir', '-Agent', 'A 1', '-Name', 'n.md')
    assert r.returncode == 0 and r.stdout.strip() == osp.join(kit, '.runtime', 'work', 'agents', 'a-1', 'n.md')
    r = run('crafty', 'dir')
    assert r.returncode == 2 and not r.stdout and r.stderr.startswith('usage: crafty.py dir')   # $(crafty.py dir) made a folder named after the usage line
    rc = cli.dispatch('x.py', {'board': 'pending:bossy'}, ['board', 'show'], 'usage')   # every shipped verb is ported: a stub entry
    assert rc == 2 and 'porter area bossy' in capsys.readouterr().err


def test_skeleton_config_jsonio_paths(monkeypatch, kit_env, kitbag):
    assert paths.fnv('abc é') == 'e7f29488' and paths.hash_text('x') == '2D711642B726B04401627CA9FBAC32F5C8530FB1903CC4DB02258717921A4881'
    assert paths.task_id_ok('CU-1') and not paths.task_id_ok('--help') and not paths.task_id_ok(' x')
    o = {}
    config.set_cfg_at(o, 'a.b.c', 1)
    assert config.cfg_at(o, 'a.b.c') == 1 and config.cfg_at(o, 'a.x.c') is None
    config.set_cfg_at(o, 'a.b.c', None)
    assert o == {'a': {'b': {}}} and config.unset('') and config.unset([]) and not config.unset(0) and not config.unset(False)
    assert config.merge_config({'r': [{'name': 'x', 'a': 1}], 'k': 1}, {'r': [{'name': 'x', 'b': 2}, {'name': 'y'}]}) == {'r': [{'name': 'x', 'a': 1, 'b': 2}, {'name': 'y'}], 'k': 1}
    assert config.resolve_config({'t': 1, '_locks': {'t': True}}, None, {'t': 2, 'u': 3}) == {'t': 1, '_locks': {'t': True}, 'u': 3}
    with open(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), 'w', encoding='utf-8') as fh:
        json.dump({'tracker': {'type': 'local'}, 'guard': {'envChangeCommands': ['kubectl apply']}}, fh)
    config.reload()
    assert dict(config.layers())['machine']['tracker']['type'] == 'local' and config.setting('tracker.type') == 'local'
    assert isinstance(config.vocab(osp.dirname(osp.dirname(osp.dirname(osp.abspath(config.__file__))))), dict)
    assert 'kubectl apply' in jsonio.env_change_rx()
    prose = kitbag.plugin('prose')
    for own, hit in (('mytool apply', True), (['mytool apply', False], True), (False, False), (True, False), ({'mytool apply': True}, False)):   # one text: one command, not its letters; no text: none
        with monkeypatch.context() as m:
            m.setattr(config, 'setting', lambda k, d=None, own=own: own)
            m.setattr(prose, 'local_config', lambda *a, own=own: {'guard': {'envChangeCommands': own}})
            for rx in (jsonio.env_change_rx(), prose.env_change_rx()):
                assert bool(re.search(rx, 'mytool apply prod')) == hit and not re.search(rx, 'ls -la') and not re.search(rx, 'False True')
    f = osp.join(kit_env, 'x.json')
    open(f, 'w').close()
    assert jsonio.bak_name(f) == f + '.bak'
    open(f + '.bak', 'w').close()
    jsonio.bak_name(f)
    assert osp.exists(f + '.bak.prev') and not osp.exists(f + '.bak')
    jsonio.update_tracking(lambda t: t['tasks'].update({'T1': {'mrs': ['r!1']}, 'T2': {}}))
    jsonio.set_task_fields('T1', {'state': 'done'})
    t = jsonio.read_tracking()
    assert t['tasks']['T1'] == {'mrs': ['r!1'], 'state': 'done'} and 'T2' in t['tasks']
    assert not jsonio.remove_gone_task('T2', 'timeout') and jsonio.remove_gone_task('T2', 'HTTP 404: task not found')
    assert 'T2' not in jsonio.read_tracking()['tasks'] and jsonio.read_state(paths.task_file('T2'))['task'] == 'T2'   # docs stay
    assert kitbag.read_tracking()['tasks'] == jsonio.read_tracking()['tasks']
    f1, real, soon = paths.task_file('T1'), jsonio.read_state, time.time_ns() + 60_000_000_000
    for state, want in (('done', 'done'), ('open', 'open')):   # rewritten at the same size in the same clock tick
        text = open(f1, encoding='utf-8').read().replace('"done"', f'"{state}"')
        with open(f1, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.utime(f1, ns=(soon, soon))
        assert jsonio.read_tracking()['tasks']['T1']['state'] == want
    jsonio.update_tracking(lambda t: t['tasks'].update({'T0': {'n': 0}, 'T3': {'n': 3}}))

    def gone(f):
        if osp.basename(f) == 'T1.json':
            raise FileNotFoundError(f)
        return real(f)
    with pytest.MonkeyPatch.context() as mp:   # one file removed during the read: the others stay
        mp.setattr(jsonio, 'read_state', gone)
        assert set(jsonio.read_tracking()['tasks']) == {'T0', 'T3'}
    with open(paths.kit_path('tracking'), 'w', encoding='utf-8') as fh:
        fh.write('{broken')
    with pytest.raises(ValueError):   # the merge gate (devtools unmerged_producers) reads a raise as 'wait', an empty answer as 'no producers'
        kitbag.read_tracking()


def test_a_probe_of_a_kit_copy_is_the_callers_own_slip(kitbag):
    """An agent's script that loads another kit version from its work folder: its slip, not a kit crash; a kit verb that lacks a module stays one."""
    ad = kitbag.plugin('faults')
    at = lambda f, err: f'Traceback (most recent call last):\n  File "{f}", line 13, in <module>\n    x\n{err}'
    tb = lambda f, m: at(f, f"ModuleNotFoundError: No module named '{m}'")
    own, copy, kit = 'cd $W; for v in a b; do python -X utf8 g2.py $v; done', 'D:/k/r/work/agents/revy-1/main/kitlib/crafty/crafty.py', 'D:/k/kitlib/crafty/crafty.py'
    assert ad.fault_kit(tb(kit, '_kit')) and not ad.fault_kit(tb(copy, '_kit'))
    assert ad.fault_class(own, tb(copy, '_kit'))[0] == 'py-import' and ad.fault_class(own, tb(kit, '_kit'))[0] != 'py-import'
    assert ad.fault_class('python -X utf8 kitlib/crafty/crafty.py check', tb(kit, 'jinja2'))[0] != 'py-import'
    assert [ad.fault_class(f'python -X utf8 {f} check', tb(f, '_kit'))[0] for f in (copy, kit)] == ['py-import', 'kit-part']   # the copy run by itself
    assert ad.fault_kit(at(copy, "KeyError: 'a'")) and ad.fault_class('python own.py', at(copy, "KeyError: 'a'"))[0] == 'py-exception'   # any other crash in the copy is the kit's
    guess, paths_f = "KeyError: \"kit_path: unknown name 'stats'", 'D:/k/kitlib/_kit/paths.py'
    via = lambda *fs: at(fs[0], '').rstrip() + ''.join(f'\n  File "{f}", line 57, in g\n    x' for f in (*fs[1:], paths_f)) + f'\n{guess}'
    own_f = 'D:/k/r/work/agents/a/own.py'
    assert [ad.fault_kit(via(*fs)) for fs in ((own_f,), (kit,), (own_f, kit), ('<string>', kit))] == [False, True, True, True]   # the caller guessed the name; a name kit code chose stays a crash
    assert ad.fault_kit(f'  File "{paths_f}", line 57, in kit_path\n    x\n{guess}')   # cut by tail: no caller frame, no proof of a guess
    assert [ad.fault_class('python own.py', guess, k)[0] for k in (False, True)] == ['kit-path-name'] * 2   # its own group, a stored record too
