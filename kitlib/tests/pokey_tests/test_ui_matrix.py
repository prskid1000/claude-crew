"""pokey ui matrix: a variant's throw is its FAIL row and the rest still run; tester_screen raises fn's own throw; a variant's context gets only set options;
contrast, hit test, page check and recording on a real page; a failed phone action raises. Usage: python -X utf8 kitlib/tests/kit_tests.py --area ui-matrix. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from pokey.lib import ui_checks as uc


class _Page:
    viewport_size = {'width': 1, 'height': 1}

    def set_viewport_size(self, v):
        pass


class _S:
    page = _Page()


def _bare_assert(v):
    assert v['viewport'] == 'never'


def test_matrix_throw_is_its_fail_row():
    seen = []

    def fn(v):
        seen.append(v['tag'])
        if len(seen) == 1:
            raise RuntimeError('boom')
        return {'result': 'PASS'}
    rows = uc.matrix(_S(), fn, {'viewports': ['1366x768', '390x844']})
    assert [r['result']['result'] for r in rows] == ['FAIL', 'PASS'] and 'boom' in rows[0]['result']['error'] and len(seen) == 2


def test_variant_page_context_and_close(monkeypatch):
    """_variant_page: only set options reach new_context (a non light/dark theme: no colour scheme); close ends the tab, then the context."""
    from pokey.lib import browser as b
    seen = []
    ctx = type('C', (), {'close': lambda self: seen.append('ctx')})()
    br = type('B', (), {'new_context': lambda self, **k: seen.append(k) or ctx})()
    monkeypatch.setattr(uc.ep, 'marked_ua', lambda browser: '')
    monkeypatch.setattr(uc.ep, 'block_service_workers', lambda c, o: None)
    for n, f in (('browser_opts', lambda t: {}), ('qa_of', lambda p: {}), ('set_qa', lambda p, q: None), ('close_tab', lambda p, k: seen.append('tab')),
                 ('open_tab', lambda browser, key, agent=None, ctx=None: 'page')):
        monkeypatch.setattr(b, n, f)
    s, hold = type('S', (), {'key': 'k', 'page': None})(), {'url': 'about:blank'}
    assert uc._variant_page(s, br, {'viewport': '390x844', 'theme': 'sepia'}, None, hold) == 'page'
    hold['close']()
    assert seen == [{'viewport': uc.dims('390x844')}, 'tab', 'ctx']


def test_tester_screen_raises_the_original_throw(monkeypatch):
    monkeypatch.setattr(uc, 'qa_cfg', lambda: {})
    with pytest.raises(AssertionError):
        uc.tester_screen(_S(), _bare_assert)
    assert uc.tester_screen(_S(), lambda v: {'error': 'data, not a throw'})[0]['result'] == {'error': 'data, not a throw'}


def test_matrix_names_a_failed_connect():
    s = _S()
    s.page = _Page()
    s.page.url, s.page.context = 'about:blank', type('C', (), {'storage_state': lambda self: {}})()
    s.connect = lambda: (_ for _ in ()).throw(RuntimeError('CDP refused'))
    rows = uc.matrix(s, lambda v: {'result': 'PASS'}, {'viewports': ['1366x768', '390x844']}, parallel=2)
    assert [r['result']['error'] for r in rows] == ['no browser connection: CDP refused'] * 2


@pytest.mark.real
def test_checks_and_recording_on_a_real_page(tmp_path, monkeypatch):
    """contrast reads any CSS colour, hit_test takes the shown one of two same texts, page_check starts each state with empty storage in
    one load, a recording lasts as long as its last screen stood."""
    import shutil
    import subprocess
    from pokey.lib import browser as b, engine_playwright as ep
    if not b.CHROME or not shutil.which('ffmpeg'):
        pytest.skip('never here: no Chrome or no ffmpeg')
    monkeypatch.setenv('CLAUDE_RUNTIME', str(tmp_path))   # the recording goes to a runtime: from the live clone tmp_path is inside the kit
    html = tmp_path / 'p.html'
    html.write_text("""<p id=a style="color:oklch(0.55 0 0);background:oklch(0.5 0 0)">text</p><p id=b style="color:rgb(0,0,0)">text</p>
<b style="display:none">Save</b><button>Save</button>
<script>document.title = String(localStorage.length); localStorage.setItem('x', '1')</script>""", encoding='utf-8')
    br = ep.playwright().chromium.launch(executable_path=b.CHROME, headless=True)
    try:
        page = br.new_page()
        page.goto(html.as_uri())
        bad, good = uc.contrast(page, '#a'), uc.contrast(page, '#b')
        assert not bad['pass'] and bad['ratio'] < 1.5 and good['pass'], (bad, good)
        assert uc.hit_test(page, [{'text': 'Save'}])['pass']
        s = type('S', (), {'page': page, 'engine': 'chrome'})()
        stop = b.record(s, str(tmp_path / 'r.mp4'))
        page.wait_for_timeout(1500)
        d = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', stop()], capture_output=True, text=True)
        assert float(d.stdout) > 1, d
    finally:
        br.close()
    fns = "window.__uic = { settle: () => '', openAll: () => 0, scan: () => [{ el: document.title }], fit: () => [] };" \
          "for (const k of ['layout', 'rows', 'svgs', 'cols', 'stray', 'links']) window.__uic[k] = () => []"
    res = uc.page_check(fns, html.as_uri(), [800], [[]], str(tmp_path), 's')
    assert [r['clipped'] for r in res] == [[{'el': '0'}]] * 2, res


def test_phone_actions_quote_text_and_raise_on_failure(monkeypatch):
    import types
    from pokey.lib import ui_android as ua
    sent, ans = [], {'code': 0, 'out': '', 'err': ''}
    monkeypatch.setattr(ua, 'adb', lambda *a, **k: sent.append(a) or types.SimpleNamespace(**ans))
    monkeypatch.setenv('ANDROID_SERIAL', '192.168.1.3:40001')
    assert ua.tag() == '192.168.1.3_40001'
    say = []
    assert ua.run('type', ["it's *", '', '', ''], say.append) == 0 == ua.run('openurl', ['http://h/a?b=1&c=2', '', '', ''], say.append)
    assert sent[0][-1] == """'it'"'"'s%s*'""" and sent[1][-1] == "'http://h/a?b=1&c=2'"
    for bad in ({'code': 1, 'out': '', 'err': 'error: device offline'}, {'code': 0, 'out': 'Starting: Intent\nError: Activity not started, unable to resolve Intent', 'err': ''}):
        ans.update(bad)
        with pytest.raises(RuntimeError, match='device offline|unable to resolve'):
            ua.run('openurl', ['x', '', '', ''], say.append)
