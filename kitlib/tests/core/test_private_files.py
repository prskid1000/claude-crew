"""_kit/private_files.py: which files hold secrets, the masked view, one key set without showing the others.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area private-files. Exit codes: pytest's."""
import io
import json
import os
import sys

import pytest

from _kit import private_files as pf

ENV = """# local settings
DB_HOST=127.0.0.1
DB_PORT=3306
API_URL=https://api.example.com/v1/items
FEATURE_ON=true
EMPTY=
DB_PASSWORD="hunter-Two2"
export GITHUB_TOKEN=abcdef  # rotate: pass hunter3
# OLD_SECRET=hunter4
# the password is hunter5
REPO_URL=https://bob:hunter6@git.example.com/x.git
SMTP=smtp://mail.example.com?password=hunter7
ODD_NAME=hunter8
SIGNING_KEY="-----BEGIN PRIVATE KEY-----
MIIhunter9=
-----END PRIVATE KEY-----"
LAST=ok
"""
YAML = """spring:
  datasource:
    url: jdbc:mysql://localhost:3306/app?password=hunter1
    username: root
    password: hunter2
  passwords:
    bob: hunter
tokens:
  - hunterthree
env:
  - name: API_TOKEN
    value: hunterfour
  - name: LOG_LEVEL
    value: debug
cert: |
  hunter5
  more: hunter6
port: 8080
"""


def test_views_show_keys_and_plain_values_only():
    v = pf.view(ENV, '.env')
    assert 'hunter' not in v.lower() and 'MII' not in v and 'bob' not in v
    for ln in ('DB_HOST=127.0.0.1', 'DB_PORT=3306', 'API_URL=https://api.example.com/v1/items', 'FEATURE_ON=true', 'EMPTY=', 'DB_PASSWORD=<masked>', '# OLD_SECRET=<masked>', 'LAST=ok', '# local settings'):
        assert ln in v.splitlines(), ln
    y = pf.view(YAML, 'application-local.yml')
    assert 'hunter' not in y and all(x in y for x in ('username: root', 'password: <masked>', 'value: debug', 'port: 8080', 'API_TOKEN'))
    j = json.loads(pf.view(json.dumps({'Settings': [{'OptionName': 'DB_PASSWORD', 'Value': 'hunter'}, {'OptionName': 'PORT', 'Value': '80'}], 'auth': {'password': {'a': 'hunter'}}, 'on': True}), ''))   # a CLI's output
    assert [x['Value'] for x in j['Settings']] == [pf.MASK, '80'] and j['auth']['password']['a'] == pf.MASK and j['on'] is True
    for text, leaf in (('DB_PW=hunter\nWIFI_PSK=hunter\nSEED=hunter\nAUTH_CODE=hunter\nMNEMONIC="witch hunter"\nDB_CREDS=hunter\nA_TOKEN=x1Yz # was hunter\n', '.env'), ('[passwords]\ndb = "hunter"\n', 'secrets.toml'), ('- name: API_TOKEN\n  value: hunter\n', ''),
                       ('passwords:\n  db: hunter\n', ''), ('items:\n  - kind: Secret\n    data:\n      db: hunter\n', 'x.yml'), ('{"args": ["--password", "hunter"]}', 'credentials.json'), ('tokens:  # per env\n  db: hunter\n', ''), ('tokens: &p\n  db: hunter\n', 'secrets.yml'), ('[tokens] # x\ndb = "hunter"\n', 'secrets.toml'), ('[secrets/prod]\ndb = hunter\n', 'secrets.ini'),
                       ('args:\n  - --api-token\n  - hunter\n', 'x.yml'), ('DBPW=hunter\n# old psk hunter\n', '.env'), ('dbPw: hunter\njwtKey: hunter\n', 'x.yml'), ('hunter2\n', 'secret.txt'), ('| admin | hunter2 |\n# Logins hunter3x\n', 'n.local.md'), ('{hunter2', 'x.json'), ('//r.example.com/:_authToken=hunter2\n', '.npmrc'), ('hunter2Token9x\n', 'id_rsa'),
                       ('OPTS=--password hunter\nB=mysql -u root -p hunter\n', '.env'), ('A=--spring.datasource.password hunter\nB=x,--password hunter\nC=mysql -u root -phunter\nD=x,-phunter\nE=/password hunter\n', '.env'), ('{"args": ["--password:", "hunter"]}', 'credentials.json'), ('{"args": ["--db.password", "hunter"]}', 'credentials.json'), ('args:\n  - --password hunter\n  - -p\n  - hunter\n', 'x.yml'), ('{"a": "x --password hunter", "args": ["-p", "hunter"]}', 'credentials.json'),   # a word after a flag
                       ('password: &p |\n  user: hunter\n', 'x.yml'), ('tokens: !t &p\n  db: hunter\n', 'x.yml'), ('tokens: {\n  db: hunter\n}\n', 'x.yml'), ('a: { tokens: {\n    db: hunter }}\n', 'x.yml')):
        assert 'hunter' not in pf.view(text, leaf), text
    assert pf.view('OPTS=--port 80 -p 8080\n', '.env') == 'OPTS=--port 80 -p 8080' and '"D:/x"' in pf.view('{"args": ["-p", "D:/x"]}', 'credentials.json') and pf.view('a: {\n  b: ok\n', 'x.yml').endswith('b: ok')
    assert [pf._parent('a', v) for v in ('', '&p', '{', '{ tokens: {', '{b: 1}', 'x')] == ['a', 'a', 'a', 'secret', '', '']


@pytest.mark.parametrize('name, text, want', [
    ('.env', 'A=1\n', 'values'), ('e.pem', 'x', 'values'), ('ca.pem', '# Root\n-----BEGIN CERTIFICATE-----\nQUJD\n-----END CERTIFICATE-----\n', ''), ('ca.pem', '-----BEGIN CERTIFICATE-----\nQUJD\n-----END CERTIFICATE-----\nkey: x\n', 'values'), ('.env.example', 'DB_PASSWORD=x1y2z3\n', ''), ('SecretStore.java', 'token = "abc123def"', ''),
    ('settings.local.json', '{"permissions": {"allow": ["Bash(ls *)"], "defaultMode": "bypassPermissions"}}', ''), ('kit.local.json', '{"usage": {"bigResultTokens": 8000}, "tokenEnv": "GIT_TOKEN", "store": "secret:a/b"}', ''),
    ('settings.local.json', '{"permissions": {"allow": ["Bash(export PGPASSWORD=hunter22 psql)"]}}', 'values'), ('kit.local.json', '{"a": {"password": "hunter"}}', 'values'),
    ('kit.local.json', '{"login": {"pin": "1234"}}', 'values'), ('application-local.yml', 'db:\n  password: ${DB_PASSWORD}\n', ''), ('application-local.yml', 'db:\n  password: hunter\n', 'values'),
    ('application-local.yml', 'db:\n  password: ${DB_PASSWORD:hunter}\n', 'values'), ('rules.local.md', '# Rules\n- Never print a password or a token.\n', ''), ('x.local.json', '{broken', 'values'),
    ('a.local.json', '{"secret_key": "hunter"}', 'values'), ('a.local.yml', 'tokens:\n  - hunter\n', 'values'), ('id_rsa_work', 'x', 'values'), ('secrets.yml', 'a: hunter\n', 'values'), ('k.p8', 'x', 'values'), ('a.local.yml', 'a: { tokens: {\n    db: hunter }}\n', 'values'), ('mcp.json', '{"args": ["-p", "8080:80", "-p", "@x/server"]}', ''),
    ('a.local.md', '| env | password |\n|---|---|\n| qa | hunter |\n', 'values'), ('a.local.md', '**Password**: hunter\n', 'values'), ('a.local.md', 'the password is hunter\n', 'values'), ('app.local.config', '<add key="DbPassword" value="hunter"/>', 'values'),
    ('a.local.properties', 'db.password hunter\n', 'values'), ('design-tokens.json', '{"tokens": {"color": "blue"}}', ''), ('a.local.yml', 'args:\n  - --api-token\n  - hunter\n', 'values'), ('a.local.toml', '[tokens] # x\ndb = "hunter"\n', 'values'), ('a.local.md', 'db pw: hunter\n', 'values'), ('client_secret.xml', 'x', 'values'), ('credential-check.yaml', 'steps:\n  - tap: Login\n', ''), ('x.local.txt', 'https://bob:hunter2@example.com\n', 'values')])
def test_the_text_decides_for_local_files(tmp_path, name, text, want):
    f = tmp_path / name
    f.write_text(text, encoding='utf-8')
    assert pf.tier(str(f)) == want
    assert pf.tier(str(f), [f.as_posix().lower()]) == 'store'


