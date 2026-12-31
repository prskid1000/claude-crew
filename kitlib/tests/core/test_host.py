"""_kit.host + vendors (host_github, host_gitlab, host_gitea, host_bitbucket, host_azure, ci_jenkins, secret_store): pure helpers,
invoke() memo / failure flags, vendor verb shaping with run_exe / net mocked (no network, no git); wip_snapshot (real: a temp repo + bare
origin): wip/* branches, the main line skipped, rewritten history refused, a kit revert passes, kit org terms refused.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area host. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json
import os
import sys

import pytest

from _kit import adapters, host, net, proc
from helpers import _commit, _repo, _wip_refs, git


@pytest.fixture
def hst(kit_env, monkeypatch):
    """host module state reset per test; ctx = (git host, type) set by the test."""
    monkeypatch.setattr(host, 'MEMO', {})
    monkeypatch.setattr(host, 'FAILED', {})
    monkeypatch.setattr(host, 'FETCHED', {})
    monkeypatch.setattr(host, 'LAST_FAILED', False)
    monkeypatch.setattr(host, 'LAST_ERROR', '')
    monkeypatch.setitem(host._ST, 'ctx', ('', ''))
    monkeypatch.setitem(host._ST, 'warned', False)
    return host


@pytest.fixture
def exe(monkeypatch):
    """net.net_exe / proc.which fake: .calls = [(exe, args)], .answer = ExeResult or callable(exe, args)."""
    class E:
        calls, answer = [], proc.ExeResult(0, '{}', '')
    e = E()
    e.calls = []

    def fake(x, args=(), bucket=''):
        e.calls.append((x, list(args)))
        return e.answer(x, list(args)) if callable(e.answer) else e.answer
    monkeypatch.setattr(net, 'net_exe', fake)
    monkeypatch.setattr(proc, 'which', lambda *n: n[0])
    return e


@pytest.fixture
def web(monkeypatch):
    """net.http fake: .calls = [(method, uri, body)], .answer = value or callable(method, uri, body)."""
    class W:
        answer = None
    w = W()
    w.calls = []

    def fake(method, uri, body=None, headers=None):
        w.calls.append((method, uri, body))
        return w.answer(method, uri, body) if callable(w.answer) else w.answer
    monkeypatch.setattr(net, 'http', fake)
    return w


def test_pure_kinds_urls_ci_words(hst):
    assert [hst.host_kind(x) for x in ('github.com', 'gitlab.x.io', 'codeberg.org', 'dev.azure.com', 'foo')] == ['github', 'gitlab', 'gitea', 'azure', '']
    assert hst.mr_url_parts('https://github.com/a/b/pull/7') == {'repo': 'a/b', 'n': '7', 'type': 'github'}
    assert hst.mr_url_parts('https://gitlab.com/g/s/r/-/merge_requests/12#note') == {'repo': 'g/s/r', 'n': '12', 'type': 'gitlab'} == hst.mr_url_parts('https://gitlab.com/g/s/r/merge_requests/12')   # GitLab serves both forms
    assert hst.mr_url_parts('https://gitlab.com/-/project/12/merge_requests/5') is None is hst.mr_url_parts('https://gitlab.com/api/v4/projects/12/merge_requests/5')   # no repo path
    assert hst.mr_url_parts('https://dev.azure.com/o/p/_git/r/pullrequest/3')['repo'] == 'o/p/r'
    assert hst.mr_url_parts('https://bitbucket.org/w/r/pull-requests/9')['type'] == 'bitbucket'
    assert hst.mr_url_parts('x') is None
    assert [hst.ci_word(w) for w in 'SUCCESS failure in_progress cancelled queued skipped neutral timed_out paused'.split()] == \
        ['success', 'failed', 'running', 'canceled', 'pending', 'skipped', 'success', 'failed', 'manual']
    assert hst.ci_roll(['success', 'running']) == 'running' and hst.ci_roll(['skipped']) == 'skipped' and hst.ci_roll([]) is None
    assert [hst.ci_state(w) for w in ('running', 'manual', 'skipped', '')] == ['running', 'pending', 'none', 'none']
    assert hst._host_state([{'status': 'failed'}])[0]['state'] == 'failed'
    assert hst.ci_stat('1', '') is None and hst.ci_stat('1', 'success') == {'id': '1', 'status': 'success'}
    assert hst.ci_run(1, 's', 'success', 'c') == {'id': 1, 'sha': 's', 'created_at': 'c', 'updated_at': 'c', 'status': 'success'}
    assert hst.ci_job(1, 'n', 'failed') == {'id': 1, 'name': 'n', 'status': 'failed'}


def test_gitlab_raw_ci_words_contract(hst):
    from contracts import CI_WORDS, GITLAB_CI_WORDS
    assert {w: hst.ci_word(w) for w in GITLAB_CI_WORDS} == GITLAB_CI_WORDS and set(GITLAB_CI_WORDS.values()) <= set(CI_WORDS)


def test_pure_helpers_shapes(hst):
    assert hst.enc('a/b c') == 'a%2Fb%20c' and hst.query('a=1&b=x%2Fy') == {'a': '1', 'b': 'x/y'}
    assert hst.host_json(['{"a":', '1}']) == {'a': 1} and hst.host_json('nope') is None and hst.host_json('') is None
    assert hst.diff_file('n') == {'new_path': 'n', 'old_path': 'n'}
    assert hst.files([{'filename': 'b', 'previous_filename': 'a'}, 'x']) == [{'new_path': 'b', 'old_path': 'a'}]
    assert hst.commit_obj(None) is None and hst.commit_obj('s', 'd') == {'id': 's', 'committed_date': 'd'}
    m = hst.gh_mr({'number': 5, 'state': 'open', 'head': {'ref': 'f', 'sha': 's'}, 'base': {'ref': 'main'}, 'mergeable': False, 'user': {'login': 'u'}})
    assert (m['iid'], m['state'], m['source_branch'], m['target_branch'], m['has_conflicts'], m['detailed_merge_status'], m['author']) == \
        (5, 'opened', 'f', 'main', True, 'conflict', 'u')
    assert hst.gh_mr({'number': 6, 'merged_at': 't'})['state'] == 'merged' and hst.gh_mr({}) is None
    assert hst.mr_obj({'iid': 1})['head_pipeline'] is None


def test_refs_links_keys(hst, monkeypatch):
    monkeypatch.setitem(hst._ST, 'ctx', ('gitlab.com', 'gitlab'))
    assert hst.parse_mr_ref(' https://github.com/a/b/pull/7 ') == {'repo': 'a/b', 'n': '7', 'type': 'github'}
    assert hst.parse_mr_ref('g/shop-web!12') == {'repo': 'g/shop-web', 'n': '12', 'type': 'gitlab'}
    assert hst.parse_mr_ref('nope') is None
    assert hst.short_ref({'ref': '!4', 'repo': 'g/r'}, r'^!(?<n>\d+)$', 'gitlab') == {'repo': 'g/r', 'n': '4', 'type': 'gitlab'}
    assert hst.mr_keys(['g/shop-web!12, https://gitlab.com/g/shop-api/-/merge_requests/4', 'g/SHOP-app!3']) == ['shop-web!12', 'shop-api!4', 'shop-app!3']
    assert ' '.join(hst.mr_keys(['grp/web!5', 'https://h.example/grp/web/-/merge_requests/5', 'WEB!5, web!6'])) == 'web!5 web!5 web!5 web!6'
    assert hst.mr_link('g/shop-web!12')['text'] == 'shop-web!12' and hst.mr_link('free text') == {'text': 'free text', 'url': ''}
    assert hst.format_mr_link('nope') == 'nope'
    assert 'main' in hst.protected_branches() and '|' in hst.protected_branches(rx=True)
    assert hst.format_mr_link('https://github.com/a/b/pull/7') == '[b#7](https://github.com/a/b/pull/7)' and hst.mr_url_parts('https://gitea.io/a/b/pulls/3')['type'] == 'gitea'
    msgs = (('Merge branch f', 'See merge request g/web!12', 'gitlab'), ('Merge pull request #7 from u/f', '', 'github'), ("Merge pull request 'Fix' (#8) from f into main", '', 'gitea'),
            ('Merged PR 9: fix', '', 'azure'), ('Merged in f (pull request #10)', '', 'bitbucket'), ('fix (#11)', '', 'gitea'), ('fix (#11)', '', 'gitlab'),
            ('Merge branch f', 'Merge pull request #99', 'gitlab'))
    assert [hst.mr_of_commit(*m) for m in msgs] == ['12', '7', '8', '9', '10', '11', '', '']   # on GitLab '(#n)' is an issue, a GitHub text mirrored history
    urls = {'git@ssh.dev.azure.com:v3/o/p/r': 'dev.azure.com o/p/r r', 'ssh://git@h.io:2222/g/web.git': 'h.io g/web web', 'https://u:t@h.io:8443/g/s/api.git/': 'h.io:8443 g/s/api api',
            'git@h.io:12/web.git': 'h.io 12/web web', 'h.io:g/web.git': 'h.io g/web web', 'D:/repos/web.git': ' D:/repos/web web', 'file://srv/s/x.git': ' file://srv/s/x x'}
    for u, want in urls.items():
        monkeypatch.setattr(hst, '_git_timed', lambda k, a, u=u: proc.ExeResult(0, u + '\n', ''))
        o = hst.origin('d')
        assert f"{o['host']}{o['port']} {o['path']} {o['name']}" == want, u
    monkeypatch.setattr(hst, '_git_timed', lambda k, a: proc.ExeResult(2, '', 'no remote'))
    assert hst.origin('d') is None and hst.merged_mrs('d') == []
    assert hst.job_like('Deploy-Prod', 'deploy-*') and not hst.job_like('deploy', '')
    calls = []
    monkeypatch.setattr(hst, 'invoke', lambda v, a: calls.append(a['page']) or [{'iid': i} for i in range(100)])   # no paging: page 1 again
    assert len(hst.merged_since('g/web', '2026-01-01')) == 100 and calls == [1, 2]
    assert len(hst.merged_since('g/web', 'x', enough=lambda g: True)) == 100 and hst.merged_since('g/web', 'x', deadline=1) == {} and calls == [1, 2, 1]
    monkeypatch.setattr(hst, 'invoke', lambda v, a: calls.append(a['page']) or [{'iid': 1}])
    assert list(hst.merged_since('g/web', 'x')) == ['1'] and calls == [1, 2, 1, 1]   # a short page ends it
    mrs = {'f': [{'iid': 2, 'state': 'closed', 'source_branch': 'f'}, {'iid': 3, 'state': 'merged', 'source_branch': 'f', 'web_url': 'u3', 'target_branch': 'main'}],
           'g': [{'iid': 4, 'state': 'merged', 'source_branch': 'g'}, {'iid': 5, 'state': 'opened', 'source_branch': 'g'}], 'h': [],
           'o': [{'iid': 6, 'state': 'opened', 'source_branch': 'o'}, {'iid': 7, 'state': 'merged', 'source_branch': 'o'}],   # an older one still takes the push
           'p': [{'iid': 8, 'state': 'merged', 'source_branch': 'p', 'source_project_id': 2, 'target_project_id': 1}],   # a fork's branch, GitLab and GitHub
           'q': [hst.gh_mr({'number': 9, 'state': 'closed', 'merged_at': 'x', 'head': {'ref': 'q', 'repo': {'id': 2}}, 'base': {'ref': 'main', 'repo': {'id': 1}}})],
           'r': [hst.gh_mr({'number': 9, 'state': 'closed', 'merged_at': 'x', 'head': {'ref': 'r', 'repo': {'id': 1}}, 'base': {'ref': 'main', 'repo': {'id': 1}}})]}
    monkeypatch.setattr(hst, 'merged_mrs', lambda d, b, t, s: mrs[b] if b in mrs else 1 / 0)   # merged_branch_push: the newest MR decides; a failed lookup passes
    assert hst.merged_branch_push('d', 'f')[0].startswith("f's newest MR (u3) is merged: a push here never reaches main; branch from origin/main")
    assert [hst.merged_branch_push('d', b) for b in 'ghopq'] == [('', '')] * 5 and 'is merged' in hst.merged_branch_push('d', 'r')[0]
    assert hst.merged_branch_push('d', 'x')[1].startswith('MR state of x not checked (host lookup failed: ZeroDivisionError')
    monkeypatch.setattr(hst, 'main_lines', lambda r: ['f'])
    assert hst.merged_branch_push('d', 'f') == ('', '')   # a main line gives many MRs: never refused
    monkeypatch.setattr(hst, 'main_lines', lambda r: [])
    monkeypatch.setattr(hst, 'merged_mrs', lambda *a: __import__('time').sleep(1))
    assert hst.merged_branch_push('d', 'f', 0.1)[1].startswith('MR state of f not checked (host lookup over 0.1 s)')


def test_invoke_memo_writes_and_unknown_host(hst, monkeypatch):
    assert hst.invoke('mr.get', {'repo': 'r', 'n': 1}) is None and hst.LAST_FAILED is True
    calls = []
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('git-host', {}), 'fake', {'*': lambda a, v: calls.append(v) or {'iid': a.get('n'), 'state': 'merged'}})
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('ci', {}), 'fake', {'status': lambda a, v: {'id': 9, 'status': 'failed'}})
    monkeypatch.setitem(hst._ST, 'ctx', ('h', 'fake'))
    a = {'repo': 'r', 'n': 1}
    assert hst.invoke('mr.get', a)['iid'] == 1 and hst.invoke('mr.get', dict(a))['iid'] == 1 and calls == ['mr.get']
    hst.invoke('mr.get', dict(a), no_memo=True)
    hst.invoke('mr.update', dict(a))
    assert not hst.MEMO and calls == ['mr.get', 'mr.get', 'mr.update']
    assert hst.invoke('ci.status', {'repo': 'r', 'sha': 's'}) == {'id': 9, 'status': 'failed', 'state': 'failed'}
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('git-host', {}), 'fake', {'mr.get': lambda a, v: {'iid': 1, 'state': 'opened', 'sha': 's', 'source_branch': 'b'}})
    assert hst.invoke('mr.get', {'repo': 'r', 'n': 2})['head_pipeline'] == {'id': 9, 'status': 'failed', 'state': 'failed'}
    for why, down in (('HTTP 502', True), ('HTTP 403', False)):   # its pipeline could not be read: unknown, not none; read again, not kept
        with monkeypatch.context() as mp:
            mp.setitem(adapters.ADAPTERS['ci'], 'fake', {'status': lambda a, v: hst._fail(why, down)})
            assert hst.invoke('mr.get', {'repo': 'r', 'n': 3})['head_pipeline'] == {'id': None, 'status': 'unknown', 'state': 'unknown', 'why': why}
        assert hst.invoke('mr.get', {'repo': 'r', 'n': 3})['head_pipeline']['id'] == 9
        hst.MEMO.clear()
    monkeypatch.setitem(adapters.ADAPTERS['ci'], 'fake', {'status': lambda a, v: None})
    assert hst.invoke('mr.get', {'repo': 'r', 'n': 5})['head_pipeline'] is None and len(hst.MEMO) == 1   # none there: an answer
    head = {'iid': 1, 'state': 'opened', 'sha': 'headsha', 'source_branch': 'b'}
    monkeypatch.setitem(adapters.ADAPTERS['git-host']['fake'], 'mr.get', lambda a, v: dict(head))
    monkeypatch.setitem(adapters.ADAPTERS['git-host']['fake'], 'repo.commit', lambda a, v: {'id': a['ref'], 'parent_ids': ['base', 'headsha']})
    for n, hp, counts in ((11, {'sha': 'oldsha'}, False), (12, {'sha': 'headsha'}, True), (14, {'sha': 'oldsha', 'status': 'failed'}, False), (13, {'sha': 'mergesha', 'ref': 'refs/merge-requests/1/merge'}, True)):
        hst.MEMO.clear()   # a green or red of an older commit is no result for this head; a merged-result run of it is one
        monkeypatch.setitem(adapters.ADAPTERS['ci'], 'fake', {'status': lambda a, v, hp=hp: {'id': 9, 'status': 'success', **hp}})
        assert bool(hst.invoke('mr.get', {'repo': 'r', 'n': n})['head_pipeline']) is counts, hp
    monkeypatch.setitem(adapters.ADAPTERS['git-host']['fake'], 'repo.commit', lambda a, v: None)
    hst.MEMO.clear()   # a merged-result run whose commit cannot be read: unknown, neither green nor none
    monkeypatch.setitem(adapters.ADAPTERS['ci'], 'fake', {'status': lambda a, v: {'id': 9, 'status': 'success', 'sha': 'othersha', 'ref': 'refs/merge-requests/1/merge'}})
    assert hst.invoke('mr.get', {'repo': 'r', 'n': 15})['head_pipeline']['status'] == 'unknown'
    assert hst.invoke('mr.parseRef', {'ref': 'https://github.com/a/b/pull/7'}) == {'repo': 'a/b', 'n': '7', 'type': 'github'}


def test_invoke_resets_failure_and_vendor_loads_hyphen_kinds(hst, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS.setdefault('git-host', {}), 'fake', {'*': lambda a, v: {'iid': 1}})
    monkeypatch.setitem(hst._ST, 'ctx', ('h', 'fake'))
    monkeypatch.setattr(hst, 'LAST_FAILED', True)
    monkeypatch.setattr(hst, 'LAST_ERROR', 'old')
    assert hst.invoke('mr.get', {'repo': 'r', 'n': 1}) == {'iid': 1} and (hst.LAST_FAILED, hst.LAST_ERROR) == (False, '')
    import _kit.vendors as pkg
    monkeypatch.setattr(adapters, 'ADAPTERS', {})   # no vendor imported yet: load() must find each module itself
    saved = {m: sys.modules.pop(m) for m in [m for m in sys.modules if m.startswith('_kit.vendors.')]}
    try:
        for kind, name in (('git-host', 'gitea'), ('ci', 'jenkins'), ('ci', 'github'), ('secret-store', 'env'), ('tracker', 'jira-server'),
                           ('tracker', 'command'), ('transcript', 'claude'), ('transcript', 'none')):
            assert adapters.load(kind, name) and hst.vendor(kind, name), (kind, name)
        assert not adapters.load('git-host', 'nosuch') and not adapters.load('tracker', '')
    finally:   # the vendor modules imported here registered into the temp ADAPTERS: put the earlier ones (and package attrs) back
        for m in [m for m in sys.modules if m.startswith('_kit.vendors.')]:
            del sys.modules[m]
            if hasattr(pkg, m.rsplit('.', 1)[1]):
                delattr(pkg, m.rsplit('.', 1)[1])
        sys.modules.update(saved)
        for m, mod in saved.items():
            setattr(pkg, m.rsplit('.', 1)[1], mod)


def test_gitlab_cli_paths_and_failure(hst, exe, monkeypatch):
    monkeypatch.setitem(hst._ST, 'ctx', ('gitlab.com', 'gitlab'))
    exe.answer = proc.ExeResult(0, json.dumps({'iid': 7, 'state': 'opened'}), '')
    assert hst.invoke('mr.get', {'repo': 'g/r', 'n': 7})['iid'] == 7
    assert exe.calls[-1] == ('glab', ['api', 'projects/g%2Fr/merge_requests/7'])
    exe.answer = proc.ExeResult(0, json.dumps([{'iid': 1}]), '')
    hst.invoke('mr.list', {'repo': 'g/r', 'state': 'merged', 'searchIn': 'title'})
    assert exe.calls[-1][1] == ['api', 'projects/g%2Fr/merge_requests?in=title&state=merged']
    exe.answer = proc.ExeResult(1, '', '404 Project Not Found')
    assert hst.invoke('mr.get', {'repo': 'g/r', 'n': 8}) is None and hst.LAST_FAILED and '404 Project Not Found' in hst.LAST_ERROR
    exe.answer = proc.ExeResult(0, '{"message": "502"}', '')
    assert hst.invoke('mr.get', {'repo': 'g/r', 'n': 9}) is None and hst.LAST_FAILED   # an error object is no MR
    exe.answer = proc.ExeResult(1, '', '404 Project Not Found')
    assert hst.invoke('whoami', {}) is None
    monkeypatch.setattr(proc, 'which', lambda *n: None)
    assert hst.invoke('mr.list', {'repo': 'g/r'}) is None and 'not on PATH' in hst.LAST_ERROR
    from _kit.vendors import host_gitlab
    assert [host_gitlab.gl_reason(r) for r in ('', 'script_failure', 'job_execution_timeout', 'runner_system_failure', 'canceled', 'zz')] == \
        ['', 'script', 'timeout', 'infra', 'canceled', 'unknown']


BAD_READS = {   # what a down, refusing or broken host sends: (exit code / HTTP status, text)
    'lost': (502, 'Bad Gateway'), 'refused': (403, 'Forbidden'), 'a web page': (0, '<html>x</html>'), 'blank': (0, ''), 'an unknown object': (0, '{"ok": false, "reason": "x"}'),
    'an error object': (0, '{"message": "502 Bad Gateway"}'), 'an oauth error': (0, '{"error": "x", "error_description": "y"}'),
    'a bitbucket error': (0, '{"type": "error", "error": {"message": "x"}, "id": "7"}')}
WRITES = {'git-host': {'mr.create', 'mr.update', 'mr.labels', 'mr.note', 'mr.merge', 'branch.protect'}, 'ci': {'play'}}


@pytest.fixture
def wire(exe, monkeypatch):
    """One raw answer below every transport (CLI, REST, its probe, Jenkins, a command): .say(code, text) or .say(fn of the path);
    code 204: an empty answer of that status, an exception: raised; .calls: the paths."""
    import io, urllib.error, urllib.request

    class Res(io.BytesIO):
        headers, status = {}, 200
    w = type('W', (), {})()
    w.calls, w.say = [], lambda *a: setattr(w, 'ans', a[0] if callable(a[0]) else lambda p: a)

    def cli(x, args):
        w.calls.append(args[-1] if args else x)
        code, text = w.ans(w.calls[-1])
        return proc.ExeResult(1, '', f'HTTP {code} {text}') if code else proc.ExeResult(0, text, '')

    def opened(req, timeout=None):
        w.calls.append(req.full_url)
        code, text = w.ans(req.full_url)
        if isinstance(code, Exception):
            raise code
        if code == 204:
            r = Res(b'')
            r.status = 204
            return r
        if code:
            raise urllib.error.HTTPError(req.full_url, code, text, {}, io.BytesIO(b''))
        return Res(text.encode('utf-8'))
    exe.answer = cli
    monkeypatch.setattr(net, 'open_url', opened)
    monkeypatch.setattr(net.time, 'sleep', lambda s: None)
    monkeypatch.setenv('KIT_NET_TRIES', '1')
    return w


def _on(hst, monkeypatch, name):
    """Every verb goes to this vendor, git host or CI."""
    from _kit.vendors import ci_jenkins
    monkeypatch.setitem(hst._ST, 'ctx', (f'{name}.example', name))
    monkeypatch.setattr(hst, 'ci_type', lambda repo, t=None: name)
    monkeypatch.setattr(hst, 'host_set', lambda k, d=None: {v: 'cmd' for v in adapters.READS['git-host']} if k == 'commands' else d)
    monkeypatch.setattr(hst, 'setting', lambda k, d=None: {v: 'cmd' for v in adapters.READS['ci']} if k == 'ci.commands' else d)
    monkeypatch.setattr(ci_jenkins, 'setting', lambda k, d=None: 'https://ci.example' if k == 'ci.url' else d)
    hst.MEMO.clear()
    hst.FAILED.clear()


def _vendor_reads(hst):
    """Every (vendor, verb) that reads, from the vendor files and what they register: a new file or verb is in it by itself."""
    from _kit import vendors
    fs = os.listdir(list(vendors.__path__)[0])
    for kind, names in (('git-host', [f[5:-3] for f in fs if f.startswith('host_')]), ('ci', [f.split('_', 1)[1][:-3] for f in fs if f.startswith(('host_', 'ci_'))])):
        for name in sorted(names) + ['command']:
            ad = hst.vendor(kind, name)
            assert ad, (kind, name)
            assert set(ad) <= {'*', *adapters.READS[kind], *WRITES[kind]}, f'{kind} {name}: a new verb: a read (adapters.READS) or a write (WRITES here)?'
            for v in adapters.READS[kind]:
                if (v in ad or '*' in ad or v in ('failure', 'mr.parseRef')) and v not in hst._WRITES:
                    yield name, f'ci.{v}' if kind == 'ci' else v


def _read_args(name):
    return {'repo': 'o/p/r', 'n': 7, 'id': {'azure': '5/6', 'jenkins': 'b#6'}.get(name, '5'), 'sha': 's' * 40, 'ref': 'b', 'a': 'a' * 40, 'b': 'b' * 40, 'from': 'x', 'to': 'y',
            'text': f"https://h.io/o/r/pipelines/results/5 https://h.io/o/r/actions/runs/5 https://h.io/o/p/_build/results?buildId=5&j={'0' * 8}-{'0' * 4}-{'0' * 4}-{'0' * 4}-{'0' * 12}"}


def test_no_host_or_ci_read_takes_a_bad_answer(hst, wire, monkeypatch):
    kept, faults, local, asked = [], [], set(), set()
    monkeypatch.setattr(adapters, 'ttl_get', lambda name, after=0.0: {'state': 'merged'} if name in merged else None)   # a merged MR: its changes would be kept for good
    monkeypatch.setattr(adapters, 'ttl_put', lambda name, v, at=None: kept.append(v))
    for name, verb in list(_vendor_reads(hst)):
        for bad, ans in BAD_READS.items():
            if not ans[0] and '"' not in ans[1] or bad == 'an unknown object':
                if verb in ('ci.log', 'ci.config') or name == 'command' and verb in ('whoami', 'mr.url'):
                    continue   # any text is an answer: a log, a file that is there, a command's word
            _on(hst, monkeypatch, name)
            wire.say(*ans)
            wire.calls.clear()
            a = _read_args(name)
            merged = {hst._memo_name(f"{name}|mr.get|{'&'.join(f'{k}={a[k]}' for k in sorted(a, key=str.lower))}")} if verb == 'mr.changes' else ()
            for _ in range(2):   # the second: from no store
                n = hst.fails()
                try:
                    v = hst.invoke(verb, dict(a))
                except Exception as e:   # noqa: BLE001 (a crash is a fault of its pair; the pairs after it are still asked)
                    v = f'RAISED {e!r}'
                if not wire.calls:
                    local.add(verb)
                    break
                asked.add((name, verb))
                told = hst.LAST_FAILED and hst.fails() > n or verb == 'ci.config' or bad == 'an unknown object'
                if v is not None and verb != 'ci.parseUrl' or not told or hst.MEMO or kept:   # ci.parseUrl: the URL's own numbers stay
                    faults.append((name, verb, bad, v, hst.LAST_ERROR, len(hst.MEMO), kept[:]))
                    kept.clear()
    assert not faults, '\n'.join(map(str, faults))
    assert local <= {'mr.url', 'mr.parseRef', 'ci.parseUrl', 'ci.config'} and len(asked) > 60


def test_none_there_is_an_answer(hst, wire, monkeypatch):
    empty = json.dumps({**{k: [] for k in ('value', 'values', 'workflow_runs', 'jobs', 'check_runs', 'records', 'stages', 'builds', 'changeEntries', 'changes')}, 'statuses': None})
    want = {'mr.list': [], 'mr.changes': {'changes': []}, 'ci.runs': [], 'ci.jobs': [], 'ci.status': None, 'ci.failure': None}
    for name, verb in list(_vendor_reads(hst)):
        if verb in want and name != 'command':
            _on(hst, monkeypatch, name)
            wire.say(lambda p: (0, '{"value": [{"id": 1}]}' if '/iterations?' in p else '[]' if name == 'gitlab' and '/changes' not in p or '/pulls' in p else empty))
            v = hst.invoke(verb, _read_args(name))
            assert (v if verb != 'mr.changes' else {'changes': v['changes']}) == want[verb] and not hst.LAST_FAILED, (name, verb, hst.LAST_ERROR)
    _on(hst, monkeypatch, 'gitlab')
    wire.say(0, '{"id": "s", "message": "fix: 502 error"}')
    assert hst.invoke('repo.commit', {'repo': 'g/r', 'ref': 's'})['id'] == 's'   # a commit's own message


@pytest.mark.parametrize('bad', [(502, ''), (403, 'API rate limit exceeded'), (0, '{"total_count": 101, "check_runs": [{"status": "completed", "conclusion": "success"}], "statuses": [{"state": "success"}]}')])
def test_half_read_ci_is_never_green_nor_none(hst, wire, monkeypatch, bad):
    """One half of a GitHub CI is lost, refused or cut: what the other proves (red, still runs) stays; green or nothing there is unknown."""
    _on(hst, monkeypatch, 'github')
    pr = {'number': 1, 'state': 'open', 'head': {'ref': 'b', 'sha': 's'}, 'base': {'ref': 'main'}}
    rows = {'success': ({'status': 'completed', 'conclusion': 'success'}, 'success'), 'failure': ({'status': 'completed', 'conclusion': 'failure'}, 'failure'), 'busy': ({'status': 'in_progress'}, 'pending'), 'skipped': ({'status': 'completed', 'conclusion': 'skipped'}, 'skipped'), 'none': None}
    wire.say(lambda p: bad if half in p else (0, json.dumps(pr if '/pulls/' in p else {'check_runs': [rows[st][0]] if rows[st] else [], 'statuses': [{'state': rows[st][1]}] if rows[st] else [], 'workflow_runs': []})))
    for half in ('/check-runs', '/status'):
        for st, want in (('success', 'unknown'), ('none', 'unknown'), ('skipped', 'unknown'), ('failure', 'failed'), ('busy', 'pending' if half == '/check-runs' else 'running')):
            v = hst.invoke('ci.status', {'repo': 'o/r', 'sha': 's'})
            assert (v or {'state': 'unknown'})['state'] == want and hst.LAST_FAILED and not hst.MEMO, (half, st)
            assert hst.invoke('mr.get', {'repo': 'o/r', 'n': 1})['head_pipeline']['state'] == want and not hst.MEMO, (half, st)


def test_a_ci_of_many_checks_is_read_whole(hst, wire, monkeypatch):
    import re
    _on(hst, monkeypatch, 'github')
    page = lambda p: int((re.search(r'[?&]page=(\d+)', p) or [0, 1])[1])
    say = lambda red, lost=0: wire.say(lambda p: (502, '') if page(p) == lost else (0, json.dumps({'total_count': 0, 'statuses': []} if '/status?' in p else {'total_count': 250, 'workflow_runs': [], 'check_runs': [
        {'status': 'completed', 'conclusion': 'failure' if i == red else 'success'} for i in range(100 * page(p) - 100, min(250, 100 * page(p)))]})))
    for red, lost, want in ((-1, 0, 'success'), (249, 0, 'failed'), (-1, 3, None), (5, 3, 'failed')):   # none red, the last one red, the last page lost
        hst.MEMO.clear()
        say(red, lost)
        v = hst.invoke('ci.status', {'repo': 'o/r', 'sha': 's'})
        assert (v or {}).get('state') == want and hst.LAST_FAILED == bool(lost) == (not hst.MEMO), (red, lost)


def test_a_ci_page_that_lies_is_no_green(hst, wire, monkeypatch):
    """Both lists: a next page that announces nothing, repeats or shifts the first is no whole list; without a total the pages are read to their end."""
    import re
    _on(hst, monkeypatch, 'github')
    ids = lambda a, b: list(range(a, b))
    first, three = (250, ids(0, 100)), [(250, ids(0, 100)), (250, ids(100, 200)), (250, ids(200, 250))]
    bare = [(None, ids(0, 100)), (None, ids(100, 150))]
    for half in ('/check-runs?', '/status?'):
        runs = 'runs' in half
        for why, pages, red, want in (('empty, total 0', [first, (0, [])], None, None), ('repeated', [first] * 10, None, None), ('shifted', [first, (250, ids(90, 190)), (250, ids(190, 240))], None, None),
                                      ('no total, red', bare, 149, 'failed'), ('no total', bare, None, 'success'), ('whole', three, None, 'success'), ('last red', three, 249, 'failed'),
                                      ('450 rows', [(450, ids(i, min(450, i + 100))) for i in range(0, 450, 100)], None, 'success')):
            def say(p):
                if half not in p:
                    return 0, '{"total_count": 0, "statuses": [], "check_runs": [], "workflow_runs": []}'
                n = int((re.search(r'[?&]page=(\d+)', p) or [0, 1])[1])
                top, rows = pages[n - 1] if n <= len(pages) else (pages[0][0], [])
                word = lambda i: 'failure' if i == red else 'success'
                return 0, json.dumps({**({} if top is None else {'total_count': top}), 'check_runs' if runs else 'statuses': [
                    {'id': i + 1, **({'status': 'completed', 'conclusion': word(i)} if runs else {'state': word(i)})} for i in rows]})
            hst.MEMO.clear()
            wire.say(say)
            assert (hst.invoke('ci.status', {'repo': 'o/r', 'sha': 's'}) or {}).get('state') == want and hst.LAST_FAILED == (want is None), (half, why)


def test_a_lost_read_is_remembered_a_refused_one_is_not(hst, wire, monkeypatch):
    """Every transport tells the network's failure from a refusal: the first is not asked again for a minute."""
    import urllib.error
    for name, ans, down in (('gitlab', (502, ''), True), ('gitlab', (0, '{"message": "502 Bad Gateway"}'), True), ('gitlab', (0, '{"message": "401 Unauthorized"}'), False), ('gitea', (502, ''), True),
                            ('gitea', (urllib.error.URLError(TimeoutError('timed out')), ''), True), ('gitea', (404, ''), False), ('command', (502, ''), True), ('command', (404, ''), False)):
        _on(hst, monkeypatch, name)
        wire.say(*ans)
        assert hst.invoke('mr.list', {'repo': 'o/r', 'state': 'opened'}) is None and bool(hst.FAILED) == down, (name, ans)


