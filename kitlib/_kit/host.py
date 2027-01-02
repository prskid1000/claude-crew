"""Git host + CI (git fetch, MR tracking; kitlib/crafty/parity.json).
Vendors: kitlib/_kit/vendors/host_<name>.py (git-host + ci + their tracker), ci_<type>.py, secret_store.py; vendor(kind, name)
imports the one config selects. MR = dict {iid, title, state, source_branch, target_branch, sha, web_url, head_pipeline, ...};
ref forms: repo!iid, URL, 'repo iid'. Each def names its old function.
Sections: L33-72 basics · L75-248 kinds · L251-573 helpers · L576-832 verbs · L835-933 refs · L936-1247 repos
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import fnmatch, importlib, json, os, re, sys, threading, time
import os.path as osp
import urllib.parse

from . import adapters, paths
from .clock import epoch
from .config import conf, setting, split_list, value
from .fmt import as_list

_TL = threading.local()   # .n: this thread's failed calls, .down: those the network lost
LAST_FAILED = False   # $global:KitHostFailed: the last invoke() failed (crafty host prints null + 'host <verb> failed: <err>')
LAST_ERROR = ''       # $global:KitHostError
FAILED = {}           # a read that failed on the network, by verb + args -> (at, error): asked again after 60 s, never an answer; by host: (at, error, the one read that hung in a supervise beat, '' = two did, no answer between)
MEMO = {}             # $global:KitHostMemo: 90 s per verb + args
FETCHED = {}          # $global:KitFetched: git fetch memo (10 min)
_ST = {'ctx': None, 'warned': False, 'names': None}
MR_SEG_RX = r'(?:(?:-/)?merge_requests|pulls?|pull-requests|pullrequest)'   # GitLab serves both /-/merge_requests and /merge_requests
_WRITES = ('mr.create', 'mr.update', 'mr.merge', 'mr.unauto', 'mr.note', 'ci.play')
_HOST_CLI = {
    'gitlab': {'exe': 'glab', 'noun': 'mr', 'allow': ['mr *', 'api *', 'auth status*'], 'source': ['-s', '--source-branch'], 'target': ['-b', '--target-branch'],
               'title': ['-t', '--title'], 'valued': ['-R', '--repo', '-m', '--message', '--squash-message', '--sha']},
    'github': {'exe': 'gh', 'noun': 'pr', 'allow': ['pr *', 'auth status*'], 'source': ['-H', '--head'], 'target': ['-B', '--base'], 'title': ['-t', '--title'],
               'valued': ['-R', '--repo', '-b', '--body', '-F', '--body-file', '-t', '--subject', '--match-head-commit', '-A', '--author-email'], 'noAuto': '--disable-auto'},
}


# ---- basics: warnings, value strings, the failure flag
def _warn(m):
    print(f'WARNING: {m}', file=sys.stderr)


def _s(v):
    """A value as text: None -> '', a list joined by spaces, bools True / False."""
    if v is None:
        return ''
    if isinstance(v, (list, tuple)):
        return ' '.join(_s(x) for x in v)
    return str(v)


_list = as_list   # an API field that is one item or many (vendors import it)


def _fail(msg, down=False):
    """One failed call; down: the network or the server lost it (the caller knows: never read from msg, a path holds numbers)."""
    global LAST_FAILED, LAST_ERROR
    LAST_FAILED, LAST_ERROR, _TL.n, _TL.down = True, msg, fails() + 1, _downs() + bool(down)


def _downs():
    return getattr(_TL, 'down', 0)


def fails():
    """This thread's failed calls so far: a caller of many compares it (LAST_FAILED: the last call of any thread)."""
    return getattr(_TL, 'n', 0)


def _git_timed(key, args, env=None):
    """git <args> under the params registry time limit `key`; its duration feeds that key's learning."""
    from . import params
    from .proc import run_exe
    t0 = time.monotonic()
    r = run_exe('git', args, timeout=int(params.param(key)), env=env)
    params.add_elapsed(key, time.monotonic() - t0, failed=bool(r.code) and not r.timed_out)
    return r


# ---- kinds: host kind, host type, MR URLs, repos
def host_kind(hostname=''):
    """Get-HostKind: host name -> gitlab | github | gitea | bitbucket | azure | '' (self-hosted on its own name: gitHostType)."""
    h = str(hostname or '')
    for rx, k in (('github', 'github'), ('bitbucket', 'bitbucket'), (r'dev\.azure\.com|visualstudio\.com', 'azure'), ('gitea|forgejo|codeberg', 'gitea'), ('gitlab', 'gitlab')):
        if re.search(rx, h, re.I):
            return k
    return ''


def origin(d):
    """Checkout d's origin -> {host, port, path, name}: https, ssh:// and scp forms (Azure's ssh. host, v3/ and /_git/ dropped; port:
    an http(s) URL's ':<n>'); a local path or file:// origin: host ''; no origin -> None."""
    r = _git_timed('flow.gitTimeoutSec', ['-C', d, 'remote', 'get-url', 'origin'])
    url = r.out.strip() if not r.code else ''
    if not url:
        return None
    m = re.match(r'^(?:(?P<s>[\w+.-]+)://(?:[^@/]+@)?|[^@/:\\]+@|(?=[^@/:\\]{2,}:(?![/\\])))(?:ssh\.)?(?P<h>[^/:]+)(?(s)(?P<port>:\d+)?|)[:/](?P<p>.+?)(?:\.git)?/*$', url)
    if m and (m['s'] or '').lower() == 'file':
        m = None
    path = re.sub(r'^v3/', '', re.sub('/_git/', '/', m['p'], flags=re.I), flags=re.I) if m else re.sub(r'(?:\.git)?[/\\]*$', '', url)
    port = (m['port'] or '') if m and re.fullmatch(r'https?', m['s'] or '', re.I) else ''
    return {'host': m['h'] if m else '', 'port': port, 'path': path, 'name': re.split(r'[/\\]', path)[-1]}


def _ctx():
    """(git host, host type): gitHost, else the first repos[].checkout's origin host; gitHostType, else its kind; no host: the
    vendor's public host (resolved once)."""
    if _ST['ctx'] is None:
        gh = conf().git_host
        if not gh:
            co = next((r.get('checkout') for r in value('repos', []) or [] if isinstance(r, dict) and r.get('checkout') and osp.exists(r['checkout'])), None)
            if co:
                gh = (origin(co) or {}).get('host') or ''
        ht = str(value('gitHostType', host_kind(gh)) or '').lower()
        if not gh:
            gh = {'gitlab': 'gitlab.com', 'github': 'github.com', 'bitbucket': 'bitbucket.org', 'azure': 'dev.azure.com'}.get(ht, '')
        _ST['ctx'] = (gh, ht)
    return _ST['ctx']


def git_host():
    """$KitConf.GitHost after the origin / public-host fill."""
    return _ctx()[0]


def host_type():
    """Return configured gitHostType or inferred git host kind in lowercase ('' if unknown)."""
    return _ctx()[1]


def mr_url_parts(url):
    """ConvertFrom-MrUrl -> {repo, n, type} | None."""
    m = re.match(rf'^https?://(?P<h>[^/\s]+)/(?P<p>[^\s?#]+?)/(?P<s>{MR_SEG_RX})/(?P<n>\d+)', str(url or ''), re.I)
    if not m or re.search(r'(^|/)(-|api/v\d+/projects)(/|$)', m['p']):   # .../-/project/<id>/..., an API URL: no repo path
        return None
    t = {'-/merge_requests': 'gitlab', 'merge_requests': 'gitlab', 'pull': 'github', 'pulls': 'gitea', 'pull-requests': 'bitbucket', 'pullrequest': 'azure'}[m['s'].lower()]
    return {'repo': re.sub('/_git/', '/', m['p'], flags=re.I), 'n': m['n'], 'type': 'gitea' if t == 'github' and host_kind(m['h']) == 'gitea' else t}


def norm_ref(r):
    """Normalize a GitLab/GitHub URL, `group/repo!n`, or repo alias to `repo!n`."""
    from .jsonio import member
    r = str(r or '').strip().strip('\'"')
    u = mr_url_parts(r)
    if u:
        r = f"{u['repo']}!{u['n']}"
    g = conf().git_host_group
    if g:
        r = re.sub(rf'(?i)^{re.escape(g)}/(?=[\w./-]+!\d+$)', '', r)
    m = re.fullmatch(r'([\w.-]+)!(\d+)', r)
    al = member(conf().repo_aliases, m.group(1)) if m else None
    return f'{al}!{m.group(2)}' if m and al else r


