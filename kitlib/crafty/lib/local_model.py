"""crafty local: Claude Code, Claude Desktop or VS Code on a local model server (models.local), one seat per client (port of lib/local_model.py).
Usage: crafty local <claude|desktop|code> [-Model id] [-Print] [-Json] [-Unsafe] [-WaitMinutes m] [-- <client args>] · claude -PromptFile f [-SchemaFile f] [-AgentType t] · status [-Json] · resolve -Unit u [-Json] · run -JobFile f [-Fnv h] [-DeadlineSec 540] · bench <sub> ...
Exit codes: 0 ok · 1 refused (forbidden model, RAM, server down, model not served, client missing) · 2 usage · 3 no seat, run: fall back to the cloud · 4 run: MISMATCH · else the client's (its 1-3 as 11-13).
Sections: L22-270 config · L273-408 checks · L411-664 verb
"""
import contextlib, datetime as dt, fnmatch, json, os, os.path as osp, re, shutil, subprocess, sys, time, urllib.request
from typing import Literal

from _kit import cli, clock, gate, os_, params, paths
from _kit.config import setting
from _kit.fmt import num_text as _n
from _kit.jsonio import read_json, write_atomic
from _kit.locks import locked
from _kit.proc import kit_cmd, pid_start, run_exe, spawn_hidden
from crafty.lib.process_gates import keep_free_gb
from crafty.lib.video import local_ai_state, remove_local_ai, update_local_ai, use_local_ai

LIB_DIR = osp.join(paths.KITLIB, 'crafty')   # $KitLibDir
IS_WIN, IS_MAC = os.name == 'nt', sys.platform == 'darwin'


# ---- config: models.mode, models.local, the token, each client's env and arguments
def model_mode():
    """Return model mode ('cloud' | 'local' | 'mixed'); env KIT_MODEL_MODE overrides config."""
    mm = str(os.environ.get('KIT_MODEL_MODE') or setting('models.mode', 'cloud') or '').lower()
    return mm if mm in ('cloud', 'local', 'mixed') else 'cloud'


def run_on_map():
    """Return normalized models.runOn map per run unit -> 'local' or 'cloud' (default 'cloud')."""
    ro = {}
    m = setting('models.runOn', None)
    for k, v in (m.items() if isinstance(m, dict) else []):
        if k.startswith('_'):
            continue
        rv = v if isinstance(v, str) else (v.get('on') if isinstance(v, dict) else None)
        ro[k] = 'local' if str(rv or '').lower() == 'local' else 'cloud'
    return ro


def resolve_run_on(unit):
    """Resolve-KitRunOn: models.mode cloud | local forces it, mixed follows models.runOn; an unknown unit runs on the cloud."""
    mo, mp = model_mode(), run_on_map()
    if mo != 'mixed':
        on, why = mo, f'models.mode {mo}'
    elif unit in mp:
        on, why = mp[unit], 'models.runOn'
    else:
        on, why = 'cloud', 'not in models.runOn (local bench runon lists the units)'
    return {'unit': unit, 'on': on, 'why': why, 'mode': mo}


def run_on_config():
    """Build CONFIG runOn mapping for workflow execution, or None when every unit is cloud."""
    mo, mp = model_mode(), run_on_map()
    units = ['*'] if mo == 'local' else [k for k, v in mp.items() if v == 'local'] if mo == 'mixed' else []
    if not units:
        return None
    d = paths.kit_path('agents', create=True).replace('\\', '/') + '/local-runs'   # agent scratch: the STEP's Write tool makes the folder
    lib = LIB_DIR.replace('\\', '/')
    step = ('STEP: run one workflow step on the local model, nothing else:\n'
            f'1. Write the line between the markers to {d}/{{name}}.json with the Write tool, byte for byte (one line of JSON; no markers, nothing added):\n'
            '<<<JOB\n{job}\nJOB>>>\n'
            f"2. Run in Bash (tool timeout 600000): python -X utf8 {lib}/crafty.py local run -JobFile '{d}/{{name}}.json' -Fnv {{fnv}}\n"
            'Return ok=true when it exits 0 (else ok=false); output = its last output line, verbatim (MISMATCH: write the file again once, re-run).')
    return {'units': units, 'step': step,
            'redo': 'A local run of this step stopped part way: first find what is done (wt status, git log, the board, MR and tracker state), never apply a change twice; then finish it.'}


def add_run_on_fallback(unit, why):
    """Append a JSON line recording a runOn fallback event (capped at 2000 lines above 1 MB)."""
    lf = paths.kit_path('local-fallbacks', create=True)
    ln = json.dumps({'at': dt.datetime.now().strftime('%Y-%m-%dT%H:%M:%S'), 'unit': unit, 'why': re.sub(r'\s+', ' ', str(why).strip())}, ensure_ascii=False, separators=(',', ':'))
    with open(lf, 'a', encoding='utf-8') as h:
        h.write(ln + '\n')
    if osp.getsize(lf) > 1024 * 1024:
        with open(lf, encoding='utf-8-sig') as h:
            keep = h.read().splitlines()[-2000:]
        with open(lf, 'w', encoding='utf-8') as h:
            h.write('\n'.join(keep) + '\n')


