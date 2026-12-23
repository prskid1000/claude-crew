"""kitbag_admin.py: kitty's tools - the install, config and recovery checks of agents/kitty.md steps 1-3, the step 4
scan and releases (token cost: kitbag_cost.py; faults, shape, popups: kitbag_faults.py; both re-exported here).

  python -X utf8 kitlib/bossy/kitbag.py audit setup [--fix] | config [--fill] [--ack-caps] | recover [--fix] | scan [--kit <dir>] [--json <file>]
  python -X utf8 kitlib/bossy/kitbag.py release [--tag] [--publish]        # next SemVer + notes from Conventional Commits
  python -X utf8 kitlib/bossy/kitbag.py rules [--json] | --write   # the effective rule set (kit < org < personal by rule id); --write: rules/org, rules/notes
  python -X utf8 kitlib/bossy/kitbag.py tools [--days 14] [--json] | --write | --deploy   # crew allowlists vs tool use; --write: Character
    blocks + tools lines from the manifest (pre-commit, scaffold); --deploy: the grants filter, MCP lines (post-merge, health)

A kitbag.py plugin: kitbag.py loads it and shares its own names (out, run, git, load_json, key_paths, manifest,
_sub_file).
Sections: L20-56 helpers · L58-167 setup · L169-445 config · L447-655 recover · L658-707 release · L709-801 scan ·
  L803-836 characters · L838-989 tools · L991-1108 org layer
Exit codes: 0 ok · 1 an ACT or ASK finding remains, an unpublished release · 2 usage error.
"""
import datetime, filecmp, glob, json, os, re, shutil, subprocess, sys, time
import os.path as osp
from _kit.config import BIRDS, claude_project_dir

# ---- helpers: example config, child python, the live kit
OWN = KIT_DIR
# (example file or localFiles entry, local file, what it holds): kit.example.json, each of its localFiles, phoney's lanes file (no example)
def _pairs():
    try:
        with open(osp.join(OWN, 'kitlib/crafty/kit.example.json'), encoding='utf-8') as f:
            lf = json.load(f).get('localFiles') or {}
    except (OSError, ValueError):
        lf = {}
    return ([('kitlib/crafty/kit.example.json', 'skills/crafty/kit.local.json', 'org settings (tracker, repos, reports, ...)')]
            + [(f'localFiles:{p}', p, re.split(r'[.:;(]', str((v or {}).get('_readme') or p))[0].strip() if isinstance(v, dict) else p) for p, v in lf.items()]
            + [('localFiles:skills/phoney/swarm.config.json', 'skills/phoney/swarm.config.json', 'Android emulator lanes')])
PAIRS = _pairs()

def example_of(ex_rel):
    """Load kit.example.json (or relative example JSON) returning (parsed, error)."""
    ex, err = load_json(osp.join(OWN, 'kitlib/crafty/kit.example.json'))
    if not ex_rel.startswith('localFiles:'):
        return {k: v for k, v in (ex or {}).items() if k != 'localFiles'}, err
    return ((ex or {}).get('localFiles') or {}).get(ex_rel[len('localFiles:'):]), err
PLACEHOLDER = re.compile(r'<[^>]+>|/path/to|example\.(com|app)|your[- ]', re.I)
def kit_run(script, *a, timeout=120, stdin='', param=''):
    """A kit entry (.py) in a child python."""
    return run([py(), '-X', 'utf8', script, *a], timeout=timeout, stdin=stdin, param=param)

def py():
    return sys.executable or shutil.which('python3') or shutil.which('python')


def report_type(c):
    """reports.type as _kit.config conf().report_type resolves it (env, then the merged config, else markdown; gws on PATH is no default)."""
    return (os.environ.get('KIT_REPORT_TYPE') or cfg_at(c, 'reports.type') or 'markdown').lower()

def host_token_envs(c, hk):
    """The token env var a REST git host reads, as _kit.host.rest: gitHostApi.tokenEnv, else the vendor's default."""
    d = {'bitbucket': 'BITBUCKET_TOKEN', 'azure': 'AZURE_DEVOPS_EXT_PAT', 'gitea': 'GITEA_TOKEN'}.get(hk)
    return [cfg_at(c, 'gitHostApi.tokenEnv') or d] if d else []