def host_project(repo, raw=False):
    """Get-HostProject: 'group/name' (gitHostGroup prefixed to a bare name); url-encoded unless raw."""
    r = str(repo or '')
    p = r if '/' in r else (f'{conf().git_host_group}/{r}' if conf().git_host_group else r)
    return p if raw else urllib.parse.quote(p, safe='')


def repo_conf(repo, key='', default=None):
    """Get-RepoConf: repos[] entry (name, the repo, or an alias = the path's last part) -> its key when not ''."""
    n = str(repo or '').split('/')[-1]
    for r in value('repos', []) or []:
        if not isinstance(r, dict):
            continue
        hit = str(r.get('name') or '').lower() in (n.lower(), str(repo or '').lower()) or n.lower() in [str(x).lower() for x in (r.get('aliases') or [])]
        if hit and _s(r.get(key)) != '':
            return r.get(key)
    return default


def main_lines(repo):
    """Return deduplicated list of main target branches configured across repos[]."""
    t = repo_conf(repo, 'targets', []) or []
    out = [repo_conf(repo, 'target', '')] + [x.get('branch') for x in (t if isinstance(t, list) else [t]) if isinstance(x, dict)]
    return list(dict.fromkeys(str(x) for x in out if x))


def on_line(repo, project, mr, depth=4):
    """A merged MR as its main line sees it: itself when its target is a main line, a deploys[].from or deploy branch of <repo> (or none is configured).
    Merged into another branch: with the main line (or from) and the commit that carried that branch there, a deploy branch carries nothing; {}: that branch waits; None: the host did not say."""
    mains, tb = main_lines(repo), _s(mr.get('target_branch'))
    deploys = [d for d in repo_conf(repo, 'deploys', []) or [] if isinstance(d, dict)]
    lines, own = [*mains, *(str(b) for d in deploys for b in split_list(d.get('from') or []))], {str(d.get('branch') or '') for d in deploys}
    if not mains or not tb or tb in lines or tb in own:
        return mr
    sha_of = lambda m: _s(m.get('squash_commit_sha') or m.get('merge_commit_sha') or m.get('sha'))
    here = lambda line, sha: {**mr, 'target_branch': line, 'squash_commit_sha': sha, 'merge_commit_sha': sha}
    look, seen = [(tb, epoch(mr.get('merged_at')))], {tb}
    for _ in range(depth):   # a branch on a branch: each merged after the one it carries
        up = []
        for branch, at in look:
            ms = invoke('mr.list', {'repo': project, 'source_branch': branch, 'state': 'merged', 'per_page': 20})
            if not isinstance(ms, list):
                return None
            for m in sorted((x for x in ms if isinstance(x, dict)), key=lambda x: _s(x.get('target_branch')) not in mains):   # a main line first
                if m.get('source_branch') != branch or m.get('fork') or epoch(m.get('merged_at')) < at:
                    continue
                to = _s(m.get('target_branch'))
                if to in lines and sha_of(m):
                    return here(to, sha_of(m))
                if to not in seen and to not in own:
                    seen.add(to)
                    up.append((to, epoch(m.get('merged_at'))))
        look = up
    for line in mains:   # brought there with no merge request
        b = invoke('repo.base', {'repo': project, 'a': sha_of(mr), 'b': line})
        if not isinstance(b, dict) or not b.get('id'):
            return None
        if _s(b['id']) == sha_of(mr):
            return here(line, sha_of(mr))
    return {}


def resolve_target(repo, paths_=()):
    """the main line for the paths a change touches (unmatched paths do not vote; two lines raise)."""
    ts = repo_conf(repo, 'targets', []) or []
    ts = ts if isinstance(ts, list) else [ts]
    d = _s(repo_conf(repo, 'target', ''))
    hit = set()
    for p in split_list(list(paths_) if isinstance(paths_, (list, tuple)) else [paths_], r'[,\r\n]+'):
        q = re.sub(r'^\./', '', str(p).replace('\\', '/'))
        m = next((t for t in ts if isinstance(t, dict) and any(fnmatch.fnmatchcase(q.lower(), str(g).lower()) for g in (t.get('paths') or []))), None)
        if m:
            hit.add(_s(m.get('branch')))
    hit = sorted(hit, key=str.lower)
    if len(hit) > 1:
        raise ValueError(f"main lines: this change touches {' and '.join(hit)} (repos[].targets of {repo}): split it into one change per main line")
    return hit[0] if hit else d


def ci_type(repo, host_t=None):
    """Resolve CI backend type for repo path/name (repos[].ci override, external ci.type, or git host kind)."""
    rc = repo_conf(repo, 'ci', 'host')
    c = str(rc if isinstance(rc, str) else (rc.get('type') if isinstance(rc, dict) and rc.get('type') else 'host')).lower()
    if c == 'external':
        c = str(setting('ci.type', 'host')).lower()
    return (host_type() if host_t is None else host_t) if c == 'host' else c


def repo_name(name):
    """Resolve repos[] canonical name from alias or host path leaf (returning input if unmatched)."""
    if _ST['names'] is None:
        _ST['names'] = {}
        for rp in value('repos', []) or []:
            if isinstance(rp, dict):
                for n in [rp.get('name')] + list(rp.get('aliases') or []):
                    if n:
                        _ST['names'][str(n).lower()] = str(rp.get('name'))
    k = str(name or '').strip()
    return _ST['names'].get(k.lower(), k)


# ---- helpers: shared by the vendors (old __Host*, __Ci*, __Mr)
def refused(o):
    """An error object sent as the answer (exit 0, status 200): an error word and nothing that names a commit, an MR or a run."""
    return isinstance(o, dict) and (o.get('type') == 'error' or any(o.get(k) for k in ('message', 'error', 'errors'))
                                    and not any(o.get(k) for k in ('id', 'iid', 'number', 'sha', 'hash', 'uuid')))


def checked(o, path, log=False):
    """A GET's raw answer (text or parsed) on every transport: an error object, or no JSON where it is due (log: any text), is a
    failed read: _fail, None; else the JSON, a log as it came."""
    from . import net
    if o is None or o == 'null':
        return None
    j = host_json(o) if isinstance(o, str) else o
    if refused(j) or j is None and not log:
        _fail(f'{path}: no answer: {_s(o)[:200].strip() or "blank"}', net.transient(_s(o)[:200]))
        return None
    return o if log else j


def host_json(out):
    """__HostJson: CLI output -> parsed JSON; None when blank or invalid."""
    t = '\n'.join(_s(x) for x in out) if isinstance(out, (list, tuple)) else _s(out)
    if not t.strip():
        return None
    try:
        return json.loads(t)
    except ValueError:
        return None


def enc(s):
    """__Enc: [uri]::EscapeDataString."""
    return urllib.parse.quote(_s(s), safe='')


def delete_branch(a):
    """__Del: repos[].deleteBranch (default true)."""
    return bool(repo_conf((a or {}).get('repo'), 'deleteBranch', True))


def query(q):
    """__Query: 'a=1&b=2' -> dict (unescaped)."""
    h = {}
    for kv in [x for x in str(q or '').split('&') if x]:
        k, _, v = kv.partition('=')
        h[urllib.parse.unquote(k)] = urllib.parse.unquote(v)
    return h


def host_set(key, default=None):
    """__HostSet: gitHostApi.<key>."""
    return setting(f'gitHostApi.{key}', default)


