"""setup_check: what a fresh machine needs to reach this kit's state, from config (port of lib/setup_check.py).
Usage: python -X utf8 <kit>/kitlib/bossy/bossy.py setup -Check [-Layer n,..] [-Quick] [-Json] · setup -Size [-Apply] [-Preset machineNN] [-Machine <json>] · setup -Services [-Apply] [-Detect <json>] [-Json]
  setup -FromTemplate <kit.local.json | backup> [-Root <dir>] [-Apply] · setup -Onboard -Template <file> · setup -Interview [-Answers <json | file>] · backup-local -Out <file> [-Full] [-Force]
  restore-local -In <file> [-Force]; health_lines_setup (hooks). Plain setup (-WriteLocal, -Allow, ..): bossy/lib/setup.py.
Never installs, never logs in, never prints a value from a local file; passphrase: env KIT_BACKUP_PASSPHRASE or a hidden prompt.
Exit codes: 0 ok · 1 problem; setup -Check: the count of MISSING items.
Sections: L17-291 machine+presets · L294-576 check · L579-851 services · L854-1049 template · L1052-1165 backup"""
import collections, importlib.util, json, math, os, re, shutil, socket, subprocess, sys, time, zipfile
import os.path as osp

from _kit import PY_MIN, clock, config, host, jsonio, log, os_, params, paths, proc
from _kit.config import dig as _get
from _kit.fmt import value_text as _s
from _kit.jsonio import read_json as _read


# ---- machine+presets: RAM, cores, GPU, disk -> a preset class; recommended counts (SETUP.md "Presets")
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _props(o):
    return list(o.items()) if isinstance(o, dict) else []


def _root():
    """Resolve main kit clone root where local untracked config files live (even when invoked from a worktree)."""
    return paths.main_clone(config.conf().kit)


NO_RAM = 'the RAM of this machine is not known: python -m pip install psutil, then again'


def setup_machine_info(machine=''):
    """Probe host hardware metrics {ramGB, cores, gpu, vramGB, freeGB} (or parse -Machine test JSON)."""
    if machine:
        o = json.loads(machine)
        return dict(ramGB=float(o.get('ramGB') or 0), cores=int(o.get('cores') or 8), gpu=_s(o.get('gpu')), vramGB=float(o.get('vramGB') or 0),
                    freeGB=float(500 if o.get('freeGB') is None else o['freeGB']))
    ram, gpu, vram = 0.0, '', 0.0
    try:
        import psutil
        ram = round(psutil.virtual_memory().total / 2 ** 30, 1)
    except Exception:
        pass
    nvs = proc.which('nvidia-smi')
    if nvs:
        r = proc.run_exe(nvs, ['--query-gpu=name,memory.total', '--format=csv,noheader,nounits'], 15)
        rows = [x.rsplit(',', 1) for x in r.out.splitlines() if ',' in x] if r.code == 0 else []
        gpu = ' + '.join(x[0].strip() for x in rows)
        if rows and rows[0][1].strip().isdigit():
            vram = round(int(rows[0][1].strip()) / 1024, 1)
    elif os.name == 'nt':
        r = proc.run_exe('powershell', ['-NoProfile', '-Command', '(Get-CimInstance Win32_VideoController).Name'], 20)   # ref-ok: the OS's built-in shell for one CIM query
        gpu = ' + '.join(x.strip() for x in r.out.splitlines() if x.strip()) if r.code == 0 else ''
    try:
        free = round(shutil.disk_usage(osp.splitdrive(config.conf().kit)[0] + os.sep or os.sep).free / 2 ** 30, 1)
    except OSError:
        free = 0
    return dict(ramGB=ram, cores=os.cpu_count() or 1, gpu=gpu, vramGB=vram, freeGB=free)


PACKAGES = {   # every package the kit imports, by its pip name (the test compares it with the code)
    'needed': {'psutil': 'processes, memory gate, local envs, machine size'},
    'optional': {'pytest': 'kit tests, Python repos', 'playwright': 'browser tests', 'cryptography': 'encrypted backup, API logins', 'Pillow': 'screenshots',
                 'PyYAML': 'YAML checks', 'pyflakes': 'Python name check', 'pypdf': 'PDF reports', 'opencv-python': 'video evidence', 'numpy': 'video evidence',
                 **({'pywin32': 'Android screen control'} if os.name == 'nt' else {})}}

IMPORTS = {'Pillow': 'PIL', 'PyYAML': 'yaml', 'opencv-python': 'cv2', 'pywin32': 'win32com'}   # pip name -> import name where they differ


def missing_packages():
    """PACKAGES this Python lacks: {needed: [...], optional: [...]}"""
    return {k: [n for n in v if not importlib.util.find_spec(IMPORTS.get(n, n))] for k, v in PACKAGES.items()}


def preset_name(ram):
    return 'machine16' if ram < 20 else 'machine24' if ram < 28 else 'machine32' if ram < 48 else 'machine64'


# set = dotted keys written (parents created), existing = only where the key is there (* = every child); laneShare / phoneShare of free RAM;
# no learned key (idle.graceMinutes: the learner owns it, owner 2026-12-15 P3): a preset value would pin it
_TIERS = {'models.tiers.claude.fast': 'haiku', 'models.tiers.claude.balanced': 'sonnet', 'models.tiers.claude.strong': 'opus'}
_CLOUD = {'models.runOn.*': 'cloud', 'models.local.maxConcurrent': 0}
PRESETS = {
    'machine16': dict(note='16 GB: one local lane, one browser seat, no phone beside a lane, no local model, 3 worktree slots, small-disk cleanup',
                      laneShare=0.6, phoneShare=0.25, phoneLanes=0, phoneNote='1 only while no lane runs',
                      set={'pool.size': 3, 'pool.warm': 1, 'gate.keepFreeGB': 6, 'cleanup.maxBrowserProfiles': 2,
                           'supervise.minDiskFreeGB': 40, **_TIERS, 'models.mode': 'cloud'},
                      existing={'localEnv.envs.*.lanes.max': 1, 'qa.lanes.web.parallel': 1, 'qa.lanes.api.parallel': 2, **_CLOUD}),
    'machine24': dict(note='24 GB: up to 2 lanes, 1 phone lane when at most 1 lane runs, no local model', laneShare=0.6, phoneShare=0.25, phoneLanes=1,
                      phoneNote='1 when at most 1 lane runs',
                      set={'pool.size': 5, 'pool.warm': 1, 'gate.keepFreeGB': 7, 'cleanup.maxBrowserProfiles': 3,
                           'supervise.minDiskFreeGB': 35, **_TIERS, 'models.mode': 'cloud'},
                      existing={'localEnv.envs.*.lanes.max': 2, 'qa.lanes.web.parallel': 2, 'qa.lanes.api.parallel': 3, **_CLOUD}),
    'machine32': dict(note='32 GB: 2 lanes + 2 phones, no local model (a 20 GB model does not fit beside them)', laneShare=0.6, phoneShare=0.25,
                      phoneLanes=2, phoneNote='',
                      set={'pool.size': 7, 'pool.warm': 2, 'gate.keepFreeGB': 8, 'cleanup.maxBrowserProfiles': 4,
                           'supervise.minDiskFreeGB': 30, **_TIERS, 'models.mode': 'cloud'},
                      existing={'localEnv.envs.*.lanes.max': 2, 'qa.lanes.web.parallel': 3, 'qa.lanes.api.parallel': 4, **_CLOUD}),
    'machine64': dict(note='64 GB: 3 lanes + 3 phones; a local model may run (models.local, set by hand)', laneShare=0.6, phoneShare=0.25,
                      phoneLanes=3, phoneNote='',
                      set={'pool.size': 10, 'pool.warm': 2, 'gate.keepFreeGB': 10, 'cleanup.maxBrowserProfiles': 4,
                           'supervise.minDiskFreeGB': 30, **_TIERS},
                      existing={'localEnv.envs.*.lanes.max': 3, 'qa.lanes.web.parallel': 5, 'qa.lanes.api.parallel': 5}),
}


def presets():
    """Resolve built-in setup presets merged with kit.local.json setup.presets overrides."""
    return {**json.loads(json.dumps(PRESETS)), **dict(_props(config.setting('setup.presets', None)))}


def expand_cfg_path(root, path, create=False):
    """Expand-KitCfgPath: 'a.*.b' over a dict tree -> [{path, parent, key, exists}]; a path without * creates missing parents when create."""
    parts, out = path.split('.'), []

    def step(node, i, pre):
        k = parts[i]
        if i == len(parts) - 1:
            if k == '*':
                out.extend(dict(path=pre + n, parent=node, key=n, exists=True) for n, _ in _props(node) if not n.startswith('_'))
            elif isinstance(node, dict):
                out.append(dict(path=pre + k, parent=node, key=k, exists=k in node))
            return
        keys = [n for n, v in _props(node) if not n.startswith('_') and isinstance(v, dict)] if k == '*' else [k]
        for kk in keys:
            if isinstance(node, dict) and kk not in node and create and '*' not in path:
                node[kk] = {}
            if isinstance(_get(node, kk), dict):
                step(node[kk], i + 1, pre + kk + '.')
    step(root if isinstance(root, dict) else {}, 0, '')
    return out


