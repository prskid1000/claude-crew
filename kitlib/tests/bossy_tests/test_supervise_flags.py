"""Supervise flags: QA QUESTION only for a held run, NO MRS on a one-record tracking entry; page renderers smoke (area supervise).
Usage: python -X utf8 kitlib/tests/kit_tests.py --area supervise-flags. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, os
import os.path as osp

from bossy.lib import supervise_resources as sr
from bossy.lib import supervise_stats as ss


def test_days_and_cpu_take_aware_times(kit_env):
    # no stats reset = datetime.min (astimezone: Errno 22 on Windows); the sweep's aware time vs naive stamps
    at = datetime.datetime.now().astimezone()
    days = sr.supervise_days([], at, days=2, stats_from=datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    assert [d['day'] for d in days][0] == at.strftime('%Y-%m-%d') and all(d['failed'] is None for d in days)
    prior = {'at': ss.dt(at - datetime.timedelta(minutes=5)).isoformat(), 'samples': [{'at': ss.dt(at).isoformat()}]}
    assert isinstance(ss.update_cpu_stats(prior, at, dirs=[]), dict)


def test_flag_hours_take_aware_now():
    at = datetime.datetime.now().astimezone()
    old = {'h': (ss.dt(at) - datetime.timedelta(hours=2)).strftime('%Y%m%d%H'), 'f': []}
    out = ss.update_flag_hours([old], at, [{'level': 'WATCH', 'what': 'DEMO thing broke'}])
    assert [b['h'] for b in out] == [old['h'], ss.dt(at).strftime('%Y%m%d%H')] and out[-1]['f'][0]['l'] == 'WATCH'


def _question(kit, run):
    from _kit import paths
    d = osp.join(paths.kit_path('qa-runs'), run)
    os.makedirs(d, exist_ok=True)
    t = datetime.datetime.now() - datetime.timedelta(hours=2)
    with open(osp.join(d, 'lead-notes.md'), 'w', encoding='utf-8') as f:
        f.write(f"- {t:%H}:{t:%M} T1: which tenant?\n")


def test_qa_question_only_for_a_held_run(kit_env, monkeypatch):
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.questionWatchMinutes': 30, 'supervise.windowHours': 48}.get(k, d))
    _question(kit_env, 'testy-parity-3')
    assert list(sr.qa_question_flags(held=lambda run: False)) == []   # stopped run, no board row: dropped
    fl = list(sr.qa_question_flags(held=lambda run: run == 'testy-parity-3'))
    assert len(fl) == 1 and fl[0]['kind'] == 'QA QUESTION'
    assert list(sr.qa_question_flags()) == []   # default: no board row, no launch record
    naive = datetime.datetime.now()   # the sweep's sw.dt: naive local (TypeError vs the aware file time)
    assert len(list(sr.qa_question_flags(naive, held=lambda run: True))) == 1   # hit
    assert list(sr.qa_question_flags(naive, held=lambda run: False)) == []   # miss


def test_left_out_rechecks_the_live_task(kit_env, monkeypatch):
    import json
    from _kit import paths, tracker
    from pokey.lib import prepare
    d = osp.join(paths.kit_path('qa-runs'), 'testy-lo-1')
    os.makedirs(d, exist_ok=True)
    left = [{'id': 'A1', 'reason': 'no "Testing doc (human):" link', 'fix': 'devy'}, {'id': 'B2', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'},
            {'id': 'C3', 'reason': 'no MRs (tracking or task links)', 'fix': 'devy'}]
    with open(osp.join(d, 'run.json'), 'w', encoding='utf-8') as f:
        json.dump({'started': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'items': [], 'left': left}, f)
    monkeypatch.setattr(sr, '_p', lambda k, d=0.0: {'qa.untestedHours': 9999}.get(k, d))
    assert [x['who'] for x in sr.qa_left_out_flags(cleared=lambda i, r: False)] == ['A1 (testy-lo-1)', 'B2 (testy-lo-1)', 'C3 (testy-lo-1)']   # real gaps flag
    assert [x['who'] for x in sr.qa_left_out_flags(cleared=lambda i, r: i == 'B2')] == ['A1 (testy-lo-1)', 'C3 (testy-lo-1)']
    # the real check: MRs in the tracking file / links in the text, doc link in the text
    monkeypatch.setattr(prepare, 'guide_doc_spec', lambda: {'rx': r'Testing doc \(human\)', 'label': 'Testing doc (human)', 'key': 'human', 'legacy': 'human'})
    live = {'A1': {'name': 'a', 'description': '**Testing doc (human):** [open](https://h/1)\nhttps://git.x/g/repo-a/-/merge_requests/7'},
            'B2': {'name': 'b', 'description': 'no links'}, 'C3': {'name': 'c', 'description': 'https://git.x/g/repo-a/-/merge_requests/9'}}
    monkeypatch.setattr(tracker, 'get_task', lambda i: live.get(i))
    why = {'A1': left[0]['reason'], 'B2': left[1]['reason'], 'C3': left[0]['reason']}
    assert prepare.left_out_cleared('A1', why['A1']) is True       # doc + MR now there
    assert prepare.left_out_cleared('B2', why['B2']) is False      # still no MRs
    assert prepare.left_out_cleared('C3', why['C3']) is False      # MR, still no doc
    assert prepare.left_out_cleared('A1', 'not live on rm-staging') is False
    live['B2']['description'] = 'https://git.x/g/repo-a/-/merge_requests/9'
    assert prepare.left_out_cleared('B2', why['B2']) is False      # MRs now, doc still missing: prepare would leave it out again
    assert len(list(sr.qa_left_out_flags(cleared=lambda i, r: 1 / 0))) == 3   # tracker error keeps the flags
    assert [x['who'] for x in sr.qa_left_out_flags()] == ['B2 (testy-lo-1)', 'C3 (testy-lo-1)']   # default wiring: A1 cleared live
    live['B2']['status'] = 'Closed'
    assert prepare.left_out_cleared('B2', why['B2']) is True       # closed: nothing to test


def test_no_mrs_reads_one_tracking_record():
    res = {'mrs': [], 'done': ['T9'], 'worktrees': ['D:/w/x-web']}
    trk = {'tasks': {'T9': {'done': False, 'mrs': ['web!12']}}}   # one record, not a list
    assert sr.no_mrs([], [], 'build:T9', res, 'not done', tracking=trk) is False
    assert sr.no_mrs([], [], 'build:T9', res, 'not done', tracking={'tasks': {'T9': [{'done': True, 'mrs': ['web!12']}]}}) is True


def test_page_renderers_smoke(kit_env):
    now = datetime.datetime.now().replace(microsecond=0)
    h = sr.page_helpers({'at': now.isoformat(), 'next': '15 min'})
    assert 'id=sec-flagmap' in ss.flag_heat(h, [{'h': now.strftime('%Y%m%d%H'), 'f': [{'l': 'ACT', 'k': 'DISK', 'y': 'd', 't': 'DISK D: low'}]}])
    assert 'All clear' in ss.flag_table(h, [], [], [])
    cpu = {'samples': [{'at': (now - datetime.timedelta(minutes=30)).isoformat(), 's': 300, 'all': 40, 'g': {'a · api': 10}, 'm': {'a · api': 1}}]}
    assert 'id=sec-res24' in ss.res_heat(h, cpu, [{'name': 'a · api', 'gb': 1, 'by': 'devy-1'}], [], 16, 8)
    assert "title='it&#39;s'" in __import__('bossy.lib.usage', fromlist=['legend']).legend('k', "it's")   # WebUtility.HtmlEncode, not &#x27;
    assert ss.label_case('<span class=gn>agents failed</span>') == '<span class=gn>Agents failed</span>'
