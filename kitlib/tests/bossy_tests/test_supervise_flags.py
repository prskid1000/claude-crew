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
