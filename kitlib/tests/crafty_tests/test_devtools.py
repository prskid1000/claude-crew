"""devtools (crafty/devtools.py): its selftest, the scope word, rows by owner, follow-up URLs, spec merge, merge / finish / case gates, testing-doc quality (child python on the kit copy), the wave-brief split check and wave order.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area devtools. Exit codes: pytest's (0 pass, 1 a test failed)."""
import subprocess, sys
import os.path as osp

import pytest

from conftest import clean_env
from helpers import _py, set_json


@pytest.mark.real
@pytest.mark.parametrize('verb', [['selftest'], ['proof', 'selftest']])   # proof: adapters/proof.py's own cases
def test_devtools_selftest_passes(kit, tmp_path, verb):   # devtools.py's own offline selftest (merge states and _final's lines too): a change to it picks this area
    r = subprocess.run([sys.executable, '-X', 'utf8', osp.join(kit, 'kitlib', 'crafty', 'devtools.py'), *verb], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path), timeout=300)
    assert r.returncode == 0 and ('0 failure(s)' in r.stdout or verb[0] == 'proof'), [x[:600] for x in r.stdout.splitlines() if x.startswith('FAIL')] or r.stdout[-600:] + r.stderr[-300:]


def _snippet(tmp_path, code):
    """code under a child python (the test env) -> its last True / False line, else its stderr tail."""
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    return ([x for x in r.stdout.splitlines() if x in ('True', 'False')] or [r.stderr[-300:]])[-1]


@pytest.mark.real
def test_an_unshared_google_doc_is_recorded_and_reused(kit, tmp_path):   # no link is published, and the next run makes no second doc
    (tmp_path / 'r.md').write_text('# Runbook\n\nStep one.\n', encoding='utf-8')
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\n"
            "import devtools as dt\n"
            "seen = []\n"
            "def fake(title, path, parent=None, url=None, tags=(), old_tags=(), **more):\n"
            "    seen.append((url, more))\n"
            "    if len(seen) == 1:\n"
            "        e = SystemExit('not shared'); e.doc = 'https://docs.google.com/document/d/1/edit'; raise e\n"
            "    return url\n"
            "dt.make_doc = fake\n"
            "def run():\n"
            "    try:\n"
            f"        return dt.publish('zz:note', 'T', r'{tmp_path / 'r.md'}')\n"
            "    except SystemExit as e:\n"
            "        return str(e)\n"
            "a = run(); held = dt._pub_read('zz:note'); b = run(); now = dt._pub_read('zz:note')\n"
            "dt.state_write(dt._pub_file('zz:note'), {**now, 'unshared': 'https://docs.google.com/document/d/2/edit'}); run()\n"   # its old url's doc is gone
            "print(a == 'not shared' and held.get('unshared') and not held.get('url') and seen[1] == (held['unshared'], {'reshare': True}) and b == held['unshared'] and 'unshared' not in now and seen[2][0].endswith('/2/edit'))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_scope_word(kit, tmp_path):
    code = (f"import sys, os, datetime; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\n"
            "from _kit import jsonio, log, paths\n"
            "word = {'id': 'd-73', 'gate': 'scope', 'status': 'answered', 'item': 'b7', 'mrs': [], 'by': 'owner', 'source': 'chat', 'answeredAt': datetime.datetime.now().astimezone().isoformat()}\n"
            "jsonio.write_state(os.path.join(paths.kit_path('decisions', create=True), 'd-73.json'), word)\n"
            "log.write_log('decisions-log', 'answered', word)\n"   # as the verb does: a file alone is no word
            "import devtools\n"
            "print(devtools.scope_refusal(['x/y.ts'], ['a/**'], 'b7', what='merge') == '' and 'refused' in devtools.scope_refusal(['x/y.ts'], ['a/**'], 'b6', what='merge'))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_a_timed_out_lookup_is_no_refusal_and_no_pass(kit, tmp_path):
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\n"
            "d._run = lambda *a, **k: 'error: timed out after 10 s'\n"
            "try:\n    d.scope_refusal(['x/y.ts'], ['a/**'], 'b')\n    print(False)\n"
            "except SystemExit as e:\n    print('timed out, run again' in str(e) and 'outside' not in str(e))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_rows_by_owner(kit, tmp_path):
    """rows_by_owner splits case rows into the agent's own and other agents' rows, by owner."""
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\n"
            "s = {'cases': [{'id': 'A1', 'by': 'me'}, {'id': 'A2', 'by': 'devy-2'}]}\n"
            "print(d.rows_by_owner('T', ['A1', 'A2 (T2)', 'A3'], 'me', s) == (['A1', 'A3'], {'devy-2': ['A2 (T2)']}) and d.rows_by_owner('T', ['A2'], '', s) == (['A2'], {}))")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_followups_url_without_group_uses_host_group(kit, tmp_path):
    """An MR URL without a group resolves to <hostGroup>/<repo>; a grouped URL keeps its group."""
    code = (f"import sys; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\nseen = []\n"
            "d.host_group = lambda: 'grp'; d._host = lambda verb, **k: seen.append(k['repo'])\n"
            "for u in ('https://gitlab.com/shop-web/-/merge_requests/7', 'https://gitlab.com/org/shop-web/-/merge_requests/8'):\n"
            "    try: d.followups([], u)\n    except SystemExit: pass\n"
            "print(seen == ['grp/shop-web', 'org/shop-web'])")
    assert _snippet(tmp_path, code) == 'True'


