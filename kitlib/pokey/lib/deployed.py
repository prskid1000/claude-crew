"""pokey deployed + the deploy-kind registry (lib/deployed.py; kitlib/crafty/parity.json deploy-kind).
Usage: verb `deployed -Mrs <repo!iid,...> [-Target t] [-Json|-Detail|-Lines] [-Exclude rx] [-TimeoutSec n]` (pokey.py VERBS);
bossy deploys imports deploy_kind, run_deploy_kind, deploy_paths, deploy_touched, ssh_service_cmd, ssh_sudo, ssh_key, sq,
bounded_ssh; prepare / finalize call deployed_rows. Exit codes: 0 every MR x target DEPLOYED or N/A (-Json: always 0) · 1 not.
Sections: L21-84 helpers · L87-255 probe · L258-776 kinds · L779-1226 deployed"""
import base64, contextlib, copy, datetime, fnmatch, json, os, queue, re, subprocess, threading, time
import os.path as osp
from concurrent.futures import ThreadPoolExecutor

from _kit import adapters, clock, host, log, net, stops
from _kit.config import setting, split_list, value
from _kit.fmt import text_of as _s
from _kit.jsonio import compact, read_json, read_jsonl, write_atomic
from _kit.locks import locked
from _kit.params import add_elapsed, param
from _kit.paths import KIT_DIR, hash_text, kit_path, kit_stamp, slug
from _kit.proc import git, run_exe, which
from pokey.lib.common import kit_cmd, mem


# ---- helpers: former-shell string and time rules
def _list(v):
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, '')]


def _g(o, k, default=None):
    return o.get(k, default) if isinstance(o, dict) else default


def _dt(v):
    """clock.parse: a stamp -> aware datetime (naive = local); raises ValueError on bad text (as the cast threw)."""
    t = clock.parse(v)
    if t is None:
        raise ValueError(f'not a time: {v!r}')
    return t


def _local(v):
    return _dt(v).astimezone()


def _iso(v):
    """mergedAt: ConvertFrom-Json made it a date: yyyy-MM-ddTHH:mm:sszzz (UTC stays +00:00, an offset converts to local)."""
    try:
        t = _dt(v)
    except (ValueError, TypeError):
        return _s(v)
    t = t if t.utcoffset() == datetime.timedelta(0) else t.astimezone()
    z = t.strftime('%z')
    return t.strftime('%Y-%m-%dT%H:%M:%S') + f'{z[:3]}:{z[3:]}'


def _git(d, *args, timeout=60):
    return git(d, *args, timeout=timeout)


def sh(c):
    """Execute a shell command string (via cmd /d /c on Windows, /bin/sh on POSIX), returning stdout lines."""
    argv = ['cmd.exe', '/d', '/c', c] if os.name == 'nt' else ['/bin/sh', '-c', c]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)   # param-ok: hang bound
    except (OSError, subprocess.TimeoutExpired):
        return []
    return r.stdout.splitlines()


def sq(v):
    """Sq: a POSIX single-quoted word."""
    return "'" + _s(v).replace("'", "'\\''") + "'"


def deploy_paths(d):
    """Get-DeployPaths: deploys[].paths, else its ssh.subdir/** (a monorepo host installs only that folder); [] = every MR."""
    if _g(d, 'paths'):
        return _list(d['paths'])
    sub = _s(_g(_g(d, 'ssh'), 'subdir')).strip('/')
    return [f'{sub}/**'] if sub else []


def deploy_touched(d, files):
    """Test-DeployTouched: glob ** any depth, * and ? within one folder, the rest literal."""
    rx = ['^' + re.escape(p).replace(r'\*\*/', '(.*/)?').replace(r'\*\*', '.*').replace(r'\*', '[^/]*').replace(r'\?', '[^/]') + '$'
          for p in deploy_paths(d)]
    return not rx or any(re.search(x, f, re.I) for f in files for x in rx)


# ---- probe: version probe, ssh (bounded, memoised per run)
def bounded_ssh(args, sec):
    """Run ssh bounded by sec (deploy.sshTimeoutSec), returning stdout lines or [] on timeout."""
    if not which('ssh'):
        return []
    r = run_exe('ssh', args, timeout=sec)
    return [] if r.timed_out else [x for x in r.out.splitlines() if x]


def ssh_service_cmd(s, verb, svc):
    """Render SSH service management command (systemd | docker | pm2 | custom) with {svc} quoted."""
    m = _s(_g(s, 'manager')).lower()
    if not m and (_g(s, 'restartCmd') or _g(s, 'statusCmd')):
        m = 'custom'
    if not m:
        m = _s(setting('deploy.ssh.manager', '')).lower()
    t = {'systemd': {'restart': 'systemctl restart {svc}', 'status': 'systemctl is-active {svc}', 'since': 'systemctl show -p ActiveEnterTimestamp --value {svc}'},   # arch-ok: host presets
         'docker': {'restart': 'docker restart {svc}', 'status': "docker inspect -f '{{.State.Status}}' {svc}", 'since': "docker inspect -f '{{.State.StartedAt}}' {svc}"},
         'pm2': {'restart': 'pm2 restart {svc}', 'status': 'pm2 pid {svc}', 'since': ''}}.get(m, {}).get(verb)
    if m == 'custom':
        t = _s(mem(s, f'{verb}Cmd'))
    return t.replace('{svc}', sq(svc)) if t else ''


def ssh_sudo(s):
    """Return True if sudo is configured via ssh.sudo or deploy.ssh.sudo (default false)."""
    from _kit import steps
    return _g(s, 'sudo') is True if _g(s, 'sudo') is not None else steps.step('deploy.ssh.sudo') is True


def ssh_key(s):
    """Resolve SSH private key path from ssh.key or deploy.ssh.key with leading ~ expanded."""
    return re.sub(r'^~', lambda _: osp.expanduser('~'), _s(_g(s, 'key') or setting('deploy.ssh.key', '')))


def _ssh_opts(s, key):
    return (['-i', key] if key else []) + ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new', _s(_g(s, 'host'))]


AWK = ('NR == FNR { if (length($0) > 66) a[substr($0, 67)] = substr($0, 1, 64); next } length($0) > 66 { p = substr($0, 67); '
       'if (!(p in a)) print "not installed: " p; else if (a[p] != substr($0, 1, 64)) print "differs: " p }')


def ssh_script(s, sha):
    """The host check (bash): HEAD, deployed sha, ancestry, service start, tracked files vs the installed app."""
    sub = _s(_g(s, 'subdir')).strip('/')
    xs = ' '.join(sq(x) for x in _list(_g(s, 'exclude')) + ['*.log', '*.log.*'])   # a tracked rotated log is runtime, not code
    sc = ssh_service_cmd(s, 'since', _g(s, 'service')) if _g(s, 'service') else ''
    lines = ['{',
             f"R={sq(_s(_g(s, 'repoDir')).rstrip('/'))}; SUB={sq(sub)}; A={sq(_s(_g(s, 'appDir')).rstrip('/'))}; X=({xs}); SU={chr(39) + 'sudo -n' + chr(39) if ssh_sudo(s) else ''}",
             'H=sha256sum; command -v sha256sum >/dev/null || H="shasum -a 256"',
             'echo "HEAD=$(git -C "$R" rev-parse --short HEAD 2>/dev/null) $(git -C "$R" log -1 --format=%cI HEAD 2>/dev/null)"']
    if _g(s, 'shaFile'):
        lines.append(f'echo "DSHA=$($SU cat {sq(s["shaFile"])} 2>/dev/null | head -c 64)"')
    lines.append(f'if git -C "$R" merge-base --is-ancestor {sha} HEAD 2>/dev/null; then echo ANC=yes; else echo ANC=no; fi')
    if sc:
        lines.append(f'echo "SVC=$({sc} 2>/dev/null)"')
        # a failed restart leaves the old process running over the new files
        lines.append(f'echo "OLD=$(s=$(date -d "$({sc} 2>/dev/null)" +%s 2>/dev/null) && cd {sq(_s(_g(s, "appDir")))} && '
                     f'n=$(git -C {sq(_s(_g(s, "repoDir")))} ls-files {sq(sub) if sub else ""} | sed "s|^{sub + "/" if sub else ""}||" | tr "\\n" "\\0" | '
                     f'xargs -0 stat -c %Y 2>/dev/null | sort -n | tail -1) && [ "$n" -gt "$s" ] && echo yes)"')
    lines += ['skip() { local c pat cs; IFS=/ read -ra cs <<< "$1"; for c in "${cs[@]}"; do for pat in "${X[@]}"; do [[ $c == $pat ]] && return 0; done; done; return 1; }',
              'cd "$R" 2>/dev/null || { echo RC=2; echo "DIFF=cannot cd to $R"; exit 0; }',
              '$SU test -d "$A" 2>/dev/null || { echo RC=2; echo "DIFF=$SU test -d $A failed (no app dir / passwordless sudo: ssh.sudo false)"; exit 0; }',
              'L=$(mktemp) || { echo RC=2; echo "DIFF=mktemp failed"; exit 0; }; trap \'rm -f "$L"\' EXIT',
              'git ls-files -z -- ${SUB:+"$SUB"} | while IFS= read -r -d "" f; do r="${f#"$SUB"/}"; skip "$r" || printf "%s\\0" "$r"; done > "$L"',
              'N=$(tr -cd "\\0" < "$L" | wc -c); echo "FILES=$N"',
              '[ "$N" -gt 0 ] || { echo RC=2; echo "DIFF=git ls-files lists no tracked files under ${SUB:-the repo}"; exit 0; }',
              'src=$(cd "$R/$SUB" && xargs -0 $H -- < "$L" 2>/dev/null)',
              'app=$($SU sh -c \'cd "$1" && shift && xargs -0 "$@" -- 2>/dev/null\' _ "$A" $H < "$L")',
              f'out=$(awk {sq(AWK)} <(printf \'%s\\n\' "$app") <(printf \'%s\\n\' "$src"))',
              'if [ -n "$out" ]; then echo RC=1; printf "%s\\n" "$out" | sed "s/^/DIFF=/"; else echo RC=0; fi',
              '}']
    return '\n'.join(lines)


