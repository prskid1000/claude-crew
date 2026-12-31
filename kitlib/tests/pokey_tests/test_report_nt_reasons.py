"""pokey not-tested reasons: each NOT_TESTED check's exact blocker reaches the owner ask, keptOpen and the task comment; a vague one fails finalize -Check; Notes merge same-text note audits and an over-cap report names its largest parts. Usage: python -X utf8 kitlib/tests/kit_tests.py --area report-nt-reasons. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from pokey.lib.report import PALETTE, RESULTS, nt_question, nt_reason, nt_reasons, nt_vague, pass_says_nt, report_data, report_html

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
    res = {'checks': [{'id': 'P1', 'result': 'pass'}, {'id': 'A1', 'result': 'Pending'}]}   # md and HTML: one verdict, any result case counted
    rd = report_data('T', 'T10', {'title': 'T'}, res, {'files': {}}, {}, 'qa', '2026-12-21', '')
    html = report_html('T', 'T10', {'title': 'T'}, res, {'files': {}, 'folderLink': ''}, {}, 'qa', '2026-12-21', '')
    assert rd['verdict'] == 'Passed so far — other-lane checks pending' and f"<b>{rd['verdict']}</b>" in html and (rd['pass'], rd['pend']) == (1, 1)
    html = report_html('T', 'T10', {'title': 'T'}, res, {'files': {}, 'folderLink': "https://x/a'b", 'label': 'a&b'}, {}, 'qa', '2026-12-21', 'https://g/?a=1&b=2')
    assert "href='https://x/a&#39;b'>a&amp;b</a>" in html and "href='https://g/?a=1&amp;b=2'" in html   # a ' or & in a link keeps the attribute whole
    assert set(PALETTE) == set(RESULTS)   # a colour per result name; pokey results.py RESULTS owns the names


def test_vague_blocker_fails_the_check():
    from pokey.lib import finalize
    assert finalize.nt_vague is nt_vague and finalize.NT_MIN_WORDS == 6   # _check refuses with the same rule
    assert nt_vague([J1, J2, {'id': 'J3', 'result': 'not_tested', 'env_fix': 'env issue'}, {'id': 'P1', 'result': 'PASS'}]) == ['J2', 'J3']   # any case
    assert nt_reasons([{'id': 'J3', 'screen': 's', 'result': 'not_tested', 'env_fix': 'env issue'}]) == ['J3 s: env issue']
    assert finalize.pass_says_nt is pass_says_nt   # results patch and _check refuse a PASS whose text says NOT_TESTED
    rows = [{'id': 'P1', 'result': 'PASS', 'observed': 'stays NOT_TESTED: pre-fix build never run'}, {'id': 'P2', 'result': 'PASS_WITH_NOTE', 'verify': 'NOT TESTED | no build'},
            {'id': 'P3', 'result': 'PASS', 'firstAttempt': 'NOT_TESTED', 'observed': 'sorted'}, J1,   # firstAttempt: the retried attempt (adoptRetry)
            {'id': 'P4', 'result': 'PASS', 'observed': 'key hidden. First attempt NOT_TESTED (rm-staging only); retried on hm-staging'},   # a retry's history
            {'id': 'P5', 'result': 'PASS', 'notAsWritten': 'other role', 'observed': 'ok'}, {'id': 'P6', 'result': 'NOT_TESTED', 'notAsWritten': 'other role'}]   # ran differently: never PASS

    assert pass_says_nt(rows) == ['P1', 'P2', 'P5']
    shaped = [{'id': 'S1', 'subtask_id': 't1'}, {'id': 'S2', 'expected': 'x'}]   # _check shape: publish counts a row only under its subtask
    assert finalize.shape_gaps(shaped, 2) == (['S2'], ['expected']) and finalize.shape_gaps(shaped, 1) == ([], ['expected'])


def test_same_note_audits_share_one_bullet():
    moved = [{'id': f'K{i}', 'result': 'PASS_WITH_NOTE', 'verify': f'Note audit: the unexercised part moved to K{i}n'} for i in (1, 2, 12)]
    odd = {'id': 'K3', 'result': 'PASS', 'verify': 'Note audit: the unexercised part moved to K3n2'}
    rd = report_data('T', 'T10', {'title': 'T'}, {'checks': moved + [odd], 'findings': ['f1']}, {'files': {}}, {}, 'qa', '2026-12-09', '')
    assert rd['notes'] == ['**K1, K2, K12** re-test / note audit: Note audit: the unexercised part moved to K1n, K2n, K12n',
                           '**K3** re-test / note audit: Note audit: the unexercised part moved to K3n2', 'f1']


def test_over_cap_report_names_its_largest_parts():
    from pokey.lib.finalize import _prose_where
    mp = ('\n## Failures in detail\n\n### H4 — width\n**Steps:** a b c\n**Saw:** a b c d e f\n**Independent re-test:** confirmed\n\n'
          '### H5 — hero\n**Steps:** a\n**Saw:** a b\n\n## Notes\n\n- **K1, K2** re-test / note audit: x y\n- one finding here\n')
    assert _prose_where(mp, ['(all): a sentence of 30 words (max 25): x']) == ['sentence of 30 words at report line 15 (Notes)']
    assert _prose_where(mp, ['(all): a sentence of 30 words (max 25): not in the report']) == []
    out = _prose_where(mp, ['(prose): 1051 words (max 900)', 'Notes: 19 bullets (max 15)'], top=2)
    assert out == ['largest: H4 what_was_done 3 + observed 6 + verify 1 (10 words); Notes K1, K2 verify (8 words)',
                   'Notes bullets (2): K1, K2 verify, findings[0]']


@pytest.mark.parametrize('state, kept', [('UNKNOWN', 'run finalize again'), ('N/A', 'test it on its own target'), ('NOT-DEPLOYED', '')])
def test_an_unread_deploy_state_never_fails_a_task(monkeypatch, state, kept):
    """N287: a host that did not answer is no result: the task stays open, only a task that really is not deployed fails testing."""
    from types import SimpleNamespace as NS
    from pokey.lib import finalize_publish as fp, prepare
    monkeypatch.setattr(prepare, 'deployed_rows', lambda mrs, target: [{'mr': 'w!5', 'target': target, 'state': state, 'detail': 'n/a for st'}])
    failed, none = [], dict(pending=0, fail=0, notTested=0, notTestedHold=0, ntWhy=[])
    me = NS(code='A', run={}, run_dir='', target='st', try_say=None, is_local='', sibling_hold=lambda i: none, set_failed_testing=lambda *a: failed.append(1))
    rec = {**none, 'total': 1, 'ranLater': 0, 'notTested': 1, 'undeployed': 1}
    fp._Publish.resolve_outcome(me, rec, {'id': 'T1', 'mrs': 'w!5'}, 0)
    assert kept in rec.get('keptOpen', '') and bool(failed) == (not kept)