@pytest.mark.real
def test_devtools_spec_merge_and_decision_clash(kit, tmp_path):
    """A reused decision id with another question clashes; merge_spec drops None keys and replaces list sections; show --part: one
    line per entry (rules: id text | acceptance), 40 lines then a 'more: --all' hint; an object part a key per line; --fields: only those keys."""
    code = (f"import sys, io, contextlib; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\nq = {{'decisions': [{{'id': 'D2', 'question': 'q'}}]}}\n"
            "d.spec_rec, d.state_read = (lambda k: {'data': {'rules': [{'id': f'S{i}', 'text': 't', 'acceptance': 'a', 'status': 'removed' if i == 0 else ''} for i in range(45)],"
            " 'decisions': [{'id': 'D1', 'question': 'q', 'why': 'w'}], 'scope': {'in': 'x', 'out': ['y']}}}), (lambda p: {})\n"
            "def sh(*x, part='rules'):\n    with contextlib.redirect_stdout(io.StringIO()) as o:\n        d.spec_cmd(['show', 'T1', '--part', part, *x])\n    return o.getvalue().splitlines()\n"
            "p, pa = sh(), sh('--all')\n"
            "assert sh('--fields', 'id,question', part='decisions') == ['{\"id\": \"D1\", \"question\": \"q\"}'] and sh(part='scope') == ['in: x', 'out: [\"y\"]'], sh(part='scope')\n"
            "print(d.decision_clash(q, {'decisions': [{'id': 'D2', 'question': 'x'}]}) == ['D2'] and not d.decision_clash(q, q) and not d.decision_clash(q, {'decisions': [{'question': 'x'}]})"
            " and d.merge_spec({'i': {'c': 1, 'p': 1}}, {'i': {'l': 1, 'p': None}}) == {'i': {'c': 1, 'l': 1}} and d.merge_spec({'r': {'n': 1}}, {'r': {'t': 1}}, d.SPEC_LISTS) == {'r': {'t': 1}}"
            " and p[0] == 'S1 t | a' and len(p) == 41 and p[-1].startswith('+4 more: --all') and len(pa) == 44)")
    assert _snippet(tmp_path, code) == 'True'


STORES = r'''
import contextlib, io, json, os, sys, time
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
def ends(fn, *a, **k):
    try:
        fn(*a, **k); return ''
    except SystemExit as e:
        return str(e)
text = '{"password": "made up", "n": "caf\u00e9"}'
for enc in ('utf-8', 'utf-16', 'cp1252'):   # each code page a shell writes: masked, the rest kept
    open(enc + '.json', 'w', encoding=enc).write(text)
with contextlib.redirect_stderr(io.StringIO()):
    d.redact_files(['utf-8.json', 'utf-16.json', 'cp1252.json'])
got = [open(e + '.json', encoding=e).read() for e in ('utf-8', 'utf-16', 'cp1252')]
print('RED', all('made up' not in t and json.loads(t)['n'] == 'caf\u00e9' for t in got))
kinds = {'jsonl': '{"password": "made-up-1"}\n{"n": 1}\n', 'ndjson': '{"password": "made-up-1"}\n', 'csv': 'name,note\nbob,password=made-up-1\n', 'html': '<p>password: made-up-1</p>', 'md': 'password: made-up-1\n', 'xml': '<a password="made-up-1"/>', 'yaml': 'password: made-up-1\n'}
for ext, body in kinds.items():
    open('k.' + ext, 'w').write(body)
with contextlib.redirect_stderr(io.StringIO()):
    d.redact_files(['k.' + ext for ext in kinds])
print('KINDS', [ext for ext in kinds if 'made-up' in open('k.' + ext).read()] == [] and '<p>' in open('k.html').read() and '{"n": 1}' in open('k.jsonl').read())
import csv, re   # a mask takes the value only: each row stays a row, each tag stays (review 2026-12-30); ~ = the made-up value (_json_line, _csv, _tag, _markup)
Q = chr(92) + '"'
shapes = [('jsonl', '{"password":"~","n":1}\n'), ('jsonl', '{"body":"{' + Q + 'password' + Q + ':' + Q + '~' + Q + '}","s":200}\n{"password":"~","ok":true}\n'),
          ('csv', 'url,status,ok\nhttps://h/x?token=~,200,true\nhttps://h/y,200,true\n'), ('csv', 'n,password,status\n1,~,200\n2,~,401\n'), ('csv', 'id,body,s\n1,"{""password"":""~"",""n"":1}",200\n'),
          ('html', '<label>Password</label><input type="password" name="password" value="~"><p>next</p>'), ('html', '<table><tr><th>password</th><td>~</td></tr></table>'), ('html', '<p>password: ~</p><p>next</p>'),
          ('html', '<li><b>Password:</b> ~</li>'), ('html', '<a href="https://h/x?token=~">open</a>'), ('html', '<pre>{&quot;password&quot;: &quot;~&quot;, &quot;n&quot;: 1}</pre>'),
          ('xml', '<r><password>~</password><n>bob</n></r>'), ('xml', '<property name="password" value="~"/>'), ('md', '- **Token:** ~\n'),
          ('html', '<style>.password{color:red}</style><p>Token expired. See step 3</p>'), ('yaml', 'password:\n  type: string\n  minLength: 8\n')]
def shape(ext, t):
    return [sorted(json.loads(x)) for x in t.splitlines()] if ext == 'jsonl' else [len(r) for r in csv.reader(t.splitlines())] if ext == 'csv' else re.findall(r'</?[a-z]+', t)
bad = []
for ext, form in shapes:
    body = form.replace('~', 'made-up-1')
    open('s.' + ext, 'w').write(body)
    with contextlib.redirect_stderr(io.StringIO()):
        d.redact_files(['s.' + ext])
    t = open('s.' + ext).read()
    if 'made-up' in t or shape(ext, t) != shape(ext, body) or form == body and t != body:
        bad.append((ext, body, t))
print('KEPT', bad == [], bad)
os.makedirs('pub'); d.kit_path = lambda n, create=False: os.path.abspath('pub'); d.time.sleep = lambda s: None
open('pub/T1_spec.json', 'w').write('{torn')
print('PUB', 'not readable' in ends(d._pub_read, 'T1:spec') and d._pub_read('T2:spec') == {})
ai = '| # | Type | Steps / API call + payload | Expected | Result | Evidence |\n|---|---|---|---|---|---|\n| A1 | negative | a || b | 400 | PASS |  |\n'
print('ROW', 'A1' in ends(d._check_doc, 'testing-ai', 'T1', 'a.md', ai) and 'cells' not in ends(d._check_doc, 'testing-ai', 'T1', 'a.md', ai, prior=[ai]))
os.makedirs('v1'); os.makedirs('v2'); open('v1/1.png', 'w'); open('v2/1.png', 'w')
d.ADAPTERS['report']['t'] = {'evidence': lambda a: {'files': a['files']}}; d.REPORT_TYPE = 't'
print('DUP', all('more than one folder' in ends(d.make_evidence, 'e', ['v1/1.png', 'v2/1.png'], dry=y) for y in (False, True)) and ends(d.make_evidence, 'e', ['v1/1.png', os.path.abspath('v1/1.png')]) == '')
g = d.ADAPTERS['report'].get('gdocs')
if g:
    gm, calls = sys.modules[g['publish'].__module__] if g['publish'].__module__ in sys.modules else None, []
    ns = g['publish'].__globals__
    ns['gws'] = lambda *a, **k: calls.append(a[2]) or {'raw': '503 backendError'}
    open('r.html', 'w').write('x')
    no = ends(g['publish'], {'title': 't', 'path': 'r.html', 'url': 'https://docs.google.com/document/d/OLD/edit'})
print('GDOC', bool(g) and 'Nothing was published' in no and 'create' not in calls)
t0 = time.time()
out = d._run([sys.executable, '-c', "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(20)'])"], write=True, sec=1)
print('TREE', 'timed out' in out and time.time() - t0 < 12)
import subprocess; subprocess.run(['git', 'init', '-q', 'g'])
unread = 'not read' in ends(d.changed_files, 'g', 'main') and d._ui_line_missing('g', 'main', '') == []
d.remote, d.changed_files = (lambda w: ('gitlab', 'g/r')), lambda w, b: ['a'] if b == 'main' else sys.exit('not fetched')
d.CFG['repos'] = [{'name': 'r', 'target': 'main', 'targets': [{'branch': 'rel', 'paths': ['x/**']}]}]
print('BASE', unread and d.target_of('g') == 'main')
d._run = lambda *a, **k: '{"iid": 1}\nwarning: a new version'
one = d._host('mr.get')
long = {'where': 'a.py:1', 'change': 'x ' * 400}
d._mr_read, d.FOOTER = (lambda u, v: ('gitlab', 'g/r', 1, {'title': 't', 'description': '## Follow-ups\n- should-fix: `a.py:1`: ' + ('x ' * 400)[:300] + '\n'})), ''
print('HOST', one == {'iid': 1} and d.followups([long], 'u') == [])
'''