def cli(exe, path, method='GET', fields=None, json_=False, res=False, log=False):
    """__Cli: '<exe> api <path>' (gh / glab) through net.retry + net.net_exe; res: the ExeResult; a failure (exe missing,
    a GET without JSON too): LAST_FAILED / LAST_ERROR, None; log: raw text, else parsed JSON."""
    from . import net, proc
    from .os_ import new_temp_file
    if not proc.which(exe):
        _fail(f'{exe}: not on PATH')
        return None
    a, f = ['api'] + (['-X', method] if method != 'GET' else []) + [path], None
    fields = fields or {}
    if json_:
        f = new_temp_file('.json')
        with open(f, 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(fields, separators=(',', ':'), ensure_ascii=False, default=str))
        a += ['-H', 'Content-Type: application/json', '--input', f]
    else:
        for k, v in fields.items():
            a += ['-f', f'{k}={_s(v)}']
    try:
        r = net.retry(lambda: net.net_exe(exe, a), connect=method != 'GET')
    finally:
        if f:
            try:
                os.remove(f)
            except OSError:
                pass
    if res:
        return proc.ExeResult(1, r.out, r.err) if not r.code and method == 'GET' and refused(host_json(r.out)) else r
    if r.code:
        down = r.timed_out or net.transient(f'{r.err} {r.out}')
        _fail(f'{exe} api {path}: exit {r.code}: {f"{r.err} {r.out}".strip()}', down)
        if down:
            _warn(f'githost: {exe} api {path} failed on the network: {r.err}')
        return None
    if method != 'GET':
        return host_json(r.out)
    return checked('null' if r.out.strip() == 'null' else r.out, path, log)


def rest(base, env, auth, method, path, body=None, probe=False, log=False):
    """__Rest (gitea, bitbucket, azure): gitHostApi.url (default base) + path with the token of env gitHostApi.tokenEnv (default
    env); auth auto = basic for 'user:secret', else bearer; probe: True (2xx) | False (404) | None."""
    from . import net
    from .os_ import auth as kit_auth
    u = f"{host_set('url', base)}/{path}"
    te = str(host_set('tokenEnv', env))
    h = kit_auth(te, ('basic' if ':' in os.environ.get(te, '') else 'bearer') if auth == 'auto' else auth)
    if not probe:
        o = net.http(method, u, body, h)
        return checked(o, path, log) if method == 'GET' else o
    import urllib.error, urllib.request
    from http.client import HTTPException
    try:
        with net.open_url(urllib.request.Request(u, headers=h, method=method), net.net_timeout()) as r:
            return None if refused(host_json(r.read().decode('utf-8', errors='replace'))) else True
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (urllib.error.URLError, HTTPException, OSError, ValueError):
        return None


def protect_fail(repo):
    """__ProtectFail: branch.protect's answer from the failed call's HTTP status."""
    from . import net
    c = getattr(net, 'HTTP_CODE', 0)
    return f'skip: no admin rights on {repo}' if c == 403 else f"failed: http {c if c else 'no answer'}"


def diff_file(new, old=None):
    """__DiffFile: {new_path, old_path}."""
    return {'new_path': _s(new), 'old_path': _s(old if old else new)}


def mr_rows(o, key='', whole=False, some=False):
    """The rows of a list's answer (under key; there but null: none). Counted as a failed read, so the verb has no answer: no such
    list, one the host itself calls incomplete, one cut where every row counts (whole), an empty one that cannot be (some)."""
    d = o if isinstance(o, dict) else {}
    v = d.get(key, o) if key else o
    if not isinstance(v, list) and (v is not None or o is None):
        _fail(LAST_ERROR or f'no list in the answer: {_s(o)[:200]}')
        return []
    v = v or []
    if d.get('incomplete_results') or whole and (d.get('next') or int(d.get('total_count') or 0) > len(v)) or some and not v:
        _fail(f'only a part of the {key or "list"} came: {len(v)} of {d.get("total_count") or "more"}')
    return v


def changed(rows, cap=100):
    """An mr.changes answer; overflow: as many files as one page holds, the rest is not read."""
    return {'changes': rows, **({'overflow': True} if len(rows) >= cap else {})}


def compared(rows, cap=0, more=False):
    """A repo.compare answer; overflow: the host's cap (cap) or a next page (more) cut it, so it proves no file unchanged."""
    return {'diffs': rows, **({'overflow': True} if more or cap and len(rows) >= cap else {})}


def files(fs):
    """__Files: GitHub-shaped files -> [{new_path, old_path}]."""
    return [{'new_path': f.get('filename'), 'old_path': f.get('previous_filename') or f.get('filename')} for f in (fs or []) if isinstance(f, dict)]


def diff_key(ch, sha):
    """A hash of an mr.changes answer for that head sha, equal after a clean rebase (line numbers left out); '' when the answer is for
    another head or a file's change is not readable whole (cut, binary, no diff text). A hunk moved inside one function keeps the key."""
    import hashlib
    fs = ch.get('changes') if isinstance(ch, dict) else None
    if not sha or not fs or ch.get('sha') != sha or ch.get('overflow'):
        return ''
    rows = []
    for f in fs:
        d = _s(f.get('diff'))
        if f.get('too_large') or f.get('collapsed') or re.search(r'(?m)^(Binary files |GIT binary patch)', d) or not (
                d or f.get('renamed_file') or (f.get('new_file') or f.get('deleted_file') or f.get('a_mode') != f.get('b_mode')) and f.get('too_large') is False and f.get('collapsed') is False):   # the last: an empty file or a mode change
            return ''
        rows.append([f.get('old_path'), f.get('new_path'), f.get('a_mode'), f.get('b_mode'), re.sub(r'(?m)^@@ -\S+ \+\S+ @@', '@@', d)])
    return hashlib.sha1(repr(sorted(rows, key=repr)).encode('utf-8')).hexdigest()


def ci_word(w):
    """__CiWord: a vendor CI word -> success | skipped | canceled | failed | manual | scheduled | pending | running."""
    w = _s(w)
    for rx, k in ((r'^(success|successful|succeeded|neutral|passed)$', 'success'), (r'^(skipped|not_built|not_executed)$', 'skipped'),
                  (r'^(cancel+(ed|ing)|aborted|stopped)$', 'canceled'),
                  (r'^(fail|failure|failed|error|errored|broken|infrastructure_fail|timed_out|action_required|startup_failure|unstable|partiallysucceeded|stale)$', 'failed'),
                  (r'^(manual|paused|blocked|waiting)$', 'manual'), (r'^scheduled$', 'scheduled'), (r'^(pending|queued|created|notstarted|postponed|preparing|waiting_for_resource)$', 'pending')):
        if re.search(rx, w, re.I):
            return k
    return 'running'


def ci_roll(s):
    """__CiRoll: many CI words -> one (failed > canceled > running > pending > manual > scheduled > success > skipped); None."""
    s = [x for x in (s or []) if x]
    if not s:
        return None
    for w in ('failed', 'canceled', 'running', 'pending', 'manual', 'scheduled'):
        if w in s:
            return w
    return 'success' if 'success' in s else 'skipped'


def ci_run(id_, sha, status, created_at=None, updated_at=None, url=None):
    """__CiRun."""
    o = {'id': id_, 'sha': sha, 'created_at': created_at, 'updated_at': updated_at if updated_at else created_at, 'status': status}
    if url:
        o['url'] = url
    return o


def ci_job(id_, name, status, finished_at=None, reason=''):
    """__CiJob; reason: a failed job's word (script | timeout | infra | canceled | unknown), as gl_reason (devtools infra retry)."""
    o = {'id': id_, 'name': name, 'status': status}
    if finished_at:
        o['finished_at'] = finished_at
    if reason:
        o['reason'] = reason
    return o


def ci_stat(id_, status):
    """__CiStat: {id, status}; no status: None."""
    return {'id': id_, 'status': status} if status else None


def commit_obj(sha, date=None):
    """__CommitObj: {id, committed_date?}; no sha: None."""
    if not sha:
        return None
    o = {'id': sha}
    if date:
        o['committed_date'] = date
    return o


def mr_obj(h):
    """__Mr: the kit's MR shape filled from h."""
    o = {'iid': None, 'title': '', 'state': '', 'source_branch': '', 'target_branch': '', 'sha': '', 'merge_commit_sha': None, 'squash_commit_sha': None,
         'merged_at': None, 'created_at': None, 'updated_at': None, 'draft': False, 'has_conflicts': False, 'detailed_merge_status': '',
         'merge_when_pipeline_succeeds': False, 'web_url': '', 'head_pipeline': None}
    o.update(h)
    return o