def cfg_num(root, path, default):
    m = next((x for x in expand_cfg_path(root, path) if x['exists']), None)
    return m['parent'][m['key']] if m else default


def cfg_list(root, path):
    v = cfg_num(root, path, None)
    return [x for x in (v if isinstance(v, list) else [v]) if x]


def lane_gb(cfg, env):
    """Estimate RAM requirement in GB per additional lane for env based on service definitions or defaults."""
    sv = [x for x in (_get(env, 'services') or []) if x] or [x for x in (_get(cfg, 'localEnv', 'defaults', 'services') or []) if x]
    total = sum(float(_get(x, 'ramGB') or 0) for x in sv)
    return 6.0 if total < 1 else total


def size_plan(cfg, mc, preset=''):
    """Compute read-only sizing recommendations {key, current, rec, why, sec} from machine specs and config."""
    if not mc['ramGB']:   # 0 would size for the smallest machine
        raise ValueError(NO_RAM)
    ps = presets()
    preset = preset or preset_name(mc['ramGB'])
    pr = ps.get(preset)
    if not pr:
        raise ValueError(f"preset '{preset}' unknown (have: {', '.join(ps)})")
    keep = float(_get(pr, 'set', 'gate.keepFreeGB') or max(6.0, 0.15 * mc['ramGB']))
    avail, rows = max(0.0, mc['ramGB'] - keep), []
    small = 0 < mc['freeGB'] < 100
    share = float(pr.get('laneShare') or 0.6)
    for sec in ('set', 'existing'):
        for key, val in _props(pr.get(sec)):
            ms = expand_cfg_path(cfg, key)
            if not ms and sec == 'set' and '*' not in key:
                ms = [dict(path=key, exists=False)]
            for m in ms:
                cur = m['parent'][m['key']] if m['exists'] else None
                rec, why = val, f'preset {preset}'
                if key == 'pool.size' and small:
                    rec = min(rec, 3)
                    why += f"; disk {_s(mc['freeGB'])} GB free: 3 slots"
                if key == 'pool.warm' and small:
                    rec = min(rec, 1)
                if key == 'localEnv.envs.*.lanes.max':
                    envs = _get(cfg, 'localEnv', 'envs')
                    nl = max(1, sum(1 for _, v in _props(envs) if _get(v, 'lanes')))
                    gb = lane_gb(cfg, _get(envs, m['path'].split('.')[2]))
                    cap = max(1, math.floor((share * avail / nl) / gb))
                    if cap < rec:
                        rec = cap
                        why += f'; RAM cap: {_s(round(avail, 1))} GB x {_s(share)} / {nl} env(s) / {_s(round(gb, 1))} GB a lane'
                rows.append(dict(key=m['path'], current=cur, rec=rec, why=why, sec=sec))
    ek = ['gate.kindGB.emulator'] + [o for o, n in params._RENAMED.items() if n == 'gate.kindGB.emulator']   # a template's old key too
    pg = float(next((v for v in (cfg_num(cfg, k, None) for k in ek) if v), None) or params.param('gate.kindGB.emulator'))
    pl = min(int(pr.get('phoneLanes') or 0), math.floor(float(pr.get('phoneShare') or 0.25) * avail / pg))
    if _s(_get(cfg, 'devices', 'type')) not in ('', 'none'):
        sw = osp.join(config.conf().kit, 'skills', 'phoney', 'swarm.config.json')
        cnt = len(_get(_read(sw), 'lanes') or []) if osp.exists(sw) and _read(sw) is not None else None
        rows.append(dict(key='swarm.config.json lanes', current=cnt, rec=pl, why=f"preset {preset}; {_s(pg)} GB a phone; {pr.get('phoneNote') or ''}", sec='existing'))
    return dict(preset=preset, machine=mc, keepFreeGB=keep, note=_s(pr.get('note')), rows=rows)


def _live():
    """List live non-left/non-crashed board entries before modifying setup sizing."""
    d = paths.kit_path('board')
    n = 0
    for f in os.listdir(d) if osp.isdir(d) else []:
        if f.endswith('.json') and str(_get(_read(osp.join(d, f)), 'status')) not in ('left', 'crashed'):
            n += 1
    return n


def own_cfg(file):
    """kit.local.json to change and write back: {} when it is not there; there but unreadable is refused, else the write wipes it."""
    cfg = _read(file) if osp.exists(file) else {}
    if not isinstance(cfg, dict):
        raise ValueError(f'{file} is no readable JSON object: nothing written. Put the typing error right (python -m json.tool names its line), then run this again')
    return cfg


def write_cfg_file(file, cfg):
    """Back up the existing config file to <file>.bak and write the new JSON."""
    if osp.exists(file):
        shutil.copyfile(file, jsonio.bak_name(file))
    jsonio.write_atomic(file, json.dumps(cfg, indent=2, ensure_ascii=False))


def set_size_plan(cfg, plan, live):
    """Apply computed sizing plan into in-memory config, refusing modifications while agents are live."""
    out = []
    for r in plan['rows']:
        if r['key'].startswith('swarm.config.json') or (r['current'] is not None and r['current'] == r['rec']):
            continue
        if live and _num(r['current']) and _num(r['rec']) and r['rec'] < r['current']:
            out.append(f"kept   {r['key']} = {_s(r['current'])} ({live} run(s) live: raise only)")
            continue
        m = next((x for x in expand_cfg_path(cfg, r['key'], create=r['sec'] == 'set') if x['path'] == r['key']), None)
        if m:
            m['parent'][m['key']] = r['rec']
            out.append(f"set    {r['key']} = {_s(r['rec'])}")
    return out


def log_size_sets(plan, out):
    """One params-changes line per key the written plan set, who setup (a kit write, never a person's change)."""
    keys = {x.split()[1] for x in out if x.startswith('set ')}
    for r in [r for r in plan['rows'] if r['key'] in keys]:
        log.write_log('params-changes', 'change', {'key': r['key'], 'ctx': 'machine', 'from': r['current'], 'to': r['rec'], 'why': r['why'], 'who': 'setup', 'via': 'setup'})


def _row(a, b, c, d):
    return f'{a:<40} {b:<10} {c:<10} {d}'


def setup_size(apply=False, preset='', machine='', json_=False):
    """Generate and optionally apply machine-sized kit configuration (`bossy.py setup -Size`)."""
    mc, file = setup_machine_info(machine), config.conf().config_file
    cfg = own_cfg(file)
    plan = size_plan(cfg, mc, preset)
    if json_:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0
    vram = f" ({_s(mc['vramGB'])} GB)" if mc['vramGB'] else ''
    print(f"machine: {_s(mc['ramGB'])} GB RAM, {mc['cores']} cores, GPU {mc['gpu'] or 'none'}{vram}, {_s(mc['freeGB'])} GB free disk -> preset {plan['preset']}")
    print(plan['note'])
    print(_row('key', 'current', 'recommended', 'why'))
    diff = [r for r in plan['rows'] if _s(r['current']) != _s(r['rec']) and not r['key'].startswith('models.runOn.')]
    ro = [r for r in plan['rows'] if r['key'].startswith('models.runOn.') and _s(r['current']) != _s(r['rec'])]
    for r in diff:
        print(_row(r['key'], _s(r['current']), _s(r['rec']), r['why']))
    if ro:
        print(_row('models.runOn.*', f'{len(ro)} differ', _s(ro[0]['rec']), ro[0]['why']))
    print(f"{len(plan['rows']) - len(diff) - len(ro)} key(s) already match")
    if not apply:
        print(f'dry run: add -Apply to write {file} (backup next to it)')
        return 0
    live = _live()
    out = set_size_plan(cfg, plan, live)
    for x in out:
        print(x)
    wrote = any(x.startswith('set ') for x in out)
    if wrote:
        write_cfg_file(file, cfg)
        log_size_sets(plan, out)
    row = next((r for r in plan['rows'] if r['key'].startswith('swarm.config.json')), None)
    sw = osp.join(config.conf().kit, 'skills', 'phoney', 'swarm.config.json')
    if row and _num(row['current']) and row['current'] > row['rec'] and osp.exists(sw):
        if live:
            print(f"skip   swarm.config.json lanes {row['current']} -> {row['rec']}: runs are live (lower it once none runs)")
        else:
            s = _read(sw) or {}
            s['lanes'] = (s.get('lanes') or [])[:int(row['rec'])]
            write_cfg_file(sw, s)
            print(f"set    swarm.config.json lanes = {row['rec']}")
    print(f'written: {file}' if wrote else f'unchanged: {file}')
    return 0


# ---- check: layers 0-8 (SETUP.md); MISSING counts in the exit code, WARN (optional / manual to do) and MANUAL do not
LAYERS = {0: 'local files', 1: 'base tools', 2: 'CLIs and logins', 3: 'Claude Code wiring', 4: 'repos and toolchains', 5: 'local env', 6: 'phones',
          7: 'optional services', 8: 'verify'}