def test_a_part_is_no_answer_and_not_kept(hst, wire, monkeypatch):
    ask = lambda name, verb, body, **a: _on(hst, monkeypatch, name) or wire.say(body if callable(body) else lambda p: (0, json.dumps(body))) or (hst.invoke(verb, {**_read_args(name), **a}), hst.LAST_FAILED, len(hst.MEMO))
    pr = {'number': 1, 'title': 'x', 'state': 'open', 'head': {'ref': 'b'}, 'base': {'ref': 'main'}}
    find = lambda part: lambda p: (0, json.dumps({'incomplete_results': part, 'items': [pr]} if 'search/' in p else pr))
    assert ask('github', 'mr.list', find(True), search='x') == (None, True, 0)   # the search ran out of time
    assert ask('github', 'mr.list', find(False), search='x')[1:] == (False, 1)
    for its in ([], None):
        assert ask('azure', 'mr.changes', {'value': its}) == (None, True, 0)   # every pull request has an iteration
    assert ask('azure', 'mr.changes', lambda p: (0, json.dumps({'changeEntries': []} if '/changes' in p else {'value': [{'id': 1}]}))) == ({'changes': []}, False, 1)   # no file changed
    for word, want in (('SUCCESSFUL', None), ('FAILED', 'failed')):   # a next page: green so far is not green, red is red
        v, failed, kept = ask('bitbucket', 'ci.status', {'values': [{'state': word}], 'next': 'https://x/2'})
        assert ((v or {}).get('state'), failed, kept) == (want, True, 0)
    v, failed, kept = ask('github', 'ci.failure', lambda p: (502, '') if '/logs' in p or '/annotations' in p else (0, '{"jobs": [{"id": 3, "name": "unit", "conclusion": "failure"}]}'))
    assert (v['job'], failed, kept) == ('unit', True, 0)   # the red job is known, its log is not
    for name, cap in (('github', 100), ('gitea', 50)):   # a full page of files: said to be cut
        assert ['overflow' in ask(name, 'mr.changes', [{'filename': f'f{i}'} for i in range(n)])[0] for n in (cap - 1, cap)] == [False, True]
    gh, az = lambda n: {'files': [{'filename': f'f{i}'} for i in range(n)]}, lambda n: {'changes': [{'item': {'path': f'/f{i}', 'gitObjectType': 'tree' if i % 2 else 'blob'}} for i in range(n)]}
    for name, whole, cut in (('github', gh(299), gh(300)), ('azure', az(99), az(100)), ('bitbucket', {'values': []}, {'values': [], 'next': 'https://x/2'})):   # so is a compare
        assert ['overflow' in ask(name, 'repo.compare', b)[0] for b in (whole, cut)] == [False, True], name
    jobs = lambda p: (0, json.dumps({'total_count': 101, 'jobs': [{'id': 101, 'name': 'last', 'conclusion': 'failure'}] if 'page=2' in p else [{'id': i, 'name': f'j{i}', 'conclusion': 'success'} for i in range(1, 101)]}) if '/jobs?' in p else '[]')
    assert len(ask('github', 'ci.jobs', jobs)[0]) == 101 and ask('github', 'ci.failure', jobs)[0]['job'] == 'last'


