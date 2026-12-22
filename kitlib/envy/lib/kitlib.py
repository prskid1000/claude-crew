"""envy lane names (wt_pool adapters), the helpers several envy modules share (values, local HTTP, warnings); the rest comes from _kit.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L10-23 lanes · L26-40 values · L43-62 http · L65-69 output"""
import json, ssl, urllib.error, urllib.request
import os.path as osp

from _kit import config


# ---- lanes: lib/wt_pool.py names, from the crafty port (one copy)
from crafty.lib.wt_pool import BIRDS, bird_name, lane_branch, lane_map, lane_row, lane_slug, match_dep_store, pool_label  # noqa: E402,F401


def lane_worktree(lane, checkout, old=False, new=False):
    """Return lane worktree path (<worktreeRoot>/lane-<slug>-<repo>), falling back to legacy naming while present."""
    rt = config.conf().worktree_roots[0]
    lf = osp.basename(str(checkout).rstrip('\\/'))
    nw = osp.join(rt, f'lane-{lane_slug(lane)}-{lf}')
    lr = lane_row(lane)
    ow = osp.join(rt, f"lane-{lr['bird']}-{lf}" if lr else f'localenv-{lane}-{lf}')
    if new:
        return nw
    return ow if old or (not osp.exists(nw) and osp.exists(osp.join(ow, '.git'))) else nw


# ---- values: case-insensitive membership, a COUNT(*) result
def ci_in(v, xs):
    """True when v's text equals an item's text of xs, case ignored (None items skipped)."""
    v = str(v).lower()
    return any(str(x).lower() == v for x in (xs or []) if x is not None)


def count(rows):
    """A COUNT(*) query's number: the first cell of the first row, 0 for no rows."""
    return int(rows[0][0]) if rows else 0


def artifact_exclude(s):
    """A service's artifactExclude regex: build outputs that are never the runnable artifact."""
    return str(s['artifactExclude']) if s.get('artifactExclude') else 'original|sources|javadoc|plain'


# ---- http: local service and engine endpoints (TLS checks off: local certs are self-signed)
def http(method, url, body=None, timeout=30, headers=None, raise_errors=True):
    """One request -> (status, parsed JSON or text); a str body is sent as is, else as JSON; raise_errors=False: an HTTP error is a status."""
    h, data = dict(headers or {}), None
    if body is not None:
        data = (body if isinstance(body, str) else json.dumps(body, separators=(',', ':'))).encode('utf-8')
        h.setdefault('Content-Type', 'application/json')
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method.upper(), headers=h), timeout=timeout, context=ctx) as r:
            status, text = r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as ex:
        if raise_errors:
            raise
        status, text = ex.code, ex.read().decode('utf-8', 'replace')
    try:
        return status, json.loads(text) if text.strip() else None
    except ValueError:
        return status, text


# ---- output: warnings (compact JSON: _kit.jsonio.compact)
def warn(msg):
    """Print 'WARNING: <msg>' to stderr."""
    import sys
    print(f'WARNING: {msg}', file=sys.stderr)
