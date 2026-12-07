"""harvest.py: compare cases from real .ps1 calls. Reads the kit audit log (<kit>/.state/audit/<day>/calls.jsonl, last --days days), keeps
per entry + verb the distinct call shapes (verb words + flag names) that are read-only or touch only the fixture kit, redacts values and
writes cases.harvest.json: its cases (schema of cases.json) and coverage (per entry verb: calls, shapes, harvested, .py state, cases).
Usage: python -X utf8 kitlib/tests/compare/harvest.py [--audit <dir>] [--days 7] [--max-shapes 6] [--local <kit.local.json>] | --table
Exit codes: 0 written · 2 usage (no audit folder)."""
import collections, glob, json, os, re, runpy, subprocess, sys
import os.path as osp

HERE = osp.dirname(osp.abspath(__file__))
SRC = osp.dirname(osp.dirname(osp.dirname(HERE)))   # the kit: kitlib/tests/compare -> ..
ENTRIES = ('bossy', 'crafty', 'envy', 'phoney', 'pokey')
DROP_FIRST = {'envy': 'localenv', 'phoney': 'phone'}   # the .ps1 logs its old action word first
AREA = {'envy': 'envs', 'phoney': 'envs', 'pokey': 'pokey', 'bossy': 'bossy', 'crafty': 'crafty'}
HELP = {'help', '-h', '--help', '-?', '-help'}
SWITCHES = {'-json', '-read', '-show', '-list', '-brief', '-dryrun', '-stale', '-check', '-quiet', '-all', '-help', '-h', '-sync', '-detail', '-usage', '-mine',
            '-ask', '-force', '-use', '-owner', '-quick', '-local', '-seat', '-wait', '-raw', '-verbose', '-stopped', '-ifdue', '-exclude', '-fixnames'}
FREE_OK = {'-grep'}   # a value with a space stays only after these (a pattern, not words)
# read-only or fixture-only: '<entry> <verb>[ <sub>]' plus flags the call must carry; never tracker, git host, deploy, worktrees, phone, env, dashboard
SAFE = {'crafty dir': (), 'crafty checkpoint': ('-read',), 'crafty stack': (), 'crafty wt list': (), 'crafty wt status': (),
        'crafty runtime status': (),   # never 'gate status': the .ps1 runs 'status' as the gated command
        'bossy learn': ('-show',), 'bossy board show': (), 'bossy board list': (), 'bossy board inbox': (), 'bossy board msgs': (),
        'bossy decide list': (), 'bossy decide show': (), 'bossy decide status': (), 'bossy decide rules': (), 'bossy land status': (),
        'bossy land show': (), 'bossy launch': ('-list',), 'bossy param show': (), 'bossy track show': (), 'bossy track list': (),
        'bossy track status': (),
        'pokey seat status': (), 'pokey seat capacity': (), 'pokey lead-notes show': (),
        'envy envs': (), 'envy status': (), 'envy events': (), 'envy logs': (), 'envy marks': (), 'envy drop': ('-stale', '-dryrun'),
        'envy lanes': ('-dryrun',)}
NEVER_FLAGS = {'-revoke', '-add', '-apply', '-fix', '-autofix', '-kill', '-write', '-text', '-by'}   # writes, or owner words in the value
RISKY = {'crafty tracker', 'crafty host', 'crafty pipes', 'crafty prior', 'crafty check', 'crafty gate', 'crafty local', 'crafty scope', 'bossy deploy', 'bossy supervise',
         'bossy release', 'bossy cleanup', 'pokey api', 'pokey deployed', 'pokey user', 'pokey uilogin', 'envy deploy', 'envy sql', 'envy up',
         'envy down', 'envy restore', 'envy tenant', 'phoney'}   # no case at all, help too (scope: -Mrs or not, it asks the git host)
SECRET_FLAGS = re.compile(r'^-(password|pass|token|secret|apikey|key|cookie|auth)$', re.I)
PERSON_FLAGS = {'-target': 'fx-target', '-as': 'fx-user', '-login': 'fx-user', '-user': 'fx-user'}
SECRET = re.compile(r'\b(glpat-|ghp_|gho_|github_pat_|sk-|xox[bp]-)[\w-]+|\b[A-Za-z0-9+/_=-]{32,}\b')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
URL = re.compile(r'https?://\S+')
TASK_ID = re.compile(r'\b(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{9,13}\b')
ABS = re.compile(r'^@?([A-Za-z]:[\\/]|/[a-z]/|\\\\|~[\\/])')   # drive, Git Bash /d/, UNC, home
INNER_PATH = re.compile(r'([A-Za-z]:[\\/]|\\\\|(?<![\w.])/[a-z]/|~[\\/])[^\s,;"\']*')