@pytest.mark.real
def test_devtools_stores_keep_secrets_out_and_history_in(kit, tmp_path):
    """Evidence in any code page is redacted; an unreadable record or a failed update of a doc stops the publish; a row with another cell count and
    two files of one name are refused; a CLI that hangs ends with its children; an unfetched base is no empty change, and stops no MR."""
    code = f'KIT = {str(kit)!r}\n' + STORES
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path), env=clean_env(str(tmp_path / 'home')), timeout=60)
    assert [x for x in r.stdout.splitlines() if x[:3] in ('RED', 'PUB', 'ROW', 'DUP', 'GDO', 'TRE', 'BAS', 'HOS', 'KIN', 'KEP')] == ['RED True', 'KINDS True', 'KEPT True []', 'PUB True', 'ROW True', 'DUP True', 'GDOC True', 'TREE True', 'BASE True', 'HOST True'], r.stdout[-600:] + r.stderr[-900:]


def test_prior_is_unknown_when_the_host_does_not_answer(kit_env, monkeypatch):
    """crafty prior: a failed MR read stores no pass; a repo the host does not have, or no host that lists MRs, holds none."""
    from crafty.lib import prior as P, task_items  # noqa: F401  (bound before the fake)
    kept = []
    monkeypatch.setattr(P.jsonio, 'update_task_index', lambda t, fn: kept.append(t))
    monkeypatch.setattr(P.tracker, 'get_task', lambda t: {})
    monkeypatch.setattr(P.tracker, 'similar_tasks', lambda *a: [])
    monkeypatch.setattr(P.host, 'invoke', lambda *a, **k: None)
    monkeypatch.setattr(P.host, 'LAST_ERROR', 'HTTP 502')
    for err in ('HTTP 502', 'glab exit 1: GET merge_requests?search=T1-404: 502 Bad Gateway'):
        monkeypatch.setattr(P.host, 'LAST_ERROR', err)
        with pytest.raises(P.cli.Stop, match='were not read'):
            P.prior('T1', repo='web')
    assert not kept
    for err in ('HTTP 404', 'HTTP 422: The listed users and repositories cannot be searched either because the resources do not exist', 'unknown git host', ''):   # no rerun helps
        monkeypatch.setattr(P.host, 'LAST_ERROR', err)
        assert P.prior('T1', repo='web') == 0 and kept.pop() == 'T1', err