def run_on_fallbacks(hours=24.0):
    """Read fallback event log records from the trailing hours window."""
    lf = paths.kit_path('local-fallbacks')
    if not osp.exists(lf):
        return []
    since, out = clock.now(naive=True) - dt.timedelta(hours=hours), []
    with open(lf, encoding='utf-8-sig') as h:
        for ln in h.read().splitlines()[-2000:]:
            with contextlib.suppress(Exception):
                o = json.loads(ln)
                t = clock.parse(o.get('at'), naive=True)
                if o and t and t >= since:
                    out.append(o)
    return out


def run_on_counts():
    """Summarize local vs cloud unit counts and recent fallbacks for status and dashboard Machine row, or None when unset."""
    mp, mo = run_on_map(), model_mode()
    if not mp and mo != 'local':
        return None
    if not mp:
        return {'mode': mo, 'local': 'all', 'cloud': 0, 'fallbacks': len(run_on_fallbacks()), 'last': ''}
    nl = len(mp) if mo == 'local' else 0 if mo == 'cloud' else sum(1 for v in mp.values() if v == 'local')
    fb = run_on_fallbacks()
    return {'mode': mo, 'local': nl, 'cloud': len(mp) - nl, 'fallbacks': len(fb), 'last': f"{fb[-1].get('unit')}: {fb[-1].get('why')}" if fb else None}


def local_model_config():
    """Return effective models.local configuration dict."""
    lc = setting('models.local', None)
    cmds = {'claude': ['claude'], 'code': ['code', 'code-insiders'], 'desktop': []}
    for k, v in ((lc or {}).get('commands') or {}).items() if isinstance(lc, dict) else []:
        cmds[k] = [x for x in (v if isinstance(v, list) else [v]) if x]
    lst = lambda v: [x for x in (v if isinstance(v, list) else [v]) if x]   # @(... | Where-Object { $_ })
    return {'baseUrl': str(os.environ.get('KIT_LOCAL_BASE_URL') or setting('models.local.baseUrl', 'http://localhost:8080')).rstrip('/'),   # env: a smoke or test points it elsewhere
            'token': str(setting('models.local.token', 'env:LOCAL_MODEL_TOKEN') or ''), 'defaultModel': str(setting('models.local.defaultModel', '') or ''),
            'forbidden': lst(setting('models.local.forbiddenModels', [])), 'commands': cmds, 'env': (lc or {}).get('env') if isinstance(lc, dict) else None,
            'retiredUse': lst(setting('models.local.use', [])), 'overflow': str(setting('models.local.overflow', 'cloud') or '').lower(),
            'maxConcurrent': max(1, int(round(params.num('models.local.maxConcurrent')))), 'needGB': params.num('models.local.needGB')}


def _user_env(name):
    """[Environment]::GetEnvironmentVariable(name, 'User'): the user's saved variables (Windows registry; none elsewhere)."""
    if os.name == 'nt':
        with contextlib.suppress(Exception):
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as k:
                return str(winreg.QueryValueEx(k, name)[0])
    else:
        return ''
    return ''


def local_model_token(ref):
    """Resolve secret API token for local model backend from env:<VAR> or secret:<name> without printing it."""
    m = re.match(r'^env:(\w+)$', ref or '', re.I)
    if m:
        tv = os.environ.get(m.group(1)) or ''
        if not tv and IS_WIN:
            tv = _user_env(m.group(1))
        return tv
    if re.match(r'^secret:.', ref or '', re.I):
        with contextlib.suppress(Exception):
            from _kit.vendors.secret_store import resolve_ref
            return str(resolve_ref(ref) or '')
        return ''
    if ref:
        print('WARNING: models.local.token takes env:<VAR> or secret:<name> (a token value never sits in a kit file): ignored', file=sys.stderr)
    return ''


def local_secret_name(name):
    """Validate secret key identifier characters for local model token lookups."""
    return bool(re.search(r'(^|_)(AUTH_TOKEN|API_KEY|TOKEN|KEY|SECRET|PASSWORD)$', name, re.I))


def local_model_env(client, cfg, token, model):
    """Build environment variable overrides for running Claude CLI against configured local model endpoint."""
    ev = {'KIT_TOOL': 'local', 'KIT_MODEL_MODE': 'local'}   # kit budgets (lib/usage.py Get-KitTool) and mode see the session as local
    ev['ANTHROPIC_BASE_URL'] = cfg['baseUrl']
    ev['ANTHROPIC_AUTH_TOKEN'] = token or 'local'   # the client needs a non-empty key; a server without auth ignores it
    # a local server: no prompt-cache markers, telemetry, betas, 1M window or tool search; slow tokens: long shell timeouts
    for dv in ('DISABLE_PROMPT_CACHING=1', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1', 'CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1', 'CLAUDE_CODE_ATTRIBUTION_HEADER=0',
               'CLAUDE_CODE_MAX_OUTPUT_TOKENS=16384', 'ENABLE_TOOL_SEARCH=false', 'CLAUDE_CODE_DISABLE_1M_CONTEXT=1', 'BASH_DEFAULT_TIMEOUT_MS=1800000', 'BASH_MAX_TIMEOUT_MS=3600000'):
        k, v = dv.split('=', 1)
        ev[k] = v
    if model:
        ev['ANTHROPIC_MODEL'] = model
    # every kit call says so (a proxy may keep a profile for it); a caller's own headers (bench env) win
    ev['ANTHROPIC_CUSTOM_HEADERS'] = os.environ.get('ANTHROPIC_CUSTOM_HEADERS') or 'User-Agent: kit-local'
    for k, v in (cfg.get('env') or {}).items() if isinstance(cfg.get('env'), dict) else []:
        if v is None or str(v) == '':
            ev.pop(k, None)
        else:
            ev[k] = _ps_str(v)
    return ev


