"""Session history (owner 2026-12-04): 2 fake transcripts, one resumed (a CLI version change), one compacted; the second read
parses only new lines; a workflow step session, a hidden one, context per call, unpriced tokens; the History block's copy chip,
folded groups and the step session -> run match.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area session-history. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json
import pytest

pytestmark = pytest.mark.supervise
NOW = datetime.datetime(2026, 12, 4, 12, 0).astimezone()


def _ln(kind, at, ver='2.0.1', **kw):
    o = {'type': kind, 'timestamp': f'2026-12-04T{at}:00.000Z', 'version': ver, 'sessionId': 's'}
    o.update(kw)
    return json.dumps(o, separators=(',', ':'))


def _asst(at, mid, ver='2.0.1', tool=None, out=100):
    content = [{'type': 'tool_use', 'id': 'tu', 'name': tool, 'input': {}}] if tool else [{'type': 'text', 'text': 'ok'}]
    return _ln('assistant', at, ver, message={'id': mid, 'role': 'assistant', 'model': 'claude-opus-4-1', 'content': content,
                                              'usage': {'input_tokens': 10, 'output_tokens': out, 'cache_read_input_tokens': 1000, 'cache_creation_input_tokens': 50}})


def _user(at, text, ver='2.0.1', **kw):
    return _ln('user', at, ver, message={'role': 'user', 'content': text}, **kw)


def test_session_history(kit_env, tmp_path):
    from bossy.lib import session_history as sh, supervise_resources as sr
    d = tmp_path / 'proj'
    d.mkdir()
    a = [_user('08:00', 'fix the login bug ' + 'x' * 200), _asst('08:01', 'msg_1', tool='Agent'), _asst('08:01', 'msg_1', tool='Bash'),
         _user('08:02', [{'type': 'tool_result', 'content': 'secret body'}]), _asst('08:03', 'msg_2'),
         _user('10:00', 'continue', ver='2.0.2'), _asst('10:05', 'msg_3', ver='2.0.2')]
    b = [_ln('ai-title', '09:00', aiTitle='Compaction run'), _user('09:00', 'hello'), _asst('09:02', 'msg_9'),
         _user('09:04', 'summary of the earlier part', isCompactSummary=True), _asst('09:05', 'msg_10')]
    (d / 'sa.jsonl').write_text('\n'.join(a) + '\n', encoding='utf-8')
    (d / 'sb.jsonl').write_text('\n'.join(b) + '\n', encoding='utf-8')
    nl = chr(13) + chr(10)
    w = [_user('11:00', '[Workflow harness - computed task] x' + nl + '  STEP (devy, role lead): fix T2.' + nl + ' more'),
         _ln('assistant', '11:01', message={'id': 'm_w', 'model': 'acme-x', 'content': [], 'usage': {'input_tokens': 5, 'output_tokens': 1, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}})]
    (d / 'sw.jsonl').write_text('\n'.join(w) + '\n', encoding='utf-8')
    (d / 'sh.jsonl').write_text(_user('11:30', 'hi') + '\n', encoding='utf-8')
    cf = str(tmp_path / 'cache.json')
    hx = sh.history(NOW, dirs=[str(d)], cache_file=cf)
    s = {x['id']: x for x in hx['sessions']}
    assert s['sa']['kind'] == 'coordinator' and s['sa']['calls'] == 3 and s['sa']['ctx'] == 1060 and s['sa']['ctxPk'] == 1060 and s['sa']['hit'] == 94.3
    assert s['sw']['kind'] == 'workflow' and s['sw']['step'] == 'devy · fix T2.' and s['sw']['unpriced'] == 6 and s['sw']['unpricedModels'] == ['acme-x'] and s['sw']['cost'] == 0.0
    assert s['sh']['hidden'] and hx['totals']['turns'] == 4   # sa 2 + sb 1 + sw 1; the hidden session is not counted
    assert s['sa']['resumes'] == 1 and len(s['sa']['segs']) == 2 and s['sa']['turns'] == 2
    assert s['sa']['title'] == 'fix the login bug ' + 'x' * 62 and len(s['sa']['title']) == 80
    assert s['sa']['agents'] == 1 and s['sa']['tools'] == 2 and s['sa']['tok']['out'] == 300   # msg_1 streamed twice: counted once
    assert s['sa']['active'] == 8 * 60   # 08:00-08:03 and 10:00-10:05; the 2 h gap is idle
    assert s['sb']['compactions'] == 1 and s['sb']['title'] == 'Compaction run' and s['sb']['resumes'] == 0
    assert 'secret body' not in open(cf, encoding='utf-8').read()
    with open(d / 'sb.jsonl', 'a', encoding='utf-8') as fh:   # incremental: only the new line is parsed
        fh.write(_user('09:06', 'one more') + '\n')
    off = json.load(open(cf, encoding='utf-8'))[str(d / 'sb.jsonl')]['off']
    hx = sh.history(NOW, dirs=[str(d)], cache_file=cf)
    assert {x['id']: x for x in hx['sessions']}['sb']['turns'] == 2 and off > 0
    h = sr.page_helpers({'at': NOW.isoformat()})
    html = sr.history_html(h, hx)
    assert "data-cp='claude --resume sa'" in html and 'Median session' in html and "class='rgg cl' data-g='dg-other'" in html and 'id=sh-hours' in html
    runs = [{'id': 'A', 'started': '2026-12-04T08:00:00', 'at': '2026-12-04T12:00:00', 'roles': 'checky 2'},
            {'id': 'B', 'started': '2026-12-04T08:55:00', 'at': '2026-12-04T09:40:00', 'roles': 'devy 1'}]
    assert sr._run_of({'first': '2026-12-04T09:00:00', 'step': 'devy · fix'}, runs)['id'] == 'B'   # overlapping runs: the step's role, then the latest start
