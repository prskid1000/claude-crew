"""pokey evidence doc (video_doc.py): vidy's analysis doc rendered from a fixture index (any video: optional sections left out, prose
lint clean), the failure frame marked, each doc target and attach target through stubbed kit commands, the corpus written under its lock; devtools.py note's
mr.note / body-line fallback. Usage: python -X utf8 kitlib/tests/kit_tests.py --area video-doc. Exit codes: pytest's."""
import json, subprocess, sys

import pytest

from conftest import clean_env

pytest.importorskip('cv2', reason='never here: no cv2')

# one subprocess per test: video.py reads its config and cache root at import (the temp kit's)
SETUP = r'''
import json, os, sys, types
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/pokey', KIT + '/kitlib/bossy']
import numpy as np, cv2
import video as v
key, root = 'abcdef0123456789', os.path.join(TMP, 'media')
v.cache_root = lambda: root
kd = os.path.join(root, key); os.makedirs(kd)
v.save_json(os.path.join(kd, 'fetch.json'), {'link': 'https://media.example/v/1', 'kind': 'video', 'file': os.path.join(kd, 'none.mp4'), 'sha': 'f' * 40,
            'fetcher': 'http', 'meta': {'date': '2026-12-01'}})
ix = v.ix_dir(key); os.makedirs(os.path.join(ix, 'keyframes'))
kf = []
for n, t in enumerate((0.0, 12.5, 40.0)):
    p = os.path.join(ix, 'keyframes', f'frame-{n}.jpg')
    cv2.imwrite(p, np.full((90, 160, 3), 60 * n, np.uint8)); kf.append({'ref': f'k{n:03d}', 't': t, 'file': p})
v.save_json(os.path.join(ix, 'detect.json'), {'keyframes': kf, 'events': [], 'duration': 61})
v.save_json(os.path.join(ix, 'vision.json'), {'items': [{'ref': x['ref'], 't': x['t'], 'text': 'Step ' + x['ref'], 'ui': 'kitchen', 'frames': [x['file']]} for x in kf], 'pending': []})
v.save_json(os.path.join(ix, 'index.json'), {'duration': 61, 'chunks': []})
calls = []
def stub(cmd, timeout=600, **kw):
    calls.append([os.path.basename(cmd[3])] + cmd[4:])
    out = {'evidence': json.dumps({'files': {os.path.basename(f): {'src': 'https://docs.example/img/' + os.path.basename(f)} for f in cmd[8:]}}),
           'doc': 'https://docs.example/d/42'}.get(cmd[4], 'ok')
    return types.SimpleNamespace(returncode=0, stdout=out + '\n', stderr='[publish] a warning, never a link\n')
v.CALL = stub
how_to = {'answer': 'A cook slices an onion and fries it in three steps.', 'context': {'kind': 'how-to', 'recorded': 'host, 2026-12-01'},
          'timeline': [{'t': '0:00', 'ref': 'k000', 'action': 'Shows the board', 'outcome': 'Onion in view'},
                       {'t': '0:12', 'ref': 'k001', 'action': 'Slices', 'screen': 'Step 2: slice thin', 'outcome': 'Rings on the board'},
                       {'t': '0:13', 'ref': 'k001', 'action': 'Stirs', 'outcome': 'Pan heats'}],
          'findings': [{'t': '0:40', 'ref': 'k002', 'mark': 'seen', 'text': 'Three steps, no failure shown.'}], 'confidence': 'high', 'why': 'every keyframe read'}
bug = dict(how_to, answer='Save fails with an error toast at 0:40.', context={'kind': 'bug report', 'product': 'Sample app', 'item': 'T-1'},
           failures=[{'t': '0:40', 'ref': 'k002', 'what': 'Save refused', 'box': [0.5, 0.0, 1.0, 0.25],
                      'errors': [{'source': 'ui', 'text': 'Could not save: code 500'}]}],
           mismatches=[{'task': 'Save works offline', 'video': 'Saved online'}], steps=['Open the form', 'Press Save'], questions=['Which account?'])
def render(spec):
    return v.render_doc(key, spec, v.doc_dir(key))
def lint(text):
    kinds, banned = v.kitbag.writing_standards(KIT)
    return v.kitbag.prose_check('video-analysis', text, kinds['video-analysis'], banned)
'''


