"""crafty host (crafty.py Invoke-Host, ConvertFrom-MrRef): one git-host / ci adapter verb for devtools.py and agents; prints its JSON.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); the verb returns 0 ok · 2 usage (cli.stop)."""
import json, re, sys

from _kit import cli, host as khost
from _kit.config import conf, value
from _kit.proc import run_exe

_ORIGIN = re.compile(r'^(?:\w+://(?:[^@/]+@)?(?P<h>[^/]+)/|[^@]+@(?P<h2>[^:]+):)(?P<p>.+?)(?:\.git)?/?$')


def mr_ref(ref):
    """A bare MR ref (MR URL, [group/]repo!iid, 'repo iid', iid = the current folder's origin) -> {repo, n[, type]}, else None."""
    s = ' '.join(str(x) for x in ref if x).strip()
    u = khost.parse_mr_ref(s) if re.match(r'^\w+://', s) else None
    if u:
        return {'repo': u.get('repo'), 'n': str(u.get('n') or u.get('iid')), **({'type': u['type']} if u.get('type') else {})}
    m = re.match(r'^(?P<r>[A-Za-z][\w./-]*)(?:!|\s+)(?P<n>\d+)$', s)
    if m:
        return {'repo': m['r'], 'n': m['n']}
    m = re.match(r'^!?(?P<n>\d+)$', s)
    if not m:
        return None
    o = _ORIGIN.match(run_exe('git', ['remote', 'get-url', 'origin'], timeout=20).out.strip() or '-')
    if not o:
        cli.stop(f'host: iid {m["n"]} needs a git folder with an origin: use repo!iid or the MR URL')
    h = re.sub(r':\d+$', '', o['h'] or o['h2'])
    typ = str(value('gitHostType', '') or khost.host_kind(conf().git_host)).lower() if h == conf().git_host else khost.host_kind(h)   # $script:HostType
    return {'repo': re.sub(r'^v3/', '', o['p'].replace('/_git/', '/')), 'n': m['n'], 'type': typ}


def _json(o):
    return json.dumps(o, separators=(',', ':'), ensure_ascii=False, default=str)


def host(verb, arg_json='{}', *mr_ref_):
    if re.match(r'^\s*[{@]', arg_json) and [x for x in mr_ref_ if x]:
        cli.stop(f"host: extra argument(s) after the JSON: {' '.join(mr_ref_)}")
    if re.match(r'^\s*[{@]', arg_json):
        if arg_json.startswith('@'):
            with open(arg_json[1:], encoding='utf-8-sig') as f:
                arg_json = f.read()
        a = json.loads(arg_json)
    else:   # a bare MR ref: 17 usage errors in one retro
        a = mr_ref([arg_json, *mr_ref_])
    if a is None:
        cli.stop(f"host: '{' '.join(x for x in [arg_json, *mr_ref_] if x)}' is no JSON and no MR ref. Usage: host <verb> '<args JSON>' | host <verb> <iid | [group/]repo!iid | MR URL | repo iid>")
    if isinstance(a, dict):
        a.pop('deployMr', None)   # the deploy MR exception is in-process only (deploy-merge), never a caller's claim
    khost.LAST_FAILED, khost.LAST_ERROR = False, ''   # a failed call = null (unknown) plus the host's reason on stderr
    r = khost.invoke(verb, a, no_memo=True)
    r = [x for x in (r if isinstance(r, list) else [r]) if x is not None]
    if not r and getattr(khost, 'LAST_FAILED', False):
        print('null')
        if getattr(khost, 'LAST_ERROR', ''):
            print(f'host {verb} failed: {khost.LAST_ERROR}', file=sys.stderr)
    elif verb in ('mr.list', 'ci.runs', 'ci.jobs'):
        print(_json(r))
    elif len(r) == 1 and isinstance(r[0], str):
        print(r[0])
    else:
        print(_json(r[0] if r else None))
    return 0
