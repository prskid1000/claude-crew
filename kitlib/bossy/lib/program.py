"""program + param verbs (bossy.py sections program, param): coordinator state per program; learned parameters.
Usage: bossy.py program set|get|list -Program <name> [-Key <k>] [-Value <text | JSON>] [-Json] · param show|history|learn|... [<key>] [<value>]
Exit codes: 0 ok · 1 no such key · 2 usage / param ERROR.
Sections: L12 program · L53 param"""
import glob, json
import os.path as osp
from typing import Literal

from _kit import jsonio, paths


# ---- program: coordinator state per program, read after a restart
def program(action: Literal['set', 'get', 'list'] = 'list', *, program='', key='', value='', json_=False):
    """Get, set, or list persistent program state under `.state/programs/`."""
    d = paths.kit_path('programs', create=True)
    if action == 'list':
        for f in sorted(glob.glob(osp.join(glob.escape(d), '*.json'))):
            print(osp.splitext(osp.basename(f))[0])
        return 0
    if not program or (action == 'set' and not key):
        print('usage: bossy.py program set -Program <name> -Key <k> -Value <text | JSON> | get -Program <name> [-Key <k>] [-Json] | list')
        return 2
    f = osp.join(d, f'{paths.slug(program)}.json')

    def read():
        o = jsonio.read_json(f) if osp.exists(f) else None
        return o if isinstance(o, dict) else {}
    if action == 'set':
        if key in ('schemaVersion', 'updated', 'holder'):
            print(f"program set: '{key}' is a state field (STATE.md): pick another key")
            return 2
        try:
            v = json.loads(value)
        except ValueError:
            v = value
        with jsonio.locked(f):
            p = read()
            p[key] = v
            p.pop('_updated', None)
            jsonio.write_state(f, p)
        print(f'program {program}: {key} set')
        return 0
    p = read()
    if key:
        if key not in p:
            print(f'program {program} has no key {key}')
            return 1
        p = p[key]
    print(jsonio.dumps(p) if json_ or not isinstance(p, str) else p)
    return 0


# ---- param: learned parameters (_kit.params; the show / pin / ... verb: bossy.lib.outcomes)
def param(action: Literal['show', 'history', 'learn', 'pin', 'unpin', 'freeze', 'reset', 'approve'] = 'show', key='', value='', *, context='',
          json_=False):
    """Inspect, learn, pin, freeze, reset, or approve dynamic kit parameters (`bossy.py param`)."""
    if action == 'learn':
        from _kit import params
        for f in params.learn() or []:
            print(f"[{f.get('level')}] {f.get('what')} -> {f.get('action')}")
        return 0
    from bossy.lib import util
    o = util.need('bossy.lib.outcomes:param_verb')(action, key, value, context, json_) or []
    o = [o] if isinstance(o, str) else list(o)   # -Json: one JSON text, never its characters
    for line in o:
        print(line)
    return 2 if o and str(o[0]).startswith('ERROR') else 0