def _run(kit, tmp_path, body, media=None):
    cfg = tmp_path / 'media.json'
    cfg.write_text(json.dumps(media or {}), encoding='utf-8')
    code = f'KIT, TMP = {str(kit)!r}, {str(tmp_path)!r}\n' + SETUP + body
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home'), {'KIT_MEDIA_CONFIG': str(cfg)}), timeout=120)
    lines = [x for x in r.stdout.splitlines() if x.startswith('{')]
    assert lines, r.stderr[-1500:]
    return json.loads(lines[-1])


@pytest.mark.real
def test_video_doc_non_software_video_leaves_optional_sections_out(kit, tmp_path):
    o = _run(kit, tmp_path, "t, im = render(how_to)\nprint(json.dumps({'t': t, 'im': im, 'lint': lint(t)}))")
    t = o['t']
    assert o['lint'] == [], o['lint']
    assert [s for s in ('## Context', '## Timeline', '## Key points', '## Confidence') if s not in t] == []
    assert not any(s in t for s in ('## Failure points', '## Task vs video', '## Reproduction', '## Open questions', 'Product / app'))
    assert t.startswith('# Video analysis: ') and '**Result:** A cook slices' in t and '**Video kind:** how-to' in t and '- 0:40 k002, seen: Three steps' in t
    assert '| 0:12 | ![k001](' in t and 'Step 2: slice thin' in t and len(o['im']) == 2


@pytest.mark.real
def test_video_doc_bug_report_marks_the_failure_frame(kit, tmp_path):
    o = _run(kit, tmp_path, "import os\nt, im = render(bug)\nprint(json.dumps({'t': t, 'im': [os.path.basename(x) for x in im], 'ok': all(os.path.isfile(x) for x in im), 'lint': lint(t)}))")
    t = o['t']
    assert o['lint'] == [] and o['ok']
    assert t.index('## Timeline') < t.index('## Failure points') < t.index('## Key points') < t.index('## Task vs video') < t.index('## Reproduction')
    assert '**UI:**\n> Could not save: code 500' in t and '**Product / app:** Sample app' in t
    assert any(x.endswith('-marked.jpg') for x in o['im']) and any(x.endswith('-crop.jpg') for x in o['im'])


@pytest.mark.real
def test_video_doc_lint_flags_a_missing_required_section(kit, tmp_path):
    body = ("t, im = render(how_to)\ntry:\n    render(dict(how_to, findings=[])); no_findings = 'rendered'\n"
            "except ValueError as e:\n    no_findings = str(e)\n"
            "try:\n    render(dict(how_to, findings=[{'t': 0, 'ref': 'k000', 'text': 'x'}])); no_mark = ''\nexcept ValueError as e:\n    no_mark = str(e)\n"
            "try:\n    render(dict(how_to, findings=[{'t': 0, 'ref': 'k999', 'mark': 'seen', 'text': 'x'}]))\nexcept ValueError as e:\n    no_mark += str(e)\n"
            "print(json.dumps({'lint': lint(t.replace('## Key points', '## Notes')), 'nf': no_findings, 'nm': no_mark}))")
    o = _run(kit, tmp_path, body)
    assert any('missing sections: ## Key points' in x for x in o['lint']) and '"findings"' in o['nf'] and 'finding 1 lacks mark' in o['nm'] and 'no keyframe k999' in o['nm']