def test_a_404_in_a_url_is_no_404(hst, wire, monkeypatch):
    """ci.config: False (no CI there) only on the host's own 404, never on a repo or branch called 404 in the URL of another failure."""
    for name in ('gitlab', 'github'):
        _on(hst, monkeypatch, name)
        for code, text, want in ((500, 'GET https://h/api/projects/404/files/x: oops', None), (404, 'GET https://h/api/projects/7/files/x: Not Found', False)):
            hst.MEMO.clear()
            wire.say(lambda p: (0, '{"id": 7}') if name == 'gitlab' and '/files/' not in p else (code, text))
            assert hst.invoke('ci.config', {'repo': 'g/404', 'ref': 'main'}) is want, (name, code)
    _on(hst, monkeypatch, 'azure')
    for body, want in (('{"value": [{"id": 1}], "count": 1}', True), ('{"value": [], "count": 0}', False)):
        hst.MEMO.clear()
        wire.say(0, body)
        assert hst.invoke('ci.config', {'repo': 'o/p/r', 'ref': 'main'}) is want


def test_a_healthy_answer_is_never_refused(hst, wire, monkeypatch):
    """Not by a name (a repo or a branch called as a log's URL ends), a message beside a CI state, a 204 or another thread's failure."""
    ask = lambda name, verb, body, **a: _on(hst, monkeypatch, name) or wire.say(*(body if isinstance(body, tuple) else (0, json.dumps(body)))) or (hst.invoke(verb, {**_read_args(name), **a}), hst.LAST_FAILED)
    pr = {'number': 1, 'state': 'open', 'head': {'ref': 'b'}, 'base': {'ref': 'main'}}
    commit = {'gitlab': {'id': 'c1', 'message': 'fix: 502 error'}, 'github': {'sha': 'c1', 'commit': {'message': 'm'}}, 'gitea': [{'sha': 'c1'}], 'bitbucket': {'hash': 'c1', 'message': 'm'}}
    for word in ('log', 'logs', 'trace', 'consoleText'):
        for name, body in commit.items():
            assert ask(name, 'repo.commit', body, repo=f'{word}/{word}', ref=word)[0]['id'] == 'c1', (name, word)
        for name in ('github', 'gitea'):
            assert len(ask(name, 'mr.list', [pr], repo=f'{word}/{word}')[0]) == 1, (name, word)
    for name in ('gitlab', 'github', 'azure', 'bitbucket', 'jenkins'):   # a log is any text
        assert ask(name, 'ci.log', (0, 'Running\nHTTP 502'), **({'id': 'p/s'} if name == 'bitbucket' else {})) == ('Running\nHTTP 502', False), name
    for word, state in (('failed', 'failed'), ('success', 'success'), ('running', 'running')):
        assert ask('command', 'ci.status', {'status': word, 'message': '2 tests'})[0]['state'] == state
    for st in ('404', 'error', 404):
        assert ask('command', 'ci.status', {'status': st, 'message': 'Not Found'}) == (None, True)
    assert ask('azure', 'ci.jobs', (204, '')) == ([], False)   # a build not begun
    _on(hst, monkeypatch, 'gitea')

    def merged(p):   # another thread's call fails while the merge is on its way
        hst.LAST_FAILED = True
        return 0, json.dumps({**pr, 'merged_at': 'd'} if not p.endswith('/merge') else {})
    wire.say(merged)
    assert hst.vendor('git-host', 'gitea')['mr.merge']({'repo': 'o/r', 'n': 1}, 'mr.merge')['state'] == 'merged'
    wire.say(409, 'head moved')
    assert hst.vendor('git-host', 'gitea')['mr.merge']({'repo': 'o/r', 'n': 1}, 'mr.merge') is None


