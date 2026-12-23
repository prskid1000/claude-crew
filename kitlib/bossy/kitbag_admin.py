"""kitbag_admin.py: kitty's tools - the install, config and recovery checks of agents/kitty.md steps 1-3, the step 4
scan, token cost and releases.

  python -X utf8 kitlib/bossy/kitbag.py audit setup [--fix] | config [--fill] [--ack-caps] | recover [--fix] | scan [--kit <dir>] [--json <file>]
  python -X utf8 kitlib/bossy/kitbag.py cost [<kit>] [--steps] [--json] | --waits   # start tokens per agent type, workflow prompts; --waits: wait turns a day
  python -X utf8 kitlib/bossy/kitbag.py release [--tag] [--publish]        # next SemVer + notes from Conventional Commits
  python -X utf8 kitlib/bossy/kitbag.py faults [next] [--n 3] [--days 7] [--all] [--json]   # agents' failed commands -> recurring script-fault items
  python -X utf8 kitlib/bossy/kitbag.py shape <file|-> [--depth 3] [--get <path>,...]   # a JSON file's type tree before code indexes it; --get: only those values
  python -X utf8 kitlib/bossy/kitbag.py rules [--json] | --write   # the effective rule set (kit < org < personal by rule id); --write: rules/org, rules/notes
  python -X utf8 kitlib/bossy/kitbag.py popups [--minutes 30]   # Windows: the program behind each console window that pops up
  python -X utf8 kitlib/bossy/kitbag.py tools [--days 14] [--json] | --write | --deploy   # crew allowlists vs tool use; --write: Character
    blocks + tools lines from the manifest (pre-commit, scaffold); --deploy: the grants filter, MCP lines (post-merge, health)

A kitbag.py plugin: kitbag.py loads it and shares its own names (out, run, git, load_json, key_paths, manifest, start_rows,
_sub_file).
Sections: L24-60 helpers · L62-171 setup · L173-449 config · L451-659 recover · L662-711 release · L713-840 cost · L842-927 scan ·
  L929-1279 faults · L1281-1400 popups · L1402-1435 characters · L1437-1588 tools · L1590-1685 org layer
Exit codes: 0 ok · 1 an ACT or ASK finding remains, an unpublished release · 2 usage error.
"""
import datetime, filecmp, glob, json, os, re, shutil, subprocess, sys, tempfile, time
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

# ---- cost: start tokens per agent type + workflow prompts (kitty step 8 after a workflow change)
# Runs every workflow under node with mock agents (one canned result per step label) and records each prompt's size.
COST_MJS = r'''import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const kit = (process.argv[2] || '.claude').replace(/[\\/]+$/, '')
const MR = (repo, n) => ({ url: `https://git.example.com/acme/${repo}/-/merge_requests/${n}`, repo, merged: false })
const report = (id) => ({ mrs: [MR('api', id === 'X2' ? 2 : 1)], worktrees: [`${id.toLowerCase()}-api`], done: ['A1'], deferred: [], needsLiveCheck: ['open the form and save'], seed: [], foreignHooks: [], summary: 'implemented, checks green', needsDecision: [], localTest: { status: 'PASS', env: 'shop r1', rounds: 1, failing: [], goalsDoc: 'goals.md' }, testerGuide: 'doc',
 changedLines: id === 'X2' ? 12 : 30, changedFiles: id === 'X2' ? ['src/auth/LoginService.java'] : ['web/src/order-form.ts'] })

function mock(label) {
 const [kind, rest = ''] = label.split(':'); const id = rest.split('@')[0]
 switch (kind) {
  case 'build': case 'fix': case 'ship': return report(id)
  case 'review': return { findings: id === 'X2' ? [{ mr: MR('api', 2).url, file: 'src/Order.java', line: 10, severity: 'blocking', problem: 'null check missing', fix: 'add it' }] : [] }
  case 'ci': return { done: true, mrs: [{ mr: MR('api', 1).url, status: 'success' }] }
  case 'learn': return { signals: 1, lessonsChanged: [] }
  case 'test': case 'retest': return { code: id, checks: [
   { id: 'T1', subtask_id: 't1', screen: 'Orders', result: 'PASS', what_was_done: 'saved', observed: 'saved', evidence: [`${id}-T1_01_saved.jpeg`] },
   { id: 'T2', subtask_id: 't1', screen: 'Orders', result: 'PASS_WITH_NOTE', what_was_done: 'opened', observed: 'label differs', evidence: [] },
   { id: 'T3', subtask_id: 't1', screen: 'Orders', result: 'FAIL', what_was_done: 'cancelled', observed: 'PUT /api/orders -> 500', evidence: [] }],
   findings: ['seed data was old'], setup_changes: [], data_created: [] }
  case 'audit': return { reclassify: [{ id: 'T2', defect: false, reason: 'cosmetic' }], newDefects: [] }
  case 'verify': return { verdicts: [{ id: 'T3', outcome: 'confirmed', observed: '500 again', evidence: [] }] }
  case 'close': case 'hold': case 'add-followups': return { ok: true, output: 'published' }
  case 'prepare': return { ok: true, output: 'RUN ' + JSON.stringify({ ...SAMPLE['testy'], left: [{ id: 't3', reason: 'not live' }] }) }
  case 'load-run': return { ok: true, output: 'RUN ' + JSON.stringify(SAMPLE['testy']) }
  case 'prep': case 'prep-retry': return { ok: true, record: 'ok', prep: JSON.stringify({ work: 3, groups: 1, sec: 20, steps: ['signals'], digest: '/ws/.claude/<runtime>/logs/retros/digest.md', at: '2026-01-01T00:00:00', minutes: 30 }), route: mock('route').output }
  case 'analyse': return { proposals: [{ file: `${kit}/skills/crafty/LESSONS.md`, change: 'add-lesson', text: 'x', evidence: '2 signals', occurrences: 2, confidence: 'high' }] }
  case 'route': return { ok: true, output: JSON.stringify({ digest: '/ws/.claude/<runtime>/logs/retros/digest-kit.md', kit: 3, areas: [{ area: 'bossy', digest: '/ws/.claude/<runtime>/logs/retros/digest-bossy.md', n: 2 }], judges: 2, booked: 4, pending: 1, dropped: 0, faults: 0, ask: '' }) }
  case 'judge': case 'land': return { applied: ['x'], proposedForApproval: ['fix y [g-00000001]'], rejected: [], report: 'r.md' }
  case 'record-args': case 'record-args-retry': case 'record-args-verify': {   // launch -Self's lines + their SUM (FNV-1a, as the workflows check it)
   const ln = 'BUDGET {"cap":0,"estimate":0,"stopAt":0.8}\nCONFIG {"roles":{"api":"producer","app":"consumer"},"qaLanes":{"web":{"kind":"web","parallel":5,"followUp":"app"},"api":{"kind":"api","parallel":5,"followUp":"app"},"app":{"kind":"app","devices":"android"}},"results":' + (process.argv[3] || '[]') + '}'   // results: pokey RESULTS, as launch.workflow_config (testy refuses a CONFIG without them)
   let h = 0x811c9dc5; for (let i = 0; i < ln.length; i++) { h ^= ln.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0 }
   return { ok: true, output: `RECORDED\n${ln}\nSUM ${h.toString(16).padStart(8, '0')}` } }
  default: return 'ok'
 }
}

const SAMPLE = {
 'buildy': { brief: '/ws/.claude/<runtime>/work/briefs/wave-brief.md', kitDir: kit, mandate: ['Fix the order form bugs from the QA run and ship them.'],
  agents: [{ id: 'X1', items: 'A1, A2', area: 'order form' }, { id: 'X2', items: 'A3', area: 'order list', complex: true }] },
 'testy': { runDir: '/ws/.claude/<runtime>/work/qa-runs/2026-01-01-sample', kitDir: kit, title: 'Sample epic', target: 'my-staging', tester: 'QA',
  mandate: ['Test the deployed epic tasks and close them.'], context: 'Use tenant acme.', tracker: { list: 'L1', parent: 'P1' },
  lanes: [{ n: 1, name: 'lane-01', serial: 'emulator-5556', user: 'qa-user-1' }],
  items: [{ code: 'W1', title: 'Order form', guideFile: '/ws/guides/W1.md', lane: 'web', subtasks: [{ id: 't1', name: 'Order form', mrs: 'api!1' }] },
   { code: 'P1', title: 'Order app', guideFile: '/ws/guides/P1.md', lane: 'app', subtasks: [{ id: 't2', name: 'Order app', mrs: 'app!3' }] }] },
 'learny': { kitDir: kit },
 'testy#select': { select: { statuses: ['promoted', 'inTest'] }, target: 'local', kitDir: kit, mandate: ['Test everything promoted or in test on local.'] },
}

const calls = []
for (const wf of Object.keys(SAMPLE)) {
 const src = readFileSync(join(kit, 'workflows', `${wf.split('#')[0]}.js`), 'utf8').replace(/^export const meta/m, 'const meta')
 const body = new Function('args', 'agent', 'pipeline', 'parallel', 'log', 'phase', `return (async () => {\n${src}\n})()`)
 const agent = async (prompt, opts = {}) => {
  calls.push({ wf, label: opts.label || '?', agentType: opts.agentType || '', model: opts.model || '', effort: opts.effort || '', bytes: Buffer.byteLength(prompt, 'utf8') })
  return mock(opts.label || '')
 }
 const pipeline = async (items, ...stages) => Promise.all(items.map(async (it) => { let r = it; for (const [i, s] of stages.entries()) r = i === 0 ? await s(it) : await s(r, it); return r }))
 const parallel = async (fns) => Promise.all(fns.map((f) => f()))
 await body(JSON.parse(JSON.stringify(SAMPLE[wf])), agent, pipeline, parallel, () => {}, () => {})
}
console.log(JSON.stringify({ calls }))
'''