@pytest.mark.real
def test_video_corpus_write_under_lock(kit, tmp_path):
    body = ("cf = os.path.join(TMP, 'corpus.json'); v.corpus_file = lambda: cf\nseen, real = [], v.os_lock\n"
            "v.os_lock = lambda p, w, say='': seen.append(os.path.basename(p)) or real(p, w, say)\n"
            "v.save_json(cf, {'a': {'recall': 0.5}}); snap = v.load_json(cf)\n"
            "v.save_json(cf, dict(snap, b={'recall': 1.0}))\n"   # a feedback lands while a bench --record runs
            "v.corpus_update(lambda cj: cj['a'].update(recall=0.9), 'bench --record')\n"
            "print(json.dumps({'seen': seen, 'corpus': v.load_json(cf)}))")
    assert _run(kit, tmp_path, body) == {'seen': ['corpus.json.lock'], 'corpus': {'a': {'recall': 0.9}, 'b': {'recall': 1.0}}}


@pytest.mark.real
def test_video_doc_unread_standards_publish_nothing(kit, tmp_path):
    body = ("sf = os.path.join(TMP, 'spec.json'); v.save_json(sf, how_to)\nsys.argv = ['video.py', 'doc', key, '--file', sf]\n"
            "v.kitbag.writing_standards = lambda *a: ({}, [])\nprint(json.dumps({'rc': v.v_doc(key), 'calls': calls}))")
    cfg = tmp_path / 'media.json'
    cfg.write_text('{}', encoding='utf-8')
    code = f'KIT, TMP = {str(kit)!r}, {str(tmp_path)!r}\n' + SETUP + body
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home'), {'KIT_MEDIA_CONFIG': str(cfg)}), timeout=120)
    assert json.loads(r.stdout.splitlines()[-1]) == {'rc': 1, 'calls': []} and 'nothing was judged, run it again' in r.stdout, r.stderr[-1500:]


@pytest.mark.parametrize('media,item,mr,want', [
    ({}, 'T-1', 'https://git.example/g/r/-/merge_requests/7', ['evidence', 'doc', 'tracker comment', 'note']),
    ({'vidy': {'docTarget': 'file'}}, 'T-1', 'https://git.example/g/r/-/merge_requests/7', ['tracker attach']),
    ({'vidy': {'attach': 'none'}}, 'T-1', 'https://git.example/g/r/-/merge_requests/7', ['evidence', 'doc']),
    ({}, '', '', ['evidence', 'doc']),
])
@pytest.mark.real
def test_video_doc_publish_targets(kit, tmp_path, media, item, mr, want):
    body = ("t, im = render(how_to)\nmd = os.path.join(v.doc_dir(key), 'analysis.md'); open(md, 'w', encoding='utf-8').write(t)\n"
            f"res = v.publish_doc(key, md, im, 'Video analysis: x', {item!r}, {mr!r})\n"
            "ks, bn = v.kitbag.writing_standards(KIT)\n"
            "lc = [v.kitbag.prose_check('comment-video', c[6], ks['comment-video'], bn) for c in calls if c[1:3] == ['tracker', 'comment']]\n"
            "print(json.dumps({'res': res, 'calls': calls, 'md': open(md, encoding='utf-8').read(), 'lint_comment': lc[0] if lc else None}))")
    o = _run(kit, tmp_path, body, media)
    got = [' '.join(c[1:3]) if c[0] == 'crafty.py' else c[1] for c in o['calls']]
    assert got == want, o
    if 'doc' in want:
        assert o['res']['doc'] == 'https://docs.example/d/42' and 'https://docs.example/img/' in o['md']
    if 'tracker comment' in want:
        c = o['calls'][2]
        assert c[3:6] == ['T-1', '-Kind', 'comment-video'] and o['lint_comment'] == [] and o['calls'][1][-2:] == ['--key', 'T-1:video-analysis-abcdef01'] and 'https://docs.example/d/42' in c[6] and o['res']['mr'].endswith(': linked')
    if media.get('vidy', {}).get('docTarget') == 'file':
        assert o['calls'][0][4].endswith('analysis.md') and o['res']['doc'].endswith('analysis.md') and 'not linked' in o['res']['mr']
    if not item and not mr:
        assert set(o['res']) == {'doc'}