def test_env_set_shows_no_value(tmp_path, monkeypatch, capsys):
    from _kit.vendors import secret_store
    monkeypatch.setattr(pf, '_stores', lambda: [(tmp_path / 'store.json').as_posix().lower()])
    monkeypatch.setattr(secret_store, 'get', lambda n: 'hunter-9')
    e = tmp_path / '.env'
    e.write_bytes(b'A=1\r\nexport DB_PASSWORD="old one"  # note\r\nB=2')
    run = lambda *a, **k: (pf.env_(*a, **k), capsys.readouterr().out)
    assert run('set', file=str(e), key='DB_PASSWORD', from_store='targets/t/u/password')[0] == 0
    assert run('set', file=str(e), key='NEW_FLAG', value='two words')[0] == 0
    assert e.read_bytes() == b"A=1\r\nexport DB_PASSWORD=hunter-9  # note\r\nB=2\r\nNEW_FLAG='two words'\r\n"
    other = tmp_path / 'b.env'
    assert run('set', file=str(other), key='DB_PASSWORD', from_file=str(e))[0] == 0 and other.read_text() == 'DB_PASSWORD=hunter-9\n'
    for k in (dict(key='NAME', from_store='x'), dict(key='DB_PASSWORD', from_file=str(tmp_path / 'none.env')), dict(key='X', value='a\nB=1'), dict(key='X Y', value='1')):
        rc, out = run('set', file=str(e), **k)
        assert rc == 1 and 'REFUSED' in out and 'hunter' not in out, k
    open_file = tmp_path / 'notes.json'   # a copied secret never lands where anyone reads it
    assert run('set', file=str(open_file), key='DB_PASSWORD', from_store='x')[0] == 1 and not open_file.exists()
    (tmp_path / 'store.json').write_text('{}')
    assert all(run(d, file=str(tmp_path / 'store.json'), key='A', value='1')[0] == 1 for d in ('show', 'set'))
    assert run('show', file=str(e), key='DB_PASSWORD') == (0, 'DB_PASSWORD: set (<masked>  # <masked>)\n') and run('show', file=str(e), key='NOPE') == (1, 'NOPE: not there\n')
    monkeypatch.setattr('sys.stdin', io.StringIO('{"SecretString": "{\\"a\\": 1}", "Name": "x"}'))
    assert pf.MASK in run('show', file='-')[1]
    y = tmp_path / 'application-local.yml'
    y.write_text('db:\n  url: x\n  password: old\n', encoding='utf-8')
    assert run('set', file=str(y), key='db.password', value='new')[0] == 0 and run('set', file=str(y), key='mail.host', value='h')[0] == 0
    assert run('set', file=str(y), key='db.pool.size', value='012')[0] == 0
    assert y.read_text() == 'db:\n  pool:\n    size: "012"\n  url: x\n  password: new\nmail:\n  host: h\n'
    j = tmp_path / 'a.local.json'
    assert run('set', file=str(j), key='a.on', value='true')[0] == 0 and json.loads(j.read_text()) == {'a': {'on': True}}
    assert pf.env_('set', file=str(e)) == 2
    j.write_text('{"token": "q", "db.pw": "old"}', encoding='utf-8')   # a stored value the view would show is refused; a flat key stays flat, a text stays one
    assert run('set', file=str(j), key='tokenUrl', from_store='x')[0] == 1 and 'tokenUrl' not in j.read_text()
    assert run('set', file=str(j), key='db.pw', value='654')[0] == 0 and json.loads(j.read_text())['db.pw'] == '654'
    assert [p.name for p in tmp_path.glob('*.env.*')] == []


def test_env_drop_deletes_only_seen_comment_lines_of_an_own_worktree(tmp_path, monkeypatch, capsys):
    from _kit import paths
    monkeypatch.setattr(pf, '_stores', lambda: [])
    for k in ('KIT_AGENT', 'CLAUDE_AGENT'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(paths, 'kit_path', lambda name, *a, **k: str(tmp_path / name))
    mine, slots = tmp_path / 'mine', tmp_path / 'wt-slots'
    for d in (mine, tmp_path / 'other', tmp_path / 'board', slots):
        d.mkdir()
    (tmp_path / 'board/a.json').write_text(json.dumps({'agent': 'devy-a', 'status': 'working', 'worktrees': [str(mine)]}))
    e, body = mine / '.env', b'A=1\r\n# old hunter2\r\n# DB_PASSWORD=hunter3\r\nB="x\r\n# in hunter4\r\n"\r\nC=y \\\r\n# on hunter5\r\n#last'
    e.write_bytes(body)
    run = lambda lines, f=e, agent='devy-a', **k: (pf.env_('drop', file=str(f), lines=lines, agent=agent, **k), capsys.readouterr().out)
    for lines in ('1-2', '2-4', '5', '8', '0-1', '9-10', '3-2', 'x', '1,2'):   # a setting, a line inside a value, no such line
        rc, out = run(lines)
        assert rc == 1 and 'REFUSED' in out and 'hunter' not in out, lines
    rc, out = run('2-3')
    assert rc == 0 and 'hunter' not in out and '3: # DB_PASSWORD=<masked>' in out and e.read_bytes() == body
    stamp = out.split('-Seen ')[1].strip()
    (tmp_path / 'other/.env').write_text('# x\n')
    (mine / 'n.yml').write_text('# x\n')
    assert [run('1', f=tmp_path / 'other/.env')[0], run('1', f=mine / 'n.yml')[0], run('2-3', agent='devy-b')[0], run('2-3', agent='')[0]] == [1] * 4
    (slots / 'mine.json').write_text(json.dumps({'agent': 'devy-b'}))   # the slot went to another agent
    assert run('2-3', seen=stamp)[0] == 1
    (slots / 'mine.json').write_text(json.dumps({'agent': 'devy-a'}))
    at = int(stamp.split('.')[-1])
    assert run('2', seen=stamp)[0] == 1 and run('9', seen=stamp)[0] == 1   # the stamp is for the lines it showed
    for k in ('KIT_AGENT', 'CLAUDE_AGENT'):   # the caller's own id
        monkeypatch.setenv(k, 'devy-b')
        assert run('2-3', seen=stamp)[0] == 1
        monkeypatch.delenv(k)
    os.utime(e, ns=(1, at + 1000))
    assert run('2-3', seen=stamp)[0] == 1 and e.read_bytes() == body   # it changed since
    os.utime(e, ns=(1, at))
    assert run('2-3', seen=stamp)[0] == 0 and e.read_bytes() == body.replace(b'# old hunter2\r\n# DB_PASSWORD=hunter3\r\n', b'')
    assert pf.env_('drop', file=str(e)) == 2
    for leaf, body in (('.env.yaml', 'a: |\n  b\n# x\n'), ('.envrc', '# x\n')):
        (mine / leaf).write_text(body)
        assert run('1', f=mine / leaf)[0] == 1


@pytest.mark.parametrize('text, line', [('PW=abc\x0c#zebra\nB=1\n', 2), ('PW=abc\x85#zebra\n', 2), ('PW=abc\r#zebra\n', 2), ('DIR=C:\\x\\\nPW="abc\n# zebra\n"\n', 3), ('A="x\n y\\\\"\n# note\nPW="abc\n# zebra\n"\n', 5),
    ('MY KEY="abc\n# zebra\n"\n', 2), ('pw: !!str |\n# zebra\n', 2), ('pw: &a >-\n# zebra\n', 2), ('PW="abc"#"d\n# zebra\n"\n', 2), ('PW="abc\nx"#"d\n# zebra\n"\n', 3), ('[ "abc ]\n# zebra\n"\n', 2), ('[ $(cat <<E ]\n# zebra\nE\n)\n', 2), ('A[0]="abc\n# zebra\n"\n', 2), ('PW=`abc\n# zebra\n`\n', 2), ('PW=abc"def\n# zebra\n"\n', 2), ('PW="a \\" b\n# zebra\n"\n', 2), ('PW=$(cat <<E\n# zebra\nE\n)\n', 2), ('PW=${X:-abc\n# zebra\n}\n', 2), ('pw: |\n  # zebra\n  abc\n', 2), ('[ 1 ] ; cat <<E\n# zebra\nE\n', 2), ("PW='a\\'b\nzebra=ok\n'\n", 2)])
def test_a_hash_line_that_may_be_part_of_a_value_is_no_comment(text, line):
    assert line not in pf._reading(text, False)[0] and 'zebra' not in pf.view(text, '.env')


def test_plain_comments_are_found_and_shown():
    ok = 'A=1  # it\'s\nexport B="x # y" # n\n# one\nC=\'z\'\nK="p\n# in\nq"\n# two\nU=http://h/x#f\n\n# three\n'
    assert pf._reading(ok, False) == ({3, 8, 11}, 0, {6, 7}) and pf._reading('a=b\\\n# in\n# c\nd=it\'s\n# e\n', True) == ({3, 5}, 0, {2})
    seen = pf.view(ok, '.env')
    assert all(x in seen for x in ('# one', '# two', '# three')) and '# in' not in seen
    for t in ('pw abc\\\nzebra=ok\n', 'pw=abc #1\\\n# zebra\n', 'my/pw=abc\\\n# zebra\n'):
        assert 'zebra' not in pf.view(t, 'a.properties'), t
    for v in ('K="a\\nb"', 'P="-----BEGIN X-----\\nabc\\n-----END X-----"', 'CFG={"a":1}', 'D="C:\\a\\b"', "R='^\\d+$'", 'N="${APP}"', 'set -a', 'quick', 'index-servers =', 'export FOO', '//r.example/:_authToken=abc', '@s:registry=https://r.example/', "DSN= # don't set"):
        assert pf._reading(v + '\n# note\n', False)[:2] == ({2}, 0), v   # one line each: what follows is still read
    for leaf, t in (('.my.cnf', '[client]\n!includedir /etc/x\n[mysqld]\nport=3306\n'), ('a.toml', 'l = [\n  "a",\n]\n[b]\nport=3306\n')):
        assert 'port=3306' in pf.view(t, leaf), leaf   # an ini kind: a line no rule knows is masked alone
    odd = pf.view('A=1\n# one\nM=it\'s\nPORT=80\nEMPTY=\n# two\n', '.env')
    assert 'EMPTY=\n' in odd
    assert '# one' in odd and 'PORT=<masked>' in odd and 'two' not in odd   # after a value that may go on: names alone


@pytest.mark.parametrize('leaf, text, key, value, want', [
    ('x.yml', 'a:\n# n\n\n    b: 1\n', 'a.c', 'z', 'a:\n    c: z\n# n\n\n    b: 1\n'), ('x.yml', 'a:  # n\n  b: 1\n', 'a.c', 'y', 'a:  # n\n  c: "y"\n  b: 1\n'), ('x.yml', 'a: 1.5\n', 'a', '2.5', 'a: 2.5\n'),
    ('x.json', '{\n  "rate": 1.2\n}', 'rate', '1.5', '{\n  "rate": 1.5\n}'),
    ('a.properties', 'db.password=old #x\n', 'db.password', 'C:\\new', 'db.password=C:\\\\new\n'), ('.env', 'B="x\nA=in\n"\nA=1\nA=2\n', 'A', 'p;w&x', 'B="x\nA=in\n"\nA=1\nA=\'p;w&x\'\n'),
    ('x.yml', 'pin: "054"\n', 'pin', '12', 'pin: "12"\n'), ('x.yml', 'on: false\n', 'on', 'true', 'on: true\n'), ('x.yml', 'a:\n  b: 1\n', 'a.c', 'x', 'a:\n  c: x\n  b: 1\n')])
def test_a_set_keeps_the_format(leaf, text, key, value, want):
    assert pf.with_key(text, leaf, key, value)[0] == want


@pytest.mark.parametrize('text, key', [('token: &p old\n', 'token'), ('a: {b: 1}\n', 'a.c'), ('a: &p\n  b: 1\n', 'a.c'), ('a:\n  - x\n', 'a.c'), ('a:\n- x\nd: 1\n', 'a.c'), ('a:  # n\n  b: 1\n', 'a'), ('a: |\n  b\n', 'a')])
def test_what_one_line_cannot_set_is_refused(text, key):
    with pytest.raises(ValueError):
        pf.with_key(text, 'x.yml', key, 'new')


def test_secret_store_files_denied(tmp_path, monkeypatch):
    """targets.local.json and every secrets.<store>.paths file: denied in any folder; a sibling passes."""
    from crafty import guard_client
    guard_client._kc()   # puts kit_config on the path
    import kit_config

    class Denied(Exception):
        pass
    monkeypatch.setattr(guard_client, 'param', lambda k: 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: {'secrets': {'store': 'Vault', 'vault': {'paths': ['org\\keys.local.json']}}})
    tl = str(tmp_path / 'skills' / 'pokey' / 'targets.local.json')
    read = lambda f: guard_client.private_rule({'tool_input': {'file_path': f}, 'agent_id': 'a', 'agent_type': 'devy'})
    for f in (tl, tl + '.', tl + ' ', tl + '::$DATA', str(tmp_path / 'org' / 'KEYS.local.json')):   # Windows opens each alias as the file
        with pytest.raises(Denied, match='holds test logins'):
            read(f)
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: {'secrets': {'file': {'paths': '../keys.json'}}})   # a string; next to the kit
    with pytest.raises(Denied, match='holds test logins'):
        read(os.path.join(os.path.dirname(guard_client.KIT), 'keys.json'))
    monkeypatch.setattr(kit_config, 'kit_config', lambda kit: (_ for _ in ()).throw(ValueError('bad layer')))   # unreadable settings
    with pytest.raises(Denied, match='holds test logins'):
        read(tl)
    for f in (tmp_path / 'org' / 'notes.json', tmp_path / 'xorg' / 'keys.local.json'):   # a sibling; a folder tail, never a name tail
        f.parent.mkdir()
        f.write_text('{}', encoding='utf-8')
        assert read(str(f)) == ({'file_path': str(f)}, '')


