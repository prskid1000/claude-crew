"""adapter contracts (kitlib/crafty/parity.json): caps (has_cap, UNSUPPORTED, fallbacks), tags parity,
tracker retag, the secret store, deploy run kinds, data stores, transcripts, the device registry, browser engines, login surfaces,
local-env caps off, the tracker outbox. Vendor CLIs faked (fake_exe); a missing function, verb or vendor fails.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area adapters. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib, inspect, json, os, re, sys
import os.path as osp

import pytest

from _kit import adapters
from _kit import tracker as T
from helpers import kitfn, set_json

TI = 'crafty.lib.task_items'   # tags, kinds and task order
FAKES = ('fkt', 'fkl')   # the tags fixture's fake trackers, live while its checks read the registry


def _need(kind, name, mod=''):
    """The vendor module of kind/name (or mod, the lib module that registers it) registered, else the test fails (a missing vendor would read as a False cap)."""
    import importlib
    from _kit import adapters
    if mod:
        importlib.import_module(mod)
    assert adapters.load(kind, name), f'no {kind} adapter {name}: _kit.vendors.{kind.replace("-", "_")}_{name}'


# ---- caps: a declared entry wins, config <kind>.caps.<cap> false switches it off, else the verb; a declared adapter raises UNSUPPORTED
def _fk(kit_conf, tmp_path):
    from _kit import adapters
    got = {}
    adapters.register('tracker', 'fk', {'caps': {'checklist': False, 'attach': False}, 'checklist': lambda a, v: 'x',
                                        'comment': lambda a, v: got.__setitem__('c', a.get('text')) or 'ok', 'comment-edit': lambda a, v: 'e'})
    return adapters, got


def _cap_attach(kit_conf, tmp_path):
    adapters, got = _fk(kit_conf, tmp_path)
    kit_conf({'tracker': {'type': 'fk'}})
    f = tmp_path / 'ev.png'
    f.write_text('x', encoding='utf-8')
    kitfn('_kit.tracker', 'add_attachment')('T1', str(f), 'shot')
    return bool(re.search(r'shot.*ev\.png kept with the run', str(got.get('c'))))


def _cap_cmd(kit_conf, tmp_path):
    from _kit import adapters
    kit_conf({'tracker': {'commands': {'statuses': 't s', 'move': 't m'}}})
    _need('tracker', 'command')
    return adapters.has_cap('tracker', 'command', 'statuses') and adapters.has_cap('tracker', 'command', 'move') and not adapters.has_cap('tracker', 'command', 'checklist')


def _cap_clickup(kit_conf, tmp_path):
    from _kit import adapters
    _need('tracker', 'clickup')
    return all(adapters.has_cap('tracker', 'clickup', c) for c in ('checklist', 'commentEdit', 'commentDelete', 'statuses', 'move', 'attach'))


def _cap_unsupported(kit_conf, tmp_path):
    adapters, _ = _fk(kit_conf, tmp_path)
    with pytest.raises(adapters.Unsupported, match='^UNSUPPORTED tracker/fk/move'):
        adapters.invoke('tracker', 'fk', 'move', {})
    return True


def _cap_cfg_off(kit_conf, tmp_path):
    adapters, _ = _fk(kit_conf, tmp_path)
    kit_conf({'tracker': {'caps': {'commentEdit': False}}})
    return not adapters.has_cap('tracker', 'fk', 'commentEdit')


CAPS = {'declOff': lambda c, t: not _fk(c, t)[0].has_cap('tracker', 'fk', 'checklist'), 'verb': lambda c, t: _fk(c, t)[0].has_cap('tracker', 'fk', 'commentEdit'),
        'noVerb': lambda c, t: not _fk(c, t)[0].has_cap('tracker', 'fk', 'move'), 'unsupported': _cap_unsupported, 'cfgOff': _cap_cfg_off, 'cmd': _cap_cmd,
        'attachFallback': _cap_attach, 'clickup': _cap_clickup}


@pytest.mark.parametrize('check', list(CAPS))
def test_caps_case_holds(kit_conf, tmp_path, monkeypatch, check):
    from _kit import adapters
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fk', None)   # _fk's registration goes with the test
    assert CAPS[check](kit_conf, tmp_path)


# ---- tags parity (owner 2026-11-24): native labels or the description fallback; no kit state tags (dec-keep-kit)
NAT_T, NAT_H = 'azure clickup github gitlab jira jira-server linear none youtrack', 'azure gitea github gitlab'
TAG_CONF = {'naming': {'products': {'SHOP': 'Shop'}, 'areas': {'CAT': 'Catalogue'}}, 'steps': {'tags': {k: 'on' for k in ('kind', 'area', 'product', 'repo', 'flow')}}}


@pytest.fixture
def tags(kit_conf, monkeypatch):
    import importlib
    from _kit import adapters
    kd, kb = kit_conf(TAG_CONF), importlib.import_module(TI)._kb()
    for m in (kb, kb.plugin('naming')):   # kitbag naming reads its import-time KIT_DIR: the test kit's naming config
        monkeypatch.setattr(m, 'KIT_DIR', kd)
    for t in ('clickup', 'jira', 'azure', 'linear', 'youtrack'):
        _need('tracker', t)
    for h in ('github', 'gitlab', 'gitea', 'bitbucket', 'azure'):
        _need('git-host', h)
    mem = {'T1': {'id': 'T1', 'name': 'SHOP-CAT-004 grid', 'status': 'open', 'description': 'Problem: x'}}
    monkeypatch.setitem(adapters.ADAPTERS['tracker'], 'fkt', {'caps': {'labels': False}, 'view': lambda a, v: mem[a['id']],   # gone after the test
                                                              'describe': lambda a, v: mem[a['id']].__setitem__('description', a['text']) or 'ok', 'url': lambda a, v: a['id']})
    kit_conf({**TAG_CONF, 'tracker': {'type': 'fkt'}})
    return {'ad': adapters, 'mem': mem, 'conf': kit_conf, 'mp': monkeypatch, 'set': kitfn(TI, 'set_task_tags'), 'get': kitfn(TI, 'task_tags')}


def _tag_fallback(t):
    t['set']('T1', ['key=SHOP-CAT-004', 'kind=Bug', 'wave=3'])
    return bool(re.search(r'\*\*Tags:\*\* bug, catalogue, shop(\r?\n|$)', t['mem']['T1']['description'])) and ','.join(t['get']('T1')) == 'bug,catalogue,shop'


def _tag_no_state(t):
    _tag_fallback(t)
    t['set']('T1', ['env=needs-deploy', 'decision=needs-owner', 'origin=qa-found'])
    return ','.join(t['get']('T1')) == 'bug,catalogue,shop'


def _tag_state_gone(t):
    _tag_fallback(t)
    t['mem']['T1']['description'] = t['mem']['T1']['description'].replace('shop', 'shop, needs-deploy, on-stg, qa-found, urgent')
    t['set']('T1', ['kind=Bug'])
    return ','.join(t['get']('T1')) == 'bug,catalogue,shop,urgent'


def _tag_bug(t, gaps=False):
    _tag_state_gone(t)
    is_bug = kitfn(TI, 'bug_task')(t['mem']['T1'])
    if gaps:   # a keyed bug: no template gaps
        return not kitfn(TI, 'task_text_gaps')(t['mem']['T1']['name'], 'free text', subtask=True, bug=is_bug)
    return is_bug and not kitfn(TI, 'is_bug_name')(t['mem']['T1']['name'])


def _tag_odd_kind(t):
    ti = importlib.import_module(TI)
    ti.format_keyed_name('[ui] fix button', 'SHOP-CAT-004')
    return ','.join(ti.name_tags()) == 'key=SHOP-CAT-004,kind=Feature'


def _tag_naming_off_wave(t):
    lab = []
    t['mp'].setitem(t['ad'].ADAPTERS['tracker'], 'fkl', {'labels': lambda x, v: lab.extend(x.get('add') or []), 'view': lambda x, v: t['mem'][x['id']], 'describe': lambda x, v: 'ok', 'url': lambda x, v: x['id']})
    t['conf']({'tracker': {'type': 'fkl'}})   # naming off: the wave goes on as a native label
    kitfn(TI, 'set_task_order')('T1', [], 'v2 wave 2')
    return ','.join(lab) == 'Wave: v2 wave 2'


def _tag_names(t):
    _tag_fallback(t)
    naming = kitfn(TI, 'naming')   # raises on a tag the naming check refuses
    return all(naming(['check', 'tag', x]) is not None for x in t['get']('T1'))


TAGS = {
    'trackers': lambda t: len([n for n in t['ad'].ADAPTERS['tracker'] if n not in FAKES]) >= 10,
    'trackerNative': lambda t: ' '.join(sorted(n for n in t['ad'].ADAPTERS['tracker'] if n not in FAKES and t['ad'].has_cap('tracker', n, 'labels'))) == NAT_T,
    'trackerRemove': lambda t: not [n for n in NAT_T.split() if n != 'jira-server' and "'remove'" not in inspect.getsource(t['ad'].ADAPTERS['tracker'][n]['labels'])],
    'trackerFallback': lambda t: not [n for n, v in t['ad'].ADAPTERS['tracker'].items() if n not in FAKES and not t['ad'].has_cap('tracker', n, 'labels') and 'describe' not in v and '*' not in v],
    'hostNative': lambda t: ' '.join(sorted(n for n, v in t['ad'].ADAPTERS['git-host'].items() if 'mr.labels' in v)) == NAT_H,
    'fallbackLine': _tag_fallback, 'noState': _tag_no_state, 'stateGone': _tag_state_gone, 'bugByTag': _tag_bug, 'bugGaps': lambda t: _tag_bug(t, gaps=True),
    'oddKind': _tag_odd_kind, 'namingOffWave': _tag_naming_off_wave, 'names': _tag_names}


@pytest.mark.parametrize('check', list(TAGS))
def test_tags_parity(tags, check):
    assert TAGS[check](tags)


@pytest.mark.smoke
@pytest.mark.real
def test_tracker_retag(kit, run):
    tnd = osp.join(kit, '.state', 'tracker-none')
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), TAG_CONF)
    set_json(osp.join(tnd, 'LOCAL-90.json'), {'id': 'LOCAL-90', 'name': 'SHOP-CAT-001 [Feature] Catalogue: price grid', 'status': 'open', 'parent': None, 'list': 'L',
                                              'assignees': [], 'description': 'd', 'comments': [], 'tags': ['wave: shop v2 wave 2']})
    j91 = set_json(osp.join(tnd, 'LOCAL-91.json'), {'id': 'LOCAL-91', 'name': 'SHOP-CAT-002 [Bug] Catalogue: crash on save [flaky]', 'status': 'open', 'parent': 'LOCAL-90',
                                                    'list': 'L', 'assignees': [], 'description': 'd', 'comments': []})
    t = lambda *a: run('crafty', 'tracker', *a, env={'KIT_TRACKER_TYPE': 'none'})
    view = lambda i: json.loads(t('view', i, '-Json').stdout)
    rd = t('retag', 'LOCAL-90', '-DryRun').stdout
    with open(osp.join(tnd, 'LOCAL-90.json'), encoding='utf-8') as fh:
        rt0 = json.load(fh)['name']
    with open(j91, encoding='utf-8') as fh:
        x = json.load(fh)
        rt0d = f"{x.get('description')}|{' '.join(x.get('tags') or [])}"   # the dry run wrote nothing
    ra = t('retag', 'LOCAL-90').stdout
    rv = view('LOCAL-90')
    d91 = view('LOCAL-91')['description']
    with open(j91, encoding='utf-8') as fh:
        h = json.load(fh)
    h['name'] = 'Crash on save (hand)'   # a person renames it after the apply
    set_json(j91, h)
    rr = t('retag', 'LOCAL-90').stdout
    rv2 = view('LOCAL-90')
    rrd = t('retag', 'LOCAL-90', '-DryRun').stdout
    t('status', 'LOCAL-91', 'promoted')
    p = view('LOCAL-91')
    t('status', 'LOCAL-91', 'closed')
    rc = ','.join(view('LOCAL-91').get('tags') or [])
    assert '| LOCAL-91 | SHOP-CAT-002 [Bug] Catalogue: crash on save [flaky] | SHOP-CAT-002 | Crash on save | no kind tag, no area tag | bug, catalogue |' in rd
    assert re.search(r'DRY RUN: 2 keyed task\(s\), nothing', rd) and '[Feature]' in rt0 and rt0d == 'd|'
    assert 'retag: 2 keyed task(s): 2 title(s) to strip · 2 description(s) to set (kit table) · 2 tag fix(es)' in rd
    assert re.search(r'\| Code \| SHOP-CAT-001 \|\n\| Product \| shop \|\n\| Children \| 1 \|\n\n<!-- /kit:meta -->$', rv['description'])
    assert re.search(r'\| Code \| SHOP-CAT-002 \|\n\| Area \| catalogue \|\n\| Parent \| LOCAL-90 \|', d91) and 'RETAGGED LOCAL-91' in ra
    assert rv['name'] == 'Price grid' and rv2['name'] == rv['name'] and rv2['description'].count('Old title') == 1
    assert '**Old title:** SHOP-CAT-001 [Feature] Catalogue: price grid' in rv['description'] and ','.join(rv['tags']) == 'feature,shop'
    assert 'DONE LOCAL-90' in rr and 'DONE LOCAL-91' in rr and 'RETAGGED' not in rr and re.search(r'DRY RUN: 2 keyed task\(s\), 2 done by an earlier apply', rrd)
    assert f"{','.join(p['tags'])}|{p['name']}" == 'bug,catalogue|Crash on save (hand)' and rc == 'bug,catalogue'


# ---- secret store: file round trip (targets.local.json shape kept), names only, env read-only, secret:<name> refs, a fake store,
# the guard denies the configured store's backing file; command store; keychain (Windows round trip, macOS / libsecret fixtures)
@pytest.fixture
def sec(kit_conf, monkeypatch):
    os.makedirs(osp.join(kit_conf({}), 'skills', 'pokey'), exist_ok=True)   # the file store's folder
    m = '_kit.vendors.secret_store'
    return {k: kitfn(m, f) for k, f in (('set_secret', 'set_'), ('get_secret', 'get'), ('secret_names', 'names'), ('resolve_ref', 'resolve_ref'), ('remove_secret', 'remove'))}


def _guard(raw):
    from _kit import adapters
    _need('guard', 'secrets', 'crafty.lib.guard_localenv')
    return str(adapters.invoke('guard', 'secrets', 'check', {'raw': raw}))


def _sec_file(s, kit_env, check):
    nm = 'targets/tq/qa1/password'
    out = s['set_secret'](nm, 'Pw-9x')
    if check == 'set':
        return 'Pw-9x' not in str(out)
    if check == 'get':
        return s['get_secret'](nm) == 'Pw-9x' and s['get_secret']('targets/tq/qa1/login') == 'qa1'
    if check == 'shape':
        with open(osp.join(kit_env, 'skills', 'pokey', 'targets.local.json'), encoding='utf-8') as fh:
            return json.load(fh)['targets']['tq']['users']['qa1'][1] == 'Pw-9x'
    return ','.join(s['secret_names']('targets/tq/')) == 'targets/tq/qa1/login,targets/tq/qa1/password'


def _sec_env(s, kit_conf, monkeypatch, check):
    kit_conf({'secrets': {'store': 'env'}})
    monkeypatch.setenv('KIT_SECRET_TARGETS_TQ_QA2_PASSWORD', 'E-1')
    if check == 'env':
        return s['resolve_ref']('secret:targets/tq/qa2/password') == 'E-1' and s['resolve_ref']('plain') == 'plain'
    if check == 'envRO':
        with pytest.raises(Exception, match='^UNSUPPORTED secret-store/env/set'):
            s['set_secret']('targets/tq/qa2/password', 'x')
        return True
    with pytest.raises(Exception) as e:   # missing: the error never shows another secret
        s['get_secret']('targets/tq/nobody/password')
    return 'E-1' not in str(e.value)


def _sec_fake(s, kit_conf, check):
    from _kit import adapters
    mem = {}
    adapters.register('secret-store', 'fake', {'caps': {'write': True, 'list': True}, 'get': lambda a, v: mem.get(a['name']),
                                               'set': lambda a, v: mem.__setitem__(a['name'], a['value']), 'list': lambda a, v: list(mem)})
    kit_conf({'secrets': {'store': 'fake', 'fake': {'paths': ['vault.local.txt']}}})
    if check == 'fake':
        s['set_secret']('targets/x/u/password', 'F-2')
        return s['get_secret']('targets/x/u/password') == 'F-2' and len(s['secret_names']()) == 1
    return 'vault.local.txt holds test logins and secrets' in _guard(r'type C:\v\vault.local.txt') and 'rule private-file' in _guard('cat skills/pokey/targets.local.json')


def _sec_command(s, kit_conf, tmp_path):   # set gets the value through env KIT_SECRET_VALUE (not argv), get prints it raw
    from _kit import adapters
    cs = str(tmp_path / 'cs.txt').replace('\\', '/')
    py = f'"{sys.executable}" -X utf8 -c'
    kit_conf({'secrets': {'store': 'command', 'command': {'set': f'{py} "import os; open(\'{cs}\', \'w\').write(os.environ[\'KIT_SECRET_VALUE\'])"',
                                                          'get': f'{py} "print(open(\'{cs}\').read(), end=\'\')"'}}})
    s['set_secret']('targets/x/u/password', '{"p":1}')
    return s['get_secret']('targets/x/u/password') == '{"p":1}' and not adapters.has_cap('secret-store', 'command', 'list')


def _sec_keychain(s, kit_conf, fake_exe, monkeypatch, check):
    kit_conf({'secrets': {'store': 'keychain'}})
    kn, kv = f'kit-test-keychain-{os.getpid()}', 'K "3\\'
    if check == 'keychain':
        if os.name != 'nt':
            return True
        try:
            s['set_secret'](kn, kv)
            return s['get_secret'](kn) == kv and kn in s['secret_names']('kit-test-keychain-')
        finally:
            s['remove_secret'](kn)
    import shutil, types
    from _kit.vendors import secret_store as ss   # macOS: its os.name and `security` on PATH, the module's view only
    monkeypatch.setattr(ss, 'os', types.SimpleNamespace(name='posix', path=os.path, environ=os.environ))
    monkeypatch.setattr(ss, 'shutil', types.SimpleNamespace(which=lambda n: '/usr/bin/security' if n == 'security' else shutil.which(n)))
    if check == 'keychainList':
        fake_exe('security', lambda a, i: 'keychain: "/k.db"\nversion: 512\nclass: "genp"\nattributes:\n    "acct"<blob>="kit"\n    "svce"<blob>="targets/t/u/password"\n'
                 'class: "genp"\nattributes:\n    "acct"<blob>="me"\n    "svce"<blob>="other"\nclass: "genp"\nattributes:\n    "acct"<blob>="kit"\n    "svce"<blob>="targets/t/u/login"')
        mac = ','.join(s['secret_names']())
        return mac == 'targets/t/u/password,targets/t/u/login'
    seen = []
    fake_exe('security', lambda a, i: seen.append(f"security|{' '.join(a)}|{i}") or '')
    with pytest.raises(Exception, match='line break is refused'):
        s['set_secret'](kn, 'a\nb')
    s['set_secret'](kn, 'v"1')
    return seen[-1] == f'security|-i|add-generic-password -U -a kit -s "{kn}" -w "v\\"1"\n'


@pytest.mark.parametrize('check', ['set', 'get', 'shape', 'names', 'guardFile', 'env', 'envRO', 'missing', 'fake', 'guardStore', 'command', 'keychain', 'keychainList', 'keychainMac'])
def test_secret_store(sec, kit_conf, kit_env, fake_exe, monkeypatch, tmp_path, check):
    if check in ('set', 'get', 'shape', 'names'):
        assert _sec_file(sec, kit_env, check)
    elif check == 'guardFile':
        assert 'rule private-file' in _guard('cat skills/pokey/targets.local.json')
    elif check in ('env', 'envRO', 'missing'):
        assert _sec_env(sec, kit_conf, monkeypatch, check)
    elif check in ('fake', 'guardStore'):
        assert _sec_fake(sec, kit_conf, check)
    elif check == 'command':
        assert _sec_command(sec, kit_conf, tmp_path)
    else:
        assert _sec_keychain(sec, kit_conf, fake_exe, monkeypatch, check)


# ---- deploy run: each deploys[] row through its kind's deploy verb
@pytest.fixture
def deploy(kit, run):
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'repos': [{'name': 'svc', 'deploys': [
        {'target': 't1', 'command': {'deploy': f'"{sys.executable}" -X utf8 -c "print(\'shipped-{{repo}}-{{mr}}\')"'}},
        {'target': 't2', 'manual': 'open the console, press Deploy'}, {'target': 't2', 'kind': 'probe', 'probe': 'echo x'},
        {'target': 't3', 'ssh': {'host': 'h.invalid'}}]}]})

    def word(e):
        shown = re.search(r'(?m)^list-\w+', run('bossy', 'deploy', 'list', '-Env', e).stdout)[0]
        r = run('bossy', 'decide', 'record', '-Gate', 'deploy', '-Item', e, '-Answer', 'yes, deploy it', '-List', shown, '-Source', 'chat')
        m = re.search(r'RECORDED (\S+)', r.stdout + r.stderr)
        return m.group(1) if m else ''

    def run_to(to, *a):
        r = run('bossy', 'deploy', 'run', '-To', to, *a)
        return r.returncode, r.stdout + r.stderr
    return {'word': word, 'run': run_to}


@pytest.mark.real   # deploy run end to end: decide record, then the kind's deploy verb
def test_deploy_run_needs_word(deploy):
    c0, o0 = deploy['run']('t1')
    _, o1 = deploy['run']('t1', '-Mrs', 'svc!4', '-Decision', deploy['word']('t1'))
    assert c0 == 1 and re.match('^REFUSED deploy run -To t1', o0) and 'shipped' not in o0 and 'DEPLOY svc -> t1 (command): shipped-svc-svc!4' in o1


@pytest.mark.real
def test_deploy_run_manual_probe(deploy):
    _, o = deploy['run']('t2', '-Decision', deploy['word']('t2'))
    assert 'DEPLOY svc -> t2 (manual): manual · waiting for a person: open the console' in o and 'UNSUPPORTED deploy-kind/probe/deploy svc -> t2' in o


@pytest.mark.real
def test_deploy_run_ssh_and_no_row(deploy):
    _, o3 = deploy['run']('t3', '-Decision', deploy['word']('t3'))
    c4, _ = deploy['run']('nowhere')
    assert re.search(r'FAILED svc -> t3 \(ssh\) · no deploys\[\]\.ssh\.deployCmd', o3) and c4 == 2


# ---- data stores: redis and search engines answer schemaSizes rows from their own APIs (no SQL); SQL over REST; no marks / temp caps
@pytest.fixture
def ds(kit_conf, fake_exe, monkeypatch):
    from _kit import adapters
    from envy.lib import config as envy_config, kitlib as envy_kitlib
    kit_conf({})
    for e in ('redis', 'opensearch', 'elasticsearch'):
        _need('db-engine', e, 'envy.lib.db_engines')
    fake_exe('redis-cli', lambda a, i: 'used_memory:20971520\ndb0:keys=30,expires=0\ndb1:keys=10,expires=0')
    sql = []

    def http(method, uri, body=None, timeout=30, headers=None, raise_errors=True):
        if method.lower() == 'post':
            b = body if isinstance(body, str) else json.dumps(body, separators=(',', ':'))
            sql.append(f'{uri} {b}')
            if '"cursor":"c1"' in b:
                return 200, {'rows': [['d', 4]]}
            return 200, {'columns': [{'name': 'org'}], 'rows': [['a', 1], ['b', 2]], 'cursor': 'c1', 'schema': [{'name': 'org'}], 'datarows': [['c', 3]]}
        return 200, [{'index': 'orders', 'docs.count': '12', 'store.size': '3'}, {'index': '.kibana', 'docs.count': '1', 'store.size': '1'}]
    monkeypatch.setattr(envy_kitlib, 'http', http)
    row = lambda eng: {'db': {'host': 'h', 'port': 1, 'engine': eng}}   # noqa: E731  a local env per engine: its db row
    monkeypatch.setattr(envy_config, 'le', lambda: {'envs': {e: row(e) for e in ('redis', 'opensearch', 'elasticsearch')}})
    return {'ad': adapters.ADAPTERS['db-engine'], 'sql': sql, 'a': {'env': {'REDISCLI_AUTH': 'x'}}}


@pytest.mark.parametrize('check', ['redis', 'search', 'searchSql', 'nocaps'])
def test_data_store(ds, check):
    d, a = ds['ad'], ds['a']
    if check == 'redis':
        assert '|'.join(d['redis']['sizes']({**a, 'e': 'redis'}, 'sizes')) == 'db0\t30\t15|db1\t10\t5'
    elif check == 'search':
        assert '|'.join(d['opensearch']['sizes']({**a, 'e': 'opensearch'}, 'sizes')) == 'orders\t12\t3'
    elif check == 'searchSql':
        es = ','.join(':'.join(map(str, r)) for r in d['elasticsearch']['sql']({**a, 'e': 'elasticsearch', 'sql': 'SELECT org FROM orders;'}, 'sql'))
        os_ = ','.join(':'.join(map(str, r)) for r in d['opensearch']['sql']({**a, 'e': 'opensearch', 'sql': 'SELECT org FROM orders'}, 'sql'))
        s = ds['sql']
        assert es == 'a:1,b:2,d:4' and os_ == 'c:3' and s[0].startswith('http://h:1/_sql?format=json ') and '"query":"SELECT org FROM orders"' in s[0]
        assert s[1] == 'http://h:1/_sql?format=json {"cursor":"c1"}' and s[2].startswith('http://h:1/_plugins/_sql ') and not d['redis'].get('sql')
    else:
        assert not d['redis'].get('supportsMarks') and not d['elasticsearch'].get('supportsTemp')


# ---- transcripts: every read through the transcript adapter; none says UNSUPPORTED for agent-meta
@pytest.mark.parametrize('check', ['wfdirs', 'find', 'meta', 'unsupported'])
def test_transcript_adapter(kit_env, tmp_path, monkeypatch, check):
    from _kit import adapters
    wf = tmp_path / 'tx' / 's1' / 'subagents' / 'workflows' / 'wf1'
    wf.mkdir(parents=True)
    (wf / 'agent-a1b2c3d4e5f6a.meta.json').write_text('{"description":"x1 build"}', encoding='utf-8')
    (wf / 'agent-a1.jsonl').write_text('marker-tx-77\n', encoding='utf-8')
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(tmp_path / 'tx'))
    _need('transcript', 'claude')
    if check == 'wfdirs':
        assert 'wf1' in [osp.basename(str(x)) for x in kitfn('_kit.status', 'workflow_dirs')()]
    elif check == 'find':
        assert str(kitfn('bossy.lib.supervise_report', 'find_transcript')('marker-tx-77', 'agent-*.jsonl')).endswith('agent-a1.jsonl')
    elif check == 'meta':
        assert osp.basename(str(adapters.invoke('transcript', 'claude', 'agent-meta', {'id': 'a1b2c3d4e5f6a'}))) == 'agent-a1b2c3d4e5f6a.meta.json'
    else:
        _need('transcript', 'none')
        with pytest.raises(adapters.Unsupported, match='^UNSUPPORTED transcript/none/agent-meta'):
            adapters.invoke('transcript', 'none', 'agent-meta', {'id': 'a1'})


# ---- device registry (parity.json device): android every ui action, ios all but photo / mic through idb, none none
def test_device_registry(kit_conf, fake_exe, capsys, monkeypatch):
    from _kit import adapters
    kit_conf({'devices': {'type': 'ios'}})
    monkeypatch.setattr('pokey.lib.ui_ios.which', lambda n: n)   # fake_exe fakes the run, not the PATH lookup
    for d in ('android', 'ios', 'none'):
        _need('device', d, 'pokey.lib.ui')
    idb = fake_exe('idb', lambda a, i: json.dumps([{'AXLabel': 'Save', 'AXUniqueId': 'save-btn', 'type': 'Button', 'frame': {'x': 10, 'y': 20, 'width': 100, 'height': 40}},
                                                   {'AXLabel': None, 'AXValue': '', 'AXUniqueId': 'name', 'type': 'TextField', 'frame': {'x': 0, 'y': 100, 'width': 200, 'height': 30}}])
                   if len(a) > 1 and a[1] == 'describe-all' else '')
    dv = adapters.ADAPTERS['device']
    ui = kitfn('pokey.lib.ui', 'ui_call')
    out = '\n'.join(x for args in (['dump'], ['tap', 'Save'], ['tapid', 'name'], ['key', 'KEYCODE_ENTER'], ['clear', '2'], ['swipe', '1', '2', '3', '4']) for x in ui(*args))
    codes = {}
    for args in (['tap', 'Missing'], ['photo']):   # a missing element fails (exit 1), not a silent success; photo is not an ios action (2)
        with pytest.raises(SystemExit) as e:
            ui(*args)
        codes[args[0]] = e.value.code
    err = capsys.readouterr().out
    assert (len(dv['android']), len(dv['ios']), len(dv['none'])) == (15, 13, 0) and codes == {'tap': 1, 'photo': 2} and 'NOT FOUND: Missing' in err
    assert 'Save @(60,40) #save-btn' in out and '@(100,115) [edit] #name' in out and "tapped 'Save' at 60,40" in out and 'tapped #name at 100,115' in out
    assert ';'.join(c[len('idb '):] for c in idb) == 'ui describe-all --json;ui describe-all --json;ui tap 60 40;ui describe-all --json;ui tap 100 115;ui key 40;ui key-sequence 42 42;ui swipe 1 2 3 4 --duration 0.4;ui describe-all --json'
    assert 'ios: no ui photo (a Simulator has no camera and no audio injection): use clear | dump | key | log | openurl' in err


# ---- browser engines (parity.json browser-engine): chrome reuses its CDP session; the Playwright engines a browser server per login
@pytest.fixture
def engines(kit_env):
    from _kit import adapters
    for e in ('chrome', 'chromium', 'firefox', 'webkit'):
        _need('browser-engine', e, 'pokey.lib.engine_playwright')
    return adapters.ADAPTERS['browser-engine']


def test_browser_engines(engines):
    kinds = ' '.join(f"{k}:{'cdp' if v.get('reuse') is True else ('function' if callable(v.get('reuse')) else type(v.get('reuse')).__name__)}" for k, v in sorted(engines.items()))
    assert kinds == 'chrome:cdp chromium:function firefox:function webkit:function'
    with pytest.raises(RuntimeError, match=r'^browser\.engine nope: unknown \(chrome \| chromium \| firefox \| webkit\)$'):
        kitfn('pokey.lib.engine_playwright', 'engine')('nope')


def test_served_browser(engines, monkeypatch):   # a real headless chromium: one server per login port, reused, gone once kill_session drops its .used
    import psutil, socket, time
    from _kit.paths import kit_path
    from pokey.lib import browser, engine_playwright as ep
    try:
        exe = ep.pw_type('chromium').executable_path
    except RuntimeError as e:   # no Playwright for Python: nothing to serve
        if 'is missing' not in str(e):
            raise
        pytest.skip(f'never here: {e}')
    if not osp.exists(exe):
        pytest.skip('never here: python -m playwright install chromium')
    monkeypatch.setenv('KIT_PW_IDLE_MS', '600000')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    d = kit_path('sessions')
    os.makedirs(d, exist_ok=True)
    tok, held = osp.join(d, f'pw-{port}.token'), []
    try:
        a = ep.pw_served('chromium', {}, {'width': 9, 'height': 9}, [], port, d)
        held = [psutil.Process(c.pid) for c in psutil.net_connections('tcp') if c.pid and c.laddr and c.laddr.port == port and c.status == 'LISTEN']
        held += [k for x in held for k in x.children(recursive=True)]   # chrome children too: the leak was theirs
        for _ in range(20):   # the server writes its token just after the port opens: a client can connect first
            if osp.exists(tok):
                break
            time.sleep(0.25)
        t1 = open(tok, encoding='utf-8').read()
        monkeypatch.setattr(ep, 'spawn_hidden', lambda *x, **k: pytest.fail('the second call spawned a server'))
        b = ep.pw_served('chromium', {}, {'width': 9, 'height': 9}, [], port, d)
        same = open(tok, encoding='utf-8').read() == t1
        for br, _ in (a, b):
            br.close()
    finally:
        browser.kill_session(port)
    for _ in range(30):   # the server polls its .used every 5 s
        if not osp.exists(tok):
            break
        time.sleep(0.5)
    end = time.time() + 60   # the token goes once the tree is killed: a killed browser process took over 15 s to end on a loaded machine
    while (left := [p for p in held if p.is_running()]) and time.time() < end:   # pid and start time: a pid given to another program is none of ours
        time.sleep(0.25)
    assert re.match(r'^[0-9a-f]{48}$', t1) and same and not osp.exists(tok) and not osp.exists(osp.join(d, f'pw-{port}.used'))
    assert held and not left   # the browser server's process tree ends with it


# ---- login surfaces (parity.json login): api, app and web share the login pair: a secret:<name> ref, a profile's login + store secret + tenant
TARGET = {'users': {'qa': ['qa', 'secret:targets/t/qa/password']}, 'profiles': {'admin': {'login': 'root', 'secret': 'targets/t/qa/password', 'fields': {'tenant': 'acme'}}}}


def test_login_surfaces(kit_conf, monkeypatch):
    kit_conf({'secrets': {'store': 'env'}})
    monkeypatch.setenv('KIT_SECRET_TARGETS_T_QA_PASSWORD', 'S-1')
    pair = kitfn('pokey.lib.targets', 'login_pair')
    la, lb = pair(TARGET, 'qa'), pair(TARGET, 'admin')
    assert f"{','.join(la['u'])}|{','.join(lb['u'])}|{lb['pf']['fields']['tenant']}" == 'qa,S-1|root,S-1|acme'
    import importlib   # owner dec-totp-user: a local env reads the profile's user row and totp seed as the web login does; a deployed env keeps the store secret
    monkeypatch.setattr(importlib.import_module('pokey.lib.targets'), 'envy_lanes', lambda: [{'lane': 1, 'env': 'local-rm', 'ports': {'web': 4200}},
                                                                                           {'lane': 2, 'env': 'local-rm', 'ports': {'web': 4210}}])
    row = {**TARGET, 'users': {'qa': ['qa', 'R-1', 'SEED']}}
    loc, dep = pair({**row, 'web': 'http://localhost:4200'}, 'admin'), pair({**row, 'web': 'https://staging.example.invalid'}, 'admin')
    assert (loc['u'], loc['otp'], dep['u'], 'otp' in dep) == (['root', 'R-1'], 'SEED', ['root', 'S-1'], False)
    assert pair({**row, 'web': 'http://localhost:4210'}, 'admin')['otp'] == 'SEED'   # every lane of a local env


def test_web_login(kit_conf, monkeypatch):
    kit_conf({'secrets': {'store': 'env'}})
    monkeypatch.setenv('KIT_SECRET_TARGETS_T_QA_PASSWORD', 'W-1')
    m = 'pokey.lib.web_login'
    filled = []

    def step(pg, s, f):
        filled.extend(f(v) for v in (s.get('fill') or {}).values())
    h = {'nav': lambda *a: None, 'on_login': lambda *a: True, 'step': step,
         'fill': lambda s, u, p, tn: str(s).replace('{user}', u).replace('{pass}', p).replace('{tenant}', tn)}
    t = {'web': 'http://x', 'webLogin': {'fields': {'#u': '{user}', '#p': '{pass}@{tenant}'}, 'submit': '#go'}, **TARGET}
    login = kitfn(m, 'login')
    tq, ta = login({}, t, '', 'qa', h), login({}, t, '', 'admin', h)
    assert '|'.join([','.join(filled), str(tq or ''), str(ta or ''), kitfn(m, 'resolve_secret')('plain')]) == 'qa,W-1@,root,W-1@acme||acme|plain'
    with pytest.raises(RuntimeError, match='no user "Admin"'):   # the web login matches -As exactly, as before login_row
        login({}, t, '', 'Admin', h)


# ---- local-env caps off (no localEnv, no devices, no tenants): supervise and health print no WATCH / ACT for lanes, marks, partitions, phones
@pytest.mark.smoke
@pytest.mark.real
def test_local_env_caps_off(run):
    rx = re.compile(r'(?i)lane|mark|tenant|partition|phone|device|local env|envy')
    r = run('bossy', 'supervise', '-Collect', '-Json', env={'KIT_TRACKER_TYPE': 'none'}, timeout=300)   # over supervise.sweepBudgetSec (240) + the dashboard
    j = json.loads(r.stdout)
    whats = '\n'.join(str(f.get('what')) for f in j.get('flags') or [])   # the sections and hooks that print them: none skipped, none crashed
    bad = re.findall(r'budget: skipped .*?\b(?:guards|flags)\b.*; slowest:|(?m:^)(?:guards|flags) section failed.*', whats)
    assert not bad + re.findall(r'(?m)^hook \S+:supervise_(?:guard|flags)_\S+ .*', r.stderr)
    fl = [f"{f.get('level')} {f.get('kind')} {f.get('what')}" for f in j.get('flags') or [] if f.get('level') in ('WATCH', 'ACT')]
    h = run('bossy', 'health', env={'KIT_TRACKER_TYPE': 'none'})
    hl = [x for x in (h.stdout + h.stderr).splitlines() if re.search(r'\b(WATCH|ACT)\b', x) and rx.search(x) and '"hookSpecificOutput"' not in x]   # the injected router text is no flag
    assert j.get('flags') is not None and not [x for x in fl if rx.search(x)] and not hl


def test_migration_verbs_accept_args_and_verb():
    """Every migration adapter verb binds (a, verb), and repo_check / discovered_set bind (a)."""
    import importlib, inspect
    from _kit import adapters
    lb = importlib.import_module('crafty.lib.liquibase')   # kitlib/crafty/lib/liquibase.py
    if 'liquibase' not in adapters.ADAPTERS.get('migration', {}):
        importlib.reload(lb)   # first imported under another test's swapped registry
    assert adapters.invoke('migration', 'liquibase', 'appendOnly', {'file': 'x.xml'}) is False
    bad =[f'{n}.{v}' for n, ad in adapters.ADAPTERS.get('migration', {}).items() for v, fn in ad.items()
           if callable(fn) and not _binds(inspect.signature(fn), {}, 'v')]
    assert not bad and _binds(inspect.signature(lb.repo_check), {}) and _binds(inspect.signature(lb.discovered_set), {})   # check.py: check(a)


def _binds(sig, *args):
    try:
        sig.bind(*args)
        return True
    except TypeError:
        return False


def test_secret_store_env_file_command(kit_env, monkeypatch, tmp_path):
    from _kit import adapters, net, proc
    from _kit.vendors import secret_store as ss
    monkeypatch.setattr(ss, 'store', lambda: 'env')
    monkeypatch.setenv('KIT_SECRET_TARGETS_LOCAL_A_LOGIN', 'v1')
    assert ss.get('targets/local/a/login') == 'v1' and 'targets/local/a/login' in ss.names('targets/')
    with pytest.raises(adapters.Unsupported):
        ss.set_('x', 'y')
    with pytest.raises(LookupError):
        ss.get('targets/none/b/login')
    assert ss.resolve_ref('secret:targets/local/a/login') == 'v1' and ss.resolve_ref('plain') == 'plain'
    f = tmp_path / 'targets.local.json'
    monkeypatch.setattr(ss, 'store', lambda: 'file')
    monkeypatch.setattr(ss, 'secret_file', lambda: str(f))
    assert ss.set_('targets/local/bob/password', 'pw') == 'stored targets/local/bob/password (store file, value not shown)'
    assert json.loads(f.read_text(encoding='utf-8'))['targets']['local']['users']['bob'] == ['bob', 'pw']
    assert ss.get('targets/local/bob/password') == 'pw' and ss.names() == ['targets/local/bob/login', 'targets/local/bob/password']
    ss.remove('targets/local/bob/login')
    assert ss.names() == []
    with pytest.raises(ValueError):
        ss.get('bad/name')
    seen = []
    monkeypatch.setattr(ss, 'store', lambda: 'command')
    monkeypatch.setattr(ss, 'setting', lambda k, d=None: {'set': 'vault put {name}', 'get': 'vault get {name}'} if k == 'secrets.command' else d)
    monkeypatch.setattr(net, 'net_exe', lambda x, args=(), bucket='': seen.append((x, list(args), os.environ.get('KIT_SECRET_VALUE'))) or proc.ExeResult(0, 'sv\r\n', ''))
    ss.set_('k', 'secret-v')
    assert ss.get('k') == 'sv' and seen[0] == ('vault', ['put', 'k'], 'secret-v') and seen[1][2] is None and 'KIT_SECRET_VALUE' not in os.environ
    assert ss.names() is None and 'skills/pokey/targets.local.json' in ss.secret_paths()
    monkeypatch.setattr(ss, 'setting', lambda k, d=None: 'k/keys.json' if k == 'secrets.command.paths' else d)   # one path as a string, not a list
    assert ss.secret_paths() == ['skills/pokey/targets.local.json', 'k/keys.json']


def test_prior_weight_status_and_assignee(monkeypatch):   # crafty prior: only an open task of the same person stops
    from _kit import tracker as T
    monkeypatch.setattr(T, 'status_is', lambda s, ls, scope='': s.lower() in ('closed', 'in test') and bool({'closed', 'inTest'} & set(ls)))
    me = ['Ann']
    assert T.prior_weight({'status': 'Closed', 'assignees': ['Ann']}, me) == 'status Closed'
    assert T.prior_weight({'status': 'in test', 'assignees': []}, me) == 'status in test'
    assert T.prior_weight({'status': 'open', 'assignees': [{'id': '7', 'username': 'Bob'}]}, me) == "another person's"
    assert T.prior_weight({'status': 'open', 'assignees': [{'id': '7', 'username': 'ann'}]}, me) == ''   # rows: {id, username}
    assert T.prior_weight({'status': 'open', 'assignees': ['Bob']}, []) == ''   # unassigned task: any open match stops


# ---- tracker outbox on any tracker adapter
def _outbox(kit_env, monkeypatch):
    from _kit import adapters
    from _kit.paths import kit_path
    monkeypatch.setenv('KIT_NET_TRIES', '1')
    fails = {'v': 'dial tcp: lookup api.example: no such host'}

    def status(a, verb):
        if fails['v']:
            raise RuntimeError(fails['v'])
        return 'ok'
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {'status': status})
    kitfn('_kit.tracker', 'init')('fake')
    st = kitfn('_kit.tracker', 'set_status')
    from crafty.lib import task_status
    seen, sw = [], task_status.status_write
    monkeypatch.setitem(task_status._SCOPES, 'set', {})   # what this process wrote: per case
    monkeypatch.setattr(task_status, 'status_write', lambda i, s, back, was: seen.append(back) or sw(i, s, back, was))
    q = st('o/r#9', 'inTest', deployed='deploy-intest', back='the owner said so')
    res = {'queued': str(q).startswith('QUEUED') and osp.exists(kit_path('outbox'))}
    fails['v'] = ''
    s = list(kitfn('_kit.tracker', 'flush_outbox')() or [])
    res['sent'] = bool(s) and str(s[0]).startswith('SENT status o/r#9') and seen[-1] == 'the owner said so' and not osp.exists(kit_path('outbox'))
    fails['v'] = 'no issue 9 in o/r (HTTP 404)'
    task_status._SCOPES['set'].clear()
    try:
        st('o/r#9', 'inTest', deployed='deploy-intest')
        res['real'] = False
    except Exception:
        res['real'] = not osp.exists(kit_path('outbox'))
    return res


def test_outbox_cut_or_stopped_sends_each_comment_once(kit_env, monkeypatch):
    """A replay cut after its comment landed, then a stop, then a start: each comment is there once; an unreadable line is kept aside."""
    from _kit import jsonio, paths, stops
    there = []

    def comment(a, verb):
        there.append(a['text'])
        if len(there) == 2:   # the process ends here: sent, not settled
            raise KeyboardInterrupt
        return 'ok'
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('tracker', {}), 'fake', {'comment': comment, 'comments': lambda a, v: [{'text': x} for x in there]})
    kitfn('_kit.tracker', 'init')('fake')
    f = paths.kit_path('outbox', create=True)
    rows = [json.dumps({'op': 'comment', 'id': 'o/r#9', 'arg': f'**note** {n}', 'at': paths.kit_stamp(), 'tries': 1}) for n in ('one', 'two', 'three')]
    jsonio.write_atomic(f, '\n'.join([rows[0], '{cut', *rows[1:]]) + '\n')
    with pytest.raises(KeyboardInterrupt):
        T.flush_outbox()
    s = stops.add_stop('all')
    assert [x.split(' comment')[0] for x in T.flush_outbox()] == ['ALREADY THERE', 'QUEUED'] and len(there) == 2
    stops.clear_stops([s['id']])
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT'] and not osp.exists(f)
    assert [x.split()[-1] for x in there] == ['one', 'two', 'three'] and jsonio.read_text(f + '.bad') == '{cut\n'
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', lambda a, v: [{'text': x, 'date': '2026-01-01 10:00'} for x in there])
    jsonio.write_atomic(f, rows[0] + '\n')   # the same words in an older round are not this comment
    assert [x.split()[0] for x in T.flush_outbox()] == ['SENT']
    now = T.tr_date(int(__import__('time').time() * 1000))   # UTC without a zone: just now in every time zone
    monkeypatch.setitem(adapters.ADAPTERS['tracker']['fake'], 'comments', lambda a, v: [{'text': x, 'date': now} for x in there])
    jsonio.write_atomic(f, rows[0] + '\n')
    assert [x.split()[0] for x in T.flush_outbox()] == ['ALREADY']


@pytest.mark.parametrize('check', ['queued', 'sent', 'real'])
def test_outbox_case_holds(kit_env, monkeypatch, check):
    assert _outbox(kit_env, monkeypatch)[check]
