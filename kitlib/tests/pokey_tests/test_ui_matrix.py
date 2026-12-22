"""pokey ui matrix: a variant's throw is its FAIL row and the rest still run; tester_screen raises fn's own throw; a variant's context gets only set options. Usage: python -X utf8 kitlib/tests/kit_tests.py --area ui-matrix. Exit codes: pytest's (0 pass, 1 a test failed)."""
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
