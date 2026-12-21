"""pokey ui matrix: a variant's throw is its FAIL row and the rest still run; tester_screen raises fn's own throw. Usage: python -X utf8 kitlib/tests/kit_tests.py --area ui-matrix. Exit codes: pytest's (0 pass, 1 a test failed)."""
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


def test_tester_screen_raises_the_original_throw(monkeypatch):
    monkeypatch.setattr(uc, 'qa_cfg', lambda: {})
    with pytest.raises(AssertionError):
        uc.tester_screen(_S(), _bare_assert)
    assert uc.tester_screen(_S(), lambda v: {'error': 'data, not a throw'})[0]['result'] == {'error': 'data, not a throw'}