def live_kit():
    """The main clone of this worktree (its .state holds the audit log)."""
    r = subprocess.run(['git', '-C', SRC, 'rev-parse', '--git-common-dir'], capture_output=True, text=True)
    return osp.dirname(osp.abspath(osp.join(SRC, r.stdout.strip()))) if r.returncode == 0 else SRC


def org_terms(local):
    """The kit's org terms (every config layer, as pre-push): replaced in every value, never printed."""
    sys.path.insert(0, osp.join(SRC, 'kitlib', 'bossy'))
    try:   # None (fail closed: no file written) when they cannot be read
        from kitbag import org_terms_of
        return [t for t in org_terms_of(local) if len(t) > 2] if osp.isfile(local) else None
    except (Exception, SystemExit):
        return None
    finally:
        sys.path.pop(0)


def tokens(verb, args):
    """argv: verb words, then positionals one each, a flag's value tokens joined (the log joins argv with spaces)."""
    out, state = (verb or '').split(), 'pos'   # pos: positionals · val: after a value flag · more: inside its value
    for t in (args or '').split():
        if t.startswith('-') and len(t) > 1 and not re.match(r'^-\d', t):
            out.append(t)
            state = 'pos' if t.lower() in SWITCHES else 'val'
        elif state == 'more':
            out[-1] += ' ' + t
        else:
            out.append(t)
            state = 'more' if state == 'val' else 'pos'
    return out


def resolve(entry, argv, verbs):
    """argv as the entry takes it: the old action word dropped, the verb spelled as the .py maps it (lead-notes for leadnotes)."""
    if argv and argv[0].lower() == DROP_FIRST.get(entry) and (len(argv) == 1 or argv[1].lower().replace('-', '') in verbs or argv[1] in HELP):
        argv = argv[1:]
    if argv and argv[0].lower().replace('-', '') in verbs:
        argv = [verbs[argv[0].lower().replace('-', '')]] + argv[1:]
    return argv


def redact(argv, kit, terms):
    out, prev = [], ''
    for a in argv:
        if SECRET_FLAGS.match(prev):
            a = '<redacted>'
        elif prev.lower() in PERSON_FLAGS:
            a = PERSON_FLAGS[prev.lower()]
        elif ABS.match(a):
            at, p = ('@', a[1:]) if a.startswith('@') else ('', a)
            p = p.replace('\\', '/')
            same = osp.splitdrive(p)[0] and osp.splitdrive(p)[0].lower() == osp.splitdrive(kit)[0].lower()
            rel = osp.relpath(p, kit).replace('\\', '/') if same else '..'
            a = at + ('{kit}/' + rel if not rel.startswith('..') else '{kit}/fx/' + osp.basename(p.rstrip('/')))
        else:
            a = 'fx text' if ' ' in a and prev.lower() not in FREE_OK else a   # free text (notes, owner words): its shape, not its words
            a = INNER_PATH.sub(lambda m: '{kit}/fx/' + osp.basename(m.group(0).replace('\\', '/').rstrip('/')), a)
            a = TASK_ID.sub('T-1', URL.sub('https://example.invalid/x', EMAIL.sub('user@example.invalid', SECRET.sub('<redacted>', a))))
        for t in terms:
            a = re.sub(re.escape(t), 'fx-org', a, flags=re.I)
        out.append(a)
        prev = a if a.startswith('-') else ''
    return out


def verb_key(entry, argv):
    """'<entry> <verb>[ <sub>]': the sub only when the next token is a word (wt list, board show)."""
    v = argv[0].lower() if argv else ''
    sub = argv[1].lower() if len(argv) > 1 and re.match(r'^[a-z][\w-]*$', argv[1]) else ''
    return f'{entry} {v}', (f'{entry} {v} {sub}' if sub else f'{entry} {v}')


def safe(entry, argv):
    low = [a.lower() for a in argv]
    verb, full = verb_key(entry, argv)
    if set(low) & NEVER_FLAGS or verb in RISKY or entry in RISKY:
        return False
    if low[:1] and low[0] in HELP:
        return True
    if len(low) <= 3 and set(low) & HELP:
        return True
    need = SAFE.get(full, SAFE.get(verb))
    return need is not None and all(f in low for f in need)


def py_verbs(entry):
    """The .py entry's VERBS: {normalized name: name}, {name: 'mapped' | 'pending'} (runpy, not as __main__)."""
    keep = list(sys.path)
    try:
        ns = runpy.run_path(osp.join(SRC, 'skills', entry, entry + '.py'), run_name='harvest_verbs')
        vs = ns.get('VERBS') or {}
    except Exception:
        vs = {}
    finally:
        sys.path[:] = keep
    state = {k: 'pending' if isinstance(t, str) and t.startswith('pending:') else 'mapped' for k, t in vs.items()}
    return {k.lower().replace('-', ''): k for k in vs}, state