def http_get(u):
    """One bounded GET, redirects followed -> (HTTP status, body); (0, why) when nothing answers."""
    import urllib.error, urllib.request
    from _kit.os_ import test_mark
    pm = test_mark()   # a probe is env traffic too: it names its sender
    hd = {**pm['headers'], 'User-Agent': pm['ua']} if pm else {}
    try:
        with net.open_url(urllib.request.Request(u, headers=hd), 30) as res:   # param-ok: hang bound
            return res.status, res.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as e:
        return e.code, ''
    except Exception as e:   # noqa: BLE001 (any failure = no answer)
        return 0, str(e)[:120]


def health(d):
    """deploys[].health -> (state, line). A URL: any 2xx; {url, status}: also the JSON answer's `status` (an API: UP);
    'none: <why>': no server to ask. States: ok | fail | na | missing (no usable value)."""
    h = _g(d, 'health')
    if re.match(r'none:\s*\S', _s(h), re.I):
        return 'na', _s(h)
    u, want = (_s(_g(h, 'url')), _s(_g(h, 'status'))) if isinstance(h, dict) else (_s(h), '')
    if not re.match(r'https?://', u, re.I) or isinstance(h, dict) and not want:
        return 'missing', "no deploys[].health: a URL, {url, status} (an API) or 'none: <why>'"
    code, body = http_get(u)
    if not 200 <= code < 300:
        return 'fail', f"{u}: {f'HTTP {code}' if code else f'no answer ({body})'}"
    if not want:
        return 'ok', f'{u}: HTTP {code}'
    try:
        got = _s(_g(json.loads(body), 'status'))
    except ValueError:
        got = ''
    return 'ok' if got.lower() == want.lower() else 'fail', f"{u}: HTTP {code}, status {got or 'missing'}{'' if got.lower() == want.lower() else f' (want {want})'}"


def probe(d, r):
    """Probe: the live commit from a tag (newest matching), a URL or a command (probeField, probeRegex); '' when none."""
    if _g(d, 'tag'):
        co = _s(_g(r, 'checkout'))
        _git(co, 'fetch', '-q', '--tags')
        return next((t for t in _git(co, 'tag', '--sort=-creatordate').out.splitlines() if re.search(d['tag'], t, re.I)), None)
    pr = _s(_g(d, 'probe'))
    if re.match(r'^https?://', pr, re.I):
        code, o = http_get(pr)
        o = o if 200 <= code < 300 else ''
    else:
        o = '\n'.join(sh(pr))
    if _g(d, 'probeField'):
        try:
            j = json.loads(o)
            for k in str(d['probeField']).split('.'):
                j = mem(j, k)
            o = _s(j)
        except ValueError:
            o = ''
    if _g(d, 'probeRegex'):
        m = re.search(str(d['probeRegex']), o, re.I)
        return m.group(1) if m else ''
    m = re.search(r'\b[0-9a-f]{7,40}\b', o, re.I)
    return m.group(0) if m else ''


def local_ancestor(d, sha, commit):
    """LocalAncestor: True / False from the checkout; None if the checkout or either commit is missing."""
    if not d or not osp.exists(d):
        return None
    return {0: True, 1: False}.get(_git(d, 'merge-base', '--is-ancestor', _s(sha), _s(commit)).code)   # 128: a commit it lacks


def local_same(d, a, b, files):
    """LocalSame: files equal in commits a and b; None if the checkout or either commit is missing."""
    if not d or not osp.exists(d):
        return None
    r = _git(d, '-c', 'core.quotePath=off', 'diff', '--no-renames', '--name-only', a, b, '--')   # no pathspecs: no command-line limit
    if r.code != 0:
        return None
    fl = {f.lower() for f in files}
    return not any(x.lower() in fl for x in r.out.splitlines())


def beat_shared(key, call):
    """Get-BeatShared (K93): a supervise beat's parallel probes share one answer per key (KIT_API_BEAT folder; failed = 'null')."""
    bd = osp.join(kit_path('cache', create=True), 'api-memo', os.environ.get('KIT_API_BEAT', ''))
    os.makedirs(bd, exist_ok=True)
    bk = re.sub(r'[^\w.=-]+', '_', key)
    bf = osp.join(bd, f'{bk[:60]}-{hash_text(key)[:16]}.json')
    with locked(bf):
        if osp.exists(bf):
            return read_json(bf)
        v = call()
        write_atomic(bf, 'null' if v is None else json.dumps(v, ensure_ascii=False, separators=(',', ':'), default=str))
        return v


# ---- kinds: deploy-kind registry. Verbs: isDeployed (a row; a['ctx'] = the deployed probe), lastDeploy ({at, source} | None),
# isRunning (True | False | None), restart, plan (a hint line), deploy ({id, note}). A verb a kind lacks = UNKNOWN.
def deploy_kind(d):
    """Resolve deploy kind from deploys[].kind or row keys (laneApk, ssh, tag, probe, manual, awsStack, command; branch -> ci-job)."""
    if _g(d, 'kind'):
        return _s(d['kind'])
    for k in ('laneApk', 'ssh', 'tag', 'probe', 'manual', 'awsStack', 'command'):
        v = mem(d, k)
        if isinstance(v, dict) or v:   # an object is true in the former shell, even an empty one
            return k
    return 'ci-job' if _g(d, 'branch') else ''


def run_deploy_kind(d, verb, a=None):
    """Invoke handler verb for a deploy row's kind; returns None if the kind lacks that verb."""
    ad = adapters.ADAPTERS.get('deploy-kind', {}).get(deploy_kind(d))
    if not ad or verb not in ad:
        return None
    a = {'d': d, **(a or {})}
    return ad[verb](a, verb) if verb in adapters.READS['deploy-kind'] else _unless_stopped(verb, a, ad[verb])


def _unless_stopped(verb, a, f):
    """f(a, verb) unless the owner's stop covers the MRs or the agent of this deploy or restart: a deploy answers {notStarted}, a restart raises."""
    tgt, began, was = _s(_g(a['d'], 'target')), False, {k: os.environ.get(k) for k in ('KIT_RUN', 'KIT_AGENT')}
    me = log.CALL.get('who') or {}
    try:
        with stops.acting(f'{verb} {tgt}', agent=a.get('agent'), mrs=_list(a.get('mrs'))):
            for k, v in (('KIT_AGENT', _s(a.get('agent') or me.get('agent'))), ('KIT_RUN', _s(me.get('run')) or f'deploy-{slug(tgt)}')):   # its child (deploy merge) pushes under this name: a later stop of the deployer finds it
                if v and not was[k]:
                    os.environ[k] = v
            began = True
            return f(a, verb)
    except stops.Stopped as e:
        if verb != 'deploy' or began:   # stopped half way: never "not started", its run file stays
            raise
        return {'notStarted': True, 'note': str(e)}
    finally:
        for k, v in was.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})


def _cmd(d, verb, a):
    """__DkCmd: deploys[].command.<verb> ({sha} {target} {branch} {repo} {mr} {service}) -> its trimmed answer."""
    from _kit.net import run_command
    return _s(run_command('deploy-kind', _g(d, 'command'), verb, {'target': _s(_g(d, 'target')), 'branch': _s(_g(d, 'branch')), **a})).strip()


def _head(r, d):
    """__DkHead: the commit a deploy ships: the deploy branch's remote head in the checkout, else its HEAD (a lane APK: always, it is built from the checkout)."""
    co = _g(r, 'checkout')
    if not co:
        return ''
    h = '' if deploy_kind(d) == 'laneApk' else _git(co, 'rev-parse', '--verify', '--quiet', f"origin/{_g(d, 'branch') or 'HEAD'}").out.strip()
    return h or _git(co, 'rev-parse', 'HEAD').out.strip()


def _merge_to(a):
    """__DkMergeTo: -To <env>, plus -Branch when -To matches several rows of the repo."""
    d, env = a['d'], _s(a.get('env') or _g(a['d'], 'target'))
    many = len([x for x in _list(_g(a.get('repo'), 'deploys')) if _s(_g(x, 'target')) == env or _s(_g(x, 'branch')) == env]) > 1
    return ['-To', env] + (['-Branch', _s(d['branch'])] if _g(d, 'branch') and many else [])


def _merge_args(a):
    """A plan text's whole deploy merge words: -Repo <checkout> first (deploy merge refuses without it), then _merge_to."""
    return ['-Repo', _s(_g(a.get('repo'), 'checkout') or _g(a.get('repo'), 'name') or '<checkout>'), *_merge_to(a)]


def _merge(a, push=False):
    """__DkMerge: bossy deploy merge as a child (its exit would end deploy run before its other rows) -> its last line."""
    rp = a.get('repo') or {}
    mrs = [x for x in _list(a.get('mrs'))]
    args = ['deploy', 'merge', '-Repo', _s(_g(rp, 'checkout') or _g(rp, 'name')), *_merge_to(a), '-Push' if push else '-Mr']
    args += (['-Mrs', ','.join(map(str, mrs))] if mrs else []) + (['-Decision', _s(a['decision'])] if a.get('decision') else [])
    code, out = kit_cmd('bossy', *args)
    if code:
        raise RuntimeError('\n'.join(out).strip())
    return ' · '.join([*(x.strip() for x in out if x.startswith('NOT IN THE LIST')), (out or [''])[-1].strip()])