def gh_mr(p):
    """__GhMr: a GitHub-shaped PR (github, gitea) -> mr_obj; None without a number."""
    if not isinstance(p, dict) or not p.get('number'):
        return None
    hd, bs = p.get('head') or {}, p.get('base') or {}
    state = 'merged' if p.get('merged_at') or p.get('merged') else ('opened' if p.get('state') == 'open' else 'closed')
    return mr_obj({'iid': p['number'], 'title': p.get('title'), 'state': state, 'source_branch': hd.get('ref'), 'target_branch': bs.get('ref'), 'sha': hd.get('sha'),
                   'merge_commit_sha': p.get('merge_commit_sha'), 'merged_at': p.get('merged_at'), 'created_at': p.get('created_at'), 'updated_at': p.get('updated_at'),
                   'commits': p.get('commits'), 'draft': bool(p.get('draft')), 'has_conflicts': p.get('mergeable') is False,
                   'detailed_merge_status': 'conflict' if p.get('mergeable_state') == 'dirty' or p.get('mergeable') is False else _s(p.get('mergeable_state')),
                   'merge_when_pipeline_succeeds': bool(p.get('auto_merge')), 'web_url': p.get('html_url'), 'author': (p.get('user') or {}).get('login'),
                   'fork': (hd.get('repo') or {}).get('id') != (bs.get('repo') or {}).get('id'), 'description': _s(p.get('body'))})


def wait_green(a, m):
    """merge-when-green on a host whose own would merge at once, or wait for required checks only: None when the checks of MR m are green, else m
    for the kit's list (bossy.py track run merges it once green) with what it could not tell."""
    st = invoke('ci.status', {**({'type': a['type']} if a.get('type') else {}), 'repo': a.get('repo'), 'sha': m['sha'], 'ref': m.get('source_branch'), 'n': a.get('n')}, no_memo=True)
    s = (st or {}).get('status')
    if s == 'success':
        return None
    why = ('' if s in ('running', 'pending', 'failed', 'canceled') else f'its checks are {s}, none is green') if st else \
        f'its checks could not be read ({LAST_ERROR[:200]})' if LAST_FAILED else 'no check result on its head yet'
    return {**m, 'auto_merge': 'kit', 'auto_why': why}


NO_AUTO = 'no auto merge on'


def no_auto(a, name, why):
    """mr.merge with auto refused, as any failed write: a host whose own merge-when-green can merge early, and whose API does not show every check
    of a head (one not queued yet, a red run without a status)."""
    _fail(f"{NO_AUTO} {name}: {why}, and the kit cannot tell that all checks are green; look at {a.get('repo')}!{a.get('n')} and merge it there once they are")


def ci_state(word):
    """a CI word -> running | success | failed | canceled | pending | none | unknown (mr.get: the CI could not be read whole)."""
    if not _s(word).strip():
        return 'none'
    if word == 'unknown':
        return word
    w = ci_word(word)
    return w if w in ('success', 'failed', 'canceled', 'running') else ('none' if w == 'skipped' else 'pending')


def job_like(name, pat):
    """A CI job name matches deploys[].job (a -like pattern: * ? [..], any case); no pattern matches nothing."""
    return bool(_s(pat)) and fnmatch.fnmatchcase(_s(name).lower(), _s(pat).lower())


def deploy_job(jobs, pat=''):
    """A CI run's deploy step (deploys[].job, a -like pattern): (state, finished_at); state success | failed | running | none (no job set or found). Post-deploy test jobs never count: live = this job."""
    hit = [j for j in jobs or [] if isinstance(j, dict) and job_like(j.get('name'), pat) and ci_word(_s(j.get('status'))) != 'manual']   # a never-started manual job is no live step
    sts = [ci_state(_s(j.get('status'))) for j in hit]
    if any(s in ('failed', 'canceled') for s in sts):
        return 'failed', ''
    live = [j for j, s in zip(hit, sts) if s != 'none']
    if not live:
        return 'none', ''
    if all(s == 'success' for s in sts if s != 'none'):
        return 'success', max(_s(j.get('finished_at')) for j in live)   # ISO strings of one host sort by time
    return 'running', ''


def _host_state(o):
    """__HostState: each dict with a status gets its state."""
    for x in (o if isinstance(o, list) else [o]):
        if isinstance(x, dict) and 'status' in x:
            x['state'] = ci_state(_s(x['status']))
    return o


def _on_head(mr, hp, a, t):
    """mr.get's head pipeline when it ran on the MR's head, else None (an older commit's green is no result for this head). A merged-result or
    train pipeline runs a merge commit: it counts when that commit has the head as a parent; a commit that cannot be read: unknown."""
    head, sha = _s(mr.get('sha')), _s(hp.get('sha')) if isinstance(hp, dict) else ''
    if not head or not sha or head.startswith(sha) or sha.startswith(head):
        return hp
    if not _s(hp.get('ref')).endswith(('/merge', '/train')):
        return None
    c = invoke('repo.commit', {'type': t, 'repo': a.get('repo'), 'ref': sha})
    if not isinstance(c, dict):
        return {'id': None, 'status': 'unknown', 'why': LAST_ERROR}
    return hp if head in (c.get('parent_ids') or []) else None


# ---- verbs: vendor loading, invoke, CI failure, API shim
adapters.register('git-host', 'command', {'*': lambda a, v: __import__('_kit.net', fromlist=['run_command']).run_command('git-host', host_set('commands', None), v, a)})
adapters.register('ci', 'command', {'*': lambda a, v: __import__('_kit.net', fromlist=['run_command']).run_command('ci', setting('ci.commands', None), v, a)})
adapters.register('ci', 'none', {'runs': lambda a, v: [], 'jobs': lambda a, v: [], 'log': lambda a, v: '', 'status': lambda a, v: None, 'config': lambda a, v: False,
                                 'failure': lambda a, v: None, 'parseUrl': lambda a, v: {}})


def vendor(kind, name):
    """The vendor module registering kind / name (adapters.load) imported once -> its verbs dict | None."""
    adapters.load(kind, name)
    return adapters.ADAPTERS.get(kind, {}).get(name)


def _crafty(fn):
    """A crafty-port function (process gates, task items) by name; None until that area lands."""
    for m in ('crafty.lib.process_gates', 'crafty.lib.task_items'):
        try:
            f = getattr(importlib.import_module(m), fn, None)
        except ImportError:
            continue
        if callable(f):
            return f
    return None


def _rows(v):
    return isinstance(v, list) and all(x is None or isinstance(x, dict) for x in v)


def _has(*ks):
    return lambda v: isinstance(v, dict) and not refused(v) and (not v or any(v.get(k) for k in ks))   # {}: none there


def _ci_said(v):
    """A CI state, with a message or not; {status: 404 | error, message} is an error object."""
    w = _s(v.get('status')).lower() if isinstance(v, dict) else ''
    return _has('status')(v) or w != 'error' and (ci_word(w) != 'running' or w in ('running', 'in_progress'))


_SHAPE = {   # read verb -> is v an answer to it, no error object is (a verb without a row: anything else)
    'mr.get': lambda v: bool(v) and _has('iid', 'state')(v), 'mr.list': _rows, 'ci.runs': _rows, 'ci.jobs': _rows, 'ci.status': _ci_said,
    'mr.changes': lambda v: isinstance(v, dict) and isinstance(v.get('changes'), list), 'repo.compare': lambda v: isinstance(v, dict) and isinstance(v.get('diffs'), list),
    'repo.base': _has('id'), 'repo.commit': _has('id'), 'ci.config': lambda v: not isinstance(v, (dict, list)), 'whoami': lambda v: bool(v) and isinstance(v, (str, int)),
    'ci.failure': lambda v: isinstance(v, dict) and (not v or 'job' in v), 'ci.parseUrl': _has('url', 'run', 'job'), 'mr.parseRef': _has('n'), 'mr.url': lambda v: isinstance(v, str)}


def _answer(verb, v, n):
    """The one check of every host's and CI's reads: v, or None when it is no answer: an error object, another shape than the
    verb's, or a call since the count n failed or brought a part (a part is no answer; what it does prove stays: a failed job, a
    CI that is red or still runs. Green or nothing in one part says nothing of the other)."""
    from . import net
    if v is not None and not (_SHAPE[verb](v) if verb in _SHAPE else not refused(v)):
        _fail(LAST_ERROR if fails() != n and LAST_ERROR else f'{verb}: no answer: {_s(v)[:200]}', net.transient(_s(v)[:200]))
        return None
    part = verb in ('ci.failure', 'ci.parseUrl') or verb == 'ci.status' and v and ci_state(_s(v.get('status'))) not in ('success', 'none')
    return v if fails() == n or part else None