def test_transient_reads_the_words_not_the_url(hst, wire):
    import urllib.error
    for e in (urllib.error.URLError(TimeoutError('timed out')), TimeoutError('timed out'), urllib.error.URLError(ConnectionResetError(104, 'Connection reset by peer'))):
        wire.say(lambda p: (e, ''))
        for u in ('https://api.example/v2/task/abc/comment', 'https://h:8443/a:b/comment', 'https://h:8443', 'https://h'):   # a tracker comment that is lost waits in the outbox
            net.http('POST', u, {'a': 1})
            assert net.transient(f'tracker (x) comment: {hst.LAST_ERROR}'), hst.LAST_ERROR
    for t, want in (('GET https://h/api/v4/mr/502: 404 not found', False), ('http GET https://h:8443/pulls/502:HTTP Error 404: Not Found', False), ('http GET https://h/a:b/503:HTTP Error 404: x', False),
                    ('<urlopen error [Errno 11001] getaddrinfo failed>', True), ('[WinError 10053] x', True), ('[WinError 10054] An existing connection was forcibly closed by the remote host', True), ('[WinError 10060] x', True),
                    ('[WinError 10061] x', True), ('Remote end closed connection without response', True), ('[WinError 5] Access is denied', False), ('http GET https://h/a/7:HTTP Error 502: Bad Gateway', True), ('Get "https://h/x/502": EOF', True)):
        assert net.transient(t) == want, t