def _ps_str(v):
    """"$v" for a JSON value: True, 12."""
    return 'True' if v is True else 'False' if v is False else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def local_model_ids(env_map, rest, model):
    """Collect distinct configured model IDs a session launch may request (-Model, ANTHROPIC_*MODEL, --model, --fallback-model)."""
    mids = [model] if model else []
    for ek in dict.fromkeys(list(env_map) + list(os.environ)):
        if re.match(r'^(ANTHROPIC_(\w+_)?MODEL|CLAUDE_CODE_SUBAGENT_MODEL)$', ek, re.I):
            mv = env_map[ek] if ek in env_map else os.environ.get(ek)
            if mv:
                mids.append(str(mv))
    for i, ra in enumerate(map(str, rest)):
        nx = str(rest[i + 1]) if i + 1 < len(rest) else ''
        m = re.match(r'^--(fallback-)?model=(.+)$', ra, re.I)
        if ra.lower() in ('--model', '-m', '--fallback-model') and nx:
            mids.append(nx)
        elif m:
            mids.append(m.group(2))
    return list(dict.fromkeys(mids))


def format_token_ref(ref):
    """Format-KitLocalTokenRef: a value put there by mistake is never shown."""
    return ref if re.match(r'^(env|secret):\w', ref or '', re.I) else '<a value, ignored: use env:<VAR> | secret:<name>>' if ref else ''


def local_model_agent_json(agent_type):
    """Serialize agent crew JSON inline when launching headless Claude so StructuredOutput and model settings stay intact."""
    af = osp.join(paths.KIT_DIR, 'agents', f'{agent_type}.md')
    if not osp.isfile(af):
        return None
    with open(af, encoding='utf-8-sig') as h:
        mt = re.match(r'(?s)\A---\n(.*?)\n---\n(.*)\Z', h.read().replace('\r\n', '\n'))
    if not mt:
        return None
    fm = {}
    for fl in mt.group(1).split('\n'):
        m = re.match(r'^(\w+):\s*(.*)$', fl)
        if m:
            fm[m.group(1)] = re.sub(r'''^(["'])(.*)\1$''', r'\2', m.group(2).strip()).replace('\\"', '"')
    tl = [x for x in re.split(r',\s*', re.sub(r'^\[|\]$', '', str(fm.get('tools') or ''))) if x]
    if not tl:   # no allowlist: nothing is dropped
        return None
    # the run uses ANTHROPIC_MODEL: the model the RAM and forbidden checks saw, never the crew file's alias
    ad = {'description': str(fm.get('description') or ''), 'prompt': mt.group(2).strip(), 'tools': list(dict.fromkeys(tl + ['StructuredOutput'])), 'model': 'inherit'}
    return json.dumps({agent_type: ad}, ensure_ascii=False, separators=(',', ':'))


def local_model_args(client, cfg, model, unsafe, prompt_file, schema_file, agent_type, rest):
    """Build headless `claude -p` CLI arguments (output-format json, schema, inline agent) for local model invocation."""
    av = []
    skip = os_.unsafe_flag(client) if unsafe else ''
    if client == 'claude':
        if unsafe:
            av.append(skip)
        if prompt_file:
            av += ['-p', '--output-format', 'json']
            if schema_file:
                with open(schema_file, encoding='utf-8-sig') as h:
                    av += ['--json-schema', h.read().strip()]
            if agent_type:
                aj = local_model_agent_json(agent_type)
                if not aj and osp.exists(osp.join(paths.KIT_DIR, 'agents', f'{agent_type}.md')):
                    print(f'WARNING: agent {agent_type}: no tools list parsed, StructuredOutput may be dropped', file=sys.stderr)
                if aj:
                    av += ['--agents', aj]
                av += ['--agent', agent_type]
    return av + [str(x) for x in rest]


def resolve_local_model_exe(client, cfg):
    """Resolve-KitLocalModelExe: commands.<client> (first one found); desktop: the Claude Desktop app install."""
    for cn in cfg['commands'].get(client) or []:
        gc = shutil.which(cn)
        if gc:
            return gc
        if osp.isfile(cn):
            return cn
    if client != 'desktop':
        return None
    if IS_WIN:
        al = run_exe('powershell', ['-NoProfile', '-NonInteractive', '-Command', "(Get-AppxPackage -Name 'Claude' -ErrorAction Stop | Select-Object -First 1).InstallLocation"], 30).out.strip()   # ref-ok: Windows' own shell reads the Appx install (no Python API)
        if al and osp.exists(osp.join(al, 'app/claude.exe')):
            return osp.join(al, 'app/claude.exe')
    elif IS_MAC and osp.exists('/Applications/Claude.app/Contents/MacOS/Claude'):
        return '/Applications/Claude.app/Contents/MacOS/Claude'
    return None