def repeatable(d):
    """A row whose deploy verb starts nothing twice: a deploy merge (resumes its open MR, else nothing to merge), a tag (one per head), a person's deploy, the local lane APK build."""
    s = _g(d, 'ssh') or {}
    return deploy_kind(d) in ('ci-job', 'branch-mr', 'tag', 'manual', 'laneApk') or (deploy_kind(d) == 'ssh' and not _g(s, 'deployCmd'))


def _lock(d):
    """__DkSshLock: deploys[].ssh.lockFile, else /tmp/kit-deploy-<target>.lock (a path on the remote host)."""
    lf = _g(_g(d, 'ssh'), 'lockFile')
    return _s(lf) if lf else f"/tmp/kit-deploy-{slug(_s(_g(d, 'target')))}.lock"   # arch-ok: a path on the remote host


def _run_at(pl):
    return _local(_g(pl, 'updated_at') or _g(pl, 'created_at'))


def _tag_runs(a, mx):
    """__DkTagRuns: CI runs of the newest mx tags matching deploys[].tag, each tagged with its tag."""
    co = next((_g(r, 'checkout') for r in _list(value('repos', [])) if _g(r, 'name') == a.get('name')), None)
    if not co:
        return []
    tags = [t for t in _git(co, 'tag', '--sort=-creatordate').out.splitlines() if re.search(_s(_g(a['d'], 'tag')), t, re.I)][:mx]
    return [{**pl, 'tag': tg} for tg in tags for pl in _list(host.invoke('ci.runs', {'repo': a.get('repo'), 'ref': tg, 'per_page': 5})) if pl]


def _stack(d):
    """__DkStack: describe-stacks -> {at (LastUpdatedTime, else CreationTime), status} | None."""
    ra = ['--region', _s(d['region'])] if _g(d, 'region') else []
    o = run_exe('aws', ['cloudformation', 'describe-stacks', *ra, '--stack-name', _s(_g(d, 'awsStack')), '--query',   # param-ok: hang bound
                        'Stacks[0].[LastUpdatedTime,StackStatus,CreationTime]', '--output', 'text'], timeout=120).out.strip()
    if not o:
        return None
    p = re.split(r'\s+', o) + ['', '', '']
    return {'at': p[2] if p[0] == 'None' else p[0], 'status': p[1]}


def _cmd_is_deployed(a, v):
    c, d = a['ctx'], a['d']
    o = _cmd(d, 'isDeployed', {'sha': c.sha, 'repo': _s(_g(c.r, 'name')), 'mr': c.ref})
    if not o:
        return c.row(d, 'UNKNOWN', 'command isDeployed gave no answer (deploys[].command.isDeployed)')
    if re.match(r'^(DEPLOYED|yes|true)\b', o, re.I):
        return c.row(d, 'DEPLOYED', f'command: {o}')
    if re.match(r'^(NOT-DEPLOYED|no|false)\b', o, re.I):
        return c.row(d, 'NOT-DEPLOYED', f'command: {o}')
    m = re.search(r'\b[0-9a-f]{7,40}\b', o, re.I)
    if not m:
        return c.row(d, 'UNKNOWN', f'command isDeployed: {o}')
    on = local_ancestor(_g(c.r, 'checkout'), c.sha, m.group(0))
    if on is None:
        on = c.on_ref(c.sha, m.group(0))
    return c.row(d, 'DEPLOYED' if on else 'NOT-DEPLOYED', f"live commit {m.group(0)} {'holds' if on else 'lacks'} {c.s8}")


def _cmd_last(a, v):
    o = _cmd(a['d'], 'lastDeploy', {})
    try:
        return {'at': _local(o), 'source': f"command {_s(_g(a['d'], 'target'))}"} if o else None
    except ValueError:
        return None


def _cmd_running(a, v):
    o = _cmd(a['d'], 'isRunning', {})
    return True if re.match(r'^(yes|true|running)\b', o, re.I) else (False if o else None)


def cmd_deploy(a, v=''):
    """_cmd_deploy unless a stop holds it."""
    return _unless_stopped('deploy', a, _cmd_deploy)


def _cmd_deploy(a, v=''):
    """Run deploys[].command.deploy once: {id}, {notStarted} without a command, or a note alone when it failed or timed out (it may have deployed)."""
    d, rp = a['d'], a.get('repo')
    if not _g(_g(d, 'command'), 'deploy'):
        return {'notStarted': True, 'note': 'no deploys[].command.deploy: a person deploys'}
    host.LAST_FAILED = None
    o = _cmd(d, 'deploy', {'sha': a.get('sha') or _head(rp, d), 'repo': _s(_g(rp, 'name')), 'mr': ','.join(map(str, _list(a.get('mrs'))))})
    return {'note': 'command.deploy failed or timed out'} if host.LAST_FAILED else {'id': _s(o).strip() or 'command.deploy'}


def cmd_restart(a, v=''):
    """_cmd_restart unless a stop holds it."""
    return _unless_stopped('restart', a, _cmd_restart)


def _cmd_restart(a, v=''):
    """Run deploys[].command.restart: its answer; {skip} without one; raises when it failed (an empty answer read as RESTARTED)."""
    if not _g(_g(a['d'], 'command'), 'restart'):
        return {'skip': True}
    host.LAST_FAILED = None
    o = _cmd(a['d'], 'restart', {'service': _s(a.get('service'))})
    if host.LAST_FAILED:
        raise RuntimeError(f'command.{host.LAST_ERROR}')
    return o


adapters.register('deploy-kind', 'command', {   # adapter:deploy-kind/command
    'isDeployed': _cmd_is_deployed, 'lastDeploy': _cmd_last, 'isRunning': _cmd_running, 'restart': _cmd_restart,
    'deploy': _cmd_deploy,
    'plan': lambda a, v: f"deploys[].command.deploy runs (bossy.py deploy run -To {_s(_g(a['d'], 'target'))})"})


def _ci_later(runs, hit, end, job_of):
    """(run, end) of the deploy job that finished last after the one of run hit (end), or None: an older pipeline's job run again is a rollback.
    job_of(run) -> (state, finished_at); a run not changed since end is not asked."""
    last, end = None, clock.parse(end)
    for pl in runs if end else ():
        if pl is hit or (moved := clock.parse(_g(pl, 'updated_at'))) and moved <= end:
            continue
        js, fin = job_of(pl)
        if js == 'success' and (fin := clock.parse(fin)) and fin > end:
            last, end = (pl, fin), fin
    return last


def _ci_moved(c, d, at):
    """A run of the deploy branch made up to the kept answer (at) changed after it: its deploy job may have run again."""
    at = clock.parse(at)
    return bool([pl for pl in _list(c.hv('ci.runs', {'ref': _g(d, 'branch'), 'per_page': 10}))
                 if at and (made := clock.parse(_g(pl, 'created_at'))) and made <= at < (clock.parse(_g(pl, 'updated_at')) or at)])


def _ci_reset(c, d, head):
    """The deploy branch no longer holds the commit it had at the kept answer (head): it was set back. Not read: no."""
    at = c.ref_sha(_g(d, 'branch'))
    if not head or not at or at == head:
        return False
    on = local_ancestor(_g(c.r, 'checkout'), head, at)
    if on is None:
        b = c.hv('repo.base', {'a': head, 'b': at})
        on = b is None or _s(_g(b, 'id')).lower() == _s(head).lower()
    return not on


def _ci_is_deployed(a, v):
    """CI deploy job on deploys[].branch (deploys[].job, a -like pattern): the MR on the branch, a green job run holding it and no later deploy job of a run without it."""
    c, d = a['ctx'], a['d']
    br = _g(d, 'branch')
    if not c.on_ref(c.sha, br):
        return c.not_live_row(d, f'not on {br} yet')
    hit, ma, lost, held = None, _g(c.mr, 'merged_at'), False, None
    ra = {'ref': br, 'per_page': 10}
    runs = c.hv('ci.runs', ra)
    if c.hv_key('ci.runs', ra) in c.lost:   # refused for good: not deployed, as before, so supervise goes on asking
        return c.row(d, 'UNKNOWN', f'the CI runs of {br} could not be read: try again')
    for pl in _list(runs):
        if ma and _dt(_g(pl, 'created_at')) < _dt(ma):   # a run older than the merge cannot hold it
            continue
        if _g(pl, 'sha') != c.sha and not c.on_ref(c.sha, _g(pl, 'sha'), br):
            continue
        ja = {'id': _g(pl, 'id')}
        job = next((j for j in _list(c.hv('ci.jobs', ja)) if fnmatch.fnmatch(_s(_g(j, 'name')).lower(), _s(_g(d, 'job')).lower())), None)
        if host.ci_state(_s(_g(job, 'status'))) == 'success':
            hit, held = job, pl
            break
        lost = lost or c.hv_key('ci.jobs', ja) in c.lost
    if hit:
        back = _ci_later(_list(runs), held, _g(hit, 'finished_at'), lambda pl: host.deploy_job(_list(c.hv('ci.jobs', {'id': _g(pl, 'id')})), _s(_g(d, 'job'))))
        if back and _g(back[0], 'sha') != c.sha and not c.on_ref(c.sha, _g(back[0], 'sha'), br):
            return c.not_live_row(d, f"rolled back: {_s(_g(d, 'job'))} of {_s(_g(back[0], 'sha'))[:8]}, which lacks it, ran later ({_local(back[1].isoformat())})")
        if any(c.hv_key('ci.jobs', {'id': _g(pl, 'id')}) in c.lost and _g(pl, 'sha') != c.sha and not c.on_ref(c.sha, _g(pl, 'sha'), br) for pl in _list(runs)):
            return c.row(d, 'UNKNOWN', f'the CI jobs of a later run of {br} could not be read, it may be a rollback: try again')
        return c.row(d, 'DEPLOYED', f"{_s(_g(d, 'job'))} finished {_s(_g(hit, 'finished_at'))}")
    if lost:
        return c.row(d, 'UNKNOWN', f'the CI jobs of {br} could not be read: try again')
    return c.not_live_row(d, f"on {br}, but no successful {_s(_g(d, 'job'))} includes it yet")


