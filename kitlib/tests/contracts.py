"""contracts.py: what each fake promises (owner 2026-12-04: "we are faking in a proper manner right so any problem gets caught up").
A contract = the fields kit code reads from one fake's answer, their types or words; '!' marks a field the answer must fill. check() runs
on every fake answer each pass (conftest Fake: fake_tracker, fake_host, gitlab_host; fake_exe) and on the real adapter or CLI in the `real` tests
(runner/test_contracts.py): a field that differs fails loudly with its path. recorded.json: real gh outputs (pruned to the contract, free
text redacted), each with its source and recorded date; the fake side replays them through the real github adapter.
Usage: python -X utf8 kitlib/tests/contracts.py --record   (read-only gh api calls on the kit's own GitHub origin; gh logged in)
Exit codes: 0 recorded · 1 a gh call failed or broke its contract (nothing written) · 2 usage (origin not on GitHub, gh missing)."""
import datetime, json, os, re, shutil, subprocess, sys
import os.path as osp

HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))
RECORDED = osp.join(HERE, 'recorded.json')
S, OS = (str,), (str, None)
CI_WORDS = ('success', 'skipped', 'canceled', 'failed', 'manual', 'scheduled', 'pending', 'running')
# GitLab's raw pipeline / job words (its API docs): head_pipeline.status keeps them, devtools merge branches on them, host.ci_word maps each
GITLAB_CI_WORDS = {'created': 'pending', 'waiting_for_resource': 'pending', 'preparing': 'pending', 'pending': 'pending', 'running': 'running',
                   'success': 'success', 'failed': 'failed', 'canceling': 'canceled', 'canceled': 'canceled', 'skipped': 'skipped', 'manual': 'manual',
                   'scheduled': 'scheduled'}
MR = {'!iid': (int,), 'title': S, '!state': ('opened', 'merged', 'closed', 'locked'), '!source_branch': S, '!target_branch': S, 'sha': OS,
      'merge_commit_sha': OS, 'merged_at': OS, 'created_at': OS, 'updated_at': OS, 'draft': (bool,), 'has_conflicts': (bool,),
      'detailed_merge_status': S, 'merge_when_pipeline_succeeds': (bool,), '!web_url': S, 'head_pipeline': ({'!status': (*GITLAB_CI_WORDS, 'unknown')}, None)}   # unknown: the kit's own, the CI could not be read whole
FILE = {'!new_path': S, 'old_path': S}
COMMIT = {'!id': S, 'committed_date': S}
TASK = {'!id': (str, int), '!name': S, '!status': S, 'url': OS, 'parent': (str, int, None), 'assignees': (list,), 'list': (str, dict, None),
        'subtasks': (list,), 'description': OS, 'tags': (list,)}
PR = {'!number': (int,), '!title': S, '!state': ('open', 'closed'), '!head': {'!ref': S, '!sha': S}, '!base': {'!ref': S, 'sha': S},
      'merged_at': OS, 'merge_commit_sha': OS, '!html_url': S, 'draft': (bool,), 'mergeable': (bool, None), 'mergeable_state': S,
      'user': {'!login': S}, 'body': OS, 'auto_merge': (dict, None), 'created_at': S, 'updated_at': S}
