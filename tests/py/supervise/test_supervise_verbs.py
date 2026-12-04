"""Smoke of the ported supervise verbs on a temp kit (CONVERT phase: no traceback, the parsed shapes; full suites: test phase).
Usage: python -X utf8 -m pytest tests/py -m supervise (through crafty.py gate). Exit codes: pytest's (0 pass, 1 a test failed)."""
import json

import pytest

pytestmark = pytest.mark.supervise


def test_supervise_json_shape(run):
    r = run('bossy', 'supervise', '-Json', timeout=300)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert {'at', 'seconds', 'summary', 'flags', 'report', 'tiers', 'nextBeat'} <= set(o)
    assert o['tiers'] == ['essential', 'heavy']   # a fresh state: the heavy tier is due
    assert not [f for f in o['flags'] if 'section failed' in f['what']], o['flags']


def test_supervise_second_run_steps_aside_or_essential(run):
    assert run('bossy', 'supervise', '-Json', timeout=300).returncode == 0
    r = run('bossy', 'supervise', '-Json', '-Takeover', timeout=300)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['tiers'] == ['essential']   # heavy ran under supervise.fullSweepMinutes ago: no check twice


@pytest.mark.parametrize('args', [['usage', '-Context', '-Json'], ['stats'], ['storage']])
def test_verbs_run(run, args):
    r = run('bossy', *args, timeout=300)
    assert 'Traceback' not in r.stderr, r.stderr
    assert r.returncode in (0, 1), r.stderr