def _ci_job(a, pl):
    """(state, finished_at) of the row's deploy job in run pl: the live moment is this job, never the pipeline's post-deploy tests; none = no job set or found."""
    if not _g(a['d'], 'job'):
        return 'none', ''
    try:
        return host.deploy_job(_list(host.invoke('ci.jobs', {'repo': a.get('repo'), 'id': _g(pl, 'id')})), _s(_g(a['d'], 'job')))
    except Exception:
        return 'none', ''


def _ci_last(a, v):
    runs = _list(host.invoke('ci.runs', {'repo': a.get('repo'), 'ref': _g(a['d'], 'branch'), 'per_page': 10}))   # 10: the plan's ancestry read, shared by the beat
    for pl in runs[:5]:
        js, end = _ci_job(a, pl)
        if js == 'success' and end:
            later = _ci_later(runs, pl, end, lambda x: _ci_job(a, x))
            return {'at': _local(later[1].isoformat() if later else end), 'source': f"CI {_s(a.get('name'))} {_s(_g(a['d'], 'branch'))}"}
        if js == 'none' and host.ci_state(_s(_g(pl, 'status'))) == 'success':
            return {'at': _run_at(pl), 'source': f"CI {_s(a.get('name'))} {_s(_g(a['d'], 'branch'))}"}
    return None


def _ci_running(a, v):
    runs = host.invoke('ci.runs', {'repo': a.get('repo'), 'ref': _g(a['d'], 'branch'), 'per_page': 10})
    if runs is None:
        return None   # not read: unknown
    for pl in _list(runs)[:5]:
        w = host.ci_word(_s(_g(pl, 'status')))
        if w == 'success':
            return False
        js = _ci_job(a, pl)[0] if w in ('running', 'pending', 'failed') else 'none'
        if js == 'success':
            return False   # live: the pipeline's post-deploy tests may still run
        if js == 'running' or (js == 'none' and w in ('running', 'pending')):
            return True
    return False


adapters.register('deploy-kind', 'ci-job', {   # adapter:deploy-kind/ci-job
    'isDeployed': _ci_is_deployed, 'lastDeploy': _ci_last, 'isRunning': _ci_running,
    'plan': lambda a, v: f"merge into {_s(_g(a['d'], 'branch'))}; CI job {_s(_g(a['d'], 'job'))} deploys (bossy.py deploy merge {' '.join(_merge_args(a))} -Mr)",
    'deploy': lambda a, v: {'id': _merge(a)}})


def _bm_is_deployed(a, v):
    c, d = a['ctx'], a['d']
    br = _g(d, 'branch')
    return c.row(d, 'DEPLOYED', f'on {br}') if c.on_ref(c.sha, br) else c.not_live_row(d, f'not on {br} yet')


def _bm_last(a, v):
    """On the branch = live: its head commit's time is the last deploy."""
    cm = host.invoke('repo.commit', {'repo': a.get('repo'), 'ref': _g(a['d'], 'branch')})
    return {'at': _local(cm['committed_date']), 'source': f"branch {_s(_g(a['d'], 'branch'))} head"} if _g(cm, 'committed_date') else None


adapters.register('deploy-kind', 'branch-mr', {   # adapter:deploy-kind/branch-mr
    'isDeployed': _bm_is_deployed, 'lastDeploy': _bm_last,
    'plan': lambda a, v: f"deploy MR into {_s(_g(a['d'], 'branch'))} (bossy.py deploy merge {' '.join(_merge_args(a))} -Mr)",
    'deploy': lambda a, v: {'id': _merge(a)},
    'isRunning': lambda a, v: (lambda ms: None if ms is None else any(m and _g(m, 'target_branch') == _g(a['d'], 'branch') for m in _list(ms)))(host.invoke(   # in flight = an open deploy MR
        'mr.list', {'repo': a.get('repo'), 'state': 'opened', 'target_branch': _g(a['d'], 'branch'), 'per_page': 20}))})


def _ssh_deploy(a, v):
    """deploys[].ssh.deployCmd ({sha} {branch}) on the host under the deploy lock; none: a branch row merges (its plan line), else a person deploys."""
    s = _g(a['d'], 'ssh') or {}
    if not _g(s, 'deployCmd'):
        return {'id': _merge(a), 'merged': True} if _g(a['d'], 'branch') else {'note': 'no deploys[].ssh.deployCmd: a person deploys'}
    c = _s(s['deployCmd']).replace('{sha}', a.get('sha') or _head(a.get('repo'), a['d'])).replace('{branch}', _s(_g(a['d'], 'branch')))
    lk = sq(_lock(a['d']))
    c = f'echo $$ > {lk}; trap "rm -f {lk}" EXIT\n{c}'   # the lock isRunning reads: this host shell's pid while it runs
    b64 = base64.b64encode(c.encode('utf-8')).decode()
    o = bounded_ssh(_ssh_opts(s, ssh_key(s)) + [f'echo {b64} | base64 -d | bash && echo KIT_DEPLOY_OK'], param('deploy.sshDeployTimeoutSec'))
    if 'KIT_DEPLOY_OK' not in o:   # the marker proves it ran and exited 0 (a timeout returns nothing)
        return {'note': f"ssh deploy failed or timed out: {' / '.join(o[-3:])}"}
    return {'id': f"ssh {_s(_g(s, 'host'))}", 'note': ' / '.join([x for x in o if x != 'KIT_DEPLOY_OK'][-3:])}


def _ssh_last(a, v):
    """The host's own record: ssh.shaFile's write time and commit, else when the host checkout's HEAD last moved (reflog) and to which commit ('' = it does not say)."""
    s = _g(a['d'], 'ssh') or {}
    su = 'sudo -n ' if ssh_sudo(s) else ''
    c = (f"{su}stat -c %Y {sq(s['shaFile'])} 2>/dev/null || " if _g(s, 'shaFile') else '') + \
        f"git -C {sq(_s(_g(s, 'repoDir')).rstrip('/'))} log -g -1 --date=unix --format=%gd HEAD 2>/dev/null; echo KIT_SHA=$(" + \
        (f"{su}cat {sq(s['shaFile'])} 2>/dev/null | head -c 64" if _g(s, 'shaFile') else f"git -C {sq(_s(_g(s, 'repoDir')).rstrip('/'))} rev-parse HEAD 2>/dev/null") + ')'   # a set shaFile that gives none: no guess from HEAD
    o, _, sha = ' '.join(bounded_ssh(_ssh_opts(s, ssh_key(s)) + [c], int(param('deploy.sshTimeoutSec')))).partition('KIT_SHA=')
    n, sha = re.search(r'\b\d{9,11}\b', o), sorted(re.findall(r'\b[0-9a-f]{7,40}\b', sha.lower()), key=lambda x: (len(x) < 40, x.isdigit()))   # a date or build number beside it is no commit
    if not n:
        return None
    return {'at': datetime.datetime.fromtimestamp(int(n.group(0))).astimezone(), 'commit': sha[0] if sha else '',
            'source': f"ssh {_s(_g(s, 'host'))} {'HEAD moved' if 'HEAD@' in o else _s(_g(s, 'shaFile'))}"}


def _ssh_running(a, v):
    """In flight = the host's deploy lock names a live pid; no answer = None."""
    s = _g(a['d'], 'ssh') or {}
    lk = sq(_lock(a['d']))
    c = 'p=$(cat ' + lk + ' 2>/dev/null); if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then echo KIT_RUN=yes; else echo KIT_RUN=no; fi'
    t0 = time.time()
    o = ' '.join(bounded_ssh(_ssh_opts(s, ssh_key(s)) + [c], int(param('deploy.sshTimeoutSec'))))
    add_elapsed('deploy.sshTimeoutSec', time.time() - t0, failed='KIT_RUN=' not in o)
    return True if 'KIT_RUN=yes' in o else (False if 'KIT_RUN=no' in o else None)


def _ssh_restart(a, v):
    """Restart a target deploy over SSH via bossy.lib.deploys.deploy_restart_ssh."""
    from bossy.lib.deploys import deploy_restart_ssh
    return deploy_restart_ssh(_s(_g(a['d'], 'target')), a['d'], _s(a.get('service')))


adapters.register('deploy-kind', 'ssh', {   # adapter:deploy-kind/ssh
    'isDeployed': lambda a, v: a['ctx'].extra(a['d']), 'restart': _ssh_restart, 'deploy': _ssh_deploy, 'lastDeploy': _ssh_last,
    'isRunning': _ssh_running,
    'plan': lambda a, v: (f"deploys[].ssh.deployCmd on {_s(_g(_g(a['d'], 'ssh'), 'host'))} (bossy.py deploy run -To {_s(_g(a['d'], 'target'))})"
                          if _g(_g(a['d'], 'ssh'), 'deployCmd') else   # no command: a branch row deploys by its merge (12-11 signal: deploy run had nothing to run)
                          f"merge into {_s(_g(a['d'], 'branch'))} (bossy.py deploy merge {' '.join(_merge_args(a))} -Mr)" if _g(a['d'], 'branch') else
                          f"a person deploys on {_s(_g(_g(a['d'], 'ssh'), 'host'))}, then bossy.py deploy record")})


def _tag_last(a, v):
    for pl in _tag_runs(a, 3):
        if host.ci_word(_s(_g(pl, 'status'))) == 'success':
            return {'at': _run_at(pl), 'source': f"CI tag {pl['tag']}"}
    return None


def _tag_running(a, v):
    pl = (_tag_runs(a, 1) or [None])[0]
    return host.ci_word(_s(_g(pl, 'status'))) in ('running', 'pending') if pl else None