def _cfg_merged(kit):
    """The effective config (org < personal < machine, org _locks kept); the machine file's value when it is missing or empty."""
    cfg = _read(config.config_file())
    return config.effective() if cfg else cfg


def _http_up(url):
    import urllib.error, urllib.request
    try:
        urllib.request.urlopen(url, timeout=float(params.param('setup.httpProbeSec') or 4)).close()
        return True
    except urllib.error.HTTPError:
        return True   # any answer is up (-SkipHttpErrorCheck)
    except Exception:
        return False


def real_python(path):
    """The `python` the hooks run (settings.json) is a real interpreter: not missing, a .bat / .cmd shim or the Store stub."""
    p = str(path or '').lower().replace('\\', '/')
    if not p or p.endswith(('.bat', '.cmd')):
        return False
    if '/windowsapps/' in p:   # a Store install has its package folder beside the alias; the stub has none
        d = osp.dirname(str(path))
        return osp.isdir(d) and any(x.startswith('PythonSoftwareFoundation.Python.') for x in os.listdir(d))
    return True


def ide_ignore_missing(text, kit_name):
    """The agent-folder globs a .vscode/settings.json python.analysis.ignore lacks (JSONC: comments allowed, so no json parse)."""
    want = [f'**/{kit_name}/.runtime/**', '**/.kit-worktrees/**', '**/.worktrees/**']
    m = re.search(r'"python\.analysis\.ignore"\s*:\s*\[([^\]]*)\]', text or '')
    return [g for g in want if not m or f'"{g}"' not in m.group(1)]


PACKS = {'git': ('Git.Git', 'git', 'git'), 'python': ('Python.Python.3.12', 'python@3.12', 'python3'), 'node': ('OpenJS.NodeJS.LTS', 'node', 'nodejs npm'), 'ffmpeg': ('Gyan.FFmpeg', 'ffmpeg', 'ffmpeg'),
         'jq': ('jqlang.jq', 'jq', 'jq'), 'glab': ('GLab.GLab', 'glab', 'glab'), 'gh': ('GitHub.cli', 'gh', 'gh')}   # tool: its name for winget, brew, apt


def install_line(tool, plat=''):
    """The command that installs a base tool with this machine's package manager."""
    n = {'win32': 0, 'darwin': 1}.get(plat or sys.platform, 2)
    return ('winget install ', 'brew install ', 'sudo apt install ')[n] + PACKS.get(tool, (tool,) * 3)[n]


def set_by(key):
    """The settings file whose value of a key counts here (machine over user over org); '' when none sets it."""
    return next((f for (_, v), f in reversed(list(zip(config.layers(), config.layer_files()))) if config.cfg_at(v, key) is not None), '')


def size_fix(over):
    """The fix of counts that are too high: -Size writes this machine's file only, a value of another layer is named with its file."""
    far = [(r, f) for r in over if (f := set_by(r['key'])) and osp.normcase(f) != osp.normcase(config.config_file())]
    return '; '.join((['bossy.py setup -Size -Apply'] if len(far) < len(over) or not over else [])
                     + [f"{r['key']} is set in {f}: lower it there, or set {_s(r['rec'])} in kit.local.json" for r, f in far])


def repo_rows(cfg, kit):
    """[{ok, what, fix}] per repos[] row; no checkout path set: <reposRoot>/<name>, and the line that tells the kit (an org file knows no person's folders)."""
    root, out = _s(_get(cfg, 'reposRoot') or osp.dirname(kit)).replace(os.sep, '/').rstrip('/'), []
    for r in [x for x in (_get(cfg, 'repos') or []) if _get(x, 'name')]:
        co = _s(r.get('checkout')) or f"{root}/{r['name']}"
        there, own = osp.exists(osp.join(co, '.git')), bool(r.get('checkout'))
        fix = [] if there else [f"git clone https://{_get(cfg, 'gitHost') or '<host>'}/{_get(cfg, 'gitHostGroup') or '<group>'}/{r['name']}.git \"{co}\""]
        if not own:
            fix.append(f'add to "repos" in kit.local.json: {json.dumps({"name": _s(r["name"]), "checkout": co})} (cloned elsewhere: that path)')
        out.append({'ok': there and own, 'what': f"repo {r['name']} at {co}{'' if own else ' (no path set)'}", 'fix': '; then '.join(fix)})
    return out