def test_the_memory_of_a_down_host(hst, wire, monkeypatch, tmp_path):
    _on(hst, monkeypatch, 'gitlab')
    monkeypatch.setattr(hst.paths, 'kit_path', lambda n, *a, **k: str(tmp_path / n))
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    clock = [1.8e9]
    monkeypatch.setattr(hst.time, 'time', lambda: clock[0])
    q = {'repo': 'g/r', 'state': 'opened'}
    ask = lambda verb='mr.list', a=q, **k: (len(wire.calls), hst.invoke(verb, dict(a), **k), len(wire.calls))
    asked = lambda *a, **k: (lambda r: (r[1], r[2] - r[0]))(ask(*a, **k))
    wire.say(502, '')
    assert asked() == (None, 1) and asked() == (None, 0) and hst.LAST_FAILED
    assert asked(no_memo=True) == (None, 1)
    clock[0] += 61
    assert asked(no_memo=True) == (None, 1) and all(at < clock[0] for at, _ in hst.FAILED.values())   # a caller that wants no memory leaves none
    wire.say(0, '[{"iid": 7}]')
    assert asked() == ([{'iid': 7}], 1)
    hst.MEMO.clear()   # another process shared the list, this one remembers the failure: the list
    hst.FAILED.update({k: (clock[0], 'HTTP 502') for k in [f'gitlab|mr.list|repo=g/r&state=opened']})
    assert asked() == ([{'iid': 7}], 0)
    hst._beat_drop()
    assert asked() == (None, 0)
    wire.say(0, '{"id": 1}')
    hst.invoke('mr.unauto', {'repo': 'g/r', 'n': 1})   # a write forgets it
    assert not hst.FAILED
    wire.say(lambda p: (404, f'GET https://h/api/{p}: Not Found'))   # a number in the path is no HTTP code
    assert asked('mr.changes', {'repo': 'g/r', 'n': 502}) == (None, 1) == asked('mr.changes', {'repo': 'g/r', 'n': 502}) and not hst.FAILED


def test_a_beat_stops_asking_a_host_that_hangs(hst, wire, monkeypatch, tmp_path):
    _on(hst, monkeypatch, 'gitlab')
    monkeypatch.setattr(hst.paths, 'kit_path', lambda n, *a, **k: str(tmp_path / n))
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    monkeypatch.setenv('KIT_NET_TIMEOUT_SEC', '20')
    clock, took = [1.8e9], [1]
    monkeypatch.setattr(hst.time, 'time', lambda: clock[0])

    def says(p):
        clock[0] += took[0]
        return 502, ''

    def asked(n, no_memo=False):
        had = len(wire.calls)
        assert hst.invoke('mr.get', {'repo': 'g/r', 'n': n}, no_memo) is None and hst.LAST_FAILED
        return len(wire.calls) - had
    wire.say(says)
    assert (asked(1), asked(2)) == (1, 1)   # it failed fast: each read is its own
    took[0] = 42
    assert (asked(9, True), asked(9, True), asked(3)) == (1, 1, 1)   # one read that hangs twice is still one
    hst.FAILED.clear()
    assert (asked(3), asked(3), asked(4), asked(1)) == (1, 0, 1, 0)   # one read that hangs is no host that is down, two are
    assert hst.invoke('mr.url', {'repo': 'g/r', 'n': 2}).endswith('/merge_requests/2')   # no call: not refused
    assert hst.invoke('mr.parseRef', {'ref': 'g/r!6'})['n'] == '6'
    assert asked(1) == 0   # and they lift nothing
    clock[0] += 301
    assert asked(4) == 1
    wire.say(0, '{"iid": 8, "state": "merged"}')
    assert hst.invoke('mr.get', {'repo': 'g/r', 'n': 8}, no_memo=True) and 'gitlab' not in hst.FAILED   # it answers
    wire.say(says)
    hst.FAILED.clear()
    monkeypatch.delenv('KIT_API_BEAT')
    assert (asked(5), asked(6), asked(7)) == (1, 1, 1)   # outside a beat somebody waits for this one answer
    monkeypatch.setenv('KIT_API_BEAT', 'plan-1-2')   # a deploy plan a person runs
    assert (asked(5), asked(6), asked(7)) == (1, 1, 1)


def test_a_beat_shares_the_run_list_until_a_play(hst, wire, monkeypatch, tmp_path):
    _on(hst, monkeypatch, 'gitlab')
    monkeypatch.setattr(hst.paths, 'kit_path', lambda n, *a, **k: str(tmp_path / n))
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    wire.say(0, '[{"id": 1, "sha": "a", "status": "success"}]')

    def asked():   # as another process of the same beat
        hst.MEMO.clear()
        n = len(wire.calls)
        assert hst.invoke('ci.runs', {'repo': 'g/r', 'ref': 'main'})
        return len(wire.calls) - n
    assert (asked(), asked()) == (1, 0)
    hst.invoke('ci.play', {'repo': 'g/r', 'id': 3})
    assert asked() == 1


