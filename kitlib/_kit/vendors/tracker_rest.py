"""Shared helpers of the REST tracker vendors (tracker_jira, tracker_azure, tracker_linear, tracker_youtrack; tag_prune_rows: every tag-prune
tracker, clickup and the github / gitlab issues too). Not an adapter: registers nothing.
Usage: imported by the tracker vendors. Exit codes: none (library).

Sections: L12-15 base · L18-21 prio_name · L24-38 http · L41-65 _raw · L68-97 tag_prune_rows · L100-105 image_file"""
import json, mimetypes, os, uuid
import os.path as osp

from .. import tracker as T


def base(env):
    """Return stripped base URL from env var, or '<ENV>' placeholder for dry-run output."""
    v = os.environ.get(env, '')
    return v.rstrip('/') if v else f'<{env}>'


def prio_name(p, names):
    """Map kit priority level 1-4 to space-separated tracker priority name."""
    p = str(p or '')
    return names.split(' ')[int(p) - 1] if p in ('1', '2', '3', '4') else p


def http(method, uri, body=None, headers=None, file='', ctype='', again=False):
    """Execute REST tracker HTTP request (printing DRYRUN line under dry-run, supporting JSON, multipart file, or raw body)."""
    if T.DRY:
        b = '  body=' + T.tr_short(json.dumps(body, ensure_ascii=False, separators=(',', ':'))) if body is not None else ''
        print(f"DRYRUN: {method} {uri}{b}{f'  file={file}' if file else ''}")
        return None
    from .. import host, net
    if not (file or ctype):
        host.LAST_FAILED, host.LAST_ERROR = False, ''
        n = host.fails()   # per thread: another thread's call moves LAST_FAILED
        o = net.http(method, uri, body, headers, **({'again': True} if again else {}))   # again: a POST that changes nothing
        if host.fails() != n:
            raise RuntimeError(f'tracker ({T.TYPE}): {host.LAST_ERROR}')
        return o
    return _raw(method, uri, body, dict(headers or {}), file, ctype, net.net_timeout())


def _raw(method, uri, body, hd, file, ctype, timeout):
    """Send multipart form, raw file, or custom content-type HTTP request with urllib, raising on error."""
    import urllib.request
    from ..net import open_url
    if file and not ctype:
        bd = uuid.uuid4().hex
        with open(file, 'rb') as fh:
            blob = fh.read()
        ct = mimetypes.guess_type(file)[0] or 'application/octet-stream'
        data = (f'--{bd}\r\nContent-Disposition: form-data; name="file"; filename="{osp.basename(file)}"\r\nContent-Type: {ct}\r\n\r\n'.encode('utf-8')
                + blob + f'\r\n--{bd}--\r\n'.encode('utf-8'))
        hd['Content-Type'] = f'multipart/form-data; boundary={bd}'
    elif file:
        with open(file, 'rb') as fh:
            data = fh.read()
        hd['Content-Type'] = ctype
    else:
        data = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        hd['Content-Type'] = ctype
    with open_url(urllib.request.Request(uri, data=data, headers=hd, method=method), timeout) as res:
        txt = res.read().decode('utf-8', errors='replace')
    try:
        return json.loads(txt) if txt.strip() else None
    except ValueError:
        return txt


def tag_prune_rows(space, have, names, count, delete, keep=''):
    """Evaluate non-status tag prune candidates per tag -> [{space, tag, uses, result}] (skips in-use or status tags); every tracker's one copy."""
    rows = []
    for t0 in (names or have or []):
        t = next((h for h in have or [] if str(h).lower() == str(t0).lower()), None)
        if not t:
            rows.append({'space': space, 'tag': str(t0), 'uses': 0, 'result': 'not in catalogue'})
            continue
        if keep and str(t).lower().startswith(keep.lower()):
            rows.append({'space': space, 'tag': t, 'uses': 0, 'result': 'skipped (status label)'})
            continue
        why = ''
        try:
            n = count(t)
        except Exception as e:
            n, why = None, str(e)
        if n is None:
            res = f"skipped (count failed{': ' + why if why else ''})"
        elif int(n):
            res = 'skipped (in use)'
        elif T.DRY:
            res = 'would delete'
        else:
            try:
                delete(t)
                res = 'deleted'
            except Exception as e:
                res = f'failed: {e}'
        rows.append({'space': space, 'tag': t, 'uses': int(n or 0), 'result': res})
    return rows


def image_file(vendor, url, file, headers, host_rx, follow_rx=''):
    """Get-TrackerImageFile (lib/task_items.py) through the crafty hook; not ported yet -> NotImplementedError."""
    f = T.hook('tracker_image_file')
    if not f:
        raise NotImplementedError(f'tracker ({vendor}) image: tracker_image_file (task-items Get-TrackerImageFile) is not ported yet')
    return f(url, file, headers, host_rx, follow_rx) if follow_rx else f(url, file, headers, host_rx)