def setup_items(layer=(), quick=False):
    """Collect layered readiness check items {layer, id, status, what, fix} across config, tools, host, and services."""
    items, kit = [], _root()
    cfg = _cfg_merged(kit)
    on = lambda n: not layer or n in layer

    def add(n, id_, st, what, fix=''):
        if on(n):
            items.append(dict(layer=n, id=id_, status=st, what=what, fix=_s(fix)))
    has = lambda n: bool(proc.which(n))
    pf = lambda ok: 'PASS' if ok else 'MISSING'
    # L0 local files: not in git; restore-local brings them back
    rest = 'restore-local -In <backup>, or setup -WriteLocal for a stub'
    add(0, 'L0.config', pf(cfg), 'skills/crafty/kit.local.json', f'bossy.py {rest}')
    ex = config.example(kit)
    for n, _ in _props(_get(ex, 'localFiles')):
        if not n.startswith('_'):
            add(0, 'L0.localfile', pf(osp.exists(osp.join(kit, n))), n, f'bossy.py {rest}; logins are per person, never copied')
    try:
        from bossy.lib.kit_admin import org_layer
        ol = org_layer()
    except Exception:
        ol = dict(state='none', repo='')
    add(0, 'L0.org', 'PASS' if ol['state'] == 'ok' else 'WARN' if ol['state'] == 'none' else 'MISSING',
        f"org layer ({ol['state']}{': ' + ol['repo'] if ol.get('repo') else ''})", 'bossy.py setup (clones / pulls it; SETUP.md "Org layer")')
    rd = osp.join(kit, 'rules')
    lr = any('.local.md' in f for f in (os.listdir(rd) if osp.isdir(rd) else [])) or osp.exists(osp.join(rd, 'org'))
    add(0, 'L0.rules', 'PASS' if lr else 'WARN', 'rules/org (org layer) or rules/*.local.md (personal)', f'bossy.py setup, or {rest}')
    lo = [x for x in (_get(cfg, 'localOnly') or []) if x and not osp.exists(osp.join(kit, x))]
    add(0, 'L0.localOnly', 'WARN' if lo else 'PASS', f"localOnly paths{' missing: ' + ', '.join(lo) if lo else ''}", f'bossy.py {rest}')
    add(0, 'L0.state', 'PASS' if osp.exists(osp.join(kit, '.state', 'learning.jsonl')) else 'WARN', '.state (lessons, decisions, outcomes, params)',
        f'bossy.py {rest}; a new machine starts empty')
    # L1 base tools
    if on(1):
        add(1, 'L1.git', pf(has('git')), 'git', install_line('git'))
        add(1, 'L1.python', pf(real_python(shutil.which('python'))), f'Python {PY_MIN[0]}.{PY_MIN[1]}+ (a real python.exe first on PATH, not the Store stub or a .bat shim)',
            install_line('python') + (' (pyenv-win: pyenv install 3.12, then put pyenv-win\\versions\\<v> before pyenv-win\\shims on PATH)' if os.name == 'nt' else ''))
        lack = missing_packages()
        names = [n for v in lack.values() for n in v]
        add(1, 'L1.packages', 'MISSING' if lack['needed'] else 'WARN' if names else 'PASS',
            'Python packages' + ''.join(f"; {k}: " + ', '.join(f'{n} ({PACKAGES[k][n]})' for n in v) for k, v in lack.items() if v), f"python -m pip install {' '.join(names)}")
        nv = '' if quick or not has('node') else re.sub(r'^v(\d+).*', r'\1', proc.run_exe('node', ['-v'], 20).out.strip())
        add(1, 'L1.node', pf(has('node') if quick else nv.isdigit() and int(nv) >= 18), 'Node 18+', install_line('node') + ' (or nvm install --lts)')
        add(1, 'L1.claude', 'PASS' if has('claude') else 'WARN', 'Claude Code CLI (claude)', 'npm i -g @anthropic-ai/claude-code, or the desktop app')
        add(1, 'L1.ffmpeg', 'PASS' if has('ffmpeg') else 'WARN', 'ffmpeg (optional: evidence videos, pokey media)', install_line('ffmpeg'))
        add(1, 'L1.jq', 'PASS' if has('jq') else 'WARN', 'jq (optional)', install_line('jq'))
    # L2 CLIs: the git host's CLI + its login; setup.checks adds the org's (tracker, gws, aws, ...)
    hx = host.builtin_cli().get(host.host_type() if on(2) else '') or {}
    if hx.get('exe'):
        ok = has(hx['exe'])
        add(2, 'L2.host', pf(ok), f"{hx['exe']} (git host CLI)", install_line(hx['exe']))
        if ok and not quick:
            add(2, 'L2.hostauth', pf(proc.run_probe([hx['exe'], 'auth', 'status'], 20).code == 0), f"{hx['exe']} logged in", f"MANUAL log in: {hx['exe']} auth login")
    for c in cfg_list(cfg, 'setup.checks'):
        n = int(_get(c, 'layer') or 2)
        if not on(n):
            continue
        ok = has(c['name']) if _get(c, 'name') else True
        st = 'PASS' if ok else 'WARN' if _get(c, 'optional') else 'MISSING'
        if ok and _get(c, 'verify') and not quick and proc.run_probe(c['verify'], 30, key=f"setup.checks[{_get(c, 'name') or _get(c, 'what')}].verify").code != 0:
            st = 'WARN' if _get(c, 'optional') else 'MISSING'
        add(n, f"L{n}.{_get(c, 'name') or _get(c, 'what')}", st, _s(_get(c, 'what') or _get(c, 'name')), _get(c, 'fix'))
    if on(2) and not quick and _s(_get(cfg, 'tracker', 'type')) not in ('', 'none', 'command'):   # a board column of no kit role is skipped by every move
        from crafty.lib import task_items as ti
        um, nr = ti.scopes_check()
        add(2, 'L2.trackerStatuses', 'MISSING' if um else 'WARN' if nr else 'PASS', 'tracked list statuses map to kit roles'
            + (': UNMAPPED ' + '; '.join(f"{s}: {', '.join(n)}" for s, n in um) if um else '') + (f"; not read: {', '.join(nr)}" if nr else ''),
            'crafty.py tracker roles, then tracker.statuses.<role> (org layer) or tracker.statusMap.<list>.<role>')
    # L3 Claude Code wiring
    if on(3):
        from bossy.lib import setup as setup_state   # this module's own setup() is the verb
        add(3, 'L3.hooks', pf(setup_state.hooks_on(kit)), 'git hooks (core.hooksPath .githooks)', 'python -X utf8 kitlib/bossy/bossy.py setup')
        sj = _read(osp.join(kit, 'settings.json'))
        add(3, 'L3.settings', pf(_get(sj, 'hooks', 'PreToolUse') and _get(sj, 'hooks', 'SessionStart')), 'settings.json hooks (PreToolUse guard, SessionStart health)',
            'git -C <kit> checkout settings.json')
        add(3, 'L3.allow', 'PASS' if osp.exists(osp.join(kit, 'settings.local.json')) else 'WARN', 'settings.local.json (allow-list, memory flag)', 'bossy.py setup')
        home = osp.expanduser('~')
        have = config.mcp_servers(home, osp.dirname(paths.main_clone(kit)))   # the servers Claude Code starts here
        for mn in cfg_list(cfg, 'setup.mcp'):
            add(3, 'L3.mcp', pf(_s(mn) in have), f'MCP server {mn}', f"claude mcp add {mn} ... (the org's setup note); its config file is local")
        granted = {m[1] for v in (_get(cfg, 'tools', 'roles') or {}).values() for t in (v if isinstance(v, list) else [v]) if (m := re.match(r'mcp__(.+?)(?:__|$)', _s(t)))}
        for mn in sorted(granted & set(config.mcp_servers(home, osp.dirname(paths.main_clone(kit)), untimed=True))):   # a call that hangs holds its agent 30 min
            add(3, 'L3.mcpTimeout', 'WARN', f'MCP server {mn} has no time limit: a hung call stops its agent for 30 min', f'MANUAL "timeout": 120000 (ms) in the entry of {mn} under mcpServers (~/.claude.json), then restart Claude Code')
        vs = osp.join(osp.dirname(kit), '.vscode', 'settings.json')   # IDE diagnostics on agent-written files reach the session as context (ctxcut 12-22: ~520M token-calls a day)
        if osp.exists(vs) or has('code') or osp.isdir(osp.join(home, '.claude', 'ide')):   # VS Code in use; the workspace file may not exist yet
            miss = ide_ignore_missing(jsonio.read_text(vs), osp.basename(kit))
            add(3, 'L3.ideIgnore', 'WARN' if miss else 'PASS', f".vscode/settings.json python.analysis.ignore{f' lacks {len(miss)} agent folders' if miss else ''}",
                f"MANUAL add {', '.join(miss)} to python.analysis.ignore in {vs} (created if missing)")
    # L4 repos and toolchains
    for r in repo_rows(cfg, kit):
        add(4, 'L4.repo', pf(r['ok']), r['what'], r['fix'])
    pk = osp.join(kit, 'kitlib', 'pokey')
    nm, pl, pi = osp.join(pk, 'node_modules'), osp.join(pk, 'package-lock.json'), osp.join(pk, 'node_modules', '.package-lock.json')
    stale = osp.exists(pl) and osp.exists(pi) and osp.getmtime(pl) > osp.getmtime(pi)
    add(4, 'L4.pokey', pf(osp.exists(nm) and not stale), 'kitlib/pokey node_modules (browser tests; package-lock.json newer = packages added since the install)',
        'kitbag.py migrate (moves skills/pokey/node_modules)' if osp.isdir(osp.join(kit, 'skills', 'pokey', 'node_modules')) and not osp.exists(nm)
        else 'npm install --prefix kitlib/pokey')   # no lock file in git: npm ci fails
    # L5 local env: runtimes up, sizing, browser policy, cache flush task
    if _get(cfg, 'localEnv', 'envs') and on(5):
        for n, rt in _props(_get(cfg, 'runtimes')):
            if n.startswith('_') or not _get(rt, 'isUp'):
                continue
            up = None if quick else proc.run_probe(rt['isUp'], 20, key=f'runtimes.{n}.isUp')
            is_up = bool(up and up.code == 0 and up.out.strip())
            click = bool(rt.get('needsOwnerClick')) and not is_up and not quick
            if click and rt.get('needsOwnerClickIf'):   # a probe: exit 0 + output = a person is needed
                cp = proc.run_probe(rt['needsOwnerClickIf'], 20, key=f'runtimes.{n}.needsOwnerClickIf')
                click = cp.code == 124 or (cp.code == 0 and bool(cp.out.strip()))
            noc = rt.get('needsOwnerClick')
            add(5, 'L5.runtime', 'PASS' if quick or is_up else 'WARN', f'runtime {n} running (started on lease)',
                f"MANUAL start {n}: {noc if isinstance(noc, str) else 'an owner click, e.g. UAC'}" if click else f'none: a lease starts {n} (runtimes.{n}.up, no click needed)')
        mc = setup_machine_info()
        plan = size_plan(cfg, mc) if mc['ramGB'] else {'rows': []}
        over = [r for r in plan['rows'] if _num(r['current']) and _num(r['rec']) and r['current'] > r['rec'] and re.search(r'lanes|pool.size|parallel', r['key'])]
        ov = ': over: ' + ', '.join(f"{r['key']} {_s(r['current'])} > {_s(r['rec'])}" for r in over) if over else ''
        if mc['ramGB']:
            add(5, 'L5.size', 'WARN' if over else 'PASS', f"counts fit {_s(mc['ramGB'])} GB RAM (preset {plan['preset']}){ov}", size_fix(over))
        else:
            add(5, 'L5.size', 'WARN', 'counts not checked', NO_RAM)
        pol = _get(cfg, 'browsers', 'chromePolicies')
        if os.name == 'nt' and pol:
            def reg(name):
                if os.name != 'nt':   # HKCU policies exist on Windows only
                    return False
                import winreg as wr   # arch-ok: the os.name check above returns first off Windows
                try:
                    wr.CloseKey(wr.OpenKey(wr.HKEY_CURRENT_USER, 'Software\\Policies\\' + name.replace('/', '\\')))
                    return True
                except OSError:
                    return False
            add(5, 'L5.browser', 'PASS' if any(reg(n) for n, _ in _props(pol)) else 'WARN', 'browser policies (HKCU)', 'bossy.py setup -BrowserPolicy')
        m = re.search(r'(?i)(?:-TaskName\s+|Start-ScheduledTask\s+)[\'"]?(\w+)', _s(_get(cfg, 'gate', 'cacheFlush')))
        if os.name == 'nt' and m:
            ok = proc.run_exe('schtasks', ['/Query', '/TN', m.group(1)], 20).code == 0
            add(5, 'L5.cacheTask', 'PASS' if ok else 'WARN', f'scheduled task {m.group(1)} (gate.cacheFlush)', 'register it from the org setup note (needs admin)')
        sf = osp.join(paths.state_dir(kit), 'setup-services.json')
        if osp.exists(sf):
            rec, lp = _read(sf), [] if quick else service_found('')['ports']
            for r in [x for x in (_get(rec, 'rows') or []) if _get(x, 'decision') in ('reuse', 'running')]:
                add(5, 'L5.service', 'PASS' if quick or int(r.get('port') or 0) in lp else 'WARN', f"{r['service']} ({r['kind']}) {r['decision']} on :{r['port']} still listening",
                    'bossy.py setup -Services -Apply (re-detect)')
        else:
            add(5, 'L5.services', 'WARN', 'services not inventoried (MySQL, search, cache, queue: reuse or container)', envs_from() or 'bossy.py setup -Services -Apply')
        add(5, 'L5.env', 'MANUAL', 'lane services, tenant restore (~1 GB per lane, once), masking',
            'envy.py up -Services <svc> then envy.py doctor; restore: envy.py restore -Mark <n> (db.md)')
    # L6 phones
    dt = _s(_get(cfg, 'devices', 'type'))
    if dt not in ('', 'none') and on(6):
        if dt != 'android':
            add(6, 'L6.sdk', 'MANUAL', f'devices.type {dt}: its toolchain (Xcode simulators) is checked by hand', 'xcrun simctl list devices')
        else:
            ah = os.environ.get('ANDROID_HOME')
            add(6, 'L6.sdk', pf(has('adb') or (ah and osp.exists(osp.join(ah, 'platform-tools')))), 'Android SDK platform-tools (adb) + emulator',
                'install Android Studio or cmdline-tools; set ANDROID_HOME')
            add(6, 'L6.swarm', pf(osp.exists(osp.join(kit, 'skills', 'phoney', 'swarm.config.json'))), 'skills/phoney/swarm.config.json', f'bossy.py {rest}')
            avd = os.environ.get('ANDROID_AVD_HOME') or osp.join(osp.expanduser('~'), '.android', 'avd')
            ini = osp.isdir(avd) and any(f.endswith('.ini') for f in os.listdir(avd))
            add(6, 'L6.avd', 'PASS' if ini else 'WARN', 'virtual devices from devices.avd', 'phoney.py avd create')
    # L7 optional services
    for key, what in (('media.stt.baseUrl', 'speech-to-text server'), ('models.local.baseUrl', 'local model server')):
        url = cfg_num(cfg, key, '')
        if not url or quick or not on(7):
            continue
        t0 = time.time()
        up = _http_up(_s(url))
        params.add_elapsed('setup.httpProbeSec', time.time() - t0, failed=not up)
        add(7, 'L7.service', 'PASS' if up else 'WARN', f'{what} answers ({key})', 'start it (optional; off on small machines, SETUP.md "Presets")')
    # L8 verify: run by hand
    add(8, 'L8.tests', 'MANUAL', 'kit tests, lint, parity', "the dashboard server's sweep while idle (runs the essential kit tests once); "
        'python -X utf8 kitlib/bossy/kitbag.py lint; python -X utf8 kitlib/bossy/kitbag.py parity')
    add(8, 'L8.heartbeat', 'MANUAL', 'heartbeat: one recurring durable session cron (bossy E1)', 'bossy.py health prints the CronCreate call')
    if on(8):
        from bossy.lib import os_timer
        add(8, 'L8.timer', *os_timer.check_row())
    return items


