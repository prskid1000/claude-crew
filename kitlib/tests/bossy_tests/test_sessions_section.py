"""Dashboard Sessions = sessions + shells in one section (owner 2026-12-04): shells nest under their session's agent by host process,
the session's own shells apart, Other shells for no live session; a flagged group opens; claude outside the kit folds to one line.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area sessions-section. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

pytestmark = pytest.mark.supervise

SESS = [{'session': 's1', 'name': 'codebase-s1', 'holderPid': 100, 'agents': ['devy-a'], 'runs': ['r1'], 'coordinating': True, 'me': True,
         'started': '2026-12-04T09:00:00Z', 'beat': '2026-12-04T09:20:00Z', 'ram': 1.5},
        {'session': '', 'name': 'unregistered', 'holderPid': 200, 'agents': [], 'runs': [], 'coordinating': False, 'me': False, 'cwd': 'D:/w', 'ram': 0.5}]
SHELLS = [{'pid': 11, 'host': 100, 'owner': 'devy-a', 'state': 'running', 'cmd': 'npm test', 'age': 12},
          {'pid': 12, 'host': 100, 'owner': 'coordinator', 'state': 'STALLED', 'cmd': 'sleep 1', 'age': 30},
          {'pid': 13, 'host': 999, 'owner': 'gone', 'state': 'ORPHAN', 'cmd': 'tail', 'age': 40}]


def test_session_groups():
    from bossy.lib import supervise_resources as sr
    g = sr.session_groups(SESS, SHELLS)
    s1 = g['sessions'][0]
    assert [x['pid'] for x in s1['agents'][0]['shells']] == [11] and [x['pid'] for x in s1['shells']] == [12]
    assert g['sessions'][1]['agents'] == [] and g['sessions'][1]['shells'] == []
    assert [x['pid'] for x in g['shells_other']] == [13]


def test_sessions_section_html(kit_env):
    from bossy.lib import supervise_resources as sr
    g = sr.session_groups(SESS, SHELLS)
    j = {'at': '2026-12-04T09:30:00Z', 'next': 'NEXT 5 min', 'flags': [], 'agents': [], 'sessions': g['sessions'], 'shells_other': g['shells_other'],
         'claude_other': [{'pid': 300, 'created': '2026-12-04T08:00:00Z', 'cwd': 'D:/other', 'ram': 0.3}], 'stats': {}}
    page = sr.format_supervise_html(j, only=('sessions',))
    for want in ('2 sessions &#183; 3 shells', 'codebase-s1 (supervising)', 'unregistered 200'):
        assert want in page.lower(), want   # headings are sentence case (label_case)
    assert "id=sec-ss-s1 open" in page                     # its own shell is STALLED: the group opens itself
    assert "id=sec-ss-s1-devy-a>" in page                  # a quiet agent stays folded
    assert "id=sec-ss-other open" in page and 'other claude (not this kit)' in page.lower()
    assert 'id=sec-shells' not in page                     # the Shells card is gone