DEVTOOLS_GATES = r'''
import importlib.util, json, os, sys
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
def plug(n):
    sp = importlib.util.spec_from_file_location('t_' + n, f'{KIT}/kitlib/crafty/adapters/{n}.py')
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); m.DT = d
    return m
pc, pf = plug('precheck'), plug('proof')
cfg0 = d.cfg
d.cfg = lambda k, df=None: [r'^Customer-visible change: (Yes|No)\b'] if k == 'mr.requiredLines' else cfg0(k, df)
d._mr_task = lambda *a: ''
pipe = [bool(pc.r_pipeline({'pipeline': {'id': 9, 'status': s, 'sha': 'abc'}})) for s in ('failed', 'canceled', 'running', 'success')] + [bool(pc.r_pipeline({}))]
draft = pc.r_title({'task': 'T1', 'title': 'Draft: fix: x (T1)'}) == [] and pc.r_title({'task': 'T1', 'title': 'Draft: x'}) != []
spec = (d.mr_spec_title({'title': 'feat: x [K-1]', 'draft': True}) == 'Draft: feat: x [K-1]' and d.mr_spec_title({'title': 'Draft: y', 'draft': True}) == 'Draft: y'
        and [d.customer_visible(s) for s in ({'type': 'feat'}, {'type': 'chore'}, {'type': 'fix', 'customerVisible': False}, {'type': 'test', 'customerVisible': 'yes'}, {'title': 'feat(x): y'})] == ['Yes', 'No', 'No', 'Yes', 'Yes']
        and d.render_mr_body({'type': 'fix', 'change': 'c', 'summary': 'Inner.\nCustomer-visible change: No', 'changes': [{'text': 'x'}]}).count('Customer-visible change:') == 1
        and d.check_ok('52 passed') and d.check_ok('passed') and d.check_ok('PASS') and not d.check_ok('52 passed, 1 failed') and not d.check_ok('FAIL')
        and not d.check_ok('passed 10, failed 2') and not d.check_ok('Passed: 48, Failed: 2') and d.check_ok('52 passed, 0 failed')
        and not d.check_ok('10 passed 2 failed 0 skipped') and not d.check_ok('passed with errors') and d.check_ok('52 passed, no failures'))
d.read_tracking = lambda: {'tasks': {'T9': {'mrs': ['a!1', 'b!2']}}}
sib = d.with_siblings(d.render_mr_body({'type': 'fix', 'change': 'c', 'summary': 's'}), 'T9', 'g/a!1')
spec = spec and 'b!2' in sib.split('Sibling')[1] and 'a!1' not in sib.split('Sibling')[1] and 'none' not in sib.split('Sibling')[1].split('\n')[0] and d.with_siblings(sib, 'T9', 'g/a!1') == sib
for said in ('g/b!2', 'https://h/g/b/-/merge_requests/2'):   # one MR, another form: not listed twice
    line = f'- **Sibling MRs:** {said}\n'
    spec = spec and d.with_siblings(line, 'T9', 'g/a!1') == line
d.read_tracking = lambda: {'tasks': {'T9': {'mrs': ['b!2', '7409']}}}   # a number-only ref: added once
once = d.with_siblings('- **Sibling MRs:** none\n', 'T9')
spec = spec and '7409' in once and d.with_siblings(once, 'T9') == once
open_mrs = [[{'web_url': 'https://h/g/r/5', 'iid': 5, 'target_branch': 'main'}]]
d.remote, d._host, d.scope_of, d.scope_note, d.SCOPE_OK = (lambda w: ('gitlab', 'g/r')), (lambda v, **k: open_mrs[0]), (lambda *a: []), (lambda *a: None), 'dec-1'
run0, d._run = d._run, (lambda cmd, **k: 'f/x')
sok = d.mr_scope_ok(TMP)
open_mrs[0] = []
try:
    d.mr_scope_ok(TMP); none = ''
except SystemExit as e:
    none = str(e)
d._run = run0
import contextlib, io
with contextlib.redirect_stdout(io.StringIO()) as ho:
    hrc = d.cases_cmd(['add', '--help'])
ag0 = os.environ.get('CLAUDE_AGENT')   # cases -Agent <id>: the caller's id, as CLAUDE_AGENT
aga = d.agent_arg(['add', 'T1', '-Agent', 'CC', 'c.json']) == ['add', 'T1', 'c.json'] and os.environ.get('CLAUDE_AGENT') == 'CC'
os.environ.pop('CLAUDE_AGENT') if ag0 is None else os.environ.__setitem__('CLAUDE_AGENT', ag0)
sys.argv, d.NO_DOCS = ['devtools.py', 'merge', TMP, '5', '--no-docs', '--help'], ''   # --help is no flag value
with contextlib.redirect_stdout(io.StringIO()) as mo:
    try:
        d._cli(); mrc = None
    except SystemExit as e:
        mrc = e.code
print('MR', pipe == [True, True, False, False, False] and draft and spec and sok.startswith('https://h/g/r/5: scope ok (dec-1') and 'no open MR from f/x' in none
      and hrc == 0 and 'cases add T1 cases-t1.json' in ho.getvalue() and aga and mrc == 0 and d.NO_DOCS == '' and ' merge <worktree>' in mo.getvalue())
bl = pc.merge_loop_gap({'description': 'Summary'}, 'g/r', '7', '')
ok = pc.merge_loop_gap({'description': 'Summary\nCustomer-visible change: No'}, 'g/r', '7', '')
step0, body, lgap = d.step, {'description': 'Customer-visible change: No', 'sha': 'abc1234def'}, {}   # a task with no recorded loop: refused under block, whatever a workflow report claims
d._mr_task, d.local_pass, d.OVERRIDE = (lambda *a: 'T1'), (lambda t: (None, '')), ''
for pol in ('block', 'warn', 'off'):
    d.step = lambda k, *a, pol=pol, **kw: pol if k == 'steps.dev.local' else step0(k, *a, **kw)
    lgap[pol] = pc.merge_loop_gap(body, 'g/r', '7', '')
d.step, d._mr_task = step0, (lambda *a: '')
lp = lambda t: (True, '')
lp.last = {'dir': TMP + '/gone', 'head': 'abc1234'}
d.local_pass, d.OVERRIDE, d.kitlog = lp, '', (lambda *a: None)
gone = pc.finish_lint_gap('T1')
lp.last = {'dir': TMP, 'head': 'abc1234'}
closed = pc.finish_lint_gap('T1')
d.OVERRIDE = 'owner word'
passed = pc.finish_lint_gap('T1')
d.OVERRIDE, lp.last, dcalls = '', {'dir': TMP, 'head': ''}, []   # a merged paired MR: the second (merged-base) scan never lints
pc.mr_targets, pc.merged_base, d.target_of = (lambda *a: []), (lambda *a: 'mb123456'), (lambda w: 'main')
pc.diff_facts = lambda wt, base, head, repo='', lint=True: dcalls.append((base, head, lint)) or {}
pc.finish_lint_gap('T1')
d.state_read = lambda f: {'cases': {'checks': [{'id': 'C1', 'channel': 'ui'}]}}
spec = TMP + '/s.json'
json.dump({'checks': [{'id': 'C1'}, {'id': 'C2'}, {'id': 'C3', 'channel': 'api'}, {'id': 'C4', '_del': True}]}, open(spec, 'w'))
miss = pf.new_checks_without_channel('T1', spec)
d.task_index = lambda tid, fn: fn({})
try:
    d.cases_cmd(['round', 'T1']); rnd = ''
except SystemExit as e:
    rnd = str(e)
d._pub_read = lambda key: {'rounds': [{'body': '| A1 | regression | s | ok | PASS | |'}]}
words = {'T1': 'NO-WORD gate proof T1', 'T2': 'WORD dec-1 (waives local; proof T2): "waive local tests" by standing rule r | question: q', 'T3': 'WORD dec-2 (proof T3): "yes" by owner | question: Allow the scope?',
         'T4': 'WORD dec-3 (proof T4): "yes" by owner | question: Is the local test waived?'}
d._run = lambda cmd, **k: words[cmd[cmd.index('-Item') + 1]]
from devtools import _repro_row
rep = [_repro_row({'task': t})[0] for t in ('T1', 'T2', 'T3', 'T4')]
print('REP', rep == [False, True, False, False])
print('BL', 'precheck BODY-LINES' in bl and bl.endswith('NOT_MERGED') and ok == ''
      and 'no local loop checkpoint' in lgap['block'] and lgap['block'].endswith('NOT_MERGED') and lgap['warn'] == lgap['off'] == '')
print('FIN', 'not readable' in closed and passed == '' and gone == '' and dcalls == [('mb123456', 'HEAD', True), ('origin/main', 'mb123456', False)])
print('CH', miss == ['C2'])
print('RND', 'no case result in round 1' in rnd)
d._pub_read, d.state_read = (lambda key: {'url': f'https://h/{key}'}), (lambda f: {'cases': {'checks': [{'id': 'P1'}]}} if 'P9' in f else {})
ad_set = d.area_docs('S1', {'parent': 'P9'}, {'spec': {'docs': {'testing-ai': 'https://h/ai-set'}}}, None, None)
ad_own = d.area_docs('S1', {'parent': 'P9'}, {'cases': {'checks': [{'id': 'C1'}]}}, None, None)
ad_none = d.area_docs('S1', {'parent': 'P9'}, {}, None, '-')   # '-': no human doc, none taken from the parent
from crafty.lib import task_items
task_items.is_group, task_items.feature_of = (lambda i: i == 'G9'), (lambda i, *h: 'P9')
ad_grp = d.area_docs('S1', {'parent': 'G9'}, {}, None, None)
task_items.feature_of = lambda i, *h: ''
ad_lone = d.area_docs('S1', {'parent': 'G9'}, {'spec': {'docs': {'testing-ai': 'https://h/own'}}}, None, None)   # no feature known: its spec's docs stay
print('AREA', ad_lone[0] == 'https://h/own' and ad_grp[1] == 'https://h/P9:testing-doc' and ad_set[:2] == ('https://h/ai-set', 'https://h/P9:testing-doc') and ad_set[2]['cases']['checks'][0]['id'] == 'P1' and ad_own[:2] == (None, None)
      and ad_none[1] == '-')
'''