# ---- checks: RAM, the server's models, seats (lease local-model)
def _get(url, token):
    """Single HTTP GET with timeout returning parsed JSON; raises on connection error, HTTP error, or invalid JSON."""
    hd = {'Authorization': f'Bearer {token}', 'x-api-key': token} if token else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=hd), timeout=int(round(params.num('models.local.probeSec')))) as r:
        return json.loads(r.read().decode('utf-8-sig'))


def probe(cfg, token, force=False):
    """The server's state, one probe a window for every process on the machine (<cache>/local-probe.json under a lock):
    {url, up, error, models, active, props, until, downs}. Up: models.local.probeUpSec; down: probeDownSec, doubled per repeat (x8).
    force: local status only."""
    f = osp.join(paths.kit_path('cache', create=True), 'local-probe.json')
    with locked(f):
        c = read_json(f) or {}
        if not force and c.get('url') == cfg['baseUrl'] and time.time() < float(c.get('until') or 0):
            return c
        t0, was_down = time.time(), c.get('url') == cfg['baseUrl'] and c.get('up') is False
        try:
            c = {'url': cfg['baseUrl'], 'up': True, 'error': '', 'models': _get(f"{cfg['baseUrl']}/v1/models", token), 'downs': 0}
        except Exception as e:
            c = {'url': cfg['baseUrl'], 'up': False, 'error': re.sub(r'\s+', ' ', str(e)), 'downs': int(c.get('downs') or 0) + 1 if was_down else 1}
        with contextlib.suppress(Exception):
            params.add_elapsed('models.local.probeSec', time.time() - t0, failed=not c['up'])
        for k, pp in (('active', '/v1/models/active'), ('props', '/props')) if c['up'] else ():
            with contextlib.suppress(Exception):
                c[k] = _get(f"{cfg['baseUrl']}{pp}", token)
        c['until'] = time.time() + (params.num('models.local.probeUpSec') if c['up'] else params.num('models.local.probeDownSec') * min(8, 2 ** (c['downs'] - 1)))
        write_atomic(f, json.dumps(c, ensure_ascii=False))
    return c


def mark_down(cfg, why):
    """A real request failed on the server: the cache reads down for a probeDownSec window, so the next callers go to the cloud unprobed."""
    f = osp.join(paths.kit_path('cache', create=True), 'local-probe.json')
    with contextlib.suppress(Exception), locked(f):
        c = read_json(f) or {}
        downs = int(c.get('downs') or 0) + 1 if c.get('up') is False else 1
        write_atomic(f, json.dumps({'url': cfg['baseUrl'], 'up': False, 'error': f'request failed: {why}'[:300], 'downs': downs,
                                    'until': time.time() + params.num('models.local.probeDownSec') * min(8, 2 ** (downs - 1))}))


SERVER_ERR = re.compile(r'(?i)ECONNREFUSED|ECONNRESET|ETIMEDOUT|socket hang up|fetch failed|Unable to connect|API Error: (5\d\d|Connection)')


def server_failed(out, err):
    """A failed claude -p run whose cause is the server (transport error on stderr, or the result line's API error: no status
    or 5xx, from api_error_status or the error body), never the model's reply or a malformed tool call the server rejected."""
    if SERVER_ERR.search(err or ''):
        return True
    for ln in str(out or '').splitlines():
        with contextlib.suppress(Exception):
            o = json.loads(ln)
            r = str(o.get('result') or '') if isinstance(o, dict) else ''
            if not (o.get('is_error') and r.startswith('API Error')) or re.search(r'(?i)parse tool call|invalid tool|grammar', r):
                continue   # the model's malformed output, answered by a live server
            m = re.search(r'API Error: (\d{3})|"status":\s*(\d{3})|"code":\s*(\d{3})', r)
            st = o.get('api_error_status') or next((g for g in (m.groups() if m else ()) if g), None)
            if st is None or int(st) >= 500:
                return True
    return False


def local_model_resident(cfg, token, model):
    """Whether a model is already loaded in resident RAM (the cached /v1/models/active)."""
    ac = probe(cfg, token).get('active')
    am = str((ac or {}).get('active_model') or '') if isinstance(ac, dict) else ''
    return bool(ac.get('alive') and am and not local_model_forbidden(cfg, am) and (not model or am == model)) if am else False


def local_model_ram(cfg, token='', model=''):
    """Return local model memory readiness check {ok, resident, availGB, needGB, keepFreeGB}."""
    avl = gate.gate_avail_gb(gate.sys_mem())
    flo = keep_free_gb()
    ok, res = avl - cfg['needGB'] >= flo, False
    if not ok:
        res = local_model_resident(cfg, token, model)
        ok = res
    return {'ok': ok, 'resident': res, 'availGB': avl, 'needGB': cfg['needGB'], 'keepFreeGB': flo}


def local_model_served(cfg, token, force=False):
    """The cached /v1/models -> {up, ids, error}."""
    c = probe(cfg, token, force)
    rs = c.get('models') if isinstance(c.get('models'), dict) else {}
    return {'up': bool(c.get('up')), 'ids': [str(x.get('id')) for x in (rs.get('data') or []) if isinstance(x, dict) and x.get('id')], 'error': str(c.get('error') or '')}


