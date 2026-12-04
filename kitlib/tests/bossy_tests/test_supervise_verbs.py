"""Smoke of the ported supervise verbs on a temp kit (CONVERT phase: no traceback, the parsed shapes; full suites: test phase).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-verbs. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

import pytest

from conftest import kit_template
from helpers import entry

pytestmark = pytest.mark.supervise


@pytest.fixture(scope='module')
def first(tmp_path_factory):
    """(kit, CompletedProcess): one module kit and its first `supervise -Json` (a fresh state), shared by the shape and second-run checks."""
    k = kit_template(tmp_path_factory, ['skills/', 'kitlib/', 'ROUTER.md', 'AGENTS.md']).fresh(str(tmp_path_factory.mktemp('sup') / '.claude'))
    os.makedirs(osp.join(osp.dirname(k), 'home'), exist_ok=True)
    return k, entry(k, 'bossy', 'supervise', '-Json', timeout=300)


@pytest.mark.real   # the area's supervise run end to end
def test_supervise_json_shape(first):
    r = first[1]
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert {'at', 'seconds', 'summary', 'flags', 'report', 'tiers', 'nextBeat'} <= set(o)
    assert o['tiers'] == ['essential', 'heavy']   # a fresh state: the heavy tier is due
    assert not [f for f in o['flags'] if 'section failed' in f['what']], o['flags']


@pytest.mark.real
def test_supervise_second_run_steps_aside_or_essential(first):
    assert first[1].returncode == 0
    r = entry(first[0], 'bossy', 'supervise', '-Json', '-Takeover', timeout=300)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['tiers'] == ['essential']   # heavy ran under supervise.fullSweepMinutes ago: no check twice


@pytest.mark.parametrize('args', [['usage', '-Context', '-Json'], ['stats'], ['storage']])
@pytest.mark.real
def test_verbs_run(run, args):
    r = run('bossy', *args, timeout=300)
    assert 'Traceback' not in r.stderr, r.stderr
    assert r.returncode in (0, 1), r.stderr
