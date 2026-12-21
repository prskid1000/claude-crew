"""crafty lib/guard_scripts.py py_file_read: data-shape (a key the loaded JSON lacks, a loop over an object's keys) and py-import
(a module its sys.path lacks, a module shadowing its package, a kitbag plugin imported straight) checks of python -c code.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-pyread. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json
import subprocess
import sys


def test_top_level_key_missing_but_found_deeper(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    f = tmp_path / 't.json'
    f.write_text(json.dumps({'spec': {'checks': [1]}, 'docs': {}}), encoding='utf-8')
    p = f.as_posix()
    hit = gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'])", str(tmp_path), '')
    assert hit and "['checks']" in hit['deny'] and 'spec' in hit['deny']   # a certain KeyError: denied, not noted
    assert 'note' in gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'] if 'checks' in d else 0)", str(tmp_path), '')
    assert 'note' in gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['checks'] if d.get('checks') else 0)", str(tmp_path), '')
    assert 'note' in gs.py_file_read(f"import json\nt=open('{p}').read()\nd=json.loads(t)\nprint(d['checks'] if 'checks' in d else 0)", str(tmp_path), '')   # a text read too
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nprint(d['spec']['checks'])", str(tmp_path), '') is None
    (tmp_path / 'u.json').write_text('[{"q": 1}]', encoding='utf-8')
    (tmp_path / 'w.json').write_text('{"q": {"x": 1}}', encoding='utf-8')
    loop = "import json\nfor f in ['u.json', '%s.json']:\n    for x in json.load(open(f)):\n        print(x.get('q'))\n"   # a literal file list: each file walked
    assert gs.py_file_read(loop % 'u', str(tmp_path), '') is None and 'w.json' in gs.py_file_read(loop % 'w', str(tmp_path), '')['deny']
    assert gs.py_file_read(f"import json\nd=json.load(open('{p}'))\nd=d['spec']\nprint(d['checks'])", str(tmp_path), '') is None   # reassigned
    two = tmp_path / 'two.json'   # a body, then a second document: json.load crashes for sure
    two.write_text('[1]\n{"meta": 1}', encoding='utf-8')
    assert 'raw_decode' in gs.py_file_read(f"import json\nd=json.load(open('{two.as_posix()}'))\nprint(d)", str(tmp_path), '')['deny']
    for ok in (f"import json\ntry:\n d=json.load(open('{two.as_posix()}'))\nexcept ValueError:\n d=0",
               f"import json\nt = open('{two.as_posix()}').read()\nd = json.loads(t) if t.startswith('{{') else []"):   # caught or conditional: may run fine
        assert 'deny' not in (gs.py_file_read(ok, str(tmp_path), '') or {}), ok
    for bad, say in (('', 'not start with'), ('x', 'not start with'), ('{"a": [1, ', 'breaks off')):   # faults 2026-12-17: empty (a hidden failed writer), text, cut
        (tmp_path / 'e.json').write_text(bad, encoding='utf-8')
        assert say in gs.py_file_read("import json\nprint(json.load(open('e.json')))", str(tmp_path), '')['deny']
    for ok in ("if 1:\n t = open('e.json').read()\n if t: d = json.loads(t)", "t = open('e.json').read()\nd = t and json.loads(t)",   # may exit 0
               "for f in ['e.json', 'u.json']:\n t = open(f).read()\n if not t: continue\n json.loads(t)", "f = lambda: json.load(open('e.json'))"):
        assert 'deny' not in (gs.py_file_read('import json\n' + ok, str(tmp_path), '') or {}), ok


def test_reads_run_on_the_real_document(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    f = tmp_path / 'p.json'
    doc = {'pages': [{'path': '/', 'blocks': [{'type': 'hero'}, {'id': 'b2'}]}], 'adapters': {'a': {'gaps': {}}, 'note': 'text'}, 'n': 3, 'none': None}
    f.write_text(json.dumps(doc), encoding='utf-8')
    head = f"import json, collections\nd=json.load(open('{f.as_posix()}'))\n"
    read = lambda body: gs.py_file_read(head + body, str(tmp_path), '')
    hit = read("print(collections.Counter(b['type'] for p in d['pages'] for b in p['blocks']))")   # the second block has no type
    assert hit and "line 3 `b['type']`" in hit['deny'] and 'keys: id' in hit['deny']
    assert 'has no .get()' in read("for f, a in d['adapters'].items():\n print(a.get('gaps'))")['deny']   # one value is a string
    assert 'has no .get()' in read("r = d.get('results', d)\nfor x in r:\n print(x.get('id'))")['deny']   # a loop over the object's keys
    assert '.items()' in read("for a in d['adapters']:\n print(a.get('gaps'))")['deny']
    assert read("for a in d['adapters'].values():\n print(a if isinstance(a, str) else a.get('gaps'))") is None
    assert 'no item 2' in read("print(d['pages'][0]['blocks'][2])")['deny'] and 'it is null' in read("print(d['none']['x'])")['deny']
    assert 'a loop cannot walk it' in read("for x in d['n']:\n print(x)")['deny']
    nx = "print(next(v for v in d['adapters'].values() if %sisinstance(v, dict)).get('gaps'))"   # next(<generator>): its first passing item
    assert 'has no .get()' in read(nx % 'not ')['deny'] and read(nx % '') is None
    assert "no key 'nope'" in read("print(next((a for a in d['adapters'].values()), d['nope']))")['deny']   # its default is read first
    assert 'StopIteration' in read("print(next(a for a in d['adapters'].values() if a == 0))")['deny']
    ak = "for b in d['pages'][0]['blocks']:\n if %s(k in b for k in (%s)): print(b['type'])"   # any() / all() decide the if (faults 2026-12-21)
    assert "b['type']" in read(ak % ('any', "'id', 'x'"))['deny'] and read(ak % ('all', "'type',")) is None
    for ok in ("print([b.get('type') for p in d['pages'] for b in p['blocks']])", "print([b['type'] for b in d['pages'][0]['blocks'] if 'type' in b])",
               "for a in d['adapters'].values():\n if isinstance(a, dict): print(a['gaps'])", "print(next((b for b in d['pages'][0]['blocks'] if b['type'] == 'hero'), None))",
               "for b in d['pages'][0]['blocks']:\n if cond(b): continue\n print(b['type'])", "print(d['n'] + 1, d['pages'][-1]['path'])",
               "for i, b in enumerate(d['pages'][0]['blocks']):\n print(b['type'])\n if i >= 0: break",
               "import sys\nk = 0\nfor b in d['pages'][0]['blocks']:\n print(b['type'])\n k += 1\n if k == 1: sys.exit()",
               "import types\nd = json.loads(json.dumps(d), object_hook=lambda o: types.SimpleNamespace(**o))\nprint(d.pages)"):
        assert read(ok) is None, ok   # tested, stopped early or decided elsewhere: no guess
    assert 'deny' not in read("show(d)\nprint(d['made-by-show'])")   # a call may have changed the data: the old note only
    hit = read("b = d['body'] if 'body' in d else d\nif isinstance(b, str): b = json.loads(b)\nfor s in b: print(s['id'])")   # faults 2026-12-08
    assert hit and "`s['id']`" in hit['deny']
    (tmp_path / 'b.json').write_text('{"onlyInB": 1}', encoding='utf-8')
    for two in ("b = json.loads(open('b.json').read())\nprint(b['onlyInB'])", "import pathlib\nb = json.loads(pathlib.Path('b.json').read_text())\nprint(b['onlyInB'])"):
        assert read(two) is None, two   # a second file: no walk against the first
    assert "`b['type']`" in read("t = open('b.json').read()\nprint(t[:9], [b['type'] for b in d['pages'][0]['blocks']])")['deny']   # a text read: no second source
    big = tmp_path / 'big.json'   # fault 2026-12-18: a report over the old 256 KB cap went unwalked, an empty filtered list indexed [0]
    big.write_text(json.dumps({'flags': [], 'pad': 'x' * 300000}), encoding='utf-8')
    hit = gs.py_file_read(f"import json\nd=json.load(open('{big.as_posix()}'))\nf=[x for x in d['flags'] if x.get('kind')=='STUCK']\nprint(f[0])", str(tmp_path), '')
    assert hit and 'no item 0' in hit['deny']   # the big file is walked like any other
    s = tmp_path / 's.json'   # a saved body kept as JSON text
    s.write_text(json.dumps({'response': {'body': '[{"id": 1}]', 'cut': '{"a": 1}{"b"'}}), encoding='utf-8')
    sread = lambda body: gs.py_file_read(f"import json\nd=json.load(open('{s.as_posix()}'))['response']\n" + body, str(tmp_path), '')
    assert 'JSON text' in sread("for x in d['body']:\n print(x.get('id'))")['deny']   # a loop over its characters
    assert sread("k = 'zz'\nfor ch in d['body']:\n if ch == '1': k = 'body'\nprint(d[k])") is None   # later characters may set k: unknown after
    assert 'json.loads fails' in sread("print(json.loads(d['cut']))")['deny'] and 'deny' not in sread("print([x['id'] for x in json.loads(d['body'])])")   # parsed first: its reads pass
    w = tmp_path / 'w.output'   # text, then JSON cut from it: the walk runs on that document
    w.write_text('agent noise\n{"result": "x", "n": 1}', encoding='utf-8')
    whead = f"import json\nt=open(r'{w.as_posix()}',encoding='utf8').read()\nd=json.loads(t[t.find('{{'):])\n"
    hit = gs.py_file_read(whead + "for r in d['results']:\n print(r)", str(tmp_path), '')
    assert hit and "d['results']" in hit['deny']
    assert 'deny' not in (gs.py_file_read(whead + "print(d.get('results'))", str(tmp_path), '') or {})   # tested: a note at most
    assert gs.py_file_read(whead.replace("t[t.find('{'):]", 't[5:]') + "print(d['results'])", str(tmp_path), '') is None   # another cut: no guess
    g = "import json,glob;f=[x for x in glob.glob('w.out*')];t=open(f[0],encoding='utf8').read();d=json.loads(t[t.index('{'):]) if not t.startswith('{') else json.loads(t)\n"
    assert "d['events']" in gs.py_file_read(g + "print(d['events'])", str(tmp_path), '')['deny']   # one glob match, either parse
    assert gs.py_file_read(g + "print(d['events'])", str(tmp_path), f'pokey.py api -Save w.out2 && python -c "{g}"') is None   # an earlier step may write the match
    flip = f"import json\nt=open(r'{w.as_posix()}').read()\nd=json.loads(t) if t.startswith('{{') else json.loads(t[t.index('{{'):])\nprint(d['n'])"
    assert gs.py_file_read(flip, str(tmp_path), '') is None   # the cut that parses, not the first one written
    (tmp_path / 'r.output').write_text(json.dumps({'result': {'agents': [{'id': 1, 'report': {}}, {'id': 2}]}}), encoding='utf-8')   # faults 2026-12-14
    rhead = f"import json; s=open('{(tmp_path / 'r.output').as_posix()}').read(); d=json.loads(s); r=d.get('result',d); r=json.loads(r) if isinstance(r,str) else r; "
    for tail in ("json.dump(r,open('x.json','w')); print([a['report'] for a in r['agents']])", "print([a['report'] for a in r['agents']])"):   # a second loads, a json.dump
        assert "a['report']" in gs.py_file_read(rhead + tail, str(tmp_path), '')['deny'], tail
    for tail, folder in (("f=open('{}/{}/f.json','w'); f.write('1')", 'gone'), ("import os; os.makedirs('{}/{}'); open('{}/{}/f.json','w')", 'gone'), ("f=open('{}/{}/f.json','w')", '.')):
        hit = gs.py_file_read(tail.format(tmp_path.as_posix(), folder, tmp_path.as_posix(), folder), str(tmp_path), '')   # a write into a missing folder
        assert (hit and 'os.makedirs' in hit['deny'] and 'does not exist' in hit['deny']) if folder == 'gone' and 'import' not in tail else hit is None, tail
    for ok in ("import json\nf='out.json'\njson.dump({'a': 1}, open(f, 'w'))\nd = json.load(open(f))\nprint(d['a'])", "import zipfile\nn='m.json'\nprint(zipfile.ZipFile('b.zip').open(n).read())",
               "import json\nf='nofile.json'\ndef rd(f): return json.load(open(f))\nprint(rd('r.output')['k'], f)", f"import json, re\ns=open('{w.as_posix()}').read()\nd=json.loads(s[s.find('{{'):])\ne=json.loads(re.sub('k','q',s))\nprint(e['q'])"):
        assert 'deny' not in (gs.py_file_read(ok, str(tmp_path), '') or {}), ok   # a name that is written, rebound or an archive member; changed text: no guess
    wr = "open('{}/gone/f.json','w')".format(tmp_path.as_posix())
    assert gs.py_file_read(wr, str(tmp_path), f'cp -r a gone && python -c "{wr}"') is None   # an earlier step may make the folder
    assert "d['zz']" in gs.py_file_read(f"import json\nf='{w.name}'\nt=open(f).read()\nd=json.loads(t[t.find('{{'):])\nprint(d['n'], d['zz'])", str(tmp_path), '')['deny']   # a name set once holds the file
    (tmp_path / 'w.output2').write_text('{}', encoding='utf-8')
    assert gs.py_file_read(g + "print(d['events'])", str(tmp_path), '') is None   # two matches: no guess
    (tmp_path / 'ev-1.json').write_text(json.dumps({'response': {'body': {'_truncated': True, 'text': '[]'}}}), encoding='utf-8')
    (tmp_path / 'ev-2.json').write_text(json.dumps({'response': {'body': {'_truncated': True, 'text': '[]'}}}), encoding='utf-8')
    code = "import json,glob;f=sorted(glob.glob('ev-*'))[-1];d=json.load(open(f));b=d['response']['body']\nprint([x['id'] for x in b])"
    pick = gs.py_file_read(code, tmp_path.as_posix(), f'python -c "{code}"')
    assert pick and 'ev-2.json' in pick['deny'] and 'data-shape' in pick['deny']
    code = "import json,glob\nf=glob.glob('$O/ev-2*')[0];d=json.load(open(f))\nb=d['body']\nopen('$O/out.log','w').write(str(b))"
    raw = f'O={tmp_path.as_posix()}; python -X utf8 -c "{code}"'   # bash expands $O; a written file is no second source
    assert 'ev-2.json' in gs.py_file_read(code, tmp_path.as_posix(), raw)['deny']
    assert gs.py_file_read(code, tmp_path.as_posix(), raw.replace('"', "'")) is None   # '...': $O stays Python text
    code = "import json; d=json.load(open('$F')); print(d['body'])"
    raw = f'F={tmp_path.as_posix()}/new.json; python a.py -Save "$F" && python -X utf8 -c "{code}"'
    assert gs.py_file_read(code, tmp_path.as_posix(), raw) is None   # an earlier step names $F: it may write it
    save = 'D=x; python pokey.py api -Target t -As u -Path /a -Save T1-C1_list.json -OutDir $D | tail -3; python -X utf8 -c "{}"'
    for code, bad in (("import json;d=json.load(open('$D/T1-C1_list.json'));d=d.get('body',d)\nfor a in d: print(a.get('id'))", "a.get('id')"),
                      ("import json;d=json.load(open('$D/T1-C1_list.json'))\nprint(d['body'])", 'meta, request, response'),
                      ("import json;d=json.load(open('$D/T1-C1_list.json'))\nfor a in d['response']['body']: print(a['id'])", None)):
        hit = gs.py_file_read(code, tmp_path.as_posix(), save.format(code))   # the -Save file this call writes: walked on its layout
        assert (bad in hit['deny']) if bad else hit is None, code
    glob_save = 'python pokey.py api -Target t -As u -Method GET -Path /a -Save agents.json -OutDir D:/x/ev >/dev/null 2>&1; python -X utf8 -c "{}"'
    for body, bad in (("d=d.get('body',d) if isinstance(d,dict) else d\nfor a in d: print(a['id'])", "a['id']"), ("d=d['response']['body']\nfor a in d: print(a['id'])", None)):
        code = f"import json,glob\nf=glob.glob('D:/x/ev/*agents*.json')\nd=json.load(open(f[0],encoding='utf-8'))\n{body}"   # the -Save file found by a glob (faults 2026-12-14)
        hit = gs.py_file_read(code, tmp_path.as_posix(), glob_save.format(code))
        assert (bad in hit['deny']) if bad else hit is None, code
    (tmp_path / 'other.json').write_text('[{"id": 1}]', encoding='utf-8')
    for pat in ('*.json', '*'):   # a wide glob, or a file there now: no layout guess
        code = f"import json,glob\nf=glob.glob('{tmp_path.as_posix()}/{pat}')\nd=json.load(open(f[0],encoding='utf-8'))\nfor a in d: print(a['id'])"
        assert gs.py_file_read(code, tmp_path.as_posix(), glob_save.format(code)) is None, pat
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'T1-C1_list.json').write_text('{"items": []}', encoding='utf-8')
    code = f"import json;d=json.load(open('{tmp_path.as_posix()}/sub/T1-C1_list.json'))\nprint(d['items'])"
    assert gs.py_file_read(code, tmp_path.as_posix(), save.format(code)) is None   # a file of that name there now: no layout guess
    code = "import json,sys;t=open(sys.argv[1]).read();d=json.loads(t[t.index('{'):t.rindex('}')+1])\nprint(d['{}'])"
    for key, ok in (('next', False), ('result', True)):
        hit = gs.py_file_read(code.replace("'{}'", repr(key)), str(tmp_path), f'python -c "..." {w.as_posix()}', [w.as_posix()])
        assert (hit is None) if ok else "d['next']" in hit['deny']   # sys.argv[1]: its literal path word; a cut to the last }
    for built, ok in ((f"sys.argv[1] + '/{w.name}'", False), (f"sys.argv[1] + '/{w.stem}' + '{w.suffix}'", True), ('sys.argv[1] + n', True)):
        one = code.replace("'{}'", repr('next')).replace('open(sys.argv[1])', f'open({built})')
        hit = gs.py_file_read(one, str(tmp_path), f'python -c "..." {w.parent.as_posix()}', [w.parent.as_posix()])
        assert (hit is None) if ok else "d['next']" in hit['deny'], built   # argv + one literal: that path; more built on it: no guess
    loop = "import json,sys\nfor f in sys.argv[1:]: print(json.load(open(f)))"
    miss = gs.py_file_read(loop, str(tmp_path), f'python -c "..." {w.name} gone.json', [w.name, 'gone.json'])
    assert 'gone.json' in miss['deny']   # a loop over sys.argv[1:] opens each word: the missing one is named
    assert gs.py_file_read(loop, str(tmp_path), f'python -c "..." {w.name}', [w.name]) is None
    for ok in ("import sys\nfor d in sys.argv[1:]: open(d + '/x.json')", "import sys\nfor d in sys.argv[1:]:\n if d.endswith('.json'): open(d)"):
        assert gs.py_file_read(ok, str(tmp_path), 'python -c "..." gone.json', ['gone.json']) is None, ok   # a built name or a filtered loop: no guess
    redir = f'python -X utf8 -c "{code.replace(chr(39) + "{}" + chr(39), repr("next"))}" > {tmp_path.as_posix()}/out.json {w.as_posix()}'
    assert gs.check_script_faults({'raw': redir, 'rw': redir, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}}) is None   # a > target: argv unknown
    var = redir.replace('python', f'F={w.as_posix()}; python').replace(f'> {tmp_path.as_posix()}/out.json {w.as_posix()}', '$F')   # F=<file>; ... $F (faults 2026-12-21)
    assert "d['next']" in gs.check_script_faults({'raw': var, 'rw': var, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}})


def test_agent_id_spoof_is_denied(monkeypatch, tmp_path):
    """A subagent that sets CLAUDE_AGENT to another board agent's id is denied; its own id, a test id or the main session pass."""
    gs = importlib.import_module('crafty.lib.guard_scripts')
    board = tmp_path / 'board'
    board.mkdir()
    for a in ('devy-a', 'devy-b'):
        (board / f'{a}.json').write_text(json.dumps({'agent': a, 'status': 'paused'}), encoding='utf-8')
    monkeypatch.setattr(gs.paths, 'kit_path', lambda n, *x, **k: str(board))
    (tmp_path / 's1' / 'subagents').mkdir(parents=True)
    use = {'type': 'tool_use', 'input': {'command': "export CLAUDE_AGENT='devy-a'; ls"}}
    (tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl').write_text(json.dumps({'message': {'content': [use]}}) + '\n', encoding='utf-8')
    run = lambda cmd, sub='x1': gs.check_agent_id({'raw': cmd, 'hook': {'agent_id': sub, 'transcript_path': str(tmp_path / 's1.jsonl')}})
    assert 'rule agent-id' in run('CLAUDE_AGENT=devy-b python -X utf8 devtools.py cases add T1 c.json --replace')
    assert run('export CLAUDE_AGENT=devy-a; ls') is None and run('CLAUDE_AGENT=test:T1@r ls') is None   # its own id, no board agent
    assert run('CLAUDE_AGENT=devy-b ls', sub='') is None   # the main session
    (board / 'devy-c.json').write_text(json.dumps({'agent': 'devy-c', 'status': 'left'}), encoding='utf-8')
    wf = tmp_path / 's1' / 'subagents' / 'workflows' / 'wf_1'
    wf.mkdir(parents=True)
    (wf / 'agent-x2.jsonl').write_text(json.dumps({'message': {'content': [use]}}) + '\n', encoding='utf-8')
    assert 'rule agent-id' in run('export CLAUDE_AGENT=devy-c && python -X utf8 devtools.py cases add T1 c.json', sub='x2')   # a workflow agent, a left owner
    assert 'rule agent-id' in run('for ag in devy-b; do CLAUDE_AGENT=$ag python -X utf8 devtools.py cases render T1 human; done')   # a computed id
    assert run('ME=devy-a; export CLAUDE_AGENT=$ME; python -X utf8 devtools.py cases add T1 c.json') is None   # its own id through a variable
    told = {'type': 'tool_result', 'content': 'PARALLEL: devy-a runs in session s: you are devy-a-2'}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [told]}}) + '\n')
    assert run('export CLAUDE_AGENT=devy-a-2; python -X utf8 devtools.py cases add T1 c.json') is None   # the id its board join gave it
    assert 'you are devy-a-2' in run('export CLAUDE_AGENT=devy-a; python -X utf8 devtools.py cases add T1 c.json')   # the board's id wins over the first one set
    assert run('python -X utf8 devtools.py cases add T1 c.json -Agent devy-a-2') is None and 'rule agent-id' in run('python -X utf8 devtools.py cases add T1 c.json -Agent devy-b')   # -Agent: the same check
    named = {'type': 'text', 'text': "AGENT NAME: start every shell command with  export CLAUDE_AGENT='review-r1';  - the build gate's"}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [named]}}) + '\n')
    assert run('export CLAUDE_AGENT=review-r1; python -X utf8 devtools.py cases add T1 c.json') is None   # the workflow prompt's name for a review agent
    quoted = {'type': 'tool_result', 'content': "AGENT NAME: start every shell command with  export CLAUDE_AGENT='devy-b';"}
    with open(tmp_path / 's1' / 'subagents' / 'agent-x1.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'message': {'content': [quoted]}}) + '\n')
    assert 'rule agent-id' in run('export CLAUDE_AGENT=devy-b; python -X utf8 devtools.py cases add T1 c.json')   # quoted tool output names nobody


def test_import_misses(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    (tmp_path / 'bossy').mkdir()
    (tmp_path / 'bossy' / 'bossy.py').write_text('x = 1\n', encoding='utf-8')
    (tmp_path / 'bossy' / 'lib').mkdir()
    d = str(tmp_path)
    shadow = gs.py_file_read("import sys; sys.path.insert(0,'.'); sys.path.insert(0,'bossy')\nfrom bossy.lib import orphans", d, '')
    assert shadow and 'not the package bossy' in shadow['deny']
    shadow2 = gs.py_file_read("import sys; sys.path[:0]=['.','bossy']; from bossy.lib import usage", d, "python -c x 'python kitlib/bossy/bossy.py learn'")
    assert shadow2 and f"put only {tmp_path}" in shadow2['deny']   # an argument naming bossy.py is no write of it
    assert gs.py_file_read("import sys; sys.path.insert(0,'.'); sys.path.insert(0,'bossy')\nfrom bossy.lib import orphans", d, 'cat > bossy/bossy.py <<EOF') is None   # the call writes it
    (tmp_path / 'bossy' / 'bossy.py').write_text("if __name__ == 'bossy':\n    __path__ = ['.']\n", encoding='utf-8')
    (tmp_path / 'bossy' / 'lib' / 'usage.py').write_text('x = 1\n', encoding='utf-8')
    assert gs.py_file_read("import sys; sys.path[:0]=['.','bossy']; from bossy.lib import usage", d, '') is None   # a kit entry setting __path__ is the package too
    assert 'near: usage' in gs.py_file_read("import sys; sys.path[:0]=['bossy','.']; from bossy.lib import usagee", d, '')['deny']   # its package's name checks
    kl = gs.os.path.dirname(gs.os.path.dirname(gs.os.path.dirname(gs.__file__)))
    for t in ('bossy', 'crafty', 'envy', 'phoney', 'pokey'):   # the real entries: their .lib loads with their own folder first
        r = subprocess.run([sys.executable, '-c', f"import sys; sys.path[:0]=['{t}','.']; import {t}.lib, importlib.util as u; print(bool(u.find_spec('_kit')))"], cwd=kl, capture_output=True, text=True)
        assert r.stdout.strip() == 'True', (t, r.stderr[-300:])
    (tmp_path / 'bossy' / 'bossy.py').write_text('x = 1\n', encoding='utf-8')
    (tmp_path / 'test_feat.py').write_text('def test_a(): pass\n', encoding='utf-8')
    assert 'pytest' in gs.py_file_read("import sys; sys.path.insert(0,'.')\nimport test_feat as t; t.test_a()", d, '')['deny']   # no runner setup
    (tmp_path / 'pk').mkdir()
    (tmp_path / 'pk' / 'test_b.py').write_text('x = 1\n', encoding='utf-8')
    assert 'pytest' in gs.py_file_read("import sys; sys.path.insert(0,'.')\nfrom pk import test_b", d, '')['deny']
    assert gs.py_file_read("import sys; sys.path.insert(0,'.')\nfrom bossy import bossy", d, '') is None   # a namespace package: loads
    miss = gs.py_file_read('import json, no_such_mod_x1\nprint(1)', d, '')
    assert miss and 'no_such_mod_x1' in miss['note']   # a third-party module: the command's python may differ: a note
    assert gs.py_file_read('import no_such_mod_x1', d, 'uv run python -c "import no_such_mod_x1"') is None
    late = tmp_path / 'late'
    code = f"import sys; sys.path.insert(0, '{late.as_posix()}')\nimport lib_mod_x2"
    assert gs.py_file_read(code, d, code)   # the folder is not there yet
    late.mkdir()
    (late / 'lib_mod_x2.py').write_text('x = 1\n', encoding='utf-8')
    assert gs.py_file_read(code, d, code) is None   # made since: no stale finder cache
    assert gs.py_file_read('try:\n import no_such_mod_x1\nexcept ImportError: pass', d, '') is None
    assert 'no_such_mod_x1' in gs.py_file_read('import no_such_mod_x1\ntry:\n x = 1\nexcept Exception: pass', d, '')['note']   # a try with no import in it
    assert 'no_such_mod_x1' in gs.py_file_read('try:\n x = 1\nfinally:\n pass\nimport no_such_mod_x1', d, '')['note']
    for guarded in ("import importlib\ntry:\n m = importlib.import_module('no_such_mod_x1')\nexcept ImportError:\n m = None",
                    'try:\n try: x = 1\n except Exception: pass\n import no_such_mod_x1\nexcept ImportError: pass'):
        assert gs.py_file_read(guarded, d, '') is None, guarded   # import_module and a nested try: still guarded
    assert gs.py_file_read('import sys; sys.path.insert(0, X)\nimport no_such_mod_x1', d, '') is None   # a built path: no guess
    plug = gs.py_file_read("import sys; sys.path[:0]=['.']\nimport kitbag, kitbag_settings as ks", d, '')
    assert plug and "kitbag.plugin('settings')" in plug['deny']
    lib = tmp_path / 'kitlib'
    for sub in ('_kit', 'crafty/lib'):
        (lib / sub).mkdir(parents=True)
    (lib / '_kit' / '__init__.py').write_text('', encoding='utf-8')
    (lib / 'crafty' / 'crafty.py').write_text('x = 1\n', encoding='utf-8')
    (lib / 'crafty' / 'lib' / 'gsx.py').write_text('import os\nfrom _kit import paths\n', encoding='utf-8')
    (lib / 'crafty' / 'lib' / 'gsy.py').write_text('import sys\nsys.path.insert(0, "..")\nfrom _kit import paths\n', encoding='utf-8')
    k = lib.as_posix()
    dep = gs.py_file_read("import sys; sys.path.insert(0,'.'); from lib import gsx", k + '/crafty', '')
    assert dep and 'imports _kit' in dep['deny']   # a kit module's own import that sys.path lacks
    assert gs.py_file_read("import sys; sys.path.insert(0,'.'); from crafty.lib import gsx", k, '') is None
    assert gs.py_file_read("import sys; sys.path.insert(0,'.'); from lib import gsy", k + '/crafty', '') is None   # it sets its own path
    (lib / 'crafty' / 'lib' / 'gsz.py').write_text('import sys\nfrom _kit import paths\ndef f():\n    sys.path.append("..")\nimport json\n', encoding='utf-8')
    assert 'imports _kit' in gs.py_file_read("import sys; sys.path.insert(0,'.'); from lib import gsz", k + '/crafty', '')['deny']   # a later function's edit runs only when called
    assert gs._py_kit_dep_miss('', [], []) is None   # nothing loaded: nothing to check
    (tmp_path / 'copy.py').write_text('import sys\nsys.path.insert(0, "x")\nfrom _kit import paths\n', encoding='utf-8')
    load = "s=u.spec_from_file_location('c','copy.py'); m=u.module_from_spec(s); s.loader.exec_module(m)"
    copy = gs.py_file_read('import sys, importlib.util as u\n' + load, d, '')
    assert copy and 'imports _kit' in copy['deny']   # a kit module copied out of kitlib: its own path setup finds no kit
    assert gs.py_file_read(f"import sys; sys.path.insert(0, {k!r}); import importlib.util as u\n" + load, d, '') is None
    (tmp_path / 'copy.py').write_text(f'import sys\nsys.path.insert(0, {k!r})\nfrom _kit import paths\n', encoding='utf-8')
    assert gs.py_file_read('import sys, importlib.util as u\n' + load, d, '') is None   # its own literal insert holds the kit
    mod = gs.py_file_read("import sys,importlib; sys.path[:0]=['.','crafty']; m=importlib.import_module('crafty.lib.gsx')", k, '')
    assert mod and 'not the package crafty' in mod['deny']


def test_fault_classes_name_the_guards(tmp_path, monkeypatch):
    from helpers import kit_import_path
    kit_import_path('bossy')
    import kitbag
    fc = kitbag.plugin('admin').fault_class
    assert fc('cd x/kitlib && python -X utf8 -c "from bossy.lib import o"', "ModuleNotFoundError: No module named 'bossy.lib'; 'bossy' is not a package")[0] == 'py-import'
    assert fc('python -X utf8 kitlib/crafty/crafty.py check -Repo x', "ModuleNotFoundError: No module named 'jinja2'")[0] != 'py-import'   # not python -c
    assert fc('cd s && python -X utf8 x/rt/work/qa-runs/r/T9/scripts/s1.py 2>&1 | tail', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'
    assert fc('python -X utf8 -c "import bcrypt;print(bcrypt.__version__)"', "ModuleNotFoundError: No module named 'bcrypt'")[0] == 'py-probe'
    assert [fc(c, "ModuleNotFoundError: No module named 'fitz'")[0] for c in ('python -X utf8 -c "import fitz;print(\'fitz\')" 2>&1 | tail -1', 'python -c "import fitz, a as b; from x import y; print(1)"',
                                                                               'python -c "import fitz;fitz.open(1);print(1)"')] == ['py-probe', 'py-probe', 'py-import']   # imports + one print: a probe
    assert fc('python -c "import pokey.lib;print(1)"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # a kit module: the guard's
    import datetime as dt, json as js
    adm, log = kitbag.plugin('admin'), tmp_path / 'faults.jsonl'   # records scanned before py-probe widened: relabelled on read
    log.write_text(''.join(js.dumps({'at': f'{dt.date.today()}T01:00', 'agent': a, 'cls': 'py-import', 'sig': 'py-import x', 'cmd': c, 'line': f"ModuleNotFoundError: No module named '{m}'"}) + '\n'
                           for a, c, m in (('a1', 'python -c "import fitz;print(1)"', 'fitz'), ('a2', 'python -c "import pokey.lib;print(1)"', 'pokey.lib'))), encoding='utf-8')
    monkeypatch.setattr(adm, 'log_file', lambda s, day=None, create=False: str(log) if day == dt.date.today() else str(tmp_path / 'none.jsonl'))
    assert sorted(g['cls'] for g in adm.fault_items(2)) == ['py-import', 'py-probe']
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -m pytest t.py; cd D:/k/rt/work/agents/a && ls', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # faults 2026-12-09
    assert fc('r/.venv/Scripts/python.exe -X utf8 -c "import pokey.lib"', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # python -c: the guard's
    assert fc('cd r/app && ../mcp/.venv/Scripts/python.exe -X utf8 -c "from services import sd"', "ModuleNotFoundError: No module named 'google.adk'")[0] == 'repo-venv'   # third-party
    assert fc('cd D:/k/rt/work/evidence/t && "C:/u/mdb/.venv/Scripts/python.exe" -X utf8 dump.py', "ModuleNotFoundError: No module named 'openpyxl'")[0] == 'repo-venv'   # a quoted venv python
    assert fc('r/.venv/Scripts/python.exe -c "from lib import guard"', "ModuleNotFoundError: No module named 'lib'")[0] == 'py-import'   # a kit name
    assert kitbag.plugin('admin').fault_known('python s1.py 2>&1 | tail', "Traceback (most recent call last):\n  File \"s1.py\"\nModuleNotFoundError: No module named 'pokey.lib'")
    assert not kitbag.plugin('admin').fault_known('python -c "import bcrypt" 2>&1 || pip install bcrypt', "ModuleNotFoundError: No module named 'bcrypt'")
    assert fc('python -c "import kitbag_admin as a"', "NameError: name 'KIT_DIR' is not defined")[0] == 'kit-plugin'
    assert fc('python -X utf8 own.py', "NameError: name 'tracked' is not defined")[0] == 'py-exception'   # an agent's own bug
    assert fc('python -X utf8 -c "import os"', "NameError: name 'load_json' is not defined")[0] == 'py-name'
    assert fc('python -X utf8 -c "import helpers"', "AttributeError: module 'helpers' has no attribute 'copy_kit'")[0] == 'py-attr'
    assert fc('cd r && git rev-parse --short origin/rm/x', 'fatal: Needed a single revision')[0] == 'ref-missing'
    assert fc('cd r && git cat-file -t 707bfbeeb0', 'fatal: Not a valid object name 707bfbeeb0')[0] == 'sha-missing'
    assert fc('git show --stat ed4006ca1', "fatal: ambiguous argument 'ed4006ca1': unknown revision or path not in the working tree.")[0] == 'sha-missing'
    pend, long_cmd = {}, 'python -c "' + 'x=1;' * 1100 + '"; pokey.py api -Path /a | python -c "import sys,json; json.load(sys.stdin)"'
    list(kitbag.plugin('admin')._fault_calls('claude', {'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': long_cmd}}]}}, pend))
    got = list(kitbag.plugin('admin')._fault_calls('claude', {'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'Exit code 1\njson.decoder.JSONDecodeError: Expecting value'}]}}, pend))
    assert fc(got[0][1], 'json.decoder.JSONDecodeError: Expecting value: line 1')[0] == 'json-pokey-pipe'   # the cue past 4000 chars is kept
    assert fc(adm.fault_mask(got[0][1], 200, 300), 'json.decoder.JSONDecodeError: Expecting value')[0] == 'json-pokey-pipe'   # the stored record: relabel reads its tail
    cut = adm.fault_mask('pokey.py api -Body ' + 'y' * 300 + ' ; ' + 'z' * 900 + ' --password hunter2 | python -c x', 200, 300)
    assert fc(cut, 'json.decoder.JSONDecodeError: Expecting value')[0] != 'json-pokey-pipe' and 'hunter2' not in cut   # no match across the cut; masked before it
    assert fc("python -c \"import json;d=json.load(open('a.json'))\"", "TypeError: string indices must be integers, not 'str'")[0] == 'data-shape'
    assert fc('python pokey.py api -Path /x | python -X utf8 -c "import sys,json"', "KeyError: 'items'")[0] == 'data-live'   # no shape before the run
    assert fc('cd scripts; python -X utf8 mk.py probe', "AttributeError: 'int' object has no attribute 'items'")[0] == 'data-live'
    assert fc("S=D:/r/work/qa-runs/t/scripts/setup.py; python -X utf8 $S get 'x'", "AttributeError: 'str' object has no attribute 'get'")[0] == 'data-live'   # its script in a variable
    assert fc('P=D:/k/kitlib/pokey/pokey.py; python -X utf8 $P api -Target x', "KeyError: 'code'")[0] == 'data-shape'   # a kit script in a variable stays open
    assert fc("python -X utf8 pokey.py api -Path /x -Save s -OutDir e >/dev/null; python -X utf8 -c \"import json;json.load(open('e/s.json'))['response']['body'][0]['k']\"", "KeyError: 'k'")[0] == 'data-live'   # its items come from the call's own -Save
    assert fc('python -X utf8 kitlib/pokey/pokey.py api -Target x -Path /x -Save s', "KeyError: 'token'")[0] == 'data-shape'   # a kit crash stays open
    assert fc("python -X utf8 pokey.py api -Path /x -Save s >/dev/null; python -X utf8 -c \"import json;json.load(open('o.json'))['k']\"", "KeyError: 'k'")[0] == 'data-shape'   # another file
    assert fc('cd T8/scripts; python -X utf8 -c " from h import * j=jbody(api(u))"', "AttributeError: 'str' object has no attribute 'get'")[0] == 'data-live'   # its own API helper
    assert [fc(f'python -c "import {i} ;...; {m}.call(1)"', "KeyError: 'c'")[0] for i, m in (('h,json', 'h'), ('json', 'json'), ('json, yaml', 'yaml'))] == ['data-live', 'data-shape', 'data-shape']
    assert fc('python -c "from bossy.lib import decide; decide._list([])"', "KeyError: 'c'")[0] == 'data-shape'   # a kit module: open
    for std in ('json', 'pprint'):
        assert fc(f'python -X utf8 -c "from {std} import *"', "KeyError: 'items'")[0] == 'data-shape'   # a stdlib star import: no live call
    jde = 'json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)'
    assert fc('x --json 2>&1 | python -X utf8 -c "import sys,json"', jde)[0] == 'json-stderr'
    assert fc('curl -o j.json u; python -c "json.load(open(\'j.json\'))"', jde)[0] == 'json-fetch'
    assert fc('x --json > c.json 2>&1; python -X utf8 -c "import json"', jde)[0] == 'json-stderr'   # into the file read next
    assert fc('glab mr view 1 -F json 2>/dev/null | python -X utf8 -c "import sys,json"', jde)[0] == 'data-live'   # an empty live answer
    assert fc('python -X utf8 -c "import urllib.request,json;print(json.load(urllib.request.urlopen(u)))"', jde)[0] == 'data-live'   # its own HTTP read
    assert fc("python -c \"import json;json.load(open('a.json'))\"", jde)[0] == 'data-shape'
    assert fc('python -X utf8 kitlib/crafty/crafty.py check', "KeyError: 'repo'")[0] == 'data-shape'   # a kit script's own crash stays open
    assert [fc('python -X utf8 q.py "SELECT 1"', t)[0] for t in ('"errorClass": "INVALID_INPUT",', '{"errorClass":"INVALID_INPUT"}', '"message": "NRQL Syntax Error: Error at line 1",')] == ['query-refused'] * 3   # the caller's own query
    assert fc('python -X utf8 -c "import re"', "AttributeError: 'NoneType' object has no attribute 'group'")[0] == 'own-value'
    assert [fc(c, 'ValueError: substring not found')[0] for c in ('python -c "1"', 'python w.py')] == ['py-anchor', 'own-anchor']
    assert fc('pwsh -NoProfile -File x/probe.ps1', "The argument 'x/probe.ps1' is not recognized as the name of a script file.")[0] == 'path-missing'   # ref-ok: a past command
    assert fc('cd D:/k/rt/work/qa-runs/t/T2/scripts && python -X utf8 web1.py 2>&1 | tail', "ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'
    assert fc('cd w; python -X utf8 -c " import sys,types sys.path.insert(0,\'.\')"', "ModuleNotFoundError: No module named 'secrets_manager'")[0] == 'py-foreign'   # stubs a foreign tree; faults 2026-12-14
    assert fc('python -c "import types, gone_mod"', "ModuleNotFoundError: No module named 'gone_mod'")[0] == 'py-import'   # types alone is no stub
    assert fc('python -c "import pokey.lib, types"',"ModuleNotFoundError: No module named 'pokey.lib'")[0] == 'py-import'   # a kit module stays the guard's
    assert fc('python -X utf8 crafty.py tracker find "x"', 'usage: crafty.py tracker view|statuses')[0] == 'tracker-verb'
    assert fc('python -X utf8 s.py', 'playwright._impl._errors.TimeoutError: Locator.click: Timeout 20000ms exceeded.')[0] == 'ui-timeout'
    assert fc('cd s; python -X utf8 setup_roles.py','FileNotFoundError: [WinError 206] The filename or extension is too long')[0] == 'cmdline-long'   # faults 2026-12-08
    nf = "FileNotFoundError: [Errno 2] No such file or directory: 'e/T2-x.json'"
    assert fc('cd s; NN0=40 python -X utf8 verify_t2.py c9', nf)[0] == 'own-file'   # a name its own run built
    for lit in ("python -X utf8 -c \"open('e/T2-x.json')\"", "python -X utf8 work/mk.py && python -X utf8 -c \"open('e/T2-x.json')\""):
        assert fc(lit, nf)[0] == 'path-missing', lit   # a literal in python -c: the guard's
    for wait in ("timeout 90 bash -c 'until grep -q EXIT= f; do sleep 2; done'", "cd w; timeout 90 bash -c 'F=f; until [ -s \"$F\" ]; do sleep 2; done'",
                 'PYTHONUNBUFFERED=1 timeout 80 python -X utf8 -c "import time; while 1: time.sleep(2)"'):   # a cd or a variable first, an unbuffered python poll
        assert fc(wait, '(Bash returned no output. A program that `timeout` stops ...')[0] == 'wait-expired', wait
    assert fc('PYTHONUNBUFFERED=1 timeout 100 python -X utf8 a.py', '(Bash returned no output. A program that `timeout` stops ...')[0] == 'timeout-silent'   # no poll: a hang, even unbuffered
    assert fc('timeout 100 python -X utf8 a.py', '(Bash returned no output. A program that `timeout` stops ...')[0] == 'timeout-silent'
    assert fc('timeout 60 node b.js', '(Bash returned no output. A program that `timeout` stops ...')[0] != 'timeout-silent'   # python only
    assert fc('python -c "import importlib.util as u; u.spec_from_file_location(\'dt\', \'devtools.py\')"', "KeyError: 'dt'")[0] == 'spec-load'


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


def test_guessed_module_names_and_cut_refs(tmp_path):
    import subprocess
    gs = importlib.import_module('crafty.lib.guard_scripts')
    d = str(tmp_path)
    (tmp_path / 'hmod_x3.py').write_text('import os\nfrom json import loads as jl\ndef copy_tree(a):\n    pass\nTOP = 1\n', encoding='utf-8')
    miss = gs.py_file_read('import hmod_x3\nhmod_x3.copy_kit(1)', d, '')
    assert miss and 'has no copy_kit' in miss['deny'] and 'copy_tree' in miss['deny']
    assert gs.py_file_read('from hmod_x3 import TOP, jl, os\nimport hmod_x3 as h\nh.copy_tree(h.TOP); h.extra = 2', d, '') is None   # defined, imported, set by the caller
    assert 'importlib.util' in gs.py_file_read('import importlib\nimportlib.util.find_spec("x")', d, '')['deny']
    assert gs.py_file_read('import importlib.util\nimportlib.util.find_spec("x")', d, '') is None
    assert gs.py_file_read('from importlib.util import find_spec\nfind_spec("x")', d, '') is None
    assert gs.py_file_read('import hmod_x3 as h\nh.extra = 2\nprint(h.extra)', d, '') is None   # set, then read
    assert gs.py_file_read('import os, importlib.util\nimportlib.util.find_spec("x")', d, '') is None   # a comma list
    (tmp_path / 'pk' / 'lib').mkdir(parents=True)   # a namespace package: no __init__.py
    (tmp_path / 'pk' / 'lib' / 'wt.py').write_text('def set_meta(x):\n    pass\n', encoding='utf-8')
    (tmp_path / 'kb.py').write_text('def size_tokens(t):\n    return 1\nshared = dict(globals())\n', encoding='utf-8')
    read = lambda c: (gs.py_file_read(c, d, '') or {}).get('deny') or ''
    assert 'has no setting' in read('from pk.lib import wt\nwt.setting(1)') and 'set_meta' in read('from pk.lib import wt\nwt.setting(1)')
    assert 'has no inspect' in read('from pk.lib import wt as w, inspect\nw.set_meta(1)')
    assert read('from pk.lib import wt as w\nw.set_meta(1)') == '' and read('from pk.lib import wt\nwt.extra = 1\nprint(wt.extra)') == ''
    assert 'has no tokens' in read('import kb as k\nk.tokens(1)') and read('import kb as k\nk.size_tokens(1)') == ''
    assert read("from pk.lib import wt\nprint('write wt.yaml')  # wt.json") == ''   # strings and comments read no attribute
    (tmp_path / 'rpk').mkdir()
    (tmp_path / 'rpk' / '__init__.py').write_text('from .api import api\n', encoding='utf-8')
    (tmp_path / 'rpk' / 'api.py').write_text('class A:\n    def get(self):\n        return 1\napi = A()\n', encoding='utf-8')
    assert read('from rpk import api\nprint(api.get())') == ''   # __init__ binds the name to an object
    assert 'from rpk.api import A' in read('import rpk, os\nrpk.A()') and read('import rpk\nrpk.api.get()') == ''   # import <package>; <package>.x
    (tmp_path / 'rpk' / 'fast.pyd').write_bytes(b'')
    assert read('import rpk, rpk.fast\nrpk.fast.go()') == '' and read('import rpk\nsetattr(rpk, "z", 1)\nprint(rpk.z)') == ''   # compiled part, run-time name
    from importlib.machinery import ModuleSpec
    (tmp_path / 'pk' / 'lib' / 'fast.pyd').write_bytes(b'')
    assert 'has no nope' in read('import pk.lib.nope') and read('import pk.lib.wt') == '' and read('import pk.lib.fast') == ''   # a dotted part no folder holds
    assert gs.py_attr_miss('import m\nm.f()', 'm', ModuleSpec('m', None, origin='x/m.pyd')) == ''   # no source: no check, no crash
    assert 'load_json (line 2)' in gs.py_name_miss('import os\nprint(load_json(os.sep))')
    for ok in ('import json\nd=[x for x in range(3)]\ndef f(a):\n  global g\n  g = a\n  return [b*a for b in d]\nf(1); print(g)',
               'exec("k=1"); print(k)', 'try:\n  import yaml\nexcept ImportError:\n  yaml = None\nprint(yaml, __name__)',
               'data=[1,2]\nr=[(y:=v) for v in data]\nprint(y)', 'x: int = 1\nprint(x)', 'def f(a: Foo): return a\nprint(f(1))'):
        assert gs.py_name_miss(ok) == ''
    (tmp_path / 'skills' / 'pokey').mkdir(parents=True)   # the old layout: a folder without __init__.py and no lib/ (faults 2026-12-07)
    wk = tmp_path / 'work' / 'qa-runs' / 'T1'
    wk.mkdir(parents=True)
    code = f"import sys; sys.path.insert(0, '{(tmp_path / 'skills').as_posix()}')\nfrom pokey.lib import browser as b\n"
    assert 'kitlib' in gs.py_file_read(code, d, '')['deny']
    assert 'kitlib' in gs.script_edit(str(wk / 's1.py'), {'file_path': str(wk / 's1.py'), 'content': code})   # Write of a work/ script
    (wk / 's1.py').write_text(code, encoding='utf-8')
    run_cmd = f'python -X utf8 {(wk / "s1.py").as_posix()}'
    assert 'kitlib' in gs.check_script_faults({'raw': run_cmd, 'rw': run_cmd, 'hook': {'tool_name': 'Bash', 'cwd': d}})
    hd_cmd = f"cd {wk.as_posix()}; cat > s3.py <<'E'\n{code}E\npython -X utf8 s3.py"
    assert 'kitlib' in gs.check_script_faults({'raw': hd_cmd, 'rw': hd_cmd, 'hook': {'tool_name': 'Bash', 'cwd': d}})   # a heredoc writes it, then runs it
    hd_open = f"K=D:/k; cd {wk.as_posix()}; cat > s4.py <<E\nimport sys; sys.path.insert(0, '$K/kitlib')\nfrom pokey.lib import browser\nE\npython -X utf8 s4.py"
    assert gs.check_script_faults({'raw': hd_open, 'rw': hd_open, 'hook': {'tool_name': 'Bash', 'cwd': d}}) is None   # <<E: bash expands $K
    assert gs.py_script_miss(str(wk / 's2.py'), "import sys; sys.path.insert(0, '.')\nfrom pokey.lib import browser") is None   # cwd unknown: no guess
    for argv_code, want in (('sys.argv[1]', True), ("sys.argv[1] + '/..'", True), ("sys.argv[1] + '/x' + y", False)):   # argv (+ a literal) is read; more built: no guess
        (wk / 's5.py').write_text(f'import sys; sys.path.insert(0, {argv_code})\nfrom pokey.lib import browser\n', encoding='utf-8')
        av_cmd = f'python -X utf8 {(wk / "s5.py").as_posix()} {(tmp_path / "skills").as_posix()}'
        assert ('kitlib' in (gs.check_script_faults({'raw': av_cmd, 'rw': av_cmd, 'hook': {'tool_name': 'Bash', 'cwd': d}}) or '')) == want
        rel_cmd = f'cd {tmp_path.as_posix()} && python -X utf8 work/qa-runs/T1/s5.py {(tmp_path / "skills").as_posix()}'   # a relative script path (Windows join: \)
        assert ('kitlib' in (gs.check_script_faults({'raw': rel_cmd, 'rw': rel_cmd, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}}) or '')) == want
    for plug_code in ("import sys\nk, o = sys.argv[1], sys.argv[2]\nsys.path.insert(0, k + '/kitlib/bossy')\nimport kitbag_settings as s",
                      "import sys\nsys.path.insert(0, 'D:/k/kitlib/bossy')\nimport kitbag_settings"):   # a built and a literal sys.path
        assert "kitbag.plugin('settings')" in (gs.py_script_miss(str(wk / 'p.py'), plug_code) or '')
    for ok_code in ("import sys\nk = sys.argv[1]\nsys.path.insert(0, k + '/kitlib/bossy')\nimport kitbag\nm = kitbag.plugin('settings')", "s = '''\nimport kitbag_settings\n'''"):
        assert gs.py_script_miss(str(wk / 'q.py'), ok_code) is None   # through kitbag; an import line inside a string
    assert gs.py_script_miss(str(wk / 'b.py'), 'from bossy.lib import kit_admin') is None   # no sys.path of its own: the runner sets it
    assert gs.py_script_miss(str(wk / 'test_d.py'), code) is None   # pytest puts the rootdir on the path
    ls_cmd = 'ls -d q q/*Codebase* 2>&1'
    hint = gs.check_base_tools({'raw': ls_cmd, 'rw': ls_cmd, 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}})
    assert '/2/' not in hint and '/q"' in hint and 'q/q' not in hint   # 2>&1 is no folder; no q/q
    hook = {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}   # tidy-19: the exact call, never '<regex> <dir>' (122 repeats)
    names = gs.check_base_tools({'raw': 'ls q | grep -E fault', 'rw': '', 'hook': hook})
    body = gs.check_base_tools({'raw': 'find q -name "*.py" | xargs grep -l fault', 'rw': '', 'hook': hook})
    assert 'use Glob' in names and '*fault*' in names and 'q"' in names and 'Grep pattern "fault"' in body
    inv = gs.check_base_tools({'raw': 'ls q | grep -v test | xargs rm', 'rw': '', 'hook': hook})   # -v: no literal glob; xargs rm is no content search
    assert 'use Glob' in inv and '<name part>' in inv
    dbl = gs.check_base_tools({'raw': 'python -X utf8 /d/Codebase/.claude/.claude/kitlib/bossy/bossy.py board show', 'rw': '', 'hook': hook})
    assert 'D:/Codebase/.claude/kitlib/bossy/bossy.py' in dbl and 'doubles .claude' in dbl   # the corrected path is named
    real = tmp_path / '.claude' / '.claude'
    real.mkdir(parents=True)   # a doubled folder that exists is no typo
    assert 'doubles .claude' not in (gs.check_base_tools({'raw': f'python -X utf8 {real.as_posix()}/x.py', 'rw': '', 'hook': hook}) or '')
    lg = [gs.check_base_tools({'raw': c, 'rw': '', 'hook': hook}) for c in ('git log', 'git log -n 5 --oneline', 'git log --oneline | head -20', 'git log -3', 'git -C r log --oneline a..b')]   # a count or a cap passes
    assert 'base-tool bigout' in (lg[0] or '') and not any(lg[1:])
    gd = [gs.check_base_tools({'raw': c, 'rw': '', 'hook': hook}) for c in (
        'git -C r diff origin/main...HEAD', 'git show abc:src/a.ts', 'git diff --stat origin/main...HEAD', 'git diff x -- a.py', 'git diff x | head -50')]
    assert 'git -C r diff --stat origin/main...HEAD, then' in gd[0]['note'] and "git grep -n '<pattern>' abc -- src/a.ts" in gd[1]['note'] and not any(gd[2:])   # a hint, never a deny
    for c in (['init', '-q', '-b', 'rel/next-support'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x']):
        subprocess.run(['git', '-C', d, *c], check=True)
    assert gs.rev_miss(['rev-parse', '--short', 'rel/next-s'], d, False) == ('rel/next-s', d, ['rel/next-support'])
    assert gs.rev_miss(['rev-parse', '--verify', '-q', 'rel/next-s'], d, False) is None   # a quiet probe
    assert gs.rev_miss(['rev-parse', '--git-path', 'rm'], d, False) is None   # an option's argument, no ref
    assert gs.rev_miss(['-C', d, 'rev-parse', 'rel/next-support'], '', False) is None and gs.rev_miss(['rev-parse', 'zz/none'], d, False) is None
    head = subprocess.run(['git', '-C', d, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    assert gs.sha_miss(['show', '--stat', 'ed4006ca1'], d, False) == ('ed4006ca1', d) and gs.sha_miss(['-C', d, 'diff', f'{head[:9]}..ed4006ca1'], '', False) == ('ed4006ca1', d)
    assert gs.sha_miss(['show', f'{head[:9]}:a.py'], d, False) is None and gs.sha_miss(['cat-file', '-e', 'ed4006ca1'], d, False) is None and gs.sha_miss(['show', 'deadbeef'], d, False) is None is gs.sha_miss(['log', '-n', '1000000'], d, False)   # present, a probe, no digit, a number
    assert not any(gs.sha_miss(c, d, False) for c in (['log', '-S', 'a1b2c3d4'], ['log', '--grep', 'cafe1234'], ['log', '--', 'cafe1234.py'], ['merge-base', '--is-ancestor', 'ed4006ca1', 'HEAD']))   # values, paths, a probe
    assert gs.sha_miss(['-C', 'sub', 'show', 'ed4006ca1'], None, False) is None   # a relative -C with no known base
    assert gs.rev_many(['rev-parse', '--short', 'origin/a', 'origin/b'], d, False) == ['origin/a', 'origin/b']   # faults 2026-12-09: --short takes one
    assert gs.rev_many(['rev-parse', 'origin/a', 'origin/b'], d, False) == [] and gs.rev_many(['rev-parse', '--short', 'HEAD'], d, False) == []
    assert gs.rev_many(['rev-parse', '--verify', 'HEAD', '>', '/dev/null'], d, False) == [] == gs.rev_many(['rev-parse', '--short', 'HEAD', '>>', 'o/s.txt'], d, False)


def test_script_guard_catches_relative_missing_dir_and_missing_py_file(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / 'real.py').write_text('print(1)\n', encoding='utf-8')
    run = lambda cmd: gs.check_script_faults({'raw': cmd, 'rw': cmd, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}})
    r1 = run(f'cd {tmp_path.as_posix()} && git -C no-such-dir status')
    assert r1 and 'script-fault path-missing' in r1
    r2 = run(f'python -X utf8 {(sub / "missing.py").as_posix()}')
    assert r2 and 'script-fault path-missing' in r2
    assert run(f'python -X utf8 {(sub / "real.py").as_posix()}') is None
    nm = f"python -c \"open('{sub.as_posix()}/nm/p.json')\""
    assert f'nearest existing: {sub}' in run(nm) and run('npm ci && ' + nm) is None and run('npm ci\n' + nm) is None and 'nearest' in run('cd . 2>&1 && ' + nm)   # a missing folder on the way; an earlier step may make it
    assert run('python -X utf8 ./real.py')['rewrite'] == 'python -X utf8 ./sub/real.py'   # tidy-20
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'real.py').write_text('', encoding='utf-8')
    assert 'or ./sub/' in run('python -X utf8 ./real.py')   # two: deny
    (tmp_path / 'skills' / 'sub').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'sub').mkdir(parents=True)
    (tmp_path / 'kitlib' / 'sub' / 'tool.py').write_text('print(1)\n', encoding='utf-8')
    assert f'{tmp_path.as_posix()}/kitlib/sub/tool.py' in run(f'python -X utf8 {tmp_path.as_posix()}/skills/sub/tool.py')['rewrite']   # tidy-27: skills/<s>/ -> kitlib/<s>/
    assert f'it is at {tmp_path.as_posix()}/kitlib/sub/tool.py' in run(f'python -X utf8 {tmp_path.as_posix()}/kitlib/nosuch/tool.py')   # learny-11: a missing kitlib folder
    assert 'it is at' not in (run(f'python -X utf8 {tmp_path.as_posix()}/kitlib/nosuch/other.py') or '')
    r3 = run(f'pwsh -NoProfile -File {(sub / "none" / "probe.ps1").as_posix()}')   # ref-ok: the launcher the guard reads
    assert r3 and 'script-fault path-missing' in r3 and 'no script' in r3
    gone = (tmp_path / 'gone-wt').as_posix()   # faults 2026-12-08
    assert 'path-missing' in run(f'git worktree list; git -C {gone} status')
    assert 'path-missing' in run(f'G="git -C {gone}"; $G log -1')
    assert 'path-missing' in run(f'C={gone}; git -C $C fetch origin -q 2>&1 | tail -2')   # faults 2026-12-09: the folder in a variable
    assert 'path-missing' in run(f'export D="{gone}"; cd "$D" && ls')
    assert 'path-missing' in run(f'for d in a b/a; do [ -d "$d/.git" ] && echo $d; done; git -C {gone} fetch -q')   # faults 2026-12-14: a loop var's test of other folders
    assert run(f'[ -d {gone} ] && git -C {gone} fetch -q') is None and run(f'T={gone}; test -d "$T" && git -C $T fetch -q') is None   # its own test of this folder
    for ok in (f'T={gone}; [ -d "$T/.git" ] && git -C "$T" status', f'T={gone}; if test -d $T; then\ngit -C $T status\nfi',
               f'T={gone}; test -d $T/ && cd $T', f'[ -d "{gone} x" ] && cd "{gone} x"', f'[ -d {gone} ] && cd {gone}/src'):
        assert run(ok) is None, ok
    for bad in (f'[ -d sub ] && echo; git -C {sub.as_posix()}/nope status', f'X=1; [ -d "$X" ] && echo; git -C {gone} status', f'[ -d {gone}-old ] && echo; git -C {gone} status'):
        assert 'path-missing' in str(run(bad)), bad
    assert run(f'C={gone}; C={tmp_path.as_posix()}; git -C $C status') is None   # set twice: no single value
    assert 'path-missing' in run(f'for r in {tmp_path.as_posix()} {gone}; do git -C $r status 2>&1; done')   # faults 2026-12-15
    assert run(f'for r in {tmp_path.as_posix()}; do git -C $r status; done') is None
    assert run(f'for r in {tmp_path.as_posix()} {gone}; do [ -d "$r" ] && git -C "$r" status; done') is None   # the loop probes its folder
    assert run(f'for r in {tmp_path.as_posix()}/{{a,b}}; do git -C $r status; done') is None   # a brace word is no folder
    lp = 'do python -c "import sys;open(sys.argv[1])" $f; done'
    assert 'sub/no-*' in run(f'for f in sub/no-*; {lp}') and run(f'for f in sub/no-*; do [ -e "$f" ] || continue; {lp[3:]}') is None
    for ok in ('shopt -s nullglob; ', 'mkdir -p sub && touch sub/no-1; '):
        assert run(f'{ok}for f in sub/no-*; {lp}') is None, ok
    assert run(f'for f in sub/no-*; do echo $f; done; for f in sub/real.py; {lp}') is None   # the loop it runs in
    bm = 'python bossy.py board beat -Session s; python bossy.py '
    assert run(bm + 'board msg k hi | tail -2')['rewrite'].endswith('msg k hi -Session s | tail -2')
    for ok in ('learn -Skill x "board msg"', 'board msg -Agent a k hi'):
        assert run(bm + ok) is None, ok
    assert gs.shell_var('$C', 'C=$(pwd); git -C $C status') is None   # a computed value
    for ok in (f'C={gone}; C=$(git rev-parse --show-toplevel); git -C $C status', f'C={gone}; C+=/x; git -C $C status',   # review 2026-12-09
               f'git -C $C status; C={gone}', f'echo "use C={gone} later"; git -C $C status', f'C={gone} true; git -C $C status'):
        assert run(ok) is None, ok
    assert run(f'git worktree add {gone} x; git -C {gone} status') is None   # made in the same call
    op = "python -X utf8 -c \"print(open('sub/miss.py').read())\""   # python -c opening a missing literal file
    for named in (op, f'git ls-files | grep -i "miss.py"; {op}', f'ls sub/miss.py; {op}'):   # a read of the name writes nothing
        assert 'script-fault path-missing' in str(run(named)), named
    for made in (f'git show HEAD:x > sub/miss.py; {op}', f'cp a sub/miss.py; {op}', f'git show HEAD:x | tee sub/miss.py; {op}',
                 f'cat a >> sub/miss.py; {op}', f'git diff --output=sub/miss.py; {op}', f'git ls-files | grep miss.py | xargs -I{{}} cp {{}} sub/; {op}'):
        assert run(made) is None, made   # an earlier step may write it
    assert 'script-fault path-missing' in str(run(f'git ls-files | grep missing.py; python -X utf8 {(sub / "missing.py").as_posix()}'))
    assert 'script-fault path-missing' in str(run(f'ls sub | grep probe.ps1; pwsh -NoProfile -File {(sub / "none" / "probe.ps1").as_posix()}'))   # ref-ok: the launcher the guard reads
    (tmp_path / 'mono' / 'shop-ui').mkdir(parents=True)   # faults 2026-12-08: repos one level down
    assert f'it is at {tmp_path.as_posix()}/mono/shop-ui' in run(f'git -C {tmp_path.as_posix()}/shop-ui status')
    out = tmp_path / 'task.output'   # text, then JSON read through open().read() + json.loads(t[t.find('{'):])
    out.write_text('started\n{"summary": "x", "result": []}', encoding='utf-8')
    rd = f"python -X utf8 -c \"import json\nt=open(r'{out.as_posix()}',encoding='utf8').read()\nd=json.loads(t[t.find('{{'):])\nfor r in d['results']: print(r)\""
    assert "no key 'results'" in run(rd)
    assert run(rd.replace("['results']", "['result']")) is None
    assert run(rd.replace(".read()", ".read().replace('summary','results')")) is None   # text changed before the parse: not walked
    assert run('time timeout 5 python a.py') is None   # VAR=1 time ...: exit 127
    rw = run('timeout 100 python -X utf8 a.py')
    assert rw['rewrite'] == 'PYTHONUNBUFFERED=1 timeout 100 python -X utf8 a.py' and run('timeout 9 python -u a.py') is None
    assert run('PYTHONUNBUFFERED=1 python a.py; timeout 9 python b.py')['rewrite'].endswith('PYTHONUNBUFFERED=1 timeout 9 python b.py')   # another segment's variable
    assert run('export PYTHONUNBUFFERED=1; timeout 9 python b.py') is None
    pipe = 'python -X utf8 kitbag.py flow --json 2>&1 | python -X utf8 -c "import sys,json;d=json.load(sys.stdin);print(d)"'
    assert 'script-fault json-stderr' in run(pipe) and 'i.e. 2>/dev/null | python -X utf8 -c' in run(pipe)   # the rewritten pipe, not a hint
    assert run(pipe.replace('2>&1', '2>/dev/null')) is None
    to_file = "kitbag.py cost --json > c.json 2>&1; python -X utf8 -c \"import json;print(json.load(open('c.json')))\""
    assert 'script-fault json-stderr' in run(to_file) and run(to_file.replace('2>&1', '2>/dev/null')) is None   # into a file read next
    papi = 'python -X utf8 kitlib/pokey/pokey.py api -Target t -Path /a | python -X utf8 -c "import sys,json;d=json.load(sys.stdin);print(d)"'
    assert 'script-fault json-pokey-pipe' in run(papi) and run(papi.replace('json.load(sys.stdin)', 'sys.stdin.read()')) is None   # HTTP <status> first
    assert run(papi.replace('d=json.load', 'sys.stdin.readline();d=json.load')) is None   # the status line skipped first


def test_reworded_calls_of_one_rule_stop_at_the_third(kit_env, monkeypatch):
    """A repeat leads with the exact rewrite, a third consecutive denial by one rule says STOP (reworded or not), a fifth messages the coordinator."""
    gd = importlib.import_module('crafty.lib.guard')
    from crafty.lib import supervise_report
    sent = []
    monkeypatch.setattr(supervise_report, 'send_board_msg', lambda *a: sent.append(a))
    got = []
    for i in range(6):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': f'ls d{i} | grep x'}, 'cwd': '.', 'session_id': 's-1', 'agent_id': 'a-1'})
        g.raw = f'ls d{i} | grep x'
        try:
            g.deny(f'kit guard: ls | grep filters file names: use Glob, e.g. Glob pattern "**/*x*" path "d{i}" (base-tool glob; AGENTS.md)')
        except gd._Done as e:
            got.append(str(e.out))
    assert 'STOP' not in got[1] and 'denied again; send exactly this instead: Glob pattern \\"**/*x*\\" path \\"d1\\".' in got[1]
    assert 'this rule denied 3 of your calls in a row' in got[2] and 'send exactly this instead: Glob pattern' in got[2]
    assert [(s[1], s[3]) for s in sent] == [('coordinator', 'rule')] and 'base-tool glob' in sent[0][2]   # once per streak


def test_live_writes_keep_bash_escaped_quotes_whole():
    """check_live_writes reads a '\\'' escape as part of one quoted word; a real redirect into the live clone is denied."""
    import pytest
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


def test_inline_cap_names_a_tool_the_role_has(monkeypatch):
    """The inline-script cap hint offers Write only to roles that have Write; others get crafty.py gate."""
    gs = importlib.import_module('crafty.lib.guard_scripts')
    assert gs.agent_writes(None) and gs.agent_writes('revy')   # revy writes repro scripts in its own dir
    monkeypatch.setattr(gs, 'agent_writes', lambda t: t != 'reader')
    raw = "python -X utf8 - <<'EOF'\n" + 'print(1)\n' * 30 + 'EOF'
    msg = {t: gs.check_base_tools({'raw': raw, 'hook': {'tool_name': 'Bash', 'agent_type': t, 'tool_input': {'command': raw}}}) or '' for t in ('reader', 'kitty')}
    assert 'crafty.py gate' in msg['reader'] and 'Write, then run' not in msg['reader'] and 'Write, then run' in msg['kitty']


def test_guard_paths_and_row_counts(monkeypatch):
    """One resolve for the guard's path rules: Git Bash /d/x only on Windows; a 1ek count keeps its mantissa (5e4 = 50000)."""
    gd, gl = importlib.import_module('crafty.lib.guard'), importlib.import_module('crafty.lib.guard_localenv')
    monkeypatch.setenv('KIT_GUARD_OS', 'linux')
    assert gd.resolve('/d/x', '') == gd._full('/d/x') and gd.resolve('a$b', '/') is None
    monkeypatch.setenv('KIT_GUARD_OS', 'windows')
    assert gd.drive_path('/d/x') == 'd:/x' and gd.drive_path('/d') == 'd:/'
    assert 'data.maxRows' in gl.check_large_writes({'raw': 'python -c "c.executemany(q, [(i,) for i in range(int(5e4))])"'})