def local_model_ctx(cfg, token, model):
    """Return served context length in tokens for model from the cached server metadata (0 if unreported)."""
    def pick(po):
        for pf in ('ctx_size', 'n_ctx', 'context_length'):
            pv = po.get(pf) if isinstance(po, dict) else None
            if re.fullmatch(r'\d+', _ps_str(pv) if pv is not None else '') and int(pv) > 0:
                return int(pv)
        return 0
    c = probe(cfg, token)
    for pp, k in (('/v1/models/active', 'active'), ('/v1/models', 'models'), ('/props', 'props')):
        pr = c.get(k) if isinstance(c.get(k), dict) else {}
        pc = 0
        if pp.endswith('active'):
            if not model or str(pr.get('active_model') or '') == model:
                pc = pick(pr)
        elif pp == '/props':
            pc = pick(pr.get('default_generation_settings'))
        else:
            pi = next((x for x in (pr.get('data') or []) if isinstance(x, dict) and str(x.get('id')) == model), None)
            if pi:
                pc = pick(pi) or pick(pi.get('meta'))
        if pc:
            return int(pc)
    return 0


def local_model_forbidden(cfg, mid):
    """Return matching models.local.forbiddenModels wildcard pattern if model ID is forbidden."""
    return any(fnmatch.fnmatchcase(str(mid).lower(), str(p).lower()) for p in cfg['forbidden'])


def local_model_seats():
    """Return active local model lease seats for supervise/dashboard, or None when mode is cloud and no seats are held."""
    mo, st = model_mode(), local_ai_state('local-model')
    if mo == 'cloud' and not st['leases']:
        return None
    now = clock.now(naive=True)
    held = [f"{x.get('agent')} {int(round((now - (clock.parse(x.get('at'), naive=True) or now)).total_seconds() / 60))} min" for x in st['leases']]
    return {'mode': mo, 'used': len(st['leases']), 'max': local_model_config()['maxConcurrent'], 'waiting': len(st['waiting']), 'holders': held}


def format_local_env(env_map, token):
    """Format-KitLocalEnv: secret-named values redacted."""
    return {k: (v if not local_secret_name(k) else '<redacted>' if token else '<placeholder: no token>') for k, v in env_map.items()}