GH_FILE = {'!filename': S, 'previous_filename': S}
CONTRACTS = {   # '<fake kind> <verb>' (conftest Fake) or '<cli> <call shape>' (fake_exe; CLI below)
    'git-host mr.get': MR, 'git-host mr.list': [MR], 'git-host mr.changes': {'!changes': [FILE]}, 'git-host repo.base': COMMIT,
    'git-host repo.commit': COMMIT, 'git-host repo.compare': {'!diffs': [FILE]},
    'ci runs': [{'!id': (int, str), 'sha': OS, '!status': CI_WORDS, 'created_at': OS, 'updated_at': OS}],
    'ci jobs': [{'!id': (int, str), '!name': S, '!status': CI_WORDS, 'finished_at': OS}],
    'tracker view': TASK, 'tracker list': [TASK],
    'gh pulls/<n>': PR, 'gh pulls?': [PR], 'gh pulls/<n>/files': [GH_FILE],
    'gh commits/<ref>': {'!sha': S, '!commit': {'!committer': {'!date': S}}},
    'gh compare/<a>...<b>': {'!merge_base_commit': {'!sha': S}, '!files': [GH_FILE]},
    'gh actions/runs?': {'!workflow_runs': [{'!id': (int,), '!head_sha': S, 'status': OS, 'conclusion': OS, 'created_at': S, 'updated_at': S}]},
    'gh actions/runs/<id>/jobs': {'!jobs': [{'!id': (int,), '!name': S, 'status': OS, 'conclusion': OS, 'completed_at': OS}]},
}
CLI = [('gh', r'^api (-X PATCH )?repos/[^/]+/[^/]+/pulls/\d+(\s|$)', 'gh pulls/<n>'), ('gh', r'^api -X POST repos/[^/]+/[^/]+/pulls(\s|$)', 'gh pulls/<n>'),
       ('gh', r'^api repos/[^/]+/[^/]+/pulls\?', 'gh pulls?'),
       ('glab', r'^api (-X PUT )?projects/[^/]+/merge_requests/\d+(\s|$)', 'git-host mr.get'), ('glab', r'^api projects/[^/]+/merge_requests\?', 'git-host mr.list'),
       ('gh', r'^api repos/[^/]+/[^/]+/pulls/\d+/files', 'gh pulls/<n>/files'), ('gh', r'^api repos/[^/]+/[^/]+/commits/[^/]+$', 'gh commits/<ref>'),
       ('gh', r'^api repos/[^/]+/[^/]+/compare/', 'gh compare/<a>...<b>'), ('gh', r'^api repos/[^/]+/[^/]+/actions/runs\?', 'gh actions/runs?'),
       ('gh', r'^api repos/[^/]+/[^/]+/actions/runs/\d+/jobs', 'gh actions/runs/<id>/jobs')]
REDACT = {'title': '<title>', 'body': '<body>', 'login': '<login>', 'filename': 'dir/file.md', 'previous_filename': 'dir/old.md'}


def diff(spec, v, at):
    """The contract breaks of value v against spec, as '<path>: <problem>' lines ([] = it keeps the contract)."""
    if isinstance(spec, tuple):
        if v is None and None in spec:
            return []
        sub = [s for s in spec if isinstance(s, (dict, list))]
        if sub:
            return diff(sub[0], v, at)
        words = [s for s in spec if isinstance(s, str)]
        if words:
            return [] if v in words else [f'{at}: {v!r} is not one of {"|".join(words)}']
        types = tuple(s for s in spec if isinstance(s, type))
        if isinstance(v, types) and not (isinstance(v, bool) and bool not in types):
            return []
        return [f'{at}: {type(v).__name__} {str(v)[:40]!r}, the contract says {"|".join(t.__name__ for t in types)}{"|None" if None in spec else ""}']
    if isinstance(spec, list):
        if not isinstance(v, list):
            return [f'{at}: {type(v).__name__}, the contract says a list']
        return [p for i, x in enumerate(v) for p in diff(spec[0], x, f'{at}[{i}]')]
    if not isinstance(v, dict):
        return [f'{at}: {type(v).__name__}, the contract says an object']
    out = []
    for k, sub in spec.items():
        key = k.lstrip('!')
        if key in v and k.startswith('!') and v[key] == '':
            out.append(f'{at}.{key}: empty (the real answer fills it)')
        elif key in v:
            out += diff(sub, v[key], f'{at}.{key}')
        elif k.startswith('!'):
            out.append(f'{at}.{key}: missing (the real answer carries it)')
    return out


def check(name, value):
    """Breaks of a fake's or real answer against contract name; None (not found) keeps every contract; no such contract: []."""
    return [] if value is None or name not in CONTRACTS else diff(CONTRACTS[name], value, name)


def cli_contract(exe, args):
    """The contract name of a CLI call (fake_exe), '' when none covers it."""
    call = ' '.join(map(str, args))
    return next((n for e, rx, n in CLI if e == exe and re.search(rx, call)), '')