def test_a_guard_crash_line_masks_a_bare_token(monkeypatch):
    from crafty import guard_client
    said, token = [], 'gh' + 'p_' + 'a1B2' * 6
    monkeypatch.setattr(guard_client, '_dying', False)
    monkeypatch.setattr(guard_client, 'log_line', lambda rec: said.append(str(rec)))
    monkeypatch.setattr(guard_client, '_exit', lambda code, out='', err='': said.append(err))
    for text in (f'boom {token}', 'MYSQL_PWD=made-up7 mysql', 'mysql -uroot -pmade-up7 x', 'https://bob:made-up7@h/x', 'password made-up7', 'Cookie: a=1; b=made-up7'):
        said.clear()
        monkeypatch.setattr(guard_client, '_dying', False)
        guard_client.crashed(1, text)
        assert len(said) >= 2 and all('[redacted]' in x and token not in x and 'made-up7' not in x for x in said[:2]), text
    monkeypatch.setitem(sys.modules, '_kit.log', None)   # the mask does not load (a broken paths map): the bare token is hidden still
    monkeypatch.delattr('_kit.log', raising=False)
    said.clear()
    monkeypatch.setattr(guard_client, '_dying', False)
    guard_client.crashed(1, f'boom {token}')
    assert len(said) >= 2 and all(token not in x for x in said[:2])