def invoke(verb, a=None, no_memo=False):
    """Invoke git-host (`mr.*`) or CI (`ci.*`) adapter verb with 90 s read memoization; resets LAST_FAILED/LAST_ERROR. A read that
    failed is None (_answer), never [] (none there), and never kept as an answer."""
    global LAST_FAILED, LAST_ERROR
    LAST_FAILED, LAST_ERROR, n, down = False, '', fails(), _downs()
    from .net import net_timeout
    a = a if a is not None else {}
    t = _s(a.get('type') or host_type()).lower()
    ci = ci_type(a.get('repo'), t) if t else str(setting('ci.type', '')).lower()
    if not (ci if verb.lower().startswith('ci.') else t):
        if not _ST['warned']:
            _ST['warned'] = True
            _warn('githost: unknown git host: set gitHostType (gitlab | github | bitbucket | gitea | azure | command) in kit.local.json')
        _fail('unknown git host')
        return None
    if verb == 'mr.merge':
        dm, f = a.get('deployMr'), _crafty('assert_merge_allowed')
        if f:
            f(a)   # pops deployMr
        if dm:
            a['deployMr'] = dm   # back for the practice ledger (adapters.invoke); vendors build their own fields
    if verb in ('mr.merge', 'mr.create') and not a.get('method'):
        a['method'] = _s(repo_conf(a.get('repo'), 'mergeMethod', 'squash'))
    kind, name, v2 = ('ci', ci, verb[3:]) if verb.lower().startswith('ci.') else ('git-host', t, verb)
    mk = f"{name}|{verb}|{'&'.join(f'{k}={_s(a[k])}' for k in sorted(a, key=str.lower))}"
    bf, t0, beat = _beat_memo(mk) if verb in BEAT_SHARED and not no_memo else '', time.time(), os.environ.get('KIT_API_BEAT') or 'plan-'   # a deploy plan: a person waits for its answers
    hung = lambda: x[2] if (x := FAILED.get(name)) and time.time() - x[0] < 300 else None   # param-ok: the next beat asks again
    if verb in _WRITES:
        MEMO.clear()
        FAILED.clear()
        _beat_drop()
    elif not no_memo:
        c = MEMO.get(mk)
        if c and time.time() - c['at'] < 90 and c['v'] is not None:
            return c['v']
        try:
            if bf and osp.isfile(bf) and time.time() - osp.getmtime(bf) < 90 and osp.getmtime(bf) > _drop_at():   # the MEMO's 90 s; none from before a write
                with open(bf, encoding='utf-8') as h:
                    return json.load(h)
        except (OSError, ValueError):
            pass
        if verb in _FINAL and (o := adapters.ttl_get(_memo_name(mk), _drop_at())) is not None:   # merged: final, kept across beats
            return o
        if (x := FAILED.get(mk)) and time.time() - x[0] < 60:   # param-ok: a host that is down is not asked again by each caller of a sweep; a kept answer goes first
            _fail(x[1], True)
            return None
        if not beat.startswith('plan-') and verb not in _LOCAL and hung() in ('', mk):   # 5 hung reads of 42 s filled a 240 s beat (12-30)
            _fail((FAILED.get(name) or (0, 'the host hangs'))[1], True)   # .get: another thread's answer lifts it
            return None
    ad = vendor(kind, name)
    if verb == 'ci.failure' and ad and 'failure' not in ad:
        v = ci_failure(a)
    elif verb == 'mr.parseRef' and ad and 'mr.parseRef' not in ad:
        v = parse_mr_ref(_s(a.get('ref')))
    else:
        v = adapters.invoke(kind, name, v2, a)
    if v2 in adapters.READS[kind] and verb not in _WRITES:
        v = _answer(verb, v, n)
        if v is None and verb in _SWEPT and not no_memo and _downs() != down:
            FAILED[mk] = (time.time(), LAST_ERROR)
        if v is None and not beat.startswith('plan-') and _downs() != down and time.time() - t0 >= net_timeout():
            if not (hung() and t0 < FAILED.get(name, (0,))[0]):   # begun before the first hang was known: the same outage, no second one
                FAILED[name] = (time.time(), LAST_ERROR, mk if hung() in (None, mk) else '')
        elif v is not None and fails() == n and verb not in _LOCAL:
            FAILED.pop(name, None)   # it answers
    if verb == 'mr.get' and isinstance(v, dict) and v.get('state') == 'opened' and (t != 'gitlab' or ci != 'gitlab'):
        k = fails()
        v['head_pipeline'] = invoke('ci.status', {'type': t, 'repo': a.get('repo'), 'sha': v.get('sha'), 'ref': v.get('source_branch'), 'n': a.get('n')}, no_memo)
        if not v['head_pipeline'] and fails() != k:   # not read is not none: no merge on it, no "no CI"
            v['head_pipeline'] = {'id': None, 'status': 'unknown', 'why': LAST_ERROR}
    if verb == 'mr.get' and isinstance(v, dict) and v.get('state') == 'opened' and v.get('head_pipeline'):
        v['head_pipeline'] = _on_head(v, v['head_pipeline'], a, t)
    if verb in ('ci.runs', 'ci.jobs', 'ci.status'):
        _host_state(v)
    elif verb in ('mr.get', 'mr.list'):
        for m in (v if isinstance(v, list) else [v]):
            if isinstance(m, dict) and m.get('head_pipeline'):
                _host_state(m['head_pipeline'])
    if verb in _WRITES:
        _beat_drop()   # again once the write landed: a read in between saved pre-write data
    elif v is not None and fails() == n:
        MEMO[mk] = {'at': time.time(), 'v': v}
        merged = isinstance(v, dict) and (v.get('state') == 'merged' or (verb == 'mr.changes' and adapters.ttl_get(_memo_name(mk.replace('|mr.changes|', '|mr.get|', 1))) is not None))
        if verb in _FINAL and merged and t0 > _drop_at():   # a merged MR's changes: final too (its state, or its merged mr.get kept)
            adapters.ttl_put(_memo_name(mk), v, t0)
        try:
            if bf and t0 > _drop_at():   # a list begun before a write elsewhere is not shared
                os.makedirs(osp.dirname(bf), exist_ok=True)
                with open(f'{bf}.{os.getpid()}.tmp', 'w', encoding='utf-8') as h:
                    json.dump(v, h, default=str)
                os.replace(f'{bf}.{os.getpid()}.tmp', bf)
                os.utime(bf, (t0, t0))   # dated by its read's start, as _drop_at
        except (OSError, TypeError, ValueError):
            pass
    return v


_SWEPT = ('mr.list', 'mr.changes', 'ci.runs', 'ci.jobs')   # asked by many callers in a row
_LOCAL = ('mr.url', 'mr.parseRef', 'ci.parseUrl')   # they read text (ci.parseUrl on some hosts asks for an id too): a refused one reads as 'names none', so never refused
BEAT_SHARED = ('mr.list', 'ci.runs', 'ci.jobs')   # a supervise beat asks the same from several sections and children (17 mr.list, 12-21; the plan's runs twice, 12-28; its jobs again in pokey deployed, 01-02)
_FINAL = ('mr.get', 'mr.changes')   # a merged MR's answer never changes: kept across beats (12-22: flags mr.changes 60 a beat)


def _beat_memo(mk):
    """A supervise beat's shared answer file for one call (KIT_API_BEAT; the beat's end drops the folder); '' outside a beat."""
    b = os.environ.get('KIT_API_BEAT')
    return osp.join(paths.kit_path('cache'), 'api-memo', b, _memo_name(mk)) if b else ''


def _memo_name(mk):
    import hashlib
    return 'host-' + hashlib.sha1(mk.encode('utf-8')).hexdigest()[:20] + '.json'


def _drop_stamp():
    return osp.join(paths.kit_path('cache'), 'api-memo', 'host-writes.stamp')


def _drop_at():
    try:
        return osp.getmtime(_drop_stamp())
    except OSError:
        return 0.0


def _beat_drop():
    """A host write: every live beat's shared host answers go (any process may write); the stamp refuses older answers."""
    import glob
    try:
        os.makedirs(osp.join(paths.kit_path('cache'), 'api-memo'), exist_ok=True)
        with open(_drop_stamp(), 'w', encoding='utf-8'):
            pass
        os.utime(_drop_stamp(), (time.time(),) * 2)   # the reads' clock: a file-time tick holds a write and the read after it
    except OSError:
        pass
    for f in glob.glob(osp.join(glob.escape(paths.kit_path('cache')), 'api-memo', '*', 'host-*.json')):
        try:
            os.remove(f)
        except OSError:
            pass


