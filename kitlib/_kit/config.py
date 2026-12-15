"""Settings layers (SETUP.md "Org layer"): caller default < org < user < machine; org _locks win.
Sections: L13-113 layers · L116-258 read
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import functools, os, re, types
import os.path as osp

from . import paths
from .jsonio import read_json

ORG_PERSONAL = ('tracker.owner', 'memory', 'guard.writeRoots', 'setup.ownerOnly', 'deploy.ssh.key')   # never from the org layer


# ---- layers: merge, dotted keys, org / user / machine files
def merge_config(base, over):
    """Merge-KitConfig: objects per key, lists of named objects per name, anything else: over wins."""
    if base is None:
        return over
    if over is None:
        return base
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = merge_config(out.get(k), v)
        return out
    named = lambda l: isinstance(l, list) and l and all(isinstance(x, dict) and x.get('name') for x in l)
    if named(base) and named(over):
        out = {}
        for x in base + over:
            out[str(x['name'])] = merge_config(out.get(str(x['name'])), x)
        return list(out.values())
    return over


def dig(o, *keys):
    """The value under nested keys, None when any part is missing or not a dict."""
    for k in keys:
        o = o.get(k) if isinstance(o, dict) else None
    return o


def cfg_at(o, key):
    """The value at a dotted key, None when any part is missing."""
    return dig(o, *key.split('.'))


BIRDS = ['Falcon', 'Kestrel', 'Osprey', 'Heron', 'Merlin', 'Harrier', 'Kite', 'Swift', 'Raven', 'Wren', 'Egret', 'Ibis', 'Lark', 'Owl', 'Petrel',
         'Robin', 'Shrike', 'Tern', 'Finch', 'Plover']   # lane names when pool.names is unset


def bird_name(n):
    """Lane n's name: pool.names[n-1], else Bird<n>."""
    b = list(setting('pool.names', BIRDS) or BIRDS)
    return str(b[n - 1]) if 1 <= n <= len(b) else f'Bird{n}'


def set_cfg_at(o, key, val):
    """Set nested config key path in d (removing key when v is None and creating missing parent dicts)."""
    *head, last = key.split('.')
    for h in head:
        if not isinstance(o.get(h), dict):
            o[h] = {}
        o = o[h]
    if val is None:
        o.pop(last, None)
    else:
        o[last] = val


def org_dir(kit=None):
    """Resolve org config directory: KIT_ORG_DIR, <kit>/org, or main clone's org/ when in a worktree."""
    if os.environ.get('KIT_ORG_DIR'):
        return os.environ['KIT_ORG_DIR']
    k = kit or paths.KIT_DIR
    own = osp.join(k, 'org')
    return own if osp.isdir(own) or not osp.isfile(osp.join(k, '.git')) else osp.join(paths.main_clone(k), 'org')


def config_file(kit=None):
    """kit.local.json: this kit's skills/crafty, else the main clone's (a worktree has no git-ignored files)."""
    k = kit or paths.KIT_DIR
    own = osp.join(k, 'skills', 'crafty', 'kit.local.json')   # layer-ok: the layer reader itself
    alt = osp.join(paths.main_clone(k), 'skills', 'crafty', 'kit.local.json')
    return own if osp.isfile(own) or not osp.isfile(alt) else alt


def read_org_config(d=None):
    """Read-KitOrgConfig: org/kit.org.json minus person-keyed settings (and their locks); None when absent."""
    oc = read_json(osp.join(d or org_dir(), 'kit.org.json'))
    if not isinstance(oc, dict):
        return None
    for key in ORG_PERSONAL:
        if cfg_at(oc, key) is not None:
            set_cfg_at(oc, key, None)
        if isinstance(oc.get('_locks'), dict):
            oc['_locks'].pop(key, None)
    return oc


def resolve_config(org, user, machine):
    """Resolve-KitConfig: merged layers, then each org _locks key set back to the org value."""
    eff = merge_config(merge_config(org, user), machine)
    if isinstance(eff, dict) and isinstance(org, dict):
        for key in (org.get('_locks') or {}):
            set_cfg_at(eff, key, cfg_at(org, key))
    return eff


