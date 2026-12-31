"""_kit.notes push --task: the notes of the org repo as a task branch and an MR; a save, a stop, a failed push and local commits meanwhile lose nothing.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area notes-push. Exit codes: pytest's (0 pass, 1 a test failed)."""
import re

import pytest

from _kit import paths, stops


@pytest.mark.parametrize('r, said', [({'code': 128}, 'exit 128'), ({'code': 0, 'timed_out': True}, 'timed out'), ({'code': 0, 'out': '+clean'}, '')])
def test_a_commit_git_cannot_show_is_no_clean_commit(monkeypatch, r, said):
    """Kit review N605: a failed or late 'git show' gave no line to search, so the push went out unsearched."""
    from types import SimpleNamespace
    from _kit import notes
    monkeypatch.setattr(notes.proc, 'git', lambda *a, **k: SimpleNamespace(**{'out': '', 'timed_out': False, **r}))
    hits = notes.commit_org_terms(['0' * 40], ['acmecorp'])
    assert [said in h and h.split()[3] == '00000000' for h in hits] == [True] * bool(said)


@pytest.mark.real
def test_push_opens_an_mr_with_notes_and_migrated_rule_deletions_only(kitbag, kit_env, monkeypatch, tmp_path):
    """note push --task: notes + a migrated rule's deletion on a task branch with an MR; the live checkout back to HEAD."""
    import subprocess
    from _kit import host, notes
    from helpers import git
    o, org = tmp_path / 'org.git', tmp_path / 'org'
    subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(o)], check=True, capture_output=True)
    subprocess.run(['git', 'clone', '-q', str(o), str(org)], check=True, capture_output=True)
    for f in ('rules/edited.md', 'rules/moved.md', 'notes/org/a.md'):
        (org / f).parent.mkdir(parents=True, exist_ok=True)
        (org / f).write_text('title\none\ntwo\nthree\n\nfour\n', encoding='utf-8')   # a hunk ending on a blank context line
    git(org, 'add', '-A')
    git(org, 'commit', '-q', '-m', 'base')
    git(org, 'push', '-q', 'origin', 'HEAD:main')
    git(org, 'remote', 'set-head', 'origin', 'main')
    monkeypatch.setattr(notes.config, 'org_dir', lambda kit=None: str(org))
    assert notes.push(task='T1') == (0, 'note push: nothing to commit') and kitbag.plugin('note').cmd_note(['push', '--task', '']) == 2
    (org / 'rules' / 'edited.md').write_text('y\n', encoding='utf-8')
    (org / 'rules' / 'moved.md').unlink()
    (org / 'notes' / 'org' / 'a.md').write_text('title\nONE\ntwo\nthree\n\nfour\n', encoding='utf-8')
    (org / 'notes' / 'project' / 'p').mkdir(parents=True)
    (org / 'notes' / 'project' / 'p' / 'moved.md').write_text('m\n', encoding='utf-8')
    made = []
    git(org, 'config', 'diff.noprefix', 'true')
    held = stops.add_stop('task', 'T1')
    before = git(org, 'status', '--porcelain').stdout
    assert notes.push(task='T1')[0] == 1 and git(org, 'status', '--porcelain').stdout == before and not git(o, 'branch', '--list', 'docs/*').stdout
    stops.clear_stops([held['id']])
    monkeypatch.setattr(host, 'origin_ha', lambda d: {'repo': 'g/org', 'type': 'gitlab'})
    monkeypatch.setattr(host, 'invoke', lambda v, a: made.append((v, a)) or {'web_url': 'https://h.example/g/org/-/merge_requests/9'})
    rc, msg = notes.push(task='T1')
    assert rc == 0 and msg.startswith('note push: 3 note file(s) on docs/T1-notes-') and 'MR https://h.example/g/org/-/merge_requests/9' in msg, msg
    v, a = made[0]
    assert v == 'mr.create' and a['target'] == 'main' and a['source'].startswith('docs/T1-notes-') and '(T1)' in a['title']
    assert sorted(git(o, 'diff', '--name-only', 'main', a['source']).stdout.split()) == ['notes/org/a.md', 'notes/project/p/moved.md', 'rules/moved.md']
    assert git(org, 'status', '--porcelain').stdout == ' M rules/edited.md\n' and git(org, 'branch', '--show-current').stdout.strip() == 'main'
    a_md, git_ = org / 'notes' / 'org' / 'a.md', notes.proc.git
    for i, hook in enumerate(('hash-object', 'checkout-index', '--raw')):
        a_md.write_text('mine\n', encoding='utf-8')
        done = []

        def racing(d, *a, **k):
            if hook in a and not done:
                done.append(a_md.write_text('theirs\n', encoding='utf-8'))
                if hook == '--raw':
                    git_(str(org), 'add', '-A', '--', 'notes')
            return git_(d, *a, **k)
        monkeypatch.setattr(notes.proc, 'git', racing)
        rc, msg = notes.push(task=f'R{i}')
        monkeypatch.setattr(notes.proc, 'git', git_)
        assert rc == 0 and done and a_md.read_text(encoding='utf-8') == 'theirs\n' and (i == 1 or 'kept (changed' in msg), (hook, msg)
        git(org, 'reset', '-q')
        git(org, 'checkout', '-q', '--', 'notes')
    a_md.write_text('mine\n', encoding='utf-8')
    saves = ['save 1\n', 'save 2\n']

    def saving(d, *a, **k):   # one save before the file is moved aside, one after
        if saves and ('rev-parse' in a or 'hash-object' in a):
            a_md.write_text(saves.pop(0), encoding='utf-8')
        return git_(d, *a, **k)
    monkeypatch.setattr(notes.proc, 'git', saving)
    msg = notes.push(task='R3')[1]
    monkeypatch.setattr(notes.proc, 'git', git_)
    aside = re.search(r'an earlier save: (.+?)\)', msg)[1]
    with open(aside, encoding='utf-8') as fh:
        assert (fh.read(), a_md.read_text(encoding='utf-8')) == ('save 1\n', 'save 2\n') and paths.osp.dirname(aside).endswith('.git')
    git(org, 'checkout', '-q', '--', 'notes')
    base = git(org, 'rev-parse', 'HEAD').stdout.strip()
    git(org, 'branch', '-q', '--unset-upstream')   # the check reads origin's default branch, never the upstream
    git(org, 'commit', '-q', '--allow-empty', '-m', 'a refused bare push left it')
    side = tmp_path / 'colleague'
    subprocess.run(['git', 'clone', '-q', str(o), str(side)], check=True, capture_output=True)
    git(side, 'commit', '-q', '--allow-empty', '-m', 'landed since')
    git(side, 'push', '-q', 'origin', 'HEAD:main')
    git(org, 'fetch', '-q')
    msg = notes.push(task='T1')[1]
    assert 'not on origin' in msg and f'reset --soft {base},' in msg   # origin's tip would revert what landed
    git(org, 'reset', '-q', '--soft', base)
    (org / 'notes' / 'org' / 'b.md').write_text('b\n', encoding='utf-8')
    git(org, 'remote', 'set-url', '--push', 'origin', str(tmp_path / 'gone.git'))
    rc, msg = notes.push(task='T2')
    assert rc == 1 and 'live org checkout is unchanged' in msg and '?? notes/org/b.md' in git(org, 'status', '--porcelain').stdout
    assert 'T2' not in git(org, 'branch', '--list').stdout