def ci_failure(a, job=None):
    """Fetch first failed CI job and log excerpt for pipeline/run id a['id']."""
    h = {'repo': a.get('repo'), 'type': a.get('type')}
    j = job
    if not j:
        j = next((x for x in (invoke('ci.jobs', dict(h, id=a.get('id'))) or []) if x and ci_state(_s(x.get('status'))) == 'failed'), None)
    if not j:
        return None
    log = re.sub(r'\x1b\[[0-9;]*m', '', _s(invoke('ci.log', dict(h, id=j.get('id'))))).split('\n')
    exc = [x for x in log if re.search(r'(?i)error|fail|invalid|exception', x)][-8:]
    u = j.get('web_url') if j.get('web_url') is not None else j.get('url')
    return {'job': _s(j.get('name')), 'id': j.get('id'), 'url': _s(u), 'reason': _s(j.get('reason') if j.get('reason') is not None else 'unknown'),
            'raw': _s(j.get('failure_reason')), 'excerpt': '\n'.join(exc)}


def api(path, method='GET', fields=None, no_memo=False):
    """Translate legacy GitLab REST path query into host adapter verb calls (kept for scope callers)."""
    fields = fields or {}
    m = re.match(r'^projects/(?P<p>[^/?]+)/?(?P<rest>[^?]*)\??(?P<q>.*)$', str(path))
    if not m:
        _warn(f'githost: no verb for {path}')
        return None
    a = query(m['q'])
    a['repo'] = urllib.parse.unquote(m['p'])
    rest_, v = m['rest'], None
    if x := re.match(r'^merge_requests/(\d+)/?(\w*)$', rest_):
        a['n'] = x.group(1)
        v = {'': 'mr.get', 'changes': 'mr.changes', 'merge': 'mr.merge', 'cancel_merge_when_pipeline_succeeds': 'mr.unauto'}.get(x.group(2))
    elif re.match(r'^merge_requests$', rest_):
        v = 'mr.list'
    elif re.match(r'^repository/merge_base$', rest_):
        r = [urllib.parse.unquote(g) for g in re.findall(r'refs\[\]=([^&]+)', str(path))]
        if len(r) >= 2:
            a['a'], a['b'] = r[0], r[1]
            v = 'repo.base'
    elif x := re.match(r'^repository/commits/(.+)$', rest_):
        a['ref'] = urllib.parse.unquote(x.group(1))
        v = 'repo.commit'
    elif re.match(r'^repository/compare$', rest_):
        v = 'repo.compare'
    elif re.match(r'^pipelines$', rest_):
        v = 'ci.runs'
    elif x := re.match(r'^pipelines/(\d+)/jobs$', rest_):
        a['id'] = x.group(1)
        v = 'ci.jobs'
    elif x := re.match(r'^jobs/(\d+)/trace$', rest_):
        a['id'] = x.group(1)
        v = 'ci.log'
    if v == 'mr.merge':
        if fields.get('squash'):
            a['method'] = 'squash' if fields['squash'] == 'true' else 'merge'
        a['sha'] = fields.get('sha')
        a['auto'] = _s(fields.get('merge_when_pipeline_succeeds')).lower() == 'true'
    if not v:
        _warn(f'githost: no verb for {path}')
        return None
    return invoke(v, a, no_memo)


# ---- refs: MR refs, links, keys, CLIs
def parse_mr_ref(ref):
    """an MR URL or [<group>/]<repo>!<n> (or #n) -> {repo, n, type} | None (an alias names its repo)."""
    r = _s(ref).strip()
    u = mr_url_parts(r)
    if u:
        return u
    m = re.match(r'^(?P<repo>[\w./-]+)[!#](?P<n>\d+)$', r)
    if m:
        rp = m['repo']
        return {'repo': host_project(rp if '/' in rp else repo_name(rp), raw=True), 'n': m['n'], 'type': host_type()}
    return None


MR_MSG_RX = {'gitlab': r'See merge request \S*?!(\d+)', 'github': r'^Merge pull request #(\d+)', 'gitea': r"^Merge pull request '.*' \(#(\d+)\)",
             'azure': r'^Merged PR (\d+)', 'bitbucket': r'\(pull request #(\d+)\)'}   # each host's merge text (mirrored history: another host's text is no MR)
MR_SQUASH_RX = r'\(#(\d+)\)\s*$'   # a GitHub / Gitea squash subject; on other hosts '(#n)' is an issue


def mr_of_commit(subject, body='', type_=None):
    """The MR number a merge or squash commit names (the host's merge text, any host's when the type is unknown; else a GitHub /
    Gitea squash subject), else ''."""
    txt, t = f'{_s(subject)}\n{_s(body)}', type_ if type_ is not None else host_type()
    n = next((m[1] for rx in ([MR_MSG_RX[t]] if t in MR_MSG_RX else MR_MSG_RX.values()) for m in [re.search(rx, txt, re.M)] if m), '')
    if n or t not in ('github', 'gitea'):
        return n
    m = re.search(MR_SQUASH_RX, _s(subject).split('\n')[0])
    return m[1] if m else ''


def short_ref(a, pattern, type_):
    """a vendor's short MR ref (pattern with a (?P<n>) group, e.g. GitLab !7) in a['repo']."""
    r = _s(a.get('ref')).strip()
    m = re.search(pattern.replace('(?<n>', '(?P<n>'), r, re.I)
    if not m:
        return parse_mr_ref(r)
    if a.get('repo'):
        rp = _s(a['repo'])
        return {'repo': host_project(rp if '/' in rp else repo_name(rp), raw=True), 'n': m['n'], 'type': type_}
    return None


def _mr_url(p):
    try:
        return _s(invoke('mr.url', {'repo': p['repo'], 'n': p['n']})).strip()
    except Exception:
        return ''


def format_mr_link(ref):
    """mr_link as markdown: [text](full URL), a ref keeps its own text; no URL: the ref as is."""
    r = _s(ref).strip()
    lk = mr_link(r)
    return f"[{lk['text'] if re.match(r'^https?://', r, re.I) else r}]({lk['url']})" if lk['url'] else r


def mr_link(ref):
    """Format MR ref or URL into {text, url} display link metadata."""
    r = _s(ref).strip()
    p = parse_mr_ref(r)
    if not p:
        return {'text': r, 'url': ''}
    u = r if re.match(r'^https?://', r, re.I) else _mr_url(p)
    sep = '!' if _s(p.get('type')).lower() in ('gitlab', 'azure') else '#'
    return {'text': f"{repo_name(_s(p['repo']).split('/')[-1])}{sep}{p['n']}", 'url': u if re.match(r'^https?://[^/\s]+/\S+$', u, re.I) else ''}


def task_link(task_id):
    """Return tracker link metadata {text: id, url} for task id."""
    i = _s(task_id).strip()
    u = ''
    if i:
        try:
            from . import tracker
            u = _s(tracker.url(i)).strip()
        except Exception:
            u = ''
    return {'text': i, 'url': u if re.match(r'^https?://[^/\s]+/\S+$', u, re.I) else ''}


def mr_keys(mrs):
    """refs / URLs (lists or comma / space joined) -> ['repo!iid'] lower case, repos by their repos[] name."""
    out = []
    for x in [y for m in (mrs if isinstance(mrs, (list, tuple)) else [mrs]) for y in re.split(r'[,;\s]+', _s(m)) if y]:
        u = mr_url_parts(x)
        r = f"{u['repo'].split('/')[-1]}!{u['n']}" if u else re.sub(r'^[\w./-]+/(?=[\w.-]+![0-9]+$)', '', x)
        m = re.match(r'^(?P<r>.+?)!(?P<n>\d+)$', r)
        out.append(f"{repo_name(m['r'])}!{m['n']}".lower() if m else r.lower())
    return out


def builtin_cli():
    """The kit's own host CLIs by host type (setup's allow-list and checks)."""
    return {k: dict(v) for k, v in _HOST_CLI.items()}


def host_cli():
    """Collect allowed/known host CLI tool names from defaults and gitHostApi.hostCli."""
    return [dict(v) for v in _HOST_CLI.values()] + [dict(x) for x in (host_set('hostCli', []) or []) if isinstance(x, dict) and x.get('exe')]