def setup_check(layer='', quick=False, json_=False):
    """Run setup readiness checks by layer and return count of MISSING items."""
    ls = [int(x) for x in re.split(r',', layer or '') if re.fullmatch(r'\d', x.strip() or 'x')]
    items = setup_items(ls, quick)
    miss = sum(1 for i in items if i['status'] == 'MISSING')
    warn = sum(1 for i in items if i['status'] == 'WARN')
    if json_:
        print(json.dumps(items, indent=2, ensure_ascii=False))
        return miss
    groups = {}
    for i in items:
        groups.setdefault(i['layer'], []).append(i)
    for n, g in groups.items():
        print(f'-- layer {n}: {LAYERS[n]}')
        for i in g:
            print(f"{i['status']:<7} {i['id']:<14} {i['what']}{'  -> ' + i['fix'] if i['status'] != 'PASS' and i['fix'] else ''}")
    print(f'setup -Check: {miss} missing, {warn} warn (MANUAL rows are steps for a person; nothing was installed or logged in)')
    return miss


def health_lines_setup():
    """Return one-line cached setup status summary for SessionStart health without network/probes."""
    wm = config.setting('workModes') or {}
    wm = wm if isinstance(wm, dict) else {}
    you = [f"you: mode {wm.get('active') or 'none'} · roles {', '.join(wm.get('roles') or []) or 'not chosen'}"
           + ('' if wm.get('roles') else ' (say "set me up": SETUP.md "Interview")')]   # owner 2026-12-09: mode and role at session start
    try:
        m = [i for i in setup_items([0, 1, 3, 4], quick=True) if i['status'] == 'MISSING']
    except Exception:
        return you
    return you + ([f"setup: {len(m)} missing ({', '.join(i['what'].split(' at ')[0].split(' (')[0] for i in m[:5])}): bossy.py setup -Check"] if m else [])


# ---- services: what the lanes expect (localEnv services) vs what this machine already runs; reuse / docker / conflict, never touching a user's service
SVC_KINDS = {'mysql': r'(?i)mysql|maria|\bdb\b', 'elastic': r'(?i)elastic|opensearch|\bes\b', 'redis': r'(?i)redis|valkey', 'queue': r'(?i)rabbit|kafka|activemq|\bmq\b',
             'mail': r'(?i)mail|smtp'}
SVC_PORTS = {'mysql': 3306, 'elastic': 9200, 'redis': 6379, 'queue': 5672, 'mail': 1025}
SVC_WIN = {'mysql': r'(?i)mysql|maria', 'elastic': r'(?i)elastic|opensearch', 'redis': r'(?i)redis|redis-|memurai', 'queue': r'(?i)rabbit|kafka', 'mail': r'(?i)mail'}


def svc_exe(s):
    """Extract executable name from a service start command string."""
    c = _s(_get(s, 'start')).strip()
    m = re.match(r'^"([^"]+)"', c) or re.match(r'^(\S+)', c)
    return m.group(1) if m else ''


def svc_kind(s):
    """Classify service kind from configured service name or executable program."""
    for t in (_s(_get(s, 'name')), re.split(r'[\\/]', svc_exe(s))[-1]):
        if t:
            k = next((k for k, rx in SVC_KINDS.items() if re.search(rx, t)), None)
            if k:
                return k
    return None


def envs_from():
    """Why -Services finds nothing to do: the lanes stand in another settings file than this machine's; '' when they do not."""
    f = '' if _get(_read(config.config_file()), 'localEnv', 'envs') else set_by('localEnv.envs')
    return f and f'localEnv.envs is set in {f}: copy the envs this machine runs into kit.local.json, then bossy.py setup -Services -Apply'


def service_want(cfg):
    """Collect expected service port/kind requirements across configured envs and lanes."""
    seen = {}
    dflt = _get(cfg, 'localEnv', 'defaults')
    for en, e in _props(_get(cfg, 'localEnv', 'envs')):
        if en.startswith('_'):
            continue
        sv = [x for x in (_get(e, 'services') or []) if x] or [x for x in (_get(dflt, 'services') or []) if x]
        dbp = _get(e, 'db', 'port')
        dbp = _get(dflt, 'db', 'port') if dbp is None else dbp
        for x in sv:
            kind = svc_kind(x)
            if not kind:
                continue
            port = int(x['port']) if re.fullmatch(r'\d+', _s(x.get('port'))) else int(dbp) if kind == 'mysql' and re.fullmatch(r'\d+', _s(dbp)) else None
            k = f"{en}/{_s(x.get('name'))}"
            seen.setdefault(k, dict(env=en, service=_s(x.get('name')), kind=kind, port=port, external=bool(x.get('external')),
                                    managed=bool(x.get('start')) and not x.get('external'), ramGB=float(x.get('ramGB') or 0), version=_s(x.get('version')), exe=svc_exe(x)))
    return list(seen.values())


def port_version(kind, port):
    """Probe unauthenticated service version banner on port (returns '' if login required or mismatched)."""
    try:
        if kind == 'elastic':
            import urllib.request
            with urllib.request.urlopen(f'http://127.0.0.1:{port}', timeout=float(params.param('setup.httpProbeSec') or 4)) as r:
                return _s(_get(json.loads(r.read().decode('utf-8', 'replace')), 'version', 'number'))
        if kind not in ('mysql', 'redis'):
            return ''
        with socket.create_connection(('127.0.0.1', port), timeout=2) as sk:   # param-ok: hang bound
            sk.settimeout(2)
            if kind == 'redis':
                sk.sendall(b'INFO server\r\n')
            buf = sk.recv(256)
        if kind == 'redis':
            m = re.search(r'redis_version:(\S+)', buf.decode('ascii', 'replace'))
            return m.group(1) if m else ''
        if len(buf) > 5 and buf[4] == 10:   # protocol 10: version string up to the first NUL
            e = buf.find(b'\0', 5)
            if e > 5:
                return re.sub(r'^5\.5\.5-', '', buf[5:e].decode('ascii', 'replace'))
    except Exception:
        pass
    return ''