def test_a_failed_read_reaches_no_store_and_a_down_host_is_asked_once(hst, web, monkeypatch, tmp_path):
    import threading
    monkeypatch.setitem(hst._ST, 'ctx', ('gitea.example', 'gitea'))
    monkeypatch.setenv('KIT_API_BEAT', 'b1')
    q, pr = {'repo': 'o/r', 'state': 'opened', 'search': 'x'}, lambda n: {'number': n, 'state': 'open', 'title': 'x', 'head': {'ref': 'a'}, 'base': {'ref': 'main'}}
    shared = lambda: [f for _, _, fs in os.walk(tmp_path) for f in fs if f.startswith('host-') and f.endswith('.json')]
    monkeypatch.setattr(hst.paths, 'kit_path', lambda n, *a, **k: str(tmp_path / n))
    down = lambda m, u, b: net._fail('HTTP 502', True) if 'page=2' in u else [pr(i) for i in range(1, 51)]
    web.answer = down   # page 1 is there, page 2 is not
    for _ in range(3):
        hst.MEMO.clear()
        assert hst.invoke('mr.list', dict(q)) is None and hst.LAST_FAILED
    assert len(web.calls) == 2 and not hst.MEMO and not shared()   # asked once, then the failure is told
    hst.FAILED.clear()   # a minute later
    other = threading.Thread(target=hst._fail, args=('a tracker call',))
    web.answer = lambda m, u, b: other.start() or other.join() or [pr(7)]
    assert [m['iid'] for m in hst.invoke('mr.list', dict(q))] == [7] and len(shared()) == 1   # another thread's failure is not this read's
    for bad in ({'message': '502'}, ''):
        web.answer = bad
        assert hst.invoke('mr.changes', {'repo': 'o/r', 'n': 7}) is None and hst.invoke('mr.get', {'repo': 'o/r', 'n': 7}) is None
    web.answer = [{'filename': 'a.py'}]
    hst.FAILED.clear()
    assert hst.invoke('mr.changes', {'repo': 'o/r', 'n': 7})['changes'] == [{'new_path': 'a.py', 'old_path': 'a.py'}]


def test_github_parse_ref_and_ci_url(hst, exe, monkeypatch):
    monkeypatch.setitem(hst._ST, 'ctx', ('github.com', 'github'))
    assert hst.invoke('mr.parseRef', {'ref': 'GH-12', 'repo': 'o/r'}) == {'repo': 'o/r', 'n': '12', 'type': 'github'}
    assert hst.invoke('mr.url', {'repo': 'o/r', 'n': 3}).endswith('/o/r/pull/3')
    p = hst.invoke('ci.parseUrl', {'repo': 'o/r', 'text': 'see https://github.com/o/r/actions/runs/55/job/66 now'})
    assert p['run'] == '55' and p['job'] == '66'


def test_rest_vendors_bitbucket_gitea_azure(hst, web, monkeypatch):
    from _kit.vendors import host_azure, host_bitbucket
    monkeypatch.setitem(hst._ST, 'ctx', ('bitbucket.org', 'bitbucket'))
    web.answer = {'id': 4, 'state': 'MERGED', 'title': 't', 'source': {'branch': {'name': 'f'}, 'commit': {'hash': 'h'}}, 'destination': {'branch': {'name': 'main'}},
                  'updated_on': 'u', 'links': {'html': {'href': 'w'}}}
    m = hst.invoke('mr.get', {'repo': 'w/r', 'n': 4})
    assert (m['iid'], m['state'], m['source_branch'], m['sha'], m['merged_at']) == (4, 'merged', 'f', 'h', 'u')
    assert web.calls[-1][:2] == ('GET', 'https://api.bitbucket.org/2.0/repositories/w/r/pullrequests/4')
    assert host_bitbucket.bb_run({'uuid': 'u', 'state': {'stage': {'name': 'PAUSED'}}, 'created_on': 'c'})['status'] == 'manual'
    sent = lambda: [c for c in web.calls if c[0] != 'GET']   # a merge call that takes no commit: the head is compared first
    web.calls.clear()
    assert hst.invoke('mr.merge', {'repo': 'w/r', 'n': 4, 'sha': 'old'}) is None and hst.LAST_FAILED and 'its head is h, not old' in hst.LAST_ERROR and not sent()
    assert hst.invoke('mr.merge', {'repo': 'w/r', 'n': 4, 'sha': 'h'}) and sent()[0][1].endswith('/pullrequests/4/merge')
    with monkeypatch.context() as mp:
        mp.setitem(hst._ST, 'ctx', ('dev.azure.com', 'azure'))
        web.answer = {'pullRequestId': 9, 'status': 'active', 'lastMergeSourceCommit': {'commitId': 'h'}}
        for auto in (False, True):
            web.calls.clear()
            assert hst.invoke('mr.merge', {'repo': 'o/p/r', 'n': 9, 'sha': 'old', 'auto': auto}) is None and hst.LAST_FAILED and not sent()
        assert hst.invoke('mr.merge', {'repo': 'o/p/r', 'n': 9, 'sha': 'h'}) and sent()[0][2]['lastMergeSourceCommit'] == {'commitId': 'h'}
    web.answer = {'id': 31}   # mr.note: a native comment on each REST host
    assert hst.invoke('mr.note', {'repo': 'w/r', 'n': 4, 'body': 'Doc: u'}) == {'note': 31} and web.calls[-1][:2] == ('POST', 'https://api.bitbucket.org/2.0/repositories/w/r/pullrequests/4/comments')
    web.answer = {'values': []}   # BBQL: a quote escaped; searchIn source_branch matches the branch too
    hst.invoke('mr.list', {'repo': 'w/r', 'search': 'a"b', 'searchIn': 'title,source_branch'})
    assert 'title~%22a%5C%22b%22%20OR%20source.branch.name~%22a%5C%22b%22' in web.calls[-1][1]
    rc = [{'id': 'j', 'type': 'Job', 'result': 'failed', 'name': 'build'}, {'parentId': 'j', 'issues': [{'type': 'error', 'message': 'lost communication with the agent'}]}]
    assert host_bitbucket._bq('a\\"') == 'a\\\\\\"'
    web.answer = {'values': [{'build_number': 12, 'uuid': '{u12}'}]}   # ci.status gives a build number: jobs and log take its uuid
    assert (host_bitbucket._pid('w/r', '12'), host_bitbucket._pid('w/r', '{u9}'), host_bitbucket._run_uuid('w/r', 13)) == ('{u12}', '{u9}', '13')
    web.answer = {'value': [{'pullRequestId': 9, 'status': 'active', 'title': 'x', 'sourceRefName': 'refs/heads/fix-1', 'targetRefName': 'refs/heads/main',
                             'repository': {'webUrl': 'https://dev.azure.com/o/p/_git/r'}}]}
    assert [m['iid'] for m in host_azure._mr_list({'repo': 'o/p/r', 'search': 'fix', 'searchIn': 'title,source_branch'}, 'mr.list')] == [9]
    assert host_azure._mr_list({'repo': 'o/p/r', 'search': 'fix'}, 'mr.list') == []
    assert host_azure._why(rc, rc[0]) == (['lost communication with the agent'], 'infra') and host_azure._why(rc, {'result': 'succeeded'}) == ([], '')
    monkeypatch.setitem(hst._ST, 'ctx', ('git.example.org', 'gitea'))
    web.answer = {'id': 31}
    assert hst.invoke('mr.note', {'repo': 'o/r', 'n': 1, 'body': 'Doc: u'}) == {'note': 31} and web.calls[-1][:2] == ('POST', 'https://git.example.org/api/v1/repos/o/r/issues/1/comments')
    web.answer = [{'number': 1, 'state': 'open', 'title': 'Fix Login', 'head': {'ref': 'a'}, 'base': {'ref': 'main'}},
                  {'number': 2, 'state': 'open', 'title': 'other', 'head': {'ref': 'b'}, 'base': {'ref': 'main'}}]
    assert [x['iid'] for x in hst.invoke('mr.list', {'repo': 'o/r', 'state': 'opened', 'search': 'login'})] == [1]
    assert web.calls[-1][1] == 'https://git.example.org/api/v1/repos/o/r/pulls?state=open&limit=50'
    m = host_azure.az_mr({'pullRequestId': 9, 'status': 'active', 'sourceRefName': 'refs/heads/f', 'targetRefName': 'refs/heads/main', 'mergeStatus': 'conflicts',
                          'repository': {'webUrl': 'https://dev.azure.com/o/p/_git/r'}})
    assert (m['state'], m['source_branch'], m['has_conflicts'], m['web_url']) == ('opened', 'f', True, 'https://dev.azure.com/o/p/_git/r/pullrequest/9')
    host_azure.az('o/p/r', 'git/repositories/{repo}/pullrequests/9')
    assert web.calls[-1][1] == 'https://dev.azure.com/o/p/_apis/git/repositories/r/pullrequests/9?api-version=7.1'
    monkeypatch.setitem(hst._ST, 'ctx', ('dev.azure.com', 'azure'))
    web.answer = {'id': 31}
    assert hst.invoke('mr.note', {'repo': 'o/p/r', 'n': 9, 'body': 'Doc: u'}) == {'note': 31}
    assert web.calls[-1][:2] == ('POST', 'https://dev.azure.com/o/p/_apis/git/repositories/r/pullRequests/9/threads?api-version=7.1')


