"""ci_jenkins: Jenkins CI (port of kitlib/_kit/vendors/ci_jenkins.py; ci jenkins): REST (ci.url, ci.job = the multibranch job
path, default "job/{repo}"; env ci.tokenEnv = JENKINS_TOKEN "user:api-token"); run id = <branch>#<build>. Registers ci/jenkins.
Usage: import _kit.vendors.ci_jenkins (no CLI). Exit codes: none (library).

Sections: L16-21 jk · L24-28 _iso · L31-36 jk_run · L39-42 _runs · L45-47 _split · L50-55 _reason · L58-62 _jobs ·
  L65-81 _failure · L84-89 _parse_url · L92-96 _status"""
import datetime as dt
import re
import urllib.parse

from .. import adapters, host
from ..config import setting
from ..host import _list, _s, enc


def jk(repo, ref, tail, log=False):
    """__Jk: GET <ci.url>/<ci.job>/job/<ref encoded twice>/<tail> with basic auth."""
    from ..net import http
    from ..os_ import auth
    job = _s(setting('ci.job', 'job/{repo}')).replace('{repo}', _s(repo).split('/')[-1])
    return host.checked(http('GET', f"{_s(setting('ci.url', '')).rstrip('/')}/{job}/job/{enc(enc(ref))}/{tail}", None, auth(_s(setting('ci.tokenEnv', 'JENKINS_TOKEN')), 'basic')), tail, log)


def _iso(ms):
    """[DateTimeOffset]::FromUnixTimeMilliseconds(ms).UtcDateTime.ToString('o'); no stamp: None (never 1970)."""
    if not int(ms or 0):
        return None
    return dt.datetime.fromtimestamp(int(ms or 0) / 1000, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f') + '0Z'


def jk_run(b, ref):
    """__JkRun: a build -> ci_run (id <ref>#<n>)."""
    sha = next((x.get('lastBuiltRevision', {}).get('SHA1') for x in _list(b.get('actions')) if isinstance(x, dict) and (x.get('lastBuiltRevision') or {}).get('SHA1')), None)
    ts = int(b.get('timestamp') or 0)
    return host.ci_run(f"{ref}#{b.get('number')}", sha, 'running' if b.get('building') else host.ci_word(b.get('result')), _iso(ts),
                       _iso(ts and ts + int(b.get('duration') or 0)))


def _runs(a, v):
    p = jk(a.get('repo'), a.get('ref'), f"api/json?tree=builds[number,result,building,timestamp,duration,actions[lastBuiltRevision[SHA1]]]{{0,{a.get('per_page') or 20}}}")
    rs = [jk_run(b, a.get('ref')) for b in host.mr_rows(p, 'builds') if b]
    return [r for r in rs if not a.get('sha') or r['sha'] == a['sha']]


def _split(a):
    r, _, n = _s(a.get('id')).partition('#')
    return r, n


def _reason(s):
    """A stage's failure word: FAILED -> timeout | script (its error), ABORTED -> canceled, else ''."""
    st, err = _s(s.get('status')), s.get('error') or {}
    if st == 'ABORTED':
        return 'canceled'
    return ('timeout' if re.search('timeout', f"{_s(err.get('message'))} {_s(err.get('type'))}", re.I) else 'script') if st == 'FAILED' else ''


def _jobs(a, v):
    r, n = _split(a)
    return [host.ci_job(f"{a.get('id')}/{s.get('id')}", s.get('name'), host.ci_word(s.get('status')),
                        _iso(int(s.get('startTimeMillis') or 0) and int(s.get('startTimeMillis')) + int(s.get('durationMillis') or 0)), _reason(s))
            for s in host.mr_rows(jk(a.get('repo'), r, f'{n}/wfapi/describe'), 'stages') if s]


def _failure(a, v):
    """The FAILED stage and its error (wfapi/describe); no stages (freestyle) + build FAILURE: the build itself."""
    r, n = _split(a)
    d = jk(a.get('repo'), r, f'{n}/wfapi/describe') or {}
    st = [x for x in _list(d.get('stages')) if x]
    s = next((x for x in st if _s(x.get('status')) == 'FAILED'), None)
    if not s and not st and _s((jk(a.get('repo'), r, f'{n}/api/json?tree=result') or {}).get('result')) == 'FAILURE':
        s = {'id': '', 'name': r, 'error': None}
    if not s:
        return None
    err = s.get('error') or {}
    em = _s(err.get('message'))
    f = host.ci_failure(a, {'id': f"{a.get('id')}{('/' + _s(s['id'])) if s.get('id') else ''}", 'name': s.get('name'), 'failure_reason': _s(err.get('type')),
                            'reason': _reason(dict(s, status='FAILED'))})
    if f and em:
        f['excerpt'] = f"{em}\n{f['excerpt']}".strip()
    return f


def _parse_url(a, v):
    m = re.search(r'(?P<url>https?://[^\s)\]]+?/(?:job|detail)/(?P<b>[^/\s]+)/(?P<n>\d+)(?:/(?:execution/node|pipeline)/(?P<s>\d+))?)', _s(a.get('text')))
    if not m:
        return {}
    run = f"{urllib.parse.unquote(urllib.parse.unquote(m['b']))}#{m['n']}"
    return {'url': m['url'], 'run': run, 'job': f"{run}/{m['s']}" if m['s'] else ''}


def _status(a, v):
    if not a.get('ref') or not a.get('sha'):
        return None
    b = (_runs(a, 'runs') or [None])[0]
    return host.ci_stat(b['id'], b['status']) if b else None


adapters.register('ci', 'jenkins', {
    'runs': _runs,
    'jobs': _jobs,
    'log': lambda a, v: (lambda r, n: jk(a.get('repo'), r, f"{n.split('/')[0]}/consoleText", log=True))(*_split(a)),   # a stage id (<run>/<stage>): the build's log
    'failure': _failure,
    'parseUrl': _parse_url,
    'status': _status,
    'config': lambda a, v: bool(setting('ci.url', '')),
})