adapters.register('deploy-kind', 'tag', {   # adapter:deploy-kind/tag
    'isDeployed': lambda a, v: a['ctx'].extra(a['d']), 'deploy': lambda a, v: {'id': _merge(a, push=True)},
    'plan': lambda a, v: f"tag {_s(_g(a['d'], 'tag'))} (bossy.py deploy merge {' '.join(_merge_args(a))} -Push)",
    'isRunning': _tag_running, 'lastDeploy': _tag_last})
adapters.register('deploy-kind', 'probe', {   # adapter:deploy-kind/probe
    'isDeployed': lambda a, v: a['ctx'].extra(a['d']),
    'plan': lambda a, v: f"a person deploys, then bossy.py deploy record; the probe {_s(_g(a['d'], 'probe'))} checks it"})
adapters.register('deploy-kind', 'manual', {   # adapter:deploy-kind/manual: a person deploys, then bossy.py deploy record
    'isDeployed': lambda a, v: a['ctx'].extra(a['d']), 'plan': lambda a, v: f"a person deploys: {_s(_g(a['d'], 'manual'))}",
    'deploy': lambda a, v: {'id': 'manual', 'note': f"waiting for a person: {_s(_g(a['d'], 'manual'))}; then bossy.py deploy record -Env {_s(a.get('env'))}"}})


def _aws_restart(a, v):
    """deploys[].ecsService (ecsCluster, region): a new ECS deployment, same task definition; none = skip."""
    d = a['d']
    if not _g(d, 'ecsService'):
        return {'skip': 'no deploys[].ecsService'}
    ra = (['--region', _s(d['region'])] if _g(d, 'region') else []) + (['--cluster', _s(d['ecsCluster'])] if _g(d, 'ecsCluster') else [])
    if not which('aws'):
        host.LAST_FAILED = True
        return 'aws CLI not found'
    r = run_exe('aws', ['ecs', 'update-service', *ra, '--service', _s(d['ecsService']), '--force-new-deployment', '--query',   # param-ok: hang bound
                        'service.deployments[?status==`PRIMARY`].id | [0]', '--output', 'text'], timeout=300)
    last = ((r.out + '\n' + r.err).strip().splitlines() or [''])[-1]
    if r.code:
        host.LAST_FAILED = True
        return f'aws ecs update-service failed (exit {r.code}): {last}'
    return f"ecs service {_s(d['ecsService'])}: new deployment {last.strip()}"