# ---- repos: merged MRs, ignores, user, protection, deploy MRs, WIP, sweep, fetch
def origin_ha(d):
    """Checkout d's origin -> {repo: host path, type: host type} for invoke (a GitLab sets GITLAB_HOST); None: no host origin."""
    o = origin(d)
    if not o or not o['host']:
        return None
    hn = o['host'] + o['port']
    type_ = host_type() if hn == git_host() else host_kind(hn)
    if type_ == 'gitlab':
        os.environ['GITLAB_HOST'] = hn
    return {'repo': o['path'], 'type': type_}


def merged_mrs(d, branch='', target='', state='merged', iid=''):
    """Get-MergedMrs: from the host (a squash merge's tip is never in the target): the origin's MRs of branch [into target]
    in state; iid: that MR in that state."""
    ha = origin_ha(d)
    if not ha:
        return []
    path, type_ = ha['repo'], ha['type']
    if iid:
        v = invoke('mr.get', {'repo': path, 'type': type_, 'n': iid})
        return [x for x in (v if isinstance(v, list) else [v]) if x and x.get('state') == state]
    q = {'repo': path, 'type': type_, 'source_branch': branch, 'state': state, 'per_page': 20}
    if target:
        q['target_branch'] = target
    v = invoke('mr.list', q)
    return [x for x in (v if isinstance(v, list) else [v]) if x and (not target or x.get('target_branch') == target)]


def branch_mr_state(d, branch, timeout):
    """The newest open MR, else the newest MR (highest iid), of branch on checkout d's origin -> (state, web_url, target); ('', '', '') no MR; (None, why, '')
    a failed or slower-than-timeout lookup (callers fail open)."""
    box = {}

    def look():
        try:
            n = fails()   # this thread's own count: LAST_FAILED is any thread's
            box['v'] = merged_mrs(d, branch, '', 'all')
            box['f'] = (LAST_ERROR or 'no answer') if fails() != n else ''
        except Exception as e:   # any host or adapter error: the caller fails open
            box['f'] = f'{type(e).__name__}: {e}'
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive() or 'f' not in box:
        return None, f'host lookup over {timeout:g} s', ''
    if box['f']:
        return None, f"host lookup failed: {box['f']}", ''
    mrs = [m for m in box.get('v') or [] if isinstance(m, dict) and _s(m.get('source_branch')) == branch
           and not m.get('fork') and _s(m.get('source_project_id') or m.get('target_project_id')) == _s(m.get('target_project_id'))]   # a fork's same-named branch is another branch
    if not mrs:
        return '', '', ''
    mrs = [m for m in mrs if _s(m.get('state')) == 'opened'] or mrs   # an open MR still takes the push
    m = max(mrs, key=lambda x: int(_s(x.get('iid'))) if _s(x.get('iid')).isdigit() else 0)
    return _s(m.get('state')), _s(m.get('web_url')), _s(m.get('target_branch'))


def merged_branch_push(d, branch, timeout=None):
    """A push of branch from checkout d -> (refusal, note): a refusal when its newest MR is merged; a note when the lookup failed
    (the push goes on unchecked). timeout: seconds, default guard.mrStateSec."""
    from . import params
    if branch in main_lines((origin(d) or {}).get('path')):   # a long-lived line gives many MRs
        return '', ''
    st, info, tg = branch_mr_state(d, branch, timeout or float(params.param('guard.mrStateSec')))
    if st is None:
        return '', f'MR state of {branch} not checked ({info}): pushing unchecked; a merged MR needs a new branch from its target'
    if st == 'merged':
        return (f"{branch}'s newest MR ({info}) is merged: a push here never reaches {tg or 'its target'}; "
                f"branch from origin/{tg or '<target>'} with only the new change and open a new MR"), ''
    return '', ''


def merged_since(project, after, deadline=None, enough=None, pages=5):
    """{iid: MR} of project's MRs merged and updated after <after> (ISO), newest pages of 100 first; stops on a page with
    no new MR (a host without paging repeats page 1), time.time() past deadline or enough({iid: MR}) true."""
    got = {}
    for pg in range(1, pages + 1):
        if deadline and time.time() > deadline:
            break
        try:
            page = [x for x in _list(invoke('mr.list', {'repo': project, 'state': 'merged', 'updated_after': after, 'order_by': 'updated_at', 'per_page': 100, 'page': pg})) if isinstance(x, dict)]
        except Exception as e:
            _fail(f'mr.list: {e}')   # counted: a cut read is not a whole one
            page = []
        new = [x for x in page if str(x.get('iid')) not in got]
        got.update((str(x.get('iid')), x) for x in page)
        if not new or (enough and enough(got)):   # a short page is not the last: hosts cap or filter a page
            break
    return got


def mr_ignore(mrs, reason):
    """Manage untracked-MR ignore entries (`bossy track ignore`) and return formatted status lines."""
    from .cli import stop
    from .jsonio import read_for_write, write_state
    from .locks import locked
    mrs = list(mrs or []) if isinstance(mrs, (list, tuple)) else [mrs]
    if not (mrs and reason):
        stop("usage: bossy.py track ignore -Mrs '<repo>!<iid>' -Reason '<why>'")
    f = paths.kit_path('mr-ignore', create=True)
    with locked(f):
        m = dict(read_for_write(f).get('mrs') or {})
        for r in mrs:
            m[r] = {'reason': reason, 'at': paths.kit_stamp()}
        write_state(f, {'mrs': m})
    return [f'ignored {r} ({reason}): the untracked-MR watch skips it' for r in mrs]


def host_user():
    """Return current authenticated host username via `whoami` verb, or '' if unknown."""
    try:
        return _s(invoke('whoami', {}, no_memo=True))
    except Exception:
        return ''


def _net_escape(s):
    """[regex]::Escape: \\ * + ? | { [ ( ) ^ $ . # and white space."""
    return re.sub(r'([\\*+?|{\[()^$.#\s])', lambda m: {'\t': r'\t', '\n': r'\n', '\r': r'\r', '\f': r'\f', ' ': r'\ '}.get(m.group(1), '\\' + m.group(1)), s)


def protected_branches(rx=False, any_='.+'):
    """Compile protected branch regex from protectedBranchesBase and protectedBranches globs."""
    base = [] if setting('protectedBranchesMode', '') == 'replace' else list(setting('protectedBranchesBase', ['main', 'master', 'develop', 'release/*']) or [])
    al = list(dict.fromkeys(_s(x) for x in base + list(conf().protected_branches or []) if x))
    return '|'.join(_net_escape(x).replace(r'\*', any_) for x in al) if rx else al


def deploy_mr(repo, source, target):
    """Return True if MR targets a deploy branch or non-main deploy target, or originates from protected/deploy/* source."""
    prx = protected_branches(rx=True)
    if re.match('^(?:deploy/.+' + (f'|{prx}' if prx else '') + ')$', _s(source), re.I):
        return True
    r = next((x for x in value('repos', []) or [] if isinstance(x, dict) and x.get('name') == _s(repo).split('/')[-1]), None)
    if not (target and r):
        return False
    ml = main_lines(r['name'])
    return target in [d.get('branch') for d in (r.get('deploys') or []) if isinstance(d, dict) and d.get('branch') and d.get('branch') not in ml]


def secret_named(leaf, words=True):
    """A file name that may hold a secret (key / cert / .env / ssh key; words: secret, credential, token), any case: never auto-committed."""
    return bool(re.search(r'\.(pem|key|p12|pfx|jks|keystore)$|^\.env(\.|$)|^id_(rsa|ed25519|ecdsa)$', _s(leaf), re.I)
                or (words and re.search(r'secret|credential|token', _s(leaf), re.I)))


