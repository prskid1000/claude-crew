"""pokey not-tested reasons: each NOT_TESTED check's exact blocker reaches the owner ask, keptOpen and the task comment; a vague one fails finalize -Check. Usage: python -X utf8 kitlib/tests/kit_tests.py --area report-nt-reasons. Exit codes: pytest's (0 pass, 1 a test failed)."""
from pokey.lib.report import nt_question, nt_reason, nt_reasons, nt_vague, report_data, report_html

J1 = {'id': 'J1', 'screen': 'holds / purge job', 'result': 'NOT_TESTED', 'cause': 'env-data',
      'env_fix': 'coordinator: a quote row unbooked and expired over 30 days, then run the purge job', 'observed': '[S1] 0 unbooked rows (full text: a.txt)'}
J2 = {'id': 'J2', 'screen': 'POST quote', 'result': 'NOT_TESTED', 'cause': 'tool-down', 'observed': '[S2] No site has a failing price hook. (full text: b.txt)'}


def test_reason_names_check_screen_cause_and_blocker():
    assert nt_reason(J1) == 'J1 holds / purge job (env-data): coordinator: a quote row unbooked and expired over 30 days, then run the purge job'
    assert nt_reason(J2) == 'J2 POST quote (tool-down): No site has a failing price hook.'   # no env_fix: observed, tags and pointer cut
    assert nt_reason(J1, 4).endswith(': coordinator: a quote row …')


def test_reasons_share_the_budget_and_skip_other_results():
    rs = nt_reasons([J1, {'id': 'P1', 'result': 'PASS'}, J2], budget=16)
    assert [r.split(' ', 1)[0] for r in rs] == ['J1', 'J2'] and rs[0].endswith('…')
    assert nt_reasons([{'id': 'P1', 'result': 'PASS'}]) == []


def test_question_lists_each_blocker():
    q = nt_question('t1', 2, '; '.join(nt_reasons([J1, J2])), 'https://d/1')
    assert q.startswith('t1: 2 check(s) not tested: J1 holds / purge job (env-data): ') and '; J2 POST quote (tool-down): ' in q and q.endswith('Report https://d/1. Close it or retest?')


def test_reports_show_the_blocker():
    res, cells = {'checks': [J1, J2]}, {}
    rd = report_data('T', 'T10', {'title': 'T'}, res, {'files': {}}, {}, 'qa', '2026-12-07', '', cells)
    assert rd['results'][0]['saw'].endswith('<br>**Blocked:** coordinator: a quote row unbooked and expired over 30 days, then run the purge job')
    assert '**Blocked:**' not in rd['results'][1]['saw'] and cells['J1']['why'].startswith('coordinator: a quote row')
    html = report_html('T', 'T10', {'title': 'T'}, res, {'files': {}, 'folderLink': ''}, {}, 'qa', '2026-12-07', '')
    assert '<b>Blocked:</b> coordinator: a quote row unbooked' in html


def test_vague_blocker_fails_the_check():
    from pokey.lib import finalize
    assert finalize.nt_vague is nt_vague and finalize.NT_MIN_WORDS == 6   # _check refuses with the same rule
    assert nt_vague([J1, J2, {'id': 'J3', 'result': 'not_tested', 'env_fix': 'env issue'}, {'id': 'P1', 'result': 'PASS'}]) == ['J2', 'J3']   # any case
    assert nt_reasons([{'id': 'J3', 'screen': 's', 'result': 'not_tested', 'env_fix': 'env issue'}]) == ['J3 s: env issue']