def workflow_calls(kit):
    """Every agent() call of the sample workflow runs: {wf, label, agentType, model, effort, tokens}; [] without node."""
    node = shutil.which('node')
    if not node:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        src = osp.join(tmp, 'cost.mjs')   # ref-ok: a temp node ES module that renders the workflows
        with open(src, 'w', encoding='utf-8') as fh:
            fh.write(COST_MJS)
        from pokey.lib.results import RESULTS
        rc, o, e = run([node, src, kit, json.dumps(list(RESULTS))], timeout=kit_param('audit.stepTimeoutSec'), param='audit.stepTimeoutSec')
    try:
        calls = json.loads(o).get('calls', [])
    except ValueError:
        print(f'kitbag cost: the workflow render failed (exit {rc}): {(e or o)[:300]}', file=sys.stderr)
        return []
    for c in calls:
        c['tokens'] = (c['bytes'] + 3) // 4
    return calls

def preload_tokens(k):
    """{agent: tokens of the skills its frontmatter `skills:` preloads}: a workflow step agent loads them whole."""
    out = {}
    for agent in manifest(k.dir).get('agents') or {}:
        sk = (frontmatter(k.texts.get(f'agents/{agent}.md', '')).get('skills') or '').split(',')
        out[agent] = sum((len((read(osp.join(k.dir, f'skills/{s.strip()}/SKILL.md')) or '').encode('utf-8')) + 3) // 4 for s in sk if s.strip())
    return out

def cmd_cost(a):
    """Start tokens (UTF-8 bytes / 4) per agent type (always-loaded files, agent definition, its skill, its step-0 notes)
    plus each workflow run's prompts and each step's always-loaded files and preloaded skills."""
    flags, rest = parse_opts(a)
    if '--waits' in flags:   # the daily wait metric (owner 2026-12-22): turns spent on a Monitor, a sleep or an until-loop, from the usage cache
        from bossy.lib.usage import wait_days
        rows = wait_days()
        print('| Day | wait turns | cache-read tokens |\n|---|---:|---:|\n' + '\n'.join(f'| {d} | {n} | {cr} |' for d, n, cr in rows) if rows
              else 'no wait turns in the usage cache (bossy.py usage refreshes it)')
        return 0
    kit = osp.abspath(rest[0] if rest else KIT_DIR)
    calls = workflow_calls(kit)
    if '--steps' in flags:
        for c in calls:
            print(f"{c['wf']:15} {c['label']:18} {c['agentType']:12} {c['model']:7} {c['effort']:6} {c['tokens']:6}")
        return 0
    k = load(kit)
    starts = start_rows(k)   # the same numbers as lint START-BUDGET
    always = max((al for _, al, _ in starts), default=0)
    pre = preload_tokens(k)
    by_agent = {agent: al + pre.get(agent, 0) for agent, al, _ in starts}   # an omitClaudeMd agent (steppy) loads less
    rows = [{'agent': f'{agent} (start)', 'always': al, 'files': own} for agent, al, own in starts]
    for wf in sorted({c['wf'] for c in calls}):
        cs = [c for c in calls if c['wf'] == wf]
        rows.append({'agent': f'run: {wf} ({len(cs)} steps)', 'always': sum(by_agent.get(c['agentType'], always) for c in cs), 'files': sum(c['tokens'] for c in cs)})
    for row in rows:
        row['total'] = row['always'] + row['files']
    if '--json' in flags:
        print(json.dumps(rows, indent=1))
        return 0
    print('| Agent / run | always-loaded | start files / prompts | total |\n|---|---:|---:|---:|')
    for row in rows:
        print(f"| {row['agent']} | {row['always']} | {row['files']} | {row['total']} |")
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
    for f in sec_files(files):
        for ln, nm, n in sec_sizes(f, texts[f]):
            out('WARN', 'SECTION-BIG', f'{f}:{ln}', f'section "{nm}" is {n} lines (> {SEC_BIG})', 'split it with another ---- marker')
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

# ---- faults: agents' failed commands -> signatures -> recurring script-fault items (owner 2026-11-25; supervise FAULTS ACT)
# (class, output rx, command rx, prevention, since): first match wins; a prevention shipped on `since` (a day, or its UTC landing minute); a hit after it = a leak
FAULT_GUARD = 'guard (crafty lib/guard_scripts.py): '
FAULT_KIT = r'\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video)\.(ps1|py|mjs)\b'   # a kit verb in the command
FAULT_DATA = r"^(KeyError: |json\.decoder\.JSONDecodeError: Expecting value|IndexError: list index out of range|TypeError: ('\w+' object is not subscriptable|(string|list) indices must be integers)|AttributeError: '(str|list|dict|NoneType|int|float|bool)' object has no attribute )"   # a value of another shape than the code assumed
PY_CALL = r'(?<!\.)\bpy(thon[\d.]*)?(\.exe)?'   # a python call; a .py path before it runs nothing
FAULT_OWN_PY = PY_CALL + r'\s+(?:-X\s+\S+\s+|-I\s+)*(?!-)(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b'   # the caller's own script file
FAULT_OWN_PY += r'|\b(?P<pyv>\w+)=(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b[\s\S]*' + PY_CALL + r'\s+(-X\s+\S+\s+)?"?\$\{?(?P=pyv)\b'   # S=<own>.py; python $S (faults 2026-12-10)
FAULT_LIVE = r'sys\.stdin|\bfrom\s+(?!(' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*)\s)\w+\s+import\s+\*|(?:^|[;\n"]\s*)import\s+(?:\w+\s*,\s*)*(?P<hm>(?!(?:' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*|crafty|bossy|pokey|envy|phoney|reversy|devtools|_kit|yaml|toml|numpy|pandas|openpyxl)\b)\w+)\b[\s\S]*\b(?P=hm)\.\w+\(|\|\s*py(thon[\d.]*)?(\.exe)?\s|\bpokey\.py\s+api\b[^\n]*\s-Save\s+(?P<sv>[\w.-]+)[^\n]*?[;&|]\s*[^\n]*\s-c\s[^\n]*\b(?P=sv)\.json\b|\burlopen\(|' +FAULT_OWN_PY   # piped JSON, an own helper's call (import h; h.call; requests too), a -Save file the same call writes, a stdlib HTTP read (faults 2026-12-21: json.load(urlopen(u))), or the caller's own script file
FAULT_SHAPE = FAULT_GUARD + ('python -c json.load(open(<one literal file, sys.argv[n] naming one or a $X the call sets, the one file a literal glob finds, or sorted(glob)[-1]>)): its reads run on the real file first ([k], [n], .get, .items, for loops, comprehensions, next(<generator>), any() / all(), the if tests '
                             'the data decides); the first one Python would refuse (a key one item lacks, .get on a string, a loop over null) is denied with the line and '
                             'the value\'s shape; files up to 4 MB are walked; a key the file lacks at any depth or a second document: noted; '
                             'a file with no JSON at all (empty - the writer failed and hid it - or not starting with one) under an unconditional load: denied; '
                             'a text cut at t.find(\'<literal>\') the file lacks (indented JSON) into json.loads / raw_decode: denied; helper kitbag.py shape <file|->; '
                             'the file an earlier pokey.py api -Save step of the same call writes (by name, v = glob(p); open(v[0]), v = glob(p)[0]; open(v) or for f in glob(p); python -c or python - <<EOF): walked on its layout {meta, request, response}; '
                             'a kit verb\'s --json / -Json > <f> then a python of the same call indexing <f>: denied (run it alone, kitbag.py shape <f>); a store into the data walks the reads before it; '
                             'f = \'<file>\' set once then open(f), for f in [\'a.json\', \'b.json\']: open(f) (f read again too) or for r in (1, 2): open(f\'run{r}.json\') one file at a time, a text read parsed by json.loads and re-parsed by a second json.loads(x) / json.dump are walked too; a path built at run time (base + name in a loop) is not walked: kitbag.py shape <file> first, per file; python -I <own>.py reading a live call: class data-live')
FAULT_PATH = FAULT_GUARD + ('cd / git -C to a missing folder (typed, a $var the same call sets, or a for-loop word list), absolute or relative to the tracked cwd (unless its own 2>/dev/null, || or test -d of that folder) names the nearest parent\'s folders; '
                            'python <missing x.py>, pwsh -File <missing script> and python -c opening a missing literal file (open(\'x\'), for f in [\'x\'] and for f in sys.argv[1:] with its words; a grep / ls or a print(glob(...)) of the name in the same call does not skip it; code opening on a new line after cd counts as alone) name the near files, for f in <words>; do python -c "open(sys.argv[N])" $f with a word naming no file (a glob matching nothing) is denied with [ -e "$f" ] || continue, a missing folder on the way its nearest existing one; python -c open(\'<folder>/x\', \'w\') into a missing folder is denied with os.makedirs; python <work/ script> whose code runs os.chdir() before it opens sys.argv[N] given a relative path is denied with the absolute path; pyflakes - (a file named \'-\' to it) runs without the \'-\' and reads stdin')   # ref-ok: classifies agents' past shell faults
def _kit_mods():
    """Kit module names (kitlib folders, their .py files and lib/ files): a missing one is the guard's, never a repo venv's."""
    lib, out = osp.join(KIT_DIR, 'kitlib'), {'kitlib', 'lib'}
    for d in (x for x in (os.listdir(lib) if osp.isdir(lib) else []) if osp.isdir(osp.join(lib, x))):
        out.add(d)
        for sub in (osp.join(lib, d), osp.join(lib, d, 'lib')):
            out.update(n[:-3] for n in (os.listdir(sub) if osp.isdir(sub) else []) if re.fullmatch(r'\w+\.py', n))
    return '|'.join(sorted(out, key=len, reverse=True))
FAULT_CLASSES = [
    ('ps-case-clash', None, None, FAULT_GUARD + 'a work/agents .ps1 with $a and $A in one scope is denied at Write / Edit and before it runs', '2026-11-25'),   # ref-ok: classifies agents' past shell faults (history text)
    ('tool-missing', r'No such tool available: \w+', None, 'accepted: this agent type has no PowerShell tool and no hook sees a missing tool; skills/crew/SKILL.md "Files and waits" names the fallback (python -X utf8 <x.ps1> from Bash)', ''),   # ref-ok: classifies agents' past shell faults (history text)
    ('py-shim-quote', r'goto :error|was unexpected at this time', None,FAULT_GUARD + 'bare python -c code with a newline, \\" or an unquoted & | < > ^ ( ) % through a .bat shim: write a .py', '2026-11-27'),
    ('msys-path', r'[A-Za-z]:[\\/]Program Files[\\/]Git[\\/](?!(bin|cmd|usr|mingw64|etc)\b)\w', None, FAULT_GUARD + 'a Git Bash /x argument to a Windows program (git too) runs with MSYS_NO_PATHCONV=1 (rewritten): a leading /x, =/x, "/x inside a pattern', '2026-12-02'),
    ('java-escape', r'illegal escape character', None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): javac names the illegal escape and its line', ''),
    ('wrapper-path', r"(mvnw|gradlew)(\.cmd|\.bat)?['\"]?:? (No such file|not found|is not recognized|command not found)|there is no POM in this directory", None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): the shell says the wrapper is not found; run it from the module root or crafty.py check -Dir', ''),
    ('sh-quote', r'unexpected EOF while looking for matching|syntax error near unexpected token|syntax error: unexpected end of file', None, FAULT_GUARD + 'bash -n before every Bash call; what breaks after bash -n passed: a command over guard.bashMaxChars, $\'\\r\' inside $(...)', '2026-12-01'),
    ('ps-parse', r'ParserError|Unexpected token|Missing closing|string is missing the terminator|Missing expression', None, FAULT_GUARD + 'bash pwsh -Command payloads parsed first, a double-quoted one after Bash fills its $names; backticks in one; python -X utf8 <work/agents .ps1> and a heredoc-written .ps1 parsed before they run (a PowerShell tool call reports its own parse error)', '2026-12-01'),   # ref-ok: classifies agents' past shell faults (history text)
    ('state-moved', r'[\\/]\.state[\\/]+tracking\.json', None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): the one-off tracking.json move is done; tasks/<id>.json, bossy.py track show', ''),
    ('posix-path', r"No such file or directory: '/(tmp|[A-Za-z])/", None, FAULT_GUARD + 'a /tmp path inside python or node code (a /c/... from a $(...) expansion: not seen)', '2026-11-25'),   # arch-ok: matches agents' /tmp, writes none
    ('py-shell-source', r'SyntaxError: (unterminated string literal|unexpected character after line continuation)|re\.(PatternError|error): (unterminated character set|bad escape)', None, FAULT_GUARD + 'python -c inside pwsh -Command, sed -i with escaped backslashes on a .py, \\\\ the Bash tool halves (heredoc, \'...\', unquoted, \\\\\\\\ in "..." around python \'...\')', '2026-12-03'),   # ref-ok: classifies agents' past shell faults (history text)
    ('decide-wait-timeout', r'^Terminated\b', r'\bdecide\s+wait\b', FAULT_GUARD + 'a shell timeout around decide wait; its default -MaxMinutes 4 stays inside the 5 min prompt cache', '2026-11-25'),
    ('shell-timeout', r'^Terminated\b', r'(^|[;&|(]\s*)timeout\s', 'accepted: the caller\'s own shell timeout ended its own script (the limit it chose; crafty SKILL.md: the tool timeout or run_in_background)', ''),
    ('wait-expired', r'^\(Bash returned no output', r'(^|[;&|(]\s*)(timeout\s+\d+\s+(ba)?sh\s+-c\s+.[^\n]*?\buntil\b|PYTHONUNBUFFERED=1\s+timeout\s+\d+\s+py[^\n]*?\b(while\b|time\.sleep\(|for\b[^\n]*\brange\())', 'accepted: the caller\'s own bounded until-loop (or unbuffered python poll) ran out before its file showed the mark (skills/crew/SKILL.md "Waits": rerun it); exit 124, nothing failed', ''),
    ('timeout-silent', r'^\(Bash returned no output', r'(^|[;&|(]\s*)(\w+=\S+\s+)*timeout\s+(-\S+\s+)*\S+\s+(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s', 'accepted: guard (crafty lib/guard_scripts.py) runs timeout <n> python with PYTHONUNBUFFERED=1 (rewritten, 2026-12-08), so a silent end is the script\'s own hang before its first print (a wait, a browser step): print progress, or run_in_background past 120 s', ''),
    ('replace-miss', r'^Exception:( miss)?\s*$', r'ReadAllText', 'accepted: the caller\'s scripted replace stopped on its own miss check, nothing written (the Edit tool reports a miss itself)', ''),
    ('json-stderr', r'^json\.decoder\.JSONDecodeError: ', r'2>&1\s*\|\s*(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s|>\s*\S+\.json\s*2>&1|&>\s*\S+\.json', FAULT_GUARD + "2>&1 piped into a python that json-reads sys.stdin, or written into a .json file a later python of the call json-reads, is denied with 2>/dev/null, kitbag.py shape and pokey.py api -Save", '2026-12-11T08:00'),
    ('json-pokey-pipe', r'^json\.decoder\.JSONDecodeError: Expecting value', r'\bpokey\.py\s+api\b[^|;&\n]*\|\s*(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s', FAULT_GUARD + "pokey.py api piped into a python that json-reads sys.stdin (its stdout starts 'HTTP <status>') is denied with -Save <name> -OutDir <dir> and kitbag.py shape; script: a fault record keeps the command's last 300 chars, so a record scanned before a class ships relabels on its tail (2026-12-17 data-shape leak: cut before the pipe)", '2026-12-18T12:00'),
    ('json-fetch', r'^json\.decoder\.JSONDecodeError: Expecting value', r'\b(curl|wget|pokey\.py\s+api)\b[^;&|\n]*?(\s(-o|-O|--output)[\s=]+|\s>\s*)(?!/dev/null\b|-\s)\S+[\s\S]*\bjson\.loads?\(', FAULT_GUARD + "curl / wget -o <f> (or > <f>, pokey.py api > <f>) then a python json-reading <f> in the same call is denied with: the fetch alone, kitbag.py shape <f>, then read (2026-12-19 jam.dev HTML body)", '2026-12-21T12:00'),
    ('data-live', FAULT_DATA, FAULT_LIVE, 'accepted: data piped from a live call (an API, a kit verb -Json, an own helper: import h; h.call, urllib urlopen) or read by the caller\'s own script: no shape exists before the run; skills/crew/SKILL.md "Files and waits": kitbag.py shape - first, then .get', ''),
    ('spec-load', r'^KeyError: ', r'spec_from_file_location', 'script: devtools.py load_plugins runs when spec_from_file_location loads it under a name sys.modules lacks', '2026-12-08T13:30'),
    ('data-shape', r"^(KeyError: |TypeError: Cannot read properties of (undefined|null)|json\.decoder\.JSONDecodeError: Expecting value|AttributeError: '(str|list|NoneType|int|float|bool)' object has no attribute '(get|keys|items|values)')", None, FAULT_SHAPE, '2026-12-22T06:00'),   # kitty-faults-22: 12-22 02:32 open(f'run{r}.json') over (141, 147), 12-21 23:30 for f in glob(<-Save name>*); kitty-script-32: 12-21 20:20 d['pages'] += after the miss, 20:21 tracker view --json > f (assignees are names); 8c3023d5b: walk cap 4 MB, no-JSON file denied; kitty-script-26: next(<generator>) walked (decide list -Ask -Json {ids, questions}); the 12-18 13:34 JSONDecodeError was pokey.py api > f; json.load(f), cut in its record (json-fetch denies it); kitty-script-28: any() / all(), $F argv, t.find cut (12-21 13:49, 13:55 on a workflow .output)
    ('data-shape', FAULT_DATA, r'\bjson\.loads?\(', FAULT_SHAPE, '2026-12-22T23:00'),   # kitty-script-35: 12-22 16:20 python - <<E on a -Save file found by glob(p)[0]
    ('own-value', FAULT_DATA, r'\s-c\s', 'accepted: the caller\'s own inline code met a value it did not test (a regex miss, an empty list, None): Python names the line; no guard knows a run-time value', ''),
    ('repo-venv', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'[\\/]\.?venv[\\/](Scripts|bin)[\\/]python(\.exe)?["\']?\s','accepted: a product repo\'s venv python (its tests, its code, a -c probe) lacks a third-party package: the repo\'s dependency, no kit script ran; crafty.py check -Dir <module> uses the repo\'s own env', ''),   # faults 2026-12-09: pytest and -c under a sibling repo's venv
    ('py-probe', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'''^(?![\s\S]*[\\/]work[\\/])(?![\s\S]*\S\.py\b)[\s\S]*?-c\s+(["'])\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*|from\s+[\w.]+\s+import\s+[\w, ]+)(?:\s*;\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*|from\s+[\w.]+\s+import\s+[\w, ]+))*(?:\s*;\s*print\([^;\n]*\))?\s*;?\s*\1''', 'accepted: an availability probe (python -c of third-party imports and at most one print, e.g. "import fitz; print(1)" or "import pandas"; no work/ path or .py script in the call): the error is its answer', ''),   # faults 2026-12-22: "import pandas" alone
    ('py-foreign', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'-c\s+"[^"]*\bimport\s+[\w, ]*\btypes\b[^"]*\bsys\.(path|modules)\b|\btypes\.ModuleType\b', 'accepted: the caller\'s code stubs packages (types.ModuleType) to load a foreign tree\'s files (an extracted zip) whose own imports its folder lacks: the error names the module; the guard reads literal imports only', ''),
    ('py-import', r'^ModuleNotFoundError: No module named',PY_CALL + r'\s+((\S+\s+){0,4}?-c\s|(-X\s+\S+\s+)?\S*[\\/]work[\\/]\S+\.py\b)|\bcd\s+\S*[\\/]work[\\/]\S*\s*(&&|;)',FAULT_GUARD + 'python -c or an agent\'s work/ script (run, Write, Edit) importing a module its sys.path (cwd + literal inserts) and this python lack, a folder that lacks the part (<kit>/skills/pokey for pokey.lib), or a module that shadows its package, is denied with where it lives (kitlib folder), importlib.import_module(<literal>) too, a dotted part no folder holds (pokey.lib.user_cmd: denied with the near names), and a kit module it loads whose own kit imports that sys.path lacks (_kit; a sys.path edit counts only before its first top-level kit import) or whose part (_part(\'x\') -> <module>_x.py) imports a kit module no sys.path line of it names (kitbag: bossy), also when the call names <module>.py in an argument (only a write of it skips); python -c importing a test_*.py / conftest module is denied with pytest <file>::<test>; a third-party one: a note naming the repo venv; only an import inside try skips the check (not any except); script: a kit entry (bossy.py, crafty.py, envy.py, phoney.py, pokey.py) imported by name sets __path__, so <entry>.lib loads under any sys.path order, built paths too; sys.path from sys.argv[N] (+ a literal) reads that path, a relative work/ script path too; a work/ script importing a kitbag_<x> plugin straight: denied with kitbag.plugin(\'<x>\')', '2026-12-22T10:00'),   # kitty-script-33: 12-22 08:14 video_detect.py import kitbag (a part); 03:02 pandas: a third-party probe beside crafty.py calls (venv note)
    ('py-attr', r"^AttributeError: module '[\w.]+' has no attribute|^ImportError: cannot import name", PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + 'python -c using importlib.util after a bare import importlib, a name (from m import x, m.x, alias.x) its local module file does not define, or from <package> import x naming no module, folder or __init__ name (and x.y its module lacks), or import <package>; <package>.x naming no __init__ name or submodule (with the module defining x) is denied with the near names; <pkg>.__version__ of an installed package defining none is denied with importlib.metadata.version', '2026-12-21T20:30'),   # kitty-script-31: 12-21 19:21 import _kit; _kit.log_file
    ('kit-plugin', r"^NameError: name '\w+' is not defined", r'\bkitbag_\w+\b(?!\.py)', FAULT_GUARD + "python -c importing a kitbag_<x> plugin straight (import_module too) (it lacks kitbag's names) is denied with kitbag.plugin('<x>')", '2026-12-09T05:00'),
    ('py-name', r"^NameError: name '\w+' is not defined", PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + 'python -c reading a global name no line sets, imports or defines (no exec / eval / globals() / import * / del in it) is denied with the name and line', '2026-12-09T07:30'),
    ('py-anchor', r'^ValueError: substring not found', PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + "python -c s = open(<literal file> or p = '<file>').read() ('rb' + decode, newline='' kept) then a top-level s.index / rindex('<literal>') the file lacks is denied (the CRLF form named when that is there): Grep the anchor, the Edit tool, or .find() and -1", '2026-12-21T14:00'),
    ('own-anchor', r'^ValueError: substring not found', None, 'accepted: the caller\'s own script file or heredoc cut its run-time text at an anchor it did not find (Python names the line); no guard knows a run-time text', ''),
    ('ref-missing', r'fatal: Needed a single revision', r'\bgit\b', FAULT_GUARD + 'git rev-parse of a ref the repo lacks that starts longer ones (a cut branch name) is denied with those refs; rev-parse --short / --verify with 2+ refs is denied', '2026-12-09T07:30'),
    ('sha-missing', r"fatal: (Not a valid object name|bad object) |fatal: ambiguous argument '(?:[^']*\.\.\.?)?[0-9a-f]{7,40}(?:[\^~:][^']*)?': unknown revision", r'\bgit\b', FAULT_GUARD + 'git show / diff / log / cat-file of a hex sha the repo lacks (no fetch in the call) is denied with the fetch and MR-head refs', '2026-12-18T05:00'),
    ('board-msg-sender', r'^usage: board msg', FAULT_KIT, FAULT_GUARD + 'board msg with no -Agent / -From / -Session in a call whose board check / beat / leave names one -Session runs with that -Session (rewritten); script: the sender from -Session or KIT_AGENT / CLAUDE_AGENT', '2026-12-21T20:00'),
    ('prose-refused', r'refused: \d+ prose finding', None, 'accepted: a kit prose check refusing by design (wt commit, mr, tracker): its line names the fix (rewrite, same facts, or -ProseOk <why>)', ''),
    ('tracker-verb', r'^usage: crafty\.py tracker', r'crafty\.py\s+tracker\s+(find|search|query|get|show|ls)\b', 'accepted: a guessed search verb; tracker_verb.py prints a hint after the usage line: `list [<list>] [-All] [-Assignee <person>]`, `view <id>`', ''),
    ('ui-timeout', r'^playwright\._impl\._errors\.TimeoutError', None, 'accepted: the caller\'s own browser step did not find or click its element in time (the error names the locator and its call log); no guard knows a page state', ''),
    ('decide-record-flags', r'^usage: decide record\b', FAULT_KIT, 'script: decide record names each missing or wrong flag after its usage line (an unknown -Gate lists the gates); -Task <id> alone stands for -Item', '2026-12-18T12:30'),
    ('kit-usage', r'^usage:', FAULT_KIT, '', ''),
    ('kit-verb', r'.', FAULT_KIT, 'accepted: a kit verb refusing by design (calls.jsonl rc; friction: bossy.py learn)', ''),
    ('own-assert', r'^AssertionError\b', None, 'accepted: the caller\'s own assert stopped its script (a scripted replace\'s miss check, nothing written); base-tools (2026-12-01) sends edits to the Edit tool', ''),
    ('own-script-check', r'^Error: (?!Cannot find module|ENOENT|EACCES|spawn )', r'work[\\/]agents[\\/].*\bnode\s+\S+\.m?js\b|\bnode\s+\S*work[\\/]agents[\\/]\S+\.m?js\b', 'accepted: an agent\'s own node script (in its work/agents folder) threw its own check (a login or capture it expected), nothing the kit runs', ''),
    ('file-locked', r'being used by another process|Device or resource busy|Text file busy', None, '', ''),
    ('json-extra', r'JSONDecodeError: Extra data', r'^(?!.*sys\.stdin).*(\bjson\.load\(\s*open\(|=\s*open\([^)]*\)\.read\(\))',FAULT_GUARD + 'python json.load / json.loads of a file (up to 4 MB) holding two documents or text after one, with no except or raw_decode, is denied with raw_decode', '2026-12-18T13:28'),
    ('json-live', r'JSONDecodeError: Extra data', r'[\\/]work[\\/]\S+\.py\b', 'accepted: the caller\'s own script parsed live output (a CLI printing two documents, a log); no guard knows a run-time text: raw_decode the first, or read the file the CLI writes (skills/crew/SKILL.md "Files and waits")', ''),
    ('json-input', r'JSONDecodeError|is not valid JSON|Unexpected token .* in JSON', None, 'doc: skills/crew/SKILL.md "Files and waits" (JSON read by code: exit code, first 200 chars); lesson crafty: a CLI can print warnings or two JSON documents: raw_decode the first, or read the file it writes; script: kit logs append each line whole (no torn calls.jsonl lines), pokey.py api -Save keeps a JSON body whole up to 4 MB (it cut at 200 KB: 12-19, 12-21 23:35); guard: json.loads of a document\'s text value that does not parse is denied, in a for f in [<files>] loop that reads f again too (12-21 20:51)', '2026-12-22T06:00'),
    ('query-refused', r'"errorClass":\s*"INVALID_INPUT"|\b[A-Z]{2,}QL Syntax Error', None, 'accepted: a data service refused the caller\'s own query text (its message names the line and position); no guard knows a query language', ''),
    ('jdk-path', r'\b(javac|java|jshell|jar): command not found', None, FAULT_GUARD + 'a bare java / javac / jshell / jar in Git Bash runs as "$JAVA_HOME/bin/<tool>" (PATH can hold the JDK in Windows form)', '2026-12-01'),
    ('git-ref', r"fatal: (Needed a single revision|ambiguous argument '[^']*': unknown revision|bad revision)", r'\bgit\b', 'accepted: a guessed branch or ref git names as missing; no guard: 3 of 4 hits fetched it in the same call (git branch -r --list \'<remote>/<glob>*\' lists the real ones)', ''),
    ('path-missing', r'is not recognized as the name of a script file', None, FAULT_PATH, '2026-12-11T11:30'),
    ('cmdline-long', r'WinError 206', None, 'helper: pokey.py api -Body @<file> (pokey SKILL.md): a body never rides the command line; the caller\'s own subprocess argv over 32,767 chars: Windows refuses it, no guard sees it', '2026-12-08T10:00'),
    ('not-found', r'command not found|is not recognized as (the name of )?a|No module named', None, '', ''),
    ('probe', r'^(ls|cat|grep|head|tail|wc|find|stat|cd|du|file|diff|cmp|sed|rg):', None, 'accepted: a look at a path that is not there (no fix)', ''),
    ('own-file', r'^FileNotFoundError: ', r'(?s)^(?!.*\s-c\s).*(?:' + FAULT_OWN_PY + ')', 'accepted: the caller\'s own script opened a file its run names (a step before it failed, e.g. a subprocess it did not check): no guard knows a run-time name; Python names the line', ''),
    ('path-missing', r'No such file or directory|Cannot find path|does not exist|cannot find the (file|path)|FileNotFoundError', None, FAULT_PATH, '2026-12-22T23:50'),   # kitty-script-36: 12-21..22 git show | python -m pyflakes - (3 agents)
    ('py-exception', r'^Traceback|^[\w.]+(Error|Exception): ', None, '', ''),
    ('ps-quote', r'.', r"\bpwsh\b[^\n]*-Command\s+'[^']*[^']''[^']", FAULT_GUARD + "'' inside a single-quoted Bash word (PowerShell's escaped quote) vanishes in Bash: denied, the message names '\\'' or a .ps1", '2026-12-02'),   # last: any more specific class wins; ref-ok: classifies agents' past shell faults
]
FAULT_KNOWN = re.compile('|'.join(c[1] for c in FAULT_CLASSES if c[0] in ('py-shim-quote', 'msys-path', 'java-escape', 'wrapper-path')))   # error text that marks a fault even under exit 0 (a pipe hides it)
FAULT_PYMOD = re.compile(r'(?m)^ModuleNotFoundError: ')   # python x.py | tail: exit 0, counted for a python run with no || fallback
FAULT_READ = re.compile(r'^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|grep|rg|sed|awk|head|tail|less|git\s+(-C\s+\S+\s+)?(show|diff|log|grep)|Get-Content|Select-String)\b|.*\blearn\b[^|;&\n]*\s-(Show|Stats)\b(?!.*(;|&&))|.*\bnote\s+(inject|find|list|show|why)\b(?!.*(;|&&))')   # signals and notes quote fault text
FAULT_SECRET = re.compile(r'(?i)(-{1,2}(?:passw\w*|token|secret|api-?key|pwd)[\s=]+|\bmysql\w*\b[^|;&\n]*?\s-p(?=\S)|\s-u\s+[^\s:]+:|//[^/\s:@]+:)[^\s\'"]+')

def fault_known(cmd, text):
    """Known fault text under exit 0: near the top of the output, never a read of a file that quotes it (a lesson, this code)."""
    t, c = str(text)[:400], cmd or ''
    if FAULT_READ.match(c):
        return False
    return bool(FAULT_KNOWN.search(t) or (FAULT_PYMOD.search(t) and re.search(PY_CALL + r'\s', c) and '||' not in c))

def fault_mask(t, n=200, tail=0):
    """mask() plus the spaced and short secret forms (-Password x, -u user:pw, mysql -px), then cut to n (+ its last `tail` chars)."""
    s = FAULT_SECRET.sub(lambda m: m.group(1) + '[redacted]', mask(str(t)))
    return s if len(s) <= n + tail else s[:n] + (' ;...; ' + s[-tail:] if tail else '')   # ';': no class regex spans the cut
FAULT_SKIP = re.compile(r'(?i)kit guard|PreToolUse|hook (error|denied)|\[(Request|Tool call) interrupted|doesn.t want to proceed|Permission (to use|for this command)|<tool_use_error>(?!Error: No such tool)|user (rejected|denied)')
FAULT_ERR = re.compile(r"(?i)error|exception|not found|not recognized|denied|cannot|can't|failed|fatal|unexpected|invalid|illegal|no such|missing|refused|timed? ?out|^usage:")
FAULT_HEAD = re.compile(r'(?i)^(exit code|process exited with code|the command exited with code|chunk id|wall time|original token count|output:|created at|completed at)\b')
ANSI = re.compile(r'\x1b\[[\d;]*[A-Za-z]')

def fault_norm(line):
    """A signature line: masked, paths, quoted text and numbers folded, 140 chars."""
    s = re.sub(r'"[^"]{0,200}"|\'[^\']{0,200}\'|`[^`]{0,200}\'', '<s>', mask(line))
    s = re.sub(r'(?:[A-Za-z]:)?(?:[\\/][^\s\\/:\'",;()<>]+){2,}[\\/]?|[A-Za-z]:[\\/][^\s:\'",;()<>]*', '<path>', s)
    return re.sub(r'\s+', ' ', re.sub(r'\b(?=\w*\d)[0-9a-fA-F-]{6,}\b|\b\d+\b', '<n>', s)).strip()[:140]

def fault_line(text):
    """The first error line of a failed command's output ('' = none: nothing to act on)."""
    ls = [x.strip() for x in ANSI.sub('', str(text)).splitlines() if x.strip() and not FAULT_HEAD.match(x.strip())]
    if any(x.startswith('Traceback') for x in ls):
        return next((x for x in reversed(ls) if re.match(r'[\w.]+(Error|Exception|Exit)\b', x)), ls[-1])
    return next((x for x in ls if FAULT_ERR.search(x) and not re.match(r'(File "|at |\+ |\||- )', x)), '')   # '- ' / '|': lesson and table lines a kit verb prints

def fault_class(cmd, text):
    """(class, prevention, since) of one failed command."""
    for m in re.finditer(r'[^\s\'";|&]+\.ps1\b', cmd or ''):   # ref-ok: an agent's own old script in a past command
        p = re.sub(r'^/([A-Za-z])/', r'\1:/', m.group(0).replace('\\', '/'))
        if '/work/agents/' in p and osp.isfile(p) and ps_case(read(p)):
            return FAULT_CLASSES[0][0], FAULT_CLASSES[0][3], FAULT_CLASSES[0][4]
    text = ANSI.sub('', text)
    for cls, orx, crx, prev, since in FAULT_CLASSES[1:]:
        if re.search(orx, text, re.M) and (not crx or re.search(crx, cmd or '')):
            return cls, prev, since
    return 'exit', '', ''

def fault_roots():
    """(harness, root, glob) of the Claude Code transcript tree (_kit.vendors transcript adapter; KIT_TRANSCRIPTS overrides)."""
    return [('claude', os.environ.get('KIT_TRANSCRIPTS') or claude_project_dir(main_clone(KIT_DIR)), '**/*.jsonl')]

def _fault_calls(h, o, pend):
    """Yield (tool, cmd, rc, text, at) failed calls of one transcript record; pend: call id -> (tool, cmd) across lines."""
    if h == 'claude':
        for c in ((o.get('message') or {}).get('content') or []) if isinstance((o.get('message') or {}).get('content'), list) else []:
            if c.get('type') == 'tool_use' and c.get('name') in FAULT_TOOLS:
                pend[c.get('id')] = (c['name'], fault_mask((c.get('input') or {}).get('command') or '', 600, 600))   # head + tail: a class's cue can sit at the end (| python ... sys.stdin)
            elif c.get('type') == 'tool_result' and c.get('tool_use_id') in pend:
                tool, cmd = pend.pop(c['tool_use_id'])
                body = c.get('content')
                text = body if isinstance(body, str) else '\n'.join(str(x.get('text') or '') for x in body or [] if isinstance(x, dict))
                m = re.match(r'\s*Exit code (\d+)', text)
                if m or c.get('is_error') or fault_known(cmd, text):
                    yield tool, cmd, int(m.group(1)) if m else int(bool(c.get('is_error'))), text, o.get('timestamp') or ''

FAULT_TOOLS = {'Bash', 'PowerShell'}
FAULT_WANT = re.compile(r'"tool_use"|"tool_result"')

def fault_scan(days=1):
    """Read new transcript lines (byte cursor per file, durable faults-cursor) and append each failed command to audit/<day>/faults.jsonl."""
    cur_f = kit_path('faults-cursor', True)
    cur = (load_json(cur_f)[0] or {}) if osp.isfile(cur_f) else {}
    cut, n = time.time() - days * 86400, 0
    for h, root, pat in fault_roots():
        for f in glob.glob(osp.join(root, pat), recursive=True) if osp.isdir(root) else []:
            st = os.stat(f)
            if st.st_mtime < cut:
                continue
            c = cur.get(f) or {}
            off = c.get('off', 0) if c.get('off', 0) <= st.st_size else 0
            if off == st.st_size:
                continue
            pend = dict(c.get('pend') or {})
            old = '' if f in cur else datetime.datetime.fromtimestamp(cut - 86400, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')   # no cursor: older lines were scanned
            agent = re.sub(r'^agent-|\.jsonl$', '', osp.basename(f))
            with open(f, 'rb') as fh:
                fh.seek(off)
                data = fh.read()
            end = data.rfind(b'\n') + 1
            for raw in data[:end].split(b'\n'):
                line = raw.decode('utf-8', 'replace')
                if not FAULT_WANT.search(line):
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not o.get('timestamp') or str(o['timestamp']) < old:   # api-request-blob lines replay earlier calls: once was a second hit stamped at scan time (a false leak)
                    continue
                for tool, cmd, rc, text, at in ([] if pend.get('skip') else _fault_calls(h, o, pend)):
                    first = fault_line(text)
                    if not first or FAULT_SKIP.search(text[:400]):
                        continue
                    cls, prev, _ = fault_class(cmd, text)
                    rec = {'at': at or kit_stamp(), 'harness': h, 'agent': agent, 'tool': tool, 'rc': rc, 'cls': cls, 'sig': f'{cls} {fault_norm(first)}',
                           'line': fault_mask(first), 'cmd': fault_mask(re.sub(r'\s+', ' ', cmd), 200, 300), 'prevent': prev}   # the tail: a class shipped later relabels on it
                    day = datetime.date.fromisoformat(rec['at'][:10]) if re.match(r'\d{4}-\d\d-\d\d', rec['at']) else None
                    with open(log_file('faults', day, create=True), 'a', encoding='utf-8') as out_f:
                        out_f.write(json.dumps(rec, ensure_ascii=False) + '\n')
                    n += 1
            cur[f] = {'off': off + end, 'pend': dict(list(pend.items())[-50:])}
    # a cursor lives a day past the scan window (12k entries = 5.6 MB rewritten per scan, 2026-12-11); a resumed file skips its older lines
    state_write(cur_f, {f: c for f, c in cur.items() if osp.isfile(f) and os.stat(f).st_mtime >= cut - 86400})
    return n

def fault_items(days=7):
    """Signatures of the last `days` days: [{sig, cls, hits, agents, days, open, prevent, examples}], most hits first. Recurring =
    scriptFaults.minHits hits from scriptFaults.minAgents agents or on 2+ days; open = recurring with no prevention, or a hit after it.
    One agent's same command and error counts once, at its first time (a replayed transcript line or a retry is no new hit)."""
    groups, mh, ma = {}, kit_param('scriptFaults.minHits'), kit_param('scriptFaults.minAgents')
    known, recs, seen = {c[0]: c[3] for c in FAULT_CLASSES}, [], set()
    order = {c[0]: i for i, c in reversed(list(enumerate(FAULT_CLASSES)))}   # a class's first row
    for i in range(days):
        f = log_file('faults', datetime.date.today() - datetime.timedelta(days=i))
        for line in open(f, encoding='utf-8') if osp.isfile(f) else []:
            try:
                recs.append(json.loads(line))
            except ValueError:
                continue
    for r in sorted(recs, key=lambda x: str(x.get('at', ''))):
        if (r.get('agent'), r.get('cmd'), r.get('line')) in seen:
            r['dup'] = True
        seen.add((r.get('agent'), r.get('cmd'), r.get('line')))
    for r in sorted((x for x in recs if not x.get('dup')), key=lambda x: str(x.get('at', '')), reverse=True):
            c2 = fault_class(r.get('cmd', ''), r.get('line', ''))[0]   # a class shipped after the scan relabels older records (their first error line)
            if known.get(c2) and (not known.get(r['cls']) or order.get(c2, 99) < order.get(r['cls'], 99)):   # over no prevention, or a class listed after it
                r.update(cls=c2, sig=f"{c2} {fault_norm(r.get('line', ''))}", prevent=known[c2])
            g = groups.setdefault(r['sig'], {'sig': r['sig'], 'cls': r['cls'], 'hits': 0, 'agents': set(), 'days': set(), 'harness': set(), 'last': '', 'examples': []})
            g['hits'] += 1; g['agents'].add(r.get('agent')); g['days'].add(r['at'][:10]); g['harness'].add(r.get('harness'))
            if r.get('harness', 'claude') == 'claude' or not str(r.get('prevent') or '').startswith(FAULT_GUARD):   # Bash-only guard checks skip the others
                g['last'] = max(g['last'], r['at'])
            if len(g['examples']) < 3:
                g['examples'].append(f"{r['at'][:16]} {r.get('agent', '')[:10]} {r['cmd'][:110]} -> {r['line'][:110]}")
    prev = {c[0]: (c[3], c[4]) for c in FAULT_CLASSES}
    out_l = []
    for g in groups.values():
        p, since = prev.get(g['cls'], ('', ''))
        rec = g['hits'] >= mh and (len(g['agents']) >= ma or len(g['days']) >= 2)
        g.update(prevent=p, due=rec and not p.startswith('accepted') and (not p or g['last'][:len(since)] > since), recurring=rec, agents=len(g['agents']), days=len(g['days']), harness=sorted(x for x in g['harness'] if x))
        out_l.append(g)
    return sorted(out_l, key=lambda g: (not g['due'], not g['recurring'], -g['hits']))

def cmd_faults(a):
    """faults [scan] [--days 7] [--all] [--json] | faults next [--n 3]: capture new failed commands, then the open and recurring script-fault items."""
    flags, rest = parse_opts(a, ('--n', '--days'))
    days = int(flags.get('--days') or 7)
    new = fault_scan(min(days, 2))   # transcripts written in the last 2 days (a byte cursor each); items: the whole window
    items = fault_items(days)
    if '--json' in flags:
        print(json.dumps({'new': new, 'items': items}, indent=1))
        return 0
    if 'next' in rest:
        op = [g for g in items if g['due']]
        for g in op[:int(flags.get('--n') or 3)]:
            print(f"{g['sig']} · {g['hits']} hit(s), {g['agents']} agent(s), {g['days']} day(s) · {'leak: ' + g['prevent'] if g['prevent'] else 'no prevention'}\n  e.g. {g['examples'][0]}")
        print(f'faults next: {len(op)} open script-fault(s) ({new} new failed call(s) captured)')
        return 0
    full = '--all' in flags   # default: open + 10 recurring rows, the prevention's kind only (an 18k-char list per call, ctx round 7)
    rows = items[:40] if full else [g for g in items if g['due']] + [g for g in items if g['recurring'] and not g['due']][:10]
    for g in rows:
        p = g['prevent'] if full else g['prevent'].split(':')[0].split(' (')[0]
        print(f"{'OPEN' if g['due'] else 'rec ' if g['recurring'] else '    '} {g['hits']:>4} {g['agents']:>3}a {g['days']}d  {g['sig'] if full else g['sig'][:120]}{'  [' + p + ']' if p else ''}")
    print(f"faults: {len(items)} signature(s), {sum(g['recurring'] for g in items)} recurring, {sum(g['due'] for g in items)} open, {new} new call(s)" + ('' if full else ' (every row, whole prevention: --all)'))
    return 0

def json_shape(v, depth, pad=''):
    """Lines of v's type tree: dict keys, list length + item types, a JSON string flagged; depth levels deep."""
    if isinstance(v, dict):
        out_l = [f'{pad}{{{len(v)} key(s)}}']
        for k, x in list(v.items())[:30]:
            sub = json_shape(x, depth - 1, pad + '  ') if depth > 0 else [f'{pad}  {type(x).__name__}']
            out_l.append(f'{pad}  {k!r}: ' + sub[0].strip()); out_l += sub[1:]
        return out_l + ([f'{pad}  ... {len(v) - 30} more'] if len(v) > 30 else [])
    if isinstance(v, list):
        kinds = sorted({type(x).__name__ for x in v})
        head = f"{pad}[{len(v)}] of {' | '.join(kinds) or 'nothing'}"
        return [head] + (json_shape(v[0], depth - 1, pad + '  ')[1:] if v and depth > 0 and isinstance(v[0], (dict, list)) else [])
    if isinstance(v, str):
        return [f"{pad}str {v[:40]!r}{' (JSON text: json.loads it first)' if v.lstrip()[:1] in ('{', '[') else ''}"]
    return [f'{pad}{type(v).__name__} {v!r}'[:80]]

def json_get(v, path):
    """(value, '') at a dotted path (key, list index, or key=value: the first list item whose key holds value as JSON spells it), else (None, the
    segment that missed); the longest run of segments matches first (dotted keys usage.context.x, dotted values path=a/b.py)."""
    segs, i = [s for s in path.split('.') if s], 0
    while i < len(segs):
        for j in range(len(segs), i, -1):
            seg = '.'.join(segs[i:j])
            k, eq, want = seg.partition('=')
            if isinstance(v, list) and eq:
                hit = [x for x in v if isinstance(x, dict) and k in x and (x[k] if isinstance(x[k], str) else json.dumps(x[k])) == want]
            elif isinstance(v, list) and re.fullmatch(r'-?\d+', seg):
                hit = [v[int(seg)]] if -len(v) <= int(seg) < len(v) else []
            else:
                hit = [v[seg]] if isinstance(v, dict) and seg in v else []
            if hit:
                v, i = hit[0], j
                break
        else:
            return None, segs[i]
    return v, ''

def shape_get(doc, paths):
    """Print each --get path's value, capped near usage.context.bigResultTokens (an agent's own field-printing script: 12 results of 5.7k tokens, usage -Context 12-22)."""
    try:
        from _kit.params import num as pnum
        cap = int(pnum('usage.context.bigResultTokens') or 8000) * 3   # ~3 characters a token of indented JSON
    except Exception:
        cap = 24000
    rc = 0
    for p in (x.strip() for x in paths.split(',') if x.strip()):   # a comma inside a key or value cannot be named
        if cap <= 0:
            print(f'== {p}: not shown, the output cap is reached (ask for it alone)')
            rc = 1
            continue
        v, miss = json_get(doc, p)
        if miss:
            print(f'== {p}: no {miss!r} (kitbag.py shape <file> lists the keys)')
            rc = 1
            continue
        t = v if isinstance(v, str) else json.dumps(v, indent=1, ensure_ascii=False)
        print(f'== {p}\n{t[:cap]}' + (f'\n... {len(t) - cap} more characters cut: a deeper --get path' if len(t) > cap else ''))
        cap = max(0, cap - len(t) - len(p) - 4)
    return rc

def cmd_shape(a):
    """shape <file|-> [--depth 3] [--get <path>[,<path>]]: the type tree of a JSON file (several documents or JSON lines: each counted, the first
    shown); --get: only those values of the first, e.g. agents.id=B-1.findings."""
    flags, rest = parse_opts(a, ('--depth', '--get'))
    src = rest[0] if rest else '-'
    if src != '-' and not osp.isfile(src):
        print(f'shape: no file {src}')
        return 2
    if src == '-':
        text = sys.stdin.read()
    else:
        with open(src, encoding='utf-8-sig', errors='replace') as fh:
            text = fh.read()
    first, n, i, dec, ws = None, 0, 0, json.JSONDecoder(), re.compile(r'\s*')
    while (i := ws.match(text, i).end()) < len(text):   # match from i: no copy of the rest per document (JSON lines stay linear)
        try:
            doc, i = dec.raw_decode(text, i)
        except ValueError as e:
            print(f'shape: not JSON at char {i} ({e}); text: {text[i:i + 200]!r}')
            return 1
        first, n = (doc if n == 0 else first), n + 1
    if not n:
        print('shape: empty input')
        return 1
    if flags.get('--get'):
        return shape_get(first, flags['--get'])
    print(f'{n} JSON document(s); the first:' if n > 1 else 'one JSON document:')
    print('\n'.join(json_shape(first, int(flags.get('--depth') or 3))))
    return 0

# ---- popups: name the program behind a console window on the desktop (Windows Terminal's default-terminal handoff)
def _k32():
    """kernel32 / user32 with argtypes and restype set (64-bit handles and pointers kept whole)."""
    import ctypes
    from ctypes import wintypes as w
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32   # arch-ok: cmd_popups calls it on os.name == 'nt' only
    for fn, args, res in [('CreateToolhelp32Snapshot', [w.DWORD, w.DWORD], w.HANDLE), ('Process32FirstW', [w.HANDLE, ctypes.c_void_p], w.BOOL),
                          ('Process32NextW', [w.HANDLE, ctypes.c_void_p], w.BOOL), ('CloseHandle', [w.HANDLE], w.BOOL),
                          ('OpenProcess', [w.DWORD, w.BOOL, w.DWORD], w.HANDLE), ('QueryFullProcessImageNameW', [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)], w.BOOL),
                          ('FreeConsole', [], w.BOOL), ('AttachConsole', [w.DWORD], w.BOOL), ('GetConsoleWindow', [], w.HWND)]:
        getattr(k32, fn).argtypes, getattr(k32, fn).restype = args, res
    u32.IsWindowVisible.argtypes, u32.IsWindowVisible.restype = [w.HWND], w.BOOL
    return ctypes, w, k32, u32

def _procs():
    """{pid: (ppid, exe name)} from one Toolhelp snapshot (no WMI: a 250 ms poll stays cheap)."""
    ctypes, w, k32, _ = _k32()
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                    ('threads', w.DWORD), ('ppid', w.DWORD), ('prio', ctypes.c_long), ('flags', w.DWORD), ('exe', ctypes.c_wchar * 260)]
    snap, e, out = k32.CreateToolhelp32Snapshot(2, 0), Entry(), {}
    e.size = ctypes.sizeof(Entry)
    more = k32.Process32FirstW(snap, ctypes.byref(e))
    for _ in range(1 << 20):   # bound: more processes than any machine runs
        if not more:
            break
        out[e.pid] = (e.ppid, e.exe)
        more = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out

def _exe_path(pid):
    ctypes, w, k32, _ = _k32()
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else ''

def _console_app(path, cache={}):
    """True for a console-subsystem exe (PE optional header Subsystem 3): only those get a console window."""
    if path not in cache:
        try:
            with open(path, 'rb') as f:
                head = f.read(4096)
            pe = int.from_bytes(head[0x3C:0x40], 'little')
            cache[path] = head[:2] == b'MZ' and int.from_bytes(head[pe + 0x5C:pe + 0x5E], 'little') == 3
        except (OSError, ValueError):
            cache[path] = False
    return cache[path]

def _visible_console(pid):
    """True when pid's console has a visible window (attach, read, detach); hidden and no-window consoles have none."""
    _, _, k32, u32 = _k32()
    vis = False
    k32.FreeConsole()
    try:
        if k32.AttachConsole(pid) and (hw := k32.GetConsoleWindow()):
            vis = bool(u32.IsWindowVisible(hw))
    finally:
        k32.FreeConsole()
        k32.AttachConsole(0xFFFFFFFF)   # ATTACH_PARENT_PROCESS: back on the caller's console
    return vis

POPUPS_LOG_MB = 1   # popups.log rotates to popups.log.1 past this size

def cmd_popups(a):
    """popups [--minutes 30] | --exe <path>: on each OpenConsole -Embedding (svchost starts it: a new visible console handed to
    Windows Terminal), log the console programs that got a console of their own (a new conhost child) in the 4 s before; CULPRIT
    = the one whose console window is visible. --exe: console | gui for one program."""
    flags, _ = parse_opts(a, ('--minutes', '--exe'))
    if flags.get('--exe'):
        if not osp.isfile(flags['--exe']):
            print(f"popups: no such file {flags['--exe']}", file=sys.stderr)
            return 2
        print('console' if _console_app(flags['--exe']) else 'gui')
        return 0
    try:
        mins = float(flags.get('--minutes') or 30)
        if not 0 <= mins < float('inf'):   # also nan
            raise ValueError
    except ValueError:
        print('usage: kitbag.py popups [--minutes <n >= 0>] | --exe <path>', file=sys.stderr)
        return 2
    if os.name != 'nt':
        print('popups: Windows only (the default-terminal handoff); other OSes open no console window for a background child')
        return 0
    end, log, hits = time.time() + 60 * mins, osp.join(kit_path('logs', create=True), 'popups.log'), 0
    seen, born = _procs(), {}
    while time.time() < end:   # bounded by --minutes
        time.sleep(0.25)
        now, cur = time.time(), _procs()
        fresh = [p for p in cur if p not in seen]
        for pid in fresh:
            born[pid] = (now, cur[pid][0], cur[pid][1], _exe_path(pid))
        seen = cur
        born = {p: b for p, b in born.items() if now - b[0] <= 6}
        for pid in fresh:
            if born[pid][2].lower() != 'openconsole.exe' or cur.get(born[pid][1], (0, ''))[1].lower() != 'svchost.exe':
                continue
            chain = lambda p: ' <- '.join(n for n in [cur.get(p, (0, '?'))[1], cur.get(cur.get(p, (0, ''))[0], (0, '?'))[1]])
            sus = [(q, b) for q, b in born.items() if now - b[0] <= 4 and b[2].lower() not in ('conhost.exe', 'openconsole.exe') and b[3]
                   and _console_app(b[3]) and any(c[1] == q and c[2].lower() == 'conhost.exe' for c in born.values())]
            time.sleep(1.5)   # the client attaches to the handed-off console after it starts; param-ok: settle pause
            hit = {q for q, b in sus if _visible_console(q)}
            rows = [f"{time.strftime('%Y-%m-%dT%H:%M:%S')} WINDOW OpenConsole {pid}: {len(hit)} culprit(s) of {len(sus)} suspect(s)"] + [
                f"  {'CULPRIT' if q in hit else 'suspect'} {b[2]} {q} {b[3]} <- {chain(b[1])}" for q, b in sorted(sus, key=lambda x: x[0] not in hit)]
            hits += 1
            try:
                print('\n'.join(rows), flush=True)
            except OSError:   # a console stdout can go stale after the attach probe: the log has it
                pass
            if osp.isfile(log) and osp.getsize(log) > POPUPS_LOG_MB << 20:
                os.replace(log, log + '.1')
            with open(log, 'a', encoding='utf-8') as fh:
                fh.write('\n'.join(rows) + '\n')
    print(f'popups: {hits} window(s) in {mins:g} min; log {log}')
    return 0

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
COMMANDS = {'cost': cmd_cost, 'release': cmd_release, 'faults': cmd_faults, 'shape': cmd_shape, 'popups': cmd_popups, 'tools': cmd_tools, 'rules': cmd_rules}
ARGS = {'audit': ({'--fix', '--fill', '--ack-caps'}, {'--kit', '--json'}, False), 'cost': ({'--steps', '--json', '--waits'}, set(), True),
  'release': ({'--tag', '--publish'}, set(), False), 'faults': ({'--json', '--all'}, {'--n', '--days'}, False), 'shape': (set(), {'--depth', '--get'}, False), 'popups': (set(), {'--minutes', '--exe'}, False),
  'tools': ({'--json', '--write', '--deploy'}, {'--filter', '--file', '--days'}, False), 'rules': ({'--json', '--write'}, set(), False)}