def prune(spec, v):
    """v cut to the contract's fields (lists: 2 items), free text redacted: what recorded.json keeps."""
    if isinstance(spec, tuple):
        sub = [s for s in spec if isinstance(s, (dict, list))]
        if dict in spec and isinstance(v, dict):
            return {}   # an object the contract does not open: never recorded (names, messages)
        return prune(sub[0], v) if sub and v is not None else v
    if isinstance(spec, list):
        return [prune(spec[0], x) for x in (v or [])[:2]]
    if not isinstance(v, dict):
        return v
    return {k.lstrip('!'): (REDACT[k.lstrip('!')] if k.lstrip('!') in REDACT and isinstance(v[k.lstrip('!')], str) else prune(sub, v[k.lstrip('!')]))
            for k, sub in spec.items() if k.lstrip('!') in v}


def recorded(name=None):
    """recorded.json: {contract: {source, recorded, value}} (or one entry's value)."""
    with open(RECORDED, encoding='utf-8') as fh:
        rec = json.load(fh)
    return rec[name]['value'] if name else rec


def origin_slug(kit=KIT):
    """'owner/repo' of the kit's origin when it is on github.com, else ''."""
    r = subprocess.run(['git', '-C', kit, 'remote', 'get-url', 'origin'], capture_output=True, text=True)
    m = re.search(r'github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$', r.stdout.strip())
    return m.group(1) if m else ''


def gh_get(path):
    """gh api <path> -> parsed JSON (raises on a failed call)."""
    r = subprocess.run([shutil.which('gh') or 'gh', 'api', path], capture_output=True, text=True, encoding='utf-8', timeout=60)
    if r.returncode:
        raise RuntimeError(f'gh api {path}: exit {r.returncode}: {r.stderr.strip()[:200]}')
    return json.loads(r.stdout)


def real_calls(slug):
    """[(contract, path, answer)]: one read-only gh api call per CLI contract on repo slug (its newest closed PR and newest main run)."""
    out, rp = [], f'repos/{slug}'
    prs = gh_get(f'{rp}/pulls?state=closed&per_page=1')
    out.append(('gh pulls?', f'{rp}/pulls?state=closed&per_page=1', prs))
    if prs:
        n = prs[0]['number']
        pr = gh_get(f'{rp}/pulls/{n}')
        out += [('gh pulls/<n>', f'{rp}/pulls/{n}', pr), ('gh pulls/<n>/files', f'{rp}/pulls/{n}/files', gh_get(f'{rp}/pulls/{n}/files'))]
        cmp_path = f"{rp}/compare/{pr['base']['sha']}...{pr['head']['sha']}"
        out.append(('gh compare/<a>...<b>', cmp_path, gh_get(cmp_path)))
    out.append(('gh commits/<ref>', f'{rp}/commits/main', gh_get(f'{rp}/commits/main')))
    runs = gh_get(f'{rp}/actions/runs?branch=main&per_page=1')
    out.append(('gh actions/runs?', f'{rp}/actions/runs?branch=main&per_page=1', runs))
    if runs.get('workflow_runs'):
        rid = runs['workflow_runs'][0]['id']
        out.append(('gh actions/runs/<id>/jobs', f'{rp}/actions/runs/{rid}/jobs', gh_get(f'{rp}/actions/runs/{rid}/jobs')))
    return out


def record(argv=None):
    """--record: every real_calls answer checked, pruned and written to recorded.json with its source and date (any break: none written)."""
    if (argv or sys.argv[1:]) != ['--record']:
        print(__doc__.split('\n')[5])
        return 2
    slug = origin_slug()
    if not slug or not shutil.which('gh'):
        print('contracts.py: the kit origin is not on github.com or gh is missing: nothing recorded')
        return 2
    rec, bad, day = {}, [], datetime.date.today().isoformat()
    for name, path, ans in real_calls(slug):
        bad += check(name, ans)
        val = json.loads(json.dumps(prune(CONTRACTS[name], ans)).replace(slug, 'o/r').replace(slug.split('/')[0], 'owner'))
        rec[name] = {'source': f"gh api {path.replace(slug, '<kit origin>')} (github.com, the kit's own repo)", 'recorded': day, 'value': val}
    for b in bad:
        print(f'CONTRACT {b}')
    if bad:   # a contract-breaking answer would become the fakes' truth: the old file stays
        print(f'contracts.py: {len(bad)} contract break(s): {RECORDED} left unchanged')
        return 1
    with open(RECORDED, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(rec, fh, indent=1, ensure_ascii=False)
        fh.write('\n')
    print(f'contracts.py: {len(rec)} recorded into {RECORDED}')
    return 0


if __name__ == '__main__':
    sys.exit(record())