def service_found(fixture='', want=None):
    """Discover local listening ports, Windows services, Docker containers, and WSL distros (-Detect overrides)."""
    if fixture:
        f = json.loads(fixture)
        return dict(ports=[int(x) for x in f.get('ports') or []], services=list(f.get('services') or []), docker=list(f.get('docker') or []),
                    dockerUp=True if f.get('dockerUp') is None else bool(f['dockerUp']), wsl=list(f.get('wsl') or []), versions=f.get('versions') or {},
                    procs=f.get('procs') or {}, paths=f.get('paths') or {})
    ports, svc, dk, wsl, ver, procs, pths, dk_up = [], [], [], [], {}, {}, {}, False
    if os.name == 'nt':
        import psutil
        for r in os_.tcp_rows():
            pt = r['LocalPort']
            if r['State'] == 'LISTENING' and pt not in ports:
                ports.append(pt)
                try:
                    p = psutil.Process(r['OwningProcess'])
                    procs[str(pt)] = re.sub(r'(?i)\.exe$', '', p.name())
                    pths[str(pt)] = p.exe()
                except (psutil.Error, OSError):
                    procs.setdefault(str(pt), '')
                    pths.setdefault(str(pt), '')
        ports.sort()
        try:
            svc = [s.name() for s in psutil.win_service_iter() if any(re.search(rx, s.name()) for k, rx in SVC_WIN.items() if k != 'mail')
                   and s.status() == 'running']
        except Exception:
            svc = []
    elif proc.which('ss'):
        ports = sorted({int(m.group(1)) for x in proc.run_exe('ss', ['-ltn'], 15).out.splitlines() if (m := re.search(r':(\d+)\s', x))})
    if proc.which('docker'):
        r = proc.run_exe('docker', ['ps', '--format', '{{.Names}}|{{.Image}}|{{.Ports}}'], 8)
        dk_up = r.code == 0
        if dk_up:
            for x in r.out.split('\n'):
                if '|' in x:
                    p = x.strip().split('|')
                    dk.append(dict(name=p[0], image=p[1], ports=[int(m) for m in re.findall(r':(\d+)->', p[2] if len(p) > 2 else '')]))
    else:
        dk_up = None
    if os.name == 'nt' and proc.which('wsl'):
        r = proc.run_exe('wsl', ['-l', '-q'], 6)
        if r.code == 0:
            wsl = [x.strip() for x in r.out.replace('\0', '').split('\n') if x.strip()]
    cand = [dict(kind=w['kind'], port=int(w['port'] or SVC_PORTS[w['kind']])) for w in want or [] if w] + \
           ([dict(kind=k, port=p) for k, p in SVC_PORTS.items()] if want else [])
    for c in [c for c in cand if c['port'] in ports]:
        if ver.get(f"{c['kind']}:{c['port']}"):
            continue
        v = port_version(c['kind'], c['port'])
        if v:
            ver[f"{c['kind']}:{c['port']}"] = v
            if c['port'] == SVC_PORTS[c['kind']]:
                ver[c['kind']] = v
    return dict(ports=ports, services=svc, docker=dk, dockerUp=dk_up, wsl=wsl, versions=ver, procs=procs, paths=pths)


def service_plan(cfg, found, ram_gb):
    """Build local service port/reuse plan per expected service -> reuse | docker | conflict | running/kit."""
    used, rows, want = set(found['ports']), [], service_want(cfg)
    lane_ports = [w['port'] for w in want if w['port']] + list(SVC_PORTS.values())   # a shifted port avoids the ports the lanes use

    def free_port(d):
        return next((p for p in range(d + 1, d + 51) if p not in used and p not in lane_ports), None)
    for w in want:
        d, rx = w['port'] or SVC_PORTS[w['kind']], SVC_KINDS[w['kind']]
        dh = next((x for x in found['docker'] if re.search(rx, f"{_s(_get(x, 'image'))}{_s(_get(x, 'name'))}")), None)
        wh = next((x for x in found['services'] if re.search(SVC_WIN[w['kind']], x)), None)
        lh = next((x for x in found['wsl'] if re.search(rx, x)), None)
        ver = _get(found['versions'], f"{w['kind']}:{d}") or _get(found['versions'], w['kind'])
        where = f'windows service {wh}' if wh else f"docker {dh['name']}" if dh else f'wsl {lh}' if lh else 'a local process' if ver else ''
        bad = w['version'] and ver and not re.match(f"(?i)^{re.escape(w['version'].split('.')[0])}", _s(ver))
        own = _s(_get(found['procs'], str(d)))
        same = bool(own and re.search(SVC_WIN[w['kind']], own))
        # the lane's own instance: the listener runs from the folder its start command's program lives in (opensearch.bat starts a bundled java)
        lp = _s(_get(found['paths'], str(d))).replace('\\', '/')
        ld = osp.dirname(osp.dirname(w['exe'].replace('\\', '/'))) if re.search(r'[\\/].*[\\/]', w['exe']) else ''
        if ld and lp and lp.lower().startswith(ld.lower()):
            same = True
        dec, port, why = 'docker', d, f"none found: the kit's container ({_s(w['ramGB'])} GB)"
        if w['managed']:
            if d not in used:
                dec, why = 'kit', 'the kit starts it from its own start command on lease: no container'
            elif same or where:
                dec, why = 'running', f'an instance of it already listens on :{d} ({own or where})'
            else:
                dec, port = 'conflict', free_port(d)
                why = f":{d} is taken by {own or 'another program'}: the lane's services[].port becomes :{_s(port)}"
                used.add(port)
            rows.append(dict(env=w['env'], service=w['service'], kind=w['kind'], want=d, decision=dec, host='127.0.0.1', port=port, why=why))
            continue
        if where and bad:
            why = f"{where} v{ver}, lane expects {w['version']}: the kit's container instead"
        elif where and d in used:
            dec, why = 'reuse', f"{where} on :{d}{f' v{ver}' if ver else ', version unread'}"
        elif where:
            dec, dp = 'reuse', ((dh or {}).get('ports') or [None])[0]
            if dp:
                port, why = dp, f"{where}, published on :{dp} (the lane's services[].port becomes :{dp})"
            else:
                why = f"{where}, but not on :{d} (its port is not readable: set the lane's services[].port)"
        elif d in used:
            dec, port = 'conflict', free_port(d)
            why = f":{d} is taken by another program: the lane's services[].port becomes :{_s(port)}"
            used.add(port)
        if dec == 'docker' and 0 < ram_gb < 28:
            why += ' [low RAM: a native install of the right version saves the container]'
        if dec == 'docker' and found['dockerUp'] is False:
            why += ' [docker is installed but its daemon is not running: start Docker Desktop first]'
        elif dec == 'docker' and found['dockerUp'] is None:
            why += ' [docker is not installed]'
        rows.append(dict(env=w['env'], service=w['service'], kind=w['kind'], want=d, decision=dec, host='127.0.0.1', port=port, why=why))
    return rows


def set_service_cfg(cfg, rows):
    """Write planned host/port overrides into localenv config where they differ -> summary lines."""
    out, dflt = [], _get(cfg, 'localEnv', 'defaults')
    for r in [x for x in rows if x['decision'] in ('reuse', 'conflict', 'docker') and x['port']]:
        en = _get(cfg, 'localEnv', 'envs', r['env'])
        if not isinstance(en, dict):
            continue
        sv = next((x for x in en.get('services') or [] if x and x.get('name') == r['service']), None)
        if not sv:   # a lane on the shared defaults gets its own copy: never write the shared entry
            if not any(x and x.get('name') == r['service'] for x in _get(dflt, 'services') or []):
                continue
            en['services'] = json.loads(json.dumps(_get(dflt, 'services')))
            sv = next(x for x in en['services'] if x and x.get('name') == r['service'])
        if _s(sv.get('port')) != _s(r['port']):
            sv['port'] = int(r['port'])
            out.append(f"set    localEnv.envs.{r['env']}.services[{r['service']}].port = {r['port']}")
        if r['kind'] != 'mysql':
            continue
        en.setdefault('db', {})
        for k, v in (('host', r['host']), ('port', int(r['port']))):
            cur = en['db'].get(k) or _get(dflt, 'db', k)
            if _s(cur) != _s(v):
                en['db'][k] = v
                out.append(f"set    localEnv.envs.{r['env']}.db.{k} = {v}")
    return out


def record_services(rows):
    """Keep the chosen services: setup -Check judges by them."""
    f = osp.join(paths.state_dir(_root()), 'setup-services.json')
    jsonio.write_atomic(f, json.dumps({'at': clock.now().strftime('%Y-%m-%dT%H:%M:%S'), 'rows': rows}, indent=2).replace('\n', os.linesep))   # os.linesep: the bytes text mode wrote
    print(f'recorded: {f} (setup -Check flags a reused service that moved or went)')