@pytest.mark.real
def test_devtools_merge_finish_and_case_gates(kit, tmp_path):
    """MR spec title / draft / visible line, a red head pipeline, mr --scope-ok alone, cases --help; merge needs the required body lines;
    finish needs a readable lint pass; an area subtask without a goals doc takes its spec's or parent's docs and goals; new checks need a
    channel; a round needs case results."""
    code = f'KIT, TMP = {str(kit)!r}, {tmp_path.as_posix()!r}\n' + DEVTOOLS_GATES
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    got = [x for x in r.stdout.splitlines() if x.split(' ')[0] in ('MR', 'REP', 'BL', 'FIN', 'CH', 'RND', 'AREA')]
    assert got == ['MR True', 'REP True', 'BL True', 'FIN True', 'CH True', 'RND True', 'AREA True'], r.stdout[-600:] + r.stderr[-600:]


DOC_QUALITY = r'''
import os, subprocess, sys
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
from devtools import human_doc_gaps, ai_doc_gaps, quality_waived, quality_line
gx = lambda g, *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-C', g, *a], capture_output=True, text=True)
def repo(n, f, t):
    g = os.path.abspath(n); os.makedirs(g); gx(g, 'init', '-q', '-b', 'main'); open(os.path.join(g, f), 'w').write(t)
    gx(g, 'add', '-A'); gx(g, 'commit', '-qm', 'base'); gx(g, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return g
web, api = repo('web', 'index.html', '<a>Orders</a>'), repo('api', 'Svc.java', 'class Svc {}')
open(web + '/App.java', 'w').write('String s = "Backend only";'); os.makedirs(web + '/lang'); open(web + '/lang/en.json', 'w').write('{"x": "Lang only"}'); gx(web, 'add', '-A'); gx(web, 'commit', '-qm', 'java'); gx(web, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
open(web + '/list.html', 'w').write('<button>Save draft</button>'); gx(web, 'add', '-A'); gx(web, 'commit', '-qm', 'ui')
open(api + '/Svc.java', 'w').write('class Svc { int n; }'); gx(api, 'commit', '-qam', 'api')
lp = lambda t: (True, 'round 1 PASS')
d.local_pass, d.target_of, d.read_tracking = lp, (lambda g: 'main'), (lambda: {'tasks': {'T3': {'mrs': ['g/other!9']}}})
d.CFG = {**d.CFG, 'repos': [{'name': 'web', 'checkout': web, 'target': 'main'}]}
lp.last = {'dir': web, 'head': 'HEAD'}; f1 = d.ui_facts('T1')
lp.last = {'dir': api, 'head': 'HEAD'}; f2 = d.ui_facts('T2')
lp.last, d._host = None, (lambda v, **k: {'sha': 'abc', 'target_branch': 'main'} if v == 'mr.get' else {'changes': [{'new_path': 'x.vue', 'diff': '+<b>New</b>'}]})
f3 = d.ui_facts('T3')
d.read_tracking = lambda: {'tasks': {'T4': {'mrs': ['g/other!8', 'g/other!9']}}}   # !8 merged before the round's loop: an earlier round's MR, skipped
lp.last, d._host = {'dir': api, 'head': 'HEAD', 'at': '2026-12-11T10:00:00Z'}, (lambda v, **k: {'sha': 'abc', 'target_branch': 'main', 'merged_at': f"2026-12-1{1 if str(k['n']) == '9' else 0}T11:00:00Z"}
                                                                                if v == 'mr.get' else {'changes': [{'new_path': f"m{k['n']}.vue", 'diff': ''}]})
f4 = d.ui_facts('T4')
d.read_tracking, d.checkout_of = (lambda: {'tasks': {'T5': {'mrs': ['g/web!9']}}}), (lambda r: web)
lp.last, d._host = None, (lambda v, **k: {'sha': 'abc', 'target_branch': 'main'} if v == 'mr.get' else {'changes': [{'new_path': 'late.vue', 'diff': ''}]})
import time
gx(web, 'remote', 'add', 'origin', 'https://h/g/web.git')
real_git, hung = d.kproc.git, []   # a fetch whose child hangs: the limit ends the whole tree, the host's change list is read
d.kproc.git = lambda g, *a, **k: hung.append(1) or real_git(g, '-c', 'alias.hang=!sleep 40', 'hang', timeout=min(2, k['timeout'])) if 'fetch' in a else real_git(g, *a, **k)
t0 = time.time(); f5 = d.ui_facts('T5'); took = time.time() - t0; d.kproc.git = real_git
print('UIF', hung == [1] and f5['ui'] == ['late.vue'] and took < 30 and f1['ui'] == ['list.html'] and f1['has']('Save draft') and f1['has']('Ghost') is False and not f2['ui'] and f2['has']('Orders')
      and f2['has']('Ghost') is False and f2['has']('Backend only') is False and f2['has']('Lang only') and f3['ui'] == ['x.vue'] and f3['has']('New') and f3['has']('Ghost') is None
      and f4['ui'] == ['m9.vue'])
H = ('# Testing: X\n|  |  |\n|---|---|\n| Environment | staging |\n| Logins | planner role |\n| Test data | a list, status: Delivered |\n## Before you start\n'
     "1. Menu > Lists: create the driver's list 'Acme stock' with two rows\n## Checks\n| # | UI steps | Expected on screen | Screenshot | Extra evidence | Result |\n"
     "|---|---|---|---|---|---|\n| T1 | 1. Menu > Lists > All tab: open the first list 2. Open a list with two rows | the Rows column shows 2 for 'Acme stock', 'Delivered' |  |  |  |\n")
d.ui_facts = lambda t: {'ui': ['list.html'], 'has': lambda lb: lb in {'Menu', 'Lists', 'All', 'Rows', 'Status', 'Save'}}
bad = human_doc_gaps(H.replace('| staging |', '|  |').replace('1. Menu > Lists > All tab: open the first list', '1. Open lists').replace('1. Menu > Lists: create', '- create').replace('Rows column', 'Ghost column').replace('two rows\n## Checks', 'two rows, see the Ghost column\n## Checks'), (), 'T1')
plain = H.replace('| a list, status: Delivered |', '| n/a — UI only |').replace("1. Menu > Lists: create the driver's list 'Acme stock' with two rows\n", '').replace(
    '2. Open a list with two rows', '2. Type "Acme Ltd" in the name box 3. Enter a name with spaces 4. Click Save; a toast appears with the text').replace("the Rows column shows 2 for 'Acme stock', 'Delivered'", 'Check Status column shows 2')
print('HUM', not human_doc_gaps(H, (), 'T1') and not human_doc_gaps(plain, (), 'T1') and [g.split(' ')[0] for g in bad] == ['header', 'check(s)', 'the', 'label(s)']
      and "'Acme stock'" not in bad[-1] and d._step1('1. A > B 2. C') == 'A > B')
ai = '# AI\nSetup: n/a\n| # | Type | Steps / API call + payload | Expected | Result | Evidence |\n|---|---|---|---|---|---|\n| A1 (T1) | positive | GET /l | 200 | PASS | [j](https://j) |\n'
d._loop_waived = lambda t: False   # hermetic: no decide check child
ai_wv = ai + '| A2 (T1) | UI | waived, a person checks on staging | n/a | n/a | n/a |\n'
wv_off = len(ai_doc_gaps(ai_wv, H, 'T1'))
d._loop_waived = lambda t: True
wv_on = [x.split(' ')[0] for x in ai_doc_gaps(ai_wv, H, 'T1')]
d._loop_waived = lambda t: False
print('AI', wv_off == 2 and wv_on == ['the'] and len(ai_doc_gaps(ai, H, 'T1')) == 2 and not ai_doc_gaps(ai.replace('n/a', 'list L-7').replace('[j](https://j)', '![a](https://i/a.png)'), H, 'T1')
      and not ai_doc_gaps('', H, 'T1') and d._needs_data(H))
d.QUALITY_OK, d.kitlog = 'a person checks on staging', (lambda *a: None)
print('WAIVE', quality_waived('finish T1', bad) and not quality_waived('finish T1', []) and quality_line(quality_line(H, 'testing-ai'), 'testing-ai').count('Quality check waived') == 1
      and quality_line(H, 'spec') == H)
pubs = {'T1:testing-ai': {'url': 'https://x/a', 'rounds': [{'body': ai}]}, 'T1:testing-doc': {'url': 'https://x/h', 'rounds': [{'body': H}]}}
d._pub_read, d.task_link, d._mr_task, d.PROSE_OK = (lambda k: pubs.get(k, {})), (lambda: 'tracker/t/'), (lambda *a: 'T1'), ''
mq = d._merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'web_url': 'u'}, 'tracker/t/T1')
pubs['T1:testing-doc']['rounds'][0]['body'] = quality_line(H, 'testing-doc')
hq = d.merge_quality_gap('T1', '5')   # a human doc's waiver is for its own gaps
pubs['T1:testing-ai']['rounds'][0]['body'] = quality_line(ai, 'testing-ai')
open('a.md', 'w', encoding='utf-8').write(ai); d.publish = lambda *a, **k: 1 / 0
try:
    d._doc_url('T1', 'testing-ai', 'a.md', check=True); chk = ''
except SystemExit as e:
    chk = str(e)
os.makedirs('pub'); d.kit_path = lambda n, create=False: os.path.abspath('pub')
open('pub/a.json', 'w').write('{"key": "T1:testing-ai", "url": "https://docs.google.com/document/d/AbC-1/edit", "rounds": [{"body": "x"}]}')
gd = d._pub_key_of('https://docs.google.com/document/d/AbC-1/edit?tab=t.0') == 'T1:testing-ai' and d._pub_key_of('https://docs.google.com/document/d/AbC/edit') == ''
print('MERGE', gd and 'no UI case' in mq and mq.endswith('NOT_MERGED') and hq.endswith('NOT_MERGED') and d.merge_quality_gap('T1', '5') == '' and 'no negative row' in chk
      and d._pub_key_of('https://x.invalid/none') == '' and d.publish_gates('T1:spec', 'x.txt', 'x') is None)
'''