def wip_tree(d, files=None):
    """The worktree's code as a git tree, built in a temp index: all of it but new secret-named files, or HEAD with only `files` changed
    (the caller chose them: what else is staged stays out); '' when git failed."""
    from . import params
    from .proc import run_exe

    def g(*args, env=None):   # quick steps under the same limit; only add -A and push feed its learning
        return run_exe('git', ['-C', d, *args], timeout=int(params.param('flow.gitTreeSec')), env=env).out.strip()
    idx = g('rev-parse', '--path-format=absolute', '--git-path', 'index')
    ti, tree = f'{idx}.wip-{os.getpid()}', ''
    try:
        import shutil
        shutil.copyfile(idx, ti)
        env = dict(os.environ, GIT_INDEX_FILE=ti)
        if files is None:
            if _git_timed('flow.gitTreeSec', ['-C', d, 'add', '-A'], env=env).code:   # one file git cannot read stops the add: never the old tree as this one
                return ''
        else:
            g('read-tree', 'HEAD', env=env)
            if run_exe('git', ['-C', d, '--literal-pathspecs', 'add', '-A', '-f', '--pathspec-from-file=-', '--pathspec-file-nul'], timeout=int(params.param('flow.gitTreeSec')),
                       env=env, stdin='\0'.join(files)).code:
                return ''
        added = g('-c', 'core.quotepath=off', 'diff', '--cached', '--name-only', '--no-renames', '--diff-filter=A', env=env).splitlines()
        sec = [x for x in added if secret_named(osp.basename(x))]
        if sec and files is None:
            g('rm', '-q', '--cached', '--', *sec, env=env)
        tree = g('write-tree', env=env)
    except OSError:
        pass
    finally:
        try:
            os.remove(ti)
        except OSError:
            pass
    return tree


def wip_snapshot(d, why='checkpoint'):
    """the worktree (no secret-named file) as a commit on HEAD via a temp index ->
    origin wip/<branch>; returns its one 'wip: ...' line."""
    from . import params
    from .proc import run_exe

    def g(*args):
        return run_exe('git', ['-C', d, *args], timeout=int(params.param('flow.gitTreeSec'))).out.strip()
    br = g('branch', '--show-current')   # a wip/* branch is a work branch too (a resumed handoff, porters' wip/py-port-*): tidy-24
    if not br or f'origin/{br}' == g('symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD'):
        return 'wip: not a work branch'
    tree = wip_tree(d)
    head = g('rev-parse', '-q', '--verify', 'HEAD')
    at = g('rev-parse', '-q', '--verify', f'refs/remotes/origin/wip/{br}')
    if not head or not tree and (g('rev-parse', '-q', '--verify', f'refs/remotes/origin/{br}') == head or at and head in (at, g('rev-parse', f'{at}^'))):
        return 'wip: no snapshot (git failed)'
    lost = '' if tree else '; NOT the uncommitted work (git add failed)'   # its commits still go
    tree = tree or g('rev-parse', f'{head}^{{tree}}')
    same = tree == g('rev-parse', f'{head}^{{tree}}')
    if same and g('rev-parse', '-q', '--verify', f'refs/remotes/origin/{br}') == head:
        return f'wip: nothing beyond origin/{br}'
    if at and tree == g('rev-parse', f'{at}^{{tree}}') and head in (at, g('rev-parse', f'{at}^')):
        return f'wip: origin/wip/{br} already at {at[:8]}'
    sha = head if same else g('commit-tree', tree, '-p', head, '-m', f'wip({why}): {br}')
    main = g('symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD') or ('origin/main' if g('rev-parse', '-q', '--verify', 'refs/remotes/origin/main') else '')
    bad = wip_refusal(d, sha, br, main, head) if main else ''
    if bad:
        return f'wip: push refused: {bad}'
    skip = ['-o', 'ci.skip'] if host_kind(g('remote', 'get-url', 'origin')) == 'gitlab' else []
    from . import stops
    try:
        with stops.acting(f'push wip/{br}', branch=br):
            r = _git_timed('flow.gitTreeSec', ['-C', d, 'push', '-q', *skip, 'origin', f'+{sha}:refs/heads/wip/{br}'])   # push-ok: timed, inside acting
    except stops.Stopped as e:
        return f'wip: {e}'
    if r.code:
        po = [x for x in f'{r.out}\n{r.err}'.splitlines() if x.strip()]
        first = next((x for x in po if re.match(r'^(fatal|error|remote: error|! \[)', x)), po[-1] if po else '')
        return f'wip: push refused: {first.strip()}'
    return f'wip: pushed origin/wip/{br} {sha[:8]}{lost}'


def wip_refusal(d, sha, br, main, head):
    """Why a wip push of sha must not go, or '': main rewritten 2026-12-09, checkpoints re-pushed wip/kit/* on the old history and
    re-published org terms (the pre-push scan skips commits a stale remote-tracking ref still holds)."""
    from . import params
    from .proc import run_exe

    def g(*args):
        return run_exe('git', ['-C', d, *args], timeout=int(params.param('flow.gitTreeSec')))
    if g('merge-base', sha, main).code:
        return f'{br} shares no history with {main}: start a fresh branch off {main} and carry the work over'
    fp = g('merge-base', '--fork-point', main, sha).out.strip()   # the reflog keeps main's pre-rewrite tips
    old = fp if fp and g('merge-base', '--is-ancestor', fp, main).code else ''
    kit = paths.is_kit_tree(d)   # the kit: one fast-forward line, and public
    if kit and not old:   # no usable fork point: a branch commit twins a tree main gained after the shared base
        trees = set(g('log', '--format=%T', '-n', '3000', main, '--not', g('merge-base', sha, main).out.strip()).out.split())
        old = next((p[0] for p in (ln.split() for ln in g('log', '--format=%H %T', '-n', '3000', f'{main}..{head}').out.splitlines()) if len(p) == 2 and p[1] in trees), '')
    if old:
        return f'{br} sits on {old[:8]}, a commit {main} no longer has (rewritten history): git rebase --onto {main} {old[:8]} {br}'
    if not kit:
        return ''
    from . import notes
    revs = g('rev-list', sha, '--not', main)
    if revs.code or revs.timed_out:
        return f'the commits it would publish were not listed (git rev-list exit {revs.code}): checkpoint again'
    hits = notes.commit_org_terms(revs.out.split(), notes.org_terms(), root=d)
    if late := [h for h in hits if re.match(r'ORG TERM\s+commit \S+ was not searched', h)]:
        return f"{' '.join(late[0].split()[2:])}: git gave no answer: checkpoint again"
    return (f'{len(hits)} org-term hit(s) in the commits it would publish (first in commit {hits[0].split()[3]}): '
            f'move them to the org layer, then checkpoint again (kitbag.py lint --org-terms)') if hits else ''


def repo_sweep():
    """Read last repo cleanup sweep counts per repo alongside file modification time (or None)."""
    import datetime as dt
    from .jsonio import read_json
    rf = paths.kit_path('repo-sweep')
    if not osp.exists(rf):
        return None
    o = read_json(rf)
    if not isinstance(o, dict):
        return None
    o['at'] = paths.kit_stamp('stored', dt.datetime.fromtimestamp(osp.getmtime(rf)).astimezone())
    return o


def mr_tracked(repo, iid, tracking=None):
    """Return True if repo!iid is tracked on any open task (matching repo leaf and aliases)."""
    from .jsonio import read_tracking
    tracking = tracking or read_tracking()
    al = {str(k).lower(): str(v) for k, v in (conf().repo_aliases or {}).items()}

    def names(r):
        last = _s(r).rstrip('/').split('/')[-1].lower()
        return [last] + ([al[last].split('/')[-1].lower()] if al.get(last) else [])
    want = names(repo)
    for x in (tracking.get('tasks') or {}).values():
        for r in ((x or {}).get('mrs') or []) if isinstance(x, dict) else []:
            r = _s(r).strip()
            u = mr_url_parts(r)
            if u:
                r = f"{u['repo']}!{u['n']}"
            m = re.match(r'^(?P<r>[\w./-]+)!(?P<i>\d+)$', r)
            if m and m['i'] == _s(iid) and (not repo or any(n in want for n in names(m['r']))):
                return True
    return False


def git_fetch(d, timeout=60, refs=()):
    """Run `git fetch -q --prune origin [refs]`, memoized 10 min per git common dir and refs (failures uncached)."""
    from .proc import run_exe
    common = paths.common_dir(d)
    if not common:
        return False
    key = f"{common}|{','.join(refs)}"
    c = FETCHED.get(key)
    if c and time.time() - c < 600:
        return True
    r = run_exe('git', ['-C', d, 'fetch', '-q', '--prune', 'origin', *[x for x in refs if x]], timeout=timeout)
    if r.timed_out:
        _warn(f'git fetch in {d} timed out after {timeout} s (skipped)')
    elif r.code:
        _warn(f"git fetch in {d} failed (exit {r.code}): {(r.err.strip().splitlines() or [''])[-1]}")
    if not r.timed_out and r.code == 0:
        FETCHED[key] = time.time()
        return True
    return False