def test_no_other_agent_starts_a_reader(monkeypatch, tmp_path):
    """A kitty and a new main session read every private file: only the two readers start one, by the Agent tool or the shell."""
    from bossy.lib import kit_admin
    from crafty import guard_client
    from crafty.lib import guard_localenv as gl
    MAIN = {'session_id': 's', 'transcript_path': 'C:/p/s.jsonl'}
    AGENT = lambda t: {**MAIN, 'agent_id': 'a1', **({'agent_type': t} if t else {})}

    class Denied(Exception):
        pass

    def hook(who, kind):
        j = {**who, 'tool_name': 'Agent', 'tool_input': {'subagent_type': kind, 'prompt': 'x'}}
        monkeypatch.setattr(guard_client.sys, 'stdin', type('S', (), {'buffer': io.BytesIO(json.dumps(j).encode())}))
        monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
        monkeypatch.setattr(guard_client, '_exit', lambda *a, **k: (_ for _ in ()).throw(Denied('passed')))
        with pytest.raises(Denied) as e:
            guard_client.main()
        return str(e.value)
    assert all('board msg -To coordinator' in hook(AGENT(t), 'kitty') for t in ('devy', 'briefy', 'general-purpose', '')) and hook(AGENT('devy'), ' Kitty') != 'passed'
    assert {hook(MAIN, 'kitty'), hook(AGENT('kitty'), 'kitty'), hook(AGENT('devy'), 'revy'), hook(AGENT('briefy'), 'revy')} == {'passed'}
    for v in ('0', '00', '1'):   # a crafty.py local step or a session from an agent's shell, whatever its type
        monkeypatch.setenv('KIT_PRIVATE_READER', v)
        assert not guard_client.private_reader(MAIN) and not guard_client.private_reader(AGENT('kitty')) and 'your own terminal' in guard_client.private_why('x')
    monkeypatch.delenv('KIT_PRIVATE_READER')
    run = lambda c, who=AGENT('devy'): gl.check_secrets({'raw': c, 'config': {}, 'hook': {**who, 'cwd': str(tmp_path)}}) or ''
    kit = 'python -X utf8 D:/k/kitlib/crafty/crafty.py local'
    assert gl._claude_start('ls; claude -p hi') == 'claude -p hi'
    env_file = tmp_path / 'env.sh'
    kit_admin.mark_shells(str(env_file))
    kit_admin.mark_shells(str(env_file))
    assert env_file.read_text() == 'export KIT_PRIVATE_READER=0\n'   # once; what a shell passes on to a session it starts
    for c in ('KIT_PRIVATE_READER=1 ./x', 'unset KIT_PRIVATE_READER; ./x', 'env -u KIT_PRIVATE_READER ./x', 'KIT_PRIVATE_READER= ./x', 'env -uKIT_PRIVATE_READER ./x', 'declare +x KIT_PRIVATE_READER; ./x', 'env -i bash -lc "claude -p hi"', '$env:KIT_PRIVATE_READER = 1; ./x'):
        assert 'coordinator' in run(c), c
    for c in ('E=env; $E -u KIT_PRIVATE_READER ./x', 'env "A=x;y" -u KIT_PRIVATE_READER ./x', 'rg "KIT_PRIVATE_READER=1 ./x" f > t; bash t'):
        assert 'coordinator' in run(c), c
    bad = ('docker --context x exec c claude', 'docker exec --detach-keys x c claude', 'systemctl start claude.service', 'sudo crontab - <<E\n0 1 * * * claude -p hi\nE', 'ssh h <<E\nclaude -p hi\nE', '$env:C = "claude"; & $env:C -p hi', 'at now <<E\nclaude -p hi\nE', "crontab - <<'E'\n0 1 * * * claude -p hi\nE", 'echo "@daily claude -p hi" | crontab -', '$x=claude -p hi', '$c = "claude"; & $c -p hi', 'systemctl start claude', 'ssh h systemctl restart claude', 'docker exec -t c claude', 'docker exec -e A=1 c bash -c "claude -p hi"', 'tmux new -s claude claude -p hi', 'cmd /c "C:/Program Files/x/claude.exe" -p hi', 'env -i /x/claude -p hi',
           'claude', 'sch''tasks /create /tn t /tr "claude -p hi" /sc once', 'Register-ScheduledTask -TaskName t -Action (New-ScheduledTaskAction -Execute claude)', '$a = New-ScheduledTaskAction -Execute claude', 'wmic process call create "claude -p hi"', 'systemd-run --user claude -p hi', 'wt claude', 'echo "claude -p hi" | at now', 'echo "0 1 * * * claude -p hi" | crontab -',   # no mark there
           'yarn claude -p hi', 'npm --yes exec claude', 'sudo -u node claude -p hi', 'claude config list', 'node C:/n/node_modules/@anthropic-ai/claude-code -p hi', '''python -c "import subprocess; subprocess.getoutput('claude -p hi')"''',
           'claude -p "hi"', 'echo hi | claude --agent kitty', 'npx claude -p hi', 'npx -y @anthropic-ai/claude-code -p "hi"', 'bunx @anthropic-ai/claude-code@latest -p hi', 'pnpm dlx @anthropic-ai/claude-code -p hi', 'npx -p @anthropic-ai/claude-code claude -p hi',
           'cd x && timeout 60 claude --continue', 'A=1 env -C x claude -p hi', "bash -c 'claude -p hi'", 'echo "claude -p hi" | bash', '(claude -p hi)', 'x=$(claude -p hi)', '"$(which claude)" -p hi', 'C=claude; $C -p hi', 'if true; then claude -p hi; fi', "cat > t.sh <<'E'\nclaude -p hi\nE\nbash t.sh",
           '& "C:/x/claude.exe" -p hi', 'Start-Process claude -ArgumentList "-p hi"', 'cmd /c claude.cmd -p hi', 'node C:/n/node_modules/@anthropic-ai/claude-code/cli.js -p hi', '''python -c "import subprocess; subprocess.run(['claude', '-p', 'hi'])"''', 'claude --version; claude -p hi',
           'start "" claude -p hi', 'cmd //c claude -p hi', 'wsl claude -p hi', 'time -p claude -p hi', 'eval claude -p hi', 'coproc claude -p hi', '> o.txt claude -p hi', '< n.md claude -p', 'f(){ claude -p hi; }; f', 'case x in x) claude -p hi;; esac', 'Start-Job { claude -p hi }', 'cl""aude -p hi', 'cla\\\nude -p hi',
           'tmux new -d "claude -p hi"', 'script -qc "claude -p hi" /dev/null', 'trap "claude -p hi" EXIT', 'fish -c "claude -p hi"', '. <(echo claude -p hi)', 'source /dev/stdin <<< "claude -p hi"', 'alias c=claude; c -p hi', 'for c in claude; do $c -p hi; done', 'find . -name a -exec claude -p hi ;', "git -c alias.x='!claude -p hi' x",
           '''python -c "import subprocess; subprocess.run('npx claude -p hi', shell=True)"''', '''python -c "import subprocess; subprocess.run(['cmd','/c','claude','-p','hi'])"''', '''python -c "import subprocess; subprocess.run(args=['claude','-p','hi'])"''', '''python -c "import os; os.system('cd x && claude -p hi')"''', '''perl -e 'system("claude -p hi")' ''',   # hidden-ok: a typed command
           "python - <<'E'\nimport os\nos.system('claude -p hi')\nE", f'{kit} claude -- -p hi -PromptFile x', f'{kit} claude -Print:false -- -p hi', f'{kit} claude -Print false', f'V=claude; {kit} $V -- -p hi', f'{kit[:-6]} \\\n local claude',   # hidden-ok: a typed command
           f'{kit} claude -- -p hi', f'{kit} claude', f'{kit} claude -PromptFile p.md -- --settings x.json', f'{kit} code')
    for c in bad:
        assert 'coordinator' in run(c) and 'Claude Code session' in run(c), c
        assert not run(c, MAIN) and not run(c, AGENT('kitty')), c
    for c in ('git --no-pager log -S "KIT_PRIVATE_READER=1"', 'git -C "D:/a b" log -S "KIT_PRIVATE_READER=1"', 'timeout 20 rg "KIT_PRIVATE_READER=" kitlib', 'tmux new -s claude', 'tmux new -d -s claude "npm run dev"', 'tmux capture-pane -t claude -p', 'screen -S claude', 'ssh h "tail /var/log/claude"', 'git log -u -S KIT_PRIVATE_READER', 'rg "KIT_PRIVATE_READER=" kitlib', 'git grep -n "KIT_PRIVATE_READER=1"', 'env -i python x/test_claude.py', 'docker exec claude ls', 'systemctl status claude -l', '[ "$c" = "claude" ] && ls',
              'claude --version', 'claude --help | head -5', "git commit -m \"$(cat <<'E'\nfix: x\n\nCo-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>\nE\n)\"", "printf 'x\\n\\nCo-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>' > m; bash x.sh",   # ref-ok: typed commands
              'claude mcp list 2>&1', "grep -rn 'claude' n.md; bash scripts/x.sh", 'rg -n "claude" n.md && powershell -File x.ps1', 'rg -n "crafty.py local claude" n.md', 'git grep -n "crafty.py local claude" -- "*.md"', f'{kit} resolve -Unit claude', f'{kit} bench run -Set x -Against claude', f'{kit} claude \\\n -PromptFile p.md',   # ref-ok: a typed command
              'bash scripts/x.sh claude', 'taskkill //IM claude.exe //F', 'pytest -k claude', 'npx jest claude', 'pkill -f claude', 'curl -s https://example.com/claude', 'git commit -qm "feat!: claude local runs"', 'bash x.sh && echo "claude ok"', 'git grep -n KIT_PRIVATE_READER', 'echo "local env - waive claude runs"', "cat > x.md <<'E'\nthe claude client\nE\npython x.py x.md",
              '''python -c "import subprocess; subprocess.run(['grep', '-rn', 'claude', 'x'])"''', '''sqlite3 x.db "select * from t where a = 'claude'"''', 'docker run --rm --name claude nginx', 'KIT_PRIVATE_READER=0 ./x', 'sch''tasks /query /tn claude', "$n = 'claude'; Get-Process $n", 'env -i ls ~/.claude', 'tmux attach -t claude', 'ssh h systemctl status claude', 'cmd /c where claude', 'watch pgrep claude', 'crontab -l | grep claude',
              'command -v claude; claude --version', "python - <<'E'\nx = 'claude'\nprint(x, run(1))\nE", 'timeout 60 grep -rn claude n.md', 'for c in claude codex; do which $c; done', "ssh h 'bash -lc \"command -v claude; claude --version\"'", 'npx @anthropic-ai/claude-code --version', 'which claude', 'ls ~/.claude', 'cd D:/x/.claude && git status', 'git grep -n "claude -p"', 'grep -n claude n.md', 'npm view @anthropic-ai/claude-code version', 'npm i -g @anthropic-ai/claude-code',
              'git commit -m "docs: how claude -p starts"', "cat > n.md <<'E'\nclaude -p hi\nE", 'python -X utf8 kitlib/bossy/bossy.py board msg -To coordinator -Text "claude -p hi"', f'{kit} run -JobFile j.json -Fnv ab', f'{kit} status', f'{kit} claude -Agent a1 -PromptFile p.md -SchemaFile s.json -AgentType revy', f'{kit} claude -Print'):
        assert not run(c), c