@pytest.mark.real
def test_devtools_testing_doc_quality(kit, tmp_path):
    """ui_facts on git repos (changed, unchanged web repo, change list only); human doc: header cells, step-1 path, numbered data
    steps, labels (created records are data); AI doc: a UI case and a Setup with data, none without a doc; --quality-ok waives, logged,
    its line passes merge's AI doc gate; finish's check route refuses before any publish."""
    code = f'KIT = {str(kit)!r}\n' + DOC_QUALITY
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    assert [x for x in r.stdout.splitlines() if x.split(' ')[0] in ('UIF', 'HUM', 'AI', 'WAIVE', 'MERGE')] == ['UIF True', 'HUM True', 'AI True', 'WAIVE True', 'MERGE True'], r.stdout[-600:] + r.stderr[-600:]


def test_devtools_loads_under_a_free_name():
    """devtools.py loads under any module name, and its plugins patch that module, not a copy."""
    import importlib.util, os, sys
    gs = importlib.import_module('crafty.lib.guard_scripts')
    path = os.path.join(os.path.dirname(os.path.dirname(gs.__file__)), 'devtools.py')
    spec = importlib.util.spec_from_file_location('dt_free_name', path)
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ['x']
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    assert 'dt_free_name' not in sys.modules and callable(mod.load_plugins)
    assert mod.auto_merge.__qualname__.startswith('wrap_merge')   # plugins patched the module, not a copy


