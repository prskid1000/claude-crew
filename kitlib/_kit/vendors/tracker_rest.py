"""Shared helpers of the REST tracker vendors (tracker_jira, tracker_azure, tracker_linear, tracker_youtrack: their ps1s each held a
copy of __TrHttp / __TrBase / __TrPrioName; lib/task_items.py Get-KitTagPruneRows). Not an adapter: registers nothing.
Usage: imported by the tracker vendors. Exit codes: none (library)."""
import json, mimetypes, os, uuid
import os.path as osp

from .. import tracker as T


def base(env):
    """__TrBase: the env var without a trailing /, else '<ENV>' (dry runs show the gap)."""
    v = os.environ.get(env, '')
    return v.rstrip('/') if v else f'<{env}>'


def prio_name(p, names):
    """__TrPrioName: kit priority 1-4 -> the tracker's name (names space-separated); anything else as is."""
    p = str(p or '')
    return names.split(' ')[int(p) - 1] if p in ('1', '2', '3', '4') else p


def http(method, uri, body=None, headers=None, file='', ctype=''):
    """__TrHttp: DRY -> a DRYRUN line; JSON -> net.http (a failure raises 'tracker (<type>): <error>'); file without ctype -> a
    multipart form field 'file'; file + ctype -> the raw file as the body; ctype without file -> body as JSON of that type."""
    if T.DRY:
        b = '  body=' + T.tr_short(json.dumps(body, ensure_ascii=False, separators=(',', ':'))) if body is not None else ''
        print(f"DRYRUN: {method} {uri}{b}{f'  file={file}' if file else ''}")
        return None
    from .. import host, net
    if not (file or ctype):
        host.LAST_FAILED, host.LAST_ERROR = False, ''
        o = net.http(method, uri, body, headers)
        if host.LAST_FAILED:
            raise RuntimeError(f'tracker ({T.TYPE}): {host.LAST_ERROR}')
        return o
    return _raw(method, uri, body, dict(headers or {}), file, ctype, net.net_timeout())


def _raw(method, uri, body, hd, file, ctype, timeout):
    """Invoke-RestMethod -Form / -InFile / -Body bytes; errors raise (as Invoke-RestMethod threw)."""
    import urllib.request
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
    with urllib.request.urlopen(urllib.request.Request(uri, data=data, headers=hd, method=method), timeout=timeout) as res:
        txt = res.read().decode('utf-8', errors='replace')
    try:
        return json.loads(txt) if txt.strip() else None
    except ValueError:
        return txt


def tag_prune_rows(space, have, names, count, delete, keep=''):
    """Get-KitTagPruneRows (lib/task_items.py; crafty.lib.task_items.tag_prune_rows when ported): per tag {space, tag, uses, result};
    count(t) -> n | None, delete(t); in use or a status label: skipped; dry run: 'would delete'."""
    f = T.hook('tag_prune_rows')
    if f:
        return f(space, have, names, count, delete, keep)
    rows = []
    for t0 in (names or have or []):
        t = next((h for h in have or [] if str(h).lower() == str(t0).lower()), None)
        if not t:
            rows.append({'space': space, 'tag': str(t0), 'uses': 0, 'result': 'not in catalogue'})
            continue
        if keep and str(t).lower().startswith(keep.lower()):
            rows.append({'space': space, 'tag': t, 'uses': 0, 'result': 'skipped (status label)'})
            continue
        try:
            n = count(t)
        except Exception:
            n = None
        if n is None:
            res = 'skipped (count failed)'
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
