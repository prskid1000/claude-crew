"""launch -Done (bossy/lib/outcomes.py complete_launch_done): workflows.relaunchTries is observed once per run, never for a record
already completed; every record file gets its completed stamp.
Usage: python -X utf8 -m pytest kitlib/tests/bossy_tests/test_launch_done.py. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, sys
import os.path as osp

SKILLS = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))), 'kitlib')
sys.path.insert(0, SKILLS)
from bossy.lib import outcomes  # noqa: E402


def test_relaunch_obs_once_per_run(kit_env, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(outcomes, 'add_relaunch_obs', seen.append)
    monkeypatch.setattr(outcomes, '_opt', lambda ref: None)   # no stop-learn
    monkeypatch.setattr(outcomes, 'close_run_rows', lambda files: [])
    files = []
    for i in range(3):
        f = tmp_path / f'launch-{i}.json'
        f.write_text('{}', encoding='utf-8')
        files.append(str(f))
    hit = [{'runId': 'wf_a'}, {'runId': 'wf_a'}, {'runId': 'wf_b', 'completed': '2026-12-04T08:00:00Z'}, {'runId': ''}]
    outcomes.complete_launch_done(hit, files)
    assert seen == ['wf_a']
    assert all(json.loads(open(f, encoding='utf-8').read()).get('completed') for f in files)


def test_tidy_digest_name_takes_the_folder(kit_env, tmp_path):   # new_name(kind, topic, dir): a `d=` keyword crashed tidy prep
    import datetime
    first = outcomes.digest_file(str(tmp_path), datetime.datetime(2026, 12, 5))
    assert osp.dirname(first) == str(tmp_path) and first.endswith('.md') and 'digest' in osp.basename(first)