def test_devtools_names_every_crafty_verb(capsys, monkeypatch):
    import importlib.util, sys
    import crafty.lib.guard_scripts as gs
    at = osp.dirname(osp.dirname(gs.__file__))
    mods = {}
    monkeypatch.setattr(sys, 'argv', ['x'])
    for name in ('crafty', 'devtools'):
        spec = importlib.util.spec_from_file_location(f'{name}_verbs', osp.join(at, f'{name}.py'))
        mods[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mods[name])
    ran = []
    with monkeypatch.context() as m:
        m.setattr(mods['devtools'].subprocess, 'run', lambda args, **k: ran.append(args[-3:]) or type('R', (), {'returncode': 7})())
        sys.argv = ['devtools.py', 'checkpoint', '-Agent', 'a1']
        with pytest.raises(SystemExit) as done:   # forwarded, its exit code kept
            mods['devtools']._cli()
    assert done.value.code == 7 and ran == [['checkpoint', '-Agent', 'a1']]
    for argv in (['prior', 'x'], ['tracker', 'view', 'T1'], ['wt', 'list']):   # read-only: run, not refused
        ran.clear()
        with monkeypatch.context() as m:
            m.setattr(mods['devtools'].subprocess, 'run', lambda args, **k: ran.append(args[-len(argv):]) or type('R', (), {'returncode': 0})())
            sys.argv = ['devtools.py', *argv]
            with pytest.raises(SystemExit) as done:
                mods['devtools']._cli()
        assert done.value.code == 0 and ran == [argv]
    for verb in set(mods['crafty'].VERBS) - {'checkpoint', 'prior', 'diff', 'dir'}:
        sys.argv = ['devtools.py', verb]
        with pytest.raises(SystemExit) as stop:
            mods['devtools']._cli()
        assert stop.value.code == 2 and f'{verb} is a crafty.py verb' in capsys.readouterr().err, verb


# ---- wave-brief split check (owner 2026-11-25): shared files or same repo + task in sequence = refused, nothing written; disjoint = rendered
@pytest.mark.real   # devtools render end to end
def test_wave_brief_split(module_kit, tmp_path):
    def case(nm, ags, ov=''):
        j, md = set_json(tmp_path / f'{nm}.json', {'name': nm, 'today': 'x', 'mandate': ['m'], 'task': 'T1', 'overlaps': ov, 'agents': ags}), tmp_path / f'{nm}.md'
        r = _py(module_kit, 'kitlib/crafty/devtools.py', 'render', 'wave-brief', j, str(md))
        return f"{'wave-brief refused' in r.stdout + r.stderr}/{md.exists()}"
    A = lambda i, it, ar, rp, ps, **kw: dict(id=i, items=it, area=ar, paths=ps, **({'repos': rp} if rp else {}), **kw)
    xrepo = [A('api-a', 'A1', 'a', 'api', ['src/**']), A('web-b', 'A2', 'b', 'web', ['src/**'], dependsOn=['api-a'])]
    got = [case('share', [A('web-a', 'A1', 'a', 'web', ['src/app/**']), A('web-b', 'A2', 'b', 'web', ['src/app/x.ts'])]),
           case('seq', [A('api-a', 'A1', 'a', 'api', ['m1/**']), A('api-b', 'A2', 'b', 'api', ['m2/**'], dependsOn=['api-a'])]),
           case('hook', [A('web-a', 'A1', 'a', 'web', ['src/a/**', 'src/routes.ts']), A('web-b', 'A2', 'b', 'web', ['src/b/**', 'src/routes.ts'])], 'src/routes.ts one-line hook'),
           case('xrepo', xrepo),
           case('num', [A('area-ACC-2', 'A1', 'a', '', ['a/**'])]),
           case('wild', [A('web-a', 'A1', 'a', '', ['**/*.ts']), A('web-b', 'A2', 'b', '', ['src/x.ts'])], 'src one-line hook')]
    assert ' '.join(got) == 'True/False True/False False/True False/True True/False True/False'
    con = tmp_path / 'xrepo.contracts.md'   # a re-render keeps the wave's appended rule changes and decide ask blocks
    con.write_text(con.read_text(encoding='utf-8') + '- C1 rule change\n\n## DECISION NEEDED dec-1 (a, item A1)\n', encoding='utf-8')
    brief = tmp_path / 'xrepo.md'
    brief.write_text(brief.read_text(encoding='utf-8') + '- R1 owner rule change\n', encoding='utf-8')
    assert case('xrepo', xrepo) == 'False/True' and brief.read_text(encoding='utf-8').endswith('- R1 owner rule change\n')
    kept = con.read_text(encoding='utf-8')
    assert kept.count('Rule changes during the wave') == 1 and kept.endswith('- C1 rule change\n\n## DECISION NEEDED dec-1 (a, item A1)\n'), kept