def setup_services(apply=False, detect='', json_=False):
    """Compute and optionally apply local service reuse/port mapping plan (`bossy.py setup -Services`)."""
    cf = config.conf().config_file
    cfg = own_cfg(cf)
    want = service_want(cfg)
    rows = service_plan(cfg, service_found(detect, want), setup_machine_info()['ramGB']) if want else []
    if json_:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print(envs_from() or 'no localEnv services in kit.local.json')
        return 0
    fmt = '{:<10} {:<18} {:<8} {:<5} {:<9} {}'
    print(fmt.format('env', 'service', 'kind', 'want', 'decision', 'why'))
    for r in rows:
        print(fmt.format(r['env'], r['service'], r['kind'], r['want'], r['decision'], r['why']))
    print('never stopped, reconfigured or written: your own services and data; a lane writes only its own new schema')
    if not apply:
        print('dry run: add -Apply to write the chosen ports into the lane config (backup next to it) and check them with envy.py doctor')
        return 0
    out = set_service_cfg(cfg, rows)
    for x in out:
        print(x)
    if not out:
        print('lane config already holds these hosts and ports')
        record_services(rows)
        return 0
    write_cfg_file(cf, cfg)
    print(f'written: {cf}')
    # envy must accept them: a port FAIL (a clash with another lane) puts the old file back
    bad = []
    for en in dict.fromkeys(m.group(1) for x in out if (m := re.search(r'envs\.([^.]+)\.', x))):
        r = proc.kit_cmd('envy', 'doctor', '-Env', en, '-Json', timeout=120)   # param-ok: hang bound
        try:
            d = json.loads(r.out)
            d = d if isinstance(d, list) else [d]
        except ValueError:
            d = [dict(level='FAIL', what=f'port check unreadable (doctor exit {r.code})')]
        bad += [f"[{en}] {x.get('what')}" for x in d if isinstance(x, dict) and x.get('level') == 'FAIL' and re.search(r'(?i)port', _s(x.get('what')))]
    if bad:
        shutil.copyfile(cf + '.bak', cf)
        for b in bad:
            print(f'REJECTED {b}')
        print('envy.py doctor refuses these ports: the previous kit.local.json is back; fix the clash, rerun')
        return 1
    record_services(rows)   # after the check: refused ports are used nowhere
    print('verified: envy.py doctor reports no port FAIL for the written lanes')
    return 0


# ---- template: a teammate's kit.local.json from the owner's; org config kept, machine keys re-sized, paths rewritten, owner-only dropped, secrets never copied
def _pass(confirm=False):
    """Read backup encryption passphrase from KIT_BACKUP_PASSPHRASE or confirmed hidden terminal prompt."""
    if os.environ.get('KIT_BACKUP_PASSPHRASE'):
        return os.environ['KIT_BACKUP_PASSPHRASE']
    import getpass
    a = getpass.getpass('passphrase (>= 8 chars): ')
    if confirm and a != getpass.getpass('again: '):
        raise ValueError('passphrases differ')
    return a


def _with_pass(pw, fn, *a):
    old = os.environ.get('KIT_BACKUP_PASSPHRASE')
    os.environ['KIT_BACKUP_PASSPHRASE'] = pw
    try:
        return fn(*a)
    finally:
        if old is None:
            os.environ.pop('KIT_BACKUP_PASSPHRASE', None)
        else:
            os.environ['KIT_BACKUP_PASSPHRASE'] = old


def open_backup(path):
    """Open-KitBackup: a sealed backup -> a temp zip path (the caller deletes it)."""
    tmp = osp.join(paths.kit_path('tmp', create=True), f'unseal-{os.getpid()}.zip')
    _with_pass(_pass(), os_.unseal, path, tmp)
    return tmp


def convert_template(t, new_root, user_home):
    """Convert-KitTemplate: paths rewritten, secrets blanked, owner-only keys dropped (in place) -> {paths, ask, dropped, secrets}."""
    lg = dict(paths=0, ask=[], dropped=[], secrets=[])
    norm = lambda s: _s(s).replace('\\', '/').rstrip('/')
    old_root, new_root, user_home = norm(t.get('reposRoot')), norm(new_root), norm(user_home)
    old_wt = [norm(w) for w in t.get('worktreeRoots') or [] if w]
    wt_new = {w: new_root + w[len(old_root):] if old_root and (w == old_root or w.lower().startswith(old_root.lower() + '/'))
              else norm(osp.dirname(new_root)) + '/' + w.rsplit('/', 1)[-1] for w in old_wt}
    pre = sorted([dict(frm=w, to=wt_new[w]) for w in old_wt] + ([dict(frm=old_root, to=new_root)] if old_root else []), key=lambda p: -len(p['frm']))
    home_rx = r'(?<![A-Za-z0-9])(?:[A-Za-z]:)?[/\\](?:Users|home)[/\\](?!(?:Public|Shared|Default)(?:[/\\"\s]|$))[^/\\\s"\']+'

    def fix(s, at):
        c, hit = s, False
        for p in pre:
            rx = '(?i)' + re.escape(p['frm']).replace('/', r'[/\\]') + r'(?=[/\\"\' ]|$)'
            if re.search(rx, c):
                c, hit = re.sub(rx, lambda m, to=p['to']: to, c), True
        if user_home and re.search(home_rx, c, re.I):   # -match is case-insensitive, [regex]::Replace is not
            c, hit = re.sub(home_rx, lambda m: m.group(0) if norm(m.group(0)).lower() == user_home.lower() else user_home, c), True
        if hit and re.fullmatch(r'[A-Za-z]:[/\\]\S*', s):
            c = c.replace('\\', '/')
        if hit:
            lg['paths'] += 1
        left = c
        for x in [new_root, user_home] + [p['to'] for p in pre]:
            if x:
                left = left.replace(x, '')
        if re.search(r'(?<![A-Za-z0-9])[A-Za-z]:[/\\]', left):
            lg['ask'].append(at)
        return c
    sec_rx = r'(?i)token|passw|passphrase|secret|api_?key|credential|private_?key|cookie|bearer|^auth(orization)?$'
    keep = lambda v: re.match(r'(?i)^(env|secret):', v)

    def walk(o, at, sec):
        if isinstance(o, dict):
            for n in list(o):
                if n == 'orgTerms':
                    continue
                k, v = f'{at}{n}', o[n]
                hot = sec or bool(re.search(sec_rx, n))
                if isinstance(v, str):
                    if v and not keep(v) and (hot or re.match(r'(?i)^(Bearer|Basic)\s+\S', v) or re.search(r'://[^/@\s:]+:[^@\s]+@', v, re.I)):
                        o[n] = ''
                        lg['secrets'].append(k)
                    else:
                        o[n] = fix(v, k)
                elif v is not None:
                    walk(v, f'{k}.', hot)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                if isinstance(v, str):
                    if v and not keep(v) and sec:
                        o[i] = ''
                        lg['secrets'].append(f'{at}[{i}]')
                    else:
                        o[i] = fix(v, f'{at}[{i}]')
                else:
                    walk(v, f'{at}[{i}].', sec)
    walk(t, '', False)
    for path in dict.fromkeys(cfg_list(t, 'setup.ownerOnly') + ['models.local', 'media.stt']):
        for m in [x for x in expand_cfg_path(t, path) if x['exists']]:
            del m['parent'][m['key']]
            lg['dropped'].append(m['path'])
    if any(d.startswith('models.') for d in lg['dropped']):
        for m in [x for x in expand_cfg_path(t, 'models.runOn.*') if x['exists']]:
            if m['parent'][m['key']] == 'local':
                m['parent'][m['key']] = 'cloud'
        if isinstance(t.get('models'), dict) and 'mode' in t['models'] and t['models']['mode'] != 'cloud':
            t['models']['mode'] = 'cloud'
    return lg


def to_stub(o):
    """ConvertTo-KitStub: names to fill, no values: a login file's strings become <fill>, the targets keep url / host / name."""
    if isinstance(o, dict):
        return {k: to_stub(v) if isinstance(v, (dict, list)) else v if isinstance(v, str) and re.match(r'(?i)^(_.*|url|baseUrl|host|name|env|target|type|tenant|role|kind)$', k)
                and not re.search(r'://[^/@\s:]+:[^@\s]+@', v, re.I) else '<fill>' for k, v in o.items()}
    if isinstance(o, list):
        return [to_stub(v) if isinstance(v, (dict, list)) else '<fill>' for v in o]
    return '<fill>'


def setup_template(from_template, root='', preset='', machine='', apply=False):
    """Re-root, sanitize, and machine-size an imported template or sealed backup config."""
    src, stub_src, stub_json = osp.abspath(from_template), None, None
    if not osp.exists(src):
        raise FileNotFoundError(f"Cannot find path '{from_template}' because it does not exist.")
    if src.lower().endswith('.json'):
        t = _read(src)
        sd = osp.dirname(src)
        stub_src = next((f for f in (osp.join(sd, 'targets.local.json'), osp.join(sd, '..', 'pokey', 'targets.local.json')) if osp.exists(f)), None)
    else:
        tz = open_backup(src)
        try:
            with zipfile.ZipFile(tz) as z:
                rd = lambda n: z.read(n).decode('utf-8-sig') if n in z.namelist() else None
                j, stub_json = rd('skills/crafty/kit.local.json'), rd('skills/pokey/targets.local.json')
        finally:
            os.remove(tz)
        t = json.loads(j or 'null')
    t = t[0] if isinstance(t, list) and t else t
    if not t or not isinstance(t, dict):
        raise ValueError(f'{from_template} holds no readable kit.local.json: nothing written')
    root = root or osp.dirname(config.conf().kit)
    lg = convert_template(t, root, osp.expanduser('~'))
    mc = setup_machine_info(machine)
    plan = size_plan(t, mc, preset)
    sized = set_size_plan(t, plan, 0)
    print(f"template: {lg['paths']} path(s) rewritten to {root} / {osp.expanduser('~')}")
    print(f"preset: {plan['preset']} ({_s(mc['ramGB'])} GB RAM): {len(plan['rows'])} machine key(s) sized")
    for d in lg['dropped']:
        print(f'dropped (owner-only): {d}')
    for s in lg['secrets']:
        print(f'blanked (secret): {s}')
    for a in lg['ask']:
        print(f'ASK path (not inferable): {a}')
    file, tgt = config.conf().config_file, osp.join(config.conf().kit, 'skills', 'pokey', 'targets.local.json')
    if not apply:
        print(f'dry run: add -Apply to write {file} (backup next to it)')
        return 0
    write_cfg_file(file, t)
    log_size_sets(plan, sized)
    print(f'written: {file}')
    stub = jsonio.read_text(stub_src) if stub_src else stub_json
    if stub and not osp.exists(tgt):
        jsonio.write_atomic(tgt, json.dumps(to_stub(json.loads(stub)), indent=2, ensure_ascii=False).replace('\n', os.linesep))
        print(f'written: {tgt} (names only: fill your own logins)')
    return 0