# ---- setup: audit setup, the install checks
def cmd_setup(kit, fix):
    """Verify kit hooks, local config, and runtime setup (optionally applying safe fixes)."""
    if not osp.isdir(osp.join(kit, '.git')) and not osp.isfile(osp.join(kit, '.git')):
        out('ACT', 'SETUP-CLONE', kit, 'not a git clone of the kit repo', 'README "Quick start": git clone <kit repo> <workspace>/.claude')
        return
    setup_ps = osp.join(kit, 'kitlib', 'bossy', 'bossy.py')
    need_setup = []
    rc, hp, _ = git(kit, 'config', 'core.hooksPath')
    if hp != '.githooks':
        need_setup.append('core.hooksPath is not .githooks (pre-push gate off)')
    cfg = local_config(kit, 'kit.local.json')   # org < personal < machine: an org-only tracker / git host still gets its CLI check
    rc, ex, _ = git(kit, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude')
    excl = read(ex) if rc == 0 and osp.isfile(ex) else ''
    miss = [p for p in ((cfg or {}).get('localOnly') or []) if f"/{p.replace(chr(92), '/').strip('/')}" not in excl]
    if miss:
        need_setup.append(f'{len(miss)} localOnly path(s) not in .git/info/exclude')
    # lines outside setup's managed block: hiding a tracked file blocks pushes; others are nobody's (localOnly owns the list)
    for ln in re.sub(r'(?s)# >>> kit localOnly.*?# <<< kit localOnly', '', excl).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith('#'):
            continue
        rc, hid, _ = git(kit, 'ls-files', '-c', '-i', f'--exclude={ln}')
        if rc == 0 and hid.strip():
            need_setup.append(f'.git/info/exclude line {ln} hides tracked file(s) {", ".join(hid.split()[:3])} (pre-push refuses them)')
        else:
            out('INFO', 'SETUP-EXCLUDE', ex, f'line {ln} is not in kit.local.json localOnly', 'add it to localOnly, or delete the line')
    for n in ('work', 'cache', 'logs'):
        if not osp.isdir(kit_path(n, kit=kit)):
            need_setup.append(f'runtime folder {n}/ missing')
    pf = kit_path('kit-protect', kit=kit)   # bossy.py setup records the kit origin's main branch protection
    st = [x for x in read(pf).split('\n') if x.strip()] if osp.isfile(pf) else []
    bad = [x for x in st if not re.match(r'^\S+ (ok|set|skip)', x)] if st else ['unchecked']
    if bad:
        need_setup.append('origin main protection: ' + ', '.join(bad))
    if need_setup:
        if fix:
            rc, o, e = kit_run(setup_ps, 'setup', timeout=kit_param('audit.stepTimeoutSec'), param='audit.stepTimeoutSec')
            out('FIX' if rc == 0 else 'ACT', 'SETUP-INSTALL', 'bossy.py setup', '; '.join(need_setup) + ('' if rc == 0 else f' (bossy.py setup failed: {e[:200]})'))
        else:
            out('ACT', 'SETUP-INSTALL', kit, '; '.join(need_setup), f'python -X utf8 {setup_ps} setup')
    for ex_rel, loc_rel, what in PAIRS:
        if not osp.isfile(osp.join(kit, loc_rel)):
            lvl = 'ASK' if loc_rel.endswith('kit.local.json') else 'INFO'
            out(lvl, 'SETUP-CONFIG', loc_rel, f'missing ({what})', 'bossy.py setup -WriteLocal, then fill it (the config step lists the keys)')
    # hooks: scripts exist; sync SessionStart ones run clean, fast, valid JSON or nothing
    sj, err = load_json(osp.join(kit, 'settings.json'))
    if err:
        out('ACT', 'SETUP-HOOKS', 'settings.json', err)
        sj = {}
    for event, blocks in ((sj or {}).get('hooks') or {}).items():
        for b in blocks:
            for h in b.get('hooks', []):
                blob = ' '.join([h.get('command', '')] + list(h.get('args', [])))
                m = re.search(r'\.claude[\\/]([\w./\\-]+\.py)', blob)
                if not m:
                    continue
                rel = m.group(1).replace('\\', '/')
                path = osp.join(kit, rel)
                if not osp.isfile(path):
                    out('ACT', 'SETUP-HOOKS', f'settings.json {event}', f'{rel} does not exist')
                    continue
                if event != 'SessionStart' or h.get('async'):
                    continue
                hargs = list(h.get('args', []))
                extra = next((hargs[i + 1:] for i, x in enumerate(hargs) if x.endswith('.py')), [])   # verb + flags after the script path
                t0 = time.time()
                rc, o, e = kit_run(path, *extra, timeout=int(h.get('timeout', 10)) + 5, stdin='{"source":"startup"}')
                dt = time.time() - t0
                if rc != 0:
                    out('ACT', 'SETUP-HOOK-FAIL', rel, f'SessionStart hook exit {rc}: {(e or o)[:200]}')
                elif o:
                    try:
                        json.loads(o.splitlines()[-1])
                    except ValueError:
                        out('ACT', 'SETUP-HOOK-FAIL', rel, 'SessionStart hook output is not one JSON line (the harness ignores it)')
                if dt > kit_param('audit.hookSlowSec'):
                    out('WARN', 'SETUP-HOOK-SLOW', rel, f'SessionStart hook took {dt:.1f} s (keep synchronous hooks < 2 s; slow work goes async)')
    sl = osp.join(kit, 'settings.local.json')
    if osp.isfile(sl) and load_json(sl)[1]:
        out('ACT', 'SETUP-CONFIG', 'settings.local.json', load_json(sl)[1])
    # CLIs: present and logged in (never log in)
    for exe in ('git', 'node'):
        if not shutil.which(exe):
            out('ACT', 'SETUP-CLI', exe, 'not on PATH (the kit needs it)')
    tt = (os.environ.get('KIT_TRACKER_TYPE') or cfg_at(cfg, 'tracker.type') or 'none').lower()
    # registry: tracker + git-host adapters: _kit/vendors/<vendor>.py headers (CLIs, env vars)
    need = {'clickup': ['clickup'], 'github': ['gh'], 'gitlab': ['glab'], 'jira': [], 'none': []}.get(tt, [])
    # as _kit.host: by name only, no vendor default (unknown: the config step asks for gitHostType)
    hk = cfg_at(cfg, 'gitHostType') or next((k for k, rx in (('github', 'github'), ('bitbucket', 'bitbucket'), ('azure', r'dev\.azure|visualstudio'), ('gitea', 'gitea|forgejo|codeberg'), ('gitlab', 'gitlab')) if re.search(rx, str(cfg_at(cfg, 'gitHost') or ''))), '')
    host_cli = {'github': 'gh', 'gitlab': 'glab'}.get(hk)   # REST hosts need a token, no CLI
    for v in host_token_envs(cfg, hk):
        if not os.environ.get(v):
            out('ASK', 'SETUP-AUTH', v, f'environment variable not set (git host {hk})')
    for exe in sorted(set(need + [host_cli] if host_cli else need)):
        if not shutil.which(exe):
            out('ASK', 'SETUP-CLI', exe, f'not on PATH (tracker.type {tt} / git host need it): install it and log in by hand')
            continue
        auth = {'gh': ['gh', 'auth', 'status'], 'glab': ['glab', 'auth', 'status']}.get(exe)
        if auth:
            rc, o, e = run([shutil.which(exe)] + auth[1:], timeout=kit_param('audit.authTimeoutSec'), param='audit.authTimeoutSec')
            if rc:
                out('ASK', 'SETUP-AUTH', exe, 'not logged in (auth status failed): the owner logs in by hand, never headlessly')
    envs = {'jira': ['JIRA_BASE_URL', 'JIRA_EMAIL', 'JIRA_API_TOKEN'], 'jira-server': ['JIRA_BASE_URL'] + ([] if os.environ.get('JIRA_TOKEN') or (os.environ.get('JIRA_EMAIL') and os.environ.get('JIRA_API_TOKEN')) else ['JIRA_TOKEN']), 'linear': ['LINEAR_API_KEY'], 'azure': ['AZURE_DEVOPS_EXT_PAT'], 'youtrack': ['YOUTRACK_URL', 'YOUTRACK_TOKEN']}
    for v in envs.get(tt, []):
        if not os.environ.get(v):
            out('ASK', 'SETUP-AUTH', v, f'environment variable not set (tracker.type {tt})')
    rt = report_type(cfg)
    if rt == 'gdocs' and not shutil.which('gws'):
        out('ASK', 'SETUP-CLI', 'gws', 'reports.type gdocs needs the gws CLI on PATH, logged in')

# ---- config: audit config, missing org values
def cmd_config(kit, fill, ack=False):
    """Validate local config files against schema, docs, and unused/undocumented keys."""
    doc, documented = config_doc_keys(OWN)
    for ex_rel, loc_rel, what in PAIRS:
        ex, _ = example_of(ex_rel)
        loc, err = load_json(osp.join(kit, loc_rel))
        if err == 'missing':
            if loc_rel.endswith('kit.local.json'):
                out('ASK', 'CONFIG-FILE', loc_rel, f'missing ({what})', 'bossy.py setup -WriteLocal; the lead fills org values')
            continue
        if err:
            out('ACT', 'CONFIG-FILE', loc_rel, err)
            continue
        if not isinstance(loc, dict):
            out('ACT', 'CONFIG-FILE', loc_rel, 'top level must be a JSON object')
            continue
        if not isinstance(ex, dict):   # no example file (swarm.config.json, targets.local.json): its own rules only
            if loc_rel.endswith('swarm.config.json'): swarm_rules(loc)
            elif loc_rel.endswith('targets.local.json'): targets_rules(loc)
            else: out('ACT', 'CONFIG-FILE', loc_rel, 'no example to compare with')
            continue
        regs = set((load_json(osp.join(OWN, PARAMS_JSON))[0] or {}).get('params') or {}) | set(__import__('_kit.steps', fromlist=['registry']).registry(OWN))   # their defaults live there, not in the example
        for p in key_paths(ex):
            if any(p.startswith(m + '.') for m in USER_MAPS):
                continue
            ev, lv = cfg_at(ex, p), cfg_at(loc, p)
            if lv is None:   # unset = the code's default; a copy here would hide a later kit default change
                continue
            if ev is not None and not PLACEHOLDER.search(json.dumps(ev)) and type(ev) is not type(lv) and not (
              isinstance(ev, (int, float)) and isinstance(lv, (int, float)) and not isinstance(lv, bool)):
                out('ACT', 'CONFIG-TYPE', f'{loc_rel} {p}', f'is {type(lv).__name__}, expected {type(ev).__name__} (as in {osp.basename(ex_rel)})')
        for p in key_paths(loc):
            top = p.split('.')[0]
            if cfg_at(ex, p) is None and p not in documented and p not in regs and f'`{p}' not in doc and not any(p.startswith(m + '.') for m in USER_MAPS) \
              and top not in ('default', 'browser', 'keepFreeGB') and not under_documented(p, documented):
                out('WARN', 'CONFIG-UNKNOWN', f'{loc_rel} {p}', 'key not in the example nor skills/crafty/references/configuration.md: a typo, or an undocumented key a script reads?')
        # deploy.triggers: a key = an env, its group (<key>-*) or a repo; one matching nothing never gives the standing word
        tc = local_config(kit, 'kit.local.json') if loc_rel.endswith('kit.local.json') else loc   # triggers and repos of every layer
        rps = [r for r in tc.get('repos') or [] if isinstance(r, dict)]
        envs = {str(d.get('target')) for r in rps for d in r.get('deploys') or [] if isinstance(d, dict) and d.get('target')}
        for tk in ((tc.get('deploy') or {}).get('triggers') or {}) if isinstance(tc.get('deploy'), dict) else ():
            if tk not in {str(r.get('name')) for r in rps} and not any(e == tk or e.startswith(tk + '-') for e in envs):
                out('WARN', 'CONFIG-TRIGGER', f'{loc_rel} deploy.triggers.{tk}', 'matches no repos[].name nor repos[].deploys target (exact or <key>-*): never a standing word')
        if loc_rel.endswith('kit.local.json'):   # what scripts resolve: org < personal < machine (an org-only tracker is no CAPS-LOST)
            eff = local_config(kit, 'kit.local.json')
            eff['orgTerms'] = [t for _, v in config_layers(kit) for t in (v.get('orgTerms') or [])]   # every layer's list: pre-push scans them all
            config_rules(kit, eff)
            caps_rules(kit, eff, ack)
        elif loc_rel.endswith('targets.local.json'):
            targets_rules(loc)
        else:
            swarm_rules(loc)
    # keys the scripts read but nobody documented (both ways)
    reads = script_config_keys(OWN, tracked(OWN))
    for key, where in sorted(reads.items()):
        top = key.split('.')[0]
        if top not in documented and f'`{top}' not in doc:
            out('ACT', 'CONFIG-UNDOC', where, f'script reads kit.local.json "{key}", not documented in skills/crafty/references/configuration.md (nor kit.example.json)')
    legacy_refs(kit, fill)


def legacy_refs(kit, fill):
    """CONFIG-LEGACY: a git-ignored file (*.local.*, localOnly paths) that still calls a deleted entry (old launcher); --fill rewrites it
    per the port map (a backup in the runtime cache). A nested repo (the org layer) is only reported: it commits its own change."""
    sc = plugin('scaffold')
    mp = osp.join(OWN, sc.REF_MAP)
    if not osp.isfile(mp):
        return
    m = json.loads(read(mp))
    rules, pub = sc._ref_rules(OWN, m), set(tracked(kit))
    files = sc.ref_files(kit, m, True)
    nested = {osp.realpath(osp.join(kit, t)) + os.sep for t in {f.split('/')[0] for f in files} if osp.exists(osp.join(kit, t, '.git'))}
    seen = set()
    for rel in files:
        p = osp.join(kit, rel)
        if rel in pub or osp.realpath(p) in seen:   # a linked folder (skills/<x> -> org/skills/<x>): once
            continue
        seen.add(osp.realpath(p))
        raw = read(p, raw=True)
        new, _ = sc.ref_rewrite(OWN, m, rel, raw, rules)
        left = len(sc.ref_legacy(rel, new.replace('\r', ''), rules))
        if new == raw and not left:
            continue
        n = sum(a != b for a, b in zip(raw.split('\n'), new.split('\n')))
        repo = next((r for r in nested if osp.realpath(p).startswith(r)), None)   # also through a link (skills/<x> -> org/skills/<x>)
        if repo:
            out('ACT', 'CONFIG-LEGACY', rel, f'{n} old launcher line(s), {left} unmapped (in the repo {repo.rstrip(os.sep)})',
                f'kitbag.py refs --apply --local --root {repo.rstrip(os.sep)}, then commit and push there; unmapped: rewrite or ref-ok: <why>')
        elif new != raw and fill:
            bak = bak_name(osp.join(kit_path('cache', create=True, kit=kit), osp.basename(rel)))
            shutil.copyfile(p, bak)
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(new)
            out('FIX', 'CONFIG-LEGACY', rel, f'{n} old launcher line(s) rewritten (backup {bak})' + (f'; {left} unmapped left' if left else ''))
        else:
            out('ACT' if new != raw else 'WARN', 'CONFIG-LEGACY', rel, f'{n} old launcher line(s), {left} unmapped',
                'kitbag.py audit config --fill' if new != raw else 'rewrite it, or ref-ok: <why> on the line')

# capabilities: optional features (off in the generic kit) as this config resolves them; a capability the baseline had on and
# the config now resolves off = ACT CAPS-LOST (a kit change switched a feature off here). Baseline: <state>/caps-baseline.json
def _docs_off(c):
    """The docs steps c switches off (steps.docs.*: _kit.steps.off_under)."""
    from _kit.steps import off_under
    return off_under('steps.docs.', cfg=c)


def caps_of(c):
    """Extract configured environment capability toggles from kit config c."""
    le = c.get('localEnv') if isinstance(c.get('localEnv'), dict) else {}
    envs = [e for e in (le.get('envs') or {}).values() if isinstance(e, dict)]
    eng = sorted({str((e.get('db') or {}).get('engine') or (cfg_at(c, 'localEnv.defaults.db.engine') or '')).lower() for e in envs} - {''})
    deps = sorted({deploy_kind(d) for r in c.get('repos') or [] if isinstance(r, dict) for d in (r.get('deploys') or []) if isinstance(d, dict)} - {''})
    v = lambda x, d='off': d if x in (None, '', [], {}) else (','.join(map(str, x)) if isinstance(x, list) else str(x))
    return {'tracker': v(cfg_at(c, 'tracker.type'), 'none'), 'gitHost': v(c.get('gitHostType') or ('set' if c.get('gitHost') else None)),
            'docStore': v(cfg_at(c, 'reports.type'), 'markdown'), 'processGates': v(sorted((cfg_at(c, 'steps.policy.gates') or {}).keys())),
            'deployKinds': v(deps), 'deployTrigger': v(cfg_at(c, 'deploy.trigger'), 'owner'), 'localEnv': v(len(envs) or None),
            'lanes': 'on' if le.get('laneIds') or any(e.get('lane') for e in envs) else 'off', 'dataStore': v(eng),
            'dbMarks': 'on' if set(eng) & {'mysql', 'mariadb'} else 'off',
            'partitions': v(cfg_at(c, 'localEnv.defaults.tenants.model') or next((m for e in envs if (m := (e.get('tenants') or {}).get('model'))), None), 'none'),
            # the tool may be set per repo (repos[].migrations.tool) instead of top level
            'migrations': v(sorted({str(t) for t in [cfg_at(c, 'migrations.tool')] + [cfg_at(r, 'migrations.tool') for r in c.get('repos') or [] if isinstance(r, dict)] if t}) or None, 'none'), 'phones': v(cfg_at(c, 'devices.type'), 'none'),
            'qaLanes': v(sorted((cfg_at(c, 'qa.lanes') or {}).keys())), 'e2e': 'on' if cfg_at(c, 'tests.e2e') else 'off',
            'fallbackRunner': v(cfg_at(c, 'tests.fallbackRunner'), 'none'), 'mavenOffline': v(cfg_at(c, 'build.mavenOffline'), 'False'),
            # adapter contracts (kitlib/crafty/parity.json): a tracker cap switched off in tracker.caps, the stores, the QA result rule
            'trackerCaps': v(sorted(k for k in TRACKER_CAPS if cfg_at(c, f'tracker.caps.{k}') is not False)), 'secretStore': v(cfg_at(c, 'secrets.store'), 'file'),
            'evidenceStore': v(cfg_at(c, 'reports.evidence') if cfg_at(c, 'reports.evidence') not in (None, '', 'report') else {'gdocs': 'drive'}.get(cfg_at(c, 'reports.type'), 'local')), 'newDefect': v(cfg_at(c, 'process.qaResult.newDefect'), 'items'),
            # repos whose merge needs the local loop (repos[].localTest required, the default); the testing docs (process.docs, unset: vocab pair)
            'localLoopRepos': v(sorted(str(r.get('name')) for r in c.get('repos') or [] if isinstance(r, dict) and r.get('name') and str(r.get('localTest') or 'required') == 'required')),
            'testingDocs': v(sorted(str(d.get('key')) for d in (cfg_at(c, 'process.docs') if isinstance(cfg_at(c, 'process.docs'), list) else (load_json(osp.join(OWN, 'kitlib', 'crafty', 'vocab.json'))[0] or {}).get('docs') or []) if isinstance(d, dict) and d.get('key') and d['key'] not in _docs_off(c)))}
TRACKER_CAPS = ('attach', 'checklist', 'commentDelete', 'commentEdit', 'move', 'statuses')

def caps_rules(kit, c, ack=False):
    """Check runtime capability flags against baseline caps-baseline.json."""
    caps, bf = caps_of(c), osp.join(kit, MAP.get('stateDir', '.state'), 'caps-baseline.json')
    out('INFO', 'CAPS', 'kit.local.json', ' · '.join(f'{k}={x}' for k, x in caps.items()))
    base, err = load_json(bf) if osp.isfile(bf) else ({}, 'missing')
    # off now, or a list (gates, deploy kinds, tracker caps) that lost a member
    lost = [f'{k} {b} -> {caps.get(k, "off")}' for k, b in (base if isinstance(base, dict) else {}).items()
            if b not in ('off', 'none', 'False') and (caps.get(k, 'off') in ('off', 'none', 'False')
                                                      or ',' in b and set(b.split(',')) - set(caps.get(k, '').split(',')))]
    for x in lost:
        out('ACT', 'CAPS-LOST', f'kit.local.json {x.split()[0]}', f'on in the baseline, off now ({x}): set it in kit.local.json; switched off on purpose: audit config --ack-caps')
    if err or not lost or ack:   # first run, nothing lost or acknowledged: the baseline follows the config
        os.makedirs(osp.dirname(bf), exist_ok=True)
        with open(bf, 'w', encoding='utf-8') as fh:
            json.dump({k: x for k, x in caps.items()}, fh, indent=1)

# deploy kinds = the registry (adapters.register('deploy-kind', <name>) in kitlib/**/*.py); a row's kind as _kit deploy_kind
def _deploy_kinds():
    ks = []
    for f in sorted(glob.glob(osp.join(OWN, 'kitlib', '**', '*.py'), recursive=True)):
        ks += [k for k in re.findall(r"register\(\s*'deploy-kind',\s*'([\w-]+)'", read(f)) if k not in ks]
    return ks
def deploy_kind(d):
    """A deploys[] row's kind: pokey/lib/deployed.py's one resolver (`ssh: {}` is ssh)."""
    from pokey.lib.deployed import deploy_kind as kind_of
    return kind_of(d)

def config_rules(kit, c):
    """Values a feature in use needs and no default can supply: ASK the lead (key paths only, never values)."""
    dks = _deploy_kinds()
    ssh_fb = cfg_at(local_config(kit, 'kit.local.json'), 'deploy.ssh.key')   # merged layers: the personal one holds it
    if not c.get('gitHostType') and not c.get('gitHost') and not any(isinstance(r, dict) and r.get('checkout') for r in c.get('repos') or []):
        out('ASK', 'CONFIG-NEED', 'kit.local.json gitHostType', 'git host unknown (no gitHostType, gitHost or repos[].checkout origin): gitlab / github / bitbucket / gitea / azure / command')
    tt =(os.environ.get('KIT_TRACKER_TYPE') or cfg_at(c, 'tracker.type') or 'none').lower()
    tn = ((manifest(kit).get('adapters') or {}).get('tracker') or {}).get('names', 'none').split()
    from _kit.tracker import VENDOR_OF   # tracker.init's names: its aliases + one kitlib/_kit/vendors/tracker_<name>.py each
    tn += list(VENDOR_OF) + [osp.basename(f)[8:-3] for f in glob.glob(osp.join(kit, 'kitlib', '_kit', 'vendors', 'tracker_*.py'))]
    if tt not in tn:
        out('ACT', 'CONFIG-VALUE', 'kit.local.json tracker.type', 'not one of ' + ' / '.join(tn))
    if tt in ('github', 'gitlab') and not cfg_at(c, 'tracker.repo'):
        out('ASK', 'CONFIG-NEED', 'kit.local.json tracker.repo', f'tracker.type {tt} needs owner/name or group/project')
    rt = report_type(c)
    if rt == 'gdocs' and not c.get('driveParent'):
        out('ASK', 'CONFIG-NEED', 'kit.local.json driveParent', 'reports.type gdocs needs the Drive folder id for guides and evidence')
    if not c.get('orgTerms'):
        out('ASK', 'CONFIG-NEED', 'kit.local.json orgTerms', 'empty: the pre-push org-term gate checks nothing; the lead lists org, product, host and tenant names')
    for p in c.get('localOnly') or []:
        if not osp.exists(osp.join(kit, p)):
            out('WARN', 'CONFIG-VALUE', f'kit.local.json localOnly {p}', 'path does not exist in the clone (stale entry?)')
    for k in ('reposRoot',):
        if c.get(k) and not osp.isdir(osp.expanduser(str(c[k]))):
            out('ACT', 'CONFIG-VALUE', f'kit.local.json {k}', 'folder does not exist on this machine')
    for i, root in enumerate(c.get('worktreeRoots') or []):
        if root and not osp.isdir(osp.dirname(osp.abspath(osp.expanduser(str(root))))):
            out('ACT', 'CONFIG-VALUE', f'kit.local.json worktreeRoots[{i}]', 'its parent folder does not exist on this machine')
    for i, r in enumerate(c.get('repos') or []):
        w = f'kit.local.json repos[{i}]'
        if not isinstance(r, dict):
            out('ACT', 'CONFIG-TYPE', w, 'must be an object')
            continue
        for k in ('name', 'checkout', 'target'):
            if not r.get(k):
                out('ASK' if k != 'name' else 'ACT', 'CONFIG-NEED', f'{w}.{k}', 'missing')
        if r.get('checkout') and not osp.isdir(osp.expanduser(str(r['checkout']).replace('<workspace>', osp.dirname(kit)))):
            out('ACT', 'CONFIG-VALUE', f'{w}.checkout', 'folder does not exist on this machine')
        for k in ('linkFrom',):
            if r.get(k) and not osp.isdir(osp.expanduser(str(r[k]))):
                out('ACT', 'CONFIG-VALUE', f'{w}.{k}', 'folder does not exist (crafty.py wt new fails)')
        for t, ds in (r.get('linkFromByTarget') or {}).items():
            for d in (ds if isinstance(ds, list) else [ds]):   # a path or a list of dep stores
                if d and not osp.isdir(osp.expanduser(str(d))):
                    out('ACT', 'CONFIG-VALUE', f'{w}.linkFromByTarget.{t}', 'folder does not exist (crafty.py wt new fails)')
                std = f"_deps-{r.get('name')}-{str(t).replace('/', '-')}"   # one name per store (crafty configuration.md "Dependency stores")
                leaf = osp.basename(str(d or '').replace('\\', '/').rstrip('/'))
                if d and leaf != std and not leaf.startswith(std + '-'):
                    out('INFO', 'CONFIG-DEPNAME', f'{w}.linkFromByTarget.{t}', f'store {leaf} is not named {std}[-<product>]: rename it when no run is live (crafty configuration.md "Dependency stores")')
        for j, d in enumerate(r.get('deploys') or []):
            dw = f'{w}.deploys[{j}]'
            if not isinstance(d, dict) or not d.get('target'):
                out('ACT', 'CONFIG-NEED', dw, 'needs a target')
                continue
            kind = deploy_kind(d)
            if not kind:
                out('ASK', 'CONFIG-NEED', dw, f'no way to check it: kind ({" / ".join(dks)}) or its keys (branch + job, awsStack + region, ssh {{...}}, probe, tag, manual, command, laneApk)')
            elif kind not in dks:
                out('ACT', 'CONFIG-VALUE', f'{dw}.kind', f'{kind} is not one of {" / ".join(dks)}')
            if kind == 'ci-job' and not d.get('job'):
                out('ASK', 'CONFIG-NEED', f'{dw}.job', 'branch deploys need the CI job name')
            if kind != 'laneApk' and d.get('production') is None and not cfg_at(c, 'deploy.productionPattern'):
                out('ASK', 'CONFIG-NEED', f'{dw}.production', 'neither deploys[].production nor deploy.productionPattern: the target counts as a test env (set production true / false)')
            if kind == 'command' and not isinstance(d.get('command'), dict):
                out('ASK', 'CONFIG-NEED', f'{dw}.command', 'kind command needs { isDeployed, lastDeploy, isRunning, restart } command lines')
            if d.get('awsStack') and not d.get('region'):
                out('ASK', 'CONFIG-NEED', f'{dw}.region', 'awsStack deploys need the region')
            s = d.get('ssh')
            if isinstance(s, dict):
                sk = s.get('key') or ssh_fb   # ssh.key, else deploy.ssh.key
                for k in ('host', 'key', 'repoDir', 'appDir'):
                    if not (sk if k == 'key' else s.get(k)):
                        out('ASK', 'CONFIG-NEED', f'{dw}.ssh.{k}', 'missing (key: ssh.key or deploy.ssh.key in kit.personal.local.json)' if k == 'key' else 'missing')
                if sk and not osp.isfile(osp.expanduser(str(sk))):
                    out('ACT', 'CONFIG-VALUE', f'{dw}.ssh.key', 'key file not found on this machine')
    le = c.get('localEnv') or {}
    ports = {}
    for env, e in (le.get('envs') or {}).items():
        for s in (e or {}).get('services') or []:
            if s.get('port') and not s.get('external'):   # external infra may be shared
                ports.setdefault(s['port'], []).append(f'{env}/{s.get("name")}')
            if s.get('repo') and not any(s['repo'] in [r.get('name')] + list(r.get('aliases') or []) for r in c.get('repos') or [] if isinstance(r, dict)):
                out('ACT', 'CONFIG-VALUE', f'kit.local.json localEnv.envs.{env} service {s.get("name")}', 'repo is not a repos[] name or alias')
    for p, who in ports.items():
        if len(who) > 1:
            out('ACT', 'CONFIG-VALUE', f'kit.local.json localEnv port {p}', f'used by {len(who)} services (ports must be unique across envs)')

def targets_rules(t):
    """Audit targets configuration rows for missing URLs, auth fields, or duplicate aliases."""
    tg = t.get('targets') or {}
    if not tg:
        out('ASK', 'CONFIG-NEED', 'targets.local.json targets', 'no test environment defined')
    if t.get('default') and t['default'] not in tg:
        out('ACT', 'CONFIG-VALUE', 'targets.local.json default', 'names no entry of targets')
    birds = {str(b).lower() for b in cfg_at(resolve_config(config_layers(KIT_DIR)), 'pool.names') or BIRDS}
    for n, v in tg.items():
        # a local env lane entry <base>-<bird> / <base><k>: URLs on its lane's ports and the base's logins (pokey.py Resolve-PokeyTarget)
        lb = (lambda m: m if m and m.group(2) in birds else None)(re.match(r'^(.+)-([a-z]+)$', n)) or re.match(r'^(.+?)(\d+)$', n)
        if lb and not (v or {}).get('web') and not (v or {}).get('api') and ((tg.get(lb.group(1)) or {}).get('web') or (tg.get(lb.group(1)) or {}).get('api')):
            continue
        # registry: targets.local.json target fields (kit.example.json localFiles)
        if not (v or {}).get('web') and not (v or {}).get('api'):
            out('ASK', 'CONFIG-NEED', f'targets.local.json targets.{n}', 'needs web and/or api base URL')
        if not (v or {}).get('users'):
            out('ASK', 'CONFIG-NEED', f'targets.local.json targets.{n}.users', 'no test login (the lead supplies it; it stays in this file only)')
        a = ((v or {}).get('auth') or {}).get('type')
        if a and a not in ('login', 'token', 'basic', 'none'):
            out('ACT', 'CONFIG-VALUE', f'targets.local.json targets.{n}.auth.type', 'not one of login / token / basic / none')

def swarm_rules(s):
    """Validate swarm device/emulator lane configuration."""
    if not s.get('lanes'):
        out('ASK', 'CONFIG-NEED', 'swarm.config.json lanes', 'no emulator lane defined')
    for k in ('package', 'appDir'):
        if not cfg_at(s, f'app.{k}'):
            out('ASK', 'CONFIG-NEED', f'swarm.config.json app.{k}', 'missing')
    if cfg_at(s, 'app.appDir') and not osp.isdir(osp.expanduser(str(cfg_at(s, 'app.appDir')))):
        out('ACT', 'CONFIG-VALUE', 'swarm.config.json app.appDir', 'folder does not exist on this machine')

# ---- recover: audit recover, stopped work and leftovers
def content_landed(kit, tip):
    """orphans.content_landed (one rule for supervise and audit recover); False when bossy.lib does not load."""
    try:
        from bossy.lib import orphans
        return orphans.content_landed(kit, tip)
    except Exception:
        return False


def drop_landed(kit, br, on_origin, fix, path=''):
    """A kit branch whose work is on origin/main: --fix drops its worktree, local and origin branch (and wip/ copy) and its
    .state/orphans record; else one ACT line with the commands."""
    cmds = ([f'python -X utf8 {osp.join(kit, "kitlib", "crafty", "crafty.py")} wt remove -Dir {path}'] if path else []) + [f'git -C {kit} branch -D {br}']
    cmds += [f'git -C {kit} push origin --delete {" ".join(on_origin)}'] if on_origin else []
    fix = fix and (f'wip/{br}' not in on_origin or content_landed(kit, f'origin/wip/{br}'))   # a rescue copy holds its own work: landed too, or listed only
    if not fix:
        out('ACT', 'RECOVER-LANDED', path or br, f'kit branch {br}: its work is on origin/main under other commits (cherry-picked or squashed)', '; '.join(cmds))
        return
    if path:
        rc, _, e = kit_run(osp.join(kit, 'kitlib', 'crafty', 'crafty.py'), 'wt', 'remove', '-Dir', path)
        if rc:
            out('ACT', 'RECOVER-LANDED', path, f'kit branch {br} landed, worktree remove failed: {e[:120]}', '; '.join(cmds))
            return
    git(kit, 'branch', '-D', br)   # gone already (wt remove deleted it): no harm
    rc = git(kit, 'push', '-q', 'origin', '--delete', *on_origin, timeout=kit_param('audit.stepTimeoutSec'), param='audit.stepTimeoutSec')[0] if on_origin else 0
    od = kit_path('orphans', kit=kit)
    for f in [osp.join(od, x) for x in (os.listdir(od) if osp.isdir(od) else []) if x.endswith('.json')]:
        if (load_json(f)[0] or {}).get('branch') == br:
            os.remove(f)
    out('FIX' if not rc else 'ACT', 'RECOVER-LANDED', path or br, f'kit branch {br} dropped: its work is on origin/main' + ('' if not rc else f'; origin delete refused: {cmds[-1]}'))


def cmd_recover(kit, fix):
    """Audit/recover git worktrees, branches, and runtime state in kit checkout."""
    rc, _, _ = git(kit, 'fetch', '--quiet', '--prune', timeout=kit_param('audit.stepTimeoutSec'), param='audit.stepTimeoutSec')
    if rc:
        out('WARN', 'RECOVER-GIT', kit, 'git fetch failed: ahead/behind and merged checks use the last fetched state')
    rc, st, _ = git(kit, 'status', '--porcelain=v1', '--branch')
    lines = st.splitlines()
    head = lines[0] if lines else ''
    dirty = [l[3:] for l in lines[1:]]
    if fix:   # a stray copy in the kit root (state todo before 6caa2f58): untracked and identical to the kitty work-dir file of its name -> removed
        wd = osp.join(kit, '.runtime', 'work', 'agents', 'kitty')
        for l in [l for l in lines[1:] if l.startswith('?? ') and '/' not in l[3:].strip('"')]:
            a, b = osp.join(kit, l[3:].strip('"')), osp.join(wd, l[3:].strip('"'))
            if osp.isfile(a) and osp.isfile(b) and filecmp.cmp(a, b, shallow=False):
                os.remove(a)
                dirty.remove(l[3:])
                out('FIX', 'RECOVER-STRAY', a, 'untracked copy of the kitty work-dir file removed')
    if dirty:
        out('ACT', 'RECOVER-DIRTY', kit, f'{len(dirty)} uncommitted change(s) in the live clone: {", ".join(dirty[:6])}',
         'kit change -> commit + push it from a worktree; org-only path -> kit.local.json localOnly; leftover -> ask the lead')
    for m in re.finditer(r'(behind|ahead) (\d+)', head):
        out('WARN', 'RECOVER-UPSTREAM', kit, f'{m.group(2)} commit(s) {m.group(1)} upstream ({head[3:]})',
         'behind: git pull --rebase once no agents run; ahead: push')
    # worktrees of the kit repo
    rc, wl, _ = git(kit, 'worktree', 'list', '--porcelain')
    wts, cur = [], {}
    for l in wl.splitlines() + ['']:
        if not l.strip():
            if cur:
                wts.append(cur)
            cur = {}
        else:
            k, _, v = l.partition(' ')
            cur[k] = v or True
    prunable = [w for w in wts if 'prunable' in w]
    if prunable:
        if fix:
            git(kit, 'worktree', 'prune')
            out('FIX', 'RECOVER-WORKTREE', kit, f'pruned {len(prunable)} kit worktree record(s) whose folder is gone')
        else:
            out('ACT', 'RECOVER-WORKTREE', kit, f'{len(prunable)} kit worktree record(s) point at missing folders', f'git -C {kit} worktree prune')
    main = osp.normcase(osp.abspath(kit))
    in_wt = set()
    rc_h, hs, _ = git(kit, 'ls-remote', '--heads', 'origin', timeout=kit_param('audit.probeTimeoutSec'), param='audit.probeTimeoutSec')   # one remote call for every branch, not one each
    heads = {l.split('refs/heads/', 1)[1] for l in hs.splitlines() if 'refs/heads/' in l} if rc_h == 0 else None
    try:   # boarded on the land train: its conductor owns them
        from bossy.lib import land_train as land_admin
        busy, drop_fix = set(land_admin.land_busy()[1]) | {land_admin.TRAIN_BRANCH}, fix
    except Exception:
        busy, drop_fix = set(), False   # the train unknown: landed branches listed, never dropped
    idle_of = lambda ref: (time.time() - int(git(kit, 'log', '-1', '--format=%ct', ref)[1].strip() or 0)) / 3600   # hours since its last commit
    idle_max = kit_param('audit.idleHours')   # a worktree or branch quieter than this is finished, never in use
    for w in wts:
        path = w.get('worktree', '')
        br = str(w.get('branch', '')).replace('refs/heads/', '')
        if not path or osp.normcase(osp.abspath(path)) == main or 'prunable' in w:
            continue
        in_wt.add(br)
        rc_s, wd, e_s = git(path, 'status', '--porcelain')
        if rc_s:   # timed out or failed: unread is never clean (a clean one may be removed); the next worktree still runs
            out('WARN', 'RECOVER-HALF', path, f'kit branch {br or "(detached)"}: git status {e_s[:80] or f"exit {rc_s}"}, left unchecked', f'git -C {path} status')
            continue
        tip = br or str(w.get('HEAD', ''))   # a detached worktree: its own HEAD commit, never the main clone's
        rc_m, _, _ = git(kit, 'merge-base', '--is-ancestor', tip, 'origin/main') if tip else (1, '', '')
        _, ahead, _ = git(kit, 'rev-list', '--count', f'origin/main..{tip}') if tip else (0, '?', '')
        remote = ('push state unknown' if heads is None else 'pushed' if br in heads else f'pushed as wip/{br} only' if br and f'wip/{br}' in heads
                  else 'NOT pushed')   # exact names: ls-remote <br> also tail-matched wip/<br>, so a checkpoint read as pushed
        idle_h = (time.time() - max((osp.getmtime(osp.join(path, f)) for f in os.listdir(path)), default=0)) / 3600 if osp.isdir(path) else 99
        if rc_m == 0 and not wd.strip():
            if fix and idle_h > idle_max:
                rc, _, e = kit_run(osp.join(kit, 'kitlib', 'crafty', 'crafty.py'), 'wt', 'remove', '-Dir', path)   # unlinks junctions first, deletes the merged branch
                out('FIX' if rc == 0 else 'ACT', 'RECOVER-WORKTREE', path, f'kit worktree of finished branch {br} removed' + ('' if rc == 0 else f' failed: {e[:120]}'))
            elif idle_h > idle_max:
                out('ACT', 'RECOVER-WORKTREE', path, f'kit branch {br} has nothing beyond origin/main (merged or never used) and the worktree is clean (idle {idle_h:.0f} h)', f'python -X utf8 {osp.join(kit, "kitlib", "crafty", "crafty.py")} wt remove -Dir {path}')
            else:
                out('INFO', 'RECOVER-WORKTREE', path, f'kit branch {br} has nothing new for origin/main, but the worktree was touched {idle_h * 60:.0f} min ago (in use?): leave it')
        elif br and br not in busy and not wd.strip() and idle_h > idle_max and content_landed(kit, tip):
            drop_landed(kit, br, [x for x in (br, f'wip/{br}') if x in (heads or ())], drop_fix, path)
        else:
            out('WARN', 'RECOVER-HALF', path, f'kit branch {br or "(detached)"}: {ahead} commit(s) not on origin/main, '
             f'{len(wd.splitlines())} uncommitted, {remote}, idle {idle_h:.0f} h',
             'in use by another agent? ask the lead; finished -> push the branch and merge it; abandoned -> list it for the lead')
    # local kit branches without a worktree
    rc, bl, _ = git(kit, 'for-each-ref', '--format=%(refname:short)', 'refs/heads')
    _, curb, _ = git(kit, 'rev-parse', '--abbrev-ref', 'HEAD')
    for br in bl.splitlines():
        if br in ('main', 'master', curb) or br in in_wt:
            continue
        rc_m, _, _ = git(kit, 'merge-base', '--is-ancestor', br, 'origin/main')
        if rc_m == 0:
            if fix:
                rc, _, _ = git(kit, 'branch', '-d', br)
                out('FIX' if rc == 0 else 'ACT', 'RECOVER-BRANCH', br, 'merged kit branch deleted' if rc == 0 else 'merged, but git branch -d refused')
            else:
                out('ACT', 'RECOVER-BRANCH', br, 'local kit branch already merged into origin/main', f'git -C {kit} branch -d {br}')
        elif br not in busy and idle_of(br) > idle_max and content_landed(kit, br):
            drop_landed(kit, br, [x for x in (br, f'wip/{br}') if x in (heads or ())], drop_fix)
        else:
            _, n, _ = git(kit, 'rev-list', '--count', f'origin/main..{br}')
            out('WARN', 'RECOVER-HALF', br, f'local kit branch with {n} commit(s) not on origin/main and no worktree', 'merge it, or list it for the lead (never delete unmerged work)')
    # origin kit/* branches no local branch holds (an orphan record's): landed work only; the rest stays with orphans (supervise)
    rc_o, ob, _ = git(kit, 'for-each-ref', '--format=%(refname:short) %(authoremail)', 'refs/remotes/origin/kit/')
    local, me = set(bl.splitlines()), git(kit, 'config', 'user.email')[1].strip()
    for rb, ra in (x.partition(' ')[::2] for x in (ob.splitlines() if not rc_o and heads is not None else [])):
        br = rb[len('origin/'):]
        if br in local or br in busy or br not in heads or not me or ra.strip('<>').lower() != me.lower() or idle_of(rb) <= idle_max or not content_landed(kit, rb):   # a shared origin: only this person's
            continue
        drop_landed(kit, br, [x for x in (br, f'wip/{br}') if x in heads], drop_fix)
    # tracked files that must stay local
    rc, ig, _ = git(kit, 'ls-files', '-ci', '--exclude-standard')
    cfg = local_config(kit, 'kit.local.json')
    lo = [p.replace('\\', '/').strip('/') for p in ((cfg or {}).get('localOnly') or [])]
    bad = sorted(set([f for f in ig.splitlines() if f] + [f for f in tracked(kit) if '.local.' in osp.basename(f) or any(f == p or f.startswith(p + '/') for p in lo)]))
    for f in bad:
        out('ACT', 'RECOVER-TRACKED-LOCAL', f, 'tracked although git-ignored / local-only (it is published on push)',
         f'git -C {kit} rm --cached -- {f} in a kit commit (the lead confirms; the file stays on disk)')
    # launch records, board entries, product worktrees, runtime size
    ld = kit_path('launches', kit=kit)
    for f in sorted(x for x in os.listdir(ld) if x.endswith('.json') and not x.startswith('args-')) if osp.isdir(ld) else []:   # args-*.json: a workflow's inputs; *.resume.md: briefs
        r, err = load_json(osp.join(ld, f))
        if err or not isinstance(r, dict):
            out('ACT', 'RECOVER-LAUNCH', f, f'unreadable launch record ({err})', 'delete it')
        elif not r.get('completed'):
            age = (time.time() - osp.getmtime(osp.join(ld, f))) / 3600
            out('WARN', 'RECOVER-LAUNCH', r.get('runId', f), f'workflow launch with no completion, {age:.0f} h old ({osp.basename(str(r.get("script", "")))})',
             'still running in a live session? leave it; dead -> resume (bossy E3) or bossy.py launch -Done -RunId <id>')
    bd, stale_h = kit_path('board', kit=kit), kit_param('audit.boardStaleHours')
    for f in sorted(x for x in os.listdir(bd) if x.endswith('.json')) if osp.isdir(bd) else []:   # entries only: .json.cx context sidecars sit beside them
        p = osp.join(bd, f)
        e, err = load_json(p)
        if err or not isinstance(e, dict):
            continue
        try:
            beat = datetime.datetime.fromisoformat(re.sub(r'(\.\d{6})\d+', r'\1', str(e.get('beat'))))
            age_h = (datetime.datetime.now(beat.tzinfo) - beat).total_seconds() / 3600
        except ValueError:
            age_h = 99
        if e.get('status') != 'left' and age_h > 20 / 60:
            if fix and age_h > stale_h:
                e['status'] = 'left'
                e['leftBy'] = f'kitbag audit recover (no heartbeat > {stale_h:g} h)'
                with open(p, 'w', encoding='utf-8') as fh:
                    json.dump(e, fh, indent=2)
                out('FIX', 'RECOVER-BOARD', f, f'stale board entry {e.get("agent")} ({e.get("run")}) marked left ({age_h:.0f} h without a heartbeat)')
            else:
                out('WARN', 'RECOVER-BOARD', f, f'board entry {e.get("agent")} ({e.get("run")}) has no heartbeat for {age_h:.1f} h',
                 f"the server's sweep closes finished workflow agents; > {stale_h:g} h: kitbag.py audit recover --fix marks it left")
    for root in (cfg or {}).get('worktreeRoots') or []:
        root = osp.expanduser(str(root))
        for d in sorted(os.listdir(root)) if osp.isdir(root) else []:
            gp = osp.join(root, d, '.git')
            if osp.isfile(gp):
                gd = read(gp).replace('gitdir:', '').strip()
                if not osp.isdir(gd):
                    out('ACT', 'RECOVER-ORPHAN', osp.join(root, d), 'worktree folder whose repo record is gone (git cannot see or clean it)',
                     'check it holds nothing unpushed, then the lead deletes the folder; run git worktree prune in its repo')
    cl = osp.join(kit, 'kitlib', 'bossy', 'bossy.py')
    rc, o, e = kit_run(cl, 'cleanup', *(['-Quiet'] if fix else ['-DryRun']), timeout=kit_param('audit.cleanupTimeoutSec'), param='audit.cleanupTimeoutSec')   # without the verb: usage, exit 2
    if rc == 124:
        out('WARN', 'RECOVER-CLEANUP', 'bossy.py cleanup', f'did not finish within {kit_param("audit.cleanupTimeoutSec")} s (git host lookups for many branches?): run it by hand with -DryRun')
    elif rc != 0:
        out('ACT', 'RECOVER-CLEANUP', 'bossy.py cleanup', f'exit {rc}: {(e or o)[:200]}')
    elif o and not fix:
        out('INFO', 'RECOVER-CLEANUP', 'bossy.py cleanup -DryRun', f'{len(o.splitlines())} line(s) of clutter it would remove (--fix runs it; safe: it skips anything in use)')
    elif fix:
        out('FIX', 'RECOVER-CLEANUP', 'bossy.py cleanup', 'ran (bossy.py audit -Since 1h shows what it freed)')
    rt = kit_path('runtime', kit=kit)
    size = 0
    for d, _, fs in os.walk(rt):   # walk-ok: audit recover sizes the whole runtime once, on request
        for f in fs:
            try:
                size += osp.getsize(osp.join(d, f))
            except OSError:
                pass
    if size > kit_param('audit.runtimeMaxGB') * 1024 ** 3:
        out('WARN', 'RECOVER-RUNTIME', rt, f'runtime holds {size / 1024 ** 3:.1f} GB', 'find the folder that grows; add a prune rule to bossy.py cleanup')


# ---- release: next SemVer + notes from Conventional Commits
def cmd_release(a):
    """Next vX.Y.Z + notes (breaking + Migration lines, features, fixes, retired lessons) from Conventional Commits since the last
    tag; prints only. --tag: annotated tag with the notes; --publish: also a GitHub release (gh, never logs in)."""
    kit = KIT_DIR
    last = git(kit, 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*')[1]
    rng = f'{last}..HEAD' if last else 'HEAD'
    log = git(kit, 'log', rng, '--no-merges', '--format=%h%x1f%s%x1f%b%x1e')[1]
    major, minor, patch = (int(x) for x in re.findall(r'\d+', last)[:3]) if last else (0, 0, 0)
    groups = {'Breaking (migration notes)': [], 'Features': [], 'Fixes': [], 'Other': []}
    bump = 0
    for c in [x for x in log.split('\x1e') if x.strip()]:
        h, s, b = (c.strip('\n').split('\x1f') + ['', ''])[:3]
        m = re.match(r'^(\w+)(?:\([^)]*\))?(!)?:\s*(.+)$', s)
        if m and (m.group(2) or 'BREAKING CHANGE' in b):
            bump = 3
            mig = [l.strip() for l in b.split('\n') if re.match(r'\s*(Migration|BREAKING CHANGE):', l)]
            groups['Breaking (migration notes)'].append(f'- {s} ({h})' + ''.join(f'\n  {x}' for x in mig))
        else:
            g = 'Features' if m and m.group(1) == 'feat' else 'Fixes' if m and m.group(1) in ('fix', 'perf') else 'Other'
            bump = max(bump, 2 if g == 'Features' else 1)
            groups[g].append(f'- {s if g == "Other" else m.group(3)} ({h})')
    if not bump:
        print(f'kitbag release: nothing since {last or "the first commit"}')
        return 0
    ver = f'v{major + 1}.0.0' if bump == 3 else f'v{major}.{minor + 1}.0' if bump == 2 else f'v{major}.{minor}.{patch + 1}'
    retired = [f'- {osp.basename(l)[:-3]}' for l in git(kit, 'log', rng, '--diff-filter=D', '--name-only', '--format=', '--', 'notes')[1].split('\n') if l.endswith('.md')]
    notes = [f'# {ver} ({datetime.date.today().isoformat()})', '']
    for g, items in groups.items():
        if items:
            notes += [f'## {g}', *items, '']
    if retired:
        notes += ['## Retired notes (kitbag.py note list --retired)', *[f'- {x[2:]}' for x in retired[:200]], '']
    text = '\n'.join(notes)
    print(text)
    if '--tag' in a or '--publish' in a:
        nf = osp.join(kit_path('cache', create=True, kit=kit), f'release-{ver}.md')
        with open(nf, 'w', encoding='utf-8') as fh:
            fh.write(text)
        rc, _, err = git(kit, 'tag', '-a', ver, '-F', nf)
        print(f'tag {ver}: ' + (f'created (push it: git push origin {ver})' if not rc else err))
        if '--publish' in a and not rc:
            gh = shutil.which('gh')
            if not gh:
                print('kitbag release: gh not on PATH: the GitHub release was not published')
                return 1
            rc, o, err = run([gh, 'release', 'create', ver, '-F', nf, '--title', ver], cwd=kit)
            print(o or err)
            return rc
    return 0

# ---- scan: consistency and script pitfall candidates for agents/kitty.md step 4 (the agent proves each; moved from kitbag.py)
def config_doc_keys(kit):
    """Parse documented dotted config keys from configuration.md."""
    doc = section(read(osp.join(kit, CONF_DOC)), 'Configuration') or ''
    keys = set(re.findall(r'`([A-Za-z][\w]*(?:\.[\w]+)*)', doc))
    for row in doc.split('\n'):   # sub-keys named in a row's Meaning cell -> tracker.statuses
        cells = row.split('|')
        if len(cells) > 3:
            heads = re.findall(r'`([A-Za-z][\w.]*)', cells[1])
            for w in re.findall(r'\b([A-Za-z]\w*)', '|'.join(cells[2:])):   # backticked or plain (heartbeatMinutes (15))
                keys.update(f'{h}.{w}' for h in heads)
    head = ''
    for row in (read(osp.join(kit, 'skills/crafty/references/settings-keys.md')) or '').split('\n'):   # the index's rows: every key + each group's text
        head = row[3:].strip() if row.startswith('## ') else head
        keys.update(re.findall(r'^\| `([^`]+)`', row) or ([f'{head}.{w}' for w in re.findall(r'\b([A-Za-z]\w*)', row)] if head and not row.startswith('|') else []))
        if head and not row.startswith('|'):
            keys.update(re.findall(r'`([A-Za-z][\w]*(?:\.[\w]+)*)', row))   # a key a group's text names (protectedBranchesMode)
    return doc, keys

def under_documented(p, documented):
    """p sits in a documented map (budget.defaults.<tool>, gpu.exclusive.<kind>): its names are the user's."""
    return any('.'.join(p.split('.')[:i]) in documented for i in range(2, p.count('.') + 1))

def script_config_keys(kit, files):
    """Top-level kit.local.json keys the scripts read (CFG.get / CFG[...])."""
    keys = {}
    pats = [re.compile(r"""(?<!\w)CFG\.get\(\s*['"](\w+)"""), re.compile(r"""(?<!\w)CFG\[['"](\w+)""")]
    for f in files:
        if not f.endswith('.py') or f.endswith('kitbag.py') or f.startswith('kitlib/tests/'):   # tests read made-up keys
            continue
        text = read(osp.join(kit, f))
        hm = re.search(r"^# Usage: (\w+)\.py runs it in its own namespace \(_part\('", text, re.M)   # a part (video_detect.py): its host's CFG
        hp = f'{osp.dirname(f)}/{hm.group(1)}.py'.lstrip('/') if hm else ''
        bind = read(osp.join(kit, hp)) if hp in files else text
        # CFG bound to one section (CFG = ....get('media') or CFG = media_config()): its reads are that section's sub-keys
        root = re.search(r"""^CFG\s*=.*\.get\(\s*['"](\w+)['"]\s*\)""", bind, re.M)
        sec = None if root else re.search(r'^CFG\s*=\s*([a-z]\w*?)_config\(', bind, re.M)
        root = sec if sec and re.search(r"""\.get\(\s*['"]""" + sec.group(1) + r"""['"]""", bind) else root   # x_config() reading .get('x')
        for ln, line in enumerate(text.split('\n'), 1):
            for rx in pats:
                for m in rx.finditer(line):
                    keys.setdefault(f'{root.group(1)}.{m.group(1)}' if root else m.group(1), f'{f}:{ln}')
    return keys

def cmd_scan(kit):
    """Scan all tracked kit files to cross-check config readers against kit.example.json and docs."""
    files = tracked(kit) or []
    k = load(kit)
    terms = list(dict.fromkeys(t for _, v in config_layers(kit) for t in (v.get('orgTerms') or []))) or None   # every layer's, as pre-push
    for code, where, problem in lint(k, graph(k), terms):
        out('ACT', ('GENERIC-' if code == 'ORG-TERM' else 'LINT-') + code, where, problem)
    texts = {f: read(osp.join(kit, f)) for f in files}
    sx = plugin('sections')
    for f in sx.sec_files(files):
        for ln, nm, n in sx.sec_sizes(f, texts[f]):
            out('WARN', 'SECTION-BIG', f'{f}:{ln}', f'section "{nm}" is {n} lines (> {sx.SEC_BIG})', 'split it with another ---- marker')
    for f in files:
        if re.match(r'agents/[^/]+\.md$', f):
            tools = re.search(r'^tools:\s*(.+)$', texts[f], re.M)
            sk = re.search(r'skills/([\w-]+)/SKILL\.md', texts[f])
            if tools and sk:
                st, tl = read(osp.join(kit, f'skills/{sk.group(1)}/SKILL.md')), tools.group(1)
                if re.search(r'\.py\b', st) and not re.search(r'\bBash\b', tl):
                    out('ACT', 'AGENT-TOOLS', f, f'its skill {sk.group(1)} runs scripts, but tools ({tl}) has no Bash')
                if re.search(r'\b(Edit|Write)\b', st) and 'never edits' not in texts[f].lower() and not re.search(r'\b(Edit|Write)\b', tl) and 'read-only' not in texts[f].lower():
                    out('WARN', 'AGENT-TOOLS', f, f'its skill mentions editing files, tools ({tl}) cannot edit')
    # config: example keys documented, documented keys read
    doc, documented = config_doc_keys(kit)
    ex, _ = load_json(osp.join(kit, PATHS_JSON))
    for p in key_paths(ex or {}):
        if '.' in p and not any(p.startswith(m + '.') for m in USER_MAPS) and p not in documented and f'`{p}' not in doc and not under_documented(p, documented):
            out('ACT', 'CONFIG-UNDOC', f'kit.example.json {p}', 'not documented in skills/crafty/references/configuration.md')
    code = '\n'.join(t for f, t in texts.items() if f.endswith(('.py', '.js')))
    for key in sorted(set(re.findall(r'^\| `([A-Za-z][\w.]*)`', doc.split('### Tracker')[0], re.M))):
        if not re.search(r'[\'".]' + re.escape(key.split('.')[-1]) + r'\b', code):
            out('WARN', 'CONFIG-UNUSED', f'skills/crafty/references/configuration.md {key}', 'documented, but no script seems to read it (dead key, or read under another name?)')
    for key, where in sorted(script_config_keys(kit, files).items()):
        top = key.split('.')[0]
        if top not in documented and f'`{top}' not in doc:
            out('ACT', 'CONFIG-UNDOC', where, f'script reads kit.local.json "{key}", not documented in skills/crafty/references/configuration.md')
        elif ex is not None and top not in ex:
            out('WARN', 'CONFIG-EXAMPLE', where, f'"{top}" is documented but missing from kit.example.json')
    for f, t in texts.items():
        if not f.startswith('examples/') and f.endswith(('.py', '.js', '.md', '.json')):
            for ln, line in enumerate(t.split('\n'), 1):
                if re.search(r'(?<![\w/])[A-Za-z]:[\\/](?:Users|Codebase|src|work|Projects)\b|/home/\w+/|/Users/\w+/', line) and not re.search(r'e\.g\.|example|<|//|^\s*#|Windows:', line):
                    out('WARN', 'GENERIC-PATH', f'{f}:{ln}', 'absolute machine path: config key or derived path instead?')
        if f.endswith('.py'):
            for ln, line in enumerate(t.split('\n'), 1):
                if re.match(r'\s*except\s*:', line):
                    out('WARN', 'PY-BARE-EXCEPT', f'{f}:{ln}', 'bare except: hides real errors (KeyboardInterrupt too)')
                if re.search(r'(?<![\w.])open\(', line) and 'encoding' not in line and not re.search(r"""['"][rwax+]*b[rwax+]*['"]""", line):
                    out('WARN', 'PY-ENCODING', f'{f}:{ln}', 'open() without encoding= reads cp1252 on Windows')

# ---- characters: Character blocks from the manifest
def character_block(ch, width=128):
    """The Character paragraph tools --write writes into agents/<name>.md from the manifest (one fixed shape for every agent)."""
    words = f'**Character:** traits: {ch["traits"]} · bias: {ch["bias"]} · catchphrase: "{ch["catchphrase"]}" · never: {ch["never"]}.'.split(' ')
    lines, cur = [], ''
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f'{cur} {w}' if cur else w
    return '\n'.join(lines + [cur])

def write_characters(kit=None):
    """tools --write: every agent's Character block from the manifest (one shape, one source)."""
    kd = kit or KIT_DIR
    n = 0
    for a, m in (manifest(kd).get('agents') or {}).items():
        p = osp.join(kd, 'agents', f'{a}.md')
        ch = m.get('character') or {}
        if not osp.isfile(p) or schema_errors(ch, SCHEMAS['character']) or TODO in json.dumps(ch):
            continue
        with open(p, encoding='utf-8', newline='') as fh:
            raw = fh.read()
        eol = '\r\n' if '\r\n' in raw else '\n'
        t = raw.replace('\r\n', '\n')
        blk = character_block(ch)
        t2 = CHAR_RX.sub(lambda _: blk, t, count=1) if CHAR_RX.search(t) else t
        if t2 != t:
            with open(p, 'w', encoding='utf-8', newline='') as fh:
                fh.write(t2.replace('\n', eol))
            n += 1
    if n:
        print(f'Character blocks written from the manifest: {n}')

# ---- tools: crew allowlists into agents/*.md (role_tools in kitbag.py); the git filter keeps grants out of commits
FILTER = 'kittools'   # .gitattributes agents/*.md filter=kittools: clean = the manifest line, smudge = + the grants (installed kit only)
HARNESS_TOOLS = {'StructuredOutput', 'ReportFindings', 'ListAgents', 'DeferredToolPlaceholder'}   # injected by the harness, never listed

def write_tools(kit=None):
    """Every agent's tools line from the manifest (+ kit.local.json tools.roles grants in the installed kit); [changed paths]."""
    kd = kit or KIT_DIR
    done = []
    for a in manifest(kd).get('agents') or {}:
        p = osp.join(kd, 'agents', f'{a}.md')
        line = role_tools(a, kd, tools_live(kd))
        if not osp.isfile(p) or not line:
            continue
        with open(p, encoding='utf-8', newline='') as fh:
            t = fh.read()
        t2 = set_tools_line(t, line)
        if t2 != t:
            try:
                with open(p + '.tmp', 'w', encoding='utf-8', newline='') as fh:
                    fh.write(t2)
                os.replace(p + '.tmp', p)   # a session never reads a half-written agent file
                done.append(p)
            except OSError as e:   # a locked file: skip it, never leave the .tmp or abort the rest (the stat refresh in tools_deploy)
                print(f'tools: {p} skipped ({e}); rerun kitbag.py tools --deploy', file=sys.stderr)
                try:
                    os.remove(p + '.tmp')
                except OSError:
                    pass
    return done

def tools_filter(mode, path):
    """git filter (stdin -> stdout): clean = the tracked manifest line, smudge = + grants; any failure passes the bytes through."""
    data = sys.stdin.buffer.read()
    try:
        name = osp.splitext(osp.basename(path))[0]
        t = data.decode('utf-8')
        kd = os.getcwd()   # git's cwd = the checkout being filtered (a linked worktree uses its own manifest, never the main kit's)
        line = role_tools(name, kd, mode == 'smudge' and tools_live(kd))
        sys.stdout.buffer.write(set_tools_line(t, line).encode('utf-8') if line else data)
    except Exception:
        if mode == 'clean':   # fail closed: no mcp__ entry (an org server name) ever reaches a commit
            data = re.sub(rb'(?m)^(tools:[^\r\n]*?)(?:,\s*mcp__[\w*-]+)+(?=\r?$)', rb'\1', data)
        sys.stdout.buffer.write(data)
    return 0

def tools_deploy():
    """Installed kit: the filter in .git/config, grants rendered (status stays clean), MCP coverage line."""
    if not tools_live(KIT_DIR) or not osp.exists(osp.join(KIT_DIR, '.git')):
        return
    py, gt = Path(sys.executable).as_posix(), kit_param('flow.gitTimeoutSec')
    for verb in ('clean', 'smudge'):
        want = (f'k=kitlib/bossy/kitbag.py; [ -f "$k" ] || k="{Path(__file__).resolve().parent.as_posix()}/kitbag.py"; '   # the checkout's own code (the live clone's lags a train tree's manifest); none: the absolute one
                f'"{py}" -X utf8 "$k" tools --filter {verb} --file %f')
        if git(KIT_DIR, 'config', '--local', f'filter.{FILTER}.{verb}', timeout=gt)[1] != want:
            git(KIT_DIR, 'config', '--local', f'filter.{FILTER}.{verb}', want, timeout=gt)
    for p in write_tools(KIT_DIR):   # a re-add refreshes the stat cache (update-index --refresh keeps the file M); same blob only
        if git(KIT_DIR, 'diff', '--quiet', '--', p, timeout=gt)[0] == 0:
            git(KIT_DIR, 'add', '--', p, timeout=gt)
    if (line := mcp_line()):
        print(line)

def mcp_failed(lister=None):
    """MCP servers that do not connect now (`claude mcp list`, ~4 s: tools --deploy from health -Checks, in the background), shown before the
    next run (chrome-devtools failed unseen in testy-wave2). No claude CLI: no line."""
    exe = shutil.which('claude')
    if not exe and not lister:
        return ''
    out = (lister or (lambda: run([exe, 'mcp', 'list'], timeout=kit_param('tools.mcpListSec'), param='tools.mcpListSec')[1]))()   # a timeout or no exe: ''
    bad = [m.group(1) for m in re.finditer(r'(?m)^(\S+?): .* - ✗ ', out or '')]
    return (f"tools: MCP server(s) {', '.join(bad)} failed to connect (claude mcp list): reconnect with /mcp or fix its config before a run "
      'that needs it') if bad else ''

def mcp_servers(home=None, ws=None):
    """MCP servers Claude Code starts in the workspace: ~/.claude.json user + project scope (minus its disabledMcpServers),
    <workspace>/.mcp.json, enabled plugins' servers (plugin_<plugin>_<server>). Names only, never a value."""
    home, ws = Path(home or Path.home()), Path(ws or Path(main_clone(KIT_DIR)).parent)
    cfg = load_json(str(home / '.claude.json'))[0] or {}
    key = lambda p: str(p).replace('\\', '/').rstrip('/').lower()
    proj = next((v for k, v in (cfg.get('projects') or {}).items() if key(k) == key(ws)), {}) or {}
    names = set(cfg.get('mcpServers') or {}) | set(proj.get('mcpServers') or {}) | set((load_json(str(ws / '.mcp.json'))[0] or {}).get('mcpServers') or {})
    on = {k for k, v in ((load_json(str(home / '.claude' / 'settings.json'))[0] or {}).get('enabledPlugins') or {}).items() if v}
    inst = (load_json(str(home / '.claude' / 'plugins' / 'installed_plugins.json'))[0] or {}).get('plugins') or {}
    for pid in sorted(on):
        for e in inst.get(pid) or []:
            base = Path(e.get('installPath') or '') if isinstance(e, dict) else None
            for f in ((base / '.claude-plugin' / 'plugin.json'), (base / '.mcp.json')) if base else ():
                j = load_json(str(f))[0] or {}
                srv = j.get('mcpServers') or (j if f.name == '.mcp.json' else {})   # a string (a path to a .mcp.json) names no server here
                names |= {f'plugin_{pid.split("@")[0]}_{s}' for s in (srv if isinstance(srv, dict) else ())}
    off = {re.sub(r'^plugin:([^:]+):', r'plugin_\1_', d) for d in proj.get('disabledMcpServers') or []}
    return sorted(names - off)

def mcp_line(home=None, ws=None):
    """Owner 2026-11-24: a server no crew role grants reaches the coordinator only; one line until a role grants it or mainOnly lists it."""
    roles = list(manifest(KIT_DIR).get('agents') or {})
    allow = {t for a in roles for t in (role_tools(a, KIT_DIR, True) or '').split(', ')}
    quiet = set((local_config(KIT_DIR, 'kit.local.json').get('tools') or {}).get('mainOnly') or [])
    new = [s for s in mcp_servers(home, ws) if s not in quiet and not any(t == f'mcp__{s}' or t.startswith(f'mcp__{s}__') for t in allow)]
    return (f"tools: MCP server(s) {', '.join(new)} reach no crew role (coordinator only): grant one in kit.local.json tools.roles.<role> "
      f"[\"mcp__<server>\"] or list it in tools.mainOnly") if new else ''

def tool_use(days=14, root=None):
    """{role: Counter(tool: calls)} from the workspace's Claude Code subagent transcripts of the last days (crew roles only)."""
    import collections, glob, time
    root = Path(root or claude_project_dir(main_clone(KIT_DIR)))
    cut, rx, out = time.time() - days * 86400, re.compile(r'"type":"tool_use","id":"[^"]+","name":"([^"]+)"'), collections.defaultdict(collections.Counter)
    for m in glob.glob(str(root / '*' / 'subagents' / '**' / 'agent-*.meta.json'), recursive=True):
        f = m[:-10] + '.jsonl'
        if not osp.isfile(f) or osp.getmtime(f) < cut:
            continue
        role = (load_json(m)[0] or {}).get('agentType') or '?'
        with open(f, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if '"tool_use"' in line:
                    out[role].update(rx.findall(line))
    return out

def cmd_tools(a):
    """CLI handler for `kitbag.py tools` verifying/updating manifest Character tool blocks."""
    if '--write' in a:   # pre-commit, scaffold: Character blocks + tools lines from the manifest; installed kit: filter + grants
        write_characters(KIT_DIR)
        write_tools(KIT_DIR)
        tools_deploy()
        return 0
    if '--deploy' in a:   # post-merge, health -Checks (background): the filter, grants, MCP lines; never a commit's write
        tools_deploy()
        if (line := mcp_failed()):
            print(line)
        return 0
    flags, _ = parse_opts(a, ('--filter', '--file', '--days'))
    if '--filter' in a:
        return tools_filter(str(flags.get('--filter')), str(flags.get('--file') or ''))
    days = flags.get('--days')
    if days is True or (days is not None and not str(days).isdigit()):
        print('usage: kitbag.py tools [--days <n>] [--json] | --write | --deploy', file=sys.stderr)
        return 2
    days = int(days or 14)
    use, rows = tool_use(days), []
    for r in manifest(KIT_DIR).get('agents') or {}:
        allow = (role_tools(r, KIT_DIR, True) or '').split(', ')
        got = {t: n for t, n in use.get(r, {}).items() if t not in HARNESS_TOOLS and re.match(r'^(mcp__[\w-]+|[A-Z]\w*)$', t)}   # no invented names (lowercase shell names)
        ok = lambda t: t in allow or any(t.startswith(g + '__') for g in allow if g.startswith('mcp__'))
        rows.append({'role': r, 'allow': allow, 'calls': sum(got.values()), 'unused': [t for t in allow if not any(u == t or u.startswith(t + '__') for u in got)],
          'denied': {t: n for t, n in got.items() if not ok(t)}})
    if '--json' in a:
        print(json.dumps({'days': days, 'roles': rows, 'mcp': mcp_servers()}, indent=1))
    for x in rows if '--json' not in a else []:
        print(f"{x['role']}: {len(x['allow'])} tools, {x['calls']} calls in {days} d · unused: {', '.join(x['unused']) or '-'}"
          + (f" · USED, NOT ALLOWED: {', '.join(f'{t} {n}' for t, n in x['denied'].items())}" if x['denied'] else ''))
    if '--json' not in a and (line := mcp_line()):
        print(line)
    return 1 if any(x['denied'] for x in rows) else 0

# ---- org layer: settings explain, the effective rule set (SETUP.md "Org layer"; settings: kitbag.py config_layers)
RULE_ID = re.compile(r'\{#([\w.-]+)\}')
ROW_ID = re.compile(r'^\|\s*([A-Z]{1,3}\d+[a-z]?)\s*\|')   # a router table row: its first cell

def rule_blocks(text):
    """[[id or None, lines]]: a block starts at a line holding {#id} (a router row: its first cell), a list item, a heading,
    a table row or a blank line; indented lines continue it."""
    out = []
    for ln in text.split('\n'):
        rid = RULE_ID.search(ln) or ROW_ID.match(ln)
        if rid or not out or re.match(r'(- |#|\||---)', ln) or not ln.strip():
            out.append([rid.group(1) if rid else None, [ln]])
        else:
            out[-1][1].append(ln)
    return out

def rule_layers(kit):
    """{layer: [file]}, kit < org < personal (the same rule id: the later layer replaces it)."""
    od = org_dir(kit)
    rd = osp.join(kit, 'rules')
    kit_files = [f for f in ('AGENTS.md', 'ROUTER.md') if osp.isfile(osp.join(kit, f))] + (sorted(
        'rules/' + f for f in os.listdir(rd) if f.endswith('.md') and '.local.' not in f) if osp.isdir(rd) else [])
    org_files = sorted(osp.join(od, 'rules', f) for f in os.listdir(osp.join(od, 'rules')) if f.endswith('.md')) if osp.isdir(osp.join(od, 'rules')) else []
    mc = main_clone(kit)   # git-ignored personal files: a worktree reads the main clone's
    pr = osp.join(mc, 'rules')
    personal = [osp.join(pr, f) for f in sorted(os.listdir(pr)) if f.endswith('.local.md')] if osp.isdir(pr) else []
    return {'kit': [osp.join(kit, f) for f in kit_files], 'org': org_files, 'personal': personal}

def rules_effective(kit):
    """{id: [(layer, file)]} in layer order (the last one wins), {layer: id-less block count}."""
    ids, loose = {}, {}
    for layer, files in rule_layers(kit).items():
        for f in files:
            for rid, lines in rule_blocks(read(f)):
                if rid:
                    ids.setdefault(rid, []).append((layer, f))
                elif any(x.strip() for x in lines):
                    loose[layer] = loose.get(layer, 0) + 1
    return ids, loose

def rules_write(kit):
    """rules/org/<f>.md from org/rules/<f>.md without the blocks a personal file replaces (Claude Code loads rules/ itself)."""
    od, dst = org_dir(kit), osp.join(kit, 'rules', 'org')
    src = osp.join(od, 'rules')
    ids, _ = rules_effective(kit)
    mine = {i for i, v in ids.items() if v[-1][0] == 'personal'}
    want = {f for f in os.listdir(src) if f.endswith('.md')} if osp.isdir(src) else set()
    os.makedirs(dst, exist_ok=True) if want else None
    for f in sorted(want):
        blocks = rule_blocks(read(osp.join(src, f)))
        cut = [b[0] for b in blocks if b[0] in mine]
        body = [ln for b in blocks if b[0] not in mine for ln in b[1]]
        fm = body.index('---', 1) + 1 if body and body[0] == '---' and '---' in body[1:] else 0   # paths: front matter stays first
        if not any(ln.strip() and not ln.startswith('#') for ln in body[fm:]):   # every rule replaced: a heading alone loads for nothing
            want.discard(f)
            continue
        # every session loads this file: the note stays short (retro tidy-13 START-BUDGET)
        note = f'<!-- generated: edit org/rules/{f} (kitbag.py rules --write)' + (f'; replaced: {", ".join(cut)}' if cut else '') + ' -->'
        text = '\n'.join(body[:fm] + [note] + body[fm:])
        p = osp.join(dst, f)
        if read(p) != text:
            with open(p, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
        else:
            os.utime(p)   # checked: newer than its sources, so the stale check stops asking
    for f in os.listdir(dst) if osp.isdir(dst) else []:
        if f not in want:
            os.remove(osp.join(dst, f))
    return sorted(want)

def cmd_rules(a):
    """rules [--json] | rules --write: the effective rule set (kit < org < personal by rule id); --write: rules/org from the org layer."""
    if '--write' in a:
        from _kit import notes
        out = rules_write(OWN)
        print(f'rules/org: {len(out)} file(s) from the org layer' if out else 'rules/org: no org layer rules (org/rules)')
        print(f'rules/notes: {len(notes.view(OWN))} file(s) from notes (always notes, path rules)')
        return 0
    ids, loose = rules_effective(OWN)
    rows = {i: v for i, v in ids.items() if len(v) > 1}
    if '--json' in a:
        print(json.dumps({'ids': {i: [{'layer': l, 'file': f} for l, f in v] for i, v in ids.items()}, 'stacked': loose}, indent=1))
        return 0
    rel = lambda f: osp.relpath(f, OWN).replace('\\', '/')
    print(f'rules: {len(ids)} with an id ({len(rows)} replaced by a later layer), id-less blocks stack: '
          + ' · '.join(f'{l} {n}' for l, n in loose.items()))
    for i, v in sorted(rows.items()):
        print(f'  {i}: {v[-1][0]} {rel(v[-1][1])} (replaces ' + ', '.join(f'{l} {rel(f)}' for l, f in v[:-1]) + ')')
    return 0

AUDIT_VERBS = {'scan': lambda kit, flags: cmd_scan(kit), 'setup': lambda kit, flags: cmd_setup(kit, '--fix' in flags), 'config': lambda kit, flags: cmd_config(kit, '--fill' in flags, '--ack-caps' in flags),
  'recover': lambda kit, flags: cmd_recover(kit, '--fix' in flags)}
COMMANDS = {'release': cmd_release, 'tools': cmd_tools, 'rules': cmd_rules}
ARGS = {'audit': ({'--fix', '--fill', '--ack-caps'}, {'--kit', '--json'}, False), 'release': ({'--tag', '--publish'}, set(), False),
  'tools': ({'--json', '--write', '--deploy'}, {'--filter', '--file', '--days'}, False), 'rules': ({'--json', '--write'}, set(), False)}


_MOVED = {   # moved to kitbag_cost.py and kitbag_faults.py
    'cost': (
        'COST_MJS', 'cmd_cost', 'preload_tokens', 'workflow_calls'
    ),
    'faults': (
        'ANSI', 'FAULT_CLASSES', 'FAULT_DATA', 'FAULT_ERR', 'FAULT_GUARD', 'FAULT_HEAD', 'FAULT_KIT', 'FAULT_KNOWN',
        'FAULT_LIVE', 'FAULT_OWN_PY', 'FAULT_PATH', 'FAULT_PYMOD', 'FAULT_READ', 'FAULT_SECRET', 'FAULT_SHAPE', 'FAULT_SKIP',
        'FAULT_TOOLS', 'FAULT_WANT', 'POPUPS_LOG_MB', 'PY_CALL', '_console_app', '_exe_path', '_fault_calls', '_k32',
        '_kit_mods', '_procs', '_visible_console', 'cmd_faults', 'cmd_popups', 'cmd_shape', 'fault_class', 'fault_items',
        'fault_known', 'fault_line', 'fault_mask', 'fault_norm', 'fault_roots', 'fault_scan', 'json_get', 'json_shape',
        'shape_get'
    ),
}


def __getattr__(name):
    """old `plugin('admin').<name>` callers of the moved names keep working (loaded on first use)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(plugin(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