def test_wave_order_contract_never_closes_a_cycle(capsys):
    """A contract consumer that would close a cycle is skipped with a warning; waves follow dependsOn."""
    import ast, re, sys
    src = open(osp.join(osp.dirname(__file__), '..', '..', 'crafty', 'devtools_render.py'), encoding='utf-8').read()
    ns = {'re': re, 'sys': sys}
    exec(compile(ast.Module([n for n in ast.parse(src).body if getattr(n, 'name', '') == 'wave_order'], []), 'wo', 'exec'), ns)
    ag = lambda i, d=(): {'id': i, 'dependsOn': list(d)}
    s = {'agents': [ag('api'), ag('trk'), ag('tools', ['trk', 'api']), ag('web', ['api'])],
         'contracts': [{'name': 'c1', 'producer': 'tools', 'consumers': ['trk Activity label', 'svc NOTE web']},
                       {'name': 'c2', 'producer': 'api', 'consumers': ['web bug confirmation']}]}
    waves, waits = ns['wave_order'](s)
    assert waves == [(1, ['api', 'trk']), (2, ['tools', 'web'])] and waits['trk'] == [] and waits['web'] == ['api'], (waves, waits)
    assert 'contract c1: trk after tools closes a cycle' in capsys.readouterr().err


@pytest.mark.real
def test_devtools_mr_pushes_what_the_open_mr_lacks(kit, tmp_path):
    """push_new: commits the branch on origin lacks go out through wt push before the MR text is written; nothing new: no push; a refused push refuses mr."""
    code = (f"import sys, subprocess, types; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\n"
            "g = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout.strip()\n"
            "g('init', '-q', '--bare', 'o.git'); g('init', '-q', '-b', 'fix/x', 'w'); g('-C', 'w', 'remote', 'add', 'origin', '../o.git')\n"
            "add = lambda: g('-C', 'w', 'commit', '-q', '--allow-empty', '-m', 'c')\n"
            "add(); g('-C', 'w', 'push', '-q', 'origin', 'fix/x')\ncalls, rc = [], [0]\n"
            "def run(exe, args, **k):\n    calls.append(args[3:5])\n    if not rc[0]: g('-C', 'w', 'push', '-q', 'origin', 'fix/x')\n    return types.SimpleNamespace(code=rc[0], out='', err='lint red')\n"
            "d.kproc = types.SimpleNamespace(git=d.kproc.git, python_exe=d.kproc.python_exe, run_exe=run)\n"
            "d.push_new('w', 'fix/x'); none = list(calls)\nadd(); d.push_new('w', 'fix/x'); d.push_new('w', 'fix/x'); one = list(calls)\n"
            "add(); rc[0] = 1\ntry: d.push_new('w', 'fix/x'); no = ''\nexcept SystemExit as e: no = str(e)\n"
            "print(none == [] and one == [['wt', 'push']] and no.startswith('mr refused: the open MR from fix/x lacks commits') and 'lint red' in no)")
    assert _snippet(tmp_path, code) == 'True'


def test_live_hold_says_a_lookup_timed_out(monkeypatch):
    from types import SimpleNamespace as NS
    from crafty.lib import process_gates as pg
    monkeypatch.setattr(pg, 'live_targets', lambda *a, **k: ['prod'])
    monkeypatch.setattr(pg, '_checkout_name', lambda r: 'svc')
    monkeypatch.setattr(pg.proc, 'run_exe', lambda *a, **k: NS(code=-1, out='', err='', timed_out=True))
    said = pg.live_hold('g/svc', '7', 'main')
    assert said.endswith(pg.proc.LOOKUP_TIMED_OUT) and 'HELD' not in said


def test_mr_note_uses_the_body_only_where_the_host_has_no_comments(monkeypatch):
    """A refused or timed-out comment stops with the host's reply; the line is not written into the description."""
    import pytest
    from crafty import devtools as d
    calls, answer = [], []
    monkeypatch.setattr(d, '_mr_read', lambda url, verb: ('gitlab', 'g/r', '7', {'title': 'T', 'description': 'Body'}))
    monkeypatch.setattr(d, '_host', lambda v, **a: calls.append(v) or answer[-1])
    for bad in ({'note': None}, {'raw': 'error: timed out after 120 s'}):
        answer.append(bad)
        with pytest.raises(SystemExit, match='got no comment'):
            d.mr_note('u', 'Doc: x')
    assert calls == ['mr.note', 'mr.note']


def test_checks_that_ran_nothing_get_no_tick():
    from crafty import devtools as r
    assert r.check_ok('0 failed, 12 passed')
    assert not any(r.check_ok(x) for x in ('', '0 passed', '12 passed, 2 failures', None, '2 of 5 passed', 'exit 1, 40 passed'))


def test_a_spec_path_read_as_control_characters_is_refused(capsys):
    import pytest
    from crafty import devtools as r
    with pytest.raises(SystemExit):
        r.load_spec('{"change": "see D:\\new\\table"}')
    assert 'change' in capsys.readouterr().err
    assert r.load_spec('{"change": "Q: keep it?\\nA:\\nYes"}') and r.load_spec('{"change": "Option B:\\nnone\\n"}')
    assert r.load_spec('{"change": "Plan B:\\nsecond line"}') and r.load_spec('{"change": "D:\\\\new\\\\table"}')


def test_a_refused_body_update_is_not_reported_as_written(monkeypatch, capsys):
    import re
    from crafty import devtools as d
    monkeypatch.setattr(d, 'NO_DOCS', '')
    monkeypatch.setattr(d, 'docs', lambda: [{'required': True, 'key': 'testing-doc', 'mrLabel': 'Testing doc'}])
    monkeypatch.setattr(d, 'task_link', lambda: 'tracker/t/')
    monkeypatch.setattr(d, 'doc_link_rx', lambda x: re.compile('Testing doc: http'))
    monkeypatch.setattr(d, '_mr_task', lambda *a: 'T1')
    monkeypatch.setattr(d, 'with_doc_lines', lambda body, tid: (body + ' Testing doc: https://d', []))
    refused = lambda: d._merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'raw': 'error: 403'}, 'tracker/t/T1')
    assert refused().endswith('NOT_MERGED') and 'doc lines written' not in capsys.readouterr().out
    monkeypatch.setattr(d, 'NO_DOCS', 'x')
    monkeypatch.setattr(d, 'kitlog', lambda *a: None)
    assert refused() == '' and 'doc lines written' not in capsys.readouterr().out