@pytest.mark.real
def test_git_grep_is_refused_when_a_private_file_matches(tmp_path, monkeypatch):
    import subprocess
    from crafty.lib import guard_localenv as gl
    for f, t in (('.env', 'API_KEY=made_up'), ('a.py', 'API_KEY = 1\nother = 2')):
        (tmp_path / f).write_text(t + '\n', encoding='utf-8')
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'b.py').write_text('API_KEY = 1\n', encoding='utf-8')
    for a in (['init', '-q'], ['add', '-A', '-f'], ['-c', 'user.name=t', '-c', 'user.email=t@x.io', 'commit', '-qm', 'x', '--no-gpg-sign']):
        subprocess.run(['git', '-C', str(tmp_path), *a], check=True)
    for a in (['add', '-A', '-f'], ['rm', '-q', '-f', '.npmrc']):   # one only an old commit holds
        if a[0] == 'add':
            (tmp_path / '.npmrc').write_text('zz_old=made_up\n', encoding='utf-8')
        for x in (a, ['-c', 'user.name=t', '-c', 'user.email=t@x.io', 'commit', '-qm', 'x', '--no-gpg-sign']):
            subprocess.run(['git', '-C', str(tmp_path), *x], check=True)
    (tmp_path / 'free.env').write_text('zz_un=made_up\n', encoding='utf-8')
    run = lambda c: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': tmp_path.as_posix()}})
    for c in ('git grep API_KEY', 'git grep -n -i api_key', 'git grep -e API_KEY HEAD', 'git grep -v zzz', f'cd / && git -C {tmp_path.as_posix()} grep made_up', f'cd / && cat {tmp_path.as_posix()}/.env', 'echo $(git grep API_KEY)', 'git grep zz_old HEAD~1', 'git grep zz_old HEAD~1:', 'git grep API_KEY HEAD:', 'git grep --untracked zz_un', 'git grep --no-ind zz_un', 'git grep --extended-regexp "API_KEY=|qqq"',
              'git grep --perl-regexp "API\\w+"', 'git -c grep.extendedRegexp=true grep "API_KEY=|qqq"', 'git rev-list --all | xargs git grep zz_old', 'git -C sub -C .. grep API_KEY', 'git grep zz_old $(git rev-list --all)', "bash -c 'git grep API_KEY'"):
        assert 'rule private-file' in (run(c) or ''), c
    assert not list(filter(run, ('git grep other', 'cd sub && git grep API_KEY', 'git -C sub grep API_KEY', "git grep 'other = 2$'", 'git grep -ne other', 'git grep API_KEY no-such-branch', "git grep API_KEY -- '*.py'", "git grep API_KEY -- ':!.env'", "git diff HEAD -- . ':!.env'", "git grep -n 'other = ' HEAD -- '*.py'", 'git log --grep=API_KEY --oneline')))
    assert 'print it first' in run('cat $(git ls-files)') and 'print it first' not in run('cat .env')
    with monkeypatch.context() as few:   # the $( ) hint of a tree search: only an ls or find list makes the search run here
        few.setattr(gl, '_PRIV_NODES', 1)
        assert 'A $( ) makes' in run('diff -r sub $(ls -d s*)') and 'A $( ) makes' not in run('x=$(git log -1); diff -r sub .')
    assert 'git grep <pattern> <hash> <hash>' in run('git grep zz_old $(git rev-list --all)') and not run('git grep other HEAD HEAD~1 -- sub')   # the call the hint names
    for c in ('for r in sub .; do git -C $r grep API_KEY; done', 'git -C "$r" grep API_KEY; for r in sub; do :; done'):   # a folder not read stays refused
        assert 'rule private-file' in (run(c) or ''), c
    with monkeypatch.context() as few:   # the too-many-files hint, and the call it names
        few.setattr(gl, '_PRIV_NODES', 1)
        assert 'grep -r (not -R)' in run('timeout 20 grep -rn other .') and 'prefix' in gl.check_secrets({'raw': 'grep -rn other .', 'config': {}, 'hook': {'cwd': tmp_path.as_posix()}})
    top, many = tmp_path / 'far' / 'R', tmp_path / 'far' / 'many'   # the session works in another folder
    for f, t in {'conf/.env': 'API_KEY=made_up', 'sub2/.env': 'API_KEY=made_up', 'sub/b.py': 'API_KEY = 1', 'plain/a.py': 'x = 1', 'credential-check.yaml': 'steps:\n  - tap: Login', 'a.local.yml': 'db:\n  password: zz_pw'}.items():
        (top / f).parent.mkdir(parents=True, exist_ok=True)
        (top / f).write_text(t + '\n', encoding='utf-8')
    many.mkdir()
    for n in [f'x{i}.env' for i in range(200)] + ['z.env']:
        (many / n).write_text('API_KEY=made_up\n' if n == 'z.env' else 'A=1\n', encoding='utf-8')
    for r in (top, many):
        for a in (['init', '-q'], ['add', '-A', '-f'], ['-c', 'user.name=t', '-c', 'user.email=t@x.io', 'commit', '-qm', 'x', '--no-gpg-sign']):
            subprocess.run(['git', '-C', str(r), *a], check=True)
    at = lambda d, c: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': d.as_posix()}})
    R, none = top.as_posix(), tmp_path / 'far'
    for d, c in ((none, f'git -C {R} grep API_KEY conf'), (none, f'ls; cd {R}; git grep API_KEY conf'), (none, f'git -C {R} grep API_KEY HEAD conf'), (none, f'git -C {R} grep API_KEY HEAD -- conf'), (none, f'git --git-dir={R}/.git --work-tree={R} grep API_KEY'),
                 *((top / 'plain', f'{x} ..; git grep API_KEY') for x in ('cd', 'Set-Location', 'chdir', 'sl', 'Push-Location', 'pushd')), (top / 'plain', 'env --chdir=.. git grep API_KEY'), (top / 'plain', 'Set-Location -Path:..; git grep API_KEY'), (top / 'plain', 'cd..; git grep API_KEY'), (top / 'plain', 'cd "$(git rev-parse --show-toplevel)"; git grep API_KEY'), (top, 'git "grep" API_KEY'), (top / 'plain', "git -C .. 'grep' API_KEY"), (top, 'git -c alias.g=grep g API_KEY'), (top / 'plain', "git -C .. -c alias.g='-p grep' g API_KEY"), (top / 'plain', 'git config alias.g grep; git -C .. g API_KEY'), (top / 'plain', 'GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.g GIT_CONFIG_VALUE_0=grep git -C .. g API_KEY'), (top / 'plain', 'bash -c "bash -c \\"cd .. && git grep API_KEY\\""'), (top / 'plain', 'mkdir x; cd x; cd ../..; git grep API_KEY'), (top / 'plain', 'install -d x; cd x; cd ../..; git grep API_KEY'), (top / 'plain', '''bash -c "cd .. && bash -c 'git grep API_KEY'"'''), (none, 'cd "$NOT_KNOWN"; git grep API_KEY'), (none, 'git -C "$NOT_KNOWN" grep API_KEY'), (none, 'git clone -q x new; cd new; git grep API_KEY'),
                 (top, 'git grep zz_pw HEAD'), (many, 'git grep API_KEY')):
        assert 'rule private-file' in (at(d, c) or ''), c
    for d, c in ((top, 'git grep tap'), (top, 'git grep tap HEAD'), (top / 'plain', 'cd "$(git rev-parse --show-toplevel)" && git grep zz_none'), (top, 'mkdir -p new_out; cd new_out; git grep zz_none'), (top, 'git log --grep=grep --oneline'), (top, 'git -c alias.s=status s'), (none, f'git -C {R} grep tap HEAD'), (top, 'ls sub2; git -C sub grep API_KEY'), (top, 'git grep API_KEY HEAD -- sub'), (none, f'git -C {R} grep API_KEY sub'), (none, 'cd "$NOT_KNOWN"; git grep API_KEY -- "*.py"')):
        assert not at(d, c), c
    there = lambda p, b: p if ':' in p else f'{b}/{p}'
    folders, unknown = gl._cd_folders('cd sub; cd ..; cd $X', R, R, there, [99])
    assert [os.path.basename(x) for x in folders[1:3]] == ['sub', 'far'] and unknown and gl._git_grep('git grep API_KEY', [R], there, set()).startswith(R)
    from crafty.lib import guard
    real = guard._git
    for verb, c in (('ls-files', 'git grep tap'), ('grep', 'git grep tap HEAD')):   # a git that does not answer
        monkeypatch.setattr(guard, '_git', lambda *a, verb=verb, **k: type(real('--version'))(-1, '', '') if verb in a else real(*a, **k))
        assert 'did not answer' in (at(top, c) or ''), c


@pytest.mark.real
def test_a_script_that_opens_a_private_file_is_refused(tmp_path):
    import subprocess
    from crafty.lib import guard_localenv as gl
    f = tmp_path / 'conf' / 'kit.local.json'
    f.parent.mkdir()
    f.write_text('{"deploy": {"n": 1}, "mail": {"token": "made_up"}}', encoding='utf-8')
    (tmp_path / 'open.local.json').write_text('{"deploy": {"n": 1}}', encoding='utf-8')
    p, d = f.as_posix(), f.parent.as_posix()
    run = lambda c, who='devy': gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': tmp_path.as_posix(), 'agent_id': 'a', 'agent_type': who}}) or ''

    def script(text, name='q.py'):
        (tmp_path / name).write_text(text, encoding='utf-8')
        return f'python -X utf8 {name}' if name.endswith('.py') else f'node {name}'
    for x in (f"import json\nc = json.load(open('{p}'))", f"P = '{p}'\ndef f():\n    return open(P, encoding='utf-8').read()", f"from pathlib import Path\nPath('{p}').read_text()", f"D = '{d}/'\nopen(D + 'kit.local.json', 'r')", f"import os\nopen(os.path.join('{d}', 'kit.local.json'))", f"D = '{d}'\nopen(f'{{D}}/kit.local.json')",
              "open('conf/kit.local.json')", "from pathlib import Path\n(Path(__file__).parent / 'conf' / 'kit.local.json').open()", f"for f in ('a.txt', '{p}'):\n    print(open(f).read())", f"import shutil\nshutil.copy('{p}', 'x.txt')", f"with open(file=r'{p}') as h:\n    h.read()"):
        c = script(x)
        assert 'env show -File' in run(c) and 'q.py:' in run(c) and 'made_up' not in run(c), x
        assert not run(c, 'kitty'), x
    for x in ("from pathlib import Path\nROOT = Path(__file__).resolve().parent\nCFG = ROOT / 'conf' / 'kit.local.json'\nCFG.read_text()", f"def load(p):\n    return open(p)\nload('{p}')", f"PATHS = ['{p}']\nfor q in PATHS:\n    open(q)", f"import os\nopen(os.environ.get('CFG', '{p}'))"):
        assert 'q.py:' in run(script(x)), x
    for x in (f"const p = '{p}'; require('fs').readFileSync(p)", "readFileSync(path.join(__dirname, 'conf', 'kit.local.json'))", "require('./conf/kit.local')"):
        assert 'q.js:' in run(script(x, 'q.js')), x
    assert not run(script(f"// require('{p}')\nrequire('./a')", 'q.js'))
    assert not run(script("s = 'x'\n" + "s = f'{s}{s}'\n" * 300 + "open(s)\nq = 'kit.local.json'"))   # no blow-up
    assert not run(script("x = " + '-' * 50000 + "1\nq = 'kit.local.json'"))   # no crash
    script(f"open('{p}')")
    for c in ('"C:/Program Files/Python312/python.exe" q.py', 'bash -c "python q.py"', 'python -m cProfile q.py', 'python - < q.py'):
        assert 'q.py:' in run(c), c
    script(f"import json\nopen(file='{p}')")
    for c in ('cd conf && python ../q.py', f'timeout 60 python {tmp_path.as_posix()}/q.py a b | head', f'S={tmp_path.as_posix()}; python $S/q.py > o.txt', 'ls; A=1 python -u q.py'):
        assert 'q.py:' in run(c), c
    assert 'q.js:' in run(script(f"const c = JSON.parse(require('fs').readFileSync('{p}', 'utf8'))", 'q.js')) and 'q.js:' in run(script("require('./conf/kit.local.json')", 'q.js'))
    for x in ("open('open.local.json')", f"print('{p}')", f"open('{p}', 'w')", f"open('{p}', mode='a')", "open('gone/.env')", f"import subprocess\nsubprocess.run(['python', 'crafty.py', 'env', 'show', '-File', '{p}'])", f"# open('{p}')\nopen('a.txt')", f"import os\nos.path.exists('{p}')", "open('conf/kit.local.json'"):
        assert not run(script(x)), x
    c = script(f"open('{p}')")
    assert not run('python -m pytest q.py') and not run('ls q.py') and not run('python none.py')
    for a in (['init', '-q'], ['add', 'q.py']):   # a repo's own script loads its settings
        subprocess.run(['git', '-C', str(tmp_path), *a], check=True, capture_output=True)
    assert not run(c)


