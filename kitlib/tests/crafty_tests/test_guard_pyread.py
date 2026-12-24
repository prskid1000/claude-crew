"""crafty lib/guard_scripts.py py_file_read: data-shape (a key the loaded JSON lacks, a loop over an object's keys) and py-import
(a module its sys.path lacks, a module shadowing its package, a kitbag plugin imported straight) checks of python -c code.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-pyread. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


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
    assert 'w.json' in gs.py_file_read(loop.replace('print(', 'print(f, ') % 'w', str(tmp_path), '')['deny']   # f read again (faults 2026-12-21)
    runs = "import json\nfor r in (1, %s):\n    d=json.load(open(f'run{r}.json'))\n    print(r, d['scores'])\n"   # an f-string path over the items
    (tmp_path / 'run1.json').write_text('{"scores": 1}', encoding='utf-8')
    (tmp_path / 'run2.json').write_text('{"body": {}}', encoding='utf-8')
    assert gs.py_file_read(runs % 1, str(tmp_path), '') is None and "d['scores']" in gs.py_file_read(runs % 2, str(tmp_path), '')['deny']
    plus = "import json\nfor n in ('run1', '%s'):\n    d = json.load(open(n + '.json', encoding='utf-8'))\n    print(n, d['scores'])\n"   # a name + '.json' (faults 2026-12-23)
    assert gs.py_file_read(plus % 'run1', str(tmp_path), '') is None and 'run2.json' in gs.py_file_read(plus % 'run2', str(tmp_path), '')['deny']
    mid = plus.replace("open(n +", "open('run' + n +").replace("'run1'", "'1'")   # <text> + n + <text>
    assert gs.py_file_read(mid % '1', str(tmp_path), '') is None and 'run2.json' in gs.py_file_read(mid % '2', str(tmp_path), '')['deny']
    assert gs.py_file_read(plus % 'run2' + "    if d['scores']: break\n", str(tmp_path), '') is None   # may stop before run2
    assert 'run2.json' in gs.py_file_read(plus.replace("'run1', '%s'", "'run2', 'run1'") + "    break\n", str(tmp_path), '')['deny']   # the first file is read for sure
    (tmp_path / 'v1.10.json').write_text('{"scores": 1}', encoding='utf-8')
    assert gs.py_file_read(plus % 'v1.10', str(tmp_path), '') is None   # a dotted stem is no file name
    two = "import json\nfor i in (1, 2):\n    pass\nfor f in ['run1.json', 'run2.json']:\n    d = json.load(open(f))\n    print(f, d['scores'])\n"
    assert 'run2.json' in gs.py_file_read(two, str(tmp_path), '')['deny']   # a loop that opens nothing comes first
    assert gs.py_file_read("import json\nfor r in (1, 2):\n    print(r)\nd = json.load(open(f'run{r}.json'))\nprint(d['body'])\n", str(tmp_path), '') is None   # an open after the loop: the last item only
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
    w = tmp_path / 'w.output'   # text, then JSON cut from it: walked
    w.write_text('agent noise\n{"result": "x", "n": 1}', encoding='utf-8')
    whead = f"import json\nt=open(r'{w.as_posix()}',encoding='utf8').read()\nd=json.loads(t[t.find('{{'):])\n"
    hit = gs.py_file_read(whead + "for r in d['results']:\n print(r)\nd['x']+=1", str(tmp_path), '')
    assert hit and "d['results']" in hit['deny']
    assert 'deny' not in (gs.py_file_read(whead + "print(d.get('results'))", str(tmp_path), '') or {})   # a note at most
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
               "import json\nf='nofile.json'\ndef rd(f): return json.load(open(f))\nprint(rd('r.output')['k'], f)", f"import json, re\ns=open('{w.as_posix()}').read()\nd=json.loads(s[s.find('{{'):])\ne=json.loads(re.sub('k','q',s))\nprint(e['q'])", whead + "d['results']=[]\nprint(d['results'])"):
        assert 'deny' not in (gs.py_file_read(ok, str(tmp_path), '') or {}), ok   # written, rebound, archived, changed or stored into: no guess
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
    code = "import json,glob\nfor f in glob.glob('D:/x/ev/agents*'):\n    d=json.load(open(f,encoding='utf-8'))\n    for a in d: print(f, a.get('id'))"   # a loop over the glob (faults 2026-12-21)
    assert "a.get('id')" in gs.py_file_read(code, tmp_path.as_posix(), glob_save.format(code))['deny']
    code = "import json,glob\nf=glob.glob('D:/x/ev/agents*')[0]\nd=json.load(open(f))\nfor a in d: print(a['id'])"   # v = glob(p)[0]; open(v) (faults 2026-12-22)
    assert "a['id']" in gs.py_file_read(code, tmp_path.as_posix(), glob_save.format(code))['deny']
    doc = glob_save.replace('-c "{}"', "- <<'E'\n{}\nE").format(code)   # python - <<'E': its body is the code
    sf = lambda raw: gs.check_script_faults({'raw': raw, 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix()}})
    assert "a['id']" in sf(doc) and "a['id']" in sf("py - <<'A'\nprint(1)\nA\n" + doc) and "a['id']" in sf(doc.replace("- <<'E'", "- a.json <<'E'"))   # each body with its own segment; argv after -
    assert gs.py_file_read(code.replace('d=json.load', 'f=f\nd=json.load'), tmp_path.as_posix(), glob_save.format(code)) is None   # f set twice: no layout guess
    (tmp_path / 'x.py').write_text('', encoding='utf-8')
    assert sf("python x.py <<'E'\nprint(open('nm/p.json').read())\nE") is None   # a script's stdin is data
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


def test_a_log_row_key_not_every_row_has_is_denied(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    head = "from _kit import log\nrows = [r for r in log.read_log(['calls'])]\nsw = [r for r in rows if r.get('event') == 'x']\n"
    raw = f"python -X utf8 - <<'E'\n{head}for r in sw: print(r['at'], r['hooks'], r['secs'])\nE"
    why = gs.check_script_faults({'raw': raw, 'rw': raw, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path)}})
    assert "r['hooks'], r['secs']" in why and "r.get('hooks')" in why   # every key in one deny
    for bad in ("for r in sorted(sw, key=len): r['a']", "print([x['a'] for x in log.read_log() or []])", "sw = [r for r in sw if r['at']]\nfor r in sw: r['a']"):
        assert "['a']" in gs.py_log_rows(head + bad), bad
    for ok in ("for r in sw: print(r['at'], r['event'])", "for r in sw: print(r.get('a'))", "for r in sw:\n  if 'a' in r: print(r['a'])", "for r in sw: r['a'] = 1",
               "for r in [{'a': 1}]: print(r['a'])", "for d in [{'a': r.get('b')} for r in sw]: print(d['a'])", "try:\n  [x['a'] for x in sw]\nexcept KeyError: pass",
               "for r in sw:\n  r['a'] = 1\n  print(r['a'])", "for r in sw:\n  r.update(a=1)\n  print(r['a'])", "for r in sw:\n  if {'a', 'b'} <= r.keys(): print(r['a'])",
               "import contextlib\nwith contextlib.suppress(KeyError): [x['a'] for x in sw]"):
        assert gs.py_log_rows(head + ok) == '', ok   # keys every line has, a tested or own key, a store, other data
    assert gs.py_log_rows("def read_log(p): return [{'a': 1}]\nfor r in read_log('x'): print(r['a'])") == ''   # the code's own read_log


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


@pytest.mark.real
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
    for sub, name, body in (('bossy', 'kbx.py', ''), ('pokey', 'vmod_d.py', 'import kbx\n'),
                            ('pokey', 'vmod.py', "import sys, os.path as osp\nsys.path[:0] = [osp.join(K, 'kitlib')]\n_part('d')\n")):
        (lib / sub).mkdir(exist_ok=True)
        (lib / sub / name).write_text(body, encoding='utf-8')
    part = gs.py_file_read("import sys; sys.path.insert(0, '.'); import vmod", k + '/pokey', '')
    assert part and 'vmod_d.py, which imports kbx' in part['deny']   # a part's import its module's own inserts miss (faults 2026-12-22)
    (lib / 'pokey' / 'vmod.py').write_text("import sys\ndef cfg():\n    sys.path.insert(0, osp.join(K, 'kitlib', 'bossy'))\n_part('d')\n", encoding='utf-8')
    assert gs.py_file_read("import sys; sys.path.insert(0, '.'); import vmod", k + '/pokey', '') is None   # a line names its folder
    (lib / 'pokey' / 'vmod.py').write_text("import sys\n_part('d')\ndef cfg():\n    sys.path.insert(0, osp.join(K, 'kitlib', 'bossy'))\n", encoding='utf-8')
    assert 'which imports kbx' in gs.py_file_read("import sys; sys.path.insert(0, '.'); import vmod", k + '/pokey', '')['deny']   # a line after the part runs too late


def test_guessed_module_names_and_cut_refs(tmp_path):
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
    assert 'from rpk.api import A' in read('import rpk, os\nrpk.A()') and read('import rpk\nrpk.api.get()') == ''
    (tmp_path / 'rpk' / 'fast.pyd').write_bytes(b'')
    assert read('import rpk, rpk.fast\nrpk.fast.go()') == '' and read('import rpk\nsetattr(rpk, "z", 1)\nprint(rpk.z)') == ''
    from importlib.machinery import ModuleSpec
    (tmp_path / 'pk' / 'lib' / 'fast.pyd').write_bytes(b'')
    assert 'has no nope' in read('import pk.lib.nope') and read('import pk.lib.wt') == '' and read('import pk.lib.fast') == ''   # a dotted part no folder holds
    assert gs.py_attr_miss('import m\nm.f()', 'm', ModuleSpec('m', None, origin='x/m.pyd')) == ''   # no source: no check, no crash
    assert 'load_json (line 2)' in gs.py_name_miss('import os\nprint(load_json(os.sep))')
    for ok in ('import json\nd=[x for x in range(3)]\ndef f(a):\n  global g\n  g = a\n  return [b*a for b in d]\nf(1); print(g)',
               'exec("k=1"); print(k)', 'try:\n  import yaml\nexcept ImportError:\n  yaml = None\nprint(yaml, __name__)',
               'data=[1,2]\nr=[(y:=v) for v in data]\nprint(y)', 'x: int = 1\nprint(x)', 'def f(a: Foo): return a\nprint(f(1))'):
        assert gs.py_name_miss(ok) == ''


def test_work_scripts_import_the_kitlib_layout(tmp_path):
    gs = importlib.import_module('crafty.lib.guard_scripts')
    d = str(tmp_path)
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


@pytest.mark.real
def test_rev_and_sha_misses_name_the_ref(tmp_path):
    import subprocess
    gs = importlib.import_module('crafty.lib.guard_scripts')
    d = str(tmp_path)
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


def test_script_guard_catches_relative_missing_dir_and_missing_py_file(tmp_path, monkeypatch):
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
    bare = f'cd {sub.as_posix()} && python -X utf8 %s.py | cut -c1-9'   # a bare name after its cd (faults 2026-12-23)
    assert 'holds: real.py' in run(bare % 'missing') and run(bare % 'real') is None
    assert run((bare % 'missing').replace('&& ', '&& python real.py && ')) is None   # an earlier step may write it
    for ok in (f"cd {sub.as_posix()} && python - out.py <<'EOF'\nprint(1)\nEOF", f'cd {sub.as_posix()} && python -mpytest test_x.py',
               f'cd {sub.as_posix()} || cd {tmp_path.as_posix()}; python real.py', f'cd {sub.as_posix()} & python x.py',
               f'cd {sub.as_posix()} |& python x.py', f'cd {sub.as_posix()} && ls x.py || ./gen.sh; python x.py'):   # an argument, -m, a cwd not known, a step that makes it
        assert run(ok) is None, ok
    for ok in (f"cd {sub.as_posix()} && python > out.py <<'EOF'\nprint(1)\nEOF", f'cd {sub.as_posix()} && python --version > ver.py',
               f'python --version >"{sub.as_posix()}/ver.py"', f'cd {sub.as_posix()} && python real.py "old.py -> real.py"'):   # a redirect's target is no script, a quoted > no redirect
        assert run(ok) is None, ok
    for bad in ('missing.py > out.txt', '> out.py missing.py'):
        assert 'script missing.py does not exist' in str(run(f'cd {sub.as_posix()} && python {bad}')), bad
    nm = f"python -c \"open('{sub.as_posix()}/nm/p.json')\""
    assert f'nearest existing: {sub}' in run(nm) and run('npm ci && ' + nm) is None and run('npm ci\n' + nm) is None and 'nearest' in run('cd . 2>&1 && ' + nm)   # a missing folder on the way; an earlier step may make it
    for near in ('tmp1inm6', 'nm-old'):   # the folder's name inside another one is no second naming (failed at random on a pytest folder, 2026-12-24)
        (sub / near).mkdir()
        assert 'nearest existing' in run(nm.replace('/nm/', f'/{near}/nm/')), near
    # two logged commands that worked: allowed while what they read is there, refused once it is swept
    ev = f"python -X utf8 -c \"import json;d=json.load(open('{sub.as_posix()}/T1/evidence/T1-a_evidence.json',encoding='utf8'));print(d['x'])\""
    (sub / 'T1').mkdir()
    assert 'nearest existing' in run(ev)
    (sub / 'T1' / 'evidence').mkdir()
    (sub / 'T1' / 'evidence' / 'T1-a_evidence.json').write_text('{"x": 1}', encoding='utf-8')
    assert run(ev) is None
    own = tmp_path / 'work' / 'agents' / 'a' / 'rules.py'   # an agent's own script: the import rule reads no other
    own.parent.mkdir(parents=True)
    chain = f'python -X utf8 {own.as_posix()}; python -X utf8 {sub.as_posix()}/real.py lib/decide_rules.py'
    for lib, there in ((sub / 'gone' / 'kitlib', False), (Path(__file__).resolve().parents[2], True)):   # the worktree its sys.path names
        own.write_text(f"import sys\nsys.path.insert(0, '{lib.as_posix()}')\nfrom bossy.lib import outcomes\nprint(outcomes)\n", encoding='utf-8')
        got = run(chain)
        assert got is None if there else 'imports bossy.lib' in str(got), lib
    assert run('unzip nm.zip && ' + nm) is None and run('curl -sonm.zip http://localhost/a && tool -onm && ' + nm) is None and run('tool "-onm" && ' + nm) is None
    nl = f"cd {sub.as_posix()} && python -c \"\nimport glob\nprint(glob.glob('nm/p*'))\nprint(open('nm/p.json').read())\n\""   # code on a new line; a printed glob (faults 2026-12-22)
    assert 'nearest' in run(nl) and run(nl.replace('print(glob', 'g=(glob')) is None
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
    (tmp_path / 'kitlib' / 'pokey').mkdir()   # step prompts name kit entry scripts bare: their kitlib path runs (python or command word)
    (tmp_path / 'kitlib' / 'pokey' / 'pokey.py').write_text('', encoding='utf-8')
    (tmp_path / 'kitlib' / 'bossy').mkdir()   # tmp_path is a kit tree: a cwd inside it resolves there
    (tmp_path / 'kitlib' / 'bossy' / 'kitbag.py').write_text('', encoding='utf-8')
    pk = f'python -X utf8 {tmp_path.as_posix()}/kitlib/pokey/pokey.py seat release -Agent a'
    assert run('python -X utf8 pokey.py seat release -Agent a')['rewrite'] == pk and run('python -X utf8 tool.py') is None   # entry scripts only
    gd = importlib.import_module('crafty.lib.guard')
    assert gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': str(tmp_path)}).script_rewrite('pokey.py seat release -Agent a') == pk
    assert 'kitlib' not in gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': str(tmp_path)}).script_rewrite(f'cd {sub.as_posix()} && pokey.py x')   # after a cd: no guess
    bt = 'python -X utf8 pokey.py seat release -Agent a'   # in the kit: a bare name is still a kit run (no foreground timeout cap)
    gb = importlib.import_module('crafty.lib.guard_basetools')
    assert gb.check_base_tools({'cmd': bt, 'raw': bt, 'rw': bt, 'hook': {'tool_name': 'Bash', 'tool_input': {'command': bt, 'timeout': 600000}, 'cwd': gs.paths.KIT_DIR}, 'config': {}}) is None
    wt = tmp_path / 'wt'   # a cwd inside another kit tree: that tree's script
    (wt / 'kitlib' / 'bossy').mkdir(parents=True)
    (wt / 'kitlib' / 'bossy' / 'kitbag.py').write_text('', encoding='utf-8')
    assert gs.bare_kit_script('kitbag.py', str(wt)) == f'{wt.as_posix()}/kitlib/bossy/kitbag.py'
    assert 'kitlib' not in str(run(f'cd {wt.as_posix()} && python -X utf8 kitbag.py x') or '')   # after a cd: no guess (python form too)
    assert 'kitlib' not in gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': 'x'}, 'cwd': str(tmp_path)}).script_rewrite('Push-Location /x; pokey.py a')
    (tmp_path / 'pokey.py').write_text('', encoding='utf-8')
    assert run('python -X utf8 pokey.py seat release -Agent a') is None   # the cwd's own file wins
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
    assert 'path-missing' in run(f'for r in {tmp_path.as_posix()} {gone}; do git -C $r status 2>&1; done')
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
    (tmp_path / 's' / 'subagents').mkdir(parents=True)   # no -Session in the call: the subagent's own live board row (faults 2026-12-23)
    (tmp_path / 's' / 'subagents' / 'agent-x1.jsonl').write_text('SESSION k-1-ab   (pass -Session k-1-ab to beat / check / leave)\n', encoding='utf-8')
    monkeypatch.setattr(gs.paths, 'kit_path', lambda *a: str(tmp_path / 'board'))
    (tmp_path / 'board').mkdir()
    sent = 'python bossy.py board msg -To b -Text "a <b>"'
    by = lambda who, c=sent: gs.check_script_faults({'raw': c, 'rw': c, 'hook': {'tool_name': 'Bash', 'cwd': str(tmp_path), 'agent_id': who, 'transcript_path': str(tmp_path / 's.jsonl')}})
    mine = str(tmp_path / 's' / 'subagents' / 'agent-x1.jsonl')
    for status, tr, want in (('left', mine, None), ('working', '', None), ('working', 5, None), ('working', mine, sent + ' -Agent k-1')):   # '': maybe another agent's quoted line
        (tmp_path / 'board' / 'k-1-ab.json').write_text(json.dumps({'agent': 'k-1', 'status': status, 'transcript': tr}), encoding='utf-8')
        assert (by('x1') or {}).get('rewrite') == want, (status, tr)
    for ok in (sent + ' -agent x', sent + ' -From:x', 'python bossy.py board msg -To b \\\n -Text "hi"'):   # a named sender; a continued line
        assert by('x1', ok) is None, ok
    for say in ('python bossy.py board msg -To b -Text "run board beat -Session o-9 now"', 'echo "board beat -Session o-9 failed"; ' + sent,
                'echo bossy.py board beat -Session o-9; ' + sent):   # a -Session in text is no sender
        assert by('x1', say)['rewrite'] == say + ' -Agent k-1' and by('', say) is None, say
    for beat in ('python bossy.py board beat -Session m-3; ', 'O="python bossy.py"; $O board beat -Note "a -Session o-9 b" -Session "m-3" && '):
        assert by('x1', beat + sent)['rewrite'] == beat + sent + ' -Session m-3', beat
    assert by('x2') is None and by('') is None   # no transcript, the main session: the usage line
    monkeypatch.undo()
    assert gs.shell_var('$C', 'C=$(pwd); git -C $C status') is None   # a computed value
    for ok in (f'C={gone}; C=$(git rev-parse --show-toplevel); git -C $C status', f'C={gone}; C+=/x; git -C $C status',   # review 2026-12-09
               f'git -C $C status; C={gone}', f'echo "use C={gone} later"; git -C $C status', f'C={gone} true; git -C $C status'):
        assert run(ok) is None, ok
    assert run(f'git worktree add {gone} x; git -C {gone} status') is None   # made in the same call
    (tmp_path / 'work' / 'agents' / 'k').mkdir(parents=True)   # faults 2026-12-22: os.chdir() before open(sys.argv[2], 'w') wrote it elsewhere
    k, src = tmp_path / 'work' / 'agents' / 'k', "import os, sys\nout = sys.argv[2]\nos.chdir(sys.argv[1])\nopen(out, 'w')\n"
    dump = f'cd {k.as_posix()} && python -X utf8 dump.py {tmp_path.as_posix()} %s 2>&1 && python -c "open(\'o.json\')"'
    for code, deny in ((src, True), (src.replace("out = sys.argv[2]", "out = os.path.abspath(sys.argv[2])"), False),
                       (src.replace('os.chdir(sys.argv[1])', 'os.chdir(os.path.dirname(__file__))'), False), (src + 'os.chdir(HOME)\n', False)):
        (k / 'dump.py').write_text(code, encoding='utf-8')   # a made-absolute path, a chdir to its own folder or back: no guess
        assert (f'pass {k.as_posix()}/o.json' in str(run(dump % 'o.json'))) == deny and run(dump % f'{tmp_path.as_posix()}/o.json') is None, code
    assert run(dump.split(' && python -c')[0] % 'o.json') is None   # no later step reads it from cwd: the target may be meant
    op = "python -X utf8 -c \"print(open('sub/miss.py').read())\""   # python -c opening a missing literal file
    for named in (op, f'git ls-files | grep -i "miss.py"; {op}', f'ls sub/miss.py; {op}'):   # a read of the name writes nothing
        assert 'script-fault path-missing' in str(run(named)), named
    tried = 'python -c "\n%sfor l in open(\'sub/miss.py\'):\n    try: 0\n    except: 0\n"'
    assert 'path-missing' in run(tried % '')
    assert not any(run(a + tried % b) for a, b in (('a; ', ''), ('', 'try: 0\nexcept: 0\n'), ('', 'from contextlib import suppress\nwith suppress():\n '), ('', 'if 0:\n '), ('', 'import subprocess\n')))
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
    for lp, kw in (('for f in a b; do timeout 9 python $f; done', 'do'), ('if true; then timeout 9 python a.py; fi', 'then')):   # faults 12-22..23: the variable before do / then broke the loop
        assert run(lp)['rewrite'] == lp.replace(f'{kw} timeout', f'{kw} PYTHONUNBUFFERED=1 timeout'), lp
    pf = run('git show HEAD:a.py | python -X utf8 -m pyflakes - 2>&1 | grep -v x; pyflakes - ; python -m pyflakes a.py')   # '-' is a file name to pyflakes
    assert pf['rewrite'] == 'git show HEAD:a.py | python -X utf8 -m pyflakes 2>&1 | grep -v x; pyflakes ; python -m pyflakes a.py' and 'or stdin' in pf['why']
    assert run('sort -m pyflakes -') is None   # -m of another program
    xa = 'git diff HEAD --name-only{} -- "*.py" | grep -v x | xargs -r python -X utf8 a.py'   # a deleted file's name reached open()
    assert run(xa.format(''))['rewrite'] == xa.format(' --diff-filter=d')
    for bad in ('git diff --name-only{} | xargs cat', 'git -C . diff --name-only{} | grep -E "\\.(py|js)$" | xargs -P 4 cat x'):
        assert run(bad.format(''))['rewrite'] == bad.format(' --diff-filter=d')
    for ok in (xa.format(' --diff-filter=AM'), 'git diff --name-only | xargs git add', 'git diff --name-only; ls | xargs cat x', 'git diff -- --name-only | xargs cat x',
               'git ls-tree -r --name-only HEAD diff | xargs cat x', 'git diff -R --name-only | xargs cat x'):
        assert run(ok) is None, ok   # filtered, a step that takes deleted names, another pipe, a path, another git command, a reversed diff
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
    monkeypatch.setattr(sys, 'path', [p for p in sys.path if not p.replace('\\', '/').rstrip('/').endswith('kitlib/crafty')])   # as crafty.py guard
    monkeypatch.delitem(sys.modules, 'kit_config', raising=False)   # FLAKY-2: the counter's param import failed unless an earlier test added it
    got = []
    for i in range(6):
        g = gd._Guard({'tool_name': 'Bash', 'tool_input': {'command': f'ls d{i} | grep x'}, 'cwd': '.', 'session_id': 's-1', 'agent_id': 'a-1'}, True)
        g.raw = f'ls d{i} | grep x'
        try:
            g.deny(f'kit guard: ls | grep filters file names: use Glob, e.g. Glob pattern "**/*x*" path "d{i}" (base-tool glob; AGENTS.md)')
        except gd._Done as e:
            got.append(str(e.out))
    assert 'STOP' not in got[1] and 'denied again; send exactly this instead: Glob pattern \\"**/*x*\\" path \\"d1\\".' in got[1]
    assert 'this rule denied 3 of your calls in a row' in got[2] and 'send exactly this instead: Glob pattern' in got[2]
    assert [(s[1], s[3]) for s in sent] == [('coordinator', 'rule')] and 'base-tool glob' in sent[0][2]   # once per streak