def test_bitbucket_auto_merge_waits_for_green_in_the_kit(hst, web, monkeypatch):
    """Bitbucket has no merge-when-green: the kit waits, a merge call goes out on green only (wait_green)."""
    monkeypatch.setitem(hst._ST, 'ctx', ('bitbucket.org', 'bitbucket'))
    pr = {'id': 9, 'state': 'OPEN', 'source': {'branch': {'name': 'f'}, 'commit': {'hash': 'h'}}}
    ask = lambda sha='h': hst.invoke('mr.merge', {'repo': 'o/r', 'n': 9, 'sha': sha, 'auto': True})
    sent = lambda: [c for c in web.calls if c[0] != 'GET']
    for ci, why in (({'values': [{'state': 'pending'}]}, ''), ({'values': []}, 'no check result'), (None, 'could not be read')):
        web.answer = lambda m, u, b: (ci or net._fail('HTTP 502')) if '/status' in u else pr
        r = ask()
        assert r['auto_merge'] == 'kit' and why in r['auto_why'] and bool(why) == bool(r['auto_why']) and not sent(), (ci, r)
    web.answer = lambda m, u, b: {'values': [{'state': 'success'}]} if '/status' in u else pr
    assert ask('old') is None and not sent() and ask() and len(sent()) == 1
    from _kit import jsonio
    assert not jsonio.read_tracking()['automerge']   # the caller records the wait, with its diff and target
    monkeypatch.setitem(hst._ST, 'ctx', ('gitlab.example', 'gitlab'))   # an MR of another host than the kit's own: its CI is asked
    assert hst.wait_green({'type': 'bitbucket', 'repo': 'o/r', 'n': 9}, {'sha': 'h'}) is None


@pytest.mark.parametrize('name', ['azure', 'gitea'])
def test_no_auto_merge_where_green_cannot_be_told(hst, web, monkeypatch, name):
    """Their own merge-when-green can merge before the checks are green: refused with the reason, nothing sent; a plain merge still goes out."""
    monkeypatch.setitem(hst._ST, 'ctx', (f'{name}.example', name))
    web.answer = {'pullRequestId': 9, 'status': 'active', 'lastMergeSourceCommit': {'commitId': 'h'}, 'number': 9, 'state': 'open', 'head': {'sha': 'h'}}
    a = {'repo': 'o/p/r' if name == 'azure' else 'o/r', 'n': 9, 'sha': 'h'}
    sent = lambda: [c for c in web.calls if c[0] != 'GET']
    assert hst.invoke('mr.merge', {**a, 'auto': True}) is None and hst.LAST_FAILED and hst.LAST_ERROR.startswith(hst.NO_AUTO) and not sent()
    assert hst.invoke('mr.merge', {**a, 'auto': False})['iid'] == 9 and len(sent()) == 1


def test_jenkins_runs_failure_parse(hst, web, monkeypatch):
    from _kit.vendors import ci_jenkins
    monkeypatch.setattr(ci_jenkins, 'setting', lambda k, d=None: {'ci.url': 'https://ci.x/', 'ci.job': 'job/{repo}'}.get(k, d))
    web.answer = {'builds': [{'number': 3, 'result': 'SUCCESS', 'building': False, 'timestamp': 1000, 'duration': 1000,
                              'actions': [{}, {'lastBuiltRevision': {'SHA1': 'abc'}}]}]}
    r = adapters.invoke('ci', 'jenkins', 'runs', {'repo': 'g/web', 'ref': 'feat/x'})
    assert r == [{'id': 'feat/x#3', 'sha': 'abc', 'created_at': '1970-01-01T00:00:01.0000000Z', 'updated_at': '1970-01-01T00:00:02.0000000Z', 'status': 'success'}]
    assert ci_jenkins.jk_run({'number': 4, 'timestamp': 0, 'building': True}, 'f')['created_at'] is None   # no stamp: None, never 1970
    assert web.calls[-1][1].startswith('https://ci.x/job/web/job/feat%252Fx/api/json?tree=builds')
    assert ci_jenkins._parse_url({'text': 'at https://ci.x/job/web/job/feat%252Fx/3/execution/node/12 x'}, 'parseUrl') == \
        {'url': 'https://ci.x/job/web/job/feat%252Fx/3/execution/node/12', 'run': 'feat/x#3', 'job': 'feat/x#3/12'}
    assert ci_jenkins._status({'ref': '', 'sha': 's'}, 'status') is None
    web.answer = {'stages': [{'id': 1, 'name': 'unit', 'status': 'FAILED', 'error': {'message': 'Timeout hit'}}, {'id': 2, 'name': 'e2e', 'status': 'ABORTED'}]}
    assert [j.get('reason') for j in ci_jenkins._jobs({'repo': 'g/web', 'id': 'feat/x#3'}, 'jobs')] == ['timeout', 'canceled']   # ci_job reason on every host


def test_git_fetch_memo(hst, monkeypatch, tmp_path):
    runs = []
    monkeypatch.setattr(hst.paths, 'common_dir', lambda d: 'C:/c/.git')
    monkeypatch.setattr(proc, 'run_exe', lambda exe, args=(), timeout=60, **k: runs.append(args) or proc.ExeResult(runs and len(runs) == 1 and 1 or 0, '', 'boom'))
    assert hst.git_fetch(str(tmp_path)) is False   # first call fails: not memoized
    assert hst.git_fetch(str(tmp_path)) is True and hst.git_fetch(str(tmp_path)) is True and len(runs) == 2
    assert runs[0][2:] == ['fetch', '-q', '--prune', 'origin']


def test_http_get_retries_only_transient_codes(hst, monkeypatch):
    import io, urllib.error, urllib.request
    seen, waits = [], []

    def opener(code):
        def fake(req, timeout=None):
            seen.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, code, 'x', {}, io.BytesIO(b''))
        return fake
    monkeypatch.setattr(net.time, 'sleep', waits.append)
    monkeypatch.setattr(net, 'open_url', opener(404))
    assert net.http('GET', 'https://h/x') is None and len(seen) == 1 and waits == [] and net.HTTP_CODE == 404 and hst.LAST_FAILED
    seen.clear()
    monkeypatch.setattr(net, 'open_url', opener(503))
    assert net.http('GET', 'https://h/x') is None and len(seen) == 3 and len(waits) == 2 and net.HTTP_CODE == 503
    seen.clear()
    monkeypatch.setattr(net, 'open_url', opener(408))
    assert net.http('GET', 'https://h/x') is None and len(seen) == 3


def test_secret_store_env_file_command(kit_env, monkeypatch, tmp_path):
    from _kit.vendors import secret_store as ss
    monkeypatch.setattr(ss, 'store', lambda: 'env')
    monkeypatch.setenv('KIT_SECRET_TARGETS_LOCAL_A_LOGIN', 'v1')
    assert ss.get('targets/local/a/login') == 'v1' and 'targets/local/a/login' in ss.names('targets/')
    with pytest.raises(adapters.Unsupported):
        ss.set_('x', 'y')
    with pytest.raises(LookupError):
        ss.get('targets/none/b/login')
    assert ss.resolve_ref('secret:targets/local/a/login') == 'v1' and ss.resolve_ref('plain') == 'plain'
    f = tmp_path / 'targets.local.json'
    monkeypatch.setattr(ss, 'store', lambda: 'file')
    monkeypatch.setattr(ss, 'secret_file', lambda: str(f))
    assert ss.set_('targets/local/bob/password', 'pw') == 'stored targets/local/bob/password (store file, value not shown)'
    assert json.loads(f.read_text(encoding='utf-8'))['targets']['local']['users']['bob'] == ['bob', 'pw']
    assert ss.get('targets/local/bob/password') == 'pw' and ss.names() == ['targets/local/bob/login', 'targets/local/bob/password']
    ss.remove('targets/local/bob/login')
    assert ss.names() == []
    with pytest.raises(ValueError):
        ss.get('bad/name')
    seen = []
    monkeypatch.setattr(ss, 'store', lambda: 'command')
    monkeypatch.setattr(ss, 'setting', lambda k, d=None: {'set': 'vault put {name}', 'get': 'vault get {name}'} if k == 'secrets.command' else d)
    monkeypatch.setattr(net, 'net_exe', lambda x, args=(), bucket='': seen.append((x, list(args), os.environ.get('KIT_SECRET_VALUE'))) or proc.ExeResult(0, 'sv\r\n', ''))
    ss.set_('k', 'secret-v')
    assert ss.get('k') == 'sv' and seen[0] == ('vault', ['put', 'k'], 'secret-v') and seen[1][2] is None and 'KIT_SECRET_VALUE' not in os.environ
    assert ss.names() is None and 'skills/pokey/targets.local.json' in ss.secret_paths()
    monkeypatch.setattr(ss, 'setting', lambda k, d=None: 'k/keys.json' if k == 'secrets.command.paths' else d)   # one path as a string, not a list
    assert ss.secret_paths() == ['skills/pokey/targets.local.json', 'k/keys.json']


