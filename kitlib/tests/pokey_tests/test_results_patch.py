"""pokey results patch: a patch that drops evidence items or cuts a text field is refused unless it says force; finalize's [Bug] naming area. Usage: python -X utf8 kitlib/tests/kit_tests.py --area results-patch. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os

import pytest

from pokey.lib.results import results


def _run(tmp_path):
    d = tmp_path / 'T1'
    os.makedirs(d)
    (d / 'results.json').write_text(json.dumps({'checks': [{'id': 'X3', 'observed': 'list sorted [basis] Note: audit row kept', 'evidence': ['a.png', 'b.log']}]}), encoding='utf-8')
    return str(tmp_path)


def test_patch_refuses_cut_text_and_dropped_evidence(tmp_path):
    rd = _run(tmp_path)
    for row in ({'observed': 'list sorted'}, {'evidence': ['a.png']}):
        with pytest.raises(RuntimeError, match='drop evidence or cut text'):
            results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': row}}))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': ['a.png', 'b.log', 'c.png'], 'result': 'PASS_WITH_NOTE'}}}))
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'result': 'PASS'}}}))   # an enum, not cut text
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': ['r.png'], 'firstAttempt': 'NOT_TESTED'}}}))   # an adopted retry
    assert 'patched T1' in results('patch', run_dir=rd, code='T1', patch=json.dumps({'set': {'X3': {'evidence': []}}, 'force': True}))


def test_finalize_bug_area_from_tested_task():   # lessons 2026-12-02/05: a new [Bug] got no naming key
    from pokey.lib.finalize import key_area
    keys = {'t1': '', 't2': 'WEB-ORD-12', 't3': 'APP-KYC-4'}
    assert key_area(['t1', 't2', 't3'], keys.get) == 'WEB-ORD' and key_area(['t1', None], keys.get) == ''