def _aws_deploy(a, v):
    """aws cloudformation deploy of deploys[].template at the deploy head, deploys[].capabilities per row; none = a person."""
    d, rp = a['d'], a.get('repo') or {}
    if not _g(d, 'template'):
        return {'notStarted': True, 'note': 'no deploys[].template: a person updates the stack'}
    sha = a.get('sha') or _head(rp, d)   # sha: the commit the start was checked at
    body = _git(_s(_g(rp, 'checkout')), 'show', f"{sha}:{_s(d['template']).lstrip('/')}")
    if body.code or not body.out:
        return {'notStarted': True, 'note': f"template {_s(d['template'])} not in {_s(_g(rp, 'name'))} at {sha}"}
    from _kit.os_ import temp_dir
    tf = osp.join(temp_dir(), f"kit-stack-{os.getpid()}-{osp.basename(_s(d['template']))}")
    with open(tf, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(body.out + '\n')
    ra = ['--region', _s(d['region'])] if _g(d, 'region') else []
    cap = _list(_g(d, 'capabilities'))
    try:
        r = run_exe('aws', ['cloudformation', 'deploy', *ra, '--stack-name', _s(d['awsStack']), '--template-file', tf, '--no-fail-on-empty-changeset',   # param-ok: hang bound
                            *(['--capabilities', *cap] if cap else [])], timeout=3600)
    finally:
        if osp.exists(tf):
            os.remove(tf)
    o = (r.out + '\n' + r.err).strip().splitlines()
    if r.code:
        return {'note': f"aws cloudformation deploy failed (exit {r.code}): {' / '.join(o[-2:])}"}
    return {'id': f"stack {_s(d['awsStack'])} at {sha[:8]}", 'note': (o or [''])[-1]}


adapters.register('deploy-kind', 'awsStack', {   # adapter:deploy-kind/awsStack
    'isDeployed': lambda a, v: a['ctx'].extra(a['d']),
    'plan': lambda a, v: (f"aws cloudformation deploy of {_s(_g(a['d'], 'template'))} to stack {_s(_g(a['d'], 'awsStack'))} (bossy.py deploy run -To {_s(_g(a['d'], 'target'))})"
                          if _g(a['d'], 'template') else f"a person updates stack {_s(_g(a['d'], 'awsStack'))}, then bossy.py deploy record"),
    'lastDeploy': lambda a, v: (lambda st: {'at': _local(st['at']), 'source': f"stack {_s(_g(a['d'], 'awsStack'))}"} if st and st['at'] else None)(_stack(a['d'])),
    'isRunning': lambda a, v: (lambda st: bool(re.search('_IN_PROGRESS$', st['status'], re.I)) if st else None)(_stack(a['d'])),
    'restart': _aws_restart, 'deploy': _aws_deploy})


def lane_apk(d):
    """LaneApk: the lane APK stamp (laneApk: true -> <android-swarm outDir>/apk/app.json; a string = its path) | None."""
    f = _g(d, 'laneApk')
    if not isinstance(f, str):
        sc = read_json(osp.join(KIT_DIR, 'skills', 'phoney', 'swarm.config.json')) or {}
        f = osp.join(_s(_g(sc, 'outDir')) or kit_path('android-swarm'), 'apk', 'app.json')
    return read_json(f) if osp.exists(f) else None


def lane_apk_deployed(c, d):
    """Test-LaneApkDeployed: is the merge in the lane APK (apk/app.json written by phoney build)?"""
    ai = lane_apk(d)
    if not _g(ai, 'commit'):
        return c.row(d, 'UNKNOWN', 'no lane APK stamp (android-swarm apk/app.json): build the APK with phoney.py build')
    apk = f"APK {_s(ai['commit'])} ({_s(_g(ai, 'branch'))}, built {_s(_g(ai, 'built'))})"
    on = local_ancestor(_g(ai, 'appDir'), c.sha, ai['commit']) or c.on_ref(c.sha, ai['commit'], _g(ai, 'branch'))   # else the git host
    if on:
        return c.row(d, 'DEPLOYED', f'in the lane {apk} (phones get it on their next phoney.py acquire)')
    return c.row(d, 'NOT-DEPLOYED', f'{c.s8} is not in the lane {apk}: rebuild it (phoney.py build) from a branch holding the merge')


def _apk_restart(a, v):
    """The app force-stopped on each phone up that is free or leased by the deploying agent(s); another holder's is never touched."""
    mine = split_list(_list(a.get('agent')))
    other, sv = 0, []
    for ln in kit_cmd('phoney', 'status')[1]:
        m = re.match(r'^\S+\s+(\S+)\s+up\s+(?:free\b|leased by (\S+))', ln, re.I)
        if m and (not m.group(2) or m.group(2) in mine):
            sv.append(m.group(1))
        elif m:
            other += 1
    left = f'; {other} phone(s) of other holders left alone' if other else ''
    if not sv:
        return f'no free or own phone is up: nothing to stop{left}'
    bad = [sn for sn in sv if kit_cmd('phoney', 'launch', '-Serial', sn, '-Stop')[0]]
    if bad:
        host.LAST_FAILED = True
    return f"app stopped on {len(sv) - len(bad)} of {len(sv)} free or own phone(s): {', '.join(sv)}{'; failed: ' + ', '.join(bad) if bad else ''}{left}"


def _apk_deploy(a, v):
    rp = a.get('repo') or {}
    if not _g(rp, 'checkout'):
        return {'note': f"repos[].checkout of {_s(_g(rp, 'name'))} unset: phoney.py build -AppDir <checkout> by hand"}
    sha = a.get('sha') if a.get('decision') else ''   # the auto word has no list: that build updates the checkout itself
    clean = lambda: _head(rp, a['d']) == sha and not _git(rp['checkout'], 'status', '--porcelain').out.strip()   # noqa: E731
    b = _s(_g(a['d'], 'branch')) or _git(rp['checkout'], 'rev-parse', '--abbrev-ref', 'HEAD').out.strip()
    if sha and not (clean() and _git(rp['checkout'], 'rev-parse', '--verify', '--quiet', f'origin/{b}').out.strip() == sha):
        return {'notStarted': True, 'note': f'the checkout is not exactly the checked {sha[:8]} at the newest commit of origin/{b}, or has uncommitted files: put it there, then run it again'}
    code, o = kit_cmd('phoney', 'build', '-AppDir', rp['checkout'], *(['-NoUpdate'] if sha else []))
    if code:
        return {'note': f"phoney.py build failed (exit {code}): {(o or [''])[-1]}"}
    if sha and not ((built := _s(_g(lane_apk(a['d']), 'commit'))) and sha.startswith(built) and clean()):   # clean: the stamp is read before the compile
        return {'note': f'the APK was built from {built or "an unknown commit"}, not from the checked {sha[:8]}, or the checkout changed meanwhile: build it again before a phone takes it'}
    return {'id': f"lane APK {_s(_g(lane_apk(a['d']), 'commit'))}", 'note': 'phones get it on their next phoney.py acquire'}


def _apk_last(a, v):
    ai = lane_apk(a['d'])
    try:   # an unreadable `built` = no known deploy time, as _cmd_last
        return {'at': _local(ai['built']), 'source': f"lane APK {_s(_g(ai, 'commit'))}"} if _g(ai, 'built') else None
    except ValueError:
        return None


adapters.register('deploy-kind', 'laneApk', {   # adapter:deploy-kind/laneApk
    'isDeployed': lambda a, v: lane_apk_deployed(a['ctx'], a['d']),
    'plan': lambda a, v: 'phoney.py build from a branch holding the merge; phones get it on their next phoney.py acquire',
    'lastDeploy': _apk_last, 'restart': _apk_restart, 'deploy': _apk_deploy})
# adapter-end:deploy-kind


# ---- deployed: is a merged MR live per test env (one Probe per call: memo, cross-beat cache)
def cached_rows(path):
    """deployed-rows.json: line 1 = the whole cache, each later line = keys added since (a cut line is skipped)."""
    return {k: v for o in read_jsonl(path) for k, v in o.items()}


class Probe:
    """Stateful probe cache holding memoized host/SSH checks, cross-beat rcache (KIT_API_BEAT), and current MR context."""

    def __init__(self):
        self.memo, self.new, self.lost, self.locks, self.beat = {}, {}, set(), {}, bool(os.environ.get('KIT_API_BEAT'))
        self.rcf = osp.join(kit_path('cache', create=True), 'deployed-rows.json')
        self.rcache = cached_rows(self.rcf) if self.beat else {}
        self.r = self.mr = None
        self.gone = set()   # the lost keys this row asked: another MR's lost call says nothing about it
        self.p = self.ref = self.sha = self.s8 = ''

    def remember(self, k, v):
        self.rcache[k] = self.new[k] = {'at': kit_stamp(), **v}

    def row(self, d, s, x):
        mr = self.mr if isinstance(self.mr, dict) else {}
        return {'mr': self.ref, 'target': _g(d, 'target'), 'state': s, 'detail': x, 'branch': _s(mr.get('target_branch')), 'mrState': _s(mr.get('state')),
                'mergedAt': _iso(mr.get('merged_at')) if mr.get('merged_at') else '', 'source': _s(mr.get('source_branch'))}

    def hv_key(self, verb, a=None):
        a = {'repo': self.p, **(a or {})}
        return f"{verb}|{'&'.join(f'{x}={_s(a[x])}' for x in sorted(a, key=str.lower))}"

    def hv(self, verb, a=None):
        """One host verb on this MR's repo, memoised by verb + args (a beat shares branch-level answers); lost: the keys the network lost (None else: refused, or no such list)."""
        k = self.hv_key(verb, a)
        a = {'repo': self.p, **(a or {})}
        with self.locks.setdefault(k, threading.Lock()):   # MRs side by side: one asks, the others take its answer
            if k not in self.memo:
                def call():
                    n = host._downs()
                    v = host.invoke(verb, dict(a))
                    return {'_lost': True} if v is None and host._downs() != n else v   # shared as such
                shared = self.beat and verb in ('ci.runs', 'ci.jobs', 'repo.commit', 'repo.compare', 'repo.base', 'mr.list')
                v = beat_shared(k, call) if shared else call()
                gone = isinstance(v, dict) and v.get('_lost') is True
                (self.lost.add if gone else self.lost.discard)(k)
                self.memo[k] = None if gone else v
            if k in self.lost and not verb.startswith('ci.'):
                self.gone.add(k)
            return self.memo[k]

    def ref_sha(self, ref):
        return ref if re.fullmatch(r'[0-9a-f]{40}', _s(ref), re.I) else _g(self.hv('repo.commit', {'ref': ref}), 'id')

    def is_ancestor(self, sha, ref):
        """The local checkout answers when it holds both commits; else the host."""
        if sha == ref:
            return True
        at = self.ref_sha(ref)
        if at:
            on = local_ancestor(_g(self.r, 'checkout'), sha, at)
            if on is not None:
                return on
        b = _g(self.hv('repo.base', {'a': sha, 'b': ref}), 'id')
        return b is not None and _s(b).lower() == _s(sha).lower()

    def content_on(self, sha, ref):
        """Squash / cherry-pick: live if no file of the MR differs from ref."""
        mr, co = self.mr, _g(self.r, 'checkout')
        cd = ''
        if re.fullmatch(r'[0-9a-f]{40}', _s(ref), re.I) and co and osp.exists(co):   # a pipeline sha: its date from the checkout
            cd = _git(co, 'show', '-s', '--format=%cI', f'{ref}^{{commit}}').out.strip()
        head = {'id': ref, 'committed_date': cd} if cd else self.hv('repo.commit', {'ref': ref})
        if not head or (_g(mr, 'merged_at') and _dt(_g(head, 'committed_date')) < _dt(mr['merged_at'])):
            return False
        if not self.is_ancestor(sha, _g(mr, 'target_branch')):
            return False
        ch = self.mr_changes(_g(mr, 'iid'))
        files = sorted({x for c in _list(_g(ch, 'changes')) for x in (_g(c, 'new_path'), _g(c, 'old_path')) if x})
        if not files:
            return False
        tip = self.ref_sha(_g(mr, 'target_branch'))
        if _g(head, 'id') and tip:
            same = local_same(co, head['id'], tip, files)
            if same is not None:
                return same
        cmp = self.hv('repo.compare', {'from': ref, 'to': _g(mr, 'target_branch'), 'straight': 'true'})
        if not cmp or _g(cmp, 'compare_timeout') or _g(cmp, 'overflow'):   # a capped diff list proves nothing
            return False
        fl = {f.lower() for f in files}
        return not any(_s(_g(x, 'new_path')).lower() in fl or _s(_g(x, 'old_path')).lower() in fl for x in _list(_g(cmp, 'diffs')))

    def via_deploy_mr(self, sha, ref, branch):
        """Squash-merged deploy MR: live if one merged into branch after a source head held the commit."""
        mr = self.mr
        if not branch or not _g(mr, 'merged_at'):
            return False
        after = _dt(mr['merged_at']).astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        for dm in _list(self.hv('mr.list', {'state': 'merged', 'target_branch': branch, 'updated_after': after, 'per_page': 50})):
            if not dm or _s(_g(dm, 'iid')) == _s(_g(mr, 'iid')):
                continue
            land = _g(dm, 'merge_commit_sha') or _g(dm, 'squash_commit_sha')
            if land and _g(dm, 'sha') and self.is_ancestor(sha, dm['sha']) and self.is_ancestor(land, ref):
                return True
        return False

    def not_live_row(self, d, detail):
        """NOT-DEPLOYED only if the host answers, else UNKNOWN."""
        if self.hv('repo.commit', {'ref': _g(d, 'branch')}) is None:
            return self.row(d, 'UNKNOWN', f"the git host did not answer for {_s(_g(d, 'branch'))}: try again")
        if self.gone:   # a lost compare is no 'no'
            return self.row(d, 'UNKNOWN', f"the git host did not say whether {_s(_g(d, 'branch'))} holds it: try again")
        return self.row(d, 'NOT-DEPLOYED', detail)

    def on_ref(self, sha, ref, branch=None):
        """A yes is kept across beats per (merge sha, commit of ref): ancestry never changes; a no may be a failed host call."""
        branch = ref if branch is None else branch
        at = self.ref_sha(ref) if self.beat else None
        ok = f'on|{sha}|{at}' if at else None
        if ok and self.rcache.get(ok):
            return True
        on = self.is_ancestor(sha, ref) or self.via_deploy_mr(sha, ref, branch) or self.content_on(sha, ref)
        if on and ok:
            self.remember(ok, {})
        return on

    def mr_changes(self, iid):
        """A merged MR's changed files (never change): kept across beats, keyed by repo + iid."""
        k = f"chg|{_s(_g(self.r, 'name'))}!{iid}"
        c = self.rcache.get(k)
        if c:
            return {'changes': [{'new_path': f, 'old_path': f} for f in _list(_g(c, 'files'))], 'overflow': bool(_g(c, 'overflow'))}
        ch = self.hv('mr.changes', {'n': iid})
        if self.beat and ch and _g(self.mr, 'state') == 'merged':
            chs = _list(_g(ch, 'changes'))
            self.remember(k, {'overflow': bool(_g(ch, 'overflow')) or len(chs) >= 100,
                              'files': list(dict.fromkeys(x for c in chs for x in (_g(c, 'new_path'), _g(c, 'old_path')) if x))})
        return ch

    def ssh_state(self, s, sha):
        """One memoised ssh call per host (the script as base64) -> {head, anc, rc 0 match / 1 DIFF / 2 failed, diff, svc, files, dsha} | None."""
        sub = _s(_g(s, 'subdir')).strip('/')
        hk = f"{_s(_g(s, 'host'))}|{_s(_g(s, 'repoDir'))}|{sub}|{_s(_g(s, 'appDir'))}|{_s(_g(s, 'shaFile'))}"
        k = f'{hk}|{sha}'
        if k in self.memo:
            return self.memo[k]
        h = self.memo.get(hk)
        if hk in self.memo and not _g(h, 'head'):   # a host that failed once stays UNKNOWN this run
            self.memo[k] = h
            return h
        if _g(h, 'head'):   # a later MR's ancestry from the local checkout when it has the host HEAD
            on = local_ancestor(_g(self.r, 'checkout'), sha, h['head'].split(' ')[0])
            if on is not None:
                self.memo[k] = {**h, 'anc': on}
                return self.memo[k]
        b64 = base64.b64encode(ssh_script(s, sha).encode('utf-8')).decode()
        sec = int(param('deploy.sshTimeoutSec'))
        t0 = time.time()
        lines = bounded_ssh(['-o', f'ConnectTimeout={min(15, sec)}'] + _ssh_opts(s, ssh_key(s)) + [f'echo {b64} | base64 -d | bash'], sec)
        ok = any(x.startswith('RC=') for x in lines)
        add_elapsed('deploy.sshTimeoutSec', time.time() - t0, failed=not ok)

        def first(p, default=''):
            return next((x[len(p):] for x in lines if x.startswith(p)), default)
        res = None
        if ok:
            res = {'head': first('HEAD=').strip(), 'anc': 'ANC=yes' in lines, 'rc': int(first('RC=', '0') or 0),
                   'diff': [x[5:] for x in lines if x.startswith('DIFF=')], 'svc': first('SVC=', None), 'files': int(first('FILES=', '0') or 0),
                   'dsha': first('DSHA=').strip(), 'old': first('OLD=').strip() == 'yes'}
        self.memo[k] = res
        self.memo.setdefault(hk, res)
        return res

    def extra(self, d):
        """Test-DeployedExtra: isDeployed of ssh, awsStack, probe, tag, manual."""
        sha, s8, r = self.sha, self.s8, self.r
        if _g(d, 'ssh'):   # host HEAD holds the merge AND files match
            s = d['ssh']
            with self.locks.setdefault(f"ssh|{_s(_g(s, 'host'))}", threading.Lock()):   # one call a host, the later MRs read its answer
                st = self.ssh_state(s, sha)
            if not st:
                return self.row(d, 'UNKNOWN', f"no answer from {_s(_g(s, 'host'))} over ssh within {_s(param('deploy.sshTimeoutSec'))} s "
                                              f'(key {ssh_key(s)}; the host needs bash, git, base64)')
            where = f"host HEAD {st['head']}" + (f", service up since {st['svc']}" if st.get('svc') else '')
            if _g(s, 'shaFile'):   # a CI deploy writes the commit it installed: live = the merge is its ancestor
                ds = (re.split(r'\s+', _s(st['dsha']).strip()) + [''])[0].lower()
                if not re.fullmatch(r'[0-9a-f]{7,40}', ds):
                    return self.row(d, 'UNKNOWN', f"no commit in {s['shaFile']} on {_s(_g(s, 'host'))} ({where})")
                d8, br = ds[:8], _g(d, 'branch')
                bh = _s(self.ref_sha(br)) if br else ''
                lag = '' if not br else (f'; {br} head unknown (git host)' if not bh else
                                         ('' if bh.lower().startswith(ds) else f'; {br} is at {bh[:8]}: a deploy pending or failed'))
                on = True if sha == ds else local_ancestor(_g(r, 'checkout'), sha, ds)
                if on is None:   # a failed call is not 'not deployed'
                    mb = _g(self.hv('repo.base', {'a': sha, 'b': ds}), 'id')
                    if not mb:
                        return self.row(d, 'UNKNOWN', f"git host did not answer whether {d8} ({s['shaFile']}) holds {s8}")
                    on = _s(mb).lower() == sha.lower()
                return self.row(d, 'DEPLOYED' if on else 'NOT-DEPLOYED', f"deployed commit {d8} ({s['shaFile']}) {'holds' if on else 'lacks'} {s8}{lag}")
            if st['rc'] > 1 and not st['head']:   # a wrong repoDir is not 'not deployed'
                return self.row(d, 'UNKNOWN', f"host checkout unreadable: {'; '.join(st['diff'][:2])}")
            if not st['anc']:
                return self.row(d, 'NOT-DEPLOYED', f'{s8} is not in the host checkout ({where})')
            if st['rc'] > 1:
                return self.row(d, 'UNKNOWN', f"in the host checkout, but the compare failed: {'; '.join(st['diff'][:2])}")
            if st['diff']:
                return self.row(d, 'NOT-DEPLOYED', f"in the host checkout ({where}), but {len(st['diff'])} of {st['files']} tracked file(s) differ from the "
                                                   f"installed app: {'; '.join(st['diff'][:3])}")
            if st.get('old'):
                return self.row(d, 'MANUAL', f"installed, but the service started before the newest installed file ({where}): did the restart fail?")
            return self.row(d, 'DEPLOYED', f"in the host checkout and installed ({st['files']} tracked files match, {where})")
        if _g(d, 'probe') or _g(d, 'tag'):   # live commit: probe (URL / command) or newest matching tag
            with self.locks.setdefault(f"probe|{_s(_g(r, 'checkout')) if _g(d, 'tag') else _s(d['probe'])}", threading.Lock()):   # one tag fetch at a time in a checkout
                c = probe(d, r)
            w = f'tag {_s(c)}' if _g(d, 'tag') else f'probe commit {_s(c)}'
            if not c:
                return self.row(d, 'UNKNOWN', f"no commit from {'tags matching ' + _s(d['tag']) if _g(d, 'tag') else 'probe ' + _s(d['probe'])}")
            on = local_ancestor(_g(r, 'checkout'), sha, c)
            if on is None:
                on = self.on_ref(sha, c)
            return self.row(d, 'DEPLOYED' if on else 'NOT-DEPLOYED', f"{w} {'holds' if on else 'lacks'} {s8}")
        if _g(d, 'manual'):
            return self.row(d, 'MANUAL', 'deployed by hand: confirm with the owner or an ssh check')
        if _g(d, 'awsStack'):   # no CI job: stack updated after the merge
            k = f"stack|{_s(_g(d, 'region'))}|{_s(d['awsStack'])}"
            with self.locks.setdefault(k, threading.Lock()):
                sk = self.memo[k] = self.memo[k] if k in self.memo else _stack(d)
            if not sk:
                return self.row(d, 'UNKNOWN', f"cannot read stack {d['awsStack']} (aws sts get-caller-identity?)")
            at, st = sk['at'], sk['status']
            try:
                if _dt(at) > _dt(_g(self.mr, 'merged_at')) and re.search('COMPLETE$', st, re.I) and not re.search('ROLLBACK', st, re.I):
                    return self.row(d, 'MANUAL', f"stack {d['awsStack']} updated {at} after the merge: confirm the build was from the merged branch")
                return self.row(d, 'NOT-DEPLOYED', f"stack {d['awsStack']} last updated {at} ({st}), merged {_s(_g(self.mr, 'merged_at'))}")
            except (ValueError, TypeError):
                return self.row(d, 'UNKNOWN', f"stack {d['awsStack']}: cannot read its update time ({at} {st})")
        return None

    def save(self):
        """This probe's new keys as one added line, under the lock (parallel probes). The whole file (rows past deploy.keepHours.deployed and
        month-old MRs dropped) only when the added lines would pass half of line 1, or the last line was cut."""
        if not (self.beat and self.new):
            return
        keep, now = float(param('deploy.keepHours', None, 'deployed')), datetime.datetime.now(datetime.timezone.utc)
        with locked(self.rcf):
            add, room = (compact(self.new) + '\n').encode('utf-8'), 0
            with contextlib.suppress(OSError), open(self.rcf, 'rb') as fh:
                head, size = len(fh.readline()), fh.seek(0, 2)
                fh.seek(-1, 2)
                room = head // 2 - (size - head) if fh.read() == b'\n' else 0
            if len(add) <= room:
                with open(self.rcf, 'ab') as fh:
                    fh.write(add)
                self.new = {}
                return
            al = {**cached_rows(self.rcf), **self.new}
            for k in list(al):
                try:
                    age = (now - _dt(_g(al[k], 'at'))).total_seconds() / 3600
                except (ValueError, TypeError):
                    continue
                if (k.startswith('row|') and age >= keep) or (re.match(r'^(mr|chg|on)\|', k) and age > 24 * 30):
                    del al[k]
            write_atomic(self.rcf, compact(al) + '\n')
            self.new = {}


def _mr_ref(m):
    """An MR URL or <group>/<repo>!<iid> -> <repo>!<iid>."""
    u = host.mr_url_parts(m)
    return f"{u['repo'].split('/')[-1]}!{u['n']}" if u else re.sub(r'^[\w./-]+/(?=[\w.-]+!\d+$)', '', _s(m).strip())


def deployed_rows(mrs, target='', exclude='', timeout_sec=None, on_row=None, probe=None):
    """Collect deployment status rows ({mr, target, state, detail[, branch, mrState, mergedAt, source]}) per MR x target.
    probe: a caller's Probe kept across calls (prepare: one per run shares deploy-branch heads and CI runs over every task)."""
    top, out = probe or Probe(), []
    repos = _list(value('repos', []))
    tg = split_list([target]) if target else []
    tg_l = [x.lower() for x in tg]
    keep = float(param('deploy.keepHours', None, 'deployed'))
    ts = int(param('deploy.deployedTimeoutSec') if timeout_sec is None else timeout_sec)
    until = time.time() + ts

    def rows_of(nth, m, emit):
        if nth and time.time() > until:
            emit({'mr': m, 'target': target, 'state': 'UNKNOWN', 'detail': f'not checked: -TimeoutSec {ts} reached (check it again)'})
            return
        m = _mr_ref(m)
        mm = re.match(r'^(?P<repo>[\w.-]+)!(?P<iid>\d+)$', m)
        if not mm:
            emit({'mr': m, 'target': '', 'state': 'BAD-REF', 'detail': 'expected <repo>!<iid>, <group>/<repo>!<iid> or an MR URL'})
            return
        iid = mm['iid']
        r = next((x for x in repos if _g(x, 'name') == mm['repo'] or mm['repo'] in _list(_g(x, 'aliases'))), None)
        if not r:   # K106: a repo nothing deploys is n/a, never BAD-REF
            emit({'mr': m, 'target': target, 'state': 'N/A', 'detail': 'n/a: repo not in kit.local.json repos (no deploy config)'})
            return
        if not _list(_g(r, 'deploys')):
            emit({'mr': f"{r['name']}!{iid}", 'target': target, 'state': 'N/A', 'detail': 'n/a: no deploys configured for this repo'})
            return
        c = copy.copy(top)   # its own MR, the shared memo and caches
        c.r, c.p, c.ref = r, host.host_project(r['name'], raw=True), f"{r['name']}!{iid}"
        ref = c.ref
        cm = c.rcache.get(f'mr|{ref}')
        c.mr = mr = cm['mr'] if _g(cm, 'mr') else c.hv('mr.get', {'n': iid})
        on = host.on_line(r['name'], c.p, mr) if _g(mr, 'state') == 'merged' else None   # merged into a feature branch: as that branch's own merge shows it
        if on is None and _g(mr, 'state') == 'merged':   # not read is not n/a
            emit({'mr': ref, 'target': target, 'state': 'UNKNOWN', 'detail': f"git host did not say whether {_s(mr.get('target_branch'))} reached the main line"})
            return
        c.mr = mr = on or mr
        if on:   # a merged MR never changes, one whose branch still waits does
            c.remember(f'mr|{ref}', {'mr': {k: _g(mr, k) for k in ('iid', 'state', 'merged_at', 'target_branch', 'source_branch',
                                                                   'squash_commit_sha', 'merge_commit_sha', 'sha')}})
        if not _g(mr, 'iid'):   # a failed call is not 'not merged'
            emit({'mr': ref, 'target': '', 'state': 'UNKNOWN', 'detail': 'git host did not answer (glab/gh auth status?)'})
            return
        if mr.get('state') != 'merged':
            emit({'mr': ref, 'target': '', 'state': 'NOT-MERGED', 'detail': _s(mr.get('state'))})
            return
        c.sha = sha = _s(mr.get('squash_commit_sha') or mr.get('merge_commit_sha') or mr.get('sha'))   # fast-forward: the MR head landed
        if not sha:
            emit({'mr': ref, 'target': target, 'state': 'UNKNOWN', 'detail': 'merged MR has no commit sha (glab auth status?)'})   # arch-ok: message text
            return
        c.s8 = sha[:8]
        deps = [d for d in _list(r['deploys']) if (not tg or _s(_g(d, 'target')).lower() in tg_l or any(_s(x).lower() in tg_l for x in _list(_g(d, 'serves'))))
                and (not exclude or not re.search(exclude, _s(_g(d, 'target')), re.I))]   # deploys[].serves: the app envs a service host backs
        if not deps:
            emit({'mr': ref, 'target': target, 'state': 'NO-TARGET', 'detail': (
                f"no deploys[] entry of {r['name']} has target or serves {target} (map an app env to this repo's hosts: deploys[].serves)" if target
                else f"every deploys[] entry of {r['name']} matches -Exclude {exclude}")})
            return
        for d in deps:
            c.gone = set()
            tb, fr = _s(mr.get('target_branch')), [_s(x) for x in _list(_g(d, 'from'))]
            if fr and tb and tb.lower() not in [x.lower() for x in fr] and tb.lower() != _s(_g(d, 'branch')).lower():   # before any probe
                emit(c.row(d, 'N/A', f"n/a for {_s(_g(d, 'target'))}: merged into {tb}, not {' / '.join(fr)}"))
                continue
            if deploy_paths(d):   # an MR outside the target's paths is n/a there (a partial list proves nothing)
                ch = c.mr_changes(iid)
                chs = _list(_g(ch, 'changes'))
                files = list(dict.fromkeys(x for x2 in chs for x in (_g(x2, 'new_path'), _g(x2, 'old_path')) if x))
                if files and not _g(ch, 'overflow') and len(chs) < 100 and not deploy_touched(d, files):
                    emit(c.row(d, 'N/A', f"n/a for {_s(_g(d, 'target'))}: changes nothing under {', '.join(deploy_paths(d))}"))
                    continue
            # incremental: DEPLOYED holds deploy.keepHours.deployed; NOT-DEPLOYED while the deploy branch head is unchanged
            ck = f"row|{ref}|{_s(_g(d, 'target'))}"
            cr = c.rcache.get(ck)
            try:
                fresh = bool(cr) and (datetime.datetime.now(datetime.timezone.utc) - _dt(cr['at'])).total_seconds() / 3600 < keep
            except (ValueError, TypeError, KeyError):
                fresh = False
            if fresh and _g(cr['row'], 'state') == 'DEPLOYED' and not (deploy_kind(d) == 'ci-job' and (_ci_moved(c, d, cr.get('seen') or cr['at']) or _ci_reset(c, d, cr.get('head')))):
                emit(dict(cr['row']))
                continue
            hd = c.ref_sha(d['branch']) if _g(d, 'branch') else None
            if fresh and hd and cr.get('head') == hd and fnmatch.fnmatch(_s(_g(cr['row'], 'detail')).lower(), 'not on * yet'):
                emit(dict(cr['row']))
                continue
            kd = deploy_kind(d)
            try:
                k_row = run_deploy_kind(d, 'isDeployed', {'ctx': c})
            except Exception as e:   # one kind's failure is that row's UNKNOWN
                k_row = c.row(d, 'UNKNOWN', f'deploy kind {kd}: {e}')
            if not k_row:
                k_row = c.row(d, 'UNKNOWN', f'deploy kind {kd} has no isDeployed check (kitlib/crafty/parity.json deploy-kind)' if kd else
                              'no deploy kind: set deploys[].kind or branch + job, ssh, probe, tag, awsStack, manual, command')
            # NOT-DEPLOYED only while the merge is not on the branch: on it, a deploy job or host install finishes with the head unchanged
            if k_row['state'] == 'DEPLOYED' or (k_row['state'] == 'NOT-DEPLOYED' and fnmatch.fnmatch(_s(k_row['detail']).lower(), 'not on * yet')):
                seen = [x for pl in _list(c.hv('ci.runs', {'ref': _g(d, 'branch'), 'per_page': 10})) if (x := clock.parse(_g(pl, 'updated_at')))] if kd == 'ci-job' else []
                c.remember(ck, {'head': hd, 'row': k_row, **({'seen': max(seen).isoformat()} if seen else {})})   # seen: the host's clock and the list judged
            emit(k_row)
    todo = split_list(_list(mrs))
    qs = [queue.SimpleQueue() for _ in todo]

    def one(nth):
        try:
            rows_of(nth, todo[nth], qs[nth].put)
        finally:
            qs[nth].put(None)   # its end, a crash too
    with ThreadPoolExecutor(4) as ex:   # param-ok: an MR waits on the git host, not on this machine; rows come in the MRs' order, each as soon as known
        fs = [ex.submit(one, n) for n in range(len(todo))]
        try:
            for q, f in zip(qs, fs):
                for rw in iter(q.get, None):
                    out.append(rw)
                    if on_row:
                        on_row(rw)
                f.result()
        except BaseException:
            ex.shutdown(wait=False, cancel_futures=True)
            raise
    top.save()
    return out


def commit_live(repo, target, sha):
    """Commit <sha> live on <target>: its deploys[] row's isDeployed check, the commit in place of an MR's merge -> (state, detail)."""
    r = next((x for x in _list(value('repos', [])) if repo in [_g(x, 'name')] + _list(_g(x, 'aliases'))), None)
    d = next((x for x in _list(_g(r, 'deploys')) if _s(_g(x, 'target')) == _s(target)), None)
    if not d or not sha:
        return 'UNKNOWN', f'no repos[].deploys row of {repo} for {target}' if not d else 'no commit to check'
    kd = deploy_kind(d)
    if kd in ('manual', 'awsStack') or 'isDeployed' not in (adapters.ADAPTERS.get('deploy-kind', {}).get(kd) or {}):   # no commit check (awsStack reads an MR's merge time)
        return 'CANNOT', f'deploy kind {kd} has no commit check'
    c = Probe()
    c.r, c.p, c.ref = r, host.host_project(r['name'], raw=True), f'{target}@{_s(sha)[:8]}'
    try:
        c.sha = _s(c.ref_sha(sha) or sha)
        c.s8 = c.sha[:8]
        row = run_deploy_kind(d, 'isDeployed', {'ctx': c})
    except Exception as e:   # a failed check is UNKNOWN, never live
        row = {'state': 'UNKNOWN', 'detail': f'deploy kind {deploy_kind(d)}: {e}'}
    return (_s(_g(row, 'state')) or 'UNKNOWN', _s(_g(row, 'detail'))) if row else ('UNKNOWN', f'deploy kind {deploy_kind(d)} has no isDeployed check')


def _ps_json(rows):
    """ConvertTo-Json of the pipeline: one row = an object, none = nothing."""
    if not rows:
        return None
    return json.dumps(rows[0] if len(rows) == 1 else rows, indent=2, ensure_ascii=False, default=str)


def deployed(*, mrs: list = None, target='', json_=False, detail=False, exclude='', lines=False, timeout_sec: int = None):
    """pokey deployed: is a merged MR live on a test env (summary · -Detail rows · -Json · -Lines one JSON row per line as known)."""
    if not mrs:   # retro tidy-20: the usage, not a bare 'missing -Mrs'
        from _kit import cli
        cli.stop('usage: pokey.py deployed -Mrs <repo>!<iid>[,...] [-Target <env>] [-Detail | -Json | -Lines] [-Exclude <env>] [-TimeoutSec <s>]')
    on_row = (lambda rw: print(json.dumps(rw, ensure_ascii=False, separators=(',', ':'), default=str), flush=True)) if lines else None
    out = deployed_rows(mrs, target, exclude, timeout_sec, on_row)
    miss = [x for x in out if x['state'] not in ('DEPLOYED', 'N/A')]   # N/A: the MR has nothing for that target
    if lines:
        return 1 if miss else 0
    if json_:   # returns, never exits: prepare reads it in-process
        return _ps_json(out)

    def fmt(x):
        return f"{_s(x['state']):<13} {_s(x['mr']):<18} {_s(x['target']):<12} {_s(x['detail'])}"
    if detail:
        for x in out:
            print(fmt(x))
    else:
        live = [x for x in out if x['state'] == 'DEPLOYED']
        print(f"deployed: {len(live)}/{len(live) + len(miss)} MR x target" + (' (' + ', '.join(f"{x['mr']}@{_s(x['target'])}" for x in live) + ')' if live else ''))
        for x in out:
            if x['state'] != 'DEPLOYED':
                print(fmt(x))
    return 1 if miss else 0


deployed.__kit_aliases__ = {'mrs': ['mr'], 'target': ['env'], 'timeout_sec': ['timeoutseconds']}
