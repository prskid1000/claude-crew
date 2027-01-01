"""Plain bossy setup: git hooks path, origin protection, .git/info/exclude, memory flags, allow-list,
runtime folders, the OS task claude-crew-heartbeat (os_timer.py), missing local files from kit.example.json; setup_check.setup routes the flagless and -Exclude/-Allow/... forms here.
Usage: python -X utf8 <kit>/kitlib/bossy/bossy.py setup [-WriteLocal] [-Quiet] | -Allow | -Exclude | -BrowserPolicy [-Undo] [-Clean]
Writes settings.local.json, .git/info/exclude, missing *.local.* files (-WriteLocal); never logs in. Exit codes: 0 (ps1: problems are lines).
Sections: L12-77 local settings · L80-134 allow-list · L137-188 exclude · L191-278 setup"""
import json, os, re, sys
import os.path as osp

from _kit import config, host, jsonio, params, paths, proc


# ---- local settings: settings.local.json reads and writes (ConvertTo-Json -Depth 20, WriteAllText: no final newline)
def _linked(kit):
    """A linked kit worktree (git-dir != common dir): generated files live only in the main clone."""
    gd, cd = proc.git_out(kit, 'rev-parse', '--path-format=absolute', '--git-dir'), proc.git_out(kit, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return bool(gd and cd and gd != cd)


def hooks_on(kit):
    """core.hooksPath is .githooks (the pre-commit / pre-push gates run)."""
    return proc.git_out(kit, 'config', 'core.hooksPath', timeout=15) == '.githooks'


def protect_bad(kit=None):
    """The kit-protect rows setup recorded that are not ok / set / skip; ['unchecked'] when it recorded none."""
    pf = paths.kit_path('kit-protect', kit=kit)
    rows = [x for x in (jsonio.read_text(pf) or '').splitlines() if x.strip()] if osp.exists(pf) else []
    return [x for x in rows if not re.match(r'^\S+ (ok|set|skip)', x)] if rows else ['unchecked']


def hides_tracked(kit, line):
    """The tracked files one .git/info/exclude line hides (pre-push refuses them)."""
    return proc.git_lines(kit, 'ls-files', '-c', '-i', f'--exclude={line}')


def hiding_lines(kit, lines):
    """Those of lines that hide a tracked file, by halves: a git call per line of a long list took over 120 s on a full machine."""
    if not lines or not proc.git_out(kit, 'ls-files', '-c', '-i', *(f'--exclude={x}' for x in lines)):
        return []
    half = len(lines) // 2
    return hiding_lines(kit, lines[:half]) + hiding_lines(kit, lines[half:]) if half else lines


def _read_local(sl):
    """settings.local.json as a dict ({} when absent, None when not valid JSON)."""
    if not osp.exists(sl):
        return {}
    try:
        v = json.loads(jsonio.read_text(sl) or '')
        return v if isinstance(v, dict) else None
    except ValueError:
        return None


def _write_json(f, o, final_newline=False):
    text = json.dumps(o, indent=2, ensure_ascii=False) + ('\n' if final_newline else '')
    jsonio.write_atomic(f, text.replace('\n', os.linesep))   # os.linesep: CRLF on Windows, as ConvertTo-Json there


def set_memory(kit):
    """Set-Memory: settings.json turns auto memory off; kit.local.json memory.keepDefault opts back in -> a line or None."""
    cfg = jsonio.read_json(config.conf().config_file, None)
    keep = bool(isinstance(cfg, dict) and isinstance(cfg.get('memory'), dict) and cfg['memory'].get('keepDefault'))
    if _linked(kit):
        return None
    sl = osp.join(kit, 'settings.local.json')
    s = _read_local(sl)
    if s is None:
        return 'settings.local.json is not valid JSON: autoMemoryEnabled unchecked'
    if keep == (s.get('autoMemoryEnabled') is True):
        return None
    if keep:
        s['autoMemoryEnabled'] = True
    else:
        s.pop('autoMemoryEnabled', None)
    _write_json(sl, s)
    return f"memory: auto memory {'on (memory.keepDefault)' if keep else 'off (settings.json)'} in settings.local.json; from the next session"


# ---- allow-list: vendor CLI allows into settings.local.json from the configured adapters
def allow_catalogue():
    """Build default command allow-list entries for configured git host CLI and report backend."""
    cat, builtin = {}, host.builtin_cli()
    for hx in host.host_cli():
        own = next((k for k, v in builtin.items() if v == hx), '')
        allow = hx.get('allow') or [f"{hx.get('noun')} *", 'auth status*']
        cat[f"host:{own or hx.get('type') or host.host_type()}"] = [f"PowerShell({hx.get('exe')} {a})" for a in (allow if isinstance(allow, list) else [allow])]
    cat['report:gdocs'] = ['PowerShell(gws drive files export *)']
    return cat


_RETIRED = re.compile(r"PowerShell\((?:& '?|python3? )\*\.claude[\\/]skills[\\/]\*\)")   # ref-ok: the kit's own old allow rules, either slash: setup takes them out


def _unused_path(kit, rule):
    """The kit path a person's own shell rule names when no kit command needs it (not Bash on skills/, or a script that is gone), else None."""
    m = re.match(r'''(PowerShell|Bash)\(.*?([^\s"'()=]*\.claude)[\\/]((?:skills|kitlib)[\\/][\w.\\/-]*)(\*?)''', rule)   # path characters only: what follows can be a secret
    if not m:
        return None
    root = re.sub(r'^/([A-Za-z])/', r'\1:/', m.group(2).replace('\\', '/'))
    if re.match(r'[~$/%]|[A-Za-z]:', root) and osp.normcase(osp.normpath(root)) != osp.normcase(osp.normpath(kit)):
        return None   # another .claude folder (the person's own skills)
    rel = m.group(3).replace('\\', '/')
    gone = not m.group(4) and not osp.exists(osp.join(kit, rel))
    return rel if gone or (m.group(1) != 'Bash' and rel.startswith('skills/')) else None


def set_allow_list(kit):
    """Merge generated allow-list entries for host and report backend while preserving user entries -> a line: what changed, and
    which own rules look unused (their kit path only: a rule can hold a secret)."""
    if _linked(kit):
        return 'allow: a linked kit worktree - generated only in the main clone'
    cat = allow_catalogue()
    m = re.match(r'^(?:\w+://)?(?:[^@/]+@)?([^/:]+)', proc.git_out(kit, 'remote', 'get-url', 'origin'))
    on = list(dict.fromkeys([f'host:{host.host_type()}', f"host:{host.host_kind(m.group(1)) if m else ''}", f'report:{config.conf().report_type}']))
    want = [x for k in on if k in cat for x in cat[k]]
    every = [x for v in cat.values() for x in v]
    sl = osp.join(kit, 'settings.local.json')
    s = _read_local(sl)
    if s is None:
        return 'allow: settings.local.json is not valid JSON: allow-list not written (fix the file, then re-run setup -Allow)'
    if not s.get('permissions'):
        s['permissions'] = {}
    old = [x for x in (s['permissions'].get('allow') or []) if x]
    new = [x for x in old if x in want or not (x in every or _RETIRED.fullmatch(x))] + [x for x in want if x not in old]
    left = [p for p in (_unused_path(kit, x) for x in new if x not in want) if p]
    tail = f"; left: {len(left)} own rule(s) that look unused, yours to drop: {', '.join(dict.fromkeys(left))}" if left else ''
    if old == new:
        return f'allow: settings.local.json unchanged{tail}'
    s['permissions']['allow'] = new
    _write_json(sl, s)
    n, gone = len(want), [x for x in old if x not in new]
    return (f"allow: {n} generated entr{'y' if n == 1 else 'ies'} in settings.local.json ({', '.join(k for k in on if k in cat)})"
            + (f"; dropped {len(gone)} unused: {', '.join(gone)}" if gone else '') + tail)


# ---- exclude: kit.local.json localOnly + org skill links -> one managed block in .git/info/exclude
_BEGIN = '# >>> kit localOnly (managed by kitlib/bossy/bossy.py setup; edit kit.local.json "localOnly" instead)'
_END = '# <<< kit localOnly'


def update_exclude(kit):
    """Update-Exclude -> lines (the block written, tracked-file lines dropped) or a refusal."""
    if not osp.exists(osp.join(kit, '.git')):
        return ['not a git clone: no .git/info/exclude']
    ex = proc.git_out(kit, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude')
    if not ex:
        return ['git rev-parse --git-path info/exclude failed: excludes not written']
    os.makedirs(osp.dirname(ex), exist_ok=True)
    kl, ps = config.conf().config_file, []
    if osp.exists(kl):
        try:
            ps = [str(x).replace('\\', '/').strip('/') for x in (json.loads(jsonio.read_text(kl) or '') or {}).get('localOnly') or [] if x]
        except ValueError as e:
            return [f'kit.local.json is not valid JSON: {e}']
    sk = osp.join(config.conf().org_dir, 'skills')
    org = [f'skills/{n}' for n in (sorted(os.listdir(sk)) if osp.isdir(sk) else []) if osp.isfile(osp.join(sk, n, 'SKILL.md')) and not proc.git_out(kit, 'ls-files', '--', f'skills/{n}')]
    ps = list(dict.fromkeys(ps + org))   # org skill links (Update-KitOrgSkills); a kit-tracked one stays
    old = ''
    if osp.exists(ex):
        with open(ex, encoding='utf-8-sig', errors='replace', newline='') as fh:   # Get-Content -Raw: line ends kept
            old = fh.read()
    rest = re.sub(r'(?s)\r?\n?# >>> kit localOnly[^\n]*.*?' + re.escape(_END) + r'\r?\n?', '\n', old).rstrip()
    dropped, keep = [], []
    batches = [[]]   # under the Windows command-line cap; a ! line alone hides nothing
    for p in [x.strip() for x in re.split(r'\r?\n', rest) if x.strip() and not x.strip().startswith(('#', '!'))]:
        if batches[-1] and sum(len(b) + 11 for b in batches[-1]) + len(p) > 6000:
            batches.append([])
        batches[-1].append(p)
    hides = {x for b in batches for x in hiding_lines(kit, b)}
    for ln in re.split(r'\r?\n', rest):   # a line outside the block hiding a tracked file blocks pushes (pre-push LOCAL FILE)
        t = ln.strip()
        if t in hides:
            dropped.append(t)
        else:
            keep.append(ln)
    rest = '\n'.join(keep).rstrip()
    block = f'{_BEGIN}\n' + '\n'.join(f'/{p}' for p in ps) + f'\n{_END}' if ps else ''
    new = '\n\n'.join(x for x in (rest, block) if x)
    new = new + '\n' if new else ''
    out = []
    if new != old:
        with open(ex, 'w', encoding='utf-8', newline='') as fh:
            fh.write(new)
        out.append(f'excluded {len(ps)} localOnly path(s) in {ex}')
    if dropped:
        out.append(f"dropped .git/info/exclude line(s) hiding tracked files: {', '.join(dropped)}")
    return out


# ---- setup: the flagless form (and its -Exclude / -Allow / -BrowserPolicy short forms)
def prune(o, org, path=''):
    """kit.example.json minus '_' keys, null samples and every key the org layer sets: a copied sample never hides an org value."""
    out = {}
    for k, v in o.items():
        key = f'{path}.{k}' if path else k
        if k.startswith('_') or v is None or (key != 'configVersion' and config.cfg_at(org, key) is not None and not (isinstance(v, dict) and v)):
            continue   # configVersion: the file's own version (kitbag.py migrate), never an org value
        sub = prune(v, org, key) if isinstance(v, dict) else v
        if sub or not isinstance(v, dict) or not v:   # a map emptied by the prune goes; an empty sample map stays
            out[k] = sub
    return out


def _origin_protection():
    try:
        from bossy.lib.supervise_resources import set_origin_protection
    except ImportError:
        return ['protect: failed: set_origin_protection (supervise_resources) not on this branch']
    return list(set_origin_protection() or [])


PHONES = {'lanes': [{'port': 5556, 'name': 'Falcon'}], 'app': {'kind': 'react-native', 'package': '<app package id>', 'appDir': '<folder of the app repo>', 'branch': 'main'}}   # a stub: one emulator lane


def run_setup(exclude=False, quiet=False, write_local=False, allow=False, browser_policy=False, undo=False, clean=False):
    """Configure git hooks, excludes, allow-list, and local files (`bossy.py setup`), printing status unless -Quiet."""
    from bossy.lib import hooks
    kit, bad = config.conf().kit, []
    def say(s):
        if s and not quiet:
            print(s)
    if allow:
        say(set_allow_list(kit))
        return 0
    if not exclude:
        for x in hooks.run('setup_lines', undo=undo, clean=clean):
            say(x)
            bad += [x] if re.search(r': NOT linked|: clone of ', str(x)) else []
        if browser_policy:
            return 0
    if exclude:
        for x in update_exclude(kit):
            say(x)
        say(set_memory(kit))
        return 0
    if not osp.exists(osp.join(kit, '.git')):
        print(f'WARNING: {kit} is not a git clone: install per README "Quick start"', file=sys.stderr)
    else:
        if not hooks_on(kit):
            proc.git(kit, 'config', 'core.hooksPath', '.githooks')
            if hooks_on(kit):
                say('git: core.hooksPath = .githooks (pre-commit, pre-push, post-merge, post-rewrite on)')
            else:
                bad.append('the git hooks are off (git config core.hooksPath .githooks did not hold)')
        for x in _origin_protection():
            if not str(x).endswith(' ok'):
                say(x)
        for x in update_exclude(kit):
            say(x)
    say(set_memory(kit))
    say(set_allow_list(kit))
    from bossy.lib import os_timer
    say(os_timer.setup_line())
    for n in ('work', 'cache', 'logs'):
        paths.kit_path(n, create=True)
    say(f"runtime: {paths.kit_path('runtime')} (work/ cache/ logs/; disposable)")
    ex = config.example(kit)
    want = {'skills/crafty/kit.local.json': prune({k: v for k, v in ex.items() if k != 'localFiles'}, config.read_org_config() or {})}
    params.remove_learned_keys(want['skills/crafty/kit.local.json'])
    want.update(ex.get('localFiles') or {})
    if str(config.setting('devices.type', 'none') or 'none') == 'android':
        want['skills/phoney/swarm.config.json'] = PHONES
    for k, v in want.items():
        f = osp.join(kit, k)
        if osp.exists(f):
            continue
        if write_local:
            _write_json(f, v, final_newline=True)
            say(f'wrote {k}: fill in the <...> values (git-ignored)')
        else:
            say(f'to do: {k} is missing (setup -WriteLocal writes it, then fill it in)')
            bad.append(f'{k} is missing')
    if bad:
        print('kit not ready: ' + '; '.join(bad))
        return 1
    say('kit ready.')
    return 0