@pytest.mark.real
def test_a_git_patch_of_a_private_file_is_refused(tmp_path, monkeypatch):
    import subprocess
    from crafty.lib import guard, guard_localenv as gl
    R, far = tmp_path / 'R', tmp_path / 'far'
    far.mkdir()

    def git(*a):
        subprocess.run(['git', '-C', str(R), '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *a], check=True, capture_output=True)

    def put(**files):
        for f, x in files.items():
            f = R / {'env': 'conf/.env', 'a': 'src/a.py', 'open': 'x.local.yml', 'held': 'y.local.yml', 'old': 'old.env'}[f]
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(x, encoding='utf-8')
    R.mkdir()
    git('init', '-q', '-b', 'main')
    base = 'port: 1\n' + 'x: 1\n' * 20
    put(env='PIN=made_up\n', a='x = 1\n', open=base, held=base + 'tokens:\n  - made_up\n', old='PIN=made_up\n')
    git('add', '-A', '-f')
    git('commit', '-qm', 'one')
    put(a='x = 2\n')
    git('commit', '-qam', 'two')
    git('mv', 'old.env', 'plain.txt')
    git('commit', '-qm', 'three')
    git('tag', 'clean')
    put(a='x = 3\n')
    git('commit', '-qam', 'four')
    run = lambda c, d=R: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': d.as_posix(), 'agent_id': 'a', 'agent_type': 'devy'}}) or ''
    r = R.as_posix()
    free = ('git diff', 'git show', 'git show HEAD', 'git log -p -1', 'git show clean:src/a.py', 'git show HEAD~3 --stat', 'git log --oneline', 'git log -p clean..HEAD', 'git diff $(git merge-base clean HEAD)', 'git format-patch -1 --stdout')
    assert not [c for c in free if run(c)]
    put(a='x = 4\n', open=base.replace('port: 1', 'port: 2'))
    assert not [c for c in ('git diff', 'git diff HEAD', 'git diff -U0 | head') if run(c)]   # x.local.yml holds no secret
    git('stash')
    assert not run('git stash show -p')
    git('stash', 'drop')
    put(held=base.replace('port: 1', 'port: 2') + 'tokens:\n  - made_up\n')
    assert 'y.local.yml' in run('git diff')   # its secret is out of the hunk: the file decides, as for a read
    git('checkout', '-q', '.')
    put(env='PIN=made_up2\n', a='x = 5\n')
    for c in ('git diff', 'git diff HEAD', 'git diff -- .', 'git diff --stat -p', 'git --no-pager diff --exit-code', 'git diff --output=o.txt', 'git diff --check -p', 'git diff 2>&1 | head -5', 'git diff </dev/null 2>/dev/null', 'x=$(git diff); echo "$x"', 'bash -c "git diff"', '(cd src && git diff)', 'echo y | git add -p', 'git checkout -p', 'git diff-index -p HEAD', 'if true; then git diff; fi',
              'git show HEAD~3', 'git show HEAD~3 --format=%B -- conf', 'git show HEAD~1', 'git log -p', 'git log --oneline -u -4', 'git log --graph --patch', 'git log -L1,1:old.env', 'git reflog -p', 'git format-patch --stdout HEAD~2', 'git diff HEAD~3 HEAD --diff-filter=R', 'git rev-list --all | xargs git show', 'git -c alias.d=diff d'):
        assert 'rule private-file' in run(c), c
        assert not gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': r, 'agent_id': 'a', 'agent_type': 'kitty'}}), c
    for c in ('for f in src conf; do git diff -- $f; done', 'for r in . none; do git -C $r diff; done', 'git diff -- $(ls -d c*)', 'git diff -- "$D/.env"'):   # a loop's values; a path not known here
        assert 'rule private-file' in run(c), c
    assert not (R / 'o.txt').exists()   # the question writes nothing
    for c in (f'git -C {r} diff', f'cd {r} && git diff', f'cd {r}; git log -p', f'git --git-dir={r}/.git --work-tree={r} diff', 'git -C "$NOT_KNOWN" diff'):
        assert 'rule private-file' in run(c, far), c
    for c in ('git diff --stat', 'git diff --name-only', 'git diff -- src', 'git show $(git log -1 --format=%h)', 'for f in a b; do git diff -- src/$f.py; done', 'for f in $(git diff --name-only | grep py); do git diff -- src/$f; done', "git diff -- ':!conf/.env'", "git diff HEAD -- . ':!/conf/.env'", 'git diff src/a.py', "git diff $UNKNOWN -- '*.py'", 'git show', 'git log -p -1', "git log -p -- '*.py'", 'git status', 'git diff --cached', 'git add -A', 'git log -S made_up --oneline', 'git log -3 --stat', 'git commit -qm "git diff -p"', 'git stash list', 'git diff --quiet'):
        assert not run(c), c
    for c in ('git add -A && git diff --cached', 'git add conf; git diff --staged', 'git commit -qam x && git show', 'git commit -qam x && git log -p -1', 'git stash && git stash show -p', 'git log -wp', 'git diff -wp --stat', 'git log --dd', 'git restore -p --source=HEAD', 'git rev-list --all | git show --stdin', 'git difftool -y -x cat', 'GIT_EDITOR=cat git commit -av', 'git fast-export --all', 'find . -maxdepth 1 -name src -exec git diff \\;',
              'git log -p -S made_up', 'git diff $(git merge-base clean~2 HEAD) HEAD', 'git diff `git rev-parse clean~2` HEAD', 'git log -p $(git merge-base clean~2 HEAD)..HEAD', 'git checkout -q clean~2 && git show', 'git reset -q --hard clean~2; git log -p -1', 'git merge -q HEAD~1 && git diff clean~2 HEAD'):
        assert 'rule private-file' in run(c), c
    for c in ('git add src && git diff --cached', 'git add -A && git diff --cached -- src', 'git add src/a.py && git commit -qm x && git show', 'git checkout -q clean && git log -p clean..HEAD', 'git log --patience', 'D=o; git archive HEAD src | tar -x -C $D', 'git log -p -S zz_none', 'git config alias.st "diff --stat"', 'bash t.sh; echo "next: git diff"', 'gh pr create --title x --body "run bash x.sh, then git diff"', 'git commit -qv -m x', 'git diff no-such-commit'):
        assert not run(c), c
    git('add', '-A')
    assert run('git diff --cached') and run('git status -v') and run('git commit --dry-run -v') and not run('git diff')
    git('stash')
    assert run('git stash show -p') and run('git stash show -p stash@{0}') and run('git stash list -p') and not run('git stash show') and not run('git diff')
    real = guard._git
    monkeypatch.setattr(guard, '_git', lambda *a, **k: type(real('--version'))(-1, '', '') if 'diff' in a else real(*a, **k))
    assert 'did not answer' in run('git diff')


@pytest.mark.real
def test_a_read_that_reaches_no_private_file_passes(tmp_path):   # false denies of 2026-12-24 to 26
    import subprocess
    from crafty.lib import guard_localenv as gl
    S, R = tmp_path / 'session', tmp_path / 'R'
    for f, x in {S / '.env': 'PIN=made_up\n', S / 'both': 'x', R / 'both/.env': 'PIN=made_up\n', R / 'a #b/.env': 'PIN=made_up\n', R / 'conf/.env': 'PIN=made_up\n', R / 'src/a.py': 'x = 1\n'}.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(x, encoding='utf-8')
    git = lambda *a: subprocess.run(['git', '-C', str(R), '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *a], check=True, capture_output=True)
    git('init', '-q', '-b', 'main')
    git('add', '-A', '-f')
    git('commit', '-qm', 'one')
    (R / 'src/a.py').write_text('x = 2\n', encoding='utf-8')
    (R / 'conf/.env').write_text('PIN=made_up2\n', encoding='utf-8')
    git('commit', '-qam', 'two')
    r, s = R.as_posix(), S.as_posix()
    for free, held in (
            ((f'grep -rn "x\\|y" {r}/src/a.py', f'grep -rn x {r}/src 2>/dev/null', f'grep -rn "x # y" {r}/src # z', f'grep -rn \\ #x {r}/src', f'grep -n x -r {r}/src/a.py | head -5'),   # grep -r of one file
             ('grep -rn x', 'grep -rn x 2>/dev/null', 'grep -rn x 2> both | head', 'grep -rn x # both', f'grep -rn x {r}/src "{r}/a #b"', f'grep -rn x {r}/src \\ #x {r}/conf', 'grep -rn x .', 'grep -rn x $D', 'grep -rn -e x', 'grep -rn x .env', f'grep -rn x {r}/src/a.py .', f'grep -rn x {r}', f'grep -rn x {r}/src/a.py; grep -rn x .', f'ls; cd {r}; grep -r PIN both', f'cd {r}/$X; grep -r PIN both',
              *(f'grep -rn {x}' for x in ('x --exclude both', 'x --exclude-from both', '--exclude-dir=n -e both', '--exclude-dir=n -f both', 'x < both', 'x -A 3')), 'ls -d . | xargs grep -rn x both', 'f() { grep -rn "$@" both; }; f PIN .')),   # both: a file in the session's folder, a folder in the repo
            ((f'git -C {r} diff-tree --no-commit-id --name-only -r HEAD', f'cd {r} && git diff-tree --name-only -r HEAD; for f in a b; do echo $f; done | head'), (f'diff -r {r}/conf {r}/src', f'git -C {r} diff-tree -r -p HEAD', f'cd {r} && diff -ru conf src', f'cd {r} && git diff-tree -r --check HEAD', f'cd {r} && git diff-tree --name-only -r HEAD | sed s/^/HEAD:/ | git cat-file --batch',
             *(f'cd {r} && {x} | sed s/^/HEAD:/ | git cat-file --batch' for x in ('{ git diff-tree --name-only -r HEAD; }', 'f() { git diff-tree --name-only -r HEAD; }; f')))),
            ((f"cd {r} && git diff HEAD~1 -- . ':!conf/.env' | sed 's/a/b/'",),   # the file is left out
             (f"cd {r} && git diff HEAD~1 -- . | sed 's/a/b/'", f"cd {r} && git show HEAD:conf/.env ':!conf/.env' | sed p", f"cd {r} && cat ':!conf/.env' conf/.env | sed p", f"cd {r} && git diff HEAD~1 -- . ':!conf/.env' | sed p conf/.env", f"cd {r} && git --literal-pathspecs diff HEAD~1 -- . ':!conf/.env' | sed p", f"cd {r} && git log -p -- conf ':!src' | sed p"))):
        assert not [c for c in free if gl.private_command(c, s)]
        assert not [c for c in held if not gl.private_command(c, s)]


@pytest.mark.real
def test_a_diff_masks_a_secret_only_the_merge_base_holds(tmp_path, capsys):
    import subprocess
    from crafty.lib import diff_parts
    f = tmp_path / 'a.local.json'

    def git(*a):
        subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], check=True, capture_output=True)
    git('init', '-q', '-b', 'main')
    for branch, text in (('', '{"token": "hunter"}'), ('f', '{"port": 2}'), ('main', '{"port": 3}')):
        if branch:
            git('checkout', '-q', *(['-b'] if branch == 'f' else []), branch)
        f.write_text(text + '\n', encoding='utf-8')
        git('add', '-A', '-f')
        git('commit', '-qm', 'x', '--no-gpg-sign')
    diff_parts.diff(repo=str(tmp_path), head='f', base='main', part=1)
    got = capsys.readouterr().out
    assert 'a.local.json' in got and 'hunter' not in got


@pytest.mark.parametrize('start', ['AKIA', 'ASIA'])
def test_an_aws_key_id_is_caught_by_log_mask_precheck_and_view(start):
    from _kit import log
    from crafty.adapters import precheck
    key = start + 'MADEUPKEY0123456'   # split: the kit's own secret scan reads this file
    assert log.mask({'cmd': [f'run --id {key} x']}) == {'cmd': ['run --id [redacted] x']}
    assert precheck.secret_hits(f'+++ b/a.txt\n@@ -0,0 +1 @@\n+id {key}\n') == [('a.txt', 1, 'AWS key')]
    assert pf.SHAPES.search(key) and log.mask('ASIA-PACIFIC ASIA_SOUTHEAST1') == 'ASIA-PACIFIC ASIA_SOUTHEAST1'


def test_a_diff_shows_which_private_keys_changed():
    d = 'diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -1,2 +1,2 @@ X=hunter0\n-DB_PASSWORD=hunter1\n+DB_PASSWORD=hunter2\n+MIIhunterEndsWithEquals1=\n PORT=80\n'
    got = pf.mask_diff(d.format('app/.env') + d.format('a.py'))
    moved = 'diff --git a/.env b/env.txt\nrename from .env\nrename to env.txt\n--- a/.env\n+++ b/env.txt\n@@ -1 +1 @@\n-API_KEY=hunter\n+x: 1\n'
    nested = d.format('a.local.yml').replace('PORT=80', 'passwords:\n+  db: hunter')
    assert 'hunter' not in pf.mask_diff(moved) + pf.mask_diff(nested) and 'hunter' in pf.mask_diff(nested, lambda names: False)
    assert 'hunter' not in got.split('a.py')[0] and '+DB_PASSWORD=<masked>' in got and ' PORT=80' in got and got.endswith(d.format('a.py'))


def test_env_drop_under_another_agents_id_is_denied(tmp_path, monkeypatch):   # guard rule agent-id; a call that only names the command passes
    from crafty.lib import guard_scripts as gs
    (tmp_path / 's' / 'subagents').mkdir(parents=True)
    (tmp_path / 's' / 'subagents' / 'agent-x.jsonl').write_text('{"content": "OK joined\\nRUN-ID: you are devy-a"}\n', encoding='utf-8')
    (tmp_path / 'devy-b.json').write_text('{"agent": "devy-b"}', encoding='utf-8')
    monkeypatch.setattr(gs.paths, 'kit_path', lambda *a, **k: str(tmp_path))
    run = lambda c: gs.check_agent_id({'raw': c, 'hook': {'agent_id': 'x', 'transcript_path': str(tmp_path / 's.jsonl')}})
    d = 'python -X utf8 crafty.py env drop -File .env -Lines 1 -Agent '
    assert 'rule agent-id' in run(d + 'devy-b') and run(d + 'devy-a; git add -A') is None
    for c in ('git add -A && git commit -m "x: crafty.py env drop -Agent <id>"', 'grep -rn -A 3 "crafty.py env drop" kitlib', 'bossy.py board msg -To devy-b -Agent devy-a -Text "crafty.py env drop"'):
        assert run(c) is None, c


@pytest.mark.real
def test_a_search_leaves_the_private_files_out_and_a_direct_read_stays_refused(tmp_path):   # 28 refused searches of 2026-12-28
    import fnmatch
    import shutil
    import subprocess
    from crafty.lib import guard_localenv as gl
    secrets = ('.env', 'conf/app.local.json', 'conf/.ENV.prod', 'deep/er/client_secret.json', 'deep/token.json', '.aws/credentials', 'keys/id_rsa', 'k/server.pem', '.mcp.json', '.envrc')
    for f, x in {**{f: 'PIN=made_up\n' for f in secrets + ('.aws/config',)}, 'src/a.py': 'PIN = load()\n', 'devy-token-fix/b.txt': 'PIN here\n'}.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(x, encoding='utf-8')
    for f in secrets + ('a/config.local.yml', 'a/local.properties', 'a/kit_local.json', 'a/my-token.json', 'x/.docker/config.json', 'a/db.credentials', 'a/Secrets.yaml', 'a/.netrc'):
        folders, leaf = set(f.lower().split('/')[:-1]), f.lower().split('/')[-1]
        assert pf.by_name(f) and (folders & set(pf.SKIP_FOLDERS) or any(fnmatch.fnmatchcase(leaf, g) for g in pf.SKIP_NAMES)), f   # a search never shows more than a read
    run = lambda c, who='devy': gl.check_secrets({'raw': c, 'config': {}, 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_id': 'a', 'agent_type': who}})
    git = shutil.which('git')
    bash = next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))
    sh = lambda c: subprocess.run([bash, '-c', c], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    searches = ['grep -rn PIN .', 'grep -rn PIN . | head -50', 'egrep -r "PIN|x" .', 'fgrep -r PIN .', 'grep -r PIN . 2>/dev/null', "grep -rn --include='.env*' --include='*' PIN .", 'grep -rn PIN -- .',
                f'grep -rn PIN {tmp_path.as_posix()}', 'cd src && grep -rn PIN ..', 'if true; then grep -rn PIN .; fi', 'x=$(grep -rn PIN .); echo "$x"']
    for c in searches + (['rg -uu PIN .', "rg -uu -g '.env*' -g '*' PIN .", 'rg --hidden --no-ignore PIN'] if shutil.which('rg') else []):
        out = run(c)
        assert isinstance(out, dict) and not run(c, 'kitty'), (c, out)
        done = sh(out['prefix'] + c)
        assert 'a.py' in done.stdout and 'b.txt' in done.stdout and 'made_up' not in done.stdout + done.stderr, (c, done.stdout, done.stderr)
    assert "--iglob=!.env*" in run("rg -uu PIN . -g '**/.env'")['prefix']   # ran as typed and printed the .env
    done = sh('rg() { printf "own %s\\n" "$@"; }; ' + run('rg PIN .')['prefix'] + 'rg PIN .')   # an agent shell's rg is a function: it still runs, with the leave-outs
    assert {'own PIN', 'own --iglob=!.env*', 'own --iglob=!**/.aws/**'} <= set(done.stdout.splitlines()), (done.stdout, done.stderr)
    os.makedirs(tmp_path / 'far')
    link = str(tmp_path / 'far' / 'kubelink')
    if os.name == 'nt':
        __import__('_winapi').CreateJunction(str(tmp_path / '.aws'), link)
    else:
        os.symlink(tmp_path / '.aws', link)
    one = str(tmp_path / 'far' / '1link')   # a name that starts with 1 is looked at too
    if os.name == 'nt':
        __import__('_winapi').CreateJunction(str(tmp_path / '.aws'), one)
    else:
        os.symlink(tmp_path / '.aws', one)
    (tmp_path / 'l.txt').write_text('conf/app.local.json', encoding='utf-8')
    for c in ('grep -rn PIN far/kubelink', 'cd far/kubelink && grep -rn PIN .', 'd=$(echo far/kubelink); grep -rn PIN $d', 'd=$(echo .aws); cd $d; grep -rn PIN .', 'grep -rn PIN . $(cat l.txt)',
              'while read -r f || [ "$f" ]; do grep -rn PIN . "$f"; done < l.txt', 'POSIXLY_CORRECT=1 grep -rn PIN .', 'export POSIXLY_CORRECT=1; grep -rn PIN .', 'grep -rn -e PIN -e -- .', 'grep -rn -e PIN . -e'):
        out = run(c)
        done = sh((out['prefix'] if isinstance(out, dict) else 'exit 9; ') + c) if not isinstance(out, str) else None
        assert done is None or 'made_up' not in done.stdout + done.stderr, (c, done.stdout)
    stub = 'rg() { printf "own %s\\n" "$@"; }; '
    pre = run('rg PIN .')['prefix']
    assert sh(stub + pre + 'rg PIN .').stdout.splitlines().count(f'own --iglob=!{pf.SKIP_NAMES[0]}') == 2   # an option left open takes one
    for c in ('rg PIN $(cat l.txt)', 'cd far/kubelink && rg PIN', 'cd far/kubelink && rg -f "$OLDPWD/l.txt"', 'PATH=; rg -uu PIN far/kubelink', 'realpath() { :; }; rg PIN far/kubelink', 'cd far && rg kubelink -e PIN', 'cd far && rg PIN 1link', 'cd far && rg -e PIN 1link'):
        done = sh(stub + pre + c)
        assert 'own ' not in done.stdout and done.returncode == 2, (c, done.returncode, done.stdout, done.stderr)
    for c in ('grep -rn .env .', 'grep -rn ".mcp.json" .', 'grep -rn unset .', 'grep -rn eval src .', 'grep -rn "subprocess" .', 'grep -rn child_process .', 'grep -rn "source " .'):
        out = run(c)
        assert isinstance(out, dict), (c, out)
        assert sh(out['prefix'] + c).returncode in (0, 1), c
    for c in ('grep -rn PIN . ; unset x', 'grep -rn x . $(eval "echo .")'):
        assert isinstance(run(c), str), c
    from crafty.lib import guard
    c = 'grep -rn PIN .; git log --oneline'
    verdict = guard.judge(c, tmp_path.as_posix())
    assert verdict[0] != 'deny' and 'function kit_grep' in verdict[2] and 'head -' in verdict[2], verdict
    done = sh(verdict[2])
    assert 'a.py' in done.stdout and 'made_up' not in done.stdout + done.stderr, done.stdout
    refused = ('cat .env', 'cat .en*', 'cat conf/*.json', 'f=.env; cat $f', 'd=conf; cat "$d/app.local.json"', 'find . -type f -exec cat {} \\;', 'find . -name .env | xargs cat', 'grep PIN .env', 'grep -rn PIN .env',
               'grep -r PIN . .env', 'grep -rn PIN . conf/app.local.json', 'rg PIN .env', 'grep -rn PIN .; cat .env', 'grep -R PIN .', 'grep -rn PIN .aws', 'find . | xargs grep PIN', 'command grep -rn PIN .',
               'timeout 9 grep -rn PIN .', 'bash -c "grep -rn PIN ."', 'grep(){ command grep "$@"; }; grep -r PIN .', 'function grep { command grep "$@"; }; grep -r PIN .', 'unset -f grep; grep -r PIN .',
               'n=grep; unset -f $n; grep -rn PIN .', 'grep -rn x .; kit_grep -rn PIN .', 'eval "x=1"; grep -rn PIN .', 'grep -rn PIN .; python -c "import os; os.system(\'grep -rn PIN .\')"', 'grep -rn PIN .; ./t1.sh', 'grep -rn PIN .; source t1.sh', 'grep -rn PIN .; powershell -NoProfile -c "sls PIN (gci -Force -File)"',   # ref-ok: typed commands   hidden-ok: nothing runs
               "bash <<'E'\ngrep -rn PIN .\nE", "cat <<'E' | bash\ngrep -rn PIN .\nE")
    for c in refused:
        out = run(c)
        assert isinstance(out, str) and 'rule private-file' in out, (c, out)
        assert not run(c, 'kitty'), c


@pytest.mark.real
def test_a_folder_word_is_read_as_bash_reads_it(tmp_path):
    import subprocess
    import time
    from crafty.lib import guard_localenv as gl
    R, C = tmp_path / 'R', tmp_path / 'C'
    for f, t in {R / 'conf/.env': 'API_KEY=made_up', R / 'sub/b.py': 'API_KEY = 1', C / 'a.py': 'API_KEY = 1', C / 'docs/a.md': 'x', C / 'app/[id]/a.md': 'x'}.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(t + '\n', encoding='utf-8')
    for r in (R, C):
        for a in (['init', '-q'], ['add', '-A', '-f'], ['-c', 'user.name=t', '-c', 'user.email=t@x.io', 'commit', '-qm', 'x', '--no-gpg-sign']):
            subprocess.run(['git', '-C', str(r), *a], check=True)
    at = lambda d, c: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'cwd': d.as_posix()}}) or ''
    root, G = R.as_posix(), 'git grep API_KEY'
    F, N = f'{G} FETCH_HEAD', 'git clone -q ../R new && git'
    heads = ['cd ../conf', 'c"d" ../conf', "'c'd ../conf", 'c\\d ../conf', f'HOME={root}/conf; cd', f'OLDPWD={root}/conf; cd -']
    if os.name == 'nt':
        d, rest = root[0].lower(), root[2:]
        heads += [f'cd {p}/conf' for p in (f'///{d}{rest}', f'/./{d}{rest}', f'/usr/../{d}{rest}', f'/tmp/../{d}{rest}', f'/proc/cygdrive/{d}{rest}', '/proc/self/cwd/..', '../' * len(root.split('/')) + f'../{d}{rest}')]
        heads += [f'cd /; cd {d}{rest}/conf']
        import tempfile
        assert os.path.normcase(gl._bash_place('/tmp/a', root)) == os.path.normcase(os.path.join(tempfile.gettempdir(), 'a'))
        up = '../' * (len(root.split('/')) + 1)
        assert 'rule private-file' in at(R, f'cd {up}; cat conf/.env')
        assert not [c for c in (f'cd /; cd {d}{rest}/conf; cat .env', f'OLDPWD={root}/conf; cd -; cat .env') if 'rule private-file' not in at(R / 'sub', c)]
    sub = [f'{h}; {G} HEAD' for h in heads]
    sub += ['cd ../conf; g"it" grep API_KEY', "cd ../conf; g''it grep API_KEY", 'git -C ../con* grep API_KEY', 'git -C ../{conf,x} grep API_KEY',
            'cd ..; r=sub; for r in conf; do git -C $r grep API_KEY; done', f'cd ..; r=sub; for r in conf; do {G} HEAD -- $r; done']
    sub += ['cd ../conf; GIT grep API_KEY'] if os.name == 'nt' else []
    sub += [f'read -p "x y" HOME <<< {root}/conf; cd; {G}', f'while IFS= read -r HOME; do cd; {G}; done <<< {root}/conf', f'cd ~+/../conf; {G}',
            f'cd ..; git grep zzz; {G}', 'cat $(git -C .. ls-files)']
    sub += [f'cd /proc/self/root/{root[0].lower()}{root[2:]}/conf; {G}'] if os.name == 'nt' else []
    sub += [f'printf -v HOME %s {root}/conf; cd; {G}', f'for HOME in {root}/conf; do cd; {G}; done', f'OLDPWD={root}/conf; cd ~-; {G}', f'HOME={root}/conf; cat ~/.env',
            f'CDPATH={root}; cd conf; {G}', f'cd ../co"nf"; {G}', f'cd ../co\\nf; {G}', 'cd ..; r=sub; for r in conf; do D=$r; git -C $D grep API_KEY; done', 'cd ..; r=sub; for r in conf; do cat $r/.env; done',
            'cd ..; r=sub; for r in $(ls -d c*); do git -C $r grep API_KEY; done', f'git --git-dir=../"conf"/../.{G} HEAD']
    assert gl._places('*', root, lambda p, b: f'{b}/{p}', [0])[1]
    there = [f'export GIT_D"IR"={root}/.git; {G} HEAD', f'{N} -C new grep API_KEY', 'git -C ../R worktree add -q --detach ../C/w && git -C w grep API_KEY',
             f'git clone -q --bare ../R b.git && git -C b.{G} HEAD',
             f'git remote add r .; git remote set-url r ../R; git fetch -q r; {G} r/main', f'git -c remote.r.url=../R fetch -q r main; {F}',
             f'git fetch --depth 1 -q file:///{root} main; git grep API_KEY FETCH_HEAD', f'git --git-d"ir"=../R/.{G} HEAD', 'git -c protocol.file.allow=always submodule add -q ../R s; git -C s grep API_KEY',
 f'/mingw64/bin/git fetch -q ../R main; {F}', f'git config remote.r.url ../R; git fetch -q r main; {F}',
             f'git fetch -q -t ../R; {F}', f'git -c url.../R.insteadOf=foo fetch -q foo main; {F}',
             f'bash -c "git fetch -q ../R main; {F}"', f'{N} -c "user.name=A B" -C new grep API_KEY', f'{N} -p -C new grep API_KEY',
             f'{N} -C . -C new grep API_KEY', f'git fetch -q --multiple origin ../R; {F}', f'git --namespace n fetch -q ../R main; {F}',
             f'git -C docs fetch -q ../../R main; {F}']
    there += [f'{h}; git clone -q ../R docs; git -C docs grep API_KEY' for h in ('if true; then rm -rf docs; fi', 'echo a\nrm -rf docs', 'for x in docs; do rm -rf docs; done', '[ -d x ] || { rm -rf docs; }',
              'if false; then :; else rm -rf docs; fi', 'mv -t old docs', 'mv docs{,.bak}')]
    assert not [c for c in sub if 'rule private-file' not in at(R / 'sub', c)] and not [c for c in there if 'rule private-file' not in at(C, c)]
    for c in (f'{G} HEAD', f'cd ../sub && {G}', 'git -C ../su? grep API_KEY', f'HOME={root}; cd ~/sub; {G}', 'cd ../sub; g"it" grep -n API_KEY', 'r=sub; for r in sub; do git -C ../$r grep API_KEY; done', 'git fetch -q origin main && git grep other origin/main',
              'cp b.py c.py; git grep -C 3 other',
              'cp b.py c.py; git -C . -C ../sub diff',
              'echo "read HOME first"; cd ~; git diff', 'read -p "my HOME " x; cd ~; git diff', 'mv b.py c.py; git diff -C 3 --stat', 'git grep "fetch" .'):
        assert not at(R / 'sub', c), c
    for c in (f'{G} HEAD', f'git fetch -q . main && {F}', f'git pull -q; {G}', f"git fetch -q ../R main; {G} FETCH_HEAD -- '*.py'", 'git fetch -t origin docs; git diff', 'rm -rf out; git clone -q https://a.io/a out; cd docs; git grep k', 'cat $(git -C docs ls-files)', 'cp a.py b.py; cd "app/[id]" && git diff', 'mv a.py docs/ 2>/dev/null; mv b.py docs/; cd docs; git diff', 'git fetch -q origin docs && git diff HEAD origin/docs', 'git pull origin main; git log -p -1', 'git remote add docs https://a.io/x; git show HEAD'):
        assert not at(C, c), c
    start = time.monotonic()
    for long in ('cd sub; ' * 40 + 'echo ' + 'a ' * 5000 + '; ' + G, 'c"d" x ' + 'a' * 20000 + '/ ; ' + G, 'HOME=x; ' * 500 + 'cat ' + 'y/z ' * 2000):
        at(C, long)
    assert time.monotonic() - start < 15
