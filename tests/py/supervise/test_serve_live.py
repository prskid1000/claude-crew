"""/api/live sweep data (kitbag_serve.py live_data, owner 2026-12-04): stale = report older than 2 x heartbeat, osNext carried, a
section's checked never older than the sweep. Data only: UI changes are proved by kitbag.py ui-check (owner 2026-12-04).
Usage: python -X utf8 -m pytest tests/py/supervise/test_serve_live.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import importlib.util, json, sys
import os.path as osp

import pytest

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'skills')


def _kb():
    if 'kitbag' not in sys.modules:   # by path: skills/bossy on sys.path would shadow the bossy package with bossy.py
        spec = importlib.util.spec_from_file_location('kitbag', osp.join(SKILLS, 'bossy', 'kitbag.py'))
        sys.modules['kitbag'] = m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    return sys.modules['kitbag']


@pytest.fixture
def sv(kit_env, tmp_path, monkeypatch):
    s = _kb().plugin('serve')
    rd = tmp_path / 'reports'
    rd.mkdir()
    monkeypatch.setattr(s, 'report_dir', lambda: str(rd))
    monkeypatch.setitem(s._COLL, 'checked', {})
    monkeypatch.setattr(s, '_SWEEP_SEEN', {'key': None, 'at': None, 'os': None, 'next': None})
    s.rd = rd
    return s


def test_sweep_stale_osnext_and_checked(sv):
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': '2020-01-01T00:00:00Z'}), encoding='utf-8')
    sw0 = sv.live_data()['sweep']
    assert sw0['stale'] and sw0['age'] > 3600
    now = _kb().kit_stamp()
    (sv.rd / 'supervise-report.json').write_text(json.dumps({'at': now, 'osNext': now, 'next': 'NEXT 5 min (x)'}), encoding='utf-8')
    sv._COLL['checked']['head'] = '2020-01-01T00:00:00Z'
    lv = sv.live_data()
    assert not lv['sweep']['stale'] and lv['sweep']['osNext'] == now and lv['sweep']['hb'] >= 5
    assert lv['checked']['head'] == lv['sweep']['at']


def test_dash_files_take_a_datetime_as_iso(tmp_path):
    """write_supervise_html's data (dash_live _js, every section file): a datetime a source hands over is ISO, never a crash."""
    import datetime
    _kb()
    from bossy.lib.dash_live import _js, _iso
    t = datetime.datetime(2026, 12, 4, 15, 39, tzinfo=datetime.timezone.utc)
    assert json.loads(_js({'at': t, 'day': t.date()})) == {'at': '2026-12-04T15:39:00+00:00', 'day': '2026-12-04'}
    assert _iso(t.date()) == '2026-12-04'
    with pytest.raises(TypeError):
        _js({'x': object()})
