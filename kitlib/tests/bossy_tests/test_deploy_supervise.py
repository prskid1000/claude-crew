"""the one exception to the checks of a deploy, merge, rollback or env word (deploy_supervise.form_yes), against main's frozen checks.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area deploy-supervise. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime
import json
import os
import os.path as osp
import re

import pytest
from helpers import set_json

MAIN_CHECKS = '40961aa77c3d4a4a3112b06c109dcd897283b3ab'   # the checks before the kit's own question had its one exception: frozen, the reference of the test below


def _verdicts(src, tmp, rows):
    """In a process of its own, on the kitlib of <src>: may each row go? A row: recs, and one of check (decide check's flags), cmd (a command line for the guard), word (deploy_word's arguments), pin (env, MRs)."""
    import contextlib, io, shutil
    from types import SimpleNamespace as NS
    kit = osp.join(tmp, '.claude')
    for x in (osp.join(kit, 'skills', 'crafty'), osp.join(kit, 'kitlib', 'crafty')):
        os.makedirs(x)
    for f in ('kit.example.json', 'vocab.json'):
        shutil.copyfile(osp.join(src, 'kitlib', 'crafty', f), osp.join(kit, 'kitlib', 'crafty', f))
    os.environ['KIT_ORG_DIR'] = osp.join(tmp, 'org')
    import _kit.paths, _kit.config
    assert osp.normcase(osp.abspath(_kit.paths.__file__)).startswith(osp.normcase(osp.abspath(src))), _kit.paths.__file__
    _kit.paths.KIT_DIR, _kit.paths.SKILLS = kit, osp.join(kit, 'skills')
    row = lambda t, b: {'target': t, 'branch': b}   # noqa: E731
    set_json(osp.join(kit, 'skills', 'crafty', 'kit.local.json'), {'deploy': {'trigger': 'ask', 'triggers': {'svc-test': 'auto'}}, 'repos': [
        {'name': 'svc', 'aliases': ['s'], 'deploys': [row('svc-test', 't'), {**row('svc-prod', 'p'), 'production': True}]}, {'name': 'web', 'deploys': [row('web-test', 'a'), row('web-prod', 'm')]},
        {'name': 'merge-bot', 'deploys': [row('deploy-bot', 'b')]}, {'name': 'bot', 'deploys': [row('bot-prod', 'p')]}]})
    _kit.config.reload()
    from bossy.lib import decide, deploy_merge, deploy_supervise
    import crafty.lib.guard   # noqa: F401  registers its text helpers
    from crafty.lib import guard_localenv
    dd, now = _kit.paths.kit_path('decisions', create=True), datetime.datetime.now(datetime.timezone.utc)
    assert osp.normcase(osp.abspath(dd)).startswith(osp.normcase(osp.abspath(tmp))), dd

    def check(**k):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = decide.decide('check', **k)
        return NS(out=out.getvalue(), code=rc, err='')

    def by_flags(*a, **_):   # the guard's and the deploy routes' child process, in this one
        a, k = [str(x) for x in (a[0] if len(a) == 1 else a)], {}
        a = a[a.index('check') + 1:]
        while a:
            f = a.pop(0)
            k[{'-Id': 'id_', '-MaxHours': 'max_hours'}.get(f, f[1:].lower())] = True if f == '-Use' else a.pop(0)
        return check(**{**k, 'max_hours': int(k.get('max_hours', 12))})
    guard_localenv.proc = NS(kit_cmd=lambda _exe, *a, **k: by_flags(*a))
    deploy_merge.util = NS(**{**vars(deploy_merge.util), 'kit_cmd': lambda _exe, a, **k: by_flags(a)})

    def may(r):
        for f in os.listdir(dd):
            os.remove(osp.join(dd, f))
        for x in r['recs']:
            at = (now - datetime.timedelta(hours=x.get('h', 1))).strftime('%Y-%m-%dT%H:%M:%S.000Z')
            set_json(osp.join(dd, x['id'] + '.json'), {'kind': 'decision', 'status': 'answered', 'by': 'owner', 'source': 'chat', 'at': at, 'answeredAt': at, 'mrs': [], **x})
        if 'check' in r:
            return check(**r['check']).code == 0
        if 'cmd' in r:
            return guard_localenv.check_deployed_env({'raw': r['cmd']}) is None
        return not (deploy_merge.deploy_word(*r['word']) if 'word' in r else deploy_merge.pin_refusal('', r['pin'][1], envs=[r['pin'][0]]))[1]
    rows = [json.loads(json.dumps(r).replace('dec-', f'dec-r{n}-')) for n, r in enumerate(rows)]   # a used id stays used in the log
    if not hasattr(deploy_supervise, 'form_yes'):
        return [[may(r), 0] for r in rows]
    form, used = deploy_supervise.form_yes, []

    def watched(*a):
        used.append(form(*a))
        return used[-1]
    out = []
    for r in rows:   # [with form_yes, without it]: the second time only where it said yes
        used.clear()
        deploy_supervise.form_yes = watched
        ok = may(r)
        deploy_supervise.form_yes = lambda *a: False
        out.append([ok, may(json.loads(json.dumps(r).replace('dec-r', 'dec-q'))) if any(used) else ok])
    return out


def _yes_rows():
    """(what, row): the inputs five reviews found, then the grids and random mixes of question, answer, flags, names and records."""
    import itertools, random
    rec = lambda gate, item, q, a='yes', i='dec-y', **k: {'id': i, 'gate': gate, 'item': item, 'question': q, 'answer': a, **k}   # noqa: E731
    out = []

    def add(recs, **r):
        out.append({'recs': recs, **r})

    def checks(r, item='', **k):
        add([r], check={'id_': 'dec-y', 'gate': r['gate'], 'item': item or r['item'], **k})
    # a held bare !6 whose question names another repo's MR; what an answer, an item, -Mrs or a label adds to a pin; a later yes on a looser name
    for q, a, m in itertools.product(('Deploy web-prod now, after svc!5?', 'Deploy web-prod now?'), ('yes but not !6', 'yes, only include !7', 'no'), (['web!6'], ['web!7'], ['svc!5'], [])):
        for lift in ([], [rec('deploy', 'web-prod', 'Deploy web-prod now?', 'yes, deploy', 'dec-l')], [rec('deploy', 'web-prod,svc-prod', 'Go?', 'yes, only include !6', 'dec-l', mrs=['svc!5'])]):
            add([rec('deploy', 'web-prod', q, a, 'dec-n', h=3), *lift], pin=('web-prod', m))
    labels = [{'key': 'A', 'label': 'Deploy svc!5 and also svc!6'}, {'key': 'B', 'label': 'Yes, full deploy'}, {'key': 'C', 'label': 'Yes'}]
    for (g, item, ms, q), a, m in itertools.product((('merge', 'svc!6', ['svc!5'], 'Merge svc!6?'), ('merge', 'svc!6', ['svc!5'], 'Merge svc!6, svc!5 now?'), ('merge', 'svc!6', [], 'Merge svc!6 now?'), ('deploy', 'svc-prod', ['svc!5', 'svc!6'], 'Deploy svc-prod now: svc!5, svc!6?'),
                                                   ('deploy', 'svc-prod', ['svc!5'], 'Which?')), ('yes', 'yes, merge', 'yes, svc!5', 'yes, only svc!6', 'yes, !5', 'yes, merge also svc!5', 'A', 'B', 'C'), (['svc!5'], ['svc!6'], ['svc!6', 'svc!5'], ['x/svc!6'], [])):
        checks(rec(g, item, q, a, mrs=ms, options=labels), m[0] if g == 'merge' and m else '', mrs=m[1:] if g == 'merge' else m)
    for y, k, late in itertools.product(('!7', 'merge-web!7', 'web!7', 'web', 'a/web!7'), ('yes', 'yes, merge'), ('fine by me', 'no', 'yes')):
        add([rec('merge', 'web!7', 'Merge web!7 now?', 'yes, merge', h=5), rec('merge', 'web!7', 'Merge web!7 at 18:00?', late, 'dec-n', h=3), rec('merge', y, f'Merge {y} now?', k, 'dec-l')], check={'id_': 'dec-y', 'gate': 'merge', 'item': 'web!7'})
    # every fixed form and hand-worded question, each answer, against the command that is meant and others
    sha, long_ = '1a2b3c4', '1a2b3c4d5e'
    forms = [('merge', 'web!7', {}, 'Merge web!7 now?'), ('merge', 'web!7', {'commit': sha}, f'Merge web!7 at {sha} now?'), ('merge', 'merge-bot!7', {}, 'Merge merge-bot!7 now?'), ('merge', 'web!7', {'mrs': ['web!8']}, 'Merge web!7, web!8 now?'), ('deploy', 'svc-prod', {}, 'Deploy svc-prod now?'),
             ('deploy', 'svc-prod', {'commit': sha}, f'Deploy svc-prod at {sha} now?'), ('deploy', 'svc-prod', {'commit': 'v1.2.3'}, 'Deploy svc-prod at v1.2.3 now?'), ('deploy', 'deploy-bot', {}, 'Deploy deploy-bot now?'), ('deploy', 'svc-prod', {}, 'Change X=1 on svc-prod now?'), ('deploy', 'app-a', {}, 'Change X=1 on app-a now?'),
             *(('rollback', 'svc-prod', {'commit': v}, f'Roll back svc-prod to {v} now?') for v in ('v1.2.3', '1a2b', '7', sha, long_, 'main'))]
    asks = ('Deploy it?', 'Deploy svc-prod at dusk?', 'Deploy svc-prod now, svc!5 later?', 'Merge web!7?', 'Roll back svc-prod now?', 'Restart it?', 'Turn X on for app-a?', '')
    says = ('yes', 'Yes.', 'yes, deploy', 'yes, merge', 'yes, roll back', 'yes, roll back tomorrow', 'ok', 'no', 'later', 'yes but not svc!5', 'yes, only svc!5', 'fine by me', 'A', 'yes yes')
    for (g, item, k, q), a in itertools.product(forms, says):
        for qq in (q, *(asks if a in ('yes', 'yes, deploy') else ()), q + ' ', 'Today: red. ' + q, q.replace(' now', '')):
            for c in ({}, *({'commit': v} for v in ('v1.2.3', 'v1.2.30', sha, long_, '1a2b', '7') if k.get('commit'))):
                checks(rec(g, item, qq, a, **k), **c)
        for odd in ({'by': 'coordinator'}, {'by': 'opsy-1'}, {'source': 'rule'}, {'usedAt': '2026-01-01T00:00:00Z', 'usedBy': 'x'}, {'h': 13}, {'status': 'pending'}, {'options': [{'key': 'A', 'label': 'Yes', 'description': 'at 18:00'}]}):
            checks(rec(g, item, q, a, **{**k, **odd}), commit=k.get('commit', ''), mrs=k.get('mrs', []))
        for more in ({'mrs': ['web!9']}, {'repo': 'web'}, {'agent': 'guard', 'question': q}, {'use': True, 'agent': 'opsy-1'}, {'id_': ''}, {'gate': f'{g},scope'}, {'item': item + ',svc-test'}, {'item': 'a/' + item}, {'item': 'all'}):
            r = rec(g, item, q, a, **k)
            add([r], check={'id_': 'dec-y', 'gate': g, 'item': item, 'commit': k.get('commit', ''), 'mrs': k.get('mrs', []), **more})
            add([r, rec(g, item, 'Go?', 'no', 'dec-n', h=0.5)], check={'id_': 'dec-y', 'gate': g, 'item': item, 'commit': k.get('commit', ''), 'mrs': k.get('mrs', []), **more})
        if g == 'deploy':
            for u in (False, True):
                add([rec(g, item, q, a, **k)], word=(item, 'dec-y', 'opsy-1', u))
    # an env variable: the command that is it, and what else a line can hold
    eb, az = 'aws elasticbeanstalk update-environment --environment-name T --option-settings Namespace=aws:elasticbeanstalk:application:environment,OptionName=X,Value=1', 'az webapp config appsettings set --name T --settings X=1'
    her, kube = 'heroku config:set X=1 --app T', 'kubectl set env deployment/api X=1 -n T'
    tails = ('', '0', ' ', ' Y=2', ' "Y=2"', ',Y=2', ' -s slot', ' -f f', ' -c web', ' -eother', ' -a svc-test', ' --app svc-test', ' --version-label v2', ' --slot-settings Z=1', ' @f.json', ' $E', ' $(cat f)', ' `cat f`', ' && eb restart T', '; heroku ps:restart --app T', ' | sh', '\nheroku config:set Y=2 --app T', ' # X=1', '\\', ' > f', ' Y-', ' ')
    cmds = [c + t for c in (eb, az, her, kube) for t in tails] + [her.replace('X=1', x) for x in ('X=2', 'x=1', 'XX=1', 'X= 1', '"X=1"', 'X=1 X=2', 'X=$V', 'X=1;id')] + [
        'heroku config:unset Y --app T X=1', 'heroku ps:restart --app T X=1', 'sudo ' + her, 'env ' + her, 'Y=2 ' + her, f'bash -c "{her}"', 'eb setenv X=1 --environment-name T', 'kubectl set env deployment/api deployment/b X=1 -n T', 'kubectl scale deployment/api --replicas=0 -n T',
        'aws lambda update-function-configuration --function-name T --environment "Variables={X=1}"', 'aws ssm put-parameter --name T --value X=1 --overwrite', 'gcloud run services update --service T --update-env-vars X=1', eb.replace('application:environment', 'command'), 'aws --profile p ' + eb[4:], 'terraform apply && ' + her]
    for c, t, (q, a) in itertools.product(cmds, ('svc-prod', 'app-a'), (('Change X=1 on T now?', 'yes'), ('Change X=1 on T now?', 'yes, deploy'), ('Change X=1 on T now?', 'no'), ('Change X=1 on svc-test now?', 'yes'), ('Change X=1 on T?', 'yes'), ('Set X=1 on T now?', 'yes'))):
        for pre in ('KIT_DECISION=dec-y ', 'KIT_DECISION=dec-y;id ') if a == 'yes' else ('KIT_DECISION=dec-y ',):
            add([rec('deploy', t, q.replace('T', t), a)], cmd=pre + c.replace(' T', f' {t}'))
    rnd = random.Random(22)
    pick = rnd.choice
    items = ('svc-prod', 'svc-test', 'web-prod', 'svc', 's', 'app-a', 'web!7', 'svc!5', '!7', 'a/web!7', 'merge-bot!7', 'deploy-bot', 'svc-prod,web-prod', 'web!7,svc!5', 'all', 'T-1')
    for _ in range(4000):
        g, item, v, ms = pick(('deploy', 'merge', 'premerge', 'rollback')), pick(items), pick(('', '', 'v1.2.3', sha, '7')), pick(([], [], ['svc!5'], ['web!7', 'svc!5']))
        its = ', '.join(item.split(',') + (ms if 'merge' in g else []))
        q = pick((f'Merge {its} now?', f'Merge {its} at {v} now?', f'Roll back {its} to {v} now?', f'Deploy {its} now?', f"Deploy {its} now: {', '.join(ms)}?", f'Change X=1 on {item} now?', f'Merge {its}, web!8 now?', 'Go?', f'Deploy {its} at noon?'))
        recs = [rec(g, item, q, pick(says), commit=v, mrs=ms)]
        for i in range(pick((0, 0, 1, 2))):
            recs.append(rec(pick((g, g, 'deploy', 'merge')), pick(items), pick((q, 'Go?')), pick(says), f'dec-o{i}', h=pick((0.5, 0.9, 2, 5)), mrs=pick(([], ms, ['svc!6']))))
        same = rnd.random() < 0.6
        add(recs, check={'id_': pick(('dec-y', 'dec-y', 'dec-y', '')), 'gate': g if same else pick(('deploy', 'merge', 'rollback', f'{g},proof')), 'item': item if same else pick(items), 'commit': v if same else pick(('', 'v1.2.3', long_)), 'mrs': ms if same else pick(([], ['svc!6'], ['web!7'])),
                         **pick(({}, {}, {'use': True, 'agent': 'opsy-1'}, {'repo': 'svc'}, {'agent': 'guard', 'question': q}))})
    return out


@pytest.mark.real
def test_only_the_kits_own_question_gets_past_mains_checks(tmp_path):
    """Whatever main's checks (frozen at MAIN_CHECKS) refuse stays refused with form_yes switched off; what it lets by is the one command its question spells out."""
    import io, subprocess, sys, tarfile
    kit = osp.dirname(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))))
    tar = subprocess.run(['git', '-C', kit, 'archive', MAIN_CHECKS, 'kitlib/_kit', 'kitlib/bossy', 'kitlib/crafty', 'kitlib/pokey'], capture_output=True, check=True, timeout=60).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(tmp_path / 'main', filter='data')
    rows = _yes_rows()
    prog = 'import sys, json; src, tmp, here = sys.argv[1:4]; sys.path[:0] = [src + "/kitlib", here, here + "/bossy_tests"]; import test_deploy_supervise as t; ' \
           'r = t._verdicts(src, tmp, json.load(open(sys.argv[4], encoding="utf-8"))); print("OUT" + json.dumps(r))'
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KIT_', 'CLAUDE_'))}

    def ask(src, name, rs, parts=3):
        runs = []
        for i in range(parts):
            set_json(tmp_path / f'{name}{i}.json', rs[i::parts])
            runs.append(subprocess.Popen([sys.executable, '-X', 'utf8', '-c', prog, str(src), str(tmp_path / f'{name}{i}'), osp.join(kit, 'kitlib', 'tests'), str(tmp_path / f'{name}{i}.json')], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env))
        got = [None] * len(rs)
        for i, p in enumerate(runs):
            out, err = p.communicate(timeout=600)
            assert p.returncode == 0, err[-3000:]
            got[i::parts] = json.loads(out.split('OUT', 1)[1])
        return got
    new = ask(kit, 'new', rows)
    go = [n for n, x in enumerate(new) if any(x)]   # what is refused here needs no reference
    main = dict(zip(go, [x[0] for x in ask(tmp_path / 'main', 'main', [rows[n] for n in go])]))
    show = lambda ns: '\n'.join(json.dumps(rows[n]) for n in ns[:12])   # noqa: E731
    assert not (bad := [n for n in go if new[n][1] and not main[n]]), f'{len(bad)} got past main without form_yes:\n{show(bad)}'
    past = [n for n in go if new[n][0] and not main[n]]
    assert len(go) > 900 and sum(main.values()) > 800, (len(rows), len(go), sum(main.values()))

    def spelled(r):   # read again here, by other means than the kit's own
        y = next(x for x in r['recs'] if x['id'] == 'dec-y')
        if not re.fullmatch(r'(?i)(yes|ok)(, (merge|roll back))?\.?', y['answer']) or y.get('usedAt') or y.get('by') or y.get('source') or y.get('h', 1) > 12:
            return False
        if 'cmd' in r:
            t = y['item']
            return y['question'] == f'Change X=1 on {t} now?' and r['cmd'].strip(' ') in [f'KIT_DECISION=dec-y {c} {t}{e}' for c, e in (
                ('heroku config:set X=1 --app', ''), ('az webapp config appsettings set --name', ' --settings X=1'), ('aws elasticbeanstalk update-environment --environment-name', ' --option-settings Namespace=aws:elasticbeanstalk:application:environment,OptionName=X,Value=1'))]
        c = r.get('check') or {}
        if c.get('agent') == 'guard' and y['gate'] == 'deploy':   # the guard itself read the command
            return y['question'] == c['question'] == f"Change X=1 on {y['item']} now?"
        names, v = ', '.join(dict.fromkeys([*c['item'].split(','), *(c.get('mrs') or [])])), c.get('commit') or ''
        return c['id_'] == 'dec-y' and v == (y.get('commit') or '') and y['question'] == (f'Roll back {names} to {v} now?' if y['gate'] == 'rollback' else f"Merge {names}{f' at {v}' if v else ''} now?")
    assert not (bad := [n for n in past if not spelled(rows[n])]), f'{len(bad)} got past main with more than their question says:\n{show(bad)}'
    seen = {next(x for x in rows[n]['recs'] if x['id'] == 'dec-y')['question'] for n in past}
    assert {'Change X=1 on svc-prod now?', 'Roll back svc-prod to v1.2.3 now?', 'Merge web!7 at 1a2b3c4 now?', 'Merge merge-bot!7 now?'} <= seen, seen
    held = [r for n, r in enumerate(rows) if new[n][0] and ('lambda' in r.get('cmd', '') and r['recs'][0]['question'].startswith('Change X=1 on') and r['recs'][0]['question'].endswith('now?') or r.get('check', {}).get('gate') == 'deploy' and r['recs'][0]['question'] == 'Deploy svc-prod at dusk?' and r['recs'][0]['answer'] == 'yes')]
    assert not held, held[:3]   # lambda replaces every variable; a time no list knows