@pytest.mark.real
def test_devtools_doc_title_drops_the_video_suffix(kit, tmp_path):
    code = (f"import sys, types; sys.path[:0] = [r'{kit}/kitlib', r'{kit}/kitlib/crafty']\nimport devtools as d\n"
            "d.task_key = lambda s: 'K-1'\nd.naming = lambda: types.SimpleNamespace(make=lambda what, f: f['kind'])\n"
            "print(d.doc_title('T-1', 'video-analysis-abcdef01', 'x', 1) + '|' + d.doc_title('T-1', 'testing-doc', 'x', 1))")
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    assert (r.stdout.strip().splitlines() or [r.stderr[-800:]])[-1] == 'Video analysis|Testing doc'


NOTE = r'''
import json, sys
sys.path[:0] = [KIT + '/kitlib', KIT + '/kitlib/crafty']
import devtools as d
calls = []
def host(verb, **a):
    calls.append(verb)
    return {'mr.get': {'title': 'T', 'description': 'Body'}, 'mr.note': NOTE_ANSWER, 'mr.update': {'web_url': 'u'}}[verb]
d._host = host
print(json.dumps({'out': d.mr_note('https://git.example/g/r/-/merge_requests/7', 'Video analysis: https://docs.example/d/42'), 'calls': calls}))
'''


@pytest.mark.parametrize('answer,want', [({'note': 11}, ['mr.get', 'mr.note']), ({'raw': 'UNSUPPORTED'}, ['mr.get', 'mr.note', 'mr.update'])])
@pytest.mark.real
def test_devtools_note_comment_or_body_line(kit, tmp_path, answer, want):
    code = f'KIT, NOTE_ANSWER = {str(kit)!r}, {answer!r}\n' + NOTE
    r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path),
                       env=clean_env(str(tmp_path / 'home')), timeout=60)
    o = json.loads([x for x in r.stdout.splitlines() if x.startswith('{')][-1]) if '{' in r.stdout else pytest.fail(r.stderr[-1500:])
    assert o['calls'] == want and ('comment 11' in o['out'] if 'note' in answer else 'body line' in o['out'])