def layers(kit=None):
    """[(name, values)] org < user (kit.personal.local.json) < machine; each a dict ({} when absent or invalid)."""
    cf = config_file(kit)
    d = lambda v: v if isinstance(v, dict) else {}
    return [('org', d(read_org_config(org_dir(kit)))), ('user', d(read_json(osp.join(osp.dirname(cf), 'kit.personal.local.json')))),
            ('machine', d(read_json(cf)))]


# ---- read: effective config, settings, values, KitConf
@functools.lru_cache(maxsize=4)
def effective(kit=None):
    """The merged config of a kit (cached per process; reload() after a write)."""
    ls = dict(layers(kit))
    eff = resolve_config(ls['org'] or None, ls['user'] or None, ls['machine'] or None)
    return eff if isinstance(eff, dict) else {}


def reload():
    effective.cache_clear()
    conf.cache_clear()
    vocab.cache_clear()


def _empty(v):
    return v is None or (isinstance(v, list) and not v) or (not isinstance(v, (dict, list, bool, int, float)) and str(v) == '')


def setting(key, default=None, kit=None):
    """The value at a dotted key; missing, None, '' or an empty list -> default. A map (dict) default merges per key under the layers'
    map: a layer adds or overrides entries, never drops the kit's others (budget.prices with one model kept the rest priced)."""
    v = cfg_at(effective(kit), key)
    if isinstance(default, dict) and isinstance(v, dict):
        return merge_config(default, v)
    return default if _empty(v) else v


def setting_alias(key, old, default=None, kit=None):
    """key, else its old name (params.registry.json _renamed), per layer org < user < machine: the later layer wins whichever name it sets."""
    v = None
    for _, ly in layers(kit):
        x = cfg_at(ly, key) if cfg_at(ly, key) is not None else cfg_at(ly, old)
        v = x if x is not None else v
    return default if _empty(v) else v


def value(name, default=None, kit=None):
    """Read top-level config key, returning default if missing, None, or empty string (preserving lists)."""
    v = effective(kit).get(name)
    return default if v is None or (isinstance(v, str) and v == '') else v


def deploy_trigger(target, kit=None):
    """A target's deploy trigger: a deploy.triggers key naming it (exact, then the longest <key>-*), else one key shared by every repo deploying
    there, beats the global deploy.trigger (owner 2026-12-08: the more specific key wins); deploy plan, supervise and decide check read it."""
    tgs, t = setting('deploy.triggers', None, kit), str(target or '')
    tgs = {str(k): str(v).lower() for k, v in tgs.items() if v} if isinstance(tgs, dict) else {}
    hit = tgs.get(t) or next((tgs[k] for k in sorted(tgs, key=len, reverse=True) if t.startswith(f'{k}-')), None)
    rps = [r.get('name') for r in value('repos', [], kit) or [] if isinstance(r, dict)
           and t in [d.get('target') for d in r.get('deploys') or [] if isinstance(d, dict)]]
    by_repo = {tgs.get(n) for n in rps}
    if not hit and rps and len(by_repo) == 1 and None not in by_repo:
        hit = by_repo.pop()
    return hit or str(setting('deploy.trigger', 'owner', kit) or 'owner').lower()


TESTING_DOCS = {'both': (), 'human': ('testing-ai',), 'ai': ('testing-doc',)}   # docs.testingDocs -> the testing doc keys it turns off


def testing_docs_off(cfg=None, kit=None):
    """The testing doc keys docs.testingDocs turns off (owner 2026-12-15: human only); every process docs reader drops them."""
    v = cfg_at(effective(kit) if cfg is None else cfg, 'docs.testingDocs')
    return TESTING_DOCS.get(str(v or 'both').lower(), ())


def as_list(name, default=None, kit=None):
    """Read top-level config key normalized as a list (returning default when None, '', or []; wrapping scalars)."""
    v = effective(kit).get(name)
    return to_list(default if v is None or v == '' or v == [] else v)


def to_list(v):
    """A value as a new list: None -> [], a list or tuple copied, any other value -> [v]."""
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


