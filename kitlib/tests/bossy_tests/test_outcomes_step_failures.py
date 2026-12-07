"""Failed / stopped / waited workflow steps grouped by type for the tidy prep digest (bossy/lib/outcomes.py step_failure_groups).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area outcomes-step-failures. Exit codes: pytest's (0 pass, 1 a test failed)."""
from bossy.lib import outcomes


def _st(res, typ, role, err='', at='2026-12-05T10:00', mrs=()):
    return {'result': res, 'type': typ, 'label': f'{typ}:a', 'role': role, 'err': err, 'at': at, 'mrAll': list(mrs)}


def test_step_failure_groups_types_and_actions():
    term = "The term 'D:/k/tools/run.cmd' is not recognized as a name of a cmdlet, function, script file, or executable program."
    runs = [{'run': 'b-1', 'kind': 'build', 'mrAll': ['shop-web!7'], 'steps': [
        _st('wait', 'decide', 'steppy', 'PENDING dec-a-1 (no answer within 9 min; wait again)'),
        _st('wait', 'decide', 'steppy', 'PENDING dec-b (no answer within 9 min; wait again)', at='2026-12-05T11:00'),
        _st('fail', 'release', 'steppy', 'Exit code 1\n&: ' + term),
        _st('fail', 'track', 'steppy', term, mrs=['https://gitlab.com/g/shop-api/-/merge_requests/3']),
        _st('fail', 'close', 'checky', 'T1 not published: results.json does not exist.'),
        _st('fail', 'close-retry', 'checky', 'Nothing was published for T1.'),
        _st('stopped', 'handoff', 'devy'),
        _st('pass', 'build', 'devy'),
        _st('fail', 'order', 'steppy', 'x', at='2026-11-01T00:00')]}]   # before since: out
    gs = {(g['result'], g['sig']): g for g in outcomes.step_failure_groups(runs, outcomes._at('2026-12-01T00:00Z'))}
    assert len(gs) == 4 and gs[('wait', 'PENDING')]['n'] == 2 and gs[('wait', 'PENDING')]['action'].startswith('lesson:')
    t = next(g for (r, s), g in gs.items() if 'is not recognized' in s)
    assert t['n'] == 2 and t['kinds'] == 'release 1 track 1' and t['repos'] == 'shop-web 1 shop-api 1' and t['action'].startswith('kit fix item:')
    c = gs[('fail', "checky close: the agent's summary")]   # an agent's prose: one type per role and step kind (a retry folds in)
    assert c['n'] == 2 and c['action'].startswith('lesson: bossy.py learn -Skill checky') and 'Nothing was published' not in c['sig']
    assert gs[('stopped', 'no result: the run ended or stopped first')]['action'] == 'kit fix item: the resume / handoff path in workflows/buildy.js'
    two = [{'run': 'b-2', 'steps': [_st('fail', 'check', 'steppy', 'FAILED: kit-tests area red'), _st('fail', 'check', 'steppy', 'FAILED: shop-api build broke')]}]
    assert len(outcomes.step_failure_groups(two)) == 2   # only kit decide words fold to one type
    assert list(gs.values())[0]['n'] >= list(gs.values())[-1]['n'] and outcomes._mr_repo('org/shop-app#12') == 'shop-app'