@pytest.mark.real
def test_video_input_faults_keep_what_is_there(kit, tmp_path):
    """A refresh of a dead link keeps the old copy, a cut download is an error, an upright phone's size is turned, a non-ASCII image is read,
    a video with no decoded frame is tried again."""
    body = """
import http.server, threading
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header('Content-Length', '1000'); self.end_headers(); self.wfile.write(b'x' * 10)
    def log_message(self, *a): pass
srv = http.server.HTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
o = {}
try:
    v.http_get(f'http://127.0.0.1:{srv.server_port}/a', os.path.join(TMP, 'a.bin')); o['cut'] = 'passed'
except OSError as e:
    o['cut'] = str(e)
for n in ('c.mp4', 'd.mp4'):
    with open(os.path.join(TMP, n), 'wb') as f: f.write(b'v')
o['copy'] = v.key_of(os.path.join(TMP, 'c.mp4')) == v.key_of(os.path.join(TMP, 'd.mp4'))   # a copied file is one index
with open(os.path.join(TMP, 'd.mp4.events.json'), 'w') as f: f.write('[]')
o['side'] = v.key_of(os.path.join(TMP, 'c.mp4')) != v.key_of(os.path.join(TMP, 'd.mp4'))   # its action log is its own
taken, lock, tool0, grow = [], v.busy, v.tool, os.path.join(TMP, 'c.mp4')
def grown(key, minutes):
    taken.append(key); open(grow, 'ab').write(b'more'); return types.SimpleNamespace(close=lambda: None)
v.busy, v.tool = grown, lambda n: ''; v.v_fetch(grow); o['onekey'] = bool(v.ix_dir(taken[0]))   # a file still being written
a, b = (os.path.join(TMP, n) for n in ('s1.png', 's2.png'))
for p in (a, b): cv2.imencode('.png', np.zeros((4, 6, 3), np.uint8))[1].tofile(p)
log0, grow, v.log = v.log, a, lambda *x: None
o['oneindex'] = v.v_index(a) == 0 and bool(v.ix_dir(taken[-1])); v.busy, v.tool, v.log = lock, tool0, log0
v.tool = lambda n: ''
for p in (a, b): cv2.imencode('.png', np.zeros((4, 6, 3), np.uint8))[1].tofile(p)
v.fetch(a); cv2.imencode('.png', np.ones((4, 6, 3), np.uint8))[1].tofile(a); o['own'] = v.sha_file(v.fetch(b)['file']) == v.sha_file(b)   # a changed original is never its copy's answer
p, q = (os.path.join(TMP, n) for n in ('e1.png', 'e2.png'))
for f in (p, q):
    cv2.imencode('.png', np.zeros((5, 6, 3), np.uint8))[1].tofile(f); open(f + '.events.json', 'w').write('[]')
v.fetch(p); o['log'] = v.fetch(q)['sidecars'] == {'events': v.norm_link(q) + '.events.json'}   # an equal copy answers with its own action log
v.sha_file = lambda p: 's';v.tool = lambda n: ''; link = 'https://media.example/x.mp4'
def good(link, d):
    p = os.path.join(d, 'a.mp4'); open(p, 'w').close(); return {'kind': 'video', 'file': p}
v.select = lambda l: 'http'; v.FETCHERS['http'] = good; first = v.fetch(link)
v.FETCHERS['http'] = lambda l, d: v.unreadable('404'); o['refresh'] = v.fetch(link, True)['kind']; o['kept'] = v.fetch(link).get('cached') and os.path.isfile(first['file'])
src = os.path.dirname(first['file']); os.replace(src, src + '.was'); os.makedirs(src); open(os.path.join(src, 'a.mp4'), 'w').write('part')   # a killed refresh
o['killed'] = v.fetch(link).get('cached') and os.path.getsize(first['file'])
hs = []
def held(link, d):
    hs.append(open(os.path.join(d, 'a.mp4'), 'w')); hs[0].write('part'); hs[0].flush(); return v.unreadable('cut')
v.FETCHERS['http'] = held; v.fetch(link, True); o['held'] = v.fetch(link)['kind'] == ('unreadable' if os.name == 'nt' else 'video')   # another run reads the partial file of a failed refresh
hs[0].close(); o['back'] = v.fetch(link).get('cached') and os.path.getsize(first['file']); o['nothing'] = v.bench(only='nope')['fails'][0][:15]
v.FETCHERS['http'] = good
with open(first['file']): o['read'] = v.fetch(link, True)['kind']   # another run has the file open
def cut(link, d):
    open(os.path.join(d, 'a.mp4'), 'w').write('part'); return v.unreadable('cut')
v.FETCHERS['http'] = cut
with open(first['file']): v.fetch(link, True)
o['whole'] = v.fetch(link).get('cached') and os.path.getsize(first['file'])   # a cut refresh wrote into the good copy another run had open
def full(a, b):
    os.makedirs(b); raise OSError('disk full')
real, v.shutil.copytree = v.shutil.copytree, full; v.FETCHERS['http'] = good
with open(first['file']): o['full'] = v.fetch(link, True)['kind'] == ('unreadable' if os.name == 'nt' else 'video')
v.shutil.copytree = real; o['tmp'] = os.path.exists(src + '.was.tmp')
def killed(*a): raise KeyboardInterrupt
o['conv'] = []
v.FETCHERS['http'] = lambda l, d: (open(os.path.join(d, 'a.mp4'), 'w').write('new'), {'kind': 'video', 'file': os.path.join(d, 'a.mp4')})[1]
for n, tool in (('seekable', 'x'), ('sha_file', '')):   # killed in the conversion or the hash: the kept copy
    real = getattr(v, n); setattr(v, n, killed); v.tool = lambda _: tool
    try: v.fetch(link, True)
    except KeyboardInterrupt: pass
    setattr(v, n, real); v.tool = lambda _: ''; o['conv'].append(v.fetch(link).get('cached') and os.path.getsize(first['file']))
v.save_json(v.corpus_file(), {'e': {'media': 'evicted', 'link': 'l'}, 'n': {}}); o['skips'] = [v.bench(only=k)['fails'][0][:34] for k in 'en']
v.tool = lambda n: n
v.run = lambda *a, **k: types.SimpleNamespace(stdout=json.dumps({'streams': [{'codec_type': 'video', 'width': 1920, 'height': 1080, 'side_data_list': [{'rotation': -90}]}], 'format': {'duration': '3'}}), returncode=0)
i = v.probe('x'); o['size'] = [i['width'], i['height']]
p = os.path.join(TMP, 'b\u00e9.png'); cv2.imencode('.png', np.zeros((4, 6, 3), np.uint8))[1].tofile(p); o['img'] = list(v.imread(p).shape); o['none'] = v.imread('nope') is None
v.keyframes = lambda *a: None; o['again'] = v.detect('x', i, TMP).get('degraded')
v.run = lambda *a, **k: types.SimpleNamespace(stdout='', stderr='held', returncode=1)
try: v.probe('x'); o['probe'] = 'length 0'
except RuntimeError as e: o['probe'] = 'held' in str(e)
v.detect, v.probe, os.environ['X'] = (lambda *a: 1 / 0), (lambda p: {}), ''
for st in ('detect', 'vision'):
    os.path.exists(v.osp.join(ix, st + '.json')) and os.remove(v.osp.join(ix, st + '.json'))
o['crash'] = v.stage(key, 'vision')['degraded'] and not v.stage(key, 'vision').get('cached')   # the frame finder died: looked at again
print(json.dumps(o))"""
    assert _run(kit, tmp_path, body) == {'cut': '10 of 1000 bytes came', 'refresh': 'unreadable', 'kept': True, 'killed': 0, 'held': True, 'back': 0, 'nothing': 'nothing checked', 'read': 'video', 'whole': 0, 'full': True, 'tmp': False, 'conv': [0, 0], 'skips': ['nothing checked: corpus e: media e', 'nothing checked: corpus n: media o'], 'size': [1080, 1920], 'img': [4, 6, 3], 'none': True, 'again': True, 'copy': True, 'side': True, 'onekey': True, 'oneindex': True, 'own': True, 'log': True, 'probe': True, 'crash': True}