def split_list(values, sep=r'[\s,]+'):
    """Split-KitList: 'a,b' / 'a b' / quoted items -> a flat list without blanks."""
    out = []
    for v in values if isinstance(values, (list, tuple)) else [values]:
        v = '' if v is None else str(v)
        q = re.findall(r"'([^']*)'|\"([^\"]*)\"", v)
        if q and re.fullmatch(r'[\s,;]*', re.sub(r"'[^']*'|\"[^\"]*\"", '', v)):
            out += [a + b for a, b in q]
        else:
            out += [x.strip().strip('\'"').strip() for x in re.split(sep, v)]
    return [x for x in out if x]


def uniq(xs, ci=False):
    """Items in first-seen order, each once (ci: strings case-insensitive); an unhashable item is compared by ==."""
    seen, slow, out = set(), [], []
    for x in xs:
        k = x.lower() if ci and isinstance(x, str) else x
        try:
            if k in seen:
                continue
            seen.add(k)
        except TypeError:
            if k in slow:
                continue
            slow.append(k)
        out.append(x)
    return out


@functools.lru_cache(maxsize=4)
def vocab(kit=None):
    """$KitVocab: kitlib/crafty/vocab.json (statuses, tracker vendors, envChangeCommands); {} when missing."""
    return read_json(osp.join(kit or paths.KIT_DIR, 'kitlib', 'crafty', 'vocab.json'), {}) or {}


class KitConf(types.SimpleNamespace):
    """The kit's resolved config ($KitConf), field names snake_case (no dataclasses: hooks import this on every tool call)."""
    def __init__(self, kit, workspace, runtime, config_file, org_dir, repos_root, worktree_roots=None, git_host='', git_host_group='',
                 tracker_repos=None, repo_aliases=None, protected_branches=None, tracker_type='none', tracker_tag='', report_type='markdown',
                 max_browser_profiles=4, claude_project_dir=''):
        super().__init__(kit=kit, workspace=workspace, runtime=runtime, config_file=config_file, org_dir=org_dir, repos_root=repos_root,
                         worktree_roots=worktree_roots or [], git_host=git_host, git_host_group=git_host_group, tracker_repos=tracker_repos or [],
                         repo_aliases=repo_aliases, protected_branches=protected_branches or [], tracker_type=tracker_type, tracker_tag=tracker_tag,
                         report_type=report_type, max_browser_profiles=max_browser_profiles, claude_project_dir=claude_project_dir)


@functools.lru_cache(maxsize=4)
def conf(kit=None):
    """Build and cache KitConf summary of resolved kit settings, paths, tracker, and host options."""
    k = kit or paths.KIT_DIR
    ws = osp.dirname(k)
    vocab = read_json(osp.join(k, 'kitlib', 'crafty', 'vocab.json'), {}) or {}
    tt = (os.environ.get('KIT_TRACKER_TYPE') or str(setting('tracker.type', 'none', kit))).lower()
    repos = value('reposRoot', ws, kit)
    wk = paths.wt_kit_root(k)
    roots = [os.environ.get('CLAUDE_WT_ROOT')] + as_list('worktreeRoots', [f'{repos}-wt'], kit) + ([wk] if osp.isdir(wk) else [])
    grp = str(value('gitHostGroup', '', kit))
    return KitConf(kit=k, workspace=ws, runtime=paths.runtime_dir(k), config_file=config_file(k), org_dir=org_dir(k), repos_root=repos,
                   worktree_roots=list(dict.fromkeys(r for r in roots if r)), git_host=str(value('gitHost', '', kit)), git_host_group=grp,
                   tracker_repos=as_list('trackerRepos', [], kit), repo_aliases=value('repoAliases', None, kit),
                   protected_branches=as_list('protectedBranches', [], kit), tracker_type=tt,
                   tracker_tag=str(setting('tracker.branchTag', ((vocab.get('trackers') or {}).get(tt) or {}).get('branchTag') or '', kit)),
                   report_type=(os.environ.get('KIT_REPORT_TYPE') or str(setting('reports.type', 'markdown', kit))).lower(),
                   max_browser_profiles=int(setting('cleanup.maxBrowserProfiles', 4, kit)),
                   claude_project_dir=osp.join(osp.expanduser('~'), '.claude', 'projects', re.sub(r'[^A-Za-z0-9]', '-', ws)))