@pytest.mark.parametrize('branch', ['wip/py-port-crafty-x', 'wip/b/feat-x'])
@pytest.mark.real
def test_wip_snapshot_takes_wip_branches(kit_env, tmp_path, branch):
    d, o = _repo(tmp_path, branch)
    assert host.wip_snapshot(str(d), 'checkpoint worktree') != 'wip: not a work branch'
    assert git(o, 'for-each-ref', '--format=%(refname)', 'refs/heads/wip/').stdout.strip() == f'refs/heads/wip/{branch}'


@pytest.mark.real
def test_wip_snapshot_says_when_git_could_not_add_the_work(kit_env, tmp_path):
    """git add stops at a path it cannot take: the old tree was taken for the work, and the checkpoint said nothing was left to save."""
    d, o = _repo(tmp_path, 'f/x')
    git(d, 'push', '-q', 'origin', 'f/x')
    (d / 'new.txt').write_text('work')
    git(d, 'init', '-q', 'sub')   # a repo without a commit: git add -A exits 128
    assert host.wip_snapshot(str(d)) == 'wip: no snapshot (git failed)'
    git(d, 'commit', '-q', '--allow-empty', '-m', 'unpushed')
    out = host.wip_snapshot(str(d))
    assert out.startswith('wip: pushed origin/wip/f/x') and 'NOT the uncommitted work' in out   # its commits still go
    assert host.wip_snapshot(str(d)) == 'wip: no snapshot (git failed)'
    os.rename(d / 'sub' / '.git', d / 'sub' / 'git')
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/f/x')


@pytest.mark.real
def test_wip_snapshot_skips_the_main_line(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'f/x')
    git(d, 'switch', '-q', 'main')
    git(d, 'remote', 'set-head', 'origin', 'main')
    assert host.wip_snapshot(str(d)) == 'wip: not a work branch'


@pytest.mark.real
def test_wip_snapshot_refuses_rewritten_history(kit_env, tmp_path):
    d, o = _repo(tmp_path, 'f/x')
    git(d, 'switch', '-q', 'main')
    old = _commit(d, 'feat: old tip', **{'c.txt': 'c'})
    git(d, 'push', '-q', 'origin', 'main')
    git(d, 'switch', '-q', 'f/x')
    git(d, 'rebase', '-q', 'main')
    _commit(d, 'feat: work', **{'w.txt': 'w'})
    git(d, 'switch', '-q', '--orphan', 'new')   # main rewritten: a new root with the same tree
    git(d, 'checkout', '-q', old, '--', '.')
    _commit(d, 'feat: rewritten')
    git(d, 'push', '-q', '-f', 'origin', 'new:main')
    git(d, 'fetch', '-q', 'origin')
    git(d, 'switch', '-q', 'f/x')
    out = host.wip_snapshot(str(d))
    assert 'shares no history with origin/main' in out and not _wip_refs(o)
    git(d, 'push', '-q', '-f', 'origin', f'{old}^:main')   # rewritten above the base: the old tip has a same-tree twin
    git(d, 'switch', '-q', '-C', 'new', f'{old}^')
    git(d, 'checkout', '-q', old, '--', '.')
    _commit(d, 'feat: rewritten')
    git(d, 'push', '-q', '-f', 'origin', 'new:main')
    git(d, 'fetch', '-q', 'origin')
    git(d, 'switch', '-q', 'f/x')
    want = f'git rebase --onto origin/main {old[:8]} f/x'
    assert want in host.wip_snapshot(str(d)) and not _wip_refs(o)   # the reflog's fork point
    git(d, 'reflog', 'expire', '--expire=now', '--all')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    (d / 'kitlib' / 'bossy' / 'kitbag.py').write_text('', encoding='utf-8')   # the twin check is kit-only
    assert want in host.wip_snapshot(str(d)) and not _wip_refs(o)   # no reflog: the same-tree twin


@pytest.mark.real
def test_wip_snapshot_kit_revert_not_refused(kit_env, tmp_path):
    d, _ = _repo(tmp_path, 'kit/x')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    _commit(d, 'feat: a', **{'kitlib/bossy/kitbag.py': ''})
    git(d, 'push', '-q', 'origin', 'kit/x:main')
    git(d, 'fetch', '-q', 'origin')
    _commit(d, 'feat: b', **{'c.txt': 'c'})
    git(d,'revert', '--no-edit', 'HEAD')   # back to main's tree: no twin
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/kit/x')


@pytest.mark.real
def test_wip_snapshot_kit_org_terms(kit_env, tmp_path, monkeypatch):
    from _kit import notes
    monkeypatch.setattr(notes, 'org_terms', lambda: ['acmecorp'])
    d, o = _repo(tmp_path, 'kit/x')
    (d / 'kitlib' / 'bossy').mkdir(parents=True)
    _commit(d, 'feat: generic', **{'kitlib/bossy/kitbag.py': 'print(1)'})
    assert host.wip_snapshot(str(d)).startswith('wip: pushed origin/wip/kit/x')
    _commit(d, 'feat: org', **{'c.txt': 'for AcmeCorp only'})
    out = host.wip_snapshot(str(d))
    assert out.startswith('wip: push refused: 1 org-term hit(s)') and 'acmecorp' not in out.lower()


SECRET = {'Authorization': 'Bearer made-up-1', 'PRIVATE-TOKEN': 'made-up-2', 'X-Api-Key': 'made-up-3', 'Cookie': 'sid=made-up-4'}


@pytest.fixture
def hop():
    """Two local servers: /far of the first redirects to the second, /near to itself; .seen = {path: the headers that arrived}."""
    import http.server, threading, types
    seen, srv = {}, []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
            to = {'/far': f'http://127.0.0.1:{srv[1].server_port}/there', '/near': '/here'}.get(self.path)
            seen[self.path] = {k.lower(): v for k, v in self.headers.items()}
            self.send_response(302 if to else 200)
            for k, v in (('Location', to), ('Content-Type', 'application/json'), ('Content-Length', '0' if to else '11')):
                if v:
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b'' if to else b'{"ok":true}')
        do_POST = do_GET

        def log_message(self, *a):
            pass
    srv += [http.server.ThreadingHTTPServer(('127.0.0.1', 0), H) for _ in 'ab']
    for s in srv:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield types.SimpleNamespace(url=f'http://127.0.0.1:{srv[0].server_port}', seen=seen)
    for s in srv:
        s.shutdown()
        s.server_close()


@pytest.mark.parametrize('name', ['net', 'net-post', 'api', 'tracker', 'confluence', 'notion', 'envy', 'video', 'rest', 'model'])
def test_a_login_stays_with_the_host_it_was_sent_to(hst, hop, monkeypatch, name):
    """Kit review 2026-12-30: after a redirect the second host received the tokens and the cookie. Same host: they go along as before."""
    import types
    from _kit.vendors import tracker_rest
    from crafty.adapters import report_confluence, report_notion
    from crafty.lib import local_model
    from envy.lib import kitlib
    from pokey import video
    from pokey.lib import api
    monkeypatch.setenv('MADE_UP_TOKEN', 'made-up-1')
    for m in (report_confluence, report_notion):
        monkeypatch.setattr(m, 'dt', types.SimpleNamespace(CFG={}))
    if name == 'rest':
        monkeypatch.setattr(host, 'host_set', lambda k, d='': {'url': hop.url}.get(k, d))
    send = {'net': lambda u, h: net.http('GET', u, headers=h), 'net-post': lambda u, h: net.http('POST', u, {'a': 1}, h), 'api': lambda u, h: api.send_http('GET', u, h, None, '', 5),
            'tracker': lambda u, h: tracker_rest._raw('POST', u, {'a': 1}, dict(h), '', 'application/json', 5), 'confluence': lambda u, h: report_confluence._http('GET', u, None, h),
            'notion': lambda u, h: report_notion._http('GET', u, None, h), 'envy': lambda u, h: kitlib.http('GET', u, None, 5, h), 'video': lambda u, h: video.http_get(u, None, h, 5),
            'rest': lambda u, h: host.rest(hop.url, 'MADE_UP_TOKEN', 'bearer', 'GET', u.rsplit('/', 1)[1], probe=True), 'model': lambda u, h: local_model._get(u, 'made-up-1')}[name]
    want = {'authorization'} if name in ('rest', 'model') else {k.lower() for k in SECRET}
    assert send(f'{hop.url}/near', SECRET) and send(f'{hop.url}/far', SECRET)
    assert want <= set(hop.seen['/far']) and want <= set(hop.seen['/here'])
    assert 'made-up' not in str(hop.seen['/there'])


def test_a_new_sender_goes_through_open_url():
    """urlopen and an opener of its own take a login along on a redirect: only these files, which send none, have one."""
    import re
    import os.path as osp
    kit = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    free = {'kitlib/_kit/net.py', 'kitlib/bossy/kitbag_faults.py', 'kitlib/bossy/lib/dash_live.py', 'kitlib/bossy/lib/setup_check.py', 'kitlib/crafty/lib/task_files.py', 'skills/reversy/scripts/lib.py'}   # faults: a pattern's text; task_files follows none by itself
    own = set()
    for top in ('kitlib', 'skills'):
        for d, ds, fs in os.walk(osp.join(kit, top)):
            ds[:] = [x for x in ds if x not in ('node_modules', '__pycache__', 'tests') and not osp.isjunction(osp.join(d, x))]   # not org
            own |= {osp.relpath(osp.join(d, f), kit).replace(os.sep, '/') for f in fs if f.endswith('.py') and re.search(r'request\.(?:urlopen|build_opener)\b|import[^\n]*\b(?:urlopen|build_opener)\b', open(osp.join(d, f), encoding='utf-8').read())}
    assert own == free