@pytest.mark.real
def test_video_parts_say_what_they_do_not_know(kit, tmp_path):
    """A video that ends early has no idle after its last picture and says so; a part shows the speech and the screen that began before it; the tuning applies nothing while a clip was not looked at."""
    body = """
o = {}
v.save_json(os.path.join(ix, 'transcribe.json'), {'segments': [{'t': 10, 't_end': 30, 'text': 'long talk'}, {'t': 1, 't_end': 5, 'text': 'over'}]})
v.save_json(os.path.join(ix, 'index.json'), {'duration': 61, 'chunks': []}); v.grab = lambda *a: None
o['read'] = [x for x in v.read(key, 20, 25) if x[:3] in ('say', 'scr')]
base = dict(events=[], kept=[], cands=[], cursor=[], revisits=[], budget=1, tau=1, tau_mu=1, pulse=0, ms_per_frame=1, fills=[], analysis=[1, 1], fps=2, shown=[], images=[], anchors=[], cover=lambda *a: (None, 0))
v.keyframes = lambda *a, **k: dict(base, frames_analysed=20)
for n, dur in (('cut', 60.0), ('whole', 10.4)):
    d = v.detect('x', {'width': 4, 'height': 4, 'duration': dur}, TMP); o[n] = [d.get('reason', '')[:25], [(e['t'], e['t_end']) for e in d['events'] if e['kind'] == 'idle']]
a, b = {'z': np.ones(3)}, {'z': np.ones(3)}; xs = [a, b]; v.drop(xs, b); o['drop'] = len(xs) == 1 and xs[0] is a
v.log, v.run, v.media_state = (lambda *x: None), (lambda *x, **k: None), (lambda n: os.path.join(TMP, n))
for n, c in (('one', {'a': {'recall': 1.0}}), ('skip', {'a': {'recall': 1.0}, 'b': {'skipped': 'x'}}), ('none', {})):
    v.bench = lambda *x: {'fails': [], 'corpus': c}
    v.tune(1); o[n] = v.load_json(os.path.join(TMP, 'params.json'))['active']
print(json.dumps(o))"""
    assert _run(kit, tmp_path, body) == {'read': ['say 0:10: long talk', 'screen 0:12 (the last one read before this part): Step k001'], 'cut': ['read only to 0:10 of 1:00', [[0.0, 10.0]]],
                                         'whole': ['', [[0.0, 10.4]]], 'drop': True, 'one': True, 'skip': False, 'none': False}