def read_calls(audit, days):
    """(script, verb, args, rc) per start event, rc from its end event (same pid, same file)."""
    for f in sorted(glob.glob(osp.join(audit, '*', 'calls.jsonl')))[-days:]:
        open_calls = {}
        with open(f, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not str(d.get('script', '')).endswith('.ps1'):
                    continue
                if d.get('event') == 'start':
                    open_calls[d.get('pid')] = d
                elif d.get('event') == 'end' and d.get('pid') in open_calls:
                    s = open_calls.pop(d.get('pid'))
                    yield s['script'][:-4], s.get('verb') or '', s.get('args') or '', str(d.get('rc'))
        for s in open_calls.values():
            yield s['script'][:-4], s.get('verb') or '', s.get('args') or '', ''


def main(argv):
    opts = dict(zip(argv[::2], argv[1::2]))
    kit = live_kit()
    audit = opts.get('--audit') or osp.join(kit, '.state', 'audit')
    if not osp.isdir(audit) or set(opts) - {'--audit', '--days', '--max-shapes', '--local'}:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    days, cap = int(opts.get('--days', 7)), int(opts.get('--max-shapes', 6))
    terms = org_terms(opts.get('--local') or osp.join(kit, 'skills', 'crafty', 'kit.local.json'))
    if terms is None:
        print('harvest: org terms unavailable (--local <kit.local.json>): nothing written', file=sys.stderr)
        return 2
    maps = {e: py_verbs(e) for e in ENTRIES}
    calls, shapes, seen = collections.Counter(), collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    for entry, verb, args, rc in read_calls(audit, days):
        if entry not in ENTRIES:
            continue
        a = resolve(entry, tokens(verb, args), maps[entry][0])
        vk = verb_key(entry, a)[0]
        calls[vk] += 1
        ra = redact(a, kit, terms)   # shape and case id from redacted words only
        shape = tuple([x.lower() for x in ra[:2] if not x.startswith('-')] + sorted({x.lower() for x in ra if x.startswith('-')}))
        seen[vk][shape] += 1
        if safe(entry, a):
            shapes[(vk, shape)][(tuple(ra), rc)] += 1
    cases, per_verb = [], collections.Counter()
    for (vk, shape), byargs in sorted(shapes.items(), key=lambda kv: -sum(kv[1].values())):
        if per_verb[vk] >= cap:
            continue
        per_verb[vk] += 1
        (args, rc), _ = byargs.most_common(1)[0]
        entry = vk.split()[0]
        cid = 'h-' + re.sub(r'[^\w-]+', '-', ' '.join([entry] + [s for s in shape if not s.startswith('-')][:2] + [str(per_verb[vk])])).strip('-')
        cases.append({'id': cid, 'skill': entry, 'args': list(args), 'area': AREA[entry], 'calls': sum(byargs.values()), 'rc': rc})
    hand = json.load(open(osp.join(HERE, 'cases.json'), encoding='utf-8'))['cases']
    cover = []
    for vk, n in calls.most_common():
        entry, v = vk.split(' ', 1)
        names, state = maps[entry]
        hc = sum(1 for c in hand if c['skill'] == entry and c['args'] and c['args'][0].lower() == v)
        cover.append({'verb': vk, 'calls': n, 'shapes': len(seen[vk]), 'harvested': per_verb[vk],
                      'py': state.get(names.get(v.replace('-', ''), v), 'missing'), 'cases': per_verb[vk] + hc})
    doc = ('Harvested from the audit log by harvest.py (do not edit; rerun it; --table prints coverage). cases: schema of cases.json plus '
           'area, calls (7-day count of the shape) and rc (the recorded exit code); only read-only or fixture-only shapes, values redacted. '
           'coverage: per entry verb its 7-day calls, distinct shapes, harvested cases, .py state (mapped | pending | missing), all cases.')
    line = lambda rows: ',\n'.join('    ' + json.dumps(r, ensure_ascii=False) for r in rows)   # one row a line, as cases.json
    with open(osp.join(HERE, 'cases.harvest.json'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('{\n  "_doc": ' + json.dumps(doc) + ',\n  "cases": [\n' + line(cases) + '\n  ],\n  "coverage": [\n' + line(cover) + '\n  ]\n}\n')
    print(f'harvest: {sum(calls.values())} calls, {len(calls)} verbs, {len(cases)} cases -> cases.harvest.json')
    return 0


def table():
    """The coverage rows of cases.harvest.json as a markdown table (busiest verbs first)."""
    rows = json.load(open(osp.join(HERE, 'cases.harvest.json'), encoding='utf-8')).get('coverage') or []
    print('| entry verb | calls 7d | shapes | harvested | .py | cases |\n|---|---|---|---|---|---|')
    for r in rows:
        print(f"| {r['verb']} | {r['calls']} | {r['shapes']} | {r['harvested']} | {r['py']} | {r['cases']} |")
    return 0


if __name__ == '__main__':
    sys.exit(table() if sys.argv[1:] == ['--table'] else main(sys.argv[1:]))