def _fresh(*args):
    """bossy.py in a fresh process (reads the config just written); output streams (interactive: not proc.run_exe, which captures)."""
    return subprocess.call([proc.python_exe(), '-X', 'utf8', proc.kit_entry('bossy'), *args])


def setup_onboard(template='', root='', preset='', machine=''):
    """Run full machine onboarding flow (template sizing, setup -WriteLocal, fresh setup -Check)."""
    if not template:
        raise ValueError('setup -Onboard needs -Template <owner kit.local.json or backup>')
    setup_template(template, root, preset, machine, apply=True)
    _fresh('setup', '-WriteLocal')
    return _fresh('setup', '-Check')


def setup(*rest, check=False, layer='', quick=False, json_=False, size=False, apply=False, preset='', machine='', from_template='', template='',
          root='', onboard=False, services=False, detect='', exclude=False, quiet=False, write_local=False, allow=False, browser_policy=False,
          undo=False, clean=False, interview=False, answers='', name=''):
    """Dispatch `setup` machine modes (-Check, -Size, -Services, -FromTemplate, -Onboard, -Interview) or fallback plain setup."""
    if interview:   # SETUP.md "Interview": kitbag.py settings mode interview (the next question round; --plan / --apply there)
        cmd = [proc.python_exe(), '-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'settings', 'mode', 'interview']   # streams: a question round
        return subprocess.run(cmd + (['--answers', answers] if answers else []), timeout=120).returncode   # param-ok: hang bound
    if check:
        return setup_check(layer, quick, json_)
    if onboard:
        return setup_onboard(template, root, preset, machine)
    if from_template:
        return setup_template(from_template, root, preset, machine, apply)
    if services:
        return setup_services(apply, detect, json_)
    if size:
        return setup_size(apply, preset, machine, json_)
    if rest:
        raise ValueError(f"setup: unknown argument(s) {' '.join(map(str, rest))}")
    from bossy.lib.setup import run_setup
    return run_setup(exclude, quiet, write_local, allow, browser_policy, undo, clean)


# ---- backup: layer 0 (local files + .state without caches) -> one AES-GCM encrypted zip; restore never overwrites newer files unless -Force
def backup_files(full=False):
    """List relative paths of local untracked config files, localOnly trees, and state files for backup."""
    kit = _root()
    cfg, ex = _read(config.conf().config_file), config.example(kit)
    rd = osp.join(kit, 'rules')
    names = [x for x in list(_get(cfg, 'localOnly') or []) + ['skills/crafty/kit.local.json', 'settings.local.json']
             + [n for n, _ in _props(_get(ex, 'localFiles')) if not n.startswith('_')]
             + [f'rules/{f}' for f in (os.listdir(rd) if osp.isdir(rd) else []) if '.local.' in f and osp.isfile(osp.join(rd, f))] if x]
    clean = [n.replace('\\', '/').strip('/') for n in names]
    files = []
    found = []   # walked here: git's own --ignored listing reads all of .runtime and follows folder links there
    for dp, ds, fs in os_.walk(kit):
        if dp != kit and '.git' in ds + fs:   # another repo (org layer, worktree): only localOnly names it
            ds[:] = []
            continue
        ds[:] = [x for x in ds if x.lower() not in ('.git', 'node_modules', '__pycache__') and '.bak' not in x.lower() and (dp != kit or x.lower() not in ('.runtime', '.state'))]
        for f in (osp.relpath(osp.join(dp, n), kit).replace('\\', '/') for n in fs if osp.isfile(osp.join(dp, n)) and not re.search(r'\.lock$|\.bak', n, re.I)):
            if re.search(r'\.local\.|^settings\.local|swarm(\.config)?\.json$', f, re.I) or any(f == n or f.startswith(n + '/') for n in clean):
                found.append(f)
    r = proc.git(kit, 'check-ignore', '-z', '--stdin', timeout=60, input='\0'.join(found))   # the git-ignored ones, never a tracked file
    files += [x for x in r.out.split('\0') if x]
    for p in clean:
        fp = osp.join(kit, p)
        if osp.isfile(fp) and p not in files:
            files.append(p)
        elif osp.isdir(fp):
            for dp, _, fs in os.walk(fp):
                for n in fs:
                    a = osp.join(dp, n)
                    if not osp.isfile(a):   # a file named nul: Windows makes its path the null device, relpath raises
                        continue
                    rel = osp.relpath(a, kit).replace('\\', '/')
                    if re.search(r'(?i)node_modules|__pycache__', a) or rel in files:
                        continue
                    try:
                        small = osp.getsize(a) < 20 * 2 ** 20
                    except OSError:   # a dangling link: skipped, the backup goes on
                        continue
                    if small:
                        files.append(rel)
    skip = () if full else ('local-bench', 'media', 'runtimes', 'kit-tests', 'backups', 'forgotten', 'published', 'desc-backups', 'storage', 'audit')
    sd, cap = osp.join(kit, '.state'), float('inf') if full else 20 * 2 ** 20
    for dp, _, fs in os.walk(sd):
        for n in fs:
            a = osp.join(dp, n)
            if not osp.isfile(a):   # as above
                continue
            rel = osp.relpath(a, sd).replace('\\', '/')
            try:
                big = osp.getsize(a) > cap
            except OSError:
                continue
            if not (n.endswith('.lock') or big or rel.split('/')[0] in skip):
                files.append(f'.state/{rel}')
    return list(dict.fromkeys(files))


def backup_local(out, *, full=False, force=False):
    """Encrypt local untracked config/state files into a password-protected AES-256-GCM archive."""
    if osp.exists(out) and not force:
        raise FileExistsError(f'{out} exists (-Force overwrites)')
    pw = _pass(confirm=True)
    if len(pw) < 8:
        raise ValueError('passphrase under 8 characters')
    kit, files, size, big = _root(), backup_files(full), 0, collections.Counter()
    tmp = osp.join(paths.kit_path('tmp', create=True), f'seal-{os.getpid()}.zip')
    try:
        with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
            for f in files:
                a = osp.join(kit, f)
                zi = zipfile.ZipInfo(f, time.localtime(max(osp.getmtime(a), 315532800))[:6])
                zi.compress_type = zipfile.ZIP_DEFLATED
                with open(a, 'rb') as fh:
                    data = fh.read()
                z.writestr(zi, data)
                size += len(data)
                big['/'.join(f.split('/')[:-1][:2]) or f] += len(data)
        if osp.getsize(tmp) > 2 ** 30:
            raise ValueError(f"backup over 1 GB{': run it without -Full' if full else ''}; largest folders: {', '.join(f'{k} {v >> 20} MB' for k, v in big.most_common(3))}")
        _with_pass(pw, os_.seal, tmp, out)
    finally:
        if osp.exists(tmp):
            os.remove(tmp)
    print(f"backup: {len(files)} file(s), {_s(round(size / 2 ** 20, 1))} MB -> {out} (AES-256-GCM, passphrase not stored)"
          f"{'' if full else '; caches and bench outputs left out (-Full keeps them)'}")
    return 0


def restore_local(in_, *, force=False):
    """Restore local config/state files from sealed backup (preserving newer disk files unless -Force)."""
    tmp, kit, n, skip = open_backup(in_), osp.realpath(_root()), 0, []
    skew = float(params.param('setup.fileSkewSec') or 2)
    try:
        with zipfile.ZipFile(tmp) as z:
            for e in z.infolist():
                if e.is_dir():
                    continue
                dest = osp.abspath(osp.join(kit, e.filename))
                if not dest.lower().startswith(kit.lower() + os.sep):
                    raise ValueError(f'unsafe path in backup: {e.filename}')
                mt = time.mktime(e.date_time + (0, 0, -1))
                if osp.exists(dest) and not force and osp.getmtime(dest) > mt + skew:
                    skip.append(e.filename)
                    continue
                os.makedirs(osp.dirname(dest), exist_ok=True)
                with z.open(e) as src, open(dest, 'wb') as fh:
                    shutil.copyfileobj(src, fh)
                os.utime(dest, (mt, mt))
                n += 1
    finally:
        os.remove(tmp)
    print(f"restore: {n} file(s) written{f'; {len(skip)} newer on disk kept (-Force overwrites): ' + ', '.join(skip) if skip else ''}")
    return 1 if skip else 0