@pytest.mark.real
def test_video_doc_failed_upload_or_link_is_no_success(kit, tmp_path):
    body = ("""o, ok = [], v.CALL
sf = os.path.join(TMP, 'spec.json'); v.save_json(sf, how_to); sys.argv = ['video.py', 'doc', key, '--file', sf, '--item', 'T-1', '--prose-ok', 'x']
for bad in ('', 'evidence', 'tracker'):
    v.CALL = lambda cmd, timeout=600, **kw: types.SimpleNamespace(returncode=1, stdout='', stderr='down') if cmd[4] == bad else ok(cmd)
    o.append([v.v_doc(key), v.load_json(os.path.join(v.doc_dir(key), 'published.json')).get('failed')])
print(json.dumps({'o': o}))""")
    assert _run(kit, tmp_path, body)['o'] == [[0, None], [1, 'pictures'], [1, 'tracker']]


@pytest.mark.real
def test_video_captions_and_kinds(kit, tmp_path):
    """Rolling captions keep each word once and a line of digits that is text; a moving GIF is a recording; an unreadable picture says so."""
    body = """
from PIL import Image
p = os.path.join(TMP, 'a.vtt')
cues = ['open the order page', 'open the order page' + chr(10) + 'and press save', '404']
open(p, 'w', encoding='utf-8').write('WEBVTT' + chr(10) * 2 + ''.join(f'{i + 1}{chr(10)}00:00:0{i + 1}.000 --> 00:00:0{i + 2}.000{chr(10)}{c}{chr(10) * 2}' for i, c in enumerate(cues)))
o = {'text': [s['text'] for s in v.parse_vtt(p)]}
fr = [Image.new('RGB', (8, 8), c) for c in ('red', 'blue')]
g, s = os.path.join(TMP, 'm.gif'), os.path.join(TMP, 's.gif')
fr[0].save(g, save_all=True, append_images=fr[1:]); fr[0].save(s)
d = v.key_dir('K'); os.makedirs(os.path.join(d, 'src'), exist_ok=True)
json.dump({'kind': 'video'}, open(os.path.join(d, 'fetch.json'), 'w'))
open(os.path.join(d, 'src', 'a.vtt'), 'w').write('WEBVTT'); v.CFG['stt']['baseUrl'] = 'http://127.0.0.1:1'
v.ix_dir = lambda k: d; v.save_json(os.path.join(d, 'probe.json'), {'audio': True})
o['needs'] = v.needs('K', 'transcribe')   # an empty sidecar: the speech server, so its lease first
o['kinds'] = [v.kind_of_file(g), v.kind_of_file(s)]
print(json.dumps(o))
"""
    o = _run(kit, tmp_path, body)
    assert o == {'text': ['open the order page', 'and press save', '404'], 'kinds': ['video', 'image'], 'needs': True}, o
