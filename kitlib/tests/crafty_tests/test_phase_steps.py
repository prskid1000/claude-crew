"""phase-steps: the user's own steps at a phase boundary (steps.custom): entries read, bad entries a blocking FAIL, a command's exit code
its state, a skill step a DO line, task / dir as env vars (shell characters in {task} refused). In-process, the command runner faked.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area phase-steps. Exit codes: pytest's (0 pass, 1 a test failed)."""
import types

from crafty.lib import phase_steps as ps

CUSTOM = {'merge': {'pre': [{'name': 'lint', 'run': 'make lint T={task}'}, {'name': 'look', 'skill': 'open the MR for {task}', 'blocking': False}, {'name': 'x'}]}}


def test_phase_steps_reads_entries_and_flags_bad_ones():
    got = ps.steps_for('merge', 'pre', CUSTOM)
    assert [s['name'] for s in got] == ['lint', 'look', '#3'] and got[1]['blocking'] is False and got[2]['bad']
    assert ps.steps_for('code', 'post', CUSTOM) == [] and ps.steps_for('merge', 'pre', {}) == []


def test_phase_steps_run_state_from_exit_code():
    seen = []
    fake = lambda rc: (lambda cmd, **k: seen.append(cmd) or types.SimpleNamespace(returncode=rc, stdout='done\n', stderr=''))
    s = ps.steps_for('merge', 'pre', CUSTOM)
    assert ps.run_step(s[0], '', 'T-1', fake(0)) == ('PASS', 'exit 0: done') and seen == ['make lint T=T-1']
    assert ps.run_step(s[0], '', 'T-1', fake(3))[0] == 'FAIL'
    assert ps.run_step(s[1], '', 'T-1') == ('DO', 'open the MR for T-1') and ps.run_step(s[2], '', '')[0] == 'FAIL'


def test_phase_steps_values_go_as_env_and_shell_text_is_refused():
    seen = []
    fake = lambda cmd, **k: seen.append((cmd, k['env']['KIT_TASK'], k['env']['KIT_DIR'])) or types.SimpleNamespace(returncode=0, stdout='', stderr='')
    s = ps.steps_for('merge', 'pre', CUSTOM)[0]
    assert ps.run_step(s, 'D:/w t', 'T-1', fake)[0] == 'PASS' and seen == [('make lint T=T-1', 'T-1', 'D:/w t')]   # {dir} unused: any value
    state, text = ps.run_step(s, '', 'T-1 & del x', fake)
    assert state == 'FAIL' and 'KIT_TASK' in text and ps.run_step(s, '', 'T-1\n', fake)[0] == 'FAIL' and len(seen) == 1   # never run