def _js(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


# ---- verb: crafty local
def _bench(rest, agent, json_, force, add, write_runon_evidence, n, min_, timeout_sec, curate, unfreeze, by_tier, pairs):
    """The replay bench: localbench.py (each run step comes back here as local claude)."""
    ba = list(rest) + ['-Agent', agent] + (['-Json'] if json_ else []) + (['-Force'] if force else []) + (['-Add'] if add else []) \
        + (['-WriteRunonEvidence'] if write_runon_evidence else []) + (['-N', str(n)] if n else []) + (['-Min', str(min_)] if min_ else []) \
        + (['-TimeoutSec', str(timeout_sec)] if timeout_sec else []) + (['-Curate', str(curate)] if curate else []) + (['-Unfreeze'] if unfreeze else []) + (['-ByTier'] if by_tier else [])
    for k, v in pairs:
        if v:
            ba += [k, v]
    from _kit.proc import python_exe
    return subprocess.call([python_exe(), '-X', 'utf8', osp.join(LIB_DIR, 'adapters/localbench.py'), *ba])


def _run_job(job_file, fnv, deadline_sec, agent):
    """local run: one workflow step (a job file a STEP wrote) on the local model; any failure exits 3, the workflow runs it on the cloud."""
    try:
        with open(job_file, encoding='utf-8', newline='') as h:
            raw = h.read().lstrip('\ufeff').rstrip('\r\n')
    except Exception as e:
        cli.stop(f'local run: -JobFile <job json {{ unit, agentType, schema, prompt }}>: {e}')
    if fnv and paths.fnv(raw) != fnv.strip().lower():   # a re-typed prompt never runs changed
        cli.stop(f'MISMATCH: the job file hashes to {paths.fnv(raw)}, not {fnv}: write it again, byte for byte', 4)
    try:
        job = json.loads(raw)
    except Exception as e:
        cli.stop(f'local run: the job file is no JSON: {e}')
    job = job if isinstance(job, dict) else {}
    unit = str(job.get('unit') or '')

    def fall(why, started=False):   # before the client starts: "FALLBACK cloud:"; after: "FALLBACK cloud (started):"
        add_run_on_fallback(unit, f"{'started: ' if started else ''}{why}")
        cli.stop(f"FALLBACK cloud{' (started)' if started else ''}: {unit} {why}", 3)
    rs = resolve_run_on(unit)
    if rs['on'] != 'local':
        fall(f"is cloud ({rs['why']})")
    if not (isinstance(job.get('schema'), dict) and job['schema']):   # routing, not a failure (onLocal skips these): no log
        cli.stop(f'FALLBACK cloud: {unit} has no schema (a local step answers through StructuredOutput: agent(..., {{ schema }}))', 3)
    stem = re.sub(r'(?i)\.json$', '', job_file)
    pf, sf = f'{stem}.prompt.md', f'{stem}.schema.json'
    with open(pf, 'w', encoding='utf-8', newline='') as h:
        h.write(str(job.get('prompt') or ''))
    with open(sf, 'w', encoding='utf-8') as h:
        h.write(_js(job['schema']) + '\n')
    dl = deadline_sec if deadline_sec > 0 else 540
    qw = min(params.num('models.local.queueMinutes'), max(0.0, (dl - 300) / 60))   # param-ok: the seat wait leaves the answer 5 min of the deadline
    # the child is the crafty entry (its own checks, seat and env)
    la = ['local', 'claude', '-PromptFile', pf, '-SchemaFile', sf, '-AgentType', str(job.get('agentType') or ''), '-Agent', agent, '-WaitMinutes', str(qw)]
    child = kit_cmd('crafty', *la, timeout=dl)   # the STEP's tool times out at 600 s: past the deadline the client tree is ended
    if child.timed_out:
        mark_down(local_model_config(), f'no answer in {dl} s')
        fall(f'no answer in {dl} s (client ended)', True)
    rc, out = child.code, [x for x in re.split(r'\r?\n', f'{child.out}\n{child.err}') if x]
    last = out[-1] if out else ''
    if rc in (1, 2, 3):
        fall(f"launcher exit {rc}: {next((x for x in [next((o for o in out if re.search('REFUSED|OVERFLOW|QUEUED', o, re.I)), None), last] if x), '')}")
    if rc:
        if server_failed(child.out, child.err):
            mark_down(local_model_config(), last)
        fall(f'client exit {rc}: {last}', True)
    res = None   # claude -p --output-format json: the last JSON line with result / structured_output
    for ol in reversed(out):
        with contextlib.suppress(Exception):
            oj = json.loads(ol)
            if isinstance(oj, dict) and ('result' in oj or 'structured_output' in oj):
                res = oj
                break
    val = None
    if res and res.get('structured_output') is not None:
        val = res['structured_output']
    elif res and res.get('result'):
        with contextlib.suppress(Exception):
            val = json.loads(re.sub(r'(?i)^```(json)?\s*|\s*```$', '', str(res['result']).strip()))
    miss = [k for k in job['schema'].get('required') or [] if not (isinstance(val, dict) and k in val)] if val is not None and not isinstance(val, str) else []
    if val is None or isinstance(val, str) or miss:   # a reply the step's schema cannot take: the cloud runs it
        txt = re.sub(r'\s+', ' ', (f"{(res or {}).get('result') or ''}{'' if res else last}").strip())
        fall(f"no JSON answer{f' with {miss}' if miss else ''} ({txt[:160]})", True)
    return _js(val)


def _status(cfg, tok, json_):
    """local status: mode, runOn counts, server models, seats, RAM, token set or not."""
    sv, ram, sts, mo = local_model_served(cfg, tok, force=True),local_model_ram(cfg, tok, cfg['defaultModel']), local_ai_state('local-model'), model_mode()
    roc = run_on_counts()
    so = {'mode': mo, 'runOn': roc, 'baseUrl': cfg['baseUrl'], 'up': sv['up'], 'served': sv['ids'], 'forbidden': [x for x in sv['ids'] if local_model_forbidden(cfg, x)],
          'error': sv['error'], 'seats': len(sts['leases']), 'maxConcurrent': cfg['maxConcurrent'], 'overflow': cfg['overflow'],
          'holders': [str(x.get('agent')) for x in sts['leases']], 'waiting': len(sts['waiting']), 'ram': ram, 'token': 'set' if tok else 'unset'}
    if json_:
        return _js(so)
    lines = [f'mode: {mo}' + (f" · overflow {cfg['overflow']}" if mo == 'mixed' else '')]
    if roc:
        lines.append(f"runOn: {roc['local']} local / {roc['cloud']} cloud · fallbacks to the cloud in 24 h: {roc['fallbacks']}" + (f" (last {roc['last']})" if roc['last'] else ''))
    else:
        lines.append('runOn: not set: every unit cloud (local bench runon -Write <kit.local.json> lists them all)')
    if cfg['retiredUse']:
        lines.append('WARNING: models.local.use is retired and ignored: local bench runon -Write <kit.local.json> folds it into models.runOn')
    if sv['up']:
        fb = f" (forbidden: {', '.join(so['forbidden'])})" if so['forbidden'] else ''
        lines.append(f"server {cfg['baseUrl']}: up, serves {', '.join(sv['ids'])}{fb}")
    else:
        lines.append(f"server {cfg['baseUrl']}: DOWN ({sv['error']})")
    lines.append(f"seats: {len(sts['leases'])}/{cfg['maxConcurrent']}" + (f" ({', '.join(so['holders'])})" if sts['leases'] else '') + f" · {len(sts['waiting'])} waiting")
    verdict = 'ok, a model is resident (no new start)' if ram['resident'] else 'ok' if ram['ok'] else 'SHORT'
    lines.append(f"RAM: {_n(ram['availGB'])} GB available, a start needs {_n(ram['needGB'])} GB over the {_n(ram['keepFreeGB'])} GB floor: {verdict}")
    lines.append(f"token ({format_token_ref(cfg['token'])}): {so['token']}")
    return lines


@cli.aliases(deadline_sec=['DeadlineSeconds'], timeout_sec=['TimeoutSeconds'])
def local(client: Literal['claude', 'desktop', 'code', 'status', 'bench', 'resolve', 'run'], *rest, unit='', job_file='', fnv='', deadline_sec: int = 0,
          model='', unsafe: bool = False, print_: bool = False, json_: bool = False, prompt_file='', schema_file='', agent_type='', agent='', session='',
          wait_minutes: float = -1.0, set_='', roles='', ids='', against='', n: int = 0, since='', transcripts='', timeout_sec: int = 0, force: bool = False,
          add: bool = False, degrade='', judge='', write='', write_runon_evidence: bool = False, min_: int = 0, curate: int = 0, keep='', unfreeze: bool = False,
          by_tier: bool = False):
    """Run a local-model management action (status, preflight, seats, env, run)."""
    agent = agent or os.environ.get('CLAUDE_AGENT') or 'main'
    rest = [x for x in rest if x is not None]
    if client == 'bench':
        return _bench(rest, agent, json_, force, add, write_runon_evidence, n, min_, timeout_sec, curate, unfreeze, by_tier,
                      [('-Model', model), ('-Set', set_), ('-Roles', roles), ('-Ids', ids), ('-Against', against), ('-Degrade', degrade), ('-Judge', judge),
                       ('-Since', since), ('-Transcripts', transcripts), ('-Write', write), ('-Keep', keep)])
    if client == 'resolve':   # one run unit: cloud | local and how a local one starts (the coordinator, before each spawn)
        if not unit:
            cli.stop('local resolve: -Unit <agent | agent@kind | agentType:step label> (local bench runon lists them)')
        rs = resolve_run_on(unit)
        lib = LIB_DIR.replace('\\', '/')
        rs['launch'] = (f"python -X utf8 {lib}/crafty.py local claude -AgentType {re.split('[:@]', unit)[0]} -PromptFile <prompt file> -SchemaFile <schema file>"
                        + (' (a workflow step: local run -JobFile)' if re.match(r'^\w+:', unit) else '')) if rs['on'] == 'local' else ''
        if json_:
            return _js(rs)
        print(f"{rs['on']}   {unit} ({rs['why']})")
        if rs['launch']:
            print(f"launch: {rs['launch']}; refused or exit 3: spawn it on the cloud and say so (add_run_on_fallback logs a workflow step's)")
        return 0
    if client == 'run':
        return _run_job(job_file, fnv, deadline_sec, agent)
    cfg = local_model_config()
    tok = local_model_token(cfg['token'])
    if client == 'status':
        return _status(cfg, tok, json_)
    return _start(client, rest, cfg, tok, model, unsafe, print_, json_, prompt_file, schema_file, agent_type, agent, session, wait_minutes)


def _start(client, rest, cfg, tok, model, unsafe, print_, json_, prompt_file, schema_file, agent_type, agent, session, wait_minutes):
    """local claude | desktop | code: the checks in order, a seat, then the client."""
    headless = bool(prompt_file)
    if headless and client != 'claude':
        cli.stop(f'local {client}: -PromptFile runs claude only')
    if headless and not osp.isfile(prompt_file):
        cli.stop(f'local: no prompt file {prompt_file}')
    if schema_file and not (headless and osp.isfile(schema_file)):
        cli.stop(f'local: -SchemaFile needs -PromptFile and an existing file ({schema_file})')
    if agent_type and not headless:
        cli.stop('local: -AgentType runs a crew agent headless: claude -PromptFile only')
    if agent_type and not schema_file:   # a crew agent never runs free-text local: the caller runs it on the cloud
        cli.stop(f'REFUSED local {client}: -AgentType {agent_type} without -SchemaFile (a local agent answers through StructuredOutput)', 1)
    if unsafe and client in ('desktop', 'code'):
        cli.stop(f'local {client}: -Unsafe has no flag there')
    if unsafe and not print_ and (headless or os.environ.get('CLAUDECODE') or os.environ.get('CLAUDE_AGENT') or not sys.stdin.isatty()):
        cli.stop("local: -Unsafe is for a person's own interactive session (agents never skip permissions): refused from an agent shell, piped input or -PromptFile")
    mdl = model or (cfg['defaultModel'] if headless else '')   # interactive claude: the server's default unless -Model
    env_map = local_model_env(client, cfg, tok, mdl)
    bad = [x for x in local_model_ids(env_map, rest, mdl) if local_model_forbidden(cfg, x)]
    if bad:
        cli.stop(f"REFUSED local {client}: model {', '.join(bad)} is forbidden here (models.local.forbiddenModels)", 1)
    exe = resolve_local_model_exe(client, cfg)
    if agent_type and exe and re.search(r'(?i)\.(cmd|bat)$', exe):
        cli.stop(f'REFUSED local {client}: {exe} is a .cmd shim: cmd.exe cuts the inline crew agent (quotes, 8191 chars); use the native claude install (models.local.commands.claude)', 1)
    argv = local_model_args(client, cfg, mdl, unsafe, prompt_file, schema_file, agent_type, rest)
    if print_:
        po = {'client': client, 'exe': exe or '', 'args': argv, 'model': mdl or '(server default)', 'baseUrl': cfg['baseUrl'], 'mode': model_mode(),
              'token': 'set' if tok else 'unset', 'env': format_local_env(env_map, tok)}
        if json_:
            return _js(po)
        out = [f"local {client}: {exe or f'(not found: models.local.commands.{client})'} {' '.join(argv)}",
               f"server {cfg['baseUrl']} · model {po['model']} · token ({format_token_ref(cfg['token'])}) {po['token']} · nothing started (-Print)"]
        return out + [f'  {k}={v}' for k, v in po['env'].items()]
    if not exe:
        cli.stop(f"REFUSED local {client}: {client} not found (models.local.commands.{client}: {', '.join(cfg['commands'].get(client) or [])})", 1)
    sv = local_model_served(cfg, tok)   # first: a down server is the cause, never the RAM check that could not ask it
    if not sv['up']:
        cli.stop(f"REFUSED local {client}: no local model server at {cfg['baseUrl']} ({sv['error']}): start it or set models.local.baseUrl", 1)
    ram = local_model_ram(cfg, tok, mdl)
    if not ram['ok']:
        cli.stop(f"REFUSED local {client}: RAM {_n(ram['availGB'])} GB available; a local start needs {_n(ram['needGB'])} GB over the {_n(ram['keepFreeGB'])} GB floor (models.local.needGB, gate.keepFreeGB)", 1)
    ok_ids = [x for x in sv['ids'] if not local_model_forbidden(cfg, x)]
    if mdl and mdl not in sv['ids']:
        cli.stop(f"REFUSED local {client}: model {mdl} is not served at {cfg['baseUrl']} (served: {', '.join(ok_ids)})", 1)
    if not mdl and len(sv['ids']) != len(ok_ids):   # no id named: a one-model server would answer with the forbidden one
        if cfg['defaultModel'] and cfg['defaultModel'] in ok_ids:
            mdl = env_map['ANTHROPIC_MODEL'] = cfg['defaultModel']
        else:
            cli.stop(f"REFUSED local {client}: {cfg['baseUrl']} serves a forbidden model ({', '.join(x for x in sv['ids'] if x not in ok_ids)}): pass -Model <an allowed id> or set models.local.defaultModel", 1)
    sctx = local_model_ctx(cfg, tok, mdl)
    if sctx:   # budgets follow the served context; board join flags a declared row that differs
        env_map['KIT_LOCAL_CTX'] = str(sctx)
    over = headless and model_mode() == 'mixed' and cfg['overflow'] == 'cloud'
    wait = wait_minutes if wait_minutes >= 0 else params.num('models.local.queueMinutes')
    if over:   # overflow cloud: a brief wait (a local step takes ~20 s), then the cloud
        wait = min(wait, 0.5)   # param-ok: the owner's "waits briefly"
    t0 = time.time()
    seat = use_local_ai('local-model', agent=agent, session=session, wait_minutes=wait, max_=cfg['maxConcurrent'])
    if not over and wait > 0 and (seat or wait_minutes < 0):   # a wait that got a seat; a full default wait at the limit: censored; -WaitMinutes 0 never waited
        with contextlib.suppress(Exception):
            params.add_elapsed('models.local.queueMinutes', time.time() - t0)
    if not seat:
        mc = cfg['maxConcurrent']
        full = f"local model seats full ({mc}/{mc}: {', '.join(str(x.get('agent')) for x in local_ai_state('local-model')['leases'])})"
        if over:
            cli.stop(f'OVERFLOW cloud: {full} -> run this step on the cloud (models.local.overflow)', 3)
        cli.stop(f'QUEUED: {full} after {_n(wait)} min -> rerun', 3)
    env = {**os.environ, **env_map}
    if client in ('desktop', 'code'):
        return _start_app(client, exe, argv, env, cfg)
    try:   # the env goes to the child only: this process keeps its own
        if headless:
            with open(prompt_file, encoding='utf-8-sig') as h:
                rc = subprocess.run([exe, *argv], input=h.read(), env=env, text=True, encoding='utf-8').returncode
        else:
            rc = subprocess.call([exe, *argv], env=env)
    finally:
        remove_local_ai('local-model')
    return (10 + rc if rc in (1, 2, 3) else rc) if rc else 0   # 1-3 are the verb's own codes


def _start_app(client, exe, argv, env, cfg):
    """desktop / code: started detached; the seat follows the app's process."""
    try:
        # a <app>/bin/<x>.cmd shim (VS Code) starts the app and exits: start the app's exe so the seat follows the window
        if re.search(r'(?i)\.(cmd|bat)$', exe) and osp.basename(osp.dirname(exe)).lower() == 'bin':
            app = osp.dirname(osp.dirname(exe))
            ax = sorted(f for f in os.listdir(app) if f.lower().endswith('.exe') and not f.lower().startswith('unins') and osp.isfile(osp.join(app, f)))
            if ax:
                exe = osp.join(app, ax[0])
        # a .cmd shim runs in cmd.exe: hidden window (a GUI app ignores CREATE_NO_WINDOW and shows its own)
        child = spawn_hidden([exe, *argv], group=os.name != 'nt', env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            code = child.wait(5)
            remove_local_ai('local-model')
            cli.stop(f'REFUSED local {client}: {client} exited at once (code {code}): an open instance took the call without this env (close it first), or set models.local.commands.{client} to the app\'s exe', 1)
        except subprocess.TimeoutExpired:
            pass
        me = os.getpid()

        def move(st):   # the seat lives as long as the app
            for ls in st['leases']:
                if ls.get('pid') == me:
                    ls['pid'], ls['pidStart'] = child.pid, pid_start(child.pid)
        update_local_ai('local-model', move)
    except cli.Stop:
        raise
    except Exception:
        remove_local_ai('local-model')
        raise
    return f"started {client} (pid {child.pid}) on {cfg['baseUrl']}; its seat frees when that process ends"
